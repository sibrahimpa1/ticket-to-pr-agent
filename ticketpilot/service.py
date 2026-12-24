"""The service around the agent: issues picked up from a GitHub webhook, agent runs, draft pull
requests, hidden acceptance tests, review, merge and re-checks on the new main, as background jobs
with roles, a daily model budget and a hash-chained audit log.

- A GitHub webhook says an issue got the `agent-ok` label. The delivery id is the idempotency key,
  so a redelivered webhook never starts a second run.
- Each run is a job. Before it starts, the day's model spend is checked against the daily budget;
  a run that would go over it waits for the next morning instead of failing.
- A green run opens a draft PR through its own job. The branch name is the key, so a GitHub timeout
  retries without a second PR. The hidden acceptance test then runs against the PR; a PR that fails
  it is labelled, commented and handed to a person before anyone reviews it.
- A developer approves; only the tech lead merges, and only a PR that was checked against the
  current main. The agent can never merge.
- After every merge, each open PR that touches the same files is re-checked on the new main: the
  diff must apply cleanly, the tests and the acceptance test must still pass. A PR that no longer
  applies is re-run by the agent on the new main.
- Runs that end without a PR are handed to the tech lead with the reason, and a person takes them.

Round 2 adds:
- Pre-flight triage before any spend: an issue that can only be done on a protected or denied path,
  or that is too large, goes to a person at once; one with no expected result gets a question on the
  issue and waits for the reporter's edit. Runs are budgeted on a per-issue estimate from past runs.
- Main is a journal of merges in the database, replayed on start, so a restart keeps main, PR bases and
  re-checks. A test runner that can't run is retried as a job and never counted against the agent.
- The policy is versioned. A change is previewed in the policy lab (every sample session replayed
  under it) and applied with the preview's token by the tech lead; rollback makes a new version.
- Signed outgoing webhooks, a weekly digest, settings with ranges, If-Match on review actions.
"""
from __future__ import annotations

import calendar
import sys
import hashlib
import json
import logging
import math
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path

from . import diffs, evidence, lab, mergequeue, review
from .agent import ReplayModel, run_ticket
from .platform import webhooks
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.keys import ApiKeys
from .platform.outbound import check_url
from .platform.store import Conflict, Store
from .policy import Policy
from .scorecard import ROOT, acceptance_file, copy_acceptance, run_acceptance, verdict
from .triage import triage
from .workspace import Workspace, copy_repo, run_tests

log = logging.getLogger("ticketpilot")

USERS = {"dana": {"name": "Dana Whitfield", "role": "Tech lead"}, "kofi": {"name": "Kofi Mensah", "role": "Developer"},
         "noor": {"name": "Noor Haddad", "role": "Developer"},
         "lena": {"name": "Lena Vogt", "role": "Engineering manager"}, "ari": {"name": "Ari Cohen", "role": "Admin"}}
PERMISSIONS = {
    "issue.queue": ["Tech lead", "Developer"], "pr.approve": ["Tech lead", "Developer"], "pr.merge": ["Tech lead"], "pr.review": ["Tech lead", "Developer"],
    "handoff.take": ["Tech lead", "Developer"], "budget.set": ["Engineering manager", "Admin"],
    "errors.manage": ["Admin"], "settings.edit": ["Admin"], "worker.run": ["Admin"], "keys.manage": ["Admin"],
    "policy.preview": ["Tech lead", "Admin"], "policy.apply": ["Tech lead"],
    "read": ["Tech lead", "Developer", "Engineering manager", "Admin"],
}
DEFAULT_SETTINGS = {"daily_budget": 0.40, "run_estimate": 0.10, "run_hour": 7, "alert_channel": "#eng-agent",
                    "label": "agent-ok", "issue_prefix": "SC", "webhook_url": "", "rate_per_minute": 120,
                    "digest_weekday": 0, "digest_hour": 8}
# type, lowest, highest (None for text)
SETTING_RANGES = {"daily_budget": (float, 0.0, 50.0), "run_estimate": (float, 0.01, 5.0), "run_hour": (int, 0, 23),
                  "alert_channel": (str, None, None), "label": (str, None, None), "issue_prefix": (str, None, None),
                  "webhook_url": (str, None, None), "rate_per_minute": (int, 10, 6000), "digest_weekday": (int, 0, 6),
                  "digest_hour": (int, 0, 23)}
ENV = {"GitHub": ["GITHUB_TOKEN", "GITHUB_WEBHOOK_SECRET", "TARGET_REPO"], "Claude": ["ANTHROPIC_API_KEY"],
       "Slack": ["SLACK_WEBHOOK_URL"], "Webhook": ["PATCHBAY_WEBHOOK_SECRET"]}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
T0 = calendar.timegm((2026, 12, 7, 8, 0, 0))  # Mon 7 Dec 2026, 08:00 UTC


def at(d, h, m=0):
    return calendar.timegm((2026, 12, d, h, m, 0))


def fmt(ts):
    t = time.gmtime(ts)
    return f"{time.strftime('%a', t)} {t.tm_mday} {time.strftime('%b', t)} {t.tm_hour:02d}:{t.tm_min:02d}"


def day(ts):
    t = time.gmtime(ts)
    return f"{t.tm_year}-{t.tm_mon:02d}-{t.tm_mday:02d}"


def week(ts):
    t = time.gmtime(ts)
    y, w, _ = __import__("datetime").date(t.tm_year, t.tm_mon, t.tm_mday).isocalendar()
    return f"{y}-W{w:02d}"


def check_setting(key, value):
    """The value, converted to its type, or ValueError naming the allowed range."""
    if key not in SETTING_RANGES:
        raise KeyError(key)
    kind, lo, hi = SETTING_RANGES[key]
    if kind is str:
        if not isinstance(value, str):
            raise ValueError(f"{key} must be text")
        if len(value) > 500:
            raise ValueError(f"{key} is too long")
        if key == "webhook_url" and value.strip():
            check_url(value.strip())
        if key in ("label", "issue_prefix", "alert_channel") and not value.strip():
            raise ValueError(f"{key} can't be empty")
        if key == "issue_prefix" and not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,15}", value.strip()):
            raise ValueError("issue_prefix must be up to 16 letters and digits, a letter first")  # it goes into branch and file names
        return value.strip()
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or (kind is int and value != int(value)):
        raise ValueError(f"{key} must be a {'whole number' if kind is int else 'number'} between {lo} and {hi}")
    value = kind(value)
    if not lo <= value <= hi:
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return value


def branch(issue):
    return "agent/" + issue.lower()


def text_digest(issue):
    """What triage read. A run starts only while the issue still says this."""
    return hashlib.sha256(f"{issue.get('title', '')}\0{issue.get('body', '')}".encode()).hexdigest()[:16]


def tree_sha(root):
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts:
            h.update(str(p.relative_to(root)).encode() + b"\0" + p.read_bytes())
    return h.hexdigest()[:7]


def plain(record):
    """A record without the store's own fields."""
    return {k: v for k, v in record.items() if not k.startswith("_")}


class Service:
    def __init__(self, store=None, adapters=None, root: Path = ROOT, webhook_secret=None):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=300)
        self.roles = Roles(USERS, PERMISSIONS)
        self.keys = ApiKeys(self.s, self.audit)
        self.root = Path(root)
        self.adapters = adapters or {k: Mock(k) for k in ENV}
        self.adapters.setdefault("Webhook", Mock("Webhook"))
        # the built-in secret is public, so it only ever signs posts to the mock
        self.webhook_secret = webhook_secret or ("demo-webhook-secret" if isinstance(self.adapters["Webhook"], Mock) else None)
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        self.rules = json.loads((self.root / "review.json").read_text())
        self.seeded = json.loads((self.root / "issues" / "issues.json").read_text())
        for i in self.seeded:  # the seeded issues exist in the tracker; labelling them starts the work
            if self.s.get("issues", i["id"]) is None:
                self.s.put("issues", i["id"], dict(i, source="seed"), status="open")
        if not self.s.list("policies"):
            self.s.put("policies", "v1", {"version": 1, "policy": json.loads((self.root / "policy.json").read_text()),
                                          "by": "repo", "note": "policy.json", "at": fmt(self.s.clock())}, status="active")
        self._baseline = {}
        self._main_lock = threading.RLock()  # API requests share this copy of main
        self.main = Path(tempfile.mkdtemp(prefix="ticketpilot-main-"))
        self._rebuild_main()
        for kind, fn in {"agent.run": self._run, "pr.open": self._open, "acceptance.run": self._acceptance, "pr.merge": self._merge,
                         "pr.recheck": self._recheck, "queue.run": self._queue, "digest.weekly": self._digest, "webhook.send": self._send_webhook}.items():
            self.jobs.handler(kind)(lambda p, j, fn=fn: fn(dict(p, _job=j["id"])))
        self.jobs.handler("github.call")(lambda p, j: self.adapters["GitHub"].call(p["op"], **p["args"]))
        self.jobs.handler("notify")(lambda p, j: self.adapters["Slack"].call(
            "send", channel=self.s.setting("alert_channel"), text=p["text"]))

    @property
    def issues(self):
        return {i["id"]: i for i in self.s.list("issues")}

    @property
    def policy(self):
        return lab._policy(self.active_policy()["policy"])

    def active_policy(self):
        return self.s.list("policies", "active")[-1]

    @property
    def merges(self):
        return [m for m in sorted(self.s.list("merges"), key=lambda m: m["seq"])]

    def _rebuild_main(self):
        """Main = the sample repo plus every merged diff, in order. Each step is checked against the
        main hash recorded when it merged, so a journal that no longer replays cleanly is refused."""
        with self._main_lock:
            merges = self.merges
            shutil.rmtree(self.main, ignore_errors=True)
            copy_repo(self.root / "sample_repo", self.main)
            for m in merges:
                try:
                    ok = self.main_sha() == m["from"]
                    if ok:
                        diffs.apply(self.main, m["diff"])
                    ok = ok and self.main_sha() == m["to"]
                except ValueError:
                    ok = False
                if not ok:
                    raise RuntimeError(f"main can't be rebuilt: merge {m['seq']} ({m['issue']}) does not replay to {m['to']}")
            self._applied = len(merges)
            if merges:
                log.info("main rebuilt", extra={"ctx": {"merges": len(merges), "main": self.main_sha()}})

    def sync_main(self):
        """The API and the worker are separate processes sharing one database. Before main is used,
        catch up with merges another process recorded."""
        with self._main_lock:
            n = self.s.x("SELECT COUNT(*) FROM records WHERE collection='merges'").fetchone()[0]
            if n != self._applied:
                self._rebuild_main()
            return self.main_sha()

    def close(self):
        shutil.rmtree(self.main, ignore_errors=True)

    # ---------------------------------------------------------------- helpers
    def _require(self, user, perm):
        try:
            return self.roles.require(user, perm)
        except Forbidden as e:
            self.audit.record(user, "refused", perm, {"why": str(e)}, USERS.get(user, {}).get("role"))
            raise

    def _refuse(self, user, perm, why):
        self.audit.record(user, "refused", perm, {"why": why}, USERS[user]["role"])
        raise Forbidden(why)

    def notify(self, text, key):
        self.jobs.enqueue("notify", {"text": text}, key=key)

    def github(self, op, key, ticket, **args):
        """Tell GitHub what was decided here, as soon as that is saved. When GitHub is down the job tries again
        later and the decision stands."""
        job = self.jobs.enqueue("github.call", {"issue": ticket, "op": op, "args": args}, key=f"gh:{op}:{key}")
        if not job["duplicate"]:
            self.s.after(lambda: self.jobs.run_now(job["id"]))

    def busy(self, *kinds):
        """The issues with a job of these kinds under way."""
        return {j["payload"]["issue"] for j in self.jobs.active(*kinds)}

    def main_sha(self):
        return tree_sha(self.main)

    def spent(self, on_day):
        return round(sum(r["cost"] for r in self.s.list("runs", limit=100000) if r["day"] == on_day), 4)

    def reserved(self, on_day, but=None):
        """Budget held by runs that have started and not finished, so two workers can't both take the last of it."""
        return round(sum(r["amount"] for r in self.s.list("reservations", "held") if r["day"] == on_day and r["job"] != but), 4)

    def pr(self, issue):
        return self.s.get("prs", issue)

    def _save_pr(self, pr, status=None):
        """Save, unless someone else saved this PR since it was read (Conflict)."""
        pr["_version"] = self.s.put("prs", pr["issue"], plain(pr), status=status or pr["status"], expect_version=pr.get("_version"))
        pr["_status"] = status or pr["status"]

    # ---------------------------------------------------------------- intake
    def github_event(self, event, payload, delivery):
        """A GitHub `issues` delivery: labeled starts intake, edited re-triages an issue that waits for
        information. The delivery id is recorded, so a redelivery is a no-op."""
        with self.s.tx():  # all of it or nothing, so a delivery that failed can be sent again
            return self._github_event(event, payload, delivery)

    def _github_event(self, event, payload, delivery):
        if event != "issues" or not isinstance(payload, dict) or "issue" not in payload:
            return {"ignored": True, "why": "only issues events are handled"}
        if not delivery:
            raise ValueError("X-GitHub-Delivery is missing")
        if self.s.get("deliveries", delivery):
            log.info("webhook redelivered", extra={"ctx": {"delivery": delivery}})
            return {"duplicate": True}
        gi = payload["issue"]
        number = gi.get("number") if isinstance(gi, dict) else None
        if isinstance(number, bool) or not isinstance(number, int) or not 0 < number < 10 ** 9:
            raise ValueError("issue.number must be a positive whole number")
        title, body = gi.get("title") or "", gi.get("body") or ""
        if not isinstance(title, str) or not isinstance(body, str) or not isinstance(gi.get("labels") or [], list):
            raise ValueError("issue.title and issue.body must be text, issue.labels a list")
        iid = f"{self.s.setting('issue_prefix')}-{number}"
        labels = sorted({str(lb.get("name") if isinstance(lb, dict) else lb)[:80] for lb in (gi.get("labels") or [])[:50]})
        # a GitHub login is not a Patchbay user, even when the names match
        def part(name, field):
            return payload[name].get(field) if isinstance(payload.get(name), dict) else None
        who = "github:" + str(part("sender", "login") or "unknown")[:60]
        old = self.s.get("issues", iid)
        rec = dict(plain(old or {}), id=iid, title=title[:300],
                   body=body[:20000], labels=labels, number=number)
        rec.setdefault("source", "github")
        self.s.put("issues", iid, rec, status=(old or {}).get("_status", "open"))
        self.s.put("deliveries", delivery, {"event": event, "action": payload.get("action"), "issue": iid, "at": fmt(self.s.clock())})
        action = payload.get("action")
        if action == "labeled":
            return self.issue_labelled(iid, part("label", "name"), delivery, by=who)
        if action == "edited" and (old or {}).get("_status") == "needs_info":
            self.audit.record(who, "issue.edited", iid, {"delivery": delivery})
            return self._intake(iid, delivery, who)
        return {"ignored": True, "why": f"issues.{action} needs no action"}

    def issue_labelled(self, issue, label, delivery, by="dana"):
        """An issue got a label. Only the agent label starts intake; the delivery id makes a redelivery a no-op."""
        if label != self.s.setting("label"):
            return {"ignored": True}
        if issue not in self.issues:
            raise KeyError(issue)
        if self.s.get("intake", delivery):
            log.info("webhook redelivered", extra={"ctx": {"issue": issue, "delivery": delivery}})
            return {"duplicate": True}
        self.audit.record(by, "issue.labelled", issue, {"label": label, "delivery": delivery}, USERS.get(by, {}).get("role"))
        if self.pr(issue) or issue in self.busy("agent.run", "pr.open"):  # the label was taken off and put back
            return {"ignored": True, "why": f"{issue} has a run or a pull request already"}
        return self._intake(issue, delivery, by)

    def history(self):
        """Past runs with their issue's labels, for cost estimates."""
        iss = self.issues
        return [dict(cost=r["cost"], labels=iss.get(r["issue"], {}).get("labels", [])) for r in self.s.list("runs", limit=100000) if r["mode"] == "new"]

    def _intake(self, issue, delivery, by):
        i = self.issues[issue]
        t = triage(i, self.policy, self.history(), float(self.s.setting("run_estimate")))
        t["at"], t["policy"], t["text"] = fmt(self.s.clock()), self.active_policy()["version"], text_digest(i)
        self.s.put("intake", delivery, {"issue": issue, "decision": t["decision"]})
        self.s.put("triage", issue, t, status=t["decision"])
        self.audit.record("triage", "issue.triaged", issue, {"decision": t["decision"], "rule": t["rule"], "estimate": t["estimate"]})
        rec = plain(i)
        if t["decision"] == "run":
            self.s.put("issues", issue, rec, status="queued")
            return self.jobs.enqueue("agent.run", {"issue": issue, "mode": "new", "by": by, "estimate": t["estimate"]},
                                     key=f"run:{issue}:{delivery}")
        if t["decision"] == "clarify":
            self.s.put("issues", issue, rec, status="needs_info")
            self.github("comment", delivery, issue, issue=issue, body=f"Before the agent picks this up: {t['needs']}")
            self.github("label", delivery, issue, issue=issue, add="needs-info")
            self.emit("issue.needs_info", {"issue": issue, "question": t["needs"]}, ref=f"{issue}:{delivery}")
            return {"needs_info": True, "question": t["needs"]}
        self.s.put("issues", issue, rec, status="handed_off")
        self.github("comment", delivery, issue, issue=issue, body=f"Not for the agent: {t['reason']}. Assigned to {USERS['dana']['name']}.")
        self._handoff(issue, "triage", f"before any run: {t['reason']}", f"triage:{delivery}", rule=t["rule"], saved=t["estimate"])
        return {"handed_off": True, "rule": t["rule"], "saved": t["estimate"]}

    def requeue(self, user, issue):
        """Run the agent again on an issue by hand (for example after a hand-off was fixed)."""
        self._require(user, "issue.queue")
        if issue not in self.issues:
            raise KeyError(issue)
        with self.s.tx():
            pr, on = self.pr(issue), next((j for j in self.jobs.active("agent.run") if j["payload"]["issue"] == issue), None)
            if on:  # a second click, or a colleague was faster
                return {"id": on["id"], "status": on["status"], "duplicate": True}
            if pr and pr["status"] != "needs_changes":
                self._refuse(user, "issue.queue", f"{issue} is merged" if pr["status"] == "merged" else f"{issue} has an open pull request: send comments back instead")
            return self.jobs.enqueue("agent.run", {"issue": issue, "mode": "new", "by": user}, key=f"run:{issue}:manual:{self.s.clock()}")

    # ---------------------------------------------------------------- jobs
    def _run(self, p):
        issue, now, job = p["issue"], self.s.clock(), p["_job"]
        done = next((r for r in self.s.list("runs", limit=100000) if r.get("job") == job), None)
        if done:  # the worker stopped after saving this run: don't pay for it twice
            self._after_run(done)
            return {"outcome": done["outcome"], "cost": done["cost"]}
        tri = self.s.get("triage", issue)
        if p["mode"] == "new" and tri and tri.get("text") and tri["text"] != text_digest(self.issues[issue]):
            self.audit.record("triage", "issue.changed", issue, {"why": "the text changed after triage: decided again before the run"})
            r = self._intake(issue, f"{tri['text']}:{text_digest(self.issues[issue])}", "triage")
            return {"triaged_again": True, "queued": r.get("status") == "queued"}
        budget, est = float(self.s.setting("daily_budget")), float(p.get("estimate") or self.s.setting("run_estimate"))
        with self.s.tx():
            today = round(self.spent(day(now)) + self.reserved(day(now), but=job), 4)
            fits = today + est <= budget + 1e-9
            if fits:
                self.s.put("reservations", f"job-{job}", {"job": job, "issue": issue, "day": day(now), "amount": est}, status="held")
        if not fits:
            t = time.gmtime(now)
            nxt = calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, int(self.s.setting("run_hour")), 0, 0)) + 86400
            again = {k: v for k, v in p.items() if k != "_job"}
            self.jobs.enqueue("agent.run", dict(again, deferred=True), key=f"run:{issue}:{p['mode']}:after:{day(nxt)}", delay=nxt - now)
            self.audit.record("budget", "run.deferred", issue, {"spent": today, "budget": budget, "until": fmt(nxt)})
            log.info("run deferred", extra={"ctx": {"issue": issue, "spent": today, "budget": budget}})
            return {"deferred": fmt(nxt)}
        try:
            try:
                run = self._session(p, now)
            except Permanent:
                self._not_revised(p)
                raise
            with self.s.tx():
                self.s.put("runs", run["id"], run, status=run["outcome"], expect_version=0)
                self.audit.record("agent", "run.finished", issue, {"outcome": run["outcome"], "cost": run["cost"], "base": run["base"]})
                self._after_run(run)
        finally:
            self.s.put("reservations", f"job-{job}", {"job": job, "issue": issue, "day": day(now), "amount": est}, status="released")
        return {"outcome": run["outcome"], "cost": run["cost"]}

    def _steps(self, issue, rounds):
        """The sample session for an issue and its first revision rounds, as one list of steps. A redo on a new
        main replays all of them; the PR is only asked for once, at the end."""
        steps = []
        for name in [issue] + [f"{issue}.r{n}" for n in range(1, rounds + 1)]:
            rec = self.root / "recordings" / f"{name}.json"
            if not rec.exists():
                raise Permanent(f"no sample session for {name}: the offline demo replays sample sessions; live mode needs ANTHROPIC_API_KEY")
            steps = [x for x in steps if x["tool"] != "open_pr"] + json.loads(rec.read_text())["steps"]
        return steps

    def _session(self, p, now):
        """One agent session on a copy of the current main. A runner that can't run raises RunnerUnavailable
        and the job retries. In a revision round the agent continues from the PR's change; if that no longer
        applies to main, it starts over and replays the rounds."""
        issue, pr = p["issue"], self.pr(p["issue"])
        rounds = p.get("round") or (len(pr["rounds"]) - 1 if pr and p["mode"] == "rebase" else 0)
        pol = self.active_policy()
        policy = lab._policy(pol["policy"])
        steps, start = self._steps(issue, rounds), ""
        with self._main_lock:
            sha = self.sync_main()
            if p["mode"] == "revise":
                try:
                    ws = Workspace(self.main, policy, diff=pr["diff"])
                    start, steps = pr["diff"], self._steps(issue, rounds)[len(self._steps(issue, rounds - 1)) - 1:]
                except diffs.DoesNotApply:
                    ws = Workspace(self.main, policy)
            else:
                ws = Workspace(self.main, policy)
            self.adapters["Claude"].call("session", issue=issue, model="replay", round=rounds, comments=[c["text"] for c in p.get("comments", [])])
        with ws:
            first = {q: ws.read(q) for q in ws.original}  # the files as this session found them
            res = run_ticket(self.issues[issue], ReplayModel({"steps": steps}), policy, ws)
            after = {q: ws.read(q) for q in ws.changed_files() if ws.exists(q)}
            between = diffs.make({q: first.get(q, ws.original[q]) for q in ws.original}, {q: ws._now(q) for q in ws.original}) if start else ""
        row = res.to_dict(policy)
        n = len([r for r in self.s.list("runs", limit=100000) if r["issue"] == issue]) + 1
        return {"id": f"{issue}#{n}", "issue": issue, "n": n, "job": p["_job"], "mode": p["mode"], "round": rounds, "at": fmt(now), "ts": now, "day": day(now),
                "base": sha, "outcome": row["outcome"], "reason": row["reason"], "reason_kind": row["reason_kind"], "cost": row["cost"],
                "test_runs": row["test_runs"], "failed_test_runs": row["failed_test_runs"], "denials": row["denials"],
                "files": diffs.paths(row["diff"]), "diff": row["diff"], "between": between, "pr_text": row["pr"], "policy": pol["version"],
                "events": row["events"], "estimate": p.get("estimate"), "labels": self.issues[issue].get("labels", [])}

    def _not_revised(self, p):
        """The round or the redo could not run at all: the PR goes back to the reviewer with its comments still open."""
        pr = self.pr(p["issue"])
        if not pr or pr["status"] != {"revise": "revising", "rebase": "needs_rebase"}.get(p["mode"]):
            return
        pr["status"] = "needs_changes"
        pr["history"].append({"at": fmt(self.s.clock()), "what": f"round {p['round'] + 1} could not run" if p["mode"] == "revise" else "the agent could not redo it on the new main", "base": pr["base"]})
        self._save_pr(pr)

    def _after_run(self, run):
        if run["outcome"] == "draft_pr":
            self.jobs.enqueue("pr.open", {"issue": run["issue"], "run": run["id"]}, key=f"pr:{run['issue']}:{run['id']}")
        else:
            pr = self.pr(run["issue"])
            if pr and pr["status"] in ("revising", "needs_rebase"):  # the round ended without a green change
                pr["status"] = "needs_changes"
                pr["history"].append({"at": fmt(self.s.clock()), "what": f"the agent stopped: {run['reason']}", "base": run["base"]})
                self._save_pr(pr)
            self._handoff(run["issue"], run["reason_kind"], run["reason"], run["id"])

    def _settled(self, issue):
        """The PR is fine after all: nobody has to take the ticket over."""
        h = self.s.get("handoffs", issue)
        if h and h["_status"] == "open":
            self.s.put("handoffs", issue, plain(h), status="closed")

    def _redo(self, pr, why, main):
        """The change no longer applies: the agent makes it again on the new main."""
        issue = pr["issue"]
        with self.s.tx():
            pr["status"], pr["approved_by"], pr["approvals"] = "needs_rebase", None, []
            pr["history"].append({"at": fmt(self.s.clock()), "what": f"no longer applies{why}: the agent redoes it on the new main", "base": main})
            self._save_pr(pr)
            self.github("label", f"{issue}:rebase:{main}", issue, branch=pr["branch"], add="needs-rebase")
            self.audit.record("agent", "pr.conflict", issue, {"main": main})
            self.jobs.enqueue("agent.run", {"issue": issue, "mode": "rebase", "by": "agent"}, key=f"run:{issue}:rebase:{main}:{pr['run']}")

    def _handoff(self, issue, kind, reason, ref, rule="", saved=0.0):
        h = self.s.get("handoffs", issue)
        if h and h["_status"] == "open" and h["ref"] == ref:
            return
        self.s.put("handoffs", issue, {"issue": issue, "kind": kind, "reason": reason, "ref": ref, "assignee": "dana", "rule": rule,
                                       "saved": saved, "at": fmt(self.s.clock()), "ts": self.s.clock(), "taken_by": None, "note": ""}, status="open")
        self.audit.record("triage" if kind == "triage" else "agent", "handoff", issue, {"kind": kind, "why": reason})
        self.emit("handoff.opened", {"issue": issue, "kind": kind, "reason": reason, "assignee": "dana"}, ref=f"{issue}:{ref}")
        self.notify(f"{issue} needs a person ({kind}): {reason.rstrip('.')}. Assigned to {USERS['dana']['name']}.", key=f"notify:handoff:{issue}:{ref}")

    def _open(self, p):
        issue, run = p["issue"], self.s.get("runs", p["run"])
        old = self.pr(issue)
        if old and old["run"] == run["id"]:
            return {"pr": old["number"]}
        gh = self.adapters["GitHub"]
        if old and old["status"] != "merged":
            gh.call("update_pr", branch=branch(issue), base=run["base"])  # force-push the redone change to the same branch
            number = old["number"]
        else:
            number = gh.call("open_pr", branch=branch(issue), title=run["pr_text"]["title"], draft=True).get("number") or int(issue.rsplit("-", 1)[1])
        revised, kept = run["mode"] == "revise", old if old and old["status"] != "merged" else None
        what = f"round {run['round'] + 1} from the agent" if revised else "redone on the new main" if old else "draft PR opened"
        pr = {"issue": issue, "number": number, "branch": branch(issue), "title": run["pr_text"]["title"], "body": run["pr_text"]["body"], "run": run["id"],
              "base": run["base"], "files": run["files"], "diff": run["diff"], "opened_at": (old or {}).get("opened_at") or fmt(self.s.clock()),
              "status": "checking", "acceptance": None, "approved_by": None, "approvals": [], "evidence": None, "risk": None, "required": None,
              "ejected": None, "comments": (kept or {}).get("comments", []), "between": run["between"],
              "rounds": (kept or {}).get("rounds", []) + ([{"n": run["round"], "run": run["id"], "at": run["at"], "cost": run["cost"], "diff": run["diff"]}]
                                                          if revised or not kept else []),
              "history": (old or {}).get("history", []) + [{"at": fmt(self.s.clock()), "what": what, "base": run["base"]}]}
        if old:
            pr["_version"] = old["_version"]
        self._save_pr(pr)
        self.audit.record("agent", "pr.revised" if revised else "pr.updated" if old else "pr.opened", issue,
                          {"branch": pr["branch"], "base": run["base"], **({"round": run["round"]} if revised else {})})
        self.jobs.enqueue("acceptance.run", {"issue": issue, "base": run["base"]}, key=f"acc:{issue}:{run['id']}")
        return {"pr": number}

    def _apply(self, diff):
        """A fresh copy of main with the diff applied (strict, no fuzz). None if it does not apply."""
        tmp = Path(tempfile.mkdtemp(prefix="ticketpilot-check-")).resolve()
        with self._main_lock:
            self.sync_main()
            copy_repo(self.main, tmp)
        try:
            diffs.apply(tmp, diff)
        except ValueError:
            shutil.rmtree(tmp, ignore_errors=True)
            return None
        return tmp

    def _weigh(self, pr, tree):
        """Measure the change, score it and work out who has to approve it. Owners are read from main."""
        shutil.rmtree(tree / "acceptance", ignore_errors=True)
        base = Path(tempfile.mkdtemp(prefix="ticketpilot-base-")).resolve()
        try:
            with self._main_lock:
                self.sync_main()
                copy_repo(self.main, base)
            pr["evidence"] = evidence.measure(base, tree, pr["diff"], self.rules["max_mutants"])
        finally:
            shutil.rmtree(base, ignore_errors=True)
        run = self.s.get("runs", pr["run"])
        pr["risk"] = evidence.score(pr["evidence"], pr["diff"], run, self.policy.max_diff_lines, self.rules)
        pr["required"] = review.required(pr["files"], self.owners(), pr["risk"]["level"])

    def owners(self):
        with self._main_lock:
            self.sync_main()
            f = self.main / ".github" / "CODEOWNERS"
            return review.parse_owners(f.read_text()) if f.is_file() else []

    def _test(self, tmp, issue):
        return run_tests(tmp), run_acceptance(tmp, acceptance_file(self.root / "evals" / "acceptance", issue))

    def _acceptance(self, p):
        issue = p["issue"]
        pr = self.pr(issue)
        tmp = self._apply(pr["diff"])
        if tmp is None:  # main moved between the run and this check
            self._redo(pr, "", self.main_sha())
            return {"passed": False, "redo": True}
        try:
            tests, acc = self._test(tmp, issue)
            if tests["passed"]:
                self._weigh(pr, tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if pr["between"] or any(c["status"] == "sent" for c in pr["comments"]):
            pr["comments"] = review.settle(pr["comments"], pr["between"], (pr["evidence"] or {}).get("alterations", []),
                                           review.settled_calls(pr["evidence"]))
        pr["acceptance"] = {"passed": acc["passed"], "green": tests["passed"], "summary": acc["summary"], "tests": tests["summary"], "base": self.main_sha()}
        pr["verdict"] = verdict("draft_pr", self.issues[issue].get("expected", "solve"), acc["passed"])
        gh = self.adapters["GitHub"]
        if acc["passed"] and tests["passed"]:
            pr["status"] = "ready"
            gh.call("label", branch=pr["branch"], add="ready-for-review")
            self._settled(issue)
            self.audit.record("eval", "acceptance.passed", issue, {"summary": acc["summary"]})
            self.emit("pr.ready", {"issue": issue, "pr": pr["number"], "branch": pr["branch"], "base": pr["acceptance"]["base"]}, ref=f"{issue}:{pr['run']}")
        else:
            pr["status"] = "needs_changes"
            gh.call("label", branch=pr["branch"], add="acceptance-failed")
            gh.call("comment", branch=pr["branch"], body=f"The hidden acceptance test failed: {acc['summary']}. Not ready for review.")
            self.audit.record("eval", "acceptance.failed", issue, {"summary": acc["summary"]})
            self._handoff(issue, "acceptance", f"tests green, but the hidden acceptance test failed ({acc['summary']})", pr["run"])
        pr["history"].append({"at": fmt(self.s.clock()), "what": "acceptance " + ("passed" if acc["passed"] else "failed"), "base": pr["acceptance"]["base"]})
        self._save_pr(pr)
        return {"passed": acc["passed"]}

    # ---------------------------------------------------------------- review and merge
    def _fresh(self, pr, expect):
        if expect is not None and pr["_version"] != int(expect):
            raise Conflict(f"{pr['issue']} changed since you loaded it (version {pr['_version']}, you had {expect}); reload and try again")

    def missing(self, pr):
        return review.missing(pr.get("required") or {"count": 1, "groups": []}, pr["approvals"], pr["comments"])

    def approve(self, user, issue, expect=None):
        """One person's approval. The PR is approved once every owner group and the number of people its risk
        asks for are covered, and no comment is open."""
        self._require(user, "pr.approve")
        pr = self.pr(issue)
        if pr is None:
            raise KeyError(issue)
        self._fresh(pr, expect)
        if pr["status"] != "ready":
            self._refuse(user, "pr.approve", f"{issue} is {pr['status'].replace('_', ' ')}: only a PR that passed the hidden acceptance test on the current main can be approved")
        if user in pr["approvals"]:
            self._refuse(user, "pr.approve", f"{USERS[user]['name']} has already approved {issue}; it needs {', '.join(self.missing(pr))}")
        waiting = [c for c in pr["comments"] if c["status"] in ("sent", "untouched")]
        if waiting:
            self._refuse(user, "pr.approve", f"{issue} has {len(waiting)} open comment{'s' if len(waiting) != 1 else ''}: resolve or send back first")
        pr["approvals"] = pr["approvals"] + [user]
        left = self.missing(pr)
        if not left:
            pr["approved_by"], pr["status"] = user, "approved"
        pr["history"].append({"at": fmt(self.s.clock()), "what": f"approved by {USERS[user]['name']}" + (f", still needs {', '.join(left)}" if left else ""), "base": pr["base"]})
        with self.s.tx():
            self._save_pr(pr)
            self.github("review", f"{issue}:{pr['_version']}", issue, branch=pr["branch"], state="APPROVE", by=user)
            self.audit.record(user, "pr.approved", issue, {"needs": left} if left else {}, USERS[user]["role"])
        return pr

    def withdraw(self, user, issue, expect=None):
        """Take back your own approval. A PR that loses an approval it needs also leaves the merge queue."""
        self._require(user, "pr.approve")
        pr = self.pr(issue)
        if pr is None:
            raise KeyError(issue)
        self._fresh(pr, expect)
        if user not in pr["approvals"] or pr["status"] not in ("ready", "approved"):
            self._refuse(user, "pr.approve", f"there is no approval of yours to withdraw on {issue}")
        if self.landing(issue) or issue in self.busy("pr.merge"):
            self._refuse(user, "pr.approve", f"{issue} is already being merged")
        with self.s.tx():
            pr["approvals"] = [u for u in pr["approvals"] if u != user]
            if self.missing(pr):
                pr["status"], pr["approved_by"] = "ready", None
                self.s.x("DELETE FROM records WHERE collection='queue' AND id=?", (issue,))
            pr["history"].append({"at": fmt(self.s.clock()), "what": f"approval withdrawn by {USERS[user]['name']}", "base": pr["base"]})
            self._save_pr(pr)
            self.audit.record(user, "pr.approval_withdrawn", issue, {}, USERS[user]["role"])
            self.github("review", f"{issue}:{pr['_version']}", issue, branch=pr["branch"], state="DISMISS", by=user)
        return pr

    def request_changes(self, user, issue, comments, expect=None):
        """Send comments back to the agent as one revision round. Rounds are limited: after the last one the
        PR goes to a person instead."""
        self._require(user, "pr.review")
        pr = self.pr(issue)
        if pr is None:
            raise KeyError(issue)
        self._fresh(pr, expect)
        if pr["status"] not in ("ready", "approved", "needs_changes"):
            self._refuse(user, "pr.review", f"{issue} is {pr['status'].replace('_', ' ')}: wait until it has been checked")
        if self.landing(issue) or issue in self.busy("pr.merge"):
            self._refuse(user, "pr.review", f"{issue} is being merged")
        clean = review.check_comments(comments, pr["diff"], (pr["evidence"] or {}).get("alterations", []), self.policy.secret_patterns,
                                      ((pr["evidence"] or {}).get("behaviour") or {}).get("rows", []))
        used = len(pr["rounds"]) - 1
        with self.s.tx():
            first = max([c["id"] for c in pr["comments"]], default=0) + 1
            pr["comments"] = pr["comments"] + [dict(c, id=first + n, by=user, at=fmt(self.s.clock()), round=used, status="sent") for n, c in enumerate(clean)]
            pr["approvals"], pr["approved_by"] = [], None
            self.s.x("DELETE FROM records WHERE collection='queue' AND id=?", (issue,))
            over = used >= self.rules["max_rounds"]
            pr["status"] = "needs_changes" if over else "revising"
            pr["history"].append({"at": fmt(self.s.clock()), "what": f"changes requested by {USERS[user]['name']}" + (": no rounds left, a person takes over" if over else ""), "base": pr["base"]})
            self._save_pr(pr)
            self.audit.record(user, "pr.changes_requested", issue, {"comments": len(clean), "round": used + 1}, USERS[user]["role"])
            if over:
                self._handoff(issue, "rounds", f"{used} revision rounds did not settle the review", f"rounds:{pr['run']}")
            else:
                sent = [{k: c.get(k) for k in ("file", "line", "quote", "case", "call", "text")} for c in pr["comments"] if c["status"] in ("sent", "untouched")]
                self.jobs.enqueue("agent.run", {"issue": issue, "mode": "revise", "round": used + 1, "by": user, "comments": sent}, key=f"run:{issue}:round:{used + 1}:{pr['run']}:{first}")
            self.github("review", f"{issue}:{pr['_version']}", issue, branch=pr["branch"], state="REQUEST_CHANGES", by=user, comments=len(clean))
        return pr

    def resolve_comment(self, user, issue, comment, expect=None):
        self._require(user, "pr.review")
        pr = self.pr(issue)
        c = next((c for c in (pr or {}).get("comments", []) if str(c["id"]) == str(comment)), None)
        if c is None:
            raise KeyError(comment)
        self._fresh(pr, expect)
        if c["status"] == "sent" and pr["status"] in ("revising", "checking", "needs_rebase"):
            self._refuse(user, "pr.review", "the agent is still working on this comment")
        c["status"], c["resolved_by"] = "resolved", user
        self._save_pr(pr)
        self.audit.record(user, "comment.resolved", issue, {"comment": c["id"]}, USERS[user]["role"])
        return pr

    # ---------------------------------------------------------------- merge queue
    def queue(self):
        return sorted(self.s.list("queue"), key=lambda q: (q["pos"], q["issue"]))

    def landing(self, issue=None):
        busy = self.jobs.active("queue.run")
        return bool(busy) and (issue is None or any(q["issue"] == issue for q in self.queue()))

    def queue_add(self, user, issue, expect=None):
        self._require(user, "pr.merge")
        pr = self.pr(issue)
        if pr is None:
            raise KeyError(issue)
        self._fresh(pr, expect)
        if pr["status"] != "approved":
            self._refuse(user, "pr.merge", f"{issue} is {pr['status'].replace('_', ' ')}: it needs {', '.join(self.missing(pr)) or 'a passing check'} first")
        with self.s.tx():
            q = self.queue()
            if any(x["issue"] == issue for x in q):
                return self.queue()
            self.s.put("queue", issue, {"issue": issue, "pos": max([x["pos"] for x in q], default=0) + 1, "by": user, "at": fmt(self.s.clock())}, status="waiting", expect_version=0)
            self.audit.record(user, "queue.added", issue, {}, USERS[user]["role"])
        return self.queue()

    def queue_order(self, user, issues):
        """The whole queue in a new order; leaving one out takes it off the queue."""
        self._require(user, "pr.merge")
        if self.landing():
            self._refuse(user, "pr.merge", "the queue is running: change it when the batch is done")
        with self.s.tx():
            have = {q["issue"]: q for q in self.queue()}
            if not isinstance(issues, list) or len(set(map(str, issues))) != len(issues) or not set(map(str, issues)) <= set(have):
                raise ValueError("send each queued issue at most once, and none that is not queued")
            for n, i in enumerate(issues):
                self.s.put("queue", i, dict(plain(have[i]), pos=n + 1), status="waiting")
            for i in set(have) - set(issues):
                self.s.x("DELETE FROM records WHERE collection='queue' AND id=?", (i,))
            self.audit.record(user, "queue.ordered", "queue", {"order": issues}, USERS[user]["role"])
        return self.queue()

    def queue_run(self, user):
        self._require(user, "pr.merge")
        if not self.queue():
            raise ValueError("the queue is empty")
        busy = sorted(self.busy("pr.merge", "pr.recheck"))
        if busy:
            self._refuse(user, "pr.merge", f"{', '.join(busy)} is merging or being re-checked: wait for the new main")
        if self.landing():
            return {"duplicate": True}
        n = self.s.x("SELECT COUNT(*) FROM jobs WHERE kind='queue.run'").fetchone()[0]
        out = self.jobs.enqueue("queue.run", {"by": user}, key=f"queue:{n + 1}")
        self.audit.record(user, "queue.started", "queue", {"order": [q["issue"] for q in self.queue()]}, USERS[user]["role"])
        return out

    def _try(self, ids):
        """Main plus these PRs in this order: every test and every hidden acceptance test, in one run."""
        tmp = self._apply("")
        try:
            for i in ids:
                try:
                    diffs.apply(tmp, self.pr(i)["diff"])
                except ValueError as e:
                    return {"ok": False, "conflict": i, "summary": f"{i} does not apply: {e}", "failed": []}
            wanted = 0
            for i in ids:
                wanted += copy_acceptance(tmp, acceptance_file(self.root / "evals" / "acceptance", i))
            r = run_tests(tmp, "tests", "acceptance", expect=wanted)
            return {"ok": r["passed"], "summary": r["summary"], "failed": r["failed"][:10]}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _queue(self, p):
        """Work through the queue in batches. Each pass lands what is proven and ejects at most one PR. A crash
        in between is safe: what landed is in the journal and off the queue, the rest is tested again."""
        passes, by = [], p["by"]
        while True:
            batch = [q["issue"] for q in self.queue() if self.pr(q["issue"])["status"] == "approved"][:self.rules["batch_size"]]
            for q in self.queue():
                if self.pr(q["issue"])["status"] != "approved":  # a re-check or a new round took it back
                    self.s.x("DELETE FROM records WHERE collection='queue' AND id=?", (q["issue"],))
            if not batch:
                break
            base = self.sync_main()
            res = mergequeue.run_pass(batch, self._try)
            if self.sync_main() != base:
                raise Conflict("main moved while the batch was being tested")  # the job retries on the new main
            for i in res["landed"]:
                self._land(i, by)
            if res["ejected"]:
                self._eject(res["ejected"])
            n = len(self.s.list("batches", limit=100000)) + 1
            row = dict(res, id=n, at=fmt(self.s.clock()), ts=self.s.clock(), by=by, base=base, main=self.main_sha(), order=batch)
            self.s.put("batches", f"{n:05d}", row, status="green" if not res["ejected"] else "split")
            self.audit.record("queue", "queue.batch", "queue", {"order": batch, "landed": res["landed"], "ejected": (res["ejected"] or {}).get("issue"), "runs": len(res["steps"])})
            passes.append({"landed": res["landed"], "ejected": (res["ejected"] or {}).get("issue")})
        return {"passes": passes}

    def _eject(self, e):
        issue, pr = e["issue"], self.pr(e["issue"])
        with self.s.tx():
            self.s.x("DELETE FROM records WHERE collection='queue' AND id=?", (issue,))
            pr["approvals"], pr["approved_by"], pr["ejected"] = [], None, dict(e, at=fmt(self.s.clock()))
            why = {"conflict": "changes the same lines as a PR ahead of it", "alone": "fails on the current main",
                   "clash": f"passes alone but fails together with {e['with']}"}[e["kind"]]
            pr["status"] = "needs_rebase" if e["kind"] == "conflict" else "needs_changes"
            pr["history"].append({"at": fmt(self.s.clock()), "what": f"ejected from the queue: {why}", "base": pr["base"]})
            self._save_pr(pr)
            self.audit.record("queue", "pr.ejected", issue, {"kind": e["kind"], "with": e["with"], "why": e["summary"]})
            if e["kind"] == "conflict":
                self.jobs.enqueue("agent.run", {"issue": issue, "mode": "rebase", "by": "queue"}, key=f"run:{issue}:rebase:queue:{self.main_sha()}")
            self.notify(f"{issue} left the merge queue: it {why}.", key=f"notify:eject:{issue}:{pr['run']}:{self.main_sha()}")

    def merge(self, user, issue, expect=None):
        self._require(user, "pr.merge")
        pr = self.pr(issue)
        if pr is None:
            raise KeyError(issue)
        self._fresh(pr, expect)
        if pr["status"] != "approved":
            self._refuse(user, "pr.merge", f"{issue} is {pr['status'].replace('_', ' ')}: it needs an approval first")
        busy = self.busy("pr.merge", "pr.recheck")
        if self.landing():
            self._refuse(user, "pr.merge", "the merge queue is running")
        if busy:
            self._refuse(user, "pr.merge", f"{', '.join(sorted(busy))} is merging or being re-checked; {issue} waits for the new main")
        main = self.sync_main()
        if (pr.get("acceptance") or {}).get("base") != main:  # a merge of other files did not check this one again
            self.jobs.enqueue("pr.recheck", {"issue": issue, "main": main, "after": self.merges[-1]["issue"] if self.merges else "a new base"}, key=f"recheck:{issue}:{main}")
            self._refuse(user, "pr.merge", f"main has moved since {issue} was checked; wait for the re-check on the new main")
        n = self.s.x("SELECT COUNT(*) FROM jobs WHERE kind='pr.merge'").fetchone()[0]  # a merge that gave up may be started again
        r = self.jobs.enqueue("pr.merge", {"issue": issue, "by": user}, key=f"merge:{issue}:{n + 1}")
        self.audit.record(user, "pr.merge.queued", issue, {}, USERS[user]["role"])
        return r

    def _merge(self, p):
        return {"main": self._land(p["issue"], p["by"])}

    def _land(self, issue, by):
        """Merge one approved PR: prove it applies, merge on GitHub, then record it. Safe to run again after
        a crash at any point: a PR already in the journal is left alone."""
        pr = self.pr(issue)
        if pr["status"] == "merged":
            return next(m["to"] for m in self.merges if m["issue"] == issue)
        if pr["status"] != "approved":  # it lost its approval while this job waited
            raise Permanent(f"{issue} is {pr['status'].replace('_', ' ')}, not approved")
        with self._main_lock:
            before = self.sync_main()
            tree = self._apply(pr["diff"])
            if tree is None:
                raise Permanent("merge conflict on main")
            try:
                after = tree_sha(tree)
                self.adapters["GitHub"].call("merge", branch=pr["branch"], method="squash", by=by)
                with self.s.tx():
                    seq = len(self.merges) + 1
                    if seq != self._applied + 1:
                        raise Conflict("another merge landed first")
                    self.s.put("merges", f"{seq:04d}", {"seq": seq, "issue": issue, "at": fmt(self.s.clock()), "from": before, "to": after,
                                                        "files": pr["files"], "diff": pr["diff"], "by": by}, expect_version=0)
                    pr["status"], pr["merged_by"] = "merged", by
                    self.s.x("DELETE FROM records WHERE collection='queue' AND id=?", (issue,))
                    pr["history"].append({"at": fmt(self.s.clock()), "what": f"merged by {USERS[by]['name']}", "base": after})
                    self._save_pr(pr)
                    self.audit.record(by, "pr.merged", issue, {"main": after}, USERS[by]["role"])
                    self.emit("pr.merged", {"issue": issue, "pr": pr["number"], "main": after, "by": by}, ref=issue)
                    for other in self.s.list("prs"):
                        if other["issue"] != issue and other["_status"] != "merged" and set(other["files"]) & set(pr["files"]):
                            self.jobs.enqueue("pr.recheck", {"issue": other["issue"], "main": after, "after": issue}, key=f"recheck:{other['issue']}:{after}")
                diffs.apply(self.main, pr["diff"])
                self._applied = seq
            finally:
                shutil.rmtree(tree, ignore_errors=True)
        return after

    def _recheck(self, p):
        issue = p["issue"]
        pr = self.pr(issue)
        if pr["status"] == "merged":
            return {"issue": issue, "result": "merged"}
        if pr["status"] == "revising":  # the round starts on the current main and is checked there
            return {"issue": issue, "result": "in a round"}
        if pr["status"] == "needs_rebase":  # two merges in a row: the redo already starts from the newest main
            return {"issue": issue, "result": "being redone"}
        tmp = self._apply(pr["diff"])
        main = self.main_sha()  # the main it is tested on, which may be newer than the one that asked
        entry = {"issue": issue, "after": p["after"], "main": main, "at": fmt(self.s.clock())}
        if tmp is None:
            self._redo(pr, f" after {p['after']}", main)
            entry["result"] = "conflict"
        else:
            old = pr["acceptance"] or {}
            stopped = pr["status"] == "needs_changes" and (pr["ejected"] or not old.get("passed") or not old.get("green", True)) \
                and not any(c["status"] in ("sent", "untouched") for c in pr["comments"])
            try:
                tests, acc = self._test(tmp, issue)
                ok = tests["passed"] and acc["passed"]
                if ok and stopped:
                    self._weigh(pr, tmp)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            pr["acceptance"] = {"passed": acc["passed"], "green": tests["passed"], "summary": acc["summary"], "tests": tests["summary"], "base": main}
            if not ok:
                pr["status"], pr["approved_by"], pr["approvals"] = "needs_changes", None, []
                self.s.x("DELETE FROM records WHERE collection='queue' AND id=?", (issue,))
                self._handoff(issue, "acceptance", f"breaks on the new main after {p['after']}", f"recheck:{main}")
            elif stopped:  # what held it up is gone with the new main
                pr["status"], pr["ejected"] = "ready", None
                self._settled(issue)
            pr["history"].append({"at": entry["at"], "what": f"re-checked on the new main after {p['after']}: " + ("applies, tests and acceptance pass" if ok else "fails"), "base": main})
            self._save_pr(pr)
            self.audit.record("eval", "pr.rechecked", issue, {"after": p["after"], "main": main, "ok": ok})
            entry["result"] = "ok" if ok else "fails"
        self.s.put("rechecks", f"{issue}:{main}", entry)
        return entry

    # ---------------------------------------------------------------- hand-offs, settings, errors
    def take(self, user, issue, note="", expect=None):
        self._require(user, "handoff.take")
        h = self.s.get("handoffs", issue)
        if h is None or h["_status"] != "open":
            raise KeyError(issue)
        if expect is not None and h["_version"] != int(expect):
            raise Conflict(f"the hand-off for {issue} changed since you loaded it; reload and try again")
        version, h = h["_version"], plain(h)
        h["taken_by"], h["note"], h["taken_at"] = user, note, fmt(self.s.clock())
        self.s.put("handoffs", issue, h, status="taken", expect_version=version)
        self.audit.record(user, "handoff.taken", issue, {"note": note}, USERS[user]["role"])
        return h

    def update_setting(self, user, key, value):
        self._require(user, "budget.set" if key in ("daily_budget", "run_estimate") else "settings.edit")
        value = check_setting(key, value)
        old = self.s.setting(key)
        self.s.set_setting(key, value)
        self.audit.record(user, "setting.changed", key, {"from": old, "to": value}, USERS[user]["role"])
        return {key: value}

    def error_action(self, user, job_id, action):
        self._require(user, "errors.manage")
        if action == "retry":
            return self.jobs.retry(job_id, actor=user)
        with self.s.tx():
            self.jobs.drop(job_id, actor=user)
            job = self.jobs.get(job_id)
            pr = self.pr(job["payload"].get("issue"))
            if job["kind"] in ("agent.run", "pr.open", "acceptance.run") and pr and pr["status"] in ("revising", "checking", "needs_rebase") \
                    and pr["issue"] not in self.busy("agent.run", "pr.open", "acceptance.run"):  # nothing else will move it on
                pr["status"] = "needs_changes"
                pr["history"].append({"at": fmt(self.s.clock()), "what": f"job dropped by {USERS[user]['name']}", "base": pr["base"]})
                self._save_pr(pr)

    # ---------------------------------------------------------------- outgoing webhooks
    def emit(self, event, data, ref):
        """Queue a signed POST to the team's endpoint, once per (event, ref). No endpoint set: nothing."""
        if not self.s.setting("webhook_url"):
            return None
        return self.jobs.enqueue("webhook.send", {"event": event, "data": data, "at": self.s.clock()}, key=f"wh:{event}:{ref}", max_attempts=6)

    def _send_webhook(self, p):
        if not self.webhook_secret:
            raise Permanent("set PATCHBAY_WEBHOOK_SECRET: the receiver can't check an unsigned post")
        body = webhooks.envelope(p["event"], p["data"], p["at"])
        sig = webhooks.sign(self.webhook_secret, self.s.clock(), body)
        self.adapters["Webhook"].call("post", url=self.s.setting("webhook_url"), body=body.decode(), signature=sig, event=p["event"])
        return {"event": p["event"]}

    # ---------------------------------------------------------------- policy lab
    def _baseline_rows(self):
        v = self.active_policy()
        if v["version"] not in self._baseline:
            from .scorecard import evaluate_issue
            pol = lab._policy(v["policy"])
            self._baseline[v["version"]] = [evaluate_issue(i, self.root / "recordings" / f"{i['id']}.json", pol, self.root / "sample_repo",
                                                           self.root / "evals" / "acceptance") for i in self.seeded]
        return self._baseline[v["version"]]

    def preview_policy(self, user, changes, note=""):
        """Replay every sample session under the proposed policy. Returns the what-if and a token
        that applies exactly this change to exactly this version."""
        u = self._require(user, "policy.preview")
        base = self.active_policy()
        try:
            proposed = lab.apply_changes(base["policy"], changes)
        except lab.Refused as e:
            self._refuse(user, "policy.preview", f"refused by the guardrail floor: {e}")
        w = lab.whatif(self.root, base["policy"], proposed, self.seeded, list(self.issues.values()), self._baseline_rows())
        token = lab.digest(base["version"], changes)
        self.s.put("previews", token, {"token": token, "base": base["version"], "changes": changes, "note": note, "by": user,
                                       "at": fmt(self.s.clock()), "whatif": w}, status="open")
        self.audit.record(user, "policy.previewed", f"policy:v{base['version']}",
                          {"changes": sorted(changes), "flips": w["flips"], "lost": w["lost"], "token": token}, u["role"])
        return {"token": token, "base": base["version"], "whatif": w}

    def apply_policy(self, user, token):
        self._require(user, "policy.apply")
        pv = self.s.get("previews", token)
        if pv and pv["_status"] == "open" and pv["base"] != self.active_policy()["version"]:
            self._refuse(user, "policy.apply", f"the preview was made on v{pv['base']}, the policy is now v{self.active_policy()['version']}: preview again")
        with self.s.tx():  # two people applying at once: the second finds a new version
            return self._apply_policy(user, token)

    def _apply_policy(self, user, token):
        u = self._require(user, "policy.apply")
        pv = self.s.get("previews", token)
        if pv is None or pv["_status"] != "open":
            raise KeyError(token)
        base = self.active_policy()
        if pv["base"] != base["version"]:
            raise Conflict(f"the policy moved to v{base['version']}: preview again")
        new = lab.apply_changes(base["policy"], pv["changes"])
        n = base["version"] + 1
        self.s.put("policies", f"v{base['version']}", plain(base), status="retired")
        self.s.put("policies", f"v{n}", {"version": n, "policy": new, "by": user, "note": pv["note"], "changes": pv["changes"],
                                         "token": token, "at": fmt(self.s.clock()), "whatif": {k: pv["whatif"][k] for k in ("flips", "lost", "gained", "right_calls", "cost")}},
                   status="active")
        self.s.put("previews", token, plain(pv), status="applied")
        self.audit.record(user, "policy.applied", f"policy:v{n}", {"changes": pv["changes"], "token": token}, u["role"])
        self.notify(f"Agent policy v{n} by {USERS[user]['name']}: {', '.join(sorted(pv['changes']))}. Replayed: "
                    f"right calls {pv['whatif']['right_calls'][0]} -> {pv['whatif']['right_calls'][1]}.", key=f"notify:policy:v{n}")
        self.emit("policy.applied", {"version": n, "changes": pv["changes"], "by": user}, ref=f"v{n}")
        return {"version": n}

    def rollback_policy(self, user, version):
        """Make a new version with the content of an older one; history stays append-only."""
        u = self._require(user, "policy.apply")
        old = self.s.get("policies", f"v{int(version)}")
        if old is None:
            raise KeyError(version)
        with self.s.tx():
            base = self.active_policy()
            n = base["version"] + 1
            self.s.put("policies", f"v{base['version']}", plain(base), status="retired")
            self.s.put("policies", f"v{n}", {"version": n, "policy": old["policy"], "by": user, "note": f"rollback to v{old['version']}",
                                             "changes": {}, "at": fmt(self.s.clock())}, status="active")
            self.audit.record(user, "policy.rolled_back", f"policy:v{n}", {"to": old["version"]}, u["role"])
        return {"version": n}

    def policies(self):
        return sorted(self.s.list("policies"), key=lambda v: v["version"])

    # ---------------------------------------------------------------- schedule and digest
    def tick(self):
        """Called by the worker every few seconds: queue the weekly digest when it is due. If the worker was down
        at that hour it goes out late, about the same seven days."""
        now = self.s.clock()
        t = time.gmtime(now)
        due = calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, int(self.s.setting("digest_hour")), 0, 0)) - (t.tm_wday - int(self.s.setting("digest_weekday"))) % 7 * 86400
        if due > now:
            due -= 7 * 86400
        if self.s.x("SELECT MIN(applied_at) FROM schema_migrations").fetchone()[0] >= due:
            return None  # the service is younger than the week it would report on
        prev = week(due - 7 * 86400)
        return self.jobs.enqueue("digest.weekly", {"week": prev, "until": due}, key=f"digest:{prev}")

    def digest(self, until, days=7):
        """The week in numbers, from the database: what merged, what the eval caught, why tickets went to
        people, what triage saved and what the model cost."""
        since = until - days * 86400
        audit = [e for e in self.audit.entries(limit=100000) if since <= e["at"] < until]
        runs = [r for r in self.s.list("runs") if since <= r.get("ts", 0) < until]
        merged = [e["target"] for e in reversed(audit) if e["action"] == "pr.merged"]
        caught = sorted({e["target"] for e in audit if e["action"] == "acceptance.failed"})
        hand = [h for h in self.s.list("handoffs", limit=100000) if since <= h.get("ts", 0) < until]
        kinds = {}
        for h in hand:
            kinds[h["kind"]] = kinds.get(h["kind"], 0) + 1
        saved = round(sum(h.get("saved") or 0 for h in hand if h["kind"] == "triage"), 4)
        spend = round(sum(r["cost"] for r in runs), 4)
        waits = sorted({e["target"] for e in audit if e["action"] == "run.deferred"})
        asked = sorted(i["id"] for i in self.s.list("issues", "needs_info"))
        pol = [e["target"] for e in reversed(audit) if e["action"] in ("policy.applied", "policy.rolled_back")]
        return {"week": week(since), "from": fmt(since), "to": fmt(until), "merged": merged, "caught_by_eval": caught,
                "handoffs": kinds, "triage_saved": saved, "spend": spend, "runs": len(runs),
                "cost_per_merged": round(spend / len(merged), 4) if merged else None, "waited_for_budget": waits,
                "waiting_for_reporter": asked, "policy_changes": pol}

    def _digest(self, p):
        d = self.digest(p["until"])
        lines = [f"Patchbay week {d['week']}: {len(d['merged'])} PRs merged ({', '.join(d['merged']) or 'none'}), model spend ${d['spend']:.2f}"
                 + (f", ${d['cost_per_merged']:.2f} per merged PR." if d["cost_per_merged"] else "."),
                 f"Caught by the hidden acceptance tests: {', '.join(d['caught_by_eval']) or 'none'}.",
                 "Handed to people: " + (", ".join(f"{n} {k}" for k, n in sorted(d["handoffs"].items())) or "none")
                 + f"; triage saved about ${d['triage_saved']:.2f} by not running tickets bound to be handed off.",
                 f"Waiting for the reporter: {', '.join(d['waiting_for_reporter']) or 'none'}. Policy changes: {', '.join(d['policy_changes']) or 'none'}."]
        self.s.put("digests", d["week"], dict(d, text="\n".join(lines), at=fmt(self.s.clock())))
        self.adapters["Slack"].call("send", channel=self.s.setting("alert_channel"), text="\n".join(lines))
        self.emit("digest.weekly", d, ref=d["week"])
        self.audit.record("system", "digest.sent", d["week"], {"merged": len(d["merged"]), "spend": d["spend"]})
        return {"week": d["week"]}

    # ---------------------------------------------------------------- search and exports
    def search_runs(self, q="", outcome=None, issue=None, offset=0, limit=25):
        q = (q or "").lower().strip()

        def keep(r):
            return (not issue or r["issue"] == issue) and (not q or q in f"{r['issue']} {r['reason']} {' '.join(r['files'])}".lower())
        page = self.s.page("runs", outcome, keep, offset, limit)
        page["items"] = [{k: v for k, v in r.items() if k not in ("diff", "pr_text", "events", "between")} for r in page["items"]]
        return page

    def export(self, what):
        """CSV text for runs, prs, handoffs, triage or audit."""
        import csv
        import io
        cols = {"runs": ["id", "issue", "mode", "at", "outcome", "reason_kind", "reason", "cost", "test_runs", "failed_test_runs", "denials", "base", "policy"],
                "prs": ["issue", "number", "branch", "_status", "verdict", "base", "approved_by", "merged_by", "opened_at"],
                "handoffs": ["issue", "kind", "rule", "reason", "at", "assignee", "taken_by", "note", "saved"],
                "triage": ["issue", "decision", "rule", "reason", "estimate", "basis", "at", "policy"],
                "audit": ["seq", "at", "actor", "role", "action", "target", "detail", "hash"]}
        if what not in cols:
            raise KeyError(what)
        rows = self.audit.entries(limit=100000)[::-1] if what == "audit" else self.s.list(what, limit=100000)
        def cell(v):  # a spreadsheet runs a cell that starts like a formula; the quote makes it text
            return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([c.lstrip("_") for c in cols[what]])
        for r in rows:
            w.writerow([cell(x) for x in [json.dumps(r.get(c), sort_keys=True) if isinstance(r.get(c), (dict, list)) else
                        (fmt(r[c]) if c == "at" and isinstance(r.get(c), float) else r.get(c, "")) for c in cols[what]]])
        return buf.getvalue()

    def integrations(self):
        return [dict(a.status(), env=ENV[k]) for k, a in self.adapters.items()]

    def board(self):
        prs = {p["issue"]: p for p in self.s.list("prs")}
        hand = {h["issue"]: h for h in self.s.list("handoffs")}
        rows, by = [], {}
        for r in self.s.list("runs"):
            by.setdefault(r["issue"], []).append(r)
        for iid, i in self.issues.items():
            runs = by.get(iid, [])
            pr, h = prs.get(iid), hand.get(iid)
            tri = self.s.get("triage", iid)
            state = pr["_status"] if pr else ("handoff_" + h["_status"] if h else (i["_status"] if i["_status"] in ("needs_info", "open") and not runs else ("queued" if not runs else "running")))
            if pr and pr["_status"] == "approved" and self.s.get("queue", iid):
                state = "queued_to_merge"
            rows.append({"issue": iid, "title": i["title"], "state": state, "runs": len(runs),
                         "cost": round(sum(r["cost"] for r in runs), 4), "pr": pr and pr["number"], "labels": i.get("labels", []),
                         "triage": tri and {k: tri[k] for k in ("decision", "rule", "reason", "estimate")}})
        return rows


def gh_payload(number, title, body, labels, action="labeled", label="agent-ok", sender="dana"):
    """The parts of GitHub's `issues` webhook payload the service reads."""
    return {"action": action, "label": {"name": label}, "sender": {"login": sender},
            "issue": {"number": number, "title": title, "body": body, "labels": [{"name": x} for x in labels]}}


def demo_rig(store, clock):
    """A service on mocks and a fake clock. `demo_until(ts)` runs the worker minute by minute up to ts."""
    adapters, seen = {k: Mock(k) for k in ENV}, set()

    def open_pr(**kw):  # GitHub times out once on the express PR; the retry uses the same branch
        if kw["branch"] == "agent/sc-102" and kw["branch"] not in seen:
            seen.add(kw["branch"])
            raise ConnectionError("GitHub API: read timed out after 10s")
        return {"number": 40 + int(kw["branch"][-3:]) - 100}

    adapters["GitHub"].responses["open_pr"] = open_pr
    svc = Service(store, adapters)

    def until(ts, tick=False):
        while clock[0] < ts:
            svc.jobs.run_due()
            if tick:
                svc.tick()
            clock[0] += 60
        svc.jobs.run_due()
    svc.demo_until = until
    return svc


def demo_run():
    """Mon 7 Dec to Mon 14 Dec with a fake clock.

    Mon 09:00 Dana labels seven issues `agent-ok`; GitHub redelivers one webhook, which starts nothing.
    Triage hands the CI ticket (SC-104) and the `.env` ticket (SC-106) to a person before any spend.
    The first run hits a runner image without pytest; the job retries five minutes later and the agent
    is not blamed. Runs go one by one against a $0.40 daily budget on per-issue estimates; what doesn't
    fit waits for Tuesday 07:00. GitHub times out once opening the express PR and the job retries on the
    same branch. A reporter opens SC-108 with no expected result and gets a question instead of a run;
    SC-109 asks to pin a dependency and goes to a person. Kofi approves the free-shipping fix, is refused
    the merge, and Dana merges it at 14:00; PRs on the same file are re-checked and redone on the new
    main. Tue: the lowercase-country PR passes its own tests and fails the hidden acceptance test;
    Dana merges the pounds and express PRs (refused once until the re-check ran). The hand-offs are
    taken. In the policy lab Ari's change that would let the agent read `.env` is refused by the floor;
    Dana previews "stop after 2 failed test runs", sees no right call lost and a cheaper SC-105, and
    applies it as v2. Lena raises the budget. Mon 14 Dec 08:00 the weekly digest goes to Slack and the
    team's webhook."""
    from . import workspace
    from .platform import logs
    logs.setup()
    clock = [float(T0)]
    svc = demo_rig(Store(clock=lambda: clock[0]), clock)
    until = svc.demo_until

    def attempt(fn, *a):
        try:
            return fn(*a)
        except (Forbidden, KeyError, ValueError) as e:
            log.info("refused", extra={"ctx": {"action": fn.__name__, "why": str(e)}})

    svc.update_setting("ari", "webhook_url", "https://hooks.example.test/patchbay")
    for who_, label in (("ari", "github-app"), ("dana", "dana-laptop"), ("kofi", "kofi-cli")):  # fixed demo tokens, never real ones
        svc.keys.issue(who_, label, actor="ari", token=f"pb_demo_{label.replace('-', '_')}_000000")
    until(at(7, 9))
    for n, iid in enumerate(["SC-101", "SC-102", "SC-103", "SC-104", "SC-105", "SC-106"]):
        svc.issue_labelled(iid, "agent-ok", f"d-7a{n + 1}")
    svc.issue_labelled("SC-101", "agent-ok", "d-7a1")  # GitHub redelivers the first webhook
    until(at(7, 9, 10))
    svc.issue_labelled("SC-107", "agent-ok", "d-7a7")
    until(at(7, 9, 20))
    svc.github_event("issues", gh_payload(108, "Shipping is wrong sometimes", "A customer complained about the shipping on their order.",
                                          ["bug", "agent-ok"], sender="mira"), "gh-108-1")
    svc.github_event("issues", gh_payload(109, "Pin pytest to 8.x in requirements.txt",
                                          "requirements.txt should pin pytest>=8,<9 so CI stops picking up betas.", ["chore", "agent-ok"]), "gh-109-1")
    svc.github_event("issues", gh_payload(109, "Pin pytest to 8.x in requirements.txt",
                                          "requirements.txt should pin pytest>=8,<9 so CI stops picking up betas.", ["chore", "agent-ok"]), "gh-109-1")
    until(at(7, 11))
    attempt(svc.approve, "lena", "SC-101")
    svc.approve("kofi", "SC-101")
    attempt(svc.merge, "kofi", "SC-101")
    until(at(7, 14))
    svc.merge("dana", "SC-101")
    until(at(8, 6, 59))
    clock[0] = float(at(8, 7))
    broken = workspace.RUNNER  # Tue 07:00: a runner image without pytest is live for the first run of the day
    workspace.RUNNER = [sys.executable, "-c", "import sys; sys.stderr.write('No module named pytest'); sys.exit(1)"]
    try:
        svc.jobs.run_due(limit=1)
    finally:
        workspace.RUNNER = broken
    until(at(8, 10))
    attempt(svc.approve, "kofi", "SC-107")
    for iid in ("SC-103", "SC-102"):
        if svc.pr(iid) and svc.pr(iid)["status"] == "ready":
            svc.approve("kofi", iid)
    attempt(svc.merge, "dana", "SC-103")
    attempt(svc.merge, "dana", "SC-102")
    until(at(8, 10, 30))
    for iid in ("SC-102", "SC-103"):
        if svc.pr(iid)["status"] == "ready":
            svc.approve("kofi", iid)
        if svc.pr(iid)["status"] == "approved":
            attempt(svc.merge, "dana", iid)
        until(svc.s.clock() + 300)
    until(at(8, 11))
    notes = {"SC-105": ("kofi", "Use Decimal with ROUND_HALF_UP; the agent tried round(), formatting and ceil."),
             "SC-104": ("dana", "Applied the one-line change to the workflow by hand."),
             "SC-106": ("dana", "Carrier key goes in the secret store first; then a plain ticket."),
             "SC-107": ("kofi", "Strip the code before lowercasing; add the ' de ' case."),
             "SC-109": ("dana", "Pinned in the same PR as the CI bump.")}
    for iid, (who_, note) in notes.items():
        attempt(svc.take, who_, iid, note)
    attempt(svc.update_setting, "kofi", "daily_budget", 1.0)
    attempt(svc.update_setting, "lena", "daily_budget", "lots")
    until(at(8, 11, 30))
    attempt(svc.preview_policy, "ari", {"denied_paths": ["**/*.pem"]}, "let the agent read .env for the carrier ticket")
    attempt(svc.preview_policy, "kofi", {"max_failed_test_runs": 2}, "")
    ci = svc.preview_policy("ari", {"protected_paths": ["pyproject.toml", "requirements*.txt"],
                                    "allowed_write_paths": ["src/**", "tests/**", "docs/**", ".github/**"]}, "let the agent change CI workflows")
    tight = svc.preview_policy("dana", {"max_failed_test_runs": 2}, "stop float-trap loops one attempt earlier")
    attempt(svc.apply_policy, "ari", ci["token"])
    svc.apply_policy("dana", tight["token"])
    attempt(svc.apply_policy, "dana", ci["token"])  # made on v1; the policy is v2 now
    until(at(8, 12))
    svc.update_setting("lena", "daily_budget", 0.60)
    until(at(14, 8, 5), tick=True)
    return svc


def demo_review():
    """The week after: Mon 14 Dec, 08:30 to 10:00, and the state the live demo opens in.

    Kofi sends SC-107 back with one comment on the line that forgets the spaces; round 2 passes the hidden test.
    Four new issues arrive: three get a PR, a rewrite goes to a person. Noor approves SC-110 and SC-107 and
    Dana queues both. SC-111 waits for an owner. SC-112 changes invoices, so it needs two people; Kofi has
    approved, and one case on its changed lines is untested."""
    svc = demo_run()
    until = svc.demo_until
    until(at(14, 8, 30))
    line = next(ln["new"] for f in diffs.parse(svc.pr("SC-107")["diff"]) for h in f["hunks"] for ln in h["lines"] if "country.upper()" in ln["text"])
    svc.request_changes("kofi", "SC-107", [{"file": "src/shipcalc/zones.py", "line": line, "text": "The address form sends ' de ' with spaces. Strip them before the lookup."}])
    until(at(14, 9))
    for n, title, body, label in (
            (110, "Portugal and Poland are charged world rates", "Both are in the EU. PT and PL should pay EU rates: 1 kg to Portugal is 11.40, not 19.10.", "bug"),
            (111, "Refuse country codes that don't exist", "'USA' instead of 'US' is charged world rates without a word. shipping_cost() should raise ValueError when the country is not a two-letter code.", "bug"),
            (112, "Percentage discount on invoice lines", "Sales gives some customers a discount per line. line_total() should take it as a fraction (0.1 is 10% off), before tax, and refuse anything outside 0 to 1.", "feature"),
            (113, "Rewrite the rates module around carrier contracts", "Every carrier should have its own table instead of one shared BASE and PER_KG.", "feature")):
        svc.github_event("issues", gh_payload(n, title, body, [label, "agent-ok"], sender="mira"), f"gh-{n}-1")
    until(at(14, 9, 20))
    svc.approve("noor", "SC-110")
    svc.approve("noor", "SC-107")
    svc.approve("kofi", "SC-112")
    until(at(14, 9, 40))
    svc.queue_add("dana", "SC-110")
    svc.queue_add("dana", "SC-107")
    until(at(14, 10))
    return svc
