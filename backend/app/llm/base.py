"""Provider-agnostic interface to a language model.

A pipeline only ever sees ``LLMClient``. Adding a provider means writing one
class with a ``complete`` method; nothing else changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel


class LLMError(RuntimeError):
    """The provider failed, timed out, or returned something unusable."""


@dataclass
class LLMResponse:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    seconds: float


class LLMConfig(BaseModel):
    provider: str = "ollama"
    model: str = "qwen3:8b"
    base_url: str = "http://localhost:11434"
    temperature: float = 0.0
    seed: int = 0
    context_tokens: int = 8192
    # 700 was too tight: one development invoice with many lines was cut off.
    max_output_tokens: int = 1500
    timeout_seconds: float = 300.0
    # Budget controls.
    max_retries: int = 1
    max_calls: int | None = None


class LLMClient(Protocol):
    model: str

    def complete(self, *, system: str, user: str, schema: dict) -> LLMResponse:
        """Return a response whose text is JSON matching ``schema``."""
        ...


def make_client(config: LLMConfig) -> LLMClient:
    if config.provider == "ollama":
        from app.llm.ollama import OllamaClient

        return OllamaClient(config)
    raise LLMError(f"unknown LLM provider {config.provider!r}")
