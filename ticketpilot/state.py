"""Everything the page shows, from one service: `GET /api/state` serves it, and the static demo has it built in."""
from __future__ import annotations

import json

from . import diffs
from .platform import logs


def _clean(r, *drop):
    return dict({k: v for k, v in r.items() if not k.startswith("_") and k not in drop}, status=r.get("_status"))


def pull(p):
    """A PR for the page: the diffs parsed, the raw text left out."""
    out = _clean(p, "diff", "between", "rounds")
    return dict(out, version=p["_version"], hunks=diffs.parse(p["diff"]), since=diffs.parse(p["between"]) if p["between"] else [],
                rounds=[{k: r[k] for k in ("n", "run", "at", "cost")} for r in p["rounds"]])


def view(svc, me=None, limit=2000):
    from .service import DEFAULT_SETTINGS, SETTING_RANGES, USERS, fmt
    jobs = sorted(svc.jobs.list(limit=limit), key=lambda j: j["id"])
    first_error = {}
    for rec in logs.RECENT:
        if rec.get("msg") == "job failed":
            first_error.setdefault(rec.get("job"), rec.get("error"))
    kinds: dict = {}
    for j in jobs:
        k = kinds.setdefault(j["kind"], {"kind": j["kind"], "done": 0, "retried": 0, "waited": 0})
        k["done"] += j["status"] == "done"
        k["retried"] += j["attempts"] > 1
        k["waited"] += bool((j["result"] or {}).get("deferred"))

    def row(j, error):
        return {"id": j["id"], "kind": j["kind"], "what": j["payload"].get("issue"), "attempts": j["attempts"], "error": error, "at": fmt(j["created_at"])}
    audit = svc.audit.entries(limit=limit)
    history = {}
    prs = svc.s.list("prs")
    late = {p["issue"] for p in [p for p in prs if p["_status"] == "merged"][-limit:]}  # every open one, and the newest of the merged
    for r in svc.s.list("runs", limit=limit):
        history.setdefault(r["issue"], []).append(_clean(r, "diff", "pr_text", "between"))
    return {
        "me": me, "users": USERS, "now": fmt(svc.s.clock()), "board": svc.board(), "roles": svc.roles.matrix(), "rules": svc.rules,
        "issues": [_clean(i) for i in svc.s.list("issues", limit=limit)], "triage": [_clean(t) for t in svc.s.list("triage", limit=limit)],
        "runs": sorted((r for rs in history.values() for r in rs), key=lambda r: (r["ts"], r["id"])),
        "prs": sorted((pull(p) for p in prs if p["_status"] != "merged" or p["issue"] in late), key=lambda p: p["issue"]),
        "queue": [q["issue"] for q in svc.queue()], "landing": svc.landing(),
        "batches": sorted((_clean(b) for b in svc.s.list("batches", limit=limit)), key=lambda b: b["id"]),
        "handoffs": sorted((dict(_clean(h), version=h["_version"]) for h in svc.s.list("handoffs", limit=limit) if h["_status"] != "closed"), key=lambda h: h["issue"]),
        "rechecks": [_clean(r) for r in svc.s.list("rechecks", limit=limit)],
        "merges": [{k: v for k, v in m.items() if k != "diff" and not k.startswith("_")} for m in svc.merges],
        "policies": [_clean(v) for v in svc.policies()], "previews": sorted((_clean(p) for p in svc.s.list("previews")), key=lambda p: p["at"]),
        "digests": [_clean(d) for d in svc.s.list("digests")], "history": svc.history(),
        "hooks": [{"event": c["event"], "at": fmt(json.loads(c["body"])["at"])} for c in getattr(svc.adapters["Webhook"], "calls", []) if isinstance(c, dict) and "event" in c],
        "keys": [{k: r[k] for k in ("id", "user_id", "label", "revoked_at")} for r in svc.keys.list()],
        "deferred": [{"issue": e["target"], "at": fmt(e["at"]), **e["detail"]} for e in reversed(audit) if e["action"] == "run.deferred"],
        "counts": svc.jobs.counts(), "kinds": list(kinds.values()), "dead": [row(j, j["last_error"]) for j in jobs if j["status"] == "dead"],
        "recovered": [row(j, first_error[j["id"]]) for j in jobs if j["id"] in first_error and j["status"] == "done"],
        "integrations": svc.integrations(), "verify": svc.audit.verify(),
        "audit": [{"at": fmt(e["at"]), "actor": e["actor"], "action": e["action"], "target": e.get("target"), "detail": e.get("detail"), "hash": e["hash"][:10]} for e in reversed(audit)],
        "settings": {k: svc.s.setting(k) for k in DEFAULT_SETTINGS}, "ranges": {k: [v[0].__name__, v[1], v[2]] for k, v in SETTING_RANGES.items()},
        "main": svc.main_sha(), "schema": svc.s.schema_version()}
