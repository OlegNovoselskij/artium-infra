"""The only module that knows about OpenAI: builds the request and translates answers and errors."""

import openai

from .llm import LLMConfigError, LLMResponse, LLMResponseError, LLMUnavailableError

TIMEOUT_SECONDS = 60
# The SDK itself repeats network errors, 429 and 5xx with a growing pause
SDK_RETRIES = 2


class OpenAIClient:
    def __init__(
        self, api_key: str, model: str, *, reasoning_effort: str | None = None, sdk: openai.OpenAI | None = None
    ):
        # the model comes from configuration: it can be changed without a code change
        self._model = model
        # how long a reasoning model "thinks": its hidden tokens are paid as output. Not every model has the setting
        self._options = {"reasoning": {"effort": reasoning_effort}} if reasoning_effort else {}
        self._sdk = sdk or openai.OpenAI(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=SDK_RETRIES)

    def complete_json(
        self, *, instructions: str, user_input: str, schema_name: str, schema: dict, max_output_tokens: int
    ) -> LLMResponse:
        try:
            # create(), not parse(): we check the status before reading the JSON,
            # otherwise a cut answer looks like a broken one
            response = self._sdk.responses.create(
                model=self._model,
                instructions=instructions,
                input=user_input,
                max_output_tokens=max_output_tokens,
                text={"format": {"type": "json_schema", "name": schema_name, "schema": schema, "strict": True}},
                store=False,  # don't keep the lecture and the answer for later retrieval
                **self._options,
            )
        except openai.RateLimitError as error:
            # 429 means two different things: "slow down" and "there is no money left"
            if error.code == "insufficient_quota":
                raise LLMConfigError("OpenAI: no quota left, check billing") from error
            raise LLMUnavailableError("OpenAI: rate limit") from error
        except openai.APIConnectionError as error:  # includes timeouts
            raise LLMUnavailableError(f"OpenAI: {type(error).__name__}") from error
        except openai.APIStatusError as error:
            if error.status_code in (408, 409) or error.status_code >= 500:
                raise LLMUnavailableError(f"OpenAI: HTTP {error.status_code}") from error
            # only the status and the code: the message may quote a part of the request or of the key
            raise LLMConfigError(f"OpenAI: HTTP {error.status_code} ({error.code})") from error

        return self._read(response)

    @staticmethod
    def _read(response) -> LLMResponse:
        usage = response.usage
        tokens = {
            "input_tokens": usage.input_tokens if usage else 0,
            "output_tokens": usage.output_tokens if usage else 0,
        }
        if response.status == "incomplete":
            reason = response.incomplete_details.reason if response.incomplete_details else None
            if reason == "content_filter":
                raise LLMResponseError("filtered", **tokens)
            raise LLMResponseError("truncated", reason or "", **tokens)
        if response.status != "completed":
            code = response.error.code if response.error else response.status
            raise LLMResponseError("failed", str(code), **tokens)
        for item in response.output:
            if item.type == "message" and any(part.type == "refusal" for part in item.content):
                raise LLMResponseError("refused", **tokens)
        return LLMResponse(text=response.output_text, model=response.model, **tokens)
