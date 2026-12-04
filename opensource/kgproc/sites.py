"""Step 'new-site': write a HyP3 + MintPy configuration for a new case site from its SARscape folders.

    python -m kgproc new-site --name cancano --sarscape-root G:\\InSAR\\Cancano\\Sarscape ^
        --site-root G:\\InSAR\\Cancano\\Langgraph --env-dir G:\\InSAR\\Kaligandaki\\Langgraph\\opensource_work\\env ^
        --site-lonlat 10.2585 46.5040

Everything is read from the SARscape processing (nothing is guessed):
  * every CG_report.txt under the SARscape root -> track, pass, acquisition dates, reference date
  * a .sml file of the same processing          -> sub-swath (scansar_swath_id_str = IW1/IW2/IW3)
  * geocoding/mean_geo.hdr (+ raster)            -> analysis window (extent of the valid pixels)
  * geocoding/*.shp with D_YYYYMMDD fields       -> SARscape point product used for the comparison
  * geocoding/Ref_GCP_geo.shp                    -> SARscape reference point
  * *decomposed_vertical*.shp / *decomposed_east*.shp anywhere under the root
The result is sites/<name>/config_hyp3.toml (and site_inventory.json); check it before submitting.
If several SARscape processings exist for one pass (e.g. PS and E-SBAS), the one with a point
product and the most dates is taken and the others are listed; force a choice with --asc-cg / --dsc-cg.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import numpy as np

from .inventory import parse_cg_report

REPO = Path(__file__).resolve().parents[1]
PASS = re.compile(r"_IW_([AD])_", re.I)
DATE_FIELD = re.compile(r"^D_\d{8}$")


# --------------------------------------------------------------------------- readers
def _pass_direction(cg: Path) -> str | None:
    m = PASS.search(cg.read_text(errors="replace"))
    return None if not m else ("ASCENDING" if m.group(1).upper() == "A" else "DESCENDING")


def _swath(proc: Path) -> int | None:
    for sml in list(proc.rglob("*.sml"))[:200]:
        try:
            txt = sml.read_text(errors="replace")
        except OSError:
            continue
        m = re.search(r"scansar_swath_id_str\W+IW(\d)", txt) or re.search(r"-iw(\d)-slc-", txt, re.I)
        if m:
            return int(m.group(1))
    return None


def _envi_header(hdr: Path) -> dict:
    txt = hdr.read_text(errors="replace")
    get = lambda k: (re.search(rf"^{k}\s*=\s*(.+)$", txt, re.M | re.I) or [None, None])[1]
    out = {"samples": int(get("samples")), "lines": int(get("lines")), "data_type": int(get("data type") or 4),
           "byte_order": int(get("byte order") or 0)}
    mi = re.search(r"map info\s*=\s*\{([^}]*)\}", txt, re.I)
    if mi:
        f = [x.strip() for x in mi.group(1).split(",")]
        out.update(proj=f[0], x_ref=float(f[1]), y_ref=float(f[2]), x0=float(f[3]), y0=float(f[4]),
                   dx=float(f[5]), dy=float(f[6]))
    return out


def _window_from_mean_geo(hdr: Path, margin_deg: float = 0.0) -> list[float] | None:
    """S, N, W, E of the valid pixels of SARscape's geocoded mean amplitude."""
    h = _envi_header(hdr)
    if "x0" not in h or "Geographic" not in h.get("proj", ""):
        return None
    x0 = h["x0"] - (h["x_ref"] - 1) * h["dx"]
    y0 = h["y0"] + (h["y_ref"] - 1) * h["dy"]
    S, N, W, E = y0 - h["lines"] * h["dy"], y0, x0, x0 + h["samples"] * h["dx"]
    raster = hdr.with_suffix("")
    dtype = {4: np.float32, 5: np.float64, 2: np.int16, 12: np.uint16}.get(h["data_type"])
    if raster.is_file() and dtype is not None and raster.stat().st_size <= 600e6:
        a = np.fromfile(raster, dtype=dtype, count=h["samples"] * h["lines"])
        if h["byte_order"] == 1:
            a = a.byteswap()
        a = a.reshape(h["lines"], h["samples"])
        ok = np.isfinite(a) & (a != 0)
        if ok.any():
            rows, cols = np.flatnonzero(ok.any(1)), np.flatnonzero(ok.any(0))
            N, S = y0 - rows[0] * h["dy"], y0 - (rows[-1] + 1) * h["dy"]
            W, E = x0 + cols[0] * h["dx"], x0 + (cols[-1] + 1) * h["dx"]
    return [round(S - margin_deg, 4), round(N + margin_deg, 4), round(W - margin_deg, 4), round(E + margin_deg, 4)]


def _shp_fields(shp: Path) -> tuple[list[str], int]:
    import pyogrio
    info = pyogrio.read_info(shp)
    return list(info["fields"]), int(info["features"])


def _point_product(proc: Path) -> Path | None:
    best, n_best = None, -1
    for shp in sorted(proc.glob("geocoding/*.shp")):
        if shp.name.lower().startswith("ref_gcp"):
            continue
        try:
            fields, n = _shp_fields(shp)
        except Exception:                                   # noqa: BLE001
            continue
        if sum(bool(DATE_FIELD.match(f)) for f in fields) >= 3 and n > n_best:
            best, n_best = shp, n
    return best


def _extent_of(shp: Path, margin_deg: float = 0.005) -> list[float]:
    import pyogrio
    b = pyogrio.read_info(shp)["total_bounds"]
    return [round(b[1] - margin_deg, 4), round(b[3] + margin_deg, 4), round(b[0] - margin_deg, 4), round(b[2] + margin_deg, 4)]


def _reference(proc: Path) -> list[float] | None:
    for pattern in ("geocoding/Ref_GCP_geo.shp", "inversion/Ref_GCP*.shp", "**/Ref_GCP*.shp"):
        for shp in proc.glob(pattern):
            try:
                import pyogrio
                df = pyogrio.read_dataframe(shp)
                if len(df) == 0:
                    continue
                cols = {c.lower(): c for c in df.columns}
                if "lon" in cols and "lat" in cols:
                    return [float(df[cols["lon"]].iloc[0]), float(df[cols["lat"]].iloc[0])]
                if df.crs is not None and df.crs.is_geographic:
                    g = df.geometry.iloc[0]
                    return [float(g.x), float(g.y)]
            except Exception:                               # noqa: BLE001
                continue
    return None


# --------------------------------------------------------------------------- discovery
def discover(root: Path, force: dict[str, Path] | None = None, search: list[str] | None = None) -> dict:
    """search: sub-folders of root (or absolute folders) to look in; default: all of root."""
    folders = [(Path(s) if Path(s).is_absolute() else root / s) for s in (search or [])] or [root]
    for f in folders:
        if not f.is_dir():
            raise SystemExit(f"Search folder not found: {f}")
    found = []
    for cg in sorted({c for f in folders for c in f.rglob("CG_report.txt")}):
        try:
            ref, dates, trk = parse_cg_report(cg)
        except Exception as exc:                            # noqa: BLE001
            print(f"  skipped {cg}: {exc}")
            continue
        proc = cg.parent.parent                              # .../<processing>/connection_graph/CG_report.txt
        product = _point_product(proc)
        found.append({"cg": cg, "proc": proc, "track": trk, "reference_date": ref, "dates": dates,
                      "pass": _pass_direction(cg), "product": product})
    if not found:
        raise SystemExit(f"No CG_report.txt under {root}")
    tracks = {}
    for key, pdir in (("ascending", "ASCENDING"), ("descending", "DESCENDING")):
        cands = [f for f in found if f["pass"] == pdir]
        if force and force.get(key):
            cands = [f for f in found if f["cg"].resolve() == Path(force[key]).resolve()] or cands
        if not cands:
            continue
        cands.sort(key=lambda f: (f["product"] is not None, len(f["dates"]), "esbas" in str(f["proc"]).lower()),
                   reverse=True)
        best = cands[0]
        best["swath"] = _swath(best["proc"])
        hdr = best["proc"] / "geocoding" / "mean_geo.hdr"
        best["window"] = _window_from_mean_geo(hdr) if hdr.is_file() else None
        if best["window"] is None and best["product"] is not None:
            best["window"] = _extent_of(best["product"])
        best["sarscape_reference_lonlat"] = _reference(best["proc"])
        best["alternatives"] = [str(c["cg"]) for c in cands[1:]]
        tracks[key] = best
    dec = {}
    for name in ("vertical", "east"):
        hits = sorted({h for f in folders for h in f.rglob(f"*decomposed_{name}*.shp")}, key=lambda p: (len(p.parts), p.name))
        hits = [h for h in hits if not h.name.lower().startswith(("all_", "sd_", "d_"))] or hits
        if hits:
            dec[name] = hits[0]
    return {"tracks": tracks, "decomposed": dec, "all_reports": [str(f["cg"]) for f in found]}


# --------------------------------------------------------------------------- writer
def _rel(p: Path, root: Path) -> str:
    try:
        return str(p.relative_to(root)).replace("\\", "/")
    except ValueError:
        return str(p)


def _q(s) -> str:
    return "'" + str(s) + "'"


def write_config(name: str, root: Path, site_root: Path, env_dir: Path | None, site_lonlat, inv: dict,
                 looks: str = "5x1") -> Path:
    tag = re.sub(r"[^a-z0-9]", "", name.lower())[:20] or "site"
    tr = inv["tracks"]
    windows = [t["window"] for t in tr.values() if t.get("window")]
    if not windows:
        raise SystemExit("Could not derive an analysis window (no mean_geo.hdr and no point product)")
    S, N = min(w[0] for w in windows), max(w[1] for w in windows)
    W, E = min(w[2] for w in windows), max(w[3] for w in windows)
    L = ["# =============================================================================",
         f"# kgproc HyP3 + MintPy configuration for site '{name}'",
         f"# written by 'kgproc new-site' on {datetime.now():%Y-%m-%d %H:%M} from {root}",
         "# CHECK the tracks, windows and [site] lonlat before 'hyp3-submit'.",
         "# =============================================================================",
         'route = "hyp3"', "",
         "[site]", f"name = {_q(name)}"]
    if site_lonlat:
        L.append(f"lonlat = [{site_lonlat[0]}, {site_lonlat[1]}]      # structure of interest (lon, lat)")
    else:
        L.append("# lonlat = [lon, lat]      # structure of interest; used for local statistics - PLEASE SET")
    L += ["", "[paths]",
          f"work_dir      = {_q(site_root / 'opensource_work')}",
          f"export_dir    = {_q(site_root / 'opensource')}",
          f"sarscape_root = {_q(root)}           # read-only",
          "agent_dir     = ''"]
    if env_dir:
        L.append(f"env_dir       = {_q(env_dir)}      # shared Earthdata token")
    L.append("")
    for key, t in tr.items():
        L += [f"[tracks.{key}]",
              f"relative_orbit   = {t['track']}",
              f'pass_direction   = "{t["pass"]}"',
              f"swath            = {t['swath'] if t['swath'] else 0}" + ("" if t["swath"] else "      # NOT FOUND - set 1, 2 or 3"),
              f'reference_date   = "{t["reference_date"]}"',
              f"window_snwe      = {t['window']}",
              f"sarscape_dates   = {_q(_rel(t['cg'], root))}",
              f"sarscape_product = {_q(_rel(t['product'], root)) if t['product'] else _q('')}"]
        if t.get("sarscape_reference_lonlat"):
            L.append(f"sarscape_reference_lonlat = {t['sarscape_reference_lonlat']}")
        L.append(f"# {len(t['dates'])} dates {t['dates'][0]} .. {t['dates'][-1]}")
        for alt in t.get("alternatives", []):
            L.append(f"# other SARscape processing for this pass: {alt}")
        L.append("")
    if inv["decomposed"] and len(tr) == 2:
        L.append("[sarscape_decomposed]")
        for k, p in inv["decomposed"].items():
            L.append(f"{k:<8} = {_q(_rel(p, root))}")
        L.append("")
    L += ["[hyp3]",
          f'looks             = "{looks}"        # "5x1" (~20 m), "10x2" (~40 m), "20x4" (~80 m)',
          "connections       = 3            # each date with its 3 next dates",
          "annual_pairs      = true         # plus the pair closest to one year (330-400 days)",
          "annual_days       = [330, 400]",
          "apply_water_mask  = false",
          f'job_name_prefix   = "{tag}"',
          "keep_zips         = false",
          "wait_hours        = 24",
          'unwrap_error_correction = "no"',
          "max_credits       = 4000         # hyp3-submit refuses to spend more than this per call",
          "",
          "[mintpy]",
          'reference_lalo       = "auto"     # "auto" = pixel chosen by hyp3-diagnose; or [lat, lon]',
          'reference_mask       = "no"       # do not require the reference inside maskConnComp',
          'troposphere          = ["no"]     # add "pyaps" (ERA5) after kg set-cds-key',
          'gacos_dir            = ""',
          'weather_dir          = ""',
          "topographic_residual = true",
          'deramp               = "no"',
          f"geocode_snwe         = [{S}, {N}, {W}, {E}]",
          "geocode_step_deg     = 0.000125",
          "max_memory_gb        = 8",
          "min_tcoh_inversion   = 0.7",
          "min_num_pixel        = 1",
          "",
          "[mintpy.extra]       # any MintPy option, short or full name, e.g. tempBaseMax = 120",
          "",
          "[export]",
          "min_tcoh        = 0.7",
          "thin_cell_m     = 30",
          "max_points      = 200000",
          "sample_min_tcoh = 0.5",
          "sample_search_m = 25",
          "offset_scan_m   = 60",
          "offset_step_m   = 10",
          "",
          "[compare]",
          'reference     = "window"',
          "far_field_m   = 1000",
          "sample_points = 3000",
          "seed          = 0", ""]
    out = REPO / "sites" / tag / "config_hyp3.toml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L), encoding="utf-8")
    js = {"name": name, "sarscape_root": str(root), "created": datetime.now().isoformat(timespec="seconds"),
          "tracks": {k: {kk: (str(v) if isinstance(v, Path) else v) for kk, v in t.items() if kk != "dates"}
                     | {"n_dates": len(t["dates"]), "first": t["dates"][0], "last": t["dates"][-1]}
                     for k, t in tr.items()},
          "decomposed": {k: str(v) for k, v in inv["decomposed"].items()}, "all_reports": inv["all_reports"]}
    (out.parent / "site_inventory.json").write_text(json.dumps(js, indent=1, default=str))
    return out


def run(name: str, sarscape_root: str, site_root: str, env_dir: str | None = None, site_lonlat=None,
        asc_cg: str | None = None, dsc_cg: str | None = None, looks: str = "5x1",
        search: list[str] | None = None) -> Path:
    root = Path(sarscape_root)
    if not root.is_dir():
        raise SystemExit(f"SARscape root not found: {root}")
    inv = discover(root, {"ascending": asc_cg, "descending": dsc_cg}, search)
    if search:
        print(f"  searched only: {', '.join(search)}")
    print(f"  CG reports found: {len(inv['all_reports'])}")
    for key, t in inv["tracks"].items():
        print(f"  {key:<11} track {t['track']}  IW{t['swath']}  {len(t['dates'])} dates "
              f"{t['dates'][0]}..{t['dates'][-1]}  ref {t['reference_date']}")
        print(f"              window S,N,W,E = {t['window']}")
        print(f"              product: {t['product']}")
        print(f"              SARscape reference (lon, lat): {t.get('sarscape_reference_lonlat')}")
        for alt in t["alternatives"]:
            print(f"              (also found: {alt})")
    for k, p in inv["decomposed"].items():
        print(f"  decomposed {k}: {p}")
    out = write_config(name, root, Path(site_root), Path(env_dir) if env_dir else None, site_lonlat, inv, looks)
    print(f"\n  configuration written: {out}\n  check it, then:  kgs {out.parent.name} check")
    return out
