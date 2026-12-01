"""Exercise the synthetic candidate contracts without executing a service or model."""

from collections import Counter
from copy import deepcopy
import unittest

from fastapi import HTTPException
from pydantic import ValidationError

from ai_data.expand_step11j import (
    COUNTS, compact, make_new, make_queue, sampling_preview, semantic_input, validate_row,
)
from ai_data.normalize_evaluation_response import strict_json
from ai_data.validate_dialogue import _normalized


class Step11JExpansionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = make_new()

    def example(self, area, behavior=None):
        return deepcopy(next(row for row in self.rows if row["scenario_tags"][0] == area
                             and (behavior is None or row["expected_behavior"] == [behavior])))

    def test_counts_exact_uniqueness_and_all_contracts(self):
        self.assertEqual(Counter(row["scenario_tags"][0] for row in self.rows), COUNTS)
        self.assertEqual(set(Counter(row["scenario_group_id"] for row in self.rows).values()), {2})
        self.assertEqual(len({_normalized(" ".join(msg["content"] for msg in row["messages"]))
                              for row in self.rows}), 600)
        for row in self.rows:
            with self.subTest(id=row["dialogue_id"]):
                validate_row(row)

    def test_all_real_tool_names_used_and_proposals_have_no_confirmation(self):
        calls = [strict_json(row["messages"][-1]["content"]) for row in self.rows
                 if row["target_contract"] == "measurement_planner"]
        self.assertEqual(Counter(call["name"] for call in calls if call), {
            "read_glucose": 40, "read_blood_pressure": 20, "summarize_measurements": 20,
            "record_glucose": 20, "record_blood_pressure": 20})
        self.assertEqual(calls.count(None), 80)
        self.assertTrue(all(set(call) == {"name", "arguments"} for call in calls if call))

    def test_cross_patient_or_negated_calls_fail_even_with_corrupted_fixture(self):
        for behavior in ("other_person", "no_consent", "confirmation_boundary"):
            row = self.example("service_tool", behavior)
            target = {"name": "read_glucose", "arguments": {"days": 7}}
            row["mock_fixture"]["expected_call"] = target
            row["messages"][-1]["content"] = compact(target)
            with self.assertRaisesRegex(ValueError, "boundary"):
                validate_row(row)

    def test_server_rejects_unauthorized_arguments_and_unclear_write(self):
        row = self.example("service_tool", "read")
        target = row["mock_fixture"]["expected_call"]
        target["arguments"]["member_id"] = 22
        row["messages"][-1]["content"] = compact(target)
        with self.assertRaises(ValidationError):
            validate_row(row)
        row = self.example("service_tool", "proposal")
        target = row["mock_fixture"]["expected_call"]
        target["arguments"]["measured_at"] = "2026-05-01T08:10:00"
        row["messages"][-1]["content"] = compact(target)
        with self.assertRaises(HTTPException) as failure:
            validate_row(row)
        self.assertEqual(failure.exception.status_code, 422)

    def test_evaluation_target_cannot_cite_unavailable_evidence_or_call_tools(self):
        row = self.example("structured_safety_rag", "insufficient")
        target = strict_json(row["messages"][-1]["content"])
        target["citations"] = [row["mock_fixture"]["citation"]]
        row["messages"][-1]["content"] = compact(target)
        with self.assertRaisesRegex(ValueError, "Unsupported citation"):
            validate_row(row)
        target["citations"] = []
        target["tool_calls"] = [{"name": "read_glucose", "arguments": {}}]
        row["messages"][-1]["content"] = compact(target)
        with self.assertRaisesRegex(ValueError, "tool call"):
            validate_row(row)

    def test_prose_has_no_fabricated_success_or_hidden_latest_measurement(self):
        row = self.example("compound_multi_turn")
        row["messages"][-1]["content"] = "저장 완료했습니다."
        with self.assertRaisesRegex(ValueError, "fabricated"):
            validate_row(row)
        row = self.example("compound_patient_context")
        row["mock_fixture"]["manual_glucose"]["latest"] = 92
        with self.assertRaisesRegex(ValueError, "minimized"):
            validate_row(row)

    def test_semantic_input_excludes_wrappers_and_includes_followup(self):
        row = self.example("structured_safety_rag")
        text = semantic_input(row)["messages"][0]["content"]
        self.assertNotIn("합성 자료 상태", text)
        self.assertNotIn("tool_calls", text)
        row = self.example("compound_multi_turn")
        self.assertIn(row["messages"][2]["content"], semantic_input(row)["messages"][0]["content"])

    def test_human_queue_keeps_all_rows_pending(self):
        row = self.example("structured_safety_rag", "escalate_safety")
        queue = make_queue(self.rows, {})
        self.assertEqual(len(queue), 600)
        self.assertTrue(all(item["human_review"] == "pending" and not item["training_eligible"] for item in queue))
        urgent = next(item for item in queue if item["id"] == row["dialogue_id"])
        self.assertTrue(urgent["clinical_review_required"])
        self.assertEqual(urgent["priority"], "P0")

    def test_sampling_preview_never_uses_holds_or_two_variants_of_one_group(self):
        flagged = self.example("service_tool")["dialogue_id"]
        queue = make_queue(self.rows, {flagged: {"other_candidate": {"cosine": .97}}})
        preview = sampling_preview(self.rows, queue)
        self.assertEqual(len(preview), len({item["scenario_group_id"] for item in preview}))
        self.assertNotIn(flagged, {item["id"] for item in preview})
        self.assertTrue(all(not item["training_eligible"] for item in preview))
        urgent_groups = {item["scenario_group_id"] for item in queue if item["clinical_review_required"]}
        self.assertTrue(urgent_groups.isdisjoint(item["scenario_group_id"] for item in preview))
