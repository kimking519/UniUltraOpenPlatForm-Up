@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo [1/3] 清理旧构建目录...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo [2/3] 打包零数据桌面客户端 UniUltra.exe ...
python -m PyInstaller --noconfirm --onefile --windowed --name "UniUltra" --icon "icon.ico" --add-data "icon.ico;." app.py
if errorlevel 1 (
    echo 打包失败，请确认已安装 pywebview 和 pyinstaller！
    pause
    exit /b 1
)

echo [3/3] 复制配置文件到 dist 目录...
copy /y config.json dist\config.json >nul

echo.
echo 打包完成！输出文件位于：
echo   %cd%\dist\UniUltra.exe
echo   %cd%\dist\config.json
echo.
echo 分发给同事时，将 dist 目录下的 UniUltra.exe 和 config.json 一起拷过去即可（不含任何业务数据与密码）。
pause
