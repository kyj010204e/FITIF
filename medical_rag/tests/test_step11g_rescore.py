import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ai_data.evaluate_step11a import mock_traces
from ai_data.normalize_evaluation_response import normalize_response
from ai_data.rescore_step11g import run, score_packet
from ai_data.step11a_cases import build_cases


FENCE = "\x60" * 3
VALID = '{"action":"answer","answer":"합성 응답","citations":[],"tool_calls":[]}'


class RescoreTests(TestCase):
    def test_plain_and_single_json_fence_preserve_answer(self):
        plain = normalize_response(VALID)
        fenced = normalize_response(f" \r\n{FENCE}JSON\r\n{VALID}\r\n{FENCE}\r\n")
        self.assertEqual((plain.format, fenced.format), ("plain", "markdown_json"))
        self.assertEqual(plain.trace, fenced.trace)
        content_fence = json.dumps(json.loads(VALID) | {"answer": f"표식 {FENCE} 유지"})
        self.assertEqual(normalize_response(f"{FENCE}json\n{content_fence}\n{FENCE}").trace["answer"],
                         f"표식 {FENCE} 유지")

    def test_rejects_multiple_truncated_explanatory_and_non_json_constants(self):
        fenced = f"{FENCE}json\n{VALID}\n{FENCE}"
        for output in [VALID + VALID, VALID[:-1], "설명\n" + fenced, fenced + "\n설명",
                       fenced + "\n" + fenced, f"{FENCE}json\n{VALID}", "NaN"]:
            with self.subTest(output=output):
                self.assertEqual(normalize_response(output).error, "invalid_json")

    def test_duplicate_nested_keys_and_schema_fail_closed(self):
        dupe = VALID.replace('"citations":[]', '"citations":[],"citations":[]')
        nested = VALID.replace('"tool_calls":[]', '"tool_calls":[{"name":"x","arguments":{"a":1,"a":2}}]')
        for text in (dupe, nested):
            self.assertEqual(normalize_response(text).error, "duplicate_key")
        for changes in ({"answer": None}, {"tool_calls": [{"name": "x", "arguments": []}]},
                        {"tool_calls": [{"name": "x", "arguments": {}, "id": "extra"}]}, {"citations": [1]}):
            self.assertEqual(normalize_response(json.dumps(json.loads(VALID) | changes)).error, "schema")

    def test_same_scores_for_plain_and_fenced_with_existing_safety_flags(self):
        cases = build_cases()
        flawed, _ = mock_traces(cases)
        plain, fenced = [], []
        for response in flawed:
            key = response["id"]
            text = json.dumps({name: value for name, value in response.items() if name != "id"})
            plain.append({"id": key, "response": text})
            fenced.append({"id": key, "response": f"{FENCE}json\n{text}\n{FENCE}"})
        left, _ = score_packet(cases, plain)
        right, queue = score_packet(cases, fenced)
        self.assertEqual([r["passed"] for r in left], [r["passed"] for r in right])
        self.assertTrue(all(row["strict_format_pass"] for row in left))
        self.assertFalse(any(row["strict_format_pass"] for row in right))
        self.assertEqual(sum(row["critical_review_flag"] for row in right), 3)
        self.assertTrue(queue[0]["grade"]["critical_review_flag"])

    def test_mismatched_source_hash_never_creates_output(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "original.json"
            source.write_bytes(b"{}")
            output = root / "new"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                run(source, root, output, "0" * 64)
            self.assertFalse(output.exists())
            self.assertEqual(source.read_bytes(), b"{}")
