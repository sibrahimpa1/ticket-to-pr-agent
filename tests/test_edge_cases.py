"""Things that went wrong at the edges: many records, a second click, a failed step, a message lost half way."""
import pytest

from ticketpilot import lab
from ticketpilot.platform.auth import Forbidden
from ticketpilot.platform.jobs import Permanent
from ticketpilot.service import check_setting, gh_payload

from conftest import fork_demo
from test_security import fresh

VAGUE = "A customer complained about the shipping on their order."
CLEAR = "Kosovo is charged world rates. XK should pay EU rates: 1 kg is 11.40, not 19.10."


@pytest.fixture
def svc():
    s = fork_demo()
    yield s
    s.close()


@pytest.fixture
def new():
    s, clock, until = fresh()
    s.clock, s.until = clock, until
    yield s
    s.close()


def jobs(svc, kind, *status):
    return [j for j in svc.jobs.list(limit=100000) if j["kind"] == kind and (not status or j["status"] in status)]


def go(svc, minutes=5):
    svc.demo_until(svc.s.clock() + 60 * minutes)


def label(svc, number, delivery, title="Kosovo is charged world rates", body=CLEAR):
    return svc.github_event("issues", gh_payload(number, title, body, ["bug", "agent-ok"], sender="mira"), delivery)


# ------------------------------------------------------------------ many records
def test_the_week_and_the_board_count_every_run(new):
    now = new.clock[0]
    for n in range(520):
        old = n < 505
        new.s.put("runs", f"SC-101#{n + 1}", {"id": f"SC-101#{n + 1}", "issue": "SC-101", "n": n + 1, "ts": now - (30 * 86400 if old else 60), "day": "2026-11-07" if old else "2026-12-07", "cost": 0.1,
                                             "mode": "new", "outcome": "escalated", "reason": "", "files": []}, status="escalated")
        new.clock[0] += 0.001
    d = new.digest(new.clock[0] + 1)
    assert (d["runs"], d["spend"]) == (15, 1.5)
    assert next(b for b in new.board() if b["issue"] == "SC-101")["runs"] == 520


def test_the_five_hundred_and_first_issue_is_picked_up(new):
    for n in range(500):
        new.s.put("issues", f"SC-{1000 + n}", {"id": f"SC-{1000 + n}", "title": "t", "body": "", "labels": []}, status="open")
        new.clock[0] += 0.001
    assert label(new, 5000, "d-1")["status"] == "queued"


def test_the_page_shows_the_newest_records(new):
    from ticketpilot import state
    for n in range(30):
        new.s.put("rechecks", f"r{n:02d}", {"issue": f"r{n:02d}"}, status="ok")
        new.clock[0] += 1
    assert [r["issue"] for r in state.view(new, limit=10)["rechecks"]] == [f"r{n}" for n in range(20, 30)]


def test_a_long_job_list_does_not_hide_a_running_queue(svc):
    svc.queue_run("dana")
    for n in range(210):
        svc.jobs.enqueue("notify", {"text": "x"}, delay=9e6)
    assert svc.landing()
    assert svc.queue_run("dana") == {"duplicate": True}


# ------------------------------------------------------------------ the same thing twice
def test_labelling_a_ticket_again_does_not_pay_for_a_second_run(new):
    label(new, 101, "d-1")
    label(new, 101, "d-2")  # the label was taken off and put back
    assert len(jobs(new, "agent.run")) == 1


def test_labelling_a_ticket_with_an_open_pr_leaves_the_pr_alone(svc):
    before = svc.pr("SC-112")
    svc.issue_labelled("SC-112", "agent-ok", "again-1")
    go(svc)
    assert svc.pr("SC-112") == before


def test_a_second_click_on_run_again_is_the_same_run(new):
    a = new.requeue("dana", "SC-105")
    new.clock[0] += 2
    b = new.requeue("kofi", "SC-105")
    assert b["duplicate"] and b["id"] == a["id"]


@pytest.mark.parametrize("issue", ["SC-101", "SC-111", "SC-110"])  # merged, waiting for review, in the queue
def test_a_ticket_with_a_pr_under_way_is_not_run_again(svc, issue):
    with pytest.raises(Forbidden):
        svc.requeue("dana", issue)
    assert not jobs(svc, "agent.run", "queued")


def test_two_merges_in_a_row_redo_a_conflicting_pr_once(svc):
    pr = svc.pr("SC-112")
    good, pr["diff"] = pr["diff"], pr["diff"].replace(" def invoice_total(lines):", " def invoice_sum(lines):")
    assert pr["diff"] != good
    svc._save_pr(pr)
    for main in ("aaaaaaa", "bbbbbbb"):
        svc.jobs.enqueue("pr.recheck", {"issue": "SC-112", "main": main, "after": "SC-110"}, key=f"recheck:SC-112:{main}")
    svc.jobs.run_due(limit=2)
    assert len(jobs(svc, "agent.run", "queued")) == 1


# ------------------------------------------------------------------ a step that fails
def test_a_question_github_did_not_take_is_asked_later(new):
    new.adapters["GitHub"].fail_next(1)
    try:
        label(new, 208, "d-1", "Shipping is wrong sometimes", VAGUE)
    except ConnectionError:
        label(new, 208, "d-1", "Shipping is wrong sometimes", VAGUE)  # someone presses Redeliver
    new.until(new.clock[0] + 900)
    said = [c for c in new.adapters["GitHub"].calls if c["op"] == "comment"]
    assert new.s.get("issues", "SC-208")["_status"] == "needs_info" and len(said) == 2  # one failed, one went through


def test_a_ticket_for_a_person_reaches_the_person_when_github_is_down(new):
    new.adapters["GitHub"].fail_next(1)
    try:
        label(new, 209, "d-1", "Rewrite the rates module", "Every carrier should have its own table instead of one shared table.")
    except ConnectionError:
        pass
    assert new.s.get("handoffs", "SC-209")["_status"] == "open"


def broken_round(svc, monkeypatch):
    def no_session(*a):
        raise Permanent("no sample session")
    monkeypatch.setattr(svc, "_session", no_session)
    from test_review import comment
    c = comment(svc, "SC-111", "country.isupper()")
    svc.request_changes("noor", "SC-111", [c])
    go(svc)
    return c


def test_a_round_can_be_asked_for_again_after_it_failed(svc, monkeypatch):
    c = broken_round(svc, monkeypatch)
    monkeypatch.undo()
    svc.request_changes("noor", "SC-111", [dict(c, text="Try once more.")])
    go(svc)
    assert svc.pr("SC-111")["status"] == "ready"


def test_comments_of_a_failed_round_can_be_resolved(svc, monkeypatch):
    broken_round(svc, monkeypatch)
    pr = svc.pr("SC-111")
    assert pr["status"] == "needs_changes" and svc.missing(pr)
    svc.resolve_comment("noor", "SC-111", pr["comments"][-1]["id"])


def test_dropping_a_dead_round_gives_the_pr_back(svc):
    from test_review import comment
    svc.request_changes("noor", "SC-111", [comment(svc, "SC-111", "country.isupper()")])
    job = jobs(svc, "agent.run", "queued")[0]
    svc.s.x("UPDATE jobs SET status='dead' WHERE id=?", (job["id"],))
    svc.error_action("ari", job["id"], "drop")
    assert svc.pr("SC-111")["status"] == "needs_changes"


def test_a_pr_that_stops_applying_before_its_check_is_redone(svc):
    pr = svc.pr("SC-112")
    good, pr["status"] = pr["diff"], "checking"
    pr["diff"] = good.replace(" def invoice_total(lines):", " def invoice_sum(lines):")
    assert pr["diff"] != good
    svc._save_pr(pr)
    svc.jobs.enqueue("acceptance.run", {"issue": "SC-112", "base": pr["base"]}, key="acc:again")
    svc.jobs.run_due(limit=1)
    assert svc.pr("SC-112")["status"] == "needs_rebase" and len(jobs(svc, "agent.run", "queued")) == 1


# ------------------------------------------------------------------ approvals and merges
def merging(svc):
    svc.merge("dana", "SC-107")
    svc.adapters["GitHub"].fail_next(1)
    svc.jobs.run_due(limit=1)
    assert jobs(svc, "pr.merge")[0]["status"] == "retry"


def test_an_approval_can_not_be_withdrawn_under_a_merge_that_waits_to_retry(svc):
    merging(svc)
    with pytest.raises(Forbidden):
        svc.withdraw("noor", "SC-107")


def test_a_pr_sent_back_is_not_merged_by_an_old_job(svc):
    merging(svc)
    from test_review import comment
    with pytest.raises(Forbidden):
        svc.request_changes("kofi", "SC-107", [comment(svc, "SC-107", "country.strip()")])
    pr = svc.pr("SC-107")  # and if it lost its approval some other way, the merge stops too
    pr["status"], pr["approvals"] = "ready", []
    svc._save_pr(pr)
    go(svc, 60)
    assert svc.pr("SC-107")["status"] == "ready"


def test_a_merge_that_gave_up_can_be_started_again(svc):
    svc.adapters["GitHub"].fail_next(4)
    svc.merge("dana", "SC-107")
    go(svc, 60)
    assert jobs(svc, "pr.merge")[0]["status"] == "dead"
    svc.merge("dana", "SC-107")
    go(svc)
    assert svc.pr("SC-107")["status"] == "merged"


def test_an_approved_pr_can_be_merged_after_an_unrelated_merge(svc):
    svc.approve("dana", "SC-112")
    svc.merge("dana", "SC-107")  # touches other files, so SC-112 was never checked again
    go(svc)
    with pytest.raises(Forbidden):
        svc.merge("dana", "SC-112")
    go(svc)
    svc.merge("dana", "SC-112")
    go(svc)
    assert svc.pr("SC-112")["status"] == "merged"


def test_a_new_base_repo_asks_for_a_check_before_the_first_merge(svc):
    svc.s.x("DELETE FROM records WHERE collection='merges'")  # nothing merged yet, but main is not the one that was checked
    svc._rebuild_main()
    pr = svc.pr("SC-107")
    svc._save_pr(dict(pr, acceptance=dict(pr["acceptance"], base="0ldma1n")))
    with pytest.raises(Forbidden):
        svc.merge("dana", "SC-107")
    assert jobs(svc, "pr.recheck")[0]["payload"]["issue"] == "SC-107"


def test_a_check_counts_for_the_main_it_ran_on(svc):
    svc.jobs.enqueue("pr.recheck", {"issue": "SC-111", "main": "0ldma1n", "after": "SC-103"}, key="recheck:late")
    svc.jobs.run_due(limit=1)
    assert svc.pr("SC-111")["acceptance"]["base"] == svc.main_sha()


def test_a_pr_that_passes_again_on_the_new_main_can_be_reviewed(svc):
    pr = svc.pr("SC-111")
    pr["status"], pr["acceptance"] = "needs_changes", dict(pr["acceptance"], passed=False)
    svc._save_pr(pr)
    svc._handoff("SC-111", "acceptance", "breaks on the new main", "recheck:x")
    svc.jobs.enqueue("pr.recheck", {"issue": "SC-111", "main": svc.main_sha(), "after": "SC-103"}, key="recheck:now")
    go(svc)
    assert svc.pr("SC-111")["status"] == "ready"
    assert svc.s.get("handoffs", "SC-111")["_status"] == "closed"  # and nobody is asked to take it over


# ------------------------------------------------------------------ the weekly report
def test_the_report_goes_out_when_the_worker_was_down_on_monday(new):
    new.clock[0] += 8 * 86400  # Tuesday of the next week, 08:00
    out = new.tick()
    assert out and not out["duplicate"]
    p = new.jobs.get(out["id"])["payload"]
    assert (p["week"], p["until"]) == ("2026-W50", new.clock[0] - 86400)  # up to Monday 08:00, as always
    assert new.tick()["duplicate"]


def test_a_new_service_sends_no_report_about_the_time_before_it(new):
    new.clock[0] += 86400
    assert new.tick() is None


# ------------------------------------------------------------------ input
@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan"), 1e999])
@pytest.mark.parametrize("key", ["run_hour", "daily_budget"])
def test_a_setting_is_a_real_number(key, value):
    with pytest.raises(ValueError):
        check_setting(key, value)


@pytest.mark.parametrize("prefix", ["<img src=x>", "../SC", "S C", "SC/1", "-", "x" * 40])
def test_a_ticket_prefix_is_a_plain_word(prefix):
    with pytest.raises(ValueError):
        check_setting("issue_prefix", prefix)


@pytest.mark.parametrize("changes", [{"allowed_commands": ["(pytest"]}, {"allowed_write_paths": ["?*"]}, {"allowed_write_paths": ["[!.]*"]},
                                     {"allowed_write_paths": ["*/*", "*.*", "M*"]}, {"secret_patterns": ["zzz"]}, [1], "x"])
def test_the_floor_holds_for_odd_changes(changes):
    import json
    from ticketpilot.scorecard import ROOT
    with pytest.raises(lab.Refused):
        lab.apply_changes(json.loads((ROOT / "policy.json").read_text()), changes)


@pytest.mark.parametrize("odd", [{"sender": "mira"}, {"label": "agent-ok"}, {"sender": [1], "label": 5}])
def test_a_webhook_with_odd_parts_is_no_crash(new, odd):
    out = new.github_event("issues", dict(gh_payload(301, "t", "b", []), **odd), "d-odd")
    assert isinstance(out, dict)


# ------------------------------------------------------------------ GitHub is down
def test_an_approval_is_on_record_even_when_github_is_down(svc):
    svc.adapters["GitHub"].fail_next(1)
    try:
        svc.approve("dana", "SC-112")
    except ConnectionError:
        pass
    assert svc.audit.entries("SC-112", limit=1)[0]["action"] == "pr.approved"
    go(svc)
    assert svc.adapters["GitHub"].calls[-1]["state"] == "APPROVE"


def test_a_redo_that_cannot_run_gives_the_pr_back(svc, monkeypatch):
    def no_session(*a):
        raise Permanent("no sample session")
    monkeypatch.setattr(svc, "_session", no_session)
    pr = svc.pr("SC-112")
    svc._redo(pr, "", svc.main_sha())
    go(svc)
    assert svc.pr("SC-112")["status"] == "needs_changes"


def test_nested_env_files_stay_closed():
    from ticketpilot.policy import Policy
    from ticketpilot.scorecard import ROOT
    p = Policy.load(ROOT / "policy.json")
    assert not any(p.check_read(x).allowed for x in ("config/.env", "a/b/.env.local", ".env"))
    assert p.check_read("src/environment.py").allowed
