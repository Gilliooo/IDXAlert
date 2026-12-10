@echo off
rem Every offline suite. None of these need a network or a display.
cd /d "%~dp0"
python idx3.py --selftest
echo.
python test_keepalive.py
echo.
python test_popup.py
echo.
python test_options.py
echo.
python test_window.py
echo.
python test_tray.py
echo.
python test_filters.py
echo.
python test_selfheal.py
echo.
python test_position.py
echo.
python test_dash.py
echo.
python test_dashwindow.py
echo.
python test_cat.py
echo.
python test_store.py
echo.
python test_heartbeat.py
echo.
python test_own.py
echo.
python test_portable.py
pause
