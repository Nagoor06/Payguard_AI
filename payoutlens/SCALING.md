# How PayoutLens handles traffic

The public interview demo runs one FastAPI worker on one free Render web service. It handles bursts by reusing the fictional starting ledger, caching calculated views and bounding work in progress. Two independent processes can share temporary guest sessions through Redis. That option was exercised locally. The public service still uses local storage.

## v5.2 · What happens when guests arrive together?

The earlier test opened sessions in groups of 12. The burst test sends 128 session requests together, waits for the group to finish and then requests 128 dashboards. Each visitor then makes five reads in sequence. In all six runs the server completed all 896 requests per run and returned the expected sample balances, forecasts and risk results.

| Phase | v5.1 p95 | v5.2 p95 | v5.1 requests/s | v5.2 requests/s |
| --- | ---: | ---: | ---: | ---: |
| Start 128 guest sessions | 1,148 ms | 432 ms | 94.75 | 229.09 |
| Open 128 dashboards | 1,351 ms | 1,401 ms | 83.29 | 83.75 |
| Run 640 dashboard, forecast and risk calls | 1,984 ms | 1,320 ms | 125.47 | 136.40 |

Each cell is the median of three local trials per version. In each trial p95 is the time by which 95% of successful requests in that phase finished. Sign-in p95 fell 62%. The median first-dashboard p95 rose by 50 ms (3.7%). The ranges overlap across runs, so the first dashboard remains a target for profiling. The phases run separately and their percentiles cannot be added to estimate a visitor’s total wait.

These tests ran on the same host for both builds, using Python 3.12.16, one Uvicorn worker, temporary SQLite data, no Redis and a local HTTP client. The baseline was [v5.1](https://github.com/Nagoor06/Payguard_AI/tree/68c9c9fd1306dc8ffcdd0af298e77b88b2abb646/payoutlens) with the new load driver. Compare only within this table. The older tests below used a different runtime session. Neither measures public Render capacity, Internet delays, browser rendering or cold starts.

[Raw burst trials](benchmarks/burst-5.2.json) · [Load driver](load_check.py)

### Handling a burst

- The local guest catalog gathers arrivals for 2 ms and inserts session rows in a single transaction, enforcing capacity under the write lock. Only committed rows receive cookies. Each worker keeps one read-only connection and checks expiry on every lookup. Each guest’s financial changes stay in their own book.
- With the defaults, six of the twelve active API slots can admit new guests at once. Each session cookie may have eight outstanding calls per worker and one expensive request across the assistant, recovery and OCR endpoints. Per-session excess returns 429. This keeps a busy tab from taking all the slots. These limits apply per worker and per cookie. They do not enforce a global limit on visitors.
- The UI retries a GET once after a 429 or 503 when the server specifies a wait of at most three seconds. A small random delay spreads out retries. Financial submissions are never replayed automatically. A failed startup offers **Try again**.
- Open **Performance → Check API** to see this tab’s latest 40 calls. The total includes the network trip through the first response headers. Expand a row to inspect queue wait, server time and a random request ID. The chart keeps labels and timings in memory, without URLs, cookies or request bodies. Reloading clears it.

## v5.0 and v5.1 local results · 13 December 2026

A Python 3.12.16 load generator and the real Uvicorn server ran on the same Linux host with nine logical CPUs visible. Each run used a new temporary data directory, one server worker, HTTP keep-alive, gzip and one outstanding request per guest. Startup, enrollment and the first dashboard are separate from the measured loop. This measures HTTP endpoints, without Render's CPU quota, Internet latency or browser rendering. Treat this as a comparison on the same host, not a cloud capacity promise.

### Same workload before and after

Each number is the median of three runs at 16 concurrent authenticated clients. The benchmark checks cash, forecast lows, record counts and model responses. Every measured request in these comparisons returned the expected result. The 95th percentile is the time by which 95% of successful requests finished.

| Workload | 5.0 requests/s | 5.1 requests/s | 5.0 p95 | 5.1 p95 |
| --- | ---: | ---: | ---: | ---: |
| First dashboard · 16 responses per run | 3.39 | 156.78 | 4,711 ms | 93 ms |
| Dashboard, forecast and invoice risk · 160 calls per run | 5.50 | 237.06 | 3,210 ms | 103 ms |
| Record an expense, then read the new balance · 64 calls per run | 10.25 | 77.07 | 3,173 ms | 434 ms |

The read loop calls the dashboard three times, the same seven-day-delay forecast once and invoice risk once per round. Those visitors share the same unedited synthetic data. The write loop posts a different expense amount per visitor using the same references across books, then verifies each balance. Its rate includes reads. Each loop runs twice. The initial dashboard body fell from **255,094 bytes to 28,948 bytes**. The client requests a full body each time. In the browser a validated unchanged dashboard can also return a 304 with an empty body.

### Increasing the number of clients

One additional run at each level. Enrollment is batched in groups of up to 12. The loop has no pauses or automatic retries. Latency rises once throughput levels off.

| Clients | Correct measured reads | Successful requests/s | p95 | p99 |
| ---: | ---: | ---: | ---: | ---: |
| 48 | 480 / 480 | 275.25 | 226 ms | 240 ms |
| 128 | 1,280 / 1,280 | 278.86 | 651 ms | 691 ms |
| 256 | 2,560 / 2,560 | 267.90 | 1,302 ms | 1,349 ms |

The 256-client measured phase lasted 9.56 seconds. In a separate v5.0 run 24 of 48 enrollments failed with HTTP 503, so it cannot provide a comparable 48-client throughput figure. A session quota describes stored visitors. It does not describe simultaneous requests or requests per second.

A longer read test ran 60 rounds with 64 clients. All **19,200 requests** returned the expected results in 74.1 seconds, averaging 259.2 requests/s with p95 of 351 ms. This is a short sustained test of frequently reused views. It does not establish long-term reliability.

### Sharing a session between two servers

The separate Redis test alternates each visitor's requests between two processes with different storage directories. With 32 guests it verified 320 reads and 128 calls in expense-and-read pairs. The test races one payment against itself, checks a retry and validates the resulting cash once. It also checks a bank statement, answer feedback metadata, recurring reminders, logout, forced expiration and Redis failure. The application signals temporary unavailability if shared storage fails. It never opens a replacement local book.

[Recorded run data](benchmarks/scale-5.1.json) · [Load driver](load_check.py) · [Cross-server checks](replica_check.py) · [Regression tests](tests/test_scaling.py)

## Why the changes work

1. **First visit.** Each new visitor gets an isolated session. The server prepares one immutable sample per opening day. A write materializes a private file with atomic publication under the session catalog lock. Multiple application workers on one machine can use the same local directory. Real company ledgers always stay separate.
2. **Repeat visit.** The dashboard, risk score and forecast use a per-process cache limited to 12 MiB of payloads and 256 entries with a 90-second lifetime. Concurrent requests for the same missing view share a build. A single build slot per worker limits competing full-ledger scans. The cache stores JSON and gzip bytes. Only untouched synthetic books share cached results across visitors.
3. **Financial freshness.** Every lookup follows authentication, authorization and company selection. Keys include the book, database or guest version, current day, view and validated inputs. Ledger changes and payout reviews update a version tag in the same SQLite transaction. A second check prevents publishing a snapshot if a change raced the read. Browser dashboard reuse is in memory only. The server revalidates the ETag after authorization. API responses use `no-store`.
4. **Bandwidth.** Content fingerprints let browsers cache versioned scripts and styles. The HTML shell always loads the current asset references. The UI fetches independent startup data concurrently and skips unnecessary storage polling in guest sessions.
5. **Overload.** Per worker, 12 active API calls and up to 256 waiting calls are allowed by default. OCR, assistant and recovery requests have two dedicated permits inside that budget. A saturated queue or a wait beyond six seconds returns 503 with a retry hint. Health probes use a separate path. Session quota exhaustion returns 429. The UI never automatically replays a payment.
6. **Diagnostics.** API responses expose processing time through `Server-Timing`. The three calculated views report `X-View-Cache`. Monitor p95, HTTP status counts, CPU and memory alongside throughput. Rising queue time with flat throughput is a reason to test more compute.

## Reproduce the measurements

Use Python 3.12 and install `requirements-test.txt`. The load driver launches a private server on loopback and deletes the synthetic data on exit. It does not accept a public target.

```sh
python load_check.py --users 128 --rounds 1 --burst
python load_check.py --users 16 --rounds 2 --mode read
python load_check.py --users 16 --rounds 2 --mode write
python load_check.py --users 256 --rounds 2
python load_check.py --users 64 --rounds 60
python load_check.py --users 64 --rounds 2 --workers 2
python replica_check.py
```

For the baseline, run the same load driver from the [v5.0 source directory](https://github.com/Nagoor06/Payguard_AI/tree/0bcf2022d0e494c4cd20ef77192594c4e8edaa89/payoutlens) with its original server files and one worker. Each run prints the enrollment, first-dashboard and measured-loop results. Failed calls are excluded from successful throughput and make the command fail.

The Docker build runs a 24-guest burst and an eight-guest write workload in `ci.py`. The checks fail on duplicate session cookies, wrong results, HTTP errors, burst enrollment p95 above 3 seconds, an initial dashboard above 64 KiB on average, measured p95 above 2 seconds or a measured rate below 8 successful requests/s. These deliberately loose thresholds catch substantial regressions across varying build machines. GitHub Actions also runs `python ci.py --browser --replicas` with Chromium, Tesseract and a local Redis executable.

## Deployment choices

| Setting | Default | Scope |
| --- | --- | --- |
| `PAYOUT_ACTIVE` | 12 | Active API calls per worker. Range 1–64. |
| `PAYOUT_DEMO_SESSIONS` | 1,000 | Active guest sessions per local catalog or shared Redis namespace. The old cap was 100. |
| `PAYOUT_WORKERS` | 1 | Demo only. Use more workers only after measuring CPU and memory per worker. Each loads its own models and view cache. |
| `PAYOUT_DEMO_REDIS_URL` | Unset | Optional Redis connection string for a group of demo replicas. Keep this in the hosting service's secret configuration. |

For scale-out, use the same build and clock settings on each replica behind the same HTTPS hostname. Choose a private, dedicated Redis service with adequate memory and no eviction of active data. Supply the same connection string on each replica and verify the health response reports `demo_storage` as `redis`. New requests can then reach any replica. Do not distribute a file-based deployment across independent hosts. Changing the storage backend starts a new set of temporary sessions.

The Redis mode keeps a compressed SQLite image per edited practice book, capped at 4 MiB before compression. A version-checked write commits before the response is sent. A conflicting edit returns HTTP 409 and requires a refresh. The session lifetime remains one hour. Shared guests calculate due reminders on read. Full snapshot writes trade bandwidth for simple isolation at demo scale. Large or durable production ledgers would need shared transactional persistence and benchmarks with realistic private data, write contention, OCR and model traffic. The public profile rejects real company ledgers.
