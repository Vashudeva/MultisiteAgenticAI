@echo off
rem One-time setup on the server (Windows, no admin rights): Miniforge and the Python environment,
rem both inside MSAI_ROOT (the folder that holds this repository, e.g. G:\InSAR\MultisiteAgenticAI):
rem   <MSAI_ROOT>\miniforge3      conda (Miniforge; micromamba stopped silently on GEOK_Lab1)
rem   <MSAI_ROOT>\envs\msai       Python 3.11 + MintPy + HyP3 SDK + GDAL + LangGraph + MCP (one environment for all)
rem   <MSAI_ROOT>\work            temporary files, caches, logs
rem Nothing is installed in the user profile, Program Files or the Kali Gandaki folders.
setlocal EnableExtensions
for %%I in ("%~dp0..") do set "MSAI_ROOT=%%~fI"
set "MF=%MSAI_ROOT%\miniforge3"
set "ENV=%MSAI_ROOT%\envs\msai"
set "TEMP=%MSAI_ROOT%\work\tmp"
set "TMP=%TEMP%"
set "CONDA_PKGS_DIRS=%MF%\pkgs"
set "PIP_CACHE_DIR=%MSAI_ROOT%\work\env\pip"
set "CONDARC=%MSAI_ROOT%\work\env\condarc.yml"
rem conda keeps a small list of environments in the home folder: keep it inside MSAI_ROOT too
set "USERPROFILE=%MSAI_ROOT%\work\home"
set "HOME=%MSAI_ROOT%\work\home"
for %%D in ("%TEMP%" "%MSAI_ROOT%\work\env" "%MSAI_ROOT%\work\home" "%MSAI_ROOT%\envs") do if not exist %%D mkdir %%D
echo MSAI_ROOT = %MSAI_ROOT%
if exist "%ENV%\python.exe" (
  echo Environment already exists: %ENV%
  echo To update it after a change of environment.yml:  "%MF%\Scripts\conda.exe" env update -p "%ENV%" -f "%~dp0environment.yml"
  goto :done
)
if exist "%MF%\Scripts\conda.exe" goto :have_conda
echo Downloading Miniforge ...
curl.exe -L --fail -o "%TEMP%\Miniforge3.exe" https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Windows-x86_64.exe
if errorlevel 1 goto :fail
echo Installing Miniforge to %MF% (a few minutes) ...
start "" /wait "%TEMP%\Miniforge3.exe" /InstallationType=JustMe /RegisterPython=0 /AddToPath=0 /NoShortcuts=1 /NoRegistry=1 /S /D=%MF%
if not exist "%MF%\Scripts\conda.exe" goto :fail
:have_conda
echo Creating the environment %ENV% (about 700 MB to download, 10-25 min) ...
"%MF%\Scripts\conda.exe" env create -p "%ENV%" -f "%~dp0environment.yml"
if errorlevel 1 goto :fail
:done
echo.
"%ENV%\python.exe" -c "import mintpy, hyp3_sdk, langgraph, mcp, openai, geopandas; print('Environment OK: MintPy', mintpy.__version__)"
if errorlevel 1 goto :fail
echo Next:  msai sites
exit /b 0
:fail
echo.
echo SETUP FAILED - see the messages above.
exit /b 1
