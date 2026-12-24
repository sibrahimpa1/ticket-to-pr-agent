"""SQLite store. Numbered migrations, each applied once and recorded in schema_migrations; the
same SQL runs on Postgres with the types noted in schema comments. Records are JSON documents in typed collections, so each product
keeps its own domain model and still gets history, search by status and a single backup file."""
import contextlib
import json
import os
import sqlite3
import threading
import time

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS records (
        collection TEXT NOT NULL, id TEXT NOT NULL, status TEXT, data TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, updated_at REAL NOT NULL,
        PRIMARY KEY (collection, id))""",
    "CREATE INDEX IF NOT EXISTS records_status ON records (collection, status)",
    """CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload TEXT NOT NULL,
        idempotency_key TEXT UNIQUE, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 4, run_after REAL NOT NULL, last_error TEXT,
        result TEXT, created_at REAL NOT NULL, finished_at REAL)""",
    "CREATE INDEX IF NOT EXISTS jobs_due ON jobs (status, run_after)",
    """CREATE TABLE IF NOT EXISTS audit (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, role TEXT,
        action TEXT NOT NULL, target TEXT, detail TEXT, prev_hash TEXT NOT NULL, hash TEXT NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)",
]

# Each migration runs once, in order, inside a transaction. Never edit one that has shipped; add the next.
MIGRATIONS = [
    (1, SCHEMA),
    (2, ["""CREATE TABLE IF NOT EXISTS api_keys (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, label TEXT, key_hash TEXT NOT NULL UNIQUE,
            created_at REAL NOT NULL, last_used_at REAL, revoked_at REAL, revoked_by TEXT)""",
         "CREATE INDEX IF NOT EXISTS api_keys_user ON api_keys (user_id)"]),
    (3, ["CREATE INDEX IF NOT EXISTS records_updated ON records (collection, updated_at)",
         "CREATE INDEX IF NOT EXISTS audit_action ON audit (action, seq)"]),
    (4, ["ALTER TABLE jobs ADD COLUMN lease_until REAL",  # a running job without a lease belongs to a worker that is gone
         "ALTER TABLE jobs ADD COLUMN claim TEXT"]),
]
SCHEMA_VERSION = MIGRATIONS[-1][0]


class Conflict(Exception):
    """Someone else saved the record first."""


class Store:
    def __init__(self, path=":memory:", clock=time.time):
        self.path, self.clock = path, clock
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=20)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self._depth = 0
        self._after = []
        if path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")  # the API reads while the worker writes
        self.migrate()

    def migrate(self):
        """Apply every migration not yet recorded. Returns the versions applied now."""
        applied = []
        with self.lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)")
            done = {r[0] for r in self.db.execute("SELECT version FROM schema_migrations")}
            for version, statements in MIGRATIONS:
                if version in done:
                    continue
                self.db.execute("BEGIN")
                try:
                    for sql in statements:
                        self.db.execute(sql)
                    self.db.execute("INSERT INTO schema_migrations VALUES (?,?)", (version, self.clock()))
                    self.db.execute("DELETE FROM schema_version")
                    self.db.execute("INSERT INTO schema_version VALUES (?)", (version,))
                    self.db.execute("COMMIT")
                except Exception:
                    self.db.execute("ROLLBACK")
                    raise
                applied.append(version)
        return applied

    @contextlib.contextmanager
    def tx(self):
        """All or nothing, and nobody else writes in between: the API and the worker are two processes on
        one database. Nested calls join the outer transaction."""
        todo = []
        with self.lock:
            if self._depth == 0:
                self.db.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if self._depth == 0:
                    self.db.execute("ROLLBACK")
                    self._after = []
                raise
            self._depth -= 1
            if self._depth == 0:
                self.db.execute("COMMIT")
                todo, self._after = self._after, []
        for fn in todo:
            fn()

    def after(self, fn):
        """Call fn once the current transaction is saved; now, if there is none. A rollback forgets it."""
        with self.lock:
            if self._depth:
                self._after.append(fn)
                return
        fn()

    def schema_version(self):
        return self.x("SELECT MAX(version) FROM schema_migrations").fetchone()[0]

    def x(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args)

    # records
    def put(self, collection, id, data, status=None, expect_version=None):
        """expect_version: save only if this is still the stored version; 0 means it must not exist yet."""
        now = self.clock()
        with self.tx():
            row = self.db.execute("SELECT version FROM records WHERE collection=? AND id=?", (collection, id)).fetchone()
            if row is None:
                if expect_version:
                    raise Conflict(f"{collection}/{id} is gone (you had version {expect_version})")
                self.db.execute("INSERT INTO records VALUES (?,?,?,?,1,?,?)", (collection, id, status, json.dumps(data), now, now))
                return 1
            if expect_version is not None and row["version"] != expect_version:
                raise Conflict(f"{collection}/{id} changed (version {row['version']}, you had {expect_version})")
            self.db.execute("UPDATE records SET data=?, status=?, version=version+1, updated_at=? WHERE collection=? AND id=?",
                            (json.dumps(data), status, now, collection, id))
            return row["version"] + 1

    def get(self, collection, id):
        row = self.x("SELECT * FROM records WHERE collection=? AND id=?", (collection, id)).fetchone()
        return None if row is None else dict(json.loads(row["data"]), _status=row["status"], _version=row["version"])

    def list(self, collection, status=None, limit=None):
        """Oldest first. With a limit, the newest ones."""
        q, a = "SELECT * FROM records WHERE collection=?", [collection]
        if status:
            q, a = q + " AND status=?", a + [status]
        if limit is None:
            rows = self.x(q + " ORDER BY created_at, id", a).fetchall()
        else:
            rows = self.x(q + " ORDER BY created_at DESC, id DESC LIMIT ?", a + [limit]).fetchall()[::-1]
        return [dict(json.loads(r["data"]), _status=r["status"], _version=r["version"]) for r in rows]

    def page(self, collection, status=None, where=None, offset=0, limit=25, newest_first=True):
        """One page of a collection, filtered by status and an optional predicate on the record.
        Returns {items, total, offset, limit, next}; next is the offset of the following page or None."""
        rows = self.list(collection, status)
        if where:
            rows = [r for r in rows if where(r)]
        if newest_first:
            rows.reverse()
        offset, limit = max(0, int(offset)), max(1, min(int(limit), 200))
        items = rows[offset:offset + limit]
        nxt = offset + limit if offset + limit < len(rows) else None
        return {"items": items, "total": len(rows), "offset": offset, "limit": limit, "next": nxt}

    def counts(self, collection):
        return {r[0] or "none": r[1] for r in self.x("SELECT status, COUNT(*) FROM records WHERE collection=? GROUP BY status", (collection,))}

    # settings
    def setting(self, key, default=None):
        row = self.x("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    def set_setting(self, key, value):
        self.x("INSERT INTO settings VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
               (key, json.dumps(value), self.clock()))
