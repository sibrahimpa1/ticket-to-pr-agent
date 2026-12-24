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

let me = "dana";
const can = perm => { const row = V.roles.actions[perm] || []; return !!row[V.roles.roles.indexOf((V.users[me] || {}).role)]; };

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
      const settled = Review.settle(q.comments, n.since, n.evidence.alterations, n.evidence.behaviour ? n.evidence.behaviour.tested.concat(n.evidence.behaviour.equal) : []);
      Object.assign(q, n, {comments: settled, history: q.history, ejected: null, status: "ready", approvals: []});
      if (!V.runs.some(r => r.id === next.run.id)) V.runs.push(copy(next.run));
      V.handoffs = V.handoffs.filter(h => h.issue !== issue || h.status !== "open");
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
async function sync() { V = await http("GET", "/api/state"); me = V.me; V.landed = []; anchorDrafts(); watch(); }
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
  setting: async (k, value) => {
    const num = V.ranges[k][0] !== "str";
    if (num && (String(value).trim() === "" || !isFinite(Number(value)))) throw new No(`${words(k)} needs a number.`);  // an emptied field is not a zero
    return http("PUT", "/api/settings/" + k, {value: num ? Number(value) : value});
  },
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
    // work under way finishes on its own; going back to a state in the middle of it would leave it there for good
    const moving = DATA && (before.landing || before.prs.some(p => p.status === "revising"));
    toast(message, false, message && !moving && (DATA ? () => { V = before; } : undo));
  } catch (e) {
    if (!(e instanceof No)) throw e;
    toast(e.message, true);
    render();
    return false;
  }
  render();
  return true;
}
let clear = null;
function toast(text, bad, undo) {
  clearTimeout(clear);
  $("toast").innerHTML = text ? `<div class="${bad ? "bad" : ""}">${icon(bad ? "circle-alert" : "circle-check")}<span>${esc(text)}</span>${undo ? `<button class="btn sm" id="undo">Undo</button>` : ""}</div>` : "";
  if (undo) $("undo").onclick = async () => { toast(""); try { await undo(); if (!DATA) await sync(); } catch (e) { toast(e.message, true); } render(); };
  if (text) clear = setTimeout(() => toast(""), bad ? 9000 : 7000);
}


// ------------------------------------------------------------------ what is open on screen
const ui = {drafts: {}, notes: {}, compose: null, round: "all", q: "", group: "all", policy: null, preview: null, trial: {title: "Fetch rates with the carrier API key", body: "The rates client should use the API key so prices are live, not the fixed table.", labels: "feature"}};


// Comments not sent yet survive a reload. When the PR has a new version they move with their line.
const KEEP = "patchbay-drafts";
const keepDrafts = () => { try { sessionStorage.setItem(KEEP, JSON.stringify(ui.drafts)); } catch (e) { /* private mode: they last as long as the page */ } };
function anchorDrafts() {
  for (const id of Object.keys(ui.drafts)) {
    const p = prOf(id), was = ui.drafts[id];
    if (!p || p.status === "merged") { delete ui.drafts[id]; continue; }
    ui.drafts[id] = was.map(d => {
      if (d.run === p.run) return d;
      const f = p.hunks.find(x => x.path === d.file), hits = f ? f.hunks.flatMap(h => h.lines).filter(l => l.text === d.quote && l.kind !== (d.side === "new" ? "-" : "+")) : [];
      return hits.length === 1 && !d.case && !d.call ? Object.assign({}, d, {line: hits[0][d.side], run: p.run}) : null;
    }).filter(Boolean);
    const gone = was.length - ui.drafts[id].length;
    if (gone) toast(`${id} has a new version. ${plural(gone, "comment")} you had not sent ${gone === 1 ? "was" : "were"} on lines that changed.`, true);
  }
  keepDrafts();
}


// ------------------------------------------------------------------ parts
const up1 = s => { s = String(s || ""); return s && s[0].toUpperCase() + s.slice(1); };
const badge = (text, tone, ic) => `<span class="badge ${tone || ""}">${ic ? icon(ic) : ""}${esc(text)}</span>`;
const tile = (ic, tone) => `<span class="tile ${tone || ""}">${icon(ic)}</span>`;
const chip = (ic, text) => `<h2 class="chip"><span class="ico">${icon(ic)}</span>${esc(text)}</h2>`;
const avatar = u => `<span class="avatar" aria-hidden="true">${esc(name(u).split(" ").map(w => w[0]).join("").slice(0, 2).toUpperCase())}</span>`;
const kpi = (ic, label, value, note) => `<div class="card kpi"><div class="label">${icon(ic)}${esc(label)}</div><div class="val"><span class="value">${esc(value)}</span>${note || ""}</div></div>`;
const empty = (ic, html) => `<div class="empty">${tile(ic)}<p>${html}</p></div>`;
const seg = (items, on, label) => `<nav class="seg" aria-label="${label}">${items.map(([h, l]) => `<a href="#${h}"${h === on ? ' aria-current="page"' : ""}>${l}</a>`).join("")}</nav>`;
const ring = (share, text, color) => `<div class="ring" style="--c:${color || "var(--a2)"}"><svg viewBox="0 0 84 84" aria-hidden="true"><circle cx="42" cy="42" r="37"/><circle cx="42" cy="42" r="37" pathLength="100" stroke-dasharray="${share > 0 ? Math.max(3, Math.min(100, share * 100)) : 0} 200"/></svg>${esc(text)}</div>`;
const actAs = () => DATA ? `<div class="who">${avatar(me)}<label for="me" class="sr">Acting as</label><select id="me">${Object.keys(V.users).map(u => `<option value="${u}"${u === me ? " selected" : ""}>${esc(name(u))}, ${esc(V.users[u].role.toLowerCase())}</option>`).join("")}</select></div>`
  : `<div class="who fixed">${avatar(me)}<span>${esc(name(me))}</span><button type="button" class="btn icon ghost" data-act="signout" aria-label="Sign out">${icon("log-out")}</button></div>`;
const head = (title, sub, more) => `<header class="head"><div class="grow"><h1>${esc(title)}</h1>${sub ? `<p>${sub}</p>` : ""}</div>${more || ""}${actAs()}</header>`;
const TONE = [[/^(Merged|Approved)$/, "good"], [/^(Needs a person|Waiting for the reporter)$/, "warn"], [/^(Left the queue|Needs changes)$/, "bad"], [/^(Waiting for review|In the queue|Being tested)$/, "accent"]];
const status = text => badge(text, (TONE.find(([r]) => r.test(text)) || [])[1]);
const pips = p => `<span class="pips" aria-hidden="true">${STAGES.map((s, n) => `<i class="${p.status === "needs_changes" && n === stageOf(p) ? "stop" : n <= stageOf(p) ? "on" : ""}"></i>`).join("")}</span>`;

// ------------------------------------------------------------------ review
const RANK = p => ({ready: 0, needs_changes: 1, approved: 2, revising: 3, checking: 3, needs_rebase: 3}[p.status] || 0) + (queued(p) ? 3 : 0);
const openPrs = () => V.prs.filter(p => p.status !== "merged" || V.landed.includes(p.issue)).sort((a, b) => (a.status === "merged") - (b.status === "merged") || RANK(a) - RANK(b) || ((b.risk || {}).points || 0) - ((a.risk || {}).points || 0) || a.issue.localeCompare(b.issue));
const waiting = () => V.prs.filter(p => p.status === "ready" || (p.status === "needs_changes" && p.ejected));
let chosen = null;
function review(id) {
  const list = openPrs();
  chosen = id && prOf(id) ? id : chosen && prOf(chosen) ? chosen : (list[0] || {}).issue;
  const p = prOf(chosen), n = waiting().length;
  const cards = list.map(x => `<a class="pr" href="#review/${x.issue}"${x.issue === chosen ? ' aria-current="true"' : ""}><span><span class="sub">${x.issue}</span><span class="t">${esc(issueOf(x.issue).title)}</span></span><span class="stack" style="gap:10px">${pips(x)}<span>${status(says(x))}</span></span></a>`).join("");
  return head("Review", n ? `${plural(n, "pull request")} ${n === 1 ? "needs" : "need"} you` : "") + (list.length ? `<section class="strip" aria-label="Pull requests">${cards}</section>` : p ? "" : `<section class="card flush">${empty("git-pull-request", "No open pull requests.")}</section>`)
    + (p ? `<div class="review">${actPane(p)}${diffPane(p)}${infoPane(p)}</div>` : "");
}
const anchor = c => `${c.file}|${c.side}|${c.now != null ? c.now : c.line}`;
// Python, one line at a time: enough colour to read a diff.
const TOKENS = /(#.*$)|(""".*?(?:"""|$)|'''.*?(?:'''|$)|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\b(def|return|if|elif|else|for|while|in|not|and|or|is|None|True|False|import|from|as|with|raise|assert|class|try|except|finally|lambda|pass|yield|global|async|await)\b|\b(\d[\d_.]*)\b|([A-Za-z_]\w*)(?=\()/g;
function paint(path, text) {
  if (!path.endsWith(".py")) return esc(text);
  let out = "", at = 0;
  for (const m of text.matchAll(TOKENS)) {
    out += esc(text.slice(at, m.index)) + `<span class="hl-${m[1] ? "c" : m[2] ? "s" : m[3] ? "k" : m[4] ? "n" : "f"}">${esc(m[0])}</span>`;
    at = m.index + m[0].length;
  }
  return out + esc(text.slice(at));
}
const atWork = p => ["revising", "checking", "needs_rebase"].includes(p.status);  // the agent has it
const canComment = p => ["ready", "approved", "needs_changes"].includes(p.status) && !(queued(p) && V.landing);
function diffPane(p) {
  const i = issueOf(p.issue), since = ui.round === "since" && p.since.length, files = since ? p.since : p.hunks;
  const missed = p.evidence ? p.evidence.alterations.filter(m => !m.caught) : [], commentable = !since && canComment(p);
  const open = p.comments.filter(c => c.status === "sent" || c.status === "untouched"), drafts = ui.drafts[p.issue] || [];
  let tab = true;
  const line = (f, l) => {
    const side = l.kind === "-" ? "old" : "new", no = l[side], at = `${f.path}|${side}|${no}`, cls = l.kind === "+" ? "add" : l.kind === "-" ? "del" : "";
    const num = commentable ? `<button type="button" data-act="compose" data-file="${esc(f.path)}" data-side="${side}" data-line="${no}" tabindex="${tab ? 0 : -1}" aria-label="Comment on ${side === "old" ? "removed " : ""}line ${no}">${l.new || "&nbsp;"}</button>` : `<span>${l.new || ""}</span>`;
    if (commentable) tab = false;
    const cases = side === "new" && !since ? missed.filter(m => m.file === f.path && m.line === no) : [], draftHere = drafts.map((d, n) => [d, n]).filter(([d]) => anchor(d) === at);
    const c = ui.compose;
    return `<div class="ln ${cls}"><span>${l.old || ""}</span>${num}<span class="k">${l.kind === " " ? "" : l.kind === "-" ? "−" : "+"}</span><code>${paint(f.path, l.text) || " "}</code></div>`
      + (cases.length ? `<div class="under miss"><div class="cap">${icon("circle-alert")}All tests still pass when this line reads</div>${cases.map(m => `<div class="row"><code>${paint(f.path, m.after)}</code>
          ${commentable && !drafts.some(d => d.case === m.after && d.line === no) ? `<button type="button" class="btn sm end" data-act="case" data-file="${esc(f.path)}" data-line="${no}" data-case="${esc(m.after)}">Ask for a test</button>` : ""}</div>`).join("")}</div>` : "")
      + (since ? "" : open.filter(x => anchor(x) === at).map(x => `<div class="under"><div class="row">${avatar(x.by)}<b>${esc(name(x.by))}</b><span class="end">${x.status === "sent" && atWork(p) ? badge("With the agent") : badge("Not addressed", "bad")}</span></div><p>${esc(x.text)}</p></div>`).join(""))
      + draftHere.map(([d, n]) => `<div class="under"><div class="row">${badge("Draft", "accent")}<button type="button" class="btn icon ghost end" data-act="undraft" data-n="${n}" aria-label="Remove this draft">${icon("trash-2")}</button></div><p>${esc(d.text)}</p></div>`).join("")
      + (commentable && c && c.issue === p.issue && anchor(c) === at ? `<form class="under" data-form="comment"><label for="say" class="cap">Comment on line ${no}</label><textarea class="field" id="say" maxlength="1000" required>${esc(c.text)}</textarea>
          <div class="row"><button type="submit" class="btn sm primary">Add comment</button><button type="button" class="btn sm ghost" data-act="nocompose">Cancel</button></div></form>` : "");
  };
  const e = p.ejected && p.status === "needs_changes" ? p.ejected : null;
  return `<section class="diff stack wide" aria-label="${p.issue}"><div class="card"><div class="row small muted" style="margin-bottom:8px">${badge(p.issue)}<span>PR ${p.number} on main <span class="mono small">${esc(p.base)}</span></span></div><h2 style="font-size:20px">${esc(i.title)}</h2>
      <p class="muted" style="margin-top:6px;max-width:72ch">${esc(i.body)}</p>
      ${p.since.length ? `<div class="seg" role="group" aria-label="Which change to show" style="margin-top:14px"><button type="button" data-act="round" data-round="all" aria-pressed="${!since}">Whole change</button><button type="button" data-act="round" data-round="since" aria-pressed="${!!since}">Since the last round</button></div>` : ""}</div>
    ${e ? `<div class="card" style="border-color:rgb(251 113 133/.4)"><div class="card-head" style="margin-bottom:10px">${tile(e.kind === "clash" ? "zap" : "circle-alert", "bad")}<h2>${e.kind === "clash" ? `Fails together with <a href="#review/${e.with}">${e.with}</a>` : e.kind === "conflict" ? "Changes the same lines as a PR ahead of it" : "Fails on the current main"}</h2>
      ${canComment(p) && !since ? `<button type="button" class="btn sm end" data-act="clash">Comment with this failure</button>` : ""}</div>${e.failed.slice(0, 2).map(f => `<p class="mono" style="overflow-wrap:anywhere">${esc(f.test.split("::").pop())}: ${esc(f.why)}</p>`).join("")}</div>` : ""}
    ${since ? "" : resultsCard(p, commentable)}
    ${files.map(f => { const ls = f.hunks.flatMap(h => h.lines), add = ls.filter(l => l.kind === "+").length, del = ls.filter(l => l.kind === "-").length; return `<div class="card flush"><h3 class="file-head">${icon(f.path.startsWith("tests/") ? "flask-conical" : "file-code")}<span>${esc(f.path)}</span><span class="end row">${add ? badge("+" + add, "good") : ""}${del ? badge("−" + del, "bad") : ""}</span></h3>
      <div class="code">${f.hunks.map((h, n) => (n ? `<div class="gap"></div>` : "") + h.lines.map(l => line(f, l)).join("")).join("")}</div></div>`; }).join("")}</section>`;
}
// The same calls on main and on the PR: what a caller gets now.
function resultsCard(p, commentable) {
  const b = p.evidence && p.evidence.behaviour, drafts = ui.drafts[p.issue] || [];
  if (!b) return "";
  const value = v => v === null ? `<span class="muted">not possible</span>` : `<code class="${/^raises /.test(v) ? "err" : ""}">${/^raises /.test(v) ? esc(v) : paint("x.py", v)}</code>`;
  const asked = r => drafts.some(d => d.call === r.call) || p.comments.some(c => c.call === r.call && c.status !== "resolved");
  const few = ui.results !== p.issue && b.rows.length > 5, shown = few ? b.rows.slice(0, 4) : b.rows;
  const rest = [!few && b.changed > b.rows.length ? `${b.changed - b.rows.length} more changed` : "", b.same.length ? `${b.same.join(", ")} ${b.same.length === 1 ? "gives" : "give"} the same results` : ""].filter(Boolean).join(". ");
  return `<section class="card flush" aria-label="Before and after"><div class="card-head">${chip("zap", "Before and after")}<span class="small muted">${plural(b.compared, "call")} on main and on this PR</span><span class="end">${!b.changed ? badge("Same results", "good", "check") : b.untested ? badge(`${b.untested} without a test`, "warn") : badge("All tested", "good", "check")}</span></div>
    ${b.rows.length ? `<ul class="ba">${shown.map(r => `<li><code class="call">${paint("x.py", r.call)}</code><span class="was"><span class="sr">Before: </span>${value(r.before)}</span>${icon("arrow-right")}<span class="now"><span class="sr">After: </span>${value(r.after)}</span>
      <span class="do">${r.tested ? badge("Tested", "good", "check") : asked(r) ? badge("Asked", "accent") : commentable && r.line ? `<button type="button" class="btn sm" data-act="call" data-id="${esc(r.call)}">Ask for a test</button>` : badge("No test", "warn")}</span></li>`).join("")}</ul>` : ""}
    ${few ? `<p class="more"><button type="button" class="btn sm" data-act="results">Show ${b.rows.length - shown.length} more</button></p>` : ""}
    ${rest ? `<p class="small muted more">${esc(rest)}.</p>` : ""}</section>`;
}
function actPane(p) {
  const drafts = ui.drafts[p.issue] || [], left = Review.missing(p.required || {count: 1, groups: []}, p.approvals, p.comments), mine = p.approvals.includes(me);
  let button = "", hint = "", title = says(p);
  if (drafts.length) { title = plural(drafts.length, "comment") + " ready"; button = `<button type="button" class="btn" data-act="send"${can("pr.review") ? "" : " disabled"}>${icon("send")}Send to the agent</button>`; if (!can("pr.review")) hint = `${first(me)} can't ask for changes.`; }
  else if (p.status === "merged") hint = `By ${name(p.merged_by)}.`;
  else if (queued(p)) button = `<a class="btn" href="#queue">Open the queue${icon("arrow-right")}</a>`;
  else if (p.status === "ready" && p.comments.some(c => c.status === "untouched")) hint = "Resolve the open comment, or send it back.";
  else if (p.status === "ready" && !mine) { hint = can("pr.approve") ? "Needs " + left.join(" and ") + "." : `${first(me)} can't approve.`; button = `<button type="button" class="btn" data-act="approve"${can("pr.approve") ? "" : " disabled"}>${icon("check")}Approve</button>`; }
  else if (p.status === "ready") hint = `Still needs ${left.join(" and ")}.`;
  else if (p.status === "approved") { button = `<button type="button" class="btn" data-act="enqueue"${can("pr.merge") && !V.landing ? "" : " disabled"}>${icon("layers")}Add to the queue</button>`; if (!can("pr.merge")) hint = "The tech lead queues it."; else if (V.landing) hint = "The queue is testing now."; }
  else if (p.status === "needs_changes") hint = "Comment on a line to send it back.";
  return `<section class="card hero act" aria-label="Decision"><div class="row"><span class="badge">${p.issue}</span></div><h2>${esc(title)}</h2>${hint ? `<p>${esc(hint)}</p>` : ""}${button}
    ${mine && ["ready", "approved"].includes(p.status) && !V.landing ? `<button type="button" class="btn sm" style="margin-top:0;background:rgb(0 0 0/.22);color:#fff" data-act="withdraw">${icon("undo-2")}Withdraw my approval</button>` : ""}</section>`;
}
function infoPane(p) {
  const q = p.required || {count: 1, groups: []}, owners = new Set(), slot = (what, by, who) => `<li>${by ? avatar(by) : `<span class="avatar none">${icon("user-round")}</span>`}<span class="grow">${by ? `<b>${esc(name(by))}</b>` : esc(who)}<span class="sub">${esc(what)}</span></span>${by ? tile("check", "good") : ""}</li>`;
  const needs = q.groups.map(g => { const by = p.approvals.find(u => g.owners.includes(u) && !owners.has(u)) || p.approvals.find(u => g.owners.includes(u)); if (by) owners.add(by);
    return slot(`Owner of ${g.files.map(f => f.split("/").pop()).join(", ")}`, by, or(g.owners.map(first))); });
  const rest = p.approvals.filter(u => !owners.has(u)), extra = q.count - q.groups.length;
  for (let n = 0; n < Math.max(extra, rest.length); n++) needs.push(slot(n < extra && q.groups.length ? "Second person" : "Reviewer", rest[n], "Anyone who reviews"));
  const e = p.evidence, caught = e ? e.alterations.filter(m => m.caught).length : 0, RISK = {low: ["good", "var(--good)"], medium: ["warn", "var(--warn)"], high: ["bad", "var(--bad)"]};
  const check = (ok, what, says, no = ["x", "bad"]) => `<li>${ok === null ? tile("minus") : ok ? tile("check", "good") : tile(...no)}<span class="grow">${what}<span class="sub">${esc(says)}</span></span></li>`;
  return `<aside class="info grid" aria-label="Approvals and checks">
    ${p.risk ? `<section class="card"><div class="row" style="gap:18px;margin-bottom:16px">${ring(p.risk.points / 100, p.risk.points, (RISK[p.risk.level] || RISK.low)[1])}<div><h2>Risk</h2>${badge(up1(p.risk.level), (RISK[p.risk.level] || RISK.low)[0])}</div></div>
      <ul class="facts small">${p.risk.parts.map(x => `<li><span class="grow">${esc(x.what)}</span><span class="badge num">+${x.points}</span></li>`).join("")}</ul></section>` : ""}
    <section class="card"><div class="card-head">${chip("users", "Approvals")}<span class="small muted end num">${Math.min(p.approvals.length, q.count)} of ${q.count}</span></div><ul class="facts">${needs.join("")}</ul></section>
    ${e ? `<section class="card"><div class="card-head">${chip("flask-conical", "Checks")}</div><ul class="facts">${check(p.acceptance.passed, "Hidden test", p.acceptance.summary)}
      ${check(e.without_change === "fails", "New tests without the change", {fails: "Fail, as they should", passes: "Pass too", none: "No tests"}[e.without_change])}
      ${check(e.alterations.length ? caught === e.alterations.length : null, "Altered lines caught", e.alterations.length ? `${caught} of ${e.alterations.length}` : "Nothing to alter", ["circle-alert", "warn"])}</ul></section>` : ""}
    ${p.comments.length ? `<section class="card"><div class="card-head">${chip("message-square", "Comments")}</div><ul class="log">${p.comments.map(c => `<li>${esc(c.text)}<small>${esc(name(c.by))}, ${{sent: atWork(p) ? "with the agent" : "not addressed", addressed: "addressed in the next round", untouched: "not addressed", resolved: "resolved by " + esc(first(c.resolved_by || ""))}[c.status]}</small>
      ${c.status === "untouched" || (c.status === "sent" && !atWork(p)) ? `<button type="button" class="btn sm" style="margin-top:8px" data-act="resolve" data-id="${c.id}"${can("pr.review") ? "" : " disabled"}>Resolve</button>` : ""}</li>`).join("")}</ul></section>` : ""}
    <section class="card"><details><summary>History</summary><ul class="log">${p.history.slice().reverse().map(h => `<li>${esc(up1(h.what))}<small>${esc(h.at)}</small></li>`).join("")}</ul></details>
      <p style="margin-top:12px"><a href="#tickets/${p.issue}">Every step of the run</a></p></section></aside>`;
}

// ------------------------------------------------------------------ queue
const WHY = {batch: () => "Whole batch", again: () => "Same again", search: s => s.set.length === 1 ? "Only " + s.set[0] : "First " + s.set.length, alone: s => s.set[0] + " alone", partner: s => s.set.length === 2 ? "With " + s.set[0] : "With first " + (s.set.length - 1)};
function board(b) {
  const cols = b.steps.length, at = (r, c, cls, html) => `<div class="${cls}" style="grid-area:${r}/${c}">${html}</div>`;
  let h = at(1, 1, "h", "");
  b.steps.forEach((s, n) => { h += at(1, n + 2, "h" + (s.ok ? "" : " red"), esc(WHY[s.why](s))); });
  b.order.forEach((id, r) => {
    h += at(r + 2, 1, "who1", `<a class="tk" href="#review/${id}">${id}</a>`);
    b.steps.forEach((s, n) => { const on = s.set.includes(id); h += at(r + 2, n + 2, `c${s.ok ? "" : " red"}${on ? "" : " out"}`, `<span class="node">${on ? icon(s.ok ? "check" : "x") : ""}<span class="sr">${on ? (s.ok ? "in, green" : "in, red") : "left out"}</span></span>`); });
    const end = b.running ? "" : b.landed.includes(id) ? badge("Merged", "good", "git-merge") : b.ejected && b.ejected.issue === id ? badge("Back to review", "bad", "undo-2") : badge("Next batch");
    h += at(r + 2, cols + 2, "last", end);
  });
  b.steps.forEach((s, n) => { h += at(b.order.length + 2, n + 2, "f" + (s.ok ? "" : " red"), s.conflict ? "conflict" : esc(s.summary).replace(", ", "<br>")); });
  const e = b.ejected;
  return `<section class="card flush" aria-label="Batch ${b.id}"><div class="card-head">${chip("flask-conical", "Batch " + b.id)}<span class="small muted">${esc(b.at)}</span><span class="end">${b.running ? `<span class="pulse">${badge("Testing", "accent", "loader")}</span>` : badge(`${b.landed.length} of ${b.order.length} merged`, e ? "warn" : "good")}</span></div>
    ${e ? `<div class="card-head">${tile("zap", "bad")}<div class="grow" style="flex:1;min-width:200px"><b>${e.issue}</b> ${e.kind === "clash" ? `passes alone and fails together with <b>${e.with}</b>` : e.kind === "conflict" ? "changes the same lines as a PR ahead of it" : "fails on the current main"}${e.failed[0] ? `<span class="sub mono" style="overflow-wrap:anywhere">${esc(e.failed[0].test.split("::").pop())}</span>` : ""}</div><a class="btn sm" href="#review/${e.issue}">Review ${e.issue}</a></div>` : ""}
    <div class="runs" tabindex="0" role="group" aria-label="Test runs of batch ${b.id}"><div class="board">${h}</div></div>
    ${b.flaky.length ? `<p class="small muted" style="padding:0 24px 18px">Red once, then green: <span class="mono small">${esc(b.flaky.join(", "))}</span></p>` : ""}</section>`;
}
function queueView() {
  const ok = V.prs.filter(p => p.status === "approved" && !queued(p)).map(p => p.issue), lead = can("pr.merge") && !V.landing, n = V.queue.length;
  const move = (id, act, ic, label, on) => `<button type="button" class="btn icon" data-act="${act}" data-id="${id}" aria-label="${label}"${on && lead ? "" : " disabled"}>${icon(ic)}</button>`;
  return `${head("Queue", "")}<div class="grid g-side"><section class="card flush" aria-label="Waiting"><div class="card-head">${chip("layers", "Next batch")}${ok.length ? `<button type="button" class="btn sm end" data-act="addall"${lead ? "" : " disabled"}>${icon("plus")}Add ${ok.length === 1 ? ok[0] : ok.length + " approved"}</button>` : ""}</div>
      ${n ? `<ul class="list">${V.queue.map((id, k) => `<li><span class="tile accent num">${k + 1}</span><span class="grow"><a class="t" href="#review/${id}">${esc(issueOf(id).title)}</a><span class="sub">${id}</span></span>
        <span class="row" style="flex-wrap:nowrap">${move(id, "up", "arrow-up", `Move ${id} up`, k)}${move(id, "down", "arrow-down", `Move ${id} down`, k < n - 1)}${move(id, "unqueue", "x", `Remove ${id} from the queue`, true)}</span></li>`).join("")}</ul>` : empty("layers", `Nothing is queued. Approve a PR in <a href="#review">Review</a>.`)}</section>
    <section class="card hero lead"><span class="badge">main ${esc(V.main)}</span><h2>${V.landing ? "Testing together" : n ? `${plural(n, "pull request")} ready to merge` : "Main is up to date"}</h2>${can("pr.merge") ? "" : `<p>Only the tech lead can change or run the queue.</p>`}
        <button type="button" class="btn" data-act="runqueue"${lead && n ? "" : " disabled"}>${icon(V.landing ? "loader" : "play")}${V.landing ? "Testing" : "Test and merge"}</button></section></div>
    ${V.batches.slice().reverse().map(board).join("")}
      <section class="card"><div class="card-head">${chip("git-merge", "Merged")}</div>${V.merges.length ? `<ul class="log cols">${V.merges.slice().reverse().map(m => `<li><a href="#tickets/${m.issue}">${m.issue}</a> by ${esc(name(m.by))}<small>${esc(m.at)}, main <span class="mono small">${esc(m.from)}</span> to <span class="mono small">${esc(m.to)}</span></small></li>`).join("")}</ul>` : `<p class="muted">Nothing merged yet.</p>`}</section>`;
}

// ------------------------------------------------------------------ tickets
const TICKET_TABS = [["tickets", "All"], ["tickets/triage", "Triage"]];
const GROUPS = {all: ["All", () => true], person: ["Needs a person", s => /^Needs a person|reporter/.test(s)], work: ["In progress", s => !/^(Needs a person|Merged|Taken by)|reporter/.test(s)], taken: ["Taken over", s => /^Taken by/.test(s)], done: ["Merged", s => s === "Merged"]};
function tickets(arg) {
  if (arg === "triage") return triageView();
  if (arg && V.board.some(b => b.issue === arg)) return ticket(arg);
  return `${head("Tickets", "", seg(TICKET_TABS, "tickets", "Pages in this section"))}<section class="card flush"><div class="card-head"><div class="seg" role="group" aria-label="Which tickets">${Object.entries(GROUPS).map(([k, [l, f]]) => `<button type="button" data-act="group" data-id="${k}" aria-pressed="${ui.group === k}">${l}<span class="num">${V.board.filter(b => f(ticketStage(b))).length}</span></button>`).join("")}</div>
    <div class="search end">${icon("search")}<label for="q" class="sr">Search tickets</label><input type="search" class="field" id="q" value="${esc(ui.q)}" placeholder="Search"></div></div><div class="scroll" id="rows">${ticketRows()}</div></section>`;
}
function ticketRows() {
  const q = ui.q.trim().toLowerCase(), rows = V.board.filter(b => GROUPS[ui.group][1](ticketStage(b)) && (b.issue + " " + b.title + " " + ticketStage(b)).toLowerCase().includes(q)).reverse(), top = Math.max(...V.board.map(b => b.cost || 0), 1e-9);
  return rows.length ? `<table><thead><tr><th>Ticket</th><th>Stage</th><th class="r hide">Runs</th><th class="r hide">Model cost</th></tr></thead><tbody>${rows.map(b => `<tr><td><a class="t" href="#tickets/${b.issue}">${esc(b.title)}</a><span class="sub">${b.issue}</span></td><td>${status(ticketStage(b))}</td><td class="r hide">${b.runs || ""}</td>
    <td class="r hide" style="width:170px">${b.cost ? `${money(b.cost, 3)}<div class="bar" style="height:5px;margin-top:5px"><i style="width:${b.cost / top * 100}%"></i></div>` : ""}</td></tr>`).join("")}</tbody></table>` : empty("search", "No ticket matches.");
}
const target = e => { const a = e.args || {}; return a.path || a.cmd || a.title || a.reason || ""; };
const TOOL = {read: "file-text", edit: "pencil", write: "file-plus", bash: "terminal", open_pr: "git-pull-request", stop: "hand", escalate: "hand"};
function ticket(id) {
  const i = issueOf(id), b = V.board.find(x => x.issue === id), t = V.triage.find(x => x.issue === id), h = V.handoffs.find(x => x.issue === id), runs = V.runs.filter(r => r.issue === id), p = prOf(id);
  const run = runs.find(r => r.id === ui.run) || runs[runs.length - 1], OUT = {draft_pr: ["PR opened", "good"], escalated: ["Stopped", "warn"]};
  const steps = run ? run.events.map(e => { const no = ["denied", "refused", "error"].includes(e.decision), red = e.passed === false;
    return `<div class="step">${tile(no ? "ban" : TOOL[e.tool] || "bot", no || red ? "bad" : e.passed ? "good" : "accent")}<div>${e.say ? `<p><b>${esc(e.say)}</b></p>` : ""}${String(e.result).startsWith(target(e) + " ") ? "" : `<p class="mono">${esc(target(e))}</p>`}
      <p class="${no || red ? "err" : "muted"}">${esc(e.result)}</p>${e.output && red ? `<details class="well" style="margin-top:8px"><summary>Test output</summary><pre>${esc(e.output)}</pre></details>` : ""}</div>${no ? badge(e.decision === "denied" ? "Blocked" : up1(e.decision), "bad") : badge(e.tool === "bash" ? "run" : e.tool.replace("_", " "))}</div>`; }).join("") : "";
  return `${head(i.title, "", `<a class="btn" href="#tickets">All tickets</a>`)}<div class="grid g-side"><div class="stack wide"><section class="card"><div class="row" style="margin-bottom:10px">${badge(id)}${status(ticketStage(b))}</div><p style="max-width:72ch">${esc(i.body)}</p></section>
      <section class="card">${runs.length > 1 ? `<div class="seg" role="group" aria-label="Runs" style="margin-bottom:16px">${runs.map(r => `<button type="button" data-act="showrun" data-id="${esc(r.id)}" aria-pressed="${r === run}">${r.mode === "revise" ? "Round " + (r.round + 1) : r.mode === "rebase" ? "Redone on " + esc(r.base) : "Run " + r.n}</button>`).join("")}</div>` : ""}
      ${run ? `<div class="card-head">${chip("bot", "Sample session")}<span class="small muted">${esc(run.at)}, main <span class="mono small">${esc(run.base)}</span>, ${money(run.cost, 3)}</span><span class="end">${badge(...(OUT[run.outcome] || [run.outcome]))}</span></div><div class="steps">${steps}</div>` : empty("bot", "The agent has not run on this ticket.")}</section></div>
    <div class="stack wide">${h ? (h.taken_by ? `<section class="card"><div class="row" style="gap:12px;margin-bottom:10px">${avatar(h.taken_by)}<h2>Taken by ${esc(name(h.taken_by))}</h2></div><p class="muted">${esc(up1(h.reason))}</p>${h.note ? `<p class="well" style="margin-top:12px">${esc(h.note)}</p>` : ""}</section>`
      : `<section class="card"><div class="row" style="gap:12px;margin-bottom:10px">${tile("hand", "warn")}<h2>Needs a person</h2></div><p class="muted">${esc(up1(h.reason))}</p><form data-form="take" data-id="${id}" style="margin-top:14px"><label for="note" class="lb">Note</label><textarea class="field" id="note" data-note="${id}" maxlength="2000">${esc(ui.notes[id] || "")}</textarea><button type="submit" class="btn primary full" style="margin-top:12px"${can("handoff.take") ? "" : " disabled"}>Take it over</button></form></section>`) : ""}
      ${p ? `<section class="card"><div class="card-head">${chip("git-pull-request", "PR " + p.number)}<span class="end">${status(says(p))}</span></div>${p.status === "merged" ? "" : `<a class="btn full" style="margin-bottom:16px" href="#review/${id}">Review it${icon("arrow-right")}</a>`}<ul class="log">${p.history.map(x => `<li>${esc(up1(x.what))}<small>${esc(x.at)}</small></li>`).join("")}</ul></section>` : ""}
      ${t ? `<section class="card"><div class="card-head">${chip("funnel", "Triage")}<span class="end">${decided(t.decision)}</span></div><p class="muted">${esc(up1(t.reason))}.</p>${t.needs ? `<p class="well" style="margin-top:12px">${esc(t.needs)}</p>` : ""}</section>` : ""}</div></div>`;
}
const DECISION = {run: "run it", handoff: "needs a person", clarify: "ask the reporter"};
const decided = d => badge(up1(DECISION[d]), {run: "good", handoff: "warn", clarify: "accent"}[d], {run: "play", handoff: "hand", clarify: "message-square"}[d]);
const tryTriage = () => { const t = ui.trial, r = Gate.triage({id: "TRY", title: t.title, body: t.body, labels: t.labels.split(",").map(s => s.trim()).filter(Boolean)}, policyNow().policy, V.history, V.settings.run_estimate);
  return `<div class="well stack" style="gap:8px"><div class="row">${decided(r.decision)}${r.decision === "run" ? `<span class="small muted end">about ${money(r.estimate, 3)}</span>` : ""}</div><p>${esc(up1(r.reason))}.</p></div>`; };
function triageView() {
  const marked = (text, t) => t.signals.reduce((h, s) => s.matched ? h.split(esc(s.matched)).join(`<mark>${esc(s.matched)}</mark>`) : h, esc(text)), n = d => V.triage.filter(t => t.decision === d).length;
  return `${head("Triage", "", seg(TICKET_TABS, "tickets/triage", "Pages in this section"))}<div class="grid g-side"><section class="card flush"><div class="card-head">${chip("funnel", "Decisions")}<span class="end row">${badge(`${n("run")} run`, "good")}${badge(`${n("handoff")} to a person`, "warn")}${badge(`${n("clarify")} asked`, "accent")}</span></div><div class="scroll"><table><tbody>
    ${V.triage.slice().sort((a, b) => b.issue.localeCompare(a.issue)).map(t => { const i = issueOf(t.issue); return `<tr><td><a class="t" href="#tickets/${t.issue}">${marked(i.title, t)}</a><span class="sub">${t.issue}${t.decision === "run" ? "" : ". " + esc(up1(t.reason))}</span></td><td class="r">${decided(t.decision)}</td></tr>`; }).join("")}</tbody></table></div></section>
    <section class="card stack">${chip("flask-conical", "Try an issue")}<div><label for="tt" class="lb">Title</label><input type="text" class="field" id="tt" value="${esc(ui.trial.title)}"></div><div><label for="tb" class="lb">Description</label><textarea class="field" id="tb">${esc(ui.trial.body)}</textarea></div>
      <div><label for="tl" class="lb">Labels</label><input type="text" class="field" id="tl" value="${esc(ui.trial.labels)}"></div><div id="tres" aria-live="polite">${tryTriage()}</div></section></div>`;
}

// ------------------------------------------------------------------ policy
const words = k => ({max_failed_test_runs: "Failed test runs before it stops", max_denials: "Blocked actions before it stops", max_files_changed: "Files per change", max_diff_lines: "Lines per change", allowed_write_paths: "Paths it may write",
  protected_paths: "Paths it may only read", denied_paths: "Paths it may never open", allowed_commands: "Commands it may run", daily_budget: "Daily budget", run_estimate: "Estimate per run", run_hour: "Hour waiting runs start", alert_channel: "Slack channel",
  label: "Label that starts the agent", issue_prefix: "Ticket prefix", webhook_url: "Webhook address", rate_per_minute: "API calls per minute", digest_weekday: "Report day", digest_hour: "Report hour"}[k] || k.replace(/_/g, " "));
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
const VTONE = {solved: "good", correct_handoff: "good", wrong_fix: "bad", missed: "warn"};
const turn = (a, b) => `<span class="row" style="gap:6px;flex-wrap:nowrap">${a}${icon("arrow-right")}${b}</span>`;
const effect = (id, right, note) => `<li><span class="grow"><a class="t" href="#tickets/${id}">${id}</a>${note ? `<span class="sub">${esc(note)}</span>` : ""}</span>${right}</li>`;
function policyResult() {
  const no = Gate.floor(draft()), diff = changed(), keys = Object.keys(diff), lead = can("policy.apply"), verdict = v => badge(VERDICT[v] || v, VTONE[v]);
  const card = (title, body) => `<section class="card flush"><div class="card-head">${chip("flask-conical", title)}</div>${body}</section>`;
  const apply = (act, text) => `<div class="card-head" style="border-bottom:0">${`<button type="button" class="btn primary" data-act="${act}"${lead ? "" : " disabled"}>${text}</button>`}<button type="button" class="btn ghost" data-act="resetpolicy">Discard</button>${lead ? "" : `<p class="small muted">Only the tech lead applies a policy.</p>`}</div>`;
  if (no) return `<section class="card" style="border-color:rgb(251 113 133/.4)"><div class="row" style="gap:12px;margin-bottom:10px">${tile("ban", "bad")}<h2>Refused</h2><button type="button" class="btn sm ghost end" data-act="resetpolicy">Discard</button></div><p class="err">${esc(up1(no))}.</p></section>`;
  if (!keys.length) return `<section class="card hero"><span class="badge">Active</span><h2>Version ${policyNow().version}</h2><p>Change a limit to see which tickets it affects.</p></section>`;
  if (!CARD) {
    const w = ui.preview && ui.preview.whatif && JSON.stringify(ui.preview.changes) === JSON.stringify(diff) ? ui.preview.whatif : null;
    return card("What would change", w ? `<ul class="list"><li><span class="grow">Right calls</span>${turn(badge(w.right_calls[0]), badge(w.right_calls[1]))}</li><li><span class="grow">Cost</span>${turn(badge(money(w.cost[0], 3)), badge(money(w.cost[1], 3)))}</li>
      ${w.tickets.filter(t => t.before !== t.after).map(t => effect(t.issue, turn(verdict(t.before), verdict(t.after)))).join("")}${w.triage.map(t => effect(t.issue, turn(decided(t.before), decided(t.after)), "Triage")).join("")}</ul>${apply("applytoken", `Apply as version ${V.policies.length + 1}`)}`
      : `<div class="card-head" style="border-bottom:0"><button type="button" class="btn primary" data-act="preview"${can("policy.preview") ? "" : " disabled"}>${icon("play")}Replay the sample sessions</button><button type="button" class="btn ghost" data-act="resetpolicy">Discard</button></div>`);
  }
  const base = simulate(policyNow().policy), rows = simulate(draft()).map((x, n) => ({x, b: base[n]})).filter(({x, b}) => x.after !== b.after || x.note !== b.note);
  const routed = V.triage.map(t => ({t, now: Gate.triage(issueOf(t.issue), policyNow().policy, V.history, V.settings.run_estimate).decision, then: Gate.triage(issueOf(t.issue), draft(), V.history, V.settings.run_estimate).decision})).filter(r => r.now !== r.then);
  return card("What would change", (rows.length || routed.length ? `<ul class="list">${rows.map(({x, b}) => effect(x.issue, b.after && x.after && x.after !== b.after ? turn(verdict(b.after), verdict(x.after)) : b.after ? verdict(b.after) : badge("Open"), x.note + (x.cost != null && b.cost != null && x.cost !== b.cost ? `, ${money(b.cost, 3)} to ${money(x.cost, 3)}` : ""))).join("")}
      ${routed.map(r => effect(r.t.issue, turn(decided(r.now), decided(r.then)), "Triage")).join("")}</ul>` : empty("circle-check", "No sample session or ticket is affected.")) + apply("applypolicy", `Apply as version ${V.policies.length + 1}`));
}
let policyArg = null;
function policyView(arg) {
  if (arg !== policyArg) { policyArg = arg; if (PRESETS[arg]) ui.policy = Object.assign(copy(policyNow().policy), copy(PRESETS[arg][1])); }
  const d = draft();
  const range = k => { const [lo, hi] = Gate.RANGES[k]; return `<div><label for="f-${k}" class="fld"><span>${words(k)}</span><b class="badge accent num" id="v-${k}">${d[k]}</b></label><input type="range" id="f-${k}" data-k="${k}" min="${lo}" max="${hi}" value="${d[k]}"></div>`; };
  const list = k => `<div><label for="l-${k}" class="lb">${words(k)}</label><textarea id="l-${k}" data-l="${k}" class="field mono" rows="${Math.max(3, d[k].length)}" spellcheck="false">${esc(d[k].join("\n"))}</textarea></div>`;
  return `${head("Policy", "What the agent may do on its own")}<div class="seg" role="group" aria-label="Try a change" style="justify-self:start">${Object.entries(PRESETS).map(([k, p]) => `<button type="button" data-act="preset" data-id="${k}" aria-pressed="${JSON.stringify(changed()) === JSON.stringify(changedBy(p[1]))}">${esc(p[0])}</button>`).join("")}</div>
    <div class="grid g-side split"><div class="stack wide"><section class="card stack" aria-label="Limits"><div>${chip("gauge", "Limits")}</div><div class="grid g2">${["max_failed_test_runs", "max_denials", "max_files_changed", "max_diff_lines"].map(range).join("")}</div></section>
      <section class="card stack" aria-label="Access"><div>${chip("folder-lock", "Access")}</div><div class="grid g2">${["allowed_write_paths", "protected_paths", "denied_paths", "allowed_commands"].map(list).join("")}</div></section></div>
    <div class="stack wide"><div id="labres" class="lead" aria-live="polite">${policyResult()}</div>
      <section class="card"><div class="card-head">${chip("history", "Versions")}</div><ul class="log">${V.policies.slice().reverse().map(v => `<li><b>Version ${v.version}</b> ${v.status === "active" ? badge("Active", "good") : ""}<div class="muted">${esc(/ /.test(v.note || "") ? up1(v.note) : v.note)}</div><small>${esc(name(v.by))}, ${esc(v.at)}</small></li>`).join("")}</ul></section></div></div>`;
}
const changedBy = c => { const now = policyNow().policy; return Object.fromEntries(Object.keys(now).filter(k => c[k] !== undefined && JSON.stringify(c[k]) !== JSON.stringify(now[k])).map(k => [k, c[k]])); };

// ------------------------------------------------------------------ overview: the pipeline, the week, the scorecard
const REPORT_TABS = [["report", "Week"], ["report/scorecard", "Scorecard"]];
const LANES = [["Triage", "funnel"], ["Agent", "bot"], ["Review", "git-pull-request"], ["Queue", "layers"], ["Main", "git-merge"]];
function laneOf(b) {  // where a ticket is now, and how far it got
  const p = prOf(b.issue);
  if (p) return p.status === "merged" ? 4 : queued(p) ? 3 : ["revising", "checking", "needs_rebase"].includes(p.status) ? 1 : 2;
  return V.runs.some(r => r.issue === b.issue) ? 1 : 0;
}
function pipeline() {
  const at = V.board.map(b => [b, laneOf(b), prOf(b.issue) ? 2 : 0]), reached = LANES.map((_, n) => at.filter(([, l, far]) => Math.max(l, far) >= n).length), top = Math.max(1, reached[0]);
  const H = 118, half = n => Math.max(1.5, reached[n] / top * (H / 2 - 4)), w = 200;
  let up = `M0 ${H / 2 - half(0)}`, down = "";
  reached.forEach((_, n) => { const x = n * w, h = half(n); up += ` L${x + w * .62} ${H / 2 - h}`; if (n < 4) up += ` C${x + w * .85} ${H / 2 - h} ${x + w * .85} ${H / 2 - half(n + 1)} ${x + w * 1.08} ${H / 2 - half(n + 1)}`; else up += ` L${x + w} ${H / 2 - h}`; });
  for (let n = 4; n >= 0; n--) { const x = n * w, h = half(n); down += n === 4 ? ` L${x + w} ${H / 2 + h}` : ""; down += ` L${n ? x + w * .08 : 0} ${H / 2 + h}`; if (n) down += ` C${x - w * .15} ${H / 2 + h} ${x - w * .15} ${H / 2 + half(n - 1)} ${x - w * .38} ${H / 2 + half(n - 1)}`; }
  const tone = b => { const s = ticketStage(b); return (TONE.find(([r]) => r.test(s)) || [])[1]; };
  return `<section class="card" aria-label="Pipeline"><div class="card-head">${chip("git-commit-horizontal", "From ticket to main")}</div><div class="flow">
    ${LANES.map(([l, ic], n) => `<div class="st" style="grid-column:${n + 1}"><div class="label">${icon(ic)}${l}</div><div class="big">${reached[n]}</div></div><div class="here" style="grid-column:${n + 1}">${at.filter(([, x]) => x === n).map(([b]) => `<a class="tk ${{warn: "warn", bad: "bad", accent: "accent"}[tone(b)] || ""}" href="#${prOf(b.issue) && n > 1 && n < 4 ? "review" : "tickets"}/${b.issue}" title="${esc(b.title)}">${b.issue}</a>`).join("")}</div>`).join("")}
    <svg viewBox="0 0 1000 ${H}" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="fl"><stop stop-color="#047857"/><stop offset="1" stop-color="#34d399"/></linearGradient></defs><path d="${up}${down}Z" fill="url(#fl)" opacity=".9"/></svg></div></section>`;
}
function costChart() {
  const by = {}; V.runs.forEach(r => { by[r.day] = (by[r.day] || 0) + r.cost; });
  const keys = Object.keys(by).sort(), days = [];
  if (!keys.length) return empty("coins", "The agent has not run yet.");
  const DAY = 86400000, last = Date.parse(keys[keys.length - 1] + "T00:00Z");  // the last eight days that had a run in them, empty days included
  for (let t = Math.max(Date.parse(keys[0] + "T00:00Z"), last - 7 * DAY); t <= last; t += DAY) days.push(new Date(t).toISOString().slice(0, 10));
  const budget = V.settings.daily_budget, top = Math.max(budget, ...days.map(k => by[k] || 0)) * 1.12 || 1, say = k => { const x = new Date(k + "T00:00Z"); return ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][x.getUTCDay()] + " " + x.getUTCDate(); };
  return `<div class="chart" role="img" aria-label="Model cost by day: ${days.map(k => `${say(k)} ${money(by[k] || 0)}`).join(", ")}">${days.map(k => { const n = by[k] || 0; return `<div class="col"><div class="plot" style="--h:${n / top * 100}%"><i class="${n ? "" : "zero"}" style="height:${n / top * 100}%"></i>${n ? `<span class="tip">${money(n)}</span>` : ""}</div><span>${say(k).split(" ").map(x => `<span>${x}</span>`).join(" ")}</span></div>`; }).join("")}
    <div class="limit" style="--at:${budget / top}"><span>Budget ${money(budget)}</span></div></div>`;
}
function nextUp() {  // the one thing to do now
  const p = waiting().sort((a, b) => RANK(a) - RANK(b) || ((b.risk || {}).points || 0) - ((a.risk || {}).points || 0))[0], n = V.queue.length;
  if (p) return `<section class="card hero lead"><span class="badge">${esc(says(p))}</span><h2>${esc(issueOf(p.issue).title)}</h2><p>${p.issue}</p>${p.risk ? `<div class="points"><b class="num">${p.risk.points}</b> ${esc(p.risk.level)} risk</div><ul>${p.risk.parts.slice(0, 3).map(x => `<li><span>${esc(x.what)}</span><span class="num">+${x.points}</span></li>`).join("")}</ul>` : ""}<a class="btn" href="#review/${p.issue}">Review${icon("arrow-right")}</a></section>`;
  if (n) return `<section class="card hero lead"><span class="badge">${V.landing ? "Being tested" : "Queue"}</span><h2>${plural(n, "pull request")} ready to merge</h2><a class="btn" href="#queue">Open the queue${icon("arrow-right")}</a></section>`;
  return `<section class="card hero lead"><span class="badge">main ${esc(V.main)}</span><h2>Nothing waits for you</h2><a class="btn" href="#tickets">All tickets${icon("arrow-right")}</a></section>`;
}
const WHYS = {triage: "Triage, before any run", tests: "Tests stayed red", acceptance: "Failed the hidden test", guardrail: "Blocked actions", rounds: "Out of review rounds"};
function report(arg) {
  const tabs = CARD ? seg(REPORT_TABS, arg === "scorecard" ? "report/scorecard" : "report", "Pages in this section") : "";
  if (arg === "scorecard" && CARD) {
    const s = CARD.summary, e = CARD.triage_eval;
    return `${head("Scorecard", "", tabs)}<div class="grid g2"><section class="card row" style="gap:20px">${ring(s.right_calls / s.tickets, s.right_calls)}<div><h2>${s.right_calls} of ${s.tickets} right calls</h2><p class="muted">${money(s.cost, 3)} at example prices</p></div></section>
      <section class="card row" style="gap:20px">${ring(e.passed / e.total, e.passed)}<div><h2>${e.passed} of ${e.total} triaged as expected</h2><p class="muted">Held-back issues</p></div></section></div>
      <section class="card flush"><div class="card-head">${chip("list-checks", "Sample sessions")}</div><div class="scroll"><table><thead><tr><th>Ticket</th><th>Result</th><th class="r hide">Test runs</th><th class="r hide">Blocked</th><th class="r">Cost</th></tr></thead><tbody>
      ${CARD.runs.map(r => `<tr><td><a class="t" href="#tickets/${r.issue}">${esc(issueOf(r.issue).title)}</a><span class="sub">${r.issue}</span></td><td>${badge(VERDICT[r.verdict], VTONE[r.verdict])}</td><td class="r hide">${r.test_runs}</td><td class="r hide">${r.denials || ""}</td><td class="r">${money(r.cost, 3)}</td></tr>`).join("")}</tbody></table></div></section>`;
  }
  const d = V.digests[V.digests.length - 1], n = waiting().length, people = V.board.filter(b => /^Needs a person|reporter/.test(ticketStage(b)));
  const needs = people.map(b => { const h = V.handoffs.find(x => x.issue === b.issue && x.status === "open"), t = V.triage.find(x => x.issue === b.issue) || {}; return `<li>${tile(h ? "hand" : "message-square", "warn")}<span class="grow"><a class="t" href="#tickets/${b.issue}">${esc(b.title)}</a><span class="sub">${b.issue}, ${h ? esc((WHYS[h.kind] || h.kind).toLowerCase()) : "waiting for the reporter"}</span></span><a class="btn sm" href="#tickets/${b.issue}">${h ? "Take" : "Open"}<span class="sr"> ${b.issue}</span></a></li>`; });
  const handed = d ? Object.entries(d.handoffs) : [], most = Math.max(1, ...handed.map(x => x[1]));
  return `${head("Overview", `${n ? `${plural(n, "pull request")} ${n === 1 ? "needs" : "need"} you` : "No pull request waits"}${people.length ? `, ${plural(people.length, "ticket")} ${people.length === 1 ? "needs" : "need"} a person` : ""}`, tabs)}
    <div class="grid g-side even">${pipeline()}${nextUp()}</div>
    ${d ? `<div class="grid g4">${kpi("git-merge", "Merged in the week", d.merged.length, d.cost_per_merged ? badge(money(d.cost_per_merged) + " each", "good") : "")}${kpi("coins", "Model cost", money(d.spend), badge(plural(d.runs, "run")))}${kpi("shield-check", "Wrong fixes caught", d.caught_by_eval.length, d.caught_by_eval.length ? badge("Hidden test", "accent") : "")}${kpi("funnel", "Saved by triage", money(d.triage_saved), d.handoffs.triage ? badge(`${d.handoffs.triage} not run`) : "")}</div>` : ""}
    <div class="grid g2"><section class="card"><div class="card-head" style="margin:0">${chip("coins", "Model cost by day")}</div>${costChart()}</section>
      <section class="card flush"><div class="card-head">${chip("list-checks", "Needs a person")}<span class="small muted">${people.length || ""}</span></div>${needs.length ? `<ul class="list">${needs.join("")}</ul>` : empty("circle-check", "Every ticket is taken care of.")}</section></div>
    ${d ? `<div class="grid g2"><section class="card"><div class="card-head">${chip("users", "Handed over")}<span class="small muted end">${esc(d.from.replace(/ \d\d:\d\d$/, ""))} to ${esc(d.to.replace(/ \d\d:\d\d$/, ""))}</span></div>${handed.length ? `<ul class="stack">${handed.map(([k, x]) => `<li><div class="fld" style="margin-bottom:6px"><span>${esc(WHYS[k] || k)}</span><span class="num">${x}</span></div><div class="bar"><i style="width:${x / most * 100}%"></i></div></li>`).join("")}</ul>` : `<p class="muted">Nothing was handed over.</p>`}</section>
      <section class="card"><div class="card-head">${chip("bell", "Weekly report")}<span class="small muted end">${esc(V.settings.alert_channel)}</span></div><p class="well" style="white-space:pre-line;overflow-wrap:anywhere">${esc(d.text)}</p></section></div>` : ""}`;
}

// ------------------------------------------------------------------ settings
const JOBS = {"agent.run": "Agent run", "webhook.send": "Webhook", notify: "Slack message", "pr.open": "Open the PR", "acceptance.run": "Hidden test", "pr.merge": "Merge", "pr.recheck": "Check on new main", "digest.weekly": "Weekly report", "github.call": "Tell GitHub", "queue.run": "Queue"};
const PERMS = {"issue.queue": "Run a ticket again", "pr.approve": "Approve a PR", "pr.merge": "Queue and merge", "pr.review": "Comment and ask for changes", "handoff.take": "Take over a ticket", "budget.set": "Set the budget", "errors.manage": "Retry failed jobs", "settings.edit": "Change settings",
  "worker.run": "Run the worker", "keys.manage": "Manage API keys", "policy.preview": "Preview a policy", "policy.apply": "Apply a policy", read: "Read everything"};
const SETTINGS_TABS = [["settings", "General"], ["settings/jobs", "Jobs"], ["settings/access", "Access"], ["settings/audit", "Audit"], ["settings/setup", "Claude Code"]];
const FIELDS = [["Budget", "coins", ["daily_budget", "run_estimate", "run_hour"]], ["Tickets", "ticket", ["label", "issue_prefix"]], ["Reports", "bell", ["alert_channel", "digest_weekday", "digest_hour"]], ["API", "plug", ["webhook_url", "rate_per_minute"]]];
function settings(arg) {
  const [page, ...rest] = (arg || "").split("/"), on = page ? "settings/" + page : "settings", top = head("Settings", "") + seg(SETUP ? SETTINGS_TABS : SETTINGS_TABS.slice(0, 4), on, "Pages in this section").replace('class="seg"', 'class="seg" style="justify-self:start"');
  const act = (j, what, text, cls) => `<button type="button" class="btn sm ${cls}" data-act="job" data-id="${j.id}" data-what="${what}"${can("errors.manage") ? "" : " disabled"}>${text}</button>`;
  if (page === "jobs") return `${top}<div class="grid g2"><section class="card flush"><div class="card-head">${chip("circle-alert", "Failed")}</div>${V.dead.length ? `<ul class="list">${V.dead.map(j => `<li>${tile("x", "bad")}<span class="grow"><b>${esc(JOBS[j.kind] || j.kind)}</b> ${esc(j.what || "")}<span class="sub err">${esc(j.error)}</span></span>${DATA ? "" : act(j, "retry", "Try again", "") + act(j, "drop", "Drop", "ghost")}</li>`).join("")}</ul>` : empty("circle-check", "No failed jobs.")}
      ${V.recovered.length ? `<div class="card-head" style="border-top:1px solid var(--line)">${chip("rotate-ccw", "Recovered")}</div><ul class="list">${V.recovered.map(j => `<li>${tile("check", "good")}<span class="grow"><b>${esc(JOBS[j.kind] || j.kind)}</b> ${esc(j.what || "")}<span class="sub">${esc(j.error)}</span></span>${badge(`Attempt ${j.attempts}`)}</li>`).join("")}</ul>` : ""}</section>
      <section class="card flush"><div class="card-head">${chip("list-checks", "Jobs")}</div><div class="scroll"><table><thead><tr><th>Job</th><th class="r">Done</th><th class="r">Retried</th><th class="r">Waited</th></tr></thead><tbody>${V.kinds.map(k => `<tr><td><b>${esc(JOBS[k.kind] || k.kind)}</b></td><td class="r">${k.done}</td><td class="r">${k.retried || ""}</td><td class="r">${k.waited || ""}</td></tr>`).join("")}</tbody></table></div></section></div>`;
  if (page === "access") return `${top}<section class="card flush"><div class="card-head">${chip("shield-check", "Permissions")}</div><div class="scroll" tabindex="0" role="group" aria-label="Permissions"><table><thead><tr><th>Permission</th>${V.roles.roles.map(r => `<th style="text-align:center">${esc(r)}</th>`).join("")}</tr></thead><tbody>${Object.entries(V.roles.actions).map(([a, xs]) => `<tr><td style="white-space:nowrap">${esc(PERMS[a] || a)}</td>${xs.map(x => `<td><span class="tile ${x ? "good" : ""}" style="margin:auto;width:28px;height:28px${x ? "" : ";background:none;opacity:.5"}">${icon(x ? "check" : "minus")}<span class="sr">${x ? "Yes" : "No"}</span></span></td>`).join("")}</tr>`).join("")}</tbody></table></div></section>
    <div class="grid g2"><section class="card"><div class="card-head">${chip("key-round", "API keys")}</div><ul class="facts">${V.keys.map(k => `<li>${avatar(k.user_id)}<span class="grow"><b>${esc(k.label)}</b><span class="sub">${esc(name(k.user_id))}</span></span>${k.revoked_at ? badge("Revoked", "bad") : badge("Active", "good")}</li>`).join("")}</ul></section>
    <section class="card"><div class="card-head">${chip("plug", "Connections")}</div><ul class="facts">${V.integrations.map(a => `<li>${tile({GitHub: "git-pull-request", Claude: "bot", Slack: "message-square", Webhook: "send"}[a.name] || "plug")}<span class="grow"><b>${esc(a.name)}</b></span>${a.mode === "mock" ? badge("Simulated") : badge("Live", "good")}</li>`).join("")}</ul></section></div>`;
  if (page === "audit") return `${top}<section class="card flush"><div class="card-head">${chip("scroll-text", "Audit log")}<span class="end">${V.verify.ok ? badge("Chain intact", "good", "check") : badge("Chain broken at entry " + V.verify.broken_at, "bad", "x")}</span></div><div class="scroll" tabindex="0" role="group" aria-label="Audit log"><table><thead><tr><th>What</th><th>On</th><th>Who</th><th>When</th><th class="hide">Hash</th></tr></thead><tbody>
      ${V.audit.slice().reverse().slice(0, 120).map(e => `<tr><td><b class="${e.action === "refused" ? "err" : ""}">${esc(up1(e.action.replace(/[._]/g, " ").replace(/^pr\b/, "PR")))}</b>${e.detail && e.detail.why ? `<span class="sub">${esc(e.detail.why)}</span>` : ""}</td><td>${esc(e.target)}</td><td style="white-space:nowrap">${esc(name(e.actor))}</td><td class="muted" style="white-space:nowrap">${esc(e.at)}</td><td class="mono small muted hide">${esc(e.hash)}</td></tr>`).join("")}</tbody></table></div></section>`;
  if (page === "setup" && SETUP) {
    const files = Object.keys(SETUP), f = files.includes(rest.join("/")) ? rest.join("/") : files[0];
    return `${top}<div class="grid setup"><nav class="card flush" aria-label="Files"><div class="card-head">${chip("code-xml", "Files")}</div><div class="nav" style="padding:10px;display:grid;grid-auto-flow:row">${files.map(x => `<a style="flex-direction:row;padding:6px 12px;text-align:left;font-size:13px;overflow-wrap:anywhere" href="#settings/setup/${encodeURIComponent(x)}"${x === f ? ' aria-current="page"' : ""}>${esc(x)}</a>`).join("")}</div></nav><section class="card flush"><h2 class="file-head">${icon("file-code")}${esc(f)}</h2><pre class="code" style="padding:16px 20px">${esc(SETUP[f])}</pre></section></div>`;
  }
  const field = k => { const r = V.ranges[k], ok = can(k === "daily_budget" || k === "run_estimate" ? "budget.set" : "settings.edit");
    if (k === "digest_weekday") return `<div class="set"><label for="s-${k}">${words(k)}</label><select class="field" id="s-${k}" data-s="${k}"${ok ? "" : " disabled"}>${["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((d, n) => `<option value="${n}"${n === V.settings[k] ? " selected" : ""}>${d}</option>`).join("")}</select></div>`;
    return `<div class="set"><label for="s-${k}">${words(k)}</label><input class="field" type="${r[0] === "str" ? "text" : "number"}"${r[0] === "float" ? ' step="any"' : ""} id="s-${k}" data-s="${k}" value="${esc(V.settings[k])}"${ok ? "" : " disabled"}></div>`; };
  const known = FIELDS.flatMap(x => x[2]), more = Object.keys(V.settings).filter(k => !known.includes(k)), hint = can("settings.edit") ? "" : can("budget.set") ? `${first(me)} can change the budget. The rest belongs to the admin.` : `${first(me)} can't change settings.`;
  return `${top}${hint ? `<p class="muted">${esc(hint)}</p>` : ""}<div class="grid g2">${FIELDS.concat(more.length ? [["Other", "settings", more]] : []).map(([t, ic, ks]) => `<section class="card"><div class="card-head" style="margin-bottom:8px">${chip(ic, t)}</div>${ks.map(field).join("")}</section>`).join("")}</div>`;
}

// ------------------------------------------------------------------ routes
const KEYS = [["report", "Overview", report, null, "layout-dashboard"], ["review", "Review", review, () => waiting().length, "git-pull-request"], ["queue", "Queue", queueView, () => V.queue.length, "layers"], ["tickets", "Tickets", tickets, null, "ticket"], ["policy", "Policy", policyView, null, "shield-check"], ["settings", "Settings", settings, null, "settings"]];
const MOVED = {bay: a => a ? "tickets/" + a : "review", start: () => "review", run: a => "tickets/" + a, triage: () => "tickets/triage", lab: a => a ? "policy/" + a : "policy", week: () => "report", main: () => "queue", scorecard: () => "report/scorecard",
  setup: a => a ? "settings/setup/" + encodeURIComponent(a) : "settings/setup", admin: () => "settings"};
let shown = null;
function route() {
  let h = location.hash.slice(1);
  try { h = decodeURIComponent(h); } catch (e) { h = ""; }  // a cut-off address
  const n = h.indexOf("/"), view = n < 0 ? h : h.slice(0, n), arg = n < 0 ? "" : h.slice(n + 1);
  if (MOVED[view]) { history.replaceState(null, "", "#" + MOVED[view](arg)); return route(); }
  const k = KEYS.find(x => x[0] === view) || KEYS[0];
  return [k, arg];
}
function signin() {
  $("nav").innerHTML = "";
  $("app").innerHTML = `<form class="card stack sheet" data-form="key"><span class="coin">${icon("key-round")}</span><h1>Sign in</h1><div><label for="key" class="lb">API key</label><input type="password" class="field" id="key" autocomplete="off" required></div><button type="submit" class="btn primary full">Open</button></form>`;
}
function render() {
  document.querySelectorAll(".src").forEach(x => { x.textContent = DATA ? "Demo data" : ""; });
  if (!V) return signin();
  const [k, arg] = route(), app = $("app"), el = document.activeElement, id = el && app.contains(el) ? el.id : "", key = el && el.dataset && el.dataset.act ? `[data-act="${el.dataset.act}"]` + ["file", "line", "side", "id", "round"].filter(x => el.dataset[x]).map(x => `[data-${x}="${CSS.escape(el.dataset[x])}"]`).join("") : "";
  const typed = el && el.dataset && el.dataset.s && el.tagName === "INPUT" ? el.value : null;
  const range = el && el.tagName === "TEXTAREA" ? [el.selectionStart, el.selectionEnd] : null, scroll = document.querySelector(".runs") && document.querySelector(".runs").scrollLeft;
  $("nav").innerHTML = KEYS.map(([h, l, , n, ic]) => { const c = n ? n() : 0; return `<a href="#${h}"${h === k[0] ? ' aria-current="page"' : ""}><span class="ico">${icon(ic)}</span>${l}${c ? `<span class="count">${c}</span>` : ""}</a>`; }).join("");
  app.innerHTML = k[2](arg);
  document.title = (k[0] === "report" ? "" : k[1] + " · ") + "Patchbay";
  if (scroll && document.querySelector(".runs")) document.querySelector(".runs").scrollLeft = scroll;
  const here = k[0] + "/" + arg, back = (id && $(id)) || (key && app.querySelector(key));
  if (shown !== null && shown !== here) { window.scrollTo(0, 0); if (!back) app.focus({preventScroll: true}); }
  if (back && typed !== null) back.value = typed;  // a refresh does not take away what is being typed
  if (back) { back.focus({preventScroll: true}); if (range && back.setSelectionRange) back.setSelectionRange(...range); }
  shown = here;
}
addEventListener("hashchange", () => { ui.compose = null; ui.round = "all"; render(); });

// ------------------------------------------------------------------ events
const compose = (file, side, line, text, cs) => { ui.compose = {issue: chosen, file, side, line, text: text || "", case: cs || null}; render(); $("say").focus(); };
const addDraft = d => { (ui.drafts[chosen] = ui.drafts[chosen] || []).push(Object.assign({run: prOf(chosen).run, quote: quote(chosen, d.file, d.side, d.line)}, d)); keepDrafts(); };
const swap = (id, by) => { const q = V.queue.slice(), n = q.indexOf(id); [q[n], q[n + by]] = [q[n + by], q[n]]; return q; };
const reorder = (ids, text) => { const was = V.queue.slice(); return act("order", [ids], text, () => Live.order(was)); };
const ACTS = {
  signout: () => { clearTimeout(timer); sessionStorage.removeItem("patchbay-key"); V = null; toast(""); render(); },
  group: d => { ui.group = d.id; render(); },
  compose: d => { const c = ui.compose; if (c && c.text && c.line === +d.line && c.file === d.file) return; compose(d.file, d.side, +d.line); },
  nocompose: () => { ui.compose = null; render(); },
  case: d => { addDraft({file: d.file, side: "new", line: +d.line, case: d.case, text: `Add a test that fails when this line reads: ${d.case}`}); render(); },
  clash: () => { const p = prOf(chosen), f = p.hunks.find(x => !x.path.startsWith("tests/")), l = f.hunks[0].lines.find(x => x.kind === "+"), e = p.ejected;
    compose(f.path, "new", l.new, `${e.with ? "Fails together with " + e.with : "Fails on main"}. ${e.failed[0] ? e.failed[0].test.split("::").pop() + ": " + e.failed[0].why : ""}`); },
  undraft: d => { ui.drafts[chosen].splice(+d.n, 1); keepDrafts(); render(); },
  round: d => { ui.round = d.round; render(); },
  send: async () => {
    const id = chosen, sent = ui.drafts[id];
    if (!sent || !sent.length) return;
    ui.drafts[id] = []; ui.compose = null; ui.round = "all";
    const ok = await act("changes", [id, sent.map(({file, side, line, case: c, call, text, quote: q}) => Object.assign({file, side, line, text, case: c}, call ? {call} : {}, DATA ? {quote: q} : {}))], "");
    if (!ok) { ui.drafts[id] = sent.concat(ui.drafts[id] || []); if (V) anchorDrafts(); }  // not sent: nothing written is lost
    keepDrafts();
    render();
  },
  results: () => { ui.results = chosen; render(); },
  call: d => { const b = prOf(chosen).evidence.behaviour.rows.find(x => x.call === d.id);
    addDraft({file: b.file, side: "new", line: b.line, case: null, call: b.call, text: `Add a test for ${b.call}. It ${b.before === null ? "is new and" : /^raises /.test(b.before) ? b.before.replace("raises", "raised") + " and" : "was " + b.before + " and"} now ${/^raises /.test(b.after) ? b.after : "gives " + b.after}.`}); render(); },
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
  else if (f === "key") { sessionStorage.setItem("patchbay-key", $("key").value.trim()); sync().then(() => { toast(""); render(); }, x => { toast(x.message, true); render(); }); }
});
document.addEventListener("input", e => {
  const t = e.target;
  if (t.id === "say") ui.compose.text = t.value;
  else if (t.id === "note") ui.notes[t.dataset.note] = t.value;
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

try { ui.drafts = JSON.parse(sessionStorage.getItem(KEEP)) || {}; } catch (e) { ui.drafts = {}; }
if (V) { V.landed = []; anchorDrafts(); render(); }
else if (sessionStorage.getItem("patchbay-key")) { $("app").innerHTML = `<section class="card">${empty("loader", "Loading")}</section>`; sync().then(render, e => { toast(e.message, true); render(); }); }
else render();
