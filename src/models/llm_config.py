import json
import os
from pathlib import Path
from pydantic import BaseModel, Field, model_validator


class ModelConfig(BaseModel):
    name: str
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens_per_call: int = Field(default=1024, gt=0)  # MBPP has 1500 output tokens per task
    stop: list[str] = Field(default_factory=lambda: ["<end_code>", "Observation:"])
    reasoning_effort: str | None = None


class ProviderConfig(BaseModel):
    name: str
    base_url: str
    api_key_env: str
    models: list[ModelConfig] = Field(default_factory=list)
    max_retries: int = Field(default=3, ge=0)
    request_timeout_seconds: float = Field(default=60.0, gt=0)

    def load_api_keys(self) -> list[str]:
        """Keys from FOO_API_KEYS="a,b", FOO_API_KEY="a", FOO_API_KEY_1, FOO_API_KEY_2...
        If none is set, LLM_API_KEY (the key given for --provider-url) is used."""
        single = self.api_key_env.removesuffix("S")
        prefix = single + "_"
        numbered = sorted(
            (n for n in os.environ if n.startswith(prefix) and n[len(prefix):].isdigit()),
            key=lambda n: int(n[len(prefix):]),
        )
        names = [self.api_key_env, single, *numbered]
        raw = ",".join(os.environ.get(name, "") for name in names)
        keys = [key.strip() for key in raw.split(",") if key.strip()]
        if not keys:
            keys = [key.strip() for key in os.environ.get("LLM_API_KEY", "").split(",")]
        return [key for key in dict.fromkeys(keys) if key]  # no duplicates, keep order

    def get_model(self, name: str) -> ModelConfig | None:
        return next((m for m in self.models if m.name == name), None)


class ModelsConfig(BaseModel):
    providers: dict[str, ProviderConfig]
    default_provider: str
    default_model: str
    fallback_order: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_references(self) -> "ModelsConfig":
        names = [self.default_provider, *self.fallback_order]
        unknown = [n for n in names if n not in self.providers]
        if unknown:
            raise ValueError(f"unknown provider(s) in models.json: {unknown}")
        if self.providers[self.default_provider].get_model(self.default_model) is None:
            raise ValueError(
                f"default_model '{self.default_model}' is not listed "
                f"under provider '{self.default_provider}'"
            )
        return self

    @classmethod
    def from_json_file(cls, path: str | Path) -> "ModelsConfig":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(data)
