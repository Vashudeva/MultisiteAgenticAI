"""Dry run of the multi-site HyP3 route without HyP3 credits (synthetic interferograms).

Builds HyP3-format interferograms from the SARscape LOS histories of a site (as tests/synthetic_hyp3.py),
then runs the real steps on them: hyp3-diagnose, hyp3-mintpy, tcoh-stats, masktest, sarscape-stats,
points and report. Everything goes to <work_dir>/selftest and <export_dir>/selftest.

    kgs <site> selftest            (or: python tests/selftest_site.py -c sites/<site>/config_hyp3.toml)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import synthetic_hyp3 as syn                                  # noqa: E402
from kgproc import diagnostics, hyp3_run                      # noqa: E402
from kgproc.config import load                                # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--config", required=True)
    ap.add_argument("--res", type=float, default=40.0)
    ap.add_argument("--max-dates", type=int, default=24)
    a = ap.parse_args(argv)
    cfg = load(a.config)
    base_work, base_export = cfg.work_dir, cfg.export_dir
    # 1. synthetic interferograms only (MintPy, products and compare of the old test are skipped here)
    real_run, real_products, real_compare = hyp3_run.run_mintpy, syn.products.run_step, syn.compare.run_step
    hyp3_run.run_mintpy = lambda *x, **k: None
    syn.products.run_step = syn.compare.run_step = lambda *x, **k: None
    syn.TRACKS = tuple(cfg.tracks)
    syn.main(["-c", a.config, "--res", str(a.res), "--max-dates", str(a.max_dates)])
    hyp3_run.run_mintpy, syn.products.run_step, syn.compare.run_step = real_run, real_products, real_compare
    # 2. the real steps
    cfg = _redirect(load(a.config))
    keys = list(cfg.tracks)
    diagnostics.diagnose(cfg, keys, radius_km=5)
    for k in keys:
        hyp3_run.run_mintpy(cfg, k, "no")
        diagnostics.tcoh_stats(cfg, k, nsim=2000)
        diagnostics.masktest(cfg, k, 0.4, 0)
    diagnostics.sarscape_stats(cfg)
    diagnostics.points(cfg, "hyp3_no", 0.7)
    out = diagnostics.report(cfg)
    print(f"\nSelf-test finished. Report: {out}")
    return 0


def _redirect(cfg):
    if cfg.work_dir.name != "selftest":
        cfg.work_dir = cfg.work_dir / "selftest"
        cfg.export_dir = cfg.export_dir / "selftest"
    return cfg


if __name__ == "__main__":
    sys.exit(main())
