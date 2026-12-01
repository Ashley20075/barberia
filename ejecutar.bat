
@echo off
setlocal EnableExtensions
title BarberSpringfield - Iniciando sistema
chcp 65001 >nul

REM === 1. Definir Python portable ===
set "PY=%~dp0WPy64-313180\python\python.exe"

if not exist "%PY%" (
    echo [ERROR] No se encontro Python portable.
    goto :fin
)

echo === 1. Python portable encontrado ===
"%PY%" --version

REM === 2. Entrar al proyecto Django ===
cd /d "%~dp0autologic" || (
    echo [ERROR] No se encontro la carpeta autologic.
    goto :fin
)

REM === 3. Preparar entorno virtual ===
echo.
echo === 2. Preparando entorno virtual ===

set "VENV=venv"

if exist ".venv\Scripts\python.exe" set "VENV=.venv"

if not exist "%VENV%\Scripts\python.exe" (
    "%PY%" -m venv "%VENV%"
)

if not exist "%VENV%\Scripts\python.exe" (
    echo [ERROR] No se pudo crear el entorno virtual.
    goto :fin
)

set "VPY=%CD%\%VENV%\Scripts\python.exe"

REM === 4. Instalar dependencias ===
echo.
echo === 3. Instalando librerias ===

"%VPY%" -m pip install --upgrade pip
"%VPY%" -m pip install -r requirements.txt

if errorlevel 1 (
    echo [ERROR] No se pudieron instalar las dependencias.
    goto :fin
)

REM === 5. Migraciones ===
echo.
echo === 4. Aplicando migraciones ===

"%VPY%" manage.py migrate

if errorlevel 1 (
    echo [ERROR] Error en las migraciones.
    goto :fin
)

REM === 6. Iniciar servidor ===
echo.
echo === 5. Iniciando BarberSpringfield ===

start "" /min cmd /c "ping -n 6 127.0.0.1 >nul & start http://127.0.0.1:8000/"

"%VPY%" manage.py runserver 127.0.0.1:8000

:fin
echo.
pause
endlocal
