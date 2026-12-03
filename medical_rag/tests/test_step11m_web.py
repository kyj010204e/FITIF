"""Exercise the loopback UI with a temporary synthetic review ledger."""

from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from ai_data.curate_step11k import row_digest
from ai_data.expand_step11j import make_new
from ai_data.review_step11l import CHECKS, CLINICAL_CHECK, read_ledger, release
from ai_data.review_step11m_web import make_server


class ReviewBrowserTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.location = Path(directory.name)
        self.ledger = self.location / "test.sqlite"
        self.packet, self.queue = {}, {}
        for i, row in enumerate([r for r in make_new() if r["target_contract"] == "chat_prose"][:2]):
            key = row["dialogue_id"]
            current = {"group": row["scenario_group_id"], "row_sha256": row_digest(row),
                       "priority": "P0" if i == 0 else "P1", "category": row["scenario_tags"][0],
                       "previous_status": "pending", "clinical": i == 0, "holdout_review": None, "checks": []}
            self.queue[key] = current
            self.packet[key] = {"original": row, "route": "chat_rehearsal", "queue": current}
        self.first, self.second = self.packet
        self.load = self.enterContext(patch("ai_data.review_step11m_web.load_packet",
                                            return_value=(self.packet, {}, self.queue)))
        self.server = make_server(self.location, self.location, self.ledger, 0)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_thread, thread)

    def stop_thread(self, thread):
        self.server.shutdown()
        thread.join(timeout=2)

    def request(self, method, path, *, headers=None, body=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read().decode()
        finally:
            connection.close()

    def decide(self, key, decision, *, checks=(), head=None, origin=None, token=None, draft=None):
        row = self.packet[key]["original"]
        fields = {f"assistant-{i}": msg["content"] for i, msg in enumerate(row["messages"], 1)
                  if msg["role"] == "assistant"}
        fields.update(draft or {})
        fields.update({"token": self.server.token if token is None else token, "head": head or "",
                       "id": key, "decision": decision, "reason": "합성 테스트 판정", "reviewer": "test",
                       "check": checks, "status": "open"})
        return self.request("POST", "/decision", body=urlencode(fields, doseq=True), headers={
            "Content-Type": "application/x-www-form-urlencoded", "Origin": origin or f"http://{self.server.host}"})

    def test_browser_escapes_draft_and_preserves_validation_failure(self):
        code, _, body = self.decide(self.first, "revise", draft={"assistant-2": "<script>alert(1)</script>" * 200})
        self.assertEqual(code, 400)
        self.assertIn("&lt;script&gt;", body)
        self.assertNotIn("<script>", body)
        self.assertEqual(read_ledger(self.ledger, self.packet)[0], {})

    def test_clinical_filter_and_explicit_clinical_confirmation(self):
        code, _, page = self.request("GET", "/?clinical=yes")
        self.assertEqual(code, 200)
        self.assertIn(self.first, page)
        self.assertNotIn(self.second, page)
        self.assertIn("진행률 0/2", page)
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.decide(self.first, "approve", checks=CHECKS)[0], 400)
        code, headers, _ = self.decide(self.first, "approve", checks=(*CHECKS, CLINICAL_CHECK))
        self.assertEqual(code, 303)
        self.assertIn(self.second, headers["Location"])
        self.assertIn("진행률 1/2", self.request("GET", headers["Location"])[2])

    def test_hold_revokes_release_eligibility_and_stale_post_is_blocked(self):
        self.assertEqual(self.decide(self.second, "approve", checks=CHECKS)[0], 303)
        _, head = read_ledger(self.ledger, self.packet)
        self.assertEqual(self.decide(self.second, "hold")[0], 409)
        self.assertEqual(self.decide(self.second, "hold", head=head)[0], 303)
        state, head = read_ledger(self.ledger, self.packet)
        self.assertEqual(state[self.second]["decision"], "hold")
        self.assertIn(self.second, self.request("GET", "/?status=hold")[2])
        with self.assertRaisesRegex(ValueError, "No human-approved"):
            release(self.packet, state, head, self.location, self.location / "release")

    def test_origin_token_and_changed_candidate_data_are_rejected(self):
        self.assertEqual(self.request("GET", "/", headers={"Host": "invalid.local"})[0], 403)
        self.assertEqual(self.decide(self.first, "hold", origin="http://invalid.local")[0], 403)
        self.assertEqual(self.decide(self.first, "hold", token="wrong")[0], 403)
        self.load.side_effect = ValueError("Fingerprint mismatch")
        self.assertEqual(self.decide(self.first, "hold")[0], 409)
        self.assertFalse(self.ledger.exists())

    def test_unsaved_revision_cannot_be_approved(self):
        self.assertEqual(self.decide(self.second, "approve", checks=CHECKS,
                                     draft={"assistant-2": "수정한 응답"})[0], 400)
        self.assertEqual(self.decide(self.second, "revise", draft={"assistant-2": "수정한 응답"})[0], 303)
        state, head = read_ledger(self.ledger, self.packet)
        self.assertEqual(state[self.second]["assistant"], ["수정한 응답"])
        self.assertEqual(self.decide(self.second, "exclude", head=head)[0], 303)
