import uuid
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException
from sentence_transformers import SentenceTransformer

from rag_knowledge_base.document import Document
from rag_knowledge_base.ingest import CollectionStore, DuplicateDocumentIdError


@dataclass
class IngestResponse:
    version: str
    document_count: int
    chunk_count: int


def create_app(
    store: CollectionStore,
    embedding_model: SentenceTransformer,
    *,
    chunk_size: int,
    overlap: int,
) -> FastAPI:
    app = FastAPI()

    @app.post("/ingest")
    def ingest(documents: list[Document]) -> IngestResponse:
        version = uuid.uuid4().hex
        try:
            prepared_collection = store.ingest(
                documents,
                version,
                embedding_model,
                chunk_size=chunk_size,
                overlap=overlap,
            )
        except DuplicateDocumentIdError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        return IngestResponse(
            version=prepared_collection.version,
            document_count=prepared_collection.document_count,
            chunk_count=len(prepared_collection.chunks),
        )

    return app
