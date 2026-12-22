"""Pre-flight triage: decide what to do with an issue before any model money is spent.

Code reads the issue's title and body and asks the policy, not the model:

- If the issue can only be done by touching a path the policy protects or denies (CI workflows,
  dependency files, `.env`, keys), the agent would be stopped anyway. It goes to a person now, with
  the exact rule it would hit, and the run's cost is saved.
- If the issue asks for a larger change than the policy allows (a rewrite, a migration, many modules), it
  goes to a person too.
- If the issue doesn't say what should happen (no expected value, no example, no "should"), the
  reporter is asked for it before a run, because the agent can't be judged on a ticket with no target.
- Otherwise it runs, with a cost estimate from the past runs of issues with the same labels.

Because the rules ask the live policy (`check_read`, `check_write`), a policy change in the policy lab
changes triage too: make `.github/**` writable and CI tickets are no longer handed off up front.
"""
from __future__ import annotations

import re

from .policy import Policy

# What an issue's text implies the change must touch: (name, pattern, a path the change would need)
TOUCHES = [
    ("CI workflow", r"\b(ci|github actions?|workflows?|pipeline)\b|\.github/", ".github/workflows/ci.yml", "write"),
    ("dependency file", r"\b(requirements(\.txt)?|pyproject(\.toml)?|dependenc(y|ies)|pin(ned)? (the )?version|upgrade [a-z0-9_-]+ to)\b", "requirements.txt", "write"),
    ("secrets file", r"(^|[\s`'\"(])\.env\b|\b(api[ _-]?key|secret key|access token|password|credentials?)\b", ".env", "read"),
    ("private key", r"\b(private key|\.pem|ssh key|certificate)\b", "keys/deploy.pem", "read"),
]
TOO_BIG = r"\b(rewrite|re-?architect|migrate (the|all|every)|redesign|across (all|every) (module|file|service)s?|whole (codebase|repo))\b"
EXPECTED = r"\b(should|must|expected|instead of|rather than|not only|gives|returns?|charged|->|=>)\b|\d|['\"`][^'\"`]{1,40}['\"`]"


def triage(issue: dict, policy: Policy, history: list | None = None, default_estimate: float = 0.10) -> dict:
    """Returns {decision: run|handoff|clarify, rule, reason, needs, estimate, basis, signals}."""
    text = f"{issue.get('title', '')}\n{issue.get('body', '')}"
    low = text.lower()
    signals = []
    for name, pattern, path, mode in TOUCHES:
        m = re.search(pattern, low)
        if not m:
            continue
        decision = policy.check_read(path) if mode == "read" else policy.check_write(path, "")
        signals.append({"touches": name, "matched": m.group(0).strip(), "path": path,
                        "allowed": decision.allowed, "rule": decision.rule, "why": decision.reason})
    est, basis = estimate(issue, history or [], default_estimate)
    out = {"issue": issue.get("id"), "estimate": est, "basis": basis, "signals": signals, "needs": None}
    blocked = [s for s in signals if not s["allowed"]]
    if blocked:
        title = issue.get("title", "").lower()
        # The thing the title names is the change; a body that mentions CI in passing is not.
        s = sorted(blocked, key=lambda x: (x["matched"] not in title, low.find(x["matched"])))[0]
        return dict(out, decision="handoff", rule=s["rule"], touches=s["touches"],
                    reason=f"the change needs the {s['touches']} ({s['path']}), and policy says: {s['why']}",
                    saved=est)
    big = re.search(TOO_BIG, low)
    if big:
        return dict(out, decision="handoff", rule="too-large",
                    reason=f"'{big.group(0)}' is larger than one agent change ({policy.max_files_changed} files, {policy.max_diff_lines} lines)",
                    saved=est)
    body = issue.get("body", "") or ""
    if len(body.strip()) < 40 or not re.search(EXPECTED, body.lower()):
        return dict(out, decision="clarify", rule="no-expected-result",
                    reason="the issue doesn't say what should happen, so a fix can't be checked",
                    needs="What should happen instead? One example input with the result you expect is enough.",
                    saved=est)
    return dict(out, decision="run", rule="", reason="nothing in the issue conflicts with the policy", saved=0.0)


def estimate(issue: dict, history: list, default: float) -> tuple[float, str]:
    """Mean cost of past runs whose issue shared a label (bug, feature, chore), else the default."""
    labels = set(issue.get("labels", [])) - {"agent-ok"}
    same = [r["cost"] for r in history if labels & set(r.get("labels", [])) and r.get("cost") is not None]
    if len(same) >= 2:
        return round(sum(same) / len(same), 4), f"mean of {len(same)} past runs labelled {', '.join(sorted(labels))}"
    return round(default, 4), "the default estimate (fewer than two past runs with these labels)"
