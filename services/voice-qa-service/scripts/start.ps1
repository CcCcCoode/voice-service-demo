# 编码要求：本文件必须保存为 UTF-8 with BOM，否则 Windows PowerShell 5.1 会按 GBK 解析并报语法错误。
# 启动小智语音问答服务（Windows PowerShell）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\start.ps1 [-Port 8020] [-Dev]
param(
    [int]$Port = 8020,
    [string]$Listen = "127.0.0.1",
    [switch]$Dev
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$candidates = @(
    (Join-Path $root ".venv\Scripts\python.exe"),
    (Join-Path (Split-Path -Parent (Split-Path -Parent $root)) "xiaozhi-esp32-server\.venv\Scripts\python.exe")
)
$python = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $python) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $python = $cmd.Source }
}
if (-not $python) {
    throw "未找到 Python。请先执行：python -m venv .venv 然后 .venv\Scripts\pip install -r requirements.txt"
}

if (-not (Test-Path (Join-Path $root ".env"))) {
    Write-Host "[warn] 未找到 .env，将使用默认配置（没有 LLM key 时自动走规则引擎）" -ForegroundColor Yellow
}

Write-Host "解释器 : $python"
Write-Host "演示页 : http://${Listen}:$Port/"
Write-Host "接口文档: http://${Listen}:$Port/docs"
Write-Host "健康检查: http://${Listen}:$Port/api/v1/health"
Write-Host ""

$env:HOST = $Listen
$env:PORT = "$Port"

# 统一控制台编码：Windows PowerShell 5.1 默认按系统代码页解释输出，
# 中文日志会显示成乱码，这里统一成 UTF-8（与日志文件编码一致）。
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$env:PYTHONIOENCODING = "utf-8"

# 端口占用检查：避免第二次启动时报一堆 uvicorn 的 WinError 10048
if (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue) {
    $listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($listening) {
        Write-Host "[warn] 端口 $Port 已被占用，服务可能已经在运行：http://${Listen}:$Port/" -ForegroundColor Yellow
        Write-Host "       如需重启，请先执行：powershell -ExecutionPolicy Bypass -File scripts\stop.ps1 -Port $Port" -ForegroundColor Yellow
        exit 1
    }
}

$uvArgs = @("-m", "uvicorn", "app.main:app", "--host", $Listen, "--port", "$Port")
if ($Dev) { $uvArgs += @("--reload", "--log-level", "debug") }
& $python @uvArgs
