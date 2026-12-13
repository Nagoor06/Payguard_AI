"""Temporary example books. Never route a company ledger through this module.

The daily seed is immutable. A reader pays no file creation cost. On the first
edit we materialize a private SQLite file, or use a request-local copy with an
optimistic commit when a shared Redis store is explicitly selected.
"""

import hashlib
import os
import sqlite3
import tempfile
import threading
import time
import zlib
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import date
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException

from database import Conflict, Store

current = ContextVar("demo_workspace", default=None)
TTL = 3600
MAX_IMAGE = 4 * 1024 * 1024
PREFIX = "payoutlens:{guests-v1}:"
_seed_lock = threading.Lock()


def shared():
    return bool(os.getenv("PAYOUT_DEMO_REDIS_URL", "").strip())


def capacity():
    return max(1, min(100_000, int(os.getenv("PAYOUT_DEMO_SESSIONS", "1000"))))


def full():
    return HTTPException(
        429, "The demo is busy. Please try again later.", headers={"Retry-After": "60"}
    )


class Unavailable(Exception):
    """A replica cannot validate or save the current guest state."""


@lru_cache(maxsize=2)
def _seed(day):
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            Store.initialize(db, day)
        return db.serialize()


def seed(day):
    with _seed_lock:
        return _seed(day)


def prepare():
    if os.getenv("PAYOUT_DEMO_ONLY") != "1":
        if shared():
            raise RuntimeError("Shared guest storage is for temporary demo sessions only.")
        return
    capacity()
    seed(date.today())
    if shared():
        execute("ping")


class MemoryBook(Store):
    """Only constructed for an authenticated demo request, never shared mutable state."""

    def __init__(self, session):
        self.session = session
        self.image = None
        self.dirty = False

    def view_key(self):
        s = self.session
        if not s.version:
            return ("sample", s.day)
        return ("guest", s.org, s.version)

    @contextmanager
    def connection(self):
        if self.image is None:
            self.image = (
                self.session.read_image() if self.session.version else seed(self.session.day)
            )
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(self.image)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            if not self.session.writable:
                db.execute("PRAGMA query_only=ON")
            with db:
                yield db
            if db.total_changes:
                self.image = db.serialize()
                self.dirty = True


class LocalBook(Store):
    def __init__(self, path):
        # The seed already has the schema. Never recreate a file after logout.
        self.path = path

    @contextmanager
    def connection(self):
        try:
            db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True, timeout=6)
        except sqlite3.OperationalError as exc:
            raise Unavailable from exc
        with closing(db):
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            max_pages = MAX_IMAGE // db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={max_pages}")
            with db:
                yield db


def publish(path, session):
    import access

    image = seed(session.day)
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        tmp.write(image)
    try:
        with closing(sqlite3.connect(staged)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
        # Serialize publication with logout and other workers racing on the first write.
        with access.catalog() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM sessions WHERE org=? AND expiry>?", (session.org, time.time())
            ).fetchone():
                raise Unavailable
            if not path.exists():
                os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


@lru_cache(maxsize=1)
def pool(url):
    import redis

    return redis.Redis.from_url(
        url, socket_connect_timeout=2, socket_timeout=3, max_connections=48, decode_responses=False
    )


def execute(command, *args):
    import redis

    try:
        return getattr(pool(os.environ["PAYOUT_DEMO_REDIS_URL"]), command)(*args)
    except (redis.RedisError, OSError, ValueError):
        # Never leak a broker URI or silently fall back to a different book.
        raise Unavailable from None


ENROLL = """
local now = tonumber(redis.call('time')[1])
redis.call('zremrangebyscore', KEYS[1], '-inf', now)
if redis.call('zcard', KEYS[1]) >= tonumber(ARGV[1]) then return 0 end
redis.call('hset', KEYS[2], 'org', ARGV[2], 'day', ARGV[3], 'version', '0')
redis.call('expire', KEYS[2], ARGV[4])
redis.call('zadd', KEYS[1], now + tonumber(ARGV[4]), KEYS[2])
redis.call('expire', KEYS[1], ARGV[4] + 60)
return 1
"""
SAVE = """
if redis.call('hget', KEYS[1], 'version') ~= ARGV[1] then return 0 end
redis.call('hset', KEYS[1], 'version', ARGV[2], 'image', ARGV[3])
return 1
"""
REVOKE = """
redis.call('zrem', KEYS[1], KEYS[2])
return redis.call('del', KEYS[2])
"""


def enroll(raw, org):
    digest = hashlib.sha256(raw.encode()).hexdigest()
    if not execute(
        "eval",
        ENROLL,
        2,
        PREFIX + "active",
        PREFIX + digest,
        capacity(),
        org,
        date.today().isoformat(),
        TTL,
    ):
        raise full()


def revoke(digest):
    execute("eval", REVOKE, 2, PREFIX + "active", PREFIX + digest)


def lookup(request, digest):
    org, day, version = execute("hmget", PREFIX + digest, ["org", "day", "version"])
    if not org:
        return None
    return Workspace(
        request,
        org.decode(),
        date.fromisoformat(day.decode()),
        key=PREFIX + digest,
        version=int(version),
    )


class Workspace:
    def __init__(self, request, org, day, key=None, version=0):
        self.org, self.day, self.key, self.version = org, day, key, version
        path = request.url.path
        self.writable = request.method not in ("GET", "HEAD") and path not in (
            "/api/books/demo/forecast",
            "/api/books/demo/recovery",
        )
        self.book = None

    def store(self):
        import access

        if self.book is None:
            if self.key:
                self.book = MemoryBook(self)
            else:
                path = access.file_for(self.org)
                if self.writable and not path.is_file():
                    publish(path, self)
                self.book = LocalBook(path) if self.writable or path.is_file() else MemoryBook(self)
        return self.book

    def read_image(self):
        version, data = execute("hmget", self.key, ["version", "image"])
        if not version or int(version) != self.version:
            raise Conflict("Another tab changed the sample. Refresh and try again.")
        try:
            inflater = zlib.decompressobj()
            image = inflater.decompress(data, MAX_IMAGE + 1)
            if len(image) > MAX_IMAGE or not inflater.eof:
                raise Unavailable
            return image
        except (TypeError, zlib.error):
            raise Unavailable from None

    def commit(self):
        if len(self.book.image) > MAX_IMAGE:
            raise HTTPException(413, "The practice book is full. Start a fresh demo.")
        if not execute(
            "eval",
            SAVE,
            1,
            self.key,
            self.version,
            self.version + 1,
            zlib.compress(self.book.image, 1),
        ):
            raise Conflict(
                "Another tab changed or closed the sample. Refresh to check before retrying."
            )
