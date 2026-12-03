"""Opt-in local vector cache. Live EMBED and separate storage grants are required."""

from collections.abc import Callable, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
import re
import sqlite3
import struct

from .embeddings import _unit_vector


@dataclass(frozen=True)
class VectorKey:
    document_id: str
    version: str
    source_sha256: str
    model_revision: str
    chunk_id: str

    def values(self):
        if not all(isinstance(value, str) and value.strip()
                   for value in (self.document_id, self.version, self.model_revision, self.chunk_id)):
            raise ValueError("Expected exact provenance and a pinned embedding model revision")
        if not re.fullmatch(r"[a-fA-F0-9]{64}", self.source_sha256):
            raise ValueError("Expected a source SHA-256")
        return (self.document_id, self.version, self.source_sha256.lower(), self.model_revision, self.chunk_id)


class LocalVectorStore:
    """Serialize edits with revocation and purge rows on authority reconciliation.

    The caller must use an access-controlled path and supply live authority
    lookups. SQLite secure_delete clears deleted payloads from live DB pages.
    Backups, filesystem snapshots and physical media erasure are separate.
    """

    def __init__(self, path, *, can_embed: Callable[[VectorKey], bool],
                 can_store: Callable[[VectorKey], bool]):
        self._path = path
        self._can_embed = can_embed
        self._can_store = can_store

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self._path)) as connection, connection:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA secure_delete=ON")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""CREATE TABLE IF NOT EXISTS vectors (
                document TEXT, version TEXT, sha TEXT, model TEXT, chunk TEXT, payload BLOB,
                PRIMARY KEY(document,version,sha,model,chunk))""")
            connection.execute("""CREATE TABLE IF NOT EXISTS revoked (
                document TEXT, version TEXT, sha TEXT, PRIMARY KEY(document,version,sha))""")
            yield connection

    def _allowed(self, db, key):
        return (
            db.execute("SELECT 1 FROM revoked WHERE document=? AND version=? AND sha=?",
                       key.values()[:3]).fetchone() is None
            and self._can_embed(key) is True and self._can_store(key) is True
        )

    @staticmethod
    def _delete(db, values):
        db.execute("DELETE FROM vectors WHERE document=? AND version=? AND sha=? AND model=? AND chunk=?", values)

    def put(self, key: VectorKey, vector: Sequence[float]) -> bool:
        values = key.values()
        with self._transaction() as db:
            if not self._allowed(db, key):
                self._delete(db, values)
                return False
            coordinates = _unit_vector(vector, len(vector))
            payload = struct.pack(f"<{len(coordinates)}d", *coordinates)
            db.execute("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?, ?, ?, ?)", (*values, payload))
            return True

    def get(self, key: VectorKey, *, dimension: int) -> tuple[float, ...] | None:
        values = key.values()
        with self._transaction() as db:
            if not self._allowed(db, key):
                self._delete(db, values)
                return None
            row = db.execute("SELECT payload FROM vectors WHERE document=? AND version=? AND sha=? AND model=? AND chunk=?",
                             values).fetchone()
            if row is None or type(dimension) is not int or dimension < 1 or len(row[0]) != 8 * dimension:
                return None
            return _unit_vector(struct.unpack(f"<{dimension}d", row[0]), dimension)

    def purge_unapproved(self) -> int:
        with self._transaction() as db:
            deleted = 0
            for values in db.execute("SELECT document,version,sha,model,chunk FROM vectors").fetchall():
                if not self._allowed(db, VectorKey(*values)):
                    self._delete(db, values)
                    deleted += 1
            return deleted

    def revoke_source(self, key: VectorKey) -> int:
        """Delete all derived rows for the exact source and durably reject reinsertion."""
        values = key.values()[:3]
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO revoked VALUES (?, ?, ?)", values)
            return db.execute("DELETE FROM vectors WHERE document=? AND version=? AND sha=?", values).rowcount
