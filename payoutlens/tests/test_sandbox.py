import os
from unittest import TestCase
from unittest.mock import patch

import httpx

import sandbox
from engine import analyze


class SandboxTests(TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            {
                "STRIPE_TEST_KEY": "sk_test_example",
                "QBO_REALM_ID": "555",
                "QBO_SANDBOX_TOKEN": "example",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.record = sandbox.SandboxRequest(
            name="Sandbox",
            payout_id="po_123",
            bank_cents=9700,
            qbo_documents=[{"kind": "Invoice", "id": "11"}, {"kind": "SalesReceipt", "id": "22"}],
        )
        self.note = "order_id=order1"
        self.live = False
        self.amount = 9700
        self.kind = "charge"

    def respond(self, request):
        self.assertEqual(request.method, "GET")
        if request.url.host == "api.stripe.com":
            self.assertEqual(request.headers["Authorization"], "Bearer sk_test_example")
            if request.url.path == "/v1/payouts/po_123":
                return httpx.Response(
                    200,
                    json={
                        "id": "po_123",
                        "livemode": self.live,
                        "currency": "usd",
                        "amount": self.amount,
                        "status": "paid",
                        "automatic": True,
                    },
                )
            self.assertEqual(request.url.path, "/v1/balance_transactions")
            self.assertEqual(request.url.params["payout"], "po_123")
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "type": self.kind,
                            "currency": "usd",
                            "amount": 10000,
                            "fee": 300,
                            "source": {
                                "object": "charge",
                                "paid": True,
                                "id": "ch_1",
                                "amount": 10000,
                                "currency": "usd",
                                "livemode": False,
                                "metadata": {"order_id": "order1"},
                            },
                        }
                    ],
                    "has_more": False,
                },
            )
        self.assertEqual(request.url.host, "sandbox-quickbooks.api.intuit.com")
        self.assertEqual(request.headers["Authorization"], "Bearer example")
        invoice = request.url.path.endswith("/invoice/11")
        kind = "Invoice" if invoice else "SalesReceipt"
        return httpx.Response(
            200,
            json={
                kind: {
                    "Id": "11" if invoice else "22",
                    "PrivateNote": self.note,
                    "CurrencyRef": {"value": "USD"},
                    "TotalAmt": 100.00,
                }
            },
        )

    def pull(self):
        return sandbox.pull(self.record, transport=httpx.MockTransport(self.respond))

    def test_sandbox_duplicate(self):
        self.assertEqual(analyze(self.pull())["possible_extra"], 10000)

    def test_unknown_order_is_not_guessed(self):
        self.note = "unrelated text"
        self.assertEqual(analyze(self.pull())["status"], "unknown")

    def test_live_or_incomplete_batch_refused(self):
        self.live = True
        with self.assertRaises(ValueError):
            self.pull()
        self.live = False
        self.amount = 9790
        with self.assertRaises(ValueError):
            self.pull()

    def test_refund_requires_separate_handling(self):
        self.kind = "refund"
        with self.assertRaises(ValueError):
            self.pull()

    def test_rejects_production_key(self):
        with patch.dict(os.environ, {"STRIPE_TEST_KEY": "sk_live_example"}):
            with self.assertRaises(sandbox.ProviderError):
                self.pull()
