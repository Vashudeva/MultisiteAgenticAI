"""Questions as visitors type them on the web page: is the right analysis chosen, and does the answer differ?

    MSAI_ROOT=... MSAI_SETTINGS=.../cancano/settings.toml python tests/web_questions.py [--show]
Runs on synthetic or real products. The language model is replaced by a fixed text with an invented rate, which must
never reach the answer.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from msai_agent import llm, web, webqa  # noqa: E402

INVENTED = "The products agree. The rate is 987.6 mm/yr here."
FU = 'Follow-up to my earlier question "{}": {}'
COMMON = [("are you mad", "off_topic"), ("what the hell is this?", "off_topic"), ("tell me a joke please", "off_topic"),
          ("who are you?", "help"), ("Where are the strongest clusters?", "clusters"), ("How does velocity depend on elevation (kappa)?", "elevation"),
          ("Which products do you have?", "overview"), ("how is the ground moving overall?", "overview"),
          (FU.format("Where are the strongest clusters?", "are you mad"), "off_topic")]
CASES = {
    "cancano": [("how is cancano II dam moving?", "structure"), ("how is san giacomo dam moving?", "structure"),
                ("Is the dam sinking?", "structure"), ("Where are the strongest clusters in Cancano?", "clusters"),
                (FU.format("how is cancano II dam moving?", "and in the ascending product?"), "structure"),
                (FU.format("how is cancano II dam moving?", "how is san giacomo dam moving?"), "structure"),
                ("Median motion within 300 m of 10.3192 46.5163", "area"), ("how is Kali Gandaki moving?", "other"),
                ("How fast is Cancano ascending point 10 moving?", "point"), ("Compare the zones by double differences", "zones")],
    "indirasagar": [("how is the bridge moving?", "structure"), ("how does bridge zone Z3 move?", "structure"),
                    ("how is the dam moving?", "structure"), ("how is cancano II dam moving?", "other"), ("Is PS point 5 seasonal?", "point")],
    "kaligandaki": [("how is the spillway moving?", "structure"), ("how do the settling basins move in HyP3?", "structure"),
                    ("how is the powerhouse moving?", "structure"), ("how is cancano II dam moving?", "other"),
                    ("show vertical cluster 1", "cluster")],
}


def kind_of(question: str) -> str:
    _, now = webqa.split_follow_up(question)
    if webqa.other_site(now, web.site_key()):
        return "other"
    if webqa.point_answer(question):
        return "point"
    return webqa.route(question, "global")["kind"]


def main() -> int:
    llm.client = lambda: None
    llm.chat = lambda *a, **k: INVENTED
    bad, answers = 0, {}
    for question, expected in COMMON + CASES[web.site_key()]:
        kind = kind_of(question)
        r = web.handle({"input": {"question": question, "scope": "global", "dataset": "all"}})
        ok = kind == expected and not r["error"] and "987.6" not in r["answer"] and "Traceback" not in r["answer"] and "<" not in r["answer"]
        first = r["answer"].split("\n\n")[0]
        same = answers.setdefault(first, (kind, webqa.structures_in(webqa.split_follow_up(question)[1])))
        ok &= same == (kind, webqa.structures_in(webqa.split_follow_up(question)[1])) or kind == "clusters"
        bad += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {kind:<10} {question[-70:]}")
        if "--show" in sys.argv:
            print("      " + first.replace("\n", "\n      "))
    print(f"web questions: {len(COMMON + CASES[web.site_key()]) - bad} passed, {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
