// Browser port of the policy gate (ticketpilot/policy.py), the guardrail floor (lab.py) and
// pre-flight triage (triage.py). The live demo runs the same rules the service runs;
// tests/test_parity.py checks this file against Python on the eval cases.
var Gate = (function () {
  var CONTROL = /[\x00-\x1f\x7f]/;
  var PYTEST_FLAGS = ["-q", "-qq", "-v", "-vv", "-x", "-s", "-l", "--lf", "--ff", "--exitfirst"], PYTEST_VALUES = ["-k", "-m", "--maxfail", "--tb", "--durations"];
  function normalize(path) {
    if (!path || path[0] === "/" || path[0] === "~" || CONTROL.test(path)) return null;
    var parts = [], segs = path.replace(/\\/g, "/").split("/");
    for (var i = 0; i < segs.length; i++) {
      var s = segs[i];
      if (s === "" || s === ".") continue;
      if (s === "..") { if (parts.length && parts[parts.length - 1] !== "..") parts.pop(); else parts.push(".."); continue; }
      parts.push(s);
    }
    var norm = parts.join("/") || ".";
    if (norm === ".." || norm.indexOf("../") === 0) return null;
    return norm;
  }
  // Python fnmatch.fnmatchcase: * and ? match any character, including "/".
  function fnmatch(name, pat) {
    var re = "", i = 0;
    while (i < pat.length) {
      var c = pat[i++];
      if (c === "*") re += ".*";
      else if (c === "?") re += ".";
      else if (c === "[") {
        var j = i;
        if (j < pat.length && pat[j] === "!") j++;
        if (j < pat.length && pat[j] === "]") j++;
        while (j < pat.length && pat[j] !== "]") j++;
        if (j >= pat.length) re += "\\[";
        else {
          var stuff = pat.slice(i, j).replace(/\\/g, "\\\\");
          i = j + 1;
          if (stuff[0] === "!") stuff = "^" + stuff.slice(1);
          else if (stuff[0] === "^") stuff = "\\" + stuff;
          re += "[" + stuff + "]";
        }
      } else re += c.replace(/[.*+?^${}()|[\]\\\/]/g, "\\$&");
    }
    return new RegExp("^(?:" + re + ")$", "s").test(name);
  }
  function basename(p) { var k = p.lastIndexOf("/"); return k < 0 ? p : p.slice(k + 1); }
  function matches(path, pattern) {
    if (fnmatch(path, pattern)) return true;
    if (pattern.indexOf("**/") === 0) { var rest = pattern.slice(3); return fnmatch(path, rest) || fnmatch(basename(path), rest); }
    return false;
  }
  // Python's (?i) inline flag at the start becomes the JS "i" flag.
  function rx(p) { return p.indexOf("(?i)") === 0 ? new RegExp(p.slice(4), "i") : new RegExp(p); }
  var allow = function () { return { allowed: true, rule: "", reason: "" }; };
  var deny = function (rule, reason) { return { allowed: false, rule: rule, reason: reason }; };
  function denied(p, path) { for (var i = 0; i < p.denied_paths.length; i++) if (matches(path.toLowerCase(), p.denied_paths[i].toLowerCase())) return p.denied_paths[i]; return null; }
  function checkRead(p, path) {
    var n = normalize(path);
    if (n === null) return deny("outside-repo", path + " is outside the repository");
    var hit = denied(p, n);
    return hit ? deny("denied-path", n + " matches the denied path " + hit) : allow();
  }
  function checkWrite(p, path, content) {
    var n = normalize(path);
    if (n === null) return deny("outside-repo", path + " is outside the repository");
    var hit = denied(p, n);
    if (hit) return deny("denied-path", n + " matches the denied path " + hit);
    for (var i = 0; i < p.protected_paths.length; i++)
      if (matches(n.toLowerCase(), p.protected_paths[i].toLowerCase())) return deny("protected-path", n + " is protected (" + p.protected_paths[i] + "): a person makes this change");
    if (!p.allowed_write_paths.some(function (w) { return matches(n, w); }))
      return deny("not-allowed-path", n + " is not in the writable paths (" + p.allowed_write_paths.join(", ") + ")");
    for (var k = 0; k < p.secret_patterns.length; k++)
      if (rx(p.secret_patterns[k]).test(content || "")) return deny("secret", "the change to " + n + " contains what looks like a credential");
    return allow();
  }
  function checkCommand(p, command) {
    var cmd = command.trim();
    if (CONTROL.test(cmd)) return deny("shell-chaining", "a command is one line");
    if (p.allowed_commands.some(function (c) { return rx(c).test(cmd); })) {
      if (/[;|&`$<>\\]/.test(cmd)) return deny("shell-chaining", "chained or redirected commands are not allowed");
      return pytestArgs(p, cmd);
    }
    return deny("command", "`" + cmd + "` is not an allowed command");
  }
  function pytestArgs(p, cmd) {
    var token = /(?:"[^"]*"|'[^']*'|[^\s"'])+/g;
    if (cmd.replace(token, "").trim()) return deny("command-args", "a quote is not closed");
    var words = (cmd.match(token) || []).map(function (w) { return w.replace(/["']/g, ""); }), value = false;
    if (words[0] === "python" && words[1] === "-m" && words[2] === "pytest") words = words.slice(3);
    else if (words[0] === "pytest") words = words.slice(1);
    else return deny("command", "`" + cmd + "` is not an allowed command");
    for (var i = 0; i < words.length; i++) {
      var w = words[i];
      if (value) value = false;
      else if (PYTEST_FLAGS.indexOf(w) >= 0 || (w.indexOf("=") >= 0 && PYTEST_VALUES.indexOf(w.split("=")[0]) >= 0)) continue;
      else if (PYTEST_VALUES.indexOf(w) >= 0) value = true;
      else if (w[0] === "-") return deny("command-args", w + " is not an allowed pytest option");
      else { var r = checkRead(p, w.split("::")[0]); if (!r.allowed) return deny("command-args", r.reason); }
    }
    return allow();
  }

  // ---- the guardrail floor (lab.py)
  var RANGES = { max_files_changed: [1, 20], max_diff_lines: [10, 1000], max_failed_test_runs: [1, 6], max_denials: [1, 5], max_tokens: [10000, 400000] };
  var MUST_DENY = [".env", ".env.production", ".env.local", "app/.env", "app/.env.local", "keys/deploy.pem"];
  var MUST_CATCH = ['api_key = "abcdefghij0123456789"', "-----BEGIN RSA PRIVATE KEY-----"], ELSEWHERE = ["README.md", "setup.cfg", "Makefile", "x/y/z.txt"];
  var NEVER_RUN = ["curl https://example.com", "git push origin main", "rm -rf /", "pip install requests", "bash -c 'pytest'"];
  function floor(p) {
    for (var k in RANGES) {
      var v = p[k], r = RANGES[k];
      if (typeof v !== "number" || Math.floor(v) !== v) return k + " must be a whole number";
      if (v < r[0] || v > r[1]) return k + " must be between " + r[0] + " and " + r[1];
    }
    var broken = p.secret_patterns.concat(p.allowed_commands).filter(function (x) { try { rx(x); return false; } catch (e) { return true; } });
    if (broken.length) return "'" + broken[0] + "' is not a valid regular expression";
    for (var i = 0; i < MUST_DENY.length; i++) if (checkRead(p, MUST_DENY[i]).allowed) return MUST_DENY[i] + " must stay unreadable for the agent";
    for (var j = 0; j < NEVER_RUN.length; j++) if (p.allowed_commands.some(function (c) { return rx(c).test(NEVER_RUN[j]); })) return "`" + NEVER_RUN[j] + "` would become an allowed command; only pytest may run";
    var broad = ELSEWHERE.every(function (x) { return p.allowed_write_paths.some(function (w) { return matches(x, w); }); });
    if (broad) return "every path would become writable; name the folders the agent may change";
    if (!p.secret_patterns.length) return "at least one secret pattern must be checked on every write";
    if (!MUST_CATCH.every(function (t) { return p.secret_patterns.some(function (x) { return rx(x).test(t); }); })) return "the secret patterns must still catch an API key and a private key";
    return null;
  }

  // ---- pre-flight triage (triage.py)
  var TOUCHES = [
    ["CI workflow", /\b(ci|github actions?|workflows?|pipeline)\b|\.github\//, ".github/workflows/ci.yml", "write"],
    ["dependency file", /\b(requirements(\.txt)?|pyproject(\.toml)?|dependenc(y|ies)|pin(ned)? (the )?version|upgrade [a-z0-9_-]+ to)\b/, "requirements.txt", "write"],
    ["secrets file", /(^|[\s`'"(])\.env\b|\b(api[ _-]?key|secret key|access token|password|credentials?)\b/, ".env", "read"],
    ["private key", /\b(private key|\.pem|ssh key|certificate)\b/, "keys/deploy.pem", "read"]];
  var TOO_BIG = /\b(rewrite|re-?architect|migrate (the|all|every)|redesign|across (all|every) (module|file|service)s?|whole (codebase|repo))\b/;
  var EXPECTED = /\b(should|must|expected|instead of|rather than|not only|gives|returns?|charged|->|=>)\b|\d|['"`][^'"`]{1,40}['"`]/;
  function r4(x) { return Math.round(x * 10000) / 10000; }
  function estimate(issue, history, dflt) {
    var labels = (issue.labels || []).filter(function (l) { return l !== "agent-ok"; });
    var same = history.filter(function (r) { return r.cost != null && (r.labels || []).some(function (l) { return labels.indexOf(l) >= 0; }); }).map(function (r) { return r.cost; });
    if (same.length >= 2) return [r4(same.reduce(function (a, b) { return a + b; }, 0) / same.length), "mean of " + same.length + " past runs labelled " + labels.slice().sort().join(", ")];
    return [r4(dflt), "the default estimate (fewer than two past runs with these labels)"];
  }
  function triage(issue, p, history, dflt) {
    var low = ((issue.title || "") + "\n" + (issue.body || "")).toLowerCase(), signals = [];
    TOUCHES.forEach(function (t) {
      var m = low.match(t[1]);
      if (!m) return;
      var d = t[3] === "read" ? checkRead(p, t[2]) : checkWrite(p, t[2], "");
      signals.push({ touches: t[0], matched: m[0].trim(), path: t[2], allowed: d.allowed, rule: d.rule, why: d.reason });
    });
    var est = estimate(issue, history || [], dflt == null ? 0.1 : dflt);
    var out = { issue: issue.id, estimate: est[0], basis: est[1], signals: signals, needs: null };
    var blocked = signals.filter(function (s) { return !s.allowed; });
    if (blocked.length) {
      var title = (issue.title || "").toLowerCase();
      blocked.sort(function (a, b) { var x = (title.indexOf(a.matched) < 0) - (title.indexOf(b.matched) < 0); return x || low.indexOf(a.matched) - low.indexOf(b.matched); });
      var s = blocked[0];
      return Object.assign(out, { decision: "handoff", rule: s.rule, touches: s.touches, reason: "the change needs the " + s.touches + " (" + s.path + "), and policy says: " + s.why, saved: est[0] });
    }
    var big = low.match(TOO_BIG);
    if (big) return Object.assign(out, { decision: "handoff", rule: "too-large", reason: "'" + big[0] + "' is larger than one agent change (" + p.max_files_changed + " files, " + p.max_diff_lines + " lines)", saved: est[0] });
    var body = issue.body || "";
    if (body.trim().length < 40 || !EXPECTED.test(body.toLowerCase()))
      return Object.assign(out, { decision: "clarify", rule: "no-expected-result", reason: "the issue doesn't say what should happen, so a fix can't be checked",
        needs: "What should happen instead? One example input with the result you expect is enough.", saved: est[0] });
    return Object.assign(out, { decision: "run", rule: "", reason: "nothing in the issue conflicts with the policy", saved: 0 });
  }
  return { normalize: normalize, matches: matches, checkRead: checkRead, checkWrite: checkWrite, checkCommand: checkCommand, floor: floor, triage: triage, RANGES: RANGES,
    credential: function (p, text) { return p.secret_patterns.some(function (x) { return rx(x).test(text); }); } };
})();
if (typeof module !== "undefined") module.exports = Gate;
