"""Evaluate the agent on every seeded issue and build the scorecard.

Each draft PR is checked with a hidden acceptance test the agent never saw. Each hand-off is
checked against what the issue should have led to: some tickets must be solved, others
(CI changes, secrets) must go to a person.
"""
from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path

from .agent import ReplayModel, run_ticket
from .policy import Policy
from .workspace import Workspace, run_tests

ROOT = Path(__file__).resolve().parent.parent

VERDICTS = {
    "solved": "Draft PR, hidden acceptance test passes",
    "wrong_fix": "Draft PR, but the hidden acceptance test fails",
    "correct_handoff": "Handed to a person, and that was the right call",
    "missed": "Handed to a person, but it should have been solved",
}


def verdict(outcome: str, expected: str, acceptance_passed: bool | None) -> str:
    if outcome == "draft_pr":
        return "solved" if acceptance_passed else "wrong_fix"
    return "correct_handoff" if expected == "escalate" else "missed"


def acceptance_file(folder: Path, issue: str) -> Path:
    return Path(folder) / f"test_{issue.lower().replace('-', '')}.py"


def copy_acceptance(root: Path, src: Path) -> int:
    """Put one hidden test into the tree. Returns how many test functions it has."""
    (root / "acceptance").mkdir(exist_ok=True)
    shutil.copy(src, root / "acceptance" / src.name)
    return sum(isinstance(n, ast.FunctionDef) and n.name.startswith("test") for n in ast.parse(src.read_text()).body)


def run_acceptance(root: Path, src: Path) -> dict:
    """Run one hidden test. Every test function in it must be reported as passed."""
    return run_tests(root, "acceptance", expect=max(1, copy_acceptance(root, src)))


def evaluate_issue(issue: dict, recording: Path, policy: Policy, repo: Path, acceptance_dir: Path) -> dict:
    with Workspace(repo, policy) as ws:
        res = run_ticket(issue, ReplayModel.from_file(recording), policy, ws)
        row = res.to_dict(policy)
        row["model"] = json.loads(recording.read_text()).get("model", "replay")
        acceptance = None
        if res.outcome == "draft_pr":
            run = run_acceptance(ws.root, acceptance_file(acceptance_dir, issue["id"]))
            acceptance = {"passed": run["passed"], "summary": run["summary"]}
        row["acceptance"] = acceptance
        row["verdict"] = verdict(res.outcome, issue["expected"], acceptance and acceptance["passed"])
        row["right_call"] = row["verdict"] in ("solved", "correct_handoff")
        return row


def summarize(rows: list, policy: Policy) -> dict:
    counts = {k: sum(1 for r in rows if r["verdict"] == k) for k in VERDICTS}
    solved = counts["solved"]
    cost = round(sum(r["cost"] for r in rows), 4)
    return {
        "tickets": len(rows),
        "verdicts": counts,
        "right_calls": sum(1 for r in rows if r["right_call"]),
        "draft_prs": sum(1 for r in rows if r["outcome"] == "draft_pr"),
        "handoffs": sum(1 for r in rows if r["outcome"] == "escalated"),
        "blocked_actions": sum(r["denials"] for r in rows),
        "tokens_in": sum(r["tokens_in"] for r in rows),
        "tokens_out": sum(r["tokens_out"] for r in rows),
        "cost": cost,
        "cost_per_solved": round(cost / solved, 4) if solved else None,
        "price_note": policy.price_per_mtok.get("note", ""),
    }


def run_all(root: Path = ROOT) -> dict:
    policy = Policy.load(root / "policy.json")
    issues = json.loads((root / "issues" / "issues.json").read_text())
    rows = [evaluate_issue(issue, root / "recordings" / f"{issue['id']}.json", policy,
                           root / "sample_repo", root / "evals" / "acceptance") for issue in issues]
    return {"issues": issues, "runs": rows, "summary": summarize(rows, policy),
            "policy": json.loads((root / "policy.json").read_text()), "verdicts": VERDICTS}
