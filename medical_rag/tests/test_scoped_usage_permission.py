"""Regression tests for operation and range permissions using invented app text."""

import hashlib
import unittest
from dataclasses import replace

from medical_rag.ingestion.review_gate import (
    ScopedUsagePermission,
    TextRange,
    UsageOperation,
    UsagePermission,
    UsageRange,
    is_usage_allowed,
)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ScopedUsagePermissionTests(unittest.TestCase):
    def setUp(self):
        self.page_text = "Intro. Open the sync settings. Private wallpaper note. Back up the app."
        start = self.page_text.index("Open")
        end = self.page_text.index(" Private")
        self.scope = TextRange(start, end)
        self.file_hash = digest("synthetic app source file")
        self.grant = UsageRange(
            pdf_page=4,
            source_range=self.scope,
            source_sha256=digest(self.page_text[start:end]),
            allowed_operations=frozenset({UsageOperation.SEARCH_BM25_LOCAL}),
        )
        self.permission = ScopedUsagePermission(
            document_id="synthetic-app",
            doi="10.0000/synthetic-app",
            version="fixture-v1",
            evidence_reference="synthetic-rights-reference",
            source_file_sha256=self.file_hash,
            ranges=(self.grant,),
        )
        self.request = {
            "document_id": self.permission.document_id,
            "doi": self.permission.doi,
            "version": self.permission.version,
            "source_file_sha256": self.file_hash,
            "pdf_page": self.grant.pdf_page,
            "source_range": self.scope,
            "page_text": self.page_text,
        }

    def allowed(self, operation=UsageOperation.SEARCH_BM25_LOCAL, **request_changes):
        return is_usage_allowed(self.permission, operation, **(self.request | request_changes))

    def permission_for(self, *operations):
        grant = replace(self.grant, allowed_operations=frozenset(operations))
        return replace(self.permission, ranges=(grant,))

    def test_bm25_is_allowed_within_the_granted_page_and_range(self):
        self.assertIs(self.allowed(), True)
        self.assertIs(self.allowed("search_bm25_local"), True)

    def test_bm25_permission_does_not_allow_embedding(self):
        self.assertIs(self.allowed(UsageOperation.EMBED), False)

    def test_bm25_permission_does_not_allow_external_api_transfer(self):
        self.assertIs(self.allowed(UsageOperation.SEND_TO_EXTERNAL_API), False)

    def test_bm25_permission_does_not_allow_model_training(self):
        self.assertIs(self.allowed(UsageOperation.TRAIN_MODEL), False)

    def test_bm25_permission_does_not_allow_lora(self):
        self.assertIs(self.allowed(UsageOperation.FINE_TUNE_LORA), False)

    def test_bm25_permission_does_not_allow_qlora(self):
        self.assertIs(self.allowed(UsageOperation.FINE_TUNE_QLORA), False)

    def test_citation_requires_explicit_permission(self):
        operation = UsageOperation.CITE_WITH_ATTRIBUTION
        self.assertIs(self.allowed(operation), False)
        self.assertIs(is_usage_allowed(self.permission_for(operation), operation, **self.request), True)

    def test_extraction_and_chunking_require_separate_permissions(self):
        extract = UsageOperation.EXTRACT_LOCAL
        chunk = UsageOperation.CHUNK_LOCAL
        self.assertIs(self.allowed(extract), False)
        self.assertIs(self.allowed(chunk), False)
        for granted, missing in ((extract, chunk), (chunk, extract)):
            with self.subTest(granted=granted):
                permission = self.permission_for(granted)
                self.assertIs(is_usage_allowed(permission, granted, **self.request), True)
                self.assertIs(is_usage_allowed(permission, missing, **self.request), False)

    def test_unknown_operation_is_rejected(self):
        self.assertIs(self.allowed("search_bm25_typo"), False)

    def test_empty_operation_list_grants_no_operations(self):
        for operation in UsageOperation:
            with self.subTest(operation=operation):
                self.assertIs(is_usage_allowed(self.permission_for(), operation, **self.request), False)

    def test_wrong_document_id_is_rejected(self):
        self.assertIs(self.allowed(document_id="synthetic-other"), False)

    def test_wrong_doi_is_rejected(self):
        self.assertIs(self.allowed(doi="10.0000/synthetic-other"), False)

    def test_wrong_version_is_rejected(self):
        self.assertIs(self.allowed(version="fixture-v2"), False)

    def test_wrong_source_file_sha256_is_rejected(self):
        self.assertIs(self.allowed(source_file_sha256=digest("other app source")), False)

    def test_ungranted_physical_page_is_rejected(self):
        self.assertIs(self.allowed(pdf_page=5), False)

    def test_request_starting_before_the_grant_is_rejected(self):
        requested = TextRange(self.scope.start - 1, self.scope.end)
        self.assertIs(self.allowed(source_range=requested), False)

    def test_request_ending_after_the_grant_is_rejected(self):
        requested = TextRange(self.scope.start, self.scope.end + 1)
        self.assertIs(self.allowed(source_range=requested), False)

    def test_empty_reversed_or_negative_ranges_are_rejected(self):
        for requested in (
            TextRange(self.scope.start, self.scope.start),
            TextRange(self.scope.end, self.scope.start),
            TextRange(-1, self.scope.end),
        ):
            with self.subTest(requested=requested):
                self.assertIs(self.allowed(source_range=requested), False)

    def test_nested_subrange_uses_the_digest_of_the_entire_grant(self):
        requested = TextRange(self.scope.start + 5, self.scope.start + 13)
        self.assertNotEqual(
            digest(self.page_text[requested.start:requested.end]), self.grant.source_sha256
        )
        self.assertIs(self.allowed(source_range=requested), True)
        changed = self.page_text.replace("settings", "controls")
        self.assertEqual(
            changed[requested.start:requested.end], self.page_text[requested.start:requested.end]
        )
        self.assertIs(self.allowed(source_range=requested, page_text=changed), False)

    def test_wrong_digest_for_the_entire_granted_span_is_rejected(self):
        grant = replace(self.grant, source_sha256=digest("different app instructions"))
        permission = replace(self.permission, ranges=(grant,))
        self.assertIs(is_usage_allowed(permission, UsageOperation.SEARCH_BM25_LOCAL, **self.request), False)

    def test_missing_or_truncated_source_cannot_verify_full_grant(self):
        requested = TextRange(self.scope.start + 5, self.scope.start + 13)
        without_page = {key: val for key, val in self.request.items() if key != "page_text"}
        without_page["source_range"] = requested
        self.assertIs(
            is_usage_allowed(self.permission, UsageOperation.SEARCH_BM25_LOCAL, **without_page), False
        )
        for incomplete in (
            None, self.page_text[requested.start:requested.end], self.page_text[:requested.end]
        ):
            with self.subTest(incomplete=incomplete):
                self.assertIs(self.allowed(source_range=requested, page_text=incomplete), False)

    def test_separate_grants_do_not_authorize_the_gap_between_them(self):
        start = self.page_text.index("Back up")
        later = TextRange(start, len(self.page_text))
        second = replace(
            self.grant,
            source_range=later,
            source_sha256=digest(self.page_text[later.start:later.end]),
        )
        permission = replace(self.permission, ranges=(self.grant, second))
        operation = UsageOperation.SEARCH_BM25_LOCAL
        self.assertIs(is_usage_allowed(permission, operation, **self.request), True)
        self.assertIs(
            is_usage_allowed(permission, operation, **(self.request | {"source_range": later})), True
        )
        spanning = TextRange(self.scope.start, later.end)
        self.assertIs(
            is_usage_allowed(permission, operation, **(self.request | {"source_range": spanning})), False
        )

    def test_missing_or_blank_evidence_reference_is_rejected(self):
        for reference in (None, "", " \t "):
            with self.subTest(reference=reference):
                permission = replace(self.permission, evidence_reference=reference)
                self.assertIs(
                    is_usage_allowed(permission, UsageOperation.SEARCH_BM25_LOCAL, **self.request), False
                )

    def test_truthy_strings_and_wrong_types_cannot_grant_access(self):
        self.assertIs(self.allowed("True"), False)
        self.assertIs(self.allowed(True), False)
        self.assertIs(self.allowed(pdf_page="4"), False)
        self.assertIs(self.allowed(source_range=TextRange(True, self.scope.end)), False)
        for operations in (
            "True", frozenset({True}), frozenset({"True"}), frozenset({"search_bm25_local"})
        ):
            with self.subTest(operations=operations):
                permission = replace(
                    self.permission, ranges=(replace(self.grant, allowed_operations=operations),)
                )
                self.assertIs(
                    is_usage_allowed(permission, UsageOperation.SEARCH_BM25_LOCAL, **self.request), False
                )

    def test_legacy_flags_do_not_create_scoped_permission(self):
        legacy = UsagePermission(
            self.permission.document_id, self.permission.doi, self.permission.version,
            self.permission.evidence_reference,
            copyright_cleared=True, tdm_cleared=True, ml_cleared=True,
        )
        self.assertIs(is_usage_allowed(legacy, UsageOperation.SEARCH_BM25_LOCAL, **self.request), False)

    def test_repeated_checks_return_the_same_decisions(self):
        results = [(self.allowed(), self.allowed(UsageOperation.EMBED)) for _ in range(4)]
        self.assertEqual(results, [(True, False)] * 4)
