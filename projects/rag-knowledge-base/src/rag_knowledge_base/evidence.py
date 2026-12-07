import logging

from llm_shared.budgeter import Budgeter, BudgetRejectedError, BudgetRejectionReason

from rag_knowledge_base.answer_request import build_answer_request
from rag_knowledge_base.chunking import Chunk

logger = logging.getLogger(__name__)


def build_evidence_map(chunks: list[Chunk]) -> dict[str, Chunk]:
    return {f"E{i}": chunk for i, chunk in enumerate(chunks, start=1)}


def select_evidence(
    question: str,
    candidates: list[Chunk],
    reserved_output_tokens: int,
    budgeter: Budgeter,
) -> dict[str, Chunk]:
    selected_candidates = []
    for candidate in candidates:
        attempted_candidate = selected_candidates + [candidate]
        attempted_evidence_map = build_evidence_map(attempted_candidate)
        attempted_answer_request = build_answer_request(
            question, attempted_evidence_map, reserved_output_tokens
        )
        try:
            budgeter.check(attempted_answer_request)
        except BudgetRejectedError as e:
            if e.reason in (
                BudgetRejectionReason.MAX_INPUT_EXCEEDED,
                BudgetRejectionReason.CONTEXT_WINDOW_EXCEEDED,
            ):
                logger.info("跳过片段 %s，原因 %s", candidate.chunk_id, e.reason.value)
                continue
            raise
        selected_candidates.append(candidate)
        logger.info("入选片段 %s，预算检查通过", candidate.chunk_id)
    return build_evidence_map(selected_candidates)
