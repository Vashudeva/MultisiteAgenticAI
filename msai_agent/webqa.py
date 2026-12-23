"""What a question typed on the web page asks for, and a direct answer written from the measurements.

The page sends a scope (whole window, picked structure, drawn area) and a question. route() reads the question
itself: a named structure, a numbered point or cluster, coordinates, elevation, zones or clusters decide which tool
runs. The first paragraph of every answer comes from here, from the tool results, never from the language model.
"""
from __future__ import annotations

import re

from .config import settings

FOLLOW_UP = r'^Follow-up to my earlier question "(.*)": (.*)$'       # written by the web page (app.js)


def _two(value) -> str:
    return "not given" if value is None else f"{value:.2f}"


def _direction(product, rate: float) -> str:
    if abs(rate) < 0.05:
        return "no measurable motion"
    if product.kind == "vertical":
        return "upwards" if rate > 0 else "downwards"
    if product.kind == "east":
        return "towards the east" if rate > 0 else "towards the west"
    return "towards the satellite" if rate > 0 else "away from the satellite"


def point_answer(question: str, dataset: str = "all") -> str | None:
    """Answer about numbered measurement points, written from the tool results without the language model.

    None if the question names no point. A follow-up ("is it seasonal?") refers to the point of the earlier question.
    """
    from . import tools
    from .guard import datasets_in, ids_in, wants_correction
    earlier, now = split_follow_up(question)
    ids = ids_in(now, "point")
    if not ids and earlier and re.search(r"\b(it|its|(this|that|the|same) point)\b", now.lower()):
        ids = ids_in(earlier, "point")
    if not ids:
        return None
    s = settings()
    keys = datasets_in(now) or datasets_in(earlier) or ([dataset] if dataset in s.products else [])
    if not keys:
        return (f"Every product has its own point numbers, so please name the product as well, for example "
                f"'How fast is {next(iter(s.products)).replace('_', ' ')} point {ids[0]} moving?'. Products of {s.name}: "
                + "; ".join(p.label for p in s.products.values()) + ".")
    correction = "elevation" if wants_correction(now) else "none"
    wants_break = re.search(r"\bchang\w*|\bbreak\w*|sudden|speed(ed|ing)? up|slow\w* down|accelerat\w*", now.lower())
    text, lines = [], []
    for key in keys[:4]:
        product = s.products[key]
        for pid in ids[:3]:
            p = tools.run("point", key, point_id=pid, correction=correction)
            r = tools.run("seasonal", key, point_id=pid, correction=correction) if p.get("status") == "success" else {}
            if r.get("status") != "success":
                text.append(f"{product.label}, point {pid}: {(r or p).get('message') or (r or p).get('error') or 'no result'}")
                continue
            rate, ci, amp = r["trend_mm_yr"], r["trend_ci95_mm_yr"], r["annual_amplitude_mm"]
            sure = "" if abs(rate) > ci else " The interval includes zero, so this is not a significant motion."
            text.append(
                f"{product.label}, point {pid} at {s.name} moves at {rate:+.1f} mm/yr (95% interval +/- {ci:.1f}), "
                f"{_direction(product, rate)}, from {p['first_date']} to {p['last_date']}.{sure} "
                f"The annual cycle has an amplitude of {amp:.1f} mm. The coherence is {_two(p['coherence'])}, and the point is "
                f"{round(p['distance_to_reference_m'], -1):.0f} m {p['direction_from_reference']} of {s.reference_name}.")
            if wants_break:
                c = tools.run("changepoint", key, point_id=pid, correction=correction)
                if c.get("status") == "success":
                    better = c["bic_improvement"] > 10
                    text[-1] += (f" The best candidate date for a change of rate is {c['candidate_break_date']} "
                                 f"({c['rate_before_mm_yr']:+.1f} mm/yr before, {c['rate_after_mm_yr']:+.1f} mm/yr after); two rates "
                                 f"{'fit clearly better than' if better else 'do not fit clearly better than'} one. This is exploratory.")
            cluster = p.get("cluster_after_elevation_adjustment" if correction == "elevation" else "cluster_raw")
            lines.append(f"{key} point {pid} ({tools.LABEL[correction]}): linear rate {p['fitted_velocity_mm_yr']:+.2f} mm/yr, "
                         f"rate with annual term {rate:+.2f} +/- {ci:.2f} mm/yr, product file {_two(p['reported_velocity_mm_yr'])} mm/yr, "
                         f"{p['observations']} dates, candidate cluster: {cluster or 'none'}")
    if not lines:
        return "\n".join(text)
    return "\n".join(text) + "\n\n--- Measured values (deterministic tools, not independently validated) ---\n" + "\n".join(lines) \
        + ("\nA single point can be noisy; compare it with its neighbours. Motion is relative to the product's reference point. "
           "No hazard or safety statement is made.")


def split_follow_up(question: str) -> tuple[str, str]:
    """(earlier question, question asked now)"""
    m = re.match(FOLLOW_UP, question, flags=re.S)
    return (m.group(1), m.group(2)) if m else ("", question)


# Words that make a question one about the measurements (whole words, common endings allowed).
MEASURE = (r"\b(analy[sz]\w*|clusters?|rates?|velocit\w*|displac\w*|deform\w*|subsid\w*|uplift\w*|settl\w*|time ?series|"
           r"zones?|points?|areas?|trends?|mov(e|es|ed|ing|ement|ements)|motions?|landslides?|erosion|slopes?|headworks|"
           r"spillway|intakes?|basins?|dams?|walls?|powerhouse|power station|tunnels?|compar\w*|bridges?|crest|reservoirs?|"
           r"structures?|strongest|largest|fastest|fast|mm|sink\w*|ris(e|es|ing)|stable|stability|chang\w*|season\w*|annual|"
           r"histor\w*|coheren\w*|elevation|kappa|gradient|insar|sar|sentinel\w*|datasets?|products?|layers?|sarscape|envi|hyp3|"
           r"mintpy|ascending|descending|vertical|east|west|ground|measure\w*|overview|summar\w*|results?|data)\b")
REFERS_BACK = r"\b(it|its|this|that|they|them|there|same|why|what about|how about|and)\b"
CLUSTER = r"\bclusters?\b|\bstrongest\b|\blargest\b|\bfastest\b|\bhot ?spots?\b|\bmost (active|motion|movement)\b"
ELEVATION = r"\bkappa\b|\bgradient\b|\belevation (check|effect|depend\w*|correlat\w*)\b|\bvelocity[- ]elevation\b|\btopograph\w* effect\b"
ZONES = r"\bdouble[- ]differences?\b|\b(all|each|every|between|the) (the )?zones\b"
ABOUT_ME = r"\b(who|what) (are|r) (you|u)\b|\bwhat (can|do) (you|i)\b|\byourself\b|\bhow (do|can) i (use|ask)\b"
OFF_TOPIC = ("I can only answer questions about the InSAR measurements of these sites, so I have no answer to that. "
             "Try, for example: How is the dam moving? Where are the strongest clusters? How fast is vertical point 100 moving?")

# Words by which a question names a case site. Used to refuse a question meant for another site.
CASE_SITES = {
    "cancano": ("Cancano II and San Giacomo dams (Italy)", r"\bcancano\b|\b(san |s\.? ?)giacomo\b|\bvaldidentro\b|\bitaly\b"),
    "indirasagar": ("Indira Sagar dam and Jagmurti bridge (India)", r"\bindira ?sagar\b|\bjag ?murti\b|\bindia\b"),
    "kaligandaki": ("Kali Gandaki A (Nepal)", r"\bkali ?gandaki\b|\bnepal\b"),
}


def other_site(question: str, own: str) -> str | None:
    """Name of another case site if the question names it and not this one."""
    low = question.lower()
    named = [k for k, (_, pattern) in CASE_SITES.items() if re.search(pattern, low)]
    return CASE_SITES[named[0]][0] if named and own not in named and own in CASE_SITES else None


def structures_in(question: str) -> list[str]:
    """Registered structures named in the question; 'the dam' or 'the bridge' means every structure of that kind."""
    from .sites import names_in_text, register
    found = names_in_text(question)
    if not found:
        found = [z["name"] for z in register() if re.search(rf"\b{re.escape(z['kind'])}s?\b", question.lower())
                 and z["kind"] in ("dam", "bridge", "powerhouse")]
    # 'the bridge zone Z3' names the bridge and its zone: keep the more precise one
    zones = [n for n in found if "zone" in n.lower()]
    if zones and len(zones) < len(found):
        parents = {z["name"] for z in register() if z["kind"] in ("bridge", "asset")}
        found = [n for n in found if n not in parents]
    return found


def products_for(question: str, requested: str) -> list[str]:
    """Products named in the question; otherwise those shown on the map (requested: a key or 'all')."""
    from .guard import OPEN_SOURCE_WORDS, _is_open_source, datasets_in
    s = settings()
    named = [k for k in datasets_in(question) if k in s.products]
    if named:
        return named
    keys = [requested] if requested in s.products else list(s.products)
    low = question.lower()
    is_os, is_envi = bool(re.search(OPEN_SOURCE_WORDS, low)), bool(re.search(r"\bsarscape\b|\benvi\b", low))
    if is_os != is_envi:
        keys = [k for k in s.products if _is_open_source(k, s.products[k]) == is_os] or keys
    return keys


def coordinates_in(question: str) -> tuple[float, float] | None:
    """(longitude, latitude) near this site written in the question, in either order."""
    site = settings().site
    lon0, lat0 = float(site["reference_lon"]), float(site["reference_lat"])
    values = [float(x) for x in re.findall(r"-?\d{1,3}\.\d{2,}", question)]
    for a, b in zip(values, values[1:]):
        for lon, lat in ((a, b), (b, a)):
            if abs(lon - lon0) < 0.5 and abs(lat - lat0) < 0.5:
                return lon, lat
    return None


def route(question: str, scope: str, structure: str = "") -> dict:
    """{'kind': ..., ...}: what to do with a question. question may carry the earlier one (follow-up)."""
    from .guard import ids_in, radii_in
    earlier, now = split_follow_up(question)
    low = now.lower()
    about_data = bool(re.search(MEASURE, low))
    refers = bool(earlier) and bool(re.search(REFERS_BACK, low)) and not re.search(r"\byou\b", low)
    if re.search(ABOUT_ME, low) and not structures_in(now):
        return {"kind": "help"}
    if scope == "selection":
        return {"kind": "selection"} if about_data or not re.search(r"\byou(r|rs)?\b", low) else {"kind": "off_topic"}
    if re.search(CLUSTER, low):
        ids = ids_in(now, "cluster")
        return {"kind": "cluster", "ids": ids[:3]} if ids else {"kind": "clusters"}
    where = coordinates_in(now)
    if where:
        return {"kind": "area", "lonlat": where, "radius_m": (radii_in(now) or [200.0])[0]}
    if re.search(ELEVATION, low):
        return {"kind": "elevation"}
    if re.search(ZONES, low):
        return {"kind": "zones"}
    named = structures_in(now)
    if named:
        return {"kind": "structure", "names": named[:3]}
    if scope == "structure" and structure and (about_data or not re.search(r"\byou(r|rs)?\b", low)):
        return {"kind": "structure", "names": [structure]}
    if refers and structures_in(earlier):
        return {"kind": "structure", "names": structures_in(earlier)[:3]}
    if refers and re.search(CLUSTER, earlier.lower()):
        return {"kind": "clusters"}
    if about_data or refers:
        return {"kind": "overview"}
    return {"kind": "off_topic"}


# =========================================================================== direct answers
def _ordered(rows: list[dict]) -> list[dict]:
    """Vertical first, then the other SARscape products, open-source ones last."""
    from .guard import _is_open_source
    products = settings().products
    return sorted(rows, key=lambda r: (_is_open_source(r["dataset"], products[r["dataset"]]),
                                       products[r["dataset"]].kind != "vertical"))


def _rate_phrase(product, rate: float, ci: float) -> str:
    if abs(rate) <= ci or abs(rate) < 0.05:
        return f"no significant motion ({rate:+.1f} +/- {ci:.1f} mm/yr)"
    return f"{abs(rate):.1f} +/- {ci:.1f} mm/yr {_direction(product, rate)}"


def area_text(name: str, rows: list[dict]) -> str:
    """'The Cancano II dam: ...' from the results of one place in several products."""
    s = settings()
    rows = _ordered(rows)
    good = [r for r in rows if r.get("status") == "success"]
    few = [r for r in rows if r.get("status") != "success"]
    if not good and all("Not digitised" in str(r.get("message")) for r in few):
        return f"{name}: the outline of this place is not registered yet. Draw it on the map and ask again."
    if not good:
        return f"{name}: no product has enough measurement points here. " + "; ".join(
            f"{s.products[r['dataset']].label}: {r.get('message', 'no result')}" for r in few)
    out = [f"{name}, median of the measurement points from {min(r['first_date'] for r in good)} "
           f"to {max(r['last_date'] for r in good)}:"]
    for r in good:
        p, m = s.products[r["dataset"]], r["median_rate"]
        out.append(f"- {p.label}: {_rate_phrase(p, m['rate_mm_yr'], m['ci95_mm_yr'])}, {r['points']} points")
    if few:
        out.append("- Too few points or no result: " + ", ".join(s.products[r["dataset"]].label for r in few))
    return "\n".join(out)


def clusters_text(rows: list[dict]) -> str:
    s = settings()
    rows = _ordered([r for r in rows if "clusters" in r])
    found = [r for r in rows if r["clusters"]]
    if not found:
        return (f"No group of points at {s.name} passed the cluster screening in any product shown. This does not mean that nothing "
                f"moves: the screening keeps only groups faster than {s.screening['min_abs_velocity']:g} mm/yr. Ask about a named "
                "structure or a point to see its own rate.")
    out = [f"Strongest candidate clusters at {s.name}:"]
    for r in found:
        top = r["strongest_clusters"][0]
        out.append(f"- {r['label']}: cluster {top['cluster_id']}, {top['median_velocity_mm_yr']:+.1f} mm/yr, {top['point_count']} points, "
                   f"{round(top['distance_to_reference_m'] or 0, -1):.0f} m {top['direction_from_reference']} of {s.reference_name} "
                   f"({r['clusters']} in total)")
    none = [r["label"] for r in rows if not r["clusters"]]
    if none:
        out.append("- No cluster: " + ", ".join(none))
    return "\n".join(out)


def overview_text(rows: list[dict]) -> str:
    s = settings()
    out = [f"Overview of {s.name} (median velocity, and the range that holds 90% of the points):"]
    for r in _ordered([r for r in rows if r.get("status") == "success"]):
        v = r["reported_velocity_mm_yr"]
        out.append(f"- {r['label']}: {v['median']:+.1f} mm/yr ({v['p05']:+.1f} to {v['p95']:+.1f}), {r['points']:,} points, "
                   f"{r['first_date']} to {r['last_date']}")
    return "\n".join(out)


def cluster_text(rows: list[dict]) -> str:
    s = settings()
    out = []
    for r in rows:
        p = s.products[r["dataset"]]
        if r.get("status") != "success":
            out.append(f"- {p.label}: {r.get('message', 'no result')}")
            continue
        m = r["median_rate"]
        out.append(f"- {p.label}, cluster {r['cluster_id']}: {_rate_phrase(p, m['rate_mm_yr'], m['ci95_mm_yr'])}, {r['point_count']} "
                   f"points, {round(r['distance_to_reference_m'], -1):.0f} m {r['direction_from_reference']} of {s.reference_name}")
    return "Candidate clusters (each product numbers its own):\n" + "\n".join(out)


def elevation_text(rows: list[dict]) -> str:
    out = ["Change of velocity with elevation (mm/yr per km of height; a strong value suggests atmospheric delay):"]
    for r in rows:
        g = r.get("gradient_reported_velocity_mm_yr_per_km")
        out.append(f"- {r.get('label', r['dataset'])}: " + (r.get("message", "not enough points") if g is None else
                   f"{g:+.1f}, rank correlation {_two(r.get('spearman_reported_velocity'))}"))
    return "\n".join(out)


def zones_text(rows: list[dict]) -> str:
    out = ["Rate of each zone relative to the median of all zones:"]
    for r in rows:
        if r.get("status") != "success":
            out.append(f"- {settings().products[r['dataset']].label}: {r.get('message', 'no result')}")
            continue
        parts = [f"{z['zone']} {z['rate_mm_yr']:+.1f} +/- {z['ci95_mm_yr']:.1f}" for z in r["zones"] if z.get("rate_mm_yr") is not None]
        out.append(f"- {r['label']}: " + (", ".join(parts) + " mm/yr" if parts else "too few points"))
    return "\n".join(out)
