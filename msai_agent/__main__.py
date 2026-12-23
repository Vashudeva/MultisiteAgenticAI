"""Command line (one site per call; msai.cmd sets MSAI_SITE from its first argument).

    msai sites                                 list the sites of this repository
    msai <site> discover                       SARscape point products found under the site's data_root
    msai <site> check                          settings, products, folders, Ollama
    msai <site> build [datasets]               screening tables, raw and elevation-adjusted
    msai <site> selftest                       guard cases + smoke tests (+ published numbers) (no model)
    msai <site> run ACTION [DATASET] key=value ...    one tool, no model
    msai <site> mcp-check                      start the MCP server and call one tool (no model)
    msai <site> ask "question"                 one question through the agent
    msai <site> chat                           interactive agent
    msai <site> plan "question"                show the guarded plan only
    msai <site> bench [--model M]              planner benchmark (sites/<site>/benchmark.json)
    msai <site> compare [--radius 30]          ENVI (SARscape) vs HyP3 products: same agent tools on both
    msai compare-all                           ENVI vs HyP3 tables of all sites in one folder
    msai <site> export                         GeoPackage of screening results for QGIS
    msai <site> web-check                      test the website connection for this site
    msai <site> web-publish                    upload this site's map layers now
    msai web-key                               store the website bridge key (encrypted, once, all sites)
    msai web                                   run the website connectors of all enabled sites
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys

from . import TOOL_API, __version__
from .config import available_sites, settings


def _value(text: str):
    for cast in (int, float):
        try:
            return cast(text)
        except ValueError:
            pass
    return text


def cmd_check(_):
    import importlib.metadata as md
    import urllib.request
    s = settings()
    from .config import msai_root
    print(f"msai_agent {__version__} (tool API {TOOL_API}), Python {sys.version.split()[0]}")
    print(f"site     : {s.site_key} - {s.name}")
    print(f"settings : {s.source}")
    root = msai_root()
    inside = str(s.work_root.resolve()).lower().startswith(str(root.resolve()).lower())
    print(f"MSAI_ROOT: {root}  (work_root {'inside' if inside else 'OUTSIDE - check [paths] work_root'})")
    print(f"data_root: {s.data_root}  ({'found' if s.data_root.is_dir() else 'NOT FOUND'})")
    probe = s.writable(s.work_root / "env" / "write_test.txt")
    probe.write_text("ok")
    print(f"work_root: {s.work_root}  (writable)")
    for name in ("numpy", "pandas", "scipy", "shapely", "pyogrio", "pyproj", "geopandas", "matplotlib",
                 "langgraph", "mcp", "openai"):
        try:
            print(f"  {name:<11}{md.version(name)}")
        except md.PackageNotFoundError:
            print(f"  {name:<11}MISSING")
    print("\nProducts")
    from .data import raw_stack
    for key, p in s.all_products.items():
        if not p.path.is_file():
            state = "not produced yet (optional)" if p.optional else "MISSING"
            print(f"  {key:<11} {state}; looked in: {'; '.join(p.searched)}")
            continue
        try:
            S = raw_stack(key)
        except Exception as exc:                       # noqa: BLE001
            print(f"  {key:<11} CANNOT READ {p.path}: {exc}")
            continue
        print(f"  {key:<11} {p.path}")
        flag = "ok" if not p.expected_points or S.n == p.expected_points else "CHECK"
        print(f"  {'':<11} {S.n:>7} points  {S.dates[0].date()} .. {S.dates[-1].date()}  "
              f"({len(S.dates)} dates)  {flag}  {'; '.join(S.notes)}")
    from .sites import register
    reg = register()
    print(f"\nSites: {len(reg)} registered, {sum(r['geometry'] is not None for r in reg)} digitised "
          f"({', '.join(r['name'] for r in reg if r['geometry'] is None) or 'none'} still to draw)")
    url = s.llm.get("base_url", "http://127.0.0.1:11434/v1").rstrip("/") + "/models"
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            names = [m["id"] for m in json.loads(r.read())["data"]]
        want = s.llm.get("model")
        print(f"\nOllama: running; models: {', '.join(names) or 'none'}"
              + ("" if want in names else f"  -> pull '{want}' first"))
    except Exception as exc:
        print(f"\nOllama: not reachable at {url} ({type(exc).__name__}). 'msai web' starts it, or start it yourself.")


def cmd_build(a):
    import pandas as pd
    from .elevation import summary
    from .screening import build
    from .sites import zone_table
    keys = a.datasets or list(settings().products)
    r = int(settings().reference_radius_m)
    rows = []
    for key in keys:
        for corr in ("none", "elevation"):
            print(f"building {key} ({corr}) ...", flush=True)
            build(key, corr, force=a.force)
        s = summary(key)
        rows.append({"dataset": key, "points": s["points"],
                     "raw clusters/points": f"{s['clusters_raw']} / {s['cluster_points_raw']}",
                     "adjusted clusters/points": f"{s['clusters_adjusted']} / {s['cluster_points_adjusted']}",
                     "retained": f"{s['share_of_raw_points_retained']:.0%}",
                     f"pts within {r}m raw->adj": f"{s[f'cluster_points_within_{r}m_raw']} -> "
                                                  f"{s[f'cluster_points_within_{r}m_adjusted']}",
                     "gradient mm/yr/km": (round(s["gradient_reported_velocity_mm_yr_per_km"], 1)
                                           if s["gradient_reported_velocity_mm_yr_per_km"] is not None else None)})
        group = settings().zones.get("group")
        for corr in ("none", "elevation"):
            try:
                tab, _ = zone_table(key, corr)
            except ValueError:                         # no digitised zones in the group
                continue
            tab.to_csv(settings().out(key, corr, "zones", f"{group}_double_differences.csv"), index=False)
    pd.set_option("display.width", 200)
    print("\n" + pd.DataFrame(rows).to_string(index=False))
    print(f"\nCache: {settings().cache_dir}\nOutputs: {settings().output_dir}")


def cmd_run(a):
    from .tools import run
    params = {}
    for item in a.params:
        if "=" not in item:
            sys.exit(f"Parameters must look like key=value, got '{item}'")
        k, v = item.split("=", 1)
        params[k] = _value(v)
    print(json.dumps(run(a.action, a.dataset, **params), indent=1))


def cmd_plan(a):
    from .bench import plan_question
    from . import llm
    _, planner = llm.models()
    outcome, steps, message = plan_question(a.question, llm.client(), planner)
    print(outcome)
    print(json.dumps(steps, indent=1) if steps else message)


def cmd_ask(a):
    from .agent import session_run
    asyncio.run(session_run([a.question]))


def cmd_chat(_):
    from .agent import session_run
    asyncio.run(session_run(None))


def cmd_mcp_check(_):
    from .agent import mcp_selfcheck
    print(json.dumps(asyncio.run(mcp_selfcheck()), indent=1))


def cmd_selftest(_):
    from .selftest import main
    sys.exit(main())


def cmd_bench(a):
    from .bench import main
    sys.exit(main(a.model, a.questions, a.tag))


def cmd_compare(a):
    from .compare import main
    sys.exit(main(a.radius, a.pairs))


def cmd_compare_all(_):
    from .compare import collect_all
    sys.exit(collect_all())


def cmd_export(_):
    import geopandas as gpd
    from .screening import tables
    s = settings()
    out = s.out("qgis", f"{s.site_key}_screening.gpkg")
    if out.exists():
        out.unlink()
    for key in s.products:
        for corr in ("none", "elevation"):
            t, summ = tables(key, corr)
            g = gpd.GeoDataFrame(t, geometry=gpd.points_from_xy(t.longitude, t.latitude), crs="EPSG:4326")
            g.to_file(out, layer=f"{key}_{corr}_points", driver="GPKG")
            if len(summ):
                c = gpd.GeoDataFrame(summ, geometry=gpd.points_from_xy(summ.longitude, summ.latitude), crs="EPSG:4326")
                c.to_file(out, layer=f"{key}_{corr}_cluster_centroids", driver="GPKG")
            print(f"  {key} ({corr}) written")
    print(f"GeoPackage: {out}")


def cmd_web(_):
    from .supervisor import main
    sys.exit(main())


def cmd_sites(_):
    import tomllib
    from .config import SITES_DIR, shared
    enabled = shared().get("sites", {}).get("enabled", [])
    for site in available_sites():
        with open(SITES_DIR / site / "settings.toml", "rb") as fh:
            raw = tomllib.load(fh)
        prods = ", ".join(raw.get("products", {}))
        print(f"{site:<13} {'web' if site in enabled else '   '}  {raw.get('site', {}).get('name', site)}  [{prods}]")


def cmd_discover(a):
    from .discover import main
    main(a.all)


def cmd_web_worker(_):
    from .web import serve
    sys.exit(serve())


def cmd_web_key(_):
    from .web import save_key
    save_key()


def cmd_web_check(_):
    from .web import check
    check()


def cmd_web_publish(_):
    from .web import publish_layers, register_site
    register_site()
    publish_layers(force=True)


def _take_site(argv: list[str]) -> list[str]:
    """'msai cancano check': the first word, if it is a site, selects the site for this process."""
    import os
    from .config import keep_files_in_work_root
    if argv and argv[0].lower() in available_sites():
        os.environ["MSAI_SITE"] = argv[0].lower()
        settings.cache_clear()
        keep_files_in_work_root()
        return argv[1:]
    return argv


def main(argv=None):
    argv = _take_site(list(sys.argv[1:] if argv is None else argv))
    p = argparse.ArgumentParser(prog="msai", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("check").set_defaults(func=cmd_check)
    sub.add_parser("sites").set_defaults(func=cmd_sites)
    d = sub.add_parser("discover")
    d.add_argument("--all", action="store_true", help="also list products not used in settings.toml")
    d.set_defaults(func=cmd_discover)
    b = sub.add_parser("build")
    b.add_argument("datasets", nargs="*")
    b.add_argument("--force", action="store_true", help="ignore the cache")
    b.set_defaults(func=cmd_build)
    sub.add_parser("selftest").set_defaults(func=cmd_selftest)
    r = sub.add_parser("run")
    r.add_argument("action")
    r.add_argument("dataset", nargs="?")
    r.add_argument("params", nargs="*")
    r.set_defaults(func=cmd_run)
    sub.add_parser("mcp-check").set_defaults(func=cmd_mcp_check)
    q = sub.add_parser("ask")
    q.add_argument("question")
    q.set_defaults(func=cmd_ask)
    sub.add_parser("chat").set_defaults(func=cmd_chat)
    pl = sub.add_parser("plan")
    pl.add_argument("question")
    pl.set_defaults(func=cmd_plan)
    bn = sub.add_parser("bench")
    bn.add_argument("--model")
    bn.add_argument("--questions", choices=["", "new"], default="", help="new = benchmark_new.json (unseen wordings)")
    bn.add_argument("--tag", default="", type=lambda t: re.sub(r"[^\w-]", "_", t), help="added to the table's name")
    bn.set_defaults(func=cmd_bench)
    cp = sub.add_parser("compare")
    cp.add_argument("--radius", type=float, default=30.0, help="match radius between ENVI and HyP3 points (m)")
    cp.add_argument("--pairs", help="e.g. ps:os_descending,esbas:os_descending (default: [compare] or automatic)")
    cp.set_defaults(func=cmd_compare)
    sub.add_parser("compare-all").set_defaults(func=cmd_compare_all)
    sub.add_parser("export").set_defaults(func=cmd_export)
    sub.add_parser("web").set_defaults(func=cmd_web)
    sub.add_parser("web-worker").set_defaults(func=cmd_web_worker)
    sub.add_parser("web-key").set_defaults(func=cmd_web_key)
    sub.add_parser("web-check").set_defaults(func=cmd_web_check)
    sub.add_parser("web-publish").set_defaults(func=cmd_web_publish)
    a = p.parse_args(argv)
    from .config import SiteNotChosen
    try:
        a.func(a)
    except SiteNotChosen as exc:
        sys.exit(str(exc))
    except Exception as exc:                            # noqa: BLE001
        if type(exc).__name__ in ("APIConnectionError", "APITimeoutError"):
            sys.exit("The local language model (Ollama) is not reachable at "
                     f"{settings().llm.get('base_url')}. Start it ('msai web' does) and try again.")
        raise


if __name__ == "__main__":
    main()
