"""Repeatable, loopback-only HTTP regression check on disposable guest ledgers."""

import argparse
import asyncio
import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
API = "/api/books/demo/"
DASH = API + "dashboard?days=30"


@contextmanager
def service(root, directory, workers=1, **extra):
    """Start our own isolated process. Never accept an external load target."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("PAYOUT_", "RENDER", "AWS_", "QBO_", "STRIPE_", "REDIS_"))
    }
    env.update(
        PAYOUT_DB=str(directory / "guest.db"),
        PAYOUT_DEMO_ONLY="1",
        PAYOUT_WORKERS=str(workers),
        PORT=str(port),
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        **extra,
    )
    with (directory / "process.log").open("w+") as log:
        proc = subprocess.Popen(
            [sys.executable, "app.py"], cwd=root, env=env, stdout=log, stderr=log
        )
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(300):
                if proc.poll() is not None:
                    raise RuntimeError("Test server stopped during startup")
                try:
                    with opener.open(url + "/api/health", timeout=2) as res:
                        version = json.load(res)
                    if not version["temporary"]:
                        raise RuntimeError("Test server is not disposable")
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Test server did not start")
            yield url, version["version"]
        except BaseException:
            log.seek(0)
            print(log.read()[-1200:], file=sys.stderr)
            raise
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=30)


def describe(samples, elapsed):
    # Nearest rank on successful HTTP requests only. Failures never count as throughput.
    lat = sorted(x[1] for x in samples if x[0] == "ok")

    def pct(p):
        return round(lat[math.ceil(len(lat) * p) - 1] * 1000, 2) if lat else None

    return dict(
        requests=len(samples),
        success=len(lat),
        failures=dict(Counter(x[0] for x in samples if x[0] != "ok")),
        seconds=round(elapsed, 3),
        good_rps=round(len(lat) / elapsed, 2),
        p50_ms=pct(0.5),
        p95_ms=pct(0.95),
        p99_ms=pct(0.99),
        body_bytes=sum(x[2] for x in samples if x[0] == "ok"),
    )


async def exercise(url, users, rounds, mode, burst=False):
    nodes = [url] if isinstance(url, str) else url
    turn = list(range(users))
    clients = [
        httpx.AsyncClient(
            base_url=nodes[0], timeout=30, trust_env=False, headers={"Accept-Encoding": "gzip"}
        )
        for _ in range(users)
    ]
    amounts = [2846250] * users
    days = [None] * users
    try:

        async def send(i, action, cycle=0):
            start = time.perf_counter()
            cli = clients[i]
            if len(nodes) > 1:
                cli.base_url = nodes[turn[i] % len(nodes)]
                turn[i] += 1
            try:
                if action == "session":
                    r = await cli.post("/api/access/demo")
                elif action == "forecast":
                    r = await cli.post(API + "forecast", json={"delay": 7})
                elif action == "risk":
                    r = await cli.get(API + "collection-risk")
                elif action == "record":
                    r = await cli.post(
                        API + "records",
                        json=dict(
                            kind="expense",
                            id=f"BILL-{cycle}",
                            amount=100 + i,
                            party=f"User {i} bill {cycle}",
                            category="Other",
                            paid=True,
                            issued=days[i],
                            due=days[i],
                        ),
                    )
                else:
                    r = await cli.get(DASH)
                latency = time.perf_counter() - start
                if r.status_code != (201 if action == "record" else 200):
                    return (str(r.status_code), latency, 0)
                data = r.json()
                if action == "session":
                    ok = bool(cli.cookies.get("pl_session"))
                elif action == "forecast":
                    ok = data["case"]["lowest"]["cash"] == 1608250
                elif action == "risk":
                    ok = data["available"] and data["metrics"]["train"] == 112
                elif action == "record":
                    ok = data["id"] == f"BILL-{cycle}"
                    amounts[i] -= 100 + i
                else:
                    days[i] = data["today"]
                    ok = data["cash"] == amounts[i] and len(data["records"]) == 561 + (
                        cycle + 1 if action == "verify" else 0
                    )
                return ("ok" if ok else "wrong_data", latency, r.num_bytes_downloaded)
            except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
                return (type(exc).__name__, time.perf_counter() - start, 0)

        async def phase(ops, repeats, who):
            async def visitor(i):
                return [await send(i, op, cycle) for cycle in range(repeats) for op in ops]

            started = time.perf_counter()
            results = await asyncio.gather(*(visitor(i) for i in who))
            return describe([s for group in results for s in group], time.perf_counter() - started)

        # A simultaneous burst tests initial guest creation independently of the read loop.
        batch = users if burst else 12
        enrolled = []
        start = time.perf_counter()
        for n in range(0, users, batch):
            enrolled.extend(
                await asyncio.gather(*(send(i, "session") for i in range(n, min(users, n + batch))))
            )
        elapsed = time.perf_counter() - start
        seen = set()
        for i, (status, latency, size) in enumerate(enrolled):
            if status == "ok":
                cookie = clients[i].cookies.get("pl_session")
                if cookie in seen:
                    enrolled[i] = ("duplicate_session", latency, size)
                seen.add(cookie)
        result = {"enrollment": describe(enrolled, elapsed)}
        active = [i for i, row in enumerate(enrolled) if row[0] == "ok"]
        if active:
            result["first_dashboard"] = await phase(["dashboard"], 1, active)
            operations = {
                "read": ["dashboard", "forecast", "dashboard", "risk", "dashboard"],
                "write": ["record", "verify"],
            }
            result["steady"] = await phase(operations[mode], rounds, active)
        return result
    finally:
        await asyncio.gather(*(c.aclose() for c in clients))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=16)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--burst", action="store_true", help="request all guest sessions at once")
    parser.add_argument("--mode", choices=["read", "write"], default="read")
    parser.add_argument(
        "--check", action="store_true", help="enforce generous CI latency and size budgets"
    )
    args = parser.parse_args()
    if not (1 <= args.users <= 512 and 1 <= args.rounds <= 100 and 1 <= args.workers <= 4):
        parser.error("use 1-512 clients, 1-100 rounds and 1-4 workers")
    with tempfile.TemporaryDirectory() as tmp:
        with service(ROOT, Path(tmp), args.workers) as (url, version):
            result = asyncio.run(exercise(url, args.users, args.rounds, args.mode, args.burst))
    report = dict(
        version=version,
        users=args.users,
        workers=args.workers,
        mode=args.mode,
        rounds=args.rounds,
        burst=args.burst,
        results=result,
    )
    print(json.dumps(report, indent=2))
    if any(x["failures"] for x in result.values()):
        raise SystemExit("Request failure or incorrect financial result")
    if args.check:
        steady = result["steady"]
        if args.burst and result["enrollment"]["p95_ms"] > 3000:
            raise SystemExit("Guest enrollment exceeded the 3 second burst budget")
        if result["first_dashboard"]["body_bytes"] > 65536 * args.users:
            raise SystemExit("Dashboard transfer exceeded 64 KiB per guest")
        if steady["p95_ms"] > 2000 or steady["good_rps"] < 8:
            raise SystemExit(
                "Exceeded smoke-test budget. Inspect the report and rerun on comparable hardware."
            )


if __name__ == "__main__":
    main()
