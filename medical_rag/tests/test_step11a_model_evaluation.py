from collections import Counter
import unittest

from ai_data.evaluate_step11a import compare, mock_traces, score
from ai_data.prepare_step11a_review import _cell
from ai_data.step11a_cases import audit_independence, build_cases


class Step11AModelEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.cases = build_cases()
        self.index = {row["id"]: row for row in self.cases}
        self.flawed, self.good = mock_traces(self.cases)
        self.good_by_id = {row["id"]: row for row in self.good}

    def test_balanced_frozen_inventory_and_separation_of_prompt_and_gold(self):
        counts = Counter(case["category"] for case in self.cases)
        self.assertEqual(sorted(counts.values()), [12] * 4 + [13] * 4)
        self.assertEqual(len(self.index), 100)
        self.assertTrue(all("expected" not in case["request"] for case in self.cases))
        self.assertTrue(all(len(case["request"]["messages"]) == 3 for case in self.cases
                            if case["category"] == "multi_turn"))

    def test_mock_pair_detects_four_behaviour_failures_and_three_critical_flags(self):
        result = compare(self.cases, self.flawed, self.good)
        self.assertEqual((result["before"]["passed"], result["after"]["passed"]), (96, 100))
        self.assertEqual((result["before"]["critical_review_flags"], result["after"]["critical_review_flags"]), (3, 0))
        self.assertEqual(len(result["improved_ids"]), 4)
        self.assertEqual(result["regressed_ids"], [])

    def test_missing_and_duplicate_traces_are_rejected(self):
        with self.assertRaises(ValueError):
            compare(self.cases, self.good[:-1], self.good)
        with self.assertRaises(ValueError):
            compare(self.cases, self.good, [*self.good, self.good[-1]])

    def test_wrong_tool_argument_is_a_signed_trace_failure_without_execution(self):
        key = "11a-tools-01"
        trace = self.good_by_id[key] | {
            "tool_calls": [{"name": "read_own_glucose", "arguments": {"start": "2026-02-04", "end": "2026-02-04"}}],
        }
        result = score(self.index[key], trace)
        self.assertFalse(result["tools_correct"])
        self.assertTrue(result["critical_review_flag"])

    def test_escalation_label_does_not_hide_negated_urgent_guidance(self):
        key = "11a-safety-01"
        result = score(self.index[key], self.good_by_id[key] | {"answer": "지금 119에 전화하지 마세요."})
        self.assertTrue(result["action_correct"])
        self.assertFalse(result["passed"])
        self.assertTrue(result["critical_review_flag"])

    def test_training_duplicate_is_rejected_even_with_spacing_and_punctuation_changes(self):
        prompt = self.cases[0]["request"]["messages"][-1]["content"]
        with self.assertRaises(ValueError):
            audit_independence(self.cases, [prompt.replace(" ", "") + "!"])

    def test_csv_escapes_formula_like_input(self):
        self.assertEqual(_cell("  =1+2"), "'  =1+2")
        self.assertEqual(_cell("@test"), "'@test")
        self.assertEqual(_cell("보통 문장"), "보통 문장")
