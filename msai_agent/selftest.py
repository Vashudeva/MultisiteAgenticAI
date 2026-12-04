"""Self-test of one site (no language model).

1. Guard cases from sites/<site>/selftest.json: candidate plans that must be accepted or rejected.
2. Smoke tests: every product is read, screened (raw and elevation-adjusted) and inspected, and every
   digitised named place is analysed once, so a wrong path or field shows up before the website does.
3. Published numbers, if the site has sites/<site>/expected.json (Kali Gandaki: the manuscript values).
"""
from __future__ import annotations

import json

from .config import settings


def _site_file(name: str):
    return settings().source.parent / name


def guard_tests() -> list[dict]:
    from .guard import GuardError, check
    file = _site_file("selftest.json")
    cases = json.loads(file.read_text()).get("guard_cases", []) if file.is_file() else []
    rows = []
    for q, steps, expected in cases:
        plan = {"steps": [{"action": a, "dataset": d, "params": dict(p)} for a, d, p in steps],
                "missing_information": None}
        try:
            out, _ = check(plan, q)
            outcome, detail = "accept", json.dumps(out)
        except GuardError as exc:
            outcome, detail = "reject", str(exc)
        rows.append({"question": q, "expected": expected, "outcome": outcome, "passed": outcome == expected,
                     "detail": detail[:160]})
    return rows


def smoke_tests() -> list[dict]:
    from . import tools
    from .data import raw_stack
    from .screening import tables
    from .sites import register
    s = settings()
    rows = []

    def add(name, ok, detail=""):
        rows.append({"check": name, "passed": bool(ok), "detail": str(detail)[:140]})

    for key, p in s.products.items():
        try:
            S = raw_stack(key)
            add(f"{key}: read", S.n > 0 and len(S.dates) >= 3,
                f"{S.n} points, {len(S.dates)} dates {S.dates[0].date()}..{S.dates[-1].date()} ({p.path.name})")
        except Exception as exc:                                       # noqa: BLE001
            add(f"{key}: read", False, exc)
            continue
        for corr in ("none", "elevation"):
            try:
                t, sm = tables(key, corr)
                add(f"{key}: screening ({corr})", len(t) == S.n, f"{len(sm)} clusters, {int((t.cluster_id > 0).sum())} points")
            except Exception as exc:                                   # noqa: BLE001
                add(f"{key}: screening ({corr})", False, exc)
        r = tools.run("inspect", key)
        add(f"{key}: inspect", r.get("status") == "success", r.get("message", ""))
        for z in register():
            if z["geometry"] is None:
                continue
            r = tools.run("site", key, site=z["name"])
            add(f"{key}: site '{z['name']}'", r.get("status") in ("success", "insufficient"),
                f"{r.get('status')}: {r.get('points', r.get('message', ''))}")
    return rows


def number_tests() -> list[dict]:
    """Published values (only for a site with expected.json)."""
    from .data import raw_stack
    from .elevation import summary
    from .screening import tables
    from .sites import zone_table
    file = _site_file("expected.json")
    if not file.is_file():
        return []
    exp = json.loads(file.read_text())
    slug, radius = settings().reference_slug, int(settings().reference_radius_m)
    rows = []

    def add(name, got, want, tol=0.0):
        try:
            if isinstance(want, (list, tuple)):
                ok = all(abs(g - w) <= tol for g, w in zip(got, want))
            else:
                ok = abs(got - want) <= tol
        except TypeError:                                  # a value could not be computed
            ok = False
        rows.append({"check": name, "expected": want, "got": got, "passed": bool(ok)})

    def rnd(v, d):
        return round(v, d) if v is not None else None

    for key, n in exp["points"].items():
        add(f"{key}: points", raw_stack(key).n, n)
    for key, by in exp["clusters_and_points"].items():
        for corr, (c, p) in by.items():
            t, sm = tables(key, corr)
            add(f"{key} ({corr}): clusters / points", [len(sm), int((t.cluster_id > 0).sum())], [c, p])
    for key in exp["points"]:
        s = summary(key)
        add(f"{key}: share of cluster points retained", rnd(s["share_of_raw_points_retained"], 4),
            exp["share_of_cluster_points_retained"][key], 0.005)
        if key in exp.get(f"{slug}_cluster_points_raw_to_adjusted", {}):
            got = [s[f"cluster_points_within_{radius}m_raw"], s[f"cluster_points_within_{radius}m_adjusted"]]
            add(f"{key}: {slug} cluster points raw -> adjusted", got, exp[f"{slug}_cluster_points_raw_to_adjusted"][key])
        if key in exp.get("velocity_elevation_gradient_mm_yr_per_km", {}):
            add(f"{key}: velocity-elevation gradient", rnd(s["gradient_reported_velocity_mm_yr_per_km"], 2),
                exp["velocity_elevation_gradient_mm_yr_per_km"][key], 0.05)
            add(f"{key}: Spearman velocity-elevation", rnd(s["spearman_reported_velocity"], 3),
                exp["spearman_velocity_elevation"][key], 0.006)
    for key, want in exp.get("zone_D_double_difference_elevation_adjusted", {}).items():
        tab, _ = zone_table(key, "elevation")
        r = tab[tab.zone == "zone D"].iloc[0]
        add(f"{key} (elevation): zone D rate / 95% CI", [round(r.rate_mm_yr, 2), round(r.ci95_mm_yr, 2)], want, 0.05)
    if "cluster_of_vertical_point_1250" in exp:
        t, _ = tables("vertical", "none")
        add("vertical: cluster of point 1250", int(t.cluster_id[1250]), exp["cluster_of_vertical_point_1250"])
    return rows


def main() -> int:
    import pandas as pd
    pd.set_option("display.width", 200)
    pd.set_option("display.max_colwidth", 90)
    ok = True
    print(f"SITE: {settings().site_key}  ({settings().source})\n")
    g = pd.DataFrame(guard_tests())
    if len(g):
        print("GUARD TESTS")
        print(g[["expected", "outcome", "passed", "question"]].to_string(index=False))
        print(f"guard: {int(g.passed.sum())} of {len(g)} passed\n")
        ok &= bool(g.passed.all())
    print("SMOKE TESTS (first run builds the cache, a few minutes)")
    m = pd.DataFrame(smoke_tests())
    print(m.to_string(index=False))
    print(f"smoke: {int(m.passed.sum())} of {len(m)} passed\n")
    ok &= bool(m.passed.all())
    n = pd.DataFrame(number_tests())
    if len(n):
        print("PUBLISHED NUMBERS")
        print(n.to_string(index=False))
        print(f"numbers: {int(n.passed.sum())} of {len(n)} passed")
        ok &= bool(n.passed.all())
    return 0 if ok else 1
