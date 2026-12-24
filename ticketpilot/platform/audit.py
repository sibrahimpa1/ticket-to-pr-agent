"""Append-only audit log. Each entry carries the hash of the one before it, so editing or deleting
any past entry breaks every hash after it and verify() names the first broken entry."""
import hashlib
import json

GENESIS = "0" * 64


def _hash(prev, at, actor, role, action, target, detail):
    raw = json.dumps([prev, round(at, 6), actor, role, action, target, detail], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


class Audit:
    def __init__(self, store):
        self.s = store

    def record(self, actor, action, target=None, detail=None, role=None):
        with self.s.tx():  # read the last hash and append in one step, or two processes fork the chain
            last = self.s.x("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
            prev = last[0] if last else GENESIS
            at = float(self.s.clock())  # REAL in the table; an int clock would hash differently on verify
            d = json.dumps(detail or {}, sort_keys=True, ensure_ascii=False)
            h = _hash(prev, at, actor, role, action, target, d)
            self.s.x("INSERT INTO audit (at, actor, role, action, target, detail, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?)",
                     (at, actor, role, action, target, d, prev, h))
            return h

    def entries(self, target=None, limit=200):
        q, a = "SELECT * FROM audit", []
        if target:
            q, a = q + " WHERE target=?", [target]
        rows = self.s.x(q + " ORDER BY seq DESC LIMIT ?", a + [limit]).fetchall()
        return [dict(r, detail=json.loads(r["detail"])) for r in rows]

    def verify(self):
        prev = GENESIS
        for r in self.s.x("SELECT * FROM audit ORDER BY seq").fetchall():
            if r["prev_hash"] != prev or _hash(prev, r["at"], r["actor"], r["role"], r["action"], r["target"], r["detail"]) != r["hash"]:
                return {"ok": False, "broken_at": r["seq"]}
            prev = r["hash"]
        return {"ok": True, "broken_at": None}
