"""The merge queue: the pass itself on made-up outcomes, then the service on real test runs."""
import itertools
import random

import pytest

from ticketpilot import mergequeue
from ticketpilot.platform.auth import Forbidden

from conftest import fork_demo


def world(alone=(), clashes=(), conflicts=(), flaky=0):
    """A test function: red when a PR in alone, or both PRs of a clash, are in the set."""
    state = {"flaky": flaky}

    def test(ids):
        for a, b in conflicts:
            if a in ids and b in ids:
                return {"ok": False, "conflict": max(a, b, key=ids.index)}
        bad = [x for x in ids if x in alone] + [c for c in clashes if set(c) <= set(ids)]
        if not bad and state["flaky"]:
            state["flaky"] -= 1
            return {"ok": False, "failed": [{"test": "t::flaky", "why": ""}]}
        return {"ok": not bad, "failed": [{"test": str(b), "why": ""} for b in bad]}
    return test


on_main: list = []


def drain(order, test):
    """Passes until the queue is empty, checking the invariant after each one: what landed is green together.
    An ejected PR is recorded with what was on main when it went."""
    main, gone = [], []
    on_main.clear()
    while order:
        r = mergequeue.run_pass(order, lambda ids: test(main + ids))
        main += r["landed"]
        assert test(main)["ok"]
        if r["ejected"]:
            gone.append((r["ejected"]["issue"], r["ejected"]["kind"], r["ejected"]["with"]))
            on_main.append(list(main))
        rest = [x for x in order if x not in r["landed"] and x != (r["ejected"] or {}).get("issue")]
        assert len(rest) < len(order)
        order = rest
    return main, gone


def test_a_green_batch_lands_with_one_test():
    r = mergequeue.run_pass(["a", "b", "c"], world())
    assert r["landed"] == ["a", "b", "c"] and len(r["steps"]) == 1 and r["ejected"] is None


def test_one_bad_pr_does_not_hold_up_the_rest():
    assert drain(["a", "b", "c", "d"], world(alone=["b"])) == (["a", "c", "d"], [("b", "alone", None)])


def test_a_clash_names_both_sides():
    assert drain(["a", "b", "c", "d"], world(clashes=[("b", "d")])) == (["a", "b", "c"], [("d", "clash", "b")])


def test_a_conflict_needs_no_search():
    r = mergequeue.run_pass(["a", "b"], world(conflicts=[("a", "b")]))
    assert r["ejected"]["kind"] == "conflict" and r["ejected"]["issue"] == "b" and len(r["steps"]) == 1


def test_red_once_is_flaky_not_guilty():
    r = mergequeue.run_pass(["a", "b"], world(flaky=1))
    assert r["landed"] == ["a", "b"] and r["flaky"] == ["t::flaky"] and r["ejected"] is None


def test_random_worlds_always_end_green_and_eject_only_the_guilty():
    rng = random.Random(7)
    names = list("abcdefgh")
    for _ in range(400):
        order = rng.sample(names, rng.randint(1, 8))
        alone = [x for x in order if rng.random() < 0.15]
        clashes = [c for c in itertools.combinations(order, 2) if rng.random() < 0.08]
        main, gone = drain(list(order), world(alone, clashes))
        assert sorted(main + [g[0] for g in gone]) == sorted(order)
        for (issue, kind, other), then in zip(gone, on_main):
            if kind == "alone":  # on its own, or because its partner is on main already
                assert issue in alone or any(issue in c and set(c) - {issue} <= set(then) for c in clashes)
            else:
                assert any({issue, other} == set(c) for c in clashes) and other in main


# ------------------------------------------------------------------ in the service
@pytest.fixture(scope="module")
def played():
    """SC-111 joins the queue and clashes with SC-107; a round fixes it and it lands."""
    svc = fork_demo()
    svc.approve("dana", "SC-111")
    svc.queue_add("dana", "SC-111")
    svc.queue_run("dana")
    svc.demo_until(svc.s.clock() + 300)
    yield svc
    svc.close()


def test_two_green_prs_that_break_each_other(played):
    b = played.s.list("batches")[0]
    assert b["landed"] == ["SC-110", "SC-107"] and (b["ejected"]["issue"], b["ejected"]["kind"], b["ejected"]["with"]) == ("SC-111", "clash", "SC-107")
    assert b["ejected"]["failed"][0]["test"] == "tests/test_zones.py::test_checkout_price_for_a_typed_code"
    pr = played.pr("SC-111")
    assert pr["status"] == "needs_changes" and pr["approvals"] == [] and pr["ejected"]["with"] == "SC-107"
    assert not played.queue() and played.merges[-1]["issue"] == "SC-107" and played.merges[-1]["to"] == played.main_sha()
    assert played.audit.verify()["ok"]


def test_the_round_after_the_clash_lands(played):
    played.request_changes("dana", "SC-111", [{"file": "src/shipcalc/rates.py", "line": 13, "text": "SC-107 accepts ' de '. This refuses it."}])
    played.demo_until(played.s.clock() + 300)
    pr = played.pr("SC-111")
    assert pr["status"] == "ready" and pr["comments"][0]["status"] == "addressed" and pr["ejected"] is None
    played.approve("dana", "SC-111")
    played.queue_add("dana", "SC-111")
    played.queue_run("dana")
    played.demo_until(played.s.clock() + 300)
    assert played.pr("SC-111")["status"] == "merged" and played.jobs.counts().get("dead", 0) == 0


def test_the_queue_rules():
    svc = fork_demo()
    try:
        with pytest.raises(Forbidden):
            svc.queue_add("noor", "SC-110")
        with pytest.raises(Forbidden, match="it needs an owner"):
            svc.queue_add("dana", "SC-111")
        assert [q["issue"] for q in svc.queue_add("dana", "SC-110")] == ["SC-110", "SC-107"]  # twice is once
        for bad in (["SC-110", "SC-110"], ["SC-999"], None, [1]):
            with pytest.raises(ValueError):
                svc.queue_order("dana", bad)
        assert [q["issue"] for q in svc.queue_order("dana", ["SC-107", "SC-110"])] == ["SC-107", "SC-110"]
        svc.queue_run("dana")
        assert svc.queue_run("dana") == {"duplicate": True}
        for blocked in (lambda: svc.queue_order("dana", []), lambda: svc.merge("dana", "SC-107"), lambda: svc.withdraw("noor", "SC-107")):
            with pytest.raises(Forbidden):
                blocked()
        svc.demo_until(svc.s.clock() + 300)
        assert [m["issue"] for m in svc.merges[-2:]] == ["SC-107", "SC-110"]
        with pytest.raises(ValueError, match="empty"):
            svc.queue_run("dana")
    finally:
        svc.close()


def test_a_crash_after_one_landing_does_not_merge_it_twice(monkeypatch):
    svc = fork_demo()
    try:
        land, calls = svc._land, []

        def crash_once(issue, by):
            out = land(issue, by)
            calls.append(issue)
            if len(calls) == 1:
                raise RuntimeError("worker died")
            return out
        monkeypatch.setattr(svc, "_land", crash_once)
        svc.queue_run("dana")
        svc.demo_until(svc.s.clock() + 1800)
        assert calls == ["SC-110", "SC-107"] and [m["issue"] for m in svc.merges].count("SC-110") == 1 and not svc.queue()
    finally:
        svc.close()
