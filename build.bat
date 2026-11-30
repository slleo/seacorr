@echo off
REM SeaCorr - Shipborne Marine Atmospheric Corrosion Monitoring System
REM Build script for PyInstaller packaging
REM Usage: build.bat

chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

cd /d "%~dp0"

echo ========================================
echo SeaCorr - One-Click Build
echo Output: dist\SeaCorr.exe + dist\resources\maps\
echo ========================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Please install Python and add it to PATH.
    exit /b 1
)

echo [1/5] Python Environment
python --version
echo.

echo [2/5] Install/Update Dependencies and PyInstaller
python -m pip install -U pip
if errorlevel 1 (
    echo [ERROR] Failed to upgrade pip.
    exit /b 1
)
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    exit /b 1
)
echo.

echo [3/5] Prepare Application Icon
python -c "import sys; from PyQt5.QtWidgets import QApplication; import qtawesome as qta; app=QApplication(sys.argv); pix=qta.icon('mdi.weather-partly-cloudy', color='#60A5FA').pixmap(256,256); pix.save('_app_icon.ico','ICO'); print('Icon generated: _app_icon.ico')"
if errorlevel 1 (
    echo [WARNING] Icon generation failed. Will use default icon and continue.
)
echo.

echo [4/5] Stage Base Maps (land/coastline + bathymetry layers)
REM Map source location: resources/maps/
REM PyInstaller output: dist/resources/maps/
set "MAP_SRC=%cd%\resources\maps"
set "MAP_STAGE=%cd%\_map_pack\resources\maps"
if exist "%cd%\_map_pack" rmdir /s /q "%cd%\_map_pack"
mkdir "%MAP_STAGE%" 2>nul

set "MAP_STEMS="
if exist "%MAP_SRC%\ne_10m_coastline.shp" (
    set "MAP_STEMS=ne_10m_land ne_10m_coastline"
) else if exist "%MAP_SRC%\ne_50m_coastline.shp" (
    set "MAP_STEMS=ne_50m_land ne_50m_coastline"
) else if exist "%MAP_SRC%\ne_10m_land.shp" (
    set "MAP_STEMS=ne_10m_land ne_10m_coastline"
) else if exist "%MAP_SRC%\ne_50m_land.shp" (
    set "MAP_STEMS=ne_50m_land ne_50m_coastline"
)

REM Bathymetry contours (Natural Earth 10m Physical, deep to shallow)
set "BATHY_STEMS=ne_10m_bathymetry_A_10000 ne_10m_bathymetry_B_9000 ne_10m_bathymetry_C_8000 ne_10m_bathymetry_D_7000 ne_10m_bathymetry_E_6000 ne_10m_bathymetry_F_5000 ne_10m_bathymetry_G_4000 ne_10m_bathymetry_H_3000 ne_10m_bathymetry_I_2000 ne_10m_bathymetry_J_1000 ne_10m_bathymetry_K_200 ne_10m_bathymetry_L_0"
if defined MAP_STEMS (
    set "MAP_STEMS=!MAP_STEMS! !BATHY_STEMS!"
) else (
    set "MAP_STEMS=!BATHY_STEMS!"
)

set "MAP_FILE_COUNT=0"
set "BATHY_FILE_COUNT=0"
if defined MAP_STEMS (
    for %%S in (!MAP_STEMS!) do (
        for %%E in (shp shx dbf prj cpg) do (
            if exist "%MAP_SRC%\%%S.%%E" (
                copy /Y "%MAP_SRC%\%%S.%%E" "%MAP_STAGE%\%%S.%%E" >nul
                if not errorlevel 1 (
                    set /a MAP_FILE_COUNT+=1
                    echo   + %%S.%%E
                    echo %%S| findstr /I "bathymetry" >nul && set /a BATHY_FILE_COUNT+=1
                )
            )
        )
    )
)

if "!MAP_FILE_COUNT!"=="0" (
    echo [WARNING] No base map files found in resources\maps\.
    echo           Please ensure ne_10m_land/coastline and ne_10m_bathymetry_* are present.
    set "HAS_MAP_PACK=0"
) else (
    echo   Staged !MAP_FILE_COUNT! map files to _map_pack\resources\maps\ ^(bathymetry layers: !BATHY_FILE_COUNT!^)
    set "HAS_MAP_PACK=1"
)
echo.

echo [5/5] PyInstaller Build (single-file, GUI, no console)
if exist build rmdir /s /q build
if exist dist\SeaCorr.exe del /f /q dist\SeaCorr.exe
if exist SeaCorr.spec del /f /q SeaCorr.spec

set "PYI=python -m PyInstaller --noconfirm --clean --onefile --windowed --name SeaCorr"
if exist _app_icon.ico set "PYI=!PYI! --icon=_app_icon.ico"
set "PYI=!PYI! --collect-data qtawesome --collect-data matplotlib"
set "PYI=!PYI! --hidden-import=PyQt5 --hidden-import=PyQt5.QtCore --hidden-import=PyQt5.QtGui"
set "PYI=!PYI! --hidden-import=PyQt5.QtWidgets --hidden-import=PyQt5.sip"
set "PYI=!PYI! --hidden-import=matplotlib.backends.backend_qt5agg"
set "PYI=!PYI! --hidden-import=serial --hidden-import=serial.tools.list_ports"
set "PYI=!PYI! --hidden-import=numpy --hidden-import=qtawesome"
set "PYI=!PYI! --hidden-import=shapefile"
set "PYI=!PYI! --exclude-module=cartopy --exclude-module=tkinter"
set "PYI=!PYI! --exclude-module=IPython --exclude-module=jupyter"
REM Bundle base maps into executable; also copy to dist/resources/maps/ for external access
if "!HAS_MAP_PACK!"=="1" (
    set "PYI=!PYI! --add-data=_map_pack\resources\maps;resources\maps"
)
set "PYI=!PYI! main.py"

echo Executing: !PYI!
!PYI!

if errorlevel 1 (
    echo.
    echo [ERROR] Build failed. See log above for details.
    exit /b 1
)

if not exist dist\SeaCorr.exe (
    echo [ERROR] dist\SeaCorr.exe not found.
    exit /b 1
)

if exist config.json (
    copy /Y config.json dist\config.json >nul
    echo Copied config.json to dist\
)

REM External map directory (same level as exe): startup will prefer this, avoiding single-file unpacking
if "!HAS_MAP_PACK!"=="1" (
    if exist dist\resources\maps rmdir /s /q dist\resources\maps
    mkdir dist\resources\maps >nul 2>&1
    xcopy /E /I /Y /Q "_map_pack\resources\maps\*" "dist\resources\maps\" >nul
    echo Copied base maps to dist\resources\maps\
)

REM Cleanup staging
if exist "%cd%\_map_pack" rmdir /s /q "%cd%\_map_pack"

echo.
echo ========================================
echo Build Complete
echo Executable: %cd%\dist\SeaCorr.exe
if "!HAS_MAP_PACK!"=="1" (
    echo Base Maps:  %cd%\dist\resources\maps\  ^(land + coastline + bathymetry^)
)
echo.
echo Usage Instructions:
echo   1. Copy dist\SeaCorr.exe, config.json, and resources\maps\ to target machine
echo   2. First run will create data\logs\ directory for mission records
echo   3. Demo mode: SeaCorr.exe --demo
echo   4. Base maps include land, coastline, and bathymetry layers (rivers/lakes excluded)
echo ========================================
echo.
explorer "%cd%\dist"
endlocal
exit /b 0
