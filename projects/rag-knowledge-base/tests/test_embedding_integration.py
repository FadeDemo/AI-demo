"""显式启用后，用固定版本的真实模型验收两侧编码。"""

import json
import os
import platform
import unittest
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rag_knowledge_base import embedding
from rag_knowledge_base.document_loader import load_document, load_documents

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCUMENT_IDS = ("超时.md", "日志.md", "预算.md")
QUERIES = (
    "请求一直没有返回怎么办？",
    "怎样记录请求耗时？",
    "发送前怎样检查上下文长度？",
)


@unittest.skipUnless(
    os.environ.get("RAG_RUN_REAL_EMBEDDING_TESTS") == "1",
    "Set RAG_RUN_REAL_EMBEDDING_TESTS=1 to run the real-model integration test",
)
class RealEmbeddingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.object(
            embedding, "SentenceTransformer", wraps=embedding.SentenceTransformer
        ) as constructor:
            cls.model = embedding.load_embedding_model()
        cls.model_id = constructor.call_args.args[0]
        cls.revision = constructor.call_args.kwargs["revision"]

    def test_encodes_fixed_inputs_then_prepares_full_corpus(self) -> None:
        corpus_root = PROJECT_ROOT / "data" / "docs"
        documents = []
        for doc_id in DOCUMENT_IDS:
            document = load_document(corpus_root / doc_id, corpus_root)
            self.assertIsNotNone(document, f"Fixture document is empty: {doc_id}")
            documents.append(document)

        document_embeddings = embedding.encode_documents(self.model, documents)
        self.assertEqual(set(document_embeddings), set(DOCUMENT_IDS))
        dimension = self.model.get_embedding_dimension()
        self.assertEqual(dimension, 384)

        encoded_inputs = [
            ("document", doc_id, document_embeddings[doc_id]) for doc_id in DOCUMENT_IDS
        ]
        for query in QUERIES:
            encoded_inputs.append(
                ("query", query, embedding.encode_query(self.model, query))
            )

        results = []
        for kind, label, vector in encoded_inputs:
            self.assertEqual(len(vector), dimension, msg=label)
            norm = float(np.linalg.norm(vector))
            self.assertAlmostEqual(norm, 1.0, delta=1e-5, msg=label)
            results.append(
                {
                    "kind": kind,
                    "input": label,
                    "dimension": len(vector),
                    "norm": norm,
                }
            )

        all_documents = load_documents(corpus_root)
        all_embeddings = embedding.encode_documents(self.model, all_documents)
        self.assertEqual(len(all_embeddings), len(all_documents))
        self.assertEqual(set(all_embeddings), {doc.doc_id for doc in all_documents})
        for doc_id, vector in all_embeddings.items():
            self.assertEqual(len(vector), dimension, msg=doc_id)

        report = {
            "model": self.model_id,
            "revision": self.revision,
            "device": str(self.model.device),
            "dimension": dimension,
            "max_seq_length": self.model.max_seq_length,
            "query_prefix": "query: ",
            "document_input": "passage: {title}\n{text}",
            "normalize_embeddings": True,
            "python": platform.python_version(),
            "packages": {
                package: version(package)
                for package in (
                    "sentence-transformers",
                    "transformers",
                    "torch",
                    "numpy",
                )
            },
            "results": results,
            "full_corpus": {
                "documents": len(all_documents),
                "embeddings": len(all_embeddings),
                "dimension": dimension,
            },
        }
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    unittest.main()
