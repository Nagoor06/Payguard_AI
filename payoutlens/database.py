"""SQLite persistence for one local workspace. Source snapshots are immutable."""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from engine import Submission, analyze, load_cases


class Conflict(Exception):
    pass


class Missing(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_file():
    return Path(
        os.environ.get("PAYOUT_DB", Path.home() / ".payoutlens" / "workspace.db")
    ).expanduser()


class Store:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else default_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            self.initialize(db)

    @staticmethod
    def initialize(db, seed_day=None):
        from books import setup

        db.executescript("""
            CREATE TABLE IF NOT EXISTS payouts (
                payout_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                origin TEXT NOT NULL,
                created_at TEXT NOT NULL,
                payload TEXT NOT NULL,
                bank_cents INTEGER NOT NULL,
                finding TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'open'
                  CHECK(state IN ('open','follow_up','reviewed')),
                revision INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY,
                payout_id TEXT NOT NULL REFERENCES payouts(payout_id),
                at TEXT NOT NULL, action TEXT NOT NULL, note TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS archives (
                payout_id TEXT PRIMARY KEY REFERENCES payouts(payout_id),
                raw BLOB NOT NULL, suffix TEXT NOT NULL,
                target TEXT NOT NULL DEFAULT '', object_key TEXT,
                backed_up_revision INTEGER NOT NULL DEFAULT -1,
                attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
                error TEXT, completed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS events_by_payout
                ON events (payout_id, event_id DESC);
        """)
        setup(db, seed_day)
        db.execute("BEGIN IMMEDIATE")
        for sample in load_cases().values():
            model = Submission.model_validate(sample.model_dump(exclude={"id"}))
            if not db.execute(
                "SELECT 1 FROM payouts WHERE payout_id=?", (model.payout_id,)
            ).fetchone():
                Store._insert(db, model, "sample")

        # Every financial mutation advances the book revision. Payout reviews
        # also change the eligible payment links without touching that revision.
        db.execute("CREATE TABLE IF NOT EXISTS view_version(id INTEGER PRIMARY KEY, tag BLOB)")
        db.execute("INSERT OR IGNORE INTO view_version VALUES(1,randomblob(16))")
        for table in ("books", "payouts"):
            for event in ("INSERT", "UPDATE", "DELETE"):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS invalidate_{table}_{event}
                  AFTER {event} ON {table} BEGIN
                  UPDATE view_version SET tag=randomblob(16) WHERE id=1; END""")

    def view_key(self):
        with self.connection() as db:
            return (
                str(self.path.resolve()),
                db.execute("SELECT tag FROM view_version WHERE id=1").fetchone()[0],
            )

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _insert(db, model, origin):
        stamp = now()
        db.execute(
            """INSERT INTO payouts
            (payout_id,name,origin,created_at,payload,bank_cents,finding)
            VALUES(?,?,?,?,?,?,?)""",
            (
                model.payout_id,
                model.name,
                origin,
                stamp,
                model.model_dump_json(),
                model.bank_cents,
                analyze(model)["status"],
            ),
        )
        db.execute(
            "INSERT INTO events(payout_id,at,action,note) VALUES(?,?,?,?)",
            (model.payout_id, stamp, "created", "Saved from " + origin + "."),
        )

    def save(self, model, origin, raw=None):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload FROM payouts WHERE payout_id=?", (model.payout_id,)
            ).fetchone()
            if row:
                if json.loads(row["payload"]) != model.model_dump():
                    raise Conflict(
                        "That payout ID already has different records. Use a new ID to keep both versions."
                    )
                return False
            self._insert(db, model, origin)
            source = raw if raw is not None else model.model_dump_json(indent=2).encode()
            suffix = "csv" if origin == "csv" else "json"
            db.execute(
                "INSERT INTO archives(payout_id,raw,suffix) VALUES(?,?,?)",
                (model.payout_id, source, suffix),
            )
        return True

    def summaries(self):
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute("""SELECT payout_id,name,origin,created_at,
                bank_cents,finding,state,revision FROM payouts
                ORDER BY (origin='sample'), CASE WHEN origin='sample' THEN rowid ELSE -rowid END""")
            ]

    def get(self, payout_id):
        with self.connection() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM payouts WHERE payout_id=?", (payout_id,)).fetchone()
            if not row:
                raise Missing("Payout not found.")
            events = db.execute(
                "SELECT at,action,note FROM events WHERE payout_id=? ORDER BY event_id DESC",
                (payout_id,),
            ).fetchall()
        meta = dict(row)
        model = Submission.model_validate_json(meta.pop("payload"))
        return model, meta, [dict(e) for e in events]

    def review(self, payout_id, state, note, revision):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                """UPDATE payouts SET state=?,revision=revision+1
                WHERE payout_id=? AND revision=?""",
                (state, payout_id, revision),
            )
            if not changed.rowcount:
                if not db.execute(
                    "SELECT 1 FROM payouts WHERE payout_id=?", (payout_id,)
                ).fetchone():
                    raise Missing("Payout not found.")
                raise Conflict("This review was updated elsewhere. Reload before saving again.")
            db.execute(
                "INSERT INTO events(payout_id,at,action,note) VALUES(?,?,?,?)",
                (payout_id, now(), state, note.strip()),
            )
            db.execute(
                "UPDATE archives SET attempts=0,next_try=0,error=NULL WHERE payout_id=?",
                (payout_id,),
            )

    def original(self, key):
        with self.connection() as db:
            entry = db.execute(
                "SELECT raw,suffix FROM archives WHERE payout_id=?", (key,)
            ).fetchone()
        if not entry:
            raise Missing("There is no uploaded original for this example.")
        return bytes(entry["raw"]), entry["suffix"]
