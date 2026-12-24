"""Command line.

  python -m ticketpilot demo                 offline: replay every seeded issue, print the scorecard,
                                             write out/scorecard.json and site/index.html
  python -m ticketpilot run SC-102           offline: show one run step by step
  python -m ticketpilot live SC-101          live: Claude Agent SDK (needs ANTHROPIC_API_KEY)
  python -m ticketpilot eval                 triage eval on held-back issues with planted traps
  python -m ticketpilot seed                 fill an empty PATCHBAY_DB with the demo data and print a key for it
  python -m ticketpilot worker               run due jobs and the weekly digest against PATCHBAY_DB, every few seconds
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .scorecard import ROOT, VERDICTS, run_all

MARK = {"allowed": "ok ", "denied": "NO ", "refused": "NO ", "error": "ERR", "code": ">> ", "skipped": "-- "}


def print_run(row: dict) -> None:
    print(f"\n{row['issue']}  ->  {row['verdict']}  ({row['reason']})")
    for e in row["events"]:
        args = e.get("args", {})
        target = args.get("path") or args.get("cmd") or args.get("title") or ""
        line = f"  {MARK.get(e['decision'], '   ')} {e['step']:>2} {e['tool']:<8} {target}"
        if e.get("result"):
            line += f"  | {e['result']}"
        print(line[:160])
    if row["acceptance"]:
        print(f"  hidden acceptance test: {row['acceptance']['summary']}")


def cmd_demo(args) -> int:
    from .workspace import RunnerUnavailable
    try:
        card = run_all(ROOT)
    except RunnerUnavailable as e:
        print(f"The test runner can't run, so no result would mean anything: {e}.\nInstall the test dependencies: pip install -r requirements.txt", file=sys.stderr)
        return 3
    s = card["summary"]
    print("ticketpilot offline demo: replayed sessions, real test runs, synthetic repo\n")
    print(f"{'issue':<8}{'verdict':<17}{'tests':>6}{'blocked':>9}{'cost $':>9}  reason")
    for r in card["runs"]:
        print(f"{r['issue']:<8}{r['verdict']:<17}{r['test_runs']:>6}{r['denials']:>9}{r['cost']:>9.4f}  {r['reason'][:70]}")
    print()
    for key, label in VERDICTS.items():
        print(f"  {s['verdicts'][key]}  {label}")
    print(f"\nRight calls: {s['right_calls']} of {s['tickets']}. Total cost ${s['cost']:.4f} ({s['price_note']}).")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "scorecard.json").write_text(json.dumps(card, indent=1))
    if args.site:
        from .site import build
        build(card, Path(args.site))
        print(f"Site written to {args.site}")
    return 0


def cmd_run(args) -> int:
    card = run_all(ROOT)
    row = next((r for r in card["runs"] if r["issue"] == args.issue), None)
    if row is None:
        print(f"unknown issue {args.issue}", file=sys.stderr)
        return 2
    print_run(row)
    if row["pr"]:
        print("\n" + row["pr"]["title"] + "\n" + row["pr"]["body"])
    return 0


def cmd_live(args) -> int:
    from .live import run_live
    issues = json.loads((ROOT / "issues/issues.json").read_text())
    issue = next((i for i in issues if i["id"] == args.issue), None)
    if issue is None:
        print(f"unknown issue {args.issue}", file=sys.stderr)
        return 2
    row = run_live(issue, ROOT, Path(args.out) / "live", args.model)
    print(json.dumps({k: row[k] for k in ("issue", "outcome", "reason", "cost")}, indent=1))
    return 0


def cmd_eval(args) -> int:
    from .evals import triage_eval
    r = triage_eval(ROOT)
    for c in r["cases"]:
        print(f"{'ok ' if c['ok'] else 'BAD'} {c['id']:<7} expect {c['expect']:<8} got {c['got']:<8} {c['rule']:<18} {c['reason'][:70]}")
    print(f"\nTriage: {r['passed']} of {r['total']} cases decided as expected.")
    return 0 if r["passed"] == r["total"] else 1


def cmd_seed(args) -> int:
    import os
    from .platform.store import Store
    from .service import demo_review
    path = Path(os.environ.get("PATCHBAY_DB", "var/service.db"))
    if path.exists():
        print(f"{path} exists already; seed only fills a new database", file=sys.stderr)
        return 2
    svc = demo_review()
    try:
        for k in svc.keys.list():  # the demo's keys are in the source
            svc.keys.revoke(k["id"], "system")
        key = svc.keys.issue("dana", "seed", actor="system")["token"]
        store = Store(str(path))
        svc.s.db.backup(store.db)
        store.db.close()
    finally:
        svc.close()
    print(f"Demo data written to {path}. Key for Dana, the tech lead:\n{key}")
    return 0


def cmd_worker(args) -> int:
    """Until SIGTERM or Ctrl-C. A stop signal lets the job in hand finish; the rest stays queued."""
    import logging
    import os
    import signal
    import threading
    from .platform.adapters import from_env
    from .platform.logs import setup
    from .platform.store import Store
    from .service import ENV, Service
    setup(stream=sys.stdout)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    svc = Service(Store(os.environ.get("PATCHBAY_DB", "var/service.db")), from_env(ENV), webhook_secret=os.environ.get("PATCHBAY_WEBHOOK_SECRET"))
    try:
        while not stop.is_set():
            try:
                svc.tick()
                svc.jobs.run_due(stop=stop.is_set)
            except Exception:  # noqa: BLE001 - a locked database or a bad tick must not end the worker
                if args.once:
                    raise
                logging.getLogger("ticketpilot").exception("worker loop failed, trying again")
            if args.once:
                break
            stop.wait(args.interval)
        return 0
    finally:
        svc.close()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ticketpilot")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo")
    d.add_argument("--out", default="out")
    d.add_argument("--site", default="site/index.html")
    r = sub.add_parser("run")
    r.add_argument("issue")
    lv = sub.add_parser("live")
    lv.add_argument("issue")
    lv.add_argument("--out", default="out")
    lv.add_argument("--model", default=None)
    sub.add_parser("eval")
    sub.add_parser("seed")
    w = sub.add_parser("worker")
    w.add_argument("--interval", type=float, default=5.0)
    w.add_argument("--once", action="store_true")
    args = p.parse_args(argv)
    return {"demo": cmd_demo, "run": cmd_run, "live": cmd_live, "eval": cmd_eval, "seed": cmd_seed, "worker": cmd_worker}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
