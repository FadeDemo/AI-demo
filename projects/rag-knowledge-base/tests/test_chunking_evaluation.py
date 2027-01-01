"""验证标注读取、原文回查、证据覆盖、资料准备以及单题和批量切块评测。"""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np
from llm_shared.budgeter import Budgeter, BudgetRejectedError, BudgetRejectionReason

from rag_knowledge_base import chunking_evaluation
from rag_knowledge_base.chunking import Chunk, chunk_document
from rag_knowledge_base.chunking_evaluation import (
    AnnotatedQuery,
    ChunkingQueryEvaluation,
    EvidenceUnit,
    calculate_evidence_coverage,
    evaluate_chunking_queries,
    evaluate_chunking_query,
    evaluate_chunking_strategy,
    get_evidence_text,
    is_evidence_unit_covered,
    load_chunking_annotations,
    prepare_collection_for_evaluation,
)
from rag_knowledge_base.document import Document
from rag_knowledge_base.ingest import (
    ChunkingConfig,
    PreparedCollection,
    compute_document_version,
)
from rag_knowledge_base.vector_retrieval import search_chunk_vectors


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


class EvidenceUnitCoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = "# 重试\n认证失败立即停止。\n结束"
        self.unit = EvidenceUnit("D1", "v1", 5, 14)

    def chunk(self, start: int, end: int) -> Chunk:
        return Chunk(
            chunk_id=f"D1:{start}-{end}",
            doc_id="D1",
            document_version="v1",
            title="重试",
            source="重试.md",
            start=start,
            end=end,
            text=self.text[start:end],
        )

    def test_empty_results_leave_evidence_uncovered(self) -> None:
        self.assertIs(is_evidence_unit_covered(self.unit, []), False)

    def test_single_chunk_must_cover_both_boundaries(self) -> None:
        for start, end, expected in (
            (5, 14, True),
            (4, 15, True),
            (6, 14, False),
            (5, 13, False),
            (0, 5, False),
            (14, 17, False),
        ):
            with self.subTest(start=start, end=end):
                chunks = [self.chunk(start, end)]
                self.assertIs(is_evidence_unit_covered(self.unit, chunks), expected)

    def test_combines_adjacent_chunks_without_reordering_input(self) -> None:
        first, middle, last = self.chunk(4, 8), self.chunk(8, 11), self.chunk(11, 15)
        chunks = [last, first, middle]

        self.assertIs(is_evidence_unit_covered(self.unit, chunks), True)
        self.assertEqual(chunks, [last, first, middle])

    def test_nested_chunk_does_not_shorten_coverage_before_an_overlap(self) -> None:
        chunks = [self.chunk(4, 10), self.chunk(6, 8), self.chunk(9, 14)]
        self.assertIs(is_evidence_unit_covered(self.unit, chunks), True)

    def test_duplicate_chunks_cannot_fill_a_one_character_gap(self) -> None:
        left, right = self.chunk(5, 9), self.chunk(10, 14)
        self.assertIs(is_evidence_unit_covered(self.unit, [left, left, right]), False)

    def test_other_documents_and_versions_cannot_fill_a_gap(self) -> None:
        first, middle, last = self.chunk(5, 8), self.chunk(8, 11), self.chunk(11, 14)
        for change in ({"doc_id": "D2"}, {"document_version": "v2"}):
            with self.subTest(**change):
                chunks = [first, replace(middle, **change), last]
                self.assertIs(is_evidence_unit_covered(self.unit, chunks), False)


class EvidenceCoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        document = Document("D1", "重试", "最多再试两次。认证失败立即停止。", "重试.md")
        self.query = AnnotatedQuery(
            "q01",
            "最多再试几次？认证失败怎么办？",
            [EvidenceUnit("D1", "v1", 0, 7), EvidenceUnit("D1", "v1", 7, 16)],
        )
        self.chunks = chunk_document(document, "v1", chunk_size=6)

    def test_coverage_counts_only_fully_covered_units(self) -> None:
        first, middle, last = self.chunks
        for chunks, expected in (
            ([], 0.0),
            ([first, last], 0.0),
            ([middle, last], 0.5),
            ([first, middle, last], 1.0),
        ):
            with self.subTest(starts=[chunk.start for chunk in chunks]):
                coverage = calculate_evidence_coverage(self.query, chunks)
                self.assertIsInstance(coverage, float)
                self.assertEqual(coverage, expected)

    def test_duplicate_chunks_do_not_increase_coverage(self) -> None:
        _, middle, last = self.chunks
        coverage = calculate_evidence_coverage(self.query, [middle, last, middle])
        self.assertEqual(coverage, 0.5)

    def test_unanswerable_query_has_no_coverage_score_even_with_results(self) -> None:
        query = AnnotatedQuery("q02", "每分钟允许发送多少次请求？", [])
        self.assertIsNone(calculate_evidence_coverage(query, []))
        self.assertIsNone(calculate_evidence_coverage(query, self.chunks))


class CollectionPreparationEvaluationTests(unittest.TestCase):
    def test_times_the_entire_preparation_call(self) -> None:
        tracked = Mock()
        tracked.perf_counter.side_effect = [10.0, 10.25]
        with (
            patch.object(chunking_evaluation, "time", tracked),
            patch.object(chunking_evaluation, "prepare_collection", tracked.prepare),
        ):
            collection, elapsed = prepare_collection_for_evaluation(
                [], "s1", Mock(), chunk_size=31, strategy="fixed"
            )

        self.assertIs(collection, tracked.prepare.return_value)
        self.assertEqual(elapsed, 0.25)
        self.assertEqual(
            [call[0] for call in tracked.mock_calls],
            ["perf_counter", "prepare", "perf_counter"],
        )

    def test_reencodes_all_chunks_on_each_run(self) -> None:
        document = Document("D1", "重试", "先等。再试。", "重试.md")
        model = Mock(max_seq_length=32)
        model.tokenizer.return_value = {"input_ids": [1, 2]}
        model.get_embedding_dimension.return_value = 2
        model.encode.return_value = np.array([1.0, 0.0])

        for version in ("s1", "s2"):
            with self.subTest(version=version):
                model.encode.reset_mock()
                collection, _ = prepare_collection_for_evaluation(
                    [document], version, model, chunk_size=4, strategy="recursive"
                )

                self.assertEqual(collection.version, version)
                self.assertEqual(
                    collection.chunking_config, ChunkingConfig(4, 0, "recursive")
                )
                self.assertEqual(
                    [c.text for c in collection.chunks], ["先等。", "再试。"]
                )
                self.assertEqual(model.encode.call_count, 2)
                self.assertCountEqual(
                    collection.chunk_embeddings, [c.chunk_id for c in collection.chunks]
                )


class ChunkingQueryEvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        document = Document("D1", "重试", "最多三次。认证即停。", "重试.md")
        chunks = chunk_document(document, "v1", chunk_size=5)
        first, second = chunks
        self.collection = PreparedCollection(
            version="s1",
            documents_by_id={"D1": document},
            chunks=chunks,
            chunk_embeddings={first.chunk_id: [0.0, 1.0], second.chunk_id: [1.0, 0.0]},
            chunking_config=ChunkingConfig(5, 0, "fixed"),
        )
        self.query = AnnotatedQuery(
            "q01",
            "最多尝试几次？认证失败怎么办？",
            [EvidenceUnit("D1", "v1", 0, 5), EvidenceUnit("D1", "v1", 5, 10)],
        )
        self.model = Mock(spec=["encode", "get_embedding_dimension"])
        self.model.encode.return_value = np.array([1.0, 0.0])
        self.model.get_embedding_dimension.return_value = 2
        self.budgeter = Mock(spec=Budgeter)

    def evaluate(self, query: AnnotatedQuery, k: int) -> ChunkingQueryEvaluation:
        return evaluate_chunking_query(
            query,
            self.collection,
            self.model,
            k=k,
            reserved_output_tokens=4096,
            budgeter=self.budgeter,
        )

    def test_reports_coverage_before_and_after_budget_selection(self) -> None:
        first, second = self.collection.chunks
        self.budgeter.check.side_effect = [
            None,
            BudgetRejectedError(BudgetRejectionReason.MAX_INPUT_EXCEEDED),
        ]

        result = self.evaluate(self.query, k=2)

        self.assertEqual(result.query, self.query)
        self.assertEqual(result.search_results, [(second, 1.0), (first, 0.0)])
        self.assertEqual(result.evidence_map, {"E1": second})
        self.assertEqual(result.retrieval_coverage, 1.0)
        self.assertEqual(result.selected_coverage, 0.5)
        self.assertEqual(
            self.budgeter.check.call_args.args[0].reserved_output_tokens, 4096
        )

    def test_unanswerable_query_keeps_top_k_and_selected_evidence(self) -> None:
        query = AnnotatedQuery("q19", "每分钟允许发送多少次请求？", [])
        top = self.collection.chunks[1]

        result = self.evaluate(query, k=1)

        self.assertEqual(result.search_results, [(top, 1.0)])
        self.assertEqual(result.evidence_map, {"E1": top})
        self.assertIsNone(result.retrieval_coverage)
        self.assertIsNone(result.selected_coverage)
        self.budgeter.check.assert_called_once()

    def test_times_only_vector_search(self) -> None:
        tracked = Mock()
        tracked.perf_counter.side_effect = [10.0, 10.25]
        tracked.search.side_effect = search_chunk_vectors
        tracked.coverage.side_effect = calculate_evidence_coverage
        tracked.attach_mock(self.budgeter.check, "check")
        with (
            patch.object(chunking_evaluation, "time", tracked),
            patch.object(chunking_evaluation, "search_chunk_vectors", tracked.search),
            patch.object(
                chunking_evaluation, "calculate_evidence_coverage", tracked.coverage
            ),
        ):
            result = self.evaluate(self.query, k=1)

        self.assertEqual(result.elapsed_seconds, 0.25)
        self.assertEqual(
            [call[0] for call in tracked.mock_calls],
            ["perf_counter", "search", "perf_counter", "coverage", "check", "coverage"],
        )

    def test_batch_preserves_query_order_and_uses_the_same_limits(self) -> None:
        unanswerable = AnnotatedQuery("q19", "每分钟允许发送多少次请求？", [])

        results = evaluate_chunking_queries(
            [unanswerable, self.query],
            self.collection,
            self.model,
            k=1,
            reserved_output_tokens=512,
            budgeter=self.budgeter,
        )

        self.assertEqual(
            [result.query for result in results], [unanswerable, self.query]
        )
        self.assertEqual([len(result.search_results) for result in results], [1, 1])
        self.assertEqual(
            [
                (result.retrieval_coverage, result.selected_coverage)
                for result in results
            ],
            [(None, None), (0.5, 0.5)],
        )
        requests = [call.args[0] for call in self.budgeter.check.call_args_list]
        self.assertEqual(
            [request.reserved_output_tokens for request in requests], [512, 512]
        )

    def test_empty_batch_skips_encoding_and_budget_checks(self) -> None:
        results = evaluate_chunking_queries(
            [],
            self.collection,
            self.model,
            k=1,
            reserved_output_tokens=512,
            budgeter=self.budgeter,
        )

        self.assertEqual(results, [])
        self.model.encode.assert_not_called()
        self.budgeter.check.assert_not_called()

    def test_strategy_prepares_once_and_reports_the_shared_collection(self) -> None:
        documents = list(self.collection.documents_by_id.values())
        queries = [
            self.query,
            AnnotatedQuery("q02", "认证失败怎么办？", self.query.evidence_units[1:]),
            AnnotatedQuery("q19", "每分钟允许发送多少次请求？", []),
        ]
        with (
            patch.object(
                chunking_evaluation,
                "prepare_collection_for_evaluation",
                return_value=(self.collection, 0.75),
            ) as prepare,
            patch.object(
                chunking_evaluation,
                "evaluate_chunking_query",
                wraps=evaluate_chunking_query,
            ) as evaluate,
        ):
            result = evaluate_chunking_strategy(
                documents,
                queries,
                "s1",
                self.model,
                chunk_size=5,
                strategy="fixed",
                k=1,
                reserved_output_tokens=512,
                budgeter=self.budgeter,
            )

        prepare.assert_called_once_with(
            documents, "s1", self.model, chunk_size=5, strategy="fixed"
        )
        self.assertEqual(evaluate.call_count, len(queries))
        for call in evaluate.call_args_list:
            self.assertIs(call.args[1], self.collection)
        self.assertIs(result.chunking_config, self.collection.chunking_config)
        self.assertEqual(result.chunk_count, 2)
        self.assertEqual(result.preparation_seconds, 0.75)
        self.assertEqual([r.query for r in result.query_results], queries)
        self.assertEqual(
            [r.selected_coverage for r in result.query_results], [0.5, 1.0, None]
        )
        self.assertEqual(
            self.budgeter.check.call_args.args[0].reserved_output_tokens, 512
        )


if __name__ == "__main__":
    unittest.main()
