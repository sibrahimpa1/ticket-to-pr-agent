"""The service: webhook intake, budget, draft PR jobs, acceptance gate, review, merge and re-checks."""
import hashlib
import hmac
import json
import subprocess
import sys

import pytest

from ticketpilot.platform.adapters import Mock
from ticketpilot.platform.auth import Forbidden
from ticketpilot.platform.store import Store
from ticketpilot.service import ENV, Service, T0, at, demo_run, gh_payload


@pytest.fixture(scope="module")
def demo():
    svc = demo_run()
    yield svc
    svc.close()


def fresh():
    clock = [float(T0)]
    svc = Service(Store(clock=lambda: clock[0]), {k: Mock(k) for k in ENV})

    def until(ts):
        while clock[0] < ts:
            svc.jobs.run_due()
            clock[0] += 60
        svc.jobs.run_due()
    return svc, clock, until


def test_redelivered_webhook_starts_nothing(demo):
    assert len([r for r in demo.s.list("runs") if r["issue"] == "SC-101"]) == 1
    svc, _, _ = fresh()
    assert svc.issue_labelled("SC-101", "agent-ok", "d1")["duplicate"] is False
    assert svc.issue_labelled("SC-101", "agent-ok", "d1")["duplicate"] is True
    assert svc.issue_labelled("SC-101", "bug", "d2") == {"ignored": True}
    svc.close()


def test_runs_over_the_daily_budget_wait_for_the_morning(demo):
    deferred = [e for e in demo.audit.entries() if e["action"] == "run.deferred"]
    assert {e["target"] for e in deferred} == {"SC-107", "SC-102", "SC-103"}
    assert all(e["detail"]["until"] == "Tue 8 Dec 07:00" for e in deferred)
    by_day = {}
    for r in demo.s.list("runs"):
        by_day[r["day"]] = by_day.get(r["day"], 0) + r["cost"]
    # a run starts only if the day's spend plus its estimate fits; the actual cost can differ slightly
    assert all(v <= 0.40 + 0.01 for v in by_day.values())
    assert {r["issue"] for r in demo.s.list("runs") if r["day"] == "2026-12-08" and r["mode"] == "new"} == {"SC-107"}


def test_github_timeout_retries_on_the_same_branch(demo):
    opens = [c for c in demo.adapters["GitHub"].calls if c["op"] == "open_pr" and c["branch"] == "agent/sc-102"]
    assert len(opens) == 2  # the timeout, then the retry
    assert demo.pr("SC-102")["number"] == 42
    assert len([p for p in demo.s.list("prs") if p["branch"] == "agent/sc-102"]) == 1


def test_hidden_acceptance_test_gates_review(demo):
    pr = demo.pr("SC-107")
    assert pr["_status"] == "needs_changes" and pr["acceptance"]["passed"] is False
    assert any(c["op"] == "label" and c.get("add") == "acceptance-failed" for c in demo.adapters["GitHub"].calls)
    assert demo.s.get("handoffs", "SC-107")["kind"] == "acceptance"
    refused = [e for e in demo.audit.entries() if e["action"] == "refused" and e["target"] == "pr.approve" and e["actor"] == "kofi"]
    assert refused and "SC-107" in refused[0]["detail"]["why"]


def test_only_the_tech_lead_merges_and_only_on_the_current_main(demo):
    whys = [e["detail"]["why"] for e in demo.audit.entries() if e["action"] == "refused" and e["target"] == "pr.merge"]
    assert any("Kofi" in w and "Tech lead" in w for w in whys)
    assert any("SC-102 waits for the new main" in w for w in whys)
    assert [m["issue"] for m in demo.merges] == ["SC-101", "SC-103", "SC-102"]
    assert all(demo.pr(i)["merged_by"] == "dana" for i in ("SC-101", "SC-102", "SC-103"))


def test_open_prs_are_rechecked_and_redone_after_a_merge(demo):
    checks = {(r["issue"], r["after"]): r["result"] for r in demo.s.list("rechecks")}
    assert checks[("SC-102", "SC-101")] == "conflict" and checks[("SC-103", "SC-101")] == "conflict"
    assert checks[("SC-102", "SC-103")] == "conflict"
    modes = [r["mode"] for r in sorted(demo.s.list("runs"), key=lambda r: r["id"]) if r["issue"] == "SC-102"]
    assert modes == ["new", "rebase", "rebase"]
    assert [c["op"] for c in demo.adapters["GitHub"].calls].count("update_pr") == 3


def test_main_after_the_merges_has_every_change_and_its_tests_pass(demo):
    src = (demo.main / "src/shipcalc/rates.py").read_text()
    assert ">= FREE_SHIPPING_THRESHOLD" in src and "EXPRESS_SURCHARGE" in src and "def shipping_cost_lb" in src
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], cwd=demo.main, capture_output=True, text=True)
    assert out.returncode == 0, out.stdout[-800:]


def test_handoffs_go_to_the_tech_lead_and_are_taken(demo):
    hs = {h["issue"]: h for h in demo.s.list("handoffs")}
    assert set(hs) == {"SC-104", "SC-105", "SC-106", "SC-107", "SC-109"}
    assert all(h["assignee"] == "dana" and h["_status"] == "taken" for h in hs.values())
    assert hs["SC-105"]["taken_by"] == "kofi"
    texts = [c["text"] for c in demo.adapters["Slack"].calls]
    assert any(t.startswith("SC-104 needs a person") for t in texts)


def test_budget_and_settings_permissions(demo):
    assert demo.s.setting("daily_budget") == 0.60
    svc, _, _ = fresh()
    with pytest.raises(Forbidden):
        svc.update_setting("kofi", "daily_budget", 5)
    with pytest.raises(Forbidden):
        svc.update_setting("lena", "alert_channel", "#x")
    svc.update_setting("ari", "alert_channel", "#x")
    with pytest.raises(Forbidden):
        svc.error_action("dana", 1, "retry")
    svc.close()


def test_audit_chain_and_job_state(demo):
    assert demo.audit.verify()["ok"]
    assert demo.jobs.counts() == {"done": demo.jobs.counts()["done"]}
    acts = {e["action"] for e in demo.audit.entries()}
    assert {"issue.labelled", "run.finished", "pr.opened", "pr.updated", "acceptance.passed", "acceptance.failed",
            "pr.approved", "pr.merged", "pr.conflict", "handoff", "handoff.taken", "setting.changed"} <= acts


def test_a_failing_merge_job_waits_in_the_error_queue():
    svc, clock, until = fresh()
    svc.issue_labelled("SC-101", "agent-ok", "d1")
    until(at(7, 9))
    svc.approve("kofi", "SC-101")
    svc.adapters["GitHub"].fail_next(4, ConnectionError("GitHub API: 502"))
    svc.merge("dana", "SC-101")
    until(at(7, 12))
    dead = svc.jobs.list("dead")
    assert dead and dead[0]["kind"] == "pr.merge"
    svc.error_action("ari", dead[0]["id"], "retry")
    until(at(7, 12, 5))
    assert svc.pr("SC-101")["status"] == "merged"
    svc.close()


def test_api(demo):
    fastapi = pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from ticketpilot.api import make_app
    svc, _, until = fresh()
    c = TestClient(make_app(svc, secret="s3"))
    body = json.dumps({"issue": "SC-101", "label": "agent-ok", "delivery": "d9"}).encode()
    body = json.dumps(gh_payload(101, svc.issues["SC-101"]["title"], svc.issues["SC-101"]["body"], ["bug", "agent-ok"])).encode()
    hdr = {"X-GitHub-Event": "issues", "X-GitHub-Delivery": "d9"}
    assert c.post("/api/webhooks/github", content=body, headers=dict(hdr, **{"X-Hub-Signature-256": "sha256=bad"})).status_code == 401
    sig = "sha256=" + hmac.new(b"s3", body, hashlib.sha256).hexdigest()
    assert c.post("/api/webhooks/github", content=body, headers=dict(hdr, **{"X-Hub-Signature-256": sig})).status_code == 202
    assert c.post("/api/webhooks/github", content=body, headers=dict(hdr, **{"X-Hub-Signature-256": sig})).json() == {"duplicate": True}
    until(at(7, 9))
    keys = {u: svc.keys.issue(u)["token"] for u in ("kofi", "dana", "lena")}
    h = lambda u: {"Authorization": f"Bearer {keys[u]}"}  # noqa: E731
    assert c.get("/api/prs", headers={"X-User": "kofi"}).status_code == 401  # X-User is not trusted by default
    assert c.get("/api/prs", headers=h("kofi")).json()[0]["status"] == "ready"
    assert c.post("/api/prs/SC-101/merge", headers=h("kofi")).status_code == 403
    assert c.post("/api/prs/SC-101/approve", headers=h("kofi")).status_code == 200
    assert c.post("/api/prs/SC-101/merge", headers=h("dana")).status_code == 202
    assert c.get("/api/board", headers={"Authorization": "Bearer pb_nope_nope_nope_nope"}).status_code == 401
    assert c.get("/api/budget", headers=h("lena")).json()["daily_budget"] == 0.40
    assert c.get("/api/health").json()["audit"]["ok"]
    svc.close()
