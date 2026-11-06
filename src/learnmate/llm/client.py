"""The single gateway for every LLM call in LearnMate (LiteLLM + OpenRouter).

* Timeouts, rate limits and provider outages are retried with backoff, then
  reported as a structured failure; they never raise into the caller.
* JSON responses are parsed and validated; one repair attempt is made.
* The API key never appears in results, errors or logs.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .config import LLMSettings

logger = logging.getLogger("learnmate.llm")

RETRYABLE = {"timeout", "rate_limit", "unavailable"}
_ERROR_KINDS = {
    "Timeout": "timeout", "APITimeoutError": "timeout", "TimeoutError": "timeout",
    "RateLimitError": "rate_limit",
    "APIConnectionError": "unavailable", "ServiceUnavailableError": "unavailable",
    "InternalServerError": "unavailable",
    "AuthenticationError": "auth", "PermissionDeniedError": "auth",
    "BadRequestError": "bad_request", "ContextWindowExceededError": "bad_request",
    "NotFoundError": "bad_request",
}


@dataclass(frozen=True)
class LLMResult:
    ok: bool
    text: str = ""
    data: dict | None = None
    error_kind: str | None = None      # timeout / rate_limit / unavailable / auth / bad_request / invalid_response / disabled / error
    error: str | None = None
    attempts: int = 0
    latency_s: float = 0.0
    usage: dict = field(default_factory=dict)


def _classify(exc: Exception) -> str:
    for cls in type(exc).__mro__:
        if cls.__name__ in _ERROR_KINDS:
            return _ERROR_KINDS[cls.__name__]
    return "error"


def extract_json(text: str) -> dict | None:
    """Parse a JSON object from model text, tolerating code fences and surrounding prose."""
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    for candidate in (cleaned, cleaned[cleaned.find("{"): cleaned.rfind("}") + 1] if "{" in cleaned else ""):
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _default_completion(**kwargs: Any) -> Any:
    import litellm  # imported lazily so tests and offline mode never need the network stack

    return litellm.completion(**kwargs)


class LLMClient:
    def __init__(self, settings: LLMSettings | None = None,
                 completion_fn: Callable[..., Any] | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.settings = settings or LLMSettings.from_env()
        self._completion = completion_fn or _default_completion
        self._sleep = sleep
        #: Optional callable receiving one usage record per LLM call (no message content). See llm.usage.
        self.usage_sink: Callable[[dict], None] | None = None

    @property
    def available(self) -> bool:
        return self.settings.enabled

    def _sanitise(self, message: str) -> str:
        key = self.settings.api_key
        return message.replace(key, "***") if key else message

    def chat(self, messages: Sequence[dict], *, json_mode: bool = False,
             temperature: float | None = None, purpose: str = "general") -> LLMResult:
        result = self._chat(messages, json_mode=json_mode, temperature=temperature)
        if result.error_kind != "disabled":   # no call is made when the model is not configured
            self._report(result, purpose)
        return result

    def _report(self, result: LLMResult, purpose: str) -> None:
        """Log token usage and outcome. Never logs message content or the API key."""
        record = {"model": self.settings.model, "purpose": purpose, "ok": result.ok, "error_kind": result.error_kind,
                  "attempts": result.attempts, "latency_ms": int(result.latency_s * 1000),
                  "prompt_tokens": result.usage.get("prompt_tokens"),
                  "completion_tokens": result.usage.get("completion_tokens"),
                  "total_tokens": result.usage.get("total_tokens")}
        logger.info("LLM call purpose=%s ok=%s error=%s tokens=%s latency_ms=%s", purpose, result.ok,
                    result.error_kind, record["total_tokens"], record["latency_ms"])
        if self.usage_sink is not None:
            try:
                self.usage_sink(record)
            except Exception:  # noqa: BLE001 - usage logging must never break a reply
                logger.warning("Could not record LLM usage.")

    def _chat(self, messages: Sequence[dict], *, json_mode: bool = False,
              temperature: float | None = None) -> LLMResult:
        if not self.available:
            return LLMResult(False, error_kind="disabled", error=" ".join(self.settings.problems()))
        s = self.settings
        kwargs: dict[str, Any] = {
            "model": s.model, "messages": list(messages), "api_key": s.api_key, "timeout": s.timeout,
            "temperature": s.temperature if temperature is None else temperature, "max_tokens": s.max_tokens,
        }
        if s.api_base:
            kwargs["api_base"] = s.api_base
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        started = time.monotonic()
        attempts = 0
        while True:
            attempts += 1
            try:
                response = self._completion(**kwargs)
                text = _content(response)
                if not text:
                    # Reasoning models can spend the whole token budget "thinking" and return nothing.
                    if attempts <= s.max_retries:
                        continue
                    return LLMResult(False, error_kind="invalid_response", error="The model returned no content.",
                                     attempts=attempts, latency_s=time.monotonic() - started)
                return LLMResult(True, text=text, attempts=attempts, latency_s=time.monotonic() - started,
                                 usage=_usage(response))
            except Exception as exc:  # noqa: BLE001 - every provider error becomes a structured result
                kind = _classify(exc)
                logger.warning("LLM call failed (%s, attempt %d): %s", kind, attempts,
                               self._sanitise(type(exc).__name__))
                if kind == "bad_request" and json_mode and "response_format" in kwargs:
                    kwargs.pop("response_format")  # some models reject JSON mode; retry without it
                    continue
                if kind in RETRYABLE and attempts <= s.max_retries:
                    self._sleep(min(8.0, 2 ** (attempts - 1)))
                    continue
                return LLMResult(False, error_kind=kind, error=self._sanitise(str(exc))[:300], attempts=attempts,
                                 latency_s=time.monotonic() - started)

    def chat_json(self, messages: Sequence[dict], required_keys: Sequence[str] = (),
                  validator: Callable[[dict], list[str]] | None = None, purpose: str = "general") -> LLMResult:
        """Chat expecting a JSON object; validates it and makes one repair attempt."""
        result = self.chat(messages, json_mode=True, purpose=purpose)
        if not result.ok:
            return result
        for attempt in range(2):
            data = extract_json(result.text)
            problems = [] if data is not None else ["Response was not a JSON object."]
            if data is not None:
                problems += [f"Missing key '{k}'." for k in required_keys if k not in data]
                if validator and not problems:
                    problems += validator(data)
            if not problems:
                return LLMResult(True, text=result.text, data=data, attempts=result.attempts,
                                 latency_s=result.latency_s, usage=result.usage)
            if attempt == 1:
                break
            repair = list(messages) + [
                {"role": "assistant", "content": result.text[:2000]},
                {"role": "user", "content": "Your last reply was not valid for this format: " + " ".join(problems)
                 + " Reply again with ONLY a valid JSON object in the required format."},
            ]
            result = self.chat(repair, json_mode=True, temperature=0.0, purpose=purpose + ":repair")
            if not result.ok:
                return result
        return LLMResult(False, text=result.text, error_kind="invalid_response",
                         error="The model did not return valid structured JSON.", attempts=result.attempts)


def _content(response: Any) -> str:
    try:
        choice = response["choices"][0] if isinstance(response, dict) else response.choices[0]
        message = choice["message"] if isinstance(choice, dict) else choice.message
        content = message["content"] if isinstance(message, dict) else message.content
        return (content or "").strip()
    except (KeyError, IndexError, AttributeError, TypeError):
        return ""


def _usage(response: Any) -> dict:
    usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)
    if usage is None:
        return {}
    get = usage.get if isinstance(usage, dict) else (lambda k, d=None: getattr(usage, k, d))
    return {k: get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens") if get(k) is not None}
