@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "Multiple="
set "Selected=%~1"
if not defined Selected set "Selected=%BLENDER_BIN%"
if not defined Selected for %%F in (blender.exe) do set "Selected=%%~$PATH:F"
if defined Selected goto validate

for /d %%D in ("%ProgramFiles%\Blender*") do (
    set "InstallRoot=%%~fD"
    call :scan
)
if defined Selected goto validate

call :registry HKLM
call :registry HKCU

:validate
if defined Multiple (
    >&2 echo Multiple Blender installations found. Select one with -Blender or BLENDER_BIN.
    exit /b 1
)
if not defined Selected goto missing
if not exist "%Selected%" goto missing
if exist "%Selected%\" goto missing
for %%F in ("%Selected%") do set "Selected=%%~fF"
endlocal & set "BlenderExecutable=%Selected%"
exit /b 0

:scan
for /r "%InstallRoot%" %%F in (blender.exe) do if exist "%%~fF" (
    set "Candidate=%%~fF"
    call :register
)
exit /b 0

:registry
set "Uninstall=%~1\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
for /f "delims=" %%K in ('reg.exe query "%Uninstall%" /s /f "Blender" /d 2^>nul ^| findstr.exe /b /i "HKEY_"') do (
    for /f "tokens=1,2,3" %%A in ('reg.exe query "%%K" /v DisplayName 2^>nul') do (
        if /i "%%A"=="DisplayName" if /i "%%C"=="Blender" (
            for /f "tokens=1,2,*" %%L in ('reg.exe query "%%K" /v InstallLocation 2^>nul') do (
                if /i "%%L"=="InstallLocation" if not "%%N"=="" if exist "%%N\blender.exe" (
                    for %%F in ("%%N\blender.exe") do set "Candidate=%%~fF"
                    call :register
                )
            )
        )
    )
)
exit /b 0

:register
if defined Selected if /i not "%Selected%"=="%Candidate%" set "Multiple=1"
set "Selected=%Candidate%"
exit /b 0

:missing
>&2 echo Blender executable not found. Set -Blender "path to blender.exe", BLENDER_BIN or PATH.
exit /b 1
