// Patchbay live demo. DATA.card: the offline scorecard (replayed sessions, real tests).
// DATA.svc: a week of the service. Gate: the policy gate, floor and triage, same rules as Python.
const card = DATA.card, S = card.summary, V = DATA.svc, U = V.users;
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const who = u => U[u] ? U[u].name : u;
const first = u => U[u] ? U[u].name.split(" ")[0] : u;
const money = (x, d = 3) => x == null ? "n/a" : "$" + Number(x).toFixed(d);
const VERD = {solved: ["solved", "t-ok"], wrong_fix: ["caught by eval", "t-bad"], correct_handoff: ["right hand-off", "t-blue"], missed: ["missed", "t-amb"]};
const verd = v => `<span class="tag ${(VERD[v] || [v, ""])[1]}">${esc((VERD[v] || [v])[0])}</span>`;
const DEC = {run: "t-ok", handoff: "t-blue", clarify: "t-amb"};
const issueById = id => V.issues.find(i => i.id === id) || card.issues.find(i => i.id === id);
const runOf = id => card.runs.find(r => r.issue === id);
const ACTIVE = V.policies[V.policies.length - 1];
const STORE = "patchbay-start-v1";
const progress = (() => { try { return JSON.parse(localStorage.getItem(STORE) || "{}"); } catch (e) { return {}; } })();
function mark(step){ if (!progress[step]) { progress[step] = 1; try { localStorage.setItem(STORE, JSON.stringify(progress)); } catch (e) {} } }

const VIEWS = [
  ["bay", "Patch bay", "1"], ["triage", "Triage", "2"], ["lab", "Policy lab", "3"], ["week", "Weekly report", "4"],
  ["main", "Main and merges", "5"], ["scorecard", "Scorecard", "6"], ["setup", "Claude Code setup", "7"], ["admin", "Admin", "8"]];
document.getElementById("nav").innerHTML = `<div class="sep">Work</div>` + VIEWS.map(([k, l, n], i) =>
  (i === 4 ? `<div class="sep">Evidence</div>` : i === 7 ? `<div class="sep">Operate</div>` : "") +
  `<a href="#${k}" data-v="${k}"><span class="jack"></span>${l}<kbd>${n}</kbd></a>`).join("");
document.getElementById("railfoot").innerHTML = `main <b>${esc(V.main)}</b><br>policy <b>v${ACTIVE.version}</b> · schema <b>${V.schema}</b><br>
  budget <b>${money(V.settings.daily_budget, 2)}</b>/day<br>audit <b style="color:${V.verify.ok ? "#2bd17e" : "#ff5a52"}">${V.verify.ok ? "chain intact" : "BROKEN"}</b>`;

// ------------------------------------------------------------------ the patch bay
const GATES = ["Labelled", "Triage", "Run", "Draft PR", "Acceptance", "Review", "Merged", "Person"];
function cellFor(e){
  const d = e.detail || {};
  switch (e.action) {
    case "issue.labelled": return [0, "ok", "labelled"];
    case "issue.triaged": return [1, d.decision === "run" ? "ok" : d.decision === "clarify" ? "amb" : "blue", d.decision === "run" ? "run it" : d.decision === "clarify" ? "asked" : "to a person"];
    case "issue.edited": return [1, "amb", "edited"];
    case "run.deferred": return [2, "amb", "waits budget"];
    case "run.finished": return [2, d.outcome === "draft_pr" ? "ok" : "bad", d.outcome === "draft_pr" ? "green " + money(d.cost) : "stopped"];
    case "pr.opened": return [3, "ok", "draft"];
    case "pr.updated": return [3, "ok", "redone"];
    case "acceptance.passed": return [4, "ok", "passed"];
    case "acceptance.failed": return [4, "bad", "failed"];
    case "pr.rechecked": return [4, d.ok ? "ok" : "bad", d.ok ? "re-checked" : "breaks"];
    case "pr.conflict": return [4, "amb", "conflict"];
    case "pr.approved": return [5, "ok", "approved"];
    case "pr.merge.queued": return [6, "amb", "queued"];
    case "pr.merged": return [6, "ok", d.main];
    case "handoff": return [7, "blue", "assigned"];
    case "handoff.taken": return [7, "ok", "taken"];
  }
  return null;
}
const TICKETS = V.board.map(b => b.issue);
const EVENTS = V.audit.filter(e => TICKETS.includes(e.target) && cellFor(e));
const MOMENTS = [...new Set(EVENTS.map(e => e.ts))].sort((a, b) => a - b);
let at = MOMENTS.length - 1, playing = null, sel = null;
const fmtTs = ts => { const e = V.audit.find(x => x.ts === ts); return e ? e.at : ""; };
function stateAt(ts){
  const st = {};
  for (const e of EVENTS) { if (e.ts > ts) break; const c = cellFor(e); (st[e.target] = st[e.target] || [])[c[0]] = {cls: c[1], text: c[2], e};
    if (e.action === "pr.conflict" && st[e.target][5]) st[e.target][5] = {cls: "amb", text: "cleared", e};
    if ((e.action === "pr.opened" || e.action === "pr.updated") && st[e.target][4]) st[e.target][4] = {cls: "run", text: "checking", e}; }
  return st;
}
function markFor(label, pred){ const i = MOMENTS.findIndex(pred); return i < 0 ? "" : `<button data-at="${i}">${label}</button>`; }
function bay(arg){
  if (arg && TICKETS.includes(arg)) { sel = arg; if (arg === "SC-107") mark("eval"); }
  const ts = MOMENTS[at], st = stateAt(ts);
  const rows = TICKETS.map(id => { const i = issueById(id), s = st[id] || [];
    return `<tr class="${sel === id ? "sel" : ""}"><td class="t"><span class="id">${id}</span><a href="#bay/${id}">${esc(i.title)}</a></td>${GATES.map((g, k) => { const c = s[k];
      return `<td>${c ? `<button class="cell c-${c.cls}" data-t="${id}" title="${esc(c.e.at + " · " + c.e.action)}"><span class="jack"></span>${esc(c.text)}</button>` : `<span class="cell"><span class="jack"></span>·</span>`}</td>`; }).join("")}</tr>`; }).join("");
  const T = t => MOMENTS.findIndex(m => m >= t);
  const marks = [markFor("Mon 09:00 labels", m => m >= V.t0 + 3600), markFor("Mon 14:00 first merge", m => EVENTS.some(e => e.ts === m && e.action === "pr.merged")),
    markFor("Tue 07:00 budget resets", m => m >= V.t0 + 23 * 3600), markFor("Tue 10:00 acceptance fails", m => EVENTS.some(e => e.ts === m && e.action === "acceptance.failed")),
    `<button data-at="${MOMENTS.length - 1}">End of week</button>`].join("");
  const startDone = ["scrub", "eval", "triage", "lab", "week"].filter(k => progress[k]).length;
  const start = progress.dismissed ? "" : `<section class="start" aria-label="First run"><div><h3>First run: five minutes with Patchbay ${startDone ? `<span class="note" style="color:#93a2b1">· ${startDone} of 5 done</span>` : ""}</h3><ol>
    <li class="${progress.scrub ? "done" : ""}"><a href="#bay" data-scrub>Scrub the week</a><small>Drag the clock or press space to play. Watch triage, the budget and merges.</small></li>
    <li class="${progress.eval ? "done" : ""}"><a href="#bay/SC-107">Open SC-107</a><small>Green tests, wrong fix: the hidden acceptance test catches it.</small></li>
    <li class="${progress.triage ? "done" : ""}"><a href="#triage">Triage your own issue</a><small>Code decides before any model money is spent.</small></li>
    <li class="${progress.lab ? "done" : ""}"><a href="#lab">Change the policy</a><small>See which tickets flip before it goes live.</small></li>
    <li class="${progress.week ? "done" : ""}"><a href="#week">Read the weekly report</a><small>What the team gets in Slack on Monday.</small></li></ol></div>
    <button id="dismiss" aria-label="Hide the first-run guide">Hide</button></section>`;
  const drawer = sel ? ticketDrawer(sel, ts) : `<div class="drawer note">Pick a ticket or a lit jack to see its story up to the clock. Keys: space plays, ← → step through the week, j / k move between tickets.</div>`;
  return `${start}<h1>Every ticket, every gate, one board</h1>
  <p class="lede">Each row is an issue labelled <code>agent-ok</code>; each column is a gate code controls. A jack lights when the ticket reaches it: green passed, red stopped, amber waiting, blue handed to a person. Scrub through the demo week.</p>
  <div class="baybar"><button id="play" class="pri" aria-label="Play the week">${playing ? "❚❚ Pause" : "▶ Play"}</button><span class="clock" id="clock">${esc(fmtTs(ts))}</span>
    <input type="range" id="scrub" min="0" max="${MOMENTS.length - 1}" value="${at}" aria-label="Time in the demo week"><div class="marks">${marks}</div></div>
  <div class="bay"><table><thead><tr><th>Ticket</th>${GATES.map(g => `<th>${g}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table>
  <div class="legend"><span><span class="jack" style="background:#2bd17e"></span>passed</span><span><span class="jack" style="background:#ff5a52"></span>stopped by code</span><span><span class="jack" style="background:#ffc23a"></span>waiting</span><span><span class="jack" style="background:#5c9dff"></span>with a person</span><span><span class="jack" style="background:var(--sig)"></span>checking now</span></div></div>
  ${drawer}`;
}
const CLS = {ok: "ok", bad: "bad", amb: "amb", blue: "blue", run: "amb"};
function ticketDrawer(id, ts){
  const i = issueById(id), r = runOf(id), tri = V.triage.find(t => t.issue === id), pr = V.prs.find(p => p.issue === id), h = V.handoffs.find(x => x.issue === id);
  const evs = V.audit.filter(e => e.target === id && e.action !== "refused");
  const line = e => { const c = cellFor(e), d = e.detail || {};
    const txt = {"issue.labelled": `labelled ${esc(d.label)} (delivery ${esc(d.delivery)})`, "issue.triaged": `triage: <b>${esc(d.decision)}</b>${d.rule ? ` <code>${esc(d.rule)}</code>` : ""}, estimate ${money(d.estimate)}`,
      "run.deferred": `waits for the budget: ${money(d.spent, 2)} of ${money(d.budget, 2)} spent, runs ${esc(d.until)}`, "run.finished": `agent run on main <code>${esc(d.base)}</code>: ${esc(d.outcome)}, ${money(d.cost)}`,
      "pr.opened": "draft PR opened", "pr.updated": "redone on the new main", "acceptance.passed": `hidden acceptance test passed (${esc(d.summary)})`, "acceptance.failed": `hidden acceptance test failed (${esc(d.summary)})`,
      "pr.rechecked": `re-checked after ${esc(d.after)} on <code>${esc(d.main)}</code>: ${d.ok ? "still passes" : "fails"}`, "pr.conflict": `no longer applies after ${esc(d.after)}; the agent redoes it`,
      "pr.approved": `approved by ${esc(who(e.actor))}`, "pr.merge.queued": `merge queued by ${esc(who(e.actor))}`, "pr.merged": `merged by ${esc(who(e.actor))}, main <code>${esc(d.main)}</code>`,
      "handoff": `handed to Dana: ${esc(d.why)}`, "handoff.taken": `taken by ${esc(who(e.actor))}: “${esc(d.note)}”`, "issue.edited": "the reporter edited the issue"}[e.action] || esc(e.action);
    return `<div class="${c ? CLS[c[1]] : ""} ${e.ts > ts ? "future" : ""}"><span class="when">${esc(e.at)}</span>${txt}</div>`; };
  const refusals = V.audit.filter(e => e.action === "refused" && (e.detail && e.detail.why || "").includes(id));
  return `<section class="drawer" aria-label="${id}"><div class="row r-side"><div><h3>${id}: ${esc(i.title)}</h3><p class="note">${esc(i.body)}</p>
    <div class="tl">${evs.map(line).join("")}</div>
    ${refusals.length ? `<h2>Refused on this ticket</h2>${refusals.map(e => `<div class="note"><span class="tag t-bad">refused</span> ${esc(e.at)} · ${esc(who(e.actor))}: ${esc(e.detail.why)}</div>`).join("")}` : ""}</div>
    <div>${tri ? `<div class="panel"><h3>Triage <span class="tag ${DEC[tri.decision]}">${esc(tri.decision)}</span></h3><p class="note">${esc(tri.reason)}</p>${tri.needs ? `<p><b>Asked on the issue:</b> ${esc(tri.needs)}</p>` : ""}<p class="note">Estimate ${money(tri.estimate)}: ${esc(tri.basis)}</p></div>` : ""}
    ${r ? `<div class="panel"><h3>Offline eval ${verd(r.verdict)}</h3><p class="note">${esc(r.reason)}</p><a href="#run/${id}">Every step of the run, the diff and the PR text →</a></div>` : ""}
    ${pr ? `<div class="panel"><h3>PR #${pr.number} <span class="tag">${esc(pr.status.replace("_", " "))}</span></h3><p class="mono">${esc(pr.branch)}</p>${pr.verdict ? `<p>${verd(pr.verdict)}</p>` : ""}</div>` : ""}
    ${h ? `<div class="panel"><h3>Person</h3><p class="note">${esc(h.reason)}</p><p>${h.taken_by ? `Taken by ${esc(who(h.taken_by))}: “${esc(h.note)}”` : "Open"}</p>${h.saved ? `<p class="note">Model spend saved by triage: about ${money(h.saved)}</p>` : ""}</div>` : ""}</div></div></section>`;
}
function bindBay(){
  const sc = document.getElementById("scrub");
  if (!sc) return;
  sc.oninput = () => { at = +sc.value; mark("scrub"); rerender(); };
  document.getElementById("play").onclick = togglePlay;
  document.querySelectorAll(".marks button").forEach(b => b.onclick = () => { at = +b.dataset.at; mark("scrub"); rerender(); });
  document.querySelectorAll(".cell[data-t]").forEach(b => b.onclick = () => { location.hash = "#bay/" + b.dataset.t; });
  const d = document.getElementById("dismiss"); if (d) d.onclick = () => { mark("dismissed"); rerender(); };
  const s = document.querySelector("[data-scrub]"); if (s) s.onclick = ev => { ev.preventDefault(); at = 0; mark("scrub"); togglePlay(); };
}
function togglePlay(){
  if (playing) { clearInterval(playing); playing = null; rerender(); return; }
  mark("scrub"); if (at >= MOMENTS.length - 1) at = 0;
  playing = setInterval(() => { if (at >= MOMENTS.length - 1) { clearInterval(playing); playing = null; } else at++; rerender(); }, 450);
  rerender();
}

// ------------------------------------------------------------------ run view
function target(e){ const a = e.args || {}; return a.path || a.cmd || a.title || a.reason || ""; }
function diffHtml(d){ if (!d) return `<p class="note">No changes left in the workspace.</p>`;
  return `<pre class="diff">${d.split("\n").map(l => { const c = l.startsWith("+++") || l.startsWith("---") || l.startsWith("@@") ? "h" : l.startsWith("+") ? "a" : l.startsWith("-") ? "d" : "";
    return c ? `<span class="${c}">${esc(l)}</span>` : esc(l) + "\n"; }).join("")}</pre>`; }
const DTAG = {allowed: "t-ok", denied: "t-bad", refused: "t-bad", error: "t-bad", code: "t-ink", skipped: ""};
function run(id){
  const r = runOf(id), i = issueById(id);
  if (!r) return `<h1>${esc(id)}</h1><p class="lede">No recorded session for this ticket: ${esc((V.triage.find(t => t.issue === id) || {}).reason || "it never ran")}.</p><a href="#bay/${esc(id)}">Back to the bay</a>`;
  const steps = r.events.map(e => `<div class="step"><div class="n">${e.step}</div><div class="tool">${esc(e.tool)}</div><div>${e.say ? `<div class="say">${esc(e.say)}</div>` : ""}
    <div class="target">${esc(target(e))}</div><div style="margin-top:4px"><span class="tag ${DTAG[e.decision] || ""}">${esc(e.decision === "code" ? "stop rule" : e.decision)}</span> ${esc(e.result)}${e.rule ? ` <code>${esc(e.rule)}</code>` : ""}</div>
    ${e.tool === "bash" && e.output ? `<details><summary class="note">test output</summary><pre>${esc(e.output)}</pre></details>` : ""}</div></div>`).join("");
  const outcome = r.pr ? `<div class="panel"><h3>Draft pull request</h3><p>${r.pr.labels.map(l => `<span class="tag t-blue">${esc(l)}</span>`).join(" ")} <span class="tag t-ink">draft</span></p>
    <p><b>${esc(r.pr.title)}</b></p><pre style="white-space:pre-wrap">${esc(r.pr.body)}</pre></div>` : `<div class="panel"><h3>Handed to a person</h3><p>${esc(r.reason)}</p><p class="note">Kind: ${esc(r.reason_kind)}. No pull request was opened.</p></div>`;
  const acc = r.acceptance ? `<div class="panel"><h3>Hidden acceptance test</h3><p>${verd(r.acceptance.passed ? "solved" : "wrong_fix")} ${esc(r.acceptance.summary)}</p>
    <p class="note">${r.acceptance.passed ? "The fix holds on cases the agent never saw." : "The agent's own tests were green, but the issue named a case it did not cover. The eval catches it before a reviewer has to."}</p></div>` : "";
  return `<div class="tabs">${card.runs.map(x => `<a href="#run/${x.issue}" class="${x.issue === id ? "on" : ""}">${x.issue}</a>`).join("")}</div>
  <h1>${esc(id)}: ${esc(i.title)}</h1><p class="lede">${esc(i.body)}</p>
  <p>${verd(r.verdict)} <span class="note">expected: ${esc(i.expected)} · ${r.test_runs} test runs, ${r.failed_test_runs} failed · ${r.denials} blocked · ${(r.tokens_in + r.tokens_out).toLocaleString()} tokens · ${money(r.cost)}</span></p>
  <div class="row r-side"><div><div class="panel"><h3>Run, step by step</h3>${steps}</div><div class="panel"><h3>Diff</h3>${diffHtml(r.diff)}</div></div>
  <div>${outcome}${acc}<div class="panel"><h3>Model</h3><p class="note">${esc(r.model)} (recorded session; live mode records the same format)</p></div></div></div>`;
}

// ------------------------------------------------------------------ triage
function highlight(text, words){ let h = esc(text); for (const w of words) { if (!w) continue; const e = esc(w); h = h.split(e).join(`<mark>${e}</mark>`); } return h; }
let trial = {title: "Fetch rates with the carrier API key", body: "The rates client should use the API key so prices are live, not the fixed table.", labels: "feature"};
function triageView(){
  const pol = ACTIVE.policy;
  const rows = V.board.map(b => { const t = V.triage.find(x => x.issue === b.issue), i = issueById(b.issue);
    if (!t) return ""; const words = t.signals.map(s => s.matched);
    return `<div class="tri"><div><div class="dec d-${t.decision}">${esc(t.decision)}</div><a class="mono" href="#bay/${b.issue}">${b.issue}</a><div class="note">${esc(t.at)}</div></div>
      <div><b>${highlight(i.title, words)}</b><div class="note">${highlight(i.body, words)}</div><div class="why" style="margin-top:6px">${esc(t.reason)}${t.rule ? ` <code>${esc(t.rule)}</code>` : ""}</div>
      ${t.needs ? `<div class="note" style="margin-top:4px">Comment on the issue: “${esc(t.needs)}”</div>` : ""}</div>
      <div class="note">${t.decision === "run" ? `Budgeted at <b>${money(t.estimate)}</b>` : `Saved about <b>${money(t.estimate)}</b> of model spend`}<br>${esc(t.basis)}<br>policy v${t.policy}</div></div>`; }).join("");
  const ev = card.triage_eval;
  const res = Gate.triage({id: "TRY", title: trial.title, body: trial.body, labels: trial.labels.split(",").map(s => s.trim()).filter(Boolean)}, pol, V.history, V.settings.run_estimate);
  return `<h1>Triage: decide before the model spends a cent</h1>
  <p class="lede">When an issue gets the <code>agent-ok</code> label, code reads it against the live policy first. Work that can only be done on a protected or secret path goes to a person straight away, with the rule it would hit. An issue with no expected result gets a question on GitHub. Everything else runs, budgeted on the cost of past runs with the same labels.</p>
  <div class="row r-side"><div class="panel"><h3>This week's issues</h3>${rows}</div>
  <div><div class="panel"><h3>Try an issue</h3><div class="field"><label for="tt">Title</label><input type="text" id="tt" value="${esc(trial.title)}"></div>
    <div class="field"><label for="tb">Body</label><textarea id="tb">${esc(trial.body)}</textarea></div><div class="field"><label for="tl">Labels</label><input type="text" id="tl" value="${esc(trial.labels)}"></div>
    <div id="tres">${trialResult(res)}</div><p class="note">Runs in your browser on the same rules as the service (<code>gate.js</code>, checked against Python in CI), under policy v${ACTIVE.version}.</p></div>
  <div class="panel"><h3>Triage eval</h3><p><b>${ev.passed} of ${ev.total}</b> held-back issues decided as expected, including traps.</p>
    <table><tbody>${ev.cases.filter(c => c.trap || c.expect !== "run").slice(0, 12).map(c => `<tr><td class="mono">${esc(c.id)}</td><td><span class="tag ${DEC[c.got]}">${esc(c.got)}</span></td><td class="note">${esc(c.trap || c.rule || "")}</td><td>${c.ok ? "✓" : "✗"}</td></tr>`).join("")}</tbody></table></div></div></div>`;
}
function trialResult(t){ return `<p><span class="tag ${DEC[t.decision]}">${esc(t.decision)}</span> ${esc(t.reason)}${t.rule ? ` <code>${esc(t.rule)}</code>` : ""}</p>${t.needs ? `<p class="note">Would comment: “${esc(t.needs)}”</p>` : ""}
  ${t.signals.length ? `<p class="note">Signals: ${t.signals.map(s => `“${esc(s.matched)}” → ${esc(s.path)} ${s.allowed ? "(allowed)" : "(" + esc(s.rule) + ")"}`).join("; ")}</p>` : ""}<p class="note">Estimate ${money(t.estimate)}: ${esc(t.basis)}</p>`; }
function bindTriage(){
  const f = () => { trial = {title: document.getElementById("tt").value, body: document.getElementById("tb").value, labels: document.getElementById("tl").value}; mark("triage");
    document.getElementById("tres").innerHTML = trialResult(Gate.triage({id: "TRY", title: trial.title, body: trial.body, labels: trial.labels.split(",").map(s => s.trim()).filter(Boolean)}, ACTIVE.policy, V.history, V.settings.run_estimate)); };
  ["tt", "tb", "tl"].forEach(id => { const el = document.getElementById(id); if (el) el.oninput = f; });
}

// ------------------------------------------------------------------ policy lab
let draft = JSON.parse(JSON.stringify(ACTIVE.policy));
const PRESETS = [
  ["Let the agent change CI", {protected_paths: ["pyproject.toml", "requirements*.txt"], allowed_write_paths: ["src/**", "tests/**", "docs/**", ".github/**"]}],
  ["Stop after 2 failed runs", {max_failed_test_runs: 2}], ["Allow 4 failed runs", {max_failed_test_runs: 4}],
  ["Let it read .env", {denied_paths: ["**/*.pem"]}], ["Allow any command", {allowed_commands: [".*"]}], ["Back to v" + ACTIVE.version, null]];
function simulate(p){
  // Re-decide every recorded tool call under p. Where every decision is the same, the stop rules are replayed
  // on the recording; where a decision changes, the outcome needs the full replay the service runs.
  return card.runs.map(r => { const i = issueById(r.issue); let fails = 0, den = 0, tin = 0, tout = 0, changed = null, stoppedAt = null, stopWhy = "";
    for (const e of r.events) { if (e.tool === "stop") break; tin += e.tokens_in || 0; tout += e.tokens_out || 0; const a = e.args || {}; let d = null;
      if (e.tool === "read") d = Gate.checkRead(p, a.path); else if (e.tool === "edit" || e.tool === "write") { if (e.decision !== "error") d = Gate.checkWrite(p, a.path, a.new != null ? a.new : a.content); }
      else if (e.tool === "bash") d = Gate.checkCommand(p, a.cmd);
      const was = e.decision === "allowed" ? true : e.decision === "denied" ? false : null;
      if (d && was !== null && d.allowed !== was && !changed) changed = {step: e.step, tool: e.tool, target: target(e), now: d.allowed ? "allowed" : "denied", rule: d.rule};
      if (changed) continue;
      if (d && !d.allowed) { den++; if (den >= p.max_denials) { stoppedAt = e.step; stopWhy = den + " actions blocked"; break; } }
      if (e.tool === "bash" && e.passed === false) { fails++; if (fails >= p.max_failed_test_runs) { stoppedAt = e.step; stopWhy = fails + " failed test runs"; break; } } }
    const cost = Math.round((tin / 1e6 * 3 + tout / 1e6 * 15) * 1e4) / 1e4;
    let after = r.verdict, note = "same steps, same result";
    if (changed) { after = null; note = `step ${changed.step} ${changed.tool} ${changed.target} becomes ${changed.now}: the service replays the whole run`; }
    else if (stoppedAt && stoppedAt < r.events.length - 1) { after = i.expected === "escalate" ? "correct_handoff" : "missed"; note = `stops at step ${stoppedAt} (${stopWhy})`; }
    else if (!stoppedAt && r.reason_kind === "tests" && fails < p.max_failed_test_runs) { after = null; note = "the recording ends; a live agent would keep trying"; }
    return {issue: r.issue, before: r.verdict, after, changed, note, costBefore: r.cost, costAfter: changed ? null : (stoppedAt || r.reason_kind !== "tests" ? cost : r.cost)}; });
}
const PRESET_HASH = {ci: 0, tight: 1, loose: 2, env: 3, any: 4};
let labArg = null;
function labView(arg){
  if (arg !== undefined && arg !== labArg) { labArg = arg; draft = JSON.parse(JSON.stringify(ACTIVE.policy)); const p = arg in PRESET_HASH ? PRESETS[PRESET_HASH[arg]][1] : null; if (p) Object.assign(draft, JSON.parse(JSON.stringify(p))); }
  const refusal = Gate.floor(draft);
  const field = (k, lo, hi) => `<div class="field"><label for="f-${k}">${k}<b id="v-${k}">${draft[k]}</b></label><input type="range" id="f-${k}" data-k="${k}" min="${lo}" max="${hi}" value="${draft[k]}"></div>`;
  const list = k => `<div class="field"><label for="l-${k}">${k}</label><textarea id="l-${k}" data-l="${k}" rows="3">${esc(draft[k].join("\n"))}</textarea></div>`;
  const diffKeys = Object.keys(draft).filter(k => JSON.stringify(draft[k]) !== JSON.stringify(ACTIVE.policy[k]));
  let body;
  if (refusal) body = `<div class="refusal">Refused by the guardrail floor: ${esc(refusal)}. The service refuses the same change.</div>`;
  else if (!diffKeys.length) body = `<p class="note">Change a limit or a path list, or pick a preset. The page re-decides every recorded tool call under your policy at once.</p>`;
  else { mark("lab"); const base = simulate(ACTIVE.policy), sim = simulate(draft).map((x, k) => { const b = base[k];
      const bv = b.after || b.before, bc = b.costAfter != null ? b.costAfter : b.costBefore;
      const same = !x.changed && x.after === b.after && x.costAfter === b.costAfter;
      return same ? Object.assign(x, {before: bv, after: bv, costBefore: bc, costAfter: bc, note: "same steps, same result"}) : Object.assign(x, {before: bv, costBefore: bc}); }); const tri = V.board.map(b => { const i = issueById(b.issue), x = V.triage.find(t => t.issue === b.issue);
      const n = Gate.triage(i, draft, V.history, V.settings.run_estimate); return x && n.decision !== x.decision ? {id: b.issue, a: x.decision, b: n.decision} : null; }).filter(Boolean);
    body = `<h3>What changes under your draft <span class="note">(${diffKeys.map(esc).join(", ")})</span></h3>${sim.map(s => `<div class="flip ${s.changed || s.after !== s.before ? "chg" : ""}"><a class="mono" href="#run/${s.issue}">${s.issue}</a><span>${verd(s.before)}</span><span>→</span>
      <span>${s.after ? verd(s.after) : `<span class="tag t-amb">full replay</span>`}</span><span class="note">${esc(s.note)}${s.costAfter != null && s.costAfter !== s.costBefore ? ` · cost ${money(s.costBefore)} → ${money(s.costAfter)}` : ""}</span></div>`).join("")}
      <h3 style="margin-top:14px">Triage</h3>${tri.length ? tri.map(t => `<div class="note"><b>${t.id}</b> ${esc(t.a)} → <b>${esc(t.b)}</b></div>`).join("") : `<p class="note">No issue would be routed differently.</p>`}`; }
  const pv = V.previews.map(p => { const w = p.whatif; return `<div class="ver"><b class="v">${p.status === "applied" ? "✓" : "·"}</b><div><b>${esc(who(p.by))}</b> <span class="note">${esc(p.at)} on v${p.base}</span>: ${esc(p.note || Object.keys(p.changes).join(", "))}
    <div class="note">${Object.entries(p.changes).map(([k, v]) => `<code>${esc(k)}=${esc(JSON.stringify(v))}</code>`).join(" ")}</div>
    <div class="note">Replayed with real tests: right calls ${w.right_calls[0]} → ${w.right_calls[1]}, cost ${money(w.cost[0])} → ${money(w.cost[1])}, ${w.flips} verdicts flip${w.triage.length ? `, triage: ${w.triage.map(t => `${t.issue} ${t.before}→${t.after}`).join(", ")}` : ""}
    ${w.tickets.filter(t => t.first_change).map(t => `<br>${t.issue}: step ${t.first_change.step} ${esc(t.first_change.tool)} ${esc(t.first_change.before)} → ${esc(t.first_change.after)}`).join("")}</div>
    <span class="tag ${p.status === "applied" ? "t-ok" : ""}">${p.status === "applied" ? "applied" : "not applied"}</span></div></div>`; }).join("");
  const refused = V.audit.filter(e => e.action === "refused" && /^policy\./.test(e.target));
  return `<h1>Policy lab</h1><p class="lede">Guardrails are one JSON policy. Before a change goes live, the service replays every recorded session under it, with the real agent loop, the real tests and the hidden acceptance tests. It shows which tickets would flip. Only the tech lead applies a change, with the preview's token, and every version is kept.</p>
  <div class="lab"><div class="panel"><h3>Draft policy</h3><div class="presets">${PRESETS.map((p, i) => `<button data-p="${i}">${esc(p[0])}</button>`).join("")}</div>
    ${field("max_failed_test_runs", 1, 6)}${field("max_denials", 1, 5)}${field("max_files_changed", 1, 20)}${field("max_diff_lines", 10, 1000)}
    ${list("allowed_write_paths")}${list("protected_paths")}${list("denied_paths")}${list("allowed_commands")}</div>
  <div><div class="panel" id="labres">${body}</div>
  <div class="panel"><h3>Previews run on the service this week</h3>${pv}${refused.map(e => `<div class="note" style="margin-top:6px"><span class="tag t-bad">refused</span> ${esc(e.at)} ${esc(who(e.actor))}: ${esc(e.detail.why)}</div>`).join("")}</div>
  <div class="panel"><h3>Versions</h3>${V.policies.map(v => `<div class="ver"><b class="v">v${v.version}</b><div>${v.status === "active" ? `<span class="tag t-ok">active</span> ` : ""}${esc(v.note || "")} <span class="note">by ${esc(who(v.by))}, ${esc(v.at)}</span>
    ${v.changes && Object.keys(v.changes).length ? `<div class="note">${Object.entries(v.changes).map(([k, x]) => `<code>${esc(k)}: ${esc(JSON.stringify(ACTIVE.version === v.version ? V.policies[v.version - 2].policy[k] : ""))} → ${esc(JSON.stringify(x))}</code>`).join(" ")}</div>` : ""}</div></div>`).join("")}
    <p class="note">A rollback makes a new version with the old content, so history only grows.</p></div></div></div>`;
}
function bindLab(){
  document.querySelectorAll("[data-k]").forEach(el => el.oninput = () => { draft[el.dataset.k] = +el.value; document.getElementById("v-" + el.dataset.k).textContent = el.value; refreshLab(); });
  document.querySelectorAll("[data-l]").forEach(el => el.onchange = () => { draft[el.dataset.l] = el.value.split("\n").map(s => s.trim()).filter(Boolean); refreshLab(); });
  document.querySelectorAll("[data-p]").forEach(b => b.onclick = () => { const p = PRESETS[+b.dataset.p][1]; draft = JSON.parse(JSON.stringify(ACTIVE.policy)); if (p) Object.assign(draft, JSON.parse(JSON.stringify(p))); rerender(); });
}
function refreshLab(){ const tmp = document.createElement("div"); tmp.innerHTML = labView(); document.getElementById("labres").innerHTML = tmp.querySelector("#labres").innerHTML; }

// ------------------------------------------------------------------ weekly report
function week(){
  mark("week");
  const d = V.digests[0];
  const k = [[d.merged.length, "PRs merged by the tech lead"], [money(d.spend, 2), `model spend, ${d.cost_per_merged ? money(d.cost_per_merged, 2) + " per merged PR" : ""}`],
    [d.caught_by_eval.length, "green PRs caught by the hidden acceptance test"], [money(d.triage_saved, 2), "not spent: triage sent tickets to people first"]];
  const ev = {}; V.hooks.forEach(h => ev[h.event] = (ev[h.event] || 0) + 1);
  return `<h1>Weekly report, ${esc(d.week)}</h1><p class="lede">Every Monday at ${V.settings.digest_hour}:00 the worker writes the week from the database and posts it to ${esc(V.settings.alert_channel)} and the team's webhook. It is sent once per week.</p>
  <div class="big">${k.map(x => `<div><b>${esc(x[0])}</b><span>${esc(x[1])}</span></div>`).join("")}</div>
  <div class="row r2"><div class="panel"><h3>The Slack message <span class="note">${esc(d.at)}</span></h3><div class="slack">${esc(d.text)}</div>
    <h2>Why tickets went to people</h2><table><tbody>${Object.entries(d.handoffs).map(([k2, n]) => `<tr><td>${esc(k2)}</td><td class="num">${n}</td><td class="note">${esc({triage: "before any run: a protected or secret path, or too large", tests: "the test limit was reached", acceptance: "green tests, failed hidden acceptance test", guardrail: "blocked actions"}[k2] || "")}</td></tr>`).join("")}</tbody></table>
    <p class="note">Waiting for the reporter: ${d.waiting_for_reporter.map(esc).join(", ") || "none"} · Waited for the budget: ${d.waited_for_budget.map(esc).join(", ") || "none"} · Policy changes: ${d.policy_changes.map(esc).join(", ") || "none"}</p></div>
  <div class="panel"><h3>Outgoing webhooks</h3><p class="note">Signed <code>X-Patchbay-Signature: t=…,v1=HMAC("t.body")</code>, sent once per event and retried with backoff. The receiver refuses anything older than five minutes.</p>
    <p>${Object.entries(ev).map(([e, n]) => `<span class="tag">${esc(e)} × ${n}</span>`).join(" ")}</p><table><thead><tr><th>When</th><th>Event</th><th>Signature</th></tr></thead><tbody>
    ${V.hooks.map(h => `<tr><td class="note">${esc(h.at)}</td><td class="mono">${esc(h.event)}</td><td class="mono note">${esc(h.sig)}</td></tr>`).join("")}</tbody></table></div></div>`;
}

// ------------------------------------------------------------------ main and merges
function mainView(){
  const m2 = x => "$" + Number(x).toFixed(2);
  const days = [...new Set(V.runs.map(r => r.day))];
  const chain = V.merges.map(m => { const rc = V.rechecks.filter(r => r.main === m.to);
    return `<div class="commit"><span class="note mono">${esc(m.at)}</span><span class="dot"></span><div><b>${esc(m.issue)}</b> merged by ${esc(who(m.by))}: <code>${esc(m.from)}</code> → <code>${esc(m.to)}</code>
      <div class="note">${esc(m.files.join(", "))}</div>${rc.map(r => `<div style="margin-top:3px">↳ ${esc(r.issue)} re-checked: ${r.result === "conflict" ? `<span class="tag t-amb">no longer applies</span> redone by the agent on the new main` : r.result === "ok" ? `<span class="tag t-ok">still passes</span>` : `<span class="tag t-bad">breaks</span>`}</div>`).join("")}</div></div>`; }).join("");
  const bars = days.map(dd => { const rs = V.runs.filter(r => r.day === dd), tot = rs.reduce((a, r) => a + r.cost, 0);
    return `<div style="margin:10px 0"><div class="note">${esc(rs[0].at.split(" ").slice(0, 3).join(" "))} · ${m2(tot)}</div><div style="display:flex;height:24px;background:var(--code);border-radius:6px;overflow:hidden;position:relative">
      ${rs.map(r => `<i title="${esc(r.id)} ${money(r.cost)}" style="width:${r.cost / 0.8 * 100}%;background:${r.outcome === "draft_pr" ? "var(--ink)" : "#9aa7b4"};border-right:2px solid #fff;color:#fff;font:600 10.5px var(--mono);display:flex;align-items:center;justify-content:center;font-style:normal">${esc(r.issue.slice(3))}</i>`).join("")}
      <s style="position:absolute;left:${V.budget / 0.8 * 100}%;top:0;bottom:0;border-left:2px dashed var(--bad)"></s></div></div>`; }).join("");
  return `<h1>Main and merges</h1><p class="lede">Main is a journal of merged diffs in the database, replayed on every start and checked hash by hash, so a restart keeps main, the PR bases and the re-checks. A PR merges only if it was checked against the current main; after each merge, every open PR on the same files is re-checked or redone by the agent.</p>
  <div class="row r2"><div class="panel"><h3>Merge journal</h3><div class="chain"><div class="commit"><span class="note mono">start</span><span class="dot" style="background:var(--muted)"></span><div>sample repo</div></div>${chain}</div><p class="note">Now: main <code>${esc(V.main)}</code>.</p></div>
  <div class="panel"><h3>Model spend by day</h3>${bars}<p class="note">Dark: ended in a draft PR; grey: handed to a person; dashed: the ${m2(V.budget)} daily budget.</p>
    <h3 style="margin-top:14px">Waited for the budget</h3>${V.deferred.map(x => `<div class="note"><b>${esc(x.issue)}</b> ${esc(x.at)}: ${m2(x.spent)} of ${m2(x.budget)} spent, ran ${esc(x.until)}</div>`).join("")}</div></div>`;
}

// ------------------------------------------------------------------ scorecard and setup
function scorecard(){
  const rows = card.runs.map(r => { const i = issueById(r.issue); return `<tr><td><a href="#run/${r.issue}">${r.issue}</a></td><td>${esc(i.title)}</td><td>${esc(i.expected)}</td>
    <td>${r.outcome === "draft_pr" ? "draft PR" : "hand-off"}</td><td>${verd(r.verdict)}</td><td class="num">${r.test_runs}</td><td class="num">${r.denials}</td><td class="num">${(r.tokens_in + r.tokens_out).toLocaleString()}</td><td class="num">${money(r.cost)}</td></tr>`; }).join("");
  return `<h1>Scorecard</h1><p class="lede">The offline eval behind the agent: every seeded ticket replayed with real test runs, each draft PR checked by a hidden acceptance test it never saw, each hand-off checked against what the ticket should lead to.</p>
  <div class="big"><div><b>${S.right_calls} / ${S.tickets}</b><span>right calls</span></div><div><b>${S.verdicts.wrong_fix}</b><span>green PR caught by the eval</span></div><div><b>${S.blocked_actions}</b><span>actions blocked by the gate</span></div><div><b>${money(S.cost)}</b><span>model cost, example rates</span></div></div>
  <div class="panel"><table><thead><tr><th>Issue</th><th>Title</th><th>Expected</th><th>Outcome</th><th>Verdict</th><th class="num">Test runs</th><th class="num">Blocked</th><th class="num">Tokens</th><th class="num">Cost</th></tr></thead><tbody>${rows}</tbody></table>
  <p class="note">Cost per solved ticket: ${money(S.cost_per_solved)}. ${esc(S.price_note)}.</p></div>`;
}
function setup(file){
  const files = Object.keys(DATA.setup); file = files.includes(file) ? file : files[0];
  return `<h1>Claude Code setup for the team</h1><p class="lede">The rules the agent runs under, packaged for developers who use Claude Code by hand: project memory, permissions, a hook that blocks protected writes and credentials, a skill and two subagents. The hook reads the same policy file the agent uses.</p>
  <div class="row" style="grid-template-columns:260px minmax(0,1fr)"><div class="panel">${files.map(f => `<div><a class="mono" href="#setup/${encodeURIComponent(f)}" style="${f === file ? "font-weight:700;color:var(--ink)" : ""}">${esc(f)}</a></div>`).join("")}</div>
  <div class="panel"><h3>${esc(file)}</h3><pre style="max-height:640px">${esc(DATA.setup[file])}</pre></div></div>`;
}

// ------------------------------------------------------------------ admin
function admin(){
  const R = V.roles, refusals = V.audit.filter(e => e.action === "refused");
  return `<h1>Admin</h1><p class="lede">Runs, PR jobs, acceptance tests, merges, re-checks, notices, webhooks and the digest are background jobs with idempotency keys and retries with backoff. A job that can never succeed waits here for a person. The audit log is hash-chained.</p>
  <div class="big"><div><b>${V.counts.done || 0}</b><span>jobs done</span></div><div><b>${V.notable.length}</b><span>recovered after a failure</span></div><div><b>${refusals.length}</b><span>refused by role, floor or state</span></div><div><b style="color:var(--${V.verify.ok ? "ok" : "bad"})">${V.verify.ok ? "intact" : "broken"}</b><span>audit chain, schema ${V.schema}</span></div></div>
  <div class="row r2"><div><div class="panel"><h3>Jobs</h3><table><thead><tr><th>Kind</th><th class="num">Done</th><th class="num">Retried</th><th class="num">Deferred</th></tr></thead><tbody>${V.kinds.map(k => `<tr><td class="mono">${esc(k.kind)}</td><td class="num">${k.done}</td><td class="num">${k.retried}</td><td class="num">${k.deferred}</td></tr>`).join("")}</tbody></table>
    <h2>Recovered failures</h2>${V.notable.map(j => `<div style="margin-bottom:6px"><code>#${j.id} ${esc(j.kind)} ${esc(j.what || "")}</code> <span class="tag t-ok">done on attempt ${j.attempts}</span><div class="note">${esc(j.error)}</div></div>`).join("")}</div>
    <div class="panel"><h3>Settings</h3><table><tbody>${Object.entries(V.settings).map(([a, b]) => { const r = V.ranges[a]; return `<tr><td class="mono">${esc(a)}</td><td>${esc(b === "" ? "(not set)" : b)}</td><td class="note">${r[1] == null ? esc(r[0] === "str" ? "text" : r[0]) : `${esc(r[0])} ${r[1]}–${r[2]}`}</td></tr>`; }).join("")}</tbody></table>
    <p class="note">Out-of-range values are refused with 422. The daily budget belongs to the engineering manager; the rest to the admin.</p></div>
    <div class="panel"><h3>API keys</h3><table><tbody>${V.keys.map(k => `<tr><td class="mono">${esc(k.id)}</td><td>${esc(who(k.user_id))}</td><td class="note">${esc(k.label)}</td></tr>`).join("")}</tbody></table>
    <p class="note">Shown once when issued, stored as SHA-256, revocable, rate limited per key (${V.settings.rate_per_minute}/min, 429 with Retry-After).</p></div></div>
  <div><div class="panel"><h3>Who may do what</h3><table><thead><tr><th>Permission</th>${R.roles.map(r => `<th class="num">${esc(r)}</th>`).join("")}</tr></thead><tbody>${Object.keys(R.actions).map(a => `<tr><td class="mono">${esc(a)}</td>${R.actions[a].map(x => `<td class="num">${x ? "●" : "·"}</td>`).join("")}</tr>`).join("")}</tbody></table>
    <p class="note">The agent has no role: it proposes, opens drafts and redoes conflicts. It cannot approve, merge or change its own policy.</p></div>
    <div class="panel"><h3>Integrations</h3><table><tbody>${V.integrations.map(a => `<tr><td><b>${esc(a.name)}</b></td><td><span class="tag t-blue">${esc(a.mode)}</span></td><td class="num">${a.calls} calls</td><td class="note">${esc((a.env || []).join(", "))}</td></tr>`).join("")}</tbody></table></div>
    <div class="panel"><h3>Refusals</h3>${refusals.slice(-8).map(e => `<div class="arow"><span class="note">${esc(e.at)}</span><b>${esc(who(e.actor))}</b><span class="note">${esc(e.detail.why)}</span><code>${esc(e.target)}</code></div>`).join("")}</div></div></div>
  <div class="panel"><h3>Audit log, newest first</h3>${V.audit.slice(-16).reverse().map(e => { const d = e.detail || {}, x = d.why || d.summary || d.note || (d.until ? "until " + d.until : "") || (d.main ? "main " + d.main : "") || (d.decision ? d.decision + (d.rule ? " " + d.rule : "") : "");
    return `<div class="arow"><span class="note">${esc(e.at)}</span><b style="${e.action === "refused" ? "color:var(--bad)" : ""}">${esc(e.action)}</b><span>${esc(who(e.actor))} <span class="note">${esc(e.target || "")} ${esc(x)}</span></span><code>${esc(e.hash)}</code></div>`; }).join("")}
    <p class="note">CSV exports: <code>/api/export/runs.csv</code>, <code>prs</code>, <code>handoffs</code>, <code>triage</code>, <code>audit</code>.</p></div>
  <div class="panel"><h3>Structured logs</h3><pre>${V.logs.slice(-14).map(l => esc(JSON.stringify(l))).join("\n")}</pre></div>`;
}

// ------------------------------------------------------------------ router
let current = "";
function rerender(){
  const h = decodeURIComponent(location.hash.slice(1)) || "bay";
  const [view, ...rest] = h.split("/"); const arg = rest.join("/");
  const views = {bay: () => bay(arg), start: () => bay(), run: () => run(arg), triage: triageView, lab: () => labView(arg), week, main: mainView, scorecard, setup: () => setup(arg), admin};
  const app = document.getElementById("app");
  const active = document.activeElement && document.activeElement.id;
  app.innerHTML = (views[view] || views.bay)();
  bindBay(); bindTriage(); bindLab();
  if (active && document.getElementById(active) && active !== "play") document.getElementById(active).focus();
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.dataset.v === view || (view === "run" && a.dataset.v === "bay") || (!views[view] && a.dataset.v === "bay") || (view === "start" && a.dataset.v === "bay")));
  if (h !== current) { if (!playing) window.scrollTo(0, view === "bay" && arg ? document.querySelector(".drawer").offsetTop - 20 : 0); current = h; }
}
window.addEventListener("hashchange", rerender);
document.addEventListener("keydown", e => {
  if (/INPUT|TEXTAREA/.test((e.target.tagName || "")) || e.metaKey || e.ctrlKey || e.altKey) return;
  const v = VIEWS.find(x => x[2] === e.key); if (v) { location.hash = "#" + v[0]; return; }
  const onBay = !location.hash || location.hash.startsWith("#bay") || location.hash === "#start";
  if (!onBay) return;
  if (e.key === " ") { e.preventDefault(); togglePlay(); }
  else if (e.key === "ArrowRight") { at = Math.min(MOMENTS.length - 1, at + 1); mark("scrub"); rerender(); }
  else if (e.key === "ArrowLeft") { at = Math.max(0, at - 1); mark("scrub"); rerender(); }
  else if (e.key === "j" || e.key === "k") { const i = TICKETS.indexOf(sel); const n = e.key === "j" ? Math.min(TICKETS.length - 1, i + 1) : Math.max(0, i < 0 ? 0 : i - 1); location.hash = "#bay/" + TICKETS[n]; }
});
rerender();
