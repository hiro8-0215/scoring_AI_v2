"""Reporting utilities (JSON, CSV, HTML) and Evaluation Metrics calculator."""
from __future__ import annotations

import csv
import html
import json
from pathlib import Path
import statistics
import time
from typing import Any

from grader.llm_client import create_model_adapter
from grader.sandbox_runner import SandboxRunner
from grader.scoring import grade_code_snippet, load_assignments_config, load_rubric


def save_json_report(data: dict[str, Any], out_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def save_csv_report(results: list[dict[str, Any]], out_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "submission_id",
        "assignment_id",
        "score",
        "needs_review",
        "deductions_summary",
        "review_reasons",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in results:
            issues_str = "; ".join(
                f"{','.join(i['criterion_ids'])}(-{i['deduction']}): {i['reason']}"
                for i in r.get("issues", [])
            )
            writer.writerow(
                {
                    "submission_id": r.get("submission_id"),
                    "assignment_id": r.get("assignment_id"),
                    "score": r.get("score"),
                    "needs_review": r.get("needs_review"),
                    "deductions_summary": issues_str,
                    "review_reasons": "; ".join(r.get("review_reasons", [])),
                }
            )
    return path


def save_html_report(result: dict[str, Any], out_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    assignments = result.get("assignments") or {result["assignment_id"]: result}
    total_score = result.get("total_score", result.get("score", 0))
    max_total = result.get("max_total_score", 16 if len(assignments) == 1 else 48)

    sections_html: list[str] = []
    for aid, ares in assignments.items():
        crit_rows = "".join(
            f"<tr><td><code>{html.escape(c['id'])}</code></td>"
            f"<td class='st-{html.escape(c['status'])}'>{html.escape(c['status'])}</td>"
            f"<td>{html.escape(', '.join(c['evidence_ids']))}</td></tr>"
            for c in ares.get("criteria", [])
        )
        issue_rows = "".join(
            f"<tr><td><code>{html.escape(iss['root_cause_id'])}</code></td>"
            f"<td>{html.escape(', '.join(iss['criterion_ids']))}</td>"
            f"<td>{html.escape(iss['severity'])}</td>"
            f"<td>-{iss['deduction']}</td>"
            f"<td>{html.escape(iss['reason'])}</td>"
            f"<td>{html.escape(', '.join(iss['evidence_ids']))}</td></tr>"
            for iss in ares.get("issues", [])
        ) or "<tr><td colspan='6'>減点なし（満点）</td></tr>"

        sections_html.append(
            f"""
            <section class="card">
              <h2>課題: {html.escape(aid)} — 得点: {ares.get('score')} / 16点</h2>
              <p>要確認 (needs_review): <strong>{ares.get('needs_review')}</strong></p>
              <h3>条件別判定</h3>
              <table>
                <thead><tr><th>条件ID</th><th>状態</th><th>証拠ID</th></tr></thead>
                <tbody>{crit_rows}</tbody>
              </table>
              <h3>減点項目（根本原因統合済み）</h3>
              <table>
                <thead><tr><th>原因ID</th><th>条件ID</th><th>重大度</th><th>減点</th><th>理由</th><th>証拠ID</th></tr></thead>
                <tbody>{issue_rows}</tbody>
              </table>
            </section>
            """
        )

    doc = f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <title>採点レポート - {html.escape(str(result.get('submission_id')))}</title>
  <style>
    body {{ font-family: system-ui, sans-serif; margin: 2rem; background: #f8fafc; color: #0f172a; }}
    .card {{ background: #fff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 1.25rem; margin-bottom: 1.5rem; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 0.5rem; }}
    th, td {{ border: 1px solid #e2e8f0; padding: 0.5rem; text-align: left; }}
    th {{ background: #f1f5f9; }}
    .st-pass {{ color: #15803d; font-weight: bold; }}
    .st-fail {{ color: #b91c1c; font-weight: bold; }}
    .st-uncertain {{ color: #b45309; font-weight: bold; }}
  </style>
</head>
<body>
  <h1>Python課題採点AI レポート</h1>
  <p>提出ID: <code>{html.escape(str(result.get('submission_id')))}</code> |
     規程版: <code>{html.escape(str(result.get('rubric_version')))}</code> |
     合計得点: <strong>{total_score} / {max_total}点</strong></p>
  {''.join(sections_html)}
</body>
</html>"""
    path.write_text(doc, encoding="utf-8")
    return path


def _max_severity(severities: list[str]) -> str:
    order = {"none": 0, "minor": 1, "major": 2, "critical": 3}
    if not severities:
        return "none"
    return max(severities, key=lambda s: order.get(s, 0))


def _deduction_to_severity(deduction: int) -> str:
    if deduction <= 0:
        return "none"
    if deduction <= 3:
        return "minor"
    if deduction <= 7:
        return "major"
    return "critical"


def evaluate_dataset(
    dataset_path: str | Path,
    labels_path: str | Path,
    model_name: str = "lfm3:1.7b-q4_K_M",
    rubric_path: str | Path | None = None,
    assignments_path: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a model on a dataset split against gold_labels.jsonl and compute all required metrics."""
    ds_file = Path(dataset_path)
    lbl_file = Path(labels_path)

    samples = [
        json.loads(line)
        for line in ds_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    labels_list = [
        json.loads(line)
        for line in lbl_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    labels_by_id = {row["sample_id"]: row for row in labels_list}

    rubric = load_rubric(rubric_path)
    assignments_cfg = load_assignments_config(assignments_path)
    adapter = create_model_adapter(model_name)
    runner = SandboxRunner()

    per_sample_results: list[dict[str, Any]] = []
    criterion_stats: dict[str, dict[str, int]] = {}  # cid -> {tp, fp, fn, tn}
    latencies: list[float] = []

    normal_count = 0
    false_deduction_count = 0

    major_critical_gold_count = 0
    major_critical_missed_count = 0

    abs_errors: list[int] = []
    abs_errors_by_assignment: dict[str, list[int]] = {"VM": [], "OX": [], "RPS": []}
    severity_matches = 0
    needs_review_count = 0
    schema_valid_count = 0
    invalid_evidence_ref_count = 0
    ungrounded_deduction_count = 0

    try:
        for sample in samples:
            sid = sample["sample_id"]
            if sid not in labels_by_id:
                continue
            gold = labels_by_id[sid]
            aid = sample.get("assignment_id") or gold.get("assignment_id") or sid.split("-")[0]

            # Load code either inline or from file_path
            if "code" in sample:
                code = sample["code"]
            elif "file_path" in sample:
                code_path = Path(sample["file_path"])
                if not code_path.is_absolute():
                    code_path = ds_file.resolve().parents[2] / code_path
                code = code_path.read_text(encoding="utf-8")
            else:
                raise ValueError(f"Sample {sid} has neither 'code' nor 'file_path'")

            t0 = time.monotonic()
            graded = grade_code_snippet(
                student_code=code,
                assignment_id=aid,
                submission_id=sid,
                rubric=rubric,
                assignments_cfg=assignments_cfg,
                adapter=adapter,
                runner=runner,
            )
            elapsed = time.monotonic() - t0
            latencies.append(elapsed)

            # Gold expected values
            gold_issues = gold.get("expected_issues", [])
            gold_deduction = sum(int(x["deduction"]) for x in gold_issues)
            gold_score = int(gold.get("expected_score", max(0, 16 - gold_deduction)))
            gold_fault_cids = set(gold.get("targeted_faults") or [x["criterion_id"] for x in gold_issues])
            gold_severities = [
                x.get("severity") or _deduction_to_severity(int(x["deduction"]))
                for x in gold_issues
            ]
            gold_max_sev = _max_severity(gold_severities)

            # Predicted values
            pred_score = int(graded["score"])
            pred_issues = graded.get("issues", [])
            pred_fail_cids = {
                c["id"] for c in graded.get("criteria", []) if c["status"] == "fail"
            }
            pred_severities = [iss["severity"] for iss in pred_issues]
            pred_max_sev = _max_severity(pred_severities)

            # 1. Normal answer false deduction rate
            if gold_score == 16 and len(gold_fault_cids) == 0:
                normal_count += 1
                if pred_score < 16:
                    false_deduction_count += 1

            # 2. Major / critical defect miss rate
            if gold_max_sev in ("major", "critical"):
                major_critical_gold_count += 1
                if pred_score == 16 or not (pred_fail_cids & gold_fault_cids):
                    major_critical_missed_count += 1

            # 3. Score MAE and agreement
            err = abs(pred_score - gold_score)
            abs_errors.append(err)
            abs_errors_by_assignment.setdefault(aid, []).append(err)

            if pred_max_sev == gold_max_sev:
                severity_matches += 1

            if graded.get("needs_review"):
                needs_review_count += 1

            if graded.get("model_metadata", {}).get("schema_valid", True):
                schema_valid_count += 1

            # Check evidence soundness
            known_eids = {ev["case_id"] for ev in graded.get("evidence", [])}
            for iss in pred_issues:
                eids = iss.get("evidence_ids", [])
                if not eids:
                    ungrounded_deduction_count += 1
                if any(eid not in known_eids for eid in eids):
                    invalid_evidence_ref_count += 1

            # 4. Per-criterion confusion matrix
            for c in graded.get("criteria", []):
                cid = c["id"]
                st = criterion_stats.setdefault(cid, {"tp": 0, "fp": 0, "fn": 0, "tn": 0})
                is_gold_fail = cid in gold_fault_cids
                is_pred_fail = c["status"] == "fail"
                if is_gold_fail and is_pred_fail:
                    st["tp"] += 1
                elif not is_gold_fail and is_pred_fail:
                    st["fp"] += 1
                elif is_gold_fail and not is_pred_fail:
                    st["fn"] += 1
                else:
                    st["tn"] += 1

            per_sample_results.append(
                {
                    "sample_id": sid,
                    "assignment_id": aid,
                    "gold_score": gold_score,
                    "pred_score": pred_score,
                    "abs_error": err,
                    "gold_faults": sorted(gold_fault_cids),
                    "pred_faults": sorted(pred_fail_cids),
                    "gold_max_severity": gold_max_sev,
                    "pred_max_severity": pred_max_sev,
                    "needs_review": graded.get("needs_review", False),
                    "elapsed_seconds": round(elapsed, 4),
                }
            )
    finally:
        adapter.close()

    total_n = len(per_sample_results)
    if total_n == 0:
        raise ValueError("No matching samples and labels found for evaluation.")

    # Compute per-criterion and micro precision/recall
    criterion_metrics: dict[str, dict[str, Any]] = {}
    tot_tp = tot_fp = tot_fn = 0
    for cid, st in sorted(criterion_stats.items()):
        tp, fp, fn = st["tp"], st["fp"], st["fn"]
        tot_tp += tp
        tot_fp += fp
        tot_fn += fn
        prec = tp / (tp + fp) if (tp + fp) > 0 else 1.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 1.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        criterion_metrics[cid] = {
            **st,
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }

    micro_prec = tot_tp / (tot_tp + tot_fp) if (tot_tp + tot_fp) > 0 else 1.0
    micro_rec = tot_tp / (tot_tp + tot_fn) if (tot_tp + tot_fn) > 0 else 1.0
    micro_f1 = (2 * micro_prec * micro_rec / (micro_prec + micro_rec)) if (micro_prec + micro_rec) > 0 else 0.0

    sorted_lat = sorted(latencies)
    p95_idx = min(len(sorted_lat) - 1, int(len(sorted_lat) * 0.95))

    unresolved_failures = [
        r for r in per_sample_results if r["abs_error"] > 0 or r["gold_faults"] != r["pred_faults"]
    ]

    return {
        "model": model_name,
        "sample_count": total_n,
        "normal_sample_count": normal_count,
        "major_critical_sample_count": major_critical_gold_count,
        "metrics": {
            "false_deduction_rate": round(false_deduction_count / normal_count, 4) if normal_count else 0.0,
            "false_deduction_count": false_deduction_count,
            "major_critical_miss_rate": (
                round(major_critical_missed_count / major_critical_gold_count, 4)
                if major_critical_gold_count
                else 0.0
            ),
            "major_critical_missed_count": major_critical_missed_count,
            "mae": round(statistics.mean(abs_errors), 4),
            "mae_by_assignment": {
                k: round(statistics.mean(v), 4) for k, v in abs_errors_by_assignment.items() if v
            },
            "exact_score_match_rate": round(sum(1 for e in abs_errors if e == 0) / total_n, 4),
            "within_1pt_rate": round(sum(1 for e in abs_errors if e <= 1) / total_n, 4),
            "within_2pt_rate": round(sum(1 for e in abs_errors if e <= 2) / total_n, 4),
            "severity_match_rate": round(severity_matches / total_n, 4),
            "micro_precision": round(micro_prec, 4),
            "micro_recall": round(micro_rec, 4),
            "micro_f1": round(micro_f1, 4),
            "needs_review_rate": round(needs_review_count / total_n, 4),
            "schema_valid_rate": round(schema_valid_count / total_n, 4),
            "invalid_evidence_ref_count": invalid_evidence_ref_count,
            "ungrounded_deduction_count": ungrounded_deduction_count,
        },
        "performance": {
            "median_seconds": round(statistics.median(sorted_lat), 4),
            "p95_seconds": round(sorted_lat[p95_idx], 4),
            "total_seconds": round(sum(sorted_lat), 4),
        },
        "criterion_metrics": criterion_metrics,
        "unresolved_failures": unresolved_failures,
        "samples": per_sample_results,
    }
