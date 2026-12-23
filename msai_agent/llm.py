"""Local language model (Ollama, OpenAI-compatible endpoint): prompts and JSON plan parsing.

Only localhost endpoints are accepted, so questions and results stay on this computer.
"""
from __future__ import annotations

import json
import os
from urllib.parse import urlparse

from .config import settings
from .sites import register

PLANNER_TEMPLATE = """You plan analyses of Sentinel-1 InSAR products for {site}.
Return ONE JSON object and nothing else:
{{"steps":[{{"action":"...","dataset":"...","params":{{...}}}}],"missing_information":null}}

Actions and params (dataset is a step field, never inside params):
- datasets: list products. dataset null, params {{}}
- inspect: overview of one product. params {{}}
- point: displacement history, rate or linear trend of one measurement point. params {{"point_id": int}}
- seasonal: annual cycle of one measurement point (its trend is included). params {{"point_id": int}}
- changepoint: change of rate of one measurement point (its rates are included). params {{"point_id": int}}
- area: points within a radius of coordinates. params {{"longitude": num, "latitude": num, "radius_m": num}}
- area_point: points within a radius of a measurement point. params {{"point_id": int, "radius_m": num}}
- site: a REGISTERED named place (see the register below). params {{"site": "<registered name>"}}
- zones: double differences of all zones of the group '{group}'. params {{}}
- clusters: candidate clusters of a product. params {{}}
- cluster_lookup: which cluster contains a point. params {{"point_id": int}}
- cluster_series: history of one cluster. params {{"cluster_id": int}} or {{"cluster_id": "from_lookup"}}
- elevation_check: displacement-elevation gradient and its effect. params {{}}
Every action except datasets, inspect and elevation_check also accepts
"correction": "none" (default) or "elevation" (elevation-adjusted product). Use "elevation"
only when the question asks for adjusted/corrected/elevation-checked results.

Rules:
- Use only datasets named in the question. Dataset keys: {datasets}.
- Open-source (HyP3, MintPy) datasets only if the question says open-source, HyP3 or MintPy.
- Plan only what is asked, with the fewest steps. No preparatory or extra steps (inspect, point, area_point,
  elevation_check) unless the question asks for them. One question about one point is ONE step.
- "<dataset> point <number>" gives both the dataset and the point ID: nothing is missing. It is never a cluster ID.
- Copy point IDs, cluster IDs, coordinates and radii exactly from the question. Never invent them.
- A named place is allowed only if it is in the site register given below; otherwise ask for coordinates.
- To find a point's cluster and show it: cluster_lookup, then cluster_series with "from_lookup" (same dataset).
- At most 4 steps. If something essential is missing (dataset, ID, coordinates), return
  {{"steps":[],"missing_information":"<short request>"}}.
- Never plan safety verdicts, predictions, data edits or rebuilds.

Examples:
{examples}
"""


SPOKEN = {"east": "east-west", "vertical": "vertical, up-down", "ascending": "ascending, asc",
          "descending": "descending, dsc"}


def _dataset_help() -> str:
    parts = []
    for key, p in settings().products.items():
        spoken = p.spoken or SPOKEN.get(key, key.replace("_", " "))
        parts.append(f"{key} = {spoken} ({p.label})")
    return "; ".join(parts)


def _examples() -> str:
    """Few-shot examples, built in the same way for every site from its own datasets and register.

    No example may share its place, point, coordinates or radius with a benchmark question (bench.prompt_overlap
    checks this). [llm] example_site in the site's settings.toml picks another named place than the first one.
    """
    s = settings()
    keys = list(s.products)
    a = keys[0] if keys else "dataset"
    b = keys[1] if len(keys) > 1 else a
    named = [z for z in register() if z["geometry"] is not None]
    # A place near the site that is neither the reference point nor a benchmark location.
    lon = round(s.site.get("reference_lon", 0.0) + 0.0137, 4)
    lat = round(s.site.get("reference_lat", 0.0) - 0.0116, 4)
    ex = [f"Q: Which cluster contains {a} point 1250? Show its history.",
          json.dumps({"steps": [{"action": "cluster_lookup", "dataset": a, "params": {"point_id": 1250}},
                                {"action": "cluster_series", "dataset": a, "params": {"cluster_id": "from_lookup"}}],
                      "missing_information": None})]
    # One-step questions about one point (worded differently from the benchmark questions).
    for q, action, ds, pid in ((f"How fast is {b} point 318 moving?", "point", b, 318),
                               (f"Does {a} point 642 go up and down with the seasons?", "seasonal", a, 642),
                               (f"Did {b} point 957 speed up or slow down at some date?", "changepoint", b, 957)):
        ex += ["Q: " + q, json.dumps({"steps": [{"action": action, "dataset": ds, "params": {"point_id": pid}}],
                                      "missing_information": None})]
    if named:
        wanted = s.llm.get("example_site", named[0]["name"])
        z = next((n["name"] for n in named if n["name"] == wanted), named[0]["name"])
        ex += [f"Q: Analyse {z} in the {a} and {b} products after the elevation adjustment.",
               json.dumps({"steps": [{"action": "site", "dataset": a, "params": {"site": z, "correction": "elevation"}},
                                     {"action": "site", "dataset": b, "params": {"site": z, "correction": "elevation"}}],
                           "missing_information": None})]
    ex += [f"Q: Analyse the {b} points within 450 m of {lon} {lat}.",
           json.dumps({"steps": [{"action": "area", "dataset": b,
                                  "params": {"longitude": lon, "latitude": lat, "radius_m": 450}}],
                       "missing_information": None}),
           "Q: Analyse the landslide near the village.",
           json.dumps({"steps": [], "missing_information":
                       "Give the dataset and the longitude/latitude (or a registered site name)."})]
    return "\n".join(ex)


def planner_rules() -> str:
    s = settings()
    return PLANNER_TEMPLATE.format(site=s.site.get("description", s.name), datasets=_dataset_help(),
                                   group=s.zones.get("group", "zones"), examples=_examples())


REPORT_RULES = """You are an InSAR analyst writing a short, factual report from tool results.
- Use only the numbers in the tool results; give units (mm, mm/yr) and dates as reported.
- Say which product each number comes from (its label tells whether it is line-of-sight or a
  component derived from both stacks). Say whether the elevation adjustment was applied.
- Candidate clusters are screening results. Shared atmosphere, the reference point and
  elevation-correlated delay can produce similar histories. Do not call anything a hazard,
  do not judge safety and do not predict failure.
- Keep point values (keys starting with point_) apart from cluster values; never give a point's
  velocity or correlation as the cluster's.
- For the elevation adjustment, report the cluster's rate before and after (same points) and the share
  still clustered. Do not claim the motion is entirely an artefact unless the adjusted rate is near zero.
- Round: rates to 0.1 mm/yr, distances to 10 m (or km with one decimal), elevations to 1 m.
- State what cannot be concluded and the next check (e.g. GACOS/ERA5 delay, field inspection, GNSS).
- Plain sentences, no headings beyond one short title, at most 250 words.
"""


def site_lines() -> str:
    rows = []
    for s in register():
        state = "" if s["geometry"] is not None else " (not digitised)"
        rows.append(f"- {s['name']}{state}: {s['label']}; also called {', '.join(a for a in s['aliases'] if a != s['name'].lower())}")
    return "\n".join(rows)


def client():
    from openai import OpenAI
    cfg = settings().llm
    url = cfg.get("base_url", "http://127.0.0.1:11434/v1")
    parsed = urlparse(url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Only a local Ollama endpoint (http://127.0.0.1:11434/v1) is allowed.")
    return OpenAI(base_url=url, api_key="ollama", timeout=float(cfg.get("timeout_s", 180)), max_retries=0)


def chat(llm, model: str, system: str, user: str, as_json: bool = False) -> str:
    kwargs = {"model": model, "temperature": 0,
              "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if as_json:
        try:
            r = llm.chat.completions.create(response_format={"type": "json_object"}, **kwargs)
            return (r.choices[0].message.content or "").strip()
        except Exception:
            pass
    r = llm.chat.completions.create(**kwargs)
    return (r.choices[0].message.content or "").strip()


def plan_prompt(question: str) -> str:
    return ("Datasets: " + ", ".join(settings().products) + "\nSite register:\n" + (site_lines() or "(empty)")
            + "\nQuestion: " + question)


def extract_plan(text: str) -> dict:
    """Take the last complete JSON object that looks like a plan (models sometimes add text)."""
    if not text:
        raise ValueError("The model returned an empty answer.")
    dec = json.JSONDecoder()
    found, pos = [], 0
    while (start := text.find("{", pos)) >= 0:
        try:
            obj, end = dec.raw_decode(text, start)
        except json.JSONDecodeError:
            pos = start + 1
            continue
        if isinstance(obj, dict) and ("steps" in obj or "missing_information" in obj):
            found.append(obj)
        pos = end
    if not found:
        raise ValueError("No JSON plan found in: " + text[:200].replace("\n", " "))
    return found[-1]


def models() -> tuple[str, str]:
    cfg = settings().llm
    model = os.environ.get("MSAI_MODEL") or os.environ.get("KALI_MODEL") or cfg.get("model", "qwen2.5:7b")
    planner = (os.environ.get("MSAI_PLANNER_MODEL") or os.environ.get("KALI_PLANNER_MODEL")
               or cfg.get("planner_model") or model)
    return model, planner
