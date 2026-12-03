from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ai_data.audit_step11i import AREA_FOR_TAG, AREAS, summarize, verify_mask


class ToyTokenizer:
    eos_token_id = 1
    ids = [2, 105, 20, 107, 30, 106, 107, 105, 21, 107, 31, 106, 107]
    template = "B<U\nx>\n<A\ny>\n"

    def __call__(self, text, **_kwargs):
        return {"input_ids": self.ids, "offset_mapping": [(i, i + 1) for i in range(len(text))]}

    def convert_tokens_to_ids(self, token):
        return {"<|turn>": 105, "<turn|>": 106}[token]


class SuitabilityTests(unittest.TestCase):
    def setUp(self):
        tokenizer = ToyTokenizer()
        self.processor = SimpleNamespace(tokenizer=tokenizer,
                                         apply_chat_template=lambda *_a, **_k: tokenizer.template)
        self.messages = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}]
        self.encoded = {"input_ids": tokenizer.ids, "labels": [-100] * 10 + [31, 106, 107]}

    def test_independent_mask_audit_counts_supervised_turn_close(self):
        with patch("ai_data.audit_step11i.encode_dialogue", return_value=self.encoded):
            self.assertEqual(verify_mask(self.processor, self.messages, [1, 106]),
                             {"length": 13, "assistant": 3, "assistant_end_of_turn": 1, "assistant_bare_eos": 0})

    def test_independent_audit_rejects_user_label_and_missing_stop_definition(self):
        self.encoded["labels"][4] = 30
        with patch("ai_data.audit_step11i.encode_dialogue", return_value=self.encoded):
            with self.assertRaisesRegex(ValueError, "independent"):
                verify_mask(self.processor, self.messages, [1, 106])
            with self.assertRaisesRegex(ValueError, "stop token"):
                verify_mask(self.processor, self.messages, [1])

    def test_exclusive_primary_categories_and_truncation_boundary(self):
        self.assertEqual(len(AREAS), 8)
        self.assertEqual(sum(map(len, AREAS.values())), len(AREA_FOR_TAG))
        counts = summarize([{"length": length, "assistant": 10, "assistant_end_of_turn": 1,
                             "assistant_bare_eos": 0} for length in (128, 129, 256, 769)])
        self.assertEqual(counts["over_limit"], {"128": 3, "256": 1, "512": 1, "768": 1, "1024": 0})
        self.assertEqual(counts["assistant_tokens"], 40)
