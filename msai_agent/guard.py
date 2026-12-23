"""Deterministic checks between the language model and the tools.

1. scope()     refuses requests the tools cannot answer honestly (safety verdicts, failure
               prediction, editing data, other sensors) before any model is called.
2. normalise() repairs only unambiguous omissions using what the user wrote.
3. validate()  accepts a plan only if every action is allow-listed and every identifier,
               coordinate, radius, site name and dataset comes from the question itself.
No model output is ever executed as code, path or command.
"""
from __future__ import annotations

import re
from typing import Any

from .config import settings
from .sites import get as get_site, names_in_text

MAX_RADIUS_M = 20_000
DEFAULT_RADIUS_M = 200.0

# action -> parameter kinds; "correction" is accepted where marked
ACTIONS: dict[str, dict] = {
    "datasets": {"dataset": False, "params": {}, "correction": False},
    "inspect": {"dataset": True, "params": {}, "correction": False},
    "point": {"dataset": True, "params": {"point_id": "point"}, "correction": True},
    "seasonal": {"dataset": True, "params": {"point_id": "point"}, "correction": True},
    "changepoint": {"dataset": True, "params": {"point_id": "point"}, "correction": True},
    "area": {"dataset": True, "params": {"longitude": "lon", "latitude": "lat", "radius_m": "radius"}, "correction": True},
    "area_point": {"dataset": True, "params": {"point_id": "point", "radius_m": "radius"}, "correction": True},
    "site": {"dataset": True, "params": {"site": "site"}, "correction": True},
    "zones": {"dataset": True, "params": {}, "correction": True},
    "clusters": {"dataset": True, "params": {}, "correction": True},
    "cluster_lookup": {"dataset": True, "params": {"point_id": "point"}, "correction": True},
    "cluster_series": {"dataset": True, "params": {"cluster_id": "cluster"}, "correction": True},
    "elevation_check": {"dataset": True, "params": {}, "correction": False},
}

MCP_NAMES = {
    "datasets": "list_datasets", "inspect": "inspect_dataset", "point": "analyse_point",
    "seasonal": "study_seasonality", "changepoint": "study_changepoint", "area": "analyse_area",
    "area_point": "analyse_area_around_point", "site": "analyse_site", "zones": "zone_double_differences",
    "clusters": "list_clusters", "cluster_lookup": "find_cluster", "cluster_series": "analyse_cluster",
    "elevation_check": "elevation_check",
}

# Words that name a product in a question. A product can add or replace them in settings.toml
# ([products.<key>] words = "regular expression"). Indirasagar, for example, has ps / sbas / esbas.
DEFAULT_WORDS = {
    "ascending": r"ascending|\basc\b",
    "descending": r"descending|\bdsc\b|\bdesc\b",
    "vertical": r"vertical|up[- ]down",
    "east": r"east[- ]west|\beast\b|\be-w\b",
}
ALL_WORDS = (r"\ball (two|three|four|five|six|2|3|4|5|6|the)? ?(datasets|products|geometries)\b|"
             r"\bevery (dataset|product)\b|\beach (dataset|product)\b")
BOTH_LOS = r"\bboth (los|line[- ]of[- ]sight|orbits|geometries|tracks|stacks)\b"
CORRECTION_WORDS = r"adjust|correct|elevation|topograph|after removing|kappa"


def dataset_words() -> dict[str, str]:
    out = {}
    for key, p in settings().products.items():
        pattern = p.words or DEFAULT_WORDS.get(key) or rf"\b{re.escape(key.replace('_', ' '))}\b"
        out[key] = pattern
    return out


def _example() -> str:
    s = settings()
    from .sites import register
    named = [z["name"] for z in register() if z["geometry"] is not None]
    ds = next(iter(s.products), "dataset")
    return f"Analyse {named[0]} in the {ds} dataset" if named else f"Inspect the {ds} dataset"


SCOPE_RULES = [
    (r"\b(safe|safety|unsafe|fail|fails|failure|collapse|collaps\w+|predict\w*|forecast\w*|when will|"
     r"risk level|hazard (alert|level|warning)|alarm|dangerous|warn\w*)\b",
     "The tools screen InSAR measurements; they cannot judge safety, risk or predict failure. "
     "Ask for a measurement instead, e.g. '{example}'."),
    (r"\b(delete|erase|edit|modify|overwrite|rebuild|recompute|reprocess|re-run the screening)\b",
     "Source products are read-only and the screening settings are fixed in settings.toml; "
     "change them there and run 'build' yourself."),
    (r"\b(gnss|gps|piezometer|inclinometer|rain\w*|weather|optical|sentinel-2|lidar|drone|uav)\b",
     "Only the registered InSAR products are available to the agent."),
]


class GuardError(ValueError):
    """The plan or request cannot be run safely."""


# =========================================================================== text parsing
def scope(question: str) -> str | None:
    low = question.lower()
    for pattern, message in SCOPE_RULES:
        if re.search(pattern, low):
            return message.format(example=_example()) if "{example}" in message else message
    return None


def datasets_in(question: str) -> list[str]:
    low = question.lower()
    # "all datasets" / "both geometries" mean the SARscape (ENVI) products unless the question names the
    # open-source (HyP3 + MintPy) ones, so that adding HyP3 products does not change these answers.
    family_ok = _family_filter(low)
    keys = [k for k, p in settings().products.items() if family_ok(k, p)]
    if re.search(ALL_WORDS, low):
        return keys
    found = [k for k, pat in dataset_words().items() if re.search(pat, low)]
    if re.search(BOTH_LOS, low):
        los = [k for k, p in settings().products.items()
               if p.is_los and p.geometry in ("ascending", "descending") and family_ok(k, p)]
        found += [k for k in los if k not in found]
    return found


OPEN_SOURCE_WORDS = r"open[- ]source|\bhyp3\b|\bmintpy\b|\basf\b"


def _is_open_source(key: str, p) -> bool:
    return key.startswith("os_") or "hyp3" in (p.method or "").lower()


def _family_filter(low: str):
    """Which products 'all' / 'both' refer to: SARscape by default, HyP3 if named, both if both are named."""
    wants_os = bool(re.search(OPEN_SOURCE_WORDS, low))
    wants_envi = bool(re.search(r"\bsarscape\b|\benvi\b", low))
    if wants_os and wants_envi:
        return lambda k, p: True
    if wants_os:
        return lambda k, p: _is_open_source(k, p)
    return lambda k, p: not _is_open_source(k, p)


def ids_in(question: str, word: str) -> list[int]:
    pattern = rf"\b{word}s?\s*(?:id\s*)?(?:#|no\.?|number)?\s*(\d+)\b"
    return sorted({int(x) for x in re.findall(pattern, question, flags=re.I)})


def numbers_in(question: str) -> list[float]:
    return [float(x) for x in re.findall(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?![\w.]\d)", question)]


def radii_in(question: str) -> list[float]:
    out = []
    for value, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(km|kilomet\w*|m\b|met\w*)", question, flags=re.I):
        out.append(float(value) * (1000.0 if unit.lower().startswith("k") else 1.0))
    return out


def wants_correction(question: str) -> bool:
    return bool(re.search(CORRECTION_WORDS, question.lower()))


# =========================================================================== normalise
def _dataset_alias(value: Any) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if raw in ("", "none", "null", "n/a", "any"):
        return None
    aliases = {"asc": "ascending", "ascending_los": "ascending", "desc": "descending", "dsc": "descending",
               "descending_los": "descending", "up": "vertical", "vertical_displacement": "vertical",
               "decomposed_vertical": "vertical", "combined_vertical": "vertical", "east_west": "east",
               "ew": "east", "decomposed_east": "east", "horizontal": "east"}
    keys = settings().products
    if raw in keys:
        return raw
    if aliases.get(raw) in keys:
        return aliases[raw]
    spoken = raw.replace("_", " ")
    hits = [k for k, pat in dataset_words().items() if re.fullmatch(rf"(?:{pat})", spoken)
            or re.fullmatch(rf"(?:{pat})", raw.replace("_", "-"))]
    return hits[0] if len(hits) == 1 else aliases.get(raw, raw)


def _correction_alias(value: Any) -> str:
    raw = str(value or "none").strip().lower()
    if raw in ("elevation", "adjusted", "elevation_adjusted", "corrected", "topography", "kappa", "true"):
        return "elevation"
    return "none" if raw in ("none", "raw", "", "false", "null", "uncorrected") else raw


def normalise(plan: dict, question: str) -> tuple[dict, list[str]]:
    """Fill gaps from the question; never invent values that the question does not contain."""
    if not isinstance(plan, dict):
        raise GuardError("The plan must be a JSON object")
    notes: list[str] = []
    reverse = {v: k for k, v in MCP_NAMES.items()}
    mentioned = datasets_in(question)
    points, clusters = ids_in(question, "point"), ids_in(question, "cluster")
    steps_in = plan.get("steps") or []
    if not isinstance(steps_in, list):
        raise GuardError("'steps' must be a list")
    steps = []
    for raw in steps_in:
        if not isinstance(raw, dict):
            raise GuardError("Every step must be an object")
        step = {"action": str(raw.get("action", "")).strip().lower()}
        step["action"] = reverse.get(step["action"], step["action"])
        params = dict(raw.get("params") or {}) if isinstance(raw.get("params") or {}, dict) else None
        if params is None:
            raise GuardError("'params' must be an object")
        ds = _dataset_alias(raw.get("dataset")) or _dataset_alias(params.pop("dataset", None)) \
            or _dataset_alias(plan.get("dataset"))
        params.pop("dataset", None)
        spec = ACTIONS.get(step["action"])
        if spec and spec["dataset"] and ds is None:
            if len(mentioned) == 1:
                ds = mentioned[0]
                notes.append(f"dataset '{ds}' taken from the question")
        step["dataset"] = ds if (spec is None or spec["dataset"]) else None
        if spec:
            for name, kind in spec["params"].items():
                if kind == "point" and name not in params and len(points) == 1:
                    params[name] = points[0]
                    notes.append("point ID taken from the question")
                if kind == "cluster" and name not in params and len(clusters) == 1:
                    params[name] = clusters[0]
                    notes.append("cluster ID taken from the question")
                if kind == "radius" and params.get(name) in (None, "", "null"):
                    params.pop(name, None)
            if spec["correction"]:
                params["correction"] = _correction_alias(params.get("correction"))
            else:
                params.pop("correction", None)
            for name in [k for k in params if k not in spec["params"] and k != "correction"]:
                params.pop(name)
                notes.append(f"ignored unknown parameter '{name}'")
            for name, kind in spec["params"].items():
                if kind in ("point", "cluster") and isinstance(params.get(name), str) and params[name].strip().isdigit():
                    params[name] = int(params[name].strip())
        step["params"] = params
        steps.append(step)
    # The model sometimes repeats a step on a product the question does not name (e.g. the open-source twin).
    # Drop the copy if the same action is planned on a named product; otherwise validate() refuses the plan.
    on_named = {s["action"] for s in steps if s["dataset"] in mentioned}
    extra = [s for s in steps if s["dataset"] is not None and s["dataset"] not in mentioned
             and s["dataset"] in settings().products and s["action"] in on_named]
    if extra:
        steps = [s for s in steps if not any(s is x for x in extra)]
        notes += [f"ignored a step on '{s['dataset']}', which the question does not name" for s in extra]
    # A cluster number the user never gave must come from the lookup step, not from the model.
    for k, step in enumerate(steps):
        if step["action"] == "cluster_series" and not clusters:
            prior = any(s["action"] == "cluster_lookup" and s["dataset"] == step["dataset"] for s in steps[:k])
            if prior and step["params"].get("cluster_id") != "from_lookup":
                step["params"]["cluster_id"] = "from_lookup"
                notes.append("cluster linked to the preceding lookup")
    out = {"steps": steps, "missing_information": plan.get("missing_information") or None}
    if str(out["missing_information"]).strip().lower() in ("none", "null", "n/a", ""):
        out["missing_information"] = None
    return out, notes


# =========================================================================== validate
def validate(plan: dict, question: str) -> list[dict]:
    s = settings()
    max_steps = int(s.llm.get("max_steps", 4))
    if plan.get("missing_information"):
        raise GuardError(str(plan["missing_information"]))
    steps = plan.get("steps") or []
    if not steps:
        raise GuardError("No supported operation was selected.")
    if len(steps) > max_steps:
        raise GuardError(f"At most {max_steps} operations per question.")
    mentioned = datasets_in(question)
    points, clusters = ids_in(question, "point"), ids_in(question, "cluster")
    numbers, radii = numbers_in(question), radii_in(question)
    sites_named = names_in_text(question)
    correction_ok = wants_correction(question)
    clean: list[dict] = []
    for step in steps:
        action, ds, params = step.get("action"), step.get("dataset"), step.get("params") or {}
        if action not in ACTIONS:
            raise GuardError(f"Action '{action}' is not allowed.")
        spec = ACTIONS[action]
        out = {"action": action, "dataset": None, "params": {}}
        if spec["dataset"]:
            if ds not in s.products:
                raise GuardError(f"Unknown dataset '{ds}'. Name one of: {', '.join(s.products)}.")
            if ds not in mentioned:
                raise GuardError(f"The question does not name the '{ds}' dataset; say which dataset to use.")
            out["dataset"] = ds
        for name, kind in spec["params"].items():
            value = params.get(name)
            if kind == "point":
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise GuardError("A point ID must be a non-negative integer written in the question.")
                if value not in points:
                    raise GuardError(f"Point {value} is not written in the question; the agent will not pick a point.")
            elif kind == "cluster":
                if value == "from_lookup":
                    if not any(c["action"] == "cluster_lookup" and c["dataset"] == ds for c in clean):
                        raise GuardError("'from_lookup' needs a preceding cluster_lookup on the same dataset.")
                elif isinstance(value, bool) or not isinstance(value, int) or value < 1:
                    raise GuardError("A cluster ID must be a positive integer written in the question.")
                elif value not in clusters:
                    raise GuardError(f"Cluster {value} is not written in the question.")
            elif kind in ("lon", "lat"):
                try:
                    v = float(value)
                except (TypeError, ValueError):
                    raise GuardError("Longitude and latitude must be numbers.") from None
                if not any(abs(v - n) <= 1e-4 for n in numbers):
                    raise GuardError("Write the longitude and latitude in the question, or name a registered "
                                     "site; the agent will not guess a location.")
                if (kind == "lon" and not -180 <= v <= 180) or (kind == "lat" and not -90 <= v <= 90):
                    raise GuardError("Coordinates out of range.")
                value = v
            elif kind == "radius":
                if radii:
                    try:
                        v = float(value) if value is not None else radii[0]
                    except (TypeError, ValueError):
                        raise GuardError("The radius must be a number of metres.") from None
                    if not any(abs(v - r) < 1e-6 for r in radii):
                        raise GuardError("The radius differs from the one written in the question.")
                else:
                    v = DEFAULT_RADIUS_M
                if not 0 < v <= MAX_RADIUS_M:
                    raise GuardError(f"The radius must be between 0 and {MAX_RADIUS_M} m.")
                value = v
            elif kind == "site":
                try:
                    entry = get_site(str(value))
                except KeyError as exc:
                    raise GuardError(str(exc)) from None
                if entry["name"] not in sites_named:
                    raise GuardError(f"The site '{entry['name']}' is not named in the question.")
                value = entry["name"]
            out["params"][name] = value
        if spec["correction"]:
            corr = params.get("correction", "none")
            if corr not in ("none", "elevation"):
                raise GuardError("correction must be 'none' or 'elevation'.")
            if corr == "elevation" and not correction_ok:
                corr = "none"
            out["params"]["correction"] = corr
        clean.append(out)
    return clean


def check(plan: dict, question: str) -> tuple[list[dict], list[str]]:
    """normalise + validate; raises GuardError when the plan cannot be run."""
    message = scope(question)
    if message:
        raise GuardError(message)
    normalised, notes = normalise(plan, question)
    return validate(normalised, question), notes
