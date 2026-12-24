"""Review rules: who must approve, where a comment may sit, and whether a new round dealt with it.

A comment goes back to the agent, and code decides afterwards what became of it. A comment on a line is
addressed when that line changed. A comment about an untested case is addressed when the same alteration is
now caught by a test, one about an untested call when a test makes that call
    or its result is the one on main again. Anything else is `untouched` and blocks approval until a person resolves it.

`web/review.js` is the browser port; tests/test_parity.py keeps the two the same.
"""
from __future__ import annotations

import re

from . import diffs
from .policy import matches

MAX_COMMENTS, MAX_TEXT = 20, 1000


# ------------------------------------------------------------------ owners and approvals
def parse_owners(text: str) -> list:
    """[(pattern, [users])] from a CODEOWNERS file."""
    out = []
    for row in text.splitlines():
        words = row.split("#")[0].split()
        if words:
            out.append([words[0], [w[1:] for w in words[1:] if w.startswith("@")]])
    return out


def owners_of(path: str, rules: list) -> list:
    """The last matching rule wins, as on GitHub."""
    hit: list = []
    for pattern, users in rules:
        p = pattern.lstrip("/")
        if p.endswith("/"):
            p += "**"
        if matches(path, p) or ("/" not in pattern.strip("/") and matches(path, "**/" + p)):
            hit = users
    return hit


def required(files: list, rules: list, level: str) -> dict:
    """{count, groups: [{files, owners}]}: how many people, and one owner from every group."""
    groups: list = []
    for path in sorted(files):
        users = owners_of(path, rules)
        if not users:
            continue
        g = next((g for g in groups if g["owners"] == users), None)
        if g:
            g["files"].append(path)
        else:
            groups.append({"files": [path], "owners": users})
    return {"count": 2 if level == "high" else 1, "groups": groups}


def missing(need: dict, approvals: list, comments: list) -> list:
    """What still stands between this PR and approval, in words. Empty when it is approved."""
    out = []
    waiting = sum(1 for c in comments if c["status"] in ("sent", "untouched"))
    if waiting:
        out.append(f"{waiting} open comment{'s' if waiting != 1 else ''}")
    for g in need["groups"]:
        if not any(u in approvals for u in g["owners"]):
            out.append("an owner of " + ", ".join(f.split("/")[-1] for f in g["files"]))
    left = need["count"] - len(approvals) - sum(1 for x in out if x.startswith("an owner"))
    if left > 0:
        out.append(f"{left} more approval{'s' if left != 1 else ''}")
    return out


# ------------------------------------------------------------------ comments
def check_comments(comments, diff: str, alterations: list, secret_patterns: list, results: list = ()) -> list:
    """Clean comments, each on a line the diff shows, or ValueError. The text goes to a model, so it is
    bounded and may not carry a credential."""
    if not isinstance(comments, list) or not 0 < len(comments) <= MAX_COMMENTS:
        raise ValueError(f"send between 1 and {MAX_COMMENTS} comments")
    shown = {(f["path"], "old" if ln["kind"] == "-" else "new", ln["old"] if ln["kind"] == "-" else ln["new"]): ln["text"]
             for f in diffs.parse(diff) for h in f["hunks"] for ln in h["lines"]}
    out = []
    for c in comments:
        if not isinstance(c, dict):
            raise ValueError("a comment is an object with file, line and text")
        text, side = c.get("text"), c.get("side", "new")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise ValueError(f"a comment needs between 1 and {MAX_TEXT} characters")
        if any(re.search(p, text) for p in secret_patterns):
            raise ValueError("the comment contains what looks like a credential")
        if (c.get("file"), side, c.get("line")) not in shown:
            raise ValueError(f"{c.get('file')} line {c.get('line')} is not in this diff")
        case = c.get("case")
        if case is not None:
            hit = [m for m in alterations if not m["caught"] and m["file"] == c["file"] and m["line"] == c["line"] and m["after"] == case]
            if not hit:
                raise ValueError("that untested case is not on this line")
        call = c.get("call")
        if call is not None and not any(r["call"] == call and not r["tested"] and (r["file"], r["line"]) == (c["file"], c["line"]) for r in results):
            raise ValueError("that call is not one of the untested results of this change")
        out.append({"file": c["file"], "side": side, "line": c["line"], "quote": shown[(c["file"], side, c["line"])], "case": case, "text": text.strip(),
                    **({"call": call} if call is not None else {})})
    return out


def follow(line: int, hunks: list) -> tuple:
    """Where a line of the earlier version is now: (line number or None, whether it or its edge changed)."""
    shift = 0
    for h in hunks:
        rows = h["lines"]
        for i, ln in enumerate(rows):
            if ln["old"] == line:
                if ln["kind"] == "-":
                    return None, True
                near = [rows[j]["kind"] for j in (i - 1, i + 1) if 0 <= j < len(rows)]
                return ln["new"], "+" in near
        for ln in rows:
            if ln["kind"] != " " and (ln["old"] or ln["new"]) and h["old_start"] <= line:
                shift += 1 if ln["kind"] == "+" else -1
    return line + shift, False


def settled_calls(evidence) -> list:
    """The calls nobody has to ask about any more: a test makes them, or they give the result main gives."""
    b = (evidence or {}).get("behaviour") or {}
    return b.get("tested", []) + b.get("equal", [])


def settle(comments: list, between: str, alterations: list, tested: list = ()) -> list:
    """The comments after a new round. between: the diff from the earlier version of the files to this one."""
    hunks = {f["path"]: f["hunks"] for f in diffs.parse(between)}
    out = []
    for c in comments:
        c = dict(c)
        if c["status"] in ("sent", "untouched"):
            now, touched = (c["line"], False) if c["side"] == "old" else follow(c["line"], hunks.get(c["file"], []))
            if c.get("case"):
                same = [m for m in alterations if m["file"] == c["file"] and m["before"] == c["quote"].strip() and m["after"] == c["case"]]
                touched = same[0]["caught"] if same else now is None
            if c.get("call"):
                touched = c["call"] in tested
            c["status"] = "addressed" if touched else "untouched"
            c["now"] = now
        out.append(c)
    return out
