import os
import unittest
from io import StringIO
from unittest.mock import patch

from dotenv import load_dotenv
from fastapi.testclient import TestClient
from llm_shared.config import ModelClientConfig
from llm_shared.model_profiles import resolve_model_profile

from rag_knowledge_base.answer_request import build_answer_request
from rag_knowledge_base.api import create_app
from rag_knowledge_base.ingest import CollectionStore
from rag_knowledge_base.server import (
    create_budgeter,
    create_server_app,
    load_client_config,
)

REQUIRED_ENV = {
    "API_KEY": "test-key",
    "BASE_URL": "https://example.invalid",
    "MODEL": "test-model",
}


class LoadClientConfigTests(unittest.TestCase):
    def load_config(
        self, environment: dict[str, str], dotenv_text: str = ""
    ) -> ModelClientConfig:
        def load_test_dotenv(*, override: bool = False) -> bool:
            return load_dotenv(stream=StringIO(dotenv_text), override=override)

        with (
            patch.dict(os.environ, environment, clear=True),
            patch("rag_knowledge_base.server.load_dotenv", load_test_dotenv),
        ):
            return load_client_config()

    def test_maps_required_values_and_leaves_optional_settings_unset(self) -> None:
        config = self.load_config(REQUIRED_ENV)

        self.assertEqual(
            config,
            ModelClientConfig("test-key", "https://example.invalid", "test-model"),
        )

    def test_dotenv_supplies_timeout_and_preserves_zero_retries_from_env(self) -> None:
        config = self.load_config(
            {**REQUIRED_ENV, "SDK_MAX_RETRIES": "0"},
            "CONNECT_SECONDS=0.25\nSDK_MAX_RETRIES=3\n",
        )

        self.assertEqual(config.connect_timeout_seconds, 0.25)
        self.assertEqual(config.sdk_max_retries, 0)

    def test_rejects_missing_or_blank_required_values(self) -> None:
        for name in REQUIRED_ENV:
            for value in (None, "", " \t\n"):
                with self.subTest(name=name, value=value):
                    environment = REQUIRED_ENV.copy()
                    if value is None:
                        del environment[name]
                    else:
                        environment[name] = value
                    with self.assertRaisesRegex(ValueError, name):
                        self.load_config(environment)

    def test_rejects_invalid_optional_values(self) -> None:
        for name, value in (("CONNECT_SECONDS", "invalid"), ("SDK_MAX_RETRIES", "-1")):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, name):
                    self.load_config({**REQUIRED_ENV, name: value})


class CreateBudgeterTests(unittest.TestCase):
    def test_checks_answer_request_with_selected_profile_and_rag_margin(self) -> None:
        profile = resolve_model_profile("deepseek-flash")
        with patch(
            "llm_shared.budgeter_factory.create_token_counter"
        ) as create_counter:
            counter = create_counter.return_value
            counter.count_tokens.return_value = 3
            budgeter = create_budgeter("deepseek-flash")

        result = budgeter.check(build_answer_request("认证失败还要重试吗？", {}, 4096))

        create_counter.assert_called_once_with(profile)
        counter.count_tokens.assert_called_once()
        self.assertIn("认证失败还要重试吗？", counter.count_tokens.call_args.args[0])
        self.assertEqual(result.estimated_input_tokens, 3)
        self.assertEqual(result.safety_margin_tokens, 1_024)
        self.assertEqual(
            result.remaining_tokens,
            profile.limit.context_window_tokens - 3 - 4096 - 1_024,
        )

    def test_unknown_model_is_rejected_before_loading_tokenizer(self) -> None:
        with patch(
            "llm_shared.adapter.huggingface_tokenizer.load_huggingface_tokenizer"
        ) as load:
            with self.assertRaisesRegex(ValueError, "unknown"):
                create_budgeter("unknown")
            load.assert_not_called()


class CreateServerAppTests(unittest.TestCase):
    def test_builds_knowledge_base_routes_with_configured_models(self) -> None:
        config = ModelClientConfig("test-key", "https://example.invalid", "test-model")
        with (
            patch.dict(os.environ, clear=True),
            patch(
                "rag_knowledge_base.server.load_client_config", return_value=config
            ) as load_config,
            patch("rag_knowledge_base.server.load_embedding_model") as load_embedding,
            patch("llm_shared.adapter.openai_client.OpenAIClient") as client,
            patch("rag_knowledge_base.server.create_budgeter") as build_budgeter,
            patch(
                "rag_knowledge_base.server.create_app", wraps=create_app
            ) as build_app,
        ):
            app = create_server_app()

        load_config.assert_called_once_with()
        load_embedding.assert_called_once_with()
        client.assert_called_once_with(config)
        build_budgeter.assert_called_once_with(config.model)
        build_app.assert_called_once_with(
            CollectionStore(),
            load_embedding.return_value,
            chunk_size=128,
            overlap=0,
            strategy="fixed",
            client=client.return_value,
            budgeter=build_budgeter.return_value,
            reserved_output_tokens=4096,
        )
        paths = app.openapi()["paths"]
        self.assertEqual(
            {path: set(operations) for path, operations in paths.items()},
            {
                "/ingest": {"post"},
                "/documents": {"delete"},
                "/retrieve": {"post"},
                "/answer": {"post"},
            },
        )

    def test_retrieval_uses_chunk_strategy_from_dotenv_or_environment(self) -> None:
        def load_test_dotenv(*, override: bool = False) -> bool:
            return load_dotenv(
                stream=StringIO("RAG_CHUNK_STRATEGY=heading_and_paragraph\n"),
                override=override,
            )

        # 正文加上标题共 129 个字符，刚好超过服务的 128 字符上限。
        last_sentence = "认证失败立即停止。"
        body = "稍后重试。" * 23 + last_sentence
        text = "# 重试\n" + body
        doc = {"doc_id": "D1", "title": "重试", "source": "retry.md", "text": text}
        query = {"question": "认证失败", "method": "keyword", "k": 1}
        cases = (
            ({}, body),
            ({"RAG_CHUNK_STRATEGY": "fixed"}, text[:128]),
            ({"RAG_CHUNK_STRATEGY": "recursive"}, last_sentence),
        )
        for environment, expected in cases:
            with (
                self.subTest(environment=environment),
                patch.dict(os.environ, {**REQUIRED_ENV, **environment}, clear=True),
                patch("rag_knowledge_base.server.load_dotenv", load_test_dotenv),
                patch("rag_knowledge_base.server.load_embedding_model") as load_model,
                patch("llm_shared.adapter.openai_client.OpenAIClient"),
                patch("rag_knowledge_base.server.create_budgeter"),
            ):
                model = load_model.return_value
                model.max_seq_length = 512
                model.tokenizer.return_value = {"input_ids": [1, 2]}
                model.get_embedding_dimension.return_value = 2
                model.encode.return_value.tolist.return_value = [1.0, 0.0]

                with TestClient(create_server_app()) as client:
                    published = client.post("/ingest", json=[doc])
                    self.assertEqual(published.status_code, 200)
                    response = client.post("/retrieve", json=query)

                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result["version"], published.json()["version"])
                chunk = result["hits"][0]["chunk"]
                self.assertEqual(chunk["text"], expected)
                self.assertEqual(text[chunk["start"] : chunk["end"]], expected)

    def test_invalid_chunk_strategy_is_rejected_before_loading_models(self) -> None:
        for strategy in ("", "unknown"):
            with (
                self.subTest(strategy=strategy),
                patch.dict(
                    os.environ,
                    {**REQUIRED_ENV, "RAG_CHUNK_STRATEGY": strategy},
                    clear=True,
                ),
                patch("rag_knowledge_base.server.load_dotenv"),
                patch("rag_knowledge_base.server.load_embedding_model") as load_model,
                patch("llm_shared.adapter.openai_client.OpenAIClient") as client,
            ):
                with self.assertRaisesRegex(ValueError, "Invalid chunk strategy"):
                    create_server_app()
                load_model.assert_not_called()
                client.assert_not_called()
