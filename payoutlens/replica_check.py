"""Two real FastAPI processes, separate files and one private, disposable Redis socket."""

import asyncio
import hashlib
import json
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import httpx
import redis

from guest import PREFIX
from load_check import API, DASH, ROOT, exercise, service


@contextmanager
def isolated_broker(directory):
    binary = shutil.which("redis-server") or shutil.which("valkey-server")
    if not binary:
        raise RuntimeError("Install redis-server or valkey-server to run replica checks.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = secrets.token_hex(20)
    url = f"redis://:{password}@127.0.0.1:{port}/0"
    cfg = directory / "redis.conf"
    cfg.write_text(f'bind 127.0.0.1\nport {port}\nrequirepass {password}\nappendonly no\nsave ""\n')
    args = [binary, str(cfg), "--dir", str(directory)]
    with (directory / "redis.log").open("w") as log:
        proc = subprocess.Popen(args, stdout=log, stderr=log)
        try:
            broker = redis.Redis.from_url(url)
            for _ in range(150):
                try:
                    if broker.ping():
                        break
                except redis.ConnectionError:
                    pass
                if proc.poll() is not None:
                    raise RuntimeError("Disposable Redis failed at startup")
                time.sleep(0.02)
            broker.ping()
            yield url, broker, proc
        finally:
            broker.close()
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


def consistency(a, b, broker):
    with httpx.Client(trust_env=False, timeout=15) as client:
        client.post(a + "/api/access/demo").raise_for_status()
        raw = client.cookies["pl_session"]
        key = PREFIX + hashlib.sha256(raw.encode()).hexdigest()
        day = client.get(b + DASH).json()["today"]
        assert broker.hget(key, "image") is None
        before = broker.ttl(key)
        assert 0 < before <= 3600
        payload = dict(key="one-payment", paid_on=day, amount=2500)
        path = API + "records/INV-8280/payments"
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda node: client.post(node + path, json=payload), (a, b)))
        assert sorted(r.status_code for r in replies) in ([200, 200], [200, 409])
        assert sum(r.json().get("created", False) for r in replies) == 1
        assert client.post(b + path, json=payload).json() == {"created": False}
        assert 0 < broker.ttl(key) <= before
        assert client.get(a + DASH).json()["cash"] == 2848750
        client.post(a + API + "bank/example").raise_for_status()
        assert len(client.get(b + API + "bank").json()["rows"]) == 5
        client.post(b + API + "ask", json={"question": "What is my cash?"}).raise_for_status()
        assert client.get(a + API + "quality").json()["answers"] == 1
        rule = dict(
            id="Rent",
            party="Test office",
            category="Operations",
            amount=30000,
            cadence="monthly",
            anchor=day,
        )
        client.post(a + API + "recurring", json=rule).raise_for_status()
        assert client.get(b + API + "notices").json()[0]["unread"] == 1
        client.post(b + API + "notices/read").raise_for_status()
        assert client.get(a + API + "notices").json()[0]["unread"] == 0
        client.post(b + "/api/access/logout").raise_for_status()
        assert not broker.exists(key)
        client.post(b + "/api/access/demo").raise_for_status()
        current = hashlib.sha256(client.cookies["pl_session"].encode()).hexdigest()
        assert broker.expire(PREFIX + current, 0)
        assert client.get(a + DASH).status_code == 401
        assert client.get(a + DASH, headers={"Cookie": "pl_session=" + raw}).status_code == 401


def run(users=12):
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        left, right = directory / "a", directory / "b"
        left.mkdir()
        right.mkdir()
        with isolated_broker(directory) as (url, broker, proc):
            with (
                service(ROOT, left, PAYOUT_DEMO_REDIS_URL=url) as (a, _),
                service(ROOT, right, PAYOUT_DEMO_REDIS_URL=url) as (b, _),
            ):
                consistency(a, b, broker)
                for mode in ("read", "write"):
                    result = asyncio.run(exercise([a, b], users, 2, mode))
                    print(
                        json.dumps({"replicas": 2, "users": users, "mode": mode, "results": result})
                    )
                    if any(phase["failures"] for phase in result.values()):
                        raise RuntimeError("A cross-replica request failed")
                assert not list(directory.rglob("guest.db*"))
                with httpx.Client(trust_env=False, timeout=10) as client:
                    client.post(a + "/api/access/demo").raise_for_status()
                    proc.terminate()
                    proc.wait(timeout=10)
                    failed = client.get(b + DASH)
                    assert failed.status_code == 503 and "retry-after" in failed.headers
                    assert client.get(a + "/api/health").status_code == 503
                print(
                    "Cross-replica session, cash, retries, isolation, expiry, logout and outage checks passed."
                )


if __name__ == "__main__":
    run()
