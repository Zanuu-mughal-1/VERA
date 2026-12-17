@echo off
cd /d "%~dp0"
set "PYTHON=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
"%PYTHON%" -B -c "from frontend.web_app import app; from werkzeug.serving import make_server; import webbrowser; server=make_server('127.0.0.1',0,app,threaded=True); url='http://127.0.0.1:'+str(server.server_port)+'/static/site/index.html'; print('VERA is running at',url,'Press Ctrl+C to stop.'); webbrowser.open(url); server.serve_forever()"
if errorlevel 1 pause
