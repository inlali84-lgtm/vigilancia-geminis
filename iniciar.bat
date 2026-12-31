@echo off
cd /d "%~dp0"
python actualizar.py
echo.
echo App abierta en http://localhost:8322
echo Cierra esta ventana para apagarla.
start "" http://localhost:8322
python -m http.server 8322 --bind 127.0.0.1 --directory app
