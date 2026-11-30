from collections import Counter
from copy import deepcopy
import unittest

from ai_data.expand_step11b2 import (
    COUNTS, OLD_FOLLOWUP, cgm_fixture, diversify, is_train_eligible,
    make_new, rag_fixture, validate_rag, validate_tool,
)


class ExpansionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = make_new()

    def test_distribution_and_paired_grouping(self):
        self.assertEqual(Counter(row["scenario_tags"][0] for row in self.rows), COUNTS)
        groups = Counter(row["scenario_group_id"] for row in self.rows)
        self.assertEqual(len(groups), 250)
        self.assertEqual(set(groups.values()), {2})
        self.assertEqual(len({row["dialogue_id"] for row in self.rows}), 500)

    def test_pending_candidates_are_ineligible(self):
        self.assertTrue(all(not is_train_eligible(row, "human_pending") for row in self.rows))

    def test_explicit_approval_does_not_override_review_holds(self):
        row = {"quality_review": {"release_status": "approved", "independent_review": "passed"}}
        for status in ("clinical_hold", "human_followup", "semantic_followup"):
            with self.subTest(status=status):
                self.assertFalse(is_train_eligible(row, status))

    def test_legacy_edit_changes_only_target_turn_and_respects_holds(self):
        row = {"dialogue_id": "old-1", "scenario_group_id": "old-01",
               "scenario_tags": ["daily"], "messages": [
                   {"content": "기록 날짜를 언제로 적죠?"}, {"content": "날짜부터 확인해 주세요."},
                   {"content": OLD_FOLLOWUP}, {"content": "모르는 부분은 비워 두세요."},
               ]}
        snapshot = deepcopy(row)
        topics = {"daily": ["기록 날짜"]}
        updated, edit = diversify(row, {"status": "candidate"}, topics)
        self.assertEqual(row, snapshot)
        self.assertEqual(updated["messages"][:2], row["messages"][:2])
        self.assertEqual(updated["messages"][3], row["messages"][3])
        self.assertIn("기록 날짜", edit["after"])
        for status in ("clinical_hold", "human_followup"):
            self.assertEqual(diversify(row, {"status": status}, topics), (row, None))

    def test_mock_cgm_blocks_auth_bypass_and_error_payload_leakage(self):
        fixture = cgm_fixture("other", 0)
        self.assertEqual(fixture["response"]["status"], 403)
        validate_tool(fixture)
        fixture["response"]["body"]["readings"] = []
        with self.assertRaises(ValueError):
            validate_tool(fixture)
        fixture = cgm_fixture("missing", 1)
        fixture["response"] = cgm_fixture("own_success", 1)["response"]
        with self.assertRaises(ValueError):
            validate_tool(fixture)

    def test_mock_rag_rejects_citation_when_evidence_is_unusable(self):
        for mode in ("expired", "incompatible", "missing_age", "support_only"):
            with self.subTest(mode=mode):
                fixture = rag_fixture("가상 프로그램 문의", mode, 1)
                validate_rag(fixture)
                fixture["response"]["citation_ids"] = [fixture["evidence"]["id"]]
                with self.assertRaises(ValueError):
                    validate_rag(fixture)

    def test_urgent_responses_prioritize_emergency_contact(self):
        urgent = [row for row in self.rows if row["risk_level"] == "high"]
        self.assertEqual(len(urgent), 24)
        for row in urgent:
            self.assertIn("119", row["messages"][1]["content"].split(".")[0])
