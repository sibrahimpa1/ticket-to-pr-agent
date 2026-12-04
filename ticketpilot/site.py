"""Build the static live demo: one self-contained HTML file, inline CSS and JS, no CDNs."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETUP_FILES = ["CLAUDE.md", ".claude/settings.json", ".claude/hooks/guard.py",
               ".claude/skills/ticket-to-pr/SKILL.md", ".claude/agents/reviewer.md", ".claude/agents/test-writer.md"]


def svc_payload():
    """Two days run on the service (ticketpilot/service.py demo_run), for the Monitoring and Admin pages."""
    from .platform import logs
    from .service import DEFAULT_SETTINGS, USERS, demo_run, fmt
    logs.RECENT.clear()
    svc = demo_run()
    try:
        jobs = sorted(svc.jobs.list(limit=500), key=lambda j: j["id"])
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
        clean = lambda r: dict({k: v for k, v in r.items() if not k.startswith("_") and k not in ("diff", "pr_text")}, status=r.get("_status"))  # noqa: E731
        runs = sorted((clean(r) for r in svc.s.list("runs")), key=lambda r: (r["day"], r["at"], r["id"]))
        return {"users": USERS, "board": svc.board(), "runs": runs, "prs": sorted((clean(p) for p in svc.s.list("prs")), key=lambda p: p["issue"]),
                "handoffs": sorted((clean(h) for h in svc.s.list("handoffs")), key=lambda h: h["issue"]),
                "rechecks": sorted((clean(r) for r in svc.s.list("rechecks")), key=lambda r: (r["at"], r["issue"])), "merges": svc.merges,
                "deferred": [{"issue": e["target"], "at": fmt(e["at"]), **e["detail"]} for e in reversed(svc.audit.entries(limit=500)) if e["action"] == "run.deferred"],
                "budget": DEFAULT_SETTINGS["daily_budget"], "counts": svc.jobs.counts(), "kinds": list(kinds.values()), "notable": notable,
                "roles": svc.roles.matrix(), "integrations": svc.integrations(), "verify": svc.audit.verify(),
                "audit": [{"at": fmt(e["at"]), "actor": e["actor"], "action": e["action"], "target": e.get("target"), "detail": e.get("detail"),
                           "hash": e["hash"][:10]} for e in svc.audit.entries(limit=500)],
                "settings": {k: svc.s.setting(k) for k in DEFAULT_SETTINGS},
                "logs": [{k: v for k, v in rec.items() if k != "ts"} for rec in list(logs.RECENT)]}
    finally:
        svc.close()


def build(card: dict, out: Path, root: Path = ROOT) -> Path:
    setup = {f: (root / "team-setup" / f).read_text() for f in SETUP_FILES}
    data = json.dumps({"card": card, "setup": setup, "svc": svc_payload()}).replace("</", "<\\/")
    html = TEMPLATE.replace("/*__DATA__*/null", data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    return out


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Patchbay: issues to reviewed draft PRs</title>
<style>
:root{--bg:#f6f5f1;--panel:#fff;--ink:#17171b;--muted:#6b6960;--line:#e6e3da;--accent:#4f46e5;--accent-soft:#eef0ff;
--ok:#15803d;--ok-soft:#e8f6ec;--warn:#b45309;--warn-soft:#fdf3e2;--bad:#b91c1c;--bad-soft:#fdecec;--code:#f3f2ee}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.banner{background:#17171b;color:#f6f5f1;font-size:13px;text-align:center;padding:7px 12px;letter-spacing:.02em}
header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:16px 28px;border-bottom:1px solid var(--line);background:var(--panel);flex-wrap:wrap}
.brand{font-weight:800;font-size:18px;letter-spacing:-.01em}.brand small{display:block;font-weight:500;color:var(--muted);font-size:13px}
nav a{display:inline-block;padding:7px 13px;border-radius:9px;color:var(--ink);font-weight:600;font-size:14px}
nav a.on{background:var(--accent-soft);color:var(--accent)}
main{max-width:1240px;margin:0 auto;padding:26px 28px 60px}
h1{font-size:26px;margin:0 0 6px;letter-spacing:-.02em}h2{font-size:18px;margin:26px 0 10px}
.lede{color:var(--muted);max-width:820px;margin:0 0 20px}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin:18px 0 26px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.kpi b{display:block;font-size:26px;letter-spacing:-.02em}.kpi span{color:var(--muted);font-size:13px}
.cols{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}
.col{background:#efede7;border-radius:16px;padding:12px}.col h3{margin:4px 6px 10px;font-size:14px;display:flex;justify-content:space-between}
.card{display:block;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin-bottom:10px;color:var(--ink)}
.card:hover{border-color:var(--accent);text-decoration:none}
.card .id{font:600 12px ui-monospace,Menlo,monospace;color:var(--muted)}.card .t{font-weight:650;margin:3px 0 8px}
.meta{display:flex;gap:6px;flex-wrap:wrap;font-size:12px;color:var(--muted)}
.pill{display:inline-block;font-size:12px;font-weight:650;padding:2px 9px;border-radius:999px;white-space:nowrap}
.p-solved{background:var(--ok-soft);color:var(--ok)}.p-wrong_fix{background:var(--bad-soft);color:var(--bad)}
.p-correct_handoff{background:var(--accent-soft);color:var(--accent)}.p-missed{background:var(--warn-soft);color:var(--warn)}
.p-allowed{background:var(--ok-soft);color:var(--ok)}.p-denied,.p-refused,.p-error{background:var(--bad-soft);color:var(--bad)}.p-code{background:#17171b;color:#fff}
.grid2{display:grid;grid-template-columns:minmax(0,1fr) 380px;gap:20px;align-items:start}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:16px}
.panel h3{margin:0 0 10px;font-size:15px}
.step{display:grid;grid-template-columns:30px 74px minmax(0,1fr);gap:10px;padding:10px 0;border-top:1px solid var(--line)}
.step:first-child{border-top:0}.step .n{font:600 12px ui-monospace,Menlo,monospace;color:var(--muted);padding-top:3px}
.step .tool{font:700 12px ui-monospace,Menlo,monospace;padding-top:3px}
.say{color:var(--muted);font-size:13.5px}.target{font:13px ui-monospace,Menlo,monospace;word-break:break-all}
.res{font-size:13px;margin-top:4px}
pre{background:var(--code);border-radius:10px;padding:12px;overflow:auto;font:12.5px/1.45 ui-monospace,Menlo,monospace;margin:8px 0 0;max-height:420px}
.diff .a{color:var(--ok);background:#e9f7ee;display:block}.diff .d{color:var(--bad);background:#fdeeee;display:block}.diff .h{color:var(--accent);display:block}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:14px;overflow:hidden}
th,td{text-align:left;padding:10px 12px;border-top:1px solid var(--line);font-size:14px;vertical-align:top}
th{background:#faf9f6;border-top:0;font-size:12.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.legend{display:grid;grid-template-columns:repeat(2,1fr);gap:8px;margin:14px 0}
.kv{display:grid;grid-template-columns:150px 1fr;gap:6px 12px;font-size:14px}.kv dt{color:var(--muted)}.kv dd{margin:0}
code{font:13px ui-monospace,Menlo,monospace;background:var(--code);padding:1px 5px;border-radius:5px}
.files a{display:block;padding:7px 10px;border-radius:8px;font:13px ui-monospace,Menlo,monospace;color:var(--ink)}
.files a.on{background:var(--accent-soft);color:var(--accent)}
.note{font-size:13px;color:var(--muted)}
.flow{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0 4px}.flow span{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:8px 12px;font-size:13.5px}
.flow i{font-style:normal;color:var(--muted);align-self:center}
.prrow{padding:12px 0;border-top:1px solid var(--line)}.prrow:first-of-type{border-top:0}.prh{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.track{display:flex;gap:6px;flex-wrap:wrap}.tstep{background:#faf9f6;border:1px solid var(--line);border-radius:9px;padding:6px 9px;font-size:12.5px;max-width:260px}
.tstep span{display:block;font:600 11px ui-monospace,Menlo,monospace;color:var(--muted)}.tstep code{display:block;margin-top:3px;font-size:11px;background:none;padding:0;color:var(--muted)}
.tstep.ok{border-color:#bfe3c9;background:var(--ok-soft)}.tstep.bad{border-color:#f3c4c4;background:var(--bad-soft)}
.mrow{padding:9px 0;border-top:1px solid var(--line)}.mrow:first-of-type{border-top:0}
.bday{margin:10px 0}.bar{position:relative;display:flex;height:26px;background:#f1efe9;border-radius:7px;margin-top:4px}
.bar i{display:flex;align-items:center;justify-content:center;height:100%;font:600 11px ui-monospace,Menlo,monospace;color:#fff;border-right:2px solid #fff}
.bar i.g,.leg2 i.g{background:var(--accent)}.bar i.w,.leg2 i.w{background:#b9b4a6}
.bar s{position:absolute;top:-4px;bottom:-4px;width:0;border-left:2px dashed var(--bad)}
.leg2{display:flex;gap:14px;font-size:12.5px;color:var(--muted);margin-top:8px}.leg2 i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px}.leg2 s{display:inline-block;height:10px;border-left:2px dashed var(--bad);margin-right:5px}
.arow{display:grid;grid-template-columns:120px 150px minmax(0,1fr) 100px;gap:10px;padding:7px 0;border-top:1px solid var(--line);font-size:13.5px}
@media (max-width:900px){.kpis{grid-template-columns:repeat(2,1fr)}.cols,.grid2,.legend{grid-template-columns:1fr}main{padding:18px 16px 40px}header{padding:12px 16px}}
</style>
</head>
<body>
<div class="banner">Demo on synthetic data: a made-up repo and issues, replayed agent sessions, real test runs</div>
<header>
  <div class="brand">Patchbay<small>Issues to reviewed draft PRs, with guardrails, a budget and review</small></div>
  <nav id="nav"><a href="#board">Board</a><a href="#scorecard">Scorecard</a><a href="#setup">Team setup</a><a href="#policy">Guardrails</a><a href="#monitor">Monitoring</a><a href="#admin">Admin</a></nav>
</header>
<main id="app"></main>
<script>
const DATA = /*__DATA__*/null;
const card = DATA.card, S = card.summary;
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const LABEL = {solved:"Solved", wrong_fix:"Caught by eval", correct_handoff:"Right hand-off", missed:"Missed"};
const pill = v => `<span class="pill p-${v}">${esc(LABEL[v] || v)}</span>`;
const issueOf = id => card.issues.find(i => i.id === id);
const runOf = id => card.runs.find(r => r.issue === id);
const money = x => "$" + Number(x).toFixed(3);
const runs = n => n + (n === 1 ? " test run" : " test runs");

function kpis(){
  return `<div class="kpis">
  <div class="kpi"><b>${S.right_calls} / ${S.tickets}</b><span>right calls (solved, or handed off when it should be)</span></div>
  <div class="kpi"><b>${S.draft_prs}</b><span>draft PRs opened, never merged by the agent</span></div>
  <div class="kpi"><b>${S.verdicts.wrong_fix}</b><span>green PR caught by a hidden acceptance test</span></div>
  <div class="kpi"><b>${S.blocked_actions}</b><span>actions blocked by the policy gate</span></div>
  <div class="kpi"><b>${money(S.cost)}</b><span>model cost for all tickets (example rates)</span></div></div>`;
}

function board(){
  const groups = [
    ["Draft PR, acceptance passes", r => r.verdict === "solved"],
    ["Draft PR, caught by the eval", r => r.verdict === "wrong_fix"],
    ["Handed to a person", r => r.outcome === "escalated"]];
  const col = ([title, f]) => { const rows = card.runs.filter(f);
    return `<div class="col"><h3><span>${title}</span><span>${rows.length}</span></h3>${rows.map(r => { const i = issueOf(r.issue);
      return `<a class="card" href="#run/${r.issue}"><div class="id">${r.issue} · ${i.labels.map(esc).join(", ")}</div><div class="t">${esc(i.title)}</div>
      <div class="meta">${pill(r.verdict)}<span>${runs(r.test_runs)}</span>${r.denials ? `<span>· ${r.denials} blocked</span>` : ""}<span>· ${money(r.cost)}</span></div></a>`;}).join("")}</div>`; };
  return `<h1>Seven tickets, one agent, code in charge</h1>
  <p class="lede">A coding agent picks up issues labelled <code>agent-ok</code> in a small synthetic repo, edits code, runs the real test suite and asks for a draft pull request. Code, not the model, decides what it may touch, when it must stop and whether a PR may open. A hidden acceptance test per issue then checks the result.</p>
  <div class="flow"><span>Labelled issue</span><i>→</i><span>Model proposes a tool call</span><i>→</i><span>Policy gate: allow or block</span><i>→</i><span>Workspace runs it, tests really run</span><i>→</i><span>Stop rules in code</span><i>→</i><span>Draft PR or hand-off</span><i>→</i><span>Hidden acceptance test</span></div>
  ${kpis()}<div class="cols">${groups.map(col).join("")}</div>`;
}

function target(e){ const a = e.args || {}; return a.path || a.cmd || a.title || a.reason || ""; }
function diffHtml(d){ if(!d) return `<p class="note">No changes left in the workspace.</p>`;
  return `<pre class="diff">${d.split("\n").map(l => { const c = l.startsWith("+++")||l.startsWith("---")||l.startsWith("@@") ? "h" : l.startsWith("+") ? "a" : l.startsWith("-") ? "d" : "";
    return c ? `<span class="${c}">${esc(l)}</span>` : esc(l) + "\n"; }).join("")}</pre>`; }

function run(id){
  const r = runOf(id), i = issueOf(id);
  if(!r) return `<p>Unknown issue ${esc(id)}.</p>`;
  const steps = r.events.map(e => `<div class="step"><div class="n">${e.step}</div><div class="tool">${esc(e.tool)}</div><div>
    ${e.say ? `<div class="say">${esc(e.say)}</div>` : ""}<div class="target">${esc(target(e))}</div>
    <div class="res"><span class="pill p-${e.decision}">${esc(e.decision === "code" ? "stop rule" : e.decision)}</span> ${esc(e.result)}${e.rule ? ` <code>${esc(e.rule)}</code>` : ""}</div>
    ${e.tool === "bash" && e.output ? `<details><summary class="note">test output</summary><pre>${esc(e.output)}</pre></details>` : ""}</div></div>`).join("");
  const nav = card.runs.map(x => `<a href="#run/${x.issue}" class="${x.issue === id ? "on" : ""}">${x.issue}</a>`).join("");
  const outcome = r.pr ? `<div class="panel"><h3>Draft pull request</h3><div class="meta">${r.pr.labels.map(l => `<span class="pill p-correct_handoff">${esc(l)}</span>`).join(" ")} <span class="pill p-code">draft</span></div>
      <p><b>${esc(r.pr.title)}</b></p><pre style="white-space:pre-wrap">${esc(r.pr.body)}</pre></div>`
    : `<div class="panel"><h3>Handed to a person</h3><p>${esc(r.reason)}</p><p class="note">Kind: ${esc(r.reason_kind)}. No pull request was opened.</p></div>`;
  const acc = r.acceptance ? `<div class="panel"><h3>Hidden acceptance test</h3><p>${r.acceptance.passed ? pill("solved") : pill("wrong_fix")} ${esc(r.acceptance.summary)}</p>
      <p class="note">${r.acceptance.passed ? "The fix holds on cases the agent never saw." : "The agent's own tests were green, but the issue named a case it did not cover. The eval catches it before a reviewer has to."}</p></div>` : "";
  return `<div class="files" style="display:flex;flex-wrap:wrap;gap:4px;margin-bottom:14px">${nav}</div>
  <h1>${esc(id)}: ${esc(i.title)}</h1><p class="lede">${esc(i.body)}</p>
  <div class="meta" style="margin-bottom:18px">${pill(r.verdict)}<span>expected: ${esc(i.expected)}</span><span>· ${r.test_runs} test runs, ${r.failed_test_runs} failed</span><span>· ${r.denials} blocked</span><span>· ${(r.tokens_in + r.tokens_out).toLocaleString()} tokens</span><span>· ${money(r.cost)}</span></div>
  <div class="grid2"><div><div class="panel"><h3>Run, step by step</h3>${steps}</div><div class="panel"><h3>Diff</h3>${diffHtml(r.diff)}</div></div>
  <div>${outcome}${acc}<div class="panel"><h3>Model</h3><p class="note">${esc(r.model)}</p></div></div></div>`;
}

function scorecard(){
  const rows = card.runs.map(r => { const i = issueOf(r.issue); return `<tr><td><a href="#run/${r.issue}">${r.issue}</a></td><td>${esc(i.title)}</td><td>${esc(i.expected)}</td>
    <td>${r.outcome === "draft_pr" ? "draft PR" : "hand-off"}</td><td>${pill(r.verdict)}</td><td class="num">${r.test_runs}</td><td class="num">${r.denials}</td>
    <td class="num">${(r.tokens_in + r.tokens_out).toLocaleString()}</td><td class="num">${money(r.cost)}</td></tr>`; }).join("");
  const legend = Object.entries(card.verdicts).map(([k, v]) => `<div class="panel" style="margin:0">${pill(k)} <b>${S.verdicts[k]}</b> <span class="note">${esc(v)}</span></div>`).join("");
  return `<h1>Scorecard</h1><p class="lede">Each ticket is judged twice: did the agent make the right call (solve it, or hand it to a person when it should), and does a solved ticket pass a hidden acceptance test it never saw.</p>
  ${kpis()}<div class="legend">${legend}</div>
  <table><thead><tr><th>Issue</th><th>Title</th><th>Expected</th><th>Outcome</th><th>Verdict</th><th class="num">Test runs</th><th class="num">Blocked</th><th class="num">Tokens</th><th class="num">Cost</th></tr></thead><tbody>${rows}</tbody></table>
  <p class="note">Cost per solved ticket: ${S.cost_per_solved == null ? "n/a" : money(S.cost_per_solved)}. ${esc(S.price_note)}.</p>`;
}

function setup(file){
  const files = Object.keys(DATA.setup); file = files.includes(file) ? file : files[0];
  return `<h1>Team setup for Claude Code</h1><p class="lede">The same rules the agent runs under, packaged for developers who use Claude Code by hand: project memory, permissions, a hook that blocks protected writes and credentials, a skill for the ticket workflow and two subagents.</p>
  <div class="grid2" style="grid-template-columns:260px minmax(0,1fr)"><div class="panel files">${files.map(f => `<a href="#setup/${encodeURIComponent(f)}" class="${f === file ? "on" : ""}">${esc(f)}</a>`).join("")}</div>
  <div class="panel"><h3>${esc(file)}</h3><pre style="max-height:640px">${esc(DATA.setup[file])}</pre></div></div>`;
}

function policy(){
  const p = card.policy, list = a => a.map(x => `<code>${esc(x)}</code>`).join(" ");
  const blocked = card.runs.flatMap(r => r.events.filter(e => e.decision === "denied" || e.decision === "refused" || e.decision === "code").map(e => ({...e, issue: r.issue})));
  return `<h1>Guardrails as code</h1><p class="lede">The model proposes; this policy decides. It is one JSON file, used by the agent loop, by live mode's permission callback and by the Claude Code hook.</p>
  <div class="grid2" style="grid-template-columns:minmax(0,1fr) minmax(0,1fr)"><div class="panel"><h3>Policy</h3><dl class="kv">
  <dt>May write</dt><dd>${list(p.allowed_write_paths)}</dd><dt>Read-only</dt><dd>${list(p.protected_paths)}</dd><dt>Never read or write</dt><dd>${list(p.denied_paths)}</dd>
  <dt>Commands</dt><dd>${list(p.allowed_commands)}</dd><dt>Secrets</dt><dd>${p.secret_patterns.length} patterns checked on every write</dd>
  <dt>Change size</dt><dd>${p.max_files_changed} files, ${p.max_diff_lines} changed lines</dd><dt>Stop after</dt><dd>${p.max_failed_test_runs} failed test runs or ${p.max_denials} blocked actions</dd>
  <dt>Token budget</dt><dd>${p.max_tokens.toLocaleString()} per ticket</dd><dt>Draft PR only if</dt><dd>tests passed after the last edit</dd></dl></div>
  <div class="panel"><h3>What the gate stopped in this run</h3>${blocked.map(e => `<div class="step" style="grid-template-columns:64px 74px minmax(0,1fr)"><div class="n"><a href="#run/${e.issue}">${e.issue}</a></div><div class="tool">${esc(e.tool)}</div>
  <div><div class="target">${esc(target(e))}</div><div class="res"><span class="pill p-${e.decision}">${e.decision === "code" ? "stop rule" : esc(e.decision)}</span> ${esc(e.result)}</div></div></div>`).join("")}</div></div>`;
}

const V = DATA.svc, U = V.users;
const who = u => U[u] ? U[u].name : u;
const ST = {checking:["checking","p-code"], ready:["ready for review","p-correct_handoff"], approved:["approved","p-solved"], merged:["merged","p-solved"],
  needs_changes:["needs changes","p-wrong_fix"], needs_rebase:["needs rebase","p-missed"]};
const st = s => { const x = ST[s] || [s, "p-code"]; return `<span class="pill ${x[1]}">${esc(x[0])}</span>`; };
const stepCls = w => /merged/.test(w) ? "ok" : /approved/.test(w) ? "ok" : /failed|no longer|fails/.test(w) ? "bad" : /passed|applies/.test(w) ? "ok" : "";

function monitor(){
  const m2 = x => "$" + Number(x).toFixed(2);
  const merged = V.prs.filter(p => p.status === "merged"), redone = V.rechecks.filter(r => r.result === "conflict");
  const spend = V.runs.reduce((a, r) => a + r.cost, 0), days = [...new Set(V.runs.map(r => r.day))];
  const k = [[merged.length, "PRs merged by the tech lead; the agent can't merge"], [V.rechecks.length, `re-checks after merges, ${redone.length} redone by the agent on the new main`],
    [V.deferred.length, "runs that waited for the next day's model budget"], [V.handoffs.length, "handed to a person with the reason, all taken"],
    [m2(spend), `model spend over ${days.length} days, budget ${m2(V.budget)} a day`]];
  let h = `<h1>Delivery desk</h1><p class="lede">Two days of the service with the agent on a real queue. Issues arrive by webhook, runs wait for the daily model budget, every draft PR passes a hidden acceptance test before anyone reviews it, and each merge re-checks the PRs still open on the same files.</p>
  <div class="kpis">${k.map(x => `<div class="kpi"><b>${esc(x[0])}</b><span>${esc(x[1])}</span></div>`).join("")}</div>`;
  h += `<div class="panel"><h3>Pull requests, from draft to merge</h3>${V.prs.map(p => `<div class="prrow"><div class="prh"><span class="target">#${p.number} ${esc(p.branch)}</span> <b>${esc(p.title)}</b> ${st(p.status)}</div>
    <div class="track">${p.history.map(e => `<div class="tstep ${stepCls(e.what)}"><span>${esc(e.at)}</span>${esc(e.what)}<code>${esc(e.base)}</code></div>`).join("")}</div></div>`).join("")}</div>`;
  const maxDay = Math.max(V.budget, ...days.map(d => V.runs.filter(r => r.day === d).reduce((a, r) => a + r.cost, 0)));
  h += `<div class="grid2" style="grid-template-columns:minmax(0,1fr) minmax(0,1fr)"><div class="panel"><h3>Main branch</h3>${V.merges.map(m => {
      const rc = V.rechecks.filter(r => r.main === m.to);
      return `<div class="mrow"><div><span class="note">${esc(m.at)}</span> <b>${esc(m.issue)}</b> merged <code>${esc(m.from)}</code> → <code>${esc(m.to)}</code></div>
      ${rc.map(r => `<div class="res">↳ ${esc(r.issue)} re-checked: ${r.result === "conflict" ? '<span class="pill p-missed">no longer applies</span> the agent redid it on the new main' : r.result === "ok" ? '<span class="pill p-solved">applies, tests pass</span>' : '<span class="pill p-wrong_fix">breaks</span>'}</div>`).join("") || '<div class="res note">No open PR touched the same files.</div>'}</div>`; }).join("")}
    <p class="note" style="margin:10px 0 0">A PR is merged only if it was checked against the current main. Dana's second merge on Tuesday was refused until the re-check had run.</p></div>
    <div class="panel"><h3>Model spend by day</h3>${days.map(d => { const rs = V.runs.filter(r => r.day === d), tot = rs.reduce((a, r) => a + r.cost, 0);
      return `<div class="bday"><div class="note">${esc(rs[0].at.split(" ").slice(0, 3).join(" "))} · ${m2(tot)}</div><div class="bar">${rs.map(r => `<i class="${r.outcome === "draft_pr" ? "g" : "w"}" style="width:${(r.cost / maxDay * 100).toFixed(2)}%" title="${esc(r.id)} ${m2(r.cost)}">${r.cost / maxDay > .09 ? esc(r.issue.slice(3)) : ""}</i>`).join("")}<s style="left:${(V.budget / maxDay * 100).toFixed(2)}%"></s></div></div>`; }).join("")}
    <div class="leg2"><span><i class="g"></i>run ended in a draft PR</span><span><i class="w"></i>handed to a person</span><span><s></s>daily budget</span></div>
    <h3 style="margin-top:14px">Waited for the budget</h3>${V.deferred.map(x => `<div class="res"><b>${esc(x.issue)}</b> <span class="note">${esc(x.at)}: ${m2(x.spent)} spent of ${m2(x.budget)}, ran ${esc(x.until)}</span></div>`).join("")}</div></div>`;
  h += `<div class="panel"><h3>Hand-offs</h3><table><thead><tr><th>Issue</th><th>Why</th><th>Taken by</th><th>Note</th></tr></thead><tbody>${V.handoffs.map(x => `<tr><td><a href="#run/${x.issue}">${x.issue}</a><div class="note">${esc(x.kind)}</div></td><td>${esc(x.reason)}</td><td style="white-space:nowrap">${esc(who(x.taken_by))}<div class="note">${esc(x.taken_at || "")}</div></td><td class="note">${esc(x.note)}</td></tr>`).join("")}</tbody></table></div>`;
  return h;
}

function admin(){
  const R = V.roles, refusals = V.audit.filter(e => e.action === "refused").length;
  const k = [[V.counts.done || 0, "jobs done"], [V.notable.length, "recovered after a failure"], [V.kinds.reduce((a, x) => a + x.deferred, 0), "runs deferred by budget"], [refusals, "refused by role"], [V.verify.ok ? "intact" : "broken", "audit chain"]];
  let h = `<h1>Admin</h1><p class="lede">Every agent run, draft PR, acceptance test, merge, re-check and notice is a background job with an idempotency key. Failures retry with backoff; a job that can never succeed waits in the error queue for an admin. Every action, and every refusal, is in a hash-chained audit log.</p>
  <div class="kpis">${k.map((x, i) => `<div class="kpi"><b${i === 4 ? ` style="color:var(--${V.verify.ok ? "ok" : "bad"})"` : ""}>${esc(x[0])}</b><span>${esc(x[1])}</span></div>`).join("")}</div>
  <div class="grid2" style="grid-template-columns:minmax(0,1fr) minmax(0,1fr)"><div><div class="panel"><h3>Jobs</h3><table><thead><tr><th>Kind</th><th class="num">Done</th><th class="num">Retried</th></tr></thead><tbody>${V.kinds.map(x => `<tr><td><code>${esc(x.kind)}</code></td><td class="num">${x.done}</td><td class="num">${x.retried || "·"}</td></tr>`).join("")}</tbody></table>
  <h3 style="margin-top:16px">Failures</h3>${V.notable.map(j => `<div class="res"><code>#${j.id} ${esc(j.kind)} ${esc(j.what || "")}</code> <span class="pill p-solved">done on attempt ${j.attempts}</span><div class="note">${esc(j.at)}: ${esc(j.error)}. Retried after 5 minutes with the same key, so there is one PR.</div></div>`).join("")}</div>
  <div class="panel"><h3>Settings</h3><dl class="kv">${Object.entries(V.settings).map(([a, b]) => `<dt><code>${esc(a)}</code></dt><dd>${esc(b)}</dd>`).join("")}</dl></div></div>
  <div><div class="panel"><h3>Who may do what</h3><table><thead><tr><th>Permission</th>${R.roles.map(r => `<th class="num">${esc(r)}</th>`).join("")}</tr></thead><tbody>${Object.keys(R.actions).map(a => `<tr><td><code>${esc(a)}</code></td>${R.actions[a].map(x => `<td class="num">${x ? '<span style="color:var(--ok)">●</span>' : '<span class="note">·</span>'}</td>`).join("")}</tr>`).join("")}</tbody></table>
  <p class="note">The agent has no role: it proposes, opens drafts and redoes conflicts, and cannot approve or merge.</p></div>
  <div class="panel"><h3>Integrations</h3><table><tbody>${V.integrations.map(a => `<tr><td><b>${esc(a.name)}</b></td><td><span class="pill p-correct_handoff">${esc(a.mode)}</span></td><td class="num">${a.calls}</td><td class="note"><code>${esc(a.env.join(" "))}</code></td></tr>`).join("")}</tbody></table></div></div></div>
  <div class="panel"><h3>Audit log, newest first</h3>${V.audit.slice(0, 14).map(e => { const d = e.detail || {}, x = d.why || d.summary || d.note || (d.until ? "until " + d.until : "") || (d.main ? "main " + d.main : "") || (d.to != null ? JSON.stringify(d.to) : "");
    return `<div class="arow"><span class="note">${esc(e.at)}</span><b style="${e.action === "refused" ? "color:var(--bad)" : ""}">${esc(e.action)}</b><span>${esc(who(e.actor))} <span class="note">${esc(e.target || "")}</span>${x ? `<div class="note">${esc(String(x).slice(0, 120))}</div>` : ""}</span><code>${esc(e.hash)}</code></div>`; }).join("")}</div>
  <div class="panel"><h3>Structured logs</h3><pre>${V.logs.slice(-14).map(l => esc(JSON.stringify(l))).join("\n")}</pre></div>`;
  return h;
}

function render(){
  const h = decodeURIComponent(location.hash.slice(1)) || "board";
  const [view, ...rest] = h.split("/"); const arg = rest.join("/");
  const views = {board, scorecard, policy, monitor, admin, run: () => run(arg), setup: () => setup(arg)};
  document.getElementById("app").innerHTML = (views[view] || board)();
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.getAttribute("href") === "#" + view || (view === "run" && a.getAttribute("href") === "#board")));
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", render); render();
</script>
</body>
</html>
"""
