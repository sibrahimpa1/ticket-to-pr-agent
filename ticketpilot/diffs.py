"""Unified diffs: make, parse, measure and apply them.

Every count and path comes from the hunk headers, not from the look of a line, so a changed line
that starts with `++` or `--` can't pass for a file header. Applying is strict: context and
removed lines must match exactly (a hunk may move, never fuzz), and a path that leaves the repo or
crosses a symlink is refused.
"""
from __future__ import annotations

import difflib
import re
from pathlib import Path

from .policy import normalize

NO_EOL = "\\ No newline at end of file"
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class BadDiff(ValueError):
    """The text is not a well-formed unified diff."""


class DoesNotApply(ValueError):
    """The diff is fine, but the tree has moved on."""


def split_lines(text: str) -> list[str]:
    """Lines with their endings, split on \\n only (str.splitlines also splits on \\f and \\u2028)."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def make(before: dict, after: dict) -> str:
    """Unified diff between two {path: text or None} states. None means the file does not exist."""
    out = []
    for rel in sorted(set(before) | set(after)):
        a, b = before.get(rel), after.get(rel)
        if a == b:
            continue
        for line in difflib.unified_diff(split_lines(a or ""), split_lines(b or ""),
                                         fromfile="/dev/null" if a is None else f"a/{rel}",
                                         tofile="/dev/null" if b is None else f"b/{rel}"):
            out.append(line if line.endswith("\n") else f"{line}\n{NO_EOL}\n")
    return "".join(out)


def parse(diff: str) -> list[dict]:
    """[{path, old, new, hunks: [{old_start, new_start, lines: [{kind, old, new, text, eol}]}]}].
    kind is ' ', '+' or '-'; old and new are line numbers, None on the side the line is not on."""
    files, rows, i = [], split_lines(diff), 0
    while i < len(rows):
        if not rows[i].startswith("--- "):
            raise BadDiff(f"line {i + 1}: expected a file header")
        if i + 1 >= len(rows) or not rows[i + 1].startswith("+++ "):
            raise BadDiff(f"line {i + 2}: expected +++")
        old, new = rows[i][4:].rstrip("\n"), rows[i + 1][4:].rstrip("\n")
        old = None if old == "/dev/null" else old[2:]
        new = None if new == "/dev/null" else new[2:]
        f = {"path": new or old, "old": old, "new": new, "hunks": [], "_from": i}
        i += 2
        while i < len(rows) and rows[i].startswith("@@ "):
            m = HUNK.match(rows[i])
            if not m:
                raise BadDiff(f"line {i + 1}: bad hunk header")
            o, on, n, nn = int(m[1]), int(m[2] or 1), int(m[3]), int(m[4] or 1)
            h = {"old_start": o, "new_start": n, "lines": []}
            i += 1
            while on > 0 or nn > 0:
                if i >= len(rows) or rows[i][0] not in " +-":
                    raise BadDiff(f"line {i + 1}: the hunk is cut short")
                kind, text = rows[i][0], rows[i][1:]
                eol = not (i + 1 < len(rows) and rows[i + 1].rstrip("\n") == NO_EOL)
                h["lines"].append({"kind": kind, "old": o if kind != "+" else None, "new": n if kind != "-" else None,
                                   "text": text.rstrip("\n") if text.endswith("\n") else text, "eol": eol})
                if kind != "+":
                    o, on = o + 1, on - 1
                if kind != "-":
                    n, nn = n + 1, nn - 1
                i += 1 if eol else 2
            if on < 0 or nn < 0:
                raise BadDiff("a hunk has more lines than its header says")
            f["hunks"].append(h)
        f["_to"] = i
        files.append(f)
    return files


def stats(diff: str) -> tuple[int, int]:
    """(files changed, lines added or removed)."""
    files = parse(diff)
    return len(files), sum(ln["kind"] != " " for f in files for h in f["hunks"] for ln in h["lines"])


def paths(diff: str) -> list[str]:
    return [f["path"] for f in parse(diff)]


def only(diff: str, keep) -> str:
    """The part of a diff that touches files for which keep(path) is true."""
    rows = split_lines(diff)
    return "".join("".join(rows[f["_from"]:f["_to"]]) for f in parse(diff) if keep(f["path"]))


def safe_path(root: Path, rel: str) -> Path:
    """root/rel, or ValueError if it leaves the root or passes through a symlink."""
    norm = normalize(rel)
    if norm is None:
        raise ValueError(f"{rel} is outside the repository")
    path = Path(root)
    for part in norm.split("/"):
        path = path / part
        if path.is_symlink():
            raise ValueError(f"{rel} goes through a symbolic link")
    return path


def read_text(path: Path) -> str:
    """The file as it is on disk: no newline translation, so an edit never rewrites line endings."""
    return path.read_bytes().decode("utf-8")


def _side(lines: list, skip: str) -> list[str]:
    return [ln["text"] + ("\n" if ln["eol"] else "") for ln in lines if ln["kind"] != skip]


def apply_text(text: str, hunks: list) -> str:
    rows, shift, floor = split_lines(text), 0, 0
    for h in hunks:
        want, new = _side(h["lines"], "+"), _side(h["lines"], "-")
        guess = max(floor, (h["old_start"] - 1 if want else h["old_start"]) + shift)
        # like patch and git: a hunk with less context on one side was cut by the edge of the file, so it only
        # fits at that edge
        kinds = "".join(ln["kind"] for ln in h["lines"])
        lead, trail = len(kinds) - len(kinds.lstrip(" ")), len(kinds) - len(kinds.rstrip(" "))
        first, last = floor, len(rows) - len(want)
        if trail < lead:
            first = max(first, last)
        elif lead < trail:
            last = min(last, 0)
        spots = [at for at in range(first, last + 1) if rows[at:at + len(want)] == want]
        if not spots:
            raise DoesNotApply(f"the lines around {h['old_start']} have changed")
        at = min(spots, key=lambda x: abs(x - guess)) if want else min(guess, len(rows))
        rows[at:at + len(want)] = new
        shift, floor = at - (h["old_start"] - 1) + len(new) - len(want), at + len(new)
    return "".join(rows)


def apply(root: Path, diff: str) -> None:
    """Apply to the tree at root, all files or none. Raises DoesNotApply or BadDiff."""
    writes = []
    for f in parse(diff):
        path = safe_path(root, f["path"])
        if f["old"] is None and path.exists():
            raise DoesNotApply(f"{f['path']} already exists")
        if f["old"] is not None and not path.is_file():
            raise DoesNotApply(f"{f['path']} is gone")
        text = "" if f["old"] is None else read_text(path)
        try:
            writes.append((path, None if f["new"] is None else apply_text(text, f["hunks"])))
        except DoesNotApply as e:
            raise DoesNotApply(f"{f['path']}: {e}") from None
    for path, text in writes:
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
