"""Instance owner, business-scoped staff, and isolated temporary interview sessions."""

import asyncio
import hashlib
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from pathlib import Path
from typing import Literal

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, SecretStr

import guest
from database import default_file
from engine import Strict

current = ContextVar("business_id", default="home")
actor = ContextVar("principal", default="local")
hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
router = APIRouter(prefix="/api/access", tags=["Accounts"])
COOKIE = "pl_session"
TTL = 8 * 3600
SCHEMA = """
CREATE TABLE IF NOT EXISTS orgs (id TEXT PRIMARY KEY,title TEXT NOT NULL);
INSERT OR IGNORE INTO orgs VALUES ('home','Primary business');
CREATE TABLE IF NOT EXISTS users (
 name TEXT PRIMARY KEY, password TEXT NOT NULL, role TEXT NOT NULL, org TEXT NOT NULL,
 active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions (
 digest TEXT PRIMARY KEY, name TEXT NOT NULL, org TEXT NOT NULL, expiry INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_by_expiry ON sessions(expiry);
CREATE INDEX IF NOT EXISTS sessions_by_org ON sessions(org,expiry);
CREATE TABLE IF NOT EXISTS failures (stamp INTEGER NOT NULL);
"""


class Credentials(Strict):
    username: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,39}$")
    password: SecretStr = Field(min_length=12, max_length=128)


class Staff(Credentials):
    role: Literal["bookkeeper", "viewer"]


class NewCompany(Strict):
    title: str = Field(min_length=1, max_length=60, pattern=r"\S")


class SelectCompany(Strict):
    id: str = Field(pattern=r"^(home|[a-f0-9]{24})$")


def demo():
    return os.getenv("PAYOUT_DEMO_ONLY") == "1"


def public_host():
    return (os.getenv("RENDER_EXTERNAL_HOSTNAME") or os.getenv("PAYOUT_PUBLIC_HOST") or "").lower()


def file_for(org):
    base = default_file()
    if org == "home":
        return base
    if not re.fullmatch(r"[a-f0-9]{24}", org):
        raise ValueError("Invalid company identifier")
    return base.parent / (base.name + ".workspaces") / (org + ".db")


def catalog_path():
    db = default_file()
    db.parent.mkdir(parents=True, exist_ok=True)
    return db.with_name(db.name + (".demo-sessions" if demo() else ".accounts"))


@contextmanager
def catalog():
    db = sqlite3.connect(catalog_path(), timeout=6)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def setup():
    if os.getenv("RENDER") and not demo():
        raise RuntimeError("This Render configuration is for temporary demonstrations only.")
    if public_host() and not demo():
        raise RuntimeError("Remote hosting requires the isolated demo profile.")
    guest.prepare()
    if guest.shared():
        return
    with catalog() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)


def companies():
    if demo():
        return []
    with catalog() as conn:
        return [r[0] for r in conn.execute("SELECT id FROM orgs")]


def active_ledgers():
    if not demo():
        return companies()
    if guest.shared():
        return []
    with catalog() as db:
        return [
            r[0]
            for r in db.execute("SELECT DISTINCT org FROM sessions WHERE expiry>?", (time.time(),))
        ]


def session_key(request):
    return hashlib.sha256(request.cookies.get(COOKIE, "").encode()).hexdigest()


class DemoCatalog:
    """One WAL reader per worker. Every request still checks the current row and expiry."""

    def __init__(self):
        self.reader = sqlite3.connect(
            catalog_path().resolve().as_uri() + "?mode=ro",
            uri=True,
            check_same_thread=False,
            isolation_level=None,
        )
        self.lock = threading.Lock()
        self.pending = []
        self.writer = None

    def lookup(self, digest):
        with self.lock:
            return self.reader.execute(
                "SELECT org,expiry FROM sessions WHERE digest=? AND expiry>?",
                (digest, time.time()),
            ).fetchone()

    @staticmethod
    def register(records):
        # Only the catalog is batched. Guest books and financial writes never share a transaction.
        with catalog() as db:
            db.execute("BEGIN IMMEDIATE")
            cleanup(db)
            free = max(
                0,
                guest.capacity() - db.execute("SELECT count(*) FROM sessions").fetchone()[0],
            )
            allowed = records[:free]
            db.executemany("INSERT INTO sessions VALUES (?,?,?,?)", allowed)
        return len(allowed)

    async def _drain(self):
        while self.pending:
            await asyncio.sleep(0.002)
            batch, self.pending = self.pending, []
            live = [(record, waiter) for record, waiter in batch if not waiter.cancelled()]
            if not live:
                continue
            try:
                count = await asyncio.to_thread(self.register, [r for r, _ in live])
            except Exception as error:
                # A detached writer must resolve every waiter even on a disk/configuration error.
                logging.getLogger(__name__).warning(
                    "Guest registration failed (%s)", type(error).__name__
                )
                for _, waiter in live:
                    if not waiter.done():
                        waiter.set_exception(guest.Unavailable())
                continue
            for i, (_, waiter) in enumerate(live):
                if not waiter.done():
                    waiter.set_result(i < count)

    async def enroll(self, response):
        raw = secrets.token_urlsafe(32)
        row = (
            hashlib.sha256(raw.encode()).hexdigest(),
            "Guest",
            secrets.token_hex(12),
            int(time.time()) + guest.TTL,
        )
        future = asyncio.get_running_loop().create_future()
        self.pending.append((row, future))
        if self.writer is None or self.writer.done():
            self.writer = asyncio.create_task(self._drain())
        if not await future:
            raise guest.full()
        set_session_cookie(response, raw, guest.TTL)

    async def close(self):
        if self.writer is not None:
            await self.writer
        self.reader.close()


def identify(request):
    if not request.cookies.get(COOKIE):
        return None
    reader = getattr(request.state, "guest_catalog", None)
    if reader is not None and demo() and not guest.shared():
        row = reader.lookup(session_key(request))
        if not row:
            return None
        org, expires = row
        request.state.workspace = guest.Workspace(
            request, org, date.fromtimestamp(expires - guest.TTL)
        )
        return dict(username="Guest", org=org, role="demo", title="Private demo session")
    if demo() and guest.shared():
        workspace = guest.lookup(request, session_key(request))
        if not workspace:
            return None
        request.state.workspace = workspace
        return dict(
            username="Guest",
            org=workspace.org,
            role="demo",
            title="Private demo session",
        )
    with catalog() as db:
        row = db.execute(
            """SELECT s.org,s.name,s.expiry,u.role,u.active,u.org AS allowed
        FROM sessions s LEFT JOIN users u ON s.name=u.name WHERE digest=? AND expiry>?""",
            (session_key(request), time.time()),
        ).fetchone()
        if not row:
            return None
        if demo():
            request.state.workspace = guest.Workspace(
                request, row["org"], date.fromtimestamp(row["expiry"] - guest.TTL)
            )
            return dict(
                username="Guest",
                org=row["org"],
                role="demo",
                title="Private demo session",
            )
        if not row["active"] or row["role"] != "owner" and row["allowed"] != row["org"]:
            return None
        org = db.execute("SELECT title FROM orgs WHERE id=?", (row["org"],)).fetchone()
        if org:
            return dict(username=row["name"], role=row["role"], org=row["org"], title=org[0])


def session_info(person):
    if not person:
        if demo():
            return {"authenticated": False, "setup": False, "temporary": True}
        with catalog() as db:
            first = not db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        return {
            "authenticated": False,
            "setup": first and not demo(),
            "temporary": demo(),
        }
    orgs = []
    if person["role"] == "owner":
        with catalog() as db:
            orgs = [dict(row) for row in db.execute("SELECT * FROM orgs ORDER BY rowid")]
    return {"authenticated": True, "temporary": demo(), "companies": orgs, **person}


def issue(db, response, name, org):
    raw = secrets.token_urlsafe(32)
    life = guest.TTL if demo() else TTL
    if db is None:
        guest.enroll(raw, org)
    else:
        db.execute(
            "INSERT INTO sessions VALUES (?,?,?,?)",
            (
                hashlib.sha256(raw.encode()).hexdigest(),
                name,
                org,
                int(time.time()) + life,
            ),
        )
    set_session_cookie(response, raw, life)


def set_session_cookie(response, raw, life):
    response.set_cookie(
        COOKIE,
        raw,
        max_age=life,
        httponly=True,
        secure=bool(public_host()),
        samesite="strict",
        path="/",
    )


def cleanup(db):
    cutoff = time.time()
    if demo():
        for row in db.execute("SELECT org FROM sessions WHERE expiry<=?", (cutoff,)):
            file = file_for(row[0])
            for suffix in ["", "-wal", "-shm"]:
                try:
                    Path(str(file) + suffix).unlink(missing_ok=True)
                except OSError:
                    pass
    db.execute("DELETE FROM sessions WHERE expiry<=?", (cutoff,))


def owner(request):
    if request.state.person["role"] != "owner":
        raise HTTPException(403, "Only the owner can manage team access.")


@router.get("/session")
def status(request: Request):
    return session_info(request.state.person)


@router.post("/demo")
async def temporary(request: Request, response: Response):
    if not demo():
        raise HTTPException(404, "Temporary demo mode is off.")
    if request.state.person:
        return {"ok": True}
    reader = getattr(request.state, "guest_catalog", None)
    if guest.shared():
        await asyncio.to_thread(issue, None, response, "Guest", secrets.token_hex(12))
    elif reader is not None:
        await reader.enroll(response)
    else:
        await asyncio.to_thread(standalone_enroll, response)
    return {"ok": True}


def standalone_enroll(response):
    with catalog() as db:
        db.execute("BEGIN IMMEDIATE")
        cleanup(db)
        if db.execute("SELECT count(*) FROM sessions").fetchone()[0] >= guest.capacity():
            raise guest.full()
        issue(db, response, "Guest", secrets.token_hex(12))


@router.post("/setup", status_code=201)
def bootstrap(data: Credentials, response: Response):
    if demo() or public_host():
        raise HTTPException(403, "Owner setup is local only.")
    with catalog() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise HTTPException(409, "An owner already exists.")
        name = data.username.lower()
        db.execute(
            "INSERT INTO users VALUES(?,?,'owner','home',1)",
            (name, hasher.hash(data.password.get_secret_value())),
        )
        issue(db, response, name, "home")
    return {"ok": True}


@router.post("/login")
def login(data: Credentials, response: Response):
    if demo():
        raise HTTPException(403, "Use a temporary session.")
    name = data.username.lower()
    with catalog() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM failures WHERE stamp<?", (time.time() - 60,))
        if db.execute("SELECT count(*) FROM failures").fetchone()[0] >= 12:
            raise HTTPException(429, "Wait a minute before trying again.")
        user = db.execute("SELECT * FROM users WHERE name=? AND active=1", (name,)).fetchone()
        if user:
            try:
                valid = hasher.verify(user["password"], data.password.get_secret_value())
            except VerificationError:
                valid = False
        else:
            hasher.hash(data.password.get_secret_value())
            valid = False
        if valid:
            cleanup(db)
            issue(db, response, name, user["org"])
            return {"ok": True}
        db.execute("INSERT INTO failures VALUES(?)", (int(time.time()),))
    raise HTTPException(401, "Check your sign-in details.")


@router.post("/logout")
def logout(request: Request, response: Response):
    if demo() and guest.shared():
        guest.revoke(session_key(request))
    else:
        with catalog() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE sessions SET expiry=0 WHERE digest=?", (session_key(request),))
            cleanup(db)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/companies", status_code=201)
def add_org(request: Request, data: NewCompany):
    owner(request)
    key = secrets.token_hex(12)
    with catalog() as db:
        db.execute("INSERT INTO orgs VALUES(?,?)", (key, data.title.strip()))
    return {"id": key, "title": data.title.strip()}


@router.post("/switch")
def switch(request: Request, data: SelectCompany):
    owner(request)
    with catalog() as db:
        if not db.execute("SELECT 1 FROM orgs WHERE id=?", (data.id,)).fetchone():
            raise HTTPException(404, "Unknown company.")
        db.execute("UPDATE sessions SET org=? WHERE digest=?", (data.id, session_key(request)))
    return {"ok": True}


@router.get("/team")
def team(request: Request):
    owner(request)
    with catalog() as db:
        return [
            dict(u)
            for u in db.execute(
                "SELECT name,role,active FROM users WHERE org=? AND role!='owner' ORDER BY name",
                (current.get(),),
            )
        ]


@router.post("/team", status_code=201)
def add_staff(request: Request, data: Staff):
    owner(request)
    with catalog() as db:
        try:
            db.execute(
                "INSERT INTO users VALUES(?,?,?,?,1)",
                (
                    data.username.lower(),
                    hasher.hash(data.password.get_secret_value()),
                    data.role,
                    current.get(),
                ),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(409, "That username is already taken.") from None
    return {"ok": True}


@router.delete("/team/{name}")
def revoke(request: Request, name: str):
    owner(request)
    with catalog() as db:
        changed = db.execute(
            "UPDATE users SET active=0 WHERE name=? AND role!='owner' AND org=?",
            (name.lower(), current.get()),
        )
        if not changed.rowcount:
            raise HTTPException(404, "Unknown team member.")
        db.execute("DELETE FROM sessions WHERE name=?", (name.lower(),))
    return {"ok": True}


def permitted(person, path, method):
    if path in {
        "/api/health",
        "/api/access/session",
        "/api/access/setup",
        "/api/access/login",
        "/api/access/demo",
        "/api/access/logout",
    }:
        return True
    if not path.startswith("/api/"):
        return True
    if not person:
        return False
    role = person["role"]
    if role == "owner":
        return True
    if path.startswith("/api/access/"):
        return False
    if role == "demo":
        if (
            path.startswith("/api/books/business")
            or path in {"/api/sandbox", "/api/import", "/api/storage/sync", "/api/payouts"}
            and method != "GET"
        ):
            return False
        return not path.endswith(("/snapshot", "/scan", "/bank/import"))
    if method in ("GET", "HEAD"):
        return True
    if method == "POST" and path.endswith("/notices/read"):
        return True
    if method == "PUT" and "/feedback/" in path:
        return True
    if role == "viewer":
        return method == "POST" and (
            path.endswith(("/forecast", "/recovery", "/ask", "/preview")) or path == "/api/analyze"
        )
    return (
        not path.endswith(("/snapshot", "/settings", "/reset-demo", "/reverse", "/sync"))
        and path != "/api/sandbox"
    )
