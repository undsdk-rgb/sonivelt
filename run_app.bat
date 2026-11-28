@echo off
setlocal EnableDelayedExpansion
title Sonivelt Windows Audio Receiver

:: ============================================================================
:: Sonivelt Windows Audio Receiver - Windows Batch Launcher (run_app.bat)
:: ============================================================================
:: Features:
:: 1. Double-clickable directly from Windows Explorer (sets working directory).
:: 2. Robust Python runtime auto-detection:
::    - Local .venv (pythonw.exe / python.exe)
::    - Local venv (pythonw.exe / python.exe)
::    - Active %VIRTUAL_ENV%
::    - System PATH (where.exe python.exe / pythonw.exe)
::    - uv Python runtime (uv python find)
::    - Windows Python Launcher (py.exe / pyw.exe)
:: 3. Mode Selection:
::    - Default: Silent execution with pythonw.exe (System Tray icon, no CMD window).
::    - Console mode: Active if --console, --headless, --no-tray, -h, --help, or
::      if AIRPLAY_HEADLESS=1 or AIRPLAY_CONSOLE=1 is set.
:: 4. Full argument forwarding (%*) to sonivelt.main (stripping --console).
:: 5. Dependency preflight verification:
::    - Alerts user if packages are missing and instructs how to setup venv / pip.
:: 6. Graceful error handling: pauses on fatal error so the console window does
::    not vanish before the user can read the diagnostic message.
:: ============================================================================

:: 1. Set working directory to the directory containing this batch script
cd /d "%~dp0"

:: 2. Parse arguments and check if console mode was requested
set "CONSOLE_MODE=0"
set "FORWARD_ARGS=%*"

:: Check environment variables for headless/console
if defined AIRPLAY_HEADLESS if not "%AIRPLAY_HEADLESS%"=="0" set "CONSOLE_MODE=1"
if defined AIRPLAY_CONSOLE if not "%AIRPLAY_CONSOLE%"=="0" set "CONSOLE_MODE=1"
if defined HEADLESS if not "%HEADLESS%"=="0" set "CONSOLE_MODE=1"

:parse_args_loop
if "%~1"=="" goto :parse_args_done
if /i "%~1"=="/?" (
    set "CONSOLE_MODE=1"
    set "FORWARD_ARGS=--help"
)
if /i "%~1"=="--console" set "CONSOLE_MODE=1"
if /i "%~1"=="--headless" set "CONSOLE_MODE=1"
if /i "%~1"=="--no-tray" set "CONSOLE_MODE=1"
if /i "%~1"=="-h" set "CONSOLE_MODE=1"
if /i "%~1"=="--help" set "CONSOLE_MODE=1"
shift
goto :parse_args_loop
:parse_args_done

:: Strip --console from forwarded arguments so sonivelt.main does not reject it
if defined FORWARD_ARGS set "FORWARD_ARGS=!FORWARD_ARGS:--console=!"

:: 3. Detect Python Runtime
set "PYTHON_EXE="
set "PYTHONW_EXE="
set "ENV_NAME=none"

:: Priority 1: Local .venv
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
    set "ENV_NAME=.venv"
    if exist "%~dp0.venv\Scripts\pythonw.exe" (
        set "PYTHONW_EXE=%~dp0.venv\Scripts\pythonw.exe"
    )
    goto :runtime_resolved
)

:: Priority 2: Local venv
if exist "%~dp0venv\Scripts\python.exe" (
    set "PYTHON_EXE=%~dp0venv\Scripts\python.exe"
    set "ENV_NAME=venv"
    if exist "%~dp0venv\Scripts\pythonw.exe" (
        set "PYTHONW_EXE=%~dp0venv\Scripts\pythonw.exe"
    )
    goto :runtime_resolved
)

:: Priority 3: Active VIRTUAL_ENV
if defined VIRTUAL_ENV (
    if exist "%VIRTUAL_ENV%\Scripts\python.exe" (
        set "PYTHON_EXE=%VIRTUAL_ENV%\Scripts\python.exe"
        set "ENV_NAME=virtual_env"
        if exist "%VIRTUAL_ENV%\Scripts\pythonw.exe" (
            set "PYTHONW_EXE=%VIRTUAL_ENV%\Scripts\pythonw.exe"
        )
        goto :runtime_resolved
    )
)

:: Priority 4: System PATH python.exe / pythonw.exe
for /f "delims=" %%I in ('where python.exe 2^>nul') do (
    if not defined PYTHON_EXE (
        set "PYTHON_EXE=%%I"
        set "ENV_NAME=system"
    )
)
for /f "delims=" %%I in ('where pythonw.exe 2^>nul') do (
    if not defined PYTHONW_EXE (
        set "PYTHONW_EXE=%%I"
    )
)
if defined PYTHON_EXE goto :runtime_resolved

:: Priority 5: uv Python runtime (if uv is installed)
for /f "delims=" %%I in ('uv python find 2^>nul') do (
    if not defined PYTHON_EXE if exist "%%~fI" (
        set "PYTHON_EXE=%%~fI"
        set "ENV_NAME=uv"
    )
)
if defined PYTHON_EXE goto :runtime_resolved

:: Priority 6: Windows Python Launcher py.exe / pyw.exe
for /f "delims=" %%I in ('where py.exe 2^>nul') do (
    if not defined PYTHON_EXE (
        set "PYTHON_EXE=%%I"
        set "ENV_NAME=py_launcher"
    )
)
for /f "delims=" %%I in ('where pyw.exe 2^>nul') do (
    if not defined PYTHONW_EXE (
        set "PYTHONW_EXE=%%I"
    )
)
if defined PYTHON_EXE goto :runtime_resolved

:: If no Python was found anywhere
goto :err_no_python

:runtime_resolved
:: If pythonw.exe was not found, fallback to python.exe
if not defined PYTHONW_EXE (
    set "PYTHONW_EXE=%PYTHON_EXE%"
)

:: 4. Verify Python execution and dependencies
"%PYTHON_EXE%" -c "import sys; exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    goto :err_python_version
)

:: Dependency preflight check
"%PYTHON_EXE%" -c "import sys, sonivelt, pystray, PIL, zeroconf, sounddevice, cryptography; sys.exit(0)" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    goto :err_missing_deps
)

:: 5. Execution
if "%CONSOLE_MODE%"=="1" goto :exec_console

:exec_tray
:: Run silently in background with pythonw.exe (System Tray + Mini Media Controller)
start "" "%PYTHONW_EXE%" -m sonivelt.main !FORWARD_ARGS!
start "" "%PYTHONW_EXE%" "%~dp0scripts\media_controller.py"
if %ERRORLEVEL% NEQ 0 (
    echo [ERRO] Falha ao iniciar processo em segundo plano [%PYTHONW_EXE%].
    goto :fatal_pause
)
:: Immediately close CMD window for clean Explorer double-click experience
exit /b 0

:exec_console
:: Run attached to console
echo [Sonivelt] Iniciando em modo console...
"%PYTHON_EXE%" -m sonivelt.main !FORWARD_ARGS!
set "APP_EXIT=%ERRORLEVEL%"
if %APP_EXIT% NEQ 0 (
    echo.
    echo [ERRO] O Sonivelt encerrou com codigo de erro %APP_EXIT%.
    goto :fatal_pause
)
exit /b %APP_EXIT%

:: ============================================================================
:: Error Handlers with Helpful Diagnostics & Pause
:: ============================================================================

:err_no_python
echo ==============================================================================
echo [ERRO] Python 3 nao foi encontrado no sistema ou PATH!
echo ==============================================================================
echo O Sonivelt requer Python 3.10 ou superior para executar.
echo.
echo Opcoes de instalacao recomendadas:
echo   1. Via winget: winget install Python.Python.3.12
echo   2. Download oficial: https://www.python.org/downloads/
echo.
echo Certifique-se de marcar a opcao "Add python.exe to PATH" durante a instalacao.
echo ==============================================================================
goto :fatal_pause

:err_python_version
echo ==============================================================================
echo [ERRO] Versao do Python incompativel!
echo ==============================================================================
echo O Sonivelt requer Python 3.10 ou mais recente.
echo Runtime detectado: %PYTHON_EXE%
echo.
echo Por favor, atualize o Python:
echo   winget install Python.Python.3.12
echo ==============================================================================
goto :fatal_pause

:err_missing_deps
echo ==============================================================================
echo [AVISO] Dependencias do Sonivelt nao encontradas!
echo ==============================================================================
echo O ambiente Python detectado (%ENV_NAME%: %PYTHON_EXE%)
echo nao possui todas as dependencias necessarias instaladas (pystray, Pillow,
echo zeroconf, sounddevice, cryptography).
echo.
echo Para instalar as dependencias automaticamente:
echo.
echo   Opcao A (Ambiente Virtual recomendado):
echo       python -m venv .venv
echo       .venv\Scripts\pip install -r requirements.txt
echo.
echo   Opcao B (Instalacao direta no ambiente atual):
echo       "%PYTHON_EXE%" -m pip install -r requirements.txt
echo.
echo   Opcao C (Se utilizar a ferramenta uv):
echo       uv venv
echo       uv pip install -r requirements.txt
echo ==============================================================================
goto :fatal_pause

:fatal_pause
echo.
echo Pressione qualquer tecla para fechar esta janela...
pause >nul
exit /b 1
