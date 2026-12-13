"""Bounded request admission, immutable assets and versioned financial read views."""

import asyncio
import gzip
import hashlib
import json
import mimetypes
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import books


class Admission:
    """Limit active requests, not idle keep-alive sockets. Health has a separate path."""

    def __init__(self, app, slots=None, waiting=256, timeout=6):
        self.app = app
        self.slots = slots or max(1, min(64, int(os.getenv("PAYOUT_ACTIVE", "12"))))
        self.waiting, self.timeout = waiting, timeout
        self.local = threading.local()
        self.busy = JSONResponse(
            {"detail": "The service is busy. Please try again shortly."},
            status_code=503,
            headers={"Retry-After": "2", "Cache-Control": "no-store"},
        )

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/") or path == "/api/health":
            return await self.app(scope, receive, send)
        state = self.local
        if getattr(state, "loop", None) != asyncio.get_running_loop():
            state.loop = asyncio.get_running_loop()
            state.semaphore = asyncio.Semaphore(self.slots)
            state.count = 0
            state.heavy = asyncio.Semaphore(2)
        heavy = path.endswith(("/scan", "/receipts/example", "/recovery", "/ask"))
        busy = self.busy
        if state.count >= self.slots + self.waiting:
            return await busy(scope, receive, send)
        state.count += 1
        held = []
        try:
            try:
                async with asyncio.timeout(self.timeout):
                    # Queue expensive OCR/assistant work before taking a general slot.
                    if heavy:
                        await state.heavy.acquire()
                        held.append(state.heavy)
                    await state.semaphore.acquire()
                    held.append(state.semaphore)
            except TimeoutError:
                return await busy(scope, receive, send)
            await self.app(scope, receive, send)
        finally:
            for sem in reversed(held):
                sem.release()
            state.count -= 1


def gzip_ok(headers):
    encodings = {}
    for item in headers.get("accept-encoding", "").lower().split(","):
        parts = [p.strip() for p in item.split(";")]
        try:
            encodings[parts[0]] = float(next((p[2:] for p in parts[1:] if p.startswith("q=")), "1"))
        except ValueError:
            encodings[parts[0]] = 0
    return encodings.get("gzip", encodings.get("*", 0)) > 0


@dataclass(frozen=True)
class Payload:
    raw: bytes
    zipped: bytes
    etag: str

    @classmethod
    def build(cls, raw):
        etag = 'W/"' + hashlib.sha256(raw).hexdigest() + '"'
        return cls(
            raw, gzip.compress(raw, compresslevel=3, mtime=0) if len(raw) >= 768 else b"", etag
        )

    @property
    def size(self):
        return len(self.raw) + len(self.zipped)

    def send(self, request, mime="application/json", headers=None):
        fields = {"ETag": self.etag, "Vary": "Accept-Encoding", **(headers or {})}
        if request.method in ("GET", "HEAD") and request.headers.get("if-none-match") == self.etag:
            return Response(status_code=304, headers=fields)
        data = self.raw
        if self.zipped and gzip_ok(request.headers):
            fields["Content-Encoding"] = "gzip"
            data = self.zipped
        fields["Content-Length"] = str(len(data))
        return Response(b"" if request.method == "HEAD" else data, headers=fields, media_type=mime)


class Assets(StaticFiles):
    """Only versioned app resources can be cached for a year. Never cache the HTML shell."""

    def __init__(self, directory):
        super().__init__(directory=directory)
        self.items = {}
        for path in Path(directory).rglob("*"):
            if path.suffix in (".js", ".css", ".woff2", ".svg"):
                name = path.relative_to(directory).as_posix()
                mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                self.items[name] = (Payload.build(path.read_bytes()), mime)
        page = (Path(directory) / "index.html").read_text("utf-8")

        def stamp(match):
            return match.group(0) + "?v=" + self.fingerprint(match[1])

        self.page = re.sub(r"/assets/([\w./-]+)", stamp, page).encode("utf-8")

    def fingerprint(self, name):
        return self.items[name][0].etag[3:19]

    async def get_response(self, path, scope):
        name = Path(path).as_posix()
        if name not in self.items or scope["method"] not in ("GET", "HEAD"):
            return await super().get_response(path, scope)
        payload, mime = self.items[name]
        request = Request(scope)
        cache = (
            "public, max-age=31536000, immutable"
            if request.query_params.get("v") == self.fingerprint(name)
            else "public, max-age=0, must-revalidate"
        )
        return payload.send(request, mime, {"Cache-Control": cache})


class Views:
    """Byte- and entry-bounded LRU. Only holds immutable responses, never connections."""

    def __init__(self, budget=12 * 1024 * 1024, limit=256, ttl=90):
        self.budget, self.limit, self.ttl = budget, limit, ttl
        self.entries = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()
        self.stripes = [threading.Lock() for _ in range(32)]
        # Many simultaneous sqlite3 row-to-dict scans contend for the Python GIL.
        self.build_slot = threading.BoundedSemaphore(1)

    def get(self, key):
        with self.lock:
            pair = self.entries.get(key)
            if pair and pair[0] > time.monotonic():
                self.entries.move_to_end(key)
                return pair[1]
            if pair:
                self.size -= self.entries.pop(key)[1].size
        return None

    def put(self, key, value):
        if value.size > self.budget:
            return
        with self.lock:
            if key in self.entries:
                self.size -= self.entries.pop(key)[1].size
            while self.entries and (
                self.size + value.size > self.budget or len(self.entries) >= self.limit
            ):
                self.size -= self.entries.popitem(last=False)[1][1].size
            self.entries[key] = (time.monotonic() + self.ttl, value)
            self.size += value.size

    def render(self, request, store, book, variant, build):
        # Authorization and company checks run before this lookup. Only the untouched
        # synthetic template shares an identity across visitors.
        tag = store.view_key()
        day = books.today()
        key = (tag, book, day, variant)
        hit = "hit"
        value = self.get(key)
        if value is None:
            with self.stripes[hash(key) % len(self.stripes)]:
                value = self.get(key)
                if value is None:
                    hit = "miss"
                    with self.build_slot:
                        result = build(books.load(store, book))
                        value = Payload.build(
                            json.dumps(
                                result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                            ).encode()
                        )
                    # A write could have committed between checking the tag and
                    # reading the snapshot. In that case never publish it under the old key.
                    if tag == store.view_key() and day == books.today():
                        self.put(key, value)
        return value.send(request, headers={"Cache-Control": "no-store", "X-View-Cache": hit})


views = Views()
