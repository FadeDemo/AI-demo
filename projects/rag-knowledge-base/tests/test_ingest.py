import json
import unittest
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock, call, patch

import numpy as np
from fastapi.testclient import TestClient
from llm_shared.budgeter import Budgeter
from llm_shared.client import ModelClient
from llm_shared.model import ModelResponse, ModelResponseEndReason

from rag_knowledge_base.api import create_app
from rag_knowledge_base.document import Document
from rag_knowledge_base.ingest import (
    CollectionStore,
    DuplicateDocumentIdError,
    PreparedCollection,
    compute_document_version,
    prepare_collection,
)


def make_embedding_model() -> Mock:
    model = Mock(
        spec=["tokenizer", "encode", "max_seq_length", "get_embedding_dimension"]
    )
    model.max_seq_length = 8
    model.tokenizer.return_value = {"input_ids": [1, 2]}
    model.get_embedding_dimension.return_value = 2
    model.encode.return_value = np.array([1.0, 0.0])
    return model


class ComputeDocumentVersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.document = Document("D1", "请求处理", "最多再试两次。", "requests.md")

    def test_version_is_stable_and_independent_of_document_id(self) -> None:
        version = compute_document_version(self.document)
        other = replace(self.document, doc_id="D2")

        self.assertIsInstance(version, str)
        self.assertEqual(compute_document_version(replace(self.document)), version)
        self.assertEqual(compute_document_version(other), version)

    def test_version_changes_with_title_text_or_source(self) -> None:
        version = compute_document_version(self.document)
        for change in (
            {"title": "请求重试"},
            {"text": "最多再试一次。"},
            {"text": self.document.text + "\n"},
            {"source": "requests.txt"},
        ):
            with self.subTest(**change):
                updated = replace(self.document, **change)
                self.assertNotEqual(compute_document_version(updated), version)


class PrepareCollectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.guide = Document("D1", "指南", "ABCDE", "guide.md")
        self.model = make_embedding_model()

    def test_encodes_the_chunks_selected_by_each_strategy(self) -> None:
        retry = Document(
            "D1", "重试", "# 重试\n稍后重试。认证失败立即停止。", "retry.md"
        )
        wait = Document("D2", "等待", "最多等五秒。可以提前取消。", "wait.txt")
        cases = (
            ({}, [(retry, 0, 11), (retry, 11, 19), (wait, 0, 11), (wait, 11, 13)]),
            (
                {"strategy": "heading_and_paragraph"},
                [
                    (retry, 0, 5),
                    (retry, 5, 16),
                    (retry, 16, 19),
                    (wait, 0, 11),
                    (wait, 11, 13),
                ],
            ),
            (
                {"strategy": "recursive"},
                [(retry, 0, 10), (retry, 10, 19), (wait, 0, 6), (wait, 6, 13)],
            ),
        )
        for options, expected in cases:
            with self.subTest(**options):
                model = make_embedding_model()
                result = prepare_collection(
                    [retry, wait], "v1", model, chunk_size=11, **options
                )

                self.assertEqual(
                    [(c.doc_id, c.start, c.end) for c in result.chunks],
                    [(doc.doc_id, start, end) for doc, start, end in expected],
                )
                self.assertEqual(
                    model.encode.call_args_list,
                    [
                        call(
                            f"passage: {doc.title}\n{doc.text[start:end]}",
                            normalize_embeddings=True,
                        )
                        for doc, start, end in expected
                    ],
                )
                self.assertCountEqual(
                    result.chunk_embeddings, [c.chunk_id for c in result.chunks]
                )

    def test_rejects_invalid_chunking_options_before_encoding(self) -> None:
        cases = (
            ("unknown", 0, "Invalid strategy"),
            ("heading_and_paragraph", 1, "Overlap must be zero"),
            ("recursive", 1, "Overlap must be zero"),
        )
        for strategy, overlap, reason in cases:
            with self.subTest(strategy=strategy):
                with self.assertRaisesRegex(ValueError, reason):
                    prepare_collection(
                        [self.guide],
                        "v1",
                        self.model,
                        chunk_size=3,
                        overlap=overlap,
                        strategy=strategy,
                    )
                self.model.tokenizer.assert_not_called()
                self.model.encode.assert_not_called()

    def test_prepares_versioned_chunks_and_their_vectors(self) -> None:
        note = Document("D2", "笔记", "FG", "note.md")
        self.model.encode.side_effect = [
            np.array([1.0, 0.0]),
            np.array([0.0, 1.0]),
            np.array([-1.0, 0.0]),
        ]

        result = prepare_collection(
            [self.guide, note], "v2", self.model, chunk_size=3, overlap=1
        )

        self.assertEqual(result.version, "v2")
        self.assertEqual(result.document_count, 2)
        self.assertEqual(result.documents_by_id, {"D1": self.guide, "D2": note})
        self.assertEqual(
            [(c.doc_id, c.document_version, c.text) for c in result.chunks],
            [("D1", "v2", "ABC"), ("D1", "v2", "CDE"), ("D2", "v2", "FG")],
        )
        first, second, third = result.chunks
        self.assertEqual(
            result.chunk_embeddings,
            {
                first.chunk_id: [1.0, 0.0],
                second.chunk_id: [0.0, 1.0],
                third.chunk_id: [-1.0, 0.0],
            },
        )

    def test_keeps_independent_copies_including_empty_documents(self) -> None:
        empty = Document("D2", "笔记", "", "note.md")
        expected = deepcopy({"D1": self.guide, "D2": empty})

        result = prepare_collection(
            [self.guide, empty], "v1", self.model, chunk_size=10
        )
        self.guide.text = "修改后的内容"
        empty.title = "修改后的标题"

        self.assertEqual(result.documents_by_id, expected)
        self.assertEqual(result.document_count, 2)
        (chunk,) = result.chunks
        self.assertEqual((chunk.doc_id, chunk.text), ("D1", expected["D1"].text))
        self.assertEqual(set(result.chunk_embeddings), {chunk.chunk_id})
        self.model.encode.assert_called_once()

    def test_rejects_duplicate_ids_before_chunking_or_encoding(self) -> None:
        duplicate = Document("D1", "笔记", "FG", "note.md")
        with patch("rag_knowledge_base.ingest.prepare_chunks") as split:
            with self.assertRaises(DuplicateDocumentIdError):
                prepare_collection(
                    [self.guide, duplicate], "v2", self.model, chunk_size=3, overlap=1
                )
        split.assert_not_called()
        self.model.encode.assert_not_called()

    def test_prepares_empty_collection_without_encoding(self) -> None:
        result = prepare_collection([], "v2", self.model, chunk_size=3, overlap=1)

        self.assertEqual(result, PreparedCollection("v2", {}, [], {}))
        self.assertEqual(result.document_count, 0)
        self.model.encode.assert_not_called()

    def test_propagates_encoding_failure_after_first_chunk(self) -> None:
        failure = RuntimeError("encoding failed")
        self.model.encode.side_effect = [np.array([1.0, 0.0]), failure]

        with self.assertRaises(RuntimeError) as caught:
            prepare_collection([self.guide], "v2", self.model, chunk_size=3, overlap=1)

        self.assertIs(caught.exception, failure)
        self.assertEqual(self.model.encode.call_count, 2)


class CollectionStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = CollectionStore()
        self.model = make_embedding_model()
        self.guide = Document("D1", "指南", "ABC", "guide.md")
        self.note = Document("D2", "笔记", "FG", "note.md")

    def ingest(self, documents: list[Document], version: str) -> PreparedCollection:
        return self.store.ingest(
            documents, version, self.model, chunk_size=3, overlap=1
        )

    def test_publishes_chunks_for_the_selected_strategy_and_overlap(self) -> None:
        retry = Document(
            "D1", "重试", "# 重试\n稍后重试。认证失败立即停止。", "retry.md"
        )
        cases = (
            ({}, [(0, 11), (11, 19)]),
            ({"overlap": 2}, [(0, 11), (9, 19)]),
            ({"strategy": "heading_and_paragraph"}, [(0, 5), (5, 16), (16, 19)]),
            ({"strategy": "recursive"}, [(0, 10), (10, 19)]),
        )
        for options, expected in cases:
            with self.subTest(**options):
                published = self.store.ingest(
                    [retry], "v1", self.model, chunk_size=11, **options
                )
                self.assertIs(self.store.current, published)
                self.assertEqual([(c.start, c.end) for c in published.chunks], expected)

    def test_invalid_overlap_preserves_the_published_collection(self) -> None:
        published = self.ingest([self.guide], "v1")
        snapshot = deepcopy(published)
        self.model.reset_mock()

        with self.assertRaisesRegex(ValueError, "Overlap must be zero"):
            self.store.ingest(
                [self.note],
                "v2",
                self.model,
                chunk_size=3,
                overlap=1,
                strategy="recursive",
            )

        self.model.encode.assert_not_called()
        self.assertIs(self.store.current, published)
        self.assertEqual(published, snapshot)

    def test_publishes_each_complete_batch_including_an_empty_batch(self) -> None:
        self.assertIsNone(self.store.current)
        first = self.ingest([self.guide, self.note], "v1")
        self.assertIs(self.store.current, first)
        self.assertEqual([c.doc_id for c in first.chunks], ["D1", "D2"])

        updated = Document("D1", "指南", "XYZ", "guide.md")
        second = self.ingest([updated], "v2")
        self.assertIs(self.store.current, second)
        self.assertEqual((second.version, second.document_count), ("v2", 1))
        self.assertEqual([(c.doc_id, c.text) for c in second.chunks], [("D1", "XYZ")])
        self.assertEqual(set(second.chunk_embeddings), {second.chunks[0].chunk_id})

        empty = self.ingest([], "v3")
        self.assertIs(self.store.current, empty)
        self.assertEqual(empty, PreparedCollection("v3", {}, [], {}))
        self.assertEqual(empty.document_count, 0)

    def test_duplicate_ids_preserve_the_published_collection(self) -> None:
        published = self.ingest([self.guide], "v1")
        snapshot = deepcopy(published)
        with self.assertRaises(DuplicateDocumentIdError):
            self.ingest([self.note, self.note], "v2")
        self.assertIs(self.store.current, published)
        self.assertEqual(published, snapshot)

    def test_partial_encoding_failure_preserves_the_published_collection(self) -> None:
        published = self.ingest([self.guide], "v1")
        snapshot = deepcopy(published)
        self.model.encode.reset_mock()
        self.model.encode.side_effect = [
            np.array([0.0, 1.0]),
            RuntimeError("encoding failed"),
        ]

        with self.assertRaises(RuntimeError):
            self.ingest([self.note, self.guide], "v2")

        self.assertEqual(self.model.encode.call_count, 2)
        self.assertIs(self.store.current, published)
        self.assertEqual(published, snapshot)


class IngestRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = CollectionStore()
        self.model = make_embedding_model()
        self.app = create_app(
            self.store,
            self.model,
            chunk_size=3,
            overlap=1,
            client=Mock(spec=ModelClient),
            budgeter=Mock(spec=Budgeter),
            reserved_output_tokens=256,
        )

    def test_post_reports_the_version_and_counts_of_each_published_batch(self) -> None:
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}
        note = {"doc_id": "D2", "title": "笔记", "text": "DEFGH", "source": "note.md"}
        previous_version = None

        with TestClient(self.app) as client:
            for documents, expected_chunks in (
                ([guide], [("D1", "ABC")]),
                ([guide, note], [("D1", "ABC"), ("D2", "DEF"), ("D2", "FGH")]),
                ([guide, {**note, "text": ""}], [("D1", "ABC")]),
            ):
                with self.subTest(
                    document_count=len(documents), chunk_count=len(expected_chunks)
                ):
                    response = client.post("/ingest", json=documents)

                    self.assertEqual(response.status_code, 200)
                    published = self.store.current
                    self.assertIsNotNone(published)
                    self.assertTrue(published.version)
                    self.assertNotEqual(published.version, previous_version)
                    self.assertEqual(
                        published.documents_by_id,
                        {doc["doc_id"]: Document(**doc) for doc in documents},
                    )
                    self.assertEqual(
                        [(chunk.doc_id, chunk.text) for chunk in published.chunks],
                        expected_chunks,
                    )
                    self.assertEqual(
                        response.json(),
                        {
                            "version": published.version,
                            "document_count": len(documents),
                            "chunk_count": len(expected_chunks),
                        },
                    )
                    previous_version = published.version

    def test_duplicate_ids_return_422_and_preserve_the_published_collection(
        self,
    ) -> None:
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}
        note = {"doc_id": "D2", "title": "笔记", "text": "DEF", "source": "note.md"}

        with TestClient(self.app) as client:
            self.assertEqual(client.post("/ingest", json=[guide]).status_code, 200)
            published = self.store.current
            self.assertIsNotNone(published)
            snapshot = deepcopy(published)
            self.model.reset_mock()

            duplicate = {**guide, "doc_id": note["doc_id"]}
            response = client.post("/ingest", json=[note, duplicate])

        self.assertEqual(response.status_code, 422)
        detail = response.json()["detail"]
        self.assertIn("doc_id", detail)
        self.assertIn("重复", detail)
        self.assertEqual(self.model.mock_calls, [])
        self.assertIs(self.store.current, published)
        self.assertEqual(self.store.current, snapshot)

    def test_encoding_value_error_returns_500(self) -> None:
        self.model.encode.side_effect = ValueError("encoding failed")
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}

        with TestClient(self.app, raise_server_exceptions=False) as client:
            response = client.post("/ingest", json=[guide])

        self.model.encode.assert_called_once()
        self.assertEqual(response.status_code, 500)


class KnowledgeBaseRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = make_embedding_model()
        self.generator = Mock(spec=ModelClient)
        self.budgeter = Mock(spec=Budgeter)
        app = create_app(
            CollectionStore(),
            self.model,
            chunk_size=100,
            overlap=0,
            client=self.generator,
            budgeter=self.budgeter,
            reserved_output_tokens=256,
        )
        self.client = self.enterContext(TestClient(app))
        self.documents = [
            {
                "doc_id": "D1",
                "title": "请求处理",
                "source": "requests.md",
                "text": "认证失败立即停止。",
            },
            {
                "doc_id": "D2",
                "title": "查询缓存",
                "source": "cache.md",
                "text": "过期后重新检索。",
            },
            {
                "doc_id": "D3",
                "title": "运行记录",
                "source": "logs.md",
                "text": "记录失败类别。",
            },
        ]

    def test_queries_before_first_ingest_and_after_publishing_an_empty_batch(
        self,
    ) -> None:
        query = {"question": "认证失败", "method": "vector", "k": 1}
        for path in ("/retrieve", "/answer"):
            with self.subTest(path=path):
                before = self.client.post(path, json=query)
                self.assertEqual(before.status_code, 409)
                self.assertEqual(before.json()["detail"], "请先摄取文档")

        published = self.client.post("/ingest", json=[])
        self.assertEqual(published.status_code, 200)
        for method in ("keyword", "vector"):
            with self.subTest(method=method):
                result = self.client.post("/retrieve", json={**query, "method": method})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(
                    result.json(), {"version": published.json()["version"], "hits": []}
                )
                answer = self.client.post("/answer", json={**query, "method": method})
                self.assertEqual(answer.status_code, 200)
                self.assertEqual(
                    answer.json(), {"status": "insufficient_evidence", "statements": []}
                )
        self.assertEqual(self.model.mock_calls, [])
        self.generator.send.assert_not_called()

    def test_both_methods_return_ranked_chunks_from_the_published_version(self) -> None:
        requests, cache, logs = self.documents
        self.model.encode.side_effect = [
            np.array([0.0, 1.0]),
            np.array([0.6, 0.8]),
            np.array([1.0, 0.0]),
        ]
        published = self.client.post("/ingest", json=self.documents)
        self.assertEqual(published.status_code, 200)
        version = published.json()["version"]
        self.model.reset_mock()
        self.model.encode.side_effect = [np.array([1.0, 0.0])]

        for method, expected in (
            ("keyword", [(requests, 3), (logs, 1)]),
            ("vector", [(logs, 1.0), (cache, 0.6)]),
        ):
            with self.subTest(method=method):
                response = self.client.post(
                    "/retrieve", json={"question": "认证失败", "method": method, "k": 2}
                )
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["version"], version)
                self.assertEqual(len(result["hits"]), len(expected))
                for hit, (doc, score) in zip(result["hits"], expected, strict=True):
                    chunk = hit["chunk"]
                    self.assertEqual(chunk["doc_id"], doc["doc_id"])
                    self.assertEqual(chunk["source"], doc["source"])
                    self.assertEqual(chunk["text"], doc["text"])
                    self.assertEqual(chunk["document_version"], version)
                    self.assertAlmostEqual(hit["score"], score)
                if method == "keyword":
                    self.assertEqual(self.model.mock_calls, [])
        self.model.encode.assert_called_once_with(
            "query: 认证失败", normalize_embeddings=True
        )

    def test_retrieval_reports_whether_the_code_block_is_partial(self) -> None:
        opening = "```python\n"
        tail = "print(42)\n```\n"
        # 开头和 15 行赋值语句正好占满第一块的 100 个字符。
        cases = (
            (opening + tail, opening + tail, False),
            (opening + "x = 1\n" * 15 + tail, tail, True),
        )
        for text, expected_text, partial in cases:
            with self.subTest(partial=partial):
                document = {
                    "doc_id": "D1",
                    "title": "示例",
                    "source": "example.md",
                    "text": text,
                }
                published = self.client.post("/ingest", json=[document])
                self.assertEqual(published.status_code, 200)

                response = self.client.post(
                    "/retrieve", json={"question": "print", "method": "keyword", "k": 1}
                )

                self.assertEqual(response.status_code, 200)
                chunk = response.json()["hits"][0]["chunk"]
                self.assertEqual(chunk["text"], expected_text)
                self.assertIs(chunk["has_partial_code_block"], partial)

    def test_invalid_queries_return_422_before_model_calls(self) -> None:
        published = self.client.post("/ingest", json=self.documents)
        self.assertEqual(published.status_code, 200)
        self.model.reset_mock()

        query = {"question": "认证失败", "method": "vector", "k": 1}
        for path in ("/retrieve", "/answer"):
            for field, value in (("question", "   "), ("k", 0)):
                with self.subTest(path=path, field=field):
                    response = self.client.post(path, json={**query, field: value})
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(
                        response.json()["detail"][0]["loc"], ["body", field]
                    )
        self.assertEqual(self.model.mock_calls, [])
        self.generator.send.assert_not_called()

    def test_answer_cites_the_evidence_sent_by_each_retrieval_method(self) -> None:
        self.model.encode.side_effect = [
            np.array([0.0, 1.0]),
            np.array([-1.0, 0.0]),
            np.array([1.0, 0.0]),
        ]
        published = self.client.post("/ingest", json=self.documents)
        self.assertEqual(published.status_code, 200)
        self.model.reset_mock()
        self.model.encode.side_effect = [np.array([1.0, 0.0])]
        question = "认证失败"
        for method, doc, answer_text in (
            ("keyword", self.documents[0], "遇到认证失败时应立即停止。"),
            ("vector", self.documents[2], "运行记录应记下失败类别。"),
        ):
            with self.subTest(method=method):
                self.generator.send.reset_mock()
                self.budgeter.check.reset_mock()
                self.generator.send.return_value = ModelResponse(
                    text=json.dumps(
                        {
                            "status": "answered",
                            "statements": [
                                {"text": answer_text, "evidence_ids": ["E1"]}
                            ],
                        }
                    ),
                    reason=ModelResponseEndReason.COMPLETED_NORMALLY,
                    usage=None,
                )
                response = self.client.post(
                    "/answer", json={"question": question, "method": method, "k": 1}
                )
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["status"], "answered")
                (statement,) = result["statements"]
                self.assertEqual(statement["text"], answer_text)
                ((evidence_id, chunk),) = statement["citations"]
                self.assertEqual(evidence_id, "E1")
                for field in ("doc_id", "source", "text"):
                    self.assertEqual(chunk[field], doc[field])
                self.assertEqual(chunk["document_version"], published.json()["version"])

                self.generator.send.assert_called_once()
                (request,) = self.generator.send.call_args.args
                self.budgeter.check.assert_called_once_with(request)
                self.assertEqual(request.reserved_output_tokens, 256)
                self.assertEqual(
                    json.loads(request.input[-1].content),
                    {
                        "question": question,
                        "evidence": [{"id": evidence_id, "text": doc["text"]}],
                    },
                )
                if method == "keyword":
                    self.assertEqual(self.model.mock_calls, [])
        self.model.encode.assert_called_once_with(
            "query: 认证失败", normalize_embeddings=True
        )

    def test_answer_reports_generation_failures_with_distinct_502_details(self) -> None:
        published = self.client.post("/ingest", json=self.documents)
        self.assertEqual(published.status_code, 200)
        for reason, text, expected in (
            (ModelResponseEndReason.CONNECTION_TIMEOUT, "", "model_call_failed"),
            (
                ModelResponseEndReason.COMPLETED_NORMALLY,
                '{"status":"answered","statements":[{"text":"应停止。","evidence_ids":["E9"]}]}',
                "generation_validation_failed",
            ),
        ):
            with self.subTest(expected=expected):
                self.generator.send.reset_mock()
                self.generator.send.return_value = ModelResponse(
                    text=text, reason=reason, usage=None
                )
                response = self.client.post(
                    "/answer",
                    json={"question": "认证失败", "method": "keyword", "k": 1},
                )
                self.generator.send.assert_called_once()
                self.assertEqual(response.status_code, 502)
                self.assertEqual(response.json(), {"detail": expected})
