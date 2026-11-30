"""Run the generator on a text file with a real model. A local tool for trying prompts and models.

    cd lambdas
    python -m llm_worker.cli samples/lecture_indexes.txt --out study_pack.json

The key is read from the OPENAI_API_KEY environment variable. Every run costs money.
"""

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from .generator import InputError, generate_study_pack
from .llm import LLMError, LLMResponseError
from .openai_client import OpenAIClient

DEFAULT_MODEL = "gpt-6-luna"
# USD per 1M tokens (input, output), standard tier, checked 2026-11-30:
# https://developers.openai.com/api/docs/models/gpt-6-luna
PRICES = {"gpt-6-luna": (0.10, 0.50)}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> str:
    if model not in PRICES:
        return "unknown (no price for this model in cli.py)"
    input_price, output_price = PRICES[model]
    # approximate: prompt caching changes the price of input tokens, the bill is the source of truth
    return f"about ${(input_tokens * input_price + output_tokens * output_price) / 1_000_000:.6f}"


def main(argv: list[str] | None = None, client_factory=OpenAIClient) -> int:
    parser = argparse.ArgumentParser(description="Make study material from a lecture text")
    parser.add_argument("file", type=Path, help="UTF-8 text of a lecture")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", default="low", help="reasoning effort; empty for models without it")
    parser.add_argument("--out", type=Path, required=True, help="where to save the result (JSON)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        print("OPENAI_API_KEY is not set", file=sys.stderr)
        return 2
    text = args.file.read_text(encoding="utf-8-sig")

    started = time.monotonic()
    try:
        client = client_factory(api_key, args.model, reasoning_effort=args.effort or None)
        result = generate_study_pack(text, client)
    except InputError as error:
        print(f"Unsuitable text: {error}", file=sys.stderr)
        return 1
    except LLMError as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        if isinstance(error, LLMResponseError):
            print(f"tokens: input {error.input_tokens}, output {error.output_tokens}", file=sys.stderr)
            print(f"cost: {estimate_cost(args.model, error.input_tokens, error.output_tokens)}", file=sys.stderr)
        # for a rejected request (400, for example the schema) or a limit (429) the provider says what is wrong;
        # other messages are not shown: an authentication error quotes a part of the key
        if getattr(error.__cause__, "status_code", None) in (400, 429):
            print(f"code: {error.__cause__.code}", file=sys.stderr)
            print(f"details: {error.__cause__.message}", file=sys.stderr)
        return 1
    seconds = time.monotonic() - started

    args.out.write_text(json.dumps(result.pack.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"model:    {result.model}")
    print(f"prompt:   version {result.prompt_version}")
    print(f"attempts: {result.attempts}")
    print(f"tokens:   input {result.input_tokens}, output {result.output_tokens}")
    print(f"time:     {seconds:.1f} s")
    print(f"cost:     {estimate_cost(args.model, result.input_tokens, result.output_tokens)}")
    print(f"questions: {len(result.pack.questions)}, terms: {len(result.pack.terms)}")
    print(f"saved to: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
