"""Two-stage Model Router (lightweight primary model -> larger fallback model on uncertainty/contradiction)."""
from __future__ import annotations

from typing import Any
from grader.model_adapters.base import AdapterResponse, ModelAdapter
from grader.schemas import TestEvidence
from grader.static_checks import StaticAnalysisResult


class TwoStageModelRouter(ModelAdapter):
    """Routes grading requests to a lightweight primary model first, escalating
    to a secondary larger model only when:
    1. Schema validation failed or output was truncated.
    2. `needs_review` is True or any criterion is `uncertain`.
    3. LLM verdict contradicts objective test evidence (e.g., test failed but LLM says pass, or vice versa).
    4. Proposed total deduction is large (>= escalation_deduction_threshold).
    """

    def __init__(
        self,
        primary: ModelAdapter,
        fallback: ModelAdapter,
        escalation_deduction_threshold: int = 6,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.model_name = f"router:{primary.model_name}->{fallback.model_name}"
        self.adapter_type = "router"
        self.escalation_deduction_threshold = escalation_deduction_threshold

    def _needs_escalation(
        self,
        resp: AdapterResponse,
        evidences: list[TestEvidence],
    ) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        if not resp.schema_valid or resp.parsed_json is None or resp.truncated:
            reasons.append("primary_schema_invalid_or_truncated")
            return True, reasons

        parsed = resp.parsed_json
        if parsed.get("needs_review"):
            reasons.append("primary_flagged_needs_review")

        llm_criteria = {c["id"]: c["status"] for c in parsed.get("criteria", []) if "id" in c}
        for cid, status in llm_criteria.items():
            if status == "uncertain":
                reasons.append(f"criterion_uncertain:{cid}")

        # Check contradiction between objective test outcomes and LLM status
        failed_cids = {ev.criterion_id for ev in evidences if ev.outcome == "fail"}
        passed_cids = {
            ev.criterion_id
            for ev in evidences
            if ev.outcome == "pass" and ev.criterion_id not in failed_cids
        }
        for fc in failed_cids:
            if llm_criteria.get(fc) == "pass":
                reasons.append(f"contradiction_missed_fail:{fc}")
        for pc in passed_cids:
            if llm_criteria.get(pc) == "fail":
                reasons.append(f"contradiction_false_fail:{pc}")

        total_ded = sum(int(iss.get("deduction", 0)) for iss in parsed.get("issues", []))
        if total_ded >= self.escalation_deduction_threshold:
            reasons.append(f"high_deduction:{total_ded}")

        return len(reasons) > 0, reasons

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
        primary_resp = self.primary.evaluate(
            assignment_id,
            student_code,
            criteria_defs,
            rubric_rules,
            static_res,
            evidences,
            system_prompt,
        )
        escalate, esc_reasons = self._needs_escalation(primary_resp, evidences)
        if not escalate:
            primary_resp.metadata["routed_to"] = self.primary.model_name
            primary_resp.metadata["escalated"] = False
            return primary_resp

        # Unload/close primary before starting fallback on 16GB RAM PC!
        self.primary.close()
        fallback_resp = self.fallback.evaluate(
            assignment_id,
            student_code,
            criteria_defs,
            rubric_rules,
            static_res,
            evidences,
            system_prompt,
        )
        fallback_resp.wall_seconds += primary_resp.wall_seconds
        fallback_resp.metadata["routed_to"] = self.fallback.model_name
        fallback_resp.metadata["escalated"] = True
        fallback_resp.metadata["escalation_reasons"] = esc_reasons
        fallback_resp.metadata["primary_wall_seconds"] = primary_resp.wall_seconds
        return fallback_resp

    def close(self) -> None:
        self.primary.close()
        self.fallback.close()
