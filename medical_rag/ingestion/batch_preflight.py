"""List metadata prerequisites for approved PDF intake without opening any source."""

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .document_profiles import DocumentProfile, load_document_profiles
from .parser_profiles import resolve_parser_profile


@dataclass(frozen=True)
class BatchPreflight:
    document_id: str
    edition_id: str
    identifier: str | None
    language: str
    parser_profile: str | None
    parser_config_version: str | None
    physical_page_count: int | None
    missing_metadata: tuple[str, ...]


def plan_pdf_batch(documents: tuple[DocumentProfile, ...]) -> tuple[BatchPreflight, ...]:
    rows = []
    for document in documents:
        if document.source_kind != "pdf":
            continue
        identifier = document.doi or document.electronic_isbn or document.print_isbn
        required = {
            "official_source": document.source_url,
            "identifier": identifier,
            "source_file_sha256": document.source_file_sha256,
            "physical_page_count": document.physical_page_count,
        }
        missing = [field for field, value in required.items() if not value]
        try:
            resolve_parser_profile(document)
        except ValueError:
            missing.append("trusted_parser_binding")
        rows.append(BatchPreflight(
            document.document_id, document.edition_id, identifier, document.language,
            document.parser_profile, document.parser_config_version, document.physical_page_count, tuple(missing),
        ))
    return tuple(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    args = parser.parse_args()
    rows = plan_pdf_batch(load_document_profiles(args.catalog))
    print(json.dumps({"processing_authorized": False, "pdfs": [asdict(row) for row in rows]}, indent=2))


if __name__ == "__main__":
    main()
