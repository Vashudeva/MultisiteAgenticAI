"""Register of named places (sites/sites.geojson) and site-level analyses.

Named places let the agent answer "zone D" or "the spillway" without guessing a location:
a name is used only if it is in the register, and a sector without a digitised polygon
is reported as such. Edit the register in QGIS (properties: name, label, kind, group,
aliases, note) and save it back as GeoJSON in WGS84.

Local double differences (manuscript Sect. 2.5.2): for a group of zones, the median
history of each zone minus the median history of all points in the group; the rate is
fitted with an annual harmonic and its 95% interval uses n_eff = n (1 - rho) / (1 + rho).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

import numpy as np
import pandas as pd
import shapely

from .config import settings


@lru_cache(maxsize=1)
def register() -> list[dict]:
    path = settings().sites_file
    if not path.is_file():
        return []
    with open(path, encoding="utf-8") as fh:
        fc = json.load(fh)
    out = []
    for f in fc.get("features", []):
        p = dict(f.get("properties") or {})
        name = str(p.get("name") or "").strip()
        if not name:
            continue
        aliases = p.get("aliases") or []
        if isinstance(aliases, str):
            try:
                aliases = json.loads(aliases)
            except ValueError:
                aliases = aliases.split(",")
        aliases = sorted({a.strip().lower() for a in [name, *aliases] if str(a).strip()}, key=len, reverse=True)
        geom = shapely.geometry.shape(f["geometry"]) if f.get("geometry") else None
        out.append({"name": name, "label": p.get("label") or name, "kind": p.get("kind") or "site",
                    "group": p.get("group") or "", "aliases": aliases, "note": p.get("note") or "",
                    "geometry": geom})
    return out


def site_names() -> list[str]:
    return [s["name"] for s in register()]


def get(name: str) -> dict:
    key = re.sub(r"[_\s]+", " ", str(name)).strip().lower()
    for s in register():
        if key == s["name"].lower() or key in s["aliases"]:
            return s
    raise KeyError(f"'{name}' is not in the site register ({settings().sites_file.name})")


def names_in_text(text: str) -> list[str]:
    """Registered sites whose name or alias appears in the text as whole words."""
    low = " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "
    found = []
    for s in register():
        for a in s["aliases"]:
            if " " + re.sub(r"[^a-z0-9]+", " ", a).strip() + " " in low:
                found.append(s["name"])
                break
    return found


def sites_containing(lon: np.ndarray, lat: np.ndarray) -> list[str]:
    out = []
    for s in register():
        g = s["geometry"]
        if g is not None and shapely.contains_xy(g, lon, lat).any():
            out.append(s["name"])
    return out


def members(S, geom) -> np.ndarray:
    return shapely.contains_xy(geom, S.lon, S.lat)


# --------------------------------------------------------------------------- statistics
def rate_with_interval(t: np.ndarray, y: np.ndarray) -> dict:
    """Rate of y(t) with an annual harmonic; 95% interval with AR(1) effective sample size."""
    ok = np.isfinite(y)
    t, y = t[ok], y[ok]
    n = len(y)
    X = np.column_stack([np.ones_like(t), t, np.sin(2 * np.pi * t), np.cos(2 * np.pi * t)])
    b = np.linalg.lstsq(X, y, rcond=None)[0]
    res = y - X @ b
    rho = float(np.corrcoef(res[:-1], res[1:])[0, 1]) if n > 3 else 0.0
    neff = max(5.0, n * (1 - rho) / (1 + rho)) if rho > 0 else float(n)
    se = np.sqrt(res @ res / (n - 4) * np.linalg.inv(X.T @ X)[1, 1] * n / neff)
    return {"rate_mm_yr": float(b[1]), "ci95_mm_yr": float(1.96 * se),
            "annual_amplitude_mm": float(np.hypot(b[2], b[3])), "lag1_autocorrelation": rho,
            "effective_samples": float(neff), "observations": int(n)}


# --------------------------------------------------------------------------- analyses
def zone_table(key: str, correction: str = "none", group: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Double differences for every zone of a group (default: settings.zones.group)."""
    from .data import stack
    s = settings()
    group = group or s.zones.get("group", "headworks")
    zones = [z for z in register() if z["group"] == group and z["geometry"] is not None]
    if not zones:
        raise ValueError(f"No digitised zones in group '{group}'")
    S = stack(key, correction)
    D = S.D - S.D[:, [0]]
    label = np.full(S.n, "", dtype=object)
    for z in zones:                                    # first zone wins where zones overlap
        inside = members(S, z["geometry"])
        label[inside & (label == "")] = z["name"]
    ref = np.nanmedian(D[label != ""], axis=0)
    rows, series = [], {"date": [d.date().isoformat() for d in S.dates]}
    for z in zones:
        m = label == z["name"]
        row = {"dataset": key, "correction": correction, "zone": z["name"], "label": z["label"],
               "points": int(m.sum())}
        if m.sum() < s.zones.get("min_points", 5):
            row["note"] = "too few points"
        else:
            dd = np.nanmedian(D[m], axis=0) - ref
            row.update(rate_with_interval(S.t, dd))
            row["last_value_mm"] = float(dd[-1])
            series[z["name"]] = dd
        rows.append(row)
    return pd.DataFrame(rows), pd.DataFrame(series)


def site_series(key: str, name: str, correction: str = "none") -> dict:
    """Median history of the points in a registered site, absolute and relative to the window."""
    from .data import first_valid_zero, stack
    site = get(name)
    if site["geometry"] is None:
        return {"status": "not_digitised", "site": site["name"], "message": site["note"] or
                "This sector has no polygon yet. Draw it in QGIS and save it to sites/sites.geojson."}
    S = stack(key, correction)
    m = members(S, site["geometry"])
    if m.sum() < settings().zones.get("min_points", 5):
        return {"status": "insufficient", "site": site["name"], "points": int(m.sum()),
                "message": "Too few measurement points inside this site for this dataset."}
    D = first_valid_zero(S.D)
    window = np.nanmedian(D, axis=0)
    med = np.nanmedian(D[m], axis=0)
    q25, q75 = np.nanpercentile(D[m], [25, 75], axis=0)
    return {"status": "success", "site": site["name"], "label": site["label"], "kind": site["kind"],
            "mask": m, "stack": S, "median": med, "q25": q25, "q75": q75, "window_median": window,
            "absolute": rate_with_interval(S.t, med),
            "relative_to_window": rate_with_interval(S.t, med - window)}
