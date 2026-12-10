@echo off
rem One-click wrapper for collect_forensics.ps1 (read-only evidence collection).
rem Recommended: right-click this .bat -> "Run as administrator" for full collection.
rem Output: forensics_<COMPUTERNAME>_<timestamp>\ folder + same-name .zip next to this script.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0collect_forensics.ps1" %*
echo.
pause