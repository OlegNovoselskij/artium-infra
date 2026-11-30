"""What the rest of the code knows about a language model. Nothing here depends on a provider.

To add a provider (for example Bedrock), write a class with the same complete_json method
that returns LLMResponse and raises these errors.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class LLMResponse:
    text: str  # JSON as the model returned it, not validated yet
    model: str  # the exact model that answered
    input_tokens: int
    output_tokens: int


class LLMClient(Protocol):
    def complete_json(
        self, *, instructions: str, user_input: str, schema_name: str, schema: dict, max_output_tokens: int
    ) -> LLMResponse: ...


class LLMError(Exception):
    """Base class: errors grouped by what the caller should do about them."""


class LLMUnavailableError(LLMError):
    """Temporary: network, timeout, rate limit, provider failure. Try again later."""


class LLMConfigError(LLMError):
    """Needs a person: wrong key, no money or quota, unknown model, invalid request. Retrying does not help."""


class LLMResponseError(LLMError):
    """The model answered, but the answer can't be used. The tokens were still paid for."""

    def __init__(self, reason: str, detail: str = "", *, input_tokens: int = 0, output_tokens: int = 0):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason  # truncated | refused | filtered | invalid | failed
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
