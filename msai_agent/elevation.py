"""Displacement-elevation check (manuscript Sect. 2.5.1, Eqs. 6-9).

For each acquisition the gradient kappa(t) of displacement with elevation is estimated
with the Theil-Sen estimator on far-field points (> far_field_m from the reference,
fixed random sample). The adjusted displacement is d_i(t) - kappa(t) (h_i - median h),
re-zeroed at the first date. The check is diagnostic: it can also remove genuine
elevation-dependent motion and does not replace a tropospheric correction (GACOS, ERA5).
"""
from __future__ import annotations

import json
from functools import lru_cache

import numpy as np
import pandas as pd
from scipy import stats

from .config import settings
from .data import Stack, fingerprint, raw_stack


def _relative_height_km(S: Stack) -> np.ndarray:
    return (S.h - np.nanmedian(S.h)) / 1000.0


def far_field_sample(S: Stack) -> np.ndarray:
    e = settings().elevation
    hc = _relative_height_km(S)
    far = np.flatnonzero((S.distance_to_reference() > e["far_field_m"]) & np.isfinite(hc))
    rng = np.random.default_rng(e["seed"])
    return rng.choice(far, min(e["sample_points"], len(far)), replace=False)


def theil_sen_columns(Y: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Theil-Sen slope of every column of Y against x (same result as scipy.stats.theilslopes).

    The pairs (i < j, x_i != x_j) are formed once and reused for every acquisition.
    """
    i, j = np.triu_indices(len(x), 1)
    dx = x[j] - x[i]
    keep = dx != 0
    i, j, dx = i[keep].astype(np.int32), j[keep].astype(np.int32), dx[keep]
    out = np.full(Y.shape[1], np.nan)
    for c in range(Y.shape[1]):
        y = Y[:, c]
        if np.isfinite(y).all():
            out[c] = np.median((y[j] - y[i]) / dx)
        else:
            ok = np.isfinite(y)
            if ok.sum() >= 10:
                out[c] = stats.theilslopes(y[ok], x[ok])[0]
    return out


@lru_cache(maxsize=8)
def kappa(key: str) -> pd.Series:
    """kappa(t) in mm per km of elevation, one value per acquisition (cached)."""
    s = settings()
    file = s.cache_dir / key / "elevation" / "kappa.csv"
    meta = file.with_name("meta.json")
    fp = fingerprint(key, "elevation_check")
    if file.is_file() and meta.is_file() and json.loads(meta.read_text()).get("fingerprint") == fp:
        k = pd.read_csv(file, index_col=0, parse_dates=True)["kappa_mm_per_km"]
        return k
    S = raw_stack(key)
    hc = _relative_height_km(S)
    idx = far_field_sample(S)
    if len(idx) >= 30:
        values = theil_sen_columns(S.D[idx], hc[idx])
    else:                         # no elevation field or too few far-field points: no adjustment
        values = np.zeros(len(S.dates))
    k = pd.Series(values, index=S.dates, name="kappa_mm_per_km")
    k.index.name = "date"
    k.to_frame().to_csv(s.writable(file))
    s.writable(meta).write_text(json.dumps({"fingerprint": fp, "far_field_points": int(len(idx))}))
    return k


@lru_cache(maxsize=8)
def adjusted_stack(key: str) -> Stack:
    S = raw_stack(key)
    k = kappa(key).to_numpy(float)
    D = S.D - np.outer(_relative_height_km(S), k)
    D = D - D[:, [0]]
    decimals = settings().elevation.get("round_decimals")
    if decimals is not None:
        D = np.round(D, int(decimals))
    return S.with_matrix(D, "elevation")


def _harmonic(t: np.ndarray, y: np.ndarray) -> np.ndarray:
    X = np.column_stack([np.ones_like(t), t, np.sin(2 * np.pi * t), np.cos(2 * np.pi * t)])
    ok = np.isfinite(y)
    return np.linalg.lstsq(X[ok], y[ok], rcond=None)[0]


def summary(key: str) -> dict:
    """Numbers reported in the manuscript for one product (Fig. 5, Table 5)."""
    from .screening import line_fits, persistence
    S = raw_stack(key)
    A = adjusted_stack(key)
    k = kappa(key)
    idx = far_field_sample(S)
    hkm = S.h / 1000.0
    v_rep = S.velocity
    v_raw = line_fits(S)[0].velocity.to_numpy(float)
    v_adj = line_fits(A)[0].velocity.to_numpy(float)
    kc = _harmonic(S.t, k.to_numpy(float))
    radius = settings().reference_radius_m
    slug = settings().reference_slug
    near = S.distance_to_reference() <= radius

    def ts(v):
        ok = np.isfinite(v[idx]) & np.isfinite(hkm[idx])
        return float(stats.theilslopes(v[idx][ok], hkm[idx][ok])[0]) if ok.sum() >= 30 else None

    def rho(v):
        ok = np.isfinite(v) & np.isfinite(S.h)
        return float(stats.spearmanr(S.h[ok], v[ok])[0]) if ok.sum() >= 30 else None

    def anomaly(v):
        return float(np.nanmedian(v[near]) - np.nanmedian(v)) if near.any() else None

    out = {
        "dataset": key, "points": S.n, "far_field_points": int(len(idx)),
        "gradient_reported_velocity_mm_yr_per_km": ts(v_rep),
        "spearman_reported_velocity": rho(v_rep),
        "kappa_trend_mm_per_km_per_yr": float(kc[1]),
        "kappa_annual_amplitude_mm_per_km": float(np.hypot(kc[2], kc[3])),
        "kappa_last_mm_per_km": float(k.iloc[-1]),
        "spearman_fitted_velocity_raw": rho(v_raw),
        "spearman_fitted_velocity_adjusted": rho(v_adj),
        f"{slug}_points_within_{int(radius)}m": int(near.sum()),
        f"{slug}_median_elevation_m": float(np.nanmedian(S.h[near])) if near.any() and np.isfinite(S.h[near]).any() else None,
        f"{slug}_velocity_anomaly_raw_mm_yr": anomaly(v_raw),
        f"{slug}_velocity_anomaly_adjusted_mm_yr": anomaly(v_adj),
    }
    out.update(persistence(key))
    return out
