#!/usr/bin/env python3
"""Claude Code PreToolUse hook: block writes the team policy does not allow.

Reads the tool call as JSON on stdin. Exit 0 lets it through; exit 2 blocks it and the
message on stderr goes back to Claude. Standard library only, so it runs in any repo.
"""
import fnmatch
import json
import os
import posixpath
import re
import sys


def matches(path, pattern):
    if fnmatch.fnmatchcase(path, pattern):
        return True
    if pattern.startswith("**/"):
        rest = pattern[3:]
        return fnmatch.fnmatchcase(path, rest) or fnmatch.fnmatchcase(posixpath.basename(path), rest)
    return False


def relative(path, root):
    """Repo-relative path of the file that would really be written, with symbolic links resolved."""
    path = os.path.relpath(os.path.realpath(os.path.join(root, path)), os.path.realpath(root))
    norm = posixpath.normpath(path.replace("\\", "/"))
    return None if norm == ".." or norm.startswith("../") else norm


def new_content(tool, args, root, rel):
    if tool == "Write":
        return args.get("content", "")
    target = os.path.join(root, rel)
    current = open(target).read() if os.path.isfile(target) else ""
    edits = args.get("edits") or [{"old_string": args.get("old_string", ""), "new_string": args.get("new_string", "")}]
    for e in edits:
        current = current.replace(e.get("old_string", ""), e.get("new_string", ""), 1)
    return current


def check(event, root, policy):
    tool = event.get("tool_name", "")
    args = event.get("tool_input", {})
    if tool not in ("Edit", "MultiEdit", "Write"):
        return None
    rel = relative(args.get("file_path", ""), root)
    if rel is None:
        return "that path is outside the repository"
    for p in policy.get("denied_paths", []):
        if matches(rel.lower(), p.lower()):  # .ENV opens .env on macOS and Windows
            return f"{rel} matches the denied path {p}"
    for p in policy.get("protected_paths", []):
        if matches(rel.lower(), p.lower()):
            return f"{rel} is protected ({p}): describe the change and let a person make it"
    if not any(matches(rel, p) for p in policy.get("allowed_write_paths", [])):
        return f"{rel} is not in the writable paths"
    content = new_content(tool, args, root, rel)
    for pattern in policy.get("secret_patterns", []):
        if re.search(pattern, content):
            return f"the change to {rel} contains what looks like a credential; read it from an environment variable"
    return None


def main():
    event = json.load(sys.stdin)
    root = os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or os.getcwd()
    with open(os.path.join(root, ".claude", "policy.json")) as f:
        policy = json.load(f)
    reason = check(event, root, policy)
    if reason:
        print(f"Blocked by team policy: {reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
