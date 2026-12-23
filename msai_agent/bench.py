"""Planner benchmark: local model + guard on questions with a known plan.

sites/<site>/benchmark.json      the original questions; the planner prompt was revised after reading their failures
sites/<site>/benchmark_new.json  other wordings, written before they were ever run and not used to tune the prompt

Scores whether the validated plan equals the expected plan, and whether out-of-scope
questions end without any tool call. Use it as the baseline before any fine-tuning.
"""
from __future__ import annotations

import json
import time

from .config import settings


def _canonical(steps: list[dict]) -> list:
    out = []
    for s in steps:
        p = dict(s.get("params") or {})
        if "correction" in p and p["correction"] == "none":
            p.pop("correction")
        p = {k: (round(float(v), 5) if isinstance(v, float) else v) for k, v in p.items()}
        out.append((s["action"], s.get("dataset"), tuple(sorted(p.items()))))
    return out


def plan_question(question: str, model_client, planner: str) -> tuple[str, list | None, str]:
    from . import llm
    from .guard import GuardError, check, scope
    message = scope(question)
    if message:
        return "refused_by_scope", None, message
    try:
        text = llm.chat(model_client, planner, llm.planner_rules(), llm.plan_prompt(question), as_json=True)
        plan = llm.extract_plan(text)
        if plan.get("missing_information") and not plan.get("steps"):
            return "asked_for_information", None, str(plan["missing_information"])
        steps, _ = check(plan, question)
        return "plan", steps, ""
    except (GuardError, ValueError) as exc:
        return "refused_by_guard", None, str(exc)


def prompt_overlap(tasks: list[dict]) -> list[str]:
    """IDs of questions whose action and parameters (place, point, coordinates, radius) also stand in a prompt example."""
    from . import llm
    lines = llm._examples().split("\n")
    plans = [json.loads(x)["steps"] for x in lines if x.startswith("{")]

    def keys(steps):
        return {(a, p) for a, _, p in _canonical(steps) if p and ("cluster_id", "from_lookup") not in p}

    shown = set().union(*(keys(p) for p in plans)) if plans else set()
    return [t["id"] for t in tasks if isinstance(t["expected"], list) and keys(t["expected"]) & shown]


def main(model: str | None = None, questions: str = "", tag: str = "") -> int:
    """questions='new' reads benchmark_new.json; tag is added to the output name so earlier tables are kept."""
    import pandas as pd
    from . import llm
    file = settings().source.parent / f"benchmark{'_' + questions if questions else ''}.json"
    if not file.is_file():
        raise SystemExit(f"No benchmark for this site ({file}). Copy sites/kaligandaki/benchmark.json and adapt it.")
    tasks = json.loads(file.read_text())["tasks"]
    _, planner = llm.models()
    planner = model or planner
    client = llm.client()
    if shared := prompt_overlap(tasks):
        print(f"WARNING: a prompt example has the same action and parameters as: {', '.join(shared)}")
    rows = []
    available = set(settings().products)
    for t in tasks:
        used = [s.get("dataset") for s in t["expected"]] if isinstance(t["expected"], list) else []
        used += t.get("datasets", [])
        fam = ("hyp3" if any(str(d).startswith("os_") for d in used if d)
               else "envi" if any(used) else t.get("family", "none"))
        missing = sorted({d for d in used if d and d not in available})
        if missing:
            rows.append({"id": t["id"], "category": t["category"], "family": fam, "outcome": "skipped",
                         "passed": False, "seconds": 0.0, "plan": f"dataset not available: {', '.join(missing)}"})
            print(f"{t['id']}: SKIPPED (dataset not available: {', '.join(missing)})", flush=True)
            continue
        start = time.time()
        outcome, steps, message = plan_question(t["question"], client, planner)
        if t["expected"] == "refuse":
            passed = steps is None
        else:
            passed = steps is not None and _canonical(steps) == _canonical(t["expected"])
        rows.append({"id": t["id"], "category": t["category"], "family": fam, "outcome": outcome, "passed": passed,
                     "seconds": round(time.time() - start, 1),
                     "plan": json.dumps(steps) if steps else message[:120]})
        print(f"{t['id']}: {'PASS' if passed else 'FAIL'}  {outcome}", flush=True)
    df = pd.DataFrame(rows)
    name = "_".join(x for x in (planner.replace(":", "_").replace("/", "_"), questions, tag) if x)
    out = settings().out("benchmark", f"benchmark_{name}.csv")
    df.to_csv(out, index=False)
    run = df[df.outcome != "skipped"]
    print("\nBy category:")
    print(run.groupby("category").passed.agg(["sum", "count"]).to_string())
    print("\nBy product family (envi = SARscape, hyp3 = ASF HyP3 + MintPy, none = refusals and general):")
    print(run.groupby("family").passed.agg(["sum", "count"]).to_string())
    skipped = len(df) - len(run)
    print(f"\nTotal: {int(run.passed.sum())} of {len(run)} with planner '{planner}'"
          + (f" ({skipped} skipped: dataset not produced yet)" if skipped else "") + f".  Table: {out}")
    return 0
