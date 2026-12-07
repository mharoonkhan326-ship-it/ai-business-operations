"""AI provider selection and the local Ollama client. HTTP is mocked."""

import json as json_module

import httpx
import pytest
from pydantic import ValidationError

from app.config import get_settings
from app.core.errors import AppError
from app.integrations.provider import MockProvider, OllamaProvider, OpenAIProvider, get_provider

_SLOTS = {
    "intent": "product_inquiry",
    "product_query": "blue shirt",
    "variant": "M",
    "quantity": 2,
    "location": None,
    "address": None,
    "phone": None,
    "wants_human": False,
}


@pytest.fixture
def fresh_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _use(monkeypatch, provider: str, **extra: str) -> None:
    monkeypatch.setenv("AI_PROVIDER", provider)
    for key, value in extra.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


def _chat(content) -> httpx.Response:
    return httpx.Response(200, json={"message": {"role": "assistant", "content": content}})


def test_auto_mock_and_openai_selection_stay_the_same(monkeypatch, fresh_settings):
    _use(monkeypatch, "auto", OPENAI_API_KEY="")
    assert get_settings().resolved_ai_provider == "mock"
    assert isinstance(get_provider(), MockProvider)

    _use(monkeypatch, "auto", OPENAI_API_KEY="sk-test-not-sent")
    assert get_settings().resolved_ai_provider == "openai"
    assert isinstance(get_provider(), OpenAIProvider)

    _use(monkeypatch, "mock", OPENAI_API_KEY="sk-test-not-sent")
    assert get_settings().resolved_ai_provider == "mock"
    assert isinstance(get_provider(), MockProvider)

    _use(monkeypatch, "openai", OPENAI_API_KEY="")
    assert get_settings().resolved_ai_provider == "openai"
    assert isinstance(get_provider(), OpenAIProvider)


def test_ollama_is_selected_only_when_requested(monkeypatch, fresh_settings):
    _use(
        monkeypatch,
        "ollama",
        OLLAMA_BASE_URL="http://ollama.test:11434",
        OLLAMA_MODEL="qwen2.5:3b",
        OLLAMA_TIMEOUT_SECONDS="45",
        OPENAI_API_KEY="sk-test-not-sent",
    )
    provider = get_provider()
    assert isinstance(provider, OllamaProvider)
    assert provider.name == "ollama"
    assert provider.live is True
    settings = get_settings()
    assert settings.ollama_base_url == "http://ollama.test:11434"
    assert settings.ollama_model == "qwen2.5:3b"
    assert settings.ollama_timeout_seconds == 45


def test_ollama_settings_reject_bad_values(monkeypatch, fresh_settings):
    _use(monkeypatch, "ollama", OLLAMA_TIMEOUT_SECONDS="0")
    with pytest.raises(ValidationError):
        get_settings()

    _use(monkeypatch, "ollama", OLLAMA_TIMEOUT_SECONDS="60", OLLAMA_BASE_URL="file:///tmp/ollama")
    with pytest.raises(ValidationError):
        get_settings()

    _use(monkeypatch, "gemini")
    with pytest.raises(ValidationError):
        get_settings()


def test_ollama_extracts_valid_slots(monkeypatch, fresh_settings):
    _use(monkeypatch, "ollama", OLLAMA_BASE_URL="http://ollama.test:11434/", OLLAMA_MODEL="qwen2.5:3b")
    captured = {}

    def fake_post(url, json=None, timeout=None, **kwargs):
        captured["url"] = url
        captured["json"] = json
        captured["timeout"] = timeout
        captured["headers"] = kwargs.get("headers")
        return _chat(json_module.dumps(_SLOTS))

    monkeypatch.setattr("app.integrations.provider.httpx.post", fake_post)
    slots = get_provider().extract(business_name="North Shop", customer_text="two medium blue shirts")
    assert slots.intent == "product_inquiry"
    assert slots.product_query == "blue shirt"
    assert slots.quantity == 2
    assert captured["url"] == "http://ollama.test:11434/api/chat"
    assert captured["timeout"] == 60
    assert captured["headers"] is None
    assert captured["json"]["model"] == "qwen2.5:3b"
    assert captured["json"]["stream"] is False
    assert captured["json"]["format"]["properties"]["intent"]["enum"]
    assert "cannot set prices" in captured["json"]["messages"][0]["content"]
    assert "two medium blue shirts" in captured["json"]["messages"][1]["content"]


def test_ollama_rejects_malformed_json(monkeypatch, fresh_settings):
    _use(monkeypatch, "ollama")
    monkeypatch.setattr("app.integrations.provider.httpx.post", lambda *args, **kwargs: _chat("not-json"))
    with pytest.raises(AppError) as error:
        OllamaProvider().extract(business_name="North Shop", customer_text="hello")
    assert error.value.code == "provider_invalid"
    assert error.value.status_code == 502
    assert "11434" not in error.value.message


def test_ollama_rejects_invalid_slot_schema(monkeypatch, fresh_settings):
    _use(monkeypatch, "ollama")
    body = dict(_SLOTS)
    body["intent"] = "approve_payment"
    body["quantity"] = "lots"
    monkeypatch.setattr(
        "app.integrations.provider.httpx.post",
        lambda *args, **kwargs: _chat(json_module.dumps(body)),
    )
    with pytest.raises(AppError) as error:
        OllamaProvider().extract(business_name="North Shop", customer_text="charge me")
    assert error.value.code == "provider_invalid"


def test_ollama_connection_failure(monkeypatch, fresh_settings):
    _use(monkeypatch, "ollama", OLLAMA_BASE_URL="http://ollama.test:11434")

    def fake_post(*args, **kwargs):
        raise httpx.ConnectError("connection refused to secret-host")

    monkeypatch.setattr("app.integrations.provider.httpx.post", fake_post)
    with pytest.raises(AppError) as error:
        OllamaProvider().extract(business_name="North Shop", customer_text="hello")
    assert error.value.code == "provider_unavailable"
    assert error.value.status_code == 503
    assert error.value.message == "The AI provider could not be reached."
    assert "secret-host" not in error.value.message


def test_ollama_timeout(monkeypatch, fresh_settings):
    _use(monkeypatch, "ollama")

    def fake_post(*args, **kwargs):
        raise httpx.ReadTimeout("read timed out")

    monkeypatch.setattr("app.integrations.provider.httpx.post", fake_post)
    with pytest.raises(AppError) as error:
        OllamaProvider().extract(business_name="North Shop", customer_text="hello")
    assert error.value.code == "provider_unavailable"
    assert error.value.message == "The AI provider timed out."


def test_ollama_http_error(monkeypatch, fresh_settings):
    _use(monkeypatch, "ollama")
    monkeypatch.setattr(
        "app.integrations.provider.httpx.post",
        lambda *args, **kwargs: httpx.Response(500, json={"error": "model runner crashed"}),
    )
    with pytest.raises(AppError) as error:
        OllamaProvider().extract(business_name="North Shop", customer_text="hello")
    assert error.value.code == "provider_unavailable"
    assert error.value.message == "The AI provider rejected the request."
    assert "crashed" not in error.value.message


def test_ollama_phrase_keeps_numbers_and_falls_back(monkeypatch, fresh_settings):
    _use(monkeypatch, "ollama")
    spoken = "Blue shirt is PKR 1,500 and stock is 4."
    replies = iter(
        [
            _chat("The blue shirt costs PKR 1,500 and 4 are in stock."),
            _chat("The blue shirt is available at a discount."),
        ]
    )
    monkeypatch.setattr("app.integrations.provider.httpx.post", lambda *args, **kwargs: next(replies))
    provider = OllamaProvider()
    assert provider.phrase(spoken=spoken, business_name="North Shop") == "The blue shirt costs PKR 1,500 and 4 are in stock."
    assert provider.phrase(spoken=spoken, business_name="North Shop") == spoken

    def fail(*args, **kwargs):
        raise httpx.ConnectError("down")

    monkeypatch.setattr("app.integrations.provider.httpx.post", fail)
    assert provider.phrase(spoken=spoken, business_name="North Shop") == spoken
