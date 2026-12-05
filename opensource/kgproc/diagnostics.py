"""Diagnostics and results of the HyP3 + MintPy route (the analyses done for Kali Gandaki, for any site).

Steps (python -m kgproc -c <config> <step>):
  hyp3-diagnose   coherence and connected components of the downloaded interferograms, per pixel and per
                  interferogram; suggests one common MintPy reference pixel (reference_suggestion.json)
  tcoh-stats      temporal-coherence statistics of a MintPy run, compared with the noise null of the
                  same network (what pure phase noise gives); distance of the "good" pixels to the reference
  masktest        SARscape-like per-pixel coherence masking (maskDataset = coherence) in a separate
                  MintPy folder, then tcoh-stats on it (--threshold 0.4 --min-redundancy 0, etc.)
  sarscape-stats  PS/DS composition and coherence of the SARscape products and of the inversion cc raster
  points          open-source points: pixels with temporal coherence >= threshold, thinned, as GeoPackage
  report          one markdown report with all of the above (<export_dir>/report_<site>.md)
Outputs: <export_dir>/diagnostics/*.json|csv|tif, <export_dir>/points/<variant>/os_points_<track>.gpkg
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Config
from .util import StepError, run

THRESHOLDS = (0.5, 0.55, 0.6, 0.7)


def ddir(cfg: Config) -> Path:
    d = cfg.export_dir / "diagnostics"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _attr(a, k, default=None):
    v = a.get(k, default)
    return v.decode() if isinstance(v, bytes) else v


def _sar_ref(cfg: Config, key: str):
    v = cfg.raw.get("tracks", {}).get(key, {}).get("sarscape_reference_lonlat")
    return (float(v[0]), float(v[1])) if v else None


def _metric(cfg: Config):
    from pyproj import Transformer
    return Transformer.from_crs("EPSG:4326", cfg.metric_crs, always_xy=True)


# =========================================================================== hyp3-diagnose
def _products(cfg: Config, key: str) -> list[Path]:
    return sorted(p.parent for p in cfg.hyp3_dir(key).glob("*/*_unw_phase_clip.tif"))


def _read_tif(path: Path):
    from osgeo import gdal
    ds = gdal.Open(str(path))
    a = ds.GetRasterBand(1).ReadAsArray()
    return a, ds.GetGeoTransform(), ds.GetProjection()


def _meta(txt: Path) -> dict:
    out = {}
    for line in txt.read_text(errors="replace").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _lonlat_grid(gt, shape, wkt):
    from osgeo import osr
    from pyproj import Transformer
    srs = osr.SpatialReference(wkt=wkt)
    srs.AutoIdentifyEPSG()
    epsg = int(srs.GetAuthorityCode(None))
    x = gt[0] + (np.arange(shape[1]) + 0.5) * gt[1]
    y = gt[3] + (np.arange(shape[0]) + 0.5) * gt[5]
    X, Y = np.meshgrid(x, y)
    lon, lat = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True).transform(X, Y)
    return lon, lat, epsg


def _write_tif(path: Path, arr, gt, wkt):
    from osgeo import gdal
    ds = gdal.GetDriverByName("GTiff").Create(str(path), arr.shape[1], arr.shape[0], 1, gdal.GDT_Float32,
                                              options=["COMPRESS=DEFLATE"])
    ds.SetGeoTransform(gt)
    ds.SetProjection(wkt)
    ds.GetRasterBand(1).WriteArray(arr.astype(np.float32))
    ds.GetRasterBand(1).SetNoDataValue(np.nan)
    ds = None


def diagnose_track(cfg: Config, key: str) -> dict:
    from .hyp3_run import product_dates
    prods = _products(cfg, key)
    if len(prods) < 2:
        raise StepError(f"{key}: no downloaded interferograms in {cfg.hyp3_dir(key)} (run hyp3-download)")
    rows, s_corr = [], None
    for p in prods:
        name = p.name
        corr, gt, wkt = _read_tif(next(p.glob("*_corr_clip.tif")))
        cc, _, _ = _read_tif(next(p.glob("*_conncomp_clip.tif")))
        corr = corr.astype(np.float64)
        valid = np.isfinite(corr) & (corr > 0)
        if s_corr is None:
            s_corr, n_val, n_cc = np.zeros(corr.shape), np.zeros(corr.shape), np.zeros(corr.shape)
            n04 = np.zeros(corr.shape)
            grid = (gt, wkt, corr.shape)
        s_corr += np.where(valid, corr, 0)
        n_val += valid
        n_cc += valid & (cc > 0)
        n04 += valid & (corr >= 0.4)
        d12 = product_dates(name) or ("", "")
        meta = _meta(next(p.glob("*.txt")))
        try:
            bperp = float(meta.get("Baseline", "nan"))
        except ValueError:
            bperp = np.nan
        nv = max(int(valid.sum()), 1)
        rows.append({"date1": d12[0], "date2": d12[1], "product": name,
                     "days": (pd.Timestamp(d12[1]) - pd.Timestamp(d12[0])).days if d12[0] else np.nan,
                     "bperp_m": bperp, "conncomp_pct": 100 * float((valid & (cc > 0)).sum()) / nv,
                     "corr_median": float(np.median(corr[valid])) if valid.any() else np.nan,
                     "corr_ge04_pct": 100 * float((valid & (corr >= 0.4)).sum()) / nv})
    gt, wkt, shape = grid
    N = len(prods)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean_corr = np.where(n_val > 0, s_corr / n_val, np.nan)
        frac_cc = np.where(n_val > 0, n_cc / N, np.nan)
        frac04 = np.where(n_val > 0, n04 / N, np.nan)
    out = ddir(cfg)
    _write_tif(out / f"mean_corr_{key}.tif", mean_corr, gt, wkt)
    _write_tif(out / f"conncomp_fraction_{key}.tif", frac_cc, gt, wkt)
    _write_tif(out / f"corr_ge04_fraction_{key}.tif", frac04, gt, wkt)
    per = pd.DataFrame(rows).sort_values(["date1", "date2"])
    per.to_csv(out / f"interferograms_{key}.csv", index=False)
    win = np.isfinite(mean_corr)
    s = {"track": key, "interferograms": N, "pixels": int(win.sum()),
         "pct_valid_in_all_ifgs": 100 * float((frac_cc[win] >= 1).mean()),
         "conncomp_pct_per_ifg_p5_p50_p95": [round(float(v), 2) for v in np.percentile(per.conncomp_pct, [5, 50, 95])],
         "max_conncomp_fraction_any_pixel": round(float(np.nanmax(frac_cc)), 3),
         "pct_window_mean_corr_ge": {str(t): round(100 * float((mean_corr[win] >= t).mean()), 2) for t in (0.4, 0.5, 0.6)},
         "pairs_without_baseline": [f"{r.date1}_{r.date2}" for r in per.itertuples() if not np.isfinite(r.bperp_m)],
         "median_days": float(per.days.median())}
    lon, lat, epsg = _lonlat_grid(gt, shape, wkt)
    s["utm_epsg"] = epsg
    for label, ll in (("sarscape_reference", _sar_ref(cfg, key)), ("site", cfg.site_lonlat)):
        if ll:
            i, j = _nearest(lon, lat, ll)
            s[label] = {"lonlat": ll, "mean_corr": _r(mean_corr[i, j]), "ifgs_conncomp": int(round(frac_cc[i, j] * N))
                        if np.isfinite(frac_cc[i, j]) else None}
    (out / f"diagnose_{key}.json").write_text(json.dumps(s, indent=1))
    print(f"  {key}: {N} interferograms, {s['pixels']} pixels; conncomp > 0 on {s['conncomp_pct_per_ifg_p5_p50_p95'][1]} % "
          f"of the window (median interferogram); mean coherence >= 0.4 on {s['pct_window_mean_corr_ge']['0.4']} % of pixels")
    if s["pairs_without_baseline"]:
        print(f"  {key}: no perpendicular baseline in {s['pairs_without_baseline']} -> excluded automatically in MintPy")
    return {"summary": s, "mean_corr": mean_corr, "frac_cc": frac_cc, "lon": lon, "lat": lat, "n": N}


def _r(v):
    return None if v is None or not np.isfinite(v) else round(float(v), 3)


def _nearest(lon, lat, ll):
    d = ((lon - ll[0]) * np.cos(np.radians(ll[1]))) ** 2 + (lat - ll[1]) ** 2
    k = int(np.nanargmin(d))
    return np.unravel_index(k, lon.shape)


def suggest_reference(cfg: Config, res: dict, radius_km: float) -> dict:
    """One reference pixel for all tracks: the highest min-over-tracks mean coherence (3x3 mean)
    within radius_km of the site / SARscape references."""
    from scipy.ndimage import uniform_filter
    from scipy.spatial import cKDTree
    tr = _metric(cfg)
    keys = list(res)
    base = keys[0]
    lon, lat = res[base]["lon"], res[base]["lat"]
    x, y = tr.transform(lon, lat)
    centres = [c for c in [cfg.site_lonlat] + [_sar_ref(cfg, k) for k in keys] if c]
    if not centres:
        S, N, W, E = cfg.window_snwe
        centres = [((W + E) / 2, (S + N) / 2)]
    cx, cy = tr.transform(np.array([c[0] for c in centres]), np.array([c[1] for c in centres]))
    dmin = np.min([np.hypot(x - a, y - b) for a, b in zip(cx, cy)], axis=0)
    score = None
    per_track = {}
    for k in keys:
        mc = res[k]["mean_corr"]
        sm = uniform_filter(np.nan_to_num(mc), 3) / np.maximum(uniform_filter(np.isfinite(mc).astype(float), 3), 1e-9)
        sm[~np.isfinite(mc)] = np.nan
        if k == base:
            v = sm
        else:                                            # sample the other track's grid at the base pixels
            xo, yo = tr.transform(res[k]["lon"], res[k]["lat"])
            tree = cKDTree(np.c_[xo.ravel(), yo.ravel()])
            dist, idx = tree.query(np.c_[x.ravel(), y.ravel()], distance_upper_bound=50)
            flat = np.append(sm.ravel(), np.nan)
            v = flat[np.minimum(idx, len(flat) - 1)].reshape(x.shape)
            v[~np.isfinite(dist).reshape(x.shape)] = np.nan
        per_track[k] = v
        score = v if score is None else np.fmin(score, v)
    score = np.where(dmin <= radius_km * 1000, score, np.nan)
    if not np.isfinite(score).any():
        raise StepError(f"No pixel with coherence in both tracks within {radius_km} km; increase --radius-km")
    i, j = np.unravel_index(int(np.nanargmax(score)), score.shape)
    sug = {"lat": round(float(lat[i, j]), 6), "lon": round(float(lon[i, j]), 6),
           "min_mean_corr_3x3": round(float(score[i, j]), 3),
           "mean_corr_3x3": {k: _r(per_track[k][i, j]) for k in keys},
           "distance_to_nearest_centre_m": round(float(dmin[i, j])), "radius_km": radius_km,
           "conncomp_fraction_base_track": _r(res[base]["frac_cc"][i, j]),
           "reference_mask": "no", "created": datetime.now().isoformat(timespec="seconds")}
    (cfg.work_dir / "reference_suggestion.json").write_text(json.dumps(sug, indent=1))
    (ddir(cfg) / "reference_suggestion.json").write_text(json.dumps(sug, indent=1))
    print(f"  suggested common reference: lat {sug['lat']}, lon {sug['lon']} (mean coherence "
          f"{sug['mean_corr_3x3']}, {sug['distance_to_nearest_centre_m']} m from the nearest site/SARscape reference)")
    print("  MintPy uses it when [mintpy] reference_lalo = \"auto\"")
    return sug


def diagnose(cfg: Config, keys: list[str], radius_km: float = 3.0) -> None:
    res = {k: diagnose_track(cfg, k) for k in keys}
    suggest_reference(cfg, res, radius_km)


# =========================================================================== tcoh-stats
def _h5(path: Path, name: str | None = None):
    import h5py
    with h5py.File(path, "r") as f:
        if name and name in f:
            d = f[name][()]
        else:
            d = next(f[k][()] for k in f if isinstance(f[k], h5py.Dataset) and f[k].ndim == 2)
        return d, {k: _attr(f.attrs, k) for k in f.attrs}


def _pixel_xy(a: dict, shape):
    f = lambda k: float(a[k])
    x = f("X_FIRST") + (np.arange(shape[1]) + 0.5) * f("X_STEP")
    y = f("Y_FIRST") + (np.arange(shape[0]) + 0.5) * f("Y_STEP")
    return np.meshgrid(x, y)


def _epsg(a: dict) -> int | None:
    from .products import _projected_epsg
    return _projected_epsg(a)


def network_of(workdir: Path):
    import h5py
    with h5py.File(workdir / "inputs" / "ifgramStack.h5", "r") as f:
        d12 = [tuple(x.decode() for x in r) for r in f["date"][()]]
        keep = f["dropIfgram"][()] if "dropIfgram" in f else np.ones(len(d12), bool)
    pairs = [p for p, k in zip(d12, keep) if k]
    dates = sorted({d for p in pairs for d in p})
    return pairs, dates


def tcoh_stats(cfg: Config, key: str, workdir: Path | None = None, label: str = "main",
               nsim: int = 20000) -> dict:
    from . import noise
    wd = workdir or cfg.hyp3_mintpy_dir(key)
    f = wd / "temporalCoherence.h5"
    if not f.is_file():
        raise StepError(f"{f} not found: run hyp3-mintpy (or masktest) first")
    tc, a = _h5(f, "temporalCoherence")
    tc = tc.astype(float)
    nin = None
    if (wd / "numInvIfgram.h5").is_file():
        nin, _ = _h5(wd / "numInvIfgram.h5")
    pairs, dates = network_of(wd)
    ry, rx = int(float(a.get("REF_Y", -1))), int(float(a.get("REF_X", -1)))
    valid = np.isfinite(tc) & (tc > 0)
    if 0 <= ry < tc.shape[0] and 0 <= rx < tc.shape[1]:
        valid[ry, rx] = False                        # the reference pixel is coherent by construction
    X, Y = _pixel_xy(a, tc.shape)
    epsg = _epsg(a)
    from pyproj import Transformer
    if epsg:
        to_ll = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
        lon, lat = to_ll.transform(X, Y)
    else:
        lon, lat = X, Y
    xm, ym = _metric(cfg).transform(lon, lat)
    v = tc[valid]
    if v.size == 0:
        raise StepError(f"{f}: temporal coherence is zero everywhere, so the MintPy inversion did not finish "
                        f"(interrupted run?). Move {wd} aside and run hyp3-mintpy again")
    s = {"track": key, "label": label, "workdir": str(wd), "pixels": int(valid.sum()),
         "interferograms": len(pairs), "dates": len(dates),
         "percentiles_50_90_99_999": [round(float(q), 3) for q in np.percentile(v, [50, 90, 99, 99.9])],
         "max": round(float(v.max()), 3),
         "count_ge": {str(t): int((v >= t).sum()) for t in THRESHOLDS}}
    if 0 <= ry < tc.shape[0] and 0 <= rx < tc.shape[1]:
        s["reference_lonlat"] = [round(float(lon[ry, rx]), 6), round(float(lat[ry, rx]), 6)]
        dist = np.hypot(xm - xm[ry, rx], ym - ym[ry, rx])
        for t in (0.55, 0.7):
            m = valid & (tc >= t)
            if m.any():
                s[f"ge{t}_distance_to_reference_m"] = {"median": round(float(np.median(dist[m]))),
                                                        "max": round(float(dist[m].max())),
                                                        "pct_within_1km": round(100 * float((dist[m] <= 1000).mean()), 1)}
    for name, ll in (("site", cfg.site_lonlat), ("sarscape_reference", _sar_ref(cfg, key))):
        if ll:
            cxy = _metric(cfg).transform(ll[0], ll[1])
            m = valid & (np.hypot(xm - cxy[0], ym - cxy[1]) <= 200)
            if m.any():
                s[f"{name}_200m"] = {"pixels": int(m.sum()), "median": _r(np.median(tc[m])), "max": _r(tc[m].max())}
    K = len(pairs)
    if nin is not None:
        used = nin[valid]
        s["ifgs_used_per_pixel_median"] = float(np.median(used))
        s["pct_pixels_using_ge50pct"] = round(100 * float((used >= 0.5 * K).mean()), 1)
        K = int(round(np.median(used)))
    if K >= len(pairs) - 1:
        g_amb = noise.full_network(pairs, dates, nsim=nsim, ambiguities=3)
        g_no = noise.full_network(pairs, dates, nsim=max(2000, nsim // 10), ambiguities=0)
        s["noise_null"] = {"K": len(pairs), "with_ambiguities": noise.summary(g_amb),
                           "without_ambiguities": noise.summary(g_no), "rayleigh_mean": round(noise.rayleigh_mean(len(pairs)), 3)}
    else:
        g_amb = noise.subset(pairs, dates, K, nsim=500, ambiguities=3)
        g_no = noise.subset(pairs, dates, K, nsim=500, ambiguities=0)
        s["noise_null"] = {"K": K, "with_ambiguities": noise.summary(g_amb), "without_ambiguities": noise.summary(g_no),
                           "note": f"pixels use a median {K} of {len(pairs)} pairs; {len(dates) - 1} unknown dates"}
    out = ddir(cfg) / f"tcoh_{key}_{label}.json"
    out.write_text(json.dumps(s, indent=1))
    p = s["percentiles_50_90_99_999"]
    nn = s["noise_null"]["with_ambiguities"]
    print(f"  {key}/{label}: {s['pixels']} pixels; temporal coherence median {p[0]}, 90th {p[1]}, 99th {p[2]}, "
          f"99.9th {p[3]}, max {s['max']}; >= 0.7: {s['count_ge']['0.7']}")
    print(f"  {'':{len(key) + len(label) + 1}}  noise null (K = {s['noise_null']['K']}): median {nn['median']}, "
          f"90th {nn['p90']}, 99th {nn['p99']}, 99.9th {nn['p999']}")
    return s


# =========================================================================== masktest
def masktest(cfg: Config, key: str, threshold: float, min_redundancy: float, variant: str = "no") -> dict:
    from .hyp3_run import mintpy_template
    src = cfg.hyp3_mintpy_dir(key)
    if not (src / "inputs" / "ifgramStack.h5").is_file():
        raise StepError(f"{src}/inputs/ifgramStack.h5 missing: run hyp3-mintpy first")
    label = f"mask{threshold:g}_red{min_redundancy:g}"
    wd = cfg.track_dir(key) / f"mintpy_masktest_{label}"
    (wd / "inputs").mkdir(parents=True, exist_ok=True)
    for fn in ("ifgramStack.h5", "geometryGeo.h5"):
        if (src / "inputs" / fn).is_file() and not (wd / "inputs" / fn).is_file():
            print(f"  copying {fn} ...")
            shutil.copy2(src / "inputs" / fn, wd / "inputs" / fn)
    tmpl = mintpy_template(cfg, key, variant, overrides={"maskDataset": "coherence", "maskThreshold": threshold,
                                                         "minRedundancy": min_redundancy}, path=wd / "masktest.cfg")
    log = cfg.track_dir(key) / "logs" / f"mintpy_masktest_{label}.log"
    print(f"  MintPy {key} mask test {label} (log: {log})")
    run([sys.executable, "-m", "mintpy.cli.smallbaselineApp", str(tmpl), "--dir", str(wd),
         "--start", "modify_network", "--end", "invert_network"], log, cwd=wd)
    return tcoh_stats(cfg, key, wd, label)


# =========================================================================== sarscape-stats
def _denominator(pct: np.ndarray) -> int | None:
    u = np.unique(np.round(pct[np.isfinite(pct)], 3))
    for n in range(10, 2001):
        if np.all(np.abs(np.round(u / 100 * n) * 100 / n - u) < 6e-4):
            return n
    return None


def _envi(path: Path):
    from .sites import _envi_header
    h = _envi_header(path.with_suffix(".hdr") if path.suffix != ".hdr" else path)
    dt = {4: np.float32, 5: np.float64}.get(h["data_type"], np.float32)
    a = np.fromfile(path, dtype=dt, count=h["samples"] * h["lines"])
    return a.byteswap() if h["byte_order"] == 1 else a


def sarscape_stats(cfg: Config) -> dict:
    import pyogrio
    from scipy.spatial import cKDTree
    tr = _metric(cfg)
    res = {}
    for key, shp in cfg.sarscape_products.items():
        if not shp.is_file():
            print(f"  {key}: {shp} not found")
            continue
        cols = [c for c in pyogrio.read_info(shp)["fields"] if not re.match(r"^D_\d{8}$", c)]
        fr = pyogrio.read_dataframe(shp, columns=cols)
        coh = pd.to_numeric(fr.get("coherence"), errors="coerce").to_numpy(float) if "coherence" in fr else None
        sc = fr["scatterer"].astype(str).to_numpy() if "scatterer" in fr else None
        r = {"file": str(shp), "points": int(len(fr))}
        if sc is not None:
            r["scatterer_counts"] = {k: int(v) for k, v in pd.Series(sc).value_counts().items()}
        if coh is not None:
            r["coherence_median"] = _r(np.nanmedian(coh))
            r["coherence_count_ge"] = {str(t): int((coh >= t).sum()) for t in (0.28, 0.4, 0.55, 0.75)}
            if sc is not None:
                r["coherence_median_by_type"] = {k: _r(np.nanmedian(coh[sc == k])) for k in np.unique(sc)}
        if "interfperc" in fr:
            ip = pd.to_numeric(fr["interfperc"], errors="coerce").to_numpy(float)
            r["interfperc_min_median"] = [_r(np.nanmin(ip)), _r(np.nanmedian(ip))]
            r["interfperc_inferred_network_size"] = _denominator(ip)
        if sc is not None and (sc == "PS").any() and "lon" in fr and "lat" in fr:
            x, y = tr.transform(fr["lon"].to_numpy(float)[sc == "PS"], fr["lat"].to_numpy(float)[sc == "PS"])
            from scipy.sparse.csgraph import connected_components
            t = cKDTree(np.c_[x, y])
            n, _ = connected_components(t.sparse_distance_matrix(t, 5.0), directed=False)
            r["ps_targets_within_5m"] = int(n)
        if key in cfg.tracks:
            cc = cfg.tracks[key].sarscape_dates.parent.parent / "inversion" / "cc"
            if cc.is_file() and cc.with_suffix(".hdr").is_file():
                a = _envi(cc)
                ok = np.isfinite(a) & (a > 0)
                r["inversion_cc"] = {"pixels": int(a.size), "valid": int(ok.sum()), "median": _r(np.median(a[ok])) if ok.any() else None,
                                     "count_ge": {str(t): int((a[ok] >= t).sum()) for t in (0.2, 0.3, 0.55, 0.75)}}
        res[key] = r
        print(f"  {key}: {r['points']} points {r.get('scatterer_counts', '')}; coherence median {r.get('coherence_median')}")
    (ddir(cfg) / "sarscape_stats.json").write_text(json.dumps(res, indent=1))
    return res


# =========================================================================== points
def points(cfg: Config, variant: str, min_tcoh: float | None = None) -> dict:
    import h5py
    import geopandas as gpd
    from . import products
    products.set_metric(cfg)
    thr = float(min_tcoh if min_tcoh is not None else cfg.export.get("min_tcoh", 0.7))
    cell = float(cfg.export.get("thin_cell_m", 30))
    out = cfg.points_dir(variant)
    out.mkdir(parents=True, exist_ok=True)
    summ = {}
    for key in cfg.tracks:
        g = cfg.geo_dir(key, variant)
        ts = g / "geo_timeseries.h5"
        if not ts.is_file():
            print(f"  {key}: {ts} missing (run hyp3-mintpy)")
            continue
        tc, a = _h5(g / "geo_temporalCoherence.h5", "temporalCoherence")
        vel, _ = _h5(g / "geo_velocity.h5", "velocity")
        try:
            hgt, _ = _h5(g / "geo_geometryRadar.h5", "height")
        except Exception:                               # noqa: BLE001
            hgt = np.full(tc.shape, np.nan)
        X, Y = _pixel_xy(a, tc.shape)
        epsg = _epsg(a)
        from pyproj import Transformer
        lon, lat = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True).transform(X, Y) if epsg else (X, Y)
        ry, rx = int(float(a.get("REF_Y", -1))), int(float(a.get("REF_X", -1)))
        sel = np.isfinite(tc) & (tc >= thr)
        if 0 <= ry < tc.shape[0] and 0 <= rx < tc.shape[1]:
            sel[ry, rx] = False
        ii, jj = np.nonzero(sel)
        if len(ii) == 0:
            print(f"  {key}: no pixel with temporal coherence >= {thr}")
            summ[key] = {"points": 0, "threshold": thr}
            continue
        keep = products.thin(lon[ii, jj], lat[ii, jj], tc[ii, jj], cell, int(cfg.export.get("max_points", 200000)))
        ii, jj = ii[keep], jj[keep]
        with h5py.File(ts, "r") as f:
            dates = [d.decode() for d in f["date"][()]]
            D = np.stack([f["timeseries"][k][ii, jj] for k in range(len(dates))], axis=1) * 1000.0
        D -= D[:, [0]]
        xm, ym = _metric(cfg).transform(lon[ii, jj], lat[ii, jj])
        dref = np.full(len(ii), np.nan)
        if 0 <= ry < tc.shape[0]:
            rxm, rym = _metric(cfg).transform(lon[ry, rx], lat[ry, rx])
            dref = np.hypot(xm - rxm, ym - rym)
        df = pd.DataFrame({"velocity": np.round(vel[ii, jj] * 1000, 3), "tcoh": np.round(tc[ii, jj], 3),
                           "height": np.round(hgt[ii, jj], 1), "dist_ref_m": np.round(dref, 0),
                           "lon": lon[ii, jj], "lat": lat[ii, jj]})
        for k, d in enumerate(dates):
            df[f"D_{d}"] = np.round(D[:, k], 2)
        gdf = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df.lon, df.lat), crs="EPSG:4326")
        f_out = out / f"os_points_{key}_tcoh{thr:g}.gpkg"
        gdf.to_file(f_out, driver="GPKG")
        summ[key] = {"points": int(len(df)), "threshold": thr, "file": str(f_out),
                     "median_dist_ref_m": round(float(np.nanmedian(dref))) if np.isfinite(dref).any() else None,
                     "pct_within_1km_of_ref": round(100 * float(np.mean(dref <= 1000)), 1),
                     "velocity_median_mm_yr": _r(np.median(df.velocity))}
        print(f"  {key}: {len(df)} points (tcoh >= {thr}, {cell:g} m cells) -> {f_out.name}; "
              f"{summ[key]['pct_within_1km_of_ref']} % within 1 km of the reference")
    (ddir(cfg) / f"points_{variant}_tcoh{thr:g}.json").write_text(json.dumps(summ, indent=1))
    return summ


# =========================================================================== report
def report(cfg: Config) -> Path:
    d = ddir(cfg)
    L = [f"# Open-source InSAR (ASF HyP3 + MintPy) - site {cfg.site_name}", "",
         f"Generated {datetime.now():%Y-%m-%d %H:%M} by kgproc from {cfg.path}", ""]
    L += ["## 1. Inputs", "", "| Track | Orbit / swath | SARscape dates | Dates with all bursts | Bursts | Pairs | Downloaded |",
          "|---|---|---|---|---|---|---|"]
    for key, t in cfg.tracks.items():
        b = cfg.hyp3_dir(key) / "bursts_summary.json"
        bs = json.loads(b.read_text()) if b.is_file() else {}
        pc = cfg.hyp3_dir(key) / "pairs.csv"
        npairs = max(len(pc.read_text().splitlines()) - 1, 0) if pc.is_file() else "-"
        dl = cfg.hyp3_dir(key) / "downloaded.json"
        ndl = len(json.loads(dl.read_text())) if dl.is_file() else 0
        L.append(f"| {key} | {t.relative_orbit} / IW{t.swath} | {bs.get('sarscape_dates', '-')} | "
                 f"{bs.get('dates_with_all_bursts', '-')} | {', '.join(bs.get('burst_ids', [])) or '-'} | {npairs} | {ndl} |")
    L += ["", f"Looks {cfg.hyp3.get('looks', '5x1')}; network: {cfg.hyp3.get('connections', 3)} nearest dates"
          f"{' + one ~1-year pair per date' if cfg.hyp3.get('annual_pairs', True) else ''}.", ""]
    L += ["## 2. Coherence of the interferograms (hyp3-diagnose)", "",
          "| Track | Ifgs | Pixels | Valid in all ifgs (%) | Conncomp > 0 per ifg, p5/p50/p95 (%) | Mean coh >= 0.4 / 0.5 / 0.6 (% px) | SARscape ref: mean coh, ifgs in conncomp |",
          "|---|---|---|---|---|---|---|"]
    for key in cfg.tracks:
        f = d / f"diagnose_{key}.json"
        if f.is_file():
            s = json.loads(f.read_text())
            pc = s["pct_window_mean_corr_ge"]
            sr = s.get("sarscape_reference", {})
            L.append(f"| {key} | {s['interferograms']} | {s['pixels']} | {s['pct_valid_in_all_ifgs']:.1f} | "
                     f"{' / '.join(str(v) for v in s['conncomp_pct_per_ifg_p5_p50_p95'])} | "
                     f"{pc['0.4']} / {pc['0.5']} / {pc['0.6']} | {sr.get('mean_corr', '-')}, {sr.get('ifgs_conncomp', '-')} |")
    f = d / "reference_suggestion.json"
    if f.is_file():
        s = json.loads(f.read_text())
        L += ["", f"Common MintPy reference: lat {s['lat']}, lon {s['lon']} (3x3 mean coherence {s['mean_corr_3x3']}; "
                  f"{s['distance_to_nearest_centre_m']} m from the nearest site/SARscape reference)."]
    L += ["", "## 3. Temporal coherence of the MintPy runs against the noise null", "",
          "Noise null: uniform phase with random 2-pi ambiguities propagated through the same network and least squares.", "",
          "| Track | Run | Pixels | Ifgs (median used) | Median / 90th / 99th / 99.9th | Max | >= 0.5 / 0.6 / 0.7 | Null median / 90th / 99th / 99.9th | >= 0.55 within 1 km of ref (%) |",
          "|---|---|---|---|---|---|---|---|---|"]
    for f in sorted(d.glob("tcoh_*.json")):
        s = json.loads(f.read_text())
        n = s["noise_null"]["with_ambiguities"]
        used = s.get("ifgs_used_per_pixel_median", s["interferograms"])
        dist = s.get("ge0.55_distance_to_reference_m", {})
        L.append(f"| {s['track']} | {s['label']} | {s['pixels']} | {s['interferograms']} ({used:g}) | "
                 f"{' / '.join(str(v) for v in s['percentiles_50_90_99_999'])} | {s['max']} | "
                 f"{s['count_ge']['0.5']} / {s['count_ge']['0.6']} / {s['count_ge']['0.7']} | "
                 f"{n['median']} / {n['p90']} / {n['p99']} / {n['p999']} | {dist.get('pct_within_1km', '-')} |")
    L += ["", "Reading: if the observed percentiles match the null, the time series is indistinguishable from noise. "
          "With per-pixel masking (masktest runs), the null approaches 1 when a pixel uses fewer interferograms than "
          "unknown dates; high temporal coherence is then not evidence of signal.", ""]
    f = d / "sarscape_stats.json"
    if f.is_file():
        L += ["## 4. SARscape products", "", "| Product | Points | Scatterers | Coherence median (by type) | >= 0.4 / 0.55 / 0.75 | Network size (interfperc) | PS targets (5 m) | Inversion cc: valid px, >= 0.55 |",
              "|---|---|---|---|---|---|---|---|"]
        for key, r in json.loads(f.read_text()).items():
            ge = r.get("coherence_count_ge", {})
            cc = r.get("inversion_cc", {})
            L.append(f"| {key} | {r['points']} | {r.get('scatterer_counts', '-')} | {r.get('coherence_median')} "
                     f"({r.get('coherence_median_by_type', '-')}) | {ge.get('0.4', '-')} / {ge.get('0.55', '-')} / {ge.get('0.75', '-')} | "
                     f"{r.get('interfperc_inferred_network_size', '-')} | {r.get('ps_targets_within_5m', '-')} | "
                     f"{cc.get('valid', '-')}, {cc.get('count_ge', {}).get('0.55', '-')} |")
        L.append("")
    pts = sorted(d.glob("points_*.json"))
    if pts:
        L += ["## 5. Open-source points", "", "| File | Track | Points | Threshold | Median distance to ref (m) | Within 1 km of ref (%) |", "|---|---|---|---|---|---|"]
        for f in pts:
            for key, r in json.loads(f.read_text()).items():
                L.append(f"| {f.stem} | {key} | {r['points']} | {r['threshold']} | {r.get('median_dist_ref_m', '-')} | {r.get('pct_within_1km_of_ref', '-')} |")
        L.append("")
    out = cfg.export_dir / f"report_{cfg.site_name}.md"
    out.write_text("\n".join(L), encoding="utf-8")
    print(f"  report: {out}")
    return out
