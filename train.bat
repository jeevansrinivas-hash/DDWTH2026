@echo off
setlocal
cd /d "%~dp0"
title Octo - train parts detector

rem  Double-click to train your own parts detector on the GPU from the photos saved in the app
rem  (Training photos panel). Options pass through, e.g.  train.bat --epochs 150  or  train.bat --model yolo11n.pt

echo.
echo  ===  Training your parts detector  ===
echo  Usually 15 to 40 minutes on a laptop RTX GPU. Keep this window open.
echo  You can keep using Octo meanwhile, but it will be slower while the GPU is busy.
echo.
where uv >nul 2>nul
if errorlevel 1 goto no_uv
pushd backend
call uv run --extra vision python ..\tools\train_detector.py %*
popd
goto end

:no_uv
echo  Run start.bat once first, it installs everything training needs.

:end
echo.
pause
