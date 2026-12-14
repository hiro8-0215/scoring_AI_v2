"""Streamlined CLI for scoring_AI (GAS Bridge + Local WASI Sandbox + Local AI)."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from typing import Any
import webbrowser
import requests
import yaml

from grader.reporter import save_json_report
from grader.scoring import grade_notebook


REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_SETTINGS_PATH = REPO_ROOT / "config" / "settings.local.yaml"
EXAMPLE_SETTINGS_PATH = REPO_ROOT / "config" / "settings.example.yaml"
GRADED_HISTORY_PATH = REPO_ROOT / "config" / "graded_history.json"


def _load_settings(path: str | Path | None = None) -> dict[str, Any]:
    candidates = [Path(path)] if path else [LOCAL_SETTINGS_PATH, EXAMPLE_SETTINGS_PATH]
    for p in candidates:
        if p.exists():
            try:
                return yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            except Exception:
                pass
    return {}


def _load_history() -> dict[str, Any]:
    if GRADED_HISTORY_PATH.exists():
        try:
            return json.loads(GRADED_HISTORY_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"graded_files": {}}


def _save_history(history: dict[str, Any]) -> None:
    GRADED_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    GRADED_HISTORY_PATH.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grader.cli",
        description="Python課題 自動採点AI（GASブリッジ ＋ WASI実行 ＋ ローカルAI）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 1. run (annual auto-grading)
    run_p = subparsers.add_parser("run", help="年1回の全自動採点（GAS取得 → WASI＋AI採点 → スプシ生成・共有）")
    run_p.add_argument("--config", default=None, help="設定YAMLパス（デフォルト: config/settings.local.yaml）")
    run_p.add_argument("--query", default=None, help="検索キーワードまたはDriveフォルダURL（デフォルト: auto = sb1{YY}q_）")
    run_p.add_argument("--model", default=None, help="モデル名 (smart-hybrid / lfm3:1.7b-q4_K_M / deterministic)")
    run_p.add_argument("--regrade-current-year", action="store_true", help="今年度採点済みのファイルも再採点する")
    run_p.add_argument("--local-dir", default=None, help="GASを使わずローカルの .ipynb フォルダを採点する場合に指定")

    # 2. grade (single notebook grading)
    grade_p = subparsers.add_parser("grade", help="単体の .ipynb ノートブックを採点する")
    grade_p.add_argument("--notebook", required=True, help="採点対象の .ipynb または .py ファイルパス")
    grade_p.add_argument("--model", default="deterministic", help="モデル名")
    grade_p.add_argument("--out", default="output/single_result.json", help="出力JSONパス")

    return parser


def _run_annual(args: argparse.Namespace) -> int:
    cfg = _load_settings(args.config)
    year = datetime.now().year
    auto_prefix = f"sb1{year % 100:02d}q_"
    raw_query = (args.query or cfg.get("file_query") or "auto").strip()
    query = auto_prefix if raw_query.lower() in ("auto", "") else raw_query

    gas_url = str(cfg.get("gas_bridge_url") or "").strip()
    model_name = args.model or cfg.get("default_model") or "smart-hybrid"
    share_emails = [str(e).strip() for e in (cfg.get("share_result_with_emails") or []) if str(e).strip()]

    filter_cfg = cfg.get("filter") or {}
    created_within_days = int(filter_cfg.get("created_within_days", 300))
    skip_already_graded = bool(filter_cfg.get("skip_already_graded", True)) and not args.regrade_current_year

    history = _load_history()
    graded_map: dict[str, Any] = history.get("graded_files", {})
    work_dir = REPO_ROOT / "work" / "submissions"
    work_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 72)
    print(f" Python課題 自動採点AI — {year}年度 実行 (対象: {query}* / モデル: {model_name})")
    print("=" * 72)

    notebook_entries: list[dict[str, Any]] = []

    if args.local_dir:
        target_dir = Path(args.local_dir)
        print(f"[1/3] ローカルフォルダ ({target_dir}) から .ipynb を読み込み中...")
        for f in sorted(target_dir.glob("*.ipynb")):
            fid = f.stem
            if skip_already_graded and fid in graded_map:
                continue
            ctime = datetime.fromtimestamp(f.stat().st_ctime).strftime("%Y-%m-%d %H:%M")
            notebook_entries.append({"file_id": fid, "name": f.name, "path": f, "colab_url": "", "created_at": ctime})
    else:
        if not gas_url:
            print("[ERROR] GASブリッジURLが未設定です。先に Setup.cmd を実行してください。", file=sys.stderr)
            return 1
        print(f"[1/3] GASブリッジ経由で今年度新規作成されたColab ({query}*) を収集しています...")
        try:
            resp = requests.post(
                gas_url,
                json={
                    "action": "list_and_fetch",
                    "query": query,
                    "created_within_days": created_within_days,
                    "regrade_current_year": bool(args.regrade_current_year),
                },
                timeout=60,
            )
            data = resp.json()
        except Exception as exc:
            print(f"[ERROR] GASブリッジ通信エラー: {exc}", file=sys.stderr)
            return 1

        if not data.get("ok"):
            print(f"[ERROR] GAS側エラー: {data.get('error')}", file=sys.stderr)
            return 1

        for nb in data.get("notebooks", []):
            fid = nb.get("file_id", "")
            if skip_already_graded and fid and fid in graded_map:
                continue
            fname = nb.get("name", f"{fid}.ipynb")
            if not fname.endswith(".ipynb"):
                fname += ".ipynb"
            dest = work_dir / fname
            dest.write_text(json.dumps(nb["notebook_json"], ensure_ascii=False, indent=2), encoding="utf-8")
            notebook_entries.append(
                {
                    "file_id": fid,
                    "name": fname,
                    "path": dest,
                    "colab_url": nb.get("colab_url", f"https://colab.research.google.com/drive/{fid}"),
                    "created_at": nb.get("created_at", ""),
                }
            )

    if not notebook_entries and skip_already_graded and sys.stdin.isatty():
        ans = input(f"✔ 今年度 ({query}*) の新規未採点ファイルはありません。採点済みファイルを再採点しますか？ [y/N]: ").strip().lower()
        if ans in ("y", "yes"):
            args.regrade_current_year = True
            return _run_annual(args)
        return 0

    if not notebook_entries:
        print(f"✔ 今年度 ({query}*) の新規（未採点）Colabファイルはありませんでした。")
        return 0

    # STEP 2: WASI sandbox execution (+ local AI review in smart-hybrid mode)
    use_smart_hybrid = model_name == "smart-hybrid"
    base_model = "deterministic" if use_smart_hybrid else model_name
    print(f"[2/3] {len(notebook_entries)}名のColabノートブックを WASIサンドボックス ＋ {model_name} で採点中...")

    summary_rows: list[dict[str, Any]] = []
    gas_results: list[dict[str, Any]] = []

    for idx, item in enumerate(notebook_entries, start=1):
        nb_file: Path = item["path"]
        student_label = re.sub(r"^sb1\d{2}q_", "", nb_file.stem, flags=re.IGNORECASE)
        res = grade_notebook(notebook_path=nb_file, model_name=base_model)
        assigns = res.get("assignments", {})

        if use_smart_hybrid:
            for aid_key in ("VM", "OX", "RPS"):
                a_res = assigns.get(aid_key, {})
                if a_res.get("score", 16) < 16 or a_res.get("needs_review"):
                    reasons_text = " ".join(i.get("reason", "") for i in a_res.get("issues", []))
                    if "未回答" in reasons_text:
                        continue
                    try:
                        ai_res = grade_notebook(
                            notebook_path=nb_file,
                            model_name="lfm3:1.7b-q4_K_M",
                            target_assignment=aid_key,
                        )
                        if "assignments" in ai_res and aid_key in ai_res["assignments"]:
                            assigns[aid_key] = ai_res["assignments"][aid_key]
                        elif "assignment_id" in ai_res:
                            assigns[aid_key] = ai_res
                    except Exception:
                        pass

        vm_s = int(assigns.get("VM", {}).get("score", 0))
        ox_s = int(assigns.get("OX", {}).get("score", 0))
        rps_s = int(assigns.get("RPS", {}).get("score", 0))
        tot_s = vm_s + ox_s + rps_s

        def _reason(aid_key: str) -> str:
            issues = assigns.get(aid_key, {}).get("issues", [])
            return " / ".join(f"{','.join(i['criterion_ids'])}(-{i['deduction']}): {i['reason']}" for i in issues)

        vm_r, ox_r, rps_r = _reason("VM"), _reason("OX"), _reason("RPS")
        needs_rev = bool(res.get("needs_review", False))

        print(f"  ({idx:2d}/{len(notebook_entries):2d}) {student_label:<12} | 自販機:{vm_s:2d}  ○×:{ox_s:2d}  じゃんけん:{rps_s:2d} | 合計:{tot_s:2d}/48")

        summary_rows.append(
            {
                "名前": student_label,
                "自販機": vm_s,
                "oxゲーム": ox_s,
                "じゃんけん": rps_s,
                "合計": tot_s,
                "自販機:理由": vm_r,
                "oxゲーム:理由": ox_r,
                "じゃんけん:理由": rps_r,
                "要確認": needs_rev,
                "Colab URL": item["colab_url"],
                "ファイル作成日": item["created_at"],
            }
        )
        gas_results.append(
            {
                "student": student_label,
                "file_id": item["file_id"],
                "scores": {"VM": vm_s, "OX": ox_s, "RPS": rps_s},
                "total_score": tot_s,
                "reasons": {"VM": vm_r, "OX": ox_r, "RPS": rps_r},
                "needs_review": needs_rev,
                "colab_url": item["colab_url"],
                "created_at": item["created_at"],
            }
        )
        if item["file_id"]:
            graded_map[item["file_id"]] = {"year": year, "student": student_label, "total_score": tot_s}

    # Save local CSV backup
    sheet_title = f"{year}年度_Python課題_採点結果"
    out_csv = REPO_ROOT / "output" / f"{sheet_title}.csv"
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["名前", "自販機", "oxゲーム", "じゃんけん", "合計", "自販機:理由", "oxゲーム:理由", "じゃんけん:理由", "要確認", "Colab URL", "ファイル作成日"]
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(summary_rows)

    history["graded_files"] = graded_map
    _save_history(history)
    print(f"  -> ローカルCSVバックアップ保存完了: {out_csv}")

    # STEP 3: Push to Google Spreadsheet via GAS Bridge
    if gas_url and not args.local_dir:
        print(f"[3/3] Googleスプレッドシート『{sheet_title}』を自動生成＆共有中...")
        try:
            resp = requests.post(
                gas_url,
                json={
                    "action": "write_results",
                    "sheet_title": sheet_title,
                    "share_emails": share_emails,
                    "results": gas_results,
                },
                timeout=60,
            )
            gdata = resp.json()
            if gdata.get("ok"):
                sheet_url = gdata.get("spreadsheet_url", "")
                print("✅ 完了しました！Googleスプレッドシートが自動生成・共有されました：")
                if gdata.get("shared_with"):
                    print(f"   自動共有先: {', '.join(gdata['shared_with'])}")
                print(f"   👉 {sheet_url}")
                if sheet_url:
                    try:
                        webbrowser.open(sheet_url)
                    except Exception:
                        pass
            else:
                print(f"⚠ スプレッドシート出力エラー: {gdata.get('error')}", file=sys.stderr)
        except Exception as exc:
            print(f"⚠ スプレッドシート通信エラー: {exc}", file=sys.stderr)

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return _run_annual(args)
    if args.command == "grade":
        res = grade_notebook(notebook_path=args.notebook, model_name=args.model)
        save_json_report(res, args.out)
        print(f"Grading complete -> {args.out} (score={res.get('total_score', res.get('score'))})")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
