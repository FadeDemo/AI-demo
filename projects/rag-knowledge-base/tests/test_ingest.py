import json
import unittest
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock, call, patch

import numpy as np
from fastapi.testclient import TestClient
from llm_shared.budgeter import Budgeter
from llm_shared.client import ModelClient
from llm_shared.model import ModelRequest, ModelResponse, ModelResponseEndReason

from rag_knowledge_base.api import create_app
from rag_knowledge_base.chunking import Chunk, chunk_document
from rag_knowledge_base.document import Document
from rag_knowledge_base.ingest import (
    ChunkingConfig,
    CollectionStore,
    DuplicateDocumentIdError,
    PreparedCollection,
    build_documents_by_id,
    can_reuse_document,
    collect_reusable_chunks,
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


class CanReuseDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.requests = Document("D1", "请求处理", "最多再试两次。", "requests.md")
        self.cache = Document("D2", "查询缓存", "过期后重新检索。", "cache.md")
        self.config = ChunkingConfig(100, 0, "fixed")
        self.current = prepare_collection(
            [self.requests, self.cache], "s1", make_embedding_model(), chunk_size=100
        )

    def test_cannot_reuse_without_a_snapshot(self) -> None:
        self.assertIs(can_reuse_document(self.requests, None, self.config), False)

    def test_unchanged_documents_can_be_reused_across_snapshot_versions(self) -> None:
        for document in (self.requests, self.cache):
            with self.subTest(doc_id=document.doc_id):
                self.assertIs(
                    can_reuse_document(document, self.current, self.config), True
                )

        later = replace(self.current, version="s2")
        self.assertIs(can_reuse_document(self.requests, later, self.config), True)

    def test_identical_content_with_a_new_id_cannot_be_reused(self) -> None:
        new_document = replace(self.requests, doc_id="D3")
        self.assertIs(
            can_reuse_document(new_document, self.current, self.config), False
        )

    def test_changed_text_title_or_source_prevents_reuse(self) -> None:
        for change in (
            {"text": "最多再试一次。"},
            {"title": "请求重试"},
            {"source": "requests.txt"},
        ):
            with self.subTest(**change):
                updated = replace(self.requests, **change)
                self.assertIs(
                    can_reuse_document(updated, self.current, self.config), False
                )

    def test_changed_chunking_config_prevents_reuse(self) -> None:
        for change in ({"chunk_size": 50}, {"overlap": 1}, {"strategy": "recursive"}):
            with self.subTest(**change):
                config = replace(self.config, **change)
                self.assertIs(
                    can_reuse_document(self.requests, self.current, config), False
                )


class CollectReusableChunksTests(unittest.TestCase):
    def setUp(self) -> None:
        self.documents = {
            "D1": Document("D1", "请求处理", "最多再试两次。", "requests.md"),
            "D2": Document("D2", "查询缓存", "过期后重新检索。", "cache.md"),
            "D3": Document("D3", "空文档", "", "empty.md"),
        }
        self.current = prepare_collection(
            list(self.documents.values()), "s1", make_embedding_model(), chunk_size=4
        )
        self.config = self.current.chunking_config

    def test_groups_chunks_in_one_pass_and_keeps_empty_documents(self) -> None:
        class CountingChunks(list[Chunk]):
            passes = 0

            def __iter__(self) -> Iterator[Chunk]:
                self.passes += 1
                return super().__iter__()

        chunks = CountingChunks(self.current.chunks)
        current = replace(self.current, chunks=chunks)
        expected = {"D1": chunks[:2], "D2": chunks[2:], "D3": []}

        result = collect_reusable_chunks(self.documents, current, self.config)

        self.assertEqual(chunks.passes, 1)
        self.assertEqual(result, expected)

    def test_only_groups_unchanged_documents_in_the_new_batch(self) -> None:
        before = deepcopy(self.current)
        documents = {
            "D1": replace(self.documents["D1"], text="最多再试一次。"),
            "D2": self.documents["D2"],
            "D4": replace(self.documents["D2"], doc_id="D4"),
        }

        result = collect_reusable_chunks(documents, self.current, self.config)

        self.assertEqual(result, {"D2": before.chunks[2:]})
        self.assertEqual(self.current, before)

    def test_omitted_documents_leave_no_chunks(self) -> None:
        documents = {"D1": self.documents["D1"]}
        result = collect_reusable_chunks(documents, self.current, self.config)
        self.assertEqual(result, {"D1": self.current.chunks[:2]})

    def test_returns_no_groups_when_nothing_can_be_reused(self) -> None:
        changed = {
            key: replace(doc, text=doc.text + "更新")
            for key, doc in self.documents.items()
        }
        new_config = replace(self.config, chunk_size=5)
        cases = (
            ("first ingest", self.documents, None, self.config),
            ("empty batch", {}, self.current, self.config),
            ("all changed", changed, self.current, self.config),
            ("new config", self.documents, self.current, new_config),
        )
        for case, documents, current, config in cases:
            with self.subTest(case=case):
                self.assertEqual(
                    collect_reusable_chunks(documents, current, config), {}
                )


class BuildDocumentsByIdTests(unittest.TestCase):
    def setUp(self) -> None:
        self.guide = Document("D1", "指南", "ABC", "guide.md")
        self.note = Document("D2", "笔记", "DEF", "note.md")
        self.existing = {"D1": self.guide, "D2": self.note}

    def test_replacement_copies_only_the_submitted_documents(self) -> None:
        result = build_documents_by_id([self.guide])

        self.assertEqual(result, {"D1": self.guide})
        self.assertIsNot(result["D1"], self.guide)
        self.assertEqual(build_documents_by_id([]), {})

    def test_updates_and_adds_documents_without_changing_the_originals(self) -> None:
        before = deepcopy(self.existing)
        updated = replace(self.guide, text="XYZ")
        added = Document("D3", "日志", "GHI", "logs.md")

        result = build_documents_by_id([updated, added], existing=self.existing)

        self.assertEqual(result, {"D1": updated, "D2": self.note, "D3": added})
        self.assertIsNot(result["D1"], updated)
        self.assertIsNot(result["D3"], added)
        self.assertEqual(self.existing, before)

    def test_empty_update_and_replay_preserve_all_documents(self) -> None:
        before = deepcopy(self.existing)
        for documents in ([], [self.guide]):
            with self.subTest(documents=documents):
                result = build_documents_by_id(documents, existing=self.existing)
                self.assertEqual(result, before)
                self.assertIsNot(result, self.existing)

    def test_rejects_duplicate_ids_in_the_submitted_batch(self) -> None:
        before = deepcopy(self.existing)
        duplicate = replace(self.guide, text="XYZ")
        for existing in (None, self.existing):
            with self.subTest(existing=existing):
                with self.assertRaises(DuplicateDocumentIdError):
                    build_documents_by_id([self.guide, duplicate], existing=existing)
                self.assertEqual(self.existing, before)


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
        guide_version = compute_document_version(self.guide)
        note_version = compute_document_version(note)
        self.assertEqual(
            [(c.doc_id, c.document_version, c.text) for c in result.chunks],
            [
                ("D1", guide_version, "ABC"),
                ("D1", guide_version, "CDE"),
                ("D2", note_version, "FG"),
            ],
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
        with patch("rag_knowledge_base.ingest.chunk_document") as split:
            with self.assertRaises(DuplicateDocumentIdError):
                prepare_collection(
                    [self.guide, duplicate], "v2", self.model, chunk_size=3, overlap=1
                )
        split.assert_not_called()
        self.model.encode.assert_not_called()

    def test_prepares_empty_collection_without_encoding(self) -> None:
        result = prepare_collection([], "v2", self.model, chunk_size=3, overlap=1)

        config = ChunkingConfig(3, 1, "fixed")
        self.assertEqual(result, PreparedCollection("v2", {}, [], {}, config))
        self.assertEqual(result.document_count, 0)
        self.model.encode.assert_not_called()

    def test_upsert_without_a_snapshot_prepares_the_submitted_documents(self) -> None:
        result = prepare_collection(
            [self.guide], "s1", self.model, chunk_size=10, mode="upsert"
        )

        self.assertEqual(result.documents_by_id, {"D1": self.guide})
        self.model.encode.assert_called_once_with(
            "passage: 指南\nABCDE", normalize_embeddings=True
        )

    def test_propagates_encoding_failure_after_first_chunk(self) -> None:
        failure = RuntimeError("encoding failed")
        self.model.encode.side_effect = [np.array([1.0, 0.0]), failure]

        with self.assertRaises(RuntimeError) as caught:
            prepare_collection([self.guide], "v2", self.model, chunk_size=3, overlap=1)

        self.assertIs(caught.exception, failure)
        self.assertEqual(self.model.encode.call_count, 2)


class PrepareCollectionReuseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.requests = Document("D1", "请求处理", "最多再试两次。", "requests.md")
        self.cache = Document("D2", "查询缓存", "过期后重新检索。", "cache.md")
        self.empty = Document("D3", "空文档", "", "empty.md")
        self.documents = [self.requests, self.cache, self.empty]
        self.model = make_embedding_model()
        self.model.encode.side_effect = [
            np.array([1.0, 0.0]),
            np.array([0.0, 1.0]),
            np.array([-1.0, 0.0]),
            np.array([0.0, -1.0]),
        ]
        self.current = prepare_collection(
            self.documents, "s1", self.model, chunk_size=4
        )
        self.model.encode.reset_mock(side_effect=True)

    def test_invalid_mode_is_rejected_before_building_documents(self) -> None:
        with patch("rag_knowledge_base.ingest.build_documents_by_id") as build:
            for current in (None, self.current):
                with self.subTest(has_snapshot=current is not None):
                    with self.assertRaisesRegex(ValueError, "mode"):
                        prepare_collection(
                            [self.requests],
                            "s2",
                            self.model,
                            chunk_size=4,
                            current=current,
                            mode="upsret",
                        )
        build.assert_not_called()
        self.model.encode.assert_not_called()

    def test_empty_batch_clears_on_replace_and_preserves_on_upsert(self) -> None:
        before = deepcopy(self.current)
        cleared = prepare_collection(
            [], "s2", self.model, chunk_size=4, current=self.current, mode="replace"
        )
        preserved = prepare_collection(
            [], "s2", self.model, chunk_size=4, current=self.current, mode="upsert"
        )

        self.assertEqual(
            cleared, PreparedCollection("s2", {}, [], {}, before.chunking_config)
        )
        self.assertEqual(preserved, replace(before, version="s2"))
        self.assertEqual(self.current, before)
        self.model.encode.assert_not_called()

    def test_upsert_reuses_omitted_documents_and_only_rebuilds_changes(self) -> None:
        before = deepcopy(self.current)
        updated = replace(self.requests, text="再试一次")
        added = Document("D4", "日志", "记录耗时", "logs.md")
        self.model.encode.side_effect = [np.array([0.6, 0.8]), np.array([0.8, 0.6])]

        with patch(
            "rag_knowledge_base.ingest.chunk_document", wraps=chunk_document
        ) as split:
            result = prepare_collection(
                [updated, added],
                "s2",
                self.model,
                chunk_size=4,
                current=self.current,
                mode="upsert",
            )

        self.assertEqual(
            result.documents_by_id,
            {**before.documents_by_id, "D1": updated, "D4": added},
        )
        self.assertEqual([c.args[0] for c in split.call_args_list], [updated, added])
        self.assertEqual(
            self.model.encode.call_args_list,
            [
                call("passage: 请求处理\n再试一次", normalize_embeddings=True),
                call("passage: 日志\n记录耗时", normalize_embeddings=True),
            ],
        )
        changed, *retained, new = result.chunks
        self.assertEqual((changed.doc_id, changed.text), ("D1", updated.text))
        self.assertEqual((new.doc_id, new.text), ("D4", added.text))
        self.assertEqual(retained, [c for c in before.chunks if c.doc_id == "D2"])
        self.assertEqual(
            result.chunk_embeddings,
            {
                changed.chunk_id: [0.6, 0.8],
                new.chunk_id: [0.8, 0.6],
                **{c.chunk_id: before.chunk_embeddings[c.chunk_id] for c in retained},
            },
        )
        self.assertEqual(self.current, before)

    def test_replay_skips_chunking_and_encoding_even_for_empty_documents(self) -> None:
        before = deepcopy(self.current)
        with patch("rag_knowledge_base.ingest.chunk_document") as split:
            result = prepare_collection(
                self.documents, "s2", self.model, chunk_size=4, current=self.current
            )

        split.assert_not_called()
        self.model.encode.assert_not_called()
        self.assertEqual(result, replace(before, version="s2"))
        self.assertEqual(self.current, before)

    def test_only_rebuilds_changed_document_and_preserves_batch_order(self) -> None:
        before = deepcopy(self.current)
        updated = replace(self.requests, text="最多再试一次。")
        self.model.encode.side_effect = [np.array([1.0, 0.0]), np.array([0.6, 0.8])]
        with patch(
            "rag_knowledge_base.ingest.chunk_document", wraps=chunk_document
        ) as split:
            result = prepare_collection(
                [self.cache, updated],
                "s2",
                self.model,
                chunk_size=4,
                current=self.current,
            )

        self.assertEqual([c.args[0] for c in split.call_args_list], [updated])
        self.assertEqual(
            self.model.encode.call_args_list,
            [
                call("passage: 请求处理\n最多再试", normalize_embeddings=True),
                call("passage: 请求处理\n一次。", normalize_embeddings=True),
            ],
        )
        self.assertEqual(result.documents_by_id, {"D2": self.cache, "D1": updated})
        first, second = chunk_document(updated, compute_document_version(updated), 4)
        self.assertEqual(result.chunks, before.chunks[2:] + [first, second])
        self.assertEqual(
            result.chunk_embeddings,
            {
                before.chunks[2].chunk_id: [-1.0, 0.0],
                before.chunks[3].chunk_id: [0.0, -1.0],
                first.chunk_id: [1.0, 0.0],
                second.chunk_id: [0.6, 0.8],
            },
        )
        self.assertEqual(self.current, before)

    def test_adds_new_document_and_excludes_omitted_chunks_and_vectors(self) -> None:
        new = Document("D4", "日志", "记录耗时", "logs.md")
        result = prepare_collection(
            [self.cache, new], "s2", self.model, chunk_size=4, current=self.current
        )

        self.model.encode.assert_called_once_with(
            "passage: 日志\n记录耗时", normalize_embeddings=True
        )
        self.assertEqual([c.doc_id for c in result.chunks], ["D2", "D2", "D4"])
        self.assertCountEqual(
            result.chunk_embeddings, [c.chunk_id for c in result.chunks]
        )

    def test_new_chunk_size_rebuilds_all_documents(self) -> None:
        result = prepare_collection(
            [self.requests, self.cache],
            "s2",
            self.model,
            chunk_size=8,
            current=self.current,
        )

        self.assertEqual(
            [c.text for c in result.chunks], [self.requests.text, self.cache.text]
        )
        self.assertEqual(self.model.encode.call_count, 2)
        self.assertCountEqual(
            result.chunk_embeddings, [c.chunk_id for c in result.chunks]
        )

    def test_encoding_failure_after_reuse_leaves_current_snapshot_intact(self) -> None:
        before = deepcopy(self.current)
        updated = replace(self.requests, text="最多再试一次。")
        failure = RuntimeError("encoding failed")
        self.model.encode.side_effect = [np.array([1.0, 0.0]), failure]

        with self.assertRaises(RuntimeError) as caught:
            prepare_collection(
                [self.cache, updated],
                "s2",
                self.model,
                chunk_size=4,
                current=self.current,
            )

        self.assertIs(caught.exception, failure)
        self.assertEqual(
            self.model.encode.call_args.args[0], "passage: 请求处理\n一次。"
        )
        self.assertEqual(self.current, before)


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
                self.assertEqual(
                    published.chunking_config,
                    ChunkingConfig(
                        chunk_size=11,
                        overlap=options.get("overlap", 0),
                        strategy=options.get("strategy", "fixed"),
                    ),
                )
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

        empty = self.store.ingest(
            [], "v3", self.model, chunk_size=7, strategy="recursive"
        )
        self.assertIs(self.store.current, empty)
        config = ChunkingConfig(7, 0, "recursive")
        self.assertEqual(empty, PreparedCollection("v3", {}, [], {}, config))
        self.assertEqual(empty.document_count, 0)
        self.assertEqual(second.chunking_config, ChunkingConfig(3, 1, "fixed"))

    def test_upsert_publishes_changes_and_reuses_omitted_documents(self) -> None:
        first = self.ingest([self.guide, self.note], "v1")
        before = deepcopy(first)
        updated = replace(self.guide, text="XYZ")
        self.model.encode.reset_mock()
        self.model.encode.return_value = np.array([0.0, 1.0])

        second = self.store.ingest(
            [updated], "v2", self.model, chunk_size=3, overlap=1, mode="upsert"
        )

        self.assertIs(self.store.current, second)
        self.assertEqual(second.version, "v2")
        self.assertEqual(second.documents_by_id, {"D1": updated, "D2": self.note})
        changed, retained = second.chunks
        self.assertEqual((changed.doc_id, changed.text), ("D1", "XYZ"))
        self.assertEqual(retained, before.chunks[1])
        self.assertEqual(
            second.chunk_embeddings,
            {changed.chunk_id: [0.0, 1.0], retained.chunk_id: [1.0, 0.0]},
        )
        self.model.encode.assert_called_once_with(
            "passage: 指南\nXYZ", normalize_embeddings=True
        )
        self.assertEqual(first, before)

        self.model.encode.reset_mock()
        replay = self.store.ingest(
            [updated], "v3", self.model, chunk_size=3, overlap=1, mode="upsert"
        )
        self.assertIs(self.store.current, replay)
        self.assertEqual(replay, replace(second, version="v3"))
        self.model.encode.assert_not_called()

    def test_invalid_mode_preserves_the_published_collection(self) -> None:
        published = self.ingest([self.guide], "v1")
        before = deepcopy(published)
        self.model.encode.reset_mock()

        with self.assertRaisesRegex(ValueError, "mode"):
            self.store.ingest(
                [self.note], "v2", self.model, chunk_size=3, overlap=1, mode="upsret"
            )

        self.model.encode.assert_not_called()
        self.assertIs(self.store.current, published)
        self.assertEqual(published, before)

    def test_failed_upsert_keeps_the_previous_document_and_snapshot(self) -> None:
        published = self.ingest([self.guide, self.note], "v1")
        before = deepcopy(published)
        updated = replace(self.guide, text="XYZ")
        failure = RuntimeError("encoding failed")
        self.model.encode.reset_mock()
        self.model.encode.side_effect = failure

        with self.assertRaises(RuntimeError) as caught:
            self.store.ingest(
                [updated], "v2", self.model, chunk_size=3, overlap=1, mode="upsert"
            )

        self.assertIs(caught.exception, failure)
        self.model.encode.assert_called_once_with(
            "passage: 指南\nXYZ", normalize_embeddings=True
        )
        self.assertIs(self.store.current, published)
        self.assertEqual(published, before)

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
        note = replace(self.note, text="DEFGH")
        failure = RuntimeError("encoding failed")
        self.model.encode.reset_mock()
        self.model.encode.side_effect = [np.array([0.0, 1.0]), failure]

        with self.assertRaises(RuntimeError) as caught:
            self.ingest([self.guide, note], "v2")

        self.assertIs(caught.exception, failure)
        self.assertEqual(
            self.model.encode.call_args_list,
            [
                call("passage: 笔记\nDEF", normalize_embeddings=True),
                call("passage: 笔记\nFGH", normalize_embeddings=True),
            ],
        )
        self.assertIs(self.store.current, published)
        self.assertEqual(published, snapshot)

    def test_delete_document_reuses_remaining_chunks_and_vectors(self) -> None:
        note = replace(self.note, text="DEFGH")
        logs = Document("D3", "日志", "IJK", "logs.md")
        for strategy, overlap in (
            ("fixed", 1),
            ("heading_and_paragraph", 0),
            ("recursive", 0),
        ):
            with self.subTest(strategy=strategy):
                store = CollectionStore()
                self.model.encode.side_effect = [
                    np.array([1.0, 0.0]),
                    np.array([0.0, 1.0]),
                    np.array([-1.0, 0.0]),
                    np.array([0.0, -1.0]),
                ]
                first = store.ingest(
                    [self.guide, note, logs],
                    "s1",
                    self.model,
                    chunk_size=3,
                    overlap=overlap,
                    strategy=strategy,
                )
                before = deepcopy(first)
                self.model.encode.reset_mock(side_effect=True)

                with patch("rag_knowledge_base.ingest.chunk_document") as split:
                    second = store.delete_document("D2", "s2", self.model)

                split.assert_not_called()
                self.model.encode.assert_not_called()
                self.assertIs(store.current, second)
                self.assertEqual(second.version, "s2")
                self.assertEqual(second.chunking_config, before.chunking_config)
                self.assertEqual(second.documents_by_id, {"D1": self.guide, "D3": logs})
                retained = [c for c in before.chunks if c.doc_id in ("D1", "D3")]
                self.assertEqual(second.chunks, retained)
                self.assertEqual(
                    second.chunk_embeddings,
                    {c.chunk_id: before.chunk_embeddings[c.chunk_id] for c in retained},
                )
                self.assertEqual(first, before)

    def test_delete_last_document_publishes_an_empty_collection(self) -> None:
        first = self.ingest([self.guide], "s1")
        before = deepcopy(first)
        self.model.encode.reset_mock()

        empty = self.store.delete_document("D1", "s2", self.model)

        self.assertIs(self.store.current, empty)
        self.assertEqual(
            empty, PreparedCollection("s2", {}, [], {}, before.chunking_config)
        )
        self.assertEqual(first, before)
        self.model.encode.assert_not_called()

    def test_delete_without_a_snapshot_requires_ingestion(self) -> None:
        with self.assertRaisesRegex(ValueError, "请先摄取文档"):
            self.store.delete_document("D1", "s1", self.model)

        self.assertIsNone(self.store.current)
        self.model.encode.assert_not_called()

    def test_delete_unknown_document_preserves_the_published_collection(self) -> None:
        published = self.ingest([self.guide], "s1")
        before = deepcopy(published)
        self.model.encode.reset_mock()

        with self.assertRaisesRegex(KeyError, "未找到编号为 D2 的文档"):
            self.store.delete_document("D2", "s2", self.model)

        self.assertIs(self.store.current, published)
        self.assertEqual(published, before)
        self.model.encode.assert_not_called()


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

    def test_post_reuses_unchanged_documents_on_replay_and_update(self) -> None:
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}
        note = {"doc_id": "D2", "title": "笔记", "text": "DEF", "source": "note.md"}
        updated = {**guide, "text": "XYZ"}

        with TestClient(self.app) as client:
            first = client.post("/ingest", json=[guide, note])
            self.assertEqual(first.status_code, 200)
            self.assertEqual(self.model.encode.call_count, 2)
            before = deepcopy(self.store.current)
            self.model.encode.reset_mock()

            with patch(
                "rag_knowledge_base.ingest.chunk_document", wraps=chunk_document
            ) as split:
                replay = client.post("/ingest", json=[guide, note])
                self.assertEqual(replay.status_code, 200)
                split.assert_not_called()
                self.model.encode.assert_not_called()
                version = replay.json()["version"]
                self.assertNotEqual(version, before.version)
                self.assertEqual(self.store.current, replace(before, version=version))

                self.model.encode.return_value = np.array([0.0, 1.0])
                response = client.post("/ingest", json=[updated, note])
                self.assertEqual(response.status_code, 200)
                split.assert_called_once()
                self.assertEqual(split.call_args.args[0], Document(**updated))
                self.model.encode.assert_called_once_with(
                    "passage: 指南\nXYZ", normalize_embeddings=True
                )

        published = self.store.current
        changed, reused = published.chunks
        self.assertEqual(changed.text, "XYZ")
        self.assertEqual(reused, before.chunks[1])
        self.assertEqual(
            published.chunk_embeddings,
            {changed.chunk_id: [0.0, 1.0], reused.chunk_id: [1.0, 0.0]},
        )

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

    def test_invalid_mode_returns_422_before_ingest(self) -> None:
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}
        with TestClient(self.app) as client:
            self.assertEqual(client.post("/ingest", json=[guide]).status_code, 200)
            published = self.store.current
            self.model.reset_mock()
            with patch.object(self.store, "ingest", wraps=self.store.ingest) as ingest:
                response = client.post("/ingest?mode=upsret", json=[])

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"][0]["loc"], ["query", "mode"])
        ingest.assert_not_called()
        self.assertEqual(self.model.mock_calls, [])
        self.assertIs(self.store.current, published)

    def test_failed_upsert_returns_500_and_keeps_the_previous_snapshot(self) -> None:
        guide = {"doc_id": "D1", "title": "指南", "text": "ABC", "source": "guide.md"}
        updated = {**guide, "text": "XYZ"}

        with TestClient(self.app, raise_server_exceptions=False) as client:
            self.assertEqual(client.post("/ingest", json=[guide]).status_code, 200)
            published = self.store.current
            before = deepcopy(published)
            self.model.encode.reset_mock()
            self.model.encode.side_effect = ValueError("encoding failed")
            response = client.post("/ingest?mode=upsert", json=[updated])

        self.assertEqual(response.status_code, 500)
        self.model.encode.assert_called_once_with(
            "passage: 指南\nXYZ", normalize_embeddings=True
        )
        self.assertIs(self.store.current, published)
        self.assertEqual(published, before)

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
                    self.assertEqual(
                        chunk["document_version"],
                        compute_document_version(Document(**doc)),
                    )
                    self.assertAlmostEqual(hit["score"], score)
                if method == "keyword":
                    self.assertEqual(self.model.mock_calls, [])
        self.model.encode.assert_called_once_with(
            "query: 认证失败", normalize_embeddings=True
        )

    def test_upsert_keeps_omitted_documents_until_replacement(self) -> None:
        requests, cache, logs = self.documents
        original = {**requests, "text": "只读查询首次尝试失败后，最多再试两次。"}
        updated = {**requests, "text": "只读查询首次尝试失败后，最多再试一次。"}
        query = {
            "question": "只读查询失败后，最多尝试几次？",
            "method": "keyword",
            "k": 3,
        }
        initial = [original, cache, logs]
        after_update = [updated, cache, logs]
        previous_version = None
        cases = (
            ("/ingest", initial, initial, initial),
            ("/ingest?mode=upsert", [updated], after_update, [updated]),
            ("/ingest?mode=upsert", [updated], after_update, []),
            ("/ingest?mode=upsert", [], after_update, []),
            ("/ingest?mode=replace", [updated], [updated], []),
            ("/ingest", [], [], []),
        )
        for path, submitted, expected, encoded in cases:
            with self.subTest(
                path=path, submitted=len(submitted), encoded=len(encoded)
            ):
                self.model.encode.reset_mock()
                response = self.client.post(path, json=submitted)
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertNotEqual(result["version"], previous_version)
                self.assertEqual(result["document_count"], len(expected))
                self.assertEqual(result["chunk_count"], len(expected))
                self.assertEqual(
                    self.model.encode.call_args_list,
                    [
                        call(
                            f"passage: {doc['title']}\n{doc['text']}",
                            normalize_embeddings=True,
                        )
                        for doc in encoded
                    ],
                )
                retrieved = self.client.post("/retrieve", json=query)
                self.assertEqual(retrieved.status_code, 200)
                retrieval = retrieved.json()
                self.assertEqual(retrieval["version"], result["version"])
                chunks = [hit["chunk"] for hit in retrieval["hits"]]
                self.assertCountEqual(
                    [(c["doc_id"], c["text"]) for c in chunks],
                    [(doc["doc_id"], doc["text"]) for doc in expected],
                )
                previous_version = result["version"]

    def test_delete_before_first_ingest_returns_409(self) -> None:
        response = self.client.delete("/documents", params={"doc_id": "cache.md"})

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"detail": "请先摄取文档"})
        self.model.encode.assert_not_called()

    def test_delete_removes_the_document_from_subsequent_retrieval(self) -> None:
        requests, cache, logs = self.documents
        cache = {**cache, "doc_id": "docs/cache.md"}
        initial = self.client.post("/ingest", json=[requests, cache, logs])
        self.assertEqual(initial.status_code, 200)
        updated = {**requests, "text": "只读查询首次尝试失败后，最多再试一次。"}
        for _ in range(2):
            published = self.client.post("/ingest?mode=upsert", json=[updated])
            self.assertEqual(published.status_code, 200)

        query = {
            "question": "查询缓存多久过期，资料更新后还能复用吗？",
            "method": "keyword",
            "k": 3,
        }
        before = self.client.post("/retrieve", json=query)
        self.assertEqual(before.status_code, 200)
        self.assertEqual(before.json()["version"], published.json()["version"])
        hits = before.json()["hits"]
        self.assertIn(cache["doc_id"], [hit["chunk"]["doc_id"] for hit in hits])
        self.model.encode.reset_mock()

        response = self.client.delete("/documents", params={"doc_id": cache["doc_id"]})

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertNotEqual(result["version"], before.json()["version"])
        self.assertEqual(result["document_count"], 2)
        self.assertEqual(result["chunk_count"], 2)
        self.model.encode.assert_not_called()
        after = self.client.post("/retrieve", json=query)
        self.assertEqual(after.status_code, 200)
        self.assertEqual(after.json()["version"], result["version"])
        self.assertEqual(
            [hit["chunk"]["doc_id"] for hit in after.json()["hits"]],
            [updated["doc_id"]],
        )

    def test_repeated_delete_returns_404_and_preserves_retrieval(self) -> None:
        requests, cache, logs = self.documents
        cache = {**cache, "doc_id": "cache.md"}
        published = self.client.post("/ingest", json=[requests, cache, logs])
        self.assertEqual(published.status_code, 200)
        first = self.client.delete("/documents?doc_id=cache.md")
        self.assertEqual(first.status_code, 200)
        query = {"question": "认证失败", "method": "keyword", "k": 2}
        before = self.client.post("/retrieve", json=query)
        self.assertEqual(before.status_code, 200)
        self.assertEqual(before.json()["version"], first.json()["version"])
        self.assertTrue(before.json()["hits"])

        repeated = self.client.delete("/documents?doc_id=cache.md")

        self.assertEqual(repeated.status_code, 404)
        self.assertEqual(repeated.json(), {"detail": "未找到编号为 cache.md 的文档"})
        after = self.client.post("/retrieve", json=query)
        self.assertEqual(after.status_code, 200)
        self.assertEqual(after.json(), before.json())

    def test_only_changed_documents_get_new_versions_and_chunk_ids(self) -> None:
        requests, cache, _ = self.documents
        query = {"question": "查询", "method": "keyword", "k": 2}
        snapshots = []
        for text in ("只读查询最多再试两次。", "只读查询最多再试一次。"):
            documents = [{**requests, "text": text}, cache]
            published = self.client.post("/ingest", json=documents)
            self.assertEqual(published.status_code, 200)

            response = self.client.post("/retrieve", json=query)
            self.assertEqual(response.status_code, 200)
            result = response.json()
            self.assertEqual(result["version"], published.json()["version"])
            chunks = {hit["chunk"]["doc_id"]: hit["chunk"] for hit in result["hits"]}
            self.assertEqual(set(chunks), {"D1", "D2"})
            self.assertEqual(chunks["D1"]["text"], text)
            snapshots.append((result["version"], chunks))

        (first_version, before), (second_version, after) = snapshots
        self.assertNotEqual(first_version, second_version)
        for field in ("document_version", "chunk_id"):
            self.assertNotEqual(before["D1"][field], after["D1"][field])
            self.assertEqual(before["D2"][field], after["D2"][field])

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

    def _assert_answer_cites_document(
        self, query: dict[str, str | int], document: dict[str, str], answer_text: str
    ) -> None:
        self.generator.send.reset_mock()
        self.budgeter.check.reset_mock()
        self.generator.send.return_value = ModelResponse(
            text=json.dumps(
                {
                    "status": "answered",
                    "statements": [{"text": answer_text, "evidence_ids": ["E1"]}],
                }
            ),
            reason=ModelResponseEndReason.COMPLETED_NORMALLY,
            usage=None,
        )
        response = self.client.post("/answer", json=query)
        self.assertEqual(response.status_code, 200)
        self.generator.send.assert_called_once()
        (request,) = self.generator.send.call_args.args
        self.budgeter.check.assert_called_once_with(request)
        self.assertEqual(request.reserved_output_tokens, 256)
        self.assertEqual(
            json.loads(request.input[-1].content),
            {
                "question": query["question"],
                "evidence": [{"id": "E1", "text": document["text"]}],
            },
        )

        result = response.json()
        self.assertEqual(result["status"], "answered")
        (statement,) = result["statements"]
        self.assertEqual(statement["text"], answer_text)
        ((evidence_id, chunk),) = statement["citations"]
        self.assertEqual(evidence_id, "E1")
        for field in ("doc_id", "source", "text"):
            self.assertEqual(chunk[field], document[field])
        self.assertEqual(
            chunk["document_version"], compute_document_version(Document(**document))
        )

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
                query = {"question": question, "method": method, "k": 1}
                self._assert_answer_cites_document(query, doc, answer_text)
                if method == "keyword":
                    self.assertEqual(self.model.mock_calls, [])
        self.model.encode.assert_called_once_with(
            "query: 认证失败", normalize_embeddings=True
        )

    def test_keyword_answer_keeps_its_snapshot_during_upsert(self) -> None:
        self._check_answer_during_upsert("keyword")

    def test_vector_answer_keeps_its_snapshot_during_upsert(self) -> None:
        self._check_answer_during_upsert("vector")

    def _check_answer_during_upsert(self, method: str) -> None:
        requests, cache, logs = self.documents
        original = {**requests, "text": "只读查询首次尝试失败后，最多再试两次。"}
        updated = {**requests, "text": "只读查询首次尝试失败后，最多再试一次。"}
        query = {"question": "一次只读查询最多尝试几次？", "method": method, "k": 1}

        # 两版 D1 和问题的向量相同，D2、D3 与问题的相似度更低。
        self.model.encode.side_effect = [
            np.array([1.0, 0.0]),
            np.array([0.0, 1.0]),
            np.array([-1.0, 0.0]),
        ]
        initial = self.client.post("/ingest", json=[original, cache, logs])
        self.assertEqual(initial.status_code, 200)
        self.model.encode.side_effect = None
        initial_version = initial.json()["version"]

        def publish_after_retrieval(request: ModelRequest) -> None:
            # 此时已检索到旧版 D1，尚未把证据发给生成模型。
            self.generator.send.assert_not_called()
            self.assertEqual(
                json.loads(request.input[-1].content)["evidence"],
                [{"id": "E1", "text": original["text"]}],
            )
            published = self.client.post("/ingest?mode=upsert", json=[updated])
            self.assertEqual(published.status_code, 200)
            self.assertNotEqual(published.json()["version"], initial_version)

            # 在原请求继续之前，另一条查询已经能读到新版 D1。
            current = self.client.post("/retrieve", json=query)
            self.assertEqual(current.status_code, 200)
            self.assertEqual(current.json()["version"], published.json()["version"])
            (hit,) = current.json()["hits"]
            self.assertEqual(hit["chunk"]["doc_id"], updated["doc_id"])
            self.assertEqual(hit["chunk"]["text"], updated["text"])
            self.assertEqual(
                hit["chunk"]["document_version"],
                compute_document_version(Document(**updated)),
            )

        self.budgeter.check.side_effect = publish_after_retrieval
        self._assert_answer_cites_document(query, original, "最多尝试三次。")
        self.budgeter.check.side_effect = None
        self._assert_answer_cites_document(query, updated, "最多尝试两次。")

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
