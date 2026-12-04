"""Reading products into displacement stacks.

A stack holds the displacement matrix (points x dates), the acquisition dates, point
coordinates (WGS84 and metric), elevation and the attributes the tools report.
Point IDs are zero-based row positions AFTER masking (Kali Gandaki: with the registered mask the
vertical IDs equal those of the 5,645-point product used in the manuscript).

Field names differ between SARscape products and sites (scatterer / Scatterer, Z / h / DEM, ...);
they are matched without regard to case, with the alternatives listed below. Positions always come
from the point geometry, so products without lon/lat fields (SARscape SBAS vectors) work too.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
import pandas as pd
import pyogrio
import shapely
from pyproj import CRS, Transformer

from .config import Product, settings

DATE_FIELD = re.compile(r"D_\d{8}$")
CORRECTIONS = ("none", "elevation")
CACHE_VERSION = "3"           # change when the cached tables change layout


@dataclass
class Stack:
    product: Product
    correction: str
    dates: pd.DatetimeIndex
    D: np.ndarray                 # displacement, source units (mm), shape (n, m)
    lon: np.ndarray
    lat: np.ndarray
    x: np.ndarray                 # metric CRS (settings.site.metric_crs)
    y: np.ndarray
    h: np.ndarray                 # elevation used by the elevation check (m)
    velocity: np.ndarray          # velocity field reported by SARscape (mm/yr)
    coherence: np.ndarray
    scatterer: np.ndarray
    source_row: np.ndarray        # row in the source shapefile (before masking)
    masked: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return self.product.key

    @property
    def n(self) -> int:
        return len(self.D)

    @property
    def t(self) -> np.ndarray:
        """Years since the first acquisition."""
        return (self.dates - self.dates[0]).days.to_numpy(float) / 365.25

    @property
    def xy(self) -> np.ndarray:
        return np.column_stack([self.x, self.y])

    def distance_to(self, lon: float, lat: float) -> np.ndarray:
        x0, y0 = to_metric(lon, lat)
        return np.hypot(self.x - x0, self.y - y0)

    def distance_to_reference(self) -> np.ndarray:
        s = settings().site
        return self.distance_to(s["reference_lon"], s["reference_lat"])

    def with_matrix(self, D: np.ndarray, correction: str) -> "Stack":
        return Stack(self.product, correction, self.dates, D, self.lon, self.lat, self.x, self.y,
                     self.h, self.velocity, self.coherence, self.scatterer, self.source_row,
                     self.masked, list(self.notes))


# --------------------------------------------------------------------------- coordinates
@lru_cache(maxsize=4)
def _transformer(src: str, dst: str) -> Transformer:
    return Transformer.from_crs(CRS.from_user_input(src), CRS.from_user_input(dst), always_xy=True)


def to_metric(lon, lat):
    return _transformer("EPSG:4326", settings().site["metric_crs"]).transform(lon, lat)


# --------------------------------------------------------------------------- masks
@lru_cache(maxsize=1)
def _masks() -> dict[str, dict]:
    path = settings().masks_file
    if not path.is_file():
        return {}
    with open(path, encoding="utf-8") as fh:
        fc = json.load(fh)
    out = {}
    for f in fc.get("features", []):
        props = f.get("properties") or {}
        if f.get("geometry"):
            out[str(props.get("name"))] = {"geometry": shapely.geometry.shape(f["geometry"]),
                                           "fields": str(props.get("test_fields") or "")}
    return out


def _mask_flags(frame: pd.DataFrame, lon: np.ndarray, lat: np.ndarray, name: str) -> np.ndarray:
    masks = _masks()
    if name not in masks:
        raise KeyError(f"Mask '{name}' not found in {settings().masks_file}")
    m = masks[name]
    fields = [f.strip() for f in m["fields"].split(",") if f.strip()]
    if len(fields) == 2 and all(f in frame.columns for f in fields):
        x = pd.to_numeric(frame[fields[0]], errors="coerce").to_numpy(float)
        y = pd.to_numeric(frame[fields[1]], errors="coerce").to_numpy(float)
    else:
        x, y = lon, lat
    return shapely.contains_xy(m["geometry"], x, y)


# --------------------------------------------------------------------------- reading
ELEVATION_FIELDS = ("Z", "h", "DEM", "height", "zpos", "elevation")
COHERENCE_FIELDS = ("coherence", "tcoh", "temporal_coherence", "temp_coh")
VELOCITY_FIELDS = ("velocity", "vel", "v_mm_yr")


def _column(frame: pd.DataFrame, *names: str) -> str | None:
    """First column whose name matches one of names (case-insensitive)."""
    lower = {c.lower(): c for c in frame.columns}
    for n in names:
        if n and n.lower() in lower:
            return lower[n.lower()]
    return None


def _numeric(frame: pd.DataFrame, *names: str) -> np.ndarray:
    col = _column(frame, *names)
    if col is not None:
        return pd.to_numeric(frame[col], errors="coerce").to_numpy(float)
    return np.full(len(frame), np.nan)


def _fitted_velocity(D: np.ndarray, dates: pd.DatetimeIndex) -> np.ndarray:
    """Least-squares rate (mm/yr) of each row, for products without a velocity field."""
    t = (dates - dates[0]).days.to_numpy(float) / 365.25
    ok = np.isfinite(D)
    n = ok.sum(1)
    tt = np.where(ok, t, 0.0)
    yy = np.where(ok, D, 0.0)
    st, sy, stt, sty = tt.sum(1), yy.sum(1), (tt * tt).sum(1), (tt * yy).sum(1)
    den = n * stt - st ** 2
    with np.errstate(invalid="ignore", divide="ignore"):
        v = (n * sty - st * sy) / den
    return np.where((n >= 3) & (den > 0), v, np.nan)


@lru_cache(maxsize=8)
def raw_stack(key: str) -> Stack:
    product = settings().product(key)
    if not product.path.is_file():
        raise FileNotFoundError(f"Missing product for '{key}'; looked in: {'; '.join(product.searched)}. "
                                "Run 'msai <site> discover' and correct [products] in the site's settings.toml.")
    frame = pyogrio.read_dataframe(product.path)          # opened read-only
    notes = []
    if frame.crs is None:
        b = frame.total_bounds
        if np.all(np.isfinite(b)) and -180 <= b[0] <= b[2] <= 180 and -90 <= b[1] <= b[3] <= 90:
            frame = frame.set_crs("EPSG:4326")
            notes.append("no .prj file: coordinates read as WGS84 longitude/latitude")
        else:
            raise ValueError(f"{product.path.name}: coordinate system not declared (.prj missing)")
    if not (frame.geometry.geom_type == "Point").all():
        raise ValueError(f"{product.path.name}: only point geometry is supported")
    cols = sorted(c for c in frame.columns if DATE_FIELD.fullmatch(c))
    if len(cols) < 3:
        raise ValueError(f"{product.path.name}: fewer than three D_YYYYMMDD fields")
    dates = pd.DatetimeIndex(pd.to_datetime([c[2:] for c in cols], format="%Y%m%d"))

    gx = frame.geometry.x.to_numpy(float)
    gy = frame.geometry.y.to_numpy(float)
    if frame.crs.to_epsg() == 4326:
        lon, lat = gx, gy
    else:
        lon, lat = _transformer(frame.crs.to_wkt(), "EPSG:4326").transform(gx, gy)
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)

    keep = np.ones(len(frame), bool)
    if product.mask:
        inside = _mask_flags(frame, lon, lat, product.mask)
        keep &= ~inside
        notes.append(f"mask '{product.mask}' removed {int(inside.sum())} points")
    rows = np.flatnonzero(keep)
    frame = frame.iloc[rows].reset_index(drop=True)
    lon, lat = lon[rows], lat[rows]
    dx, dy = product.shift_deg
    if dx or dy:
        lon, lat = lon + dx, lat + dy
        notes.append(f"positions shifted by ({dx:+.8f}, {dy:+.8f}) deg")
    x, y = to_metric(lon, lat)

    D = frame[cols].apply(pd.to_numeric, errors="coerce").to_numpy(float, copy=True)
    if product.expected_points and len(frame) != product.expected_points:
        notes.append(f"expected {product.expected_points} points, found {len(frame)}")
    sc_col = _column(frame, "scatterer")
    sc = frame[sc_col].astype(str).to_numpy() if sc_col else np.full(len(frame), "")
    h_col = _column(frame, product.elevation_field, *ELEVATION_FIELDS)
    if h_col and h_col.lower() != product.elevation_field.lower():
        notes.append(f"elevation from field '{h_col}' ('{product.elevation_field}' not found)")
    v_col = _column(frame, product.velocity_field, *VELOCITY_FIELDS)
    velocity = _numeric(frame, v_col) if v_col else _fitted_velocity(D, dates)
    if not v_col:
        notes.append("no velocity field: velocity = least-squares rate of the displacement history")
    return Stack(product, "none", dates, D, lon, lat, np.asarray(x), np.asarray(y),
                 _numeric(frame, h_col or ""), velocity,
                 _numeric(frame, product.coherence_field, *COHERENCE_FIELDS), sc, rows, int((~keep).sum()), notes)


def stack(key: str, correction: str = "none") -> Stack:
    if correction not in CORRECTIONS:
        raise ValueError(f"correction must be one of {CORRECTIONS}")
    if correction == "none":
        return raw_stack(key)
    from .elevation import adjusted_stack
    return adjusted_stack(key)


# --------------------------------------------------------------------------- fingerprints
def fingerprint(key: str, *sections: str) -> str:
    """Identify source file version, mask and settings: a change invalidates the cache."""
    s = settings()
    p = s.product(key)
    parts = [CACHE_VERSION, key, str(p.mask), repr(p.shift_deg), s.section_hash("site", *sections)]
    for f in dict.fromkeys([p.path, p.path.with_suffix(".dbf")]):
        if f.is_file():
            st = f.stat()
            parts.append(f"{f.name}:{st.st_size}:{st.st_mtime_ns}")
    if p.mask and s.masks_file.is_file():
        parts.append(hashlib.sha1(s.masks_file.read_bytes()).hexdigest()[:10])
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def first_valid_zero(D: np.ndarray) -> np.ndarray:
    """Subtract each row's first finite value (baseline at the first valid acquisition)."""
    out = np.array(D, float, copy=True)
    finite = np.isfinite(out)
    first = np.argmax(finite, axis=1)
    has = finite.any(axis=1)
    base = np.where(has, out[np.arange(len(out)), first], 0.0)
    return out - base[:, None]
