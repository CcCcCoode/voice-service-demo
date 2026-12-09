<#
.SYNOPSIS
    启动 / 停止 xiaozhi-esp32-server 原项目服务（WebSocket 8000 + HTTP/OTA 8003）与 ASR/TTS REST 验证服务（8010）。
    服务以后台方式启动（无控制台窗口），日志写入 services\voice-dialog-service\logs\。

.EXAMPLE
    powershell -File .\services/voice-dialog-service\start_services.ps1
    powershell -File .\services/voice-dialog-service\start_services.ps1 -Stop
#>
param(
    [switch]$Stop,
    [int]$WsPort = 8000,
    [int]$HttpPort = 8003,
    [int]$RestPort = 8010,
    [int]$TimeoutSeconds = 180
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Venv = Join-Path $RepoRoot "xiaozhi-esp32-server\.venv\Scripts\python.exe"
$ServerDir = Join-Path $RepoRoot "xiaozhi-esp32-server\main\xiaozhi-server"
$RestDir = $PSScriptRoot
$LogDir = Join-Path $RestDir "logs"
$ServerLog = Join-Path $LogDir "xiaozhi-server.log"
$RestLog = Join-Path $LogDir "rest-service.log"

function Get-ServicePids {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue | Where-Object {
        $_.ExecutablePath -eq $Venv -and $_.CommandLine -and (
            ($_.CommandLine -like "*app.py*") -or
            ($_.CommandLine -like "*voice_service:app*")
        )
    } | Select-Object -ExpandProperty ProcessId
}

function Start-BackgroundProcess([string]$CommandLine, [string]$WorkDir) {
    $startup = ([wmiclass]"Win32_ProcessStartup").CreateInstance()
    $startup.ShowWindow = 0
    $result = ([wmiclass]"Win32_Process").Create($CommandLine, $WorkDir, $startup)
    if ($result.ReturnValue -ne 0) {
        throw "启动进程失败（Win32_Process.Create 返回 $($result.ReturnValue)）: $CommandLine"
    }
    return [int]$result.ProcessId
}

function Test-HttpOk([string]$Url) {
    try {
        $resp = Invoke-WebRequest -Uri $Url -TimeoutSec 5 -UseBasicParsing
        return ($resp.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Wait-Http([string]$Url, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-HttpOk $Url) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

if ($Stop) {
    $pids = @(Get-ServicePids)
    if ($pids.Count -gt 0) {
        foreach ($procId in $pids) {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        }
        Write-Host "已停止服务进程: $($pids -join ', ')" -ForegroundColor Yellow
    } else {
        Write-Host "没有发现相关服务进程。" -ForegroundColor DarkYellow
    }
    return
}

if (-not (Test-Path $Venv)) {
    throw "找不到 venv 解释器: $Venv（请先按 README.md 中「部署复现」完成环境准备）"
}
if (-not (Test-Path (Join-Path $ServerDir "app.py"))) {
    throw "找不到原项目源码: $ServerDir"
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

Write-Host "==> 启动 xiaozhi-esp32-server 原项目（WebSocket $WsPort / HTTP $HttpPort），后台运行" -ForegroundColor Cyan
$serverCmd = 'cmd.exe /c ""' + $Venv + '" -u app.py >> "' + $ServerLog + '" 2>&1"'
$null = Start-BackgroundProcess $serverCmd $ServerDir

Write-Host "==> 启动 ASR/TTS REST 验证服务（$RestPort），后台运行" -ForegroundColor Cyan
$restCmd = 'cmd.exe /c ""' + $Venv + '" -u -m uvicorn voice_service:app --host 127.0.0.1 --port ' + $RestPort + ' >> "' + $RestLog + '" 2>&1"'
$null = Start-BackgroundProcess $restCmd $RestDir

Write-Host "==> 等待服务就绪（最长 $TimeoutSeconds 秒，首次启动需加载 VAD/ASR 模型）" -ForegroundColor Cyan
$restOk = Wait-Http "http://127.0.0.1:$RestPort/api/v1/health" $TimeoutSeconds
$otaOk = Wait-Http "http://127.0.0.1:$HttpPort/xiaozhi/ota/" $TimeoutSeconds

Write-Host ""
Write-Host "================ 服务地址 ================" -ForegroundColor Green
Write-Host ("ASR/TTS REST 服务 : http://127.0.0.1:{0}" -f $RestPort)
Write-Host ("接口文档(docs)    : http://127.0.0.1:{0}/docs" -f $RestPort)
Write-Host ("健康检查          : http://127.0.0.1:{0}/api/v1/health" -f $RestPort)
Write-Host ("指标              : http://127.0.0.1:{0}/api/v1/metrics" -f $RestPort)
Write-Host ("原项目 WebSocket  : ws://127.0.0.1:{0}/xiaozhi/v1/" -f $WsPort)
Write-Host ("原项目 OTA        : http://127.0.0.1:{0}/xiaozhi/ota/" -f $HttpPort)
Write-Host "==========================================" -ForegroundColor Green
Write-Host ("REST 服务: {0}    原项目 OTA: {1}" -f $(if ($restOk) { "就绪" } else { "未就绪（请查看日志）" }), $(if ($otaOk) { "就绪" } else { "未就绪（请查看日志）" }))
Write-Host ("运行日志: {0}" -f $LogDir)
Write-Host "停止服务: powershell -File .\services/voice-dialog-service\start_services.ps1 -Stop"
