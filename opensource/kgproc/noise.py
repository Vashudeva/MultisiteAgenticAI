"""Noise nulls for temporal coherence (what pure phase noise gives in a given network).

Uniformly distributed phase, optionally with random integer 2*pi ambiguities (what unwrapping
pure noise produces), is inverted with the same small-baseline least squares as MintPy
(unweighted, minimum norm) and the temporal coherence
    gamma = | 1/K sum_k exp(i (dphi_k - a_k^T phi_hat)) |
is computed over the K interferograms used. Residuals depend only on the column space of the
design matrix, so the minimum-norm convention (phase or velocity) does not change gamma.
For independent uniform residuals gamma has mean ~ sqrt(pi)/(2 sqrt(K)).
"""
from __future__ import annotations

import numpy as np


def design(pairs: list[tuple[str, str]], dates: list[str]) -> np.ndarray:
    idx = {d: i for i, d in enumerate(dates)}
    A = np.zeros((len(pairs), len(dates) - 1))
    for r, (a, b) in enumerate(pairs):
        if idx[b] > 0:
            A[r, idx[b] - 1] += 1
        if idx[a] > 0:
            A[r, idx[a] - 1] -= 1
    return A


def _tcoh(A: np.ndarray, phi: np.ndarray) -> np.ndarray:
    x = np.linalg.pinv(A) @ phi
    return np.abs(np.exp(1j * (phi - A @ x)).mean(axis=0))


def full_network(pairs, dates, nsim: int = 20000, ambiguities: int = 3, seed: int = 11) -> np.ndarray:
    """Temporal coherence of noise when every pixel uses all pairs."""
    rng = np.random.default_rng(seed)
    A = design(pairs, dates)
    out = []
    for k in range(0, nsim, 5000):
        n = min(5000, nsim - k)
        ph = rng.uniform(-np.pi, np.pi, (len(pairs), n))
        if ambiguities:
            ph += 2 * np.pi * rng.integers(-ambiguities, ambiguities + 1, ph.shape)
        out.append(_tcoh(A, ph))
    return np.concatenate(out)


def subset(pairs, dates, k: int, nsim: int = 500, ambiguities: int = 3, seed: int = 3) -> np.ndarray:
    """Temporal coherence of noise when a pixel uses only k randomly chosen pairs
    (per-pixel coherence masking with minRedundancy 0)."""
    rng = np.random.default_rng(seed)
    A = design(pairs, dates)
    k = int(min(max(k, 1), len(pairs)))
    g = np.empty(nsim)
    for s in range(nsim):
        idx = rng.choice(len(pairs), k, replace=False)
        ph = rng.uniform(-np.pi, np.pi, k)
        if ambiguities:
            ph += 2 * np.pi * rng.integers(-ambiguities, ambiguities + 1, k)
        g[s] = _tcoh(A[idx], ph[:, None])[0]
    return g


def summary(g: np.ndarray) -> dict:
    q = np.percentile(g, [50, 90, 99, 99.9])
    return {"median": round(float(q[0]), 3), "p90": round(float(q[1]), 3), "p99": round(float(q[2]), 3),
            "p999": round(float(q[3]), 3), "max": round(float(g.max()), 3), "n": int(len(g))}


def rayleigh_mean(k: int) -> float:
    return float(np.sqrt(np.pi) / (2 * np.sqrt(k)))
