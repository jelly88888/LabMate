@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
uv run --frozen --offline python -m labmate.training check || goto :error
uv run --frozen --offline python -m labmate.training run --task dsp13-corrected || goto :error
uv run --frozen --offline python -m labmate.training group --task mcu-led-normal || goto :error
echo CPU smoke checks finished. No training updates.
if not "%~1"=="--ci" pause
exit /b 0
:error
echo Check uv and run uv sync --locked before offline use.
if not "%~1"=="--ci" pause
exit /b 1
