"""Cross-feature safeguards for statement matching, assisted decisions and scheduled bills."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import boto3
from fastapi import HTTPException
from fastapi.testclient import TestClient
from moto import mock_aws
from pydantic import ValidationError

import access
import advisor
import bank
import book_backup
import books
import quality
import recurring
from app import app, reminder_pass
from database import Conflict, Store


class WorkflowTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "v5.db"
        env = patch.dict(
            os.environ,
            {
                "PAYOUT_DB": str(self.path),
                "PAYOUT_DEMO_ONLY": "0",
                "PAYOUT_S3_BUCKET": "",
                "PAYOUT_S3_PREFIX": "test",
                "PAYOUT_CHAT_MODEL": "",
                "PAYOUT_TOOL_MODEL": "",
                "PAYOUT_EMBED_MODEL": "",
                "RENDER": "",
                "RENDER_EXTERNAL_HOSTNAME": "",
                "PAYOUT_PUBLIC_HOST": "",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.path)
        access.setup()
        self.c = TestClient(app)
        self.addCleanup(self.c.close)
        self.user = {"username": "manager", "password": "example-secret-12"}
        self.c.post("/api/access/setup", json=self.user).raise_for_status()
        self.url = "/api/books/business/"
        self.sample = "/api/books/demo/"
        self.day = books.today().isoformat()
        self.rule = dict(
            id="sub1",
            party="Studio Broadband",
            category="Software",
            amount=8950,
            cadence="monthly",
            anchor=self.day,
        )

    def book(self):
        return books.load(self.store, "business")

    def invoice(self, id="I-1", party="Bayside", amount=30000):
        books.create_record(
            self.store,
            "business",
            books.Record(
                id=id, kind="invoice", issued=self.day, due=self.day, amount=amount, party=party
            ),
        )

    def pay(self, key="A", **kw):
        return books.record_payment(
            self.store,
            "business",
            "I-1",
            books.Payment(amount=5000, key=key, paid_on=self.day, **kw),
        )

    def upload(self, lines):
        return self.c.post(
            self.url + "bank/import",
            files={
                "file": (
                    "demo.csv",
                    ("bank_id,date,description,amount\n" + lines).encode(),
                    "text/csv",
                )
            },
        )

    def test_duplicate_requires_explicit_current_confirmation(self):
        self.invoice()
        self.assertTrue(self.pay())
        self.assertFalse(self.pay())
        with self.assertRaisesRegex(Conflict, "Possible duplicate"):
            self.pay("B")
        with self.assertRaisesRegex(Conflict, "changed"):
            self.pay("B", confirm_revision=1)
        self.assertTrue(self.pay("B", confirm_revision=2))
        self.assertFalse(self.pay("B", confirm_revision=2))
        self.assertIn("Confirmed separate", self.book()["activity"][0]["description"])
        self.assertEqual(self.book()["cash"], 10000)

    def test_concurrent_equal_partial_payments(self):
        self.invoice()

        def work(key):
            try:
                return self.pay(key)
            except Conflict:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(work, ["left", "right"])), 1)
        self.assertEqual(self.book()["cash"], 5000)

    def test_clarify_recurring_and_cash_direction(self):
        for prompt in (
            "Client pays me $500 tomorrow",
            "What if we receive $100 tomorrow?",
            "Pay $30 every week",
            "What if I pay $-500 on day 4?",
        ):
            with self.assertRaises(advisor.Clarify, msg=prompt):
                advisor.parse(prompt)
        self.assertTrue(all(x["passed"] for x in quality.evaluate()))

    def test_review_candidates_report_recent_behavior(self):
        result = advisor.recover(
            books.load(self.store, "demo"), advisor.Recovery(scenario=books.Scenario(delay=7))
        )
        candidate = result["options"][0]
        self.assertEqual(candidate["id"], "INV-8280")
        self.assertGreaterEqual(candidate["history_count"], 3)
        self.assertIsInstance(candidate["lag_days"], int)

    def test_example_links_do_not_increase_cash(self):
        prefix = self.sample + "bank"
        self.assertEqual(self.c.post(prefix + "/example").json()["added"], 5)
        self.assertEqual(self.c.post(prefix + "/example").json()["added"], 0)
        report = self.c.get(prefix).json()
        ids = [r["bank_id"] for r in report["rows"] if r["status"] == "suggested"]
        self.assertEqual(len(ids), 4)
        req = dict(ids=ids, revision=report["revision"])
        self.assertEqual(
            self.c.post(prefix + "/confirm", json=req | {"ids": ids + ["ST-005"]}).status_code, 409
        )
        self.assertEqual(self.c.get(prefix).json()["matched"], 0)
        self.assertEqual(self.c.post(prefix + "/confirm", json=req).json()["confirmed"], 4)
        self.assertEqual(self.c.post(prefix + "/confirm", json=req).status_code, 409)
        report = self.c.get(prefix).json()
        self.assertEqual(report["outstanding"], 1250)
        self.assertEqual(books.load(self.store, "demo")["cash"], 2846250)
        body = dict(
            approved=False,
            revision=report["revision"],
            id="FEE-1",
            party="Bank",
            category="Operations",
        )
        self.assertEqual(self.c.post(prefix + "/ST-005/expense", json=body).status_code, 409)
        body["approved"] = True
        self.c.post(prefix + "/ST-005/expense", json=body).raise_for_status()
        self.assertEqual(self.c.post(prefix + "/ST-005/expense", json=body).status_code, 409)
        report = self.c.get(prefix).json()
        self.assertEqual(
            (report["matched"], report["outstanding"], report["total"]), (5, 0, report["cleared"])
        )
        self.assertEqual(books.load(self.store, "demo")["cash"], 2845000)

    def test_assistant_bank_question_tracks_actual_review(self):
        q = dict(question="Which bank lines are unmatched?")
        reply = self.c.post(self.sample + "ask", json=q).json()
        self.assertEqual(reply["route"], "bank")
        self.assertEqual(reply["summary"]["count"], 0)
        self.c.post(self.sample + "bank/example").raise_for_status()
        reply = self.c.post(self.sample + "ask", json=q).json()
        self.assertEqual(reply["summary"]["unmatched"], 5)
        self.assertEqual(reply["summary"]["no_candidate"], 1)
        self.assertEqual(self.c.get(self.sample + "bank").json()["matched"], 0)

    def test_csv_reimports_conflicting_ids_and_csv_export(self):
        line = f"X,{self.day},=TEXT,100.10"
        self.assertEqual(self.upload(line).json()["added"], 1)
        self.assertEqual(self.upload(line).json()["reused"], 1)
        self.assertEqual(self.upload(f"Y,{self.day},Other,-10\n" + line + "0").status_code, 422)
        self.assertEqual(
            self.upload(f"Z,{self.day},Other,-10\n" + line.replace("100.10", "10.10")).status_code,
            409,
        )
        report = self.c.get(self.url + "bank/report.csv").text
        self.assertIn("'=TEXT", report)
        self.assertIn("100.10", report)
        self.assertEqual(len(self.c.get(self.url + "bank").json()["rows"]), 1)

    def test_invalid_statement_is_rejected(self):
        for raw in [
            b"",
            b"\xff",
            b"bank_id,date,description,amount\nA,2025-01-01,vendor,0",
            b"bad,headers",
            b"x" * (bank.LIMIT + 1),
        ]:
            with self.assertRaises(HTTPException):
                bank.parse(raw)
        for bad in ("-0.0001", "1e3", "NaN", "$100", "3,000.00"):
            self.assertEqual(self.upload(f"tx,{self.day},foo,{bad}").status_code, 422)

    def test_uncertain_matches_and_duplicate_reference(self):
        self.invoice()
        self.pay()
        self.upload(
            f"X,{self.day},I-1,50.00\nY,{self.day},I-1,50.00\nZ,{self.day},Cash,50.00"
        ).raise_for_status()
        target = self.url + "bank"
        body = self.c.get(target).json()
        self.assertEqual(next(x for x in body["rows"] if x["bank_id"] == "Z")["status"], "review")
        self.assertEqual(
            self.c.post(target + "/confirm", json={"revision": 3, "ids": ["X"]}).status_code, 409
        )
        self.c.post(target + "/X/link", json={"revision": 3, "token": "A"}).raise_for_status()
        self.assertEqual(
            self.c.post(target + "/Y/link", json={"revision": 4, "token": "A"}).status_code, 409
        )
        self.assertEqual(self.book()["cash"], 5000)

    def test_link_blocks_reversal_until_explicitly_unlinked(self):
        self.invoice()
        self.pay()
        self.upload(f"X,{self.day},I-1,50").raise_for_status()
        line = self.url + "bank/X"
        req = dict(token="A", revision=3)
        self.c.post(line + "/link", json=req).raise_for_status()
        self.assertFalse(self.c.post(line + "/link", json=req).json()["changed"])
        undo = self.url + "records/I-1/reverse"
        body = dict(token="A", key="fix", reason="Wrong payment", revision=4)
        self.assertEqual(self.c.post(undo, json=body).status_code, 409)
        self.c.post(line + "/unlink", json=dict(token="A", revision=4)).raise_for_status()
        self.c.post(undo, json=body | {"revision": 5}).raise_for_status()
        self.assertEqual(self.book()["cash"], 0)
        self.assertEqual(self.c.get(self.url + "bank").json()["rows"][0]["status"], "missing")
        self.assertTrue(self.pay("new"))

    def test_link_net_payout_and_enforce_date_and_sign(self):
        self.store.review("po_605", "reviewed", "Matches", 0)
        books.record_payment(
            self.store,
            "demo",
            "INV-41",
            books.Payment(key="p", amount=10000, payout="po_605", paid_on=self.day),
        )
        past = (books.today() - timedelta(days=4)).isoformat()
        lines = [
            bank.Line(bank_id=bid, amount=n, posted=d, description="po_605")
            for bid, n, d in [
                ("net", 9700, self.day),
                ("gross", 10000, self.day),
                ("sign", -9700, self.day),
                ("late", 9700, past),
            ]
        ]
        bank.insert(self.store, "demo", lines)
        req = bank.Choose(token="p", revision=2)
        for bid in ("sign", "gross", "late"):
            with self.assertRaises(Conflict):
                bank.resolve(self.store, "demo", bid, "link", req)
        self.assertTrue(bank.resolve(self.store, "demo", "net", "link", req)["changed"])
        self.assertEqual(books.load(self.store, "demo")["cash"], 2846250 + 9700)

    def test_feedback_is_private_per_actor_and_editable(self):
        data = self.c.post(self.url + "ask", json={"question": "What if I pay a $692 bill?"}).json()
        self.assertTrue(data["clarification"])
        ticket = "feedback/" + data["ticket"]
        self.c.put(self.url + ticket, json={"rating": "helpful"}).raise_for_status()
        self.c.put(self.url + ticket, json={"rating": "unclear"}).raise_for_status()
        self.assertEqual(
            self.c.put(self.sample + ticket, json={"rating": "unclear"}).status_code, 404
        )
        q = self.c.get(self.url + "quality").json()
        self.assertEqual(q["feedback"], dict(unclear=1))
        self.assertEqual(q["clarifications"], 1)
        with self.store.connection() as db:
            row = dict(db.execute("SELECT * FROM answers").fetchone())
            self.assertNotIn("692", str(row.get("topic")))
            self.assertNotIn("question", row)
            self.assertNotIn("text", row)
        self.assertEqual(self.book()["profile"]["revision"], 0)
        self.assertEqual(self.c.get(self.sample + "quality").json()["rated"], 0)

    def test_read_only_staff_cannot_write_or_change_others_feedback(self):
        ticket = self.c.post(self.url + "ask", json={"question": "Cash balance"}).json()["ticket"]
        staff = self.user | {"username": "viewer"}
        self.c.post("/api/access/team", json=staff | {"role": "viewer"}).raise_for_status()
        with TestClient(app) as viewer:
            viewer.post("/api/access/login", json=staff).raise_for_status()
            self.assertEqual(
                viewer.put(self.url + "feedback/" + ticket, json={"rating": "helpful"}).status_code,
                404,
            )
            for endpoint in (
                "bank/example",
                "bank/import",
                "bank/f/link",
                "recurring",
                "recurring/a",
            ):
                self.assertEqual(viewer.post(self.url + endpoint).status_code, 403)
            self.assertEqual(viewer.get(self.url + "bank").status_code, 200)
            viewer.post(self.url + "notices/read").raise_for_status()

    def test_end_of_month_and_leap_year(self):
        for year, day in [(2027, 28), (2028, 29)]:
            anchor = date(year, 1, 31)
            feb = recurring.advance(anchor, "monthly", anchor)
            self.assertEqual(feb, date(year, 2, day))
            self.assertEqual(recurring.advance(feb, "monthly", anchor), date(year, 3, 31))
            self.assertEqual(recurring.advance(feb, "weekly", anchor), feb + timedelta(days=7))

    def test_project_then_issue_one_bill_no_double_counting(self):
        a = self.c.post(self.url + "recurring", json=self.rule).json()
        self.assertTrue(a["created"])
        self.assertFalse(self.c.post(self.url + "recurring", json=self.rule).json()["created"])
        req = dict(action="issue", revision=1, due=self.day)
        before = books.forecast(self.book(), books.Scenario(days=14))
        self.assertEqual(before["ending"], -8950)
        self.assertEqual(self.book()["records"], [])
        target = self.url + "recurring/sub1"
        rid = self.c.post(target, json=req).json()["record"]
        self.assertEqual(self.c.post(target, json=req).status_code, 409)
        self.assertEqual(
            books.forecast(self.book(), books.Scenario(days=14))["ending"], before["ending"]
        )
        self.assertEqual(self.book()["records"][0]["id"], rid)
        self.assertEqual(self.book()["cash"], 0)
        self.assertEqual(self.c.get(self.url + "notices").json(), [])

    def test_advance_or_stop_does_not_create_a_payment(self):
        r = self.rule | dict(cadence="weekly")
        self.c.post(self.url + "recurring", json=r).raise_for_status()
        self.assertEqual(
            self.c.post(self.url + "recurring", json=r | dict(id="other")).status_code, 409
        )
        target = self.url + "recurring/sub1"
        self.c.post(target, json=dict(action="skip", revision=1, due=self.day)).raise_for_status()
        next_due = (books.today() + timedelta(days=7)).isoformat()
        self.assertEqual(self.book()["recurring"][0]["next_due"], next_due)
        self.c.post(target, json=dict(action="end", revision=2, due=next_due)).raise_for_status()
        self.assertEqual(self.book()["scheduled"], [])
        self.assertEqual(self.book()["cash"], 0)
        self.assertEqual(self.book()["records"], [])

    def test_worker_catches_up_once_and_honors_read_state(self):
        future = books.today() + timedelta(days=8)
        self.c.post(
            self.url + "recurring", json=self.rule | dict(anchor=future.isoformat())
        ).raise_for_status()
        self.assertEqual(self.c.get(self.url + "notices").json(), [])
        with patch("books.today", return_value=future - timedelta(days=7)):
            reminder_pass()
            reminder_pass()
            self.assertEqual(len(self.c.get(self.url + "notices").json()), 1)
            self.c.post(self.url + "notices/read").raise_for_status()
            reminder_pass()
            self.assertFalse(self.c.get(self.url + "notices").json()[0]["unread"])
            self.assertEqual(self.book()["profile"]["revision"], 1)

    def test_demo_privacy_and_reset(self):
        with (
            patch.dict(os.environ, {"PAYOUT_DEMO_ONLY": "1"}),
            TestClient(app) as x,
            TestClient(app) as y,
        ):
            for c in (x, y):
                c.post("/api/access/demo").raise_for_status()
            base = self.sample
            self.assertEqual(x.post(base + "bank/import").status_code, 403)
            x.post(base + "bank/example").raise_for_status()
            x.post(base + "recurring", json=self.rule).raise_for_status()
            x.post(base + "ask", json={"question": "Current cash?"}).raise_for_status()
            self.assertEqual(y.get(base + "bank").json()["rows"], [])
            self.assertEqual(y.get(base + "notices").json(), [])
            self.assertEqual(x.get(base + "quality").json()["answers"], 1)
            x.post(
                base + "reset-demo", json={"revision": 2, "confirmation": "RESET DEMO"}
            ).raise_for_status()
            self.assertEqual(x.get(base + "quality").json()["answers"], 0)
            self.assertEqual(x.get(base + "bank").json()["rows"], [])
            self.assertEqual(x.get(base + "notices").json(), [])
            self.assertEqual(x.get(base + "dashboard").json()["recurring"], [])

    @mock_aws
    def test_s3_preserves_statement_links_and_due_rules(self):
        self.c.post(self.url + "recurring", json=self.rule).raise_for_status()
        self.invoice()
        self.pay()
        self.upload(f"X,{self.day},I-1,50.00").raise_for_status()
        self.c.post(self.url + "bank/X/link", json=dict(revision=4, token="A")).raise_for_status()
        bucket = "payoutlens-example"
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket)
        s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
        recovered = Store(self.path.with_name("destination.db"))
        with patch.dict(os.environ, {"PAYOUT_S3_BUCKET": bucket}):
            key = book_backup.backup(self.store, s3)["key"]
            book_backup.restore(recovered, key, s3)
        self.assertEqual(bank.review(recovered, "business")["matched"], 1)
        self.assertEqual(self.book(), books.load(recovered, "business"))
        self.assertEqual(len(recurring.inbox(recovered, "business")), 1)
        doc = book_backup.capture(recovered).model_dump()
        doc["bank_rows"][0]["amount"] += 1
        with self.assertRaises(ValidationError):
            book_backup.Snapshot.model_validate(doc)
