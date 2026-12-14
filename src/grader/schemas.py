"""JSON Schemas and data structures for the grading pipeline."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
import jsonschema


ASSIGNMENT_RESULT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "submission_id": {"type": "string"},
        "assignment_id": {"type": "string", "enum": ["VM", "OX", "RPS"]},
        "rubric_version": {"type": "string"},
        "criteria": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "status": {"type": "string", "enum": ["pass", "fail", "uncertain"]},
                    "evidence_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["id", "status", "evidence_ids"],
                "additionalProperties": False,
            },
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "root_cause_id": {"type": "string"},
                    "criterion_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["none", "minor", "major", "critical"],
                    },
                    "deduction": {"type": "integer", "minimum": 0, "maximum": 16},
                    "reason": {"type": "string"},
                    "evidence_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                    },
                },
                "required": [
                    "root_cause_id",
                    "criterion_ids",
                    "severity",
                    "deduction",
                    "reason",
                    "evidence_ids",
                ],
                "additionalProperties": False,
            },
        },
        "score": {"type": "integer", "minimum": 0, "maximum": 16},
        "needs_review": {"type": "boolean"},
        "review_reasons": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": [
        "submission_id",
        "assignment_id",
        "rubric_version",
        "criteria",
        "issues",
        "score",
        "needs_review",
        "review_reasons",
    ],
    "additionalProperties": True,
}


# Schema passed to Ollama `format` parameter for structured LLM output
LLM_INTERPRETATION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "criteria": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "status": {"type": "string", "enum": ["pass", "fail", "uncertain"]},
                    "evidence_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["id", "status", "evidence_ids"],
                "additionalProperties": False,
            },
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "root_cause_id": {"type": "string"},
                    "criterion_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["none", "minor", "major", "critical"],
                    },
                    "deduction": {"type": "integer"},
                    "reason": {"type": "string"},
                    "evidence_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": [
                    "root_cause_id",
                    "criterion_ids",
                    "severity",
                    "deduction",
                    "reason",
                    "evidence_ids",
                ],
                "additionalProperties": False,
            },
        },
        "needs_review": {"type": "boolean"},
        "review_reasons": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": ["criteria", "issues", "needs_review", "review_reasons"],
    "additionalProperties": False,
}


@dataclass
class TestEvidence:
    __test__ = False
    case_id: str
    criterion_id: str
    input_trace: list[str]
    expected: str
    observed: str
    outcome: str  # "pass" | "fail" | "uncertain"
    error: str | None = None
    sub_rule: str | None = None
    root_cause_hint: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "criterion_id": self.criterion_id,
            "input_trace": self.input_trace,
            "expected": self.expected,
            "observed": self.observed,
            "outcome": self.outcome,
            "error": self.error,
        }


@dataclass
class CriterionStatus:
    id: str
    status: str  # "pass" | "fail" | "uncertain"
    evidence_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GradingIssue:
    root_cause_id: str
    criterion_ids: list[str]
    severity: str  # "none" | "minor" | "major" | "critical"
    deduction: int
    reason: str
    evidence_ids: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_assignment_result(data: dict[str, Any]) -> None:
    """Validate an assignment grading result against the official JSON contract."""
    jsonschema.validate(instance=data, schema=ASSIGNMENT_RESULT_JSON_SCHEMA)


def validate_llm_output(data: dict[str, Any]) -> tuple[bool, str | None]:
    """Validate raw LLM structured output against LLM_INTERPRETATION_JSON_SCHEMA."""
    try:
        jsonschema.validate(instance=data, schema=LLM_INTERPRETATION_JSON_SCHEMA)
        return True, None
    except jsonschema.ValidationError as exc:
        return False, exc.message
