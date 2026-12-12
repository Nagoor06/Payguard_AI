"""Exercise connected flows, numerical invariants, concurrent posting and data isolation."""

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws
from pydantic import ValidationError

import access
import book_backup
import books
import cloud
from app import app
from book_api import answer
from database import Conflict, Store


class FinanceTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ledger.db"
        env = patch.dict(
            os.environ,
            {
                "PAYOUT_DB": str(self.path),
                "PAYOUT_S3_BUCKET": "",
                "PAYOUT_S3_PREFIX": "lab",
                "PAYOUT_CHAT_MODEL": "",
                "PAYOUT_EMBED_MODEL": "",
                "AWS_DEFAULT_REGION": "us-east-1",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.path)
        access.setup()
        self.api = TestClient(app)
        self.assertEqual(
            self.api.post(
                "/api/access/setup", json={"username": "tester", "password": "testing-local-only"}
            ).status_code,
            201,
        )
        self.addCleanup(self.api.close)
        self.day = books.today().isoformat()
        self.request = dict(
            id="I-A", party="Test shop", issued=self.day, due=self.day, amount=10001, kind="invoice"
        )

    def load(self, scope="business"):
        return books.load(self.store, scope)

    def invoice(self, **kwargs):
        books.create_record(self.store, "business", books.Record(**(self.request | kwargs)))

    def pay(self, amount=5000, key="A"):
        return books.record_payment(
            self.store, "business", "I-A", books.Payment(key=key, amount=amount, paid_on=self.day)
        )

    def test_separate_demo_and_snapshot_math(self):
        data = self.load("demo")
        self.assertEqual(data["cash"], 2846250)
        self.assertEqual(len(data["records"]), 561)
        self.assertEqual(self.load()["records"], [])
        for n in [7, 30, 90, 180]:
            summary = books.summarize(data, n)
            self.assertEqual(len(summary["series"]), n)
            self.assertEqual(summary["series"][-1]["cash"], data["cash"])
            self.assertEqual(summary["totals"]["spend"], sum(summary["categories"].values()))
            self.assertEqual(summary["overdue"], 737000)
            for prev, cur in zip(summary["series"], summary["series"][1:]):
                self.assertEqual(cur["cash"], prev["cash"] + cur["income"] - cur["spend"])

    def test_size_alert_and_day_history(self):
        data = self.load("demo")
        r = {r["id"]: r for r in data["records"]}
        self.assertEqual(r["EXP-3460"]["unusual"]["samples"], 24)
        self.assertGreater(r["INV-8283"]["history_count"], 3)
        self.assertEqual(r["INV-8280"]["late"], 16)
        self.assertNotIn("unusual", r["BILL-500"])

    def test_scenario_is_read_only_and_recomputes_after_partial_receipt(self):
        data = self.load("demo")
        base = books.forecast(data, books.Scenario())
        stress = books.forecast(data, books.Scenario(delay=7))
        self.assertEqual(base["lowest"]["cash"], 1853250)
        self.assertIsNone(base["breach"])
        self.assertEqual(stress["lowest"]["cash"], 1608250)
        self.assertEqual(stress["series"][6]["date"], stress["breach"])
        self.assertEqual(stress["lowest"]["events"][0]["id"], "BILL-502")
        self.assertEqual(self.load("demo")["profile"]["revision"], 0)
        books.record_payment(
            self.store,
            "demo",
            "INV-8280",
            books.Payment(key="test", amount=200000, paid_on=self.day),
        )
        updated = books.forecast(self.load("demo"), books.Scenario(delay=7))
        self.assertEqual(updated["lowest"]["cash"], 1808250)
        self.assertEqual(updated["ending"], stress["ending"])
        self.assertIsNone(updated["breach"])

    def test_round_once_and_charge_once(self):
        self.invoice()
        plan = books.forecast(
            self.load(), books.Scenario(days=14, collection=50, extra=500, extra_day=4)
        )
        self.assertEqual(plan["ending"], 4501)
        self.assertEqual(plan["series"][1]["cash"], 5001)
        self.assertEqual(
            books.forecast(self.load(), books.Scenario(days=14, delay=15))["ending"], 0
        )
        with self.assertRaises(ValidationError):
            books.Scenario(days=14, extra_day=15)

    def test_payment_replay_across_restart_and_overpayment(self):
        self.invoice()
        self.assertTrue(self.pay())
        self.store = Store(self.path)
        self.assertFalse(self.pay())
        with self.assertRaises(Conflict):
            self.pay(5100)
        with self.assertRaises(Conflict):
            self.pay(5002, "B")
        self.assertEqual(self.load()["records"][0]["balance"], 5001)
        self.pay(5001, "C")
        self.assertEqual(self.load()["cash"], 10001)
        self.assertEqual(self.load()["records"][0]["status"], "paid")

    def test_concurrent_postings_serialize(self):
        self.invoice()

        def run(key):
            try:
                return self.pay(8000, key)
            except Conflict:
                return False

        with ThreadPoolExecutor(max_workers=2) as ex:
            self.assertEqual(sum(ex.map(run, ["p1", "p2"])), 1)
        self.assertEqual(self.load()["cash"], 8000)

    def test_vendor_duplicate_guard(self):
        self.invoice(kind="expense", paid=True, category="Travel")
        fields = dict(id="I-B", party="test SHOP ", kind="expense", category="Travel")
        with self.assertRaises(Conflict):
            self.invoice(**fields)
        self.invoice(**fields, accept_similar=True)
        self.assertEqual(self.load()["cash"], -10001)
        self.assertEqual(books.summarize(self.load(), 30)["open_bills"], 10001)

    def test_review_before_attachment_and_fee_once(self):
        p = books.Payment(key="a", amount=10000, payout="po_605", paid_on=self.day)
        with self.assertRaises(Conflict):
            books.record_payment(self.store, "demo", "INV-41", p)
        self.store.review("po_605", "reviewed", "Matched the invoice", 0)
        invoice = next(r for r in self.load("demo")["records"] if r["id"] == "INV-41")
        self.assertEqual(invoice["links"], [{"id": "po_605", "fee": 300}])
        self.invoice(id="INV-41", amount=10000)
        with self.assertRaises(Conflict):
            books.record_payment(self.store, "business", "INV-41", p)
        self.assertTrue(books.record_payment(self.store, "demo", "INV-41", p))
        self.assertFalse(books.record_payment(self.store, "demo", "INV-41", p))
        self.assertEqual(self.load("demo")["cash"], 2846250 + 9700)
        self.assertEqual(
            books.summarize(self.load("demo"), 30)["categories"]["Processing fees"], 300
        )

    def test_settings_revision(self):
        fields = dict(name="Shop", opening=4000, reserve=3000, revision=0)
        self.invoice()
        self.assertEqual(self.api.put("/api/books/business/settings", json=fields).status_code, 409)
        self.assertEqual(
            self.api.put(
                "/api/books/business/settings", json=fields | dict(revision=1)
            ).status_code,
            200,
        )
        self.assertEqual(self.load()["cash"], 4000)
        self.assertEqual(self.load("demo")["cash"], 2846250)

    def test_remember_plan_and_reset_scope(self):
        self.invoice()
        payload = {"name": "Late", "assumptions": {"delay": 7}}
        path = "/api/books/demo/plans"
        self.assertEqual(self.api.post(path, json=payload).status_code, 201)
        self.assertEqual(self.api.post(path, json=payload).status_code, 409)
        reset = dict(revision=1, confirmation="RESET DEMO")
        self.assertEqual(
            self.api.post("/api/books/business/reset-demo", json=reset).status_code, 400
        )
        self.assertEqual(self.api.post("/api/books/demo/reset-demo", json=reset).status_code, 200)
        self.assertEqual(self.api.post("/api/books/demo/reset-demo", json=reset).status_code, 409)
        self.assertFalse(self.load("demo")["plans"])
        self.assertEqual(len(self.load()["records"]), 1)

    def test_invalid_dates_amounts_and_scope(self):
        for values in [
            dict(issued="2024-02-30"),
            dict(amount=10.01),
            dict(amount=-1),
            dict(due="1990-01-01"),
            dict(category="Travel"),
            dict(id="../test"),
        ]:
            self.assertEqual(
                self.api.post(
                    "/api/books/business/records", json=self.request | values
                ).status_code,
                422,
            )
        self.assertEqual(self.api.get("/api/books/invalid/dashboard").status_code, 422)
        self.assertEqual(self.api.get("/api/books/demo/dashboard?days=123").status_code, 422)

    def test_api_round_trip(self):
        base = "/api/books/business"
        self.assertEqual(
            self.api.post(base + "/records", json=self.request | {"party": "=SUM(A1)"}).status_code,
            201,
        )
        payload = {"key": "one", "amount": 900, "paid_on": self.day}
        for expected in [True, False]:
            self.assertEqual(
                self.api.post(base + "/records/I-A/payments", json=payload).json(),
                {"created": expected},
            )
        self.assertEqual(self.api.get(base + "/dashboard").json()["cash"], 900)
        self.assertNotIn(",=SUM", self.api.get(base + "/export.csv?view=transactions").text)
        self.assertEqual(
            self.api.post(base + "/forecast", json={"days": 60}).json()["base"]["ending"], 10001
        )

    def test_assistant_facts_and_sources(self):
        for question, match in [
            ("What if customers pay 7 days late?", "16,082.50"),
            ("What is my cash balance?", "28,462.50"),
            ("Who owes me money?", "7,370.00"),
            ("Any unusual spending?", "11,439.00"),
        ]:
            doc = self.api.post("/api/books/demo/ask", json={"question": question}).json()
            self.assertIn(match, doc["text"])
            self.assertTrue(doc["sources"])
            self.assertIsNone(doc["draft"])
        self.assertFalse(answer(self.load(), "write a movie")["sources"])
        self.assertIn("60 days", answer(self.load(), "what if they pay 160 days late?")["text"])

    def test_unconfigured_and_demo_never_upload(self):
        self.assertEqual(self.api.post("/api/books/demo/snapshot").status_code, 400)
        self.assertEqual(self.api.post("/api/books/business/snapshot").status_code, 503)

    @mock_aws
    def test_s3_verified_recovery_and_no_overwrite(self):
        name = "payoutlens-finance-demo"
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=name)
        s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
        self.invoice()
        self.pay()
        self.invoice(id="B", kind="expense", category="Software", paid=True)
        books.save_plan(self.store, "business", "Late", books.Scenario(delay=9))
        with (
            patch.dict(os.environ, {"PAYOUT_S3_BUCKET": name}),
            patch("cloud.client", return_value=s3),
        ):
            key = self.api.post("/api/books/business/snapshot").json()["key"]
            self.assertEqual(book_backup.backup(self.store, s3)["key"], key)
            self.assertEqual(book_backup.catalog(s3), [key])
            self.assertEqual(cloud.catalog(s3), [])
            self.assertEqual(s3.head_object(Bucket=name, Key=key)["ServerSideEncryption"], "AES256")
            restored = Store(self.path.with_name("recovered.db"))
            book_backup.restore(restored, key, s3)
            self.assertEqual(books.load(restored, "business"), self.load())
            with self.assertRaises(Conflict):
                book_backup.restore(restored, key, s3)
            with self.assertRaises(ValueError):
                book_backup.restore(restored, "unknown", s3)
            s3.put_object(Bucket=name, Key=key, Body=b"bad snapshot")
            with self.assertRaises(ValueError):
                book_backup.restore(restored, key, s3)

    def test_late_model_chronological_check(self):
        doc = self.api.get("/api/books/demo/collection-risk").json()
        m = doc["metrics"]
        self.assertTrue(doc["available"])
        self.assertGreaterEqual(m["train"], 40)
        self.assertGreaterEqual(m["test"], 10)
        self.assertLess(m["brier"], m["baseline"])
        self.assertEqual(doc["scores"][0]["id"], "INV-8288")
        self.assertNotIn("INV-41", [s["id"] for s in doc["scores"]])
        self.assertFalse(self.api.get("/api/books/business/collection-risk").json()["available"])

    def test_later_outcome_cannot_change_historical_features(self):
        import collection_risk

        data = self.load("demo")

        def get():
            return {r["id"]: r["x"] for r in collection_risk.observations(data["records"])}

        before = get()
        latest = next(r for r in data["records"] if r["id"] == "INV-8279")
        latest["payments"][0]["paid_on"] = self.day
        self.assertEqual(before["INV-8283"], get()["INV-8283"])
        earliest = next(r for r in data["records"] if r["id"] == "INV-8100")
        self.assertNotIn(earliest["id"], before)

    def test_export_keeps_the_current_filter_and_numeric_outflows(self):
        import csv
        import io

        def lines(params):
            res = self.api.get("/api/books/demo/export.csv", params=params)
            self.assertEqual(res.status_code, 200)
            return list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))[1:]

        late = lines({"view": "invoice", "mode": "overdue"})
        self.assertEqual(len(late), 4)
        self.assertEqual(
            lines({"view": "invoice", "mode": "overdue", "q": "oakline"})[0][0], "INV-8280"
        )
        bills = lines({"view": "transactions", "category": "Software", "mode": "out"})
        self.assertTrue(bills)
        self.assertTrue(all(r[3] == "Software" and float(r[4]) < 0 for r in bills))
