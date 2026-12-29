"""验证切块评测的标注读取和证据原文回查。"""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from rag_knowledge_base.chunking_evaluation import (
    AnnotatedQuery,
    EvidenceUnit,
    get_evidence_text,
    load_chunking_annotations,
)
from rag_knowledge_base.document import Document
from rag_knowledge_base.ingest import compute_document_version


class ChunkingAnnotationLoaderTests(unittest.TestCase):
    def setUp(self) -> None:
        repository_root = Path(__file__).resolve().parents[3]
        temporary_root = repository_root / ".agent-tmp"
        if temporary_root.is_symlink() or not temporary_root.resolve().is_relative_to(
            repository_root
        ):
            raise RuntimeError("Test temporary files must stay in the repository")
        temporary_root.mkdir(exist_ok=True)
        directory = TemporaryDirectory(
            prefix="chunking-annotations-test-", dir=temporary_root
        )
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "annotations.json"
        self.unit = {
            "doc_id": "重试.md",
            "document_version": "v1",
            "start": 0,
            "end": 9,
        }
        self.query = {
            "query_id": "q02",
            "text": "什么时候停止重试？",
            "evidence_units": [self.unit],
        }

    def write_annotations(self, queries: list[dict[str, object]]) -> None:
        self.path.write_text(json.dumps(queries, ensure_ascii=False), encoding="utf-8")

    def test_preserves_query_order_evidence_ranges_and_empty_annotations(self) -> None:
        second_unit = {**self.unit, "start": 12, "end": 20}
        self.write_annotations(
            [
                {**self.query, "evidence_units": [self.unit, second_unit]},
                {"query_id": "q01", "text": "每分钟限流多少次？", "evidence_units": []},
            ]
        )

        self.assertEqual(
            load_chunking_annotations(self.path),
            [
                AnnotatedQuery(
                    "q02",
                    "什么时候停止重试？",
                    [
                        EvidenceUnit("重试.md", "v1", 0, 9),
                        EvidenceUnit("重试.md", "v1", 12, 20),
                    ],
                ),
                AnnotatedQuery("q01", "每分钟限流多少次？", []),
            ],
        )

    def test_rejects_duplicate_query_ids_even_when_text_differs(self) -> None:
        self.write_annotations([self.query, {**self.query, "text": "最多重试几次？"}])

        with self.assertRaisesRegex(ValueError, "Duplicate query ID: q02"):
            load_chunking_annotations(self.path)

    def test_rejects_missing_or_null_query_fields(self) -> None:
        for field in ("query_id", "text", "evidence_units"):
            query = self.query.copy()
            del query[field]
            for record in (query, {**query, field: None}):
                with self.subTest(field=field, missing=field not in record):
                    self.write_annotations([record])
                    with self.assertRaises(ValueError):
                        load_chunking_annotations(self.path)

    def test_rejects_missing_or_null_evidence_fields(self) -> None:
        for field in ("doc_id", "document_version", "start", "end"):
            unit = self.unit.copy()
            del unit[field]
            for record in (unit, {**unit, field: None}):
                with self.subTest(field=field, missing=field not in record):
                    self.write_annotations([{**self.query, "evidence_units": [record]}])
                    with self.assertRaises(ValueError):
                        load_chunking_annotations(self.path)

    def test_rejects_missing_file_directory_and_wrong_extension(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_chunking_annotations(self.path)
        with self.assertRaisesRegex(ValueError, "directory"):
            load_chunking_annotations(self.path.parent)

        text_path = self.path.with_suffix(".txt")
        text_path.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "JSON file"):
            load_chunking_annotations(text_path)


class EvidenceTextTests(unittest.TestCase):
    def setUp(self) -> None:
        self.document = Document(
            "D1", "重试", "# 重试\n认证失败立即停止。\n结束", "重试.md"
        )
        self.documents = {self.document.doc_id: self.document}
        self.unit = EvidenceUnit("D1", compute_document_version(self.document), 5, 14)

    def test_returns_exact_half_open_range_including_whitespace(self) -> None:
        self.assertEqual(
            get_evidence_text(self.unit, self.documents), "认证失败立即停止。"
        )
        with_newlines = replace(self.unit, start=4, end=15)
        self.assertEqual(
            get_evidence_text(with_newlines, self.documents), "\n认证失败立即停止。\n"
        )

    def test_accepts_entire_document(self) -> None:
        unit = replace(self.unit, start=0, end=len(self.document.text))
        self.assertEqual(get_evidence_text(unit, self.documents), self.document.text)

    def test_rejects_unknown_document_id(self) -> None:
        unit = replace(self.unit, doc_id="D2")
        with self.assertRaisesRegex(ValueError, "Document not found: D2"):
            get_evidence_text(unit, self.documents)

    def test_rejects_changed_document_even_when_range_is_still_valid(self) -> None:
        updated = replace(
            self.document, text=self.document.text.replace("停止", "重试")
        )
        with self.assertRaisesRegex(ValueError, "version mismatch"):
            get_evidence_text(self.unit, {updated.doc_id: updated})

    def test_rejects_non_integer_and_boolean_offsets(self) -> None:
        for value in (True, False, 1.0, "1", None):
            for start, end in ((value, 2), (0, value)):
                with self.subTest(start=start, end=end):
                    unit = replace(self.unit, start=start, end=end)
                    with self.assertRaisesRegex(TypeError, "must be integers"):
                        get_evidence_text(unit, self.documents)

    def test_rejects_out_of_bounds_empty_and_reversed_ranges(self) -> None:
        for start, end in ((-1, 2), (0, len(self.document.text) + 1), (5, 5), (6, 5)):
            with self.subTest(start=start, end=end):
                unit = replace(self.unit, start=start, end=end)
                with self.assertRaises(ValueError):
                    get_evidence_text(unit, self.documents)


if __name__ == "__main__":
    unittest.main()
