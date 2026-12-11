"""Only explicit teacher-authored numeric rubrics authorize numeric grading.

Free-form criteria are still useful as qualitative context. No model is allowed to
invent a grading scale or reinterpret a prose number as an official maximum.
"""
import json
import re
from decimal import Decimal

from pydantic import Field, ValidationError, model_validator

from assessment_contract.schemas import EvaluationResult, RubricCriterion, StrictModel


class Rubric(StrictModel):
    criteria: list[RubricCriterion] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def valid_scale(self):
        names = [row.name for row in self.criteria]
        if len(names) != len(set(names)):
            raise ValueError("Rubric names must be unique")
        if not 0 < sum(row.max_score for row in self.criteria) <= 1_000_000:
            raise ValueError("Rubric total must be positive and bounded")
        verifications = [row.verification for row in self.criteria if row.verification is not None]
        if sum(len(item.cases) for item in verifications) > 60:
            raise ValueError("Rubric permits at most 60 verification cases")
        size = len(json.dumps([item.model_dump() for item in verifications],
                              ensure_ascii=False, allow_nan=False).encode("utf-8"))
        if size > 64 * 1024:
            raise ValueError("Rubric verification data exceeds 64 KiB")
        return self


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _extended_rubric(payload: object) -> bool:
    if not isinstance(payload, dict) or "criteria" not in payload:
        return False
    if set(payload) != {"criteria"}:
        return True
    rows = payload["criteria"]
    return isinstance(rows, list) and any(
        isinstance(row, dict) and set(row) - {"name", "max_score"}
        for row in rows
    )


def parse_rubric(text: str | None) -> list[RubricCriterion] | None:
    """Parse a teacher scale, preserving legacy qualitative fallback.

    Invalid extended rubrics fail closed: a typo must not silently disable an
    explicit description, scoring policy, or automated verification. Legacy
    prose and invalid two-field scales retain their previous None behavior.
    """
    if not text:
        return None
    value = text.strip()
    if value.startswith("```json\n") and value.endswith("```"):
        value = value[8:-3].strip()
    # This also recognizes damaged JSON before parsing. Restrict it to a JSON
    # object/array start so ordinary prose mentioning these words remains prose.
    candidate = value[8:].lstrip() if value.startswith("```json\n") else value
    extended = candidate.startswith(("{", "[")) and bool(re.search(
        r'"(?:description|scoring|verification)"\s*:', candidate,
    ))
    try:
        payload = json.loads(value, object_pairs_hook=_unique_keys)
        extended = extended or _extended_rubric(payload)
        return Rubric.model_validate(payload).criteria
    except (ValueError, TypeError, RecursionError, ValidationError):
        if extended:
            # Do not expose Pydantic's input-containing messages to callers.
            raise ValueError("Invalid extended grading rubric") from None
        return None


def validate_result_for_rubric(
    result: EvaluationResult, rubric: list[RubricCriterion] | None
) -> EvaluationResult:
    if rubric is None:
        if result.criteria or result.score is not None or result.max_score is not None:
            raise ValueError("No explicit numeric rubric: only qualitative feedback is permitted")
        return result
    if len(result.criteria) != len(rubric):
        raise ValueError("Result must cover every teacher criterion exactly once")
    for actual, expected in zip(result.criteria, rubric, strict=True):
        if actual.name != expected.name or Decimal(str(actual.max_score)) != Decimal(str(expected.max_score)):
            raise ValueError("Result changed a teacher criterion or its maximum")
        if expected.scoring == "binary" and actual.score not in (0, expected.max_score):
            raise ValueError("Binary teacher criterion received a partial score")
    return result
