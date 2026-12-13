# PayoutLens | A4A interview walkthrough

## Performance follow-up

**Show it in 30 seconds.** Go to Cash planner and back to Overview, then open **Performance → Check API**. Expand Dashboard. A 304 means the current book is unchanged and the browser can reuse its copy. A cache hit means the server found a previously computed response. The queue time shows how long a call waited to start. The total includes the network trip to the first response headers. This view represents one browser tab.

**Explain the trade-off.** In the first test, visitors joined 12 at a time. I added a second test where 128 visitors joined together. Batching the session registrations reduced median p95 sign-in time from 1.15 seconds to 432 ms across three local runs. The initial dashboard still took about 1.4 seconds at p95. The public demo uses one worker. To size a production service I would measure the full page on the target infrastructure with a realistic mix of private books and edits.

I measured the dashboard, cash forecast and invoice risk API together. Rebuilding the same fictional ledger for each guest cost more than serving the underlying calculations. Guests now read a shared, immutable seed until their first change. The API checks the session, company, day, ledger version and scenario before reusing a result. I tested a payment race across two processes and verified the cash delta. Our public demo runs on one free instance. A second configuration uses Redis to share temporary guest changes across replicas.

[Review the measurements, limits and reproduction commands](SCALING.md)

## Choose one walkthrough

[Open the bank example](https://payoutlens-nagoor.onrender.com/#bank) · [Open the cash planner](https://payoutlens-nagoor.onrender.com/#planner?delay=7) · [API docs](https://payoutlens-nagoor.onrender.com/docs)

### Bank review in 90 seconds

A bank line might represent a payment that already exists in the ledger. Recording it again would change reported cash. My design separates importing evidence, matching payments and creating a missing expense.

1. Load the example statement. Open the four exact suggestions. Confirm the selected links and explain why the cash balance stays unchanged.
2. Inspect the $12.50 monthly account fee. With human approval, post and link the missing debit in a single transaction. On a fresh demo, the balance moves from $28,462.50 to $28,450.00.
3. Ask the assistant which bank lines remain unmatched. Show the feedback controls. Explain why a user rating measures perceived helpfulness and the authored checks measure known regressions.
4. For a design follow-up, show how two partial payments with equal amounts and dates need explicit confirmation. A correction keeps its history. A bank-linked payment must be unlinked first.

For the original cash flow demo, start a fresh session. A recorded expense changes the forecast.

## Start with one decision

A studio owner has $28,462.50 in cash and payroll is six days away. They want to keep at least $18,000 in reserve. Can they do that if customers pay a week late? Which invoice explains the gap, and what changes if a customer pays part of an overdue invoice today?

The project began with reports of duplicated income after sales integrations. Those examples are linked in [RESEARCH.md](RESEARCH.md). The broader cash-planning scenario is a design hypothesis. The app is an independent prototype with synthetic examples. Customer discovery and impact measurement are still needed.

## Rehearse a three-minute demo

Use a fresh Northstar Studio demo. **Business settings → Reset demo** replaces the practice ledger and restores dates relative to today. It preserves your separate business data and the payout review queue.

| Time | Action | Explain the result |
| --- | --- | --- |
| 0:00 | On Overview, change the range and select a chart point. | Cash on hand is the opening balance plus settled payments. A customer promise appears in receivables. It only increases actual cash on receipt. |
| 0:20 | Ask “What if customers pay 7 days late?” and open the projection. | The minimum falls from $18,532.50 to $16,082.50, leaving a $1,917.50 shortfall. Switch the delay to zero and back to seven. |
| 0:50 | Click the orange warning. | A $7,950 payroll bill remains due. The delayed $2,450 from Forma Labs explains the gap between the scenarios. Open the invoice to see the payment history assumption. |
| 1:15 | Open Invoices → Late payment risk and expand the evaluation. | Compare two inputs derived from prior payments. The model helps prioritize reminders. Open a row to inspect the invoice. The owner decides what to do. |
| 1:40 | In Cash planner choose Compare early payment options. Try $2,000 on Oakline INV-8280. Inspect the minimum of $1,917.50 and draft a reminder. Only record a receipt if the payment actually arrived. | The remaining balance is $1,850. Cash rises to $30,462.50 and the stressed minimum to $18,082.50. The cushion is only $82.50. No reminder or payment request is sent. |
| 2:15 | Open Payout review → Both totals agree. | Two $100 charges less $6 in fees match a $194 deposit. Sales also total $200. At order level O-104 appears twice and O-105 is missing. Preview the extra receipt and restore it. |
| 2:45 | Open API docs, then run the MCP check if asked. | The REST API serves the UI. An MCP client discovers and calls read-only tools. Both call the same calculation code. |

### The arithmetic to remember

The first six days include $580 in advertising, $3,850 for operations and $7,950 in payroll. Subtracting these from $28,462.50 gives $16,082.50. In the base case, $2,450 comes in before payroll, taking the low to $18,532.50. Under stress it arrives later. The $2,000 receipt moves money forward from a later expected payment and reduces that invoice’s future balance by exactly $2,000. The projected 30-day ending cash stays $27,980.50 under the same seven-day delay.

### Optional second demonstration

In **Payout review → Invoice and payment**, select **Review**, set **Reviewed** and add a note. Search for **INV-41**, select **Record receipt**, and choose **po_605**. The API checks the invoice ID, single charge, matching amount, scope, review state and previous use. Open Transactions. The $100 gross inflow and $3 fee yield a single $97 change in cash. The payment linked to the invoice creates no second sale.

## Show how the app handles mistakes

1. Ask “What if I collect 80%?” and inspect the validated percentage. A fresh demo shows $18,042.50. Then ask “What if I pay an extra $500 bill?” The missing day matters, so the assistant asks for it.
2. Run the example receipt through OCR. Check the detected $42.50 against the image and explain that a person approves each entry. In the demo, mark it paid and open it again to correct a mistaken payment. Show the original and the reason together.
3. Explain the deployment boundary. Online visitors get separate temporary books. The local owner can create businesses, delegate work and enable private S3 backups. The public version uses local retrieval and a constrained parser. Generative answers and model-proposed tool calls require a configured Ollama server.

## Follow-up questions worth practicing

| Question | A concrete answer |
| --- | --- |
| What makes the model explainable? | It is a logistic regression on the past fraction paid more than three days late and the average capped delay. The detail panel shows the observations and model evaluation. Customer names only group history. |
| How did you prevent time leakage? | For each historical invoice the features only use payments completed before its issue date. For evaluation the training invoices must settle before the cutoff. The later group must be issued at or after it. This avoids training on unresolved outcomes that were unavailable at prediction time. |
| How good is the model? | In the seeded example, 112 training and 31 later settled invoices produce a Brier score of 0.1116 against a constant baseline of 0.2094. Brier score is mean squared probability error, so lower is better. These synthetic observations share customer patterns. They cannot establish performance on a different business. |
| How does this connect to explainable ML? | Draw on prior work with data leakage and explanations. Ask what information existed at the decision date and which records a user could inspect to challenge a prediction. Distinguish a predictive association from a cause. |
| Where does RAG earn its place? | The assistant selects a supported calculation and retrieves related help passages from eleven indexed notes. TF-IDF and sqlite-vec work locally. With Ollama enabled, a model can draft an explanation using those facts and cited passages. Citation and output checks reduce some failure modes. They cannot prove a claim. |
| What if the model is down? | The exact balances and forecast are Python results. The optional generator can fall back to the computed answer and source notes. The cold-start screen suppresses payment scores when history is sparse. |
| Why do retries matter? | A payment may commit even if the response is lost. A unique per-book payment key makes an exact replay safe. A transaction checks the balance again under a write lock. Competing overpayments and stale settings changes are rejected. |
| Why two storage systems? | SQLite supports the local transactions. User payouts enter a retry queue for optional private S3 backups. The separate business snapshot is manual. Failure to upload leaves local data usable. New activity after the last verified snapshot remains at risk. |
| How would this scale? | For a small book the dashboard reads a consistent snapshot and builds aggregates in memory. For many businesses, move from per-company SQLite files to managed SQL with tenant controls, server pagination, incremental summaries and background fitting. A production accounting system would also need journal entries, refunds, disputes and bank reconciliation controls. |
| What would you measure in a pilot? | Pick time to explain a mismatch, incorrect duplicate flags, forecast error by horizon, and how often users can correctly identify the cause of a shortfall. Compare with the existing workflow. No customer savings have been measured here. |

## Walk through a recurring expense

Schedule a monthly $89.50 internet bill due in three days. Show the reminder and inspect the outgoing projection. Approve the bill, then reopen the same day in Cash planner. The amount appears exactly once. Marking a reminder read does not change the ledger. The job has a unique reminder key, and separate reviewers have separate read states.

## Where to open the code

- In bank.py trace signed net matching, reference checks and confirmation inside a write transaction. Open tests/test_v5.py to demonstrate conflicting imports and concurrent payment attempts.
- In recurring.py compare the forecast occurrences with the next actionable reminder. Inspect quality.py to distinguish user ratings, input parsing, clarification and retrieval checks.

- Show advisor.py for the validated forecast, early receipt ranking and minimum calculation. At $1,917.49 the sample is still one cent below reserve. See tests/test_v4.py for that boundary, the migration and the isolated guest checks.
- Open receipts.py and access.py for the evidence review and access rules.

- Show the payment transaction and forecast function in books.py. Walk through one idempotent retry in tests/test_books.py.
- Compare the issue-time training cutoff in collection_risk.py with the deterministic cash calculation.
- Show the order map in engine.py. Matching by order takes expected linear time in charges and sales rows. Two equal prices alone supply insufficient evidence.
- Show guidance.py and mcp_server.py for retrieval, optional generation and eight read-only tools. The default MCP book is fresh practice data. Explicit workspace access reads your business summaries and saved payouts.
- Show cloud.py and book_backup.py for conditional writes, integrity checks and restore. Infrastructure is provided for AWS. Tests use Moto.

Describe the parts you personally implemented, tested and can defend. Be clear about AI assistance, synthetic examples, simulated provider calls and the scope of validation.
