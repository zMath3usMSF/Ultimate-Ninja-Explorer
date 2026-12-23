@echo off
rem Rebuilds une\codecs.dll. Needs the C++ tools of Visual Studio.
for /f "usebackq delims=" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -property installationPath`) do set VS=%%i
call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul
cd /d "%~dp0"
cl /nologo /O2 /LD /MT codecs.c /Fe:..\une\codecs.dll
del codecs.obj ..\une\codecs.lib ..\une\codecs.exp 2>nul
