
# 多 AI 辩论平台

共享 React 前端 + FastAPI 核心服务；网页版与 Tauri 原生 Windows 窗口共用同一套界面和辩论逻辑。

## 开发运行
需要 Node.js 20+、Python 3.11+。

```bash
cd server
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```
网页版：先在 `web` 目录执行 `npm install && npm run build`，然后运行 `python main.py`，浏览器打开 `http://127.0.0.1:8765`。开发热更新时另开终端：
```bash
cd web
npm install
npm run dev
```
打开 Vite 显示的本机地址。FastAPI 默认只监听 `127.0.0.1:8765`。

## Windows 原生程序
需要 Windows 10/11、Rust stable、Node 20、Python 3.11。
```powershell
.\scripts\build-windows.ps1
```
脚本先用 PyInstaller 把后端打成 `debate-server.exe`，再由 Tauri 打包原生窗口安装程序。Tauri 窗口不启动外部浏览器、不显示地址栏；后端作为随程序分发的 sidecar 启动。安装器/桌面快捷方式由 Tauri bundler 创建。

## 安全与数据
数据放在 `%APPDATA%/MultiAIDebate/`（其他系统使用用户配置目录）。API Key 存在本机 SQLite，不会写入导出文件或普通日志。默认仅监听回环地址。不要把服务监听地址改成公网地址；若自行反向代理公网，必须在代理层加访问口令和 HTTPS。

## 功能说明
- 多角色配置、复制、连接测试、模型名提示和失败原因分类
- SQLite 会话持久化、会话切换/重命名/删除、Markdown 导出
- 轮流发言、第一轮独立立论、后续轮次带历史交叉质询、停止/继续
- SSE 流式输出，消息逐字呈现；429 等待 10 秒重试；每次请求 60 秒超时，最多重试 2 次
- 程序主持人由规则引擎生成阶段消息和结论；可选 AI 主持角色由用户自行配置

## 重要边界
这是可构建的完整源代码工程，不包含预编译 Windows `.exe`。Windows 安装包必须在 Windows 构建机按上述脚本编译。模型 API 的可用性、余额、限流和兼容性由服务商决定。
