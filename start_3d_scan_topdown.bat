@echo off
setlocal
rem VisionGuard lift 3D scan launcher (ASCII only: cmd mis-parses UTF-8 text in .bat files)
rem Double-click: starts the lift bridge (Uno), then Godot (lidar from the Pi).
rem When both are ready the scan starts by itself: raise to the top (full speed), then scan downward.
rem Keep a hand near the 12V plug. Press K in Godot to stop. Closing Godot stops the motor and ends the bridge.
rem Argument "dry": only check files and print the commands, start nothing.
set "ROOT=%~dp0"
set "GODOT=%USERPROFILE%\Downloads\Godot_v4.7.2-stable_win64.exe\Godot_v4.7.2-stable_win64.exe"
set "HOST=651d.local"
rem Up speed percent (100 = continuous full speed, lower = pulsed and slower) and the measured full-travel seconds at that speed.
set "UPSPEED=15"
rem UPPOWER = motor power while going up (10-100). Tested: 45 does not move the lift up (stalls); keep 100.
rem UPSPEED = up speed percent (10-100). Below 100 the motor pulses on/off, which is the only way found to go slow with enough torque.
rem UPSEC / DOWNSEC = how many seconds the motor runs up / down each time (fixed, no sensor). Max 35 up, 11 down.
rem Scan is top-to-bottom now: going up is only the homing trip (full speed, ~4.5 s + 0.5 s margin). Godot turns scan time into height with DOWNSEC, so set it to the real full-travel down time.
set "UPPOWER=100"
rem 2026-12-18: full speed (100) slammed into the top every time, so go back to 15 percent; 17.4 s at 15 percent was measured to just reach the top.
set "UPSEC=17.4"
set "DOWNSEC=6.5"

if not exist "%GODOT%" goto no_godot
where python >nul 2>nul
if errorlevel 1 goto no_python
if not exist "%ROOT%tools\lift_bridge.py" goto no_bridge

if /i "%~1"=="dry" goto dry

echo Lift 3D scan: raises to the top first, then scans downward. Keep a hand near the 12V plug.
echo Starting bridge...
start "lift bridge" cmd /c python "%ROOT%tools\lift_bridge.py" --exit-on-disconnect --up-speed %UPSPEED% --up-power %UPPOWER% --up-full %UPSEC% --down-seconds %DOWNSEC% --forget-position ^|^| pause
timeout /t 4 /nobreak >nul
echo Starting Godot (lidar from %HOST%); the scan starts when lidar and bridge are both ready.
start "" "%GODOT%" --log-file "%ROOT%tools\godot_run.log" --path "%ROOT%godot" -- --tcp --3d --host=%HOST% --auto-scan --scan-down --down-full=%DOWNSEC% --up-full=%UPSEC%
exit /b 0

:dry
echo [dry] python "%ROOT%tools\lift_bridge.py" --exit-on-disconnect --up-speed %UPSPEED% --up-power %UPPOWER% --up-full %UPSEC% --down-seconds %DOWNSEC% --forget-position
echo [dry] "%GODOT%" --log-file "%ROOT%tools\godot_run.log" --path "%ROOT%godot" -- --tcp --3d --host=%HOST% --auto-scan --scan-down --down-full=%DOWNSEC% --up-full=%UPSEC%
exit /b 0

:no_godot
echo [ERROR] Godot not found: %GODOT%
pause
exit /b 1
:no_python
echo [ERROR] python not found. Install Python and add it to PATH.
pause
exit /b 1
:no_bridge
echo [ERROR] not found: %ROOT%tools\lift_bridge.py
pause
exit /b 1
