"""Build the static live demo: one self-contained HTML file, inline CSS and JS, no CDNs."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETUP_FILES = ["CLAUDE.md", ".claude/settings.json", ".claude/hooks/guard.py",
               ".claude/skills/ticket-to-pr/SKILL.md", ".claude/agents/reviewer.md", ".claude/agents/test-writer.md"]


def build(card: dict, out: Path, root: Path = ROOT) -> Path:
    setup = {f: (root / "team-setup" / f).read_text() for f in SETUP_FILES}
    data = json.dumps({"card": card, "setup": setup}).replace("</", "<\\/")
    html = TEMPLATE.replace("/*__DATA__*/null", data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    return out


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ticket to PR agent: demo</title>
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
@media (max-width:900px){.kpis{grid-template-columns:repeat(2,1fr)}.cols,.grid2,.legend{grid-template-columns:1fr}main{padding:18px 16px 40px}header{padding:12px 16px}}
</style>
</head>
<body>
<div class="banner">Demo on synthetic data: a made-up repo and issues, replayed agent sessions, real test runs</div>
<header>
  <div class="brand">Ticket to PR agent<small>Claude Code for your dev team, with guardrails and review</small></div>
  <nav id="nav"><a href="#board">Board</a><a href="#scorecard">Scorecard</a><a href="#setup">Team setup</a><a href="#policy">Guardrails</a></nav>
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

function render(){
  const h = decodeURIComponent(location.hash.slice(1)) || "board";
  const [view, ...rest] = h.split("/"); const arg = rest.join("/");
  const views = {board, scorecard, policy, run: () => run(arg), setup: () => setup(arg)};
  document.getElementById("app").innerHTML = (views[view] || board)();
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.getAttribute("href") === "#" + view || (view === "run" && a.getAttribute("href") === "#board")));
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", render); render();
</script>
</body>
</html>
"""
