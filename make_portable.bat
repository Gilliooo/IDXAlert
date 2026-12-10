@echo off
rem Assemble installer\IDXAlert-portable\ and zip it.
rem
rem The folder is built from nothing, from an explicit list, every time. A
rem folder filled by hand ships whatever was last dropped in it: the
rem developer's seen.json, latency.csv, disclosures.csv and logs\ would put a
rem stranger mid-history with someone else's data to read.
setlocal enabledelayedexpansion
cd /d "%~dp0"

if not exist "dist\IDXAlert3.exe" (
  echo dist\IDXAlert3.exe is missing - run build3.bat first.
  goto :fail
)

for /f "delims=" %%V in ('python -c "import idx3;print(idx3.VERSION)"') do set "VER=%%V"
if not defined VER (
  echo Could not read the version from idx3.py.
  goto :fail
)

set "OUT=installer\IDXAlert-portable"
echo Building %OUT% for %VER%

if exist "%OUT%" rd /s /q "%OUT%"
mkdir "%OUT%" || goto :fail

rem THE SHIP LIST: program, starting settings, docs. Nothing else. seen.json,
rem latency.csv, disclosures.csv, opened.json and logs\ are the USER'S.
copy /y "dist\IDXAlert3.exe" "%OUT%\" >nul || goto :fail
copy /y "README.md" "%OUT%\" >nul || goto :fail
copy /y "portable\READ-ME-FIRST.txt" "%OUT%\" >nul || goto :fail

rem Starting settings come from the clean template, not the developer's own
rem config.json (which holds a real watchlist and maybe tokens). Autostart is
rem forced off: a portable copy must not write to the registry unasked.
python -c "import json;c=json.load(open('config.example.json',encoding='utf-8'));c['start_with_windows']=False;json.dump(c,open(r'%OUT%\config.json','w',encoding='utf-8'),indent=2)" || goto :fail

set "ZIP=installer\IDXAlert-%VER%-portable.zip"
if exist "%ZIP%" del /q "%ZIP%"
powershell -NoProfile -ExecutionPolicy Bypass ^
  -Command "Compress-Archive -Path '%OUT%' -DestinationPath '%ZIP%' -Force" || goto :fail

echo.
echo Done:
for %%F in ("%ZIP%") do echo     %%~fF   ^(%%~zF bytes^)
echo.
echo Unzip anywhere and run IDXAlert3.exe. No admin, no install.
exit /b 0

:fail
echo.
echo PORTABLE ZIP NOT BUILT.
exit /b 1
