@echo off
rem Rebuilds une\ffmpeg\movie.dll. Usage: build_movie.bat folder_of_ffmpeg
rem The folder has include\ and bin\ of the shared LGPL build of https://github.com/System233/ffmpeg-msvc-prebuilt (FFmpeg 7.1)
for /f "usebackq delims=" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -property installationPath`) do set VS=%%i
call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul
cd /d "%~dp0"
cl /nologo /O2 /LD /MT /W3 /wd4996 /wd4244 /I"%~1\include" movie.c /Fe:..\une\ffmpeg\movie.dll /link /LIBPATH:"%~1\bin" avcodec.lib avformat.lib avutil.lib swscale.lib swresample.lib
del movie.obj ..\une\ffmpeg\movie.lib ..\une\ffmpeg\movie.exp 2>nul
