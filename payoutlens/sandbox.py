"""Opt-in, read-only Stripe test and QuickBooks sandbox adapters.

No credentials are accepted from an HTTP request or placed in a payout.
The bank deposit remains a separate user-supplied observation.
"""

import json
import os
import re
from decimal import Decimal
from typing import Literal

import httpx
from pydantic import Field

from engine import Cents, Strict, Submission
from transfers import cents


class Reference(Strict):
    kind: Literal["Invoice", "SalesReceipt"]
    id: str = Field(pattern=r"^[0-9]{1,32}$")


class SandboxRequest(Strict):
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")
    payout_id: str = Field(pattern=r"^po_[A-Za-z0-9_]{1,61}$")
    bank_cents: Cents
    qbo_documents: list[Reference] = Field(min_length=1, max_length=30)


class ProviderError(Exception):
    pass


def configured():
    return bool(
        os.getenv("STRIPE_TEST_KEY", "").startswith(("sk_test_", "rk_test_"))
        and re.fullmatch(r"[0-9]{1,40}", os.getenv("QBO_REALM_ID", ""))
        and os.getenv("QBO_SANDBOX_TOKEN", "").strip()
    )


def read(client, url, token, label, params=None):
    try:
        response = client.get(
            url,
            headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
            params=params,
        )
        response.raise_for_status()
        return json.loads(response.content, parse_float=Decimal)
    except httpx.HTTPStatusError as exc:
        raise ProviderError(
            f"{label} returned HTTP {exc.response.status_code}. Check sandbox access and IDs."
        ) from None
    except (httpx.RequestError, ValueError, UnicodeError):
        raise ProviderError(f"Could not read {label}. Check connectivity and retry.") from None


def _charges(client, payout_id):
    key = os.environ["STRIPE_TEST_KEY"]
    root = "https://api.stripe.com/v1/"
    payout = read(client, root + "payouts/" + payout_id, key, "Stripe")
    if not (
        payout["id"] == payout_id
        and payout["livemode"] is False
        and payout["automatic"] is True
        and payout["currency"] == "usd"
        and payout["status"] == "paid"
        and type(payout["amount"]) is int
    ):
        raise ValueError("Choose a paid automatic USD payout from Stripe test mode.")
    params = {"payout": payout_id, "limit": 100, "expand[]": "data.source"}
    charges = []
    for _ in range(50):
        page = read(client, root + "balance_transactions", key, "Stripe", params)
        for row in page["data"]:
            if row["type"] not in ("charge", "payment") or row["currency"] != "usd":
                raise ValueError("This payout contains unsupported adjustments or non-USD items.")
            charge = row["source"]
            if (
                not isinstance(charge, dict)
                or charge.get("object") != "charge"
                or charge.get("livemode") is not False
                or charge.get("currency") != "usd"
                or charge.get("amount") != row["amount"]
                or not charge.get("paid")
                or charge.get("amount_refunded", 0)
                or charge.get("disputed")
            ):
                raise ValueError("Use settled, full, undisputed USD charges with no refunds.")
            order = charge.get("metadata", {}).get("order_id")
            if not order:
                raise ValueError("A Stripe test charge is missing metadata.order_id.")
            charges.append(
                dict(id=charge["id"], order=order, cents=row["amount"], fee_cents=row["fee"])
            )
        if page["has_more"] is False:
            break
        if not page["data"]:
            raise ValueError("Incomplete payout page.")
        params["starting_after"] = page["data"][-1]["id"]
    else:
        raise ValueError("The payout exceeds the supported page limit.")
    if not charges or sum(c["cents"] - c["fee_cents"] for c in charges) != payout["amount"]:
        raise ValueError(
            "Stripe components do not explain the full payout. Wait for reconciliation or inspect the batch."
        )
    return charges


def _documents(client, refs):
    token = os.environ["QBO_SANDBOX_TOKEN"]
    realm = os.environ["QBO_REALM_ID"]
    root = f"https://sandbox-quickbooks.api.intuit.com/v3/company/{realm}/"
    docs = []
    for ref in refs:
        raw = read(client, root + ref.kind.lower() + "/" + ref.id, token, "QuickBooks sandbox")[
            ref.kind
        ]
        if raw["Id"] != ref.id or raw.get("CurrencyRef", {}).get("value") != "USD":
            raise ValueError(
                "QuickBooks must return the selected document with an explicit USD currency."
            )
        if (
            raw.get("TxnTaxDetail", {}).get("TotalTax", 0)
            or raw.get("HomeTotalAmt", raw["TotalAmt"]) != raw["TotalAmt"]
        ):
            raise ValueError("Tax and currency conversions are outside this importer's scope.")
        # The marker is our explicit merchant mapping convention, never a fuzzy amount join.
        markers = re.findall(
            r"(?:^|\s)order_id=([A-Za-z0-9_-]+)(?=\s|$)", raw.get("PrivateNote", "")
        )
        order = markers[0] if len(markers) == 1 else None
        invoice = ref.kind == "Invoice"
        docs.append(
            dict(
                id=("INV-" if invoice else "SR-") + ref.id,
                order=order,
                source="QuickBooks sandbox",
                cents=cents(raw["TotalAmt"]),
                kind="Invoice" if invoice else "Sales receipt",
            )
        )
    return docs


def pull(request: SandboxRequest, transport=None):
    if not configured():
        raise ProviderError("Set all three test credentials in the server environment first.")
    with httpx.Client(
        timeout=15, follow_redirects=False, trust_env=False, transport=transport
    ) as client:
        try:
            charges = _charges(client, request.payout_id)
            documents = _documents(client, request.qbo_documents)
        except (KeyError, TypeError, AttributeError, IndexError):
            raise ProviderError("Unexpected sandbox data. No records were saved.") from None
    return Submission(
        name=request.name,
        payout_id=request.payout_id,
        currency="USD",
        bank_cents=request.bank_cents,
        charges=charges,
        documents=documents,
    )
