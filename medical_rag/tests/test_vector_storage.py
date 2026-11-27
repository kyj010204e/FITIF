import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from medical_rag.retrieval.vector_storage import LocalVectorStore, VectorKey


class VectorStorageTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.path = Path(root) / "synthetic.sqlite"
        self.key = VectorKey("synthetic", "v1", "a" * 64, "test-revision", "chunk")
        self.embed = True
        self.store = True
        self.cache = self.open_cache()

    def open_cache(self):
        return LocalVectorStore(self.path, can_embed=lambda _: self.embed, can_store=lambda _: self.store)

    def test_separate_storage_permission_is_required(self):
        self.store = "True"
        self.assertFalse(self.cache.put(self.key, (1., 0.)))
        self.assertIsNone(self.cache.get(self.key, dimension=2))

    def test_round_trip_is_keyed_to_model_and_source(self):
        self.assertTrue(self.cache.put(self.key, (3., 4.)))
        reopened = self.open_cache()
        self.assertEqual(reopened.get(self.key, dimension=2), (0.6, 0.8))
        self.assertIsNone(reopened.get(replace(self.key, model_revision="different"), dimension=2))
        self.assertIsNone(reopened.get(replace(self.key, source_sha256="b" * 64), dimension=2))

    def test_source_revocation_deletes_all_models_and_blocks_reinsertion(self):
        second = replace(self.key, model_revision="another")
        other = replace(self.key, source_sha256="b" * 64)
        for key in (self.key, second, other):
            self.assertTrue(self.cache.put(key, (1., 0.)))
        self.assertEqual(self.cache.revoke_source(self.key), 2)
        reopened = self.open_cache()
        self.assertFalse(reopened.put(second, (1., 0.)))
        self.assertIsNone(reopened.get(self.key, dimension=2))
        self.assertEqual(reopened.get(other, dimension=2), (1., 0.))

    def test_expired_authority_purges_derived_data(self):
        self.cache.put(self.key, (1., 0.))
        self.embed = False
        self.assertEqual(self.cache.purge_unapproved(), 1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vectors").fetchone(), (0,))
