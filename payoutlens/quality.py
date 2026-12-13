"""Feedback on a single answer, with no stored questions, responses or dollar amounts."""

import secrets
from collections import Counter
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter

import access
import advisor
import books
from database import Missing, now
from engine import Key, Strict

DDL = """
CREATE TABLE IF NOT EXISTS answers(
 book TEXT NOT NULL REFERENCES books(book), ticket TEXT NOT NULL, actor TEXT NOT NULL,
 created TEXT NOT NULL, topic TEXT NOT NULL, supported INTEGER NOT NULL,
 method TEXT NOT NULL, rating TEXT, PRIMARY KEY(book,ticket));
CREATE INDEX IF NOT EXISTS by_reply ON answers(book,actor,ticket);
"""


class Rating(Strict):
    rating: Literal["helpful", "numbers", "sources", "unclear", "irrelevant"]


def track(store, book, result):
    ticket = secrets.token_hex(16)
    topic = (
        "clarify"
        if result.get("clarification")
        else (result.get("route") or "unsupported").split("?")[0]
    )
    mode = (result.get("tool") or {}).get("method", "")
    method = "model" if mode.startswith("Ollama") else "fallback" if "rejected" in mode else "local"
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT INTO answers VALUES(?,?,?,?,?,?,?,NULL)",
            (
                book,
                ticket,
                access.actor.get(),
                now(),
                topic,
                int(bool(result.get("sources"))),
                method,
            ),
        )
        db.execute(
            """DELETE FROM answers WHERE book=? AND rowid IN
            (SELECT rowid FROM answers WHERE book=? ORDER BY rowid DESC LIMIT -1 OFFSET 500)""",
            (book, book),
        )
    return {**result, "ticket": ticket}


# These probes exercise parsing without invoking a language model or opening a customer's book.
PROBES = [
    ("Collect 80% of invoices", {"collection": 80}),
    ("What if clients pay two weeks late?", {"delay": 14}),
    ("Next 60 days, collect 90 percent", {"days": 60, "collection": 90}),
    ("Pay an extra $36.75 bill tomorrow", {"extra": 3675, "extra_day": 1}),
    (
        "What if I pay a $1,200 bill on day 5 and customers pay 7 days late?",
        {"extra": 120000, "extra_day": 5, "delay": 7},
    ),
    ("Collect 0% of invoices for 14 days", {"collection": 0, "days": 14}),
    ("90-day forecast, 45 days late, 75% of invoices", {"days": 90, "delay": 45, "collection": 75}),
    ("Forecast the next 30 days", {}),
    ("What if I pay $500 extra?", None),
    ("What if we collect 105%?", None),
    ("What if payroll is 7 days late?", None),
    ("Collect 80% or 90% of invoices?", None),
    ("Pay $20 every week", None),
    ("My client pays me $800 tomorrow", None),
    ("What if they pay 62 days late?", None),
    ("Pay a $25 bill on day 18, 14-day forecast", None),
]


@lru_cache(maxsize=1)
def evaluate():
    from evaluate import QUESTIONS
    from guidance import index

    checks = []
    for prompt, expected in PROBES:
        try:
            got = advisor.parse(prompt)
        except advisor.Clarify:
            got = None
        ok = got is None if expected is None else got == books.Scenario(**expected)
        checks.append(
            {
                "group": "clarification" if expected is None else "inputs",
                "question": prompt,
                "passed": ok,
            }
        )
    for prompt, target in QUESTIONS:
        found = index("").search(prompt, k=1)
        checks.append(
            {
                "group": "retrieval",
                "question": prompt,
                "passed": bool(found) and found[0]["id"] == target,
            }
        )
    return checks


def routes(store):
    api = APIRouter(prefix="/api/books/{book}", tags=["Assistant quality"])

    @api.put("/feedback/{ticket}")
    def vote(book: books.Scope, ticket: Key, data: Rating):
        """One editable rating per answer, restricted to its author and book."""
        with store().connection() as db:
            if not db.execute(
                "UPDATE answers SET rating=? WHERE book=? AND ticket=? AND actor=?",
                (data.rating, book, ticket, access.actor.get()),
            ).rowcount:
                raise Missing("This answer is no longer available.")
        return {"rating": data.rating}

    @api.get("/quality")
    def metrics(book: books.Scope):
        with store().connection() as db:
            entries = db.execute(
                "SELECT topic,supported,method,rating FROM answers WHERE book=?", (book,)
            ).fetchall()
        votes = Counter(r["rating"] for r in entries if r["rating"])
        return {
            "answers": len(entries),
            "rated": sum(votes.values()),
            "feedback": votes,
            "clarifications": sum(r["topic"] == "clarify" for r in entries),
            "with_sources": sum(r["supported"] for r in entries),
            "fallbacks": sum(r["method"] == "fallback" for r in entries),
            "checks": evaluate(),
        }

    return api
