"""The shape of the study material the model must return.

Two levels of checks:
- the JSON Schema (built from the fields) is sent to the model and describes the shape;
- the validators run only in our code and check the rules a schema can't express.

The question rules repeat the backend ones (app/schemas/quiz.py), so an approved draft
can become a quiz question without changes. A generated question is held to one stricter rule:
at least 3 options (the backend accepts 2 from a teacher, but with 2 a guess is right half the time).
Correct facts are NOT checked here: a teacher does that.

All fields are required and extra fields are forbidden: strict structured output needs it.
Length limits live in validators, which keeps the schema simple for any provider.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _check_text(value: str, limit: int) -> str:
    if not 1 <= len(value) <= limit:
        raise ValueError(f"must contain 1 to {limit} characters")
    return value


def _check_count(items: list, minimum: int, maximum: int) -> list:
    if not minimum <= len(items) <= maximum:
        raise ValueError(f"must contain {minimum} to {maximum} items")
    return items


class Term(_Strict):
    term: str
    definition: str

    @field_validator("term")
    @classmethod
    def term_length(cls, value):
        return _check_text(value, 200)

    @field_validator("definition")
    @classmethod
    def definition_length(cls, value):
        return _check_text(value, 1000)


class Option(_Strict):
    text: str
    is_correct: bool

    @field_validator("text")
    @classmethod
    def text_length(cls, value):
        return _check_text(value, 500)


class Question(_Strict):
    text: str
    question_type: Literal["single_choice", "multiple_choice", "open_text"]
    options: list[Option]
    explanation: str

    @field_validator("text")
    @classmethod
    def text_length(cls, value):
        return _check_text(value, 5000)

    @field_validator("explanation")
    @classmethod
    def explanation_length(cls, value):
        return _check_text(value, 2000)

    @model_validator(mode="after")
    def options_match_the_type(self):
        if self.question_type == "open_text":
            if self.options:
                raise ValueError("an open question cannot have options")
            return self
        _check_count(self.options, 3, 10)
        correct = sum(option.is_correct for option in self.options)
        if self.question_type == "single_choice" and correct != 1:
            raise ValueError("a single choice question needs exactly one correct option")
        if self.question_type == "multiple_choice" and correct < 1:
            raise ValueError("a multiple choice question needs a correct option")
        if len({option.text.lower() for option in self.options}) != len(self.options):
            raise ValueError("option texts must be unique")
        return self


class StudyPack(_Strict):
    summary: str
    topics: list[str]
    terms: list[Term]
    questions: list[Question]

    @field_validator("summary")
    @classmethod
    def summary_length(cls, value):
        return _check_text(value, 3000)

    @field_validator("topics")
    @classmethod
    def topics_count(cls, value):
        for topic in value:
            _check_text(topic, 200)
        return _check_count(value, 1, 10)

    @field_validator("terms")
    @classmethod
    def terms_count(cls, value):
        return _check_count(value, 0, 20)  # a short text may have no terms: don't make the model invent them

    @field_validator("questions")
    @classmethod
    def questions_count(cls, value):
        return _check_count(value, 1, 10)
