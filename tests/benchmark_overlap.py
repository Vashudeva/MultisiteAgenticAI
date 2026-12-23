"""No benchmark question may share its action and parameters with an example in the planner prompt.

    MSAI_ROOT=... MSAI_SETTINGS=.../cancano/settings.toml python tests/benchmark_overlap.py
Reads only the site's settings, register and question files (no products, no language model).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from msai_agent.bench import prompt_overlap  # noqa: E402
from msai_agent.config import settings  # noqa: E402

bad = 0
for file in ("benchmark.json", "benchmark_new.json"):
    tasks = json.loads((settings().source.parent / file).read_text())["tasks"]
    shared = prompt_overlap(tasks)
    bad += len(shared)
    print(f"{settings().site_key} {file}: {len(tasks)} questions, overlap with prompt examples: {', '.join(shared) or 'none'}")
sys.exit(1 if bad else 0)
