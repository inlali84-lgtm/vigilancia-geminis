@echo off
cd /d "%~dp0"
echo Prueba de claves: OpenAlex (articulos) y Oficina Europea de Patentes
echo Las claves solo se usan en esta ventana; no se guardan en ningun archivo.
echo Si aun no tienes alguna, deja el campo vacio y pulsa Intro.
echo.
set OPENALEX_KEY=
set OPS_KEY=
set OPS_SECRET=
set /p OPENALEX_KEY=Pega la clave de OpenAlex y pulsa Intro:
set /p OPS_KEY=Pega la Consumer Key de la EPO y pulsa Intro:
set /p OPS_SECRET=Pega la Consumer Secret de la EPO y pulsa Intro:
rem Borra la pantalla para que las claves no salgan en la captura
cls
python actualizar.py
echo.
echo Haz una captura de esta ventana y ensenasela a Claude.
pause
