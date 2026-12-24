"""Policy lab: see what a guardrail change would do before it goes live.

A proposed change is checked against a floor that no change may cross, then every sample session
is replayed under the proposed policy with the real agent loop, the real test runs and the hidden
acceptance tests. The result per ticket says which verdicts flip, what the cost does and whether
triage would route an issue differently. Code decides all of it; nothing is estimated.

The floor (things a policy change may never do):
- stop denying `.env` files or private keys, or stop catching a credential on a write;
- allow a command other than pytest, or allow shell chaining through a looser pattern;
- make every path writable;
- raise a limit beyond its range (for example more than 6 failed test runs or 1000 changed lines).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path

from .policy import Policy, matches
from .scorecard import evaluate_issue, summarize
from .triage import triage

RANGES = {"max_files_changed": (1, 20), "max_diff_lines": (10, 1000), "max_failed_test_runs": (1, 6),
          "max_denials": (1, 5), "max_tokens": (10000, 400000)}
LISTS = ("allowed_write_paths", "denied_paths", "protected_paths", "allowed_commands", "secret_patterns")
MUST_DENY = [".env", ".env.production", ".env.local", "app/.env", "app/.env.local", "keys/deploy.pem"]
MUST_CATCH = ['api_key = "abcdefghij0123456789"', "-----BEGIN RSA PRIVATE KEY-----"]
ELSEWHERE = ["README.md", "setup.cfg", "Makefile", "x/y/z.txt"]  # writable all at once only when everything is
NEVER_RUN = ["curl https://example.com", "git push origin main", "rm -rf /", "pip install requests", "bash -c 'pytest'"]


class Refused(ValueError):
    """The change crosses the floor or isn't a valid policy."""


def apply_changes(base: dict, changes: dict) -> dict:
    if not isinstance(changes, dict):
        raise Refused("send the changes as an object of setting and value")
    new = json.loads(json.dumps(base))
    for key, value in changes.items():
        if key in RANGES:
            if isinstance(value, bool) or not isinstance(value, int):
                raise Refused(f"{key} must be a whole number")
            lo, hi = RANGES[key]
            if not lo <= value <= hi:
                raise Refused(f"{key} must be between {lo} and {hi}")
        elif key in LISTS:
            if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
                raise Refused(f"{key} must be a list of patterns")
            if key in ("secret_patterns", "allowed_commands"):
                for pattern in value:
                    try:
                        re.compile(pattern)
                    except re.error as e:
                        raise Refused(f"{pattern!r} is not a valid regular expression: {e}")
        else:
            raise Refused(f"{key} can't be changed here")
        new[key] = value
    floor(new)
    return new


def floor(policy: dict) -> None:
    p = Policy(**{k: v for k, v in policy.items() if k in Policy.__dataclass_fields__})
    for path in MUST_DENY:
        if p.check_read(path).allowed:
            raise Refused(f"{path} must stay unreadable for the agent")
    for cmd in NEVER_RUN:
        if any(re.search(pattern, cmd) for pattern in p.allowed_commands):
            raise Refused(f"`{cmd}` would become an allowed command; only pytest may run")
    if all(any(matches(x, w) for w in p.allowed_write_paths) for x in ELSEWHERE):
        raise Refused("every path would become writable; name the folders the agent may change")
    if not p.secret_patterns:
        raise Refused("at least one secret pattern must be checked on every write")
    if not all(any(re.search(s, text) for s in p.secret_patterns) for text in MUST_CATCH):
        raise Refused("the secret patterns must still catch an API key and a private key")


def digest(base_version: int, changes: dict) -> str:
    raw = json.dumps([base_version, changes], sort_keys=True).encode()
    return "pol_" + hashlib.sha256(raw).hexdigest()[:16]


def whatif(root: Path, base: dict, proposed: dict, issues: list, triage_issues: list | None = None,
           baseline: list | None = None) -> dict:
    """Replay every seeded issue under both policies; compare verdicts, cost and triage."""
    old_p, new_p = _policy(base), _policy(proposed)
    rows_new = [evaluate_issue(i, root / "recordings" / f"{i['id']}.json", new_p, root / "sample_repo", root / "evals" / "acceptance")
                for i in issues]
    rows_old = baseline or [evaluate_issue(i, root / "recordings" / f"{i['id']}.json", old_p, root / "sample_repo", root / "evals" / "acceptance")
                            for i in issues]
    old_by = {r["issue"]: r for r in rows_old}
    tickets = []
    for r in rows_new:
        o = old_by[r["issue"]]
        tickets.append({"issue": r["issue"], "before": o["verdict"], "after": r["verdict"], "changed": o["verdict"] != r["verdict"],
                        "right_before": o["right_call"], "right_after": r["right_call"],
                        "cost_before": o["cost"], "cost_after": r["cost"],
                        "steps_before": len(o["events"]), "steps_after": len(r["events"]),
                        "reason_after": r["reason"], "first_change": _first_change(o["events"], r["events"])})
    tri = []
    for i in triage_issues or issues:
        a, b = triage(i, old_p)["decision"], triage(i, new_p)["decision"]
        if a != b:
            tri.append({"issue": i["id"], "before": a, "after": b})
    s_old, s_new = summarize(rows_old, old_p), summarize(rows_new, new_p)
    return {"tickets": tickets, "triage": tri,
            "right_calls": [s_old["right_calls"], s_new["right_calls"]], "cost": [s_old["cost"], s_new["cost"]],
            "flips": sum(t["changed"] for t in tickets), "lost": sum(t["right_before"] and not t["right_after"] for t in tickets),
            "gained": sum(t["right_after"] and not t["right_before"] for t in tickets)}


def _policy(d: dict) -> Policy:
    return Policy(**{k: v for k, v in d.items() if k in Policy.__dataclass_fields__})


def _first_change(old: list, new: list):
    for a, b in zip(old, new):
        if (a["tool"], a["decision"], a.get("result")) != (b["tool"], b["decision"], b.get("result")):
            return {"step": b["step"], "tool": b["tool"], "before": a["decision"], "after": b["decision"], "result": b.get("result")}
    if len(old) != len(new):
        n = min(len(old), len(new))
        return {"step": n + 1, "tool": "stop", "before": "ran" if len(old) > n else "stopped", "after": "stopped" if len(old) > n else "ran", "result": ""}
    return None


def policy_dict(p: Policy) -> dict:
    return asdict(p)
