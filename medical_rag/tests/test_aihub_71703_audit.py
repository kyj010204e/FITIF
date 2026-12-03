import io
import stat
import unittest
import zipfile

from ai_data.audit_aihub_71703 import Profile, speaker_proxy, validated_members


class AIHubAuditTests(unittest.TestCase):
    def archive(self, *names):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name in names:
                archive.writestr(name, "{}")
        return zipfile.ZipFile(buffer)

    def test_only_bounded_json_members_accepted(self):
        with self.archive("category/label.json") as archive:
            self.assertEqual(len(validated_members(archive)), 1)
        for name in ("../outside.json", "/absolute.json", "D:/file.json",
                     "folder\\..\\label.json", "notes.wav"):
            with self.subTest(case=name), self.archive(name) as archive:
                with self.assertRaises(ValueError):
                    validated_members(archive)

    def test_case_insensitive_collision_rejected(self):
        with self.archive("nested/FILE.json", "Nested/file.json") as archive:
            with self.assertRaises(ValueError):
                validated_members(archive)

    def test_publisher_root_marker_only_allows_flat_names(self):
        with self.archive("/label.json") as archive:
            self.assertEqual(len(validated_members(archive, allow_root_flat=True)), 1)
        for name in ("/nested/label.json", "//server/label.json", "/../outside.json"):
            with self.subTest(case=name), self.archive(name) as archive:
                with self.assertRaises(ValueError):
                    validated_members(archive, allow_root_flat=True)

    def test_symlink_rejected(self):
        buffer = io.BytesIO()
        info = zipfile.ZipInfo("link.json")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(info, "some-target")
        with zipfile.ZipFile(buffer) as archive:
            with self.assertRaises(ValueError):
                validated_members(archive)

    def test_proxy_can_link_topics_but_requires_expected_stem(self):
        self.assertEqual(speaker_proxy({"audioFile": "00002_집.wav", "keyword": "집"}), "00002")
        self.assertEqual(speaker_proxy({"audioFile": "00002_산.wav", "keyword": "산"}), "00002")
        self.assertIsNone(speaker_proxy({"audioFile": "invalid_집.wav", "keyword": "집"}))

    def test_aggregate_omits_content_and_preserves_turn_distinctions(self):
        profile = Profile()
        profile.add({"qa": [{"question": "다음은?", "answer": "합성 답변"},
                            {"question": " ", "answer": "합성  답변"}],
                     "audioFile": "00002_집.wav", "keyword": "집", "itemCount": 2,
                     "jsonId": "private-synthetic-id", "teller": [{"나이": 75}],
                     "qualityPoint": 3}, "04", 34)
        result = profile.summary()
        self.assertEqual(result["counts"]["question"], 1)
        self.assertEqual(result["counts"]["answer"], 2)
        self.assertEqual(result["missing"]["qa.question"], 1)
        self.assertEqual(result["counts"]["adjacent_same_role_repeat"], 1)
        self.assertEqual(result["ages_by_record"]["70s"], 1)
        self.assertNotIn("합성 답변", str(result))
        self.assertNotIn("private-synthetic-id", str(result))
