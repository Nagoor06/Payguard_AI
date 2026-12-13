"""Anchored bill schedules, forecast commitments and an idempotent reminder worker."""

import calendar
import sqlite3
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter
from pydantic import Field, model_validator

import access
import books
import guest
from database import Conflict, Missing, now
from engine import Cents, Key, Strict

DDL = """
CREATE TABLE IF NOT EXISTS bill_rules(
  book TEXT NOT NULL REFERENCES books(book), id TEXT NOT NULL,
  party TEXT NOT NULL, category TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>0),
  cadence TEXT NOT NULL, anchor TEXT NOT NULL, next_due TEXT NOT NULL,
  active INTEGER NOT NULL, PRIMARY KEY(book,id));
CREATE TABLE IF NOT EXISTS reminders(
  book TEXT NOT NULL, rule_id TEXT NOT NULL, due TEXT NOT NULL, created TEXT NOT NULL,
  PRIMARY KEY(book,rule_id,due),
  FOREIGN KEY(book,rule_id) REFERENCES bill_rules(book,id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS reminder_reads(
  book TEXT NOT NULL, rule_id TEXT NOT NULL, due TEXT NOT NULL, actor TEXT NOT NULL,
  PRIMARY KEY(book,rule_id,due,actor),
  FOREIGN KEY(book,rule_id,due) REFERENCES reminders(book,rule_id,due) ON DELETE CASCADE);
"""


class Rule(Strict):
    id: Key
    party: books.Text
    category: books.Category
    amount: Cents
    cadence: Literal["weekly", "monthly"]
    anchor: books.Day

    @model_validator(mode="after")
    def date_ok(self):
        books.day(self.anchor)
        return self


class StoredRule(Rule):
    next_due: books.Day
    active: Literal[0, 1]

    @model_validator(mode="after")
    def validate_next(self):
        d = books.day(self.next_due)
        a = books.day(self.anchor)
        if (
            d < a
            or (self.cadence == "weekly" and (d - a).days % 7)
            or (
                self.cadence == "monthly"
                and d.day != min(a.day, calendar.monthrange(d.year, d.month)[1])
            )
        ):
            raise ValueError("Inconsistent schedule date.")
        return self


class Resolve(Strict):
    action: Literal["issue", "skip", "end"]
    due: books.Day
    revision: int = Field(ge=0)


def advance(due, cadence, anchor):
    if cadence == "weekly":
        return due + timedelta(days=7)
    year = due.year + int(due.month == 12)
    month = 1 if due.month == 12 else due.month + 1
    return date(year, month, min(anchor.day, calendar.monthrange(year, month)[1]))


def upcoming(rules, ref, horizon=90):
    """Include scheduled outflows until each is explicitly skipped or converted to a bill."""
    result = []
    for rule in rules:
        if not rule["active"]:
            continue
        due = books.day(rule["next_due"])
        stop = ref + timedelta(days=horizon)
        while due <= stop:
            result.append(
                dict(
                    rule=rule["id"],
                    party=rule["party"],
                    amount=rule["amount"],
                    date=due.isoformat(),
                )
            )
            due = advance(due, rule["cadence"], books.day(rule["anchor"]))
    return sorted(result, key=lambda r: (r["date"], r["rule"]))


def seed_notices(db, ref):
    """A stable key prevents retries or concurrent workers from creating repeat alerts."""
    return db.execute(
        """INSERT OR IGNORE INTO reminders
        SELECT book,id,next_due,? FROM bill_rules WHERE active=1 AND next_due<=?""",
        (now(), (ref + timedelta(days=7)).isoformat()),
    ).rowcount


def tick(path, ref=None):
    """Open an existing company file only. Never recreate a deleted guest database."""
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=2)
    try:
        with db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='bill_rules'").fetchone():
                return 0
            return seed_notices(db, ref or books.today())
    finally:
        db.close()


def create(store, book, data):
    today = books.today()
    if not today <= books.day(data.anchor) <= today + timedelta(days=365):
        raise Conflict("Choose a first due date from today through the next year.")
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        values = (data.party.strip(), data.category, data.amount, data.cadence, data.anchor)
        old = db.execute(
            "SELECT party,category,amount,cadence,anchor FROM bill_rules WHERE book=? AND id=?",
            (book, data.id),
        ).fetchone()
        if old:
            if tuple(old) == values:
                return {"created": False}
            raise Conflict("This schedule ID already exists.")
        if (
            db.execute(
                "SELECT count(*) FROM bill_rules WHERE book=? AND active=1", (book,)
            ).fetchone()[0]
            >= 40
        ):
            raise Conflict("End a schedule before adding more than 40 active schedules.")
        if db.execute(
            """SELECT 1 FROM bill_rules WHERE book=? AND active=1 AND party=? COLLATE NOCASE AND amount=? AND cadence=? AND next_due=?""",
            (book, values[0], data.amount, data.cadence, data.anchor),
        ).fetchone():
            raise Conflict("A schedule already covers this vendor, amount and due date.")
        db.execute(
            "INSERT INTO bill_rules VALUES(?,?,?,?,?,?,?,?,1)",
            (book, data.id, *values, data.anchor),
        )
        books.log(
            db, book, None, f"Started {data.cadence} schedule {data.id} for {data.amount} cents."
        )
        seed_notices(db, today)
    return {"created": True}


def resolve(store, book, rid, data):
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        rule = db.execute("SELECT * FROM bill_rules WHERE book=? AND id=?", (book, rid)).fetchone()
        if not rule:
            raise Missing("Schedule unavailable.")
        books.ensure_revision(db, book, data.revision)
        if not rule["active"] or rule["next_due"] != data.due:
            raise Conflict("This occurrence has already been handled.")
        key = None
        if data.action == "issue":
            if books.day(data.due) > books.today() + timedelta(days=7):
                raise Conflict("Review bills in their final seven days.")
            # Human approval creates an unpaid bill, never a payment.
            import hashlib

            key = "RB-" + hashlib.sha256((rid + "|" + data.due).encode()).hexdigest()[:12].upper()
            record = books.Record(
                id=key,
                kind="expense",
                category=rule["category"],
                amount=rule["amount"],
                party=rule["party"],
                detail="Recurring bill · " + rid,
                issued=min(data.due, books.today().isoformat()),
                due=data.due,
            )
            if db.execute(
                """SELECT 1 FROM records WHERE book=? AND kind='expense' AND due=? AND party=? COLLATE NOCASE AND amount=?""",
                (book, data.due, rule["party"], rule["amount"]),
            ).fetchone():
                raise Conflict(
                    "An expense already has this vendor, amount and due date. Confirm the existing bill and skip this occurrence."
                )
            books.insert_record(db, book, record)
        if data.action == "end":
            db.execute("UPDATE bill_rules SET active=0 WHERE book=? AND id=?", (book, rid))
        else:
            following = advance(
                books.day(data.due), rule["cadence"], books.day(rule["anchor"])
            ).isoformat()
            db.execute(
                "UPDATE bill_rules SET next_due=? WHERE book=? AND id=?", (following, book, rid)
            )
        verb = {"issue": "Approved", "skip": "Skipped", "end": "Ended"}[data.action]
        books.log(db, book, key, f"{verb} schedule {rid} for {data.due}.")
        db.execute("DELETE FROM reminders WHERE book=? AND rule_id=?", (book, rid))
        seed_notices(db, books.today())
    return {"record": key}


def inbox(store, book):
    with store.connection() as db:
        # Shared guests have no background scan. Compute the seven-day window on
        # read so guests who cross midnight see new reminders on any replica.
        if guest.shared():
            horizon = (books.today() + timedelta(days=7)).isoformat()
            return [
                dict(r)
                for r in db.execute(
                    """SELECT r.id, r.party, r.amount, n.created, r.next_due AS due,
                (v.actor IS NULL) AS unread FROM bill_rules r
                LEFT JOIN reminders n ON n.book=r.book AND n.rule_id=r.id AND n.due=r.next_due
                LEFT JOIN reminder_reads v ON v.book=r.book AND v.rule_id=r.id
                  AND v.due=r.next_due AND v.actor=?
                WHERE r.book=? AND r.active=1 AND r.next_due<=? ORDER BY r.next_due,r.id""",
                    (access.actor.get(), book, horizon),
                )
            ]
        return [
            dict(r)
            for r in db.execute(
                """SELECT r.id,r.party,r.amount,n.created,n.due,
            (v.actor IS NULL) AS unread FROM reminders n JOIN bill_rules r ON n.rule_id=r.id AND n.book=r.book
            LEFT JOIN reminder_reads v ON n.book=v.book AND n.rule_id=v.rule_id AND n.due=v.due AND v.actor=?
            WHERE n.book=? AND r.active=1 AND n.due=r.next_due ORDER BY n.due,r.id""",
                (access.actor.get(), book),
            )
        ]


def routes(store):
    api = APIRouter(prefix="/api/books/{book}", tags=["Recurring bills"])

    @api.post("/recurring")
    def add(book: books.Scope, data: Rule):
        return create(store(), book, data)

    @api.post("/recurring/{rid}")
    def next_bill(book: books.Scope, rid: Key, data: Resolve):
        return resolve(store(), book, rid, data)

    @api.get("/notices")
    def notices(book: books.Scope):
        return inbox(store(), book)

    @api.post("/notices/read")
    def mark_seen(book: books.Scope):
        with store().connection() as db:
            if guest.shared():
                seed_notices(db, books.today())
            db.execute(
                """INSERT OR IGNORE INTO reminder_reads SELECT book,rule_id,due,? FROM reminders WHERE book=?""",
                (access.actor.get(), book),
            )
        return {"read": True}

    return api
