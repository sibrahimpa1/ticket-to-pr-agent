"""The service API (FastAPI).

    pip install "fastapi<0.130" "uvicorn<0.40"
    PATCHBAY_SERVICE=1 PATCHBAY_DB=var/service.db PATCHBAY_BOOTSTRAP_KEY=pb_... uvicorn ticketpilot.api:app --port 8000

Every call except the page, the GitHub webhook, /api/live and /api/health needs `Authorization: Bearer pb_...`. A key
belongs to a user and carries that user's role. Keys are stored hashed and rate limited per key
(`rate_per_minute`, 429 with Retry-After). `X-User` is accepted only when PATCHBAY_TRUST_X_USER=1, for
local development behind your own SSO proxy.

    POST /api/webhooks/github                    GitHub `issues` events (X-Hub-Signature-256, X-GitHub-Delivery)
    GET  /api/board, /api/issues, /api/triage, /api/runs?q=&outcome=&issue=&offset=&limit=
    GET  /api/prs, /api/prs/{id} (ETag), /api/handoffs, /api/rechecks, /api/merges, /api/budget, /api/digest
    POST /api/issues/{id}/run                    tech lead or developer: run the agent again
    POST /api/prs/{id}/approve                   tech lead or developer; If-Match; only a PR that passed its acceptance test
    DELETE /api/prs/{id}/approve                 take your own approval back
    POST /api/prs/{id}/changes {comments}        tech lead or developer; [{file, line, side?, case?, call?, text}] go to the agent as one round
    POST /api/prs/{id}/comments/{n}/resolve      tech lead or developer
    GET  /api/queue, POST /api/queue {issue}, PUT /api/queue {order}, POST /api/queue/run    changes: tech lead
    POST /api/prs/{id}/merge                     tech lead; If-Match; only a PR checked against the current main
    POST /api/handoffs/{id}/take {note}          tech lead or developer; If-Match
    GET  /api/policy, POST /api/policy/preview {changes, note}, POST /api/policy/apply {token}, POST /api/policy/rollback {version}
    GET  /api/export/{runs|prs|handoffs|triage|audit}.csv
    GET  /api/jobs, /api/errors, /api/audit?action=&offset=&limit=, /api/logs, /api/keys, /api/status
    GET  /, /api/state                           the page, and everything it shows in one call
    GET  /api/live, /api/health                  no key: the process is up; the database, main and the audit chain are sound
    POST /api/errors/{job}/retry|drop, PUT /api/settings/{key}, POST /api/keys {user, label}, DELETE /api/keys/{id}, POST /api/worker/run
"""
from __future__ import annotations

import json
import logging
import os
import sys

try:
    from fastapi import Body, FastAPI, Header, HTTPException, Query, Request, Response
except ImportError:  # pragma: no cover
    FastAPI = None

from . import sandbox, site, state
from .platform import webhooks
from .platform.auth import Forbidden
from .platform.ratelimit import RateLimiter
from .platform.store import Conflict
from .service import ENV, Service, day

log = logging.getLogger("ticketpilot")


MAX_BODY = 1_000_000  # GitHub's issues events are far smaller
HEADERS = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer"),
           (b"cache-control", b"no-store"), (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")]


class Shell:
    """Around every request: a body limit that holds without a Content-Length, and the security headers."""

    def __init__(self, app, limit=MAX_BODY):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        chunks, size = [], 0
        declared = dict(scope["headers"]).get(b"content-length", b"0")
        too_big = not declared.isdigit() or int(declared) > self.limit
        while not too_big:  # read the body first, so no handler sees part of one
            m = await receive()
            if m["type"] != "http.request":
                return None
            chunks.append(m.get("body", b""))
            size += len(chunks[-1])
            too_big = size > self.limit
            if not m.get("more_body"):
                break

        async def shielded(m):
            if m["type"] == "http.response.start":
                have = {k.lower() for k, _ in m["headers"]}
                m = dict(m, headers=[*m["headers"], *[h for h in HEADERS if h[0] not in have]])
            await send(m)
        if too_big:
            await shielded({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json")]})
            return await send({"type": "http.response.body", "body": b'{"detail":"The body is too large."}'})
        sent = []

        async def replay():
            if sent:
                return await receive()
            sent.append(1)
            return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
        return await self.app(scope, replay, shielded)


def make_app(svc, secret=None, trust_x_user=False, demo=False):
    """secret: the GitHub webhook secret. Without one, deliveries are refused unless demo=True."""
    from .platform.logs import RECENT

    app = FastAPI(title="Patchbay", version="4.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Shell)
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
        return guard(svc.github_event, x_github_event, body, x_github_delivery[:100])

    @app.get("/api/board")
    def board(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.board()

    @app.get("/api/issues")
    def issues(status: str = "", q: str = "", offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=200), authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        ql = q.lower()
        return svc.s.page("issues", status or None, lambda i: not ql or ql in (i["title"] + " " + i.get("body", "")).lower(), offset, limit, newest_first=False)

    @app.get("/api/triage")
    def triage(decision: str = "", authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return svc.s.list("triage", decision or None)

    @app.get("/api/runs")
    def runs(q: str = "", outcome: str = "", issue: str = "", offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=200),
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

    @app.delete("/api/prs/{iid}/approve")
    def withdraw(iid: str, if_match: str = Header(default=""), authorization: str = A, x_user: str = X):
        return guard(svc.withdraw, user(authorization, x_user), iid, etag_version(if_match))

    @app.post("/api/prs/{iid}/changes", status_code=202)
    def changes(iid: str, body: dict = Body(...), if_match: str = Header(default=""), authorization: str = A, x_user: str = X):
        return guard(svc.request_changes, user(authorization, x_user), iid, body.get("comments"), etag_version(if_match))

    @app.post("/api/prs/{iid}/comments/{cid}/resolve")
    def resolve(iid: str, cid: str, if_match: str = Header(default=""), authorization: str = A, x_user: str = X):
        return guard(svc.resolve_comment, user(authorization, x_user), iid, cid, etag_version(if_match))

    @app.get("/api/queue")
    def queue(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return {"queue": svc.queue(), "running": svc.landing(), "batches": svc.s.list("batches", limit=50)}

    @app.post("/api/queue", status_code=201)
    def queue_add(body: dict = Body(...), if_match: str = Header(default=""), authorization: str = A, x_user: str = X):
        return guard(svc.queue_add, user(authorization, x_user), str(body.get("issue", "")), etag_version(if_match))

    @app.put("/api/queue")
    def queue_order(body: dict = Body(...), authorization: str = A, x_user: str = X):
        return guard(svc.queue_order, user(authorization, x_user), body.get("order"))

    @app.post("/api/queue/run", status_code=202)
    def queue_run(authorization: str = A, x_user: str = X):
        return guard(svc.queue_run, user(authorization, x_user))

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
    def audit(action: str = "", offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500), authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        rows = [e for e in svc.audit.entries(limit=100000) if not action or e["action"] == action]
        return {"entries": rows[offset:offset + limit], "total": len(rows), "next": offset + limit if offset + limit < len(rows) else None,
                "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return list(RECENT)

    @app.get("/api/state")
    def whole(authorization: str = A, x_user: str = X):
        me = user(authorization, x_user)
        return state.view(svc, me, limit=500)

    @app.get("/")
    def index():
        """The page. It holds no data: it asks for an API key and calls the endpoints below."""
        html = site.page()
        csp = html.split('Content-Security-Policy" content="', 1)[1].split('"', 1)[0]
        return Response(html, media_type="text/html", headers={"Content-Security-Policy": csp + "; frame-ancestors 'none'"})

    @app.get("/api/live")
    def live():
        return {"ok": True}

    @app.get("/api/health")
    def health(response: Response):
        """Ready to serve: the database answers, main can be rebuilt and the audit chain holds. No key needed,
        so it names no integration, job or user."""
        try:
            chain = svc.audit.verify()
            body = {"ok": chain["ok"], "schema": svc.s.schema_version(), "main": svc.sync_main(), "policy": svc.active_policy()["version"], "audit": chain}
        except Exception:  # noqa: BLE001
            log.exception("health check failed")
            body = {"ok": False}
        response.status_code = 200 if body["ok"] else 503
        return body

    @app.get("/api/status")
    def status(authorization: str = A, x_user: str = X):
        user(authorization, x_user)
        return {"jobs": svc.jobs.counts(), "integrations": svc.integrations(), "sandbox": sandbox.level()}

    return app


def _service():
    from .platform.adapters import from_env
    from .platform.logs import setup
    from .platform.store import Store
    setup(stream=sys.stdout)
    demo = os.environ.get("PATCHBAY_DEMO") == "1"
    svc = Service(store=Store(os.environ.get("PATCHBAY_DB", "var/service.db")), adapters=from_env(ENV),
                  webhook_secret=os.environ.get("PATCHBAY_WEBHOOK_SECRET"))
    boot = os.environ.get("PATCHBAY_BOOTSTRAP_KEY")
    if boot and not svc.keys.resolve(boot):
        svc.keys.issue("ari", "bootstrap", actor="system", token=boot)
    return make_app(svc, os.environ.get("GITHUB_WEBHOOK_SECRET"), os.environ.get("PATCHBAY_TRUST_X_USER") == "1", demo=demo)


app = _service() if FastAPI and os.environ.get("PATCHBAY_SERVICE") == "1" else None
