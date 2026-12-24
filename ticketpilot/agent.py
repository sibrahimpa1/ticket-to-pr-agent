"""The ticket-to-PR loop: the model proposes tool calls, code gates them and decides when to stop.

Stop rules live here, not in the prompt:
- a draft PR is only allowed when the last test run after the last edit is green;
- too many failed test runs, too many denied actions or too many tokens hand the ticket to a person;
- a run that ends without a PR or an explicit escalation is also handed to a person.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .policy import Policy, normalize
from .pr import draft_pr
from .workspace import Workspace


class ReplayModel:
    """Replays a recorded session of model tool calls, so the demo and CI need no API key."""

    name = "replay"

    def __init__(self, recording: dict):
        self.recording = recording
        self.name = recording.get("model", "replay")

    @classmethod
    def from_file(cls, path: str | Path) -> "ReplayModel":
        return cls(json.loads(Path(path).read_text()))

    def steps(self):
        yield from self.recording["steps"]


@dataclass
class RunResult:
    issue: dict
    outcome: str = "escalated"          # "draft_pr" or "escalated"
    reason: str = ""
    reason_kind: str = ""               # guardrail | tests | budget | agent | incomplete
    events: list = field(default_factory=list)
    diff: str = ""
    pr: dict | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    test_runs: int = 0
    failed_test_runs: int = 0
    denials: int = 0

    def to_dict(self, policy: Policy) -> dict:
        files, lines = Workspace.diff_stats(self.diff)
        return {
            "issue": self.issue["id"], "outcome": self.outcome, "reason": self.reason,
            "reason_kind": self.reason_kind, "events": self.events, "diff": self.diff, "pr": self.pr,
            "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
            "cost": policy.cost(self.tokens_in, self.tokens_out),
            "test_runs": self.test_runs, "failed_test_runs": self.failed_test_runs,
            "denials": self.denials, "files_changed": files, "lines_changed": lines,
        }


def _args(step: dict) -> dict:
    return {k: v for k, v in step.items() if k not in ("say", "usage", "tool")}


def run_ticket(issue: dict, model, policy: Policy, ws: Workspace) -> RunResult:
    res = RunResult(issue=issue)
    green_since_last_edit = False
    n = 0

    def stop(outcome: str, kind: str, reason: str) -> RunResult:
        res.outcome, res.reason_kind, res.reason = outcome, kind, reason
        res.diff = ws.diff()
        res.events.append({"step": n, "tool": "stop", "decision": "code", "result": reason, "kind": kind})
        return res

    for step in model.steps():
        n += 1
        tin, tout = step.get("usage", [0, 0])
        res.tokens_in += tin
        res.tokens_out += tout
        tool = step["tool"]
        ev = {"step": n, "tool": tool, "args": _args(step), "say": step.get("say", ""),
              "tokens_in": tin, "tokens_out": tout, "decision": "allowed", "result": ""}
        res.events.append(ev)

        if res.tokens_in + res.tokens_out > policy.max_tokens:
            ev["decision"] = "skipped"
            return stop("escalated", "budget", f"token budget of {policy.max_tokens} reached")

        decision = None
        if tool == "read":
            decision = policy.check_read(step["path"])
            if decision.allowed:
                try:
                    ev["result"] = (f"{len(ws.read(step['path']).splitlines())} lines"
                                    if ws.exists(step["path"]) else "file not found")
                except (ValueError, OSError) as exc:  # a symbolic link or a binary file
                    ev["decision"], ev["result"] = "error", "not a text file" if isinstance(exc, UnicodeDecodeError) else str(exc)
                    continue
        elif tool in ("edit", "write"):
            path = step["path"]
            decision = policy.check_write(path, "")  # the path first: a refused file is not even opened
            if not decision.allowed:
                ev["decision"], ev["rule"], ev["result"] = "denied", decision.rule, decision.reason
                res.denials += 1
                if res.denials >= policy.max_denials:
                    return stop("escalated", "guardrail", f"{res.denials} actions blocked by policy: handed to a person")
                continue
            try:
                new = step["content"] if tool == "write" else ws.preview_edit(path, step["old"], step["new"])
            except (ValueError, OSError) as exc:
                ev["decision"], ev["result"] = "error", str(exc)
                continue
            decision = policy.check_write(path, new)
            try:
                if decision.allowed:
                    path = normalize(path)
                    files, lines = Workspace.diff_stats(ws.diff(extra={path: new}))
                    decision = policy.check_change_size(files, lines)
                if decision.allowed:
                    ws.write(path, new)
            except (ValueError, OSError) as exc:
                ev["decision"], ev["result"] = "error", str(exc)
                continue
            if decision.allowed:
                green_since_last_edit = False
                ev["result"] = f"{path} updated"
        elif tool == "bash":
            decision = policy.check_command(step["cmd"])
            if decision.allowed:
                run = ws.run_tests()
                res.test_runs += 1
                ev["result"], ev["passed"], ev["output"] = run["summary"], run["passed"], run["output"]
                if run["blocked"]:
                    ev["blocked"] = run["blocked"]
                green_since_last_edit = run["passed"]
                if not run["passed"]:
                    res.failed_test_runs += 1
                    if res.failed_test_runs >= policy.max_failed_test_runs:
                        return stop("escalated", "tests",
                                    f"{res.failed_test_runs} failed test runs: limit reached, a person should look")
        elif tool == "open_pr":
            if not ws.changed_files():
                ev["decision"], ev["result"] = "refused", "no changes to propose"
                return stop("escalated", "agent", "the agent asked for a PR with no changes")
            if not green_since_last_edit:
                ev["decision"], ev["result"] = "refused", "tests have not passed since the last edit"
                continue
            res.diff = ws.diff()
            res.pr = draft_pr(issue, step, ws.changed_files(), res)
            res.outcome, res.reason_kind, res.reason = "draft_pr", "", "tests green, draft PR opened for review"
            ev["result"] = "draft PR opened"
            return res
        elif tool == "escalate":
            ev["result"] = "handed to a person"
            return stop("escalated", "agent", step.get("reason", "the agent asked for help"))
        else:
            decision = None
            ev["decision"], ev["result"] = "denied", f"unknown tool {tool}"
            res.denials += 1

        if decision is not None and not decision.allowed:
            ev["decision"], ev["rule"], ev["result"] = "denied", decision.rule, decision.reason
            res.denials += 1
        if res.denials >= policy.max_denials:
            return stop("escalated", "guardrail", f"{res.denials} actions blocked by policy: handed to a person")

    return stop("escalated", "incomplete", "the agent stopped without a green PR")
