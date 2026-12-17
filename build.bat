@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "entry=%~dp0tools\build.py"
set "exe=%BLENDER_BIN%"
set "mode="
set "actor="
set "trial="
set "selftest="
set "recalc="

:parse
if "%~1"=="" goto locate
if /i "%~1"=="-SelfTest" (
    set "selftest=--self-test"
    shift /1
    goto parse
)
if /i "%~1"=="-Recalculate" (
    set "recalc=--recalculate"
    shift /1
    goto parse
)
if /i "%~1"=="-Help" goto help
if "%~1"=="/?" goto help
if "%~2"=="" goto invalid
if /i "%~1"=="-Mode" (
    if /i "%~2"=="Check"   goto checkMode
    if /i "%~2"=="Release" goto releaseMode
    if /i "%~2"=="Dev"     goto devMode
    goto invalid
)
if /i "%~1"=="-Blender" (
    set "exe=%~2"
    goto nextPair
)
if /i "%~1"=="-Actor" (
    set actor=--actor "%~2"
    goto nextPair
)
if /i "%~1"=="-PhysicsTrial" (
    set "trial="
    for %%T in (control clp1 clp2) do if /i "%~2"=="%%T" set "trial=--physics-trial %%T"
    if not defined trial goto invalid
    goto nextPair
)
goto invalid

:checkMode
set "mode="
goto nextPair
:releaseMode
set "mode=--release"
goto nextPair
:devMode
set "mode=--dev"
:nextPair
shift /1
shift /1
goto parse

:locate
if not exist "%entry%" (
    >&2 echo Missing tools\build.py. Extract the complete project before building.
    exit /b 1
)
call "%~dp0tools\find_blender.bat" "%exe%"
if errorlevel 1 exit /b 1

rem Tangent accumulation order changes half-precision bytes with parallel Blender jobs.
rem Geometry edits can trigger a rebuild even without -Recalculate.
"%BlenderExecutable%" --background --factory-startup --disable-autoexec --threads 1 --python-exit-code 1 --python "%entry%" -- %mode% %actor% %trial% %selftest% %recalc%
set "rc=%errorlevel%"
if not "%rc%"=="0" >&2 echo Blender build failed with exit code %rc%.
exit /b %rc%

:invalid
>&2 echo Invalid or missing argument. Run build.bat -Help for usage.
exit /b 2

:help
echo build.bat [-Mode Check^|Release^|Dev] [-Blender "path to blender.exe"] [-Actor ID]
echo           [-PhysicsTrial control^|clp1^|clp2] [-SelfTest] [-Recalculate]
echo Default: Check only. Use release.bat for a full release build.
exit /b 0
