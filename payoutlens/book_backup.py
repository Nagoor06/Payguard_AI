"""Manual private snapshots of the business ledger. Never serialize the practice data or SQL."""

import argparse
import base64
import hashlib
import io
import re
import zipfile
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

import access
import bank
import books
import cloud
import recurring
from database import Conflict, Store
from engine import Key, Strict


class Entry(books.Record):
    @model_validator(mode="after")
    def history_separate(self):
        if self.paid or self.accept_similar:
            raise ValueError("Payments must be in their own list.")
        return self


class Receipt(Strict):
    token: str = Field(pattern=r"^(initial:)?[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
    record: Key
    paid_on: books.Day
    amount: books.Cents
    payout: Key | None
    fee: books.Nonnegative


class Event(Strict):
    revision: int = Field(ge=1)
    stamp: str = Field(max_length=40)
    record: Key | None
    description: str = Field(max_length=256)


class Plan(Strict):
    name: books.Text
    assumptions: books.Scenario


class Reversal(Strict):
    token: str
    request_id: Key
    reason: str = Field(min_length=1, max_length=120)
    stamp: str = Field(max_length=40)
    username: str = Field(max_length=40)


class ImageFile(Strict):
    record: Key
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    image: str

    def content(self):
        raw = base64.b64decode(self.image, validate=True)
        if len(raw) > 4 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != self.digest:
            raise ValueError("Receipt image integrity mismatch.")
        return raw


class Snapshot(Strict):
    schema_version: Literal[1, 2, 3] = 3
    bill_rules: list[recurring.StoredRule] = Field(default_factory=list)
    bank_rows: list[bank.StoredLine] = Field(default_factory=list)
    corrections: list[Reversal] = Field(default_factory=list)
    evidence: list[ImageFile] = Field(default_factory=list)
    profile: books.Settings
    records: list[Entry]
    payments: list[Receipt]
    events: list[Event]
    plans: list[Plan]

    @model_validator(mode="after")
    def check(self):
        if len(self.events) != self.profile.revision or any(
            e.revision != i for i, e in enumerate(self.events, 1)
        ):
            raise ValueError("Incomplete activity history.")
        by_id = {r.id: r for r in self.records}
        balance = {r.id: r.amount for r in self.records}
        for evidence in self.evidence:
            if evidence.record not in by_id or by_id[evidence.record].kind != "expense":
                raise ValueError("Unexpected receipt reference.")
            evidence.content()
        void = {r.token for r in self.corrections}
        if not void <= {p.token for p in self.payments}:
            raise ValueError("Unknown reversed payment.")
        used = set()
        for p in self.payments:
            r = by_id.get(p.record)
            if not r or not books.day(r.issued) <= books.day(p.paid_on) <= books.today():
                raise ValueError("Invalid payment date or reference.")
            if p.token not in void:
                balance[p.record] -= p.amount
                if p.payout and p.payout in used:
                    raise ValueError("Duplicate active payout.")
                if p.payout:
                    used.add(p.payout)
            if balance[p.record] < 0 or p.fee >= p.amount or (p.fee and not p.payout):
                raise ValueError("Payment or fee out of range.")
            if p.payout and (p.amount != r.amount or r.kind != "invoice"):
                raise ValueError("Invalid linked payout.")
        active = {p.token: p for p in self.payments if p.token not in void}
        linked = set()
        for row in self.bank_rows:
            if row.token is None:
                continue
            p = active.get(row.token)
            if not p or p.token in linked:
                raise ValueError("Invalid bank link.")
            net = p.amount - p.fee if by_id[p.record].kind == "invoice" else -p.amount
            if not bank.matches(row.model_dump(), net, p.paid_on):
                raise ValueError("Inconsistent bank amount or posting date.")
            linked.add(p.token)
        return self


def capture(store):
    with store.connection() as db:
        db.execute("BEGIN")

        def rows(table):
            # Table names are code constants. Return columns without scope.
            values = []
            for row in db.execute(f"SELECT * FROM {table} WHERE book='business' ORDER BY rowid"):
                values.append({k: row[k] for k in row.keys() if k != "book"})
            return values

        return Snapshot(
            profile=rows("books")[0],
            bill_rules=rows("bill_rules"),
            bank_rows=rows("bank_rows"),
            corrections=rows("corrections"),
            evidence=[
                {**e, "image": base64.b64encode(e["image"]).decode()} for e in rows("evidence")
            ],
            records=rows("records"),
            payments=rows("payments"),
            events=rows("book_events"),
            plans=[
                Plan(
                    name=r["name"], assumptions=books.Scenario.model_validate_json(r["assumptions"])
                )
                for r in rows("plans")
            ],
        )


def bucket_info():
    bucket, prefix = cloud.config()
    if not bucket:
        raise ValueError("S3 is off. Configure PAYOUT_S3_BUCKET and an AWS profile first.")
    return bucket, prefix + "/finance/"


def backup(store, s3=None):
    bucket, root = bucket_info()
    doc = capture(store)
    raw = doc.model_dump_json().encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr(zipfile.ZipInfo("ledger.json"), raw, compress_type=zipfile.ZIP_DEFLATED)
    body = stream.getvalue()
    if max(len(raw), len(body)) > cloud.LIMIT:
        raise ValueError("Snapshot exceeds the 40 MiB restore limit.")
    rev = doc.profile.revision
    key = f"{root}ledger-r{rev:010d}-{hashlib.sha256(body).hexdigest()}.zip"
    api = s3 or cloud.client()
    cloud.put(api, bucket, key, body)
    cloud.verify_read(api, bucket, key)
    return {"revision": rev, "key": key}


def match_key(root, key):
    return re.fullmatch(re.escape(root) + r"ledger-r(\d{10})-[0-9a-f]{64}\.zip", key)


def catalog(s3=None):
    bucket, root = bucket_info()
    api = s3 or cloud.client()
    return sorted(
        [
            r["Key"]
            for page in api.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=root)
            for r in page.get("Contents", [])
            if match_key(root, r["Key"])
        ],
        reverse=True,
    )


def restore(store, key, s3=None):
    bucket, root = bucket_info()
    m = match_key(root, key)
    if not m:
        raise ValueError("Choose an exact snapshot key from the configured prefix.")
    body = cloud.verify_read(s3 or cloud.client(), bucket, key)
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        if z.namelist() != ["ledger.json"] or z.getinfo("ledger.json").file_size > cloud.LIMIT:
            raise ValueError("Invalid finance snapshot.")
        doc = Snapshot.model_validate_json(z.read("ledger.json"))
    p = doc.profile
    if int(m[1]) != p.revision:
        raise ValueError("Unexpected revision.")
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT revision FROM books WHERE book='business'").fetchone()[0] or any(
            db.execute(f"SELECT 1 FROM {t} WHERE book='business' LIMIT 1").fetchone()
            for t in ("bill_rules", "bank_rows", "records", "payments", "book_events", "plans")
        ):
            raise Conflict("Choose an empty destination. Restore cannot overwrite a business.")
        db.execute(
            "UPDATE books SET name=?, opening=?, reserve=?, revision=? WHERE book='business'",
            (p.name, p.opening, p.reserve, p.revision),
        )
        db.executemany(
            "INSERT INTO records VALUES('business',?,?,?,?,?,?,?,?)",
            [
                (r.id, r.kind, r.party, r.detail, r.issued, r.due, r.amount, r.category)
                for r in doc.records
            ],
        )
        db.executemany(
            "INSERT INTO payments VALUES('business',?,?,?,?,?,?)",
            [(r.token, r.record, r.paid_on, r.amount, r.payout, r.fee) for r in doc.payments],
        )
        db.executemany(
            "INSERT INTO book_events VALUES('business',?,?,?,?)",
            [(r.revision, r.stamp, r.record, r.description) for r in doc.events],
        )
        db.executemany(
            "INSERT INTO plans VALUES('business',?,?)",
            [(r.name, r.assumptions.model_dump_json()) for r in doc.plans],
        )
        db.executemany(
            "INSERT INTO corrections VALUES('business',?,?,?,?,?)",
            [(r.token, r.request_id, r.reason, r.stamp, r.username) for r in doc.corrections],
        )
        db.executemany(
            "INSERT INTO evidence VALUES('business',?,?,?)",
            [(r.record, r.digest, r.content()) for r in doc.evidence],
        )
        db.executemany(
            "INSERT INTO bank_rows VALUES('business',?,?,?,?,?,?,?)",
            [
                (r.bank_id, r.posted, r.description, r.amount, r.token, r.linked_at, r.linked_by)
                for r in doc.bank_rows
            ],
        )
        db.executemany(
            "INSERT INTO bill_rules VALUES('business',?,?,?,?,?,?,?,?)",
            [
                (r.id, r.party, r.category, r.amount, r.cadence, r.anchor, r.next_due, r.active)
                for r in doc.bill_rules
            ],
        )
        recurring.seed_notices(db, books.today())
    return p.revision


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true")
    group.add_argument("--backup", action="store_true")
    group.add_argument("--restore", metavar="KEY")
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--company", default="home", help="Local company ID or home")
    args = parser.parse_args()
    try:
        company_file = access.file_for(args.company)
    except ValueError:
        parser.error("Invalid company ID.")
    access.current.set(args.company)
    if args.list:
        for item in catalog():
            print(item)
    elif args.backup:
        print(backup(Store(company_file))["key"])
    else:
        if not args.destination or args.destination.exists():
            parser.error("Provide --destination with a new database path.")
        print("Recovered business revision", restore(Store(args.destination), args.restore))
