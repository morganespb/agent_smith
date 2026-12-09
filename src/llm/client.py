import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
import httpx
from models import ModelConfig, ModelsConfig, ProviderConfig

RETRY_STATUS = {408, 429, 500, 502, 503, 504}  # other HTTP errors won't fix themselves


class LLMError(RuntimeError):
    def __init__(self, message: str, attempts: int = 0) -> None:
        super().__init__(message)
        self.attempts = attempts  # failed requests, counted in total_requests


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    request_time_ms: float
    model_name: str
    retries: int = 0


def base_url(url: str) -> str:
    """'https://x/v1/chat/completions' and 'https://x/v1/' both give 'https://x/v1'."""
    return url.rstrip("/").removesuffix("/chat/completions").rstrip("/")


def provider_for_url(path: str | Path, url: str) -> ProviderConfig:
    """The provider of models.json with this URL, or a new one for an unknown URL:
    its key is then read from LLM_API_KEY."""
    config = ModelsConfig.from_json_file(path)
    for provider in config.providers.values():
        if base_url(provider.base_url) == base_url(url):
            return provider
    name = urlparse(url).hostname or url
    return ProviderConfig(name=name, base_url=base_url(url), api_key_env="LLM_API_KEY")


def pick_model(
    path: str | Path, model_name: str | None = None
) -> tuple[ProviderConfig, ModelConfig]:
    config = ModelsConfig.from_json_file(path)
    name = model_name or config.default_model
    for provider_name in [config.default_provider, *config.fallback_order]:
        provider = config.providers[provider_name]
        model = provider.get_model(name)
        if model is not None:
            return provider, model
    raise ValueError(f"model '{name}' not found in {path}")


class KeyRotator:
    def __init__(self, provider: ProviderConfig) -> None:
        self.keys = provider.load_api_keys()
        if not self.keys:
            raise ValueError(f"no keys found in {provider.api_key_env} (nor LLM_API_KEY)")
        self.index = 0

    def current(self) -> str:
        return self.keys[self.index]

    def next(self) -> str:
        self.index = (self.index + 1) % len(self.keys)
        return self.current()


class LLMClient:
    """Calls an OpenAI-compatible /chat/completions API, with retries and key rotation."""

    def __init__(self, provider: ProviderConfig, model: ModelConfig) -> None:
        self.provider, self.model = provider, model
        self.keys = KeyRotator(provider)

    @classmethod
    def from_config(
        cls, path: str | Path, provider_url: str | None, model_name: str | None
    ) -> "LLMClient":
        if provider_url is None:  # no URL given: models.json says which provider has the model
            return cls(*pick_model(path, model_name))
        provider = provider_for_url(path, provider_url)
        if model_name is None:  # no model given: the provider's first model
            if not provider.models:
                raise ValueError(f"--model-name is needed for {provider_url}")
            return cls(provider, provider.models[0])
        # models not listed in models.json still work, with the default settings
        model = provider.get_model(model_name) or ModelConfig(name=model_name)
        return cls(provider, model)

    def complete(self, messages: list[dict], max_tokens: int, timeout: float) -> LLMResponse:
        deadline = time.perf_counter() + timeout
        last_error: Exception | None = None
        attempts = 0
        for retry in range(self.provider.max_retries + 1):
            if retry:
                time.sleep(min(2 ** (retry - 1), max(0.0, deadline - time.perf_counter())))
            time_left = deadline - time.perf_counter()
            if time_left < 1:
                last_error = last_error or TimeoutError("no time left for the call")
                break
            attempts += 1
            try:
                response = self._request(messages, max_tokens, time_left)
                response.retries = retry
                return response
            except httpx.HTTPStatusError as error:
                last_error = error
                status = error.response.status_code
                if status == 429:
                    self.keys.next()  # rate limited: try the next key
                if status not in RETRY_STATUS:
                    break
            except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as error:
                last_error = error
        raise LLMError(f"LLM call failed after {attempts} attempt(s): {last_error}", attempts)

    def _request(self, messages: list[dict], max_tokens: int, timeout: float) -> LLMResponse:
        start = time.perf_counter()
        body = {
            "model": self.model.name,
            "messages": messages,
            "stop": self.model.stop,
            "max_tokens": max_tokens,
            "temperature": self.model.temperature,
        }
        if self.model.reasoning_effort:
            body["reasoning_effort"] = self.model.reasoning_effort
        response = httpx.post(
            f"{base_url(self.provider.base_url)}/chat/completions",
            headers={"Authorization": f"Bearer {self.keys.current()}"},
            json=body,
            timeout=min(timeout, self.provider.request_timeout_seconds),
        )
        request_time_ms = (time.perf_counter() - start) * 1000
        response.raise_for_status()
        data = response.json()
        text = data["choices"][0]["message"].get("content") or ""
        # no usage in the reply: estimate it (about 4 characters per token)
        usage = data.get("usage") or {}
        sent = sum(len(str(m.get("content", ""))) for m in messages)
        return LLMResponse(
            text=text,
            input_tokens=usage.get("prompt_tokens") or sent // 4,
            output_tokens=usage.get("completion_tokens") or len(text) // 4,
            request_time_ms=request_time_ms,
            model_name=data.get("model") or self.model.name,
        )
