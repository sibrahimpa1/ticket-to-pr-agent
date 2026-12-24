"""Background jobs. Enqueue with an idempotency key and the same work is never queued twice.
A worker runs due jobs; a failure is retried with exponential backoff until max_attempts, then it
is parked as dead for a person to retry or drop from the admin view. Errors that can't succeed
on retry (bad input, permission) raise Permanent and go straight to dead.

A worker claims a job with a lease and renews it while the handler runs. If the worker dies, the lease
runs out and another worker takes the job, so handlers must be safe to run twice. Only the holder of
the claim may record a result; a worker that lost its lease can't overwrite the newer one."""
import json
import logging
import threading
import traceback
import uuid

log = logging.getLogger("jobs")


class Permanent(Exception):
    """Retrying won't help."""


class Jobs:
    LEASE = 300.0  # seconds without a renewal before another worker may take the job

    def __init__(self, store, audit=None, base_delay=30.0):
        self.s, self.audit, self.base_delay, self.handlers = store, audit, base_delay, {}

    def handler(self, kind):
        def wrap(fn):
            self.handlers[kind] = fn
            return fn
        return wrap

    def enqueue(self, kind, payload, key=None, max_attempts=4, delay=0.0):
        now = self.s.clock()
        with self.s.tx():
            if key:
                row = self.s.x("SELECT id, status FROM jobs WHERE idempotency_key=?", (key,)).fetchone()
                if row:
                    return {"id": row["id"], "status": row["status"], "duplicate": True}
            cur = self.s.x("INSERT INTO jobs (kind, payload, idempotency_key, status, max_attempts, run_after, created_at) VALUES (?,?,?,?,?,?,?)",
                           (kind, json.dumps(payload), key, "queued", max_attempts, now + delay, now))
            return {"id": cur.lastrowid, "status": "queued", "duplicate": False}

    def get(self, job_id):
        r = self.s.x("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return None if r is None else self._row(r)

    def _row(self, r):
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def list(self, status=None, limit=200):
        q, a = "SELECT * FROM jobs", []
        if status:
            q, a = q + " WHERE status=?", [status]
        return [self._row(r) for r in self.s.x(q + " ORDER BY id DESC LIMIT ?", a + [limit]).fetchall()]

    def active(self, *kinds):
        """Every job of these kinds that is waiting, running or due for another try."""
        marks = ",".join("?" * len(kinds))
        return [self._row(r) for r in self.s.x(f"SELECT * FROM jobs WHERE status IN ('queued','running','retry') AND kind IN ({marks}) ORDER BY id", kinds).fetchall()]

    def counts(self):
        return {r[0]: r[1] for r in self.s.x("SELECT status, COUNT(*) FROM jobs GROUP BY status")}

    def reclaim(self):
        """Put jobs whose worker died back in line, or park them if they have used up their attempts."""
        now = self.s.clock()
        with self.s.tx():
            lost = self.s.x("SELECT id, kind, attempts, max_attempts FROM jobs WHERE status='running' AND (lease_until IS NULL OR lease_until<?)", (now,)).fetchall()
            for r in lost:
                status = "dead" if r["attempts"] >= r["max_attempts"] else "retry"
                self.s.x("UPDATE jobs SET status=?, claim=NULL, lease_until=NULL, run_after=?, last_error='the worker stopped during this job' WHERE id=?",
                         (status, now, r["id"]))
                log.warning("job reclaimed", extra={"ctx": {"job": r["id"], "kind": r["kind"], "attempt": r["attempts"], "status": status}})
                if status == "dead" and self.audit:
                    self.audit.record("system", "job.dead", f"job:{r['id']}", {"kind": r["kind"], "error": "the worker stopped during this job"})
        return len(lost)

    def _claim(self, job_id=None):
        now = self.s.clock()
        only, args = ("AND id=?", (now, job_id)) if job_id else ("", (now,))
        with self.s.tx():
            r = self.s.x(f"SELECT * FROM jobs WHERE status IN ('queued','retry') AND run_after<=? {only} ORDER BY run_after, id LIMIT 1", args).fetchone()
            if not r:
                return None
            claim = uuid.uuid4().hex
            self.s.x("UPDATE jobs SET status='running', attempts=attempts+1, claim=?, lease_until=? WHERE id=?", (claim, now + self.LEASE, r["id"]))
        job = self._row(r)
        return dict(job, attempts=job["attempts"] + 1, claim=claim)

    def run_due(self, limit=100, stop=None):
        """Run every job that is due now. Returns what happened, for logs and tests. stop: asked between
        jobs, so a shutdown finishes the job in hand and leaves the rest queued."""
        done = []
        self.reclaim()
        for _ in range(limit):
            if stop and stop():
                break
            job = self._claim()
            if not job:
                break
            done.append(self._run(job))
        return done

    def run_now(self, job_id):
        """Run this one job without waiting for the worker. If it fails, the worker takes it from there."""
        job = self._claim(job_id)
        return self._run(job) if job else None

    def _renew(self, job, finished):
        while not finished.wait(self.LEASE / 3):
            self.s.x("UPDATE jobs SET lease_until=? WHERE id=? AND claim=?", (self.s.clock() + self.LEASE, job["id"], job["claim"]))

    def _finish(self, job, sql, args):
        cur = self.s.x(f"UPDATE jobs SET {sql}, claim=NULL, lease_until=NULL WHERE id=? AND claim=?", (*args, job["id"], job["claim"]))
        if cur.rowcount == 0:
            log.warning("job result ignored: the lease was lost", extra={"ctx": {"job": job["id"], "kind": job["kind"]}})
        return cur.rowcount == 1

    def _run(self, job):
        fn = self.handlers.get(job["kind"])
        finished = threading.Event()
        threading.Thread(target=self._renew, args=(job, finished), daemon=True).start()
        try:
            if fn is None:
                raise Permanent(f"no handler for {job['kind']}")
            result = fn(job["payload"], job)
            if not self._finish(job, "status='done', result=?, last_error=NULL, finished_at=?", (json.dumps(result), self.s.clock())):
                return {"id": job["id"], "status": "lost"}
            log.info("job done", extra={"ctx": {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"]}})
            return {"id": job["id"], "status": "done"}
        except Exception as e:  # noqa: BLE001 - every failure is recorded on the job
            permanent = isinstance(e, Permanent) or job["attempts"] >= job["max_attempts"]
            status = "dead" if permanent else "retry"
            delay = self.base_delay * (2 ** (job["attempts"] - 1))
            held = self._finish(job, "status=?, last_error=?, run_after=?", (status, f"{type(e).__name__}: {e}", self.s.clock() + delay))
            log.warning("job failed", extra={"ctx": {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"], "status": status, "error": str(e)}})
            if held and status == "dead" and self.audit:
                self.audit.record("system", "job.dead", f"job:{job['id']}", {"kind": job["kind"], "error": str(e)})
            if not isinstance(e, (Permanent, ConnectionError, TimeoutError, RuntimeError, ValueError, KeyError)):
                log.error("unexpected error", extra={"ctx": {"job": job["id"], "trace": traceback.format_exc()[-1500:]}})
            return {"id": job["id"], "status": status, "error": str(e)}
        finally:
            finished.set()

    def retry(self, job_id, actor="system"):
        cur = self.s.x("UPDATE jobs SET status='queued', run_after=?, attempts=0 WHERE id=? AND status='dead'", (self.s.clock(), job_id))
        if cur.rowcount == 0:
            raise KeyError(job_id)
        if self.audit:
            self.audit.record(actor, "job.retry", f"job:{job_id}")

    def drop(self, job_id, actor="system"):
        cur = self.s.x("UPDATE jobs SET status='dropped', finished_at=? WHERE id=? AND status IN ('dead','queued','retry')", (self.s.clock(), job_id))
        if cur.rowcount == 0:
            raise KeyError(job_id)
        if self.audit:
            self.audit.record(actor, "job.drop", f"job:{job_id}")
