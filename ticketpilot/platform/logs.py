"""Structured logs: one JSON object per line, so any log stack (CloudWatch, Datadog, Loki) can index
them. Context passed as extra={"ctx": {...}} becomes fields. A ring buffer keeps the latest lines
for the admin view."""
import collections
import json
import logging
import re
import time

RECENT = collections.deque(maxlen=300)


SECRET = re.compile(r"(pb_|gh[pousr]_|github_pat_|sk-ant-|xox[abprs]-)[A-Za-z0-9_\-]{6,}|(?<=hooks\.slack\.com/services/)[A-Za-z0-9/]+|(?<=Bearer )[^\s\"]+")


def redact(text):
    """Keys and tokens never reach the log, whatever put them in a message."""
    return SECRET.sub(lambda m: (m.group(1) or "") + "[redacted]", text)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        d = {"ts": round(getattr(record, "created", time.time()), 3), "level": record.levelname.lower(), "logger": record.name, "msg": record.getMessage()}
        d.update(getattr(record, "ctx", {}) or {})
        return redact(json.dumps(d, ensure_ascii=False, default=str))


class _Ring(logging.Handler):
    def emit(self, record):
        RECENT.append(json.loads(JsonFormatter().format(record)))


def setup(level="INFO", stream=None):
    root = logging.getLogger()
    root.setLevel(level)
    if not any(isinstance(h, _Ring) for h in root.handlers):
        root.addHandler(_Ring())
    if stream is not None:
        h = logging.StreamHandler(stream)
        h.setFormatter(JsonFormatter())
        root.addHandler(h)
    return root
