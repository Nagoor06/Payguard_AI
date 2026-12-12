"""Strict single-payout interchange. CSV decimal USD amounts never pass through float."""

import csv
import io
import re
from collections import defaultdict
from decimal import Decimal

from engine import Submission

COLUMNS = ["type", "id", "order_id", "amount_usd", "fee_usd", "source", "invoice_id", "name"]
KINDS = {"receipt": "Sales receipt", "invoice": "Invoice", "payment": "Payment"}


def cents(amount):
    text = str(amount).strip()
    if not re.fullmatch(r"\d{1,10}(\.\d{1,2})?", text):
        raise ValueError("Enter a non-negative USD amount with up to two decimal places.")
    return int(Decimal(text) * 100)


def from_csv(raw: bytes):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if not reader.fieldnames or sorted(reader.fieldnames) != sorted(COLUMNS):
            raise ValueError("Use the eight exact column names in the CSV template.")
        bank, charges, entries = None, [], []
        for fields in reader:
            try:
                if None in fields or None in fields.values():
                    raise ValueError("Expected eight columns.")
                row = {k: v.strip() for k, v in fields.items()}
                kind = row["type"].lower()
                n = cents(row["amount_usd"])
                if not row["id"]:
                    raise ValueError("The ID is required.")
                if kind == "bank":
                    if bank is not None:
                        raise ValueError("Supply exactly one bank deposit per file.")
                    if row["fee_usd"] or row["order_id"] or row["invoice_id"] or row["source"]:
                        raise ValueError("A bank row takes only the payout ID, amount and name.")
                    bank = dict(
                        payout_id=row["id"],
                        name=row["name"] or row["id"],
                        bank_cents=n,
                        currency="USD",
                    )
                elif kind == "charge":
                    if row["invoice_id"] or row["source"] or row["name"]:
                        raise ValueError("Unexpected field in charge. See the template.")
                    if not row["order_id"] or not row["fee_usd"]:
                        raise ValueError(
                            "A charge requires an order ID and fee. Use 0 for a zero fee."
                        )
                    charges.append(
                        dict(
                            id=row["id"],
                            order=row["order_id"],
                            cents=n,
                            fee_cents=cents(row["fee_usd"]),
                        )
                    )
                elif kind in KINDS:
                    if row["fee_usd"] or row["name"]:
                        raise ValueError("Enter fees on charges and names on bank rows only.")
                    entries.append(
                        dict(
                            id=row["id"],
                            kind=KINDS[kind],
                            order=row["order_id"] or None,
                            source=row["source"],
                            cents=n,
                            invoice=row["invoice_id"] or None,
                        )
                    )
                else:
                    raise ValueError("Unknown type. Use bank, charge, receipt, invoice or payment.")
                if len(charges) > 5000 or len(entries) > 10000:
                    raise ValueError("Maximum 5,000 charges and 10,000 documents.")
            except ValueError as e:
                raise ValueError(f"CSV line {reader.line_num}. {e}") from e
    except UnicodeDecodeError as e:
        raise ValueError("Use UTF-8 encoded CSV.") from e
    except csv.Error as e:
        raise ValueError("Malformed CSV. Check delimiters and quotes.") from e
    if bank is None:
        raise ValueError("Include one bank row identifying the deposit.")
    return Submission.model_validate(dict(**bank, charges=charges, documents=entries))


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def report(model, result, meta, history):
    """One line per order, followed by unlinked documents and review history."""
    out = io.StringIO(newline="")
    writer = csv.writer(out)

    def row(*values):
        writer.writerow([safe_cell(v) for v in values])

    row("Payout ID", "Name", "Origin", "Finding", "Review", "Currency")
    row(
        model.payout_id, model.name, meta["origin"], result["status"], meta["state"], model.currency
    )
    row(
        "Gross cents",
        "Fees cents",
        "Expected cents",
        "Bank cents",
        "Bank difference cents",
        "Sales cents",
        "Sales difference cents",
        "Possible extra cents",
    )
    row(
        *(
            result[k]
            for k in (
                "gross",
                "fees",
                "net",
                "bank",
                "cash_difference",
                "sales",
                "sales_difference",
                "possible_extra",
            )
        )
    )
    row()
    row("Order", "Charge ID", "Charged cents", "Fee cents", "Document IDs", "Finding")
    lookup = defaultdict(list)
    for doc in model.documents:
        lookup[doc.order].append(doc.id)
    repeated = {g["order"] for g in result["repeated"]}
    missing, partial = set(result["missing"]), set(result["partial"])
    for item in model.charges:
        order = item.order
        finding = (
            "Possible duplicate"
            if order in repeated
            else "Missing sale"
            if order in missing
            else "Amount differs"
            if order in partial
            else "Matched"
        )
        row(order, item.id, item.cents, item.fee_cents, " | ".join(lookup.pop(order, [])), finding)
    for order, ids in lookup.items():
        row(order or "Unknown", "", "", "", " | ".join(ids), "Unlinked document")
    row()
    row("Document", "Order", "Source", "Type", "Amount cents", "Linked invoice")
    for doc in model.documents:
        row(doc.id, doc.order, doc.source, doc.kind, doc.cents, doc.invoice)
    row()
    row("Review history UTC", "Action", "Note")
    for event in history:
        row(event["at"], event["action"], event["note"])
    return out.getvalue().encode("utf-8-sig")
