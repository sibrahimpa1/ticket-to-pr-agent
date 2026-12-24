// The Patchbay page. With DATA built in it is the demo: actions change the state in this tab, and test results
// come from DATA.oracle, which holds real runs. Without DATA every action goes to the service it was loaded from.
let V = DATA ? DATA.svc : null;
const CARD = DATA && DATA.card, SETUP = DATA && DATA.setup, ORACLE = DATA && DATA.oracle;
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const copy = x => JSON.parse(JSON.stringify(x));
const name = u => V.users[u] ? V.users[u].name : u;
const first = u => name(u).split(" ")[0];
const or = xs => xs.length > 1 ? xs.slice(0, -1).join(", ") + " or " + xs[xs.length - 1] : xs[0] || "";
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const money = (x, d = 2) => x == null ? "" : "$" + Number(x).toFixed(d);
const issueOf = id => V.issues.find(i => i.id === id) || (CARD && CARD.issues.find(i => i.id === id)) || {id, title: id, body: ""};
const prOf = id => V.prs.find(p => p.issue === id);
const policyNow = () => V.policies.find(p => p.status === "active") || V.policies[V.policies.length - 1];
const still = matchMedia("(prefers-reduced-motion: reduce)");

// One cable colour per PR, the same everywhere. Red is left out: it means something failed.
const CABLES = ["#c45700", "#0a7f8f", "#1b5cd0", "#8f6a00", "#74452a", "#0b8350", "#cc2f8c"];
const cable = id => CABLES[(parseInt(String(id).replace(/\D/g, ""), 10) || 0) % CABLES.length];
const jack = id => `<span class="jack" style="--cable:${cable(id)}" aria-hidden="true"></span>`;

let me = "dana";
const can = perm => { const row = V.roles.actions[perm] || []; return !!row[V.roles.roles.indexOf((V.users[me] || {}).role)]; };
const actAs = () => DATA ? `<label for="me">Acting as</label><select id="me">${Object.keys(V.users).map(u => `<option value="${u}"${u === me ? " selected" : ""}>${esc(name(u))}, ${esc(V.users[u].role.toLowerCase())}</option>`).join("")}</select>`
  : `<p class="mid">Signed in as ${esc(name(me))}</p>`;

// ------------------------------------------------------------------ words
const queued = p => V.queue.includes(p.issue);
function says(p) {
  if (p.status === "merged") return "Merged";
  if (queued(p)) return V.landing ? "Being tested" : "In the queue";
  return {ready: "Waiting for review", approved: "Approved", revising: "With the agent", checking: "Being checked", needs_rebase: "Being redone on the new main",
    needs_changes: p.ejected ? "Left the queue" : "Needs changes"}[p.status] || p.status.replace(/_/g, " ");
}
const STAGES = ["Agent", "Review", "Queue", "Main"];
const stageOf = p => p.status === "merged" ? 3 : queued(p) ? 2 : ["revising", "checking", "needs_rebase"].includes(p.status) ? 0 : 1;
const ticketStage = b => { const p = prOf(b.issue), h = V.handoffs.find(x => x.issue === b.issue), i = issueOf(b.issue);
  if (p && (p.status !== "needs_changes" || !h || h.status !== "open")) return says(p);
  if (h) return h.taken_by ? `Taken by ${first(h.taken_by)}` : "Needs a person";
  return {needs_info: "Waiting for the reporter", queued: "Queued", open: "Not started"}[i.status] || {clarify: "Waiting for the reporter"}[(b.triage || {}).decision] || String(b.state || "").replace(/_/g, " "); };

// ------------------------------------------------------------------ actions: one interface, two ways to do them
class No extends Error {}
let tick = 0;
const stamp = m => { tick += m; const t = 600 + tick; return `Mon 14 Dec ${String(Math.floor(t / 60) % 24).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`; };
const later = (ms, fn) => setTimeout(() => { fn(); render(); }, still.matches ? 0 : ms);
const need = (perm, what) => { if (!can(perm)) throw new No(`${name(me)} can't ${what}.`); };
const log = (action, target, detail, actor) => V.audit.push({at: stamp(0), actor: actor || me, action, target, detail: detail || {}, hash: "this tab"});
const past = (p, what) => p.history.push({at: stamp(1), what, base: p.base});
const version = p => `${p.issue}@${p.rounds.length - 1}`;

// What the service would get from a test run of main plus these PRs, looked up from the runs in the oracle.
function tested(ids) {
  const landed = ORACLE.order.filter(i => V.landed.includes(i)), all = ORACLE.order.filter(i => landed.includes(i) || ids.includes(i));
  const run = ORACLE.combos[all.map(i => version(prOf(i))).join(",")];
  const passed = run.passed - landed.filter(i => !ids.includes(i)).reduce((n, i) => n + ORACLE.hidden[i], 0);
  return {ok: !run.failed.length, failed: run.failed, summary: (run.failed.length ? run.failed.length + " failed, " : "") + passed + " passed", main: run.main};
}

const Demo = {
  approve(issue) {
    need("pr.approve", "approve");
    const p = prOf(issue);
    if (p.approvals.includes(me)) throw new No(`${first(me)} has already approved ${issue}.`);
    if (p.comments.some(c => c.status === "untouched")) throw new No("Resolve the open comments first, or send them back.");
    p.approvals.push(me);
    const left = Review.missing(p.required, p.approvals, p.comments);
    if (!left.length) p.status = "approved";
    past(p, `approved by ${name(me)}${left.length ? ", still needs " + left.join(", ") : ""}`);
    log("pr.approved", issue);
  },
  withdraw(issue) {
    const p = prOf(issue);
    p.approvals = p.approvals.filter(u => u !== me);
    if (Review.missing(p.required, p.approvals, p.comments).length) { p.status = "ready"; V.queue = V.queue.filter(i => i !== issue); }
    past(p, `approval withdrawn by ${name(me)}`);
    log("pr.approval_withdrawn", issue);
  },
  changes(issue, comments) {
    need("pr.review", "ask for changes");
    const p = prOf(issue), used = p.rounds.length - 1, id = Math.max(0, ...p.comments.map(c => c.id));
    comments.forEach((c, n) => p.comments.push(Object.assign({}, c, {id: id + n + 1, by: me, at: stamp(0), round: used, status: "sent"})));
    Object.assign(p, {approvals: [], status: "revising"});
    V.queue = V.queue.filter(i => i !== issue);
    past(p, `changes requested by ${name(me)}`);
    log("pr.changes_requested", issue, {comments: comments.length, round: used + 1});
    const next = ORACLE.rounds[`${issue}@${used + 1}`];
    later(1600, () => {
      const q = prOf(issue);
      if (!q || q.status !== "revising") return;
      if (!next || used >= V.rules.max_rounds) {
        q.status = "needs_changes";
        past(q, "no sample session for another round");
        V.handoffs = V.handoffs.filter(h => h.issue !== issue).concat({issue, kind: "rounds", reason: "The demo has no sample session for another round on this PR.", at: stamp(0), status: "open", assignee: "dana"});
        return toast(`The demo has no sample session for another round on ${issue}. It goes to a person.`);
      }
      const n = copy(next.pr);
      const settled = Review.settle(q.comments, n.since, n.evidence.alterations);
      Object.assign(q, n, {comments: settled, history: q.history, ejected: null, status: "ready", approvals: []});
      if (!V.runs.some(r => r.id === next.run.id)) V.runs.push(copy(next.run));
      past(q, `round ${used + 2} from the agent, hidden test passed`);
      log("pr.revised", issue, {round: used + 1}, "agent");
    });
  },
  resolve(issue, id) {
    need("pr.review", "resolve comments");
    const c = prOf(issue).comments.find(x => x.id === id);
    c.status = "resolved"; c.resolved_by = me;
    log("comment.resolved", issue, {comment: id});
  },
  order(ids) {
    need("pr.merge", "change the queue");
    V.queue = ids;
    log("queue.ordered", "queue", {order: ids});
  },
  run() {
    need("pr.merge", "run the queue");
    V.landing = true;
    log("queue.started", "queue", {order: V.queue.slice()});
    pass();
  },
  take(issue, note) {
    need("handoff.take", "take a ticket");
    Object.assign(V.handoffs.find(h => h.issue === issue), {taken_by: me, note, taken_at: stamp(1), status: "taken"});
    log("handoff.taken", issue, {note});
  },
  setting(key, value) {
    need(key === "daily_budget" || key === "run_estimate" ? "budget.set" : "settings.edit", "change this setting");
    const [type, lo, hi] = V.ranges[key], num = type !== "str", v = num ? Number(value) : String(value);
    if (num && (String(value).trim() === "" || !isFinite(v) || (type === "int" && v !== Math.floor(v)) || (lo != null && (v < lo || v > hi)))) throw new No(`${words(key)} must be ${type === "int" ? "a whole number " : ""}between ${lo} and ${hi}.`);
    log("setting.changed", key, {from: V.settings[key], to: v});
    V.settings[key] = v;
  },
  policy(changes) {
    need("policy.apply", "apply a policy");
    const old = policyNow(), next = {version: V.policies.length + 1, policy: Object.assign(copy(old.policy), changes), changes, by: me, at: stamp(1), note: Object.keys(changes).map(words).join(", "), status: "active"};
    old.status = "retired";
    V.policies.push(next);
    log("policy.applied", "policy:v" + next.version, {changes});
  },
};

// One pass of the queue, shown a test run at a time; then the next, until the queue is empty.
function pass() {
  const order = V.queue.filter(i => prOf(i).status === "approved").slice(0, V.rules.batch_size);
  V.queue = V.queue.filter(i => prOf(i).status === "approved");
  if (!order.length) { V.landing = false; return; }
  const res = Review.runPass(order, tested), batch = {id: V.batches.length + 1, at: stamp(1), by: me, order, steps: [], landed: [], ejected: null, flaky: [], running: true, base: V.main};
  V.batches.push(batch);
  const show = () => {
    if (!V.batches.includes(batch)) return;
    if (batch.steps.length < res.steps.length) { batch.steps.push(res.steps[batch.steps.length]); return later(650, show); }
    Object.assign(batch, res, {running: false});
    res.landed.forEach(i => {
      const p = prOf(i), from = V.main;
      V.landed.push(i);
      V.main = tested([]).main;
      p.status = "merged"; p.merged_by = batch.by;
      past(p, `merged by ${name(batch.by)}`);
      V.merges.push({seq: V.merges.length + 1, issue: i, at: stamp(0), from, to: V.main, files: p.files, by: batch.by});
      log("pr.merged", i, {main: V.main}, batch.by);
    });
    if (res.ejected) {
      const e = res.ejected, p = prOf(e.issue);
      Object.assign(p, {approvals: [], status: "needs_changes", ejected: e});
      past(p, "ejected from the queue: " + (e.kind === "clash" ? `passes alone but fails together with ${e.with}` : "fails on the current main"));
      log("pr.ejected", e.issue, {kind: e.kind, with: e.with}, "queue");
    }
    V.queue = V.queue.filter(i => !res.landed.includes(i) && !(res.ejected && res.ejected.issue === i));
    batch.main = V.main;
    pass();
  };
  later(500, show);
}

const http = async (method, path, body, tag) => {
  const headers = {Authorization: "Bearer " + sessionStorage.getItem("patchbay-key")};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (tag) headers["If-Match"] = `"${tag}"`;
  let r;
  try { r = await fetch(path, {method, headers, body: body === undefined ? undefined : JSON.stringify(body)}); } catch (e) { throw new No("The service does not answer. Try again."); }
  const out = await r.json().catch(() => ({}));
  if (r.status === 401) { sessionStorage.removeItem("patchbay-key"); V = null; throw new No("That key is unknown or revoked."); }
  if (r.status === 412) { await sync(); throw new No("Someone changed this while you had it open. This is the current version."); }
  if (!r.ok) throw new No(typeof out.detail === "string" ? out.detail[0].toUpperCase() + out.detail.slice(1) + (/[.!?]$/.test(out.detail) ? "" : ".") : "That was refused.");
  return out;
};
async function sync() { V = await http("GET", "/api/state"); me = V.me; V.landed = []; watch(); }
let timer = null;
function watch() {  // while a job is under way, look again every three seconds
  clearTimeout(timer);
  if (V && (V.landing || V.prs.some(p => ["revising", "checking", "needs_rebase"].includes(p.status)))) timer = setTimeout(() => sync().then(render, e => { toast(e.message, true); watch(); render(); }), 3000);
}
const url = i => "/api/prs/" + encodeURIComponent(i);
const Live = {
  approve: i => http("POST", url(i) + "/approve", {}, prOf(i).version),
  withdraw: i => http("DELETE", url(i) + "/approve"),
  changes: (i, comments) => http("POST", url(i) + "/changes", {comments}, prOf(i).version),
  resolve: (i, id) => http("POST", `${url(i)}/comments/${id}/resolve`, {}, prOf(i).version),
  order: async ids => { for (const i of ids.filter(x => !V.queue.includes(x))) await http("POST", "/api/queue", {issue: i}); return http("PUT", "/api/queue", {order: ids}); },
  run: () => http("POST", "/api/queue/run", {}),
  take: (i, note) => http("POST", `/api/handoffs/${encodeURIComponent(i)}/take`, {note}, V.handoffs.find(h => h.issue === i).version),
  setting: (k, value) => http("PUT", "/api/settings/" + k, {value: V.ranges[k][0] === "str" ? value : Number(value)}),
  job: (id, what) => http("POST", `/api/errors/${id}/${what}`, {}),
  preview: async changes => { ui.preview = Object.assign(await http("POST", "/api/policy/preview", {changes}), {changes}); },
  apply: token => http("POST", "/api/policy/apply", {token}),
};

// do(action, args, message, undo): undo is a function for the service; the demo goes back to the state before.
async function act(action, args, message, undo) {
  const before = DATA && copy(V);
  try {
    await (DATA ? Demo : Live)[action](...args);
    if (!DATA) await sync();
    toast(message, false, message && (DATA ? () => { V = before; } : undo));
  } catch (e) {
    if (!(e instanceof No)) throw e;
    toast(e.message, true);
  }
  render();
}
let clear = null;
function toast(text, bad, undo) {
  clearTimeout(clear);
  $("toast").innerHTML = text ? `<div class="${bad ? "bad" : ""}"><span>${esc(text)}</span>${undo ? `<button class="text" id="undo">Undo</button>` : ""}</div>` : "";
  if (undo) $("undo").onclick = async () => { toast(""); try { await undo(); if (!DATA) await sync(); } catch (e) { toast(e.message, true); } render(); };
  if (text) clear = setTimeout(() => toast(""), bad ? 9000 : 7000);
}

// ------------------------------------------------------------------ what is open on screen
const ui = {drafts: {}, compose: null, round: "all", q: "", policy: null, preview: null, trial: {title: "Fetch rates with the carrier API key", body: "The rates client should use the API key so prices are live, not the fixed table.", labels: "feature"}};

// ------------------------------------------------------------------ review
const RANK = p => ({ready: 0, needs_changes: 1, approved: 2, revising: 3, checking: 3, needs_rebase: 3}[p.status] || 0) + (queued(p) ? 3 : 0);
const openPrs = () => V.prs.filter(p => p.status !== "merged" || V.landed.includes(p.issue)).sort((a, b) => (a.status === "merged") - (b.status === "merged") || RANK(a) - RANK(b) || ((b.risk || {}).points || 0) - ((a.risk || {}).points || 0) || a.issue.localeCompare(b.issue));
let chosen = null;
function review(id) {
  const list = openPrs();
  chosen = id && prOf(id) ? id : chosen && prOf(chosen) ? chosen : (list[0] || {}).issue;
  const p = prOf(chosen);
  const rows = list.map(x => `<a class="ch" href="#review/${x.issue}"${x.issue === chosen ? ' aria-current="true"' : ""}><span><b>${x.issue}</b><span class="t">${esc(issueOf(x.issue).title)}</span><small>${esc(says(x))}</small></span>
    <span class="jack" data-from="${x.issue}" aria-hidden="true"></span></a>`).join("");
  return `<div class="review"><section class="plate bay" aria-label="Pull requests"><h1>Review</h1>${list.length ? `<div class="field" data-cables="stages"><div>${rows}</div>
    <ul class="sockets" aria-hidden="true">${STAGES.map((s, n) => `<li><span class="jack" data-stage="${n}"></span>${s}</li>`).join("")}</ul></div>` : `<p class="empty">No open pull requests.</p>`}</section>
    ${p ? diffPane(p) + sidePane(p) : ""}</div>`;
}
const anchor = c => `${c.file}|${c.side}|${c.now != null ? c.now : c.line}`;
function diffPane(p) {
  const i = issueOf(p.issue), since = ui.round === "since" && p.since.length, files = since ? p.since : p.hunks;
  const missed = p.evidence ? p.evidence.alterations.filter(m => !m.caught) : [], canComment = !since && ["ready", "approved", "needs_changes"].includes(p.status) && !(queued(p) && V.landing);
  const open = p.comments.filter(c => c.status === "sent" || c.status === "untouched"), drafts = ui.drafts[p.issue] || [];
  let tab = true;
  const line = (f, l) => {
    const side = l.kind === "-" ? "old" : "new", no = l[side], at = `${f.path}|${side}|${no}`, cls = l.kind === "+" ? "add" : l.kind === "-" ? "del" : "";
    const num = canComment ? `<button type="button" data-act="compose" data-file="${esc(f.path)}" data-side="${side}" data-line="${no}" tabindex="${tab ? 0 : -1}" aria-label="Comment on ${side === "old" ? "removed " : ""}line ${no}">${l.new || ""}</button>` : `<span class="n mid" style="padding-right:8px">${l.new || ""}</span>`;
    if (canComment) tab = false;
    const cases = side === "new" && !since ? missed.filter(m => m.file === f.path && m.line === no) : [], draftHere = drafts.map((d, n) => [d, n]).filter(([d]) => anchor(d) === at);
    const c = ui.compose;
    return `<div class="ln ${cls}"><span>${l.old || ""}</span>${num}<span>${l.kind === " " ? "" : l.kind === "-" ? "−" : "+"}</span><code>${esc(l.text) || " "}</code></div>`
      + (cases.length ? `<div class="under"><b>All tests still pass when this line reads</b>${cases.map(m => `<div class="row"><code>${esc(m.after)}</code>
          ${canComment && !drafts.some(d => d.case === m.after && d.line === no) ? `<button type="button" class="text" data-act="case" data-file="${esc(f.path)}" data-line="${no}" data-case="${esc(m.after)}">Ask for a test</button>` : ""}</div>`).join("")}</div>` : "")
      + (since ? "" : open.filter(x => anchor(x) === at).map(x => `<div class="under"><b>${esc(name(x.by))}</b> <span class="mid">${x.status === "sent" ? "sent to the agent" : "not addressed in the last round"}</span><p>${esc(x.text)}</p></div>`).join(""))
      + draftHere.map(([d, n]) => `<div class="under"><b>Draft</b><p>${esc(d.text)}</p><div class="row"><button type="button" class="text" data-act="undraft" data-n="${n}">Remove</button></div></div>`).join("")
      + (canComment && c && c.issue === p.issue && anchor(c) === at ? `<form class="under" data-form="comment"><label for="say">Comment on line ${no}</label><textarea id="say" maxlength="1000" required>${esc(c.text)}</textarea>
          <div class="row"><button type="submit">Add comment</button><button type="button" class="text" data-act="nocompose">Cancel</button></div></form>` : "");
  };
  const e = p.ejected && p.status === "needs_changes" ? p.ejected : null;
  return `<section class="plate pad pr" style="--cable:${cable(p.issue)}" aria-label="${p.issue}"><h1>${esc(i.title)}</h1>
    <p class="mid">${p.issue}, PR ${p.number} on main <span class="mono">${esc(p.base)}</span></p><p class="ask">${esc(i.body)}</p>
    ${e ? `<div class="note"><b>${e.kind === "clash" ? `Fails together with <a href="#review/${e.with}">${e.with}</a>` : "Fails on the current main"}</b>${e.failed.slice(0, 2).map(f => `<p class="mono">${esc(f.test.split("::").pop())}: ${esc(f.why)}</p>`).join("")}
      ${canComment ? `<button type="button" class="text" data-act="clash">Comment with this failure</button>` : ""}</div>` : ""}
    ${p.since.length ? `<div class="seg" role="group" aria-label="Which change to show"><button type="button" data-act="round" data-round="all" aria-pressed="${!since}">Whole change</button><button type="button" data-act="round" data-round="since" aria-pressed="${!!since}">Since the last round</button></div>` : ""}
    ${files.map(f => { const ls = f.hunks.flatMap(h => h.lines); return `<div class="paper file"><h2>${esc(f.path)}<span>+${ls.filter(l => l.kind === "+").length} −${ls.filter(l => l.kind === "-").length}</span></h2>
      ${f.hunks.map((h, n) => (n ? `<div class="gap"></div>` : "") + h.lines.map(l => line(f, l)).join("")).join("")}</div>`; }).join("")}</section>`;
}
function sidePane(p) {
  const drafts = ui.drafts[p.issue] || [], q = p.required || {count: 1, groups: []}, left = Review.missing(q, p.approvals, p.comments), mine = p.approvals.includes(me);
  const owners = new Set(), needs = q.groups.map(g => { const by = p.approvals.find(u => g.owners.includes(u)); if (by) owners.add(by);
    return `<li><span>Owner of ${esc(g.files.map(f => f.split("/").pop()).join(", "))}</span><span>${by ? `<b>${esc(name(by))}</b>` : esc(or(g.owners.map(first)))}</span></li>`; });
  const rest = p.approvals.filter(u => !owners.has(u)), extra = q.count - q.groups.length;
  for (let n = 0; n < Math.max(extra, rest.length); n++) needs.push(`<li><span>${n < extra && q.groups.length ? "Second person" : "Also"}</span><span>${rest[n] ? `<b>${esc(name(rest[n]))}</b>` : "anyone who reviews"}</span></li>`);
  let button = "", hint = "";
  if (drafts.length) button = `<button type="button" class="go wide" data-act="send">Send ${plural(drafts.length, "comment")} to the agent</button>`;
  else if (p.status === "merged") hint = `Merged by ${name(p.merged_by)}.`;
  else if (queued(p)) button = `<a class="btn wide" href="#queue">Open the queue</a>`;
  else if (p.status === "ready" && p.comments.some(c => c.status === "untouched")) hint = "Resolve the open comment, or send it back.";
  else if (p.status === "ready" && !mine) { button = `<button type="button" class="go wide" data-act="approve"${can("pr.approve") ? "" : " disabled"}>Approve</button>`; if (!can("pr.approve")) hint = `${first(me)} can't approve.`; }
  else if (p.status === "ready") hint = `Still needs ${left.join(" and ")}.`;
  else if (p.status === "approved") { button = `<button type="button" class="go wide" data-act="enqueue"${can("pr.merge") ? "" : " disabled"}>Add to the queue</button>`; if (!can("pr.merge")) hint = "The tech lead queues it."; }
  else if (p.status === "needs_changes") hint = "Comment on a line to send it back.";
  else hint = says(p) + ".";
  const e = p.evidence, caught = e ? e.alterations.filter(m => m.caught).length : 0;
  return `<aside class="plate pad" aria-label="Approval and checks"><div class="stack">${actAs()}${button}${hint ? `<p class="mid">${esc(hint)}</p>` : ""}
      ${mine && ["ready", "approved"].includes(p.status) && !V.landing ? `<button type="button" class="text" data-act="withdraw">Withdraw my approval</button>` : ""}</div>
    <div class="cols2"><div><h2 style="margin-top:16px">Approvals</h2><ul class="facts">${needs.join("")}</ul>
    ${p.comments.length ? `<h2 style="margin-top:16px">Comments</h2><ul class="log">${p.comments.map(c => `<li>${esc(c.text)}<small>${esc(name(c.by))}, ${{sent: "with the agent", addressed: "addressed in the next round", untouched: "not addressed", resolved: "resolved by " + esc(first(c.resolved_by || ""))}[c.status]}</small>
      ${c.status === "untouched" ? `<button type="button" class="text" data-act="resolve" data-id="${c.id}">Resolve</button>` : ""}</li>`).join("")}</ul>` : ""}</div>
    <div>${p.risk ? `<h2 style="margin-top:16px">Risk: ${esc(p.risk.level)}, ${p.risk.points} points</h2><dl class="pts">${p.risk.parts.map(x => `<dt>${x.points}</dt><dd>${esc(x.what)}</dd>`).join("")}</dl>` : ""}
    ${e ? `<h2 style="margin-top:16px">Checks</h2><ul class="facts"><li><span>Hidden test</span><span class="${p.acceptance.passed ? "" : "err"}">${esc(p.acceptance.summary)}</span></li>
      <li><span>New tests without the change</span><span class="${e.without_change === "fails" ? "" : "err"}">${{fails: "fail, as they should", passes: "pass too", none: "no tests"}[e.without_change]}</span></li>
      <li><span>Altered lines caught</span><span>${caught} of ${e.alterations.length}</span></li></ul>` : ""}</div></div>
    <details style="margin-top:16px"><summary>History</summary><ul class="log">${p.history.slice().reverse().map(h => `<li>${esc(h.what[0].toUpperCase() + h.what.slice(1))}<small>${esc(h.at)}</small></li>`).join("")}</ul></details>
    <p style="margin-top:12px"><a href="#tickets/${p.issue}">Every step of the run</a></p></aside>`;
}

// ------------------------------------------------------------------ queue
const WHY = {batch: () => "Whole batch", again: () => "Same again", search: s => s.set.length === 1 ? "Only " + s.set[0] : "First " + s.set.length, alone: s => s.set[0] + " alone", partner: s => s.set.length === 2 ? "With " + s.set[0] : "With first " + (s.set.length - 1)};
function board(b) {
  const cols = b.steps.length, at = (r, c, cls, html, more) => `<div class="${cls}" style="grid-area:${r}/${c}"${more || ""}>${html}</div>`;
  let h = at(1, 1, "h", "");
  b.steps.forEach((s, n) => { h += at(1, n + 2, "h" + (s.ok ? "" : " bad"), esc(WHY[s.why](s))); });
  h += at(1, cols + 2, "h", "");
  b.order.forEach((id, r) => {
    h += at(r + 2, 1, "who", `<a href="#review/${id}"><b>${id}</b></a><span class="jack" data-row="${id}" data-col="0"></span>`);
    b.steps.forEach((s, n) => { h += at(r + 2, n + 2, s.ok ? "" : "bad", s.set.includes(id) ? `<span class="jack" data-row="${id}" data-col="${n + 1}"></span>` : `<span class="off"></span>`); });
    const end = b.running ? "" : b.landed.includes(id) ? "Merged" : b.ejected && b.ejected.issue === id ? "Back to review" : "Next batch";
    h += at(r + 2, cols + 2, "to", end ? `<span class="jack" data-row="${id}" data-col="${cols + 1}"></span>${end}` : "");
  });
  b.steps.forEach((s, n) => { h += at(b.order.length + 2, n + 2, "f" + (s.ok ? "" : " bad err"), s.conflict ? "conflict" : esc(s.summary).replace(", ", "<br>")); });
  const e = b.ejected;
  return `<section class="plate pad" aria-label="Batch ${b.id}"><h2>Batch ${b.id} <span class="mid" style="font-weight:400">${esc(b.at)}</span></h2>
    <div class="runs" tabindex="0" role="group" aria-label="Test runs of batch ${b.id}"><div class="board" data-cables="runs">${h}</div></div>
    ${b.running ? `<p class="mid">Testing</p>` : ""}
    ${e ? `<p style="margin-top:10px"><b>${e.issue}</b> ${e.kind === "clash" ? `passes alone and fails together with <b>${e.with}</b>` : e.kind === "conflict" ? "changes the same lines as a PR ahead of it" : "fails on the current main"}.
      ${e.failed[0] ? `<span class="mono">${esc(e.failed[0].test.split("::").pop())}</span>` : ""} <a href="#review/${e.issue}">Review ${e.issue}</a></p>` : ""}
    ${b.flaky.length ? `<p style="margin-top:10px">Red once, then green: <span class="mono">${esc(b.flaky.join(", "))}</span></p>` : ""}</section>`;
}
function queueView() {
  const ok = V.prs.filter(p => p.status === "approved" && !queued(p)).map(p => p.issue), lead = can("pr.merge") && !V.landing;
  return `<div class="bar"><h1>Queue</h1><div class="row">${ok.length ? `<button type="button" data-act="addall"${lead ? "" : " disabled"}>Add ${ok.length === 1 ? ok[0] : ok.length + " approved"}</button>` : ""}
      <button type="button" class="go" data-act="runqueue"${lead && V.queue.length ? "" : " disabled"}>${V.landing ? "Testing" : "Test and merge"}</button></div></div>
    <div class="cols side"><div><section class="plate" aria-label="Waiting">${V.queue.length ? `<div class="lineup field" data-cables="batch"><ul class="rows">${V.queue.map((id, n) => `<li><span class="t"><b>${id}</b> ${esc(issueOf(id).title)}</span>
        <span class="row"><button type="button" data-act="up" data-id="${id}" aria-label="Move ${id} up"${n && lead ? "" : " disabled"}>Up</button><button type="button" data-act="down" data-id="${id}" aria-label="Move ${id} down"${n < V.queue.length - 1 && lead ? "" : " disabled"}>Down</button>
        <button type="button" class="text" data-act="unqueue" data-id="${id}" aria-label="Remove ${id} from the queue"${lead ? "" : " disabled"}>Remove</button></span><span class="jack" data-from="${id}" aria-hidden="true"></span></li>`).join("")}</ul><ul class="sockets" aria-hidden="true"><li><span class="jack" data-stage="2"></span>${V.landing ? "Testing" : "Next batch"}</li></ul></div>` : `<p class="empty">Nothing is queued. Approve a PR in <a href="#review">Review</a>.</p>`}</section>
      ${V.batches.slice().reverse().map(board).join("")}</div>
    <div><div class="plate pad stack">${actAs()}${can("pr.merge") ? "" : `<p class="mid">Only the tech lead can change or run the queue.</p>`}</div>
      <section class="plate pad"><h2>Merged</h2><ul class="log">${V.merges.slice().reverse().map(m => `<li><a href="#tickets/${m.issue}"><b>${m.issue}</b></a> by ${esc(name(m.by))}<small>${esc(m.at)}, main <span class="mono">${esc(m.from)}</span> to <span class="mono">${esc(m.to)}</span></small></li>`).join("")}</ul></section></div></div>`;
}

// ------------------------------------------------------------------ tickets
const tabs = (items, on) => `<nav class="tabs" aria-label="Pages in this section">${items.map(([h, l]) => `<a class="btn" href="#${h}"${h === on ? ' aria-current="page"' : ""}>${l}</a>`).join("")}</nav>`;
const TICKET_TABS = [["tickets", "All"], ["tickets/triage", "Triage"]];
function tickets(arg) {
  if (arg === "triage") return triageView();
  if (arg && V.board.some(b => b.issue === arg)) return ticket(arg);
  return `<div class="bar"><h1>Tickets</h1>${tabs(TICKET_TABS, "tickets")}</div><section class="plate pad"><label for="q" class="sr">Search tickets</label><input type="text" id="q" value="${esc(ui.q)}" placeholder="Search" style="max-width:320px">
    <div class="scroll" id="rows">${ticketRows()}</div></section>`;
}
function ticketRows() {
  const q = ui.q.toLowerCase(), rows = V.board.filter(b => (b.issue + " " + b.title + " " + ticketStage(b)).toLowerCase().includes(q)).reverse();
  return rows.length ? `<table><thead><tr><th><span class="sr">Cable</span></th><th>Ticket</th><th>Stage</th><th class="n narrow-hide">Runs</th><th class="n narrow-hide">Cost</th></tr></thead><tbody>${rows.map(b => `<tr><td class="j">${prOf(b.issue) ? jack(b.issue) : ""}</td>
    <td><a href="#tickets/${b.issue}"><b>${b.issue}</b></a> ${esc(b.title)}</td><td>${esc(ticketStage(b))}</td><td class="n narrow-hide">${b.runs || ""}</td><td class="n narrow-hide">${b.cost ? money(b.cost, 3) : ""}</td></tr>`).join("")}</tbody></table>` : `<p class="empty">No ticket matches.</p>`;
}
const target = e => { const a = e.args || {}; return a.path || a.cmd || a.title || a.reason || ""; };
function ticket(id) {
  const i = issueOf(id), b = V.board.find(x => x.issue === id), t = V.triage.find(x => x.issue === id), h = V.handoffs.find(x => x.issue === id), runs = V.runs.filter(r => r.issue === id), p = prOf(id);
  const run = runs.find(r => r.id === ui.run) || runs[runs.length - 1];
  const OUT = {draft_pr: "PR opened", escalated: "Stopped"};
  const steps = run ? run.events.map(e => `<div class="step"><span class="mid">${e.step}</span><b>${esc(e.tool === "bash" ? "run" : e.tool.replace("_", " "))}</b><div>${e.say ? `<p>${esc(e.say)}</p>` : ""}${String(e.result).startsWith(target(e) + " ") ? "" : `<p class="mono mid">${esc(target(e))}</p>`}
      <p class="${["denied", "refused", "error"].includes(e.decision) || e.passed === false ? "err" : "mid"}">${e.decision === "denied" ? "Blocked: " : ""}${esc(e.result)}</p>${e.output && e.passed === false ? `<details><summary>Test output</summary><pre>${esc(e.output)}</pre></details>` : ""}</div></div>`).join("") : "";
  return `<div class="bar"><h1>${esc(i.title)}</h1>${tabs(TICKET_TABS, "")}</div><div class="cols side"><section class="plate pad"><p class="mid">${id}. ${esc(ticketStage(b))}</p><p style="margin:8px 0 14px;max-width:72ch">${esc(i.body)}</p>
      ${runs.length > 1 ? `<div class="row" role="group" aria-label="Runs">${runs.map(r => `<button type="button" data-act="showrun" data-id="${r.id}" aria-pressed="${r === run}" ${r === run ? 'class="go"' : ""}>${r.mode === "revise" ? "Round " + (r.round + 1) : r.mode === "rebase" ? "Redone on " + esc(r.base) : "Run " + r.n}</button>`).join("")}</div>` : ""}
      ${run ? `<p class="mid" style="margin:12px 0 8px">Sample session, ${esc(run.at)}, on main <span class="mono">${esc(run.base)}</span>. ${OUT[run.outcome] || esc(run.outcome)}, ${money(run.cost, 3)}.</p>${steps}` : `<p class="mid">The agent has not run on this ticket.</p>`}</section>
    <div>${h ? `<section class="plate pad"><h2>${h.taken_by ? `Taken by ${esc(name(h.taken_by))}` : "Needs a person"}</h2><p>${esc(h.reason[0].toUpperCase() + h.reason.slice(1))}</p>
      ${h.taken_by ? (h.note ? `<p style="margin-top:8px">${esc(h.note)}</p>` : "") : `<form data-form="take" data-id="${id}" class="stack" style="margin-top:12px">${actAs()}<label for="note">Note</label><textarea id="note" maxlength="2000"></textarea><button type="submit" class="go wide"${can("handoff.take") ? "" : " disabled"}>Take it over</button></form>`}</section>` : ""}
      ${p ? `<section class="plate pad"><h2>PR ${p.number}</h2><p>${esc(says(p))}${p.status === "merged" ? "" : `. <a href="#review/${id}">Review it</a>`}</p><ul class="log" style="margin-top:8px">${p.history.map(x => `<li>${esc(x.what[0].toUpperCase() + x.what.slice(1))}<small>${esc(x.at)}</small></li>`).join("")}</ul></section>` : ""}
      ${t ? `<section class="plate pad"><h2>Triage: ${DECISION[t.decision]}</h2><p>${esc(t.reason[0].toUpperCase() + t.reason.slice(1))}.</p>${t.needs ? `<p style="margin-top:8px">Asked on the issue: ${esc(t.needs)}</p>` : ""}</section>` : ""}</div></div>`;
}
const DECISION = {run: "run it", handoff: "needs a person", clarify: "ask the reporter"};
const tryTriage = () => { const t = ui.trial, r = Gate.triage({id: "TRY", title: t.title, body: t.body, labels: t.labels.split(",").map(s => s.trim()).filter(Boolean)}, policyNow().policy, V.history, V.settings.run_estimate);
  return `<h2>${DECISION[r.decision][0].toUpperCase() + DECISION[r.decision].slice(1)}</h2><p>${esc(r.reason[0].toUpperCase() + r.reason.slice(1))}.</p>${r.decision === "run" ? `<p class="mid">Estimate ${money(r.estimate, 3)}</p>` : ""}`; };
function triageView() {
  const marked = (text, t) => t.signals.reduce((h, s) => s.matched ? h.split(esc(s.matched)).join(`<mark>${esc(s.matched)}</mark>`) : h, esc(text));
  return `<div class="bar"><h1>Triage</h1>${tabs(TICKET_TABS, "tickets/triage")}</div><div class="cols side"><section class="plate pad scroll"><table><thead><tr><th>Ticket</th><th>Decision</th><th class="narrow-hide">Why</th></tr></thead><tbody>
    ${V.triage.slice().sort((a, b) => b.issue.localeCompare(a.issue)).map(t => { const i = issueOf(t.issue); return `<tr><td><a href="#tickets/${t.issue}"><b>${t.issue}</b></a> ${marked(i.title, t)}</td><td>${DECISION[t.decision][0].toUpperCase() + DECISION[t.decision].slice(1)}</td><td class="narrow-hide">${esc(t.reason)}</td></tr>`; }).join("")}</tbody></table></section>
    <section class="plate pad stack"><h2>Try an issue</h2><div><label for="tt">Title</label><input type="text" id="tt" value="${esc(ui.trial.title)}"></div><div><label for="tb">Description</label><textarea id="tb">${esc(ui.trial.body)}</textarea></div>
      <div><label for="tl">Labels</label><input type="text" id="tl" value="${esc(ui.trial.labels)}"></div><div id="tres" aria-live="polite">${tryTriage()}</div></section></div>`;
}

// ------------------------------------------------------------------ policy
const words = k => ({max_failed_test_runs: "Failed test runs before it stops", max_denials: "Blocked actions before it stops", max_files_changed: "Files per change", max_diff_lines: "Lines per change", allowed_write_paths: "Paths it may write",
  protected_paths: "Paths it may only read", denied_paths: "Paths it may never open", allowed_commands: "Commands it may run", daily_budget: "Daily budget", run_estimate: "Estimate per run", run_hour: "Hour the budget resets", alert_channel: "Slack channel",
  label: "Label that starts the agent", issue_prefix: "Ticket prefix", webhook_url: "Webhook address", rate_per_minute: "API calls per minute", digest_weekday: "Report day (0 is Monday)", digest_hour: "Report hour"}[k] || k.replace(/_/g, " "));
const PRESETS = {ci: ["Let it change CI", {protected_paths: ["pyproject.toml", "requirements*.txt"], allowed_write_paths: ["src/**", "tests/**", "docs/**", ".github/**"]}], tight: ["Stop after 1 failed run", {max_failed_test_runs: 1}],
  loose: ["Allow 4 failed runs", {max_failed_test_runs: 4}], env: ["Let it read .env", {denied_paths: ["**/*.pem"]}], any: ["Allow any command", {allowed_commands: [".*"]}]};
const VERDICT = {solved: "Solved", wrong_fix: "Wrong fix, caught", correct_handoff: "Right to hand over", missed: "Gave up"};
function simulate(p) {
  // Decide every tool call of the sample sessions again under p. Where a decision changes, only a full replay on the service can tell the outcome.
  return CARD.runs.map(r => {
    const i = issueOf(r.issue);
    let fails = 0, den = 0, tin = 0, tout = 0, changed = null, stopped = null, why = "";
    for (const e of r.events) {
      if (e.tool === "stop") break;
      tin += e.tokens_in || 0; tout += e.tokens_out || 0;
      const a = e.args || {};
      let d = null;
      if (e.tool === "read") d = Gate.checkRead(p, a.path);
      else if (e.tool === "edit" || e.tool === "write") { if (e.decision !== "error") d = Gate.checkWrite(p, a.path, a.new != null ? a.new : a.content); }
      else if (e.tool === "bash") d = Gate.checkCommand(p, a.cmd);
      const was = e.decision === "allowed" ? true : e.decision === "denied" ? false : null;
      if (d && was !== null && d.allowed !== was) { changed = `Step ${e.step}, ${e.tool} ${target(e)}, is now ${d.allowed ? "allowed" : "blocked"}. The service replays the run.`; break; }
      if (d && !d.allowed && ++den >= p.max_denials) { stopped = e.step; why = plural(den, "blocked action"); break; }
      if (e.tool === "bash" && e.passed === false && ++fails >= p.max_failed_test_runs) { stopped = e.step; why = plural(fails, "failed test run"); break; }
    }
    const price = p.price_per_mtok, cost = (tin * price.input + tout * price.output) / 1e6;
    if (changed) return {issue: r.issue, after: null, note: changed};
    if (stopped && stopped < r.events.length - 1) return {issue: r.issue, after: i.expected === "escalate" ? "correct_handoff" : "missed", note: `Stops at step ${stopped} after ${why}`, cost};
    if (!stopped && r.reason_kind === "tests") return {issue: r.issue, after: null, note: "The sample session ends here. A live agent would keep trying."};
    return {issue: r.issue, after: r.verdict, note: "", cost: r.cost};
  });
}
const draft = () => ui.policy || (ui.policy = copy(policyNow().policy));
const changed = () => { const now = policyNow().policy, d = draft(); return Object.fromEntries(Object.keys(d).filter(k => JSON.stringify(d[k]) !== JSON.stringify(now[k])).map(k => [k, d[k]])); };
function policyResult() {
  const no = Gate.floor(draft()), diff = changed(), keys = Object.keys(diff), lead = can("policy.apply");
  if (no) return `<h2>Refused</h2><p class="err">${esc(no[0].toUpperCase() + no.slice(1))}.</p>`;
  if (!keys.length) return `<h2>Version ${policyNow().version} is active</h2><p class="mid">Change a limit to see which tickets it affects.</p>`;
  if (!CARD) {
    const w = ui.preview && ui.preview.whatif && JSON.stringify(ui.preview.changes) === JSON.stringify(diff) ? ui.preview.whatif : null;
    return `<h2>What would change</h2>${w ? `<ul class="facts"><li><span>Right calls</span><span>${w.right_calls[0]} to ${w.right_calls[1]}</span></li><li><span>Cost</span><span>${money(w.cost[0], 3)} to ${money(w.cost[1], 3)}</span></li>
      ${w.tickets.filter(t => t.before !== t.after).map(t => `<li><span>${t.issue}</span><span>${VERDICT[t.before] || t.before} to ${VERDICT[t.after] || t.after}</span></li>`).join("")}${w.triage.map(t => `<li><span>${t.issue}, triage</span><span>${DECISION[t.before]} to ${DECISION[t.after]}</span></li>`).join("")}</ul>
      <button type="button" class="go" data-act="applytoken"${lead ? "" : " disabled"}>Apply as version ${V.policies.length + 1}</button>` : `<button type="button" class="go" data-act="preview"${can("policy.preview") ? "" : " disabled"}>Replay the sample sessions</button>`}`;
  }
  const base = simulate(policyNow().policy), rows = simulate(draft()).map((x, n) => ({x, b: base[n]})).filter(({x, b}) => x.after !== b.after || x.note !== b.note);
  const routed = V.triage.map(t => ({t, now: Gate.triage(issueOf(t.issue), policyNow().policy, V.history, V.settings.run_estimate).decision, then: Gate.triage(issueOf(t.issue), draft(), V.history, V.settings.run_estimate).decision})).filter(r => r.now !== r.then);
  return `<h2>What would change</h2>${rows.length || routed.length ? `<ul class="log">${rows.map(({x, b}) => `<li><a href="#tickets/${x.issue}"><b>${x.issue}</b></a> ${b.after ? VERDICT[b.after] : "Open"}${x.after && x.after !== b.after ? " to " + VERDICT[x.after].toLowerCase() : ""}${x.cost != null && b.cost != null && x.cost !== b.cost ? `, ${money(b.cost, 3)} to ${money(x.cost, 3)}` : ""}<small>${esc(x.note)}</small></li>`).join("")}
      ${routed.map(r => `<li><a href="#tickets/${r.t.issue}"><b>${r.t.issue}</b></a> Triage: ${DECISION[r.now]} to ${DECISION[r.then]}</li>`).join("")}</ul>` : `<p>No sample session or ticket is affected.</p>`}
    <div class="row" style="margin-top:12px"><button type="button" class="go" data-act="applypolicy"${lead ? "" : " disabled"}>Apply as version ${V.policies.length + 1}</button><button type="button" class="text" data-act="resetpolicy">Discard</button></div>${lead ? "" : `<p class="mid" style="margin-top:8px">Only the tech lead applies a policy.</p>`}`;
}
let policyArg = null;
function policyView(arg) {
  if (arg !== policyArg) { policyArg = arg; if (PRESETS[arg]) ui.policy = Object.assign(copy(policyNow().policy), copy(PRESETS[arg][1])); }
  const d = draft();
  const range = k => { const [lo, hi] = Gate.RANGES[k]; return `<div><label for="f-${k}" class="fld"><span>${words(k)}</span><b id="v-${k}">${d[k]}</b></label><input type="range" id="f-${k}" data-k="${k}" min="${lo}" max="${hi}" value="${d[k]}"></div>`; };
  const list = k => `<div><label for="l-${k}">${words(k)}</label><textarea id="l-${k}" data-l="${k}" class="mono">${esc(d[k].join("\n"))}</textarea></div>`;
  return `<div class="bar"><h1>Policy</h1><div class="presets">${Object.entries(PRESETS).map(([k, p]) => `<button type="button" data-act="preset" data-id="${k}">${esc(p[0])}</button>`).join("")}</div></div>
    <div class="cols two"><section class="plate pad stack" aria-label="Limits">${["max_failed_test_runs", "max_denials", "max_files_changed", "max_diff_lines"].map(range).join("")}${["allowed_write_paths", "protected_paths", "denied_paths", "allowed_commands"].map(list).join("")}</section>
    <div><section class="plate pad" id="labres" aria-live="polite">${policyResult()}</section><section class="plate pad stack">${actAs()}</section>
      <section class="plate pad"><h2>Versions</h2><ul class="log">${V.policies.slice().reverse().map(v => `<li><b>Version ${v.version}</b>${v.status === "active" ? ", active" : ""}. ${esc(v.note || "")}<small>${esc(name(v.by))}, ${esc(v.at)}</small></li>`).join("")}</ul></section></div></div>`;
}

// ------------------------------------------------------------------ report
const REPORT_TABS = [["report", "Week"], ["report/scorecard", "Scorecard"]];
function report(arg) {
  const bar = `<div class="bar"><h1>${arg === "scorecard" ? "Scorecard" : "Week"}</h1>${CARD ? tabs(REPORT_TABS, arg === "scorecard" ? "report/scorecard" : "report") : ""}</div>`;
  if (arg === "scorecard" && CARD) {
    const s = CARD.summary, e = CARD.triage_eval;
    return `${bar}<section class="plate pad"><p><b>${s.right_calls} of ${s.tickets}</b> right calls, ${money(s.cost, 3)} at example prices. Triage: <b>${e.passed} of ${e.total}</b> held-back issues decided as expected.</p><div class="scroll" style="margin-top:12px"><table><thead><tr><th>Ticket</th><th>Result</th><th class="n narrow-hide">Test runs</th><th class="n narrow-hide">Blocked</th><th class="n">Cost</th></tr></thead><tbody>
      ${CARD.runs.map(r => `<tr><td><a href="#tickets/${r.issue}"><b>${r.issue}</b></a> ${esc(issueOf(r.issue).title)}</td><td class="${r.right_call ? "" : "err"}">${VERDICT[r.verdict]}</td><td class="n narrow-hide">${r.test_runs}</td><td class="n narrow-hide">${r.denials || ""}</td><td class="n">${money(r.cost, 3)}</td></tr>`).join("")}</tbody></table></div></section>`;
  }
  const d = V.digests[V.digests.length - 1];
  if (!d) return `${bar}<section class="plate"><p class="empty">The first report is written on Monday at ${V.settings.digest_hour}:00.</p></section>`;
  const days = [...new Set(V.runs.map(r => r.day))].map(x => V.runs.filter(r => r.day === x)), top = Math.max(V.settings.daily_budget, ...days.map(rs => rs.reduce((n, r) => n + r.cost, 0)));
  const WHYS = {triage: "Triage, before any run", tests: "Tests stayed red", acceptance: "Failed the hidden test", guardrail: "Blocked actions", rounds: "Out of review rounds"};
  return `${bar}<div class="cols two"><section class="plate pad"><h2>${esc(d.from)} to ${esc(d.to)}</h2><ul class="facts"><li><span>Merged</span><span>${d.merged.map(i => `<a href="#tickets/${i}">${i}</a>`).join(", ") || "none"}</span></li><li><span>Wrong fixes caught by hidden tests</span><span>${d.caught_by_eval.join(", ") || "none"}</span></li>
      <li><span>Model cost</span><span>${money(d.spend)}</span></li><li><span>Cost per merged PR</span><span>${d.cost_per_merged ? money(d.cost_per_merged) : ""}</span></li><li><span>Saved by triage</span><span>${money(d.triage_saved)}</span></li>
      <li><span>Waiting for the reporter</span><span>${d.waiting_for_reporter.join(", ") || "none"}</span></li></ul></section>
    <section class="plate pad"><h2>Handed to a person</h2><ul class="facts">${Object.entries(d.handoffs).map(([k, n]) => `<li><span>${WHYS[k] || esc(k)}</span><span>${n}</span></li>`).join("")}</ul></section>
    <section class="plate pad"><h2>Model cost by day</h2><table><tbody>${days.map(rs => { const n = rs.reduce((a, r) => a + r.cost, 0); return `<tr><td style="white-space:nowrap;width:1%">${esc(rs[0].at.split(" ").slice(0, 3).join(" "))}</td><td><span style="display:block;height:12px;margin-top:4px;background:var(--ink);width:${n / top * 100}%"></span></td><td class="n" style="width:1%">${money(n)}</td></tr>`; }).join("")}</tbody></table><p class="mid">Budget ${money(V.settings.daily_budget)} a day</p></section>
    <section class="plate pad"><h2>Sent to ${esc(V.settings.alert_channel)}</h2><p>${esc(d.text)}</p></section></div>`;
}

// ------------------------------------------------------------------ settings
const SETTINGS_TABS = [["settings", "General"], ["settings/jobs", "Jobs"], ["settings/access", "Access"], ["settings/audit", "Audit"], ["settings/setup", "Claude Code"]];
function settings(arg) {
  const [page, ...rest] = (arg || "").split("/"), on = page ? "settings/" + page : "settings", bar = `<div class="bar"><h1>Settings</h1>${tabs(SETUP ? SETTINGS_TABS : SETTINGS_TABS.slice(0, 4), on)}</div>`;
  if (page === "jobs") return `${bar}<div class="cols two"><section class="plate pad"><h2>Failed</h2>${V.dead.length ? `<ul class="log">${V.dead.map(j => `<li><b>${esc(j.kind)}</b> ${esc(j.what || "")}<small class="err">${esc(j.error)}</small>${DATA ? "" : `<div class="row"><button type="button" data-act="job" data-id="${j.id}" data-what="retry">Try again</button><button type="button" class="text" data-act="job" data-id="${j.id}" data-what="drop">Drop</button></div>`}</li>`).join("")}</ul>` : `<p class="mid">No failed jobs.</p>`}
      ${V.recovered.length ? `<h2 style="margin-top:16px">Recovered</h2><ul class="log">${V.recovered.map(j => `<li><b>${esc(j.kind)}</b> ${esc(j.what || "")}, attempt ${j.attempts}<small>${esc(j.error)}</small></li>`).join("")}</ul>` : ""}</section>
      <section class="plate pad"><table><thead><tr><th>Job</th><th class="n">Done</th><th class="n">Retried</th><th class="n">Waited</th></tr></thead><tbody>${V.kinds.map(k => `<tr><td class="mono">${esc(k.kind)}</td><td class="n">${k.done}</td><td class="n">${k.retried || ""}</td><td class="n">${k.waited || ""}</td></tr>`).join("")}</tbody></table></section></div>`;
  if (page === "access") return `${bar}<section class="plate pad scroll" tabindex="0" role="group" aria-label="Permissions"><table><thead><tr><th>Permission</th>${V.roles.roles.map(r => `<th>${esc(r)}</th>`).join("")}</tr></thead><tbody>${Object.entries(V.roles.actions).map(([a, xs]) => `<tr><td class="mono">${esc(a)}</td>${xs.map(x => `<td>${x ? "Yes" : ""}</td>`).join("")}</tr>`).join("")}</tbody></table></section>
    <div class="cols two" style="margin-top:12px"><section class="plate pad"><h2>API keys</h2><ul class="facts">${V.keys.map(k => `<li><span>${esc(k.label)}</span><span>${esc(name(k.user_id))}${k.revoked_at ? ", revoked" : ""}</span></li>`).join("")}</ul></section>
    <section class="plate pad"><h2>Connections</h2><ul class="facts">${V.integrations.map(a => `<li><span>${esc(a.name)}</span><span>${a.mode === "mock" ? "Simulated" : "Live"}</span></li>`).join("")}</ul></section></div>`;
  if (page === "audit") return `${bar}<section class="plate pad"><p class="${V.verify.ok ? "mid" : "err"}">${V.verify.ok ? "The chain is intact." : "The chain is broken at entry " + V.verify.broken_at + "."}</p><div class="scroll" tabindex="0" role="group" aria-label="Audit log"><table><thead><tr><th>When</th><th>Who</th><th>What</th><th>On</th><th>Hash</th></tr></thead><tbody>
      ${V.audit.slice().reverse().slice(0, 120).map(e => `<tr><td style="white-space:nowrap">${esc(e.at)}</td><td>${esc(name(e.actor))}</td><td class="${e.action === "refused" ? "err" : ""}">${esc(e.action)}${e.detail && e.detail.why ? `<br><span class="mid">${esc(e.detail.why)}</span>` : ""}</td><td>${esc(e.target)}</td><td class="mono">${esc(e.hash)}</td></tr>`).join("")}</tbody></table></div></section>`;
  if (page === "setup" && SETUP) {
    const files = Object.keys(SETUP), f = files.includes(rest.join("/")) ? rest.join("/") : files[0];
    return `${bar}<div class="cols" style="grid-template-columns:minmax(0,1fr)"><section class="plate pad"><div class="row">${files.map(x => `<a class="mono" href="#settings/setup/${encodeURIComponent(x)}"${x === f ? ' aria-current="page" style="font-weight:700"' : ""}>${esc(x)}</a>`).join("")}</div></section><section class="plate pad"><pre>${esc(SETUP[f])}</pre></section></div>`;
  }
  return `${bar}<div class="cols side"><section class="plate pad">${Object.entries(V.settings).map(([k, v]) => { const r = V.ranges[k], ok = can(k === "daily_budget" || k === "run_estimate" ? "budget.set" : "settings.edit");
    return `<div class="set"><label for="s-${k}">${words(k)}</label><input type="${r[0] === "str" ? "text" : "number"}"${r[0] === "float" ? ' step="any"' : ""} id="s-${k}" data-s="${k}" value="${esc(v)}"${ok ? "" : " disabled"}></div>`; }).join("")}</section>
    <section class="plate pad stack">${actAs()}${can("settings.edit") ? "" : `<p class="mid">${can("budget.set") ? `${esc(first(me))} can change the budget. The rest belongs to the admin.` : `${esc(first(me))} can't change settings.`}</p>`}</section></div>`;
}

// ------------------------------------------------------------------ cables
function cables() {
  document.querySelectorAll("[data-cables]").forEach(box => {
    const o = box.getBoundingClientRect(), mid = el => { const r = el.getBoundingClientRect(); return [r.left - o.left + r.width / 2, r.top - o.top + r.height / 2]; };
    const out = [], plug = ([x, y], id) => `<circle cx="${x}" cy="${y}" r="6" fill="${cable(id)}"/>`;
    const wire = (a, b, id, sag) => { const dx = Math.max(16, (b[0] - a[0]) * .45); out.push(`<path pathLength="1" stroke="${cable(id)}" d="M${a[0]} ${a[1]}C${a[0] + dx} ${a[1] + sag} ${b[0] - dx} ${b[1] + sag} ${b[0]} ${b[1]}"/>`, plug(a, id), plug(b, id)); };
    if (box.dataset.cables !== "runs") {
      const used = {}, rows = [...box.querySelectorAll("[data-from]")], total = {};
      rows.forEach(r => { const s = stageOf(prOf(r.dataset.from)); total[s] = (total[s] || 0) + 1; });
      rows.forEach(r => { const id = r.dataset.from, s = stageOf(prOf(id)), to = mid(box.querySelector(`[data-stage="${s}"]`)), n = used[s] = (used[s] || 0) + 1;
        wire(mid(r), [to[0] + (n - (total[s] + 1) / 2) * 5, to[1]], id, 26); });
    } else {
      const seen = {};
      box.querySelectorAll(".jack[data-row]").forEach(j => (seen[j.dataset.row] = seen[j.dataset.row] || []).push(j));
      Object.entries(seen).forEach(([id, js]) => { js.sort((a, b) => a.dataset.col - b.dataset.col); js.slice(1).forEach((j, n) => wire(mid(js[n]), mid(j), id, 12)); if (js.length === 1) out.push(plug(mid(js[0]), id)); });
    }
    let svg = box.querySelector(":scope > .cables");
    if (!svg) { svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("class", "cables"); svg.setAttribute("aria-hidden", "true"); box.appendChild(svg); }
    svg.innerHTML = out.join("");
  });
}
addEventListener("resize", cables);

// ------------------------------------------------------------------ routes
const KEYS = [["review", "Review", review, () => V.prs.filter(p => p.status === "ready" || (p.status === "needs_changes" && p.ejected)).length], ["queue", "Queue", queueView, () => V.queue.length], ["tickets", "Tickets", tickets], ["policy", "Policy", policyView], ["report", "Report", report], ["settings", "Settings", settings]];
const MOVED = {bay: a => a ? "tickets/" + a : "review", start: () => "review", run: a => "tickets/" + a, triage: () => "tickets/triage", lab: a => a ? "policy/" + a : "policy", week: () => "report", main: () => "queue", scorecard: () => "report/scorecard",
  setup: a => a ? "settings/setup/" + encodeURIComponent(a) : "settings/setup", admin: () => "settings"};
let shown = null;
function route() {
  const h = decodeURIComponent(location.hash.slice(1)), n = h.indexOf("/"), view = n < 0 ? h : h.slice(0, n), arg = n < 0 ? "" : h.slice(n + 1);
  if (MOVED[view]) { history.replaceState(null, "", "#" + MOVED[view](arg)); return route(); }
  const k = KEYS.find(x => x[0] === view) || KEYS[0];
  return [k, arg];
}
function signin() {
  $("nav").innerHTML = "";
  $("app").innerHTML = `<form class="plate pad stack sheet" data-form="key"><h1>Sign in</h1><div><label for="key">API key</label><input type="password" id="key" autocomplete="off" required></div><button type="submit" class="go">Open</button></form>`;
}
function render() {
  $("src").textContent = DATA ? "Demo data" : "";
  if (!V) return signin();
  const [k, arg] = route(), app = $("app"), el = document.activeElement, id = el && app.contains(el) ? el.id : "", key = el && el.dataset && el.dataset.act ? `[data-act="${el.dataset.act}"]` + ["file", "line", "side", "id", "round"].filter(x => el.dataset[x]).map(x => `[data-${x}="${CSS.escape(el.dataset[x])}"]`).join("") : "";
  const range = el && el.tagName === "TEXTAREA" ? [el.selectionStart, el.selectionEnd] : null, scroll = document.querySelector(".runs") && document.querySelector(".runs").scrollLeft;
  $("nav").innerHTML = KEYS.map(([h, l, , n]) => { const c = n ? n() : 0; return `<a class="btn" href="#${h}"${h === k[0] ? ' aria-current="page"' : ""}>${l}${c ? ` <b>${c}</b>` : ""}</a>`; }).join("");
  app.innerHTML = k[2](arg);
  document.title = (k[0] === "review" ? "" : k[1] + " · ") + "Patchbay";
  cables();
  if (scroll && document.querySelector(".runs")) document.querySelector(".runs").scrollLeft = scroll;
  const here = k[0] + "/" + arg, back = (id && $(id)) || (key && app.querySelector(key));
  if (shown !== null && shown !== here) { window.scrollTo(0, 0); if (!back) app.focus({preventScroll: true}); }
  if (back) { back.focus({preventScroll: true}); if (range && back.setSelectionRange) back.setSelectionRange(...range); }
  shown = here;
}
addEventListener("hashchange", () => { ui.compose = null; ui.round = "all"; render(); });

// ------------------------------------------------------------------ events
const compose = (file, side, line, text, cs) => { ui.compose = {issue: chosen, file, side, line, text: text || "", case: cs || null}; render(); $("say").focus(); };
const addDraft = d => { (ui.drafts[chosen] = ui.drafts[chosen] || []).push(d); };
const swap = (id, by) => { const q = V.queue.slice(), n = q.indexOf(id); [q[n], q[n + by]] = [q[n + by], q[n]]; return q; };
const reorder = (ids, text) => { const was = V.queue.slice(); return act("order", [ids], text, () => Live.order(was)); };
const ACTS = {
  compose: d => { const c = ui.compose; if (c && c.text && c.line === +d.line && c.file === d.file) return; compose(d.file, d.side, +d.line); },
  nocompose: () => { ui.compose = null; render(); },
  case: d => { addDraft({file: d.file, side: "new", line: +d.line, case: d.case, text: `Add a test that fails when this line reads: ${d.case}`}); render(); },
  clash: () => { const p = prOf(chosen), f = p.hunks.find(x => !x.path.startsWith("tests/")), l = f.hunks[0].lines.find(x => x.kind === "+"), e = p.ejected;
    compose(f.path, "new", l.new, `${e.with ? "Fails together with " + e.with : "Fails on main"}. ${e.failed[0] ? e.failed[0].test.split("::").pop() + ": " + e.failed[0].why : ""}`); },
  undraft: d => { ui.drafts[chosen].splice(+d.n, 1); render(); },
  round: d => { ui.round = d.round; render(); },
  send: () => { const id = chosen, sent = ui.drafts[id]; ui.drafts[id] = []; ui.compose = null; ui.round = "all"; act("changes", [id, sent.map(({file, side, line, case: c, text}) => Object.assign({file, side, line, text, case: c}, DATA ? {quote: quote(id, file, side, line)} : {}))], ""); },
  approve: () => { const id = chosen; act("approve", [id], `Approved ${id}`, () => Live.withdraw(id)); },
  withdraw: () => { const id = chosen; act("withdraw", [id], `Approval of ${id} withdrawn`, () => Live.approve(id)); },
  resolve: d => act("resolve", [chosen, +d.id], "Comment resolved"),
  enqueue: () => reorder(V.queue.concat(chosen), `${chosen} is in the queue`),
  addall: () => reorder(V.queue.concat(V.prs.filter(p => p.status === "approved" && !queued(p)).map(p => p.issue)), "Added to the queue"),
  up: d => reorder(swap(d.id, -1), `${d.id} moved up`), down: d => reorder(swap(d.id, 1), `${d.id} moved down`),
  unqueue: d => reorder(V.queue.filter(i => i !== d.id), `${d.id} removed from the queue`),
  runqueue: () => act("run", [], ""),
  showrun: d => { ui.run = d.id; render(); },
  preset: d => { ui.policy = Object.assign(copy(policyNow().policy), copy(PRESETS[d.id][1])); render(); },
  resetpolicy: () => { ui.policy = null; render(); },
  applypolicy: () => { const c = changed(); act("policy", [c], `Policy version ${V.policies.length + 1} is active`).then(() => { ui.policy = null; render(); }); },
  preview: () => { toast("Replaying the sample sessions"); act("preview", [changed()], ""); },
  applytoken: () => act("apply", [ui.preview.token], "The new policy is active").then(() => { ui.policy = ui.preview = null; render(); }),
  job: d => act("job", [d.id, d.what], d.what === "retry" ? "The job runs again" : "The job is dropped"),
};
const quote = (id, file, side, line) => prOf(id).hunks.find(f => f.path === file).hunks.flatMap(h => h.lines).find(l => l[side] === line && l.kind !== (side === "new" ? "-" : "+")).text;
document.addEventListener("click", e => { const b = e.target.closest("[data-act]"); if (b && !b.disabled) ACTS[b.dataset.act](b.dataset); });
document.addEventListener("submit", e => {
  e.preventDefault();
  const f = e.target.dataset.form;
  if (f === "comment") {
    const text = $("say").value.trim();
    if (!text) return;
    if (Gate.credential(policyNow().policy, text)) return toast("That looks like a credential. It can't go to the agent.", true);
    const {file, side, line, case: c} = ui.compose;
    addDraft({file, side, line, case: c, text});
    ui.compose = null;
    render();
  } else if (f === "take") act("take", [e.target.dataset.id, $("note").value.trim()], `${e.target.dataset.id} is yours`);
  else if (f === "key") { sessionStorage.setItem("patchbay-key", $("key").value.trim()); sync().then(render, x => { toast(x.message, true); render(); }); }
});
document.addEventListener("input", e => {
  const t = e.target;
  if (t.id === "say") ui.compose.text = t.value;
  else if (t.id === "q") { ui.q = t.value; $("rows").innerHTML = ticketRows(); }
  else if (["tt", "tb", "tl"].includes(t.id)) { ui.trial = {title: $("tt").value, body: $("tb").value, labels: $("tl").value}; $("tres").innerHTML = tryTriage(); }
  else if (t.dataset.k) { draft()[t.dataset.k] = +t.value; $("v-" + t.dataset.k).textContent = t.value; $("labres").innerHTML = policyResult(); }
  else if (t.dataset.l) { draft()[t.dataset.l] = t.value.split("\n").map(s => s.trim()).filter(Boolean); $("labres").innerHTML = policyResult(); }
});
document.addEventListener("change", e => {
  if (e.target.id === "me") { me = e.target.value; render(); }
  else if (e.target.dataset.s) act("setting", [e.target.dataset.s, e.target.value], `${words(e.target.dataset.s)} saved`);
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && ui.compose) { ui.compose = null; return render(); }
  const b = document.activeElement;
  if ((e.key === "ArrowDown" || e.key === "ArrowUp") && b && b.dataset.act === "compose") {  // the line numbers are one tab stop
    const all = [...document.querySelectorAll('[data-act="compose"]')], n = all[all.indexOf(b) + (e.key === "ArrowDown" ? 1 : -1)];
    if (n) { e.preventDefault(); b.tabIndex = -1; n.tabIndex = 0; n.focus(); }
  }
});

if (V) { V.landed = []; render(); }
else if (sessionStorage.getItem("patchbay-key")) { $("app").innerHTML = `<p class="empty">Loading</p>`; sync().then(render, e => { toast(e.message, true); render(); }); }
else render();
