"""The service API (FastAPI). X-User stands in for your SSO.

    pip install "fastapi<0.130" "uvicorn<0.40"
    PATCHBAY_SERVICE=1 PATCHBAY_DB=var/service.db uvicorn ticketpilot.api:app --port 8000

    POST /api/webhooks/github {issue, label, delivery}   GitHub: an issue was labelled (signed with GITHUB_WEBHOOK_SECRET)
    GET  /api/board, /api/runs, /api/prs, /api/handoffs, /api/rechecks, /api/budget
    POST /api/issues/{id}/run                    tech lead or developer: run the agent again
    POST /api/prs/{id}/approve                   tech lead or developer; only a PR that passed its acceptance test
    POST /api/prs/{id}/merge                     tech lead; only a PR checked against the current main
    POST /api/handoffs/{id}/take {note}          tech lead or developer
    GET  /api/jobs, /api/errors, /api/audit, /api/logs, /api/health
    POST /api/errors/{job}/retry|drop, PUT /api/settings/{key}, POST /api/worker/run
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os

try:
    from fastapi import Body, FastAPI, Header, HTTPException, Request
except ImportError:  # pragma: no cover
    FastAPI = None

from .platform.auth import Forbidden
from .service import Service, day


def make_app(svc, secret=None):
    from .platform.logs import RECENT

    app = FastAPI(title="Patchbay", version="2.0")

    def guard(fn, *a):
        try:
            return fn(*a)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except (KeyError, TypeError):
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(409, str(e))

    def read(who):
        guard(svc.roles.require, who, "read")

    @app.post("/api/webhooks/github", status_code=202)
    async def webhook(request: Request, x_hub_signature_256: str = Header(default="")):
        raw = await request.body()
        if secret:
            want = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(want, x_hub_signature_256):
                raise HTTPException(401, "Bad signature.")
        body = json.loads(raw or b"{}")
        return guard(svc.issue_labelled, body.get("issue"), body.get("label"), body.get("delivery"), body.get("by", "dana"))

    @app.get("/api/board")
    def board(x_user: str = Header(...)):
        read(x_user)
        return svc.board()

    @app.get("/api/runs")
    def runs(x_user: str = Header(...)):
        read(x_user)
        return [{k: v for k, v in r.items() if k != "diff"} for r in svc.s.list("runs")]

    @app.get("/api/prs")
    def prs(x_user: str = Header(...)):
        read(x_user)
        return svc.s.list("prs")

    @app.get("/api/handoffs")
    def handoffs(x_user: str = Header(...)):
        read(x_user)
        return svc.s.list("handoffs")

    @app.get("/api/rechecks")
    def rechecks(x_user: str = Header(...)):
        read(x_user)
        return svc.s.list("rechecks")

    @app.get("/api/budget")
    def budget(x_user: str = Header(...)):
        read(x_user)
        return {"daily_budget": svc.s.setting("daily_budget"), "spent_today": svc.spent(day(svc.s.clock()))}

    @app.post("/api/issues/{iid}/run", status_code=202)
    def rerun(iid: str, x_user: str = Header(...)):
        if iid not in svc.issues:
            raise HTTPException(404, "Not found.")
        return guard(svc.requeue, x_user, iid)

    @app.post("/api/prs/{iid}/approve")
    def approve(iid: str, x_user: str = Header(...)):
        return guard(svc.approve, x_user, iid)

    @app.post("/api/prs/{iid}/merge", status_code=202)
    def merge(iid: str, x_user: str = Header(...)):
        return guard(svc.merge, x_user, iid)

    @app.post("/api/handoffs/{iid}/take")
    def take(iid: str, body: dict = Body(default={}), x_user: str = Header(...)):
        return guard(svc.take, x_user, iid, body.get("note", ""))

    @app.post("/api/worker/run")
    def worker(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.run_due()

    @app.get("/api/jobs")
    def jobs(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.list(limit=200)

    @app.get("/api/errors")
    def errors(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, x_user: str = Header(...)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "Use retry or drop.")
        guard(svc.error_action, x_user, job_id, what)
        return svc.jobs.get(job_id)

    @app.put("/api/settings/{k}")
    def setting(k: str, body: dict = Body(...), x_user: str = Header(...)):
        guard(svc.update_setting, x_user, k, body.get("value"))
        return {"key": k, "value": svc.s.setting(k)}

    @app.get("/api/audit")
    def audit(x_user: str = Header(...)):
        read(x_user)
        return {"entries": svc.audit.entries(limit=200), "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(x_user: str = Header(...)):
        read(x_user)
        return list(RECENT)

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "integrations": svc.integrations()}

    return app


def _service():
    from .platform.logs import setup
    from .platform.store import Store
    setup()
    os.makedirs("var", exist_ok=True)
    return make_app(Service(store=Store(os.environ.get("PATCHBAY_DB", "var/service.db"))), os.environ.get("GITHUB_WEBHOOK_SECRET"))


app = _service() if FastAPI and os.environ.get("PATCHBAY_SERVICE") == "1" else None
