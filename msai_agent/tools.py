"""Deterministic scientific tools. The MCP server and the command line call these.

Every tool returns a JSON-safe dict with "status". Figures and tables are written under
work_root/outputs and reported as paths relative to work_root. No tool edits a source
product, issues a hazard verdict or creates a new decomposition.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import TOOL_API, plots
from .config import settings
from .data import CORRECTIONS, first_valid_zero, raw_stack, stack
from .screening import persistence, tables
from .sites import get as get_site, rate_with_interval, register, site_series, sites_containing, zone_table

MAX_RADIUS_M = 20_000
CAUTION_LOS = "Line-of-sight product: motion along the satellite look direction, not vertical or horizontal motion."
CAUTION_DERIVED = ("Derived component from the ascending + descending decomposition; it inherits the biases "
                   "of both stacks and ignores north-south motion.")
CAUTION_ONE_GEOMETRY = ("Only one viewing geometry is available for this site, so line-of-sight motion cannot be "
                        "separated into vertical and horizontal parts.")
CAUTION_SCREEN = ("Screening result only. Shared atmosphere, the reference point and elevation-correlated "
                  "delay can produce similar histories; no hazard or safety statement can be made from it.")


# =========================================================================== helpers
def _clean(value, key: str = ""):
    if isinstance(value, dict):
        return {k: _clean(v, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v, key) for v in value]
    if isinstance(value, Path):
        return settings().relative(value)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        v = float(value)
        if not math.isfinite(v):
            return None
        precise = "longitude" in key or "latitude" in key or key in ("lon", "lat", "lon_min", "lon_max", "lat_min", "lat_max")
        return round(v, 6 if precise else 3)
    if isinstance(value, (pd.Timestamp,)):
        return value.date().isoformat()
    return value


def _check(dataset: str, correction: str = "none"):
    s = settings()
    if dataset not in s.products:
        raise ValueError(f"Unknown dataset '{dataset}'. Known: {', '.join(s.products)}")
    if correction not in CORRECTIONS:
        raise ValueError(f"correction must be 'none' or 'elevation', not '{correction}'")


def _point(S, point_id) -> int:
    if isinstance(point_id, bool) or int(point_id) != point_id:
        raise ValueError("point_id must be an integer")
    pid = int(point_id)
    if not 0 <= pid < S.n:
        raise ValueError(f"point_id must be between 0 and {S.n - 1} for {S.key}")
    return pid


def _radius(radius_m) -> float:
    r = float(radius_m)
    if not 0 < r <= MAX_RADIUS_M:
        raise ValueError(f"radius_m must be in (0, {MAX_RADIUS_M}] m")
    return r


def _compass(dx: float, dy: float) -> str:
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int(((math.degrees(math.atan2(dx, dy)) + 360) % 360 + 22.5) // 45) % 8]


def _where(S, lon: float, lat: float) -> dict:
    """Position relative to the site reference point, and registered sites containing it."""
    from .data import to_metric
    site = settings().site
    x0, y0 = to_metric(site["reference_lon"], site["reference_lat"])
    x, y = to_metric(lon, lat)
    return {"distance_to_reference_m": float(np.hypot(x - x0, y - y0)),
            "direction_from_reference": _compass(x - x0, y - y0),
            "registered_sites": sites_containing(np.array([lon]), np.array([lat]))}


def _context(S) -> dict:
    p = S.product
    out = {"dataset": S.key, "label": p.label, "measurement": p.kind, "correction": S.correction,
           "caution": CAUTION_LOS if p.is_los else CAUTION_DERIVED}
    if p.method:
        out["method"] = p.method
    if p.is_los and not any(not q.is_los for q in settings().products.values()) \
            and len({q.geometry for q in settings().products.values() if q.geometry}) < 2:
        out["caution_geometry"] = CAUTION_ONE_GEOMETRY
    if S.correction == "elevation":
        out["correction_note"] = ("Elevation-correlated signal removed with the far-field kappa(t); "
                                  "genuine elevation-dependent motion would be removed too.")
    return out


def _fit(t, y):
    ok = np.isfinite(y)
    b = np.polyfit(t[ok], y[ok], 1)
    fit = np.polyval(b, t)
    res = np.where(ok, y - fit, np.nan)
    return float(b[0]), fit, res, float(np.sqrt(np.nanmean(res ** 2)))


def _folder(dataset: str, correction: str, kind: str) -> Path:
    folder = settings().output_dir / dataset / correction / kind
    settings().writable(folder / "placeholder")      # checks the folder rule and creates it
    return folder


LABEL = {"none": "raw", "elevation": "elevation-adjusted"}


def _span(S) -> dict:
    return {"observations": int(len(S.dates)), "first_date": S.dates[0].date().isoformat(),
            "last_date": S.dates[-1].date().isoformat()}


# =========================================================================== tools
def datasets() -> dict:
    s = settings()
    rows = []
    for key, p in s.products.items():
        row = {"dataset": key, "label": p.label, "measurement": p.kind, "file_found": p.path.is_file()}
        if p.path.is_file():
            S = raw_stack(key)
            row.update({"points": S.n, **_span(S), "notes": S.notes})
        rows.append(row)
    return _clean({"status": "success", "datasets": rows, "corrections": list(CORRECTIONS),
                   "registered_sites": [{"name": z["name"], "kind": z["kind"], "digitised": z["geometry"] is not None}
                                        for z in register()]})


def inspect(dataset: str) -> dict:
    _check(dataset)
    S = raw_stack(dataset)
    v = S.velocity
    sc = pd.Series(S.scatterer).value_counts().to_dict()
    return _clean({"status": "success", **_context(S), "label": S.product.label, "points": S.n, **_span(S),
                   "points_removed_by_mask": S.masked, "notes": S.notes,
                   "reported_velocity_mm_yr": {"median": np.nanmedian(v), "p05": np.nanpercentile(v, 5),
                                               "p95": np.nanpercentile(v, 95), "min": np.nanmin(v),
                                               "max": np.nanmax(v)},
                   "coherence_median": np.nanmedian(S.coherence),
                   "elevation_m": {"min": np.nanmin(S.h), "median": np.nanmedian(S.h), "max": np.nanmax(S.h)},
                   "extent": {"lon_min": S.lon.min(), "lon_max": S.lon.max(),
                              "lat_min": S.lat.min(), "lat_max": S.lat.max()},
                   "scatterer_types": {str(k): int(v) for k, v in sc.items()}})


def point(dataset: str, point_id: int, correction: str = "none") -> dict:
    _check(dataset, correction)
    S = stack(dataset, correction)
    pid = _point(S, point_id)
    y = S.D[pid]
    slope, fit, res, rmse = _fit(S.t, y)
    folder = _folder(dataset, correction, "points")
    csv = folder / f"point_{pid}.csv"
    pd.DataFrame({"date": S.dates.date, "displacement_mm": y, "linear_fit_mm": fit, "residual_mm": res}).to_csv(csv, index=False)
    png = plots.series(folder / f"point_{pid}.png", S.dates,
                       [{"y": y, "label": "Observed"}, {"y": fit, "label": "Linear fit", "style": "--"}],
                       f"{dataset} point {pid} ({LABEL[correction]})")
    j = int(np.nanargmax(np.abs(res)))
    raw, _ = tables(dataset, "none")
    adj, _ = tables(dataset, "elevation")
    return _clean({"status": "success", **_context(S), "point_id": pid,
                   "longitude": S.lon[pid], "latitude": S.lat[pid], "elevation_m": S.h[pid],
                   **_where(S, S.lon[pid], S.lat[pid]), **_span(S),
                   "fitted_velocity_mm_yr": slope, "residual_rmse_mm": rmse,
                   "largest_residual_mm": abs(res[j]), "largest_residual_date": S.dates[j].date().isoformat(),
                   "reported_velocity_mm_yr": S.velocity[pid], "coherence": S.coherence[pid],
                   "scatterer": S.scatterer[pid],
                   "cluster_raw": int(raw.cluster_id[pid]) if raw.cluster_id[pid] > 0 else None,
                   "cluster_after_elevation_adjustment": int(adj.cluster_id[pid]) if adj.cluster_id[pid] > 0 else None,
                   "csv": csv, "figure": png})


def _area(S, sel: np.ndarray, title: str, stem: str) -> dict:
    D = first_valid_zero(S.D[sel])
    med = np.nanmedian(D, axis=0)
    q25, q75 = np.nanpercentile(D, [25, 75], axis=0)
    window = np.nanmedian(first_valid_zero(S.D), axis=0)
    rate = rate_with_interval(S.t, med)
    rel = rate_with_interval(S.t, med - window)
    slope, fit, _, rmse = _fit(S.t, med)
    folder = _folder(S.key, S.correction, "areas")
    csv = folder / f"{stem}.csv"
    pd.DataFrame({"date": S.dates.date, "median_mm": med, "p25_mm": q25, "p75_mm": q75,
                  "window_median_mm": window, "median_minus_window_mm": med - window,
                  "points": np.isfinite(D).sum(axis=0)}).to_csv(csv, index=False)
    png = plots.series(folder / f"{stem}.png", S.dates,
                       [{"y": med, "label": "Area median"}, {"y": med - window, "label": "Area median minus window median", "style": "s-"},
                        {"y": fit, "label": "Linear fit to area median", "style": "--"}],
                       title, band=(q25, q75, "25th-75th percentile"))
    pts = pd.DataFrame({"point_id": np.flatnonzero(sel), "longitude": S.lon[sel], "latitude": S.lat[sel],
                        "elevation_m": S.h[sel], "reported_velocity": S.velocity[sel]})
    pts.to_csv(folder / f"{stem}_points.csv", index=False)
    series = [[d.date().isoformat(), round(float(v), 2)] for d, v in zip(S.dates, med) if np.isfinite(v)]
    return {"points": int(sel.sum()), **_span(S), "series": series,
            "elevation_m": {"min": np.nanmin(S.h[sel]), "median": np.nanmedian(S.h[sel]), "max": np.nanmax(S.h[sel])},
            "median_rate": rate, "rate_relative_to_window_median": rel,
            "linear_fit_rmse_mm": rmse, "csv": csv, "figure": png,
            "note": "A median over an area can mix structures that move differently; check the point map."}


def area(dataset: str, longitude: float, latitude: float, radius_m: float = 200.0, correction: str = "none") -> dict:
    _check(dataset, correction)
    lon, lat, r = float(longitude), float(latitude), _radius(radius_m)
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("Invalid longitude/latitude")
    S = stack(dataset, correction)
    sel = S.distance_to(lon, lat) <= r
    if sel.sum() == 0:
        return _clean({"status": "empty", **_context(S), "message": "No measurement points within this radius.",
                       **_where(S, lon, lat)})
    stem = f"area_{lon:.5f}_{lat:.5f}_r{int(r)}"
    out = _area(S, sel, f"{dataset} ({LABEL[correction]}): {int(sel.sum())} points within {int(r)} m of "
                           f"{lon:.5f}, {lat:.5f}", stem)
    return _clean({"status": "success", **_context(S), "longitude": lon, "latitude": lat, "radius_m": r,
                   **_where(S, lon, lat), **out})


def area_point(dataset: str, point_id: int, radius_m: float = 200.0, correction: str = "none") -> dict:
    _check(dataset, correction)
    S = stack(dataset, correction)
    pid = _point(S, point_id)
    result = area(dataset, float(S.lon[pid]), float(S.lat[pid]), radius_m, correction)
    result["centre_point_id"] = pid
    return result


def selection(dataset: str, geometry: dict, radius_m: float = 200.0, correction: str = "none") -> dict:
    """Points inside a drawn polygon, or within radius_m of a drawn point or line (GeoJSON, WGS84)."""
    import hashlib
    import shapely
    from .data import to_metric
    _check(dataset, correction)
    r = _radius(radius_m)
    g = shapely.geometry.shape(geometry)
    if g.is_empty or g.geom_type not in ("Point", "LineString", "Polygon"):
        raise ValueError("geometry must be a GeoJSON Point, LineString or Polygon")
    S = stack(dataset, correction)
    if g.geom_type == "Polygon":
        sel = shapely.contains_xy(g, S.lon, S.lat)
        how = "inside the drawn polygon"
    else:
        gm = shapely.transform(g, lambda c: np.column_stack(to_metric(c[:, 0], c[:, 1])))
        sel = shapely.contains_xy(gm.buffer(r), S.x, S.y)
        how = f"within {int(r)} m of the drawn {g.geom_type.lower()}"
    c = g.centroid
    if sel.sum() == 0:
        return _clean({"status": "empty", **_context(S), "selection": how, "points": 0,
                       "message": "No measurement points in the selected area for this product.",
                       **_where(S, c.x, c.y)})
    stem = "selection_" + hashlib.sha1(json.dumps(geometry, sort_keys=True).encode()).hexdigest()[:8] + f"_r{int(r)}"
    out = _area(S, sel, f"{dataset} ({LABEL[correction]}): {int(sel.sum())} points {how}", stem)
    raw_t, _ = tables(dataset, "none")
    adj_t, _ = tables(dataset, "elevation")
    ids = np.flatnonzero(sel)
    result = {"status": "success", **_context(S), "selection": how, "centroid_longitude": c.x,
              "centroid_latitude": c.y, **_where(S, c.x, c.y), **out,
              "clusters_raw_in_selection": sorted({int(v) for v in raw_t.cluster_id.to_numpy()[ids] if v > 0}),
              "clusters_adjusted_in_selection": sorted({int(v) for v in adj_t.cluster_id.to_numpy()[ids] if v > 0})}
    if correction == "none":
        A = stack(dataset, "elevation")
        result["median_rate_same_points_after_elevation_adjustment"] = rate_with_interval(
            A.t, np.nanmedian(first_valid_zero(A.D[ids]), axis=0))
    return _clean(result)


def site(dataset: str, site: str, correction: str = "none") -> dict:
    _check(dataset, correction)
    entry = get_site(site)
    r = site_series(dataset, entry["name"], correction)
    if r["status"] != "success":
        return _clean({**r, "dataset": dataset})
    S, m = r.pop("stack"), r.pop("mask")
    stem = "site_" + entry["name"].replace(" ", "_")
    out = _area(S, m, f"{dataset} ({LABEL[correction]}): {entry['label']} ({int(m.sum())} points)", stem)
    result = {"status": "success", **_context(S), "site": entry["name"], "label": entry["label"],
              "kind": entry["kind"], **out}
    if entry["kind"] == "zone" and entry["group"]:
        table, _ = zone_table(dataset, correction, entry["group"])
        row = table[table.zone == entry["name"]].iloc[0].to_dict()
        result["double_difference_vs_" + entry["group"]] = {k: row.get(k) for k in (
            "rate_mm_yr", "ci95_mm_yr", "annual_amplitude_mm", "lag1_autocorrelation", "last_value_mm", "points")}
    return _clean(result)


def zones(dataset: str, correction: str = "none") -> dict:
    _check(dataset, correction)
    group = settings().zones.get("group", "")
    table, series = zone_table(dataset, correction, group)
    folder = _folder(dataset, correction, "zones")
    csv = folder / f"{group}_double_differences.csv"
    table.to_csv(csv, index=False)
    series.to_csv(folder / f"{group}_double_difference_series.csv", index=False)
    S = stack(dataset, correction)
    lines = [{"y": series[z].to_numpy(), "label": z, "style": "o-"} for z in series.columns if z != "date"]
    png = plots.series(folder / f"{group}_double_differences.png", S.dates, lines,
                       f"{dataset}: zone median minus {group} median ({LABEL[correction]})")
    keep = ["zone", "label", "points", "rate_mm_yr", "ci95_mm_yr", "annual_amplitude_mm", "lag1_autocorrelation",
            "last_value_mm", "note"]
    return _clean({"status": "success", **_context(S), "group": group,
                   "zones": [{k: r.get(k) for k in keep if k in r} for r in table.to_dict("records")],
                   "csv": csv, "figure": png,
                   "method": "Zone median minus median of all zone points; rate with annual harmonic; 95% CI with AR(1) n_eff."})


def seasonal(dataset: str, point_id: int, correction: str = "none") -> dict:
    _check(dataset, correction)
    S = stack(dataset, correction)
    pid = _point(S, point_id)
    t, y = S.t, S.D[pid]
    ok = np.isfinite(y)
    if ok.sum() < 12 or np.ptp(t[ok]) < 2:
        return _clean({"status": "insufficient", **_context(S), "message": "Needs >= 12 observations over >= 2 years."})
    r = rate_with_interval(t, y)
    X = np.column_stack([np.ones(ok.sum()), t[ok], np.sin(2 * np.pi * t[ok]), np.cos(2 * np.pi * t[ok])])
    b = np.linalg.lstsq(X, y[ok], rcond=None)[0]
    peak = (math.atan2(b[2], b[3]) / (2 * np.pi)) % 1.0           # fraction of a year after the first date
    peak_day = (S.dates[0] + pd.Timedelta(days=peak * 365.25)).strftime("%d %b")
    return _clean({"status": "success", **_context(S), "point_id": pid, "trend_mm_yr": r["rate_mm_yr"],
                   "trend_ci95_mm_yr": r["ci95_mm_yr"], "annual_amplitude_mm": r["annual_amplitude_mm"],
                   "annual_peak_near": peak_day,
                   "model_rmse_mm": float(np.sqrt(np.mean((y[ok] - X @ b) ** 2))),
                   "caution": "An annual term can come from seasonal tropospheric delay, soil moisture or "
                              "thermal expansion as well as from ground motion."})


def changepoint(dataset: str, point_id: int, correction: str = "none", min_segment: int = 10) -> dict:
    _check(dataset, correction)
    S = stack(dataset, correction)
    pid = _point(S, point_id)
    ok = np.isfinite(S.D[pid])
    t, y, d = S.t[ok], S.D[pid][ok], S.dates[ok]
    n = len(t)
    if n < 2 * min_segment + 1:
        return _clean({"status": "insufficient", **_context(S), "message": "Not enough observations for two segments."})
    X0 = np.column_stack([np.ones(n), t])
    rss0 = max(float(np.sum((y - X0 @ np.linalg.lstsq(X0, y, rcond=None)[0]) ** 2)), 1e-12)
    best = None
    for i in range(min_segment, n - min_segment):
        X = np.column_stack([np.ones(n), t, np.maximum(0, t - t[i])])
        b = np.linalg.lstsq(X, y, rcond=None)[0]
        rss = max(float(np.sum((y - X @ b) ** 2)), 1e-12)
        if best is None or rss < best[0]:
            best = (rss, i, b)
    rss, i, b = best
    bic0 = n * np.log(rss0 / n) + 2 * np.log(n)
    bic1 = n * np.log(rss / n) + 4 * np.log(n)
    return _clean({"status": "success", **_context(S), "point_id": pid, "candidate_break_date": d[i].date().isoformat(),
                   "rate_before_mm_yr": b[1], "rate_after_mm_yr": b[1] + b[2],
                   "bic_single_line": bic0, "bic_two_segments": bic1, "bic_improvement": bic0 - bic1,
                   "caution": "Exploratory: the break date is searched, so the BIC penalty is approximate; "
                              "no significance test or cause is established."})


def clusters(dataset: str, correction: str = "none", max_rows: int = 15) -> dict:
    _check(dataset, correction)
    table, summary = tables(dataset, correction)
    S = stack(dataset, correction)
    folder = _folder(dataset, correction, "clusters")
    csv = folder / "cluster_summary.csv"
    summary.to_csv(csv, index=False)
    table.to_csv(folder / "cluster_points.csv", index=False)
    ref = (settings().site["reference_lon"], settings().site["reference_lat"])
    png = plots.cluster_map(folder / "cluster_map.png", S.lon, S.lat, table.cluster_id.to_numpy(),
                            table.velocity.to_numpy(float), f"{dataset}: candidate clusters ({LABEL[correction]})", ref)
    near = summary.sort_values("min_distance_to_reference_m").head(int(max_rows))
    cols = ["cluster_id", "point_count", "median_velocity", "direction", "min_distance_to_reference_m",
            "elevation_median_m", "sites"]
    result = {"status": "success", **_context(S), "screened_points": int(table.candidate.sum()),
              "clusters": int(len(summary)), "cluster_points": int((table.cluster_id > 0).sum()),
              "positive_clusters": int((summary.median_velocity > 0).sum()) if len(summary) else 0,
              "negative_clusters": int((summary.median_velocity < 0).sum()) if len(summary) else 0,
              f"nearest_{len(near)}_clusters_to_reference": near[cols].to_dict("records") if len(near) else [],
              "persistence_after_elevation_adjustment": persistence(dataset),
              "thresholds": settings().screening, "csv": csv, "figure": png, "caution_screening": CAUTION_SCREEN}
    return _clean(result)


def cluster_lookup(dataset: str, point_id: int, correction: str = "none") -> dict:
    _check(dataset, correction)
    table, summary = tables(dataset, correction)
    S = stack(dataset, correction)
    pid = _point(S, point_id)
    row = table.iloc[pid]
    cid = int(row.cluster_id)
    out = {"status": "success", **_context(S), "point_id": pid, "cluster_id": cid if cid > 0 else None,
           "point_passed_screening": bool(row.candidate), "point_longitude": row.longitude,
           "point_latitude": row.latitude, "point_fitted_velocity_mm_yr": row.velocity,
           "point_median_detrended_correlation": row.median_detrended_correlation,
           "point_neighbour_count": int(row.neighbour_count),
           "note_scope": "All values above starting with 'point_' describe this single point, not its cluster."}
    if cid > 0:
        out["cluster_point_count"] = int(summary.loc[summary.cluster_id == cid, "point_count"].iloc[0])
    else:
        out["note"] = "Not in a retained candidate cluster. This is not evidence that the ground is stable."
    return _clean(out)


def cluster_series(dataset: str, cluster_id: int, correction: str = "none") -> dict:
    _check(dataset, correction)
    table, summary = tables(dataset, correction)
    if isinstance(cluster_id, bool) or int(cluster_id) != cluster_id or int(cluster_id) < 1:
        raise ValueError("cluster_id must be a positive integer")
    cid = int(cluster_id)
    ids = table.point_id[table.cluster_id == cid].to_numpy()
    if len(ids) == 0:
        return _clean({"status": "error", "message": f"Cluster {cid} does not exist in {dataset} ({correction})."})
    S = stack(dataset, correction)
    D = first_valid_zero(S.D[ids])
    med = np.nanmedian(D, axis=0)
    q25, q75 = np.nanpercentile(D, [25, 75], axis=0)
    slope, fit, _, rmse = _fit(S.t, med)
    folder = _folder(dataset, correction, "clusters")
    csv = folder / f"cluster_{cid}_series.csv"
    pd.DataFrame({"date": S.dates.date, "median_mm": med, "p25_mm": q25, "p75_mm": q75, "linear_fit_mm": fit,
                  "points": np.isfinite(D).sum(axis=0)}).to_csv(csv, index=False)
    png = plots.series(folder / f"cluster_{cid}_series.png", S.dates,
                       [{"y": med, "label": "Cluster median"}, {"y": fit, "label": "Linear fit", "style": "--"}],
                       f"{dataset} cluster {cid}: {len(ids)} points ({LABEL[correction]})",
                       band=(q25, q75, "25th-75th percentile"))
    row = summary[summary.cluster_id == cid].iloc[0]
    lon, lat = float(row.longitude), float(row.latitude)
    out = {"status": "success", **_context(S), "cluster_id": cid, "point_count": int(len(ids)),
           "centroid_longitude": lon, "centroid_latitude": lat, **_where(S, lon, lat),
           "registered_sites": [x for x in str(row.sites).split("; ") if x and x != "nan"],
           "elevation_m": {"min": row.elevation_min_m, "median": row.elevation_median_m, "max": row.elevation_max_m},
           **_span(S), "median_rate": rate_with_interval(S.t, med), "linear_fit_rmse_mm": rmse,
           "csv": csv, "figure": png, "caution_screening": CAUTION_SCREEN}
    if correction == "none":
        adj, _ = tables(dataset, "elevation")
        kept = adj.cluster_id.to_numpy()[ids] > 0
        A = stack(dataset, "elevation")
        adj_rate = rate_with_interval(A.t, np.nanmedian(first_valid_zero(A.D[ids]), axis=0))
        out["share_still_clustered_after_elevation_adjustment"] = float(kept.mean())
        out["median_rate_same_points_after_elevation_adjustment"] = adj_rate
        out["interpretation_hint"] = (
            "Compare median_rate with the adjusted rate of the same points. The difference is the part that "
            "scales with elevation across the window; a cluster that no longer passes screening has its rate "
            f"reduced below the {settings().screening['min_abs_velocity']} mm/yr threshold or its coherence "
            "with neighbours lost. It does not prove that all of its motion is an artefact.")
    return _clean(out)


def elevation_check(dataset: str) -> dict:
    _check(dataset)
    from .elevation import adjusted_stack, kappa, summary
    from .screening import line_fits
    res = summary(dataset)
    S, A, k = raw_stack(dataset), adjusted_stack(dataset), kappa(dataset)
    folder = _folder(dataset, "elevation", "check")
    csv = folder / "kappa_per_acquisition.csv"
    k.to_frame().to_csv(csv)
    png = plots.elevation_panels(folder / "elevation_check.png", S.h, line_fits(S)[0].velocity.to_numpy(float),
                                 line_fits(A)[0].velocity.to_numpy(float), S.dates, k.to_numpy(float),
                                 f"{dataset}: velocity against elevation, before and after adjustment")
    return _clean({"status": "success", **_context(S), "correction": "raw and elevation-adjusted compared",
                   **res, "csv": csv, "figure": png,
                   "caution": "Diagnostic only: removes any signal that scales with elevation, including real "
                              "elevation-dependent motion. Compare with GACOS or ERA5 delay."})


# =========================================================================== registry
TOOLS = {
    "datasets": datasets, "inspect": inspect, "point": point, "area": area, "area_point": area_point,
    "selection": selection, "site": site, "zones": zones, "seasonal": seasonal, "changepoint": changepoint, "clusters": clusters,
    "cluster_lookup": cluster_lookup, "cluster_series": cluster_series, "elevation_check": elevation_check,
}


def run(action: str, dataset: str | None = None, **params) -> dict:
    """Run one tool and always return a dict (errors become status='error')."""
    if action not in TOOLS:
        return {"status": "error", "message": f"Unknown action '{action}'"}
    try:
        if action == "datasets":
            return TOOLS[action]()
        return TOOLS[action](dataset, **params)
    except Exception as exc:  # report, do not crash the agent
        return {"status": "error", "message": str(exc), "type": type(exc).__name__}


def status() -> dict:
    s = settings()
    return {"status": "success", "tool_api": TOOL_API, "tools": sorted(TOOLS), "site": s.site_key,
            "datasets": {k: p.path.is_file() for k, p in s.products.items()},
            "sites_file": s.sites_file.name, "work_root": str(s.work_root)}
