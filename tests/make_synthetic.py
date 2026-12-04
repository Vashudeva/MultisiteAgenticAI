"""Synthetic SARscape-like products for the three sites (for tests without the real data).

Each site gets the folder layout and the attribute schema of its real products (field names and
case as SARscape writes them), points around the registered structures, a few moving clusters and
an elevation-correlated signal. Nothing here is a measurement.

    python tests/make_synthetic.py <out_folder> [--scale 1.0]

writes <out_folder>/data/<site>/... and <out_folder>/settings/<site>/settings.toml (copies of the
real site settings with data_root pointed at the synthetic folder).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import shapely
from shapely.geometry import shape

REPO = Path(__file__).resolve().parents[1]
rng = np.random.default_rng(42)


def dates(start, n, step=12):
    return pd.date_range(start, periods=n, freq=f"{step}D")


def write(path: Path, lon, lat, D, dts, fields: dict, prj=True, lonlat_fields=True):
    import geopandas as gpd
    path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(fields)
    if lonlat_fields:
        df["lon"], df["lat"] = lon, lat
    for k, d in enumerate(dts):
        df[f"D_{d:%Y%m%d}"] = np.round(D[:, k], 2)
    g = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(lon, lat), crs="EPSG:4326")
    g.to_file(path, driver="ESRI Shapefile", engine="pyogrio")
    if not prj:
        path.with_suffix(".prj").unlink()


def cloud(center, n, spread_deg, structures, frac_struct=0.25):
    """Points scattered around a centre, with a share inside the registered structures."""
    lon = center[0] + rng.normal(0, spread_deg, n)
    lat = center[1] + rng.normal(0, spread_deg * 0.8, n)
    polys = [s for s in structures if s.area < 1e-4]
    k = int(n * frac_struct)
    if polys:
        for i in range(k):
            p = polys[i % len(polys)]
            x0, y0, x1, y1 = p.bounds
            for _ in range(50):
                x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
                if p.contains(shapely.Point(x, y)):
                    lon[i], lat[i] = x, y
                    break
    return lon, lat


def history(lon, lat, h, dts, clusters, kappa=-8.0):
    t = (dts - dts[0]).days.to_numpy() / 365.25
    n = len(lon)
    v = rng.normal(0, 1.0, n)
    common = np.zeros((n, len(t)))
    for (cx, cy, r, vel) in clusters:
        d = np.hypot((lon - cx) * 111e3 * np.cos(np.deg2rad(cy)), (lat - cy) * 111e3)
        inside = d < r
        v = np.where(inside, vel + rng.normal(0, 0.3, n), v)
        walk = np.cumsum(rng.normal(0, 1.2, len(t)))            # shared non-linear motion of the cluster
        common[inside] += walk - np.linspace(walk[0], walk[-1], len(t))
    hk = (h - np.median(h)) / 1000.0
    season = 2.0 * np.sin(2 * np.pi * t)
    D = v[:, None] * t[None, :] + kappa * hk[:, None] * np.sin(2 * np.pi * t)[None, :] * 0.3 \
        + season[None, :] * 0.5 + common + rng.normal(0, 1.0, (n, len(t)))
    D -= D[:, [0]]
    return D, v


def common_fields(n, v, h, scatterer_name="Scatterer", elev="Z"):
    return {"velocity": np.round(v, 3), "coherence": np.round(rng.uniform(0.5, 0.95, n), 3),
            "MuSigma": np.round(rng.uniform(1, 3, n), 3), scatterer_name: np.where(rng.random(n) < 0.7, "PS", "DS"),
            elev: np.round(h, 1)}


def structures(site):
    fc = json.loads((REPO / "sites" / site / "sites.geojson").read_text())
    return [shape(f["geometry"]) for f in fc["features"] if f.get("geometry")]


def kaligandaki(root: Path, scale: float):
    st = structures("kaligandaki")
    c = (83.58004, 27.97792)
    dts = dates("2020-01-05", 120)
    for track, n in (("ASC", 20000), ("DSC", 18649)):
        n = int(n * scale)
        lon, lat = cloud(c, n, 0.02, st)
        h = 500 + 3000 * np.abs(lat - c[1]) + rng.normal(0, 20, n)
        D, v = history(lon, lat, h, dts, [(83.585, 27.985, 150, -9.0), (83.57, 27.97, 120, 7.0)])
        write(root / track / "2_ESBAS_processing" / "geocoding" / "2_PS_DS_75_0.shp", lon, lat, D, dts,
              common_fields(n, v, h, "scatterer", "Z"))
    for comp, n in (("vertical", 5645), ("east", 5686)):
        n = int(n * scale)
        lon, lat = cloud(c, n, 0.02, st)
        h = 500 + 3000 * np.abs(lat - c[1])
        D, v = history(lon, lat, h, dts, [(83.585, 27.985, 150, -9.0)])
        f = {"velocity": np.round(v, 3), "coherence": np.round(rng.uniform(0.5, 0.95, n), 3),
             "scatterer": "PS-PS", "DEM": np.round(h, 1), "h": np.round(h, 1)}
        write(root / "shape combination" / "S-BAS" / f"ASC_DSC2_PS_DS_75_0_decomposed_{comp}.shp", lon, lat, D, dts, f)


def cancano(root: Path, scale: float):
    st = structures("cancano")
    c = (10.295, 46.53)
    dts = dates("2020-01-08", 66, 30)
    clusters = [(10.3192, 46.5163, 120, -6.0), (10.2777, 46.5352, 100, 6.5)]
    for folder, stem, n in (("Ascending/Preferences_PS_processing", "Preferences_PS", 183104),
                            ("Descending/Preference_PS_processing", "Preference_PS", 148359)):
        n = int(n * scale)
        lon, lat = cloud(c, n, 0.015, st, 0.1)
        h = 1900 + 2000 * np.abs(lon - c[0]) + rng.normal(0, 10, n)
        D, v = history(lon, lat, h, dts, clusters)
        f = common_fields(n, v, h, "Scatterer", "Z")
        f.update({"shp nbr": 0.0, "Hprecision": 1.0, "Vprecision": 0.2, "range": 1, "azimuth": 1, "SubArea ID": -1})
        # the 55% product sits one folder deeper than 'file' says -> found by the 'find' pattern
        write(root / folder / "geocoding" / "vector" / f"{stem}_55_0.shp", lon, lat, D, dts, f)
        sub = rng.random(n) < 0.6                           # a 60% variant that must NOT be picked
        write(root / folder / "geocoding" / f"{stem}_60_0.shp", lon[sub], lat[sub], D[sub], dts,
              {k: (v_[sub] if isinstance(v_, np.ndarray) else v_) for k, v_ in f.items()})
    dts2 = dates("2020-01-02", 130, 14)
    for comp in ("vertical", "east"):
        n = int(39124 * scale)
        lon, lat = cloud(c, n, 0.015, st, 0.1)
        h = 1900 + 2000 * np.abs(lon - c[0])
        D, v = history(lon, lat, h, dts2, clusters)
        f = {"velocity": np.round(v, 3), "Vprecision": 0.2, "DEM": np.round(h, 1), "Hprecision": 1.0,
             "coherence": np.round(rng.uniform(0.5, 0.95, n), 3), "scatterer": "PS-PS", "h": np.round(h, 1)}
        write(root / "Combined Shape" / "Verticle_East" / f"combinedPS_decomposed_{comp}.shp", lon, lat, D, dts2, f)
    # a folder the settings must ignore
    lon, lat = cloud(c, 500, 0.015, st)
    D, v = history(lon, lat, np.full(500, 2000.0), dts, [])
    write(root / "Old tests" / "geocoding" / "Preferences_PS_55_0.shp", lon, lat, D, dts, common_fields(500, v, np.full(500, 2000.0)))


def indirasagar(root: Path, scale: float):
    st = structures("indirasagar")
    c = (76.4690, 22.2865)
    dts = dates("2020-01-12", 147)
    clusters = [(76.4658, 22.2870, 60, 4.0), (76.4720, 22.2840, 80, -5.5)]
    for path, n, elev, kw in (("PS points/PS/preference_PS_65_0.shp", 23224, "Z", {}),
                              ("PS points/SBAS/2_ESBAS_processing/geocoding/2_PS_DS_65_0.shp", 22710, "Z", {})):
        n = int(n * scale)
        lon, lat = cloud(c, n, 0.006, st, 0.3)
        h = 200 + 800 * np.abs(lat - c[1]) + rng.normal(0, 5, n)
        D, v = history(lon, lat, h, dts[:145] if "ESBAS" in path else dts, clusters)
        write(root / path, lon, lat, D, dts[:145] if "ESBAS" in path else dts, common_fields(n, v, h, "Scatterer", elev))
    # SBAS vector: no lon/lat fields, no velocity field, lower-case scatterer, DEM, and no .prj file
    n = int(14062 * scale)
    lon, lat = cloud(c, n, 0.006, st, 0.3)
    h = 200 + 800 * np.abs(lat - c[1])
    D, v = history(lon, lat, h, dts[:145], clusters)
    write(root / "PS points/SBAS/1_sbas_processing/geocoding/vector/G_v8d0_h10d0_c0d6_0.shp", lon, lat, D, dts[:145],
          {"xpos": lon, "ypos": lat, "DEM": np.round(h, 1), "zpos": np.round(h - 60, 1), "scatterer": "PS",
           "coherence": np.round(rng.uniform(0.6, 0.95, n), 3), "RMSEmm": 2.0}, prj=False, lonlat_fields=False)


def settings_copy(out: Path, site: str, data_root: Path):
    src = REPO / "sites" / site
    dst = out / "settings" / site
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_file() and f.name != "expected.json":      # published numbers do not apply to synthetic data
            shutil.copy(f, dst / f.name)
    s = (src / "settings.toml").read_text()
    s = re.sub(r"(?m)^data_root = .*$", f"data_root = '{data_root.as_posix()}'", s)
    s = s.replace("'G:\\InSAR\\MultisiteAgenticAI\\work", f"'{(out / 'root' / 'work').as_posix()}")
    s = s.replace("\\", "/") if False else s
    (dst / "settings.toml").write_text(s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--scale", type=float, default=0.2)
    a = ap.parse_args()
    roots = {"kaligandaki": a.out / "data" / "Kaligandaki" / "Sarscape",
             "cancano": a.out / "data" / "InSAR_122" / "Cancano diga, Adda River",
             "indirasagar": a.out / "data" / "IndiraSagar"}
    kaligandaki(roots["kaligandaki"], a.scale)
    cancano(roots["cancano"], a.scale)
    indirasagar(roots["indirasagar"], a.scale)
    for site, root in roots.items():
        settings_copy(a.out, site, root)
    print("written", a.out)


if __name__ == "__main__":
    main()
