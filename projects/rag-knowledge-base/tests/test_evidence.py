"""验证按预算选择证据和证据编号到片段的映射。"""

import json
import unittest
from unittest.mock import Mock, call

from llm_shared.budgeter import Budgeter, BudgetRejectedError, BudgetRejectionReason
from llm_shared.model import ModelLimits
from llm_shared.request_encoder import RequestEncoder
from llm_shared.token_counter import TokenCounter

from rag_knowledge_base.answer_request import build_answer_request
from rag_knowledge_base.chunking import prepare_chunks
from rag_knowledge_base.document import Document
from rag_knowledge_base.evidence import build_evidence_map, select_evidence


class EvidenceMapTests(unittest.TestCase):
    def test_preserves_selected_order_and_source(self) -> None:
        documents = [
            Document("D1", "重试", "最多三次。认证即停。", "docs/D1"),
            Document("D2", "日志", "保留类别。", "docs/D2"),
        ]
        chunks = prepare_chunks(documents, "v1", 5, 0)
        selected = [chunks[1], chunks[2], chunks[0]]

        evidence = build_evidence_map(selected)

        self.assertEqual(list(evidence), ["E1", "E2", "E3"])
        self.assertIs(evidence["E1"], chunks[1])
        self.assertIs(evidence["E2"], chunks[2])
        self.assertIs(evidence["E3"], chunks[0])
        self.assertEqual(evidence["E1"].doc_id, "D1")
        self.assertEqual(evidence["E1"].document_version, "v1")
        self.assertEqual(evidence["E1"].source, "docs/D1")
        self.assertEqual((evidence["E1"].start, evidence["E1"].end), (5, 10))
        self.assertEqual(evidence["E1"].text, "认证即停。")

    def test_empty_input_returns_empty_mapping(self) -> None:
        self.assertEqual(build_evidence_map([]), {})


class EvidenceSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        documents = [
            Document("D1", "重试", "甲" * 700, "docs/D1"),
            Document("D2", "认证", "乙" * 600, "docs/D2"),
            Document("D3", "等待", "丙" * 300, "docs/D3"),
        ]
        self.chunks = prepare_chunks(documents, "v1", chunk_size=1000, overlap=0)
        self.encoder = Mock(spec=RequestEncoder)
        self.encoder.encode_request.side_effect = lambda request: (
            request.input[1].content
        )
        counter = Mock(spec=TokenCounter)

        def count_input_tokens(payload: str) -> int:
            # 课程手算例：固定输入占 400，每个证据正文字符计一个 Token。
            return 400 + sum(
                len(item["text"]) for item in json.loads(payload)["evidence"]
            )

        counter.count_tokens.side_effect = count_input_tokens
        self.budgeter = Budgeter(
            token_counter=counter,
            model_limits=ModelLimits(context_window_tokens=2000),
            safety_margin_tokens=0,
            request_encoder=self.encoder,
        )

    def test_skips_oversized_middle_chunk_and_reuses_its_evidence_number(self) -> None:
        first, middle, last = self.chunks
        question = "最多重试几次？"
        with self.assertLogs("rag_knowledge_base.evidence", level="INFO") as logs:
            evidence = select_evidence(question, self.chunks, 400, self.budgeter)

        self.assertEqual(list(evidence.items()), [("E1", first), ("E2", last)])
        self.assertEqual(
            self.encoder.encode_request.call_args_list,
            [
                call(build_answer_request(question, trial, 400))
                for trial in (
                    {"E1": first},
                    {"E1": first, "E2": middle},
                    {"E1": first, "E2": last},
                )
            ],
        )
        messages = [record.getMessage() for record in logs.records]
        for chunk, message in zip(self.chunks, messages, strict=True):
            self.assertIn(chunk.chunk_id, message)
            self.assertNotIn(chunk.text, message)
        self.assertIn("预算检查通过", messages[0])
        self.assertIn(BudgetRejectionReason.CONTEXT_WINDOW_EXCEEDED.value, messages[1])
        self.assertIn("预算检查通过", messages[2])

    def test_returns_empty_mapping_when_all_trials_exceed_input_limit(self) -> None:
        self.budgeter.model_limits = ModelLimits(
            context_window_tokens=2000, max_input_tokens=500
        )
        with self.assertLogs("rag_knowledge_base.evidence", level="INFO") as logs:
            evidence = select_evidence("问题", self.chunks, 400, self.budgeter)

        self.assertEqual(evidence, {})
        for chunk, record in zip(self.chunks, logs.records, strict=True):
            self.assertIn(chunk.chunk_id, record.getMessage())
            self.assertIn(
                BudgetRejectionReason.MAX_INPUT_EXCEEDED.value, record.getMessage()
            )

    def test_propagates_invalid_output_reservation(self) -> None:
        self.budgeter.model_limits = ModelLimits(
            context_window_tokens=2000, max_output_tokens=400
        )
        for reserved, reason in (
            (-1, BudgetRejectionReason.NEGATIVE_LIMIT),
            (401, BudgetRejectionReason.MAX_OUTPUT_EXCEEDED),
        ):
            with self.subTest(reserved=reserved):
                with self.assertRaises(BudgetRejectedError) as caught:
                    select_evidence("问题", self.chunks, reserved, self.budgeter)
                self.assertEqual(caught.exception.reason, reason)
