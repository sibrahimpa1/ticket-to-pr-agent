"""Evidence, risk, review rounds and required approvals."""
import pytest

from ticketpilot import diffs, evidence, review
from ticketpilot.platform.auth import Forbidden
from ticketpilot.platform.store import Conflict
from ticketpilot.service import ROOT
from ticketpilot.workspace import copy_repo

from conftest import fork_demo

RATES, ZONES, INVOICE = "src/shipcalc/rates.py", "src/shipcalc/zones.py", "src/shipcalc/invoice.py"


@pytest.fixture
def svc():
    s = fork_demo()
    yield s
    s.close()


def later(svc, minutes=5):
    svc.demo_until(svc.s.clock() + 60 * minutes)


def line_of(svc, issue, text):
    return next((f["path"], ln["new"]) for f in diffs.parse(svc.pr(issue)["diff"]) for h in f["hunks"] for ln in h["lines"] if text in ln["text"] and ln["new"])


def comment(svc, issue, where, **kw):
    path, line = line_of(svc, issue, where)
    return dict({"file": path, "line": line, "text": "Please change this."}, **kw)


def missed(svc, issue):
    return [m for m in svc.pr(issue)["evidence"]["alterations"] if not m["caught"]]


# ------------------------------------------------------------------ evidence
def test_only_what_the_diff_changed_is_altered():
    before = {"a.py": 'EU = {"AT", "BE"}\n\n\ndef f(x):\n    return x > 1 and x < 9\n'}
    after = {"a.py": 'EU = {"AT", "BE", "PL"}\n\n\ndef f(x):\n    return x > 1 and x <= 9\n'}
    out = evidence.mutants(after["a.py"], evidence.touched(diffs.make(before, after))["a.py"])
    assert [(m["line"], m["after"]) for m in out] == [(1, 'EU = {"AT", "BE", "PL_"}'), (5, "return x > 1 and x < 9")]


def test_alterations_are_valid_python_and_leave_messages_alone():
    src = 'def f(a, b):\n    """Doc 1."""\n    if a == 1 or b in (2, 3):\n        raise ValueError("no 5")\n    return a.strip() + b\n'
    out = evidence.mutants(src, {n: [(0, 99)] for n in range(1, 6)})
    for m in out:
        compile(m["text"], "x", "exec")
    lines = [m["after"] for m in out]
    assert "pass" in lines and "return a + b" in lines and "if a == 1 and b in (2, 3):" in lines
    assert not any("Doc" in x or "no 6" in x for x in lines)


def test_evidence_says_when_tests_prove_nothing(tmp_path):
    base = tmp_path / "base"
    copy_repo(ROOT / "sample_repo", base)
    src = diffs.read_text(base / RATES)
    test = "def test_nothing():\n    assert True\n"
    diff = diffs.make({RATES: src, "tests/test_n.py": None}, {RATES: src.replace("4.10}", "4.20}"), "tests/test_n.py": test})
    tree = tmp_path / "tree"
    copy_repo(base, tree)
    diffs.apply(tree, diff)
    e = evidence.measure(base, tree, diff)
    assert e["without_change"] == "passes" and "PER_KG" in e["changed"] and "shipping_cost" in e["used_by"]
    r = evidence.score(e, diff, {}, 200, {"sensitive_paths": [], "medium": 25, "high": 50})
    assert r["points"] == sum(p["points"] for p in r["parts"]) and any("also pass without" in p["what"] for p in r["parts"])
    e = evidence.measure(base, tree, diffs.only(diff, lambda p: not evidence.is_test(p)))
    assert e["without_change"] == "none"


def test_the_demo_prs_carry_their_evidence(svc):
    assert [m["after"] for m in missed(svc, "SC-112")] == ["if discount < 0 or discount >= 1:"]
    for issue in ("SC-101", "SC-107", "SC-110", "SC-111", "SC-112"):
        pr = svc.pr(issue)
        assert pr["evidence"]["without_change"] == "fails" and pr["risk"]["points"] == sum(p["points"] for p in pr["risk"]["parts"])
    assert svc.pr("SC-112")["risk"]["level"] == "high" and svc.pr("SC-101")["risk"]["level"] == "low"


# ------------------------------------------------------------------ owners and approvals
def test_owners_last_rule_wins():
    rules = review.parse_owners("# c\n*.md @a\n/src/ @b @c\n/src/x.py @d # note\n")
    assert review.owners_of("docs/r.md", rules) == ["a"] and review.owners_of("src/y/z.py", rules) == ["b", "c"]
    assert review.owners_of("src/x.py", rules) == ["d"] and review.owners_of("other.py", rules) == []


@pytest.mark.parametrize("level,approvals,left", [
    ("low", [], ["an owner of x.py"]), ("low", ["kofi"], ["an owner of x.py"]), ("low", ["noor"], []),
    ("high", ["noor"], ["1 more approval"]), ("high", ["kofi"], ["an owner of x.py"]), ("high", ["kofi", "noor"], []), ("high", [], ["an owner of x.py", "1 more approval"])])
def test_who_is_missing(level, approvals, left):
    need = review.required(["src/x.py"], [["/src/x.py", ["noor"]]], level)
    assert review.missing(need, approvals, []) == left


def test_a_high_risk_pr_needs_an_owner_and_a_second_person(svc):
    assert svc.pr("SC-112")["approvals"] == ["kofi"] and svc.pr("SC-112")["status"] == "ready"
    with pytest.raises(Forbidden, match="already approved"):
        svc.approve("kofi", "SC-112")
    with pytest.raises(Forbidden, match="an owner of invoice.py"):
        svc.queue_add("dana", "SC-112")
    svc.approve("noor", "SC-112")
    assert svc.pr("SC-112")["status"] == "approved"


def test_an_owner_must_approve_even_at_low_risk(svc):
    svc.approve("noor", "SC-111")  # noor owns zones and invoice, not rates
    assert svc.pr("SC-111")["status"] == "ready" and svc.missing(svc.pr("SC-111")) == ["an owner of rates.py"]


def test_withdrawing_an_approval_takes_the_pr_off_the_queue(svc):
    svc.withdraw("noor", "SC-107")
    assert svc.pr("SC-107")["status"] == "ready" and [q["issue"] for q in svc.queue()] == ["SC-110"]
    with pytest.raises(Forbidden):
        svc.withdraw("dana", "SC-110")


# ------------------------------------------------------------------ rounds
def test_a_comment_became_a_round_in_the_demo(svc):
    pr = svc.pr("SC-107")
    assert [r["n"] for r in pr["rounds"]] == [0, 1] and pr["comments"][0]["status"] == "addressed"
    assert "+    code = country.strip().upper()" in pr["diff"] and pr["between"]


def test_an_untested_case_is_settled_by_a_test_that_catches_it(svc):
    m = missed(svc, "SC-112")[0]
    svc.request_changes("dana", "SC-112", [{"file": m["file"], "line": m["line"], "case": m["after"], "text": "Test exactly 100%."}])
    pr = svc.pr("SC-112")
    assert pr["status"] == "revising" and pr["approvals"] == []  # approvals were for the earlier diff
    later(svc)
    pr = svc.pr("SC-112")
    assert pr["status"] == "ready" and pr["comments"][0]["status"] == "addressed" and not missed(svc, "SC-112")
    assert pr["risk"]["level"] == "medium" and pr["required"]["count"] == 1


def test_a_comment_the_round_did_not_touch_blocks_approval_until_resolved(svc):
    svc.request_changes("dana", "SC-112", [comment(svc, "SC-112", "discount=0.0")])
    later(svc)
    pr = svc.pr("SC-112")
    assert pr["status"] == "ready" and pr["comments"][0]["status"] == "untouched"
    with pytest.raises(Forbidden, match="1 open comment"):
        svc.approve("dana", "SC-112")
    svc.resolve_comment("dana", "SC-112", 1)
    svc.approve("dana", "SC-112")
    assert svc.pr("SC-112")["status"] == "approved"


def test_rounds_are_bounded_and_then_a_person_takes_over(svc):
    svc.rules = dict(svc.rules, max_rounds=1)
    svc.request_changes("dana", "SC-112", [comment(svc, "SC-112", "discount=0.0")])
    later(svc)
    svc.request_changes("dana", "SC-112", [comment(svc, "SC-112", "discount=0.0")])
    assert svc.pr("SC-112")["status"] == "needs_changes" and svc.s.get("handoffs", "SC-112")["kind"] == "rounds"
    later(svc)
    assert len(svc.pr("SC-112")["rounds"]) == 2


def test_a_round_that_cannot_run_gives_the_pr_back(svc):
    svc.request_changes("dana", "SC-110", [comment(svc, "SC-110", '"PL", "PT"')])
    assert [q["issue"] for q in svc.queue()] == ["SC-107"]
    later(svc, 60)
    assert svc.pr("SC-110")["status"] == "needs_changes" and svc.pr("SC-110")["comments"][0]["status"] == "sent"
    assert [j["kind"] for j in svc.jobs.list("dead")] == ["agent.run"]


@pytest.mark.parametrize("change,why", [
    ({"line": 999}, "not in this diff"), ({"file": "src/shipcalc/other.py"}, "not in this diff"), ({"text": ""}, "between 1 and"),
    ({"text": "x" * 1001}, "between 1 and"), ({"text": "use API_KEY = 'abcd1234abcd1234abcd'"}, "credential"), ({"case": "return 1"}, "untested case"), ({"side": "left"}, "not in this diff")])
def test_comments_are_checked_before_they_reach_the_agent(svc, change, why):
    with pytest.raises(ValueError, match=why):
        svc.request_changes("dana", "SC-112", [comment(svc, "SC-112", "discount=0.0", **change)])
    assert svc.pr("SC-112")["status"] == "ready"


def test_who_may_ask_for_changes_and_on_which_version(svc):
    c = [comment(svc, "SC-112", "discount=0.0")]
    with pytest.raises(Forbidden):
        svc.request_changes("mira", "SC-112", c)
    with pytest.raises(Conflict):
        svc.request_changes("dana", "SC-112", c, expect=1)
    for bad in ([], None, "x", [1], c * 21):
        with pytest.raises(ValueError):
            svc.request_changes("dana", "SC-112", bad)


def test_lines_are_followed_through_a_round():
    a = "".join(f"l{n}\n" for n in range(1, 31))
    b = a.replace("l5\n", "l5\nnew\n").replace("l20\n", "changed\n")
    hunks = diffs.parse(diffs.make({"f": a}, {"f": b}))[0]["hunks"]
    assert review.follow(1, hunks) == (1, False) and review.follow(12, hunks) == (13, False) and review.follow(30, hunks) == (31, False)
    assert review.follow(20, hunks) == (None, True) and review.follow(5, hunks)[1] is True


# ------------------------------------------------------------------ over HTTP
def test_the_review_and_queue_endpoints(svc):
    fastapi = pytest.importorskip("fastapi.testclient")
    from ticketpilot.api import make_app
    c = fastapi.TestClient(make_app(svc, trust_x_user=True))
    dana, mira = {"X-User": "dana"}, {"X-User": "mira"}
    r = c.get("/api/prs/SC-112", headers=dana)
    assert r.json()["risk"]["level"] == "high" and r.json()["evidence"]["alterations"]
    body = {"comments": [comment(svc, "SC-112", "discount=0.0")]}
    assert c.post("/api/prs/SC-112/changes", json=body, headers=mira).status_code == 403
    assert c.post("/api/prs/SC-112/changes", json=body, headers=dict(dana, **{"If-Match": '"1"'})).status_code == 412
    assert c.post("/api/prs/SC-112/changes", json={"comments": "x"}, headers=dana).status_code == 422
    assert c.post("/api/prs/SC-112/changes", json=body, headers=dict(dana, **{"If-Match": r.headers["ETag"]})).status_code == 202
    assert c.post("/api/prs/SC-112/comments/1/resolve", headers=dana).status_code == 403  # the agent has it
    assert c.post("/api/prs/SC-112/comments/9/resolve", headers=dana).status_code == 404
    assert c.post("/api/prs/SC-111/approve", headers=dana).json()["status"] == "approved"
    assert len(c.post("/api/queue", json={"issue": "SC-111"}, headers=dana).json()) == 3
    assert c.delete("/api/prs/SC-111/approve", headers=dana).json()["status"] == "ready"
    assert [q["issue"] for q in c.put("/api/queue", json={"order": ["SC-107", "SC-110"]}, headers=dana).json()] == ["SC-107", "SC-110"]
    assert c.post("/api/queue/run", headers=mira).status_code == 403
    assert c.post("/api/queue/run", headers=dana).status_code == 202 and c.get("/api/queue", headers=dana).json()["running"]
    later(svc)
    q = c.get("/api/queue", headers=dana).json()
    assert not q["queue"] and q["batches"][0]["landed"] == ["SC-107", "SC-110"]
