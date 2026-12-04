@echo off
rem Multisite InSAR agent. Everything is read or written inside MSAI_ROOT, the folder that holds this
rem repository (G:\InSAR\MultisiteAgenticAI); SARscape products elsewhere are only read.
rem   msai sites                         sites of this repository
rem   msai <site> discover               SARscape point products found in the site's folder
rem   msai <site> check                  paths, products, environment, Ollama
rem   msai <site> build                  screening tables (first time: minutes)
rem   msai <site> selftest               guard cases + smoke tests (no language model)
rem   msai <site> ask "question"         one question through the agent (needs Ollama)
rem   msai <site> chat                   interactive
rem   msai web-key                       store the website bridge key once (encrypted for this Windows account)
rem   msai <site> web-check              test the website connection for one site
rem   msai web                           website connectors of all enabled sites (leave running)
setlocal EnableExtensions
for %%I in ("%~dp0..") do set "MSAI_ROOT=%%~fI"
set "ENV=%MSAI_ROOT%\envs\msai"
if not exist "%ENV%\python.exe" goto :noenv
set "PATH=%ENV%;%ENV%\Library\mingw-w64\bin;%ENV%\Library\usr\bin;%ENV%\Library\bin;%ENV%\Scripts;%ENV%\bin;%PATH%"
set "GDAL_DATA=%ENV%\Library\share\gdal"
set "PROJ_DATA=%ENV%\Library\share\proj"
set "PROJ_LIB=%ENV%\Library\share\proj"
set "TEMP=%MSAI_ROOT%\work\tmp"
set "TMP=%TEMP%"
set "MPLCONFIGDIR=%MSAI_ROOT%\work\env\matplotlib"
set "PYTHONPYCACHEPREFIX=%MSAI_ROOT%\work\env\pycache"
set "PIP_CACHE_DIR=%MSAI_ROOT%\work\env\pip"
set "GIT_CONFIG_GLOBAL=%MSAI_ROOT%\work\env\gitconfig"
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONUNBUFFERED=1"
if not exist "%TEMP%" mkdir "%TEMP%"
if not exist "%MSAI_ROOT%\work\env" mkdir "%MSAI_ROOT%\work\env"
pushd "%~dp0"
:run
"%ENV%\python.exe" -m msai_agent %*
set "RC=%ERRORLEVEL%"
rem 75 = the website supervisor updated itself and asks to be started again
if "%RC%"=="75" goto run
popd
exit /b %RC%

:noenv
echo Python environment not found: %ENV%
echo Run setup_server.cmd in this folder first.
exit /b 1
