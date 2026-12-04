"""Planner benchmark: local model + guard on held-out questions (sites/<site>/benchmark.json).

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


def main(model: str | None = None) -> int:
    import pandas as pd
    from . import llm
    file = settings().source.parent / "benchmark.json"
    if not file.is_file():
        raise SystemExit(f"No benchmark for this site ({file}). Copy sites/kaligandaki/benchmark.json and adapt it.")
    tasks = json.loads(file.read_text())["tasks"]
    _, planner = llm.models()
    planner = model or planner
    client = llm.client()
    rows = []
    for t in tasks:
        start = time.time()
        outcome, steps, message = plan_question(t["question"], client, planner)
        if t["expected"] == "refuse":
            passed = steps is None
        else:
            passed = steps is not None and _canonical(steps) == _canonical(t["expected"])
        rows.append({"id": t["id"], "category": t["category"], "outcome": outcome, "passed": passed,
                     "seconds": round(time.time() - start, 1),
                     "plan": json.dumps(steps) if steps else message[:120]})
        print(f"{t['id']}: {'PASS' if passed else 'FAIL'}  {outcome}", flush=True)
    df = pd.DataFrame(rows)
    out = settings().out("benchmark", f"benchmark_{planner.replace(':', '_').replace('/', '_')}.csv")
    df.to_csv(out, index=False)
    print("\nBy category:")
    print(df.groupby("category").passed.agg(["sum", "count"]).to_string())
    print(f"\nTotal: {int(df.passed.sum())} of {len(df)} with planner '{planner}'.  Table: {out}")
    return 0
