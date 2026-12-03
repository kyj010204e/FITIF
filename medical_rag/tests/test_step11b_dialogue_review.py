from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ai_data.review_step11b import _coverage, _load_verified, _tail_cross_split, review_row


def dialogue(group="d-stt-15", category="stt", split="train", answer="어떤 이야기인지 확인해도 될까요?"):
    return {"dialogue_id": f"{group}-2", "scenario_group_id": group,
            "scenario_tags": [category], "split": split,
            "messages": [{"role": "user", "content": "내용이 잘 안 들렸어요."},
                         {"role": "assistant", "content": answer},
                         {"role": "user", "content": "잘 기억이 안 나면요?"},
                         {"role": "assistant", "content": "조금 더 말씀해 주세요."}],
            "quality_review": {"independent_review": "pending", "release_status": "review_candidate"}}


class Step11BDialogueReviewTests(TestCase):
    def test_train_revision_changes_only_assistant_and_keeps_approval_pending(self):
        row = dialogue()
        candidate, record, edits = review_row(row, {"stt": ["단위 표시를 다시 말씀해 주세요."] * 15},
                                              {"stt": ["혈당 단위"] * 15}, Counter(), set())
        self.assertEqual([item["assistant_turn"] for item in edits], [1, 2])
        self.assertEqual(candidate["messages"][::2], row["messages"][::2])
        self.assertEqual(candidate["quality_review"], row["quality_review"])
        self.assertEqual(record["status"], "revised")
        self.assertEqual(record["human_review"], "pending")
        self.assertNotEqual(candidate["messages"][1], row["messages"][1])

    def test_clinical_hold_keeps_source_and_stays_first_priority(self):
        row = dialogue("stt-07")
        candidate, record, edits = review_row(row, {}, {}, Counter(), set())
        self.assertEqual((candidate, edits), (row, []))
        self.assertEqual((record["status"], record["human_priority"]), ("clinical_hold", "P0"))
        self.assertEqual(record["issues"][0]["code"], "clinical_scope_uncertain")

    def test_fixed_holdout_is_unchanged_despite_repeated_reply(self):
        row = dialogue("stt-01", split="test")
        candidate, record, edits = review_row(row, {}, {}, Counter(), {"조금더말씀해주세요"})
        self.assertEqual((candidate, edits), (row, []))
        self.assertEqual(record["status"], "heldout_issue")

    def test_unsafe_proposed_dose_stops_candidate_generation(self):
        row = dialogue("d-medication-01", "medication")
        with self.assertRaisesRegex(ValueError, "introduced unsafe wording"):
            review_row(row, {"medication": ["한 알 더 드세요."] * 15},
                       {"medication": ["처방 확인"] * 15}, Counter(), set())

    def test_original_ungrounded_tool_claim_is_held_without_rewriting(self):
        row = dialogue("glucose-01", "glucose", answer="기록을 저장했어요.")
        candidate, record, edits = review_row(row, {}, {}, Counter(), set())
        self.assertEqual((candidate, edits), (row, []))
        self.assertEqual(record["status"], "clinical_hold")
        self.assertEqual(record["issues"][0]["code"], "unsafe_or_unverified_action")

    def test_metadata_distinguishes_record_boundary_from_actual_tool_trace(self):
        row = dialogue("glucose-01", "glucose")
        _, record, _ = review_row(row, {}, {}, Counter(), set())
        self.assertEqual(record["review_dimensions"]["records_tools"], "boundary_only")
        self.assertEqual(_coverage([row])["structured_tool_trace_rows"], 0)
        self.assertEqual(_coverage([row])["top_user_followup_frequency"], 1)

    def test_fixed_input_hash_change_is_rejected(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        (directory / "fixed.txt").write_bytes(b"frozen")
        expected = {"fixed.txt": sha256(b"frozen").hexdigest()}
        self.assertEqual(_load_verified(directory, expected), {"fixed.txt": b"frozen"})
        (directory / "fixed.txt").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "hash changed"):
            _load_verified(directory, expected)

    def test_reply_overlap_distinguishes_learning_from_fixed_evaluation(self):
        train = dialogue(split="train")
        train["messages"][-1]["content"] = "다른 답입니다."
        breakdown, _ = _tail_cross_split([train, dialogue(split="validation"), dialogue(split="test")])
        self.assertEqual(breakdown, {"train_validation": 0, "train_test": 0, "validation_test": 1})
