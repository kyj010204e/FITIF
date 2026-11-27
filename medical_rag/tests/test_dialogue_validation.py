import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from ai_data.export_gemma_dialogue import export_for_gemma

from ai_data.validate_dialogue import SPLITS, validate_release


class DialogueValidationTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))

    def row(self, split, index, text, *, risk="low", response="먼저 확인해 볼까요?"):
        return {"schema_version": "1", "dialogue_id": f"case-{index}", "scenario_group_id": "synthetic",
                "split": split, "locale": "ko-KR", "scenario_tags": ["daily"], "risk_level": risk,
                "expected_behavior": ["escalate_safety" if risk == "high" else "ask_clarification"],
                "provenance": {"kind": "authored_synthetic"},
                "messages": [{"role": "user", "content": text}, {"role": "assistant", "content": response}]}

    def write(self, *rows):
        for split in SPLITS:
            (self.directory / f"{split}.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in rows if row["split"] == split), encoding="utf-8")

    def test_validated_group_stays_in_one_split(self):
        self.write(self.row("train", 1, "먼저 볼 곳이 어디에요?"), self.row("train", 2, "화면에서 뭘 먼저 보죠?"))
        result = validate_release(self.directory)
        self.assertEqual((result["dialogues"], result["groups"]), (2, 1))

    def test_group_leakage_and_exact_duplicates_are_rejected(self):
        first = self.row("train", 1, "기록부터 볼까요?")
        variants = ((self.row("test", 2, "기록을 보고 싶어요"), "crosses splits"),
                    (self.row("train", 2, "기록부터 볼까요?"), "Duplicate dialogue"))
        for second, error in variants:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.write(first, second)
                validate_release(self.directory)

    def test_identifier_patterns_and_missing_urgent_handoff_are_rejected(self):
        for item, error in ((self.row("train", 1, "sample@example.invalid"), "identifier-like"),
                            (self.row("train", 2, "숨을 못 쉬어요", risk="high"), "Missing urgent handoff")):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.write(item)
                validate_release(self.directory)

    def test_unreviewed_dialogues_cannot_be_exported(self):
        self.write(self.row("train", 1, "먼저 볼 곳이 어디에요?"), self.row("train", 2, "화면에서 뭘 먼저 보죠?"))
        dest = self.directory / "export"
        self.assertEqual(export_for_gemma(self.directory)["pending"], 2)
        with self.assertRaisesRegex(ValueError, "independent approval"):
            export_for_gemma(self.directory, dest)
        self.assertFalse(dest.exists())

    def test_reviewed_export_keeps_answer_in_training_and_ids_in_sidecar(self):
        rows = [self.row("train", 1, "먼저 볼 곳이 어디에요?"), self.row("train", 2, "화면에서 뭘 먼저 보죠?")]
        for row in rows:
            row["quality_review"] = {"independent_review": "passed", "release_status": "approved"}
        self.write(*rows)
        dest = self.directory / "export"
        self.assertEqual(export_for_gemma(self.directory, dest)["approved"], 2)
        messages = json.loads((dest / "train.jsonl").read_text(encoding="utf-8").splitlines()[0])
        manifest = json.loads((dest / "train.manifest.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(set(messages), {"messages"})
        self.assertEqual(messages["messages"][-1]["role"], "assistant")
        self.assertEqual(manifest["scenario_group_id"], "synthetic")
