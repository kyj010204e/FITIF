"""Exercise the human-only gate and training/evaluation contracts with inert fixtures."""

from copy import deepcopy
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_data.compare_step12 import CONDITIONS, compare
from ai_data.curate_step11k import row_digest
from ai_data.expand_step11j import make_new
from ai_data.review_step11l import CHECKS, coverage, read_history, read_ledger, record, release
from ai_data.step11a_cases import build_cases
from ai_data.step12_release import load_release
from ai_data.train_step12 import encode_splits, run


class Step11LPreparationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.ledger = self.path / "reviews.sqlite"
        pool = make_new()
        self.packet = {}
        for route in ("chat_prose", "measurement_planner", "evaluation_json_practice"):
            row = next(item for item in pool if item["target_contract"] == route)
            self.packet[row["dialogue_id"]] = {
                "original": row, "route": "chat_rehearsal" if route == "chat_prose" else route,
                "queue": {"group": row["scenario_group_id"], "row_sha256": row_digest(row),
                          "previous_status": "pending", "clinical": False, "holdout_review": None}}
        self.chat, self.planner, self.evaluation = self.packet

    def decide(self, key, decision="approve", checks=CHECKS, revision=None):
        _, head = read_ledger(self.ledger, self.packet)
        return record(self.ledger, self.packet, key, decision, "synthetic-reviewer", "synthetic test decision",
                      checks, revision, reviewed_head=head)

    def test_readonly_and_unapproved_release_do_not_create_files(self):
        state, head = read_ledger(self.ledger, self.packet)
        self.assertFalse(self.ledger.exists())
        target = self.path / "release"
        with self.assertRaisesRegex(ValueError, "No human-approved"):
            release(self.packet, state, head, self.path, target)
        self.assertFalse(target.exists())

    def test_revision_invalidates_prior_approval_and_requires_another_decision(self):
        first = self.decide(self.chat)
        revision = ["센서와 수동 기록은 따로 보세요. 제공된 평균의 측정 방법이 서로 달라요."]
        second = self.decide(self.chat, "revise", (), revision)
        state, _ = read_ledger(self.ledger, self.packet)
        event = state[self.chat]["event"]
        self.assertEqual(event["previous"], first)
        self.assertEqual(row_digest(event), second)
        self.assertEqual(event["decision"], "revise")
        self.assertEqual(state[self.chat]["messages"][-1]["content"], revision[0])
        self.assertIn("timestamp", event)
        self.assertEqual(event["original_sha256"], self.packet[self.chat]["queue"]["row_sha256"])
        with self.assertRaisesRegex(ValueError, "No human-approved"):
            release(self.packet, state, second, self.path, self.path / "release")
        self.decide(self.chat)
        state, _ = read_ledger(self.ledger, self.packet)
        self.assertEqual(state[self.chat]["messages"][-1]["content"], revision[0])
        self.assertEqual([event["decision"] for event in read_history(self.ledger, self.packet, self.chat)],
                         ["approve", "revise", "approve"])

    def test_clinical_required_holdout_blocked_and_invalid_tool_revision_rejected(self):
        queue = self.packet[self.chat]["queue"]
        queue["clinical"] = True
        with self.assertRaisesRegex(ValueError, "human checks"):
            self.decide(self.chat)
        queue["holdout_review"] = {"id": "fixed"}
        with self.assertRaisesRegex(ValueError, "holdout"):
            self.decide(self.chat, checks=(*CHECKS, "clinical_review"))
        with self.assertRaises(ValueError):
            self.decide(self.planner, "revise", (), ['{"name":"read_blood_pressure","arguments":{"member_id":1}}'])

    def test_stale_and_modified_ledger_fail_closed(self):
        self.decide(self.chat)
        with self.assertRaisesRegex(ValueError, "Ledger changed"):
            record(self.ledger, self.packet, self.planner, "approve", "reviewer", "reason", CHECKS, reviewed_head=None)
        with closing(sqlite3.connect(self.ledger)) as db, db:
            db.execute("UPDATE decisions SET digest = ?", ("a" * 64,))
        with self.assertRaisesRegex(ValueError, "chain mismatch"):
            read_ledger(self.ledger, self.packet)

    def test_release_accepts_latest_approved_service_rows_only_and_rejects_tampering(self):
        for key in self.packet:
            self.decide(key)
        self.decide(self.chat, "exclude", ())
        state, head = read_ledger(self.ledger, self.packet)
        demo = state[self.planner]["messages"]
        validation = [{"id": f"val-{i}", "route": "measurement_planner", "messages": demo} for i in range(20)]
        target = self.path / "release"
        with patch("ai_data.review_step11l.validation_rows", return_value=validation):
            manifest = release(self.packet, state, head, self.path, target)
        data, _ = load_release(target, manifest)
        self.assertEqual([row["id"] for row in data["train"]], [self.planner])
        self.assertEqual(len(data["validation"]), 20)
        with self.assertRaisesRegex(ValueError, "operator-approved"):
            load_release(target, "f" * 64)
        (target / "train.jsonl").write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "file changed"):
            load_release(target, manifest)

    def test_coverage_counts_operations_but_does_not_execute_them(self):
        report = coverage(self.packet)
        self.assertEqual(report["actions"], {"read_glucose": 1})
        self.assertEqual(report["windows"], {"read_glucose:7": 1})

    def test_training_rejects_invalid_release_before_any_gpu_check(self):
        with patch("ai_data.train_step12.gpu_check") as gpu:
            with self.assertRaises(FileNotFoundError):
                run(self.path / "weights", self.path / "missing_release", "b" * 64, self.path / "new_run")
            gpu.assert_not_called()

    def test_length_preflight_reports_supervision_and_never_truncates(self):
        rows = {"train": [{"id": "fixture", "messages": []}]}
        with patch("ai_data.train_step12.encode_dialogue",
                   return_value={"input_ids": [1, 2], "labels": [-100, 2]}):
            _, counts = encode_splits(None, rows)
        self.assertEqual(counts["train"]["assistant_tokens"], 1)
        with patch("ai_data.train_step12.encode_dialogue",
                   return_value={"input_ids": list(range(513)), "labels": [-100] * 512 + [512]}):
            with self.assertRaisesRegex(ValueError, "no truncation"):
                encode_splits(None, rows)

    def test_paired_evaluation_requires_matching_conditions_and_prompts(self):
        cases = build_cases()[:2]
        base = CONDITIONS | {"responses": [{"id": row["id"], "prompt_sha256": sha256(row["id"].encode()).hexdigest(),
                                              "response": "{}"} for row in cases]}
        adapted = deepcopy(base) | {"adapter_sha256": "a" * 64}
        report, blind, key = compare(cases, base, adapted)
        self.assertEqual(report["base"]["total"], 2)
        self.assertEqual({row["base_position"] for row in key}, {"A", "B"})
        self.assertTrue(all(row["human_review"] == "pending" and "base_position" not in row for row in blind))
        adapted["responses"][0]["prompt_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "prompt mismatch"):
            compare(cases, base, adapted)
