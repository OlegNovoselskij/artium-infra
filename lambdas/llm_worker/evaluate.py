"""Run the generator on a set of test lectures and measure the results.

    cd lambdas
    python -m llm_worker.evaluate --out-dir ..\\test-files\\eval\\v1 --runs 3

Run it before and after a change of the prompt, the model or its settings, and compare the reports.
The checks are simple signals which code can count. They don't tell whether the facts are right:
the saved answers still have to be read by a person. Every run costs money.
"""

import argparse
import json
import logging
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

from .cli import DEFAULT_MODEL, estimate_cost
from .generator import InputError, generate_study_pack
from .llm import LLMConfigError, LLMError, LLMResponseError
from .openai_client import OpenAIClient
from .prompt import PROMPT_VERSION
from .schema import StudyPack

SAMPLES = Path(__file__).resolve().parents[1] / "samples"

# words which often give away a wrong option without knowing the topic
ABSOLUTE_WORDS = re.compile(
    r"\b(завжди|ніколи|лише|тільки|усі|всі|всіх|усіх|автоматично|жодн\w*|always|never|only|all|automatically|none)\b",
    re.IGNORECASE,
)
CATCH_ALL = re.compile(r"(перелічен|наведен\w* вище|all of the above|none of the above)", re.IGNORECASE)


def _cyrillic_share(text: str) -> float:
    letters = [char for char in text if char.isalpha()]
    return sum("Ѐ" <= char <= "ӿ" for char in letters) / len(letters) if letters else 0.0


def _prose(pack: StudyPack) -> str:
    parts = [pack.summary, *pack.topics, *(term.definition for term in pack.terms)]
    for question in pack.questions:
        parts += [question.text, question.explanation]
    return " ".join(parts)


def check_pack(pack: StudyPack, lecture: str) -> Counter:
    """Counters, so that several packs can be added up. A pair x / x_of means "x cases out of x_of"."""
    counts: Counter = Counter(questions=len(pack.questions), terms=len(pack.terms))
    for question in pack.questions:
        right = [option.text for option in question.options if option.is_correct]
        wrong = [option.text for option in question.options if not option.is_correct]
        if not question.options:
            continue
        counts["choice_questions"] += 1
        counts["right_options"] += len(right)
        counts["wrong_options"] += len(wrong)
        counts["right_with_absolute_word"] += sum(bool(ABSOLUTE_WORDS.search(text)) for text in right)
        counts["wrong_with_absolute_word"] += sum(bool(ABSOLUTE_WORDS.search(text)) for text in wrong)
        counts["catch_all_options"] += sum(bool(CATCH_ALL.search(text)) for text in right + wrong)
        counts["no_wrong_options"] += not wrong  # "tick everything" tests nothing
        if question.question_type == "single_choice":
            counts["single_choice"] += 1
            # a known clue for guessing: the right answer is the most detailed one
            counts["right_is_longest"] += len(right[0]) > max(len(text) for text in wrong)
    # a rough check of "write in the language of the lecture" for Ukrainian and English
    counts["wrong_language"] += (_cyrillic_share(_prose(pack)) > 0.5) != (_cyrillic_share(lecture) > 0.5)
    return counts


def summarize(runs: list[dict]) -> dict:
    total: Counter = Counter()
    for run in runs:
        total.update(run.get("checks", {}))
    done = [run for run in runs if run["ok"]]
    keys = (
        "questions", "terms", "choice_questions", "single_choice", "right_is_longest", "right_options",
        "right_with_absolute_word", "wrong_options", "wrong_with_absolute_word", "catch_all_options",
        "no_wrong_options", "wrong_language",
    )  # fmt: skip
    return {
        "runs": len(runs),
        "succeeded": len(done),
        "second_attempts": sum(run["attempts"] - 1 for run in done),
        "input_tokens": sum(run["input_tokens"] for run in runs),
        "output_tokens": sum(run["output_tokens"] for run in runs),
        "average_seconds": round(sum(run["seconds"] for run in done) / len(done), 1) if done else None,
        **{key: total[key] for key in keys},
    }


def run_one(path: Path, client) -> tuple[dict, StudyPack | None]:
    lecture = path.read_text(encoding="utf-8-sig")
    record = {"lecture": path.stem, "ok": False, "input_tokens": 0, "output_tokens": 0}
    started = time.monotonic()
    try:
        result = generate_study_pack(lecture, client)
    except LLMConfigError:
        raise  # every next call would fail in the same way
    except (InputError, LLMError) as error:
        # only the type and the reason: other messages may quote the lecture or the key
        record["error"] = type(error).__name__
        if isinstance(error, LLMResponseError):
            record.update(error=f"{record['error']}: {error.reason}")
            record.update(input_tokens=error.input_tokens, output_tokens=error.output_tokens)
        record["seconds"] = round(time.monotonic() - started, 1)
        return record, None
    record.update(
        ok=True,
        seconds=round(time.monotonic() - started, 1),
        attempts=result.attempts,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        checks=dict(check_pack(result.pack, lecture)),
    )
    return record, result.pack


def main(argv: list[str] | None = None, client_factory=OpenAIClient) -> int:
    parser = argparse.ArgumentParser(description="Measure the generator on test lectures")
    parser.add_argument("--samples", type=Path, default=SAMPLES, help="a folder with lectures (*.txt)")
    parser.add_argument("--out-dir", type=Path, required=True, help="a new folder for the answers and the report")
    parser.add_argument("--runs", type=int, default=1, help="runs per lecture: answers differ from run to run")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", default="low")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    api_key = os.environ.get("OPENAI_API_KEY", "")
    lectures = sorted(args.samples.glob("*.txt"))
    if not api_key:
        print("OPENAI_API_KEY is not set", file=sys.stderr)
        return 2
    if not lectures or args.runs < 1:
        print("Nothing to run: no *.txt lectures or --runs is less than 1", file=sys.stderr)
        return 2
    if args.out_dir.exists() and any(args.out_dir.iterdir()):
        print(f"{args.out_dir} is not empty: old results are kept to compare with them", file=sys.stderr)
        return 2
    args.out_dir.mkdir(parents=True, exist_ok=True)

    client = client_factory(api_key, args.model, reasoning_effort=args.effort or None)
    runs: list[dict] = []
    stopped = None
    for path in lectures:
        for number in range(1, args.runs + 1):
            try:
                record, pack = run_one(path, client)
            except LLMConfigError as error:
                stopped = str(error)
                break
            record["run"] = number
            runs.append(record)
            if pack:
                text = json.dumps(pack.model_dump(), ensure_ascii=False, indent=2)
                (args.out_dir / f"{path.stem}_{number}.json").write_text(text, encoding="utf-8")
            status = "ok" if record["ok"] else record["error"]
            print(f"{path.stem} run {number}: {status}, {record['seconds']} s")
        if stopped:
            break

    summary = summarize(runs)
    report = {
        "prompt_version": PROMPT_VERSION,
        "model": args.model,
        "reasoning_effort": args.effort or None,
        "stopped": stopped,
        "summary": summary,
        "runs": runs,
    }
    (args.out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    for key, value in summary.items():
        print(f"{key:26} {value}")
    print(f"{'cost':26} {estimate_cost(args.model, summary['input_tokens'], summary['output_tokens'])}")
    if stopped:
        print(f"Stopped: {stopped}", file=sys.stderr)
    print(f"saved to: {args.out_dir}")
    return 0 if not stopped and summary["succeeded"] == summary["runs"] else 1


if __name__ == "__main__":
    sys.exit(main())
