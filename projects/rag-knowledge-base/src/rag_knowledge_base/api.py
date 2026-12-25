import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException
from llm_shared.budgeter import Budgeter
from llm_shared.client import ModelClient
from pydantic import BaseModel, Field, StringConstraints
from sentence_transformers import SentenceTransformer

from rag_knowledge_base.answer import (
    AnswerResult,
    answer_with_keywords,
    answer_with_vectors,
)
from rag_knowledge_base.chunking import Chunk
from rag_knowledge_base.document import Document
from rag_knowledge_base.ingest import CollectionStore, DuplicateDocumentIdError
from rag_knowledge_base.keyword_retrieval import search_chunk_keywords
from rag_knowledge_base.vector_retrieval import search_chunk_vectors


@dataclass
class IngestResponse:
    version: str
    document_count: int
    chunk_count: int


class RetrievalRequest(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    method: Literal["keyword", "vector"]
    k: int = Field(ge=1, strict=True)


@dataclass
class RetrievalHit:
    chunk: Chunk
    score: int | float


@dataclass
class RetrievalResponse:
    version: str
    hits: list[RetrievalHit]


def to_answer_response(result: AnswerResult) -> AnswerResult:
    if (
        result.status == "model_call_failed"
        or result.status == "generation_validation_failed"
    ):
        raise HTTPException(status_code=502, detail=result.status)
    return result


def create_app(
    store: CollectionStore,
    embedding_model: SentenceTransformer,
    *,
    chunk_size: int,
    overlap: int = 0,
    strategy: str = "fixed",
    client: ModelClient,
    budgeter: Budgeter,
    reserved_output_tokens: int,
) -> FastAPI:
    app = FastAPI()

    @app.post("/ingest")
    def ingest(
        documents: list[Document],
        mode: Literal["replace", "upsert"] = "replace",
    ) -> IngestResponse:
        version = uuid.uuid4().hex
        try:
            prepared_collection = store.ingest(
                documents,
                version,
                embedding_model,
                chunk_size=chunk_size,
                overlap=overlap,
                strategy=strategy,
                mode=mode,
            )
        except DuplicateDocumentIdError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        return IngestResponse(
            version=prepared_collection.version,
            document_count=prepared_collection.document_count,
            chunk_count=len(prepared_collection.chunks),
        )

    @app.delete("/documents")
    def delete_document(doc_id: str) -> IngestResponse:
        collection = store.current
        if collection is None:
            raise HTTPException(status_code=409, detail="请先摄取文档")
        version = uuid.uuid4().hex
        try:
            prepared_collection = store.delete_document(
                doc_id, version, embedding_model
            )
        except KeyError as e:
            raise HTTPException(status_code=404, detail=e.args[0]) from e
        return IngestResponse(
            version=prepared_collection.version,
            document_count=prepared_collection.document_count,
            chunk_count=len(prepared_collection.chunks),
        )

    @app.post("/retrieve")
    def retrieve(request: RetrievalRequest) -> RetrievalResponse:
        collection = store.current
        if collection is None:
            raise HTTPException(status_code=409, detail="请先摄取文档")
        if request.method == "keyword":
            hits = search_chunk_keywords(collection.chunks, request.question, request.k)
        else:
            hits = search_chunk_vectors(
                embedding_model,
                collection.chunks,
                collection.chunk_embeddings,
                request.question,
                request.k,
            )
        return RetrievalResponse(
            version=collection.version,
            hits=[RetrievalHit(chunk=chunk, score=score) for (chunk, score) in hits],
        )

    @app.post("/answer")
    def answer(request: RetrievalRequest) -> AnswerResult:
        collection = store.current
        if collection is None:
            raise HTTPException(status_code=409, detail="请先摄取文档")
        if request.method == "keyword":
            result = answer_with_keywords(
                request.question,
                collection.chunks,
                request.k,
                reserved_output_tokens,
                budgeter,
                client,
            )
        else:
            result = answer_with_vectors(
                request.question,
                collection.chunks,
                request.k,
                reserved_output_tokens,
                budgeter,
                client,
                embedding_model=embedding_model,
                chunk_embeddings=collection.chunk_embeddings,
            )
        return to_answer_response(result)

    return app
