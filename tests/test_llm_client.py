import unittest
from unittest.mock import MagicMock, patch

from one_person_dnd.config import LLMConfig
from one_person_dnd.llm.client import (
    LLMClientError,
    OpenAICompatClient,
    create_llm_client,
    redact_llm_error_body,
)


class TestOpenAICompatClient(unittest.TestCase):
    def test_endpoint_appends_chat_completions(self) -> None:
        cfg = LLMConfig(base_url="http://localhost:8000/v1", api_key="", model="m")
        c = OpenAICompatClient(cfg)
        self.assertEqual(c._endpoint(), "http://localhost:8000/v1/chat/completions")

    def test_endpoint_does_not_double_append(self) -> None:
        cfg = LLMConfig(base_url="http://localhost:8000/v1/chat/completions", api_key="", model="m")
        c = OpenAICompatClient(cfg)
        self.assertEqual(c._endpoint(), "http://localhost:8000/v1/chat/completions")

    def test_exposes_request_timeout_for_generation_lease(self) -> None:
        cfg = LLMConfig(
            base_url="http://localhost:8000/v1",
            api_key="",
            model="m",
            timeout_seconds=450.0,
        )

        self.assertEqual(OpenAICompatClient(cfg).request_timeout_seconds, 450.0)

    def test_headers_without_api_key(self) -> None:
        cfg = LLMConfig(base_url="http://localhost:8000/v1", api_key="", model="m")
        c = OpenAICompatClient(cfg)
        headers = c._headers()
        self.assertNotIn("Authorization", headers)
        self.assertEqual(headers["Content-Type"], "application/json")

    def test_headers_with_api_key(self) -> None:
        cfg = LLMConfig(base_url="http://localhost:8000/v1", api_key="k", model="m")
        c = OpenAICompatClient(cfg)
        headers = c._headers()
        self.assertEqual(headers["Authorization"], "Bearer k")

    def test_deepseek_uses_openai_compatible_endpoint(self) -> None:
        cfg = LLMConfig(provider="deepseek", base_url="", api_key="k", model="")
        c = create_llm_client(cfg)
        self.assertIsInstance(c, OpenAICompatClient)
        self.assertEqual(c._endpoint(), "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(c._headers()["Authorization"], "Bearer k")

    def test_unexpected_response_does_not_echo_provider_payload(self) -> None:
        response = MagicMock()
        response.json.return_value = {"debug": {"Authorization": "Bearer private-example-key"}, "large": "x" * 10000}
        client = OpenAICompatClient(LLMConfig(base_url="http://example.test/v1", api_key="", model="m"))
        with patch("one_person_dnd.llm.client.httpx.Client") as transport:
            transport.return_value.__enter__.return_value.post.return_value = response
            with self.assertRaises(LLMClientError) as caught:
                client.chat([])
        self.assertIn("Unexpected LLM response shape", str(caught.exception))
        self.assertNotIn("private-example-key", str(caught.exception))
        self.assertLess(len(str(caught.exception)), 120)

    def test_semantic_judge_clones_only_official_known_deepseek_without_changing_profile(self) -> None:
        cfg = LLMConfig(provider="deepseek", base_url="https://api.deepseek.com/v1", api_key="test-key",
                        model="deepseek-chat", temperature=0.7, top_p=0.4, max_tokens=1600)
        original = OpenAICompatClient(cfg)
        judge = original.for_semantic_judge()
        self.assertIsNot(judge, original)
        self.assertEqual(judge.model_name, "deepseek-flash")
        self.assertEqual(judge._cfg.max_tokens, 16384)
        self.assertIsNone(judge._cfg.temperature)
        self.assertIsNone(judge._cfg.top_p)
        self.assertEqual(original._cfg, cfg)
        self.assertEqual(original.model_name, "deepseek-chat")
        self.assertEqual(original.transport_attempts, 0)
        for model in ("deepseek-flash", "deepseek-v4-pro"):
            native = OpenAICompatClient(LLMConfig(provider="deepseek", base_url=cfg.base_url, api_key="test-key",
                                                 model=model, max_tokens=32768))
            self.assertEqual(native.for_semantic_judge().model_name, model)
            self.assertEqual(native.for_semantic_judge()._cfg.max_tokens, 32768)

    def test_semantic_judge_does_not_override_router_custom_or_unrecognized_models(self) -> None:
        variants = [
            ("deepseek", "http://api.deepseek.com/v1", "deepseek-chat"),
            ("deepseek", "https://api.deepseek.com.evil.test/v1", "deepseek-chat"),
            ("deepseek", "https://api.deepseek.com@router.test/v1", "deepseek-chat"),
            ("deepseek", "https://user@api.deepseek.com/v1", "deepseek-chat"),
            ("deepseek", "https://api.deepseek.com:444/v1", "deepseek-chat"),
            ("deepseek", "https://api.deepseek.com/v1?route=custom", "deepseek-chat"),
            ("deepseek", "https://api.deepseek.com/v1#fragment", "deepseek-chat"),
            ("deepseek", "https://api.deepseek.com/router", "deepseek-chat"),
            ("deepseek", "https://router.test/v1", "deepseek-chat"),
            ("openai_compat", "https://api.deepseek.com/v1", "deepseek-chat"),
            ("deepseek", "https://api.deepseek.com/v1", "deepseek-future-model"),
            ("deepseek", "https://api.deepseek.com/v1", "custom-model"),
        ]
        for provider, endpoint, model in variants:
            with self.subTest(provider=provider, endpoint=endpoint, model=model):
                client = OpenAICompatClient(LLMConfig(provider=provider, base_url=endpoint, api_key="", model=model))
                self.assertIs(client.for_semantic_judge(), client)

    def test_judge_payload_has_explicit_thinking_without_retaining_reasoning_text(self) -> None:
        response = MagicMock()
        response.json.return_value = {"model": "deepseek-flash", "usage": {"prompt_tokens": 12, "completion_tokens": 20},
            "choices": [{"message": {"content": '{"decision":"pass"}', "reasoning_content": "private reasoning"}}]}
        client = OpenAICompatClient(LLMConfig(provider="deepseek", base_url="https://api.deepseek.com/v1",
                                  api_key="test-key", model="deepseek-reasoner")).for_semantic_judge()
        with patch("one_person_dnd.llm.client.httpx.Client") as transport:
            post = transport.return_value.__enter__.return_value.post
            post.return_value = response
            self.assertEqual(client.chat_bounded([], timeout_seconds=5), '{"decision":"pass"}')
            payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertEqual(payload["reasoning_effort"], "high")
        self.assertEqual(payload["max_tokens"], 16384)
        self.assertNotIn("temperature", payload)
        self.assertNotIn("top_p", payload)
        self.assertEqual(client.last_response_model, "deepseek-flash")
        self.assertEqual(client.last_usage, {"prompt_tokens": 12, "completion_tokens": 20})
        self.assertNotIn("private reasoning", repr({k: v for k, v in client.__dict__.items() if k != "_cfg"}))

    def test_legacy_chat_keeps_sampling_and_metadata_cannot_echo_secrets(self) -> None:
        response = MagicMock()
        response.json.return_value = {"model": "Bearer sk-private-example-secret", "choices": [{"message": {"content": "ok"}}]}
        cfg = LLMConfig(provider="deepseek", base_url="https://api.deepseek.com/v1", api_key="test-key",
                        model="deepseek-chat", temperature=0.5, top_p=0.8, max_tokens=1600)
        client = OpenAICompatClient(cfg)
        with patch("one_person_dnd.llm.client.httpx.Client") as transport:
            post = transport.return_value.__enter__.return_value.post
            post.return_value = response
            self.assertEqual(client.chat([]), "ok")
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["temperature"], 0.5)
            self.assertEqual(payload["top_p"], 0.8)
            self.assertEqual(payload["max_tokens"], 1600)
            self.assertNotIn("thinking", payload)
            self.assertNotIn("reasoning_effort", payload)
            self.assertIsNone(client.last_response_model)
            response.json.return_value["model"] = "deepseek-flash"
            client.chat_bounded([], timeout_seconds=5)
            self.assertEqual(client.last_response_model, "deepseek-flash")
            post.side_effect = TimeoutError("stopped")
            with self.assertRaises(LLMClientError):
                client.chat_bounded([], timeout_seconds=5)
            self.assertIsNone(client.last_response_model)
            self.assertEqual(client.last_usage, {})

    def test_observed_judge_clone_preserves_chapter_type_and_shared_call_counter(self) -> None:
        from scripts.playtest_chapter import ChapterClient

        client = ChapterClient(LLMConfig(provider="deepseek", base_url="https://api.deepseek.com/v1",
                                         api_key="test-key", model="deepseek-chat"))
        judge = client.for_semantic_judge()
        self.assertIsInstance(judge, ChapterClient)
        self.assertIs(judge.calls, client.calls)
        self.assertEqual(judge.model_name, "deepseek-flash")
        self.assertEqual(client.model_name, "deepseek-chat")
        with patch.object(judge.client, "chat_bounded", return_value="ok") as call:
            judge.client.last_usage = {"prompt_tokens": 3}
            judge.client.last_response_model = "deepseek-flash"
            self.assertEqual(judge.chat_bounded([], timeout_seconds=5), "ok")
            self.assertEqual(call.call_count, 1)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0]["usage"], {"prompt_tokens": 3})
        self.assertEqual(judge.last_response_model, "deepseek-flash")

    def test_finish_reason_is_safe_and_recorded_for_empty_or_null_content(self) -> None:
        response = MagicMock()
        data = {"model": "deepseek-flash", "usage": {"completion_tokens": 16384},
                "choices": [{"finish_reason": "length", "message": {"content": "", "reasoning_content": "private reasoning"}}]}
        response.json.return_value = data
        client = OpenAICompatClient(LLMConfig(base_url="https://api.deepseek.com/v1", api_key="test", model="m"))
        with patch("one_person_dnd.llm.client.httpx.Client") as transport:
            post = transport.return_value.__enter__.return_value.post
            post.return_value = response
            self.assertEqual(client.chat_bounded([], timeout_seconds=5), "")
            self.assertEqual(client.last_finish_reason, "length")
            data["choices"][0]["message"]["content"] = None
            with self.assertRaises(LLMClientError):
                client.chat_bounded([], timeout_seconds=5)
            self.assertEqual(client.last_finish_reason, "length")
            self.assertEqual(client.last_usage, {"completion_tokens": 16384})
            data["choices"][0]["message"]["content"] = "ok"
            for reason in ("Bearer sk-private-example-key", {"secret": "private"}, None):
                data["choices"][0]["finish_reason"] = reason
                client.chat_bounded([], timeout_seconds=5)
                self.assertIsNone(client.last_finish_reason)
            data["choices"][0]["finish_reason"] = "stop"
            client.chat_bounded([], timeout_seconds=5)
            self.assertEqual(client.last_finish_reason, "stop")
            post.side_effect = TimeoutError("stopped")
            with self.assertRaises(LLMClientError):
                client.chat_bounded([], timeout_seconds=5)
            self.assertIsNone(client.last_finish_reason)
        self.assertNotIn("private reasoning", repr({key: value for key, value in client.__dict__.items() if key != "_cfg"}))


class TestRedactLLMErrorBody(unittest.TestCase):
    def test_redacts_bearer_token(self) -> None:
        redacted = redact_llm_error_body("401 Unauthorized: Authorization: Bearer sk-secret123abc")
        self.assertNotIn("sk-secret123abc", redacted)
        self.assertIn("Bearer [REDACTED]", redacted)

    def test_redacts_standalone_api_key(self) -> None:
        redacted = redact_llm_error_body('{"error":"invalid key sk-ABCDEF0123456789"}')
        self.assertNotIn("sk-ABCDEF0123456789", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_truncates_long_body_with_marker(self) -> None:
        redacted = redact_llm_error_body("x" * 900, max_chars=500)
        self.assertLessEqual(len(redacted), 500 + len("…(truncated)"))
        self.assertTrue(redacted.endswith("…(truncated)"))

    def test_redaction_runs_before_truncation(self) -> None:
        # A secret straddling the cutoff must not be half-leaked: redaction first.
        body = ("a" * 495) + "Bearer sk-tail-secret-value"
        redacted = redact_llm_error_body(body, max_chars=500)
        self.assertNotIn("sk-tail-secret-value", redacted)

    def test_preserves_ordinary_error_text(self) -> None:
        body = '{"error":{"message":"model not found","type":"invalid_request_error"}}'
        self.assertEqual(redact_llm_error_body(body), body)

    def test_handles_empty_body(self) -> None:
        self.assertEqual(redact_llm_error_body(""), "")
