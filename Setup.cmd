@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================================
echo  Python課題 自動採点AI — 初回セットアップ (1回のみ実行)
echo ============================================================================
echo.

REM 1. Python確認
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10以上がインストールされていません。
    echo         https://www.python.org/downloads/ からインストール後に再実行してください。
    pause
    exit /b 1
)

REM 2. 依存パッケージ導入
echo [1/3] 必要なPythonパッケージをインストールしています...
python -m pip install -e . --quiet
if errorlevel 1 (
    echo [ERROR] パッケージのインストールに失敗しました。
    pause
    exit /b 1
)

REM 3. ポータブルローカルAIランタイム (LFM3-1.7B + Ollama) の自動準備
echo [2/3] ポータブルローカルAI (LFM3-1.7B) を準備しています...
powershell -ExecutionPolicy Bypass -File "%~dp0scripts\setup_ai_runtime.ps1"

REM 4. 対話式ウィザード（GASコード自動コピー・URL登録・メアド設定・接続テスト）
echo [3/3] GASブリッジ＆共有先メアドの設定ウィザードを起動します...
set PYTHONPATH=%~dp0src
python "%~dp0scripts\setup_wizard.py"

echo.
pause
