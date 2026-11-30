"""Lecture text -> checked study material. This is the business logic: it works with any LLMClient."""

import logging
import random
from dataclasses import dataclass

from pydantic import ValidationError

from .llm import LLMClient, LLMResponseError
from .prompt import INSTRUCTIONS, PROMPT_VERSION, build_input
from .schema import StudyPack

logger = logging.getLogger(__name__)

MIN_INPUT_CHARS = 100
MAX_INPUT_CHARS = 40_000  # a limit on cost and time; longer lectures are a later step
MAX_OUTPUT_TOKENS = 8_000  # includes hidden reasoning tokens of reasoning models
MAX_ATTEMPTS = 2  # one more try for an invalid answer: every try costs money


class InputError(ValueError):
    """The text can't be processed. The model is not called."""


@dataclass(frozen=True)
class GenerationResult:
    pack: StudyPack
    model: str
    prompt_version: int
    input_tokens: int  # of all attempts: this is what we pay for
    output_tokens: int
    attempts: int


def _check_input(text: str) -> str:
    text = text.strip()
    if len(text) < MIN_INPUT_CHARS:
        raise InputError(f"the text is too short: {len(text)} characters, at least {MIN_INPUT_CHARS} are needed")
    if len(text) > MAX_INPUT_CHARS:
        # not cut silently: a summary of a half of a lecture would look like a summary of all of it
        raise InputError(f"the text is too long: {len(text)} characters, the limit is {MAX_INPUT_CHARS}")
    return text


def _problems(error: ValidationError) -> str:
    """Where and what is wrong, without the values: the answer quotes the lecture, which must not get into logs."""
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or 'answer'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)[:5]
    )


def _shuffle_options(pack: StudyPack, rng: random.Random) -> None:
    """Models tend to write correct options first, and the site shows options in the saved order."""
    for question in pack.questions:
        rng.shuffle(question.options)


def generate_study_pack(lecture_text: str, client: LLMClient, *, rng: random.Random | None = None) -> GenerationResult:
    user_input = build_input(_check_input(lecture_text))
    schema = StudyPack.model_json_schema()
    input_tokens = output_tokens = 0
    problems = ""

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = client.complete_json(
                instructions=INSTRUCTIONS,
                user_input=user_input,
                schema_name="study_pack",
                schema=schema,
                max_output_tokens=MAX_OUTPUT_TOKENS,
            )
        except LLMResponseError as error:
            # truncated, refused, filtered: the same request would most likely end the same way
            error.input_tokens += input_tokens
            error.output_tokens += output_tokens
            raise
        input_tokens += response.input_tokens
        output_tokens += response.output_tokens

        try:
            pack = StudyPack.model_validate_json(response.text)
        except ValidationError as error:
            problems = _problems(error)
            logger.warning("Invalid answer of the model, attempt %s: %s", attempt, problems)
            continue

        _shuffle_options(pack, rng or random.Random())
        return GenerationResult(pack, response.model, PROMPT_VERSION, input_tokens, output_tokens, attempt)

    raise LLMResponseError("invalid", problems, input_tokens=input_tokens, output_tokens=output_tokens)
