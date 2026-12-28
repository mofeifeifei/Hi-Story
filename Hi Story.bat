@echo off
chcp 65001 >nul
title Hi Story · 正在启动
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "URL_FILE=data\logs\server.url"
set "VENV_DIR=.venv"
set "PYTHON_CONSOLE=%VENV_DIR%\Scripts\python.exe"
set "PYTHON_WINDOW=%VENV_DIR%\Scripts\pythonw.exe"

echo.
echo ==========================================
echo   Hi Story · 长篇小说创作工作台
echo ==========================================
echo.
echo [1/3] 正在检查 Python 运行环境与依赖...

call :ensure_runtime
if errorlevel 1 (
  echo.
  echo [失败] 启动未能完成，请查看上方提示信息。
  pause
  exit /b 1
)

echo [2/3] 正在清理旧进程并启动本地服务...
call :shutdown_running_servers

del /q "%URL_FILE%" >nul 2>nul
start "" "%PYTHON_WINDOW%" main.py web --no-browser

echo [3/3] 正在等待本地服务就绪...
set "URL="
for /l %%i in (1,1,60) do (
  call :find_running_server
  if not "!URL!"=="" goto open_url
  ping -n 2 127.0.0.1 >nul
)

echo.
echo [失败] Hi Story 本地服务启动超时或失败。
echo        请查看日志：data\logs\startup.log
echo.
pause
exit /b 1

:open_url
echo.
echo [完成] 服务已就绪：!URL!
echo        正在打开浏览器，本窗口即将自动关闭...
start "" "!URL!"
exit /b 0

:shutdown_running_servers
powershell -NoProfile -ExecutionPolicy Bypass -Command "$root=(Resolve-Path '.').Path.TrimEnd('\'); $stopped=$false; if(Test-Path 'data/logs/server.url'){ $lines=Get-Content 'data/logs/server.url'; $url=($lines | Where-Object { $_ -match '^https?://' } | Select-Object -First 1); $token=(($lines | Where-Object { $_ -like 'token=*' } | Select-Object -First 1) -replace '^token=',''); if($url -and $token){ try { $h=Invoke-RestMethod -Uri ($url.TrimEnd('/') + '/api/health') -TimeoutSec 1; if($h.ok){ Invoke-RestMethod -Uri ($url.TrimEnd('/') + '/api/shutdown') -Method Post -Headers @{ 'X-HiStory-Token'=$token } -TimeoutSec 1 | Out-Null; $stopped=$true; Start-Sleep -Milliseconds 350 } } catch {} } }; if(-not $stopped){ $ports=@(); foreach($line in (netstat -ano -p tcp)){ if($line -match '^\s*TCP\s+127\.0\.0\.1:(\d+)\s+\S+\s+LISTENING\s+\d+\s*$'){ $p=[int]$matches[1]; if($p -ge 8765 -and $p -le 8814 -and -not $ports.Contains($p)){ $ports += $p } } }; foreach($p in $ports){ try { $h=Invoke-RestMethod -Uri ('http://127.0.0.1:' + $p + '/api/health') -TimeoutSec 1; if($h.ok -and $h.data.service -eq 'hi-story' -and ([string]$h.data.root).TrimEnd('\') -ieq $root -and [int]$h.data.pid -gt 0){ Stop-Process -Id ([int]$h.data.pid) -Force -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 250 } } catch {} } }" >nul 2>nul
exit /b 0

:find_running_server
set "URL="
if exist "%URL_FILE%" (
  for /f "usebackq delims=" %%U in ("%URL_FILE%") do if not defined URL set "URL=%%U"
)
exit /b 0

:ensure_runtime
if not exist "requirements.txt" (
  echo [错误] 缺少 requirements.txt，无法检查依赖。
  exit /b 1
)

set "VENV_READY="
if exist "%PYTHON_CONSOLE%" (
  "%PYTHON_CONSOLE%" -c "import sys; raise SystemExit(0 if not sys.version_info[:2] < (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 set "VENV_READY=1"
)

if not defined VENV_READY (
  call :find_bootstrap_python
  if not defined BOOTSTRAP_PYTHON (
    echo [错误] 未找到 Python 3.10 及以上版本。
    echo        请先安装 Python 3.10+ 并勾选「Add Python to PATH」后重试。
    exit /b 1
  )

  if exist "%VENV_DIR%" (
    echo        检测到旧虚拟环境异常，正在重建...
    rmdir /s /q "%VENV_DIR%"
    if exist "%VENV_DIR%" (
      echo [错误] 无法清理旧虚拟环境，请关闭占用程序后重试。
      exit /b 1
    )
  ) else (
    echo        首次启动：正在创建本地 Python 虚拟环境...
  )

  "!BOOTSTRAP_PYTHON!" !BOOTSTRAP_ARGS! -m venv "%VENV_DIR%"
  if errorlevel 1 (
    echo [错误] 创建虚拟环境失败。
    exit /b 1
  )
  if not exist "%PYTHON_CONSOLE%" (
    echo [错误] 虚拟环境创建不完整。
    exit /b 1
  )
)

if not exist "%PYTHON_WINDOW%" set "PYTHON_WINDOW=%PYTHON_CONSOLE%"
"%PYTHON_CONSOLE%" -c "import requests, docx" >nul 2>nul
if errorlevel 1 (
  echo        首次启动：正在安装运行依赖（requests / python-docx），请稍候...
  "%PYTHON_CONSOLE%" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络连接后重试。
    exit /b 1
  )
)
exit /b 0

:find_bootstrap_python
set "BOOTSTRAP_PYTHON="
set "BOOTSTRAP_ARGS="
if not defined BOOTSTRAP_PYTHON for /f "delims=" %%P in ('where python 2^>nul') do call :consider_python "%%P"
if not defined BOOTSTRAP_PYTHON (
  py -3 -c "import sys; raise SystemExit(0 if not sys.version_info[:2] < (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 (
    set "BOOTSTRAP_PYTHON=py"
    set "BOOTSTRAP_ARGS=-3"
  )
)
exit /b 0

:consider_python
if defined BOOTSTRAP_PYTHON exit /b 0
"%~1" -c "import sys; raise SystemExit(0 if not sys.version_info[:2] < (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "BOOTSTRAP_PYTHON=%~1"
exit /b 0
