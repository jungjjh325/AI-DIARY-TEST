@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0lib\tool.ps1" show_db.py
if errorlevel 1 pause
