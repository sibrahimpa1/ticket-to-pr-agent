"""Structured logs: one JSON object per line, so any log stack (CloudWatch, Datadog, Loki) can index
them. Context passed as extra={"ctx": {...}} becomes fields. A ring buffer keeps the latest lines
for the admin view."""
import collections
import json
import logging
import time

RECENT = collections.deque(maxlen=300)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        d = {"ts": round(getattr(record, "created", time.time()), 3), "level": record.levelname.lower(), "logger": record.name, "msg": record.getMessage()}
        d.update(getattr(record, "ctx", {}) or {})
        return json.dumps(d, ensure_ascii=False)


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
