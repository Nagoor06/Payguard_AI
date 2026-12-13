"""Statement lines and explicit one-to-one links to existing net settlements."""

import csv
import io
import re
from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Response, UploadFile
from pydantic import Field, model_validator

import access
import books
from database import Conflict, Missing, now
from engine import Key, Strict
from transfers import safe_cell

DDL = """
CREATE TABLE IF NOT EXISTS bank_rows(
 book TEXT NOT NULL REFERENCES books(book), bank_id TEXT NOT NULL,
 posted TEXT NOT NULL, description TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount<>0),
 token TEXT, linked_at TEXT, linked_by TEXT,
 PRIMARY KEY(book,bank_id), UNIQUE(book,token),
 FOREIGN KEY(book,token) REFERENCES payments(book,token));
"""
HEADER = ["bank_id", "date", "description", "amount"]
LIMIT = 512 * 1024
WINDOW = 3


class Line(Strict):
    bank_id: Key
    posted: books.Day
    description: str = Field(min_length=1, max_length=120, pattern=r"\S")
    amount: int = Field(ge=-(10**11), le=10**11)

    @model_validator(mode="after")
    def validate_entry(self):
        if (
            self.amount == 0
            or books.day(self.posted) > books.today()
            or any(ord(c) < 32 for c in self.description)
        ):
            raise ValueError("Use a posted date, a nonzero amount and a single-line description.")
        return self


class StoredLine(Line):
    token: str | None
    linked_at: str | None
    linked_by: str | None

    @model_validator(mode="after")
    def consistent_link(self):
        if self.token is None:
            if self.linked_at is not None or self.linked_by is not None:
                raise ValueError("Unexpected link metadata.")
        elif not self.linked_at or not self.linked_by:
            raise ValueError("Incomplete link.")
        return self


class Choose(Strict):
    revision: int = Field(ge=0)
    token: str = Field(min_length=1, max_length=80)


class Batch(Strict):
    revision: int = Field(ge=0)
    ids: list[Key] = Field(min_length=1, max_length=100)


class BankExpense(Strict):
    revision: int = Field(ge=0)
    id: Key
    party: books.Text
    category: books.Category
    approved: bool


def parse(raw):
    if len(raw) > LIMIT:
        raise HTTPException(413, "Statement limit is 512 KiB.")
    try:
        rows = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if next(rows, []) != HEADER:
            raise ValueError("Expected bank_id,date,description,amount in that order.")
        parsed = []
        for i, row in enumerate(rows, 2):
            if i > 501:
                raise ValueError("Import at most 500 lines at once.")
            if len(row) != 4 or not re.fullmatch(r"[+-]?\d{1,10}(?:\.\d{1,2})?", row[3].strip()):
                raise ValueError(f"Check the four columns and signed USD amount in row {i}.")
            try:
                parsed.append(
                    Line(
                        bank_id=row[0].strip(),
                        posted=row[1].strip(),
                        description=row[2].strip(),
                        amount=int(Decimal(row[3].strip()) * 100),
                    )
                )
            except ValueError:
                raise ValueError(
                    f"Check ID, posted date, description and nonzero dollar amount in row {i}."
                ) from None
        if not parsed:
            raise ValueError("Add at least one statement line below the header.")
        return parsed
    except (UnicodeError, csv.Error):
        raise HTTPException(422, "Choose a valid UTF-8 CSV statement.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def insert(store, book, items):
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        count = 0
        for line in items:
            old = db.execute(
                "SELECT posted, description, amount FROM bank_rows WHERE book=? AND bank_id=?",
                (book, line.bank_id),
            ).fetchone()
            values = (line.posted, line.description, line.amount)
            if old:
                if tuple(old) != values:
                    raise Conflict(
                        f"Bank ID {line.bank_id} was used with different details. No new lines were saved."
                    )
                continue
            db.execute(
                "INSERT INTO bank_rows (book,bank_id,posted,description,amount) VALUES(?,?,?,?,?)",
                (book, line.bank_id, *values),
            )
            count += 1
        if count:
            books.log(db, book, None, f"Imported {count} statement lines for review.")
    return {"added": count, "reused": len(items) - count}


def example(store):
    # Derive the dates from the seeded book, so reloading on another day is stable.
    ids = ("EXP-3459", "EXP-3460", "EXP-3458", "INV-8279")
    lines = []
    with store.connection() as db:
        for i, rid in enumerate(ids, 1):
            r = db.execute(
                """SELECT p.paid_on,r.party,r.kind,p.amount FROM payments p
            JOIN records r ON p.book=r.book AND p.record=r.id WHERE p.book='demo' AND p.token=?""",
                ("tx_" + rid,),
            ).fetchone()
            if not r:
                raise Conflict("Reset the demo to restore the example records.")
            lines.append(
                Line(
                    bank_id=f"ST-00{i}",
                    posted=r["paid_on"],
                    description=f"{r['party']} · {rid}",
                    amount=r["amount"] * (1 if r["kind"] == "invoice" else -1),
                )
            )
    lines.append(
        Line(
            bank_id="ST-005",
            posted=lines[0].posted,
            description="Monthly account fee",
            amount=-1250,
        )
    )
    return insert(store, "demo", lines)


def matches(line, net, paid_on):
    return (
        line["amount"] == net
        and abs((books.day(line["posted"]) - books.day(paid_on)).days) <= WINDOW
    )


def payments(db, book):
    for p in db.execute(
        """SELECT p.record,p.token,p.paid_on,p.payout,p.fee,p.amount,r.party,
        (CASE WHEN r.kind='invoice' THEN p.amount-p.fee ELSE -p.amount END) AS net,
        b.bank_id FROM payments p JOIN records r ON p.book=r.book AND p.record=r.id
        LEFT JOIN corrections c ON p.book=c.book AND p.token=c.token
        LEFT JOIN bank_rows b ON p.book=b.book AND p.token=b.token
        WHERE p.book=? AND c.token IS NULL ORDER BY p.paid_on DESC, p.token""",
        (book,),
    ):
        yield dict(p)


def review(store, book):
    with store.connection() as db:
        db.execute("BEGIN")
        revision = db.execute("SELECT revision FROM books WHERE book=?", (book,)).fetchone()[0]
        rows = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM bank_rows WHERE book=? ORDER BY posted DESC,bank_id", (book,)
            )
        ]
        ledger = list(payments(db, book)) if rows else []
    start = min((r["posted"] for r in rows), default=None)
    end = rows[0]["posted"] if rows else None
    free = defaultdict(list)
    by_token = {}
    ledger_only = []
    for p in ledger:
        by_token[p["token"]] = p
        if not p["bank_id"]:
            free[p["net"]].append(p)
            if start <= p["paid_on"] <= end:
                ledger_only.append(p)
    for row in rows:
        row["linked"] = by_token.get(row["token"])
        options = []
        if not row["token"]:
            for p in free[row["amount"]]:
                if not matches(row, p["net"], p["paid_on"]):
                    continue
                desc = row["description"].casefold()
                ref = any(
                    re.search(r"(?<![\w-])" + re.escape(v.casefold()) + r"(?![\w-])", desc)
                    for v in [p["record"], p["payout"]]
                    if v
                )
                party = p["party"].casefold() in desc
                days = abs((books.day(row["posted"]) - books.day(p["paid_on"])).days)
                options.append(
                    {
                        **p,
                        "basis": "Reference" if ref else "Name" if party else "Amount only",
                        "difference": days,
                    }
                )
            options.sort(
                key=lambda x: (
                    ["Reference", "Name", "Amount only"].index(x["basis"]),
                    x["difference"],
                    x["token"],
                )
            )
        row["candidates"] = options
        row["status"] = (
            "matched"
            if row["linked"]
            else "missing"
            if not options
            else "suggested"
            if len(options) == 1 and options[0]["basis"] != "Amount only"
            else "review"
        )
    linked = [r for r in rows if r["linked"]]
    return {
        "revision": revision,
        "rows": rows,
        "start": start,
        "end": end,
        "matched": len(linked),
        "total": sum(r["amount"] for r in rows),
        "cleared": sum(r["amount"] for r in linked),
        "outstanding": sum(abs(r["amount"]) for r in rows if not r["linked"]),
        "ledger_only": ledger_only,
    }


def resolve(store, book, bid, action, data):
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM bank_rows WHERE book=? AND bank_id=?", (book, bid)
        ).fetchone()
        if not row:
            raise Missing("Unknown bank reference.")
        if row["token"] and action == "link" and row["token"] == data.token:
            return {"changed": False}
        books.ensure_revision(db, book, data.revision)
        if action == "unlink":
            if row["token"] != data.token:
                raise Conflict("That match has changed. Refresh the statement.")
            rid = db.execute(
                "SELECT record FROM payments WHERE book=? AND token=?", (book, data.token)
            ).fetchone()[0]
            db.execute(
                "UPDATE bank_rows SET token=NULL,linked_by=NULL,linked_at=NULL WHERE book=? AND bank_id=?",
                (book, bid),
            )
            books.log(db, book, rid, f"Unlinked bank line {bid} from payment {data.token}.")
            return {"changed": True}
        if row["token"]:
            raise Conflict("Unlink the previous match first.")
        if action == "expense":
            if not data.approved or row["amount"] >= 0:
                raise Conflict("Approve a debit to create a paid expense.")
            if any(
                matches(row, p["net"], p["paid_on"]) and not p["bank_id"]
                for p in payments(db, book)
            ):
                raise Conflict("Review the matching payments before creating an expense.")
            rid = data.id
            entry = books.Record(
                id=rid,
                party=data.party,
                kind="expense",
                category=data.category,
                amount=-row["amount"],
                paid=True,
                issued=row["posted"],
                due=row["posted"],
                detail="Bank reference " + bid,
            )
            books.insert_record(db, book, entry)
            token = "initial:" + rid
        else:
            payment = next((p for p in payments(db, book) if p["token"] == data.token), None)
            if (
                not payment
                or payment["bank_id"]
                or not matches(row, payment["net"], payment["paid_on"])
            ):
                raise Conflict(
                    "Choose an unmatched payment of the same signed net amount within three days."
                )
            rid, token = payment["record"], payment["token"]
        db.execute(
            "UPDATE bank_rows SET token=?,linked_at=?,linked_by=? WHERE book=? AND bank_id=?",
            (token, now(), access.actor.get(), book, bid),
        )
        books.log(db, book, rid, f"Linked bank line {bid} to payment {token}.")
        return {"changed": True, "record": rid}


def summary(store, book):
    report = review(store, book)
    rows = report["rows"]
    return {
        "book": book,
        "count": len(rows),
        "matched": report["matched"],
        "unmatched": len(rows) - report["matched"],
        "unmatched_absolute_cents": report["outstanding"],
        "net_statement_cents": report["total"],
        "net_matched_cents": report["cleared"],
        "no_candidate": sum(r["status"] == "missing" for r in rows),
        "ambiguous": sum(r["status"] == "review" for r in rows),
        "ledger_only": len(report["ledger_only"]),
    }


def confirm_batch(store, book, data):
    """Only exact references, never amount-only guesses. All links commit together."""
    report = review(store, book)
    if data.revision != report["revision"]:
        raise Conflict("Refresh the statement before reviewing matches.")
    counts = defaultdict(int)
    for row in report["rows"]:
        for p in row["candidates"]:
            counts[p["token"]] += 1
    safe = {
        r["bank_id"]: r["candidates"][0]
        for r in report["rows"]
        if r["status"] == "suggested"
        and r["candidates"][0]["basis"] == "Reference"
        and counts[r["candidates"][0]["token"]] == 1
    }
    if len(set(data.ids)) != len(data.ids) or not set(data.ids) <= safe.keys():
        raise Conflict("Select unique statement lines with one exact, uncontested reference each.")
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        books.ensure_revision(db, book, data.revision)
        for bid in data.ids:
            p = safe[bid]
            db.execute(
                "UPDATE bank_rows SET token=?,linked_at=?,linked_by=? WHERE book=? AND bank_id=?",
                (p["token"], now(), access.actor.get(), book, bid),
            )
            books.log(
                db, book, p["record"], f"Confirmed bank line {bid} against payment {p['token']}."
            )
    return {"confirmed": len(data.ids)}


def routes(store):
    api = APIRouter(prefix="/api/books/{book}/bank", tags=["Bank reconciliation"])

    @api.get("")
    def get(book: books.Scope):
        return review(store(), book)

    @api.post("/confirm")
    def confirm(book: books.Scope, data: Batch):
        return confirm_batch(store(), book, data)

    @api.post("/example")
    def sample(book: books.Scope):
        if book != "demo":
            raise HTTPException(403, "Sample statements belong to the practice book.")
        return example(store())

    @api.post("/import")
    def upload(book: books.Scope, file: UploadFile):
        if access.demo():
            raise HTTPException(403, "Use the fictional statement online.")
        return insert(store(), book, parse(file.file.read(LIMIT + 1)))

    @api.get("/template.csv")
    def template(book: books.Scope):
        return Response(",".join(HEADER) + "\r\n", media_type="text/csv")

    @api.post("/{bid}/link")
    def link(book: books.Scope, bid: Key, data: Choose):
        return resolve(store(), book, bid, "link", data)

    @api.post("/{bid}/unlink")
    def unlink(book: books.Scope, bid: Key, data: Choose):
        return resolve(store(), book, bid, "unlink", data)

    @api.post("/{bid}/expense")
    def expense(book: books.Scope, bid: Key, data: BankExpense):
        return resolve(store(), book, bid, "expense", data)

    @api.get("/report.csv")
    def export(book: books.Scope):
        out = io.StringIO(newline="")
        w = csv.writer(out)
        w.writerow([*HEADER, "status", "record", "reviewer", "linked_at"])
        for row in review(store(), book)["rows"]:
            w.writerow(
                [
                    row["bank_id"],
                    row["posted"],
                    safe_cell(row["description"]),
                    f"{Decimal(row['amount']) / 100:.2f}",
                    row["status"],
                    (row["linked"] or {}).get("record"),
                    row["linked_by"],
                    row["linked_at"],
                ]
            )
        return Response(
            out.getvalue().encode("utf-8-sig"),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=bank-review.csv"},
        )

    return api
