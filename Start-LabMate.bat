@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
where uv >nul 2>&1 || goto :needuv
echo [LabMate] 检查 Python 依赖，首次安装需要联网，请稍候。
uv sync --locked --inexact || goto :failure
".venv\Scripts\python.exe" "scripts\frontend_current.py" && goto :launch
where npm.cmd >nul 2>&1 || goto :neednode
echo [LabMate] 构建新版工作台。
pushd frontend
call npm.cmd ci --no-audit --no-fund || goto :failure
call npm.cmd run build || goto :failure
popd
:launch
".venv\Scripts\python.exe" "scripts\launch.py" || goto :failure
exit /b 0
:needuv
echo 请先安装 uv 和 Python 3.11 或更高版本，重新打开本文件。
goto :failure
:neednode
echo 首次构建需要 Node.js 22.12 或更新版本和 npm。
:failure
echo 启动失败，请检查上面的错误信息。
pause
exit /b 1
