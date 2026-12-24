"""One pass of the merge queue: test a batch as if it were merged; if it is red, find out which PR did it.

`test(ids)` answers for main plus those PRs in that order: {ok, summary, failed, conflict}. PRs that are
green on their own can still break together, so the pass says which two PRs clash, not only which one goes.

- Green: the whole batch lands.
- Red once, green on a second try: it lands, and the tests that changed their mind are reported as flaky.
- Red twice: binary search over the prefixes of the batch. The first PR that turns a green prefix red is
  ejected, the green prefix before it lands (it was tested exactly as it lands), the rest waits for the next pass.
- The ejected PR is then tested alone on main. Green alone means a clash, and a second search finds with whom.

`web/review.js` has the browser port, checked against this one by tests/test_parity.py.
"""
from __future__ import annotations


def run_pass(order: list, test) -> dict:
    """{steps, landed, ejected: {issue, kind, with, summary, failed} or None, flaky}"""
    order, steps, memo = list(order), [], {}

    def go(ids, why, again=False):
        key = tuple(ids)
        if again or key not in memo:
            r = test(list(ids))
            steps.append({"why": why, "set": list(ids), "ok": r["ok"], "summary": r.get("summary", ""), "failed": r.get("failed", []), "conflict": r.get("conflict")})
            memo[key] = r
        return memo[key]

    def done(landed, ejected=None, flaky=()):
        return {"steps": steps, "landed": list(landed), "ejected": ejected, "flaky": list(flaky)}

    def out(issue, kind, other, r):
        return {"issue": issue, "kind": kind, "with": other, "summary": r.get("summary", ""), "failed": r.get("failed", [])}

    if not order:
        return done([])
    whole = go(order, "batch")
    if whole["ok"]:
        return done(order)
    if whole.get("conflict"):  # two changes to the same lines: no test needed to know which one waits
        return done([], out(whole["conflict"], "conflict", None, whole))
    names = [f["test"] for f in whole.get("failed", [])]
    if go(order, "again", again=True)["ok"]:
        return done(order, flaky=names)
    lo, hi = 0, len(order)  # order[:lo] is green, order[:hi] is red
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if go(order[:mid], "search")["ok"]:
            lo = mid
        else:
            hi = mid
    red = memo[tuple(order[:hi])]
    if hi < len(order) and go(order[:hi], "again", again=True)["ok"]:
        return done(order[:hi], flaky=[f["test"] for f in red.get("failed", [])])
    bad = order[hi - 1]
    alone = red if hi == 1 else go([bad], "alone")
    if not alone["ok"]:
        return done(order[:lo], out(bad, "alone", None, alone))
    a, b = 0, lo  # order[:a] + bad is green, order[:b] + bad is red
    while b - a > 1:
        mid = (a + b) // 2
        if go([*order[:mid], bad], "partner")["ok"]:
            a = mid
        else:
            b = mid
    return done(order[:lo], out(bad, "clash", order[b - 1], red))
