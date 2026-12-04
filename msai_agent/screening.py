"""Point metrics and candidate-cluster screening (manuscript Sect. 2.1).

For every point: linear velocity and residual RMSE of its own time series, the median
velocity of neighbours within 100 m, and the median correlation of its detrended series
with those neighbours. Points passing all thresholds are linked into clusters when they
lie within 100 m, move in the same direction and differ by at most 3 mm/yr.
Clusters are screening products, not hazard classifications.
"""
from __future__ import annotations

import json
import warnings

import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .config import settings
from .data import Stack, fingerprint, first_valid_zero, stack


# --------------------------------------------------------------------------- per point
def line_fits(S: Stack) -> tuple[pd.DataFrame, np.ndarray]:
    """Least-squares line per point. Returns the table and the residual matrix."""
    t, D = S.t, S.D
    n, m = D.shape
    vel = np.full(n, np.nan)
    icp = np.full(n, np.nan)
    resid = np.full_like(D, np.nan)
    complete = np.isfinite(D).all(axis=1)
    if complete.any():
        A = np.column_stack([t, np.ones(m)])
        coef = np.linalg.lstsq(A, D[complete].T, rcond=None)[0]
        vel[complete], icp[complete] = coef[0], coef[1]
        resid[complete] = D[complete] - (np.outer(coef[0], t) + coef[1][:, None])
    for i in np.flatnonzero(~complete):
        good = np.isfinite(D[i])
        if good.sum() >= 3 and np.ptp(t[good]) > 0:
            b = np.polyfit(t[good], D[i, good], 1)
            vel[i], icp[i] = b
            resid[i, good] = D[i, good] - np.polyval(b, t[good])
    nobs = np.isfinite(D).sum(axis=1)
    with np.errstate(invalid="ignore"):
        rmse = np.sqrt(np.nanmean(resid ** 2, axis=1))
    absr = np.where(np.isfinite(resid), np.abs(resid), -1.0)
    jmax = absr.argmax(axis=1)
    table = pd.DataFrame({
        "point_id": np.arange(n),
        "longitude": S.lon, "latitude": S.lat, "elevation_m": S.h,
        "distance_to_reference_m": S.distance_to_reference(),
        "scatterer": S.scatterer, "coherence": S.coherence,
        "reported_velocity": S.velocity,
        "velocity": vel, "residual_rmse": rmse,
        "max_abs_residual": np.where(nobs >= 3, absr[np.arange(n), jmax], np.nan),
        "max_residual_date": [S.dates[j].date().isoformat() for j in jmax],
        "observations": nobs,
    })
    table.loc[nobs < 3, ["velocity", "residual_rmse"]] = np.nan
    return table, resid


def nearest_neighbours(S: Stack, radius: float, k: int) -> np.ndarray:
    """Indices of the k nearest neighbours within radius (n x k, -1 where there is none; self excluded)."""
    dist, idx = cKDTree(S.xy).query(S.xy, k=k + 1, distance_upper_bound=radius)
    idx = np.where(np.isfinite(dist), idx, -1)[:, 1:]
    own = idx == np.arange(S.n)[:, None]           # duplicates of the same position can come first
    return np.where(own, -1, idx)


def neighbour_velocity(S: Stack, vel: np.ndarray, radius: float, minimum: int, k: int = 0) -> pd.DataFrame:
    if k:                                           # large products: k nearest neighbours only (vectorised)
        nb = nearest_neighbours(S, radius, k)
        V = np.where(nb >= 0, vel[np.clip(nb, 0, None)], np.nan)
        count = np.isfinite(V).sum(axis=1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            med, std = np.nanmedian(V, axis=1), np.nanstd(V, axis=1)
        med[count < minimum], std[count < minimum] = np.nan, np.nan
        return pd.DataFrame({"neighbour_count": count, "local_median_velocity": med,
                             "local_velocity_std": std, "velocity_difference_local": vel - med})
    tree = cKDTree(S.xy)
    count, med, std = (np.zeros(S.n, int), np.full(S.n, np.nan), np.full(S.n, np.nan))
    for i, nb in enumerate(tree.query_ball_point(S.xy, radius)):
        nb = [j for j in nb if j != i and np.isfinite(vel[j])]
        count[i] = len(nb)
        if len(nb) >= minimum:
            med[i] = np.median(vel[nb])
            std[i] = np.std(vel[nb])
    return pd.DataFrame({"neighbour_count": count, "local_median_velocity": med,
                         "local_velocity_std": std, "velocity_difference_local": vel - med})


def _pair_correlation(A: np.ndarray, i: np.ndarray, j: np.ndarray, minimum: int = 5) -> np.ndarray:
    """Pearson correlation of rows i and j of A (pairwise-complete, NaN when undefined)."""
    out = np.full(len(i), np.nan)
    complete = np.isfinite(A).all(axis=1)
    m = A.shape[1]
    if m >= minimum and complete.any():
        Z = np.full_like(A, np.nan)
        mu = A[complete].mean(axis=1, keepdims=True)
        sd = A[complete].std(axis=1, keepdims=True)
        with np.errstate(invalid="ignore", divide="ignore"):
            Z[complete] = np.where(sd > 1e-12, (A[complete] - mu) / sd, np.nan)
        both = complete[i] & complete[j]
        idx = np.flatnonzero(both)
        for k in range(0, len(idx), 50_000):
            s = idx[k:k + 50_000]
            out[s] = np.einsum("ij,ij->i", Z[i[s]], Z[j[s]]) / m
    for k in np.flatnonzero(~(complete[i] & complete[j])):
        a, b = A[i[k]], A[j[k]]
        good = np.isfinite(a) & np.isfinite(b)
        if good.sum() >= minimum and np.std(a[good]) > 1e-12 and np.std(b[good]) > 1e-12:
            out[k] = np.corrcoef(a[good], b[good])[0, 1]
    return np.clip(out, -1.0, 1.0)


def neighbour_correlation(S: Stack, resid: np.ndarray, radius: float, minimum: int, k: int = 0) -> pd.DataFrame:
    """Median correlation with neighbours, for detrended and for raw (re-zeroed) series.

    k = 0: every neighbour within radius (as in the Kali Gandaki manuscript); k > 0: the k nearest
    neighbours within radius, which bounds memory for products with 100,000+ points.
    """
    if k:
        nb = nearest_neighbours(S, radius, k)
        rows = np.repeat(np.arange(S.n), nb.shape[1]).reshape(nb.shape)
        valid = nb >= 0
        i, j = rows[valid], nb[valid]
        counts = valid.sum(axis=1)
        out = {"neighbour_points": counts}
        for name, A in (("median_detrended_correlation", resid),
                        ("median_raw_correlation", first_valid_zero(S.D))):
            C = np.full(nb.shape, np.nan)
            C[valid] = _pair_correlation(A, i, j)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                med = np.nanmedian(C, axis=1)
            med[counts < minimum] = np.nan
            out[name] = med
        return pd.DataFrame(out)
    pairs = cKDTree(S.xy).query_pairs(radius, output_type="ndarray")
    i, j = pairs[:, 0], pairs[:, 1]
    counts = np.bincount(np.concatenate([i, j]), minlength=S.n)
    out = {"neighbour_points": counts}
    for name, A in (("median_detrended_correlation", resid),
                    ("median_raw_correlation", first_valid_zero(S.D))):
        c = _pair_correlation(A, i, j)
        frame = pd.DataFrame({"p": np.concatenate([i, j]), "c": np.concatenate([c, c])})
        med = frame.groupby("p")["c"].median().reindex(range(S.n)).to_numpy(float, copy=True)
        med[counts < minimum] = np.nan
        out[name] = med
    return pd.DataFrame(out)


# --------------------------------------------------------------------------- clusters
def link_clusters(table: pd.DataFrame, S: Stack, p: dict) -> np.ndarray:
    """Cluster ID per point (-1 = not in a retained cluster)."""
    cand = np.flatnonzero(table["candidate"].to_numpy())
    labels_out = np.full(len(table), -1)
    if len(cand) == 0:
        return labels_out
    vel = table["velocity"].to_numpy(float)[cand]
    pairs = cKDTree(S.xy[cand]).query_pairs(p["cluster_link_m"], output_type="ndarray")
    if len(pairs):
        a, b = pairs[:, 0], pairs[:, 1]
        ok = (vel[a] * vel[b] > 0) & (np.abs(vel[a] - vel[b]) <= p["max_local_difference"])
        a, b = a[ok], b[ok]
    else:
        a = b = np.array([], int)
    k = len(cand)
    rows = np.concatenate([np.arange(k), a, b])
    cols = np.concatenate([np.arange(k), b, a])
    graph = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(k, k)).tocsr()
    _, lab = connected_components(graph, directed=False)
    sizes = np.bincount(lab)
    keep = [g for g in range(len(sizes)) if sizes[g] >= p["min_cluster_size"]]
    mapping = {g: c + 1 for c, g in enumerate(keep)}
    labels_out[cand] = [mapping.get(g, -1) for g in lab]
    return labels_out


def _sites_of(lon: np.ndarray, lat: np.ndarray) -> str:
    from .sites import sites_containing
    return "; ".join(sites_containing(lon, lat))


def summarise_clusters(table: pd.DataFrame) -> pd.DataFrame:
    sel = table[table.cluster_id > 0]
    if sel.empty:
        return pd.DataFrame(columns=["cluster_id", "point_count"])
    g = sel.groupby("cluster_id")
    out = g.agg(point_count=("point_id", "size"), longitude=("longitude", "mean"),
                latitude=("latitude", "mean"), median_velocity=("velocity", "median"),
                median_detrended_correlation=("median_detrended_correlation", "median"),
                median_residual_rmse=("residual_rmse", "median"),
                elevation_min_m=("elevation_m", "min"), elevation_median_m=("elevation_m", "median"),
                elevation_max_m=("elevation_m", "max"),
                min_distance_to_reference_m=("distance_to_reference_m", "min")).reset_index()
    out["direction"] = np.where(out.median_velocity > 0, "positive", "negative")
    out["sites"] = [_sites_of(grp.longitude.to_numpy(), grp.latitude.to_numpy()) for _, grp in g]
    return out


# --------------------------------------------------------------------------- build / cache
def build(key: str, correction: str = "none", force: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    s = settings()
    p = s.screening
    folder = s.cache_dir / key / correction
    meta_file, points_file, summary_file = folder / "meta.json", folder / "points.csv", folder / "clusters.csv"
    fp = fingerprint(key, "screening", *(("elevation_check",) if correction == "elevation" else ()))
    if not force and meta_file.is_file() and points_file.is_file() and summary_file.is_file():
        if json.loads(meta_file.read_text()).get("fingerprint") == fp:
            return pd.read_csv(points_file), pd.read_csv(summary_file)

    S = stack(key, correction)
    table, resid = line_fits(S)
    k = int(p.get("max_neighbours", 0) or 0)
    nb = neighbour_velocity(S, table.velocity.to_numpy(float), p["neighbour_radius_m"], p["min_neighbours"], k)
    co = neighbour_correlation(S, resid, p["neighbour_radius_m"], p["min_neighbours"], k)
    table = pd.concat([table, nb, co[["median_detrended_correlation", "median_raw_correlation"]]], axis=1)
    table["candidate"] = (
        (table.velocity.abs() >= p["min_abs_velocity"])
        & (table.median_detrended_correlation >= p["min_detrended_corr"])
        & (table.velocity_difference_local.abs() <= p["max_local_difference"])
        & (table.residual_rmse <= p["max_residual_rmse"])
        & (table.neighbour_count >= p["min_neighbours"])
    )
    table["cluster_id"] = link_clusters(table, S, p)
    summary = summarise_clusters(table)
    table.to_csv(s.writable(points_file), index=False)
    summary.to_csv(s.writable(summary_file), index=False)
    s.writable(meta_file).write_text(json.dumps({"fingerprint": fp, "points": int(S.n),
                                                 "notes": S.notes}, indent=1))
    return table, summary


def tables(key: str, correction: str = "none") -> tuple[pd.DataFrame, pd.DataFrame]:
    return build(key, correction, force=False)


def persistence(key: str) -> dict:
    """How many raw cluster points remain in a cluster after the elevation adjustment."""
    raw, raw_sum = tables(key, "none")
    adj, adj_sum = tables(key, "elevation")
    r = set(raw.point_id[raw.cluster_id > 0])
    a = set(adj.point_id[adj.cluster_id > 0])
    radius = settings().reference_radius_m
    near = set(raw.point_id[raw.distance_to_reference_m <= radius])
    return {
        "clusters_raw": int(len(raw_sum)), "cluster_points_raw": len(r),
        "clusters_adjusted": int(len(adj_sum)), "cluster_points_adjusted": len(a),
        "share_of_raw_points_retained": len(r & a) / len(r) if r else None,
        f"cluster_points_within_{int(radius)}m_raw": len(r & near),
        f"cluster_points_within_{int(radius)}m_adjusted": len(a & near),
    }
