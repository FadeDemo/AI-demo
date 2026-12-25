import json
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Literal

from sentence_transformers import SentenceTransformer

from rag_knowledge_base.chunking import Chunk, chunk_document
from rag_knowledge_base.document import Document
from rag_knowledge_base.embedding import encode_chunks


@dataclass(frozen=True)
class ChunkingConfig:
    chunk_size: int
    overlap: int
    strategy: str


@dataclass
class PreparedCollection:
    version: str
    documents_by_id: dict[str, Document]
    chunks: list[Chunk]
    chunk_embeddings: dict[str, list[float]]
    chunking_config: ChunkingConfig

    @property
    def document_count(self) -> int:
        return len(self.documents_by_id)


class DuplicateDocumentIdError(ValueError):
    pass


def compute_document_version(document: Document) -> str:
    return sha256(
        json.dumps(
            {
                "title": document.title,
                "text": document.text,
                "source": document.source,
            }
        ).encode()
    ).hexdigest()


def can_reuse_document(
    document: Document,
    current: PreparedCollection | None,
    chunking_config: ChunkingConfig,
) -> bool:
    if current is None:
        return False
    if current.chunking_config != chunking_config:
        return False
    old_document = current.documents_by_id.get(document.doc_id)
    if old_document is None:
        return False
    return compute_document_version(old_document) == compute_document_version(document)


def collect_reusable_chunks(
    documents_by_id: dict[str, Document],
    current: PreparedCollection | None,
    chunking_config: ChunkingConfig,
) -> dict[str, list[Chunk]]:
    if current is None:
        return {}
    reusable_chunks: dict[str, list[Chunk]] = {}
    for document in documents_by_id.values():
        if can_reuse_document(document, current, chunking_config):
            reusable_chunks[document.doc_id] = []
    for chunk in current.chunks:
        if chunk.doc_id in reusable_chunks:
            reusable_chunks[chunk.doc_id].append(chunk)
    return reusable_chunks


def build_documents_by_id(
    documents: list[Document],
    *,
    existing: dict[str, Document] | None = None,
) -> dict[str, Document]:
    doc_ids = [doc.doc_id for doc in documents]
    if len(set(doc_ids)) != len(doc_ids):
        raise DuplicateDocumentIdError("同一批文档中的 doc_id 不能重复")
    if existing is None:
        result = {}
    else:
        result = existing.copy()
    for document in documents:
        result[document.doc_id] = replace(document)
    return result


def prepare_collection(
    documents: list[Document],
    version: str,
    embedding_model: SentenceTransformer,
    *,
    chunk_size: int,
    overlap: int = 0,
    strategy: str = "fixed",
    current: PreparedCollection | None = None,
    mode: Literal["replace", "upsert"] = "replace",
) -> PreparedCollection:
    if mode not in ["replace", "upsert"]:
        raise ValueError("mode 必须是 replace 或 upsert")
    documents_by_id = build_documents_by_id(
        documents,
        existing=current.documents_by_id
        if mode != "replace" and current is not None
        else None,
    )
    chunking_config = ChunkingConfig(
        chunk_size=chunk_size,
        overlap=overlap,
        strategy=strategy,
    )
    reusable_chunks = collect_reusable_chunks(documents_by_id, current, chunking_config)
    chunks: list[Chunk] = []
    chunks_to_encode: list[Chunk] = []
    chunk_embeddings: dict[str, list[float]] = {}
    for document in documents_by_id.values():
        if document.doc_id in reusable_chunks:
            chunks.extend(reusable_chunks[document.doc_id])
            for chunk in reusable_chunks[document.doc_id]:
                chunk_embeddings[chunk.chunk_id] = current.chunk_embeddings[
                    chunk.chunk_id
                ]
        else:
            changed_chunks = chunk_document(
                document,
                compute_document_version(document),
                chunk_size,
                overlap,
                strategy=strategy,
            )
            chunks.extend(changed_chunks)
            chunks_to_encode.extend(changed_chunks)

    chunk_embeddings.update(encode_chunks(embedding_model, chunks_to_encode))
    return PreparedCollection(
        version=version,
        documents_by_id=documents_by_id,
        chunks=chunks,
        chunk_embeddings=chunk_embeddings,
        chunking_config=chunking_config,
    )


@dataclass
class CollectionStore:
    current: PreparedCollection | None = None

    def ingest(
        self,
        documents: list[Document],
        version: str,
        embedding_model: SentenceTransformer,
        *,
        chunk_size: int,
        overlap: int = 0,
        strategy: str = "fixed",
        mode: Literal["replace", "upsert"] = "replace",
    ) -> PreparedCollection:
        prepared_collection = prepare_collection(
            documents,
            version,
            embedding_model,
            chunk_size=chunk_size,
            overlap=overlap,
            strategy=strategy,
            current=self.current,
            mode=mode,
        )
        self.current = prepared_collection
        return prepared_collection

    def delete_document(
        self,
        doc_id: str,
        version: str,
        embedding_model: SentenceTransformer,
    ) -> PreparedCollection:
        if self.current is None:
            raise ValueError("请先摄取文档")
        if doc_id not in self.current.documents_by_id:
            raise KeyError(f"未找到编号为 {doc_id} 的文档")
        needed_documents = [
            document
            for document in self.current.documents_by_id.values()
            if document.doc_id != doc_id
        ]
        return self.ingest(
            needed_documents,
            version,
            embedding_model,
            chunk_size=self.current.chunking_config.chunk_size,
            overlap=self.current.chunking_config.overlap,
            strategy=self.current.chunking_config.strategy,
            mode="replace",
        )
