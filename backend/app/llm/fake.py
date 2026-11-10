"""A scripted stand-in for a model, for tests only.

It exercises the plumbing around a model: prompts, validation, retries,
budgets. Nothing it returns is evidence about how any real model behaves, and
the command line cannot select it. A run made with it is
labelled with the model name "fake".
"""

from __future__ import annotations

import json
from collections.abc import Callable

from app.llm.base import LLMError, LLMResponse

Reply = str | dict | Exception


class FakeClient:
    model = "fake"

    def __init__(self, respond: Callable[[str, str], Reply]) -> None:
        self.respond = respond
        self.calls: list[tuple[str, str]] = []

    def complete(self, *, system: str, user: str, schema: dict) -> LLMResponse:
        self.calls.append((system, user))
        reply = self.respond(system, user)
        if isinstance(reply, Exception):
            raise reply if isinstance(reply, LLMError) else LLMError(str(reply))
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResponse(
            text=text, model=self.model,
            input_tokens=len(user) // 4, output_tokens=len(text) // 4, seconds=0.0,
        )
