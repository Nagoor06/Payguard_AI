import unittest
from copy import deepcopy

from pydantic import ValidationError

from engine import Case, analyze, load_cases, preview, usd


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.cases = load_cases()
        self.example = self.cases["double"]

    def test_cash_can_match_despite_two_sales(self):
        r = analyze(self.example)
        self.assertEqual(
            (r["gross"], r["net"], r["bank"], r["cash_difference"]), (10000, 9700, 9700, 0)
        )
        self.assertEqual((r["sales"], r["possible_extra"]), (20000, 10000))
        self.assertEqual(r["repeated"][0]["docs"], ["SR-81", "SR-82"])

    def test_equality_is_not_identity(self):
        r = analyze(self.cases["legit"])
        self.assertEqual((r["status"], r["possible_extra"]), ("clear", 0))

    def test_no_reference_abstains(self):
        r = analyze(self.cases["unknown"])
        self.assertEqual((r["status"], r["unlinked"], r["repeated"]), ("unknown", ["SR-82"], []))

    def test_offsetting_errors_are_visible(self):
        r = analyze(self.cases["offset"])
        self.assertEqual((r["cash_difference"], r["sales_difference"]), (0, 0))
        self.assertEqual((r["repeated"][0]["order"], r["missing"]), ("O-104", ["O-105"]))

    def test_payment_does_not_duplicate_invoice(self):
        r = analyze(self.cases["paid"])
        self.assertEqual((r["status"], r["sales"]), ("clear", 10000))

    def test_cash_shortfall_is_not_duplicate(self):
        r = analyze(self.cases["gap"])
        self.assertEqual(
            (r["status"], r["cash_difference"], r["possible_extra"]), ("review", -100, 0)
        )

    def test_trial_does_not_mutate_input(self):
        old = deepcopy(self.example)
        trial = preview(self.example, "SR-82")
        self.assertEqual(analyze(trial)["sales"], 10000)
        self.assertEqual(analyze(trial)["bank"], analyze(old)["bank"])
        self.assertEqual(old, self.example)

    def test_trial_cannot_hide_missing_order(self):
        self.assertEqual(analyze(preview(self.cases["offset"], "SR-82"))["status"], "unknown")

    def test_trial_rejects_valid_receipt(self):
        with self.assertRaises(ValueError):
            preview(self.cases["legit"], "SR-81")

    def test_mismatched_sale_needs_review(self):
        c = deepcopy(self.example)
        c.documents[1].cents = 3000
        r = analyze(c)
        self.assertEqual((r["status"], r["repeated"], r["partial"]), ("unknown", [], ["O-104"]))

    def test_fractions_and_mixed_scope_rejected(self):
        for field, bad in [("bank_cents", 97.01), ("bank_cents", True), ("currency", "EUR")]:
            with self.subTest(field=field, value=bad), self.assertRaises(ValidationError):
                Case.model_validate(self.example.model_dump() | {field: bad})

    def test_event_replay_is_not_a_new_sale(self):
        for field in ["charges", "documents"]:
            data = self.example.model_dump()
            data[field].append(data[field][0])
            with self.subTest(field=field), self.assertRaises(ValidationError):
                Case.model_validate(data)

    def test_wrong_invoice_reference_is_rejected(self):
        data = self.cases["paid"].model_dump()
        data["documents"][1]["invoice"] = "INV-99"
        with self.assertRaises(ValidationError):
            Case.model_validate(data)

    def test_one_cent_difference_never_rounds_to_zero(self):
        c = deepcopy(self.example)
        c.bank_cents -= 1
        self.assertEqual(usd(analyze(c)["cash_difference"]), "-$0.01")
