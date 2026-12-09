import pytest
from llm.client import LLMClient, provider_for_url


def test_provider_for_url_ignores_trailing_slash():
    assert provider_for_url("models.json", "https://openrouter.ai/api/v1/").name == "OpenRouter"


def test_full_endpoint_url_finds_the_provider():
    url = "https://openrouter.ai/api/v1/chat/completions"
    assert provider_for_url("models.json", url).name == "OpenRouter"


def test_unknown_provider_url_uses_llm_api_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "evaluator-key")
    url = "https://api.groq.com/openai/v1/chat/completions"
    client = LLMClient.from_config("models.json", url, "qwen/qwen3.8-27b")
    assert client.provider.base_url == "https://api.groq.com/openai/v1"
    assert client.keys.current() == "evaluator-key"


def test_unknown_provider_url_without_key(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(ValueError):
        LLMClient.from_config("models.json", "https://not-a-provider.example/v1", "m")


def test_model_settings_come_from_models_json(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEYS", "k")
    url = "https://generativelanguage.googleapis.com/v1beta/openai"
    listed = LLMClient.from_config("models.json", url, "gemini-flash-lite-latest")
    unlisted = LLMClient.from_config("models.json", url, "unlisted-model")
    assert listed.model.max_tokens_per_call == 4096
    assert unlisted.model.max_tokens_per_call == 1024
