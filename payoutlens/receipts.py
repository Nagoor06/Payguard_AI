"""Scan a draft locally. No image is stored before a separate approval with edited fields."""

import hashlib
import io
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
from pydantic import ValidationError

import access
import books
from engine import Key

LIMIT = 4 * 1024 * 1024
lock = threading.BoundedSemaphore(1)
CATEGORIES = {
    "Supplies": "office supply|office supplies|stationery|paper|toner|notebooks|printer|pens",
    "Software": "software|saas|license|licence|hosting|cloud|subscription",
    "Marketing": "ads|advertising|marketing|flyers|billboard",
    "Travel": "taxi|transit|train|flight|uber|airline|hotel|toll",
    "Operations": "rent|electricity|utility|broadband|internet|water|repairs",
    "Payroll": "payroll|wages",
}


@lru_cache(maxsize=3)
def sample(stamp):
    image = Image.new("RGB", (880, 805), "white")
    draw = ImageDraw.Draw(image)

    def line(y, text, size=37):
        draw.text((61, y), text, fill="#142131", font=ImageFont.load_default(size=size))

    line(57, "HARBOR OFFICE SUPPLIES", 49)
    line(145, "Receipt   01784")
    line(207, "Date   " + stamp)
    for y in [286, 520]:
        draw.line([(62, y), (820, y)], fill="#778493", width=2)
    for y, txt, price in [
        (338, "Printer paper", "$28.50"),
        (411, "Notebooks", "$14.00"),
        (574, "TOTAL", "$42.50"),
    ]:
        size = 45 if y == 574 else 37
        line(y, txt, size)
        draw.text(
            (810, y), price, font=ImageFont.load_default(size=size), fill="#10294b", anchor="rt"
        )
    line(682, "PAID   USD")
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def clean(raw):
    if not 0 < len(raw) <= LIMIT:
        raise HTTPException(413, "Use a JPEG or PNG image up to 4 MiB.")
    try:
        with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG"]) as img:
            if img.width * img.height > 12_000_000 or getattr(img, "is_animated", False):
                raise ValueError()
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((2150, 2150))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=92)
        result = buf.getvalue()
        if len(result) > LIMIT:
            raise HTTPException(413, "Crop the receipt and try again.")
        return result
    except (OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError):
        raise HTTPException(422, "Use a readable PNG or JPEG image up to 12 megapixels.") from None


def extract(raw):
    exe = shutil.which("tesseract")
    if not exe and os.name == "nt":
        candidate = (
            Path(os.environ.get("ProgramFiles", "C:/Program Files"))
            / "Tesseract-OCR"
            / "tesseract.exe"
        )
        if candidate.is_file():
            exe = str(candidate)
    if not exe:
        raise HTTPException(
            503,
            "Install Tesseract OCR with English language data, then restart the app. You can also enter the expense manually.",
        )
    if not lock.acquire(timeout=3):
        raise HTTPException(429, "Another scan is running. Try again shortly.")
    try:
        result = subprocess.run(
            [exe, "stdin", "stdout", "-l", "eng", "--psm", "6"],
            input=raw,
            timeout=20,
            capture_output=True,
            check=True,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
        return result.stdout.decode(errors="replace").strip()[:6000]
    except (subprocess.SubprocessError, OSError):
        raise HTTPException(
            422, "Scan failed. Try a clearer image or check the English OCR installation."
        ) from None
    finally:
        lock.release()


def parse(text):
    lines = [re.sub(r"\s+", " ", s).strip() for s in text.splitlines() if s.strip()]
    party = next(
        (
            x
            for x in lines[:5]
            if len(re.findall("[A-Za-z]", x)) >= 3
            and not re.match(r"receipt\b|invoice\b|date\b|tax\b", x, re.I)
        ),
        "",
    )[:85]
    amount = None
    candidates = set()
    for line in lines:
        if re.search(
            r"\b(grand total|total due|total|amount paid|balance due)\b", line, re.I
        ) and not re.search(r"sub\s*total|tax total|total tax", line, re.I):
            values = re.findall(r"(?<![\d.])(\d+(?:,\d{3})*\.\d\d)(?!\d)", line)
            if values:
                candidates.add(int(Decimal(values[-1].replace(",", "")) * 100))
    if len(candidates) == 1 and not re.search(
        r"[€£₹]|\b(?:EUR|INR|GBP|CAD|AUD|refund|credit note)\b", text, re.I
    ):
        amount = next(iter(candidates))
    when = None
    date_match = re.search(r"\b(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4})\b", text)
    if date_match:
        for fmt in ("%Y-%m-%d", "%m-%d-%Y"):
            try:
                d = datetime.strptime(date_match[0].replace("/", "-"), fmt).date()
                if d <= books.today():
                    when = d.isoformat()
                break
            except ValueError:
                pass
    category = "Other"
    cue = None
    for name, terms in CATEGORIES.items():
        match = re.search(r"\b(?:" + terms + r")\b", text, re.I)
        if match:
            category = name
            cue = match[0]
            break
    return {
        "party": party,
        "amount": amount,
        "issued": when,
        "category": category,
        "cue": cue,
        "text": text,
        "warnings": [
            label
            for key, label in [
                (amount, "Enter the USD total."),
                (when, "Check the purchase date."),
                (party, "Enter a vendor."),
            ]
            if not key
        ],
    }


@lru_cache(maxsize=3)
def demo_scan(stamp):
    return parse(extract(clean(sample(stamp))))


def routes(store):
    router = APIRouter(prefix="/api/books/{book}/receipts", tags=["Receipt review"])

    @router.get("/sample.jpg")
    def example(book: books.Scope):
        return Response(clean(sample(books.today().isoformat())), media_type="image/jpeg")

    @router.post("/example")
    def scan_example(book: books.Scope):
        return demo_scan(books.today().isoformat())

    @router.post("/scan")
    def scan(book: books.Scope, file: UploadFile = File(...)):
        return parse(extract(clean(file.file.read(LIMIT + 1))))

    @router.post("/save", status_code=201)
    def save(
        book: books.Scope,
        record: str = Form(...),
        approved: bool = Form(...),
        file: UploadFile | None = File(None),
        example: bool = Form(False),
    ):
        if not approved:
            raise HTTPException(422, "Review the receipt before saving.")
        if example and file:
            raise HTTPException(422, "Use either the example or a file.")
        if not example and (not file or access.demo()):
            raise HTTPException(403, "Use the built-in sample in the online demo.")
        try:
            entry = books.Record.model_validate_json(record)
        except ValidationError:
            raise HTTPException(
                422, "Check the vendor, reference, dates and positive USD amount."
            ) from None
        if entry.kind != "expense":
            raise HTTPException(422, "Select a bill or expense.")
        raw = clean(sample(books.today().isoformat()) if example else file.file.read(LIMIT + 1))
        digest = hashlib.sha256(raw).hexdigest()
        books.create_record(store(), book, entry, evidence=(digest, raw))
        return {"id": entry.id, "digest": digest}

    @router.get("/{rid}/image")
    def retrieve(book: books.Scope, rid: Key):
        with store().connection() as db:
            row = db.execute(
                "SELECT image FROM evidence WHERE book=? AND record=?", (book, rid)
            ).fetchone()
        if not row:
            raise HTTPException(404, "Receipt unavailable.")
        return Response(bytes(row["image"]), media_type="image/jpeg")

    return router
