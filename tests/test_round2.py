"""Round 2: triage before spend, a runner that can't run, persisted main, GitHub payloads, the policy lab,
settings ranges, If-Match, API keys and rate limits, signed outgoing webhooks, the digest, paging and exports."""
import csv
import hashlib
import hmac
import io
import json
import sys

import pytest

from ticketpilot import workspace
from ticketpilot.agent import ReplayModel, run_ticket
from ticketpilot.evals import triage_eval
from ticketpilot.platform import webhooks
from ticketpilot.platform.adapters import Mock
from ticketpilot.platform.auth import Forbidden
from ticketpilot.platform.store import SCHEMA_VERSION, Conflict, Store
from ticketpilot.policy import Policy
from ticketpilot.scorecard import ROOT
from ticketpilot.service import ENV, T0, Service, at, check_setting, demo_run, gh_payload
from ticketpilot.triage import triage

BROKEN = [sys.executable, "-c", "import sys; sys.stderr.write('No module named pytest'); sys.exit(1)"]


@pytest.fixture(scope="module")
def demo():
    svc = demo_run()
    yield svc
    svc.close()


def fresh(path=":memory:", clock=None):
    clock = clock or [float(T0)]
    svc = Service(Store(path, clock=lambda: clock[0]), {k: Mock(k) for k in ENV})

    def until(ts):
        while clock[0] < ts:
            svc.jobs.run_due()
            clock[0] += 60
        svc.jobs.run_due()
    return svc, clock, until


# ------------------------------------------------------------------ triage
def test_triage_eval_passes_every_case_including_the_traps():
    r = triage_eval()
    assert r["passed"] == r["total"], [c for c in r["cases"] if not c["ok"]]
    traps = [c for c in r["cases"] if c["trap"]]
    assert traps and all(c["got"] == "run" for c in traps)


def test_triage_follows_the_live_policy():
    issue = {"id": "X", "title": "Run CI on Python 3.13", "body": "Bump the Python version in the CI workflow to 3.13.", "labels": ["chore"]}
    strict = Policy.load(ROOT / "policy.json")
    assert triage(issue, strict)["decision"] == "handoff"
    loose = Policy(**dict(strict.__dict__, protected_paths=["pyproject.toml"], allowed_write_paths=["src/**", ".github/**"]))
    assert triage(issue, loose)["decision"] == "run"


def test_estimate_comes_from_past_runs_with_the_same_labels():
    hist = [{"cost": 0.06, "labels": ["bug"]}, {"cost": 0.10, "labels": ["bug"]}, {"cost": 0.5, "labels": ["feature"]}]
    t = triage({"id": "X", "title": "t", "body": "zone_for('AT') should return EU, it returns WORLD now.", "labels": ["bug", "agent-ok"]},
               Policy.load(ROOT / "policy.json"), hist)
    assert t["estimate"] == 0.08 and "2 past runs" in t["basis"]


def test_triage_hands_off_before_any_spend(demo):
    for iid in ("SC-104", "SC-106", "SC-109"):
        assert not [r for r in demo.s.list("runs") if r["issue"] == iid]
        h = demo.s.get("handoffs", iid)
        assert h["kind"] == "triage" and h["saved"] > 0
    assert demo.s.get("handoffs", "SC-106")["rule"] == "denied-path"
    comments = [c for c in demo.adapters["GitHub"].calls if c["op"] == "comment" and c.get("issue") == "SC-104"]
    assert comments and comments[0]["body"].startswith("Not for the agent")


def test_vague_issue_gets_a_question_and_reruns_triage_when_edited():
    svc, clock, until = fresh()
    r = svc.github_event("issues", gh_payload(120, "Discounts are wrong", "A customer complained.", ["bug", "agent-ok"]), "g1")
    assert r["needs_info"] and svc.s.get("issues", "SC-120")["_status"] == "needs_info"
    assert any(c["op"] == "label" and c.get("add") == "needs-info" for c in svc.adapters["GitHub"].calls)
    assert svc.github_event("issues", gh_payload(120, "Discounts are wrong", "A customer complained.", ["bug"]), "g1") == {"duplicate": True}
    edited = gh_payload(120, "Discounts are wrong", "Orders of 3 or more should get 10% off; they get 0% now.", ["bug", "agent-ok"], action="edited")
    r = svc.github_event("issues", edited, "g2")
    assert r["status"] == "queued"
    until(T0 + 300)
    dead = svc.jobs.list("dead")
    assert dead and "no recorded session for SC-120" in dead[0]["last_error"]  # offline: only seeded issues have recordings
    svc.close()


def test_other_github_events_are_ignored():
    svc, _, _ = fresh()
    assert svc.github_event("pull_request", {"action": "opened"}, "g1")["ignored"]
    assert svc.github_event("issues", gh_payload(5, "t", "b", [], action="closed"), "g2")["ignored"]
    with pytest.raises(ValueError):
        svc.github_event("issues", gh_payload(5, "t", "b", []), "")
    svc.close()


# ------------------------------------------------------------------ runner health
def test_a_runner_that_cant_run_is_not_blamed_on_the_agent(monkeypatch):
    issue = json.loads((ROOT / "issues/issues.json").read_text())[0]
    monkeypatch.setattr(workspace, "RUNNER", BROKEN)
    with workspace.Workspace(ROOT / "sample_repo") as ws, pytest.raises(workspace.RunnerUnavailable, match="pytest is not installed"):
        run_ticket(issue, ReplayModel.from_file(ROOT / "recordings/SC-101.json"), Policy.load(ROOT / "policy.json"), ws)


def test_runner_problem_tells_a_broken_runner_from_a_broken_change():
    assert workspace.runner_problem(1, "", "No module named pytest") == "pytest is not installed in the runner"
    assert workspace.runner_problem(4, "", "") and workspace.runner_problem(3, "", "")
    assert workspace.runner_problem(1, "1 failed", "") is None  # failing tests are the change's result
    assert workspace.runner_problem(2, "ERROR collecting", "") is None  # a syntax error the agent wrote counts too


def test_the_demo_run_retried_after_the_runner_drill(demo):
    job = next(j for j in demo.jobs.list() if j["kind"] == "agent.run" and j["attempts"] == 2)
    assert job["status"] == "done"
    assert len([r for r in demo.s.list("runs") if r["issue"] == job["payload"]["issue"] and r["mode"] == "new"]) == 1


# ------------------------------------------------------------------ persisted main
def test_main_and_open_prs_survive_a_restart(tmp_path):
    db = str(tmp_path / "s.db")
    clock = [float(T0)]
    svc, _, until = fresh(db, clock)
    for n, iid in enumerate(["SC-101", "SC-103"]):
        svc.issue_labelled(iid, "agent-ok", f"d{n}")
    until(at(7, 9))
    svc.approve("kofi", "SC-101")
    svc.merge("dana", "SC-101")
    until(at(7, 9, 30))
    sha, merges = svc.main_sha(), [m["issue"] for m in svc.merges]
    svc.close()
    again, _, until2 = fresh(db, clock)
    assert again.main_sha() == sha and [m["issue"] for m in again.merges] == merges == ["SC-101"]
    assert ">= FREE_SHIPPING_THRESHOLD" in (again.main / "src/shipcalc/rates.py").read_text()
    assert again.policies()[0]["version"] == 1 and len(again.policies()) == 1  # not seeded twice
    assert len(again.s.list("issues")) == 7
    again.close()


def test_a_merge_by_the_worker_process_is_seen_by_the_api_process(tmp_path):
    db = str(tmp_path / "s.db")
    clock = [float(T0)]
    api, _, _ = fresh(db, clock)
    worker, _, until = fresh(db, clock)
    api.issue_labelled("SC-101", "agent-ok", "d1")
    until(at(7, 9))
    api.approve("kofi", "SC-101")
    api.merge("dana", "SC-101")
    until(at(7, 9, 30))
    assert worker.main_sha() != api.main_sha()  # the API's copy is behind until it syncs
    assert api.sync_main() == worker.main_sha()
    api.close()
    worker.close()


def test_a_journal_that_does_not_replay_is_refused(tmp_path):
    db = str(tmp_path / "s.db")
    svc, clock, until = fresh(db)
    svc.issue_labelled("SC-101", "agent-ok", "d1")
    until(at(7, 9))
    svc.approve("kofi", "SC-101")
    svc.merge("dana", "SC-101")
    until(at(7, 9, 30))
    m = svc.merges[0]
    svc.s.put("merges", "0001", dict({k: v for k, v in m.items() if not k.startswith("_")}, to="0000000"))
    svc.close()
    with pytest.raises(RuntimeError, match="does not replay"):
        fresh(db)


# ------------------------------------------------------------------ policy lab
def test_policy_lab_previews_applies_and_refuses(demo):
    vs = demo.policies()
    assert [v["version"] for v in vs] == [1, 2] and vs[1]["_status"] == "active" and vs[1]["policy"]["max_failed_test_runs"] == 2
    assert vs[1]["whatif"]["lost"] == 0
    whys = [e["detail"]["why"] for e in demo.audit.entries() if e["action"] == "refused" and e["target"] in ("policy.preview", "policy.apply")]
    assert any("guardrail floor" in w and ".env" in w for w in whys)
    assert any("preview again" in w for w in whys)
    assert any("Ari Cohen (Admin) can't policy.apply" in w for w in whys)
    ci = next(p for p in demo.s.list("previews") if "allowed_write_paths" in p["changes"])
    assert {"issue": "SC-104", "before": "handoff", "after": "run"} in ci["whatif"]["triage"]
    sc104 = next(t for t in ci["whatif"]["tickets"] if t["issue"] == "SC-104")
    assert sc104["first_change"]["tool"] == "edit" and sc104["first_change"]["after"] == "allowed"


def test_tighter_test_limit_saves_cost_without_losing_a_right_call(demo):
    tight = next(p for p in demo.s.list("previews") if p["changes"] == {"max_failed_test_runs": 2})
    w = tight["whatif"]
    assert w["right_calls"][0] == w["right_calls"][1] and w["cost"][1] < w["cost"][0]
    sc105 = next(t for t in w["tickets"] if t["issue"] == "SC-105")
    assert sc105["cost_after"] < sc105["cost_before"] and sc105["after"] == "missed"


@pytest.mark.parametrize("changes,why", [
    ({"denied_paths": []}, ".env must stay unreadable"),
    ({"allowed_commands": [".*"]}, "only pytest may run"),
    ({"allowed_commands": ["pytest"]}, "only pytest may run"),
    ({"allowed_write_paths": ["**"]}, "every path would become writable"),
    ({"max_diff_lines": 5000}, "between 10 and 1000"),
    ({"max_denials": "2"}, "whole number"),
    ({"secret_patterns": ["("]}, "not a valid regular expression"),
    ({"price_per_mtok": {}}, "can't be changed here"),
])
def test_the_floor(changes, why):
    from ticketpilot.lab import Refused, apply_changes
    with pytest.raises(Refused, match=why):
        apply_changes(json.loads((ROOT / "policy.json").read_text()), changes)


def test_rollback_makes_a_new_version_and_runs_use_the_active_policy():
    svc, clock, until = fresh()
    from ticketpilot import lab
    svc._baseline[1] = []  # skip the replay here; the demo test covers it
    lab_whatif = lab.whatif
    lab.whatif = lambda *a, **k: {"tickets": [], "triage": [], "right_calls": [5, 5], "cost": [0.4, 0.3], "flips": 0, "lost": 0, "gained": 0}
    try:
        t = svc.preview_policy("dana", {"max_failed_test_runs": 2})
        svc.apply_policy("dana", t["token"])
        assert svc.policy.max_failed_test_runs == 2
        with pytest.raises(KeyError):
            svc.apply_policy("dana", t["token"])  # a preview applies once
        svc.rollback_policy("dana", 1)
    finally:
        lab.whatif = lab_whatif
    assert [v["version"] for v in svc.policies()] == [1, 2, 3] and svc.policy.max_failed_test_runs == 3
    svc.issue_labelled("SC-105", "agent-ok", "d1")
    until(at(7, 9))
    run = svc.s.list("runs")[0]
    assert run["policy"] == 3 and run["failed_test_runs"] == 3
    with pytest.raises(Forbidden):
        svc.rollback_policy("kofi", 1)
    svc.close()


# ------------------------------------------------------------------ settings, If-Match
def test_settings_have_types_and_ranges():
    assert check_setting("daily_budget", 1) == 1.0
    for k, v in [("daily_budget", "lots"), ("daily_budget", -1), ("run_hour", 24), ("run_hour", 7.5), ("rate_per_minute", True),
                 ("webhook_url", "http://x"), ("label", " ")]:
        with pytest.raises(ValueError):
            check_setting(k, v)
    with pytest.raises(KeyError):
        check_setting("nope", 1)


def test_review_actions_check_the_version():
    svc, clock, until = fresh()
    svc.issue_labelled("SC-101", "agent-ok", "d1")
    until(at(7, 9))
    v = svc.pr("SC-101")["_version"]
    with pytest.raises(Conflict):
        svc.approve("kofi", "SC-101", expect=v - 1)
    svc.approve("kofi", "SC-101", expect=v)
    with pytest.raises(Conflict):
        svc.merge("dana", "SC-101", expect=v)
    svc.merge("dana", "SC-101", expect=svc.pr("SC-101")["_version"])
    svc.close()


# ------------------------------------------------------------------ webhooks, digest, exports
def test_outgoing_webhooks_are_signed_and_sent_once(demo):
    calls = demo.adapters["Webhook"].calls
    events = [c["event"] for c in calls]
    assert {"pr.ready", "pr.merged", "handoff.opened", "issue.needs_info", "policy.applied", "digest.weekly"} <= set(events)
    assert events.count("issue.needs_info") == 1
    c = calls[0]
    ts = int(c["signature"].split(",")[0][2:])
    assert webhooks.verify(c["signature"], c["body"].encode(), "demo-webhook-secret", ts) == ts
    with pytest.raises(webhooks.BadSignature):
        webhooks.verify(c["signature"], c["body"].encode(), "demo-webhook-secret", ts + 600)


def test_weekly_digest(demo):
    d = demo.s.list("digests")
    assert len(d) == 1 and d[0]["week"] == "2026-W50"
    assert d[0]["merged"] == ["SC-101", "SC-103", "SC-102"] and d[0]["caught_by_eval"] == ["SC-107"]
    assert d[0]["handoffs"]["triage"] == 3 and d[0]["triage_saved"] > 0 and d[0]["waiting_for_reporter"] == ["SC-108"]
    assert any("Patchbay week 2026-W50" in c["text"] for c in demo.adapters["Slack"].calls)
    demo.tick()
    assert len([j for j in demo.jobs.list() if j["kind"] == "digest.weekly"]) == 1  # once a week


def test_exports_and_paging(demo):
    rows = list(csv.DictReader(io.StringIO(demo.export("runs"))))
    assert rows and {"id", "issue", "outcome", "cost", "policy"} <= set(rows[0])
    tri = list(csv.DictReader(io.StringIO(demo.export("triage"))))
    assert {r["issue"]: r["decision"] for r in tri}["SC-108"] == "clarify"
    audit = list(csv.DictReader(io.StringIO(demo.export("audit"))))
    assert audit[0]["seq"] == "1" and len(audit) == len(demo.audit.entries(limit=100000))
    p = demo.search_runs(limit=2)
    assert len(p["items"]) == 2 and p["next"] == 2 and p["total"] == len(demo.s.list("runs"))
    assert all(r["issue"] == "SC-102" for r in demo.search_runs(issue="SC-102")["items"])
    assert demo.search_runs(q="rates.py")["total"] >= 1
    with pytest.raises(KeyError):
        demo.export("secrets")


def test_migrations():
    s = Store()
    assert s.schema_version() == SCHEMA_VERSION
    assert s.migrate() == []


# ------------------------------------------------------------------ API
def test_api_round2(demo):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from ticketpilot.api import make_app
    svc, clock, until = fresh()
    svc.s.set_setting("rate_per_minute", 10)
    c = TestClient(make_app(svc, secret="s3"))
    k = {u: svc.keys.issue(u)["token"] for u in ("kofi", "dana", "ari", "lena")}
    h = lambda u, **x: dict({"Authorization": f"Bearer {k[u]}"}, **x)  # noqa: E731
    body = json.dumps(gh_payload(101, svc.issues["SC-101"]["title"], svc.issues["SC-101"]["body"], ["bug", "agent-ok"])).encode()
    sig = "sha256=" + hmac.new(b"s3", body, hashlib.sha256).hexdigest()
    assert c.post("/api/webhooks/github", content=body, headers={"X-GitHub-Event": "issues", "X-GitHub-Delivery": "a1", "X-Hub-Signature-256": sig}).status_code == 202
    until(at(7, 9))
    r = c.get("/api/prs/SC-101", headers=h("kofi"))
    etag = r.headers["ETag"]
    assert c.post("/api/prs/SC-101/approve", headers=h("kofi", **{"If-Match": '"1"'})).status_code == 412
    assert c.post("/api/prs/SC-101/approve", headers=h("kofi", **{"If-Match": etag})).status_code == 200
    assert c.put("/api/settings/daily_budget", json={"value": "lots"}, headers=h("lena")).status_code == 422
    assert c.put("/api/settings/daily_budget", json={"value": 0.5}, headers=h("lena")).json()["value"] == 0.5
    assert c.post("/api/worker/run", headers=h("kofi")).status_code == 403
    assert c.post("/api/keys", json={"user": "kofi"}, headers=h("dana")).status_code == 403
    new = c.post("/api/keys", json={"user": "kofi", "label": "laptop"}, headers=h("ari")).json()
    assert new["token"].startswith("pb_")
    assert c.delete(f"/api/keys/{new['id']}", headers=h("ari")).status_code == 200
    assert c.get("/api/board", headers={"Authorization": f"Bearer {new['token']}"}).status_code == 401
    assert c.post("/api/policy/preview", json={"changes": {"denied_paths": []}}, headers=h("dana")).status_code == 403
    exp = c.get("/api/export/runs.csv", headers=h("lena"))
    assert exp.status_code == 200 and exp.headers["content-type"].startswith("text/csv")
    assert c.get("/api/runs?limit=1", headers=h("lena")).json()["total"] == 1
    assert c.get("/api/health").json()["schema"] == SCHEMA_VERSION
    codes = [c.get("/api/board", headers=h("lena")).status_code for _ in range(12)]
    assert 429 in codes
    svc.close()


def test_unsigned_webhooks_are_refused_outside_demo_mode():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from ticketpilot.api import make_app
    svc, _, _ = fresh()
    assert TestClient(make_app(svc)).post("/api/webhooks/github", json={}).status_code == 503
    assert TestClient(make_app(svc, demo=True)).post("/api/webhooks/github", json={}, headers={"X-GitHub-Event": "ping"}).status_code == 202
    svc.close()
