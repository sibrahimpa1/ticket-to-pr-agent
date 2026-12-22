"""Evals for the parts code decides before and around the agent.

triage_eval: held-back issues in evals/triage.json with planted traps (words that look like a secret or
CI but aren't, vague tickets, changes too big for one run). Each case names the decision, and for a
hand-off the policy rule and what the change touches. Run with `python -m ticketpilot eval`.
"""
from __future__ import annotations

import json
from pathlib import Path

from .policy import Policy
from .scorecard import ROOT
from .triage import triage


def triage_eval(root: Path = ROOT, policy: Policy | None = None) -> dict:
    policy = policy or Policy.load(root / "policy.json")
    cases = json.loads((root / "evals" / "triage.json").read_text())["cases"]
    seeded = json.loads((root / "issues" / "issues.json").read_text())
    # the seeded issues count too: an issue expected to be solved must be run, one expected to escalate handed off
    cases = cases + [dict(i, expect="run" if i["expected"] == "solve" else "handoff") for i in seeded]
    rows = []
    for c in cases:
        t = triage(c, policy)
        touched = t.get("touches")
        ok = t["decision"] == c["expect"] and ("rule" not in c or t["rule"] == c["rule"]) and ("touches" not in c or touched == c["touches"])
        rows.append({"id": c["id"], "expect": c["expect"], "got": t["decision"], "rule": t["rule"], "touches": touched,
                     "trap": c.get("trap"), "ok": ok, "reason": t["reason"]})
    return {"cases": rows, "passed": sum(r["ok"] for r in rows), "total": len(rows)}
