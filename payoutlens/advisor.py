"""Interpret a constrained, read-only forecast tool call and model early receipts."""

import os
import re
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlencode

from fastapi import HTTPException
from pydantic import Field, ValidationError

from books import Scenario, day, forecast
from engine import Cents, Key, Strict, usd
from guidance import local_post


class Recovery(Strict):
    scenario: Scenario
    invoice: Key | None = None
    amount: Cents | None = None
    revision: int | None = Field(default=None, ge=0)


def recover(data, request):
    """Simulate receipt today. Reduce the later expected balance to prevent double counting."""
    if request.revision is not None and data["profile"]["revision"] != request.revision:
        raise HTTPException(409, "The ledger changed. Reload the planner to use current balances.")
    scenario = request.scenario
    original = forecast(data, scenario)
    gap = max(0, original["reserve"] - original["lowest"]["cash"])
    opened = [r for r in data["records"] if r["kind"] == "invoice" and r["balance"]]

    def simulate(record, amount):
        simulated = {
            **data,
            "cash": data["cash"] + amount,
            "records": [
                {**row, "balance": row["balance"] - amount} if row["id"] == record["id"] else row
                for row in data["records"]
            ],
        }
        return forecast(simulated, scenario)

    # Rank by reserve improvement, then lateness. No assumed probability of collection.
    ranked = []
    for r in sorted(opened, key=lambda r: (-r["late"], -r["balance"], r["id"]))[:60]:
        close = simulate(r, r["balance"])
        improvement = close["lowest"]["cash"] - original["lowest"]["cash"]
        if improvement <= 0:
            continue
        ranked.append(
            {
                "id": r["id"],
                "party": r["party"],
                "balance": r["balance"],
                "late": r["late"],
                "history_count": r["history_count"],
                "lag_days": r["lag_days"] if r["history_count"] >= 3 else None,
                "expected": (day(r["expected"]) + timedelta(days=scenario.delay)).isoformat(),
                "gain": improvement,
                "remaining_gap": max(0, gap - improvement),
            }
        )
    ranked.sort(
        key=lambda r: (
            r["remaining_gap"],
            -r["late"],
            r["lag_days"] if r["lag_days"] is not None else 10**9,
            r["expected"],
            -r["gain"],
            r["id"],
        )
    )
    out = {
        "options": ranked,
        "original": original,
        "revision": data["profile"]["revision"],
        "considered": min(60, len(opened)),
        "total": len(opened),
        "gap": gap,
        "simulation": None,
    }
    if request.invoice is None and request.amount is not None:
        raise HTTPException(422, "Select an open invoice for this amount.")
    if request.invoice is None and not ranked:
        return out
    key = request.invoice or ranked[0]["id"]
    chosen = next((r for r in opened if r["id"] == key), None)
    if not chosen:
        raise HTTPException(422, "Choose an open invoice in this workspace.")
    if request.amount and request.amount > chosen["balance"]:
        raise HTTPException(422, "The proposed receipt exceeds the unpaid balance.")
    # Incoming cash only shifts forward. With 0–100% collection the daily low is monotone.
    minimum = None
    if gap and not simulate(chosen, chosen["balance"])["breach"]:
        lo, hi = 1, chosen["balance"]
        while lo < hi:
            mid = (lo + hi) // 2
            if simulate(chosen, mid)["breach"]:
                lo = mid + 1
            else:
                hi = mid
        minimum = lo
    amount = request.amount or minimum or chosen["balance"]
    result = simulate(chosen, amount)
    out.update(
        selected=key,
        minimum=minimum,
        amount=amount,
        simulation=result,
        remaining=chosen["balance"] - amount,
        remaining_gap=max(0, result["reserve"] - result["lowest"]["cash"]),
    )
    return out


class Clarify(ValueError):
    pass


def parse(question):
    """Require observable numeric evidence and a supported operation, even with an LLM."""
    q = question.casefold().strip().replace("–", "-")
    for word, num in {
        "zero": 0,
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
        "fourteen": 14,
        "thirty": 30,
    }.items():
        q = re.sub(r"\b" + word + r"(?=\s+(?:days?|weeks?|percent)\b)", str(num), q)
    q = re.sub(r"(\d+)\s+weeks?\b", lambda m: f"{int(m[1]) * 7} days", q)
    q = re.sub(r"\b(?:a|one) week\b", "7 days", q)
    q = re.sub(r"(\d+)\s+per\s*cent\b", r"\1%", q)
    q = re.sub(r"(\d+)\s*(?:dollars?|usd)\b", r"$\1", q)
    if re.search(
        r"\b(refund|tax|interest|earn|borrow|loan|salary increase|pay rise|double|decrease|increase|reduce|rent rises|discount)\w*\b",
        q,
    ):
        raise Clarify(
            "I can model a collection delay, collection percentage or one extra cost. Enter amounts and timing in Cash planner."
        )
    if re.search(
        r"\b(?:each|every|weekly|monthly|instead|except|twice|half|quarter|fewer|less|more|not|never)\b|[$%]\s*-\s*\d",
        q,
    ):
        raise Clarify(
            "Use one collection rate, one delay or one extra cost. For a repeating bill, open Recurring bills."
        )
    if re.search(
        r"\b(?:customers?|clients?|they)\b.{0,25}\bpay\w*\s+(?:us\s+|me\s+)?\$|\b(?:receive|collect)\w*\s+(?:only\s+)?\$",
        q,
    ):
        raise Clarify(
            "For a customer payment in dollars, select an open invoice in Cash recovery. Extra costs are money out."
        )
    args = {}

    def consume(pattern, field, convert=int):
        nonlocal q
        ms = list(re.finditer(pattern, q))
        if len(ms) > 1 or (ms and field in args):
            raise Clarify(
                "Please give one value per assumption or compare scenarios in Cash planner."
            )
        if ms:
            m = ms[0]
            args[field] = convert(m[1])
            q = q[: m.start()] + " " + q[m.end() :]

    consume(r"\b(?:next|over|for|within|horizon of)\s+(\d+)[ -]+days?\b", "days")
    consume(r"\b(\d+)[ -]+days?\s+(?:forecast|projection|horizon|outlook)\b", "days")
    consume(r"\bday\s+(\d+)\b", "extra_day")
    if re.search(
        r"\b(?:bill|payroll|rent|cost|expense|tax)\w*\s+(?:(?:is|are|paid|comes?|arrives?|will be)\s+)?(?:[0-9 -]+days?\s+)?(?:late|delayed|later)\b",
        q,
    ):
        raise Clarify("I can delay customer receipts only. Bill dates stay fixed.")
    if "tomorrow" in q:
        if "extra_day" in args:
            raise Clarify("Give one date for the extra cost.")
        args["extra_day"] = 1
    if re.search(
        r"\b(?:cost|bill|spend|pay|payment|expense|outflow|purchase|rent|payroll|buy|charge)\w*\b",
        q,
    ) and not re.search(r"\b(?:customer|client)s?\s+pay\s+\$|\b(?:collect|receive)\w*\s+\$", q):
        consume(
            r"\$\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\b)(?!(?:[.,]\d))",
            "extra",
            lambda n: int(n.replace(",", "")) * 100,
        )
        if "extra" not in args:
            consume(
                r"\$\s*(\d+(?:,\d{3})*\.\d{1,2})(?!\d)",
                "extra",
                lambda n: int(Decimal(n.replace(",", "")) * 100),
            )
    if (
        "%" in q
        and re.search(r"\b(?:bills?|payroll|rent|costs?|expenses?)\b", q)
        and "extra" not in args
    ):
        raise Clarify(
            "Percentages apply to incoming collections only. Use a dollar amount for an extra bill."
        )
    if re.search(
        r"\b(?:collect|receive|paid|pay|recover|invoices?|receipts?|collections?|receivable)\w*\b",
        q,
    ):
        consume(r"(?<![\d.])(\d+)\s*%", "collection")
    if re.search(r"\b(?:delay|late|later|slip|postpone|push back|behind)\w*\b", q):
        consume(r"\b(\d+)[ -]+days?\b", "delay")
        if "delay" not in args:
            raise Clarify("How many days should I delay customer receipts? Choose 0 to 60 days.")
        if re.search(
            r"\b(?:delay|postpone)\s+(?:paying\s+)?(?:a |the |my |our )?(?:bill|expense|payroll|vendor|supplier)",
            q,
        ):
            raise Clarify("The delay setting applies to customer receipts. Bill dates stay fixed.")
    if re.search(r"[\d$%€£₹]|-\s*$", q) or re.search(
        r"(?:-\s*[$\d]|\bminus\b)", question.casefold()
    ):
        raise Clarify(
            "I couldn't verify every amount or date. Try “Collect 80% of invoices, 7 days late, and pay a $500 bill on day 4.”"
        )
    if ("extra" in args) != ("extra_day" in args):
        raise Clarify(
            "Please give both the cost and its day, for example “Pay an extra $500 bill on day 4.”"
        )
    if not args and not re.search(
        r"\b(forecast|projection|projected|shortfall|next month|cash reserve|runway|base case)\b", q
    ):
        raise Clarify(
            "What should change? Specify the percentage collected, delay in days or a one-time cost with a day."
        )
    if re.search(r"\b(?:bill|cost|rent|expense|payroll)\w*\b", q) and "extra" not in args and args:
        raise Clarify("Include an amount and a day for the bill or leave that assumption out.")
    if args.get("delay", 0) > 60:
        raise Clarify("Choose a collection delay from 0 to 60 days.")
    try:
        return Scenario.model_validate(args)
    except ValidationError:
        raise Clarify(
            "Use 0–100% collected, a 0–60 day delay and a horizon of 14, 30, 60 or 90 days. The extra cost must fall within it."
        ) from None


def validated_call(question):
    expected = parse(question)
    mode = "Validated local parser"
    model = os.getenv("PAYOUT_TOOL_MODEL", "").strip()
    if model:
        # No record content, credentials, shell or write operations are made available.
        definition = {
            "name": "forecast_cash",
            "description": "Compare collections and one optional bill. 'extra' is integer cents. Use exactly the stated assumptions. Never invent a delay.",
            "parameters": Scenario.model_json_schema(),
        }
        try:
            res = local_post(
                "chat",
                {
                    "model": model,
                    "stream": False,
                    "messages": [{"role": "user", "content": question}],
                    "tools": [{"type": "function", "function": definition}],
                    "options": {"temperature": 0},
                },
            )
            calls = res["message"]["tool_calls"]
            if len(calls) != 1 or calls[0]["function"]["name"] != "forecast_cash":
                raise ValueError()
            proposed = Scenario.model_validate(calls[0]["function"]["arguments"])
            if proposed != expected:
                raise ValueError()
            expected = proposed
            mode = "Ollama function call · verified"
        except Exception:
            mode = "Validated local parser · model call rejected or unavailable"
    return expected, mode


def scenario_answer(data, question):
    try:
        scenario, mode = validated_call(question)
    except Clarify as err:
        return {
            "text": str(err),
            "route": "planner",
            "ids": [],
            "sources": [],
            "draft": None,
            "clarification": True,
        }
    args = scenario.model_dump()
    result = forecast(data, scenario)
    base = forecast(data, Scenario(days=scenario.days))
    statement = f"Collecting {scenario.collection}% of outstanding invoices with {scenario.delay} extra days of delay"
    if scenario.extra:
        statement += f" and paying {usd(scenario.extra)} on day {scenario.extra_day}"
    text = f"{statement} puts the {scenario.days}-day low at {usd(result['lowest']['cash'])} on {result['lowest']['date']}. The base low is {usd(base['lowest']['cash'])}."
    gap = result["lowest"]["cash"] - result["reserve"]
    if gap < 0:
        text += f" The first day below reserve is {result['breach']}. The largest shortfall is {usd(-gap)}."
    else:
        text += (
            f" The minimum stays {usd(gap)} above reserve."
            if gap
            else " The minimum equals the reserve."
        )
    return {
        "text": text,
        "ids": [r["id"] for r in result["lowest"]["events"] if r["id"]],
        "route": "planner?" + urlencode(args),
        "tool": {"name": "forecast_cash", "arguments": args, "method": mode},
        "lowest": result["lowest"]["cash"],
        "sources": [],
        "draft": None,
    }
