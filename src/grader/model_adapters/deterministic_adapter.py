"""Deterministic (No-LLM) Adapter for Experiment A baseline and fallback verification."""
from __future__ import annotations

import json
import time
from typing import Any

from grader.model_adapters.base import AdapterResponse, ModelAdapter
from grader.schemas import TestEvidence, validate_llm_output
from grader.static_checks import StaticAnalysisResult


class DeterministicAdapter(ModelAdapter):
    """Synthesizes the structured grading JSON purely from AST static checks,
    sandbox test evidence, and rubric rules (Experiment A).
    """

    def __init__(self, model_name: str = "deterministic") -> None:
        self.model_name = model_name
        self.adapter_type = "deterministic"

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
        started = time.monotonic()
        criteria_out: list[dict[str, Any]] = []
        issues_by_root: dict[str, dict[str, Any]] = {}
        needs_review = False
        review_reasons: list[str] = []

        criteria_rules = rubric_rules.get("criteria_rules", {})

        for cdef in criteria_defs:
            cid = cdef["id"]
            matching_ev = [ev for ev in evidences if ev.criterion_id == cid]
            ev_ids = [ev.case_id for ev in matching_ev]

            if not matching_ev:
                status = "uncertain"
                needs_review = True
                review_reasons.append(f"条件 {cid} の実行テスト証拠がありません")
            elif any(ev.outcome == "fail" for ev in matching_ev):
                status = "fail"
            elif any(ev.outcome == "uncertain" for ev in matching_ev):
                status = "uncertain"
                needs_review = True
                review_reasons.append(f"条件 {cid} のテスト結果が未確定 (uncertain) です")
            else:
                status = "pass"

            criteria_out.append(
                {
                    "id": cid,
                    "status": status,
                    "evidence_ids": ev_ids,
                }
            )

        # Group failing evidences by root_cause_hint
        for ev in evidences:
            if ev.outcome != "fail":
                continue
            cid = ev.criterion_id
            c_rule = criteria_rules.get(cid, {})
            sub_rules = c_rule.get("sub_rules", {})

            if ev.sub_rule and ev.sub_rule in sub_rules:
                s_info = sub_rules[ev.sub_rule]
                severity = s_info.get("severity", c_rule.get("default_severity", "major"))
                deduction = int(s_info.get("deduction", c_rule.get("default_deduction", 4)))
                reason = s_info.get("reason", ev.observed)
            else:
                severity = c_rule.get("default_severity", "major")
                deduction = int(c_rule.get("default_deduction", 4))
                reason = ev.observed

            root_key = ev.root_cause_hint or f"root-{cid}"
            if root_key not in issues_by_root:
                issues_by_root[root_key] = {
                    "root_cause_id": root_key,
                    "criterion_ids": [cid],
                    "severity": severity,
                    "deduction": deduction,
                    "reason": reason,
                    "evidence_ids": [ev.case_id],
                }
            else:
                existing = issues_by_root[root_key]
                if cid not in existing["criterion_ids"]:
                    existing["criterion_ids"].append(cid)
                if ev.case_id not in existing["evidence_ids"]:
                    existing["evidence_ids"].append(ev.case_id)
                if deduction > existing["deduction"]:
                    existing["deduction"] = deduction
                    existing["severity"] = severity
                    existing["reason"] = reason

        payload = {
            "criteria": criteria_out,
            "issues": list(issues_by_root.values()),
            "needs_review": needs_review,
            "review_reasons": review_reasons,
        }
        raw_text = json.dumps(payload, ensure_ascii=False)
        valid, err = validate_llm_output(payload)
        wall = time.monotonic() - started
        return AdapterResponse(
            model_name=self.model_name,
            adapter_type=self.adapter_type,
            raw_text=raw_text,
            parsed_json=payload,
            schema_valid=valid,
            schema_error=err,
            truncated=False,
            wall_seconds=wall,
        )
