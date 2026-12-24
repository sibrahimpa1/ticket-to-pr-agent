"""Signed webhooks, both ways.

Inbound: GitHub signs each delivery with `X-Hub-Signature-256: sha256=<hex HMAC-SHA256 of the body>`
and sends a unique `X-GitHub-Delivery` id. GitHub's signature has no timestamp, so replays are stopped
by handling each delivery id once (the job's idempotency key), not by a time window.

Outbound: draft PRs ready for review, merges, hand-offs, issues waiting for information, policy
changes and the weekly digest are posted to the team's endpoint with
`X-Patchbay-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "t.body">`, so the receiver can check the
sender and refuse anything older than five minutes.
"""
import hashlib
import hmac
import json


class BadSignature(ValueError):
    pass


def sign(secret, ts, body):
    mac = hmac.new(secret.encode(), f"{int(ts)}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={int(ts)},v1={mac}"


def verify(header, body, secret, now, tolerance=300):
    try:
        parts = dict(p.split("=", 1) for p in (header or "").split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        raise BadSignature("missing or malformed signature header")
    if abs(now - ts) > tolerance:
        raise BadSignature("timestamp outside the five-minute window")
    if not hmac.compare_digest(sign(secret, ts, body), f"t={ts},v1={parts.get('v1', '')}"):
        raise BadSignature("signature does not match")
    return ts


def envelope(event, data, at):
    return json.dumps({"event": event, "at": int(at), "data": data}, sort_keys=True, ensure_ascii=False).encode()


def verify_github(header, body, secret):
    """GitHub's scheme: sha256=<hex HMAC of the raw body>."""
    want = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not header or not hmac.compare_digest(want.encode(), header.encode("utf-8", "replace")):
        raise BadSignature("X-Hub-Signature-256 does not match")
