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
    for view in ("board", "scorecard", "policy", "run", "setup"):
        assert f"{view}" in html
    data = json.loads(html.split("const DATA = ", 1)[1].split(";\nconst card", 1)[0])
    assert {r["issue"] for r in data["card"]["runs"]} == {i["id"] for i in card["issues"]}
    assert "</script" not in json.dumps(data).replace("<\\/", "")
