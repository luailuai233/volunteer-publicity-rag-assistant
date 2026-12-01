param(
  [int]$ApiPort = 8002,
  [int]$FrontendPort = 5173
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot ".venv\Scripts\python.exe"
$frontendDir = Join-Path $projectRoot "frontend"
$viteExe = Join-Path $frontendDir "node_modules\.bin\vite.cmd"
$envFile = Join-Path $projectRoot ".env"

if (-not (Test-Path -LiteralPath $pythonExe)) {
  throw "未找到 $pythonExe。请先创建 .venv 并安装 Python 依赖。"
}
if (-not (Test-Path -LiteralPath $viteExe)) {
  throw "未找到前端依赖。请先在 frontend 目录执行 npm ci。"
}
if (-not (Test-Path -LiteralPath $envFile)) {
  Write-Warning "未找到 .env，将使用默认配置和离线模型。可先复制 .env.example。"
}

# Vite reads this process variable; backend settings continue to come from .env.
$env:VITE_API_BASE = "http://127.0.0.1:$ApiPort"

function Stop-ChildProcessTree {
  param([int]$Id)

  $children = Get-CimInstance Win32_Process `
    -Filter "ParentProcessId = $Id" `
    -ErrorAction SilentlyContinue
  foreach ($child in $children) {
    Stop-ChildProcessTree -Id ([int]$child.ProcessId)
  }
  Stop-Process -Id $Id -Force -ErrorAction SilentlyContinue
}

$backend = $null
$frontend = $null
try {
  $backend = Start-Process `
    -FilePath $pythonExe `
    -ArgumentList "-m", "uvicorn", "app.asgi:app", "--host", "127.0.0.1", "--port", "$ApiPort" `
    -WorkingDirectory $projectRoot `
    -NoNewWindow `
    -PassThru

  $frontend = Start-Process `
    -FilePath $viteExe `
    -ArgumentList "--host", "127.0.0.1", "--port", "$FrontendPort" `
    -WorkingDirectory $frontendDir `
    -NoNewWindow `
    -PassThru

  Write-Host ""
  Write-Host "支教团宣传助手已启动：" -ForegroundColor Green
  Write-Host "  前端: http://127.0.0.1:$FrontendPort"
  Write-Host "  API:  http://127.0.0.1:$ApiPort"
  Write-Host "  文档: http://127.0.0.1:$ApiPort/docs"
  Write-Host "按 Ctrl+C 同时停止前后端。"
  Write-Host ""

  while (-not $backend.HasExited -and -not $frontend.HasExited) {
    Start-Sleep -Milliseconds 500
  }

  if ($backend.HasExited) {
    throw "后端进程已退出，退出码：$($backend.ExitCode)"
  }
  throw "前端进程已退出，退出码：$($frontend.ExitCode)"
}
finally {
  Write-Host "正在停止前后端……"
  if ($null -ne $frontend -and -not $frontend.HasExited) {
    Stop-ChildProcessTree -Id $frontend.Id
  }
  if ($null -ne $backend -and -not $backend.HasExited) {
    Stop-ChildProcessTree -Id $backend.Id
  }
}
