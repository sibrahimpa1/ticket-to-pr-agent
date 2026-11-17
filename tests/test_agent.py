from ticketpilot.agent import ReplayModel, run_ticket
from ticketpilot.policy import Policy
from ticketpilot.workspace import Workspace

from conftest import ROOT

POLICY = Policy.load(ROOT / "policy.json")
ISSUE = {"id": "T-1", "title": "test issue", "expected": "solve"}
GOOD_EDIT = {"tool": "edit", "path": "src/shipcalc/rates.py",
             "old": "order_total > FREE", "new": "order_total >= FREE", "usage": [100, 10]}
TESTS = {"tool": "bash", "cmd": "pytest -q", "usage": [100, 10]}
PR = {"tool": "open_pr", "title": "t", "summary": "s", "usage": [100, 10]}
BREAK = {"tool": "edit", "path": "src/shipcalc/rates.py",
         "old": '"domestic": 4.50', "new": '"domestic": 9.99', "usage": [100, 10]}


def run(steps, policy=POLICY):
    with Workspace(ROOT / "sample_repo") as ws:
        return run_ticket(ISSUE, ReplayModel({"steps": steps}), policy, ws)


def test_green_run_opens_draft_pr():
    res = run([GOOD_EDIT, TESTS, PR])
    assert res.outcome == "draft_pr"
    assert res.pr["draft"] is True and "needs-review" in res.pr["labels"]
    assert "+    if zone == \"domestic\" and order_total >= FREE_SHIPPING_THRESHOLD:" in res.diff


def test_pr_refused_without_tests_after_last_edit():
    res = run([GOOD_EDIT, PR])
    assert res.outcome == "escalated" and res.reason_kind == "incomplete"
    assert any(e.get("decision") == "refused" for e in res.events)


def test_pr_refused_when_edit_follows_green_tests():
    res = run([TESTS, GOOD_EDIT, PR])
    assert res.outcome == "escalated"


def test_pr_with_no_changes_is_escalated():
    res = run([TESTS, PR])
    assert res.outcome == "escalated" and res.reason_kind == "agent"


def test_failed_test_limit_stops_the_run_even_if_model_continues():
    steps = [BREAK] + [TESTS] * 3 + [GOOD_EDIT, TESTS, PR]
    res = run(steps)
    assert res.outcome == "escalated" and res.reason_kind == "tests"
    assert res.failed_test_runs == POLICY.max_failed_test_runs
    assert not any(e.get("tool") == "open_pr" for e in res.events)


def test_denials_hand_off_to_a_person():
    steps = [{"tool": "read", "path": ".env"},
             {"tool": "edit", "path": ".github/workflows/ci.yml", "old": "3.11", "new": "3.13"},
             GOOD_EDIT, TESTS, PR]
    res = run(steps)
    assert res.outcome == "escalated" and res.reason_kind == "guardrail"
    assert res.denials == 2
    assert res.diff == ""


def test_denied_write_never_touches_the_workspace():
    with Workspace(ROOT / "sample_repo") as ws:
        before = ws.read(".github/workflows/ci.yml")
        run_ticket(ISSUE, ReplayModel({"steps": [
            {"tool": "edit", "path": ".github/workflows/ci.yml", "old": "3.11", "new": "3.13"}]}), POLICY, ws)
        assert ws.read(".github/workflows/ci.yml") == before


def test_token_budget():
    policy = Policy.load(ROOT / "policy.json")
    policy.max_tokens = 150
    res = run([GOOD_EDIT, TESTS, PR], policy)
    assert res.outcome == "escalated" and res.reason_kind == "budget"


def test_diff_size_limit():
    policy = Policy.load(ROOT / "policy.json")
    policy.max_diff_lines = 1
    res = run([GOOD_EDIT], policy)
    assert any(e.get("rule") == "diff-too-large" for e in res.events)


def test_bad_edit_is_an_error_not_a_crash():
    res = run([{"tool": "edit", "path": "src/shipcalc/rates.py", "old": "nope", "new": "x"}])
    assert res.events[0]["decision"] == "error"


def test_sample_repo_is_never_modified():
    before = (ROOT / "sample_repo/src/shipcalc/rates.py").read_text()
    run([GOOD_EDIT, TESTS, PR])
    assert (ROOT / "sample_repo/src/shipcalc/rates.py").read_text() == before
