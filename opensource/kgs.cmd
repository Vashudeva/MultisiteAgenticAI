@echo off
rem Open-source InSAR (ASF HyP3 + MintPy) for the multisite repository.
rem   kgs new-site --name cancano --sarscape-root "<folder>" --site-root <MSAI_ROOT>\work\cancano\hyp3 --env-dir <MSAI_ROOT>\work\env [--search <sub-folder>]... [--site-lonlat LON LAT]
rem   kgs <site> <step> [options]        e.g.  kgs cancano check     kgs cancano hyp3-search
rem   kgs <site> selftest                dry run with synthetic interferograms (no credits)
rem Site configurations: opensource\sites\<site>\config_hyp3.toml (written by new-site).
rem Python environment: <MSAI_ROOT>\envs\msai (setup_server.cmd), or set KGENV to another one.
rem Everything is written inside MSAI_ROOT (the folder above the repository).
setlocal EnableExtensions
for %%I in ("%~dp0..\..") do set "MSAI_ROOT=%%~fI"
if not defined KGENV set "KGENV=%MSAI_ROOT%\envs\msai"
if "%~1"=="" goto :usage
if not exist "%KGENV%\python.exe" goto :noenv
set "PATH=%KGENV%;%KGENV%\Library\mingw-w64\bin;%KGENV%\Library\usr\bin;%KGENV%\Library\bin;%KGENV%\Scripts;%KGENV%\bin;%PATH%"
set "GDAL_DATA=%KGENV%\Library\share\gdal"
set "PROJ_DATA=%KGENV%\Library\share\proj"
set "PROJ_LIB=%KGENV%\Library\share\proj"
set "TEMP=%MSAI_ROOT%\work\tmp"
set "TMP=%TEMP%"
set "MPLCONFIGDIR=%MSAI_ROOT%\work\env\matplotlib"
set "PYTHONPYCACHEPREFIX=%MSAI_ROOT%\work\env\pycache"
set "PYTHONUNBUFFERED=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"
if not exist "%TEMP%" mkdir "%TEMP%"
cd /d "%~dp0"
if /i "%~1"=="new-site" goto :newsite

set "SITE=%~1"
set "CFG=%~dp0sites\%SITE%\config_hyp3.toml"
if /i "%SITE%"=="kaligandaki" goto :kali
if not exist "%CFG%" goto :nocfg
shift
set "ARGS="
:collect
if "%~1"=="" goto :dispatch
set ARGS=%ARGS% %1
shift
goto :collect

:dispatch
set "STEP="
for /f "tokens=1" %%s in ("%ARGS%") do set "STEP=%%s"
if /i "%STEP%"=="selftest" goto :selftest
"%KGENV%\python.exe" -m kgproc -c "%CFG%" %ARGS%
exit /b %ERRORLEVEL%

:selftest
"%KGENV%\python.exe" tests\selftest_site.py -c "%CFG%"
exit /b %ERRORLEVEL%

:newsite
"%KGENV%\python.exe" -m kgproc %*
exit /b %ERRORLEVEL%

:kali
echo The Kali Gandaki open-source run is already done in G:\InSAR\Kaligandaki\Langgraph and is not repeated here.
echo Its points can be shown on the multisite page: see [products.os_ascending] in sites\kaligandaki\settings.toml.
exit /b 1

:usage
echo usage:  kgs new-site --name NAME --sarscape-root FOLDER --site-root FOLDER [--env-dir FOLDER] [--search SUBFOLDER]... [--site-lonlat LON LAT]
echo         kgs SITE STEP [options]      (STEP: check, hyp3-search, hyp3-submit, hyp3-status, hyp3-download, hyp3-diagnose,
echo                                       hyp3-mintpy, tcoh-stats, masktest, sarscape-stats, points, products, report, selftest)
exit /b 1

:noenv
echo Python environment not found: %KGENV%
echo Run setup_server.cmd in the repository folder first (or set KGENV to an existing environment).
exit /b 1

:nocfg
echo No configuration %CFG%
echo Run:  kgs new-site --name %SITE% --sarscape-root ... --site-root ...
exit /b 1
