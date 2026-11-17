"""Draft pull request text. The PR is always a draft and always waits for a human reviewer."""
from __future__ import annotations


def draft_pr(issue: dict, step: dict, files: list, res) -> dict:
    title = step.get("title") or f"{issue['id']}: {issue['title']}"
    last_tests = next((e for e in reversed(res.events) if e.get("tool") == "bash" and "passed" in e), None)
    lines = [
        f"Closes {issue['id']}.",
        "",
        "## What changed",
        step.get("summary", "").strip() or "(no summary)",
        "",
        "## Files",
        *[f"- `{f}`" for f in files],
        "",
        "## Checks",
        f"- Tests: {last_tests['result'] if last_tests else 'not run'}",
        f"- Actions blocked by policy during the run: {res.denials}",
        f"- Failed test runs before green: {res.failed_test_runs}",
        "",
        "## Reviewer checklist",
        "- [ ] The change does what the issue asks, and nothing more",
        "- [ ] The new tests would fail without the change",
        "- [ ] Edge cases from the issue text are covered",
        "",
        "Opened as a draft by the ticket agent. It cannot merge; a person reviews and merges.",
    ]
    return {"title": title, "draft": True, "labels": ["agent", "needs-review"], "body": "\n".join(lines)}
