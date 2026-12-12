"""Check business boundaries, corrections, structured tool inputs and reversible simulations."""

import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws

import access
import advisor
import book_backup
import books
import cloud
import receipts
from app import app
from book_api import answer
from database import Store


class IsolationTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "practice.db"
        env = patch.dict(
            os.environ,
            {
                "PAYOUT_DEMO_ONLY": "0",
                "PAYOUT_DB": str(self.path),
                "RENDER_EXTERNAL_HOSTNAME": "",
                "PAYOUT_PUBLIC_HOST": "",
                "RENDER": "",
                "PAYOUT_TOOL_MODEL": "",
                "PAYOUT_CHAT_MODEL": "",
                "PAYOUT_EMBED_MODEL": "",
                "PAYOUT_S3_BUCKET": "",
                "PAYOUT_S3_PREFIX": "demo",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.creds = {"username": "owner", "password": "mock-passphrase"}
        self.day = books.today().isoformat()
        self.entry = dict(
            id="SHOP-1", kind="invoice", amount=5000, party="Cherry", issued=self.day, due=self.day
        )
        self.path1 = "/api/books/business/"
        self.pl = "/api/books/demo/"

    def start(self):
        access.setup()
        client = TestClient(app)
        self.addCleanup(client.close)
        self.assertEqual(client.post("/api/access/setup", json=self.creds).status_code, 201)
        return client

    def test_visitors_and_private_mode(self):
        with (
            patch.dict(
                os.environ, {"PAYOUT_DEMO_ONLY": "1", "PAYOUT_S3_BUCKET": "ignored-for-demo"}
            ),
            TestClient(app) as one,
            TestClient(app) as two,
        ):
            self.assertEqual(one.get(self.pl + "dashboard").status_code, 401)
            self.assertEqual(one.post("/api/access/setup", json=self.creds).status_code, 403)
            for c in (one, two):
                self.assertEqual(c.post("/api/access/demo").status_code, 200)
                for path in [
                    "/api/import",
                    "/api/sandbox",
                    "/api/payouts",
                    "/api/storage/sync",
                    self.pl + "receipts/scan",
                    self.pl + "snapshot",
                ]:
                    self.assertEqual(c.post(path).status_code, 403)
                self.assertEqual(c.get(self.path1 + "dashboard").status_code, 403)
            self.assertFalse(cloud.destination())
            self.assertNotEqual(
                one.get("/api/access/session").json()["org"],
                two.get("/api/access/session").json()["org"],
            )
            self.assertEqual(one.post(self.pl + "records", json=self.entry).status_code, 201)
            for c, n in [(one, 562), (two, 561)]:
                self.assertEqual(len(c.get(self.pl + "dashboard").json()["records"]), n)
            user = one.get("/api/access/session").json()["org"]
            file = access.file_for(user)
            self.assertTrue(file.exists())
            one.post("/api/access/logout")
            self.assertFalse(file.exists())
            self.assertEqual(one.get(self.pl + "dashboard").status_code, 401)

    def test_secure_cookie_and_origin(self):
        with (
            patch.dict(os.environ, {"PAYOUT_DEMO_ONLY": "1", "PAYOUT_PUBLIC_HOST": "testserver"}),
            TestClient(app, base_url="https://testserver") as client,
        ):
            self.assertEqual(
                client.post(
                    "/api/access/demo", headers={"origin": "https://elsewhere.invalid"}
                ).status_code,
                403,
            )
            res = client.post("/api/access/demo", headers={"origin": "https://testserver"})
            for flag in ["Secure", "HttpOnly", "SameSite=strict", "Max-Age=3600"]:
                self.assertIn(flag, res.headers["set-cookie"])
            self.assertEqual(client.get(self.pl + "dashboard").status_code, 200)

    def test_staff_revocation_password_and_roles(self):
        owner = self.start()
        self.assertEqual(owner.post("/api/access/setup", json=self.creds).status_code, 409)
        with access.catalog() as cat:
            self.assertTrue(
                cat.execute("SELECT password FROM users").fetchone()[0].startswith("$argon2id$")
            )
        for role in ["viewer", "bookkeeper"]:
            staff = self.creds | dict(username=role)
            self.assertEqual(
                owner.post("/api/access/team", json=staff | dict(role=role)).status_code, 201
            )
            with TestClient(app) as user:
                self.assertEqual(
                    user.post(
                        "/api/access/login", json=staff | dict(password="incorrect-pass")
                    ).status_code,
                    401,
                )
                self.assertEqual(user.post("/api/access/login", json=staff).status_code, 200)
                self.assertEqual(
                    user.post("/api/access/switch", json=dict(id="home")).status_code, 403
                )
                self.assertEqual(
                    user.post(self.path1 + "records", json=self.entry).status_code,
                    403 if role == "viewer" else 201,
                )
                self.assertEqual(user.post(self.path1 + "forecast", json={}).status_code, 200)
                self.assertEqual(user.post(self.path1 + "records/SHOP-1/reverse").status_code, 403)
                self.assertEqual(owner.delete("/api/access/team/" + role).status_code, 200)
                self.assertEqual(user.get(self.path1 + "dashboard").status_code, 401)

    def test_business_switch_blocks_stale_tabs(self):
        client = self.start()
        self.assertEqual(client.post(self.path1 + "records", json=self.entry).status_code, 201)
        new = client.post("/api/access/companies", json=dict(title="Orchard")).json()["id"]
        client.post("/api/access/switch", json=dict(id=new)).raise_for_status()
        self.assertEqual(
            client.post(
                self.path1 + "records", headers={"X-PL-Company": "home"}, json=self.entry
            ).status_code,
            409,
        )
        self.assertEqual(client.get(self.path1 + "dashboard").json()["records"], [])
        client.post("/api/access/switch", json=dict(id="home")).raise_for_status()
        self.assertEqual(len(client.get(self.path1 + "dashboard").json()["records"]), 1)
        with patch.dict(os.environ, {"PAYOUT_S3_BUCKET": "example"}):
            token = access.current.set(new)
            try:
                self.assertEqual(cloud.destination(), "example/demo/companies/" + new)
            finally:
                access.current.reset(token)
            self.assertEqual(cloud.destination(), "example/demo")

    def test_forecast_assumptions_from_question(self):
        data = books.load(Store(self.path), "demo")
        for q, low in [
            ("What if I collect 80% of invoices?", 1804250),
            ("What if customers pay seven days late?", 1608250),
            ("What if payments are 7 days late and I pay a $500 bill on day 4?", 1558250),
        ]:
            result = answer(data, q, use_model=False)
            self.assertEqual(result["lowest"], low)
            self.assertEqual(result["tool"]["name"], "forecast_cash")
            self.assertIn("collection=", result["route"])
        for q in [
            "What if I pay an extra $500 bill?",
            "What if payments are 65 days late?",
            "What if I collect 120%?",
            "What if rent is 7 days late?",
            "What if I pay 80% of bills?",
            "What if customers pay $200 tomorrow?",
        ]:
            self.assertTrue(answer(data, q, use_model=False).get("clarification"), q)

    def test_tool_response_is_validated(self):
        with patch.dict(os.environ, {"PAYOUT_TOOL_MODEL": "test"}):
            for name, args, valid in [
                ("forecast_cash", dict(collection=80), True),
                ("forecast_cash", dict(delay=7), False),
                ("send_invoice", dict(collection=80), False),
                ("forecast_cash", dict(collection=80, unknown="value"), False),
            ]:
                raw = {"message": {"tool_calls": [{"function": {"name": name, "arguments": args}}]}}
                with patch("advisor.local_post", return_value=raw):
                    s, mode = advisor.validated_call("Collect 80% of invoices")
                    self.assertEqual(s, books.Scenario(collection=80))
                    self.assertEqual("verified" in mode, valid)
            with patch("advisor.local_post", side_effect=TimeoutError):
                self.assertEqual(advisor.validated_call("Collect 80%")[0].collection, 80)

    def test_recovery_does_not_count_payment_twice(self):
        c = self.start()
        for amount, gap in [(191749, 1), (191750, 0), (200000, 0)]:
            res = c.post(
                self.pl + "recovery",
                json=dict(scenario=dict(delay=7), invoice="INV-8280", amount=amount, revision=0),
            ).json()
            self.assertEqual(res["minimum"], 191750)
            self.assertEqual(res["remaining_gap"], gap)
            self.assertEqual(res["original"]["ending"], res["simulation"]["ending"])
        self.assertEqual(
            c.post(
                self.pl + "recovery", json=dict(scenario={}, invoice="INV-8280", amount=385001)
            ).status_code,
            422,
        )
        self.assertEqual(
            c.post(self.pl + "recovery", json=dict(scenario={}, revision=2)).status_code, 409
        )
        self.assertEqual(c.get(self.pl + "dashboard").json()["cash"], 2846250)

    def test_correct_and_reapply_linked_receipt(self):
        c = self.start()
        store = Store(self.path)
        store.review("po_605", "reviewed", "Verified", 0)
        base = self.pl + "records/INV-41/"
        receipt = dict(key="receipt", amount=10000, payout="po_605", paid_on=self.day)
        c.post(base + "payments", json=receipt).raise_for_status()
        reason = dict(token="receipt", key="corr", reason="Wrong source", revision=1)
        self.assertEqual(c.post(base + "reverse", json=reason | dict(revision=2)).status_code, 409)
        for created in [True, False]:
            self.assertEqual(c.post(base + "reverse", json=reason).json(), dict(created=created))
        self.assertEqual(c.post(base + "reverse", json=reason | dict(key="other")).status_code, 409)
        data = books.load(store, "demo")
        self.assertEqual(data["cash"], 2846250)
        inv = next(r for r in data["records"] if r["id"] == "INV-41")
        self.assertEqual(inv["reversed"][0]["correction"]["username"], "owner")
        self.assertEqual(inv["balance"], 10000)
        c.post(base + "payments", json=receipt | dict(key="fixed")).raise_for_status()
        self.assertEqual(books.load(store, "demo")["cash"], 2846250 + 9700)

    def test_v3_migration_preserves_payments(self):
        with sqlite3.connect(self.path) as db:
            db.executescript(
                books.DDL.partition("CREATE TABLE IF NOT EXISTS corrections")[0].replace(
                    "PRIMARY KEY(book,token),", "PRIMARY KEY(book,token), UNIQUE(book,payout),"
                )
            )
            db.execute("INSERT INTO books VALUES('business','Orchard',1000,0,0)")
            db.execute(
                "INSERT INTO records VALUES('business','INV','invoice','Kite','',?,?,5000,NULL)",
                (self.day, self.day),
            )
            db.execute(
                "INSERT INTO payments VALUES('business','pay','INV',?,1500,NULL,0)", (self.day,)
            )
        for _ in range(2):
            data = books.load(Store(self.path), "business")
            self.assertEqual(data["cash"], 2500)
            self.assertEqual(data["records"][0]["balance"], 3500)

    @skipUnless(shutil.which("tesseract"), "Requires Tesseract with English data")
    def test_real_sample_scan_and_invalid_image(self):
        c = self.start()
        root = self.path1 + "receipts/"
        sample = receipts.sample(self.day)
        rec = c.post(root + "scan", files=dict(file=("raw.png", sample, "image/png"))).json()
        self.assertEqual(
            (rec["issued"], rec["amount"], rec["category"]), (self.day, 4250, "Supplies")
        )
        self.assertEqual(
            c.post(
                root + "scan", files=dict(file=("bad.png", b"not an image", "image/png"))
            ).status_code,
            422,
        )
        self.assertEqual(c.get(self.path1 + "dashboard").json()["records"], [])

    @mock_aws
    def test_approved_receipt_correction_and_verified_restore(self):
        c = self.start()
        root = self.path1 + "receipts/"
        entry = self.entry | dict(kind="expense", category="Supplies", amount=4250, paid=True)
        fields = {"record": json.dumps(entry), "example": "true", "approved": "false"}
        self.assertEqual(c.post(root + "save", data=fields).status_code, 422)
        fields["approved"] = "true"
        self.assertEqual(c.post(root + "save", data=fields).status_code, 201)
        fields["record"] = json.dumps(entry | dict(id="duplicate", accept_similar=True))
        self.assertEqual(c.post(root + "save", data=fields).status_code, 409)
        photo = c.get(root + "SHOP-1/image").content
        self.assertTrue(photo.startswith(b"\xff\xd8"))
        c.post(
            self.path1 + "records/SHOP-1/reverse",
            json=dict(
                key="undo", token="initial:SHOP-1", reason="Incorrectly marked paid", revision=1
            ),
        ).raise_for_status()
        self.assertEqual(c.get(self.path1 + "dashboard").json()["cash"], 0)
        name = "demo-receipts"
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=name)
        s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
        original = Store(self.path)
        with patch.dict(os.environ, {"PAYOUT_S3_BUCKET": name}):
            key = book_backup.backup(original, s3)["key"]
            recovered = Store(self.path.with_name("restored.db"))
            book_backup.restore(recovered, key, s3)
            doc = book_backup.capture(recovered)
            self.assertEqual(doc, book_backup.capture(original))
            self.assertEqual(doc.evidence[0].content(), photo)
            self.assertEqual(doc.corrections[0].username, "owner")
