@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo [1/4] 关闭正在运行的 UniUltra.exe ...
taskkill /F /IM UniUltra.exe >nul 2>&1
timeout /t 1 /nobreak >nul

echo [2/4] 清理旧构建目录...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist dist_new rmdir /s /q dist_new

echo [3/4] 打包零数据桌面客户端 UniUltra.exe ...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "UniUltra" --icon "icon.ico" --add-data "icon.ico;." --collect-all "uiautomation" --hidden-import "webview.platforms.edgechromium" --hidden-import "window_registry" --hidden-import "qq_uia_helper" --hidden-import "comtypes" app.py
if errorlevel 1 (
    echo 打包失败，请确认已安装 pywebview 和 pyinstaller！
    pause
    exit /b 1
)

echo [4/4] 复制配置文件并自动启动新版 UniUltra.exe ...
copy /y config.json dist\config.json >nul
start "" "%cd%\dist\UniUltra.exe"

echo.
echo 打包完成并已自动启动：
echo   %cd%\dist\UniUltra.exe
echo   %cd%\dist\config.json
echo.
echo 分发给同事时，将 dist 目录下的 UniUltra.exe 和 config.json 一起拷过去即可（不含任何业务数据与密码）。
pause
