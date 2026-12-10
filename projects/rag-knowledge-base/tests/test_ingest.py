import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

import numpy as np
from fastapi.testclient import TestClient

from rag_knowledge_base.api import create_app
from rag_knowledge_base.document import Document
from rag_knowledge_base.ingest import (
    CollectionStore,
    DuplicateDocumentIdError,
    PreparedCollection,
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


class PrepareCollectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.guide = Document("D1", "指南", "ABCDE", "guide.md")
        self.model = make_embedding_model()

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

        self.assertEqual(result, PreparedCollection("v2", 0, [], {}))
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
        self.assertEqual(empty, PreparedCollection("v3", 0, [], {}))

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
    def test_post_reports_the_version_and_counts_of_each_published_batch(self) -> None:
        store = CollectionStore()
        app = create_app(store, make_embedding_model(), chunk_size=3, overlap=1)
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}
        note = {"doc_id": "D2", "title": "笔记", "text": "DEFGH", "source": "note.md"}
        previous_version = None

        with TestClient(app) as client:
            for documents, expected_chunks in (
                ([guide], [("D1", "ABC")]),
                ([guide, note], [("D1", "ABC"), ("D2", "DEF"), ("D2", "FGH")]),
            ):
                with self.subTest(document_count=len(documents)):
                    response = client.post("/ingest", json=documents)

                    self.assertEqual(response.status_code, 200)
                    published = store.current
                    self.assertIsNotNone(published)
                    self.assertTrue(published.version)
                    self.assertNotEqual(published.version, previous_version)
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
        store = CollectionStore()
        model = make_embedding_model()
        app = create_app(store, model, chunk_size=3, overlap=1)
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}
        note = {"doc_id": "D2", "title": "笔记", "text": "DEF", "source": "note.md"}

        with TestClient(app) as client:
            self.assertEqual(client.post("/ingest", json=[guide]).status_code, 200)
            published = store.current
            self.assertIsNotNone(published)
            snapshot = deepcopy(published)
            model.reset_mock()

            duplicate = {**guide, "doc_id": note["doc_id"]}
            response = client.post("/ingest", json=[note, duplicate])

        self.assertEqual(response.status_code, 422)
        detail = response.json()["detail"]
        self.assertIn("doc_id", detail)
        self.assertIn("重复", detail)
        self.assertEqual(model.mock_calls, [])
        self.assertIs(store.current, published)
        self.assertEqual(store.current, snapshot)

    def test_encoding_value_error_returns_500(self) -> None:
        model = make_embedding_model()
        model.encode.side_effect = ValueError("encoding failed")
        app = create_app(CollectionStore(), model, chunk_size=3, overlap=1)
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}

        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.post("/ingest", json=[guide])

        model.encode.assert_called_once()
        self.assertEqual(response.status_code, 500)
