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
"""
from __future__ import annotations

import calendar
import hashlib
import json
import logging
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .agent import ReplayModel, run_ticket
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Store
from .policy import Policy
from .scorecard import ROOT, verdict
from .workspace import IGNORE, Workspace

log = logging.getLogger("ticketpilot")

USERS = {"dana": {"name": "Dana Whitfield", "role": "Tech lead"}, "kofi": {"name": "Kofi Mensah", "role": "Developer"},
         "lena": {"name": "Lena Vogt", "role": "Engineering manager"}, "ari": {"name": "Ari Cohen", "role": "Admin"}}
PERMISSIONS = {
    "issue.queue": ["Tech lead", "Developer"], "pr.approve": ["Tech lead", "Developer"], "pr.merge": ["Tech lead"],
    "handoff.take": ["Tech lead", "Developer"], "budget.set": ["Engineering manager", "Admin"],
    "errors.manage": ["Admin"], "settings.edit": ["Admin"],
    "read": ["Tech lead", "Developer", "Engineering manager", "Admin"],
}
DEFAULT_SETTINGS = {"daily_budget": 0.40, "run_estimate": 0.10, "run_hour": 7, "alert_channel": "#eng-agent",
                    "label": "agent-ok"}
ENV = {"GitHub": ["GITHUB_TOKEN", "GITHUB_WEBHOOK_SECRET", "TARGET_REPO"], "Claude": ["ANTHROPIC_API_KEY"],
       "Slack": ["SLACK_WEBHOOK_URL"]}
T0 = calendar.timegm((2026, 12, 7, 8, 0, 0))  # Mon 7 Dec 2026, 08:00 UTC


def at(d, h, m=0):
    return calendar.timegm((2026, 12, d, h, m, 0))


def fmt(ts):
    t = time.gmtime(ts)
    return f"{time.strftime('%a', t)} {t.tm_mday} {time.strftime('%b', t)} {t.tm_hour:02d}:{t.tm_min:02d}"


def day(ts):
    t = time.gmtime(ts)
    return f"{t.tm_year}-{t.tm_mon:02d}-{t.tm_mday:02d}"


def branch(issue):
    return "agent/" + issue.lower()


def files_of(diff):
    return [line[6:] for line in diff.splitlines() if line.startswith("+++ ") and line[4:] != "/dev/null"]


class Service:
    def __init__(self, store=None, adapters=None, root: Path = ROOT):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=300)
        self.roles = Roles(USERS, PERMISSIONS)
        self.root = Path(root)
        self.policy = Policy.load(self.root / "policy.json")
        self.issues = {i["id"]: i for i in json.loads((self.root / "issues" / "issues.json").read_text())}
        self.adapters = adapters or {k: Mock(k) for k in ENV}
        self.main = Path(tempfile.mkdtemp(prefix="ticketpilot-main-"))
        shutil.copytree(self.root / "sample_repo", self.main, dirs_exist_ok=True, ignore=IGNORE)
        self.merges = []
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        self.jobs.handler("agent.run")(lambda p, j: self._run(p))
        self.jobs.handler("pr.open")(lambda p, j: self._open(p))
        self.jobs.handler("acceptance.run")(lambda p, j: self._acceptance(p))
        self.jobs.handler("pr.merge")(lambda p, j: self._merge(p))
        self.jobs.handler("pr.recheck")(lambda p, j: self._recheck(p))
        self.jobs.handler("notify")(lambda p, j: self.adapters["Slack"].call(
            "send", channel=self.s.setting("alert_channel"), text=p["text"]))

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

    def main_sha(self):
        h = hashlib.sha256()
        for p in sorted(self.main.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts:
                h.update(str(p.relative_to(self.main)).encode() + b"\0" + p.read_bytes())
        return h.hexdigest()[:7]

    def spent(self, on_day):
        return round(sum(r["cost"] for r in self.s.list("runs") if r["day"] == on_day), 4)

    def pr(self, issue):
        return self.s.get("prs", issue)

    def _save_pr(self, pr, status=None):
        pr = {k: v for k, v in pr.items() if not k.startswith("_")}
        self.s.put("prs", pr["issue"], pr, status=status or pr["status"])

    # ---------------------------------------------------------------- intake
    def issue_labelled(self, issue, label, delivery, by="dana"):
        """The GitHub webhook. Only the agent label starts a run; the delivery id makes a redelivery a no-op."""
        if label != self.s.setting("label"):
            return {"ignored": True}
        if issue not in self.issues:
            raise KeyError(issue)
        r = self.jobs.enqueue("agent.run", {"issue": issue, "mode": "new", "by": by}, key=f"run:{issue}:{delivery}")
        if not r["duplicate"]:
            self.audit.record(by, "issue.labelled", issue, {"label": label, "delivery": delivery}, USERS.get(by, {}).get("role"))
        else:
            log.info("webhook redelivered", extra={"ctx": {"issue": issue, "delivery": delivery}})
        return r

    def requeue(self, user, issue):
        """Run the agent again on an issue by hand (for example after a hand-off was fixed)."""
        self._require(user, "issue.queue")
        return self.jobs.enqueue("agent.run", {"issue": issue, "mode": "new", "by": user},
                                 key=f"run:{issue}:manual:{int(self.s.clock())}")

    # ---------------------------------------------------------------- jobs
    def _run(self, p):
        issue, now = p["issue"], self.s.clock()
        budget, est = float(self.s.setting("daily_budget")), float(self.s.setting("run_estimate"))
        today = self.spent(day(now))
        if today + est > budget + 1e-9:
            t = time.gmtime(now)
            nxt = calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, int(self.s.setting("run_hour")), 0, 0)) + 86400
            self.jobs.enqueue("agent.run", dict(p, deferred=True), key=f"run:{issue}:{p['mode']}:after:{day(nxt)}", delay=nxt - now)
            self.audit.record("budget", "run.deferred", issue, {"spent": today, "budget": budget, "until": fmt(nxt)})
            log.info("run deferred", extra={"ctx": {"issue": issue, "spent": today, "budget": budget}})
            return {"deferred": fmt(nxt)}
        sha = self.main_sha()
        self.adapters["Claude"].call("session", issue=issue, model="replay")
        with Workspace(self.main) as ws:
            res = run_ticket(self.issues[issue], ReplayModel.from_file(self.root / "recordings" / f"{issue}.json"), self.policy, ws)
        row = res.to_dict(self.policy)
        n = len([r for r in self.s.list("runs") if r["issue"] == issue]) + 1
        run = {"id": f"{issue}#{n}", "issue": issue, "n": n, "mode": p["mode"], "at": fmt(now), "day": day(now), "base": sha,
               "outcome": row["outcome"], "reason": row["reason"], "reason_kind": row["reason_kind"], "cost": row["cost"],
               "test_runs": row["test_runs"], "failed_test_runs": row["failed_test_runs"], "denials": row["denials"],
               "files": files_of(row["diff"]), "diff": row["diff"], "pr_text": row["pr"]}
        self.s.put("runs", run["id"], run, status=row["outcome"])
        self.audit.record("agent", "run.finished", issue, {"outcome": row["outcome"], "cost": row["cost"], "base": sha})
        if row["outcome"] == "draft_pr":
            self.jobs.enqueue("pr.open", {"issue": issue, "run": run["id"]}, key=f"pr:{issue}:{run['id']}")
        else:
            self._handoff(issue, row["reason_kind"], row["reason"], run["id"])
        return {"outcome": row["outcome"], "cost": row["cost"]}

    def _handoff(self, issue, kind, reason, ref):
        h = self.s.get("handoffs", issue)
        if h and h["_status"] == "open" and h["ref"] == ref:
            return
        self.s.put("handoffs", issue, {"issue": issue, "kind": kind, "reason": reason, "ref": ref, "assignee": "dana",
                                       "at": fmt(self.s.clock()), "taken_by": None, "note": ""}, status="open")
        self.audit.record("agent", "handoff", issue, {"kind": kind, "why": reason})
        self.notify(f"{issue} needs a person ({kind}): {reason.rstrip('.')}. Assigned to {USERS['dana']['name']}.", key=f"notify:handoff:{issue}:{ref}")

    def _open(self, p):
        issue, run = p["issue"], self.s.get("runs", p["run"])
        old = self.pr(issue)
        gh = self.adapters["GitHub"]
        if old and old["status"] != "merged":
            gh.call("update_pr", branch=branch(issue), base=run["base"])  # force-push the redone change to the same branch
            number = old["number"]
        else:
            number = gh.call("open_pr", branch=branch(issue), title=run["pr_text"]["title"], draft=True).get("number") or int(issue[3:]) - 60
        pr = {"issue": issue, "number": number, "branch": branch(issue), "title": run["pr_text"]["title"], "run": run["id"],
              "base": run["base"], "files": run["files"], "diff": run["diff"], "opened_at": (old or {}).get("opened_at") or fmt(self.s.clock()),
              "status": "checking", "acceptance": None, "approved_by": None, "history": (old or {}).get("history", []) + [
                  {"at": fmt(self.s.clock()), "what": "redone on the new main" if old else "draft PR opened", "base": run["base"]}]}
        self._save_pr(pr)
        self.audit.record("agent", "pr.updated" if old else "pr.opened", issue, {"branch": pr["branch"], "base": run["base"]})
        self.jobs.enqueue("acceptance.run", {"issue": issue, "base": run["base"]}, key=f"acc:{issue}:{run['id']}")
        return {"pr": number}

    def _apply(self, diff, extra_tests=None):
        """A fresh copy of main with the diff applied (strict, like git apply). None if it does not apply."""
        tmp = Path(tempfile.mkdtemp(prefix="ticketpilot-check-"))
        shutil.copytree(self.main, tmp, dirs_exist_ok=True, ignore=IGNORE)
        proc = subprocess.run(["patch", "-p1", "-s", "--fuzz=0", "--no-backup-if-mismatch", "-f"], input=diff, cwd=tmp,
                              capture_output=True, text=True)
        if proc.returncode != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            return None
        return tmp

    def _test(self, tmp, issue):
        ws = Workspace.__new__(Workspace)
        ws.root = tmp
        tests = ws.run_tests()
        src = self.root / "evals" / "acceptance" / f"test_{issue.lower().replace('-', '')}.py"
        (tmp / "acceptance").mkdir(exist_ok=True)
        shutil.copy(src, tmp / "acceptance" / src.name)
        acc = ws.run_tests("acceptance")
        return tests, acc

    def _acceptance(self, p):
        issue = p["issue"]
        pr = self.pr(issue)
        tmp = self._apply(pr["diff"])
        if tmp is None:
            raise Permanent("the PR no longer applies to main")
        try:
            tests, acc = self._test(tmp, issue)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        pr["acceptance"] = {"passed": acc["passed"], "summary": acc["summary"], "tests": tests["summary"], "base": self.main_sha()}
        pr["verdict"] = verdict("draft_pr", self.issues[issue]["expected"], acc["passed"])
        gh = self.adapters["GitHub"]
        if acc["passed"] and tests["passed"]:
            pr["status"] = "ready"
            gh.call("label", branch=pr["branch"], add="ready-for-review")
            self.audit.record("eval", "acceptance.passed", issue, {"summary": acc["summary"]})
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
    def approve(self, user, issue):
        self._require(user, "pr.approve")
        pr = self.pr(issue)
        if pr is None:
            raise KeyError(issue)
        if pr["status"] != "ready":
            self._refuse(user, "pr.approve", f"{issue} is {pr['status'].replace('_', ' ')}: only a PR that passed the hidden acceptance test on the current main can be approved")
        pr["approved_by"] = user
        pr["status"] = "approved"
        pr["history"].append({"at": fmt(self.s.clock()), "what": f"approved by {USERS[user]['name']}", "base": pr["base"]})
        self._save_pr(pr)
        self.adapters["GitHub"].call("review", branch=pr["branch"], state="APPROVE", by=user)
        self.audit.record(user, "pr.approved", issue, {}, USERS[user]["role"])
        return pr

    def merge(self, user, issue):
        self._require(user, "pr.merge")
        pr = self.pr(issue)
        if pr is None:
            raise KeyError(issue)
        if pr["status"] != "approved":
            self._refuse(user, "pr.merge", f"{issue} is {pr['status'].replace('_', ' ')}: it needs an approval first")
        busy = [j["payload"]["issue"] for j in self.jobs.list("queued") + self.jobs.list("running") if j["kind"] in ("pr.merge", "pr.recheck")]
        if busy:
            self._refuse(user, "pr.merge", f"{', '.join(sorted(set(busy)))} is merging or being re-checked; {issue} waits for the new main")
        if (pr.get("acceptance") or {}).get("base") != self.main_sha():
            self._refuse(user, "pr.merge", f"main has moved since {issue} was checked; wait for the re-check on the new main")
        r = self.jobs.enqueue("pr.merge", {"issue": issue, "by": user}, key=f"merge:{issue}")
        self.audit.record(user, "pr.merge.queued", issue, {}, USERS[user]["role"])
        return r

    def _merge(self, p):
        issue = p["issue"]
        pr = self.pr(issue)
        self.adapters["GitHub"].call("merge", branch=pr["branch"], method="squash", by=p["by"])
        before = self.main_sha()
        proc = subprocess.run(["patch", "-p1", "-s", "--fuzz=0", "--no-backup-if-mismatch", "-f"], input=pr["diff"], cwd=self.main,
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise Permanent("merge conflict on main")
        after = self.main_sha()
        pr["status"] = "merged"
        pr["merged_by"] = p["by"]
        pr["history"].append({"at": fmt(self.s.clock()), "what": f"merged by {USERS[p['by']]['name']}", "base": after})
        self._save_pr(pr)
        self.merges.append({"issue": issue, "at": fmt(self.s.clock()), "from": before, "to": after, "files": pr["files"]})
        self.audit.record(p["by"], "pr.merged", issue, {"main": after}, USERS[p["by"]]["role"])
        for other in self.s.list("prs"):
            if other["issue"] != issue and other["_status"] not in ("merged",) and set(other["files"]) & set(pr["files"]):
                self.jobs.enqueue("pr.recheck", {"issue": other["issue"], "main": after, "after": issue}, key=f"recheck:{other['issue']}:{after}")
        return {"main": after}

    def _recheck(self, p):
        issue = p["issue"]
        pr = self.pr(issue)
        tmp = self._apply(pr["diff"])
        entry = {"issue": issue, "after": p["after"], "main": p["main"], "at": fmt(self.s.clock())}
        if tmp is None:
            pr["status"] = "needs_rebase"
            pr["approved_by"] = None
            pr["history"].append({"at": entry["at"], "what": f"no longer applies after {p['after']}: the agent redoes it on the new main", "base": p["main"]})
            self._save_pr(pr)
            self.adapters["GitHub"].call("label", branch=pr["branch"], add="needs-rebase")
            self.audit.record("agent", "pr.conflict", issue, {"after": p["after"], "main": p["main"]})
            self.jobs.enqueue("agent.run", {"issue": issue, "mode": "rebase", "by": "agent"}, key=f"run:{issue}:rebase:{p['main']}")
            entry["result"] = "conflict"
        else:
            try:
                tests, acc = self._test(tmp, issue)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            ok = tests["passed"] and acc["passed"]
            pr["acceptance"] = {"passed": acc["passed"], "summary": acc["summary"], "tests": tests["summary"], "base": p["main"]}
            if not ok:
                pr["status"], pr["approved_by"] = "needs_changes", None
                self._handoff(issue, "acceptance", f"breaks on the new main after {p['after']}", f"recheck:{p['main']}")
            pr["history"].append({"at": entry["at"], "what": f"re-checked on the new main after {p['after']}: " + ("applies, tests and acceptance pass" if ok else "fails"), "base": p["main"]})
            self._save_pr(pr)
            self.audit.record("eval", "pr.rechecked", issue, {"after": p["after"], "main": p["main"], "ok": ok})
            entry["result"] = "ok" if ok else "fails"
        self.s.put("rechecks", f"{issue}:{p['main']}", entry)
        return entry

    # ---------------------------------------------------------------- hand-offs, settings, errors
    def take(self, user, issue, note=""):
        self._require(user, "handoff.take")
        h = self.s.get("handoffs", issue)
        if h is None or h["_status"] != "open":
            raise KeyError(issue)
        h = {k: v for k, v in h.items() if not k.startswith("_")}
        h["taken_by"], h["note"], h["taken_at"] = user, note, fmt(self.s.clock())
        self.s.put("handoffs", issue, h, status="taken")
        self.audit.record(user, "handoff.taken", issue, {"note": note}, USERS[user]["role"])
        return h

    def update_setting(self, user, key, value):
        self._require(user, "budget.set" if key in ("daily_budget", "run_estimate") else "settings.edit")
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        old = self.s.setting(key)
        self.s.set_setting(key, value)
        self.audit.record(user, "setting.changed", key, {"from": old, "to": value}, USERS[user]["role"])
        return {key: value}

    def error_action(self, user, job_id, action):
        self._require(user, "errors.manage")
        return (self.jobs.retry if action == "retry" else self.jobs.drop)(job_id, actor=user)

    def integrations(self):
        return [dict(a.status(), env=ENV[k]) for k, a in self.adapters.items()]

    def board(self):
        prs = {p["issue"]: p for p in self.s.list("prs")}
        hand = {h["issue"]: h for h in self.s.list("handoffs")}
        rows = []
        for iid, i in self.issues.items():
            runs = [r for r in self.s.list("runs") if r["issue"] == iid]
            pr, h = prs.get(iid), hand.get(iid)
            state = pr["_status"] if pr else ("handoff_" + h["_status"] if h else ("queued" if not runs else "running"))
            rows.append({"issue": iid, "title": i["title"], "state": state, "runs": len(runs),
                         "cost": round(sum(r["cost"] for r in runs), 4), "pr": pr and pr["number"]})
        return rows


def demo_run():
    """Mon 7 to Tue 8 Dec with a fake clock. Mon 09:00: Dana labels seven issues `agent-ok`; GitHub
    redelivers one webhook, which starts nothing. Runs go one by one against a $0.40 daily model
    budget; the last two wait for Tuesday 07:00. GitHub times out once opening the express PR and the
    job retries on the same branch. The hidden acceptance tests pass on three PRs. Kofi approves the
    free-shipping fix, is refused the merge (tech lead only), and Dana merges it at 14:00. The two open
    PRs on the same file are re-checked on the new main: the pounds PR still applies and passes; the
    express PR no longer applies, and the agent redoes it on the new main. Tue: the lowercase-country
    PR is green but fails its hidden acceptance test and goes to a person; Kofi is refused approving
    it. Dana merges express, is refused merging pounds until it is re-checked on the newer main, then
    merges it. Kofi and Dana take the hand-offs; Kofi is refused raising the budget; Lena raises it."""
    from .platform import logs
    logs.setup()
    clock = [float(T0)]
    adapters = {k: Mock(k) for k in ENV}
    seen = set()

    def open_pr(**kw):  # GitHub times out once on the express PR; the retry uses the same branch
        if kw["branch"] == "agent/sc-102" and kw["branch"] not in seen:
            seen.add(kw["branch"])
            raise ConnectionError("GitHub API: read timed out after 10s")
        return {"number": 40 + int(kw["branch"][-3:]) - 100}

    adapters["GitHub"].responses["open_pr"] = open_pr
    svc = Service(Store(clock=lambda: clock[0]), adapters)

    def attempt(fn, *a):
        try:
            return fn(*a)
        except (Forbidden, KeyError) as e:
            log.info("refused", extra={"ctx": {"action": fn.__name__, "why": str(e)}})

    def until(ts):
        while clock[0] < ts:
            svc.jobs.run_due()
            clock[0] += 60
        svc.jobs.run_due()

    until(at(7, 9))
    for n, iid in enumerate(["SC-101", "SC-102", "SC-103", "SC-104", "SC-105", "SC-106", "SC-107"]):
        svc.issue_labelled(iid, "agent-ok", f"d-7a{n + 1}")
    svc.issue_labelled("SC-101", "agent-ok", "d-7a1")  # GitHub redelivers the first webhook
    until(at(7, 11))
    attempt(svc.approve, "lena", "SC-101")
    svc.approve("kofi", "SC-101")
    attempt(svc.merge, "kofi", "SC-101")
    until(at(7, 14))
    svc.merge("dana", "SC-101")
    until(at(8, 10))
    attempt(svc.approve, "kofi", "SC-107")
    svc.approve("kofi", "SC-103")
    svc.approve("kofi", "SC-102")
    svc.merge("dana", "SC-103")
    attempt(svc.merge, "dana", "SC-102")
    until(at(8, 10, 30))
    svc.approve("kofi", "SC-102")
    svc.merge("dana", "SC-102")
    until(at(8, 11))
    svc.take("kofi", "SC-105", "Use Decimal with ROUND_HALF_UP; the agent tried round(), formatting and ceil.")
    svc.take("dana", "SC-104", "Applied the one-line change to the workflow by hand.")
    svc.take("dana", "SC-106", "Carrier key goes in the secret store first; then a plain ticket.")
    svc.take("kofi", "SC-107", "Strip the code before lowercasing; add the ' de ' case.")
    attempt(svc.update_setting, "kofi", "daily_budget", 1.0)
    until(at(8, 12))
    svc.update_setting("lena", "daily_budget", 0.60)
    return svc
