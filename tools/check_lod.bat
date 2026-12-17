@echo off
setlocal EnableExtensions DisableDelayedExpansion
call "%~dp0find_blender.bat"
if errorlevel 1 exit /b 1
"%BlenderExecutable%" --background --factory-startup --disable-autoexec --python-exit-code 1 --python "%~dp0check_lod.py" -- %*
exit /b %errorlevel%
