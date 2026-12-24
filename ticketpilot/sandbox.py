"""Run the tests of a change the agent wrote. That code is untrusted: it may be wrong, or an issue may
have talked the model into something. Two layers:

1. In the process (always): sandbox_boot.py installs an audit hook and resource limits before pytest
   starts. The environment is rebuilt from an allowlist, so no token or key is there to read.
2. Around the process (where the system offers it): sandbox-exec on macOS, bubblewrap or a private
   network namespace on Linux. `level()` says which one is active; PATCHBAY_SANDBOX=os refuses to run
   anything without it.

The process gets its own session: a timeout kills the whole group, and output is capped on disk.
"""
from __future__ import annotations

import os
import shutil
import signal
import site
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

BOOT = Path(__file__).resolve().parent / "sandbox_boot.py"
OUTPUT_CAP = 200_000
MARK = "patchbay-sandbox: "
_level = None
_lock = threading.Lock()


class SandboxUnavailable(RuntimeError):
    pass


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    blocked: list = field(default_factory=list)


def _probe(cmd: list) -> bool:
    try:
        return subprocess.run([*cmd, "/usr/bin/true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def level() -> str:
    """'sandbox-exec', 'bwrap' or 'netns' when the system isolates the process, else 'process'."""
    global _level
    with _lock:
        if _level is None:
            _level = "process"
            if os.environ.get("PATCHBAY_SANDBOX") != "process":
                if sys.platform == "darwin" and _probe(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)"]):
                    _level = "sandbox-exec"
                elif shutil.which("bwrap") and _probe(["bwrap", "--ro-bind", "/", "/", "--unshare-all", "--die-with-parent"]):
                    _level = "bwrap"
                elif shutil.which("unshare") and _probe(["unshare", "--user", "--map-root-user", "--net"]):
                    _level = "netns"
        return _level


def _wrap(cwd: str, home: str) -> list:
    kind = level()
    if kind == "sandbox-exec":
        q = lambda p: '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
        profile = ("(version 1)(allow default)(deny network*)(deny process-fork)(deny file-write* (require-not (require-any "
                   f"(subpath {q(cwd)}) (subpath {q(home)}) (literal \"/dev/null\") (literal \"/dev/dtracehelper\"))))")
        return ["/usr/bin/sandbox-exec", "-p", profile]
    if kind == "bwrap":
        return ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--bind", cwd, cwd, "--bind", home, home,
                "--unshare-all", "--die-with-parent", "--chdir", cwd]
    if kind == "netns":
        return ["unshare", "--user", "--map-root-user", "--net"]
    if os.environ.get("PATCHBAY_SANDBOX") == "os":
        raise SandboxUnavailable("PATCHBAY_SANDBOX=os, but this system offers no sandbox-exec, bwrap or network namespace")
    return []


def environment(home: str) -> dict:
    """Only what Python needs to start. Nothing is inherited by default."""
    env = {"PATH": "/usr/bin:/bin", "HOME": home, "TMPDIR": home, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TZ": "UTC",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "PYTHONUSERBASE": site.getuserbase() or home,
           "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    for name in ("LD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH", "SYSTEMROOT"):  # some Python builds need them to start
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def run(cmd: list, cwd: Path, home: Path, timeout: float = 120) -> Result:
    """Run cmd in cwd with home as its only other writable folder."""
    cwd, home = os.path.realpath(cwd), os.path.realpath(home)
    env = dict(environment(home), PATCHBAY_CPU_SECONDS=str(max(5, int(timeout))))
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen([*_wrap(cwd, home), *cmd], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                start_new_session=True, close_fds=True)
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # anything it left behind goes with it
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
        texts = []
        for f in (out, err):
            f.seek(0)
            texts.append(f.read(OUTPUT_CAP).decode("utf-8", "replace"))
    blocked = list(dict.fromkeys(line[len(MARK):] for line in texts[1].splitlines() if line.startswith(MARK)))
    return Result(proc.returncode, texts[0], texts[1], timed_out, blocked[:20])
