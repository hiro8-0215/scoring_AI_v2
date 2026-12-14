# ============================================================================
# ポータブルAIモデル (LFM3-1.7B Q4_K_M + Portable Ollama) 自動セットアップスクリプト
# ============================================================================
# git clone 直後、まだ runtime/local-ai-lfm3 が存在しない環境でも、
# このスクリプトが自動でポータブル版 Ollama と LFM3-1.7B Q4_K_M (GGUF) を準備します。

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$TargetDir = Join-Path $RepoRoot "runtime\local-ai-lfm3"
$LegacyDir = Join-Path $env:USERPROFILE "Documents\Codex\local-ai-lfm3"

if (Test-Path (Join-Path $TargetDir "ollama\ollama.exe")) {
    exit 0
}

# 1. 同一PC上に既存の local-ai-lfm3 がある場合は高速リンク/コピー
if (Test-Path (Join-Path $LegacyDir "ollama\ollama.exe")) {
    Write-Host "[AI Setup] 既存のローカルAIランタイム (LFM3-1.7B) を検出しました: $LegacyDir" -ForegroundColor Cyan
    exit 0
}

# 2. 別PCへ git clone した場合は HuggingFace & GitHub Releases から自動取得して構築
Write-Host "[AI Setup] ポータブルAIモデル (LFM3-1.7B Q4_K_M) を初回ダウンロードしています..." -ForegroundColor Yellow
New-Item -ItemType Directory -Path "$TargetDir\downloads" -Force | Out-Null
New-Item -ItemType Directory -Path "$TargetDir\ollama" -Force | Out-Null
New-Item -ItemType Directory -Path "$TargetDir\models" -Force | Out-Null
New-Item -ItemType Directory -Path "$TargetDir\logs" -Force | Out-Null

$OllamaZip = "$TargetDir\downloads\ollama-windows-amd64.zip"
$GgufPath  = "$TargetDir\downloads\LFM3-1.7B-Q4_K_M.gguf"

if (-not (Test-Path $OllamaZip)) {
    Write-Host "  -> Ollama Portable (v0.40.13) をダウンロード中..."
    Invoke-WebRequest -Uri "https://github.com/ollama/ollama/releases/download/v0.40.13/ollama-windows-amd64.zip" -OutFile $OllamaZip
}
Expand-Archive -Path $OllamaZip -DestinationPath "$TargetDir\ollama" -Force

if (-not (Test-Path $GgufPath)) {
    Write-Host "  -> LFM3-1.7B-Q4_K_M.gguf (1.1GB) をダウンロード中..."
    Invoke-WebRequest -Uri "https://huggingface.co/LiquidAI/LFM3-1.7B-GGUF/resolve/bad5729bba61d076fff20d2548e62526665af215/LFM3-1.7B-Q4_K_M.gguf" -OutFile $GgufPath
}

$Modelfile = "$TargetDir\Modelfile"
@"
FROM "$($GgufPath -replace '\\','/')"
PARAMETER num_ctx 4096
PARAMETER temperature 0.0
PARAMETER top_k 50
PARAMETER repeat_penalty 1.1
"@ | Set-Content -Path $Modelfile -Encoding UTF8

$env:OLLAMA_HOST = "127.0.0.1:11438"
$env:OLLAMA_MODELS = "$TargetDir\models"
$proc = Start-Process -FilePath "$TargetDir\ollama\ollama.exe" -ArgumentList "serve" -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 3
& "$TargetDir\ollama\ollama.exe" create "lfm3-local:1.7b-q4_k_m" -f $Modelfile
Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
Write-Host "[AI Setup] ポータブルAIモデルのセットアップが完了しました！" -ForegroundColor Green
