"""Small-business subledger. All public amounts are integer USD cents."""

import random
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

import access
from database import Conflict, Missing, now
from engine import Cents, Key, Strict, Submission, analyze

Scope = Literal["demo", "business"]
Text = Annotated[str, Field(min_length=1, max_length=85, pattern=r"\S")]
Category = Literal["Payroll", "Operations", "Software", "Marketing", "Travel", "Supplies", "Other"]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Nonnegative = Annotated[int, Field(ge=0, le=10**11)]


def today():
    return date.today()


def day(s):
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ValueError("Enter a valid calendar date.") from None


class Settings(Strict):
    name: Text
    opening: int = Field(ge=-(10**11), le=10**11)
    reserve: Nonnegative
    revision: int = Field(ge=0)


class Record(Strict):
    id: Key
    kind: Literal["invoice", "expense"]
    party: Text
    detail: str = Field(max_length=200, default="")
    issued: Day
    due: Day
    amount: Cents
    category: Category | None = None
    paid: bool = False
    accept_similar: bool = False

    @model_validator(mode="after")
    def check(self):
        if day(self.issued) > today() or day(self.due) < day(self.issued):
            raise ValueError("Issue date must be today or earlier. Due date cannot precede it.")
        if (self.kind == "expense") != bool(self.category):
            raise ValueError("Only expenses require a category.")
        return self


class Payment(Strict):
    key: Key
    amount: Cents
    paid_on: Day
    payout: Key | None = None
    confirm_revision: int | None = Field(default=None, ge=0)

    @field_validator("paid_on")
    @classmethod
    def validate_date(cls, v):
        if day(v) > today():
            raise ValueError("Record only payments already made.")
        return v


class Scenario(Strict):
    days: Literal[14, 30, 60, 90] = 30
    delay: int = Field(default=0, ge=0, le=60)
    collection: int = Field(default=100, ge=0, le=100)
    extra: Nonnegative = 0
    extra_day: int = Field(default=7, ge=1, le=90)

    @model_validator(mode="after")
    def range_check(self):
        if self.extra_day > self.days:
            raise ValueError("Choose an expense day inside the selected horizon.")
        return self


DDL = """
CREATE TABLE IF NOT EXISTS books (
    book TEXT PRIMARY KEY, name TEXT NOT NULL, opening INTEGER NOT NULL,
    reserve INTEGER NOT NULL, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS records (
    book TEXT NOT NULL REFERENCES books(book), id TEXT NOT NULL, kind TEXT NOT NULL,
    party TEXT NOT NULL, detail TEXT NOT NULL, issued TEXT NOT NULL, due TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK(amount>0), category TEXT,
    PRIMARY KEY(book,id));
CREATE TABLE IF NOT EXISTS payments (
    book TEXT NOT NULL, token TEXT NOT NULL, record TEXT NOT NULL, paid_on TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK(amount>0), payout TEXT, fee INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(book,token),
    FOREIGN KEY(book,record) REFERENCES records(book,id));
CREATE TABLE IF NOT EXISTS corrections(
    book TEXT NOT NULL, token TEXT NOT NULL, request_id TEXT NOT NULL, reason TEXT NOT NULL,
    stamp TEXT NOT NULL, username TEXT NOT NULL, PRIMARY KEY(book,token), UNIQUE(book,request_id),
    FOREIGN KEY(book,token) REFERENCES payments(book,token));
CREATE TABLE IF NOT EXISTS evidence(
    book TEXT NOT NULL, record TEXT NOT NULL, digest TEXT NOT NULL, image BLOB NOT NULL,
    PRIMARY KEY(book,record), UNIQUE(book,digest), FOREIGN KEY(book,record) REFERENCES records(book,id));
CREATE INDEX IF NOT EXISTS payments_by_record ON payments(book,record);
CREATE INDEX IF NOT EXISTS records_by_issue ON records(book,issued);
CREATE INDEX IF NOT EXISTS payments_by_date ON payments(book,paid_on);
CREATE INDEX IF NOT EXISTS payments_by_payout ON payments(book,payout) WHERE payout IS NOT NULL;
CREATE INDEX IF NOT EXISTS duplicate_expense ON records(book,amount,issued) WHERE kind='expense';
CREATE TABLE IF NOT EXISTS book_events (
    book TEXT NOT NULL REFERENCES books(book), revision INTEGER NOT NULL,
    stamp TEXT NOT NULL, record TEXT, description TEXT NOT NULL,
    PRIMARY KEY(book,revision));
CREATE TABLE IF NOT EXISTS plans (
    book TEXT NOT NULL REFERENCES books(book), name TEXT NOT NULL,
    assumptions TEXT NOT NULL, PRIMARY KEY(book,name));
"""


def setup(db, seed_day=None):
    # V3's unique payout constraint also blocked corrected historical receipts.
    # Rebuild once in a transaction so immutable history can reference a re-applied payout.
    db.execute("BEGIN IMMEDIATE")
    previous = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='payments'"
    ).fetchone()
    if previous and "UNIQUE(book,payout)" in previous[0].replace(" ", ""):
        db.execute("ALTER TABLE payments RENAME TO prior_payments")
        db.execute(DDL[DDL.index("CREATE TABLE IF NOT EXISTS payments") :].split(";")[0])
        db.execute("INSERT INTO payments SELECT * FROM prior_payments")
        db.execute("DROP TABLE prior_payments")
    db.commit()
    import bank
    import quality
    import recurring

    db.executescript(DDL + bank.DDL + quality.DDL + recurring.DDL)
    db.execute("BEGIN IMMEDIATE")
    db.execute("INSERT OR IGNORE INTO books VALUES('business','My business',0,0,0)")
    if db.execute(
        "INSERT OR IGNORE INTO books VALUES('demo','Northstar Studio',1550000,1800000,0)"
    ).rowcount:
        seed(db, seed_day or today())
    db.commit()


def seed(db, ref):
    """Independent fictional studio. Dates are anchored on first creation, not every login."""
    rng = random.Random(4039)
    clients = [
        "Maple & Co.",
        "Oakline Creative",
        "Forma Labs",
        "Hearth Studio",
        "Brightpath",
        "Evergreen Works",
        "Arcwell",
        "Paper Kite",
    ]
    vendors = [
        ("Payroll", "Studio payroll"),
        ("Operations", "Bridge Properties"),
        ("Software", "Orbit Cloud"),
        ("Marketing", "Beacon Ads"),
        ("Travel", "CityRail"),
        ("Supplies", "Print House"),
    ]
    price = [
        (78500, 123500),
        (35000, 76000),
        (12000, 27000),
        (17000, 39000),
        (4000, 24000),
        (9000, 25000),
    ]

    def stamp(offset):
        return (ref + timedelta(days=offset)).isoformat()

    def row(rid, party, value, issued, due, paid=None, category=None, detail=""):
        db.execute(
            "INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?)",
            (
                "demo",
                rid,
                "expense" if category else "invoice",
                party,
                detail,
                stamp(issued),
                stamp(due),
                value,
                category,
            ),
        )
        if paid is not None:
            db.execute(
                "INSERT INTO payments VALUES(?,?,?,?,?,NULL,0)",
                ("demo", "tx_" + rid, rid, stamp(paid), value),
            )

    for i in range(180):
        offset = -359 + 2 * i
        lag = [4, 0, 2, 7, 1, 3, 2, 4][i % 8] + rng.choice([-1, 0, 1])
        amt = rng.randrange(420, 1280) * 100 if i % 5 else rng.randrange(1350, 2210) * 100
        row(
            f"INV-{8100 + i}",
            clients[i % 8],
            amt,
            offset - lag - 14,
            offset - lag,
            offset,
            None,
            "Design services",
        )
    for i in range(360):
        k = rng.choices(range(6), weights=[24, 19, 19, 11, 12, 15])[0]
        cat, vendor = vendors[k]
        row(
            f"EXP-{3100 + i}",
            vendor,
            rng.randrange(*price[k]) // 25 * 25,
            i - 363,
            i - 359,
            i - 359,
            cat,
            "Studio expense",
        )
    row("EXP-3460", "Orbit Cloud", 89500, -2, -1, -1, "Software", "Annual plan renewal")
    row("INV-41", "Maple & Co.", 10000, -24, -10, None, None, "Brand illustration")
    for i, (customer, amount, due) in enumerate(
        [
            (1, 385000, -16),
            (3, 224000, -8),
            (5, 118000, -3),
            (2, 245000, 2),
            (4, 362000, 6),
            (7, 185000, 9),
            (0, 219500, 15),
            (1, 541000, 24),
            (3, 274500, 37),
            (6, 125000, 50),
        ]
    ):
        row(
            f"INV-{8280 + i}",
            clients[customer],
            amount,
            min(due - 21, -1),
            due,
            None,
            None,
            "Creative services",
        )
    for i, (vendor, amount, due) in enumerate(
        [
            (3, 58000, -2),
            (1, 385000, 3),
            (0, 795000, 6),
            (2, 43200, 12),
            (5, 45500, 19),
            (0, 470000, 28),
            (1, 385000, 33),
            (0, 795000, 36),
            (0, 470000, 58),
        ]
    ):
        row(
            f"BILL-{500 + i}",
            vendors[vendor][1],
            amount,
            min(-1, due - 14),
            due,
            None,
            vendors[vendor][0],
            "Scheduled bill",
        )
    # Choose a believable opening position with a clear stress case in week one.
    change = db.execute("""SELECT SUM(CASE WHEN r.kind='invoice' THEN p.amount ELSE -p.amount END)
       FROM payments p JOIN records r ON p.book=r.book AND p.record=r.id WHERE p.book='demo'""").fetchone()[
        0
    ]
    db.execute(
        "UPDATE books SET opening=?,reserve=? WHERE book='demo'", (2846250 - change, 1800000)
    )


def log(db, book, key, description):
    db.execute("UPDATE books SET revision=revision+1 WHERE book=?", (book,))
    db.execute(
        """INSERT INTO book_events SELECT book,revision,?,?,? FROM books WHERE book=?""",
        (now(), key, description + " · " + access.actor.get(), book),
    )


def configure(store, book, settings):
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "UPDATE books SET name=?,opening=?,reserve=? WHERE book=? AND revision=?",
            (settings.name.strip(), settings.opening, settings.reserve, book, settings.revision),
        ).rowcount:
            raise Conflict("Workspace changed. Refresh and review the latest values.")
        log(db, book, None, "Updated name, opening cash or reserve.")


def create_record(store, book, record, evidence=None):
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        insert_record(db, book, record, evidence)


def ensure_revision(db, book, expected):
    if db.execute("SELECT revision FROM books WHERE book=?", (book,)).fetchone()[0] != expected:
        raise Conflict("Your ledger changed. Refresh and check the latest entries.")


def insert_record(db, book, record, evidence=None):
    """Insert on an existing write transaction, allowing atomic bank links and bill reviews."""
    if db.execute("SELECT 1 FROM records WHERE book=? AND id=?", (book, record.id)).fetchone():
        raise Conflict("That reference is in use. Check the existing record or choose another ID.")
    if record.kind == "expense" and not record.accept_similar:
        candidates = db.execute(
            """SELECT id,party FROM records WHERE book=? AND kind='expense'
            AND amount=? AND issued=?""",
            (book, record.amount, record.issued),
        )
        for r in candidates:
            if r["party"].strip().casefold() == record.party.strip().casefold():
                raise Conflict(
                    f"Possible duplicate of {r['id']}. The vendor, issue date and amount match."
                )
    db.execute(
        "INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?)",
        (
            book,
            record.id,
            record.kind,
            record.party.strip(),
            record.detail.strip(),
            record.issued,
            record.due,
            record.amount,
            record.category,
        ),
    )
    if evidence:
        if record.kind != "expense":
            raise Conflict("A receipt belongs to an expense.")
        digest, content = evidence
        if db.execute(
            "SELECT 1 FROM evidence WHERE book=? AND digest=?", (book, digest)
        ).fetchone():
            raise Conflict("This same receipt image was already recorded.")
        db.execute("INSERT INTO evidence VALUES (?,?,?,?)", (book, record.id, digest, content))
    if record.paid:
        db.execute(
            "INSERT INTO payments VALUES(?,?,?,?,?,NULL,0)",
            (book, "initial:" + record.id, record.id, record.issued, record.amount),
        )
    log(
        db,
        book,
        record.id,
        "Created " + record.kind + (" and recorded full payment." if record.paid else "."),
    )


def record_payment(store, book, rid, payment):
    """BEGIN IMMEDIATE serializes checks and posting. Idempotency tokens survive restarts."""
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT * FROM payments WHERE book=? AND token=?", (book, payment.key)
        ).fetchone()
        if old:
            if (old["record"], old["amount"], old["paid_on"], old["payout"]) == (
                rid,
                payment.amount,
                payment.paid_on,
                payment.payout,
            ):
                return False
            raise Conflict("That payment key was used with different details.")
        item = db.execute("SELECT * FROM records WHERE book=? AND id=?", (book, rid)).fetchone()
        if not item:
            raise Missing("Record not found.")
        paid = db.execute(
            "SELECT COALESCE(SUM(p.amount),0) FROM payments p LEFT JOIN corrections c USING(book,token) WHERE p.book=? AND p.record=? AND c.token IS NULL",
            (book, rid),
        ).fetchone()[0]
        if payment.paid_on < item["issued"] or payment.amount > item["amount"] - paid:
            raise Conflict(
                "Check the payment date and remaining balance. Overpayments are blocked."
            )
        similar = db.execute(
            """SELECT p.token FROM payments p LEFT JOIN corrections c USING(book,token)
            WHERE p.book=? AND p.record=? AND p.amount=? AND p.paid_on=?
            AND c.token IS NULL LIMIT 1""",
            (book, rid, payment.amount, payment.paid_on),
        ).fetchone()
        if similar:
            revision = db.execute("SELECT revision FROM books WHERE book=?", (book,)).fetchone()[0]
            if payment.confirm_revision is None:
                raise Conflict(
                    "Possible duplicate payment. This record already has a payment on that date for the same amount. Confirm only if a second payment occurred."
                )
            if payment.confirm_revision != revision:
                raise Conflict("Payments changed. Reload and verify this receipt again.")
        fee = 0
        if payment.payout:
            source = db.execute(
                "SELECT * FROM payouts WHERE payout_id=?", (payment.payout,)
            ).fetchone()
            if (
                not source
                or (source["origin"] == "sample") != (book == "demo")
                or source["state"] != "reviewed"
                or item["kind"] != "invoice"
                or paid
            ):
                raise Conflict(
                    "Use one fully reviewed payout for an unpaid invoice in the same workspace."
                )
            model = Submission.model_validate_json(source["payload"])
            result = analyze(model)
            if (
                result["status"] != "clear"
                or len(model.charges) != 1
                or result["gross"] != payment.amount
                or item["amount"] != payment.amount
                or not any(d.kind == "Invoice" and d.id == rid for d in model.documents)
            ):
                raise Conflict(
                    "The payout must match this invoice ID and full amount, with all checks passed."
                )
            if db.execute(
                "SELECT 1 FROM payments p LEFT JOIN corrections c USING(book,token) WHERE p.book=? AND p.payout=? AND c.token IS NULL",
                (book, payment.payout),
            ).fetchone():
                raise Conflict("Payout already applied.")
            fee = result["fees"]
        db.execute(
            "INSERT INTO payments VALUES(?,?,?,?,?,?,?)",
            (book, payment.key, rid, payment.paid_on, payment.amount, payment.payout, fee),
        )
        log(
            db,
            book,
            rid,
            "Linked payout " + payment.payout + "."
            if payment.payout
            else ("Confirmed separate same-day payment of " if similar else "Recorded payment of ")
            + str(payment.amount)
            + " cents on "
            + payment.paid_on
            + ".",
        )
        return True


def save_plan(store, book, name, scenario):
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM plans WHERE book=? AND name=?", (book, name)).fetchone():
            raise Conflict("A saved plan already uses this name. Choose a different name.")
        db.execute("INSERT INTO plans VALUES(?,?,?)", (book, name, scenario.model_dump_json()))
        log(db, book, None, "Saved forecast assumptions for " + name + ".")


def load(store, book):
    """Prepare linked documents, cash movements and prior collection delays in one read snapshot."""
    with store.connection() as db:
        db.execute("BEGIN")
        profile = dict(db.execute("SELECT * FROM books WHERE book=?", (book,)).fetchone())
        entries = {
            r["id"]: dict(r, paid=0, payments=[])
            for r in db.execute(
                "SELECT * FROM records WHERE book=? ORDER BY issued DESC, rowid DESC", (book,)
            )
        }
        reversed_payments = {
            x["token"]: dict(x)
            for x in db.execute("SELECT * FROM corrections WHERE book=?", (book,))
        }
        for item in db.execute("SELECT record,digest FROM evidence WHERE book=?", (book,)):
            entries[item["record"]]["receipt"] = item["digest"]
        moves = []
        for payment in db.execute(
            "SELECT * FROM payments WHERE book=? ORDER BY paid_on DESC, rowid DESC", (book,)
        ):
            record = entries[payment["record"]]
            if payment["token"] in reversed_payments:
                record.setdefault("reversed", []).append(
                    {**dict(payment), "correction": reversed_payments[payment["token"]]}
                )
                continue
            record["paid"] += payment["amount"]
            record["payments"].append(dict(payment))
            sign = 1 if record["kind"] == "invoice" else -1
            moves.append(
                dict(
                    date=payment["paid_on"],
                    id=record["id"],
                    party=record["party"],
                    category=record["category"] or "Invoice receipts",
                    value=payment["amount"] * sign,
                )
            )
            if payment["fee"]:
                moves.append(
                    dict(
                        date=payment["paid_on"],
                        id=record["id"],
                        party="Processor fee",
                        category="Processing fees",
                        value=-payment["fee"],
                    )
                )
        rules = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM bill_rules WHERE book=? AND active=1 ORDER BY next_due,id", (book,)
            )
        ]
        bank_open = db.execute(
            "SELECT COUNT(*) FROM bank_rows WHERE book=? AND token IS NULL", (book,)
        ).fetchone()[0]
        plans = [
            dict(
                name=row["name"],
                scenario=Scenario.model_validate_json(row["assumptions"]).model_dump(),
            )
            for row in db.execute("SELECT * FROM plans WHERE book=? ORDER BY rowid DESC", (book,))
        ]
        history = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM book_events WHERE book=? ORDER BY revision DESC LIMIT 50", (book,)
            )
        ]
        valid = db.execute(
            """SELECT p.payout_id,p.payload FROM payouts p WHERE p.finding='clear' AND
            p.state='reviewed' AND (p.origin='sample')=? AND NOT EXISTS (SELECT 1 FROM payments pay LEFT JOIN corrections c USING(book,token)
            WHERE pay.payout=p.payout_id AND pay.book=? AND c.token IS NULL)""",
            (book == "demo", book),
        )
        for row in valid:
            model = Submission.model_validate_json(row["payload"])
            if len(model.charges) == 1:
                for doc in model.documents:
                    item = entries.get(doc.id)
                    if (
                        doc.kind == "Invoice"
                        and item
                        and item["kind"] == "invoice"
                        and not item["paid"]
                        and item["amount"] == doc.cents
                    ):
                        item.setdefault("links", []).append(
                            {"id": row["payout_id"], "fee": model.charges[0].fee_cents}
                        )
    import recurring

    ref = today()
    return {
        **assemble(profile, list(entries.values()), moves, plans, history, ref),
        "recurring": rules,
        "scheduled": recurring.upcoming(rules, ref),
        "bank_open": bank_open,
    }


def assemble(profile, entries, moves, plans, history, ref):
    lags = defaultdict(list)
    for item in entries:
        item["balance"] = item["amount"] - item["paid"]
        overdue = (ref - day(item["due"])).days
        item["late"] = max(0, overdue) if item["balance"] else 0
        item["status"] = (
            "paid"
            if not item["balance"]
            else "overdue"
            if overdue > 0
            else "partial"
            if item["paid"]
            else "open"
        )
        if not item["balance"] and item["kind"] == "invoice":
            paid_on = item["payments"][0]["paid_on"]
            lags[item["party"].casefold()].append(
                (paid_on, max(0, (day(paid_on) - day(item["due"])).days))
            )
    for item in entries:
        if not item["balance"]:
            continue
        due = day(item["due"])
        if item["kind"] == "invoice":
            recent = sorted(lags[item["party"].casefold()], reverse=True)[:12]
            delay = int(median(row[1] for row in recent)) if len(recent) >= 3 else 0
            item.update(lag_days=delay, history_count=len(recent))
            target = ref + timedelta(days=7) if due < ref else due + timedelta(days=delay)
        else:
            target = due
        item["expected"] = max(ref + timedelta(days=1), target).isoformat()
    # Same-category outliers use only earlier records, never the item being scored.
    previous = defaultdict(list)
    for item in sorted(
        (d for d in entries if d["kind"] == "expense" and not d["balance"]),
        key=lambda x: x["issued"],
    ):
        category = item["category"]
        amounts = [n for s, n in previous[category][-40:] if s < item["issued"]][-24:]
        if len(amounts) >= 6:
            center = int(median(amounts))
            mad = int(median(abs(n - center) for n in amounts))
            if item["amount"] > center + max(3 * mad * 1.4826, center * 0.6, 10000):
                item["unusual"] = {"median": center, "samples": len(amounts), "mad": mad}
        previous[category].append((item["issued"], item["amount"]))
    return dict(
        profile=profile,
        today=ref.isoformat(),
        records=entries,
        movements=moves,
        plans=plans,
        activity=history,
        cash=profile["opening"] + sum(m["value"] for m in moves),
    )


def summarize(data, days):
    ref = day(data["today"])
    byday = defaultdict(lambda: [0, 0])
    categories = Counter()
    first = ref - timedelta(days=days - 1)
    for m in data["movements"]:
        when = day(m["date"])
        byday[when][int(m["value"] < 0)] += abs(m["value"])
        if first <= when <= ref and m["value"] < 0:
            categories[m["category"]] += abs(m["value"])
    items = data["records"]
    incoming = [r for r in items if r["kind"] == "invoice" and r["balance"]]
    bills = [r for r in items if r["kind"] == "expense" and r["balance"]]
    cash = data["cash"]
    series = []
    for i in range(days * 2):
        t = ref - timedelta(days=i)
        inflow, outflow = byday[t]
        series.append(dict(date=t.isoformat(), income=inflow, spend=outflow, cash=cash))
        cash += outflow - inflow
    series.reverse()

    def totals(bucket):
        return {k: sum(row[k] for row in bucket) for k in ["income", "spend"]}

    return dict(
        days=days,
        series=series[days:],
        totals=totals(series[days:]),
        previous=totals(series[:days]),
        categories=dict(categories.most_common()),
        open_invoices=sum(i["balance"] for i in incoming),
        overdue=sum(i["balance"] for i in incoming if i["late"]),
        open_bills=sum(i["balance"] for i in bills),
        over_count=sum(int(i["late"] > 0) for i in incoming),
    )


def forecast(data, scenario):
    """Scenario amounts are recomputed from the open balances, never written to the ledger."""
    ref = day(data["today"])
    stop = ref + timedelta(days=scenario.days)
    flows = defaultdict(list)
    for r in data["records"]:
        if not r["balance"]:
            continue
        when = day(r["expected"])
        value = -r["balance"]
        if r["kind"] == "invoice":
            when += timedelta(days=scenario.delay)
            value = (r["balance"] * scenario.collection + 50) // 100
        if when <= stop and value:
            flows[when].append(dict(id=r["id"], party=r["party"], amount=value))
    for item in data.get("scheduled", []):
        when = max(day(item["date"]), ref + timedelta(days=1))
        if when <= stop:
            flows[when].append(
                dict(id=None, rule=item["rule"], party=item["party"], amount=-item["amount"])
            )
    if scenario.extra:
        flows[ref + timedelta(days=scenario.extra_day)].append(
            dict(id=None, party="One-time cost", amount=-scenario.extra)
        )
    cash = data["cash"]
    rows = []
    for n in range(scenario.days + 1):
        when = ref + timedelta(days=n)
        cash += sum(r["amount"] for r in flows[when])
        rows.append(dict(date=when.isoformat(), cash=cash, events=flows[when]))
    floor = data["profile"]["reserve"]
    breach = next((row["date"] for row in rows if row["cash"] < floor), None)
    return dict(
        series=rows,
        lowest=min(rows, key=lambda row: row["cash"]),
        ending=cash,
        breach=breach,
        reserve=floor,
        scenario=scenario.model_dump(),
    )


def reset_demo(store, revision):
    """Explicitly refresh only the fictional ledger, preserving payout review history."""
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "UPDATE books SET name='Northstar Studio', revision=revision+1 WHERE book='demo' AND revision=?",
            (revision,),
        ).rowcount:
            raise Conflict("Practice data changed. Reload before resetting.")
        for table in (
            "bill_rules",
            "answers",
            "bank_rows",
            "book_events",
            "corrections",
            "evidence",
            "payments",
            "records",
            "plans",
        ):
            db.execute(f"DELETE FROM {table} WHERE book='demo'")
        seed(db, today())


class Correction(Strict):
    token: str = Field(pattern=r"^(initial:)?[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
    key: Key
    reason: str = Field(min_length=4, max_length=120, pattern=r"\S")
    revision: int = Field(ge=0)


def reverse(store, book, rid, data):
    """Restate an erroneous entry. Preserve the original and its fee for inspection."""
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM payments WHERE book=? AND token=? AND record=?", (book, data.token, rid)
        ).fetchone()
        if not row:
            raise Missing("Payment not found in this record.")
        old = db.execute(
            "SELECT * FROM corrections WHERE book=? AND (token=? OR request_id=?)",
            (book, data.token, data.key),
        ).fetchone()
        if old:
            if (old["token"], old["request_id"], old["reason"]) == (
                data.token,
                data.key,
                data.reason.strip(),
            ):
                return False
            raise Conflict("Payment already reversed or correction key already used.")
        if (
            db.execute("SELECT revision FROM books WHERE book=?", (book,)).fetchone()[0]
            != data.revision
        ):
            raise Conflict("The ledger changed. Refresh before reversing a payment.")
        linked = db.execute(
            "SELECT bank_id FROM bank_rows WHERE book=? AND token=?", (book, data.token)
        ).fetchone()
        if linked:
            raise Conflict(
                f"Unlink bank line {linked[0]} in Bank matching before reversing this payment."
            )
        db.execute(
            "INSERT INTO corrections VALUES (?,?,?,?,?,?)",
            (book, data.token, data.key, data.reason.strip(), now(), access.actor.get()),
        )
        log(db, book, rid, "Reversed " + str(row["amount"]) + " cents. " + data.reason.strip())
        return True
