# 多AI辩论（网页版 + Windows 程序版）

本地运行的多智能体辩论台：多个 OpenAI 兼容的 AI 角色依次立论、交叉质询、回应，最后由主持人（程序规则或 AI 主持）收敛出结论卡片。会话界面仿电脑版 QQ，**网页版和 Windows 版共用同一套后端（`app/`）与同一套前端（`app/static/`）**。

## 目录

```
multi-ai-debate/
├── app/
│   ├── server.py        FastAPI 后端：角色/会话/辩论/导出/口令中间件
│   ├── debate.py        辩论引擎：步骤化流程、流式、暂停继续、重试降级、规则收敛
│   ├── llm.py           OpenAI 兼容调用：流式解析、错误分类、重试/429 退避、密钥打码
│   ├── store.py         本机配置与会话持久化、角色校验、用量账本
│   ├── providers.py     常用服务商预设（API 地址可选列表）、本机网关扫描、模型列表读取
│   ├── usage.py         token 用量统计/费用换算、各服务商余额查询
│   ├── export.py        会话导出 Markdown
│   ├── version.py       版本号与 GitHub 更新源（唯一来源）
│   ├── update.py        版本检测（GitHub Releases）/ 下载校验 / 自替换（--finish-update）+ 升级日志
│   ├── uninstall.py     卸载：确认、清理脚本、注册表键约定
│   └── static/          界面（网页版与桌面版共用）：index.html / style.css / app.js / app.png|ico
├── desktop.py           Windows 程序版入口：内置 uvicorn + pywebview 原生窗口
├── build/windows/       app.spec（PyInstaller）、build_windows.bat（打包+调起安装向导）、install_windows.bat（只装/换目录）、installer_gui.py（图形安装向导）、register_app.ps1（写卸载登记）、create_shortcuts.ps1、app.ico
├── .github/workflows/   build-windows.yml（推 tag 或手动触发，在 Windows runner 上出 exe）
├── tests/               mock_llm.py（假 OpenAI 服务，含流式 usage 与余额接口）、api_test.py、ui_test.py、ui_extra_test.py、fix_test.py、usage_ui_test.py、look_test.py、perf_test.py、installer_test.py、update_test.py、providers_test.py、update_sources_test.py、mock_github.py、shots/
├── requirements.txt     网页版依赖
└── requirements-win.txt 程序版额外依赖（pywebview、pyinstaller）
```

## 网页版

```bash
pip install -r requirements.txt
python app/server.py --port 8000          # 默认只监听 127.0.0.1
# 浏览器打开 http://127.0.0.1:8000
```

需要给局域网/公网访问时，**必须**同时加口令；若监听非本机地址却没给口令，程序会拒绝启动：

```bash
python app/server.py --host 0.0.0.0 --port 8000 --token 你的口令
# 或 DEBATE_TOKEN=你的口令 python app/server.py --host 0.0.0.0
```

## Windows 程序版

在 Windows 10/11 上：

1. 双击 `build\windows\build_windows.bat`（会 `pip install -r requirements-win.txt` → `python desktop.py --selftest` 自检内置后端 → PyInstaller 打包 → **弹出图形安装向导**）。
2. 安装向导是个窗口，三步走：① 选文件夹（已预填 `build_windows.bat` 所在文件夹，可点「浏览…」或直接改路径，下方显示程序大小与目标磁盘剩余空间）→ ② 自动复制 exe、创建快捷方式（带进度条与日志）→ ③ 完成页可「立即启动」「打开安装文件夹」。桌面/开始菜单快捷方式可在第一步勾选取消。打包产生的 `dist\` 和 `build\` 其余中间文件只是临时产物，安装后可删。
3. 已打包过、只想换安装位置或重装：双击 `build\windows\install_windows.bat`，同样弹出安装向导，不必重新打包。
4. 程序本体是单文件 `MultiAIDebate.exe`，双击即出现独立窗口（原生标题栏 + 最小化/关闭），**不打开浏览器、不显示地址栏/URL、不需要另起服务或装 Python**。
5. 也可以把仓库推到 GitHub，手动触发 `build-windows` 工作流，下载 artifact。

程序会用到的几个路径（都不是隐藏位置，均可控）：
- 程序本体：你选的安装目录（不填就是 `build_windows.bat` 所在文件夹：`build\windows\MultiAIDebate.exe`）。
- 配置与历史会话：`%APPDATA%\MultiAIDebate\`（`config.json`、`sessions.json`、`exports\`）；可用环境变量 `DEBATE_DATA_DIR` 改成任意目录。
- Python 依赖：`pip` 装到当前 Python 的 site-packages（系统 Python 或用户目录 `%APPDATA%\Python\Python3xx\site-packages`），不影响运行 exe。
- 卸载：删掉安装目录里的 exe、桌面/开始菜单快捷方式、以及 `%APPDATA%\MultiAIDebate` 即可，不写注册表、不装服务。

实现方式：`desktop.py` 在后台线程里用 `uvicorn` 起 FastAPI（随机端口、只绑 `127.0.0.1`），再用 `pywebview`（Windows 下走 WebView2 / edgechromium）打开一个原生窗口加载同一份页面；窗口高度/最小尺寸/背景色已设好，启动后通过 Win32 API 把标题栏图标换成 `app.ico`。没有额外 "网页壳"式浏览器跳转。

**图形安装向导（`build/windows/installer_gui.py`）**：tkinter 写的（Python 自带，Windows 上不用再装任何东西），窗口与主程序同一套配色。要点：

- 三步：选路径 → 安装中 → 完成；路径预填默认目录，留空或清空也会回落到默认目录（`build_windows.bat` 所在文件夹）。
- 复制走 1 MB 分块 + 先写 `.installing` 临时文件再改名：中途关窗口/断电不会留下半截 exe；覆盖正在运行的旧版本会被 Win 拒绝，此时给出「先关掉程序再点开始安装」的中文提示，窗口不卡死、按钮还能再点。
- 安装在工作线程里跑，进度与日志通过队列回主线程，界面全程不冻结；完成后翻到结果页，警告（例如快捷方式没建成）以黄色显示，不影响程序本体已装好的结论。
- 布局先钉住底部按钮条再放内容，错误提示变长也不会把按钮挤出窗口；窗口固定 680×600，未开进程级 DPI 感知（tkinter 只放大字体不放大像素边距，开了在 125%/150% 缩放下反而容易裁字），由系统统一缩放。
- 没装 tkinter 的精简 Python 会退回 `installer_gui.py --cli` 文本问答；也可 `--silent --dir D:\Apps\MultiAIDebate` 全自动安装。退出码：0 成功 / 1 失败 / 2 找不到 exe / 3 用户取消（`build_windows.bat` 据此提示「已取消，未安装」，不会假装成功）。
- 出错的二次诊断：`install_windows.bat` 把 GUI 的 stderr 追加到 `build\windows\install_log.txt`，打包日志仍在 `build\windows\build_log.txt`。

批量脚本说明：两个 `.bat` 均为**纯 ASCII 英文提示 + CRLF 行尾**（早期版本用 UTF-8 中文 + `chcp 65001`，在部分中文 Windows 上被 cmd 解析错位，表现为「窗口闪一下就消失」；中文只保留在 `.lnk` 快捷方式名和程序界面里）。每个退出分支都有 `pause`；pip 与 PyInstaller 的完整输出写入 `build\windows\build_log.txt`，任一步失败时会直接把日志末尾打印在窗口里并注明「未安装任何东西」，不会再出现看不懂的闪退。若 Python 不在 PATH 会明确提示。安装目录为空时默认 `build_windows.bat` 所在文件夹，输入带引号的路径会自动去引号。`create_shortcuts.ps1` 为 UTF-8 BOM，避免 PowerShell 5.1 把中文快捷方式名读成乱码。`app.spec` 把 `collect_all()` 的结果作为 `Analysis(datas=..., binaries=...)` 入参传入（而不是 `a.datas +=`），避免 PyInstaller 6.x 在 EXE 阶段报 `ValueError: not enough values to unpack (expected 3, got 2)`。

启动兜底链：pywebview 原生窗口 → 若系统缺 WebView2/pywebview 异常，则用系统自带 Edge/Chrome 的 `--app=` 应用窗口模式（同样无标签栏、无地址栏）→ 仍失败则弹系统提示框说明原因，不静默闪退。`desktop.py --selftest` 只起内置后端做自检、不开窗口，便于排查环境。

## 界面

- 左侧灰底「历史会话」：标题=辩题，显示角色数、轮数、状态、时间；支持新建、切换、重命名、删除（⋯ 菜单）。
- 右侧白底聊天区：顶部一排群成员头像（右下角状态点：绿=已连接，红=未连接，黄=检测中，灰=未检测；悬停显示模型名与失败原因）。
- 顶栏进度：`第 1/2 轮 · 立论阶段` / `已结束`；聊天头部右侧显示本场消耗（tokens 与估算费用），每条 AI 消息时间旁有 `100 tok · 0.0003 元` 小标签（悬停看输入/输出明细，接口未返回用量时标「估算」）。
- 消息流：头像在左、昵称在上、气泡在右、时间浅灰小字；自己消息靠右蓝色气泡；每条 AI 消息带浅色引用行（`↪ 回复 #12 · 某某：…`，点击可跳到原消息）；主持人系统消息居中灰字，宣布阶段切换并点名下一位；结尾是「主持结论」收敛卡片。
- 流式输出：气泡逐字出现，气泡下方显示「正在输入…」。
- 上翻历史时不强制拉到底，右下角浮出「有新消息 ↓」。
- 生成中右下角有「■ 停止」；停止后已生成内容保留（标「已停止」），按钮变「▶ 继续」，继续后接着跑并正常生成结论。
- 点击消息气泡/结论卡片可复制。
- 底部 QQ 式输入框：多行、Enter 发送、Shift+Enter 换行、`@` 弹角色候选（方向键+回车选择）。
- 顶栏「用量」弹窗：本场 / 累计 / 今日消耗卡片、计价单位设置、按角色的调用次数与 token/费用明细，每个角色可单独「查询余额」或一键「查询全部余额」。
- 顶栏「外观」弹窗：白天 / 黑夜 / 跟随系统、字号 12–20、字体（默认 / 雅黑 / 宋体 / 楷体 / 等宽）、文字颜色、壁纸（无 / 极光 / 落日 / 薄荷 / 纸纹 / 自定义图片）与壁纸淡化，改完即时生效并写进本机 `config.json`。
- 在线接入等待条：轮到「在线接入」角色发言时，底部出现黄色等待条（角色名 + 提示词预览 + 「复制提示词」/「跳过这步」+ 粘贴框 + 「提交回答」），提交后回答作为该角色发言落进消息流。

## 角色设置

- 自由增减角色；默认 3 个（提议者 / 质疑者 / 补充者）。
- 每个角色可填：显示名称（必填、不可重复）、头像颜色（默认名字首字+色块）、角色定位（提议/质疑/主持人）、API 地址 `base_url`、模型名、输入/输出单价（可选，按「用量」里设的计价单位 / 百万 tokens）、API Key。
- 角色头像：点卡片上的头像可上传图片（自动压成 256px JPEG，存本机 `avatars\` 目录），点「×」清除回到「色块 + 首字」；成员条、消息气泡、@ 候选都会同步。
- 接入方式：`API 直连`（填 base_url / Key / 模型）或 `在线接入（粘贴）`（不调 API、不填 Key，轮到它发言时由你复制提示词到网页版 AI 再粘回）。
- 「＋ 接入新角色」按钮给两种通道：① 复制一段自包含提示词发给能改文件的 AI（含数据目录、config.json 结构、现有角色、字段校验规则），让它把角色配好写进本机配置，也可让它只回一段 JSON 粘回来自动填入；② 一键新建「在线接入」角色。
- 「复制一份」可快速建同平台角色；「删除」后需点「保存并检测」。
- API Key 输入框默认圆点，点「显示」才明文；保存后界面只回传掩码，日志/报错/导出均不含密钥。
- 保存后自动并行试连：成功绿点「已连接（延迟 N ms）」；失败红点「未连接 · 原因」（密钥错误 / 地址不通 / 模型不存在 / 超时 / 请求被限流 / 配置不完整）；有「重新检测」与「重新检测全部」。
- **API 地址可选列表**（`app/providers.py` + `GET /api/providers`）：`base_url` 右侧「常用服务 ▾」弹出可搜索面板，按「官方密钥 / 本机网关 / 国内服务 / 海外服务」分组列出 16 个常用入口（WorkBuddy 访问密钥直连、WorkBuddy 本机网关、Ollama、LM Studio、腾讯云 TokenHub、腾讯混元、DeepSeek、月之暗面 Kimi、阿里云百炼、智谱 GLM、硅基流动、火山引擎方舟、MiniMax、OpenAI、OpenRouter、Groq），选中即回填地址、显示该家的取 Key 位置与建议模型（可点 chip 填入）；末项「自定义地址…」保持手填能力。
- **调用 WorkBuddy**：WorkBuddy 客户端本身不提供 OpenAI 兼容的个人 API，需要本机跑社区网关插件（DSH 的 `dsh-connect-workbuddy` 一类，把 WorkBuddy 账号转成 `http://127.0.0.1:端口/v1`），再在角色里选「WorkBuddy 本机网关（DSH）」，Key 填网关页面的 API Key（常见 `wbg-` 开头，未校验可留空）、模型名点「读取模型」从 `/v1/models` 里选。消耗的是 WorkBuddy 账号积分。
- **WorkBuddy 访问密钥直连（ck_，v1.4.2）**：不用装任何桥，直接在「常用服务」选「WorkBuddy 访问密钥（ck_ 直连）」（地址 `https://copilot.tencent.com/v2`），Key 填 WorkBuddy「API 管理」里 `ck_` 开头的访问密钥即可。平台按 Code CLI 的方式请求官方网关的 `/v2/chat/completions`，并额外带上 `X-API-Key` 与 `X-Product: CLI` 请求头（别家服务商不带这两个头）。该网关没有 `/models` 接口，点「读取模型」会直接返回内置清单（deepseek-v4-pro / deepseek-v4.1-flash / glm-5.3 / kimi-k3-2 / minimax-m3-pay / hy4 等），也可手填其它模型 ID。常见报错已翻译成人话：`invalid_format` → 密钥没复制完整，`not_found` / `invalid_token` → 密钥不存在或已过期需重新生成。国内站账号如报鉴权失败，可把地址换成 `https://www.workbuddy.cn/v2`。属非官方用法，官方收紧时可能失效。
- **扫描本机网关**：面板顶部「扫描本机网关」调 `POST /api/providers/detect-local`，并发探测 127.0.0.1 上 9055 / 9056 / 8790 / 8787 / 8317（WorkBuddy 网关）、11434（Ollama）、1234（LM Studio）的 `/models`，命中的直接列出来点一下就填入；没命中会提示去启动网关或手填。
- **读取模型**：模型名右侧「读取模型」调 `POST /api/providers/models`（`GET {base_url}/models`，密钥框留空时用已保存的密钥），把返回的模型 ID 列成下拉直接选；地址不可达 / Key 无效 / 不支持该接口都会给出明确原因。
- 输入/输出单价的含义：填该模型在服务商处的**每百万 tokens 价格**，程序据此把 token 用量换算成金额；填 0 或留空就只统计 token 不算钱，不会编造金额。

## 用量、费用与余额

- **token 用量**：请求里带 `stream_options: {"include_usage": true}`，优先用接口返回的真实用量；部分中转不认这个字段，会自动去掉重试一次，此时按字数估算（中文 1 字≈1 token，其余 4 字符≈1 token）并在界面标「估算」。不会编造数据。
- **费用**：每条 AI 消息按所属角色的「输入单价/输出单价」（每百万 tokens）换算，单价留 0 就只显示 token 不显示金额。计价单位可在「用量」弹窗里改成 `元`、`积分` 等任意 8 字以内的名称（计入配置 `settings.price_unit`）。
- **统计范围**：每个会话、每个角色、每天以及全局累计都记录在 `usage.json`（本地文件，不上传）；删除角色后历史消耗仍保留在账本里（显示为已删除角色）。
- **余额/剩余额度**：点「查询余额」时按常见 OpenAI 兼容服务的公开接口依次尝试（DeepSeek `/user/balance`、Moonshot `/users/me/balance`、OpenAI/one-api/new-api `/dashboard/billing/subscription` + `/usage`、OpenRouter `/credits`、`/auth/key`）；查到就显示剩余/总额/已用与币种，查不到或服务未开放余额接口时明确显示「无法查询（该服务未提供余额查询接口）」，不影响正常辩论。余额结果只缓存在内存里，重启后重新查询。
- 导出 Markdown 会在头部带上本场消耗（tokens 与估算费用）。

## 外观设置

- 主题：白天 / 黑夜 / 跟随系统（`settings.theme`，跟随系统时监听系统深色模式变化）。
- 字号：12–20 px，界面所有字号按比例缩放（基准 14）。
- 字体：默认（系统无衬线）/ 微软雅黑 / 宋体 / 楷体 / 等宽。
- 文字颜色：自定义主文字色（`#RGB` 或 `#RRGGBB`），留空即用主题默认色。
- 壁纸：4 张内置渐变/纹理 + 自定义图片（自动压到 1920px JPEG，存本机 `wallpaper.*`）；「壁纸淡化」控制遮罩浓度（0–85%），深色主题下遮罩自动换成深色。
- 全部存在 `config.json` 的 `settings` 里，换浏览器/重启都保留；「恢复默认外观」一键还原。

## 在线接入（提示词通道）

- 角色的 `channel` 为 `prompt` 时不调用 API：引擎跑到它这一步会挂起会话（状态 `waiting`），生成一段包含「角色设定 + 辩题 + 此前发言 + 本轮任务 + 字数上限」的提示词。
- 你在等待条里点「复制提示词」→ 粘到任意网页版 AI → 把回答整段粘回 → 点「提交回答」，回答就会作为该角色的发言入列（带 `manual` 标记、无 token 消耗），辩论接着往下走。
- 可「跳过这步」（写一条系统提示后继续）；等待中点停止会清掉等待并把步数回滚，继续后重新生成提示词；重启后仍在等待的会话可以接着贴。
- 适合没有 API 的模型或想省额度；代价是每步要人工复制粘贴一次。

## 性能与流畅度

- **增量状态**：`GET /api/state?session_id=..&after=<最后一条消息 id>` 只回传该消息之后的新消息（附 `messages_offset` / `messages_total`，前端拼接）；`after` 非法或越界自动回落全量。快照不再整会话深拷贝，300 条历史消息下快照耗时约 0.2ms、增量响应约 2KB（全量约 447KB）。
- **自适应轮询**：发言流式输出时 150ms 一拉，等待粘贴/暂停 800ms，空闲 1600ms；页面隐藏（最小化/切后台）完全停拉，切回前台立即刷新。请求带 `cache: "no-store"`，接口响应也返回 `Cache-Control: no-store`，避免嵌入式 WebView 误用旧缓存。
- **少做无用重绘**：外观设置只在数值变化时才重新写 CSS 变量（不再每次轮询整页重算样式）；会话列表/成员条/标题都按内容比对后再改 DOM；打字机滚动用 `requestAnimationFrame` 合并。
- **流式手感**：打字机 40ms 一帧、按差值自适应步长（约 160ms 追平），首字与增量落屏更跟手。
- **传输与落盘**：大响应（前端脚本 83KB→22KB、长会话状态）走 gzip（阈值 4KB，小包不压）；`sessions.json` / `usage.json` 改紧凑 JSON，长历史写盘更小更快（`config.json` 仍保留缩进方便手改）。

## 辩论规则

- 新建辩论时填辩题、轮数（默认 2，最多 2）、单条字数上限（默认 150，40–400）、是否勾选「AI 主持」。
- 不点「开始辩论」不会自动跑；随时可停止/继续。
- 主持人不调模型：阶段消息、点名、收敛卡片由程序按规则生成；只有勾选「AI 主持」且存在「主持人」定位角色时才占用模型。
- 第 1 轮各自立论：每个角色只看到辩题和自己的设定，互相看不到。
- 第 2 轮交叉质询：带全部历史；每条质疑写成「质疑 #编号（对象）：…」，引用行与正文编号强制一致；被质疑方只能以「接受并修改：」或「反驳并说明理由：」开头。
- 顺序：按角色列表从上到下，第 2 轮轮换一位先发言（避免同角色总占先手）。
- 超时 60 秒/次，失败重试 2 次；429 等 10 秒再重试；仍失败→标「未连接」并跳过本轮，其余照常；同一角色连续失败 3 次→停止该角色参与本轮，不崩程序。
- 单条输出超过字数上限会被截断到上限。

## 数据与安全

- 配置/会话/用量/头像/壁纸/导出在本机用户目录：
  - Windows：`%APPDATA%\MultiAIDebate\`（`config.json`、`sessions.json`、`usage.json`、`avatars\`、`wallpaper.jpg`、`exports\`）
  - macOS：`~/Library/Application Support/MultiAIDebate/`
  - Linux：`~/.multi-ai-debate/`
  - 可用环境变量 `DEBATE_DATA_DIR` 覆盖（测试用）。
- 关掉重开后角色配置与历史会话都在；上次仍在进行的会话会保持为「已暂停」，再次打开会提示「上次有一场未完成的辩论，是否继续？」。
- API Key 只保存在本机 `config.json`，不写进代码、不随导出/日志/报错输出。
- 网页版默认只听 `127.0.0.1`；对外监听必须带口令（请求头 `X-Debate-Token` 或 `?token=`，界面会弹口令框）。启动时打印的 `http://.../?token=...` 可直接点开：页面会记住口令并把它从地址栏移除。
- 跨站防护：所有写接口校验 `Origin` / `Sec-Fetch-Site`，第三方网页发起的请求一律 403；请求体不是 JSON 对象时返回 400 而不是 500；角色 id 与颜色有白名单校验。
- 访问日志会把 `?token=...` 打码，不落明文口令；导出去密钥的正则覆盖 `sk-`/`pk-`/`Bearer` 等常见形态。

## 版本检测、在线升级与卸载

**版本从哪来**：`app/version.py` 里的 `VERSION`（唯一来源，界面、安装器、卸载登记、打包脚本都读它）与 `UPDATE_REPO`（默认 `jiao13141314-maker/multi-ai-debate`）。更新检查读 GitHub 的 `releases/latest`，升级包取 Release 附件 `MultiAIDebate.exe`。

**界面上怎么用**：顶栏右上角有版本号按钮（如 `v1.4.6`），点开是「关于与更新」：

- 启动后静默查一次（服务端缓存 5 分钟），有新版本时版本号右上角亮红点，并弹一条不会打断操作的提示；
- 弹窗里可点「检查更新」（`?force=1` 绕过缓存），会列出新版本号、发布时间、更新说明与附件；
- **安装版（打包后的 exe）**：点「下载并升级」→ 后台下载 + sha256 校验 → 让**下载好的新版 exe 自己**接替（拉起 `新版exe --finish-update <目标> <旧pid>`）：等旧进程退出 → 复制到同目录 `.new` 并校验哈希 → 留一份 `.bak` 备份后换上去 → 启动新版并观察 5 秒（仍在运行或正常退出算成功）→ 确认成功才清掉备份。若新版启动即异常退出或打不开，会自动用 `.bak` 回滚旧版并提示。下载时的 sha256/大小校验失败会当作该源失败，继续试下一个源（镜像→其它镜像→官方直连）。全程不经过 PowerShell/cmd（旧做法容易被安全软件静默拦截，表现就是「提示重启但没重启、还是旧版」），每一步都写进 `%APPDATA%\MultiAIDebate\update.log`；只有在新版进程拉不起来时才回退到改进后的 PowerShell 脚本。失败会弹系统提示框写明「手动把哪个文件复制到哪」，并保留新版文件不删；
- **网页版/源码运行**：不能替换正在运行的程序，按钮变成「下载新版」，直接打开 Release 附件或发布页；
- **升级日志**：更新区多一个「升级日志」按钮，点开显示最近一次升级的每一步（准备 → 覆盖 → 启动 / 失败原因），出问题直接把这段发出来就能定位；接口 `GET /api/update/log`。
- **更新源可自选、可加多个自己的源**（像 API 地址那样）：输入框右侧「选更新源 ▾」弹出可搜索面板，列出「内置源（官方默认仓库）」与「我的源（自己加的）」；面板上方搜索框里粘贴 `owner/repo` 或 GitHub 链接会直接出现「＋ 添加并使用」，点一下加入「我的源」并切换过去；每个自定义源右侧有 × 可移除（移除的正好是当前选中源时自动回落到官方源）；末项「手动填写…」仍可直接手填 + 点「保存」。设置存在 `settings.update_sources`（最多 10 个）与 `settings.update_repo`（当前选中）。
- **自动选最快的源**（`settings.update_auto`，默认开）：「自动选最快的源」勾上后，每次检查更新/下载都会把候选源（当前选中 + 我的源）并发测速，取「能拿到版本且最快」的那个；它挂了会自动换下一个可用的源；只有 1 个源时等价于原来的行为。全部源都不可用时把每个源的失败原因合并提示。检查结果那一行会标注「来源 owner/repo（自动选最快 N ms，共测 N 个源）」。
- **镜像加速**（`settings.update_mirror`，默认开）：内置 3 个 GitHub 反代镜像 —— `gh-proxy.com`、`ghproxy.monkeyray.net`（都能反代接口 + 加速下载）、`ghproxy.net`（只加速下载）。开启后每次检查/测速都按「仓库 × 镜像」并发比较（直连也参与），自动选最快的那个；某个镜像挂了换下一个，全挂回退官方直连；下载时依次试「选中的镜像 → 其它镜像 → 官方直连」，文件仍按附件 sha256 校验。界面「自动选最快的源」旁边多一个「镜像加速」勾选框，测速列表每行右侧会标出用的是哪个镜像；检查结果行会写「来源 owner/repo · 镜像 gh-proxy.com（自动选最快 N ms，共测 N 个源）」。镜像都是第三方免费服务、随时可能失效，所以只当候选、不会写死。
- **测速**：点「测速」调 `POST /api/update/probe`，把每个（源 × 镜像）的连通状态、耗时（毫秒）、最新版本号或错误列出来，并标出「最快」；没有开启自动选源时会额外提示仍只用当前选中的源。
- 任何失败（断网、仓库没发版、接口限流、没有 exe 附件、校验不过）都只给中文原因，不会假装升级成功。

接口：`GET /api/version`（含 `default_repo` / `selected` / `sources` / `auto` / `mirror` / `mirrors`）、`GET /api/update/sources`、`POST /api/update/probe`、`GET /api/update/check?force=1`、`POST /api/update/download`（服务端自己再从 GitHub 取附件地址，不接受前端传 URL；自动模式下由服务端决定用哪个源）、`GET /api/update/progress`、`POST /api/update/apply`、`GET /api/update/log`。下载状态在内存里，同一时刻只允许一个下载。

**卸载（控制面板 / 360 软件管家可识别）**：

- 安装时由 `build/windows/register_app.ps1` 写入 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\MultiAIDebate`，带 `DisplayName` / `DisplayVersion` / `Publisher` / `DisplayIcon` / `InstallLocation` / `UninstallString` / `QuietUninstallString` / `EstimatedSize` / `InstallDate` / `NoModify` / `NoRepair` / `URLInfoAbout` —— 这正是「程序和功能」与 360 软件管家「软件卸载」列表读取的位置，免管理员权限（写当前用户）。
- 卸载动作：`MultiAIDebate.exe --uninstall`（`QuietUninstallString` 是 `--uninstall --silent`）。交互模式弹系统对话框问「是＝连数据一起删 / 否＝只卸程序保留数据 / 取消＝不卸」。
- 因为 Windows 不让程序删掉正在运行的自己，主程序收到请求后写一个临时 PowerShell 脚本并立刻退出，由脚本等进程退出后收尾：删 exe（带重试）、删桌面与开始菜单快捷方式、删两个注册表键（Uninstall 项与 `HKCU\Software\MultiAIDebate`）、清理升级临时包；**安装目录只在为空时才删**（默认装在 `build\windows`，里面还有源码时绝不能递归删）；用户数据默认保留，只有 `--purge-data` 才删。交互确认框里选「否＝保留数据」时以这次选择为准（即使命令行带了 `--purge-data`）；`--purge-data` 只在 `--silent` 静默模式下按参数生效。exe 删不掉时脚本会报错退出并保留卸载登记，不再提示“已卸载”。
- 更新检测读的是 GitHub 的公开接口，**仓库必须是 public**；仓库还是私有时匿名访问会 404，界面会提示「还没有发布版本，或仓库不存在/不公开」。在仓库 Settings → General → Danger Zone → Change visibility 改成 Public 即可（或把「更新源」改成自己的 public 仓库）。
- 360 软件管家如果没立刻显示，点一下它的「刷新/重新扫描」；它是按注册表扫描本机已装软件的，装完才登记的那一条要等下次扫描。
- 命令行也可用：`MultiAIDebate.exe --version` 看版本，`--uninstall --silent` 静默卸载，`--uninstall --silent --purge-data` 连数据一起清（交互模式以确认框选择为准）。

## 测试

```bash
# 1) 起假 LLM（不需要联网，合法 key 为 sk-good-*，模型 mock-model）
python tests/mock_llm.py                       # 127.0.0.1:18081

# 2) 起干净的测试实例
DEBATE_DATA_DIR=/tmp/debate_test python app/server.py --port 8000

# 3) 后端接口验收（32 项）
python tests/api_test.py

# 4) 浏览器界面验收（Playwright，23 项，截图输出到 tests/shots/）
python tests/ui_test.py

# 5) 补充界面验收（14 项：@ 候选、复制一份、成员悬浮模型名、AI 主持勾选、删除角色）
TEST_BASE=http://127.0.0.1:8000 python tests/ui_extra_test.py

# 6) 审计修复回归 + 用量/余额后端验收（40 项：并发会话停止、首字前停止、CSRF、请求体校验、导出标题、id 校验、selftest 副作用、desktop 回退顺序、用量/费用/余额/估算降级）
python tests/fix_test.py

# 7) 用量与余额界面 + ?token= 链接 + 单卡重新检测保存（16 项，Playwright）
python tests/usage_ui_test.py

# 8) 外观/头像/提示词通道验收（65 项：主题·字号·字体·文字色·壁纸/头像上传清除/两通道提示词/等待条·跳过·停止回滚）
python tests/look_test.py

# 9) 性能与流畅度回归（19 项：增量状态合并/越界回落/no-store/gzip/增量轮询/空闲放慢/后台暂停/无重复渲染）
TEST_BASE=http://127.0.0.1:8000 MOCK_BASE=http://127.0.0.1:18081/v1 python tests/perf_test.py

# 10) 安装向导（56 项：核心逻辑自检/静默与交互安装/三页 GUI 实跑/快捷键/取消/错误分支/布局不越界/回调不泄漏）
python tests/installer_test.py

# 11) 版本检测/升级/卸载（105 项，自带假 GitHub 与程序实例，不用先起别的服务）
#     含 semver 比较、缓存、下载 sha256 校验、404/限流/无附件降级、更新源校验、界面弹窗（明暗两套）
python tests/update_test.py

# 12) 常用服务商预设与 WorkBuddy 接入（41 项：预设接口结构、读取模型列表/复用已存密钥/错误分支、本机扫描、界面面板分组·搜索·回填·建议模型·读取模型·Esc 与点击外关闭、深色截图）
TEST_BASE=http://127.0.0.1:8000 MOCK_BASE=http://127.0.0.1:18081/v1 python tests/providers_test.py

# 13) 更新源多选 / 自动选最快 / 测速（53 项，自带假 GitHub 与程序实例；含 slow 慢源验证真的挑最快的、坏源回退、全部失败合并报错、下载也走最快源、界面选源/添加/删除/测速/开关自动）
python tests/update_sources_test.py

# 14) 镜像加速（32 项，自带假 GitHub；含内置镜像清单、仓库×镜像组合测速、直连挂了自动切镜像、
#     镜像下载与失败换源、sha256 校验拒收、update_mirror 开关）
python tests/mirror_test.py

# 15) WorkBuddy 访问密钥直连（38 项，自带假网关；含预设与内置模型清单、X-API-Key/X-Product 请求头、
#     不误伤其他服务商、静默读取模型、401 三种报错文案、非流式与流式端到端）
python tests/workbuddy_ck_test.py

# 16) 自替换升级（36 项；含新版自替换覆盖·备份·启动、旧进程等待、不可写/启动失败的提示、启动即崩回滚、
#     --finish-update 参数解析、日志读写与只取尾部、回退脚本健壮性、启动清理）
python tests/update_apply_test.py

# 17) 桌面壳验证：自检内置后端 + Linux 下用虚拟显示器跑真实窗口并截图
DEBATE_DATA_DIR=/tmp/debate_desktop python desktop.py --selftest
xvfb-run -a -s "-screen 0 1400x900x24" python desktop.py   # 需 pywebview + Qt/GTK

# 18) 第二轮审计修复回归（36 项，纯本地）：reasoning 不当正文、SSE 编码、Key 作用域、损坏配置备份、
#     立论不泄题、否定反驳、引用一致、自动选源作用域、sha256 换源、Host 校验、单实例锁等
python tests/audit_fix_test.py

# 19) 前端修复的浏览器回归（9 项，需先起 8000 与 mock 18081）
#     Key 重绘保留、关闭外观立即保存、@ 候选不消失、双击只开一场、关“关于”后下载继续
TEST_BASE=http://127.0.0.1:8000 MOCK_BASE=http://127.0.0.1:18081/v1 python tests/frontend_fix_test.py
```

全部测试合计 615 项（接口 32 + 主界面 23 + 补充界面 14 + 修复回归 40 + 用量界面 16 + 外观与通道 65 + 性能 19 + 安装向导 56 + 版本/升级/卸载 105 + 服务商预设与 WorkBuddy 41 + 更新源多选与自动选源 53 + 镜像加速 32 + WorkBuddy 密钥直连 38 + 自替换升级 36 + 第二轮审计修复 36 + 前端修复 9）。`tests/installer_test.py` 自己会用 `xvfb-run` 重开虚拟显示器，不需要先起服务器。

桌面壳已实测（Linux/Xvfb，截图见 `tests/shots/desktop_window.png`）：`desktop.py` 起独立窗口、窗口内渲染同一份聊天界面、无地址栏与标签页、窗口 ID 可被 `xdotool` 找到、`--selftest` 返回 0；Windows 上同一路径改用 WebView2 渲染，未在本环境验证。

## 已知边界

- 此处构建环境是 Linux，无法生成或运行 Windows PE 可执行文件；`dist\MultiAIDebate.exe`（打包中间产物，随后由安装步骤复制到你选的目录）需在 Windows 上执行 `build_windows.bat` 或在 GitHub Actions 的 Windows runner 上构建。`desktop.py` 逻辑与网页版共用同一后端/前端，桌面差异仅在窗口壳（pywebview）。窗口壳本身已在 Linux/Xvfb 下用同一份 `desktop.py` 跑通（Qt/WebEngine 代替 WebView2，见 `tests/shots/desktop_window.png`），但 Windows 的 WebView2 分支仍需在 Windows 上确认一次。
- Windows 10 需已安装 WebView2 Runtime（Win11 自带，Win10 多数已随更新安装）。
- 仅支持 OpenAI 兼容的 `/chat/completions` 接口（含流式）；不处理 tool calling / 多模态输入。
- 在线接入（`prompt` 通道）是人工粘贴，不自动调用网页版 AI；等待期间不消耗任何额度，也不会计入用量统计。
- 余额能否查到取决于服务商是否开放接口：第三方中转若未实现上述任一接口，只能显示本机累计消耗（tokens/费用），无法显示真实余额；单价默认为 0（只统计 token），需要填了单价才有金额。
