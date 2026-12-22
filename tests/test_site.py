import json
import re

from ticketpilot.scorecard import run_all
from ticketpilot.site import build

from conftest import ROOT


def test_site_is_self_contained_and_has_every_view(tmp_path):
    card = run_all(ROOT)
    html = build(card, tmp_path / "index.html").read_text()
    assert "Demo on synthetic data" in html
    assert not re.search(r'<script[^>]+src=|<link[^>]+href="http', html)
    for view in ("bay", "triage", "lab", "week", "main", "scorecard", "setup", "admin", "run"):
        assert f'{view}' in html
    assert "var Gate" in html and "First run" in html
    data = json.loads(html.split("const DATA = ", 1)[1].split(";\n// Browser port", 1)[0])
    assert {r["issue"] for r in data["card"]["runs"]} == {i["id"] for i in card["issues"]}
    assert "</script" not in json.dumps(data).replace("<\\/", "")


def test_site_payload_has_the_round2_parts(tmp_path):
    html = build(run_all(ROOT), tmp_path / "index.html").read_text()
    data = json.loads(html.split("const DATA = ", 1)[1].split(";\n// Browser port", 1)[0])
    v = data["svc"]
    assert {t["decision"] for t in v["triage"]} == {"run", "handoff", "clarify"}
    assert [p["version"] for p in v["policies"]] == [1, 2] and len(v["previews"]) == 2
    assert v["digests"] and v["hooks"] and v["merges"] and v["keys"]
    assert all("token" not in k for k in v["keys"])  # key ids only, never a token
    assert data["card"]["triage_eval"]["passed"] == data["card"]["triage_eval"]["total"]
