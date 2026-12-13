"""Finance REST routes. A business book is separate from the practice book."""

import csv
import io
import re
from datetime import timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import Field

import advisor
import bank
import book_backup
import books
import collection_risk
import quality
from books import Scenario, Scope
from engine import Key, Strict, usd
from guidance import explain
from performance import views
from transfers import safe_cell

Period = Literal["7", "30", "90", "180"]


class SavePlan(Strict):
    name: books.Text
    assumptions: Scenario


class Reset(Strict):
    revision: int = Field(ge=0)
    confirmation: Literal["RESET DEMO"]


class Ask(Strict):
    question: str = Field(min_length=2, max_length=320, pattern=r"\S")
    days: int = Field(default=30, ge=1, le=365)


def answer(data, question, days=30, use_model=True):
    q = question.casefold()
    summary = books.summarize(data, days)
    outstanding = [r for r in data["records"] if r["kind"] == "invoice" and r["late"]]
    outstanding.sort(key=lambda x: -x["balance"])
    route = "overview"
    ids = []
    if re.search(
        r"\b(forecast|reserve|projected|projection|delay|delayed|scenario|runway|next month|shortfall|what if|tomorrow|days? late|weeks? late|extra cost|day \d+|cash in \d+ days|next \d+ days|in \d+ weeks)\b|%|\bpercent\b",
        q,
    ):
        result = advisor.scenario_answer(data, question)
        if use_model and not result.get("clarification"):
            topic = "cash projections planning forecast"
            retrieved = explain(
                {"notes": [result["text"]], "topic": topic}, question, query_hint=topic
            )
            result.update(
                {k: retrieved[k] for k in ("retrieval", "sources", "generation", "draft")}
            )
        return result
    elif re.search(
        r"\b(owes|overdue|receivables|invoices?|unpaid|collect|customers?|outstanding|reminder|late)\b",
        q,
    ):
        text = (
            f"Open invoices total {usd(summary['open_invoices'])}. "
            f"{len(outstanding)} overdue for {usd(summary['overdue'])}."
        )
        if outstanding:
            lead = outstanding[0]
            text += f" The largest overdue balance is {usd(lead['balance'])} from {lead['party']} ({lead['id']})."
        ids = [r["id"] for r in outstanding[:4]]
        route = "invoices?filter=overdue" if outstanding else "invoices"
        topic = "invoice reminders overdue outstanding unpaid"
    elif re.search(
        r"\b(expenses?|spending|spend|spent|anomalies|unusual|costs?|vendor|bills?|money out)\b", q
    ):
        top = next(iter(summary["categories"]), None)
        text = f"Over the last {days} days you paid {usd(summary['totals']['spend'])}. Open bills total {usd(summary['open_bills'])}."
        if top:
            text += f" {top} was the largest outflow at {usd(summary['categories'][top])}."
        ids = [
            r["id"]
            for r in data["records"]
            if r.get("unusual") and r["issued"] >= summary["series"][0]["date"]
        ][:3]
        if ids:
            text += " Check the unusually large payments below."
        route = "expenses"
        topic = "expense bills bank paid vendor"
    elif re.search(r"\b(cash|net|income|cashflow|money|balance|receipts|received|liquidity)\b", q):
        t = summary["totals"]
        text = (
            f"Current cash is {usd(data['cash'])}. In the last {days} days, "
            f"{usd(t['income'])} came in and {usd(t['spend'])} went out. Net movement was {usd(t['income'] - t['spend'])}."
        )
        route = "transactions"
        topic = "cash receipts cash flow paid expense"
    else:
        return {
            "text": "I can check cash, overdue invoices, spending or a collection delay. Try “What if customers pay 14 days late?”",
            "ids": [],
            "route": None,
            "sources": [],
            "draft": None,
        }
    result = {"text": text, "ids": ids, "route": route, "sources": [], "draft": None}
    if use_model:
        retrieved = explain({"notes": [text], "topic": topic}, question, query_hint=topic)
        result.update({k: retrieved[k] for k in ("retrieval", "sources", "generation", "draft")})
    return result


def routes(db):
    router = APIRouter(prefix="/api/books/{book}", tags=["Business finance"])

    @router.post("/snapshot")
    def snapshot(book: Scope):
        """Manually send the business ledger to the configured private S3 prefix."""
        if book != "business":
            raise HTTPException(400, "Only the business ledger can be backed up.")
        try:
            return book_backup.backup(db())
        except Exception as exc:
            raise HTTPException(
                503,
                "Could not verify the S3 snapshot. Check the bucket, AWS profile and connection. Your local entries are unchanged.",
            ) from exc

    @router.post("/reset-demo")
    def reset(book: Scope, data: Reset):
        """Refresh the fictional ledger only. Existing payout reviews stay intact."""
        if book != "demo":
            raise HTTPException(400, "Only the demo ledger can be reset.")
        books.reset_demo(db(), data.revision)
        return {"reset": True}

    @router.get("/dashboard")
    def dashboard(request: Request, book: Scope, days: Period = "30"):
        """Date ranges affect cash movements. Open balances are current."""
        return views.render(
            request,
            db(),
            book,
            ("dashboard", days),
            lambda data: {**data, "summary": books.summarize(data, int(days))},
        )

    @router.get("/collection-risk")
    def risks(request: Request, book: Scope):
        """Explainable local model. Scores at issue time do not change the cash forecast."""
        return views.render(request, db(), book, ("risk",), collection_risk.score)

    @router.put("/settings")
    def settings(book: Scope, data: books.Settings):
        books.configure(db(), book, data)
        return {"saved": True}

    @router.post("/records", status_code=201)
    def new_record(book: Scope, data: books.Record):
        """Create an invoice, bill or already paid expense."""
        books.create_record(db(), book, data)
        return {"id": data.id}

    @router.post("/records/{rid}/payments")
    def settle(book: Scope, rid: Key, data: books.Payment):
        """Record a local settlement. Replaying the same key is safe."""
        return {"created": books.record_payment(db(), book, rid, data)}

    @router.post("/records/{rid}/reverse")
    def correct_payment(book: Scope, rid: Key, data: books.Correction):
        """Record an audited correction of an erroneous payment. No external refund."""
        return {"created": books.reverse(db(), book, rid, data)}

    @router.post("/forecast")
    def project(request: Request, book: Scope, data: Scenario):
        """Compare daily closing balances, upcoming movements and minimum reserve."""

        def run(values):
            return {
                "base": books.forecast(values, Scenario(days=data.days)),
                "case": books.forecast(values, data),
                "revision": values["profile"]["revision"],
            }

        return views.render(request, db(), book, ("forecast", data.model_dump_json()), run)

    @router.post("/recovery")
    def recovery(book: Scope, data: advisor.Recovery):
        """Read-only early collection simulation. Never posts a payment."""
        return advisor.recover(books.load(db(), book), data)

    @router.post("/plans", status_code=201)
    def save_plan(book: Scope, data: SavePlan):
        books.save_plan(db(), book, data.name.strip(), data.assumptions)
        return {"saved": True}

    @router.post("/ask")
    def ask(book: Scope, data: Ask):
        """Select a supported business question and return facts with evidence."""
        q = data.question.casefold()
        if re.search(
            r"\b(?:bank (?:statement|lines?|matching|entries|transactions?)|reconcil\w*|unmatched)\b",
            q,
        ):
            info = bank.summary(db(), book)
            n = info["unmatched"]
            if not info["count"]:
                text = "No statement is loaded. Open Bank matching to review a statement."
            elif n:
                text = f"{n} of {info['count']} bank lines still need review. Their absolute amounts total {usd(info['unmatched_absolute_cents'])}. {info['no_candidate']} have no eligible payment. Confirm links before adding any new entries."
            else:
                text = f"All {info['count']} bank lines are matched. Net matched activity is {usd(info['net_matched_cents'])}. Check any unlinked ledger payments before closing the period."
            topic = "bank feed duplicate transactions review before adding"
            evidence = explain({"notes": [text], "topic": topic}, data.question, query_hint=topic)
            response = {
                "route": "bank",
                "ids": [],
                "text": text,
                "summary": info,
                **{k: evidence[k] for k in ("sources", "retrieval", "draft", "generation")},
            }
        else:
            response = answer(books.load(db(), book), data.question, data.days)
        return quality.track(db(), book, response)

    @router.get("/export.csv")
    def export(
        book: Scope,
        view: Literal["invoice", "expense", "transactions", "all"] = "all",
        days: Period = "30",
        mode: Literal[
            "all", "in", "out", "open", "overdue", "paid", "unusual", "next", "soon"
        ] = "all",
        category: str = Query(default="", max_length=80),
        q: str = Query(default="", max_length=256),
    ):
        data = books.load(db(), book)
        text = q.strip().lower()
        soon = (books.day(data["today"]) + timedelta(days=7)).isoformat()

        def match_record(r):
            if view != "all" and r["kind"] != view:
                return False
            if text not in f"{r['party']} {r['id']} {r['category'] or ''} {r['detail']}".lower():
                return False
            return {
                "all": True,
                "open": r["balance"] > 0,
                "overdue": r["late"] > 0,
                "paid": r["balance"] == 0,
                "unusual": bool(r.get("unusual")),
                "soon": r["balance"] and r["due"] <= soon,
                "next": r["balance"] and not r["late"] and r["due"] <= soon,
            }.get(mode, False)

        out = io.StringIO(newline="")
        writer = csv.writer(out)

        def row(*fields):
            writer.writerow([safe_cell(field) for field in fields])

        def dollars(value):
            return (Decimal(value) / 100).quantize(Decimal("0.01"))

        if view == "transactions":
            start = books.summarize(data, int(days))["series"][0]["date"]
            row("Date", "Reference", "Name", "Category", "Cash movement USD")
            for m in data["movements"]:
                if category and category != m["category"]:
                    continue
                if text not in f"{m['party']} {m['id']} {m['category']}".lower():
                    continue
                include = (
                    mode == "all"
                    or (mode == "in" and m["value"] > 0)
                    or (mode == "out" and m["value"] < 0)
                )
                if include and m["date"] >= start:
                    row(m["date"], m["id"], m["party"], m["category"], dollars(m["value"]))
        else:
            row(
                "Reference",
                "Kind",
                "Name",
                "Description",
                "Category",
                "Issued",
                "Due",
                "Amount USD",
                "Paid USD",
                "Remaining USD",
                "Status",
            )
            for r in data["records"]:
                if match_record(r):
                    row(
                        r["id"],
                        r["kind"],
                        r["party"],
                        r["detail"],
                        r["category"],
                        r["issued"],
                        r["due"],
                        dollars(r["amount"]),
                        dollars(r["paid"]),
                        dollars(r["balance"]),
                        r["status"],
                    )
        return Response(
            out.getvalue().encode("utf-8-sig"),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{book}-{view}.csv"'},
        )

    return router
