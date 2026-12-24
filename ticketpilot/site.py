"""The page: one self-contained HTML file, inline CSS, JS and font, no CDNs.

With data built in it is the static demo: the service's state on its demo Monday (service.demo_review), the
offline scorecard, and real test results for everything a visitor can do (oracle.py). Without data the service
serves the same file at `/` and it works on the live API."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent / "web"
SETUP_FILES = ["CLAUDE.md", ".claude/settings.json", ".claude/hooks/guard.py",
               ".claude/skills/ticket-to-pr/SKILL.md", ".claude/agents/reviewer.md", ".claude/agents/test-writer.md"]


def page(data=None) -> str:
    """The page as one file. Without data it asks the service it was loaded from, with an API key."""
    text = json.dumps(data).replace("<", "\\u003c")  # no text in the data can end or open a script
    script = "\nconst DATA = " + text + ";\n" + "\n".join((WEB / f).read_text() for f in ("gate.js", "review.js", "icons.js", "app.js"))
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    font = base64.b64encode((WEB / "fonts" / "geist.woff2").read_bytes()).decode()
    css = FONT % font + (WEB / "style.css").read_text()
    return (TEMPLATE.replace("/*__CSS__*/", css).replace("__MARK__", MARK)
            .replace("__CSP__", CSP % digest).replace("/*__SCRIPT__*/", script))


def setup_files(root: Path = ROOT) -> dict:
    return {f: (root / "team-setup" / f).read_text() for f in SETUP_FILES if (root / "team-setup" / f).is_file()}


def build(card: dict, out: Path, root: Path = ROOT) -> Path:
    from . import oracle, state
    from .evals import triage_eval
    from .platform import logs
    from .service import demo_review
    logs.RECENT.clear()
    svc = demo_review()
    try:
        data = {"card": dict(card, triage_eval=triage_eval(root)), "setup": setup_files(root), "svc": state.view(svc), "oracle": oracle.build(svc)}
    finally:
        svc.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page(data))
    return out


CSP = "default-src 'none'; script-src 'sha256-%s'; style-src 'unsafe-inline'; font-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'"
FONT = '@font-face { font-family: "Geist"; src: url(data:font/woff2;base64,%s) format("woff2"); font-weight: 100 900; font-display: swap; }\n'
MARK = '<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="6" r="3"/><circle cx="19" cy="18" r="3"/><path d="M5 9v3a6 6 0 0 0 6 6h5"/><path d="M12 6h4a3 3 0 0 1 3 3v6"/></svg>'
TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Review, test together and merge pull requests written by a coding agent. Demo on sample data.">
<title>Patchbay</title>
<style>
/*__CSS__*/
</style>
</head>
<body>
<div class="app">
  <aside class="side">
    <a class="logo" href="#report"><span class="coin">__MARK__</span>Patchbay</a>
    <nav id="nav" class="nav" aria-label="Sections"></nav>
    <p class="foot"><span class="src"></span><a href="https://github.com/sibrahimpa1/ticket-to-pr-agent">GitHub</a></p>
  </aside>
  <div>
    <main id="app" class="main" tabindex="-1"></main>
    <p class="foot below"><span class="src"></span><a href="https://github.com/sibrahimpa1/ticket-to-pr-agent">GitHub</a></p>
  </div>
</div>
<div id="toast" role="status" aria-live="polite"></div>
<script>/*__SCRIPT__*/</script>
</body>
</html>
"""
