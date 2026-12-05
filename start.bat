@echo off
cd /d "%~dp0."
where python >nul 2>&1 && (
  python run.py
) || (
  py -3 run.py
)
