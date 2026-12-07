from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Iterable, Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx

from one_person_dnd.config import LLMConfig
from one_person_dnd.llm.providers import apply_provider_defaults, transport_provider

# Upstream LLM error bodies are echoed back into the UI (Jinja auto-escapes them,
# so this is not an XSS concern, but the raw body can be arbitrarily large and
# some gateways reflect request headers -- including Authorization -- back in
# error text). Redact obvious secret-shaped substrings and cap the length before
# the body ever reaches an LLMClientError message.
_ERROR_BODY_MAX_CHARS = 500
_ERROR_BODY_TRUNCATED_SUFFIX = "…(truncated)"
_BEARER_TOKEN_RE = re.compile(r"(?i)\bBearer\s+\S+")
_API_KEY_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}\b")
_MODEL_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}\Z")
_FINISH_REASONS = {"stop", "length", "content_filter", "tool_calls", "insufficient_system_resource", "aborted"}


def _model_metadata(value: object) -> str | None:
    if not isinstance(value, str) or not _MODEL_NAME_RE.fullmatch(value) or _API_KEY_TOKEN_RE.search(value):
        return None
    return value


def _finish_metadata(value: object) -> str | None:
    return value if isinstance(value, str) and value in _FINISH_REASONS else None


def redact_llm_error_body(body: str, *, max_chars: int = _ERROR_BODY_MAX_CHARS) -> str:
    """
    Redact obvious secret-shaped substrings (Bearer tokens, sk-... API keys) from
    an upstream LLM error body, then cap it to max_chars. Redaction runs before
    truncation so a secret straddling the cutoff can't be half-leaked.
    """
    text = body or ""
    text = _BEARER_TOKEN_RE.sub("Bearer [REDACTED]", text)
    text = _API_KEY_TOKEN_RE.sub("[REDACTED]", text)
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + _ERROR_BODY_TRUNCATED_SUFFIX
    return text


@dataclass(frozen=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant"
    content: str


class LLMClientError(RuntimeError):
    pass


@runtime_checkable
class LLMClient(Protocol):
    @property
    def request_timeout_seconds(self) -> float: ...

    @property
    def model_name(self) -> str | None: ...

    def chat(self, messages: list[ChatMessage]) -> str: ...

    def chat_bounded(self, messages: list[ChatMessage], *, timeout_seconds: float) -> str: ...

    def chat_stream_sse(self, messages: list[ChatMessage]) -> Iterable[str]: ...

    def for_semantic_judge(self) -> LLMClient: ...


class OpenAICompatClient:
    def __init__(self, cfg: LLMConfig, *, _thinking: bool = False) -> None:
        self._cfg = apply_provider_defaults(cfg)
        self._thinking = _thinking
        self.last_usage: dict[str, int] = {}
        self.last_response_model: str | None = None
        self.last_finish_reason: str | None = None
        self.transport_attempts = 0

    @property
    def model_name(self) -> str | None:
        return _model_metadata(self._cfg.model)

    def for_semantic_judge(self) -> OpenAICompatClient:
        """Opt in only the official DeepSeek preset; never reroute custom profiles."""
        try:
            endpoint = urlsplit(self._cfg.base_url)
            official = (endpoint.scheme == "https" and endpoint.hostname == "api.deepseek.com"
                        and endpoint.port in (None, 443) and not endpoint.username and not endpoint.password
                        and not endpoint.query and not endpoint.fragment
                        and endpoint.path.rstrip("/") in ("", "/v1", "/chat/completions", "/v1/chat/completions"))
        except ValueError:
            official = False
        supported = {"deepseek-chat", "deepseek-reasoner", "deepseek-flash", "deepseek-v4-pro"}
        if self._cfg.provider != "deepseek" or not official or self._cfg.model not in supported:
            return self
        model = "deepseek-flash" if self._cfg.model in {"deepseek-chat", "deepseek-reasoner"} else self._cfg.model
        cfg = replace(self._cfg, model=model, max_tokens=max(16384, self._cfg.max_tokens or 0),
                      temperature=None, top_p=None)
        return OpenAICompatClient(cfg, _thinking=True)

    @property
    def request_timeout_seconds(self) -> float:
        """Maximum configured read wait used to size the generation lease."""
        return float(self._cfg.timeout_seconds)

    def _endpoint(self) -> str:
        """
        Accept either:
        - base_url = http://host:port/v1            (preferred)
        - base_url = http://host:port/v1/chat/completions (tolerated)
        """
        base = self._cfg.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        api_key = (self._cfg.api_key or "").strip()
        # For local/self-hosted OpenAI-compatible servers, api_key can be empty.
        # Avoid sending an invalid header value like "Bearer ".
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def chat(self, messages: list[ChatMessage]) -> str:
        return self._chat(messages, timeout_seconds=self._cfg.timeout_seconds, retries=1)

    def chat_bounded(self, messages: list[ChatMessage], *, timeout_seconds: float) -> str:
        """One transport attempt; the reviewed-turn scheduler owns retry budgets."""
        return self._chat(messages, timeout_seconds=min(timeout_seconds, self.request_timeout_seconds), retries=0)

    def _payload(self, messages: list[ChatMessage], *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._cfg.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": stream,
        }
        if self._cfg.temperature is not None:
            payload["temperature"] = self._cfg.temperature
        if self._cfg.top_p is not None:
            payload["top_p"] = self._cfg.top_p
        if self._cfg.max_tokens is not None:
            payload["max_tokens"] = self._cfg.max_tokens
        if self._thinking:
            payload["thinking"] = {"type": "enabled"}
            payload["reasoning_effort"] = "high"
        return payload

    def _chat(self, messages: list[ChatMessage], *, timeout_seconds: float, retries: int) -> str:
        """Non-streaming call to OpenAI-compatible /chat/completions."""
        payload = self._payload(messages, stream=False)

        # Make read timeout configurable (models may take >60s).
        # Use small connect/write timeouts to fail fast on networking issues.
        self.last_usage = {}
        self.last_response_model = None
        self.last_finish_reason = None
        timeout = httpx.Timeout(connect=min(10.0, timeout_seconds), read=timeout_seconds,
                                write=min(10.0, timeout_seconds), pool=min(10.0, timeout_seconds))

        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                self.transport_attempts += 1
                with httpx.Client(timeout=timeout) as client:
                    resp = client.post(self._endpoint(), headers=self._headers(), json=payload)
                    resp.raise_for_status()
                    data = resp.json()
                last_exc = None
                break
            except httpx.HTTPStatusError as e:
                body = ""
                try:
                    body = e.response.text
                except Exception:
                    pass
                raise LLMClientError(f"LLM HTTP error: {e} body={redact_llm_error_body(body)}") from e
            except (httpx.ReadTimeout, httpx.ConnectError) as e:
                last_exc = e
                if attempt < retries:
                    continue
                raise LLMClientError(f"LLM request failed: {e}") from e
            except Exception as e:
                raise LLMClientError(f"LLM request failed: {e}") from e

        if last_exc is not None:
            raise LLMClientError(f"LLM request failed: {last_exc}") from last_exc

        try:
            choice = data["choices"][0]
            self.last_finish_reason = _finish_metadata(choice.get("finish_reason"))
            self.last_response_model = _model_metadata(data.get("model"))
            usage = data.get("usage") or {}
            if isinstance(usage, dict):
                self.last_usage = {key: value for key, value in usage.items()
                                   if key in {"prompt_tokens", "completion_tokens", "total_tokens"} and type(value) is int}
            content = choice["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("response content is not text")
            return content
        except Exception as e:
            raise LLMClientError("Unexpected LLM response shape: expected choices[0].message.content text") from e

    def chat_stream_sse(self, messages: list[ChatMessage]) -> Iterable[str]:
        """
        Streaming via server-sent events (best-effort). Yields text deltas.

        Note: OpenAI-compatible providers differ slightly; we parse the common shape:
        - data: {"choices":[{"delta":{"content":"..."}}]}
        """
        payload = self._payload(messages, stream=True)
        self.last_usage = {}
        self.last_response_model = None
        self.last_finish_reason = None

        # Many OpenAI-compatible servers don't reliably send "data: [DONE]" or close the connection.
        # We therefore treat "no bytes for N seconds" as end-of-stream *if we've already received tokens*.
        # Treat "no bytes for N seconds" as end-of-stream (only after we've received some tokens).
        # Use a relatively generous threshold to avoid prematurely ending streams where the model
        # pauses (thinking) between chunks.
        stream_inactivity_timeout_s = max(90.0, float(self._cfg.timeout_seconds or 0))
        timeout = httpx.Timeout(connect=10.0, read=stream_inactivity_timeout_s, write=10.0, pool=10.0)

        got_any = False
        try:
            with httpx.Client(timeout=timeout) as client:
                with client.stream("POST", self._endpoint(), headers=self._headers(), json=payload) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if not line:
                            continue
                        if not line.startswith("data:"):
                            continue
                        data_str = line[len("data:") :].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            data = httpx.Response(200, content=data_str).json()
                        except Exception:
                            continue
                        try:
                            delta = data["choices"][0].get("delta") or {}
                            finish = _finish_metadata(data["choices"][0].get("finish_reason"))
                            if finish:
                                self.last_finish_reason = finish
                            model = _model_metadata(data.get("model"))
                            if model:
                                self.last_response_model = model
                            content = delta.get("content")
                            if content:
                                got_any = True
                                yield content
                        except Exception:
                            continue
        except httpx.ReadTimeout as e:
            # If the model/provider paused too long or never closed the stream:
            # - If we already got tokens, finalize upstream with what we have.
            # - If we got nothing, treat as a real error.
            if got_any:
                return
            raise LLMClientError(f"LLM stream timed out before any data: {e}") from e
        except httpx.HTTPStatusError as e:
            body = ""
            try:
                body = e.response.text
            except Exception:
                pass
            raise LLMClientError(f"LLM HTTP error: {e} body={redact_llm_error_body(body)}") from e
        except Exception as e:
            raise LLMClientError(f"LLM request failed: {e}") from e


def create_llm_client(cfg: LLMConfig) -> OpenAICompatClient:
    """
    Factory for selecting LLM provider implementation.

    Current: OpenAI-compatible transports, including provider presets such as DeepSeek.
    Future: add OllamaClient etc. and branch by cfg.provider.
    """
    effective = apply_provider_defaults(cfg)
    provider = transport_provider(effective.provider).strip().lower()
    if provider in ("openai_compat", "openai-compatible", "openai"):
        return OpenAICompatClient(effective)

    raise LLMClientError(
        f"Unsupported LLM provider: {cfg.provider}. "
        "Current supported: openai_compat, deepseek. "
        "Future providers (e.g. ollama) can be added via adapters."
    )
