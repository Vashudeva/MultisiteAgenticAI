"""End-to-end test without WordPress: plugin (PHP stand-in) + one connector per site + questions.

    python tests/make_synthetic.py /tmp/msai_test
    python tests/run_e2e.py /tmp/msai_test            # needs php on PATH; port 8099

Starts `php -S` with tests/wp_stub/router.php, uploads each site's description and map layers, starts the
connectors, asks one question per scope and checks the answers. Without Ollama the written summary is
replaced by a note; the measured values are still returned. Open http://127.0.0.1:8099/ during the test to
see the page (Leaflet from tests/wp_stub needs `npm install leaflet@1.9.4 @geoman-io/leaflet-geoman-free@2.20.2`
in the folder given by MSAI_STUB_NODE).
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8099"
API = URL + "/wp-json/msai/v1/"


def call(path, body=None):
    req = urllib.request.Request(API + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
    try:
        return json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        return {"http_status": e.code, **json.loads(e.read() or b"{}")}


def main():
    test = Path(sys.argv[1]).resolve()
    state = Path(tempfile.mkdtemp(prefix="msai_stub_"))
    env = dict(os.environ, MSAI_STUB_DIR=str(state), MSAI_STUB_ADMIN="1")
    procs = [subprocess.Popen(["php", "-S", "127.0.0.1:8099", str(REPO / "tests/wp_stub/router.php")], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    try:
        time.sleep(1)
        call("status")
        token = json.loads((state / "options.json").read_text())["msai_bridge_token"]
        cenv = dict(os.environ, MSAI_ROOT=str(test / "root"), MSAI_BRIDGE_KEY=token, PYTHONWARNINGS="ignore")
        sites = ["kaligandaki", "cancano", "indirasagar"]
        for s in sites:
            e = dict(cenv, MSAI_SETTINGS=str(test / "settings" / s / "settings.toml"))
            subprocess.run([sys.executable, str(REPO / "tests/stub_connector.py"), URL, "publish"], env=e, check=True)
            procs.append(subprocess.Popen([sys.executable, str(REPO / "tests/stub_connector.py"), URL, "serve"], env=e))
        time.sleep(5)
        st = call("status")
        assert set(st["order"]) == set(sites) and all(v["online"] for v in st["sites"].values()), st
        questions = [
            {"site": "cancano", "scope": "global", "dataset": "all", "question": "Where are the strongest clusters? Show them on the map."},
            {"site": "indirasagar", "scope": "structure", "structure": "bridge zone Z3", "dataset": "all", "question": "How has this zone moved?"},
            {"site": "kaligandaki", "scope": "selection", "dataset": "descending", "radius_m": 300,
             "geometry": {"type": "Point", "coordinates": [83.585, 27.985]}, "question": "How has this area moved since 2020?"},
        ]
        ok = True
        for q in questions:
            job = call("ask", q)
            assert "job_id" in job, job
            for _ in range(300):
                r = call("job/" + job["job_id"])
                if r["status"] in ("done", "error"):
                    break
                time.sleep(1)
            good = r["status"] == "done" and "Measured values" in r["answer"] and r["statistics"]
            ok &= bool(good)
            print(f"{q['site']:<12} {q['scope']:<10} {'PASS' if good else 'FAIL'}  results={len(r['statistics'])} "
                  f"outlines={len(r['annotations'])}")
        bad = call("ask", {"site": "cancano", "scope": "structure", "structure": "spillway", "dataset": "all",
                           "question": "How has the spillway moved?"})
        ok &= bad.get("http_status") == 400
        print("unknown structure refused:", bad.get("http_status") == 400)
        print("E2E", "PASSED" if ok else "FAILED")
        return 0 if ok else 1
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    sys.exit(main())
