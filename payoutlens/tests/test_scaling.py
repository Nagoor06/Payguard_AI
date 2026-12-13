"""Regression checks for sharing, authorization, financial mutations and overload."""

import asyncio
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

import httpx
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

import access
import books
import guest
from app import app
from database import Store
from performance import Admission, Payload, Views

ROOT = "/api/books/demo/"
DASH = ROOT + "dashboard?days=30"


class Traffic(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sample.db"
        env = patch.dict(
            os.environ,
            PAYOUT_DB=str(self.path),
            PAYOUT_DEMO_ONLY="1",
            PAYOUT_DEMO_REDIS_URL="",
            PAYOUT_DEMO_SESSIONS="1000",
            RENDER_EXTERNAL_HOSTNAME="",
            PAYOUT_PUBLIC_HOST="",
        )
        env.start()
        self.addCleanup(env.stop)
        self.client = self.enterContext(TestClient(app))
        self.client.post("/api/access/demo").raise_for_status()
        self.org = self.client.get("/api/access/session").json()["org"]
        self.day = books.today().isoformat()

    def test_immutable_assets_and_uncached_shell(self):
        html = self.client.get("/")
        self.assertEqual(html.headers["cache-control"], "no-store")
        url = re.search(r'src="(/assets/desk\.js\?v=[0-9a-f]+)"', html.text).group(1)
        first = self.client.get(url)
        self.assertIn("immutable", first.headers["cache-control"])
        self.assertEqual(first.headers["content-encoding"], "gzip")
        self.assertEqual(first.headers["vary"], "Accept-Encoding")
        headers = {"If-None-Match": first.headers["etag"]}
        self.assertEqual(self.client.get(url, headers=headers).status_code, 304)
        self.assertNotIn(
            "immutable",
            self.client.get("/assets/desk.js?v=old").headers["cache-control"],
        )
        self.assertEqual(
            self.client.get(url, headers={"Accept-Encoding": "gzip;q=0"}).content,
            first.content,
        )

    def test_late_validation_precedes_reusing_any_payload(self):
        first = self.client.get(DASH)
        self.assertEqual(first.headers["cache-control"], "no-store")
        self.assertEqual(first.headers["content-encoding"], "gzip")
        self.assertLess(int(first.headers["content-length"]), len(first.content) // 4)
        again = {"If-None-Match": first.headers["etag"]}
        hit = self.client.get(DASH, headers=again)
        self.assertEqual((hit.status_code, hit.content), (304, b""))
        self.assertEqual(hit.headers["x-view-cache"], "hit")
        self.assertEqual(
            self.client.get(ROOT + "dashboard?days=90", headers=again).status_code, 200
        )
        self.assertEqual(
            self.client.get(ROOT + "dashboard?days=555", headers=again).status_code, 422
        )
        self.assertEqual(
            self.client.get(DASH, headers=again | {"X-PL-Company": "home"}).status_code,
            409,
        )
        self.assertEqual(
            self.client.get("/api/books/business/dashboard", headers=again).status_code,
            403,
        )
        self.client.post("/api/access/logout").raise_for_status()
        self.assertEqual(self.client.get(DASH, headers=again).status_code, 401)

    def test_only_writes_materialize_private_guest_ledgers(self):
        first = self.client.get(DASH)
        self.client.get(ROOT + "collection-risk").raise_for_status()
        self.client.get(ROOT + "notices").raise_for_status()
        self.client.get("/api/payouts").raise_for_status()
        result = self.client.post(ROOT + "forecast", json={"delay": 7}).json()
        self.assertEqual(result["case"]["lowest"]["cash"], 1608250)
        self.assertFalse(access.file_for(self.org).exists())
        with TestClient(app) as other:
            other.post("/api/access/demo").raise_for_status()
            self.assertEqual(other.get(DASH).content, first.content)
            for c, amount in [(self.client, 10000), (other, 25000)]:
                c.post(
                    ROOT + "records/INV-8280/payments",
                    json=dict(key="same", paid_on=self.day, amount=amount),
                ).raise_for_status()
            for c, amount in [(self.client, 10000), (other, 25000)]:
                self.assertEqual(c.get(DASH).json()["cash"], 2846250 + amount)
                floor = c.post(ROOT + "forecast", json={"delay": 7}).json()["case"]["lowest"]
                self.assertEqual(floor["cash"], 1608250 + amount)
        self.assertTrue(access.file_for(self.org).exists())

    def test_first_writers_do_not_overwrite_each_other(self):
        def post(i):
            return self.client.post(
                ROOT + "records",
                json=dict(
                    id=f"INV-N{i}",
                    kind="invoice",
                    issued=self.day,
                    due=self.day,
                    party="Frontier",
                    amount=i + 5,
                ),
            )

        with ThreadPoolExecutor(6) as pool:
            self.assertEqual([r.status_code for r in pool.map(post, range(6))], [201] * 6)
        data = self.client.get(DASH).json()
        self.assertEqual((len(data["records"]), data["profile"]["revision"]), (567, 6))

    def test_payout_and_reversal_invalidate_forecasts_and_dashboard(self):
        self.client.post(
            ROOT + "plans", json={"name": "sample", "assumptions": {}}
        ).raise_for_status()
        before = self.client.get(DASH)
        self.client.patch(
            "/api/payouts/po_605/review",
            json=dict(state="reviewed", note="verified", revision=0),
        ).raise_for_status()
        after = self.client.get(DASH, headers={"If-None-Match": before.headers["etag"]})
        invoice = next(r for r in after.json()["records"] if r["id"] == "INV-41")
        self.assertEqual(invoice["links"][0]["id"], "po_605")
        self.assertEqual(before.json()["profile"]["revision"], after.json()["profile"]["revision"])
        pay = ROOT + "records/INV-8280/"
        self.client.post(
            pay + "payments", json=dict(key="A", amount=200000, paid_on=self.day)
        ).raise_for_status()
        self.assertEqual(self.client.get(DASH).json()["cash"], 3046250)

        def forecast():
            return self.client.post(ROOT + "forecast", json={"delay": 7}).json()["case"]["lowest"][
                "cash"
            ]

        self.assertEqual(forecast(), 1808250)
        self.client.post(
            pay + "reverse",
            json=dict(token="A", key="R", reason="Correction", revision=2),
        ).raise_for_status()
        self.assertEqual(self.client.get(DASH).json()["cash"], 2846250)
        self.assertEqual(forecast(), 1608250)

    def test_version_survives_cross_process_mutations_and_rollback(self):
        a, b = Store(self.path), Store(self.path)
        tag = a.view_key()
        with self.assertRaises(RuntimeError), b.connection() as db:
            db.execute("UPDATE books SET opening=99 WHERE book='business'")
            raise RuntimeError
        self.assertEqual(tag, a.view_key())
        b.review("po_605", "reviewed", "checked", 0)
        self.assertNotEqual(tag, a.view_key())

    def test_day_and_forecast_inputs_are_part_of_cache_key(self):
        first = self.client.get(DASH)
        tomorrow = books.today() + timedelta(days=1)
        with patch("books.today", return_value=tomorrow):
            r = self.client.get(DASH, headers={"If-None-Match": first.headers["etag"]})
            self.assertEqual(r.json()["today"], tomorrow.isoformat())
        for delay, minimum in [(7, 1608250), (0, 1853250), (7, 1608250)]:
            r = self.client.post(ROOT + "forecast", json={"delay": delay})
            self.assertEqual(r.json()["case"]["lowest"]["cash"], minimum)

    def test_guest_limit_and_expiry(self):
        with patch.dict(os.environ, PAYOUT_DEMO_SESSIONS="1"), TestClient(app) as other:
            refusal = other.post("/api/access/demo")
            self.assertEqual(refusal.status_code, 429)
            self.assertIn("retry-after", refusal.headers)
            with access.catalog() as db:
                db.execute("UPDATE sessions SET expiry=0")
            self.assertEqual(self.client.get(DASH).status_code, 401)
            other.post("/api/access/demo").raise_for_status()
            self.assertNotEqual(other.get("/api/access/session").json()["org"], self.org)

    def test_private_installation_cannot_use_shared_guests(self):
        with patch.dict(
            os.environ, PAYOUT_DEMO_ONLY="0", PAYOUT_DEMO_REDIS_URL="redis://localhost"
        ):
            with self.assertRaises(RuntimeError):
                guest.prepare()

    def test_bounded_lru_oversize_and_expiration(self):
        cache = Views(budget=6, limit=2, ttl=4)
        with patch("performance.time.monotonic", return_value=1):
            for name in ("a", "b"):
                cache.put(name, Payload.build(b"123"))
            self.assertIsNotNone(cache.get("a"))
            cache.put("c", Payload.build(b"123"))
            cache.put("d", Payload.build(b"1234567"))
            self.assertIsNone(cache.get("b"))
            self.assertIsNone(cache.get("d"))
            self.assertEqual(cache.size, 6)
        with patch("performance.time.monotonic", return_value=6):
            self.assertIsNone(cache.get("a"))
            self.assertIsNone(cache.get("c"))
            self.assertEqual(cache.size, 0)


class Overload(IsolatedAsyncioTestCase):
    async def test_overload_health_and_recovery(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def endpoint(scope, receive, send):
            if scope["path"] != "/api/health":
                entered.set()
                await release.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        gate = Admission(endpoint, slots=1, waiting=0)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gate), base_url="http://testserver"
        ) as c:
            active = asyncio.create_task(c.get(DASH))
            await asyncio.wait_for(entered.wait(), 1)
            refused = await c.get(DASH)
            self.assertEqual(refused.status_code, 503)
            self.assertIn("retry-after", refused.headers)
            self.assertEqual((await c.get("/api/health")).status_code, 200)
            release.set()
            self.assertEqual((await active).status_code, 200)
            self.assertEqual((await c.get(DASH)).status_code, 200)

    async def test_one_guest_cannot_monopolize_assistant_or_leak_slots_on_cancel(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def endpoint(scope, receive, send):
            if not entered.is_set():
                entered.set()
                await release.wait()
            await Response("ok", headers={"Server-Timing": "app;dur=3"})(scope, receive, send)

        gate = Admission(endpoint, slots=4)
        a, b = {"cookie": "pl_session=one"}, {"cookie": "pl_session=two"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gate),
            base_url="http://testserver",
            timeout=1,
        ) as c:
            first = asyncio.create_task(c.post(ROOT + "ask", headers=a))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                busy = await c.post(ROOT + "recovery", headers=a)
                self.assertEqual(busy.status_code, 429)
                self.assertEqual(busy.headers["retry-after"], "1")
                other = await asyncio.wait_for(c.post(ROOT + "ask", headers=b), 1)
                self.assertEqual(other.status_code, 200)
                self.assertEqual((await c.get(DASH, headers=a)).status_code, 200)
                for result in (busy, other):
                    self.assertRegex(result.headers["x-request-id"], r"^[a-f0-9]{16}$")
                    self.assertIn("queue;dur=", result.headers["server-timing"])
                self.assertIn("app;dur=3", other.headers["server-timing"])
                self.assertNotEqual(busy.headers["x-request-id"], other.headers["x-request-id"])
            finally:
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
            self.assertEqual((await c.post(ROOT + "ask", headers=a)).status_code, 200)
            self.assertFalse(gate.local.clients)
            self.assertFalse(gate.local.computing)
            self.assertEqual(gate.local.count, 0)

    async def test_signin_burst_leaves_space_for_an_existing_guest(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def endpoint(scope, receive, send):
            if scope["path"] == "/api/access/demo":
                entered.set()
                await release.wait()
            await Response("ok")(scope, receive, send)

        gate = Admission(endpoint, slots=2, waiting=2)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gate), base_url="http://testserver"
        ) as c:
            jobs = [asyncio.create_task(c.post("/api/access/demo")) for _ in range(2)]
            try:
                await asyncio.wait_for(entered.wait(), 1)
                self.assertEqual((await asyncio.wait_for(c.get(DASH), 1)).status_code, 200)
                self.assertEqual((await c.post("/api/access/demo")).status_code, 503)
            finally:
                release.set()
                for res in await asyncio.gather(*jobs):
                    self.assertEqual(res.status_code, 200)
            self.assertEqual((await c.post("/api/access/demo")).status_code, 200)


class GuestBatch(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                PAYOUT_DEMO_ONLY="1",
                PAYOUT_DB=str(Path(folder) / "batch.db"),
                PAYOUT_DEMO_REDIS_URL="",
                PAYOUT_DEMO_SESSIONS="3",
            )
        )
        access.setup()
        self.reader = access.DemoCatalog()
        self.addAsyncCleanup(self.reader.close)

    async def test_batch_capacity_and_expiry(self):
        responses = [Response() for _ in range(5)]
        results = await asyncio.gather(
            *(self.reader.enroll(r) for r in responses), return_exceptions=True
        )
        self.assertEqual(sum(r is None for r in results), 3)
        self.assertEqual(
            sum(isinstance(r, HTTPException) and r.status_code == 429 for r in results),
            2,
        )
        for result, response in zip(results, responses):
            self.assertEqual("set-cookie" in response.headers, result is None)
        with access.catalog() as db:
            rows = list(db.execute("SELECT digest, org FROM sessions"))
            self.assertEqual(len({row["org"] for row in rows}), 3)
            digest = rows[0]["digest"]
            self.assertEqual(self.reader.lookup(digest)[0], rows[0]["org"])
            db.execute("UPDATE sessions SET expiry=0 WHERE digest=?", (digest,))
        self.assertIsNone(self.reader.lookup(digest))
        await self.reader.enroll(Response())

    async def test_failed_registration_never_issues_cookie_and_can_recover(self):
        for error in (sqlite3.OperationalError("disk"), OSError("disk")):
            responses = [Response() for _ in range(2)]
            with (
                self.assertLogs("access", level="WARNING"),
                patch.object(self.reader, "register", side_effect=error),
            ):
                results = await asyncio.wait_for(
                    asyncio.gather(
                        *(self.reader.enroll(r) for r in responses),
                        return_exceptions=True,
                    ),
                    2,
                )
            self.assertTrue(all(isinstance(e, guest.Unavailable) for e in results))
            self.assertFalse(any("set-cookie" in r.headers for r in responses))
        response = Response()
        await self.reader.enroll(response)
        self.assertIn("set-cookie", response.headers)
