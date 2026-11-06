"""Tests for the LLM gateway (LiteLLM + OpenRouter). The provider is always mocked; no network calls."""

from __future__ import annotations

import json

import pytest

from learnmate.llm import LLMClient, LLMSettings, extract_json

KEY = "sk-or-test-SECRET-123456"


def settings(**kw) -> LLMSettings:
    base = dict(model="openrouter/test-provider/test-model", api_key=KEY, timeout=5, max_retries=2)
    base.update(kw)
    return LLMSettings(**base)


def response(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


class RateLimitError(Exception):
    pass


class Timeout(Exception):
    pass


class AuthenticationError(Exception):
    pass


class BadRequestError(Exception):
    pass


class Recorder:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls: list[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


class TestConfig:
    def test_nothing_hardcoded(self, monkeypatch):
        for var in ("LLM_API_KEY", "LLM_MODEL", "LLM_API_BASE", "OPENROUTER_API_KEY", "LEARNMATE_LLM_MODEL", "OPENROUTER_API_BASE"):
            monkeypatch.delenv(var, raising=False)
        s = LLMSettings.from_env(load_dotenv_file=False)
        assert s.model is None and s.api_key is None and not s.enabled
        assert "LLM_API_KEY is not set." in s.problems()

    def test_reads_environment(self, monkeypatch):
        monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
        monkeypatch.setenv("LEARNMATE_LLM_MODEL", "openrouter/vendor/model-x")
        monkeypatch.setenv("LEARNMATE_LLM_TIMEOUT", "12")
        s = LLMSettings.from_env(load_dotenv_file=False)
        assert s.enabled and s.model == "openrouter/vendor/model-x" and s.timeout == 12

    def test_requires_openrouter_provider(self):
        assert any("openrouter/" in p for p in settings(model="gpt-x").problems())

    def test_key_never_in_repr(self):
        s = settings()
        assert KEY not in repr(s) and KEY not in s.masked_key()


class TestClient:
    def test_disabled_never_calls_provider(self):
        rec = Recorder()
        result = LLMClient(settings(api_key=None), rec).chat([{"role": "user", "content": "hi"}])
        assert not result.ok and result.error_kind == "disabled" and rec.calls == []

    def test_success_passes_settings(self):
        rec = Recorder(response("hello"))
        result = LLMClient(settings(api_base="https://example.test"), rec).chat([{"role": "user", "content": "hi"}])
        assert result.ok and result.text == "hello" and result.usage["prompt_tokens"] == 10
        call = rec.calls[0]
        assert call["model"] == "openrouter/test-provider/test-model" and call["timeout"] == 5
        assert call["api_key"] == KEY and call["api_base"] == "https://example.test"

    def test_rate_limit_retried_then_succeeds(self):
        sleeps: list[float] = []
        rec = Recorder(RateLimitError("429"), RateLimitError("429"), response("ok"))
        result = LLMClient(settings(), rec, sleep=sleeps.append).chat([{"role": "user", "content": "x"}])
        assert result.ok and result.attempts == 3 and sleeps == [1, 2]

    def test_timeout_exhausts_retries(self):
        rec = Recorder(Timeout("t"), Timeout("t"), Timeout("t"))
        result = LLMClient(settings(), rec, sleep=lambda s: None).chat([{"role": "user", "content": "x"}])
        assert not result.ok and result.error_kind == "timeout" and len(rec.calls) == 3

    def test_auth_error_not_retried_and_key_masked(self):
        rec = Recorder(AuthenticationError(f"invalid key {KEY}"))
        result = LLMClient(settings(), rec, sleep=lambda s: None).chat([{"role": "user", "content": "x"}])
        assert result.error_kind == "auth" and len(rec.calls) == 1
        assert KEY not in (result.error or "")

    def test_empty_content_is_invalid(self):
        rec = Recorder(response(""), response(""), response(""))   # empty every time, retries exhausted
        result = LLMClient(settings(), rec).chat([{"role": "user", "content": "x"}])
        assert result.error_kind == "invalid_response"

    def test_json_mode_falls_back_when_rejected(self):
        rec = Recorder(BadRequestError("response_format unsupported"), response('{"reply": "ok"}'))
        result = LLMClient(settings(), rec).chat_json([{"role": "user", "content": "x"}], ("reply",))
        assert result.ok and result.data == {"reply": "ok"}
        assert "response_format" in rec.calls[0] and "response_format" not in rec.calls[1]

    def test_json_repair_attempt(self):
        rec = Recorder(response("Sure! here you go"), response('```json\n{"reply": "fixed"}\n```'))
        result = LLMClient(settings(), rec).chat_json([{"role": "user", "content": "x"}], ("reply",))
        assert result.ok and result.data["reply"] == "fixed"
        assert "not valid" in rec.calls[1]["messages"][-1]["content"]

    def test_json_invalid_twice(self):
        rec = Recorder(response('{"wrong": 1}'), response('{"still": "wrong"}'))
        result = LLMClient(settings(), rec).chat_json([{"role": "user", "content": "x"}], ("reply",))
        assert not result.ok and result.error_kind == "invalid_response"

    def test_custom_validator(self):
        rec = Recorder(response('{"reply": ""}'), response('{"reply": "good"}'))
        result = LLMClient(settings(), rec).chat_json(
            [{"role": "user", "content": "x"}], ("reply",),
            validator=lambda d: [] if d["reply"] else ["reply empty"])
        assert result.ok and result.data["reply"] == "good"


@pytest.mark.parametrize("text,expected", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": 2}\n```', {"a": 2}),
    ('Here it is: {"a": 3} hope that helps', {"a": 3}),
    ("[1, 2]", None),
    ("not json", None),
])
def test_extract_json(text, expected):
    assert extract_json(text) == expected


def test_no_model_name_hardcoded_in_source():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "src"
    for path in src.rglob("*.py"):
        text = path.read_text()
        for needle in ("openai/gpt", "anthropic/claude", "meta-llama/", "mistralai/", "google/gemini"):
            assert needle not in text, f"{path} hardcodes a model name"
    assert json.dumps  # keep json import used


def test_token_usage_logged_without_content(tmp_path):
    from learnmate.db import connect
    from learnmate.llm import LLMClient, LLMSettings, UsageLog

    conn = connect(tmp_path / "u.sqlite3")
    settings = LLMSettings(model="openrouter/test/model", api_key="sk-or-secret-123")

    def ok(**kw):
        return {"choices": [{"message": {"content": "{\"reply\": \"hi\"}"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}}

    client = LLMClient(settings, completion_fn=ok, sleep=lambda s: None)
    client.usage_sink = UsageLog(conn).record
    assert client.chat_json([{"role": "user", "content": "my secret question"}], ("reply",), purpose="test").ok

    def fail(**kw):
        raise TimeoutError("timed out")

    bad = LLMClient(settings, completion_fn=fail, sleep=lambda s: None)
    bad.usage_sink = UsageLog(conn).record
    assert not bad.chat([{"role": "user", "content": "x"}], purpose="test").ok
    summary = UsageLog(conn).summary()
    assert summary["calls"] == 2 and summary["succeeded"] == 1 and summary["total_tokens"] == 17
    assert summary["errors"][0]["error_kind"] == "timeout"
    dump = " ".join(str(tuple(r)) for r in conn.execute("SELECT * FROM llm_usage").fetchall())
    assert "secret" not in dump and "sk-or" not in dump

    off = LLMClient(LLMSettings(model=None, api_key=None))
    off.usage_sink = UsageLog(conn).record
    off.chat([{"role": "user", "content": "x"}])
    assert UsageLog(conn).summary()["calls"] == 2   # no call made, nothing logged


def test_empty_reply_is_retried_once():
    """Regression: a reasoning model sometimes returns empty content; retry before falling back."""
    from types import SimpleNamespace
    from learnmate.llm.client import LLMClient
    from learnmate.llm.config import LLMSettings

    replies = iter(["", '{"reply": "ok"}'])

    def fake(**kw):
        msg = SimpleNamespace(content=next(replies))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)

    s = LLMSettings(model="openrouter/vendor/model-x", api_key="sk-or-test", max_retries=2)
    client = LLMClient(s, completion_fn=fake, sleep=lambda _: None)
    result = client.chat_json([{"role": "user", "content": "hi"}], required_keys=("reply",))
    assert result.ok and result.data == {"reply": "ok"}
