"""Exact, read-only checks for a one-merchant USD payout."""

import json
from collections import defaultdict
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DATA = Path(__file__).parent / "data"
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
Cents = Annotated[int, Field(gt=0, le=10**11)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Charge(Strict):
    id: Key
    order: Key
    cents: Cents
    fee_cents: Annotated[int, Field(ge=0)]


class Document(Strict):
    id: Key
    order: Key | None
    source: str = Field(min_length=1, max_length=70, pattern=r"\S")
    cents: Cents
    kind: Literal["Sales receipt", "Invoice", "Payment"]
    invoice: Key | None = None


class Submission(Strict):
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")
    payout_id: Key
    currency: Literal["USD"]
    bank_cents: Cents
    charges: list[Charge] = Field(min_length=1, max_length=5000)
    documents: list[Document] = Field(max_length=10000)

    @model_validator(mode="after")
    def scope(self):
        if len({c.id for c in self.charges}) != len(self.charges):
            raise ValueError("Repeated processor event. Deduplicate the import first.")
        if len({c.order for c in self.charges}) != len(self.charges):
            raise ValueError("Only one full charge per order is supported.")
        if any(c.fee_cents >= c.cents for c in self.charges):
            raise ValueError("Expected a positive net amount for each charge.")
        docs = {d.id: d for d in self.documents}
        if len(docs) != len(self.documents):
            raise ValueError("Repeated document ID. Check the source export.")
        linked = set()
        for d in self.documents:
            if d.kind == "Payment":
                inv = docs.get(d.invoice)
                if (
                    not inv
                    or inv.kind != "Invoice"
                    or not d.order
                    or d.order != inv.order
                    or d.cents != inv.cents
                    or d.invoice in linked
                ):
                    raise ValueError("Expected one full payment per linked invoice.")
                linked.add(d.invoice)
            elif d.invoice is not None:
                raise ValueError("Only payments can link to invoices in this schema.")
        return self


class Case(Submission):
    """Internal alias for a bundled example."""

    id: Key


def load_cases():
    cases = [Case.model_validate(x) for x in json.loads((DATA / "cases.json").read_text("utf-8"))]
    by_id = {c.id: c for c in cases}
    if len(by_id) != len(cases):
        raise ValueError("Case IDs must be unique.")
    return by_id


def usd(n):
    sign = "-" if n < 0 else ""
    dollars, cents = divmod(abs(n), 100)
    return f"{sign}${dollars:,}.{cents:02d}"


def analyze(case: Submission) -> dict:
    """Check cash and sale identity independently. All amounts are integer USD cents."""
    gross = sum(c.cents for c in case.charges)
    fees = sum(c.fee_cents for c in case.charges)
    net = gross - fees
    bank_delta = case.bank_cents - net
    sales = [d for d in case.documents if d.kind != "Payment"]
    booked = sum(d.cents for d in sales)
    by_order = defaultdict(list)
    for doc in sales:
        by_order[doc.order].append(doc)

    orders = {c.order for c in case.charges}
    unlinked = [d.id for d in sales if d.order not in orders]
    repeated, missing, partial = [], [], []
    for c in case.charges:
        docs = by_order[c.order]
        if not docs:
            missing.append(c.order)
        elif any(d.cents != c.cents for d in docs):
            partial.append(c.order)
        elif len(docs) > 1:
            repeated.append(
                dict(
                    order=c.order,
                    docs=[d.id for d in docs],
                    possible_cents=c.cents * (len(docs) - 1),
                )
            )

    notes = []
    for group in repeated:
        names = " and ".join(group["docs"])
        notes.append(
            f"{names} refer to {group['order']}. The processor shows one charge for that order."
        )
    if missing:
        notes.append(f"No sale links to {', '.join(missing)} in this export.")
    if unlinked:
        notes.append(
            "No matching order reference for "
            + ", ".join(unlinked)
            + ". An equal amount alone cannot identify a sale."
        )
    if partial:
        notes.append(
            f"The amounts for {', '.join(partial)} differ. Check for split sales or an incomplete export."
        )
    if bank_delta:
        direction = "below" if bank_delta < 0 else "above"
        notes.append(
            f"The bank deposit is {usd(abs(bank_delta))} {direction} the expected payout. The records do not explain the gap."
        )

    if repeated:
        status, title = (
            "review",
            "One order appears more than once"
            if len(repeated) == 1
            else "Several orders appear more than once",
        )
        if missing and booked == gross and not bank_delta:
            title = "Matching totals hide two issues"
        step = "Compare the original order with both sales records before changing the books."
        if missing:
            step = "Check both sales records against the original orders and trace the missing sale separately."
        topic = "duplicate income sale twice receipt app sync"
    elif unlinked or partial or missing:
        status, title = "unknown", "More evidence is needed"
        step = "Request the original order references and a complete sales export."
        topic = "order reference duplicate same amount verify statement"
    elif bank_delta:
        status, title = "review", "The bank amount differs"
        step = "Compare the itemized payout with the statement. Look for omitted adjustments."
        topic = "bank payout gross fee net itemized"
    else:
        status, title = "clear", "The records agree"
        step = "No duplicate signal in the supplied records. Keep the source references for review."
        topic = "gross fees net payout"
        if len(sales) > 1:
            notes.append(
                "Each sale has its own order and charge. Price alone cannot identify a duplicate."
            )
            topic = "verify price same amount equal charges"
        if len(sales) < len(case.documents):
            notes.append(
                "Each linked payment settles an invoice. Only the invoices and receipts count toward sales."
            )
            topic = "invoice payment applied linked transaction"
        if not notes:
            notes.append(
                "Each order has one sale record, and the deposit matches the expected payout."
            )

    if bank_delta and (repeated or unlinked or partial or missing):
        step += " Check the separate bank difference against the settlement report."
    return dict(
        gross=gross,
        fees=fees,
        net=net,
        bank=case.bank_cents,
        cash_difference=bank_delta,
        sales=booked,
        sales_difference=booked - gross,
        repeated=repeated,
        missing=missing,
        unlinked=unlinked,
        partial=partial,
        possible_extra=sum(g["possible_cents"] for g in repeated),
        status=status,
        title=title,
        notes=notes,
        next_step=step,
        topic=topic,
    )


def preview(case: Submission, document_id: str) -> Submission:
    """Make a separate in-memory scenario for a repeated receipt. No write path."""
    candidates = {doc_id for g in analyze(case)["repeated"] for doc_id in g["docs"]}
    if not any(
        d.id == document_id and d.kind == "Sales receipt" and d.id in candidates
        for d in case.documents
    ):
        raise ValueError("Only a receipt from a flagged group can be previewed.")
    data = case.model_dump()
    data["documents"] = [d for d in data["documents"] if d["id"] != document_id]
    return type(case).model_validate(data)
