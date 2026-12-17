@echo off
setlocal EnableExtensions DisableDelayedExpansion
for %%D in ("%~dp0..") do set "ProjectDir=%%~fD"
for %%D in ("%ProjectDir%") do set "ProjectName=%%~nxD"
for %%D in ("%ProjectDir%\..") do set "ProjectRoot=%%~fD"
set "HarnessDir=%GBFR_HARNESS_DIR%"
if not defined HarnessDir set "HarnessDir=%ProjectRoot%\GBFR-Harness"

set "Action="
set "Dev="
:parse
if "%~1"=="" goto run
if /i "%~1"=="-Action" shift /1
if /i "%~1"=="-Dev" goto dev
if /i "%~1"=="--dev" goto dev
if defined Action goto usage
for %%M in (audit check verify review) do if /i "%~1"=="%%M" set "Action=%%M"
if not defined Action goto usage
shift /1
goto parse

:dev
set "Dev=--dev"
shift /1
goto parse

:run
if not defined Action goto usage
if not exist "%HarnessDir%\gbfr.bat" (
    >&2 echo Set GBFR_HARNESS_DIR, or use build.bat for standalone checks and builds.
    exit /b 1
)
call "%HarnessDir%\gbfr.bat" %Action% %Dev% --root "%ProjectRoot%" --project "%ProjectName%"
exit /b %errorlevel%

:usage
>&2 echo Usage: tools\harness.bat audit^|check^|verify^|review [--dev]
exit /b 2
