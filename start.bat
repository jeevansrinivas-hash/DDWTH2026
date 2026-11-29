@echo off
setlocal
cd /d "%~dp0"
title Octo

rem  Double-click this file to install everything and start Octo with your webcam.
rem  Uses the Iriun phone webcam by default (open the Iriun app on the phone and the laptop first).
rem  Optional: pass another camera, e.g.  start.bat 0   start.bat auto   or  start.bat sim  for the simulator.

echo.
echo  ===  Octo one-click start  ===
echo.

rem ---- camera choice -----------------------------------------------------------
if not "%~1"=="" set "JARVIS_CAMERA=%~1"
if not defined JARVIS_CAMERA set "JARVIS_CAMERA=iriun"
echo  Camera: %JARVIS_CAMERA%

rem ---- uv: installs Python and the backend packages --------------------------------
where uv >nul 2>nul
if not errorlevel 1 goto have_uv
echo  Installing uv, the Python package manager. This only happens once...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 goto no_uv
:have_uv

rem ---- Node.js: builds the web page -----------------------------------------------
where npm >nul 2>nul
if errorlevel 1 goto no_node

rem ---- 1. backend packages --------------------------------------------------------
echo.
echo  [1/3] Python packages. The first time this includes the GPU vision packages, about 3 GB...
pushd backend
set "UVX=--extra vision"
call uv sync %UVX%
if not errorlevel 1 goto py_ok
echo.
echo  The GPU vision packages didn't install, see the error above. Carrying on without them:
echo  the online detector still works if your .env has an API key.
set "UVX="
call uv sync
if errorlevel 1 goto fail_pop
:py_ok
call uv run %UVX% python -c "from jarvis.vision.detector import gpu_device; d, n = gpu_device(); print('  GPU:', n if d != 'cpu' else 'not used, ' + n)"
popd

rem ---- 2. web page ----------------------------------------------------------------
echo.
echo  [2/3] Building the web page...
pushd frontend
if exist node_modules goto built_deps
call npm install
if errorlevel 1 goto fail_pop
:built_deps
call npm run build
if errorlevel 1 goto fail_pop
popd

rem ---- 3. run ---------------------------------------------------------------------
echo.
echo  [3/3] Starting Octo. Your browser opens at http://127.0.0.1:8000 in a few seconds.
echo        Close this window to stop Octo.
echo.
start "" /b cmd /c "timeout /t 8 /nobreak >nul & start http://127.0.0.1:8000"
pushd backend
call uv run %UVX% jarvis
popd
goto end

:no_uv
echo.
echo  Could not install uv automatically. Install it from https://docs.astral.sh/uv/ and run this again.
goto end

:no_node
echo.
echo  Node.js is missing. Install the LTS version from https://nodejs.org and run this again.
goto end

:fail_pop
popd
echo.
echo  Something went wrong above. Scroll up to see the error.

:end
echo.
pause
