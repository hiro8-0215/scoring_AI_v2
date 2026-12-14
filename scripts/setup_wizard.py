"""Interactive first-time setup wizard for scoring_AI (GAS Bridge + Local WASI/AI)."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import webbrowser
import requests
import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
GAS_CODE_PATH = REPO_ROOT / "gas" / "Code.gs"
LOCAL_SETTINGS_PATH = REPO_ROOT / "config" / "settings.local.yaml"


def _copy_to_clipboard(text: str) -> bool:
    try:
        proc = subprocess.Popen(["clip"], stdin=subprocess.PIPE)
        proc.communicate(text.encode("utf-16le"))
        return proc.returncode == 0
    except Exception:
        return False


def _load_existing() -> dict:
    if LOCAL_SETTINGS_PATH.exists():
        try:
            return yaml.safe_load(LOCAL_SETTINGS_PATH.read_text(encoding="utf-8")) or {}
        except Exception:
            pass
    return {}


def main() -> int:
    print("=" * 72)
    print(" Python課題 自動採点AI — 初回セットアップウィザード")
    print("=" * 72)
    print()

    existing = _load_existing()

    # Step 1: Copy gas/Code.gs to clipboard & guide GAS Web App deployment
    gas_code = GAS_CODE_PATH.read_text(encoding="utf-8") if GAS_CODE_PATH.exists() else ""
    copied = _copy_to_clipboard(gas_code) if gas_code else False

    print("[STEP 1] Google Apps Script (GAS) ブリッジの作成（初回1回のみ）")
    if copied:
        print("  ✔ gas/Code.gs の中身をクリップボードに自動コピーしました！")
    else:
        print(f"  ※ {GAS_CODE_PATH} を開いて全文をコピーしてください。")
    print("  1. 課題を配布するGoogleアカウントで https://script.google.com/home を開く")
    print("  2. 「＋ 新しいプロジェクト」→ 既存コードを消して Ctrl+V で貼り付け → 保存 (Ctrl+S)")
    print("  3. 右上「デプロイ」→「新しいデプロイ」→ 種類「ウェブアプリ」")
    print("     - 次のユーザーとして実行: 自分")
    print("     - アクセスできるユーザー: 全員")
    print("  4. 発行されたURL (https://script.google.com/macros/s/.../exec) をコピー")
    print()

    if not existing.get("gas_bridge_url"):
        open_ans = input("今すぐブラウザで Google Apps Script を開きますか？ [Y/n]: ").strip().lower()
        if open_ans in ("", "y", "yes"):
            try:
                webbrowser.open("https://script.google.com/home")
            except Exception:
                pass
            print()

    # Step 2: Input GAS Web App URL
    cur_url = str(existing.get("gas_bridge_url") or "").strip()
    prompt_url = f"GASウェブアプリURL [{cur_url}]: " if cur_url else "GASウェブアプリURL (https://script.google.com/macros/s/.../exec): "
    in_url = input(prompt_url).strip()
    gas_url = in_url or cur_url

    # Step 3: Input share emails
    cur_emails = existing.get("share_result_with_emails") or []
    cur_email_str = ", ".join(cur_emails)
    print()
    print("[STEP 2] 採点結果スプレッドシートを自動共有するメールアドレス（複数可・カンマ区切り）")
    print("  ※ プライベート用・研究室用などを複数書くと全員に自動で編集権限が付与されます")
    prompt_em = f"共有先メアド [{cur_email_str}]: " if cur_email_str else "共有先メアド (例: personal@gmail.com, lab@cit.ac.jp): "
    in_em = input(prompt_em).strip()
    if in_em:
        share_emails = [x.strip() for x in in_em.replace(";", ",").split(",") if x.strip()]
    else:
        share_emails = list(cur_emails)

    # Save settings.local.yaml
    settings = {
        "gas_bridge_url": gas_url,
        "share_result_with_emails": share_emails,
        "default_model": existing.get("default_model", "smart-hybrid"),
        "file_query": existing.get("file_query", "auto"),
        "filter": existing.get("filter", {"created_within_days": 300, "skip_already_graded": True}),
    }
    LOCAL_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_SETTINGS_PATH.write_text(
        yaml.safe_dump(settings, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    print()
    print(f"✔ 設定を保存しました: {LOCAL_SETTINGS_PATH}")

    # Step 4: Live connection test (ping)
    if gas_url:
        print()
        print("[STEP 3] GASブリッジへの接続テストを実行中...")
        try:
            resp = requests.post(gas_url, json={"action": "ping"}, timeout=20)
            data = resp.json()
            if data.get("ok"):
                print(f"✅ 接続成功！ (対象年度: {data.get('year')}年度 / 自動検索プレフィックス: {data.get('default_prefix')})")
            else:
                print(f"⚠ 接続応答エラー: {data.get('error')}")
        except Exception as exc:
            print(f"⚠ 接続テスト失敗: {exc}")
            print("  ※ URLが正しいか、デプロイ時のアクセス権限が「全員」になっているか確認してください。")

    print()
    print("=" * 72)
    print(" セットアップ完了！以降は年に1回 Run.cmd をダブルクリックするだけです。")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())
