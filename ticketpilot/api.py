"""The service API (FastAPI).

    pip install "fastapi<0.130" "uvicorn<0.40"
    PATCHBAY_SERVICE=1 PATCHBAY_DB=var/service.db PATCHBAY_BOOTSTRAP_KEY=pb_... uvicorn ticketpilot.api:app --port 8000

Every call except the GitHub webhook and /api/health needs `Authorization: Bearer pb_...`. A key
belongs to a user and carries that user's role. Keys are stored hashed and rate limited per key
(`rate_per_minute`, 429 with Retry-After). `X-User` is accepted only when PATCHBAY_TRUST_X_USER=1, for
local development behind your own SSO proxy.

    POST /api/webhooks/github                    GitHub `issues` events (X-Hub-Signature-256, X-GitHub-Delivery)
    GET  /api/board, /api/issues, /api/triage, /api/runs?q=&outcome=&issue=&offset=&limit=
    GET  /api/prs, /api/prs/{id} (ETag), /api/handoffs, /api/rechecks, /api/merges, /api/budget, /api/digest
    POST /api/issues/{id}/run                    tech lead or developer: run the agent again
    POST /api/prs/{id}/approve                   tech lead or developer; If-Match; only a PR that passed its acceptance test
    POST /api/prs/{id}/merge                     tech lead; If-Match; only a PR checked against the current main
    POST /api/handoffs/{id}/take {note}          tech lead or developer; If-Match
    GET  /api/policy, POST /api/policy/preview {changes, note}, POST /api/policy/apply {token}, POST /api/policy/rollback {version}
    GET  /api/export/{runs|prs|handoffs|triage|audit}.csv
    GET  /api/jobs, /api/errors, /api/audit?action=&offset=&limit=, /api/logs, /api/keys, /api/health
    POST /api/errors/{job}/retry|drop, PUT /api/settings/{key}, POST /api/keys {user, label}, DELETE /api/keys/{id}, POST /api/worker/run
"""
from __future__ import annotations

import json
import os

try:
    from fastapi import Body, FastAPI, Header, HTTPException, Query, Request, Response
except ImportError:  # pragma: no cover
    FastAPI = None

from .platform import webhooks
from .platform.auth import Forbidden
from .platform.ratelimit import RateLimiter
from .platform.store import Conflict
from .service import Service, day


def make_app(svc, secret=None, trust_x_user=False, demo=False):
    """secret: the GitHub webhook secret. Without one, deliveries are refused unless demo=True."""
    from .platform.logs import RECENT

    app = FastAPI(title="Patchbay", version="3.0")
    limiter = RateLimiter(lambda: int(svc.s.setting("rate_per_minute")), svc.s.clock)

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except Conflict as e:
            raise HTTPException(412, str(e))
        except (KeyError, TypeError):
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(422, str(e))

    def user(authorization, x_user, perm="read"):
        token = authorization[7:].strip() if (authorization or "").lower().startswith("bearer ") else ""
        if token:
            hit = svc.keys.resolve(token)
            if not hit:
                raise HTTPException(401, "Unknown or revoked API key.")
            ok, wait = limiter.take(hit["key_id"])
            if not ok:
                raise HTTPException(429, "Too many requests.", headers={"Retry-After": str(wait)})
            who = hit["user"]
        elif trust_x_user and x_user:
            who = x_user
        else:
            raise HTTPException(401, "Send Authorization: Bearer pb_...")
        guard(svc.roles.require, who, perm)
        return who

    def etag_version(if_match):
        if not if_match:
            return None
        v = if_match.strip().strip('"').removeprefix("W/").strip('"')
        if not v.isdigit():
            raise HTTPException(400, "If-Match must be the ETag from GET.")
        return int(v)

    A = Header(default="")
    X = Header(default="")

    @app.post("/api/webhooks/github", status_code=202)
    async def webhook(request: Request, x_hub_signature_256: str = Header(default=""),
                      x_github_event: str = Header(default=""), x_github_delivery: str = Header(default="")):
        raw = await request.body()
        if secret:
            try:
                webhooks.verify_github(x_hub_signature_256, raw, secret)
            except webhooks.BadSignature:
                raise HTTPException(401, "Bad signature.")
        elif not demo:
            raise HTTPException(503, "Set GITHUB_WEBHOOK_SECRET to accept GitHub deliveries.")
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise HTTPException(400, "Body is not JSON.")
        return guard(svc.github_event, x_github_event, body, x_github_delivery)

    @app.get("/api/board")
    def board(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.board()

    @app.get("/api/issues")
    def issues(status: str = "", q: str = "", offset: int = 0, limit: int = Query(25, le=200), authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        ql = q.lower()
        return svc.s.page("issues", status or None, lambda i: not ql or ql in (i["title"] + " " + i.get("body", "")).lower(), offset, limit, newest_first=False)

    @app.get("/api/triage")
    def triage(decision: str = "", authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.s.list("triage", decision or None)

    @app.get("/api/runs")
    def runs(q: str = "", outcome: str = "", issue: str = "", offset: int = 0, limit: int = Query(25, le=200),
             authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.search_runs(q, outcome or None, issue or None, offset, limit)

    @app.get("/api/prs")
    def prs(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return [{k: v for k, v in p.items() if k != "diff"} for p in svc.s.list("prs")]

    @app.get("/api/prs/{iid}")
    def pr(iid: str, response: Response, authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        p = svc.pr(iid)
        if p is None:
            raise HTTPException(404, "Not found.")
        response.headers["ETag"] = f'"{p["_version"]}"'
        return p

    @app.get("/api/handoffs")
    def handoffs(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.s.list("handoffs")

    @app.get("/api/rechecks")
    def rechecks(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.s.list("rechecks")

    @app.get("/api/merges")
    def merges(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return [{k: v for k, v in m.items() if k != "diff"} for m in svc.merges] + [{"main": svc.sync_main()}]

    @app.get("/api/budget")
    def budget(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return {"daily_budget": svc.s.setting("daily_budget"), "spent_today": svc.spent(day(svc.s.clock()))}

    @app.get("/api/digest")
    def digest(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return {"sent": svc.s.list("digests"), "this_week": svc.digest(svc.s.clock())}

    @app.post("/api/issues/{iid}/run", status_code=202)
    def rerun(iid: str, authorization: str = A, x_user: str = X):
        return guard(svc.requeue, user(authorization, x_user), iid)

    @app.post("/api/prs/{iid}/approve")
    def approve(iid: str, if_match: str = Header(default=""), authorization: str = A, x_user: str = X):
        return guard(svc.approve, user(authorization, x_user), iid, etag_version(if_match))

    @app.post("/api/prs/{iid}/merge", status_code=202)
    def merge(iid: str, if_match: str = Header(default=""), authorization: str = A, x_user: str = X):
        return guard(svc.merge, user(authorization, x_user), iid, etag_version(if_match))

    @app.post("/api/handoffs/{iid}/take")
    def take(iid: str, body: dict = Body(default={}), if_match: str = Header(default=""), authorization: str = A, x_user: str = X):
        return guard(svc.take, user(authorization, x_user), iid, str(body.get("note", ""))[:2000], etag_version(if_match))

    @app.get("/api/policy")
    def policy(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return {"active": svc.active_policy(), "versions": svc.policies(), "previews": svc.s.list("previews")}

    @app.post("/api/policy/preview")
    def preview(body: dict = Body(...), authorization: str = A, x_user: str = X):
        return guard(svc.preview_policy, user(authorization, x_user), body.get("changes") or {}, str(body.get("note", "")))

    @app.post("/api/policy/apply")
    def apply(body: dict = Body(...), authorization: str = A, x_user: str = X):
        return guard(svc.apply_policy, user(authorization, x_user), str(body.get("token", "")))

    @app.post("/api/policy/rollback")
    def rollback(body: dict = Body(...), authorization: str = A, x_user: str = X):
        return guard(svc.rollback_policy, user(authorization, x_user), body.get("version"))

    @app.get("/api/export/{name}.csv")
    def export(name: str, authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return Response(guard(svc.export, name), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="patchbay-{name}.csv"'})

    @app.post("/api/worker/run")
    def worker(authorization: str = A, x_user: str = X):
        user(authorization, x_user, "worker.run")
        svc.tick()
        return svc.jobs.run_due()

    @app.get("/api/jobs")
    def jobs(status: str = "", authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.jobs.list(status or None, limit=200)

    @app.get("/api/errors")
    def errors(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, authorization: str = A, x_user: str = X):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "Use retry or drop.")
        guard(svc.error_action, user(authorization, x_user), job_id, what)
        return svc.jobs.get(job_id)

    @app.put("/api/settings/{k}")
    def setting(k: str, body: dict = Body(...), authorization: str = A, x_user: str = X):
        who = user(authorization, x_user)
        guard(svc.update_setting, who, k, body.get("value"))
        return {"key": k, "value": svc.s.setting(k)}

    @app.get("/api/keys")
    def keys(authorization: str = A, x_user: str = X):
        user(authorization, x_user, "keys.manage")
        return svc.keys.list()

    @app.post("/api/keys", status_code=201)
    def new_key(body: dict = Body(...), authorization: str = A, x_user: str = X):
        who = user(authorization, x_user, "keys.manage")
        if body.get("user") not in svc.roles.users:
            raise HTTPException(422, "Unknown user.")
        return svc.keys.issue(body["user"], str(body.get("label", ""))[:80], actor=who)

    @app.delete("/api/keys/{key_id}")
    def revoke(key_id: str, authorization: str = A, x_user: str = X):
        guard(svc.keys.revoke, key_id, user(authorization, x_user, "keys.manage"))
        return {"revoked": key_id}

    @app.get("/api/audit")
    def audit(action: str = "", offset: int = 0, limit: int = Query(50, le=500), authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        rows = [e for e in svc.audit.entries(limit=100000) if not action or e["action"] == action]
        return {"entries": rows[offset:offset + limit], "total": len(rows), "next": offset + limit if offset + limit < len(rows) else None,
                "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return list(RECENT)

    @app.get("/api/health")
    def health():
        return {"ok": True, "schema": svc.s.schema_version(), "main": svc.sync_main(), "policy": svc.active_policy()["version"],
                "jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "integrations": svc.integrations()}

    return app


def _service():
    from .platform.logs import setup
    from .platform.store import Store
    setup()
    os.makedirs("var", exist_ok=True)
    svc = Service(store=Store(os.environ.get("PATCHBAY_DB", "var/service.db")), webhook_secret=os.environ.get("PATCHBAY_WEBHOOK_SECRET"))
    boot = os.environ.get("PATCHBAY_BOOTSTRAP_KEY")
    if boot and not svc.keys.resolve(boot):
        svc.keys.issue("ari", "bootstrap", actor="system", token=boot)
    return make_app(svc, os.environ.get("GITHUB_WEBHOOK_SECRET"), os.environ.get("PATCHBAY_TRUST_X_USER") == "1",
                    demo=os.environ.get("PATCHBAY_DEMO") == "1")


app = _service() if FastAPI and os.environ.get("PATCHBAY_SERVICE") == "1" else None
