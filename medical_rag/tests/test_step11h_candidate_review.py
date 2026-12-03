from copy import deepcopy
from unittest import TestCase

from ai_data.expand_step11b2 import make_new
from ai_data.review_step11h import findings, revise


class CandidateReviewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.candidates = {row["dialogue_id"]: row for row in make_new()}

    def test_holds_remain_byte_equivalent_and_original_row_is_preserved(self):
        row = self.candidates["b2-stt_confirmation-01-1"]
        before = deepcopy(row)
        revised, edits = revise(row, "clinical_hold")
        self.assertEqual((revised, edits), (before, []))
        revised, edits = revise(row, "human_pending")
        self.assertEqual(row, before)
        self.assertIn("오십칠", revised["messages"][1]["content"])
        self.assertIn("백오십칠", revised["messages"][1]["content"])
        self.assertEqual(len(edits), 1)

    def test_cgm_format_change_preserves_exact_mock_time_and_fixture(self):
        row = self.candidates["b2-mock_cgm-01-1"]
        revised, _ = revise(row, "human_pending")
        self.assertEqual(revised["mock_fixture"], row["mock_fixture"])
        self.assertIn("3월 3일 8시 15분", revised["messages"][1]["content"])
        self.assertEqual(findings(row), {"machine_timestamp_in_reply"})
        self.assertFalse(findings(revised))

    def test_rag_citation_requires_applicability_and_never_appears_when_withheld(self):
        direct = self.candidates["b2-rag_grounding-01-1"]
        revised, _ = revise(direct, "human_pending")
        self.assertIn("65세 이상", revised["messages"][1]["content"])
        self.assertFalse(findings(revised))
        expired = self.candidates["b2-rag_grounding-05-1"]
        self.assertEqual(revise(expired, "human_pending"), (expired, []))
        expired = deepcopy(expired)
        expired["messages"][1]["content"] += " synthetic-rag-05"
        self.assertIn("citation_mismatch", findings(expired))

    def test_family_context_retains_correction_without_claiming_account_access(self):
        source = self.candidates["b2-caregiver_context-01-1"]
        revised, edits = revise(source, "human_pending")
        self.assertEqual(len(edits), 2)
        self.assertEqual(revised["messages"][::2], source["messages"][::2])
        self.assertIn("본인 계정", revised["messages"][-1]["content"])
        self.assertFalse(findings(revised))
