@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
call .\build.bat -Mode Release -SelfTest
set "rc=%errorlevel%"
if "%rc%"=="0" (
    echo Release packages verified in "%CD%\dist"
) else (
    >&2 echo Release failed. See the errors above.
)
popd
pause
exit /b %rc%
