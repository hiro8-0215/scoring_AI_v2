"""Rule Engine and end-to-end assignment/notebook grading pipeline."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml

from grader.llm_client import create_model_adapter, load_system_prompt
from grader.model_adapters.base import AdapterResponse, ModelAdapter
from grader.model_adapters.deterministic_adapter import DeterministicAdapter
from grader.notebook import ParsedNotebook, parse_notebook
from grader.sandbox_runner import SandboxRunner
from grader.scenarios import run_scenarios_for_assignment
from grader.schemas import (
    TestEvidence,
    validate_assignment_result,
)
from grader.static_checks import StaticAnalysisResult, analyze_code


DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def load_rubric(rubric_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(rubric_path) if rubric_path else (DEFAULT_CONFIG_DIR / "rubric.v0.1.yaml")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_assignments_config(assignments_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(assignments_path) if assignments_path else (DEFAULT_CONFIG_DIR / "assignments.yaml")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def reconcile_and_score(
    submission_id: str,
    assignment_id: str,
    rubric: dict[str, Any],
    criteria_defs: list[dict[str, Any]],
    static_res: StaticAnalysisResult,
    evidences: list[TestEvidence],
    llm_resp: AdapterResponse,
    extra_review_reasons: list[str] | None = None,
) -> dict[str, Any]:
    """Reconcile LLM output with objective sandbox test evidence and rubric constraints.

    Guarantees:
    - All `criterion_id` values exist in the approved assignment criteria.
    - All `evidence_ids` exist in actual executed `evidences`.
    - No issue is accepted without a failing objective evidence ID (zero hallucinated deductions).
    - Multiple failures from the same root cause are deduplicated into one root_cause_id.
    - Deduction amounts are clamped to approved rubric ranges.
    - `score` is deterministically calculated on the server side: `max(0, 16 - sum(deductions))`.
    """
    rubric_version = str(rubric.get("rubric_version", "v0.1"))
    max_score = int(rubric.get("max_score_per_assignment", 16))
    criteria_rules = rubric.get("criteria_rules", {})

    approved_cids = [c["id"] for c in criteria_defs]
    ev_by_id = {ev.case_id: ev for ev in evidences}
    valid_ev_ids = set(ev_by_id.keys())

    review_reasons: list[str] = list(extra_review_reasons or [])
    needs_review = len(review_reasons) > 0

    if static_res.prompt_injection_detected:
        needs_review = True
        review_reasons.append(
            f"提出コード内に採点誘導（プロンプト注入）の疑いがある記述を検出: {static_res.prompt_injection_snippets}"
        )

    if not llm_resp.schema_valid or llm_resp.parsed_json is None:
        needs_review = True
        review_reasons.append(
            f"LLM出力のスキーマ検証失敗のためルールエンジンで補正 ({llm_resp.schema_error})"
        )

    parsed_llm = llm_resp.parsed_json or {}
    llm_criteria_map: dict[str, dict[str, Any]] = {}
    for item in parsed_llm.get("criteria", []):
        if isinstance(item, dict) and item.get("id") in approved_cids:
            llm_criteria_map[item["id"]] = item

    # 1. Reconcile criterion statuses
    final_criteria: list[dict[str, Any]] = []
    for cid in approved_cids:
        cid_evs = [ev for ev in evidences if ev.criterion_id == cid]
        cid_ev_ids = [ev.case_id for ev in cid_evs]

        if any(ev.outcome == "fail" for ev in cid_evs):
            status = "fail"
            # Check if LLM erroneously marked a clear test failure as pass
            llm_st = llm_criteria_map.get(cid, {}).get("status")
            if llm_st == "pass" and llm_resp.adapter_type != "deterministic":
                review_reasons.append(f"条件 {cid}: 実行テスト失敗に対しLLMがpassと判定したためテスト証拠を優先")
        elif any(ev.outcome == "uncertain" for ev in cid_evs) or not cid_evs:
            status = "uncertain"
            needs_review = True
            review_reasons.append(f"条件 {cid}: 実行テスト結果が未確定 (uncertain)")
        else:
            status = "pass"
            llm_st = llm_criteria_map.get(cid, {}).get("status")
            if llm_st == "fail" and llm_resp.adapter_type != "deterministic":
                review_reasons.append(f"条件 {cid}: 全テスト合格に対しLLMが減点を提案したため誤減点を抑制")

        final_criteria.append(
            {
                "id": cid,
                "status": status,
                "evidence_ids": cid_ev_ids,
            }
        )

    # 2. Extract LLM's proposed reasons/root_causes indexed by failing evidence ID or criterion ID
    llm_reason_by_cid: dict[str, str] = {}
    for iss in parsed_llm.get("issues", []):
        if not isinstance(iss, dict):
            continue
        reason_txt = str(iss.get("reason", "")).strip()
        for cid in iss.get("criterion_ids", []):
            if cid in approved_cids and reason_txt:
                llm_reason_by_cid[cid] = reason_txt

    # 3. Build deduplicated issues strictly anchored to failing objective evidences
    failing_evs = [ev for ev in evidences if ev.outcome == "fail"]
    grouped_roots: dict[str, dict[str, Any]] = {}

    for ev in failing_evs:
        cid = ev.criterion_id
        if cid not in approved_cids:
            continue
        c_rule = criteria_rules.get(cid, {})
        sub_rules = c_rule.get("sub_rules", {})

        if ev.sub_rule and ev.sub_rule in sub_rules:
            s_cfg = sub_rules[ev.sub_rule]
            severity = str(s_cfg.get("severity", c_rule.get("default_severity", "major")))
            deduction = int(s_cfg.get("deduction", c_rule.get("default_deduction", 4)))
            canonical_reason = str(s_cfg.get("reason", ev.observed))
        elif ev.root_cause_hint in ("syntax_error", "runtime_crash"):
            severity = "critical"
            deduction = 16
            canonical_reason = ev.observed
        else:
            severity = str(c_rule.get("default_severity", "major"))
            deduction = int(c_rule.get("default_deduction", 4))
            canonical_reason = ev.observed

        # Clamp deduction within criterion's approved [min_deduction, max_deduction]
        min_ded = int(c_rule.get("min_deduction", 1))
        max_ded = int(c_rule.get("max_deduction", 16))
        if ev.root_cause_hint in ("syntax_error", "runtime_crash"):
            deduction = 16
        else:
            deduction = max(min_ded, min(max_ded, deduction))

        # Prefer canonical rubric reason if concise, or append LLM's explanation if helpful
        root_key = ev.root_cause_hint or f"root-{cid}"

        if root_key not in grouped_roots:
            grouped_roots[root_key] = {
                "criterion_ids": [cid],
                "severity": severity,
                "deduction": deduction,
                "reason": canonical_reason,
                "evidence_ids": [ev.case_id],
            }
        else:
            grp = grouped_roots[root_key]
            if cid not in grp["criterion_ids"]:
                grp["criterion_ids"].append(cid)
            if ev.case_id not in grp["evidence_ids"]:
                grp["evidence_ids"].append(ev.case_id)
            if deduction > grp["deduction"]:
                grp["deduction"] = deduction
                grp["severity"] = severity
                grp["reason"] = canonical_reason

    final_issues: list[dict[str, Any]] = []
    for idx, (_, grp) in enumerate(grouped_roots.items(), start=1):
        # Verify all evidence_ids are in valid_ev_ids
        checked_evs = [eid for eid in grp["evidence_ids"] if eid in valid_ev_ids]
        final_issues.append(
            {
                "root_cause_id": f"root-{idx}",
                "criterion_ids": grp["criterion_ids"],
                "severity": grp["severity"],
                "deduction": grp["deduction"],
                "reason": grp["reason"],
                "evidence_ids": checked_evs,
            }
        )

    total_deduction = sum(iss["deduction"] for iss in final_issues)
    final_score = max(0, min(max_score, max_score - total_deduction))

    # Deduplicate review reasons while preserving order
    unique_review_reasons = list(dict.fromkeys(review_reasons))
    if parsed_llm.get("needs_review"):
        for r in parsed_llm.get("review_reasons", []):
            if isinstance(r, str) and r.strip() and r not in unique_review_reasons:
                unique_review_reasons.append(r.strip())

    result: dict[str, Any] = {
        "submission_id": submission_id,
        "assignment_id": assignment_id,
        "rubric_version": rubric_version,
        "criteria": final_criteria,
        "issues": final_issues,
        "score": final_score,
        "needs_review": needs_review,
        "review_reasons": unique_review_reasons,
        "evidence": [ev.to_dict() for ev in evidences],
        "static_analysis": static_res.to_dict(),
        "model_metadata": {
            "model_name": llm_resp.model_name,
            "adapter_type": llm_resp.adapter_type,
            "schema_valid": llm_resp.schema_valid,
            "wall_seconds": round(llm_resp.wall_seconds, 4),
            "tokens_per_second": round(llm_resp.tokens_per_second, 2) if llm_resp.tokens_per_second else None,
            **llm_resp.metadata,
        },
    }

    validate_assignment_result(result)
    return result


def grade_code_snippet(
    student_code: str,
    assignment_id: str,
    submission_id: str = "anon-001",
    rubric: dict[str, Any] | None = None,
    assignments_cfg: dict[str, Any] | None = None,
    adapter: ModelAdapter | None = None,
    runner: SandboxRunner | None = None,
    has_magic_or_shell: bool = False,
    format_warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Grade a single assignment's Python source code and return the validated JSON result."""
    rubric_data = rubric or load_rubric()
    assign_data = assignments_cfg or load_assignments_config()
    a_spec = assign_data["assignments"][assignment_id]
    criteria_defs: list[dict[str, Any]] = a_spec["criteria"]
    rubric_version = str(rubric_data.get("rubric_version", "v0.1"))

    # Case 1: Empty / Unanswered submission
    code_lines = [
        line for line in student_code.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not code_lines:
        unanswered_ev = TestEvidence(
            case_id=f"{assignment_id}-T00",
            criterion_id=criteria_defs[0]["id"],
            input_trace=[],
            expected="課題の解答コードが記述されていること",
            observed="未回答（有効なPythonコードが存在しません）",
            outcome="fail",
            error="EmptySubmission",
        )
        res = {
            "submission_id": submission_id,
            "assignment_id": assignment_id,
            "rubric_version": rubric_version,
            "criteria": [
                {"id": c["id"], "status": "fail", "evidence_ids": [unanswered_ev.case_id]}
                for c in criteria_defs
            ],
            "issues": [
                {
                    "root_cause_id": "root-1",
                    "criterion_ids": [c["id"] for c in criteria_defs],
                    "severity": "critical",
                    "deduction": 16,
                    "reason": "未回答（コードが提出されていません）",
                    "evidence_ids": [unanswered_ev.case_id],
                }
            ],
            "score": 0,
            "needs_review": False,
            "review_reasons": list(format_warnings or []),
            "evidence": [unanswered_ev.to_dict()],
        }
        validate_assignment_result(res)
        return res

    # Case 2: Contains Colab % magic or ! shell commands -> do NOT strip; return uncertain / needs_review
    if has_magic_or_shell:
        magic_ev = TestEvidence(
            case_id=f"{assignment_id}-MAGIC",
            criterion_id=criteria_defs[0]["id"],
            input_trace=[],
            expected="標準Python互換コードであること",
            observed="Colab特有のマジックコマンド(%)またはシェル呼出し(!)を検出",
            outcome="uncertain",
        )
        reasons = list(format_warnings or []) + [
            "Colab特有のマジックコマンド(%)またはシェル呼出し(!)が含まれるため非対応／人間レビュー要確認"
        ]
        res = {
            "submission_id": submission_id,
            "assignment_id": assignment_id,
            "rubric_version": rubric_version,
            "criteria": [
                {"id": c["id"], "status": "uncertain", "evidence_ids": [magic_ev.case_id]}
                for c in criteria_defs
            ],
            "issues": [],
            "score": 16,
            "needs_review": True,
            "review_reasons": reasons,
            "evidence": [magic_ev.to_dict()],
        }
        validate_assignment_result(res)
        return res

    # Case 3: Normal static + sandbox + LLM/Adapter + Rule Engine flow
    static_res = analyze_code(student_code, assignment_id)
    sandbox = runner or SandboxRunner()
    evidences = run_scenarios_for_assignment(assignment_id, student_code, static_res, sandbox)

    active_adapter = adapter or DeterministicAdapter()
    sys_prompt = load_system_prompt()
    extra_reasons = list(format_warnings or [])

    try:
        llm_resp = active_adapter.evaluate(
            assignment_id=assignment_id,
            student_code=student_code,
            criteria_defs=criteria_defs,
            rubric_rules=rubric_data,
            static_res=static_res,
            evidences=evidences,
            system_prompt=sys_prompt,
        )
    except Exception as exc:
        extra_reasons.append(f"モデル推論エラーのため決定的ルールエンジンへフォールバック: {exc}")
        fallback_adapter = DeterministicAdapter(model_name=f"fallback({active_adapter.model_name})")
        llm_resp = fallback_adapter.evaluate(
            assignment_id=assignment_id,
            student_code=student_code,
            criteria_defs=criteria_defs,
            rubric_rules=rubric_data,
            static_res=static_res,
            evidences=evidences,
            system_prompt=sys_prompt,
        )

    return reconcile_and_score(
        submission_id=submission_id,
        assignment_id=assignment_id,
        rubric=rubric_data,
        criteria_defs=criteria_defs,
        static_res=static_res,
        evidences=evidences,
        llm_resp=llm_resp,
        extra_review_reasons=extra_reasons,
    )


def grade_notebook(
    notebook_path: str | Path,
    rubric_path: str | Path | None = None,
    assignments_path: str | Path | None = None,
    model_name: str = "deterministic",
    target_assignment: str | None = None,
    submission_id: str | None = None,
    adapter: ModelAdapter | None = None,
    runner: SandboxRunner | None = None,
) -> dict[str, Any]:
    """Grade an `.ipynb` notebook (either a single target assignment or all 3 assignments)."""
    rubric = load_rubric(rubric_path)
    assignments_cfg = load_assignments_config(assignments_path)
    parsed_nb: ParsedNotebook = parse_notebook(
        notebook_path,
        submission_id=submission_id,
        target_assignment=target_assignment,
    )

    owned_adapter = False
    if adapter is None:
        adapter = create_model_adapter(model_name)
        owned_adapter = True

    sandbox = runner or SandboxRunner()

    try:
        # If target_assignment is specified or only 1 assignment exists in the notebook,
        # return the single-assignment JSON contract directly (or wrap if all 3 exist).
        present_assignments = list(parsed_nb.assignment_sources.keys())
        if target_assignment:
            src = parsed_nb.assignment_sources.get(target_assignment, "")
            has_magic = parsed_nb.has_magic_or_shell.get(target_assignment, False)
            return grade_code_snippet(
                student_code=src,
                assignment_id=target_assignment,
                submission_id=parsed_nb.submission_id,
                rubric=rubric,
                assignments_cfg=assignments_cfg,
                adapter=adapter,
                runner=sandbox,
                has_magic_or_shell=has_magic,
                format_warnings=parsed_nb.format_warnings,
            )

        if len(present_assignments) == 1:
            only_aid = present_assignments[0]
            return grade_code_snippet(
                student_code=parsed_nb.assignment_sources[only_aid],
                assignment_id=only_aid,
                submission_id=parsed_nb.submission_id,
                rubric=rubric,
                assignments_cfg=assignments_cfg,
                adapter=adapter,
                runner=sandbox,
                has_magic_or_shell=parsed_nb.has_magic_or_shell.get(only_aid, False),
                format_warnings=parsed_nb.format_warnings,
            )

        # Full 3-assignment notebook grading (16 x 3 = 48 points)
        assignment_results: dict[str, dict[str, Any]] = {}
        total_score = 0
        any_needs_review = not parsed_nb.cell_split_valid or bool(parsed_nb.unclassified_cells)

        for aid in ("VM", "OX", "RPS"):
            src = parsed_nb.assignment_sources.get(aid, "")
            has_magic = parsed_nb.has_magic_or_shell.get(aid, False)
            res = grade_code_snippet(
                student_code=src,
                assignment_id=aid,
                submission_id=parsed_nb.submission_id,
                rubric=rubric,
                assignments_cfg=assignments_cfg,
                adapter=adapter,
                runner=sandbox,
                has_magic_or_shell=has_magic,
                format_warnings=parsed_nb.format_warnings,
            )
            assignment_results[aid] = res
            total_score += int(res["score"])
            if res["needs_review"]:
                any_needs_review = True

        # Keep primary assignment fields at top level for backward compatibility with single-assignment schema if needed,
        # plus `assignments` and `total_score` (0..48).
        primary_aid = "OX" if "OX" in assignment_results else next(iter(assignment_results))
        primary_res = assignment_results[primary_aid]
        combined = {
            **primary_res,
            "total_score": total_score,
            "max_total_score": 48,
            "cell_split_valid": parsed_nb.cell_split_valid,
            "format_warnings": parsed_nb.format_warnings,
            "needs_review": any_needs_review,
            "assignments": assignment_results,
        }
        validate_assignment_result(combined)
        return combined
    finally:
        if owned_adapter and adapter is not None:
            adapter.close()
