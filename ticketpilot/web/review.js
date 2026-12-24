// Browser port of review.py and mergequeue.py. tests/test_parity.py checks both against the Python.
var Review = (function () {
  function missing(need, approvals, comments) {
    var out = [], waiting = comments.filter(function (c) { return c.status === "sent" || c.status === "untouched"; }).length;
    if (waiting) out.push(waiting + " open comment" + (waiting !== 1 ? "s" : ""));
    var groups = need.groups.filter(function (g) { return !g.owners.some(function (u) { return approvals.indexOf(u) >= 0; }); });
    groups.forEach(function (g) { out.push("an owner of " + g.files.map(function (f) { return f.split("/").pop(); }).join(", ")); });
    var left = need.count - approvals.length - groups.length;
    if (left > 0) out.push(left + " more approval" + (left !== 1 ? "s" : ""));
    return out;
  }

  function follow(line, hunks) {
    var shift = 0;
    for (var n = 0; n < hunks.length; n++) {
      var rows = hunks[n].lines;
      for (var i = 0; i < rows.length; i++) if (rows[i].old === line) {
        if (rows[i].kind === "-") return [null, true];
        return [rows[i]["new"], [rows[i - 1], rows[i + 1]].some(function (r) { return r && r.kind === "+"; })];
      }
      rows.forEach(function (r) { if (r.kind !== " " && hunks[n].old_start <= line) shift += r.kind === "+" ? 1 : -1; });
    }
    return [line + shift, false];
  }

  function settle(comments, between, alterations, tested) {
    return comments.map(function (c) {
      c = Object.assign({}, c);
      if (c.status !== "sent" && c.status !== "untouched") return c;
      var file = between.filter(function (f) { return f.path === c.file; })[0];
      var to = c.side === "old" ? [c.line, false] : follow(c.line, file ? file.hunks : []), touched = to[1];
      if (c["case"]) {
        var same = alterations.filter(function (m) { return m.file === c.file && m.before === c.quote.trim() && m.after === c["case"]; })[0];
        touched = same ? same.caught : to[0] === null;
      }
      if (c.call) touched = (tested || []).indexOf(c.call) >= 0;
      c.status = touched ? "addressed" : "untouched";
      c.now = to[0];
      return c;
    });
  }

  // One pass of the merge queue; see mergequeue.run_pass.
  function runPass(order, test) {
    var steps = [], memo = {};
    function go(ids, why, again) {
      var key = ids.join(",");
      if (again || !memo[key]) {
        var r = test(ids.slice());
        steps.push({ why: why, set: ids.slice(), ok: r.ok, summary: r.summary || "", failed: r.failed || [], conflict: r.conflict || null });
        memo[key] = r;
      }
      return memo[key];
    }
    function done(landed, ejected, flaky) { return { steps: steps, landed: landed.slice(), ejected: ejected || null, flaky: flaky || [] }; }
    function out(issue, kind, other, r) { return { issue: issue, kind: kind, "with": other, summary: r.summary || "", failed: r.failed || [] }; }
    function names(r) { return (r.failed || []).map(function (f) { return f.test; }); }
    if (!order.length) return done([]);
    var whole = go(order, "batch");
    if (whole.ok) return done(order);
    if (whole.conflict) return done([], out(whole.conflict, "conflict", null, whole));
    var flaky = names(whole);
    if (go(order, "again", true).ok) return done(order, null, flaky);
    var lo = 0, hi = order.length, mid;
    while (hi - lo > 1) { mid = (lo + hi) >> 1; if (go(order.slice(0, mid), "search").ok) lo = mid; else hi = mid; }
    var red = memo[order.slice(0, hi).join(",")];
    if (hi < order.length && go(order.slice(0, hi), "again", true).ok) return done(order.slice(0, hi), null, names(red));
    var bad = order[hi - 1], alone = hi === 1 ? red : go([bad], "alone");
    if (!alone.ok) return done(order.slice(0, lo), out(bad, "alone", null, alone));
    var a = 0, b = lo;
    while (b - a > 1) { mid = (a + b) >> 1; if (go(order.slice(0, mid).concat(bad), "partner").ok) a = mid; else b = mid; }
    return done(order.slice(0, lo), out(bad, "clash", order[b - 1], red));
  }
  return { missing: missing, follow: follow, settle: settle, runPass: runPass };
})();
if (typeof module !== "undefined") module.exports = Review;
