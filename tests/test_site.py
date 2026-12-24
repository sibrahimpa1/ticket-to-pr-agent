import json
import random
import re
import shutil
import subprocess
import itertools

import pytest

from ticketpilot import diffs, mergequeue, oracle, review
from ticketpilot.scorecard import run_all
from ticketpilot.site import build, page

from conftest import ROOT, fork_demo


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    card = run_all(ROOT)
    html = build(card, tmp_path_factory.mktemp("site") / "index.html").read_text()
    return card, html, json.loads(html.split("const DATA = ", 1)[1].split(";\n// Browser port", 1)[0])


def test_site_is_self_contained_and_has_every_view(built):
    card, html, data = built
    assert "Demo data" in html and "github.com/sibrahimpa1/ticket-to-pr-agent" in html
    assert not re.search(r'<script[^>]+src=|<link[^>]+href="http', html)
    for view in ("review", "queue", "tickets", "policy", "report", "settings"):
        assert f'["{view}", ' in html
    assert "var Gate" in html and "var Review" in html
    assert {r["issue"] for r in data["card"]["runs"]} == {i["id"] for i in card["issues"]}
    assert "</script" not in json.dumps(data).replace("<\\/", "")
    assert html.count("</script>") == 1 and "<!--" not in html.split("<script>", 1)[1]


def test_every_earlier_address_still_leads_somewhere(built):
    moved = built[1].split("const MOVED = ", 1)[1].split("};", 1)[0]
    for old in ("bay", "start", "run", "triage", "lab", "week", "main", "scorecard", "setup", "admin"):
        assert re.search(rf"\b{old}: ", moved), old


def test_the_page_only_runs_its_own_script(built):
    import base64
    import hashlib
    for html in (built[1], page()):
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        assert "'sha256-%s'" % base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() in html
        assert not re.search(r'\son\w+="', html)


def test_site_payload_has_the_round2_parts(built):
    v = built[2]["svc"]
    assert {t["decision"] for t in v["triage"]} == {"run", "handoff", "clarify"}
    assert [p["version"] for p in v["policies"]] == [1, 2] and len(v["previews"]) == 2
    assert v["digests"] and v["hooks"] and v["merges"] and v["keys"]
    assert all("token" not in k for k in v["keys"])  # key ids only, never a token
    assert built[2]["card"]["triage_eval"]["passed"] == built[2]["card"]["triage_eval"]["total"]


def test_sample_text_is_called_sample(built):
    assert all(r["model"].startswith("sample session") for r in built[2]["card"]["runs"])
    for f in (ROOT / "recordings").glob("*.json"):
        assert json.loads(f.read_text())["model"].startswith("sample session"), f.name


# ------------------------------------------------------------------ the demo's answers are the service's answers
def test_the_table_of_test_results_matches_the_service(built):
    o, svc = built[2]["oracle"], fork_demo()
    try:
        def looked_up(ids):
            run = o["combos"][",".join(f"{i}@{len(svc.pr(i)['rounds']) - 1}" for i in o["order"] if i in ids)]
            return bool(run["failed"]), run["passed"], [f["test"] for f in run["failed"]]
        for ids in (["SC-110"], ["SC-107", "SC-110"], ["SC-110", "SC-107", "SC-111"], ["SC-111", "SC-107", "SC-112"], o["order"]):
            r = svc._try(ids)
            assert looked_up(ids) == (not r["ok"], int(re.search(r"(\d+) passed", r["summary"]).group(1)), [f["test"] for f in r["failed"]])
        svc.queue_run("dana")
        svc.demo_until(svc.s.clock() + 300)
        assert o["combos"]["SC-110@0,SC-107@1"]["main"] == svc.main_sha()
    finally:
        svc.close()
    assert set(o["rounds"]) == {"SC-111@1", "SC-112@1"} and all(r["pr"]["acceptance"]["passed"] for r in o["rounds"].values())


def test_the_demo_prs_apply_in_any_order():
    svc = fork_demo()
    try:
        for order in itertools.permutations(oracle.ORDER):
            tree = svc._apply("")
            try:
                for i in order:
                    diffs.apply(tree, svc.pr(i)["diff"])
            finally:
                shutil.rmtree(tree)
    finally:
        svc.close()


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_browser_review_and_queue_match_python(tmp_path):
    rng = random.Random(3)
    people, cases = ["dana", "kofi", "noor"], {"missing": [], "settle": [], "queue": []}
    want = {"missing": [], "settle": [], "queue": []}
    for _ in range(300):
        need = review.required(rng.sample(["a.py", "b.py", "c.py"], rng.randint(1, 3)), [["a.py", ["dana"]], ["b.py", ["kofi", "noor"]]], rng.choice(["low", "high"]))
        args = [need, rng.sample(people, rng.randint(0, 3)), [{"status": rng.choice(["sent", "untouched", "addressed", "resolved"])} for _ in range(rng.randint(0, 3))]]
        cases["missing"].append(args)
        want["missing"].append(review.missing(*args))

        old = [f"l{n}" for n in range(rng.randint(3, 30))]
        new = [x for x in old if rng.random() > 0.1]
        for _ in range(rng.randint(0, 4)):
            new.insert(rng.randint(0, len(new)), f"n{rng.random()}")
        between = diffs.make({"f": "\n".join(old) + "\n"}, {"f": "\n".join(new) + "\n"})
        line = rng.randint(1, len(old))
        c = [{"file": "f", "side": rng.choice(["new", "new", "old"]), "line": line, "quote": old[line - 1], "case": rng.choice([None, None, "x"]), "status": rng.choice(["sent", "untouched", "resolved"]), **rng.choice([{}, {}, {"call": "f(1)"}])}]
        alt = [{"file": "f", "line": 1, "before": old[line - 1], "after": "x", "caught": rng.random() < 0.5}] if rng.random() < 0.5 else []
        calls = rng.choice([[], ["f(1)"], ["f(2)"]])
        cases["settle"].append([c, diffs.parse(between), alt, calls])
        want["settle"].append(review.settle(c, between, alt, calls))

        order = rng.sample("abcdefg", rng.randint(0, 7))
        bad = [[x] for x in order if rng.random() < 0.12] + [list(p) for p in itertools.combinations(order, 2) if rng.random() < 0.1]
        flaky = rng.random() < 0.2

        def test(ids, seen=[], bad=bad, flaky=flaky, first=[True]):  # noqa: B006
            hit = [b for b in bad if set(b) <= set(ids)]
            if not hit and flaky and first[0]:
                first[0] = False
                return {"ok": False, "summary": "1 failed", "failed": [{"test": "flaky", "why": ""}]}
            return {"ok": not hit, "summary": f"{len(hit)} failed", "failed": [{"test": "+".join(b), "why": ""} for b in hit]}
        test.__defaults__[-1][0] = True
        cases["queue"].append([order, bad, flaky])
        want["queue"].append(mergequeue.run_pass(order, test))
    (tmp_path / "c.json").write_text(json.dumps(cases))
    (tmp_path / "r.js").write_text("""
const R = require(process.argv[2]), c = JSON.parse(require('fs').readFileSync(process.argv[3]));
const run = ([order, bad, flaky]) => { let first = true; return R.runPass(order, ids => { const hit = bad.filter(b => b.every(x => ids.includes(x)));
  if (!hit.length && flaky && first) { first = false; return {ok: false, summary: '1 failed', failed: [{test: 'flaky', why: ''}]}; }
  return {ok: !hit.length, summary: hit.length + ' failed', failed: hit.map(b => ({test: b.join('+'), why: ''}))}; }); };
process.stdout.write(JSON.stringify({missing: c.missing.map(a => R.missing(...a)), settle: c.settle.map(a => R.settle(...a)), queue: c.queue.map(run)}));
""")
    out = subprocess.run(["node", str(tmp_path / "r.js"), str(ROOT / "ticketpilot/web/review.js"), str(tmp_path / "c.json")], check=True, capture_output=True, text=True)
    got = json.loads(out.stdout)
    for kind in want:
        for w, g, c in zip(json.loads(json.dumps(want[kind])), got[kind], cases[kind]):
            assert g == w, (kind, c)


# ------------------------------------------------------------------ the same page on the service
def test_the_service_serves_the_page_and_its_state():
    fastapi = pytest.importorskip("fastapi.testclient")
    from ticketpilot.api import make_app
    svc = fork_demo()
    try:
        c = fastapi.TestClient(make_app(svc, trust_x_user=True))
        r = c.get("/")
        assert r.status_code == 200 and "const DATA = null;" in r.text and "SC-1" not in r.text
        assert "script-src 'sha256-" in r.headers["content-security-policy"] and "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert c.get("/api/state").status_code == 401
        s = c.get("/api/state", headers={"X-User": "kofi"}).json()
        assert s["me"] == "kofi" and s["queue"] == ["SC-110", "SC-107"] and s["prs"][0]["hunks"]
        assert "pb_" not in json.dumps(s["keys"])
    finally:
        svc.close()


def test_seed_writes_the_demo_with_a_new_key(tmp_path, monkeypatch, capsys):
    from ticketpilot import service
    from ticketpilot.__main__ import main
    from ticketpilot.platform.store import Store
    monkeypatch.setattr(service, "demo_review", fork_demo)
    monkeypatch.setenv("PATCHBAY_DB", str(tmp_path / "s.db"))
    assert main(["seed"]) == 0
    key = capsys.readouterr().out.split()[-1]
    svc = service.Service(Store(str(tmp_path / "s.db")))
    try:
        assert svc.keys.resolve(key)["user"] == "dana" and svc.keys.resolve("pb_demo_dana_laptop_000000") is None
        assert svc.main_sha() and svc.audit.verify()["ok"]
    finally:
        svc.close()
    assert main(["seed"]) == 2  # never over an existing database
