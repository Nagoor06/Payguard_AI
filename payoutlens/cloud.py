"""Optional private S3 backups with durable retries and non-overwriting restore."""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import threading
import time
import zipfile
from functools import lru_cache
from typing import Literal

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from pydantic import Field, TypeAdapter

import access
import transfers
from database import Conflict, Store, now
from engine import Key, Strict, Submission, analyze

LOCK = threading.Lock()
LIMIT = 40 * 1024 * 1024


def config():
    bucket = os.getenv("PAYOUT_S3_BUCKET", "").strip()
    prefix = os.getenv("PAYOUT_S3_PREFIX", "payoutlens").strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", prefix):
        raise ValueError("Use a single alphanumeric S3 prefix with optional dashes or underscores.")
    if access.demo():
        return "", prefix
    company = access.current.get()
    if company != "home":
        prefix += "/companies/" + company
    return bucket, prefix


def destination():
    bucket, prefix = config()
    return f"{bucket}/{prefix}" if bucket else ""


@lru_cache(maxsize=1)
def client():
    return boto3.client(
        "s3",
        config=Config(
            signature_version="s3v4",
            connect_timeout=4,
            read_timeout=15,
            retries={"max_attempts": 2, "mode": "standard"},
        ),
    )


def status(store, key=None):
    target = destination()
    with store.connection() as db:
        rows = db.execute(
            """SELECT p.revision, a.backed_up_revision, a.target, a.error,
                            a.completed_at FROM archives a JOIN payouts p USING(payout_id)
                            WHERE (? IS NULL OR p.payout_id=?)""",
            (key, key),
        ).fetchall()
    done = [r for r in rows if r["target"] == target and r["backed_up_revision"] == r["revision"]]
    failed = [r for r in rows if r["error"] and r["target"] == target]
    return dict(
        configured=bool(target),
        eligible=len(rows),
        synced=len(done),
        pending=len(rows) - len(done) if target else 0,
        failed=len(failed),
        error=failed[0]["error"] if failed else None,
        last_sync=max((r["completed_at"] for r in done), default=None),
    )


def bundle(store, payout_id):
    model, meta, history = store.get(payout_id)
    raw, suffix = store.original(payout_id)
    state = {
        "format": 1,
        "payout": model.model_dump(),
        "origin": meta["origin"],
        "revision": meta["revision"],
        "events": history,
    }
    parts = {
        "snapshot.json": json.dumps(state, sort_keys=True).encode(),
        "original." + suffix: raw,
        "report.csv": transfers.report(model, analyze(model), meta, history),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, data in parts.items():
            # A fixed timestamp makes a retry byte-for-byte identical.
            z.writestr(zipfile.ZipInfo(name), data)
    if buffer.tell() > LIMIT:
        raise ValueError("Archive exceeds the restore size limit.")
    return buffer.getvalue(), meta["revision"]


def verify_read(s3, bucket, key):
    obj = s3.get_object(Bucket=bucket, Key=key)
    stream = obj["Body"]
    try:
        data = stream.read(LIMIT + 1)
    finally:
        stream.close()
    if len(data) > LIMIT or not key.endswith("-" + hashlib.sha256(data).hexdigest() + ".zip"):
        raise ValueError("Backup integrity check failed.")
    return data


def put(s3, bucket, key, data):
    try:
        s3.put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            ContentType="application/zip",
            IfNoneMatch="*",
            ServerSideEncryption="AES256",
            ChecksumSHA256=base64.b64encode(hashlib.sha256(data).digest()).decode(),
        )
    except ClientError as exc:
        if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
            raise
        # The preceding PUT may have succeeded even if its response was lost.
        verify_read(s3, bucket, key)


def sync(store, force=False, s3=None):
    """No network I/O inside a SQLite write transaction. Only the latest revision is due."""
    target = destination()
    if not target or not LOCK.acquire(blocking=False):
        return status(store)
    try:
        bucket, prefix = config()
        with store.connection() as db:
            jobs = db.execute(
                """SELECT a.payout_id, a.attempts FROM archives a
              JOIN payouts p USING(payout_id)
              WHERE (a.target<>? OR a.backed_up_revision<p.revision)
                AND (? OR a.next_try<=? OR a.target<>?) ORDER BY a.next_try,a.rowid LIMIT 12""",
                (target, int(force), time.time(), target),
            ).fetchall()
        for job in jobs:
            pid = job["payout_id"]
            try:
                data, version = bundle(store, pid)
                key = f"{prefix}/{pid}/r{version:010d}-{hashlib.sha256(data).hexdigest()}.zip"
                put(s3 if s3 is not None else client(), bucket, key, data)
                with store.connection() as db:
                    db.execute(
                        """UPDATE archives SET target=?, object_key=?, backed_up_revision=?,
                       completed_at=?, attempts=0, next_try=0, error=NULL WHERE payout_id=?""",
                        (target, key, version, now(), pid),
                    )
            except Exception as exc:
                # Keep the durable job and avoid exposing credentials or upstream responses.
                delay = min(900, 10 * 2 ** min(job["attempts"], 7))
                with store.connection() as db:
                    db.execute(
                        """UPDATE archives SET backed_up_revision=CASE WHEN target=? THEN
                       backed_up_revision ELSE -1 END, target=?, attempts=attempts+1, next_try=?, error=?
                       WHERE payout_id=?""",
                        (target, target, time.time() + delay, type(exc).__name__, pid),
                    )
        return status(store)
    finally:
        LOCK.release()


class Event(Strict):
    at: str = Field(max_length=64)
    action: Literal["created", "reviewed", "follow_up", "open"]
    note: str = Field(max_length=1000)


class Snapshot(Strict):
    format: Literal[1]
    payout: Submission
    origin: Literal["csv", "json", "entry", "sandbox"]
    revision: int = Field(ge=0)
    events: list[Event] = Field(min_length=1)


def catalog(s3=None):
    bucket, prefix = config()
    if not bucket:
        raise ValueError("Set PAYOUT_S3_BUCKET first.")
    api = s3 if s3 is not None else client()
    pattern = re.compile(re.escape(prefix) + r"/([a-zA-Z0-9_-]{1,64})/r(\d{10})-[0-9a-f]{64}\.zip")
    entries = []
    for page in api.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix + "/"):
        for obj in page.get("Contents", []):
            m = pattern.fullmatch(obj["Key"])
            if m:
                entries.append((m[1], int(m[2]), obj["Key"]))
    return sorted(entries)


def restore(store, pid, s3=None):
    """Restore the latest unambiguous snapshot only into an empty ID."""
    TypeAdapter(Key).validate_python(pid)
    matching = [(n, k) for p, n, k in catalog(s3) if p == pid]
    if not matching:
        raise ValueError("No archive for that payout ID.")
    version, key = matching[-1]
    if len(matching) > 1 and matching[-2][0] == version:
        raise Conflict("Multiple histories for this ID. Inspect the bucket before restoring.")
    data = verify_read(s3 if s3 is not None else client(), config()[0], key)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if len(z.infolist()) != 3 or any(
            i.compress_type != zipfile.ZIP_STORED for i in z.infolist()
        ):
            raise ValueError("Unsupported archive.")
        snap = Snapshot.model_validate_json(z.read("snapshot.json"))
        suffix = "csv" if snap.origin == "csv" else "json"
        raw = z.read("original." + suffix)
        z.read("report.csv")
    original = transfers.from_csv(raw) if suffix == "csv" else Submission.model_validate_json(raw)
    events = list(reversed(snap.events))
    if (
        snap.payout != original
        or original.payout_id != pid
        or snap.revision != version
        or len(events) != version + 1
        or events[0].action != "created"
        or any(e.action == "created" for e in events[1:])
    ):
        raise ValueError("Backup records do not match the archive.")
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM payouts WHERE payout_id=?", (pid,)).fetchone():
            raise Conflict("Local payout already exists. Restore to a new database instead.")
        db.execute(
            """INSERT INTO payouts(payout_id,name,origin,created_at,payload,bank_cents,
                   finding,state,revision) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                pid,
                original.name,
                snap.origin,
                events[0].at,
                original.model_dump_json(),
                original.bank_cents,
                analyze(original)["status"],
                events[-1].action if version else "open",
                version,
            ),
        )
        db.executemany(
            "INSERT INTO events(payout_id,at,action,note) VALUES(?,?,?,?)",
            [(pid, e.at, e.action, e.note) for e in events],
        )
        db.execute(
            """INSERT INTO archives(payout_id,raw,suffix,target,object_key,backed_up_revision,
                   completed_at) VALUES(?,?,?,?,?,?,?)""",
            (pid, raw, suffix, destination(), key, version, now()),
        )
    return pid


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PayoutLens private backup utilities")
    parser.add_argument("action", choices=["list", "restore", "sync", "status"])
    parser.add_argument("payout_id", nargs="?")
    parser.add_argument("--company", default="home", help="Local company ID or home")
    args = parser.parse_args()
    try:
        company_file = access.file_for(args.company)
    except ValueError:
        parser.error("Invalid company ID.")
    access.current.set(args.company)
    if args.action == "list":
        for pid, revision, key in catalog():
            print(pid, revision, key)
    elif args.action == "restore":
        if not args.payout_id:
            parser.error("Supply a payout ID to restore.")
        print("Restored", restore(Store(company_file), args.payout_id))
    else:
        print(
            json.dumps(
                sync(Store(company_file), force=True)
                if args.action == "sync"
                else status(Store(company_file)),
                indent=2,
            )
        )
