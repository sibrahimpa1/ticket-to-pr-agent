"""The page's own script, run in node with a small stand-in for the browser: what a click, a reload or a bad answer does."""
import json
import re
import shutil
import subprocess

import pytest

from ticketpilot import state
from ticketpilot.site import page

from conftest import ROOT, fork_demo

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

BROWSER = """
const vm = require('vm'), fs = require('fs');
const [,, script, data, body] = process.argv, on = {}, els = {}, timers = [], kept = {};
const el = id => els[id] = els[id] || {id, innerHTML: '', textContent: '', value: '', dataset: {}, focus() {}, contains: () => false, querySelector: () => null, setSelectionRange() {}};
const box = {console, JSON, URL, encodeURIComponent, decodeURIComponent, CSS: {escape: x => x}, matchMedia: () => ({matches: true}), scrollTo() {},
  location: {hash: ''}, history: {replaceState: (a, b, h) => { box.location.hash = h; }}, clearTimeout() {}, setTimeout: (f, ms) => { timers.push([ms, f]); return timers.length; },
  sessionStorage: {getItem: k => k in kept ? kept[k] : null, setItem: (k, v) => { kept[k] = String(v); }, removeItem: k => { delete kept[k]; }},
  addEventListener: (k, f) => { on['window ' + k] = f; }, fetch: async (...a) => box.answer(...a),
  document: {getElementById: el, querySelector: () => null, querySelectorAll: () => [], addEventListener: (k, f) => { on[k] = f; }, activeElement: null, title: ''}};
box.window = box;
const wait = () => new Promise(r => setImmediate(r));
box.t = {on, els, kept, el, wait, timers,
  load() { for (const k of Object.keys(els)) delete els[k]; timers.length = 0; const ctx = vm.createContext(Object.assign({}, box)); ctx.window = ctx; vm.runInContext(fs.readFileSync(script, 'utf8'), ctx); box.t.run = s => vm.runInContext(s, ctx); box.t.ctx = ctx; },
  go(h) { box.t.ctx.location.hash = h; on['window hashchange'](); return el('app').innerHTML; },
  async click(act, d) { on.click({target: {closest: () => ({disabled: false, dataset: Object.assign({act}, d)})}}); for (let n = 0; n < 9; n++) await wait(); return el('app').innerHTML; },
  async pass(ms) { for (const [w, f] of timers.splice(0)) if (w <= ms) f(); await wait(); }};
box.D = JSON.parse(fs.readFileSync(data, 'utf8'));
(async () => { const out = await new Function('t', 'box', 'D', 'return (async () => {' + body + '})()')(box.t, box, box.D); process.stdout.write(JSON.stringify(out === undefined ? null : out)); })().catch(e => { console.error(e); process.exit(1); });
"""


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    d = tmp_path_factory.mktemp("page")
    svc = fork_demo()
    try:
        view = state.view(svc, "dana")
    finally:
        svc.close()
    (d / "browser.js").write_text(BROWSER)
    (d / "state.json").write_text(json.dumps(view))
    for name, data in (("demo", {"svc": view, "card": None, "setup": None, "oracle": {"order": [], "combos": {}, "rounds": {}, "hidden": {}}}), ("live", None)):
        script = page(data).split("<script>", 1)[1].split("</script>", 1)[0]
        (d / f"{name}.js").write_text(script)

    def run(which, body):
        r = subprocess.run(["node", str(d / "browser.js"), str(d / f"{which}.js"), str(d / "state.json"), body], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr[-1500:]
        return json.loads(r.stdout)
    return run


LIVE = """t.kept['patchbay-key'] = 'pb_x'; const sent = []; let refuse = null;
box.answer = async (path, o) => { if (path !== '/api/state') { sent.push([o.method, path, o.body && JSON.parse(o.body)]); if (refuse) return {ok: false, status: refuse, json: async () => ({detail: 'no'})}; }
  return {ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(D))}; };
t.load(); for (let n = 0; n < 9; n++) await t.wait();
"""


@pytest.mark.parametrize("address", ["#%", "#review/%E0%A4%A", "#tickets/<b>", "#nowhere/x"])
def test_a_broken_address_still_opens_the_page(world, address):
    assert "<h1>" in world("demo", f"t.load(); return t.go({json.dumps(address)});")


def test_half_a_pattern_in_the_policy_is_refused_not_a_crash(world):
    out = world("demo", """t.load(); t.go('#policy');
      t.on.input({target: {id: 'l-allowed_commands', dataset: {l: 'allowed_commands'}, value: '^(pytest'}}); return t.el('labres').innerHTML;""")
    assert "is not a valid regular expression" in out


def test_undo_is_not_offered_while_work_is_under_way(world):
    body = """t.load(); t.go('#review/SC-112'); %s await t.click('approve'); return t.el('toast').innerHTML;"""
    assert 'id="undo"' in world("demo", body % "")
    assert 'id="undo"' not in world("demo", body % "t.run('V.landing = true');")
    assert 'id="undo"' not in world("demo", body % "t.run(\"prOf('SC-111').status = 'revising'\");")


DRAFT = """t.go('#review/SC-111'); const m = t.run("prOf('SC-111').hunks.flatMap(f => f.hunks.flatMap(h => h.lines.map(l => [f.path, l]))).find(([, l]) => l.kind === '+' && l.text.includes('raise'))");
t.run(`compose(${JSON.stringify(m[0])}, 'new', ${m[1].new}, '')`); t.run("ui.compose.text = 'Say which code.'"); t.el('say').value = 'Say which code.';
t.on.submit({preventDefault() {}, target: {dataset: {form: 'comment'}}});
"""


def test_comments_the_service_refused_are_still_there(world):
    sent, page_, kept = world("live", LIVE + DRAFT + "refuse = 412; const h = await t.click('send'); return [sent, h, t.kept['patchbay-drafts']];")
    assert sent[0][1] == "/api/prs/SC-111/changes" and set(sent[0][2]["comments"][0]) == {"file", "side", "line", "text", "case"}
    assert "Say which code." in page_ and "Say which code." in kept


def test_comments_not_sent_survive_a_reload_and_follow_their_line(world):
    html = world("live", LIVE + DRAFT + "t.load(); for (let n = 0; n < 9; n++) await t.wait(); return t.go('#review/SC-111');")
    assert "Say which code." in html
    line = world("live", LIVE + DRAFT + """const p = D.prs.find(x => x.issue === 'SC-111'); p.run = 'SC-111#9';
      p.hunks.forEach(f => f.hunks.forEach(h => h.lines.forEach(l => { if (l.new) l.new += 7; })));
      t.load(); for (let n = 0; n < 9; n++) await t.wait(); return [m[1].new, t.run("ui.drafts['SC-111'][0].line")];""")
    assert line[1] == line[0] + 7


def test_an_emptied_budget_field_does_not_set_the_budget_to_zero(world):
    sent, toast = world("live", LIVE + """t.go('#settings'); t.on.change({target: {id: 's-daily_budget', dataset: {s: 'daily_budget'}, value: ''}});
      for (let n = 0; n < 9; n++) await t.wait(); return [sent, t.el('toast').innerHTML];""")
    assert sent == [] and "needs a number" in toast


def test_a_note_being_written_survives_a_refresh(world):
    html = world("live", LIVE + """t.go('#tickets/SC-113'); t.on.input({target: {id: 'note', dataset: {note: 'SC-113'}, value: 'Split it <first>'}}); t.run('render()'); return t.el('app').innerHTML;""")
    assert "Split it &lt;first&gt;</textarea>" in html


def test_a_changed_result_no_test_makes_can_be_sent_back(world):
    html, sent = world("live", LIVE + """const h = t.go('#review/SC-111'), id = D.prs.find(x => x.issue === 'SC-111').evidence.behaviour.rows.find(r => !r.tested).call;
      await t.click('call', {id}); await t.click('send'); return [h, sent];""")
    assert "Before and after" in html and "Ask for a test" in html
    c = sent[0][2]["comments"][0]
    assert c["call"] in c["text"] and c["text"].startswith("Add a test for shipping_cost")


def test_every_action_on_the_page_exists():
    js = (ROOT / "ticketpilot/web/app.js").read_text()
    acts = js.split("const ACTS = {", 1)[1].split("\n};", 1)[0]
    for name in set(re.findall(r'data-act="(\w+)"', js)):
        assert re.search(rf"\b{name}: ", acts), name
