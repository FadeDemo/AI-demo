from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from llm_shared.budgeter import Budgeter
from llm_shared.client import ModelClient
from llm_shared.model import ModelResponse, ModelResponseEndReason
from llm_shared.structured_output.errors import ErrorCategory, StructuredOutputError
from llm_shared.structured_output.parser import parse_json
from llm_shared.structured_output.schema_validator import (
    load_schema_from_file,
    validate_schema,
)
from sentence_transformers import SentenceTransformer

from rag_knowledge_base.answer_request import build_answer_request
from rag_knowledge_base.chunking import Chunk
from rag_knowledge_base.evidence import select_evidence
from rag_knowledge_base.keyword_retrieval import search_chunk_keywords
from rag_knowledge_base.vector_retrieval import search_chunk_vectors


def generate_candidate_answer(
    question: str,
    evidence_map: dict[str, Chunk],
    reserved_output_tokens: int,
    client: ModelClient,
) -> ModelResponse | None:
    if not evidence_map:
        return None
    answer_request = build_answer_request(
        question, evidence_map, reserved_output_tokens
    )
    return client.send(answer_request)


def classify_candidate_response(
    response: ModelResponse,
) -> Literal["ready_to_parse", "generation_validation_failed", "model_call_failed"]:
    if response.reason == ModelResponseEndReason.COMPLETED_NORMALLY:
        return "ready_to_parse"
    elif response.reason == ModelResponseEndReason.REQUEST_INCOMPLETE:
        return "generation_validation_failed"
    else:
        return "model_call_failed"


def parse_candidate_answer(text: str) -> dict[str, object]:
    data = parse_json(text)
    schema = load_schema_from_file(
        Path(__file__).resolve().parents[0] / "schemas" / "answer.schema.json"
    )
    validate_schema(schema, data)
    return data


def validate_answer_rules(
    data: dict[str, object],
    allowed_evidence_ids: set[str],
) -> None:
    if data["status"] == "answered" and not data["statements"]:
        raise StructuredOutputError(
            ErrorCategory.BUSINESS_RULE_VALIDATION_ERROR, "statements"
        )
    if data["status"] == "insufficient_evidence" and data["statements"]:
        raise StructuredOutputError(
            ErrorCategory.BUSINESS_RULE_VALIDATION_ERROR, "statements"
        )
    for index, statement in enumerate(data["statements"]):
        if set(statement["evidence_ids"]) - allowed_evidence_ids:
            raise StructuredOutputError(
                ErrorCategory.BUSINESS_RULE_VALIDATION_ERROR,
                f"statements.{index}.evidence_ids",
            )


@dataclass
class CitedStatement:
    text: str
    citations: list[tuple[str, Chunk]]


def build_cited_statements(
    data: dict[str, object],
    evidence_map: dict[str, Chunk],
) -> list[CitedStatement]:
    cited_statements = []
    for statement in data["statements"]:
        cited_statements.append(
            CitedStatement(
                text=statement["text"],
                citations=[
                    (evidence_id, evidence_map[evidence_id])
                    for evidence_id in statement["evidence_ids"]
                ],
            )
        )
    return cited_statements


@dataclass
class AnswerResult:
    status: Literal[
        "answered",
        "insufficient_evidence",
        "generation_validation_failed",
        "model_call_failed",
    ]
    statements: list[CitedStatement]


def answer_from_evidence(
    question: str,
    evidence_map: dict[str, Chunk],
    reserved_output_tokens: int,
    client: ModelClient,
) -> AnswerResult:
    from llm_shared.adapter.openai_client import OpenAIClient

    timeout_errors: tuple[type[Exception], ...] = ()
    if isinstance(client, OpenAIClient):
        from openai import APITimeoutError

        timeout_errors = (APITimeoutError,)
    try:
        model_response = generate_candidate_answer(
            question, evidence_map, reserved_output_tokens, client
        )
    except timeout_errors:
        return AnswerResult(
            status="model_call_failed",
            statements=[],
        )
    if model_response is None:
        return AnswerResult(
            status="insufficient_evidence",
            statements=[],
        )
    status = classify_candidate_response(model_response)
    if status != "ready_to_parse":
        return AnswerResult(
            status=status,
            statements=[],
        )
    try:
        data = parse_candidate_answer(model_response.text)
        validate_answer_rules(data, set(evidence_map))
    except StructuredOutputError:
        return AnswerResult(
            status="generation_validation_failed",
            statements=[],
        )
    statements = build_cited_statements(data, evidence_map)
    return AnswerResult(
        status=data["status"],
        statements=statements,
    )


def answer_with_keywords(
    question: str,
    chunks: list[Chunk],
    k: int,
    reserved_output_tokens: int,
    budgeter: Budgeter,
    client: ModelClient,
) -> AnswerResult:
    evidences = search_chunk_keywords(chunks, question, k)
    evidence_map = select_evidence(
        question, [chunk for chunk, _ in evidences], reserved_output_tokens, budgeter
    )
    return answer_from_evidence(question, evidence_map, reserved_output_tokens, client)


def answer_with_vectors(
    question: str,
    chunks: list[Chunk],
    k: int,
    reserved_output_tokens: int,
    budgeter: Budgeter,
    client: ModelClient,
    *,
    embedding_model: SentenceTransformer,
    chunk_embeddings: dict[str, list[float]],
) -> AnswerResult:
    evidences = search_chunk_vectors(
        embedding_model, chunks, chunk_embeddings, question, k
    )
    evidence_map = select_evidence(
        question, [chunk for chunk, _ in evidences], reserved_output_tokens, budgeter
    )
    return answer_from_evidence(question, evidence_map, reserved_output_tokens, client)
