import unittest

from ai_data.preprocess_aihub_71703 import (
    balanced_sample, clean_text, plan_splits, prepare, privacy_flags, reconstruct, review_context,
)


def row(key, prefix, answer, *, age=74, topic="공원", question="그 이야기를 더 해 주실래요?"):
    return prepare(key, {"audioFile": f"{prefix}_{topic}.wav", "textFile": f"{prefix}_{topic}.txt", "keyword": topic,
                         "teller": [{"나이": age}],
                         "qa": [{"question": question, "answer": answer}]}, topic=topic)


class PreprocessTests(unittest.TestCase):
    def test_reconstruct_preserves_empty_slot_boundaries_and_same_role_segments(self):
        turns = reconstruct([
            {"answer": "그라제요."}, {"question": " ", "answer": "그, 뒤에 갔지요."},
            {"question": "무엇을 봤어요?", "answer": None}, {"question": "기억나는 것만요."},
            {"answer": "바람이 불었어요."},
        ])
        self.assertEqual([turn.role for turn in turns], ["narrator", "interviewer", "narrator"])
        self.assertEqual(turns[0].slots, (0, 1))
        self.assertEqual(turns[0].segments, ("그라제요.", "그, 뒤에 갔지요."))
        self.assertEqual(turns[1].slots, (2, 3))

    def test_clean_preserves_dialect_repairs_units_negation_and_symbols(self):
        text = "  그라제요, 어...  １２ mg/dL 아니,  13이요.\n안 혔어요. [웃음]  "
        self.assertEqual(clean_text(text), "그라제요, 어... １２ mg/dL 아니, 13이요. 안 혔어요. [웃음]")
        with self.assertRaises(ValueError):
            clean_text("문장\u202e")
        with self.assertRaises(ValueError):
            reconstruct([{"answer": True}])

    def test_privacy_flags_and_quarantine_prevent_review(self):
        text = "이름은 가상인, 모형로 7. 010-0000-0000, dummy@example.test. 1980년 2월 4일 사고 뒤 수술."
        self.assertTrue({"name", "address", "phone_like", "email_like", "identifying_event", "health"}
                        <= privacy_flags(text))
        candidate = row("r", "00001", text)
        assignments = plan_splits([candidate], seed=2)
        self.assertEqual(assignments["r"][1], "quarantine")
        self.assertNotIn(text, repr(candidate))
        with self.assertRaises(ValueError):
            review_context(candidate, 1, assignments)

    def test_split_joins_same_prefix_exact_narration_and_near_duplicates_transitively(self):
        base = "어릴 적에는 강가에서 돌을 주워 주머니에 넣고 돌아오는 길에 나뭇잎을 모아 놀았어요"
        records = [
            row("a", "00001", "먼 길을 걸어갔어요."),
            row("b", "00001_2", base),
            row("c", "00002", base, question="다른 질문"),
            row("d", "00003", base + " 자주요"),
            row("e", "00004", "창가 책장에 엽서를 세웠어요."),
        ]
        plan = plan_splits(records, seed=10)
        self.assertEqual(plan, plan_splits(reversed(records), seed=10))
        self.assertEqual({plan[key][:2] for key in "abcd"}, {plan["a"][:2]})
        self.assertNotEqual(plan["a"][0], plan["e"][0])

    def test_unresolved_group_quarantines_linked_duplicate(self):
        records = [row("unknown", "unresolved", "나뭇잎을 모았어요."),
                   row("known", "00001", "나뭇잎을 모았어요.")]
        plan = plan_splits(records, seed=1)
        self.assertEqual({assignment[1] for assignment in plan.values()}, {"quarantine"})
        with self.assertRaises(ValueError):
            review_context(records[1], 1, plan)

    def test_sampling_rotates_strata_and_uses_one_record_per_group(self):
        records = [row("a", "001", "가던 길에 노래했어요.", age=65),
                   row("b", "001_1", "들러서 편지를 읽었어요.", age=66),
                   row("c", "002", "나무 옆에서 오래 기다렸어요.", age=85, topic="정원")]
        assignment = {key: (group, "train", ()) for key, group in (("a", "a"), ("b", "a"), ("c", "c"))}
        result = balanced_sample(records, assignment, split="train", limit=3, seed=7)
        self.assertEqual(len(result), 2)
        self.assertIn("c", result)
        self.assertEqual(result, balanced_sample(reversed(records), assignment, split="train", limit=3, seed=7))

    def test_review_context_marks_next_prompt_as_candidate_only(self):
        record = prepare("r", {"audioFile": "12345_집.wav", "textFile": "12345_집.txt", "keyword": "집", "qa": [
            {"question": "기억나는 일이 있나요?", "answer": "비 오는 날 뛰었지요."},
            {"question": "어디까지 뛰셨어요?", "answer": "문 앞까지요."},
        ]}, topic="집")
        plan = plan_splits([record], seed=5)
        context = review_context(record, 1, plan)
        self.assertEqual(context["user_text"], "비 오는 날 뛰었지요.")
        self.assertEqual(context["candidate_next_prompt"], ("어디까지 뛰셨어요?",))
        self.assertTrue(context["assistant_review_required"])
        self.assertNotIn("messages", context)
        with self.assertRaises(ValueError):
            review_context(record, 0, plan)

    def test_reference_mismatch_cannot_supply_a_tentative_group(self):
        source = {"audioFile": "12345_집.wav", "textFile": "12345_집.txt", "keyword": "집",
                  "qa": [{"answer": "비 오는 날 뛰었지요."}]}
        self.assertEqual(prepare("r", source, topic="집").speaker_group, "12345")
        for text_file in (None, "99999_집.txt", "12345_산.txt", "12345_집.wav", "../12345_집.txt"):
            with self.subTest(text_file=text_file):
                record = prepare("r", {**source, "textFile": text_file}, topic="집")
                self.assertIsNone(record.speaker_group)
                self.assertIn("unconfirmed_group_key", record.quarantine)
