import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from llm_shared.budgeter import Budgeter
from sentence_transformers import SentenceTransformer

from rag_knowledge_base.chunking import Chunk
from rag_knowledge_base.document import Document
from rag_knowledge_base.evidence import select_evidence
from rag_knowledge_base.ingest import (
    ChunkingConfig,
    PreparedCollection,
    compute_document_version,
    prepare_collection,
)
from rag_knowledge_base.vector_retrieval import search_chunk_vectors


@dataclass
class EvidenceUnit:
    doc_id: str
    document_version: str
    start: int
    end: int


@dataclass
class AnnotatedQuery:
    query_id: str
    text: str
    evidence_units: list[EvidenceUnit]


def load_chunking_annotations(
    annotations_path: Path,
) -> list[AnnotatedQuery]:
    if not annotations_path.exists():
        raise FileNotFoundError(f"Annotations file not found: {annotations_path}")
    if annotations_path.is_dir():
        raise ValueError(f"Annotations path is a directory: {annotations_path}")
    if annotations_path.suffix.lower() != ".json":
        raise ValueError(f"Annotations file must be a JSON file: {annotations_path}")
    with open(annotations_path, "r", encoding="utf-8") as f:
        data = json.load(f)
        counter = Counter()
        results = []
        for query in data:
            if query.get("query_id", None) is None:
                raise ValueError(f"Query ID is required for query: {query}")
            counter[query["query_id"]] += 1
            if counter[query["query_id"]] > 1:
                raise ValueError(f"Duplicate query ID: {query['query_id']}")
            if query.get("text", None) is None:
                raise ValueError(f"Text is required for query: {query['query_id']}")
            if query.get("evidence_units", None) is None:
                raise ValueError(
                    f"Evidence units are required for query: {query['query_id']}"
                )
            evidence_units = []
            for unit in query["evidence_units"]:
                if unit.get("doc_id", None) is None:
                    raise ValueError(f"Doc ID is required for evidence unit: {unit}")
                if unit.get("document_version", None) is None:
                    raise ValueError(
                        f"Document version is required for evidence unit: {unit}"
                    )
                if unit.get("start", None) is None or unit.get("end", None) is None:
                    raise ValueError(
                        f"Start and end are both required for evidence unit: {unit}"
                    )
                evidence_units.append(EvidenceUnit(**unit))
            results.append(
                AnnotatedQuery(
                    query_id=query["query_id"],
                    text=query["text"],
                    evidence_units=evidence_units,
                )
            )
        return results


def get_evidence_text(
    unit: EvidenceUnit,
    documents_by_id: dict[str, Document],
) -> str:
    if unit.doc_id not in documents_by_id:
        raise ValueError(f"Document not found: {unit.doc_id}")
    if unit.document_version != compute_document_version(documents_by_id[unit.doc_id]):
        raise ValueError("Document version mismatch")
    if type(unit.start) is not int or type(unit.end) is not int:
        raise TypeError("Start and end must be integers")
    if unit.start < 0 or unit.end > len(documents_by_id[unit.doc_id].text):
        raise ValueError("Start and end must be within the document text length")
    if unit.start >= unit.end:
        raise ValueError("Start must be less than end")
    return documents_by_id[unit.doc_id].text[unit.start : unit.end]


def is_evidence_unit_covered(
    unit: EvidenceUnit,
    chunks: list[Chunk],
) -> bool:
    chunk_list: list[Chunk] = []
    for chunk in chunks:
        if (
            chunk.doc_id == unit.doc_id
            and chunk.document_version == unit.document_version
        ):
            chunk_list.append(chunk)
    chunk_list = sorted(chunk_list, key=lambda x: x.start)
    covered_end = unit.start
    for chunk in chunk_list:
        if chunk.end <= covered_end:
            continue
        if chunk.start > covered_end:
            return False
        covered_end = chunk.end
        if covered_end >= unit.end:
            return True
    return False


def calculate_evidence_coverage(
    query: AnnotatedQuery,
    chunks: list[Chunk],
) -> float | None:
    if not query.evidence_units:
        return None
    cnt = 0
    for unit in query.evidence_units:
        if is_evidence_unit_covered(unit, chunks):
            cnt += 1
    return cnt / len(query.evidence_units)


@dataclass
class ChunkingQueryEvaluation:
    query: AnnotatedQuery
    search_results: list[tuple[Chunk, float]]
    evidence_map: dict[str, Chunk]
    retrieval_coverage: float | None
    selected_coverage: float | None
    elapsed_seconds: float


def evaluate_chunking_query(
    query: AnnotatedQuery,
    collection: PreparedCollection,
    model: SentenceTransformer,
    *,
    k: int,
    reserved_output_tokens: int,
    budgeter: Budgeter,
) -> ChunkingQueryEvaluation:
    start = time.perf_counter()
    search_results = search_chunk_vectors(
        model, collection.chunks, collection.chunk_embeddings, query.text, k
    )
    end = time.perf_counter()
    searched_chunks = [chunk for chunk, _ in search_results]
    evidence_coverage = calculate_evidence_coverage(query, searched_chunks)
    evidence_map = select_evidence(
        query.text, searched_chunks, reserved_output_tokens, budgeter
    )
    selected_evidence_coverage = calculate_evidence_coverage(
        query, [chunk for chunk in evidence_map.values()]
    )
    return ChunkingQueryEvaluation(
        query=query,
        search_results=search_results,
        evidence_map=evidence_map,
        retrieval_coverage=evidence_coverage,
        selected_coverage=selected_evidence_coverage,
        elapsed_seconds=end - start,
    )


def evaluate_chunking_queries(
    queries: list[AnnotatedQuery],
    collection: PreparedCollection,
    model: SentenceTransformer,
    *,
    k: int,
    reserved_output_tokens: int,
    budgeter: Budgeter,
) -> list[ChunkingQueryEvaluation]:
    results = []
    for query in queries:
        results.append(
            evaluate_chunking_query(
                query,
                collection,
                model,
                k=k,
                reserved_output_tokens=reserved_output_tokens,
                budgeter=budgeter,
            )
        )
    return results


def prepare_collection_for_evaluation(
    documents: list[Document],
    version: str,
    model: SentenceTransformer,
    *,
    chunk_size: int,
    strategy: str,
) -> tuple[PreparedCollection, float]:
    start = time.perf_counter()
    prepared_collection = prepare_collection(
        documents, version, model, chunk_size=chunk_size, strategy=strategy
    )
    end = time.perf_counter()
    return prepared_collection, end - start


@dataclass
class ChunkingStrategyEvaluation:
    chunking_config: ChunkingConfig
    chunk_count: int
    preparation_seconds: float
    query_results: list[ChunkingQueryEvaluation]


def evaluate_chunking_strategy(
    documents: list[Document],
    queries: list[AnnotatedQuery],
    version: str,
    model: SentenceTransformer,
    *,
    chunk_size: int,
    strategy: str,
    k: int,
    reserved_output_tokens: int,
    budgeter: Budgeter,
) -> ChunkingStrategyEvaluation:
    prepared_collection, preparation_seconds = prepare_collection_for_evaluation(
        documents, version, model, chunk_size=chunk_size, strategy=strategy
    )
    query_results = evaluate_chunking_queries(
        queries,
        prepared_collection,
        model,
        k=k,
        reserved_output_tokens=reserved_output_tokens,
        budgeter=budgeter,
    )
    return ChunkingStrategyEvaluation(
        chunking_config=prepared_collection.chunking_config,
        chunk_count=len(prepared_collection.chunks),
        preparation_seconds=preparation_seconds,
        query_results=query_results,
    )
