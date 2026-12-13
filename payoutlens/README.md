# PayoutLens 5.2

PayoutLens helps a small business understand upcoming cash shortages, collect invoices, review spending and investigate duplicate sales across a processor payout, bank deposit and sales records. It includes a FastAPI backend, local SQLite database, browser UI, read-only MCP server, source retrieval, optional Ollama generation and private Amazon S3 backups. It is independent of Intuit and Stripe.

**[Open the live demo](https://payoutlens-nagoor.onrender.com/)** · [API docs](https://payoutlens-nagoor.onrender.com/docs) · [Three-minute walkthrough](INTERVIEW.md) · [Research](RESEARCH.md) · [S3 recovery](infra/README.md) · [Scaling and measured performance](SCALING.md)

The temporary demo opens without a login. Each visitor gets a separate sample book. Use fictional data only. For the fastest walkthrough, [open the seven-day delay](https://payoutlens-nagoor.onrender.com/#planner?days=30&delay=7&collection=100&extra=0&extra_day=7) and choose **Compare early payment options**.

A studio has $28,462.50 in the bank. Payroll is six days away. A one-week delay in collections would take cash $1,917.50 below its reserve. Which customer could help close the gap, and how much would have to arrive today?

### See how the API responds

Open **Performance → Check API**. Then visit Cash planner and return to Overview. Expand a recent request in Performance to see how long it waited for a worker and how long the app took. The chart uses this tab’s last 40 API calls. A 304 means the browser reused a validated dashboard. [Compare the 128-guest sign-in bursts](SCALING.md).

### Try bank matching in 90 seconds

1. Open [Bank matching](https://payoutlens-nagoor.onrender.com/#bank) and select **Use example statement**. The book starts with $28,462.50. Importing five lines changes no balances.
2. Select **Review 4 exact matches**. Compare references and amounts, then confirm the selected links. The existing payments stay in the book. Bank matching never adds another sale.
3. Open **Monthly account fee**. Verify that the $12.50 debit is missing. Approve the expense and choose **Record and match**. A fresh example now has $28,450 in cash, five links and zero unmatched dollars.
4. Ask **Which bank lines are unmatched?** and rate the answer. Open **Answer quality** to compare actual feedback with authored test results. Start a fresh session before running the original payroll example.

## Start on Windows

1. Open the payoutlens folder on branch payoutlens-v4 or extract the standalone ZIP into a writable folder such as C:\projects\PayoutLens.
2. Use 64-bit Python 3.12. If needed, install it from [python.org](https://www.python.org/downloads/windows/).
3. Double-click **Start-Windows.bat**. The first launch creates a virtual environment, installs dependencies from Python's package index and opens your browser. Keep the terminal open. Press Ctrl+C to stop.

Alternatively, run `py -3.12 run.py` from the extracted folder. On macOS or Linux run `python3 run.py`. Python 3.12 on Linux was used for the verification run. The launcher supports a port override through PAYOUT_PORT and prints the selected URL. If the browser does not open, use the address printed in the terminal.

The default address is [http://127.0.0.1:8080](http://127.0.0.1:8080). The interactive [API documentation](http://127.0.0.1:8080/docs) is served locally. If 8080 is occupied, the launcher selects a nearby available port. The API docs button uses that same port.

Create a local owner account on first launch. Use a unique password of 12–128 characters. No external accounts, API keys, Node.js or cloud services are required for the core workflow. After installing dependencies, local analysis, searches, imports and exports work offline. The web assets depend on the running server.

For **Scan a receipt**, install Tesseract with English language data and make the `tesseract` command available. The app also checks the default Windows installation folder. Verify with `tesseract --list-langs` and look for `eng`. The [Tesseract installation guide](https://tesseract-ocr.github.io/tessdoc/Installation.html) covers platform options. You can always enter expenses manually. The Docker demo includes OCR.

Upgrading from a previous release? Stop the app and copy the entire local data directory before first launch. The payments table migrates on startup. The first owner controls the existing local data. Keep that computer and its filesystem private. There is no email password reset.

## Try a cash shortfall in two minutes

Northstar Studio is a fictional business with 561 invoices and expenses dated relative to the first launch. It starts with $28,462.50 cash and an $18,000 reserve. All amounts here refer to a fresh demo.

1. **Overview** lets you change the period, switch line and bar charts, hide either cash series and select a point. Choose a spending category to inspect its transactions. The cards compare cash movements against the previous period of equal length. Open balances are current.
2. In **Ask PayoutLens**, choose the seven-day delay question and follow the link to **Cash planner**. The daily low falls from $18,532.50 to $16,082.50. Click the warning to inspect a $7,950 payroll bill and a late $2,450 receipt from Forma Labs. Adjust the delay, collection percentage or extra cost. Save assumptions and reload them against the latest records.
3. Open **Invoices → Late payment risk**. Inspect earlier payment history and expand the model comparison. Then press **Ctrl+K** or **Cmd+K** and search for **INV-8280**. Open the reminder draft. Copy it if needed. No email leaves the app.
4. In **Cash planner**, choose **Compare early payment options**. Select Oakline Creative, try $2,000 and compare the two lows. The minimum receipt needed is $1,917.50. Suppose the $2,000 actually arrived today. Use **Record receipt** for that amount. The invoice retains $1,850. Under the seven-day delay with 100% collection and no extra cost, the minimum is now $18,082.50. The closing balance at day 30 stays the same because the receipt moved earlier.
5. **Expenses & bills → Unusual** explains why an $895 software expense deserves a look. Entering another expense with the same vendor, date and amount requires explicit confirmation.
6. In **Payout review**, choose **Invoice and payment** and record a review with status **Reviewed**. Search **INV-41**, record a receipt and choose **po_605** as the source. Cash increases by $97. The app records a $100 receipt and a $3 fee for this one reviewed payout.

The business name opens the workspace selector. **My workspace** starts empty and persists separately. Set opening cash and a reserve in **Business settings**. Payout review lists both example and imported cases. Demo ledger links require sample payouts. Business links require a non-sample payout. The alert count follows that scope.

To practice again, choose the demo and **Business settings → Reset demo**. Confirm only if you want to replace its practice ledger, plans and activity with a sample anchored on today's date. This leaves payout reviews and My workspace intact. Existing version 2 payouts are retained when using the same local database. Back up that database with the app stopped before a migration.

## V5 workflows and boundaries

| Area | How to use it | Safeguard |
| --- | --- | --- |
| Partial receipts | Try entering the same partial amount twice on one invoice and date. | An identical key is safe to replay. A new key needs explicit confirmation against the current revision. Reversed payments are excluded. |
| Bank matching | Use **Bank matching** or the shortcut in Transactions. Download the report to review linked references. | One bank line can link to one active net payment. The API rechecks amount, sign, date, availability and revision. Unlink before reversing. |
| Feedback | Rate the answer in **Ask PayoutLens**, then open **Answer quality**. | One editable vote per user-owned answer. The latest 500 events per book retain actor, time, topic, source presence, tool mode and rating. No question or answer text is retained in this log. |
| Recurring commitments | **Expenses & bills → Recurring bills → New schedule**. Choose weekly or monthly. Review the next occurrence from the bell and create an unpaid bill, skip once or end the series. | The open schedule affects projections once. Approval replaces that occurrence with a real bill. The app never sends money. |
| Reminders | The in-process worker checks every minute while the server is running. Read receipts are user-specific. | A unique reminder key suppresses retries. The worker catches up after restart. Only the next occurrence of each schedule is due for review, starting seven days ahead. No email or device push is sent. |

### Importing a statement locally

Use one USD account per book. Choose a UTF-8 CSV of at most 500 rows and 512 KiB. Each posted bank ID must be stable across exports. Use a signed decimal amount, for example

```csv
bank_id,date,description,amount
B101,2026-06-02,Maple Studio INV-107,97.00
B102,2026-06-02,Monthly account fee,-12.50
```

Identical lines are reused. A changed line with an existing ID rolls back the entire import. A deposit matches the receipt less any linked processor fee. A debit matches a paid expense. A difference of up to three calendar days is allowed. Batch approval requires an exact reference and a single uncontested candidate. Review all other suggestions individually. Unmatched exposure sums absolute amounts to avoid cancellation. The view reports activity for imported lines and separately lists unlinked ledger payments inside the date range. It cannot certify the opening or closing bank balance. Multiple accounts, transfers, split settlements and FX need separate handling.

### Scheduling details

Monthly schedules remember the original day and use the last day of short months. A January 31 schedule returns to March 31 after February. The planner includes all active occurrences inside its horizon, including overdue items at the first forecast day. Verify outstanding drafts before you use the forecast. Skip the schedule occurrence if the bill was already entered manually. Ended series preserve existing bills. The private business snapshot includes schedules and statement links. Feedback and read notifications stay local.

## Cash and evidence workflows

- **Validated questions.** Ask “What if I collect 80% of invoices?” to see a low of $18,042.50. Then try “What if customers pay 7 days late and I pay a $500 bill on day 4?” for $15,582.50. The answer links to the same planner inputs. Try omitting the bill date. The assistant should ask for it. The parser supports a small English grammar. Check the assumptions before acting.
- **Cash recovery.** The advisor examines up to 60 of the oldest open invoices. It simulates receiving cash now and reduces the future amount on each invoice. It prioritizes the smallest remaining shortfall, then longer overdue balances, shorter historical delays, earlier expected dates and larger improvements. For one invoice, binary search finds the smallest whole-cent receipt that keeps every day at or above reserve when possible. This works because the assumed collection rate is at most 100%. An early receipt can only maintain or raise each day's projected balance. This is a timing calculation. Actual collection is uncertain.
- **Receipt review.** Scan the example or a local PNG/JPEG up to 4 MiB and 12 megapixels. OCR runs locally. Date parsing assumes ISO or US month-first dates. Keyword rules suggest a category. Review the image and editable fields before approving. A normalized JPEG and its SHA-256 digest are saved with the expense. The image digest detects an identical normalized scan, while the same vendor, day and amount trigger an additional check.
- **Corrections.** Open a payment and give a reason to reverse a mistaken entry. The ledger retains the original, actor, time and reason. A correction removes that payment and linked fee from past balances and reopens the amount. Reapplying a reviewed payout uses a fresh key. Actual refunds, bank transfers and journal posting are outside this prototype.

## Accounts and demonstration mode

Open the profile in the navigation rail to manage companies and team members. Roles are enforced by the API. A company has its own ledger, practice book, payouts, events and optional S3 prefix. Staff accounts belong to a single company. The owner can switch companies or revoke access. Usernames are unique across the installation. A company label in the account menu and the display name in Business settings are independent.

| Role | Actions |
| --- | --- |
| Owner | All local workflows, including team management, business settings, payment corrections and manual snapshots |
| Bookkeeper | Record bills, receipts and payments, import local payouts, save plans and review findings |
| Viewer | View reports and evidence, export, ask questions and compare forecasts |
| Temporary demo | Use a separate fictional dataset, reset it, practice corrections and scan the built-in receipt |

Local sessions expire after eight hours. Passwords are hashed with Argon2id. The local account catalog is adjacent to the primary database. Additional companies have separate database files under a sibling workspaces directory. The UI supplies the selected company ID so stale tabs receive a conflict. Machine-level access to the files or CLI bypasses the HTTP role system. Use an isolated OS account and synthetic data.

### Docker and Render

Run from the folder containing the Dockerfile.

```sh
docker build -t payoutlens-demo .
docker run --rm -p 127.0.0.1:10000:10000 payoutlens-demo
```

Open [the Docker demo](http://127.0.0.1:10000). The container uses a non-root account and runs only the temporary profile by default. If deploying from this repository, select the `payoutlens-v4` branch, Docker context `./payoutlens` and Dockerfile `./payoutlens/Dockerfile`. Select a free web service with one instance, set `PAYOUT_DEMO_ONLY=1` and use `/api/health` for health checks. The included render.yaml assumes this folder is the repository root for a standalone copy.

Each browser receives a different temporary database and a session lasting up to one hour. Expired databases are cleaned up on subsequent session creation or logout. Restarts and idle shutdown may erase data sooner. The demo disables the business book, private file imports, custom OCR, S3 and sandbox fetching. Use fictional information only. No model service, external API or payment account is needed. Keep all real credentials out of the public deployment.

## How the financial features work

- **Cash ledger** uses integer cents. Each partial payment updates the balance once. A client-supplied key makes an identical retry safe. A different payload with the same key or a payment above the open balance returns HTTP 409. The database checks and posts under one write transaction. Creation and payments are append-only through the UI.
- **Cash planner** builds daily closing balances from open items and scheduled commitments. For unpaid invoices with at least three settled payments for that customer, the base uses the median nonnegative delay of up to 12 recent settlements. Fewer observations use the due date. Overdue invoices start seven days ahead. Bills use their due dates. The first possible event is tomorrow. Today is included when finding the low. Delays, collection percentages and extra costs affect the scenario only. The planner assumes no new sales or unentered commitments.
- **Unusual spending** compares a paid expense with up to 24 earlier paid items in its category. With six or more observations, flag amounts above the median by more than the largest of $100, 60% of the median and three scaled median absolute deviations. The result prompts review. A large annual subscription could be legitimate.
- **Late payment risk** is a local scikit-learn logistic regression predicting settlement over three days late. Its two inputs are the share over three days late and mean nonnegative delay capped at 30 days per payment, scaled to weeks. It looks back at up to 12 completed invoices for the same customer before the issue date and requires at least three. The model for an open invoice also trains only on earlier known outcomes. Customer matching uses the trimmed, case-insensitive display name, so name collisions remain possible.
- **Evaluation** uses a time split. A validation invoice must be issued on or after the cutoff. All training labels must already have settled before the cutoff. The app shows the mean squared error of predicted probabilities (Brier score) and the error from predicting the training late rate for everyone. It withholds results when the history is insufficient. Settled-only labels create selection bias. Synthetic scores cannot establish real-world calibration. Predictions never alter the cash forecast.
- **Architecture** keeps the dashboard in books.py, model in collection_risk.py, REST handlers in book_api.py, payout engine in engine.py, evidence retrieval in guidance.py, local persistence in database.py, and cloud recovery in cloud.py and book_backup.py. The UI uses local JavaScript, Chart.js, Lucide and Inter. It uses an independent blue and green theme inspired by Intuit. Local licenses are included under web/lib.

## Payout investigation

1. Open **Payout review → One sale, two receipts**. A $100 charge minus a $3 fee explains a $97 deposit. The two receipts refer to one order. Click **Preview without SR-82** and see recorded sales change while the deposit stays fixed. Restore the original.
2. Select **Both totals agree**. Two $100 charges and $6 in fees give the expected $194 bank deposit. The $200 in recorded sales masks a duplicate and a missing order. Inspect both order IDs.
3. Choose **New payout → Enter records → Fill example**. Edit a price, fee or order ID. Choose **Analyze & save**. Alternatively, choose **CSV or JSON** and upload examples/studio.csv or examples/cafe.json.
4. Open the **Ask PayoutLens** tab inside Payout review. Ask “How is the deposit calculated?” or “What should I check next?” The default answer combines computed facts and retrieved guidance.
5. Use **Review** to add a note. Open **History**, download a CSV report and restart. The payout and note remain. A review records a decision in PayoutLens only. No external records are posted, removed or edited.

## Data and safety boundaries

- Each payout input is one USD bank deposit, its automatic processor payout and the corresponding sales records for one merchant. Rows are normalized to the included schema. Original exports from arbitrary providers need mapping first.
- Use integer cents for JSON and decimal US dollars for CSV or the entry form. Each charge needs a distinct merchant order ID. A matching sales document needs that same reference. The program flags missing references instead of pairing by price. A linked payment settles one full invoice and does not count as another sale.
- The separate invoice ledger supports partial payments. In the payout import, split payments, taxes, tips, disputes, refunds, mixed currencies, multiple charges per order and many-to-many invoice applications require a broader accounting model. Keep those outside this version. A potential duplicate still needs human verification.
- Payout CSV files require exactly the headers shown in examples/studio.csv. The separate bank statement importer uses the four-column format above. Use a single bank row, one or more charge rows and receipt, invoice or payment rows. For a payment, fill invoice_id. IDs must begin with a letter or digit and may include underscores and dashes. The import limit is 2 MiB. Exact resubmissions reuse the stored snapshot. If the same ID arrives with different normalized data, the API returns 409. Use a new ID for an amended snapshot.
- The default database is `~/.payoutlens/workspace.db`. Set PAYOUT_DB before starting to use a separate workspace. Exported reports are human-readable audit files. Use **Original JSON** for a round trip.
- The regular local server binds to loopback. Only the temporary profile is intended for an internet-facing interview demo.
- **S3 is opt-in.** See [the AWS setup and recovery guide](infra/README.md). Without configuration the app keeps local copies. Both the demo ledger and six sample payouts stay local. User payout archives sync automatically once configured. The business ledger uses an explicit snapshot.

## REST API

Use the **API docs** button to try any request. An explicit JSON example is built into the analysis and creation operations. The following PowerShell calls use a local owner created in the browser. Enter the username and password when prompted. Adjust the port if needed.

```powershell
$base = "http://127.0.0.1:8080/api"
Invoke-RestMethod "$base/health"
$login = Get-Credential
$body = @{ username = $login.UserName
           password = $login.GetNetworkCredential().Password } | ConvertTo-Json
Invoke-RestMethod "$base/access/login" -Method Post -Body $body -ContentType "application/json" -SessionVariable pl
Remove-Variable body,login
$case = Get-Content -Raw .\examples\cafe.json
$result = Invoke-RestMethod "$base/analyze" -WebSession $pl -Method Post -ContentType "application/json" -Body $case
$result.result
Invoke-RestMethod "$base/payouts" -WebSession $pl -Method Post -ContentType "application/json" -Body $case
Invoke-RestMethod "$base/payouts/po_cafe_1/ask" -WebSession $pl -Method Post -ContentType "application/json" -Body '{"question":"Why is the bank deposit lower than sales?"}'
```

Session API routes are under `/api/access`. Use GET session, POST setup, login, logout, companies or switch, GET or POST team, and DELETE team/{name}. POST demo is exclusive to temporary mode. The same-origin browser uses the HTTP-only session cookie. Read `org` from the session to supply `X-PL-Company` on subsequent API calls.

### Finance operations

Replace BOOK with demo or business. All dates use YYYY-MM-DD. Record amounts, fees and reserves are integer USD cents. The CSV export uses decimal dollars. See the interactive schemas under API docs for all fields.

| Operation under /api/books/BOOK | Purpose |
| --- | --- |
| GET /bank, /bank/report.csv, /bank/template.csv | Inspect match candidates, download decisions or get statement headers |
| POST /bank/example, /bank/import | Load the sample or import a local statement |
| POST /bank/confirm, /bank/{id}/link, /bank/{id}/unlink | Confirm unique references, accept a single eligible link or unlink |
| POST /bank/{id}/expense | Approve a missing debit as one paid expense and link it atomically |
| POST /recurring, /recurring/{id} | Create a schedule or issue, skip or end the current occurrence |
| GET /notices, POST /notices/read | View or acknowledge recurring bill reminders |
| PUT /feedback/{ticket}, GET /quality | Rate an answer and inspect aggregate results |
| GET /dashboard?days=30 | Current book, payment history, categories and 7, 30, 90 or 180 days of cash activity |
| GET /collection-risk | Local risk ranking, supporting history and evaluation |
| POST /recovery | Compare an early collection using scenario, optional invoice, amount and revision |
| POST /records/{id}/reverse | Owner correction with payment token, retry key, reason and current revision |
| POST /receipts/example or /receipts/scan | Extract proposed fields from the sample or a local file |
| POST /receipts/save | Submit approved form fields, record JSON and either the example flag or the file |
| GET /receipts/{id}/image | View the saved receipt for an expense |
| POST /records | Save an invoice, open bill or paid expense |
| POST /records/{id}/payments | Apply part or all of the balance with an idempotency key and optional payout ID |
| PUT /settings | Set the name, opening cash and reserve with the current revision |
| POST /forecast | Compare scenarios over 14, 30, 60 or 90 days |
| POST /plans | Save a named set of assumptions |
| POST /ask | Answer supported questions about balances, spending, overdue invoices or a delay |
| GET /export.csv | Export the chosen view using days, mode, category and q filters |
| POST /snapshot | Verify a manual S3 backup of the business ledger |
| POST /reset-demo | Replace the practice ledger with explicit confirmation and matching revision |

Try a projection from PowerShell after setting $base as above.

    $plan = Invoke-RestMethod "$base/books/demo/forecast" -WebSession $pl -Method Post -ContentType "application/json" -Body '{"days":30,"delay":7}'
    $plan.case.lowest
    $plan.case.lowest.events

### Payout and service operations

| Operation | Behavior |
| --- | --- |
| GET /api/health | Local service, vector backend and optional provider configuration |
| GET /api/payouts | Saved and sample payouts |
| POST /api/analyze | Calculate without saving |
| POST /api/payouts | Save JSON. Returns 201 on create, 200 for an exact replay |
| GET /api/template.csv | Import example |
| POST /api/import | Multipart file field named file |
| POST /api/sandbox | Read selected test records and save locally |
| GET /api/payouts/{id} | Evidence, findings, revision, events and backup state |
| POST /api/payouts/{id}/preview | Simulate omitting a flagged receipt using document_id |
| POST /api/payouts/{id}/ask | Ask a question with an optional preview receipt ID in omit |
| PATCH /api/payouts/{id}/review | Supply state, note and current revision. A stale revision returns 409 |
| GET /api/payouts/{id}/report.csv | Current report with review history |
| GET /api/payouts/{id}/records.json | Normalized data |
| GET /api/payouts/{id}/original | Exact source bytes, or normalized JSON for generated entries |
| GET /api/storage | Pending, failed and completed backup counts |
| POST /api/storage/sync | Retry one group of pending uploads immediately |

## AI and vector retrieval

**What runs by default.** Python calculates all monetary values and determines findings. Eleven public help summaries in data/guidance.json are indexed by TF-IDF vectors in sqlite-vec. The default answer uses computed case facts and cited excerpts. It is rule-based. Without SQLite extension loading, exact cosine search runs in Python. The vector index contains no uploaded ledger documents.

**Optional model tool call.** Set `PAYOUT_TOOL_MODEL` to a tool-capable local Ollama model. A supported scenario question is sent to that model with exactly one read-only forecast schema. The server accepts just one call and checks all proposed arguments against the values parsed from the question. Mismatches, failed requests and unexpected operations fall back to the local parser. The tool trace shows which path was used. Python computes the amounts.

**Optional local RAG.** Install and start [Ollama](https://docs.ollama.com/quickstart). Download the two models, set their names in the same shell and restart the app.

```powershell
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
$env:PAYOUT_CHAT_MODEL = "qwen2.5:3b"
$env:PAYOUT_EMBED_MODEL = "nomic-embed-text"
$env:PAYOUT_TOOL_MODEL = "qwen2.5:3b"
.\Start-Windows.bat
```

The question is embedded locally when the embedding model is set. Without it, TF-IDF still retrieves notes. The chat model receives bounded case observations and the retrieved excerpts. It can draft text with citations but cannot set amounts, change findings or operate any account. The server validates output structure and citation IDs. This cannot guarantee factual accuracy. When the draft fails validation or the local service is unavailable, sources and deterministic results remain. Model names, questions and limited case details go to the loopback Ollama service only when configured. Use local models. Avoid personal data.

## MCP server

The stdio server shares the same calculation and retrieval functions as the REST service. The browser talks to FastAPI directly. Use a compatible AI host for MCP or run the included protocol check.

```powershell
.\.venv\Scripts\python.exe check_mcp.py
```

It launches the child process, initializes a session and calls **list_cases**, **trace_payout**, **analyze_payout**, **search_guidance**, **business_snapshot**, **forecast_cash**, **compare_recovery** and **bank_summary**. The last four use a fresh synthetic book by default, independent of browser practice edits. With workspace access enabled they summarize the primary company’s My workspace. The first two expose synthetic cases by default. The third can inspect supplied JSON without saving it. For workspace access explicitly pass PAYOUT_MCP_WORKSPACE=1 to the MCP server process, and the same PAYOUT_DB if overridden. Only enable this for a trusted host that may read those records. The server has no tools for cloud storage or financial writes.

Example client configuration, after substituting the full paths on your machine.

```json
{
  "mcpServers": {
    "payoutlens": {
      "command": "C:/projects/PayoutLens/.venv/Scripts/python.exe",
      "args": ["C:/projects/PayoutLens/mcp_server.py"]
    }
  }
}
```

## Optional Stripe and QuickBooks test imports

These are read-only HTTP clients for test environments. No user credentials are included. Supply an existing short-lived QuickBooks sandbox access token and realm ID, plus a Stripe test key that can read payout details, balance transactions and charges. Set STRIPE_TEST_KEY, QBO_REALM_ID and QBO_SANDBOX_TOKEN in the server environment. Restart after changing them. Renew an expired token outside the app.

Choose **Payout review → New payout → Sandbox APIs**. Supply one paid automatic Stripe test payout ID, an independent bank amount and selected QuickBooks sandbox references, one per line using SalesReceipt:121 or Invoice:65. References are company-internal IDs. Use a USD test company with explicit USD CurrencyRef records. Set metadata.order_id on each Stripe charge and a matching token such as order_id=ORD-451 in the QuickBooks PrivateNote. This is a merchant mapping convention. Missing bookkeeping links stay unresolved. If a provider request fails the import is aborted. The app does not act as an OAuth enrollment flow or download the bank feed.

[Stripe payout reconciliation](https://docs.stripe.com/payouts/reconciliation) · [QuickBooks sandbox](https://developer.intuit.com/app/developer/qbo/docs/develop/sandboxes) · [SalesReceipt](https://developer.intuit.com/app/developer/qbo/docs/api/accounting/all-entities/SalesReceipt)

## Continuous validation

Run `python ci.py` in the project environment with requirements-test.txt installed. It launches isolated unit and integration tests, six payout fixtures, eleven retrieval questions, sixteen forecast and clarification probes and all eight MCP tools. Install Playwright and Chromium, then run `python ci.py --browser` for full browser checks in local and temporary modes across seven pages. Tesseract with English language data is needed for the OCR checks.

The Docker build must pass the backend checks and two isolated HTTP load checks before it can produce the release image. Run `python ci.py --browser --replicas` on Linux with Chromium, Playwright and a redis-server or valkey-server executable to include the multi-instance tests. Test dependencies remain in a separate build stage. The free Render demo still uses a manually triggered deployment on the existing payoutlens-v4 branch.

## Verify the project

Use the environment created by the launcher. On macOS or Linux replace the Windows Python path with .venv/bin/python.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe evaluate.py
.\.venv\Scripts\python.exe check_mcp.py
```

The regression suite includes import validation, decimal conversion, duplicate detection, browser API contracts, competing reviews, mocked sandbox APIs, simulated model responses and Moto-based S3 tests. The evaluation script checks six synthetic outcomes and eleven example retrieval questions. It cannot estimate real customer accuracy. The independent interview walkthrough is in [INTERVIEW.md](INTERVIEW.md) and customer research links are in [RESEARCH.md](RESEARCH.md).

Swagger UI 5.36.0 assets are included in vendor/swagger with their license and notices. No CDN or frontend build step is required.
### Optional browser smoke test

Install Playwright in the launcher environment if you want to repeat the end-to-end check. The script starts its own loopback server, disables cloud and provider integrations, and uses a disposable SQLite database. It requires Tesseract with English language data. It covers account setup, OCR, corrections, recovery, chart drill-down, filtered downloads, projections, a partial receipt, expense and payout inspection, model evaluation and responsive layouts. Normal use requires no Playwright installation.

    .\.venv\Scripts\python.exe -m pip install playwright
    .\.venv\Scripts\python.exe -m playwright install chromium
    .\.venv\Scripts\python.exe browser_check.py
