"""What a reviewer should know before reading a green PR, measured rather than asked of the model.

- Do the PR's own tests fail without its change? The tests are run on main without the source change.
- Do the tests notice when the change is wrong? Each changed source line is altered in small ways (`>` to
  `>=`, `and` to `or`, a number by one, a raise removed) and the suite runs again. An alteration that stays
  green is a case nobody tests, and it is shown on the line.
- What does a caller get now? The same calls run on main and on the change (behaviour.py).
- What else depends on it? Functions that use a changed function or constant, directly or through others.

The risk score adds these up with fixed weights, and each part of the sum is kept, so it can be argued with.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import behaviour, diffs
from .policy import matches
from .workspace import copy_repo, run_tests

SWAP = {ast.Lt: ("<", "<="), ast.LtE: ("<=", "<"), ast.Gt: (">", ">="), ast.GtE: (">=", ">"), ast.Eq: ("==", "!="), ast.NotEq: ("!=", "=="),
        ast.In: ("in", "not in"), ast.NotIn: ("not in", "in"), ast.Is: ("is", "is not"), ast.IsNot: ("is not", "is"),
        ast.Add: ("+", "-"), ast.Sub: ("-", "+"), ast.Mult: ("*", "/"), ast.Div: ("/", "*"), ast.FloorDiv: ("//", "*"), ast.Mod: ("%", "*"),
        ast.And: ("and", "or"), ast.Or: ("or", "and")}
_memo: dict = {}


def is_test(path: str) -> bool:
    return path.startswith("tests/")


def is_source(path: str) -> bool:
    return path.endswith(".py") and not is_test(path)


def changed_lines(diff: str) -> dict:
    """{path: line numbers the diff added or changed, in the new file}"""
    return {f["path"]: {ln["new"] for h in f["hunks"] for ln in h["lines"] if ln["kind"] == "+"} for f in diffs.parse(diff)}


_TOKEN = re.compile(r"\w+|\s+|[^\w\s]")


def touched(diff: str) -> dict:
    """{path: {line: [(start, end)]}}: the bytes the diff put on each new line. On a line that replaces an old
    one, only the tokens that differ count: code the PR did not write is not the PR's to test."""
    out: dict = {}
    for f in diffs.parse(diff):
        spans = out.setdefault(f["path"], {})
        for h in f["hunks"]:
            gone: list = []
            for ln in h["lines"]:
                if ln["kind"] == "-":
                    gone.append(ln["text"])
                    continue
                if ln["kind"] == " ":
                    gone = []
                    continue
                new = _TOKEN.findall(ln["text"])
                best = max(gone, key=lambda g: difflib.SequenceMatcher(None, g, ln["text"], autojunk=False).ratio(), default="")
                old = _TOKEN.findall(best)
                match = difflib.SequenceMatcher(None, old, new, autojunk=False)
                if match.ratio() < 0.5:
                    spans[ln["new"]] = [(0, len(ln["text"].encode()))]
                    continue
                ends = [0]
                for t in new:
                    ends.append(ends[-1] + len(t.encode()))
                spans[ln["new"]] = [(ends[c], ends[d]) for tag, a, b, c, d in match.get_opcodes() if tag in ("insert", "replace")]
    return out


# ------------------------------------------------------------------ alterations
def mutants(source: str, lines: dict) -> list[dict]:
    """[{line, before, after, text}] in source order, for the given {line: [(start, end)]} spans. before and
    after are the whole line; text is the new file."""
    rows = [r.encode() for r in diffs.split_lines(source)]
    tree = ast.parse(source)
    skip = set()  # docstrings and error messages: changing them changes no behaviour a test should pin
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body and isinstance(node.body[0], ast.Expr):
            skip.add(id(node.body[0].value))
        if isinstance(node, ast.Raise):
            skip.update(id(n) for n in ast.walk(node))
    out, seen = [], set()

    def add(line, start, end, new):
        row = rows[line - 1]
        changed = row[:start] + new.encode() + row[end:]
        if any(start < b and end > a for a, b in lines.get(line, ())) and changed != row and (line, changed) not in seen:
            seen.add((line, changed))
            text = b"".join([*rows[:line - 1], changed, *rows[line:]]).decode()
            try:
                ast.parse(text)
            except SyntaxError:
                return
            out.append({"line": line, "col": start, "before": row.decode().strip(), "after": changed.decode().strip(), "text": text})

    def swap(op, left, right):
        old, new = SWAP.get(type(op), (None, None))
        if old is None or left.end_lineno != right.lineno:
            return
        gap = rows[left.end_lineno - 1][left.end_col_offset:right.col_offset].decode()
        at = gap.find(old)
        if at >= 0:
            start = left.end_col_offset + len(gap[:at].encode())
            add(left.end_lineno, start, start + len(old), new)

    for node in ast.walk(tree):
        if id(node) in skip and not isinstance(node, ast.Raise):
            continue
        if isinstance(node, ast.Compare):
            for op, a, b in zip(node.ops, [node.left, *node.comparators], node.comparators):
                swap(op, a, b)
        elif isinstance(node, ast.BinOp):
            swap(node.op, node.left, node.right)
        elif isinstance(node, ast.BoolOp):
            for a, b in zip(node.values, node.values[1:]):
                swap(node.op, a, b)
        elif isinstance(node, ast.Constant) and node.lineno == node.end_lineno:
            v = node.value
            new = str(not v) if isinstance(v, bool) else repr(v + 1) if isinstance(v, (int, float)) else None
            raw = rows[node.lineno - 1][node.col_offset:node.end_col_offset].decode()
            if isinstance(v, str) and v and raw[-1] in "'\"":
                new = raw[:-1] + "_" + raw[-1]
            if new:
                add(node.lineno, node.col_offset, node.end_col_offset, new)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and not node.args and not node.keywords and node.lineno == node.end_lineno:
            add(node.lineno, node.func.value.end_col_offset, node.end_col_offset, "")  # x.strip() -> x
        elif isinstance(node, ast.Raise) and node.lineno == node.end_lineno:
            add(node.lineno, node.col_offset, node.end_col_offset, "pass")
    hit = {m["line"] for m in out}
    for node in ast.walk(tree):  # a return with nothing to alter: does anyone look at the value?
        if isinstance(node, ast.Return) and node.value and node.lineno == node.end_lineno and node.lineno not in hit:
            add(node.lineno, node.value.col_offset, node.value.end_col_offset, "None")
    return sorted(out, key=lambda m: (m["line"], m["col"], m["after"]))


def _spread(items: list, limit: int) -> list:
    """At most limit items, spread evenly over the change rather than taken from its start."""
    return items if len(items) <= limit else [items[i * len(items) // limit] for i in range(limit)]


# ------------------------------------------------------------------ reach
def _functions(root: Path) -> list[dict]:
    out = []
    for path in sorted((root / "src").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        for node in ast.walk(ast.parse(diffs.read_text(path))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                uses = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
                out.append({"path": rel, "name": node.name, "from": node.lineno, "to": node.end_lineno, "uses": uses - {node.name},
                            "args": ast.unparse(node.args)})
    return out


def reach(root: Path, base: Path, changed: dict) -> dict:
    """Changed names in the tree at root, what uses them, and which signatures differ from base."""
    functions, names = _functions(root), set()
    for path, lines in changed.items():
        if not is_source(path) or not (root / path).is_file():
            continue
        names |= {f["name"] for f in functions if f["path"] == path and any(f["from"] <= n <= f["to"] for n in lines)}
        for node in ast.parse(diffs.read_text(root / path)).body:
            if isinstance(node, ast.Assign) and any(node.lineno <= n <= node.end_lineno for n in lines):
                names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    found, todo = set(), set(names)
    while todo:
        users = {f["name"] for f in functions if f["uses"] & todo} - found - names
        found |= users
        todo = users
    before = {(f["path"], f["name"]): f["args"] for f in _functions(base)}
    signatures = sorted(f["name"] for f in functions if f["name"] in names and before.get((f["path"], f["name"]), f["args"]) != f["args"])
    return {"changed": sorted(names), "used_by": sorted(found), "signatures": signatures}


# ------------------------------------------------------------------ the whole measurement
def measure(main: Path, tree: Path, diff: str, limit: int = 12, workers: int = 3) -> dict:
    """main: a copy of main; tree: main with the diff applied and its tests green."""
    h = hashlib.sha256(diff.encode() + b"\0%d" % limit)
    for p in sorted(Path(main).rglob("*.py")):
        h.update(p.relative_to(main).as_posix().encode() + b"\0" + p.read_bytes())
    key = h.hexdigest()
    if key not in _memo:
        _memo[key] = _measure(Path(main), Path(tree), diff, limit, workers)
    return _memo[key]


def _measure(main, tree, diff, limit, workers):
    changed, spans = changed_lines(diff), touched(diff)
    tests = sorted(p for p in changed if is_test(p) and p.endswith(".py"))
    found = [dict(m, file=path) for path in sorted(changed) if is_source(path) and (tree / path).is_file()
             for m in mutants(diffs.read_text(tree / path), spans[path])]
    tried = _spread(found, limit)

    def in_copy(source, change):
        tmp = Path(tempfile.mkdtemp(prefix="ticketpilot-evidence-")).resolve()
        try:
            copy_repo(source, tmp)
            return run_tests(tmp, *change(tmp), timeout=60)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def alter(m):
        def change(tmp):
            (tmp / m["file"]).write_bytes(m["text"].encode())
            return ()
        return not in_copy(tree, change)["passed"]

    def without(tmp):
        diffs.apply(tmp, diffs.only(diff, is_test))
        return tests
    with ThreadPoolExecutor(max_workers=workers) as pool:
        killed = list(pool.map(alter, tried))
        proof = "none" if not tests else "passes" if in_copy(main, without)["passed"] else "fails"
    around = reach(tree, main, changed)
    return {"without_change": proof, "found": len(found), "behaviour": behaviour.compare(main, tree, diff, {*around["changed"], *around["used_by"]}),
            "alterations": [dict({x: m[x] for x in ("file", "line", "before", "after")}, caught=k) for m, k in zip(tried, killed)],
            **around}


def score(evidence: dict, diff: str, run: dict, max_lines: int, config: dict) -> dict:
    """{points, level, parts: [{points, what}]}. Parts with no points are left out."""
    parts = []

    def part(points, what):
        if points > 0:
            parts.append({"points": int(points), "what": what})
    files, lines = diffs.stats(diff)
    missed = [m for m in evidence["alterations"] if not m["caught"]]
    sensitive = [p for p in diffs.paths(diff) if any(matches(p, s) for s in config["sensitive_paths"])]
    part(25 if sensitive else 0, f"{', '.join(sensitive)} is marked sensitive")
    part({"fails": 0, "passes": 30, "none": 25}[evidence["without_change"]],
         "The new tests also pass without the change" if evidence["without_change"] == "passes" else "No test was added or changed")
    part(min(30, 8 * len(missed)), f"{len(missed)} untested case{'s' if len(missed) != 1 else ''} on changed lines")
    part(10 if evidence["signatures"] else 0, f"New signature: {', '.join(evidence['signatures'])}")
    part(min(24, 8 * len(evidence["used_by"])), f"Used by {', '.join(evidence['used_by'])}")
    part(min(20, 20 * lines // max(1, max_lines)), f"{lines} changed lines in {files} file{'s' if files != 1 else ''}")
    part(min(10, 5 * run.get("failed_test_runs", 0)), f"{run.get('failed_test_runs', 0)} failed test run{'s' if run.get('failed_test_runs') != 1 else ''} before green")
    part(min(20, 10 * run.get("denials", 0)), f"{run.get('denials', 0)} blocked action{'s' if run.get('denials') != 1 else ''} during the run")
    total = min(100, sum(p["points"] for p in parts))
    level = "high" if total >= config["high"] else "medium" if total >= config["medium"] else "low"
    return {"points": total, "level": level, "parts": sorted(parts, key=lambda p: -p["points"])}
