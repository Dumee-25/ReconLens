"""Ollama adapter: a model running on this machine, reached over local HTTP."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from app.llm.base import LLMConfig, LLMError, LLMResponse


class OllamaClient:
    def __init__(self, config: LLMConfig) -> None:
        self.config = config
        self.model = config.model

    def complete(self, *, system: str, user: str, schema: dict) -> LLMResponse:
        body = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            # Constrain the output to the schema, and skip "thinking" output.
            "format": schema,
            "think": False,
            "options": {
                "temperature": self.config.temperature,
                "seed": self.config.seed,
                "num_ctx": self.config.context_tokens,
                "num_predict": self.config.max_output_tokens,
            },
        }
        request = urllib.request.Request(
            f"{self.config.base_url.rstrip('/')}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as reply:
                payload = json.loads(reply.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise LLMError(f"Ollama returned HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMError(f"could not reach Ollama at {self.config.base_url}: {exc}") from exc
        except ValueError as exc:
            raise LLMError(f"Ollama sent a reply that is not JSON: {exc}") from exc
        if payload.get("error"):
            raise LLMError(f"Ollama error: {payload['error']}")
        if payload.get("done_reason") == "length":
            raise LLMError("the reply was cut off at the output-token limit")
        return LLMResponse(
            text=payload.get("message", {}).get("content", ""),
            model=payload.get("model", self.config.model),
            input_tokens=int(payload.get("prompt_eval_count", 0)),
            output_tokens=int(payload.get("eval_count", 0)),
            seconds=time.perf_counter() - started,
        )
