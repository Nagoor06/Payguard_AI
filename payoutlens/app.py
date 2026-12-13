"""PayoutLens HTTP service. Start with python app.py or use the launcher."""

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool

import access
import bank
import book_api
import cloud
import quality
import receipts
import recurring
import sandbox
import transfers
from database import Conflict, Missing, Store
from engine import Key, Strict, Submission, analyze, preview
from guidance import explain, index

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
SAMPLE = json.loads((ROOT / "examples/cafe.json").read_text("utf-8"))
MAX_UPLOAD = 2 * 1024 * 1024


async def archive_loop():
    while True:
        try:
            for org in access.companies():
                previous = access.current.set(org)
                try:
                    await asyncio.to_thread(cloud.sync, db())
                finally:
                    access.current.reset(previous)
        except Exception as exc:
            logging.warning("Archive worker will retry after %s", type(exc).__name__)
        await asyncio.sleep(12)


def reminder_pass():
    for org in access.active_ledgers():
        path = access.file_for(org)
        if path.is_file():
            try:
                recurring.tick(path)
            except Exception as exc:
                logging.warning("Reminders will retry after %s", type(exc).__name__)


async def reminder_loop():
    while True:
        try:
            await asyncio.to_thread(reminder_pass)
        except Exception as exc:
            logging.warning("Reminder scan will retry after %s", type(exc).__name__)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app):
    access.setup()
    if not access.demo():
        db()
    index("")
    jobs = [asyncio.create_task(reminder_loop())]
    if cloud.destination():
        jobs.append(asyncio.create_task(archive_loop()))
    try:
        yield
    finally:
        for task in jobs:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    lifespan=lifespan,
    title="PayoutLens",
    version="5.0.0",
    docs_url=None,
    redoc_url=None,
    description="Business-scoped USD cash planning, billing and payout investigations. JSON amounts are whole cents. "
    "The review log is local. No operation posts changes to external accounts.",
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    + ([access.public_host()] if access.public_host() else []),
)
app.mount("/assets", StaticFiles(directory=WEB), name="assets")
app.mount("/swagger", StaticFiles(directory=ROOT / "vendor/swagger"), name="swagger")


@lru_cache(maxsize=4)
def connect(path):
    return Store(path)


def db():
    return connect(access.file_for(access.current.get()))


app.include_router(access.router)
app.include_router(bank.routes(db))
app.include_router(quality.routes(db))
app.include_router(recurring.routes(db))
app.include_router(book_api.routes(db))
app.include_router(receipts.routes(db))


@app.middleware("http")
async def scoped_request(request: Request, call_next):
    path = request.url.path
    secure = access.public_host()
    host = request.headers.get("host", "").lower()
    if host.split(":")[0] not in ["127.0.0.1", "localhost", "testserver", secure]:
        return JSONResponse({"detail": "Unrecognized host."}, 400)
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin and origin != ("https://" if secure else "http://") + host
        ):
            return JSONResponse({"detail": "Use this PayoutLens site for the action."}, 403)
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > 4 * MAX_UPLOAD:
            return JSONResponse({"detail": "Request too large."}, 413)
    person = None
    if path.startswith("/api/") and path != "/api/health":
        person = await run_in_threadpool(access.identify, request)
        if not access.permitted(person, path, request.method):
            return JSONResponse(
                {
                    "detail": "Action unavailable for this role."
                    if person
                    else "Sign in to continue."
                },
                403 if person else 401,
            )
        expected = request.headers.get("x-pl-company") or request.query_params.get("pl_company")
        if person and expected and expected != person["org"]:
            return JSONResponse(
                {"detail": "Your company changed in another tab. Reload to continue."}, 409
            )
    request.state.person = person
    token = access.current.set(person["org"] if person else "home")
    username = access.actor.set(person["username"] if person else "local")
    try:
        response = await call_next(request)
    finally:
        access.current.reset(token)
        access.actor.reset(username)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    if request.url.path == "/":
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
    return response


@app.exception_handler(Conflict)
async def conflict(request, exc):
    return JSONResponse({"detail": str(exc)}, 409)


@app.exception_handler(Missing)
async def missing(request, exc):
    return JSONResponse({"detail": str(exc)}, 404)


@app.exception_handler(ValidationError)
@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    issues = []
    for err in exc.errors()[:5]:
        key = ".".join(str(x) for x in err["loc"] if x != "body")
        issues.append((key + " — " if key else "") + err["msg"].removeprefix("Value error, "))
    return JSONResponse({"detail": " ".join(issues)}, 422)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(WEB / "index.html")


@app.get("/docs", include_in_schema=False)
def docs():
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title="PayoutLens API",
        swagger_js_url="/swagger/swagger-ui-bundle.js",
        swagger_css_url="/swagger/swagger-ui.css",
        swagger_favicon_url="/assets/mark.svg",
        swagger_ui_parameters={"validatorUrl": None, "persistAuthorization": False},
    )


class PayoutInput(Submission):
    model_config = {"json_schema_extra": {"examples": [SAMPLE]}}


class Review(Strict):
    state: Literal["open", "follow_up", "reviewed"]
    note: str = Field(min_length=1, max_length=1000, pattern=r"\S")
    revision: int = Field(ge=0)


class Question(Strict):
    question: str = Field(min_length=1, max_length=320, pattern=r"\S")
    omit: Key | None = None


class WhatIf(Strict):
    document_id: Key


def inspect(model):
    result = analyze(model)
    return dict(
        payout=model.model_dump(), result=result, sources=index("").search(result["topic"], 1)
    )


def detail(key):
    model, meta, events = db().get(key)
    return {**inspect(model), "meta": meta, "events": events, "backup": cloud.status(db(), key)}


def save(model, origin, response, raw=None):
    created = db().save(model, origin, raw)
    response.status_code = 201 if created else 200
    response.headers["Location"] = "/api/payouts/" + model.payout_id
    return {**detail(model.payout_id), "created": created}


def trial(model, omitted):
    try:
        return preview(model, omitted)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get("/api/health", tags=["Workspace"])
def health():
    """Check persistence and retrieval. Credentials never leave the server."""
    with access.catalog() as conn:
        conn.execute("SELECT 1").fetchone()
    return dict(
        status="ok",
        version=app.version,
        database="SQLite",
        vector=index("").backend,
        temporary=access.demo(),
        tool_configured=bool(os.getenv("PAYOUT_TOOL_MODEL", "").strip()),
        chat_configured=bool(os.getenv("PAYOUT_CHAT_MODEL", "").strip()),
        embedding_configured=bool(os.getenv("PAYOUT_EMBED_MODEL", "").strip()),
        sandbox_configured=sandbox.configured(),
    )


@app.get("/api/payouts", tags=["Workspace"])
def payouts():
    """List saved and example payouts, newest import first."""
    return {"items": db().summaries()}


@app.post("/api/analyze", tags=["Analysis"])
def ephemeral(data: PayoutInput):
    """Analyze a JSON submission without persisting it. All amounts are USD cents."""
    return inspect(data)


@app.post("/api/payouts", tags=["Import"], responses={201: {"description": "New snapshot saved"}})
def create(data: PayoutInput, response: Response):
    """Save an immutable payout. Exact repeats reuse the original. Changed IDs return 409 on reuse."""
    return save(data, "entry", response)


@app.get("/api/template.csv", tags=["Import"])
def template():
    return FileResponse(
        ROOT / "examples/studio.csv", filename="PayoutLens-template.csv", media_type="text/csv"
    )


@app.post("/api/import", tags=["Import"], responses={201: {"description": "New snapshot saved"}})
def upload(file: UploadFile, response: Response):
    """Import one normalized CSV (decimal dollars) or JSON (integer cents), at most 2 MiB."""
    raw = file.file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "The file exceeds 2 MiB.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in (".csv", ".json"):
        raise HTTPException(415, "Upload a .csv or .json file.")
    try:
        model = transfers.from_csv(raw) if ext == ".csv" else Submission.model_validate_json(raw)
    except ValidationError:
        raise
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return save(model, ext[1:], response, raw)


@app.post("/api/sandbox", tags=["Import"], responses={201: {"description": "New snapshot saved"}})
def pull_sandbox(data: sandbox.SandboxRequest, response: Response):
    """Read a Stripe test payout and selected QuickBooks sandbox documents. Supply the bank amount separately."""
    if not sandbox.configured():
        raise HTTPException(503, "Sandbox access is not configured. See the setup instructions.")
    try:
        model = sandbox.pull(data)
    except sandbox.ProviderError as exc:
        raise HTTPException(502, str(exc)) from None
    except ValidationError:
        raise
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return save(model, "sandbox", response)


@app.get("/api/payouts/{payout_id}", tags=["Workspace"])
def get_payout(payout_id: Key):
    """Return the original records, findings, guidance and review events."""
    return detail(payout_id)


@app.post("/api/payouts/{payout_id}/preview", tags=["Analysis"])
def simulate(payout_id: Key, data: WhatIf):
    """Temporarily omit a flagged receipt, without changing the original or writing a review."""
    model, _, _ = db().get(payout_id)
    return {**inspect(trial(model, data.document_id)), "omitted": data.document_id}


@app.post("/api/payouts/{payout_id}/ask", tags=["Analysis"])
def ask(payout_id: Key, data: Question):
    """Look up help notes, explain case evidence and optionally request an Ollama draft."""
    model, _, _ = db().get(payout_id)
    result = analyze(trial(model, data.omit) if data.omit else model)
    return explain(result, data.question)


@app.patch("/api/payouts/{payout_id}/review", tags=["Workspace"])
def review(payout_id: Key, data: Review):
    """Record a local human decision. Send the current meta.revision to avoid overwriting a newer note."""
    db().review(payout_id, data.state, data.note, data.revision)
    return detail(payout_id)


@app.get("/api/payouts/{payout_id}/report.csv", tags=["Export"])
def download_report(payout_id: Key):
    model, meta, log = db().get(payout_id)
    return Response(
        transfers.report(model, analyze(model), meta, log),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{payout_id}-report.csv"'},
    )


@app.get("/api/payouts/{payout_id}/records.json", tags=["Export"])
def download_records(payout_id: Key):
    model, _, _ = db().get(payout_id)
    return Response(
        model.model_dump_json(indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{payout_id}.json"'},
    )


@app.get("/api/payouts/{payout_id}/original", tags=["Export"])
def original(payout_id: Key):
    """Download the original uploaded bytes or the generated input for a manual entry."""
    raw, suffix = db().original(payout_id)
    return Response(
        raw,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{payout_id}-original.{suffix}"'},
    )


@app.get("/api/storage", tags=["Storage"])
def storage():
    """Report the durable queue. No AWS credentials are returned."""
    return cloud.status(db())


@app.post("/api/storage/sync", tags=["Storage"])
def sync():
    """Retry a batch immediately. The worker also retries in the background."""
    if not cloud.destination():
        raise HTTPException(503, "Set PAYOUT_S3_BUCKET in the local environment to enable backups.")
    return cloud.sync(db(), force=True)


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0"
        if access.demo() and (access.public_host() or os.getenv("PAYOUT_CONTAINER") == "1")
        else "127.0.0.1",
        port=int(
            os.getenv("PORT")
            if access.demo() and os.getenv("PORT")
            else os.getenv("PAYOUT_PORT", "8080")
        ),
        access_log=False,
        limit_concurrency=32,
    )
