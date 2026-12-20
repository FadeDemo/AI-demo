from dataclasses import dataclass

from sentence_transformers import SentenceTransformer

from rag_knowledge_base.chunking import Chunk, prepare_chunks
from rag_knowledge_base.document import Document
from rag_knowledge_base.embedding import encode_chunks


@dataclass
class PreparedCollection:
    version: str
    document_count: int
    chunks: list[Chunk]
    chunk_embeddings: dict[str, list[float]]


class DuplicateDocumentIdError(ValueError):
    pass


def prepare_collection(
    documents: list[Document],
    version: str,
    embedding_model: SentenceTransformer,
    *,
    chunk_size: int,
    overlap: int = 0,
    strategy: str = "fixed",
) -> PreparedCollection:
    doc_ids = [doc.doc_id for doc in documents]
    if len(set(doc_ids)) != len(doc_ids):
        raise DuplicateDocumentIdError("同一批文档中的 doc_id 不能重复")
    chunks = prepare_chunks(documents, version, chunk_size, overlap, strategy=strategy)
    chunk_embeddings = encode_chunks(embedding_model, chunks)
    return PreparedCollection(
        version=version,
        document_count=len(documents),
        chunks=chunks,
        chunk_embeddings=chunk_embeddings,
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
    ) -> PreparedCollection:
        prepared_collection = prepare_collection(
            documents,
            version,
            embedding_model,
            chunk_size=chunk_size,
            overlap=overlap,
            strategy=strategy,
        )
        self.current = prepared_collection
        return prepared_collection
