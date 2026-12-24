"""Real results for whatever a visitor does in the static demo.

The page can't run pytest, so this runs it beforehand: every combination of the open demo PRs, in each of their
versions, as one tree with all their tests, plus each PR as the service leaves it after one more round.
The queue in the page then works through the same search as the service and looks the answers up here."""
from __future__ import annotations

import itertools
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import diffs, state
from .scorecard import acceptance_file, copy_acceptance
from .workspace import copy_repo, run_tests

ORDER = ["SC-110", "SC-107", "SC-111", "SC-112"]  # the demo's open PRs
ASKED = {"SC-111": "country.isupper()", "SC-112": "discount > 1"}  # the ones with a sample session for one more round


def fork(svc):
    """The same service state on its own store and clock."""
    from .platform.store import Store
    from .service import demo_rig
    clock = [svc.s.clock()]
    store = Store(clock=lambda: clock[0])
    svc.s.db.backup(store.db)
    return demo_rig(store, clock)


def next_rounds(svc):
    """{issue: the PR after one more round}, made by the service itself on a copy."""
    f = fork(svc)
    try:
        for issue, text in ASKED.items():
            where = next((x["path"], ln["new"]) for x in diffs.parse(f.pr(issue)["diff"]) for h in x["hunks"] for ln in h["lines"] if text in ln["text"])
            f.request_changes("dana", issue, [{"file": where[0], "line": where[1], "text": "next round"}])
        f.demo_until(f.s.clock() + 300)
        return {i: f.pr(i) for i in ASKED}, {i: f.s.get("runs", f.pr(i)["run"]) for i in ASKED}
    finally:
        f.close()


def build(svc, workers=3) -> dict:
    after, runs = next_rounds(svc)
    prs = {i: svc.pr(i) for i in ORDER}
    diff = {**{f"{i}@{len(prs[i]['rounds']) - 1}": prs[i]["diff"] for i in ORDER}, **{f"{i}@{len(p['rounds']) - 1}": p["diff"] for i, p in after.items()}}
    choices = [[None, *sorted(k for k in diff if k.startswith(i))] for i in ORDER]
    sets = [tuple(k for k in c if k) for c in itertools.product(*choices)]
    from .service import tree_sha

    def tree(keys):
        tmp = Path(tempfile.mkdtemp(prefix="ticketpilot-oracle-")).resolve()
        copy_repo(svc.main, tmp)
        for k in keys:
            diffs.apply(tmp, diff[k])
        return tmp

    def combo(keys):
        tmp = tree(keys)
        try:
            sha = tree_sha(tmp)
            wanted = sum(copy_acceptance(tmp, acceptance_file(svc.root / "evals" / "acceptance", k.split("@")[0])) for k in keys)
            r = run_tests(tmp, "tests", *(["acceptance"] if keys else []), expect=max(1, wanted))
            return ",".join(keys), {"passed": r["count"], "failed": r["failed"][:10], "main": sha}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        combos = dict(pool.map(combo, sets))

    rounds = {f"{i}@{len(p['rounds']) - 1}": {"pr": state.pull(p), "run": state._clean(runs[i], "diff", "pr_text", "between")} for i, p in after.items()}
    hidden = {i: int(re.search(r"(\d+) passed", prs[i]["acceptance"]["summary"]).group(1)) for i in ORDER}
    return {"order": ORDER, "combos": combos, "rounds": rounds, "hidden": hidden}
