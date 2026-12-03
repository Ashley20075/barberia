

@echo off
setlocal EnableExtensions
title Barber Springfield - Autologic
chcp 65001 >nul

echo ==========================================
echo       BARBER SPRINGFIELD - AUTOLOGIC
echo ==========================================
echo.

REM 1. Entrar a la carpeta del proyecto
cd /d "%~dp0autologic" || (
    echo [ERROR] No se encontro la carpeta autologic.
    goto :fin
)

REM 2. Detectar el entorno virtual
set "VPY=%CD%\.venv\Scripts\python.exe"

if exist "%VPY%" (
    echo [OK] Entorno virtual encontrado.
) else (
    echo [ERROR] No se encontro el entorno virtual.
    echo Creando entorno virtual...
    py -3.13 -m venv .venv

    if errorlevel 1 (
        echo [ERROR] No se pudo crear el entorno virtual.
        goto :fin
    )

    set "VPY=%CD%\.venv\Scripts\python.exe"
)

REM 3. Comprobar Python
echo.
echo === Version de Python ===
"%VPY%" --version

REM 4. Instalar dependencias
echo.
echo === Instalando dependencias ===
"%VPY%" -m pip install -r requirements.txt

if errorlevel 1 (
    echo [ERROR] No se pudieron instalar las dependencias.
    goto :fin
)

REM 5. Aplicar migraciones
echo.
echo === Aplicando migraciones ===
"%VPY%" manage.py migrate

if errorlevel 1 (
    echo [ERROR] Error al aplicar migraciones.
    goto :fin
)

REM 6. Abrir navegador
echo.
echo === Iniciando Autologic ===

start "" cmd /c "timeout /t 4 /nobreak >nul & start http://127.0.0.1:8000/"

REM 7. Ejecutar Django
"%VPY%" manage.py runserver 127.0.0.1:8000

:fin
echo.
echo El proceso ha finalizado.
pause
endlocal
