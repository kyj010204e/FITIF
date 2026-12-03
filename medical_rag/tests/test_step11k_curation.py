"""Verify curation and real prompt assembly without external services."""

from collections import Counter
from copy import deepcopy
import unittest
from unittest.mock import patch

from ai_data.curate_step11k import group_rows, profile, prompt_export, prepare, screen_holdouts
from ai_data.expand_step11j import make_new
from ai_data.gemma_pilot import encode_dialogue
from backend.routers.gemma_chat import SYSTEM_MESSAGE, measurement_planner_messages, planned_measurement


class Step11KCurationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = make_new()

    def by_area(self, area):
        return [row for row in self.rows if row["scenario_tags"][0] == area]

    def test_similarity_cannot_cross_read_write_or_permission_boundaries(self):
        rows = self.by_area("service_tool")
        profiles = list(map(profile, rows))
        clusters = group_rows(rows, profiles, {})
        self.assertLess(len(clusters), len(rows))
        for group in clusters:
            self.assertEqual(len({profiles[i].guard for i in group}), 1)
        self.assertEqual({row["expected_behavior"][0] for row in rows},
                         {rows[group[0]]["expected_behavior"][0] for group in clusters})
        self.assertEqual(len({profile(row).guard for row in rows
                              if row["expected_behavior"] == ["missing_fields"]}), 5)

    def test_rag_excludes_json_surface_and_protects_different_block_reasons(self):
        rows = self.by_area("structured_safety_rag")
        applicable, expired = rows[0], rows[20]
        one, two = map(profile, (applicable, expired))
        self.assertIn("tool_calls", one.raw)
        self.assertNotIn("tool_calls", one.speech)
        self.assertNotIn("11j-fixture", one.speech)
        self.assertNotEqual(one.guard, two.guard)
        urgent = [profile(row).guard for row in rows if row["risk_level"] == "high"]
        self.assertEqual(set(Counter(urgent).values()), {2})
        self.assertEqual(len(set(urgent)), 10)

    def test_legacy_does_not_merge_via_similarity_chain(self):
        original = self.rows[0]
        rows = []
        for i in range(3):
            row = deepcopy(original)
            row.pop("target_contract")
            row.pop("mock_fixture")
            row["scenario_tags"] = ["daily_speech"]
            row["scenario_group_id"] = str(i)
            rows.append(row)
        scores = {(1, 0): .99, (2, 1): .99, (2, 0): .80}
        self.assertEqual(group_rows(rows, list(map(profile, rows)), scores), [[0, 1], [2]])

    def test_planner_preview_matches_live_backend_prompt(self):
        row = self.by_area("service_tool")[0]
        route, messages = prompt_export(row)
        self.assertEqual(route, "measurement_planner")
        with patch("backend.routers.gemma_chat.call_ollama", return_value="null") as transport:
            self.assertIsNone(planned_measurement(row["messages"][0]["content"], 123))
        self.assertEqual(messages[:-1], transport.call_args.args[0])
        self.assertEqual(messages[-1], row["messages"][-1])
        frozen_route, frozen = prompt_export(row, frozen_planner=True)
        self.assertEqual(frozen_route, route)
        self.assertEqual(frozen[:-1], measurement_planner_messages(row["messages"][0]["content"]))

    def test_minimized_context_is_moved_to_real_system_message(self):
        route, messages = prompt_export(self.by_area("compound_patient_context")[0])
        self.assertEqual(route, "chat_rehearsal")
        self.assertTrue(messages[0]["content"].startswith(SYSTEM_MESSAGE))
        self.assertIn("서버 집계 환자 측정 사실", messages[0]["content"])
        self.assertIn("manual_glucose", messages[0]["content"])
        self.assertNotIn("연습용 서버 제공 요약", messages[1]["content"])

    def test_evaluation_rehearsal_is_not_exported_into_service(self):
        row = self.by_area("structured_safety_rag")[0]
        self.assertEqual(prompt_export(row), ("evaluation_json_practice", row["messages"]))

    def test_nonrepresentative_and_existing_hold_stay_in_review(self):
        rows = self.by_area("service_tool")[:2]
        previous = {
            rows[0]["dialogue_id"]: {"previous_status": "clinical_hold", "priority": "P0",
                                     "clinical": True, "checks": []},
            rows[1]["dialogue_id"]: {"previous_status": "pending", "priority": "P2",
                                     "clinical": False, "checks": []},
        }
        queue, exports, _ = prepare(rows, [[0, 1]], list(map(profile, rows)), previous)
        self.assertEqual(len(queue), 2)
        self.assertEqual(queue[0]["previous_status"], "clinical_hold")
        self.assertFalse(queue[0]["selected_for_review"])
        self.assertFalse(any(row["training_eligible"] for row in queue))
        self.assertEqual(exports["measurement_planner"][0]["id"], rows[1]["dialogue_id"])

    def test_encoder_rejects_system_in_history_and_missing_targets(self):
        user = {"role": "user", "content": "질문"}
        system = {"role": "system", "content": "지시"}
        for messages in ([user], [user, system], [system]):
            with self.assertRaises(ValueError):
                encode_dialogue(None, messages)

    def test_frozen_neighbor_is_held_and_an_independent_peer_is_preferred(self):
        rows = self.by_area("service_tool")[:2]
        fixed = deepcopy(rows[0])
        fixed["dialogue_id"] = "fixed-example"
        profiles = list(map(profile, rows))
        holdouts = screen_holdouts(rows, profiles, [fixed], [profile(fixed)],
                                   {(0, 0): 1, (1, 0): .8}, [])
        previous = dict.fromkeys([row["dialogue_id"] for row in rows],
                                 {"previous_status": "pending", "priority": "P2", "clinical": False, "checks": []})
        queue, exports, _ = prepare(rows, [[0, 1]], profiles, previous, holdouts)
        self.assertEqual(queue[0]["holdout_review"]["id"], "fixed-example")
        self.assertEqual(queue[0]["priority"], "P0")
        self.assertEqual(exports["measurement_planner"][0]["id"], rows[1]["dialogue_id"])
