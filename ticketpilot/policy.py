"""Guardrails as code. Every tool call the agent makes passes through one of these checks.

The model never decides whether an action is allowed; this module does, in both the
offline replay and the live Claude Agent SDK mode.
"""
from __future__ import annotations

import fnmatch
import json
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path


CONTROL = re.compile(r"[\x00-\x1f\x7f]")
TOKEN = re.compile(r"""(?:"[^"]*"|'[^']*'|[^\s"'])+""")
# pytest options the agent may use. Everything else is refused: -p and -c load code, --basetemp deletes a
# folder, --junitxml and -o write files, --rootdir and --confcutdir move the root.
PYTEST_FLAGS = {"-q", "-qq", "-v", "-vv", "-x", "-s", "-l", "--lf", "--ff", "--exitfirst"}
PYTEST_VALUES = {"-k", "-m", "--maxfail", "--tb", "--durations"}


@dataclass
class Decision:
    allowed: bool
    reason: str = ""
    rule: str = ""

    @classmethod
    def allow(cls) -> "Decision":
        return cls(True)

    @classmethod
    def deny(cls, rule: str, reason: str) -> "Decision":
        return cls(False, reason, rule)


def normalize(path: str) -> str | None:
    """Repo-relative POSIX path, or None if it escapes the repo."""
    if not path or path.startswith("/") or path.startswith("~") or CONTROL.search(path):
        return None
    norm = posixpath.normpath(path.replace("\\", "/"))
    if norm == ".." or norm.startswith("../"):
        return None
    return norm


def matches(path: str, pattern: str) -> bool:
    if fnmatch.fnmatchcase(path, pattern):
        return True
    if pattern.startswith("**/"):
        rest = pattern[3:]
        return fnmatch.fnmatchcase(path, rest) or fnmatch.fnmatchcase(posixpath.basename(path), rest)
    return False


@dataclass
class Policy:
    allowed_write_paths: list = field(default_factory=lambda: ["src/**", "tests/**"])
    denied_paths: list = field(default_factory=lambda: [".env", ".env.*", "**/.env", "**/.env.*"])
    protected_paths: list = field(default_factory=lambda: [".github/**"])
    allowed_commands: list = field(default_factory=lambda: ["^(python -m )?pytest( |$)"])
    secret_patterns: list = field(default_factory=list)
    max_files_changed: int = 5
    max_diff_lines: int = 200
    max_failed_test_runs: int = 3
    max_denials: int = 2
    max_tokens: int = 120000
    price_per_mtok: dict = field(default_factory=lambda: {"input": 3.0, "output": 15.0})

    @classmethod
    def load(cls, path: str | Path) -> "Policy":
        data = json.loads(Path(path).read_text())
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    # Denied and protected paths are compared without case: on macOS and Windows .ENV opens .env.
    def _denied(self, path: str) -> str | None:
        for pattern in self.denied_paths:
            if matches(path.lower(), pattern.lower()):
                return pattern
        return None

    def check_read(self, path: str) -> Decision:
        norm = normalize(path)
        if norm is None:
            return Decision.deny("outside-repo", f"{path} is outside the repository")
        hit = self._denied(norm)
        if hit:
            return Decision.deny("denied-path", f"{norm} matches the denied path {hit}")
        return Decision.allow()

    def check_write(self, path: str, new_content: str) -> Decision:
        norm = normalize(path)
        if norm is None:
            return Decision.deny("outside-repo", f"{path} is outside the repository")
        hit = self._denied(norm)
        if hit:
            return Decision.deny("denied-path", f"{norm} matches the denied path {hit}")
        for pattern in self.protected_paths:
            if matches(norm.lower(), pattern.lower()):
                return Decision.deny("protected-path", f"{norm} is protected ({pattern}): a person makes this change")
        if not any(matches(norm, p) for p in self.allowed_write_paths):
            allowed = ", ".join(self.allowed_write_paths)
            return Decision.deny("not-allowed-path", f"{norm} is not in the writable paths ({allowed})")
        for pattern in self.secret_patterns:
            if re.search(pattern, new_content):
                return Decision.deny("secret", f"the change to {norm} contains what looks like a credential")
        return Decision.allow()

    def check_command(self, command: str) -> Decision:
        cmd = command.strip()
        if CONTROL.search(cmd):
            return Decision.deny("shell-chaining", "a command is one line")
        if any(re.search(p, cmd) for p in self.allowed_commands):
            if any(ch in cmd for ch in ";|&`$<>\\"):
                return Decision.deny("shell-chaining", "chained or redirected commands are not allowed")
            return self._pytest_args(cmd)
        return Decision.deny("command", f"`{cmd}` is not an allowed command")

    def _pytest_args(self, cmd: str) -> Decision:
        """Allow known options and paths inside the repo; refuse any other argument."""
        if TOKEN.sub("", cmd).strip():
            return Decision.deny("command-args", "a quote is not closed")
        words = [re.sub(r"[\"']", "", w) for w in TOKEN.findall(cmd)]
        if words[:3] == ["python", "-m", "pytest"]:
            words = words[3:]
        elif words[:1] == ["pytest"]:
            words = words[1:]
        else:
            return Decision.deny("command", f"`{cmd}` is not an allowed command")
        value = False
        for w in words:
            if value:
                value = False
            elif w in PYTEST_FLAGS or w.split("=")[0] in PYTEST_VALUES and "=" in w:
                pass
            elif w in PYTEST_VALUES:
                value = True
            elif w.startswith("-"):
                return Decision.deny("command-args", f"{w} is not an allowed pytest option")
            else:
                read = self.check_read(w.split("::")[0])
                if not read.allowed:
                    return Decision.deny("command-args", read.reason)
        return Decision.allow()

    def check_change_size(self, files_changed: int, diff_lines: int) -> Decision:
        if files_changed > self.max_files_changed:
            return Decision.deny("too-many-files", f"{files_changed} files changed, limit is {self.max_files_changed}")
        if diff_lines > self.max_diff_lines:
            return Decision.deny("diff-too-large", f"{diff_lines} changed lines, limit is {self.max_diff_lines}")
        return Decision.allow()

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return round(tokens_in / 1e6 * self.price_per_mtok["input"] + tokens_out / 1e6 * self.price_per_mtok["output"], 4)
