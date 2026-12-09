# 编码要求：本文件必须保存为 UTF-8 with BOM，否则 Windows PowerShell 5.1 会按 GBK 解析并报语法错误。
# 停止占用指定端口的服务进程
# 用法：powershell -ExecutionPolicy Bypass -File scripts\stop.ps1 [-Port 8020]
param([int]$Port = 8020)

$conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $conns) {
    Write-Host "端口 $Port 上没有正在监听的服务。" -ForegroundColor DarkGray
    exit 0
}

$pids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
foreach ($procId in $pids) {
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($proc) {
        Write-Host "停止进程 $($proc.ProcessName) (PID=$procId)" -ForegroundColor Yellow
        Stop-Process -Id $procId -Force
    }
}
Write-Host "已停止端口 $Port 上的服务。" -ForegroundColor Green
