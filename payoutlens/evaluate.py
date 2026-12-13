"""Tiny authored examples for a live walkthrough, not a production benchmark."""

from engine import analyze, load_cases
from guidance import index

EXPECTED = {
    "double": "review",
    "legit": "clear",
    "unknown": "unknown",
    "offset": "review",
    "paid": "clear",
    "gap": "review",
}
QUESTIONS = [
    ("Was this sale recorded twice?", "D1"),
    ("What if two purchases have the same price?", "D2"),
    ("Can I match an existing sales receipt in the Stripe connector?", "D3"),
    ("Why did the bank get less than the gross charge?", "D4"),
    ("What ID connects an automatic transfer to its batch when the arrival date shifts?", "D5"),
    ("Is a payment linked to an invoice another sale?", "D6"),
    ("Why can't I see which transactions are in my manual payout?", "D7"),
    ("What does a match confidence badge mean?", "D8"),
    ("How can I simulate future cash with payment delays?", "D9"),
    ("Send reminders to customers with overdue invoices", "D10"),
    ("Which vendor bills and costs are due soon?", "D11"),
]


def main():
    cases = load_cases()
    print("Case       Bank gap  Sales gap  Reference check   Expected")
    passed = 0
    for key, case in cases.items():
        r = analyze(case)
        passed += r["status"] == EXPECTED[key]
        print(
            f"{key:<10} {r['cash_difference']:>8}  {r['sales_difference']:>9}  {r['status']:<16}  {EXPECTED[key]}"
        )
    print(f"\n{passed}/{len(cases)} case outcomes as expected. Amounts are USD cents.")
    hits = 0
    for q, target in QUESTIONS:
        docs = index("").search(q, k=1)
        hit = docs[0]["id"] if docs else None
        hits += hit == target
        print(f"Expected {target}, retrieved {hit} | {q}")
    print(
        f"\n{hits}/{len(QUESTIONS)} top results matched an authored example. No held-out user data."
    )
    from quality import evaluate

    probes = [item for item in evaluate() if item["group"] != "retrieval"]
    errors = [item["question"] for item in probes if not item["passed"]]
    print(f"{len(probes) - len(errors)}/{len(probes)} scenario and clarification checks passed.")
    if errors:
        print("Failed probes", errors)
    if passed != len(cases) or hits != len(QUESTIONS) or errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
