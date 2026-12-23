@echo off
rem Rebuilds une\atrac3p.dll. Needs the C++ tools of Visual Studio.
for /f "usebackq delims=" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -property installationPath`) do set VS=%%i
call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul
cd /d "%~dp0"
cl /nologo /O2 /fp:fast /LD /MT /W3 atrac3p.c /Fe:..\une\atrac3p.dll
del atrac3p.obj ..\une\atrac3p.lib ..\une\atrac3p.exp 2>nul
