"""Before and after: the same calls on main and on the PR, and where the results differ.

A diff shows which lines moved; this shows what a caller gets. The inputs are the ones the PR's own tests
pass in, plus small variations of them: other case and spaces, the numbers the code compares with and their
neighbours, and the text the change added. Each call runs twice on both sides in the sandbox, and a call that
does not repeat itself is dropped. A result that changed and is in no test is the one to ask about.

Only public functions at module level that take plain values are called. No finding is not a proof.
"""
from __future__ import annotations

import ast
import json
import shutil
import tempfile
from pathlib import Path

from . import diffs
from .workspace import RunnerUnavailable, copy_repo, run_tests

MAX_CALLS, MAX_ROWS, MAX_TEXT = 80, 8, 120
FOLDER = "patchbay_probe"

# Runs with the PR's tests: which of our functions a test calls itself, and with what.
RECORD = '''import json, os, sys
import pytest
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WANT = {(os.path.realpath(os.path.join(ROOT, p)), n): k for k, p, n in json.load(open(os.path.join(HERE, "want.json")))}
TESTS = os.path.realpath(os.path.join(ROOT, "tests")) + os.sep
seen = {}


def watch(frame, event, arg):
    if event != "call":
        return
    code = frame.f_code
    key = WANT.get((os.path.realpath(code.co_filename), code.co_name))
    if key is None or frame.f_back is None or not os.path.realpath(frame.f_back.f_code.co_filename).startswith(TESTS):
        return
    names = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
    row = [key, [[n, repr(frame.f_locals[n])] for n in names]]
    if len(seen) < 400:
        seen.setdefault(json.dumps(row), row)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    sys.setprofile(watch)
    try:
        yield
    finally:
        sys.setprofile(None)


def pytest_sessionfinish(session):
    with open(os.path.join(HERE, "seen.json"), "w") as f:
        json.dump(list(seen.values()), f)
'''

# Runs on both sides: the calls in calls.json, results to out.json.
PROBE = '''import ast, importlib, inspect, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))


def one(fn, args):
    try:
        inspect.signature(fn).bind(**args)
    except TypeError:
        return None
    try:
        return repr(fn(**args))
    except Exception as e:
        return "raises " + type(e).__name__


def test_probe():
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
    out = []
    for module, name, args in json.load(open(os.path.join(HERE, "calls.json"))):
        got = []
        for _ in range(2):
            try:
                fn = getattr(importlib.import_module(module), name)
            except (ImportError, AttributeError):
                got.append(None)
                continue
            got.append(one(fn, {k: ast.literal_eval(v) for k, v in args}))
        out.append(got)
    with open(os.path.join(HERE, "out.json"), "w") as f:
        json.dump(out, f)
'''


def _public(root: Path, names: set) -> dict:
    """{key: {path, module, name, params, defaults, from, to}} for the functions that can be called from outside."""
    out = {}
    for path in sorted((root / "src").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        parts = path.relative_to(root / "src").with_suffix("").parts
        module = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        for n in ast.parse(diffs.read_text(path)).body:
            if not isinstance(n, ast.FunctionDef) or n.name.startswith("_") or n.name not in names:
                continue
            a = n.args
            if a.vararg or a.kwarg or getattr(a, "posonlyargs", None) or n.decorator_list:
                continue
            params = [x.arg for x in a.args]
            defaults = dict(zip(params[len(params) - len(a.defaults):], [ast.unparse(d) for d in a.defaults]))
            defaults.update({x.arg: ast.unparse(d) for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None})
            out[f"{rel}:{n.name}"] = {"path": rel, "module": module, "name": n.name, "params": params, "defaults": defaults, "from": n.lineno, "to": n.end_lineno}
    return out


def _literal(text: str):
    """(True, value) for text that is a plain Python value."""
    try:
        return True, ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return False, None


def given(fn: dict, args: list) -> list:
    """The arguments that are not at their default."""
    out = []
    for name, text in args:
        ok, value = _literal(text)
        same, default = _literal(fn["defaults"].get(name, "("))
        if not (ok and same and type(value) is type(default) and value == default):
            out.append([name, text])
    return out


def say(fn: dict, args: list) -> str:
    """The call as a person writes it: in order, by name once one was left out."""
    out, args = [], given(fn, args)
    inline = 0
    while inline < len(args) and fn["params"][inline:inline + 1] == [args[inline][0]]:
        inline += 1
    for n, (name, text) in enumerate(args):
        out.append(text if n < inline else f"{name}={text}")
    return f"{fn['name']}({', '.join(out)})"


def hints(root: Path, diff: str) -> tuple:
    """(texts the change added, numbers the changed files compare with)"""
    texts, numbers = [], []
    for f in diffs.parse(diff):
        path = root / f["path"]
        if not f["path"].startswith("src/") or not f["path"].endswith(".py") or not path.is_file():
            continue
        added = {ln["new"] for h in f["hunks"] for ln in h["lines"] if ln["kind"] == "+"}
        gone = " ".join(ln["text"] for h in f["hunks"] for ln in h["lines"] if ln["kind"] == "-")
        tree = ast.parse(diffs.read_text(path))
        named = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) for t in n.targets if isinstance(t, ast.Name)}
        raised = {id(x) for n in ast.walk(tree) if isinstance(n, ast.Raise) for x in ast.walk(n)}
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.lineno in added and id(n) not in raised and 0 < len(n.value) <= 20 and repr(n.value)[1:-1] not in gone:
                texts.append(n.value)
            if isinstance(n, ast.Compare):
                for x in [n.left, *n.comparators]:
                    v = named.get(x.id) if isinstance(x, ast.Name) else getattr(x, "value", None) if isinstance(x, ast.Constant) else None
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        numbers.append(v)
    return list(dict.fromkeys(texts)), list(dict.fromkeys(numbers))


def variants(value, texts: list, numbers: list) -> list:
    """Other values worth trying in the place of this one, the most telling first."""
    if isinstance(value, bool):
        return [not value]
    if isinstance(value, str):
        out = [*texts, value.lower(), value.upper(), f" {value} ", ""]
    elif isinstance(value, (int, float)):
        step = 0.01 if isinstance(value, float) else 1
        out = [type(value)(x) for n in numbers for x in (n, n + step, n - step)] + [type(value)(0)]
        out = [round(x, 6) if isinstance(x, float) else x for x in out]
    else:
        return []
    return [x for x in dict.fromkeys(out) if x != value]


def plan(seen: list, functions: dict, texts: list, numbers: list, limit: int = MAX_CALLS) -> list:
    """[(key, args, varied, base)]: the recorded calls, then their variations in turns, so no call or argument
    takes all the room. varied is the (argument, value) that differs from the call at index base. A value some
    test already passes in that argument is not tried again."""
    calls, rows, taken = [], [], set()
    known = {(key, name, text) for key, args in seen for name, text in args}

    def add(key, args, varied=None, base=None):
        mark = json.dumps([key, args])
        if mark not in taken and len(calls) < limit:
            taken.add(mark)
            calls.append((key, args, varied, base))
    for key, args in sorted(seen, key=lambda x: len(given(functions[x[0]], x[1])) if x[0] in functions else 0):  # the shortest say it best
        if key in functions and all(_literal(t)[0] for _, t in args):
            add(key, given(functions[key], args))
    for base, (key, args, _, _) in enumerate(list(calls)):
        for n, (name, text) in enumerate(args):
            rows.append([(key, [*args[:n], [name, repr(v)], *args[n + 1:]], (name, repr(v)), base)
                         for v in variants(_literal(text)[1], texts, numbers) if (key, name, repr(v)) not in known])
    for turn in range(max(map(len, rows), default=0)):
        for r in rows:
            if turn < len(r):
                add(*r[turn])
    return calls


def _run(source: Path, files: dict, wanted: str, targets: tuple):
    """Run pytest on a copy of source with our files in it. The JSON it wrote, or None."""
    tmp = Path(tempfile.mkdtemp(prefix="ticketpilot-probe-")).resolve()
    try:
        copy_repo(source, tmp)
        shutil.rmtree(tmp / FOLDER, ignore_errors=True)
        (tmp / FOLDER).mkdir()
        for name, text in files.items():
            (tmp / FOLDER / name).write_text(text)
        r = run_tests(tmp, *targets, timeout=60)
        out = tmp / FOLDER / wanted
        if not r["passed"] or out.is_symlink() or not out.is_file() or out.stat().st_size > 2_000_000:
            return None
        return json.loads(out.read_text())
    except (ValueError, OSError, RunnerUnavailable):  # this card stays empty; the tests themselves were run before
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def compare(main: Path, tree: Path, diff: str, names: set) -> dict | None:
    """{compared, changed, rows: [{call, before, after, tested, file, line}], same: [function], tested: [call], equal: [call]}.
    before is None when main does not accept the call. None when nothing could be called."""
    functions = _public(tree, names)
    if not functions:
        return None
    want = json.dumps([[k, f["path"], f["name"]] for k, f in functions.items()])
    seen = _run(tree, {"__init__.py": "", "record.py": RECORD, "want.json": want}, "seen.json", ("-p", f"{FOLDER}.record", "tests"))
    if not seen:
        return None
    calls = plan(seen, functions, *hints(tree, diff))
    if not calls:
        return None
    probe = {"test_probe.py": PROBE, "calls.json": json.dumps([[functions[k]["module"], functions[k]["name"], args] for k, args, _, _ in calls])}
    old, new = (_run(root, probe, "out.json", (f"{FOLDER}/test_probe.py",)) for root in (main, tree))
    if not old or not new or not len(old) == len(new) == len(calls):
        return None
    before = _public(main, names)
    tested = {say(functions[k], args) for k, args in seen if k in functions}
    added = {f["path"]: [ln["new"] for h in f["hunks"] for ln in h["lines"] if ln["kind"] == "+"] for f in diffs.parse(diff) if f["path"].startswith("src/")}
    rows, compared, moved, differs, equal = [], 0, set(), {}, set()
    for n, ((key, args, varied, base), a, b) in enumerate(zip(calls, old, new)):
        fn, call = functions[key], say(functions[key], args)
        if a[0] != a[1] or b[0] != b[1] or b[0] is None or " at 0x" in f"{a[0]}{b[0]}" or len(call) > MAX_TEXT:
            continue
        compared += 1
        differs[n] = a[0] != b[0]
        if not differs[n]:
            equal.add(call)
            continue
        moved.add(key)
        if varied and differs.get(base) and (a[0] is not None or varied[0] in before.get(key, {"params": []})["params"]):
            continue  # the call it came from changes too, and that one is shown
        inside = [x for x in added.get(fn["path"], []) if fn["from"] <= x <= fn["to"]]
        file, line = (fn["path"], inside[0]) if inside else next(((p, xs[0]) for p, xs in added.items() if xs), (None, None))
        rows.append((key, varied, {"call": call, "before": a[0] and a[0][:MAX_TEXT], "after": b[0][:MAX_TEXT], "tested": call in tested, "file": file, "line": line}))
    # one row for each value, the untested ones first, and every function gets its turn
    shown, taken, turn = [], set(), {}
    for key, varied, row in rows:
        mark = (key, varied or row["call"])
        if mark not in taken:
            taken.add(mark)
            turn[key, row["tested"]] = turn.get((key, row["tested"]), 0) + 1
            shown.append((row["tested"], turn[key, row["tested"]], len(shown), row))
    shown = [x[3] for x in sorted(shown, key=lambda x: x[:3])]
    return {"compared": compared, "changed": len(shown), "untested": sum(not r["tested"] for r in shown), "rows": shown[:MAX_ROWS],
            "same": sorted({functions[k]["name"] for k, _, _, _ in calls if k not in moved}), "tested": sorted(tested)[:200], "equal": sorted(equal)}
