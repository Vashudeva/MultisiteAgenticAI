"""LangGraph agent: scope -> plan (local model) -> guard -> execute (MCP tools) -> report (local model).

The model only proposes a JSON plan and writes the final text. The guard decides what may
run, the MCP server runs the deterministic tools, and the report sees only compact results.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import llm
from .config import PROJECT_DIR
from .guard import MCP_NAMES, GuardError, check, scope


class State(TypedDict, total=False):
    question: str
    plan: list[dict]
    notes: list[str]
    records: list[dict]
    answer: str
    stop: str


# --------------------------------------------------------------------------- MCP helpers
def mcp_result(reply: Any) -> dict:
    if getattr(reply, "isError", False):
        text = " ".join(str(getattr(p, "text", "")) for p in (reply.content or []))
        return {"status": "error", "message": text or "MCP tool error"}
    data = getattr(reply, "structuredContent", None)
    if isinstance(data, dict):
        return data["result"] if set(data) == {"result"} and isinstance(data["result"], dict) else data
    for part in getattr(reply, "content", None) or []:
        text = getattr(part, "text", None)
        if text:
            try:
                value = json.loads(text)
                return value if isinstance(value, dict) else {"status": "success", "value": value}
            except ValueError:
                return {"status": "success", "text": text[:3000]}
    return {"status": "error", "message": "Empty MCP reply"}


def compact(value: Any, depth: int = 0, key: str = "") -> Any:
    """Shorten tool results for the report model: no file paths, short lists, rounded numbers."""
    if depth > 5:
        return "..."
    if isinstance(value, dict):
        return {k: compact(v, depth + 1, k) for k, v in value.items()
                if k not in ("csv", "figure", "thresholds", "series", "geometry")}
    if isinstance(value, list):
        return [compact(v, depth + 1, key) for v in value[:20]]
    if isinstance(value, str):
        return value[:800]
    if isinstance(value, float):
        if "longitude" in key or "latitude" in key:
            return round(value, 5)
        if key.endswith("_m") or "distance" in key or "elevation" in key:
            return round(value)
        return round(value, 2)
    return value


def server_parameters():
    from mcp import StdioServerParameters
    return StdioServerParameters(command=sys.executable, args=["-m", "msai_agent.mcp_server"],
                                 cwd=str(PROJECT_DIR), env=dict(os.environ))


# --------------------------------------------------------------------------- graph
def build_graph(session, model_client, model: str, planner_model: str):

    def scope_node(state: State) -> dict:
        message = scope(state["question"])
        return {"stop": message} if message else {}

    async def plan_node(state: State) -> dict:
        question = state["question"]
        prompt = llm.plan_prompt(question)
        error = None
        for attempt in range(2):
            try:
                text = await asyncio.to_thread(llm.chat, model_client, planner_model, llm.planner_rules(),
                                               prompt if not attempt else prompt + f"\nPrevious answer rejected: {error}. "
                                               "Return one valid JSON plan.", True)
                plan = llm.extract_plan(text)
                if plan.get("missing_information") and not plan.get("steps"):
                    return {"stop": "More information needed: " + str(plan["missing_information"])}
                steps, notes = check(plan, question)
                return {"plan": steps, "notes": notes}
            except (GuardError, ValueError, KeyError, TypeError) as exc:
                error = exc
        return {"stop": f"Plan refused by the guard: {error}"}

    async def execute_node(state: State) -> dict:
        print("\nPLAN (after guard)")
        print(json.dumps(state["plan"], indent=1))
        for note in dict.fromkeys(state.get("notes") or []):
            print("  note:", note)
        records = []
        for step in state["plan"]:
            args = dict(step["params"])
            if step["dataset"]:
                args["dataset"] = step["dataset"]
            if args.get("cluster_id") == "from_lookup":
                prior = [r for r in records if r["action"] == "cluster_lookup" and r["dataset"] == step["dataset"]]
                cid = prior[-1]["result"].get("cluster_id") if prior else None
                if not isinstance(cid, int):
                    records.append({**step, "tool": MCP_NAMES[step["action"]], "result": {
                        "status": "not_run", "message": "The point is not in a retained cluster (not evidence of stability)."}})
                    continue
                args["cluster_id"] = cid
            name = MCP_NAMES[step["action"]]
            print(f"  [tool] {name}({json.dumps(args)})", flush=True)
            try:
                result = mcp_result(await session.call_tool(name, arguments=args))
            except Exception as exc:
                result = {"status": "error", "message": str(exc)}
            records.append({**step, "tool": name, "result": result})
        return {"records": records}

    async def report_node(state: State) -> dict:
        evidence = {"question": state["question"],
                    "results": [{"tool": r["tool"], "dataset": r["dataset"], "result": compact(r["result"])}
                                for r in state["records"]]}
        try:
            text = await asyncio.to_thread(llm.chat, model_client, model, llm.REPORT_RULES,
                                           json.dumps(evidence, default=str))
        except Exception as exc:
            text = f"The tools ran, but the local model could not write the report: {exc}"
        return {"answer": text}

    def stop_node(state: State) -> dict:
        return {"answer": state.get("stop", "Nothing to do.")}

    g = StateGraph(State)
    g.add_node("scope", scope_node)
    g.add_node("plan", plan_node)
    g.add_node("execute", execute_node)
    g.add_node("report", report_node)
    g.add_node("stop", stop_node)
    g.add_edge(START, "scope")
    g.add_conditional_edges("scope", lambda s: "stop" if s.get("stop") else "plan", {"stop": "stop", "plan": "plan"})
    g.add_conditional_edges("plan", lambda s: "stop" if s.get("stop") else "execute",
                            {"stop": "stop", "execute": "execute"})
    g.add_edge("execute", "report")
    g.add_edge("report", END)
    g.add_edge("stop", END)
    return g.compile()


def show(result: dict) -> None:
    for r in result.get("records") or []:
        res = r["result"]
        files = [res.get(k) for k in ("figure", "csv") if isinstance(res, dict) and res.get(k)]
        print(f"\n[{r['tool']}] status={res.get('status')}" + (f"  files: {', '.join(files)}" if files else ""))
    print("\nANSWER\n" + result.get("answer", ""))


async def session_run(questions: list[str] | None) -> None:
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    model, planner = llm.models()
    model_client = llm.client()
    async with stdio_client(server_parameters()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            missing = set(MCP_NAMES.values()) - names
            if missing:
                raise RuntimeError(f"MCP server lacks tools: {sorted(missing)}")
            graph = build_graph(session, model_client, model, planner)
            print(f"Model: {model}  |  planner: {planner}  |  MCP tools: {len(names)}")
            if questions:
                for q in questions:
                    print("\nQUESTION:", q)
                    show(await graph.ainvoke({"question": q}))
                return
            print("Type a question, 'help' for examples, 'exit' to stop.")
            while True:
                try:
                    q = (await asyncio.to_thread(input, "\n> ")).strip()
                except (EOFError, KeyboardInterrupt):
                    return
                if not q:
                    continue
                if q.lower() in ("exit", "quit"):
                    return
                if q.lower() == "help":
                    print(examples())
                    continue
                show(await graph.ainvoke({"question": q}))


def examples() -> str:
    from .config import settings
    from .sites import register
    s = settings()
    keys = list(s.products)
    a = keys[0] if keys else "dataset"
    b = keys[-1] if keys else "dataset"
    named = [z["name"] for z in register() if z["geometry"] is not None]
    lines = ["Which datasets are available?",
             f"Which cluster contains {a} point 1250? Show its history."]
    if named:
        lines.append(f"Analyse {named[0]} in the {a} and {b} products after the elevation adjustment.")
    if s.zones.get("group") and any(z["group"] == s.zones["group"] for z in register()):
        lines.append(f"Run the zone double differences for the {a} dataset.")
    lines += [f"Elevation check of the {b} dataset.",
              f"List the candidate clusters of the {a} dataset, elevation-adjusted.",
              f"Analyse the {b} points within 300 m of {s.site.get('reference_lon')} {s.site.get('reference_lat')}."]
    return "Examples:\n" + "\n".join("  " + x for x in lines)


async def mcp_selfcheck() -> dict:
    """Start the MCP server, list tools and run one lookup (no language model)."""
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    async with stdio_client(server_parameters()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = sorted(t.name for t in (await session.list_tools()).tools)
            status = mcp_result(await session.call_tool("server_status", arguments={}))
            from .config import settings
            ds = next(iter(settings().products))
            lookup = mcp_result(await session.call_tool("find_cluster", arguments={"dataset": ds, "point_id": 0}))
            return {"tools": names, "status": status, f"lookup_{ds}_point_0": lookup}
