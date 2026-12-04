"""Run a site's website connector against the WordPress stub (tests/wp_stub) over plain HTTP.

    MSAI_SETTINGS=... MSAI_BRIDGE_KEY=... python tests/stub_connector.py http://127.0.0.1:8099 publish|serve
Test use only: the real connector accepts HTTPS sites only.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from msai_agent import web  # noqa: E402

url, what = sys.argv[1], sys.argv[2]
web.site = lambda: url.rstrip("/")
if what == "publish":
    print(web.call("worker/ping", {}))
    print(web.register_site())
    web.publish_layers(force=True)
    print(web.status()["sites"][web.site_key()]["layers"])
else:
    sys.exit(web.serve())
