@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
set PY=python
where python >nul 2>nul || set PY="C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe"
%PY% -X utf8 -W ignore "%~dp0体检.py"
