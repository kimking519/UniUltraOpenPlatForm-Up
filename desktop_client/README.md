# UniUltra 桌面客户端（零数据内网瘦客户端）

本目录完全独立于主后端项目，仅包含一个 `pywebview` 桌面窗口启动器，**不包含任何数据库、业务代码、账号密码或 API Key**，可安全打包分发给公司内网同事使用。

## 1. 本地直接试运行
确保主服务已启动（如 `http://127.0.0.1:8001`），然后运行：
```bash
python desktop_client/app.py
```

## 2. 供公司内网同事使用
1. 在服务端主机上以局域网可访问方式启动：
   ```bash
   uvicorn main:app --host 0.0.0.0 --port 8001
   ```
   并在 Windows 防火墙仅对「专用/局域网」放行 `8001` 端口，确保 `.env` 中 `SKIP_AUTH=false`。
2. 修改 `config.json` 中的 `server_url` 为主机固定内网 IP，例如：
   ```json
   {
     "app_title": "UniUltra 开放平台",
     "server_url": "http://192.168.1.100:8001",
     "width": 1440,
     "height": 900,
     "min_width": 1024,
     "min_height": 680,
     "check_timeout": 3
   }
   ```
3. 双击运行 `build_exe.bat`，将生成的 `dist\UniUltra.exe` 与 `dist\config.json` 一起发给同事即可。
   - 同事电脑无需安装 Python；
   - 离开公司内网无法访问任何数据；
   - 以后更新功能只需更新服务端，同事重开软件自动生效；
   - 浏览器访问网页的方式仍完全正常并行使用。
