"""Website connector for the multisite InSAR page (WordPress must-use plugin "msai-map").

WordPress only queues visitors' questions. One connector per site runs on the computer that holds
the data (started by 'msai web'), asks WordPress for the next question of ITS site over outgoing
HTTPS (no open port is needed), runs the deterministic tools and the local model, and posts the
answer back. It also uploads the site description (datasets, named structures) and the point layers
shown on the map whenever a product changes.

The existing Kali Gandaki pages (kali/v1, kali/v2) are not touched: this connector talks to msai/v1.

The bridge key comes from MSAI_BRIDGE_KEY or from <MSAI_ROOT>/work/env/bridge_key.dpapi, written
by 'msai web-key' and encrypted with Windows DPAPI for the current Windows account.
"""
from __future__ import annotations

import getpass
import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import numpy as np

from .config import SiteNotChosen, msai_root, settings, shared

USER_AGENT = "MultisiteInSARBridge/1.0 (+https://e2e-future.org)"
EXIT_DATA_CHANGED = 3
HEADER = "X-MSAI-Bridge-Key"


# =========================================================================== settings, log
def cfg() -> dict:
    try:
        return settings().raw.get("web", {})
    except SiteNotChosen:
        return shared().get("web", {})


def site_key() -> str:
    try:
        return settings().site_key
    except SiteNotChosen:
        return ""


def site() -> str:
    url = str(cfg().get("site", "")).rstrip("/")
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname or u.path not in ("", "/"):
        raise RuntimeError("Set [web] site in msai.toml to the HTTPS root of the website, e.g. https://e2e-future.org")
    return url


def namespace() -> str:
    return str(cfg().get("namespace", "msai/v1")).strip("/")


def page_url() -> str:
    return f"{site()}/{str(cfg().get('page', 'multisiteai')).strip('/')}/"


def common_dir() -> Path:
    """Folder shared by all sites (bridge key, supervisor log): <MSAI_ROOT>/work."""
    return msai_root() / "work"


def log(message: str) -> None:
    tag = site_key()
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {('[' + tag + '] ') if tag else ''}{message}"
    print(line, flush=True)
    try:
        if tag:
            path = settings().writable(settings().work_root / "web" / "web.log")
        else:
            path = common_dir() / "web" / "supervisor.log"
            path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


# =========================================================================== bridge key (DPAPI)
def _key_file() -> Path:
    return common_dir() / "env" / "bridge_key.dpapi"


def _dpapi(data: bytes, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("Encrypted key storage needs Windows; set MSAI_BRIDGE_KEY instead.")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    flags = 0x01                                   # CRYPTPROTECT_UI_FORBIDDEN
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(blob_in), ctypes.c_wchar_p("msai bridge key"), None, None,
                                      None, flags, ctypes.byref(blob_out))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, flags,
                                        ctypes.byref(blob_out))
    if not ok:
        raise OSError("Windows DPAPI failed (key stored by another Windows account?)")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def save_key() -> None:
    key = getpass.getpass("Paste the bridge key (input stays hidden), then Enter: ").strip()
    if len(key) < 40:
        raise SystemExit("That does not look like the bridge key (too short). Nothing saved.")
    path = _key_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_dpapi(key.encode("utf-8"), protect=True))
    log(f"Bridge key stored encrypted for this Windows account in {path}")


def load_key() -> str:
    key = os.environ.get("MSAI_BRIDGE_KEY", "").strip()
    if key:
        return key
    if _key_file().is_file():
        return _dpapi(_key_file().read_bytes(), protect=False).decode("utf-8").strip()
    raise RuntimeError("No bridge key. Run 'msai web-key' once and paste the key from WordPress "
                       "(Tools > Multisite InSAR AI Bridge).")


# =========================================================================== HTTP
_CONTEXT = None


def tls_context():
    """Certificate checks through the Windows certificate store (as browsers do), via truststore."""
    global _CONTEXT
    if _CONTEXT is None:
        import ssl
        try:
            import truststore
        except ImportError:
            try:
                from pip._vendor import truststore      # copy shipped with pip
            except ImportError:
                truststore = None
        _CONTEXT = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT) if truststore else ssl.create_default_context()
    return _CONTEXT


def call(path: str, payload: dict, timeout: int = 40) -> dict:
    """POST to the plugin API (msai/v1); the site key is added to every request."""
    url = f"{site()}/wp-json/{namespace()}/{path}"
    body = {"site": site_key(), **payload}
    data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    req = Request(url, data=data, method="POST", headers={
        HEADER: load_key(), "Content-Type": "application/json", "User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=timeout, context=tls_context()) as resp:
            return json.load(resp)
    except HTTPError as exc:
        detail = exc.read(400).decode("utf-8", "replace")
        raise RuntimeError(f"Website answered HTTP {exc.code} for {path}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Cannot reach the website ({path}): {exc.reason}") from exc


def status() -> dict:
    req = Request(f"{site()}/wp-json/{namespace()}/status", headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=25, context=tls_context()) as r:
        return json.load(r)


# =========================================================================== site description
def datasets() -> list[str]:
    order = cfg().get("datasets") or list(settings().products)
    return [k for k in order if k in settings().products]


def _ring(geom, tolerance=0.00002) -> dict | None:
    import shapely
    g = geom.simplify(tolerance) if geom.geom_type in ("Polygon", "MultiPolygon") else geom
    try:
        return json.loads(shapely.to_geojson(g, indent=None))
    except Exception:                                   # noqa: BLE001
        return None


def site_meta() -> dict:
    """What the page needs to show this site: name, view, datasets, named structures."""
    from .data import raw_stack
    from .sites import register
    s = settings()
    rows, lons, lats = [], [], []
    for key in datasets():
        p = s.products[key]
        try:
            S = raw_stack(key)
        except Exception as exc:                        # noqa: BLE001
            log(f"Dataset '{key}' cannot be read and is not offered on the page: {exc}")
            continue
        ok = np.isfinite(S.lon) & np.isfinite(S.lat)
        lons += [float(np.nanpercentile(S.lon[ok], 1)), float(np.nanpercentile(S.lon[ok], 99))]
        lats += [float(np.nanpercentile(S.lat[ok], 1)), float(np.nanpercentile(S.lat[ok], 99))]
        rows.append({"key": key, "label": p.label, "kind": p.kind, "method": p.method, "geometry": p.geometry,
                     "points": int(S.n), "first": S.dates[0].date().isoformat(),
                     "last": S.dates[-1].date().isoformat(), "observations": int(len(S.dates)),
                     "unit": "mm/yr"})
    structures = []
    for z in register():
        if z["geometry"] is None:
            continue
        g = _ring(z["geometry"])
        if g:
            structures.append({"type": "Feature", "geometry": g, "properties": {
                "name": z["name"], "label": z["label"], "kind": z["kind"], "group": z["group"]}})
    view = s.raw.get("web", {}).get("view", {})
    bbox = view.get("bbox") or ([min(lons), min(lats), max(lons), max(lats)] if lons else None)
    return {"label": s.name, "description": s.site.get("description", s.name),
            "reference": [s.site.get("reference_lon"), s.site.get("reference_lat")],
            "reference_name": s.reference_name, "bbox": bbox, "zoom": view.get("zoom"),
            "datasets": rows, "structures": {"type": "FeatureCollection", "features": structures[:60]},
            "note": s.site.get("web_note", "")}


def register_site() -> dict:
    meta = site_meta()
    reply = call("worker/register", {"meta": meta}, 60)
    log(f"Site description sent: {len(meta['datasets'])} datasets, "
        f"{len(meta['structures']['features'])} named structures.")
    return reply


# =========================================================================== map layers
def _state_file() -> Path:
    return settings().work_root / "web" / "published.json"


def fingerprints() -> dict:
    from .data import fingerprint
    fp = {k: fingerprint(k) for k in datasets()}
    fp["_register"] = str(settings().sites_file.stat().st_mtime_ns) if settings().sites_file.is_file() else ""
    # optional products (open-source results) that appear later trigger a restart, which adds them
    fp["_optional"] = "|".join(f"{k}:{p.path.is_file()}" for k, p in settings().all_products.items() if p.optional)
    return fp


def _publish_selection(S) -> np.ndarray:
    """Rows to upload: every point inside a named structure, then a random sample up to the limit.

    The order is shuffled, so the first points the page receives for any map view are a fair sample.
    The agent always analyses ALL points; only the map display is thinned.
    """
    import shapely
    from .sites import register
    limit = int(cfg().get("publish_max_points", 60000))
    rng = np.random.default_rng(0)
    ok = np.flatnonzero(np.isfinite(S.lon) & np.isfinite(S.lat))
    if len(ok) <= limit:
        return rng.permutation(ok)
    inside = np.zeros(S.n, bool)
    for z in register():
        if z["geometry"] is not None:
            inside |= shapely.contains_xy(z["geometry"].buffer(0.0005), S.lon, S.lat)
    keep = ok[inside[ok]][:limit]
    rest = ok[~inside[ok]]
    extra = rng.choice(rest, min(len(rest), limit - len(keep)), replace=False) if len(keep) < limit else []
    return rng.permutation(np.concatenate([keep, extra]).astype(int))


def publish_layers(force: bool = False) -> None:
    """Upload point positions and SARscape velocities for every product that changed."""
    from .data import raw_stack
    if not cfg().get("publish_points", True):
        log("Map layers not uploaded ([web] publish_points = false).")
        return
    state_path = _state_file()
    state = json.loads(state_path.read_text()) if state_path.is_file() else {}
    for key, fp in fingerprints().items():
        if key.startswith("_") or (not force and state.get(key) == fp):
            continue
        S = raw_stack(key)
        rows = []
        for i in _publish_selection(S):
            v, c = float(S.velocity[i]), float(S.coherence[i])
            rows.append([round(float(S.lon[i]), 7), round(float(S.lat[i]), 7),
                         round(v, 3) if np.isfinite(v) else None, round(c, 3) if np.isfinite(c) else None,
                         str(S.scatterer[i])[:20], int(i)])
        total = 0
        for start in range(0, len(rows), 400):
            reply = call("worker/ingest", {"dataset": key, "rows": rows[start:start + 400], "reset": start == 0,
                                           "total": S.n}, 90)
            total = int(reply.get("uploaded_count", total))
        state[key] = fp
        settings().writable(state_path).write_text(json.dumps(state, indent=1))
        log(f"Map layer '{key}' updated on the website: {total} of {S.n} points.")


# =========================================================================== analyses for website jobs
def _inverse(x, y):
    from .data import _transformer
    return _transformer(settings().site["metric_crs"], "EPSG:4326").transform(x, y)


def _outline(lon: np.ndarray, lat: np.ndarray, buffer_m: float = 40.0) -> dict:
    """Buffered convex hull of a cluster, as a GeoJSON polygon (WGS84)."""
    import shapely
    from .data import to_metric
    x, y = to_metric(lon, lat)
    hull = shapely.multipoints(np.column_stack([x, y])).convex_hull.buffer(buffer_m, quad_segs=4).simplify(3)
    xs, ys = np.asarray(hull.exterior.coords).T
    lo, la = _inverse(xs, ys)
    ring = [[round(float(a), 6), round(float(b), 6)] for a, b in zip(lo, la)][:239]
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return {"type": "Polygon", "coordinates": [ring]}


def _global(key: str, correction: str) -> tuple[dict, list]:
    """Strongest candidate clusters of one product, with outlines for the map."""
    from . import tools
    from .data import first_valid_zero, stack
    from .screening import persistence, tables
    table, summary = tables(key, correction)
    S = stack(key, correction)
    window = np.nanmedian(first_valid_zero(S.D), axis=0)
    stats = {"dataset": key, "label": S.product.label, "scope": "whole analysis window", "correction": correction,
             "first_date": S.dates[0].date().isoformat(), "last_date": S.dates[-1].date().isoformat(),
             "observations": int(len(S.dates)),
             "series": [[d.date().isoformat(), round(float(v), 2)] for d, v in zip(S.dates, window) if np.isfinite(v)],
             "series_label": "median of all points in the product",
             "point_count": int(S.n), "clusters": int(len(summary)),
             "cluster_points": int((table.cluster_id > 0).sum()), "persistence": persistence(key)}
    annotations = []
    if len(summary):
        top = summary.loc[summary.median_velocity.abs().sort_values(ascending=False).index].head(3)
        rows = []
        for rank, (_, row) in enumerate(top.iterrows(), start=1):
            ids = table.point_id[table.cluster_id == row.cluster_id].to_numpy()
            info = tools.cluster_series(key, int(row.cluster_id), correction)
            rows.append({"rank": rank, "cluster_id": int(row.cluster_id), "point_count": int(row.point_count),
                         "median_velocity_mm_yr": round(float(row.median_velocity), 2),
                         "distance_to_reference_m": info.get("distance_to_reference_m"),
                         "direction_from_reference": info.get("direction_from_reference"),
                         "elevation_median_m": (round(float(row.elevation_median_m))
                                                if np.isfinite(row.elevation_median_m) else None),
                         "registered_sites": info.get("registered_sites"),
                         "rate_after_elevation_adjustment": (info.get("median_rate_same_points_after_elevation_adjustment")
                                                             or {}).get("rate_mm_yr")})
            annotations.append({"type": "Feature", "geometry": _outline(S.lon[ids], S.lat[ids]), "properties": {
                "dataset": key, "rank": rank, "metric": "velocity", "count": int(row.point_count),
                "value": round(float(row.median_velocity), 2),
                "title": f"{key}: candidate cluster {int(row.cluster_id)} (rank {rank})"}})
        stats["strongest_clusters"] = rows
    return stats, annotations


# =========================================================================== conversation
GREETING = r"^\s*(hi+|hello+|hey|hallo|ciao|namaste|namaskar|good (morning|afternoon|evening|day)|greetings)\b"
HOW_ARE = r"\bhow are (you|u)\b|\bhow is it going\b"
THANKS = r"\b(thanks|thank you|thx|grazie|dhanyabad|dhanyavad)\b"
CAPABILITY = (r"\bwhat\b.{0,25}\b(information|info|data|can|could|do you|kind)\b|\bwho are you\b|"
              r"\bwhat is this\b|\bhelp\b|\bhow (do|can|to) (i )?(use|ask)\b|"
              r"\bexplain\b.{0,15}\b(yourself|tool|this)\b|\babout (you|this)\b")
ANALYSIS = (r"analy|cluster|rate|velocit|displac|deform|subsid|uplift|settle|time ?series|zone|point|area|trend|"
            r"move|motion|landslide|erosion|deposit|headworks|spillway|intake|basin|dam|powerhouse|tunnel|compare|"
            r"bridge|crest|abutment|pier|deck|reservoir|structure|switchyard|"
            r"strongest|largest|where|since|mm")


def conversation(question: str) -> str | None:
    """Short replies to greetings and 'what can you do' questions (no analysis, no model)."""
    q = question.lower().strip()
    if re.search(ANALYSIS, q):
        return None
    greet, how, thanks, cap = (bool(re.search(p, q)) for p in (GREETING, HOW_ARE, THANKS, CAPABILITY))
    if not (greet or how or thanks or cap):
        return None
    if thanks and not (greet or how or cap):
        return "You're welcome. Draw another area, pick a structure or ask about the whole analysis window whenever you like."
    opening = "Hello! " if greet else ""
    if how:
        opening += "I'm running and ready to analyse. "
    return opening + help_text()


def help_text() -> str:
    from .data import raw_stack
    from .sites import register
    s = settings()
    lines, first, last = [], [], []
    for key in datasets():
        try:
            S = raw_stack(key)
            lines.append(f"{s.products[key].label} ({S.n:,} points)")
            first.append(S.dates[0]); last.append(S.dates[-1])
        except Exception:                               # noqa: BLE001
            continue
    period = f"{min(first):%B %Y} to {max(last):%B %Y}" if first else "the processed period"
    named = [z["name"] for z in register() if z["geometry"] is not None]
    return (
        f"I am the InSAR assistant for {s.name}. I answer questions about ground and structure motion at "
        f"{s.site.get('description', s.name)}, measured by Sentinel-1 radar satellites from {period}. "
        f"Products: {'; '.join(lines)}.\n\n"
        "What you can ask:\n"
        + (f"- Pick a named structure ({', '.join(named[:10])}) and ask, for example, 'How has it moved?'.\n" if named else "")
        + "- Draw a rectangle, polygon, line or marker on the map, choose a product and ask, for example, "
        "'How has this area moved since 2020?'. You get the median displacement history, the rate with its "
        "95% interval, and the rate after removing the signal that follows elevation.\n"
        "- Choose the whole analysis window and ask, for example, 'Where are the strongest candidate clusters?'. "
        "Add 'show them on the map' if you want them outlined on the map.\n\n"
        "Limits: these are screening measurements in mm and mm/yr. I cannot judge whether a structure is "
        "safe, predict failures, or use data other than these products."
    )


MAP_WORDS = (r"\b(map|outline\w*|circle\w*|mark\w*|highlight\w*|locate|location|show (me )?where|"
             r"draw\w*|polygon\w*|delineat\w*|annotat\w*)\b")
BANNED = r"\b(hazard\w*|safe|safety|unsafe|danger\w*|risk\w*|failure|fail|collapse\w*|stable|stability)\b"


def wants_map(question: str) -> bool:
    return bool(re.search(MAP_WORDS, question.lower()))


def _numbers(value) -> list[float]:
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (int, float)):
        return [abs(float(value))]
    if isinstance(value, dict):
        return [n for v in value.values() for n in _numbers(v)]
    if isinstance(value, (list, tuple)):
        return [n for v in value for n in _numbers(v)]
    return [abs(float(n)) for n in re.findall(r"\d+(?:\.\d+)?", str(value))]


def check_narrative(text: str, evidence: str) -> tuple[str, list[str]]:
    """Drop sentences about hazard, safety or a numbered point (single points are answered without the model).

    Reports years, and values in mm or mm/yr, that do not occur in the results.
    """
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    kept = [x for x in sentences if not re.search(BANNED, x.lower()) and not re.search(r"\bpoint\s+#?\d", x.lower())]
    body = " ".join(kept)
    allowed = set(re.findall(r"\b(?:19|20)\d{2}\b", evidence))
    wrong = {y for y in re.findall(r"\b(?:19|20)\d{2}\b", body) if y not in allowed}
    measured = _numbers(json.loads(evidence).get("results"))
    for found in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)(?=\s*(?:±|\+/-|to|and|-|–)?\s*(?:\d+(?:\.\d+)?)?\s*mm\b)", body):
        half = 0.5 * 10.0 ** -len(found.partition(".")[2])
        if not any(abs(float(found) - m) <= half + 1e-9 for m in measured):
            wrong.add(f"{found} mm")
    return body, sorted(wrong)


WEB_NOTE = """
The question comes from a visitor of a public web page. 'direct_answer' has already been shown to the visitor.
Write a short explanation that adds to it: what differs between the products and what limits the result.
Do not repeat the list of rates, do not contradict direct_answer, and answer only the question that was asked.
Zero candidate clusters means that no group of points passed the screening; it does not mean that nothing moves.
Use only the dates in first_date and last_date. Do not write about hazards, safety or risk at all; a fixed note on
that is added below your text. At most 120 words, plain sentences, no title.
"""


def _line_for(key: str, r: dict) -> str:
    if r.get("status") != "success":
        return f"{key}: {r.get('message', 'no result')}"
    adj = (r.get("median_rate_same_points_after_elevation_adjustment") or {}).get("rate_mm_yr")
    mr = r["median_rate"]
    where = r.get("selection") or f"in {r.get('label', r.get('site', ''))}"
    return (f"{key}: {r['points']} points {where}; median rate {mr['rate_mm_yr']:+.1f} "
            f"+/- {mr['ci95_mm_yr']:.1f} mm/yr ({r['first_date']} to {r['last_date']})"
            + (f"; after elevation adjustment {adj:+.1f} mm/yr" if adj is not None else ""))


def _place(key: str, name: str) -> dict:
    """One registered structure in one product, raw and elevation-adjusted."""
    from . import tools
    r = tools.run("site", key, site=name, correction="none")
    if r.get("status") == "success":
        from .data import first_valid_zero, stack
        from .sites import get as get_site, members, rate_with_interval
        A = stack(key, "elevation")
        m = members(A, get_site(r["site"])["geometry"])
        r["median_rate_same_points_after_elevation_adjustment"] = tools._clean(
            rate_with_interval(A.t, np.nanmedian(first_valid_zero(A.D[m]), axis=0)))
    r["dataset"] = key
    r["point_count"] = r.get("points", 0)
    return r


def _plain(text: str) -> dict:
    return {"answer": text, "error": False, "statistics": [], "annotations": []}


def handle(job: dict) -> dict:
    from . import llm, tools, webqa
    from .agent import compact
    from .guard import scope as scope_gate
    data = job.get("input") or {}
    question = str(data.get("question", ""))[:600]
    _, now = webqa.split_follow_up(question)
    reply = conversation(now)
    if reply:
        return _plain(reply)
    refusal = scope_gate(now)
    if refusal:
        return _plain(refusal)
    other = webqa.other_site(now, site_key())
    if other:
        return _plain(f"That question is about {other}, and I only hold the measurements of {settings().name}. "
                      f"Choose {other} above the map and ask again.")
    requested = str(data.get("dataset", "all"))
    if requested not in ("all", "all_available") and requested not in settings().products:
        return {**_plain(f"Unknown product '{requested}' for {settings().name}."), "error": True}
    single = webqa.point_answer(question, requested)
    if single:
        return _plain(single)
    scope = data.get("scope") or ("selection" if data.get("geometry") else "global")
    todo = webqa.route(question, scope, str(data.get("structure", "")))
    kind = todo["kind"]
    if kind == "help":
        return _plain(help_text())
    if kind == "off_topic":
        return _plain(webqa.OFF_TOPIC)
    keys = webqa.products_for(now, requested)
    low = now.lower()
    correction = "none" if any(w in low for w in ("raw", "uncorrected", "without adjust")) else "elevation"
    stats, annotations, lines = [], [], []

    if kind in ("selection", "area", "structure"):
        texts = []
        for name in todo.get("names", [""]):
            rows = []
            for key in keys:
                if kind == "structure":
                    r = _place(key, name)
                else:
                    geometry, radius = data.get("geometry"), float(data.get("radius_m") or 200)
                    if kind == "area":
                        geometry, radius = {"type": "Point", "coordinates": list(todo["lonlat"])}, float(todo["radius_m"])
                    r = tools.run("selection", key, geometry=geometry, radius_m=radius, correction="none")
                    r["dataset"], r["point_count"] = key, r.get("points", 0)
                rows.append(r)
                lines.append(_line_for(key, r))
            stats += rows
            title = ("The drawn area" if kind == "selection" else
                     f"Within {todo['radius_m']:.0f} m of {todo['lonlat'][0]}, {todo['lonlat'][1]}" if kind == "area" else
                     next((r["label"] for r in rows if r.get("label") and r.get("site")), name))
            texts.append(webqa.area_text(title, rows))
        direct = "\n".join(texts)
    elif kind == "clusters":
        for key in keys:
            try:
                st, ann = _global(key, correction)
            except Exception as exc:                       # keep the other products
                st, ann = {"dataset": key, "status": "error", "message": str(exc)}, []
            stats.append(st)
            annotations.extend(ann)
            if "clusters" in st:
                lines.append(f"{key} ({'elevation-adjusted' if correction == 'elevation' else 'raw'}): "
                             f"{st['clusters']} candidate clusters, {st['cluster_points']} points")
            else:
                lines.append(f"{key}: {st.get('message', 'no result')}")
        direct = webqa.clusters_text(stats)
    else:
        for key in keys:
            if kind == "cluster":
                stats += [{**tools.run("cluster_series", key, cluster_id=i, correction=correction), "dataset": key} for i in todo["ids"]]
            else:
                action = {"elevation": "elevation_check", "zones": "zones", "overview": "inspect"}[kind]
                stats.append({**tools.run(action, key), "dataset": key})
        direct = {"cluster": webqa.cluster_text, "elevation": webqa.elevation_text, "zones": webqa.zones_text,
                  "overview": webqa.overview_text}[kind](stats)
    if not wants_map(now):
        annotations = []
    evidence = json.dumps({"site": settings().name, "question": now, "direct_answer": direct,
                           "results": [compact(s) for s in stats]}, default=str)
    narrative = ""
    try:
        model, _ = llm.models()
        client = llm.client()
        prompt = evidence
        for _ in range(2):
            narrative, wrong = check_narrative(llm.chat(client, model, llm.REPORT_RULES + WEB_NOTE, prompt), evidence)
            if not wrong:
                break
            prompt = evidence + (f"\nYour previous text used years or values that are not in the results ({', '.join(wrong)}). "
                                 "Rewrite it.")
        else:
            narrative = "(The written explanation was withheld because it did not match the measured dates or values.)"
    except Exception as exc:                               # noqa: BLE001
        narrative = f"(The local model could not write an explanation: {exc})"
    footer = ["", *(["--- Measured values (deterministic tools, not independently validated) ---", *lines] if lines else []),
              "Screening results only: shared atmosphere, the reference point and elevation-correlated delay can "
              "produce coherent motion. No hazard or safety statement is made."]
    return {"answer": direct + "\n\n" + narrative.strip() + "\n" + "\n".join(footer), "error": False,
            "statistics": [s for s in stats if s.get("series")][:24], "annotations": annotations[:24]}


# =========================================================================== worker loop
def _heartbeat(stop: threading.Event, every: int) -> None:
    while not stop.wait(every):
        try:
            call("worker/ping", {}, 20)
        except Exception as exc:                           # noqa: BLE001
            log(f"Heartbeat failed: {str(exc)[:160]}")


def busy_flag() -> Path:
    """Exists while a website question is being answered (the supervisor waits before restarting)."""
    return settings().work_root / "web" / "busy.flag"


def serve() -> int:
    c = cfg()
    log(f"Website connector starting for {page_url()} (site '{site_key()}')")
    call("worker/ping", {}, 20)
    log("Website reached; bridge key accepted.")
    try:
        register_site()
        publish_layers()
    except Exception as exc:                               # noqa: BLE001
        log(f"Site description or map layer upload failed (will retry after the next restart): {str(exc)[:200]}")
    busy_flag().unlink(missing_ok=True)
    start_fp = fingerprints()
    stop = threading.Event()
    threading.Thread(target=_heartbeat, args=(stop, int(c.get("heartbeat_seconds", 30))), daemon=True).start()
    poll, check_every = float(c.get("poll_seconds", 4)), 60 * float(c.get("data_check_minutes", 10))
    last_check = time.time()
    log("Waiting for questions from the website.")
    try:
        while True:
            try:
                reply = call("worker/next", {}, 40)
                job_id = reply.get("job_id")
                if job_id:
                    log(f"Question {job_id[:8]}: {str((reply.get('input') or {}).get('question', ''))[:80]}")
                    settings().writable(busy_flag()).write_text(job_id)
                    try:
                        try:
                            result = handle(reply)
                        except Exception as exc:           # noqa: BLE001
                            result = {"answer": "Analysis failed: " + str(exc)[:500], "error": True,
                                      "statistics": [], "annotations": []}
                            log(f"Question {job_id[:8]} failed: {exc!r}")
                        result["job_id"] = job_id
                        call("worker/result", result, 60)
                        log(f"Answer {job_id[:8]} sent.")
                    finally:
                        busy_flag().unlink(missing_ok=True)
                    continue
            except Exception as exc:                       # noqa: BLE001
                log(f"Connection problem: {str(exc)[:200]}")
                time.sleep(20)
            if time.time() - last_check > check_every:
                last_check = time.time()
                if fingerprints() != start_fp:
                    log("Products, settings or named structures changed: restarting to rebuild and re-upload.")
                    return EXIT_DATA_CHANGED
            time.sleep(poll)
    finally:
        stop.set()


def check() -> None:
    log(f"Website page: {page_url()}")
    st = status()
    mine = (st.get("sites") or {}).get(site_key(), {})
    log(f"Public status: site '{site_key()}' online={mine.get('online')}, layers={mine.get('layers')}")
    log(f"Ping with bridge key: {call('worker/ping', {}, 20)}")
    state = json.loads(_state_file().read_text()) if _state_file().is_file() else {}
    for key, fp in fingerprints().items():
        if not key.startswith("_"):
            log(f"Layer {key}: {'up to date' if state.get(key) == fp else 'will be uploaded'}")
