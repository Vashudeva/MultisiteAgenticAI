"""Figures written by the tools (PNG, inside work_root/outputs)."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from .config import settings  # noqa: E402

plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": 0.3, "figure.dpi": 100})


def series(path, dates, lines: list[dict], title: str, ylabel: str = "Displacement (mm)", band=None):
    """lines: [{"y":..., "label":..., "style":"o-"}]; band: (low, high, label)."""
    fig, ax = plt.subplots(figsize=(10, 4.2))
    if band is not None:
        ax.fill_between(dates, band[0], band[1], alpha=0.2, label=band[2])
    for ln in lines:
        style = ln.get("style", "o-")
        ax.plot(dates, ln["y"], style, ms=2.5, lw=1.0, label=ln.get("label"))
    ax.axhline(0, color="0.5", lw=0.6)
    ax.set(title=title, xlabel="Acquisition date", ylabel=ylabel)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path


def cluster_map(path, lon, lat, cluster_id, velocity, title: str, ref=None):
    fig, ax = plt.subplots(figsize=(6.5, 6.5))
    ax.scatter(lon, lat, s=1, c="0.75", lw=0, label="All points")
    m = cluster_id > 0
    sc = ax.scatter(lon[m], lat[m], s=5, c=velocity[m], cmap="RdBu", vmin=-15, vmax=15, lw=0)
    fig.colorbar(sc, ax=ax, shrink=0.7, label="Velocity of clustered points (mm/yr)")
    if ref is not None:
        ax.plot(*ref, marker="*", color="k", ms=10, ls="", label=f"Reference ({settings().reference_name})")
    ax.set(title=title, xlabel="Longitude", ylabel="Latitude")
    ax.set_aspect(1 / np.cos(np.deg2rad(np.nanmean(lat))))
    ax.legend(fontsize=7, loc="lower left")
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path


def elevation_panels(path, h, v_raw, v_adj, kappa_dates, kappa, title: str):
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.8))
    for ax, v, name in ((axes[0], v_raw, "Fitted velocity, raw"), (axes[1], v_adj, "Fitted velocity, adjusted")):
        ok = np.isfinite(h) & np.isfinite(v)
        ax.hexbin(h[ok], v[ok], gridsize=45, cmap="Greys", bins="log", mincnt=1, lw=0)
        ax.axhline(0, color="0.5", lw=0.6)
        ax.set(title=name, xlabel="Elevation (m)", ylabel="Velocity (mm/yr)", ylim=(-20, 20))
    axes[2].plot(kappa_dates, kappa, "o-", ms=2)
    axes[2].set(title="Displacement-elevation gradient", xlabel="Acquisition date", ylabel="kappa (mm per km)")
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path
