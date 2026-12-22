"""API keys. A key is shown once when it is issued; only its SHA-256 is stored, so a leaked database
doesn't leak keys. Keys belong to a user and carry that user's role; revoking one takes
effect on the next request."""
import hashlib
import secrets


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class ApiKeys:
    PREFIX = "pb_"

    def __init__(self, store, audit=None, token=None):
        self.s, self.audit = store, audit
        self._token = token or (lambda: secrets.token_urlsafe(24))

    def issue(self, user_id, label="", actor=None, token=None):
        token = token or self.PREFIX + self._token()
        if not token.startswith(self.PREFIX) or len(token) < 20:
            raise ValueError("a key starts with pb_ and is at least 20 characters")
        if self.s.x("SELECT 1 FROM api_keys WHERE key_hash=?", (_digest(token),)).fetchone():
            return {"id": "key_" + _digest(token)[:10], "user": user_id, "label": label, "token": None, "existing": True}
        kid = "key_" + _digest(token)[:10]
        self.s.x("INSERT INTO api_keys (id, user_id, label, key_hash, created_at) VALUES (?,?,?,?,?)",
                 (kid, user_id, label, _digest(token), self.s.clock()))
        if self.audit:
            self.audit.record(actor or user_id, "key.issued", kid, {"user": user_id, "label": label})
        return {"id": kid, "user": user_id, "label": label, "token": token}

    def resolve(self, token):
        """The user a key belongs to, or None for an unknown or revoked key."""
        if not token or not token.startswith(self.PREFIX):
            return None
        row = self.s.x("SELECT id, user_id, revoked_at FROM api_keys WHERE key_hash=?", (_digest(token),)).fetchone()
        if row is None or row["revoked_at"] is not None:
            return None
        self.s.x("UPDATE api_keys SET last_used_at=? WHERE id=?", (self.s.clock(), row["id"]))
        return {"key_id": row["id"], "user": row["user_id"]}

    def revoke(self, key_id, actor):
        cur = self.s.x("UPDATE api_keys SET revoked_at=?, revoked_by=? WHERE id=? AND revoked_at IS NULL", (self.s.clock(), actor, key_id))
        if cur.rowcount == 0:
            raise KeyError(key_id)
        if self.audit:
            self.audit.record(actor, "key.revoked", key_id)

    def list(self):
        rows = self.s.x("SELECT id, user_id, label, created_at, last_used_at, revoked_at, revoked_by FROM api_keys ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]
