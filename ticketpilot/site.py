"""Build the static live demo: one self-contained HTML file, inline CSS and JS, no CDNs.

The page shows the offline scorecard (replayed sessions, real test runs) and a week of the service
(ticketpilot/service.py demo_run). The policy gate, the guardrail floor and triage run in the page
from ticketpilot/web/gate.js, which tests/test_parity.py keeps identical to the Python rules."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent / "web"
SETUP_FILES = ["CLAUDE.md", ".claude/settings.json", ".claude/hooks/guard.py",
               ".claude/skills/ticket-to-pr/SKILL.md", ".claude/agents/reviewer.md", ".claude/agents/test-writer.md"]


def _clean(r):
    return dict({k: v for k, v in r.items() if not k.startswith("_") and k not in ("diff", "pr_text")}, status=r.get("_status"))


def svc_payload():
    """A week run on the service (demo_run), for every view except the scorecard and the setup files."""
    from .platform import logs
    from .service import DEFAULT_SETTINGS, SETTING_RANGES, T0, USERS, demo_run, fmt
    logs.RECENT.clear()
    svc = demo_run()
    try:
        jobs = sorted(svc.jobs.list(limit=1000), key=lambda j: j["id"])
        errs = {}
        for rec in logs.RECENT:
            if rec.get("msg") == "job failed" and rec.get("job") not in errs:
                errs[rec["job"]] = rec.get("error")
        kinds = {}
        for j in jobs:
            k = kinds.setdefault(j["kind"], {"kind": j["kind"], "done": 0, "retried": 0, "deferred": 0})
            k["done"] += j["status"] == "done"
            k["retried"] += j["attempts"] > 1
            k["deferred"] += bool((j["result"] or {}).get("deferred"))
        notable = [{"id": j["id"], "kind": j["kind"], "what": j["payload"].get("issue"), "attempts": j["attempts"], "error": errs[j["id"]],
                    "at": fmt(j["created_at"])} for j in jobs if j["id"] in errs]
        audit = svc.audit.entries(limit=100000)
        hooks = [{"event": c["event"], "at": fmt(json.loads(c["body"])["at"]), "sig": c["signature"][:28] + "…", "bytes": len(c["body"])}
                 for c in svc.adapters["Webhook"].calls]
        previews = sorted((_clean(p) for p in svc.s.list("previews")), key=lambda p: p["at"])
        return {
            "users": USERS, "t0": T0, "end": svc.s.clock(), "board": svc.board(),
            "issues": [_clean(i) for i in svc.s.list("issues")],
            "triage": [_clean(t) for t in svc.s.list("triage")],
            "runs": sorted((_clean(r) for r in svc.s.list("runs")), key=lambda r: (r["ts"], r["id"])),
            "prs": sorted((_clean(p) for p in svc.s.list("prs")), key=lambda p: p["issue"]),
            "handoffs": sorted((_clean(h) for h in svc.s.list("handoffs")), key=lambda h: h["issue"]),
            "rechecks": sorted((_clean(r) for r in svc.s.list("rechecks")), key=lambda r: (r["at"], r["issue"])),
            "merges": [{k: v for k, v in m.items() if k not in ("diff",) and not k.startswith("_")} for m in svc.merges],
            "policies": [_clean(v) for v in svc.policies()], "previews": previews,
            "digests": [_clean(d) for d in svc.s.list("digests")], "hooks": hooks, "history": svc.history(),
            "keys": [{k: r[k] for k in ("id", "user_id", "label", "revoked_at")} for r in svc.keys.list()],
            "deferred": [{"issue": e["target"], "at": fmt(e["at"]), **e["detail"]} for e in reversed(audit) if e["action"] == "run.deferred"],
            "budget": DEFAULT_SETTINGS["daily_budget"], "counts": svc.jobs.counts(), "kinds": list(kinds.values()), "notable": notable,
            "roles": svc.roles.matrix(), "integrations": svc.integrations(), "verify": svc.audit.verify(),
            "audit": [{"ts": e["at"], "at": fmt(e["at"]), "actor": e["actor"], "action": e["action"], "target": e.get("target"),
                       "detail": e.get("detail"), "hash": e["hash"][:10]} for e in reversed(audit)],
            "settings": {k: svc.s.setting(k) for k in DEFAULT_SETTINGS},
            "ranges": {k: [v[0].__name__, v[1], v[2]] for k, v in SETTING_RANGES.items()},
            "main": svc.main_sha(), "schema": svc.s.schema_version(),
            "logs": [{k: v for k, v in rec.items() if k != "ts"} for rec in list(logs.RECENT)][-40:]}
    finally:
        svc.close()


def build(card: dict, out: Path, root: Path = ROOT) -> Path:
    from .evals import triage_eval
    setup = {f: (root / "team-setup" / f).read_text() for f in SETUP_FILES}
    card = dict(card, triage_eval=triage_eval(root))
    data = json.dumps({"card": card, "setup": setup, "svc": svc_payload()}).replace("<", "\\u003c")  # no text in the data can end or open a script
    html = (TEMPLATE.replace("/*__GATE__*/", (WEB / "gate.js").read_text())
            .replace("/*__CSS__*/", (WEB / "style.css").read_text())
            .replace("/*__APP__*/", (WEB / "app.js").read_text())
            .replace("/*__DATA__*/null", data))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    return out


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Patchbay: tickets to reviewed draft PRs, with guardrails in code</title>
<style>
/*__CSS__*/
</style>
</head>
<body>
<aside id="rail">
  <a class="brand" href="#bay"><span class="jack on"></span>PATCHBAY<small>ticket → reviewed draft PR</small></a>
  <nav id="nav"></nav>
  <div class="railfoot" id="railfoot"></div>
</aside>
<div id="stage">
  <div class="demo-banner">Demo on synthetic data: a made-up repo and issues, replayed agent sessions, real test runs. Nothing here touches a real GitHub repo.</div>
  <main id="app"></main>
</div>
<script>
const DATA = /*__DATA__*/null;
/*__GATE__*/
/*__APP__*/
</script>
</body>
</html>
"""
