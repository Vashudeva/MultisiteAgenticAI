"""ENVI (SARscape) versus open-source (ASF HyP3 + MintPy) products: the same agent tools on both.

    msai <site> compare [--radius 30] [--pairs ps:os_descending,esbas:os_descending]
    msai compare-all                      one table for all sites (after 'compare' was run per site)

For every pair (ENVI product, HyP3 product of the same geometry / component) it writes, in
work\\<site>\\outputs\\compare_envi_hyp3\\:

  agreement.csv     level 1, the products: points, density near the reference structure, share of
                    ENVI points with a HyP3 pixel within --radius m, Pearson r, median difference
                    (bias, mostly the reference point) and RMSE of the velocities before and after
                    removing that bias
  answers.csv       level 2, the agent's answers: the numbers of elevation.summary (clusters,
                    gradient, kappa, reference-area anomaly), the rate of every registered structure
                    relative to the window median, and every zone double difference, side by side,
                    with "consistent" = same answer within the 95% intervals (rates) or within 25%
                    (counts)
  report_<site>.md  both tables in words

Rates of structures and zones are relative quantities (structure minus window, zone minus group),
so they do not depend on the reference point, which differs between the two processing chains.
Pairs come from [compare] pairs in settings.toml, or are found automatically: each HyP3 product
(key os_* or method containing HyP3) with each ENVI product of the same kind and geometry.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Product, available_sites, msai_root, settings, site_settings

FOLDER = "compare_envi_hyp3"
COUNT_TOLERANCE = 0.25


# --------------------------------------------------------------------------- pairs
def family(p: Product) -> str:
    return "hyp3" if p.key.startswith("os_") or "hyp3" in p.method.lower() else "envi"


def find_pairs(spec: str | None = None) -> list[tuple[str, str]]:
    s = settings()
    found = {k: p for k, p in s.products.items() if p.found}
    if spec:
        raw = [tuple(x.split(":", 1)) for x in spec.split(",") if ":" in x]
    elif s.raw.get("compare", {}).get("pairs"):
        raw = [tuple(x) for x in s.raw["compare"]["pairs"]]
    else:
        raw = []
        for h in found.values():
            if family(h) != "hyp3":
                continue
            for e in found.values():
                if family(e) == "envi" and e.kind == h.kind and (e.kind != "los" or e.geometry == h.geometry):
                    raw.append((e.key, h.key))
    pairs = []
    for e, h in raw:
        missing = [k for k in (e, h) if k not in found]
        if missing:
            print(f"  skipped {e} vs {h}: not available ({', '.join(missing)})")
        else:
            pairs.append((e, h))
    return pairs


# --------------------------------------------------------------------------- level 1: products
def agreement(e: str, h: str, radius_m: float) -> dict:
    from scipy.spatial import cKDTree
    from .data import raw_stack
    s = settings()
    E, H = raw_stack(e), raw_stack(h)
    dist, idx = cKDTree(H.xy).query(E.xy, k=1, distance_upper_bound=radius_m)
    ok = np.isfinite(dist) & np.isfinite(E.velocity)
    ok[ok] &= np.isfinite(H.velocity[idx[ok]])
    ve, vh = E.velocity[ok], H.velocity[idx[ok]]
    d = vh - ve
    r_ref = s.reference_radius_m
    area_km2 = math.pi * (r_ref / 1000.0) ** 2
    out = {"envi": e, "hyp3": h, "envi_points": E.n, "hyp3_points": H.n,
           f"envi_points_within_{int(r_ref)}m": int((E.distance_to_reference() <= r_ref).sum()),
           f"hyp3_points_within_{int(r_ref)}m": int((H.distance_to_reference() <= r_ref).sum()),
           "envi_density_near_reference_per_km2": float((E.distance_to_reference() <= r_ref).sum() / area_km2),
           "hyp3_density_near_reference_per_km2": float((H.distance_to_reference() <= r_ref).sum() / area_km2),
           "match_radius_m": radius_m, "matched_points": int(ok.sum()),
           "share_of_envi_points_matched": float(ok.mean()) if E.n else None,
           "envi_dates": len(E.dates), "hyp3_dates": len(H.dates),
           "envi_span": f"{E.dates[0].date()} .. {E.dates[-1].date()}",
           "hyp3_span": f"{H.dates[0].date()} .. {H.dates[-1].date()}"}
    if ok.sum() >= 10:
        bias = float(np.median(d))
        out.update({"pearson_r": float(np.corrcoef(ve, vh)[0, 1]),
                    "spearman_rho": float(pd.Series(ve).corr(pd.Series(vh), method="spearman")),
                    "median_difference_hyp3_minus_envi_mm_yr": bias,
                    "rmse_mm_yr": float(np.sqrt(np.mean(d ** 2))),
                    "rmse_after_bias_removal_mm_yr": float(np.sqrt(np.mean((d - bias) ** 2))),
                    "mad_difference_mm_yr": float(np.median(np.abs(d - bias)) * 1.4826),
                    "median_match_distance_m": float(np.median(dist[ok]))})
        # robust version: drop pairs whose difference is a gross outlier (|d - median| > 5 x MAD-sigma,
        # at least 5 mm/yr), e.g. unwrapping errors in one product (SARscape E-SBAS has rates of +-850 mm/yr)
        mad = out["mad_difference_mm_yr"]
        good = np.abs(d - bias) <= max(5.0 * mad, 5.0)
        out["outlier_pairs_removed"] = int((~good).sum())
        if good.sum() >= 10:
            g_e, g_h, g_d = ve[good], vh[good], d[good]
            b2 = float(np.median(g_d))
            out.update({"pearson_r_clean": float(np.corrcoef(g_e, g_h)[0, 1]),
                        "median_difference_clean_mm_yr": b2,
                        "rmse_after_bias_removal_clean_mm_yr": float(np.sqrt(np.mean((g_d - b2) ** 2)))})
    return out


# --------------------------------------------------------------------------- level 2: answers
def _summary(key: str) -> dict:
    from .elevation import summary
    try:
        return summary(key)
    except Exception as exc:                            # noqa: BLE001
        print(f"  {key}: summary failed ({type(exc).__name__}: {exc})")
        return {}


def _structures(key: str) -> dict:
    from .sites import register, site_series
    out = {}
    for z in register():
        if z["geometry"] is None:
            continue
        try:
            r = site_series(key, z["name"])
        except Exception as exc:                        # noqa: BLE001
            r = {"status": f"error: {exc}"}
        if r.get("status") != "success":
            out[z["name"]] = {"status": r.get("status"), "points": r.get("points", 0)}
            continue
        rel = r["relative_to_window"]
        out[z["name"]] = {"status": "success", "points": int(r["mask"].sum()),
                          "rate": rel["rate_mm_yr"], "ci95": rel["ci95_mm_yr"]}
    return out


def _zones(key: str) -> dict:
    from .sites import zone_table
    try:
        tab, _ = zone_table(key)
    except Exception:                                   # noqa: BLE001
        return {}
    out = {}
    for r in tab.to_dict("records"):
        out[r["zone"]] = {"points": r["points"], "rate": r.get("rate_mm_yr"), "ci95": r.get("ci95_mm_yr")}
    return out


def _num(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _rate_consistent(a: dict, b: dict) -> str:
    ra, rb, ca, cb = (_num(a.get("rate")), _num(b.get("rate")), _num(a.get("ci95")), _num(b.get("ci95")))
    if None in (ra, rb, ca, cb):
        return "n/a"
    return "yes" if abs(ra - rb) <= math.hypot(ca, cb) else "no"


def _count_consistent(a, b) -> str:
    a, b = _num(a), _num(b)
    if a is None or b is None:
        return "n/a"
    if a == b == 0:
        return "yes"
    return "yes" if abs(a - b) <= COUNT_TOLERANCE * max(abs(a), abs(b)) else "no"


def _sign_consistent(a, b) -> str:
    a, b = _num(a), _num(b)
    if a is None or b is None:
        return "n/a"
    return "yes" if np.sign(a) == np.sign(b) else "no"


SUMMARY_COUNTS = ("clusters_raw", "cluster_points_raw", "clusters_adjusted", "cluster_points_adjusted")
SUMMARY_SIGNED = ("gradient_reported_velocity_mm_yr_per_km", "spearman_reported_velocity",
                  "kappa_trend_mm_per_km_per_yr")


def answers(e: str, h: str, cache: dict) -> list[dict]:
    for k in (e, h):
        if k not in cache:
            print(f"  agent answers on {k} ...", flush=True)
            cache[k] = {"summary": _summary(k), "structures": _structures(k), "zones": _zones(k)}
    A, B = cache[e], cache[h]
    rows = []
    slug = settings().reference_slug
    for m in [*SUMMARY_COUNTS, *SUMMARY_SIGNED, f"{slug}_velocity_anomaly_raw_mm_yr",
              f"{slug}_velocity_anomaly_adjusted_mm_yr"]:
        a, b = A["summary"].get(m), B["summary"].get(m)
        test = _count_consistent(a, b) if m in SUMMARY_COUNTS else _sign_consistent(a, b)
        rows.append({"level": "summary", "item": m, "metric": "value", "envi": _num(a), "hyp3": _num(b),
                     "consistent": test, "test": "within 25%" if m in SUMMARY_COUNTS else "same sign"})
    for level, key in (("structure", "structures"), ("zone", "zones")):
        for name in dict.fromkeys([*A[key], *B[key]]):
            a, b = A[key].get(name, {}), B[key].get(name, {})
            rows.append({"level": level, "item": name, "metric": "points", "envi": _num(a.get("points")),
                         "hyp3": _num(b.get("points")), "consistent": "", "test": ""})
            rows.append({"level": level, "item": name,
                         "metric": "rate relative to window (mm/yr)" if level == "structure"
                         else "double-difference rate (mm/yr)",
                         "envi": _num(a.get("rate")), "hyp3": _num(b.get("rate")),
                         "envi_ci95": _num(a.get("ci95")), "hyp3_ci95": _num(b.get("ci95")),
                         "consistent": _rate_consistent(a, b), "test": "overlap of 95% intervals"})
    for r in rows:
        r.update({"envi_dataset": e, "hyp3_dataset": h})
    return rows


# --------------------------------------------------------------------------- report
def _fmt(v, nd=2):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "-"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) >= 1 else f"{v:.{nd}f}"
    return str(v)


def _md(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df.itertuples(index=False):
        lines.append("| " + " | ".join(_fmt(v) for v in r) + " |")
    return "\n".join(lines)


def write_report(agree: pd.DataFrame, ans: pd.DataFrame, folder: Path) -> Path:
    s = settings()
    L = [f"# ENVI (SARscape) vs HyP3 (ASF + MintPy): {s.name}", "",
         "Same agent tools, same settings; only the input product differs.", "",
         "## Level 1: products", ""]
    keep = [c for c in ("envi", "hyp3", "envi_points", "hyp3_points", "matched_points",
                        "share_of_envi_points_matched", "pearson_r", "spearman_rho", "median_difference_hyp3_minus_envi_mm_yr",
                        "rmse_after_bias_removal_mm_yr", "mad_difference_mm_yr", "outlier_pairs_removed",
                        "pearson_r_clean", "rmse_after_bias_removal_clean_mm_yr") if c in agree.columns]
    L += [_md(agree[keep]), "", "## Level 2: the agent's answers", ""]
    for (e, h), g in ans.groupby(["envi_dataset", "hyp3_dataset"], sort=False):
        tested = g[g.consistent.isin(["yes", "no"])]
        n_yes = int((tested.consistent == "yes").sum())
        L += [f"### {e} vs {h}: {n_yes} of {len(tested)} answers consistent", "",
              _md(g[["level", "item", "metric", "envi", "hyp3", "consistent"]]), ""]
    L += ["Tests: counts within 25%; gradients and anomalies same sign; rates overlap of 95% intervals "
          "(|difference| <= sqrt(ci_envi^2 + ci_hyp3^2)).", ""]
    path = folder / f"report_{s.site_key}.md"
    path.write_text("\n".join(L), encoding="utf-8")
    return path


def main(radius_m: float = 30.0, spec: str | None = None) -> int:
    s = settings()
    pairs = find_pairs(spec)
    if not pairs:
        print("No ENVI/HyP3 pair available. HyP3 products appear after the open-source steps "
              "(opensource\\README.md); 'msai <site> check' shows which are found.")
        return 1
    folder = s.out(FOLDER, "x").parent
    agree, ans, cache = [], [], {}
    for e, h in pairs:
        print(f"{s.site_key}: {e} (ENVI) vs {h} (HyP3)", flush=True)
        agree.append({"site": s.site_key, **agreement(e, h, radius_m)})
        ans += [{"site": s.site_key, **r} for r in answers(e, h, cache)]
    A, B = pd.DataFrame(agree), pd.DataFrame(ans)
    A.to_csv(s.out(FOLDER, "agreement.csv"), index=False)
    B.to_csv(s.out(FOLDER, "answers.csv"), index=False)
    report = write_report(A, B, folder)
    pd.set_option("display.width", 200)
    print("\n" + A[[c for c in ("envi", "hyp3", "matched_points", "pearson_r", "spearman_rho", "rmse_after_bias_removal_mm_yr",
                                       "outlier_pairs_removed", "pearson_r_clean", "rmse_after_bias_removal_clean_mm_yr")
                    if c in A.columns]].to_string(index=False))
    t = B[B.consistent.isin(["yes", "no"])]
    print(f"\nConsistent agent answers: {int((t.consistent == 'yes').sum())} of {len(t)}")
    print(f"Report: {report}")
    return 0


# --------------------------------------------------------------------------- all sites
def collect_all() -> int:
    out = msai_root() / "work" / "comparison_all_sites"
    out.mkdir(parents=True, exist_ok=True)
    agree, ans, bench = [], [], []
    for site in available_sites():
        s = site_settings(site)
        f = s.output_dir / FOLDER
        if (f / "agreement.csv").is_file():
            agree.append(pd.read_csv(f / "agreement.csv"))
            ans.append(pd.read_csv(f / "answers.csv"))
        else:
            print(f"{site}: no comparison yet (run: msai {site} compare)")
        for b in sorted((s.output_dir / "benchmark").glob("benchmark_*.csv")):
            df = pd.read_csv(b)
            df.insert(0, "site", site)
            df.insert(1, "model", b.stem.removeprefix("benchmark_"))
            bench.append(df)
    if not agree:
        print("Nothing to collect.")
        return 1
    A, B = pd.concat(agree), pd.concat(ans)
    A.to_csv(out / "agreement_all_sites.csv", index=False)
    B.to_csv(out / "answers_all_sites.csv", index=False)
    t = B[B.consistent.isin(["yes", "no"])]
    by = (t.assign(ok=t.consistent.eq("yes"))
          .groupby(["site", "envi_dataset", "hyp3_dataset", "level"]).ok.agg(["sum", "count"]).reset_index()
          .rename(columns={"sum": "consistent", "count": "tested"}))
    by.to_csv(out / "answers_consistency_by_level.csv", index=False)
    L = ["# ENVI vs HyP3, all sites", "", "## Products", "",
         _md(A[[c for c in ("site", "envi", "hyp3", "matched_points", "pearson_r",
                            "spearman_rho", "median_difference_hyp3_minus_envi_mm_yr", "rmse_after_bias_removal_mm_yr",
                            "outlier_pairs_removed", "pearson_r_clean", "rmse_after_bias_removal_clean_mm_yr")
                if c in A.columns]]),
         "", "## Agent answers consistent between ENVI and HyP3", "", _md(by), ""]
    if bench:
        Bn = pd.concat(bench)
        if "family" not in Bn.columns:
            Bn["family"] = "n/a"
        Bn.to_csv(out / "benchmark_all_sites.csv", index=False)
        g = (Bn[Bn.outcome != "skipped"].groupby(["site", "model", "family"]).passed.agg(["sum", "count"])
             .reset_index().rename(columns={"sum": "passed", "count": "tasks"}))
        L += ["## Planner benchmark by product family", "", _md(g), ""]
    (out / "comparison_all_sites.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))
    print(f"\nFolder: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(json.dumps({"use": "msai <site> compare | msai compare-all"}))
