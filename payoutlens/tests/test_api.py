import json
import os
import tempfile
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

import access
from app import app, connect
from engine import analyze, load_cases
from guidance import explain, retrieve

ROOT = Path(__file__).resolve().parents[1]
CSV = (ROOT / "examples/studio.csv").read_bytes()
CAFE = json.loads((ROOT / "examples/cafe.json").read_text("utf-8"))


class ServiceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        )
        self.addAsyncCleanup(self.client.aclose)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.result = analyze(load_cases()["double"])
        self.env = patch.dict(
            os.environ,
            {
                "PAYOUT_CHAT_MODEL": "",
                "PAYOUT_EMBED_MODEL": "",
                "PAYOUT_DB": str(Path(folder.name) / "test.db"),
                "PAYOUT_S3_BUCKET": "",
                "PAYOUT_S3_PREFIX": "test",
                "STRIPE_TEST_KEY": "",
                "QBO_SANDBOX_TOKEN": "",
                "QBO_REALM_ID": "",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(connect.cache_clear)

    async def asyncSetUp(self):
        access.setup()
        res = await self.client.post(
            "/api/access/setup", json={"username": "tester", "password": "testing-local-only"}
        )
        self.assertEqual(res.status_code, 201, res.text)

    async def test_health_and_local_docs(self):
        self.assertEqual((await self.client.get("/api/health")).json()["status"], "ok")
        self.assertIn("/swagger/swagger-ui-bundle.js", (await self.client.get("/docs")).text)
        self.assertIn("/api/import", (await self.client.get("/openapi.json")).json()["paths"])

    async def test_analyze_is_ephemeral(self):
        res = await self.client.post("/api/analyze", json=CAFE)
        self.assertEqual(res.json()["result"]["sales"], 20000)
        self.assertEqual((await self.client.get("/api/payouts/po_cafe_1")).status_code, 404)

    async def test_create_then_replay_and_conflict(self):
        first = await self.client.post("/api/payouts", json=CAFE)
        second = await self.client.post("/api/payouts", json=CAFE)
        changed = await self.client.post("/api/payouts", json=CAFE | {"bank_cents": 9074})
        self.assertEqual([r.status_code for r in (first, second, changed)], [201, 200, 409])
        self.assertFalse(second.json()["created"])
        self.assertEqual(len((await self.client.get("/api/payouts")).json()["items"]), 7)

    async def test_snapshot_and_preview_are_isolated(self):
        url = "/api/payouts/po_601"
        trial = await self.client.post(url + "/preview", json={"document_id": "SR-82"})
        self.assertEqual(trial.json()["result"]["sales"], 10000)
        self.assertEqual((await self.client.get(url)).json()["result"]["sales"], 20000)
        self.assertEqual((await self.client.delete(url)).status_code, 405)

    async def test_invalid_preview(self):
        r = await self.client.post("/api/payouts/po_602/preview", json={"document_id": "SR-81"})
        self.assertEqual(r.status_code, 422)

    async def test_csv_and_report(self):
        res = await self.client.post("/api/import", files={"file": ("shop.csv", CSV)})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["result"]["missing"], ["ORD-452"])
        url = "/api/payouts/po_studio_1/"
        self.assertEqual((await self.client.get(url + "original")).content, CSV)
        self.assertIn("Possible duplicate", (await self.client.get(url + "report.csv")).text)
        self.assertEqual((await self.client.get(url + "records.json")).json()["bank_cents"], 24250)

    async def test_valid_json_upload(self):
        raw = json.dumps(CAFE, indent=3).encode()
        result = await self.client.post("/api/import", files={"file": ("x.json", raw)})
        self.assertEqual(result.json()["meta"]["origin"], "json")
        self.assertEqual((await self.client.get("/api/payouts/po_cafe_1/original")).content, raw)

    async def test_bad_uploads_never_partially_commit(self):
        for name, raw, status in [
            ("a.txt", CSV, 415),
            ("a.json", b"no", 422),
            ("a.csv", CSV * 2, 422),
            ("a.csv", b"wrong,column", 422),
            ("a.csv", b"x" * (2097153), 413),
            ("a.csv", CSV.replace(b"3.75", b"3.755"), 422),
            ("a.csv", b"\xff\xff", 422),
        ]:
            r = await self.client.post("/api/import", files={"file": (name, raw)})
            self.assertEqual(r.status_code, status)
        self.assertEqual(len((await self.client.get("/api/payouts")).json()["items"]), 6)

    async def test_review_concurrency_and_restart(self):
        url = "/api/payouts/po_604"
        form = {"state": "follow_up", "note": "Check original order", "revision": 0}
        self.assertEqual((await self.client.patch(url + "/review", json=form)).status_code, 200)
        self.assertEqual((await self.client.patch(url + "/review", json=form)).status_code, 409)
        connect.cache_clear()
        body = (await self.client.get(url)).json()
        self.assertEqual(body["events"][0]["note"], form["note"])
        self.assertEqual(body["meta"]["revision"], 1)

    async def test_notes_are_safe_in_csv(self):
        url = "/api/payouts/po_604"
        await self.client.patch(
            url + "/review", json={"state": "reviewed", "note": "=1+1", "revision": 0}
        )
        self.assertIn("'=1+1", (await self.client.get(url + "/report.csv")).text)

    async def test_cross_origin_write_rejected(self):
        r = await self.client.post(
            "/api/payouts", json=CAFE, headers={"origin": "https://example.org"}
        )
        self.assertEqual(r.status_code, 403)

    async def test_no_aws_or_sandbox_credentials_needed(self):
        self.assertFalse((await self.client.get("/api/storage")).json()["configured"])
        self.assertEqual((await self.client.post("/api/storage/sync")).status_code, 503)
        data = {
            "name": "test",
            "payout_id": "po_test",
            "bank_cents": 10,
            "qbo_documents": [{"kind": "Invoice", "id": "1"}],
        }
        self.assertEqual((await self.client.post("/api/sandbox", json=data)).status_code, 503)

    async def test_question_about_bank_totals(self):
        r = (
            await self.client.post(
                "/api/payouts/po_601/ask", json={"question": "Why does my bank deposit match?"}
            )
        ).json()
        self.assertIn("$97.00", r["answer"])
        self.assertTrue(r["sources"])

    async def test_question_limits(self):
        for q in ["", "  ", "x" * 321]:
            r = await self.client.post("/api/payouts/po_601/ask", json={"question": q})
            self.assertEqual(r.status_code, 422)

    async def test_no_help_for_unrelated_questions(self):
        a = explain(self.result, "Who won Wimbledon?")
        self.assertEqual(a["sources"], [])
        self.assertIsNone(a["answer"])

    @patch("guidance.local_post")
    async def test_cited_draft_stub(self, post):
        os.environ["PAYOUT_CHAT_MODEL"] = "test-model"
        content = {"explanation": "Both imports could describe the same sale.", "citations": ["D1"]}
        post.return_value = {"message": {"content": json.dumps(content)}}
        ans = explain(self.result, "Was a sale recorded twice?")
        self.assertEqual(ans["draft"], content)
        self.assertIn("SR-81", post.call_args.args[1]["messages"][1]["content"])

    @patch("guidance.local_post")
    async def test_bad_drafts_discarded(self, post):
        os.environ["PAYOUT_CHAT_MODEL"] = "test-model"
        for msg, ref in [
            ("Delete one receipt.", "D1"),
            ("This was $500.", "D1"),
            ("A sale may appear twice.", "D999"),
        ]:
            post.return_value = {
                "message": {"content": json.dumps({"explanation": msg, "citations": [ref]})}
            }
            ans = explain(self.result, "Was a sale recorded twice?")
            self.assertIsNone(ans["draft"])
            self.assertTrue(ans["sources"])

    @patch("guidance.local_post", side_effect=httpx.ConnectError("Offline"))
    async def test_model_unavailable(self, post):
        os.environ.update(PAYOUT_CHAT_MODEL="test-model", PAYOUT_EMBED_MODEL="test-embed")
        ans = explain(self.result, "Sale twice?")
        self.assertEqual(ans["retrieval"], "TF-IDF fallback")
        self.assertIsNone(ans["draft"])
        self.assertEqual(ans["sources"][0]["id"], "D1")

    @patch("guidance.local_post")
    async def test_embedding_stub_builds_and_queries_vector_table(self, post):
        os.environ["PAYOUT_EMBED_MODEL"] = "stub-vectors"
        post.side_effect = [
            {"embeddings": [[1.0, 0.0]] + [[0.0, 1.0]] * 10},
            {"embeddings": [[1.0, 0.0]]},
        ]
        docs, mode = retrieve("demo phrase")
        self.assertEqual(mode, "Ollama embeddings")
        self.assertEqual([doc["id"] for doc in docs], ["D1"])
        self.assertEqual(post.call_args.args[0], "embed")
