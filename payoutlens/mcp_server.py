"""Optional stdio MCP access. A host sees examples only, unless explicitly enabled."""

import os
import tempfile
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

import advisor
import bank
import books
from database import Missing, Store
from engine import Submission, analyze, load_cases
from guidance import retrieve

server = FastMCP("PayoutLens")
READ = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
EXAMPLES = load_cases()
WORKSPACE = Store() if os.environ.get("PAYOUT_MCP_WORKSPACE") == "1" else None


@server.tool(annotations=READ)
def list_cases() -> list[dict[str, Any]]:
    """List example aliases, or saved payout IDs if local workspace access is enabled."""
    if WORKSPACE:
        return [{"id": x["payout_id"], "name": x["name"]} for x in WORKSPACE.summaries()]
    return [{"id": case.id, "name": case.name} for case in EXAMPLES.values()]


@server.tool(annotations=READ)
def trace_payout(case_id: str) -> dict[str, Any]:
    """Get source records and independent checks. Amounts are integer USD cents."""
    if WORKSPACE:
        try:
            model = WORKSPACE.get(case_id)[0]
        except Missing:
            raise ValueError("Unknown payout ID.") from None
    elif case_id in EXAMPLES:
        model = EXAMPLES[case_id]
    else:
        raise ValueError("Unknown example. Call list_cases first.")
    return {"case": model.model_dump(), "result": analyze(model)}


@server.tool(annotations=READ)
def analyze_payout(payout: Submission) -> dict[str, Any]:
    """Analyze supplied normalized JSON. No records are saved or sent to cloud storage."""
    return analyze(payout)


@server.tool(annotations=READ)
def search_guidance(question: str = Field(min_length=1, max_length=320)) -> dict[str, Any]:
    """Retrieve up to two relevant paraphrases from Intuit and Stripe documentation."""
    docs, mode = retrieve(question)
    return {"retrieval": mode, "sources": docs}


def finance_data():
    if WORKSPACE:
        return books.load(WORKSPACE, "business")
    with tempfile.TemporaryDirectory() as tmp:
        return books.load(Store(Path(tmp) / "practice.db"), "demo")


@server.tool(annotations=READ)
def business_snapshot() -> dict[str, Any]:
    """Get 30-day cash activity and current open balances. Money is in USD cents."""
    data = finance_data()
    summary = books.summarize(data, 30)
    return {
        "scope": data["profile"]["book"],
        "as_of": data["today"],
        "cash": data["cash"],
        "reserve": data["profile"]["reserve"],
        **{
            k: summary[k]
            for k in (
                "totals",
                "categories",
                "open_invoices",
                "overdue",
                "open_bills",
                "over_count",
            )
        },
    }


@server.tool(annotations=READ)
def forecast_cash(
    delay_days: int = 7,
    collection_percent: int = 100,
    days: int = 30,
    extra_cents: int = 0,
    extra_day: int = 7,
) -> dict[str, Any]:
    """Compare a 14, 30, 60 or 90 day cash forecast with a collection delay of 0–60 days. USD cents."""
    data = finance_data()
    base = books.forecast(data, books.Scenario(days=days))
    stress = books.forecast(
        data,
        books.Scenario(
            delay=delay_days,
            collection=collection_percent,
            days=days,
            extra=extra_cents,
            extra_day=extra_day,
        ),
    )

    def compact(p):
        return {
            "ending": p["ending"],
            "low_date": p["lowest"]["date"],
            "low": p["lowest"]["cash"],
            "first_breach": p["breach"],
            "gap": max(0, p["reserve"] - p["lowest"]["cash"]),
        }

    return {
        "scope": data["profile"]["book"],
        "assumptions": stress["scenario"],
        "base": compact(base),
        "scenario": compact(stress),
        "reserve": base["reserve"],
    }


@server.tool(annotations=READ)
def compare_recovery(
    invoice: str | None = None,
    amount_cents: int | None = None,
    delay_days: int = 7,
    collection_percent: int = 100,
    days: int = 30,
    extra_cents: int = 0,
    extra_day: int = 7,
) -> dict[str, Any]:
    """Simulate collecting an open invoice early. Default to the top candidate and minimum needed. Amounts in USD cents."""
    data = finance_data()
    scenario = books.Scenario(
        delay=delay_days,
        collection=collection_percent,
        days=days,
        extra=extra_cents,
        extra_day=extra_day,
    )
    out = advisor.recover(
        data, advisor.Recovery(invoice=invoice, amount=amount_cents, scenario=scenario)
    )
    result = out["simulation"]
    return {
        "scope": data["profile"]["book"],
        "assumptions": scenario.model_dump(),
        "gap": out["gap"],
        "candidates": out["options"][:5],
        "selected": out.get("selected"),
        "minimum": out.get("minimum"),
        "amount": out.get("amount"),
        "remaining_gap": out.get("remaining_gap"),
        "new_low": result["lowest"]["cash"] if result else None,
        "ending": result["ending"] if result else None,
    }


@server.tool(annotations=READ)
def bank_summary() -> dict[str, Any]:
    """Summarize unmatched bank and ledger entries without exposing descriptions or posting links."""
    if WORKSPACE:
        return bank.summary(WORKSPACE, "business")
    with tempfile.TemporaryDirectory() as tmp:
        sample = Store(Path(tmp) / "practice.db")
        bank.example(sample)
        return bank.summary(sample, "demo")


if __name__ == "__main__":
    server.run(transport="stdio")
