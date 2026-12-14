"""Base interface for LLM and deterministic model adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from grader.schemas import TestEvidence
from grader.static_checks import StaticAnalysisResult


@dataclass
class AdapterResponse:
    model_name: str
    adapter_type: str
    raw_text: str
    parsed_json: dict[str, Any] | None
    schema_valid: bool
    schema_error: str | None = None
    truncated: bool = False
    wall_seconds: float = 0.0
    tokens_per_second: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class ModelAdapter(ABC):
    """Abstract base class for grading model backends."""

    model_name: str
    adapter_type: str

    @abstractmethod
    def evaluate(
        self,
        assignment_id: str,
        student_code: str,
        criteria_defs: list[dict[str, Any]],
        rubric_rules: dict[str, Any],
        static_res: StaticAnalysisResult,
        evidences: list[TestEvidence],
        system_prompt: str,
    ) -> AdapterResponse:
        """Evaluate student code + test evidence and return structured JSON interpretation."""

    def close(self) -> None:
        """Release any managed server or runtime resources."""
