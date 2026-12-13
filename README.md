# human-computer-use (v2.5.1)

面向 **Debian / Linux X11** 桌面的高速拟人鼠标轨迹 **Model Context Protocol (MCP) Server**（集成 **本地 ONNX `RapidOCR` 结构化屏幕 DOM** + **TypeSafe JEV `jev-1.14.0` 毫秒级视觉闭环定位** + **`HumanMoveMouse` 零 CDP 物理轨迹**），专为 **Google Antigravity** 等支持 MCP 的 AI Agent 设计。

## 核心特性

1. **「本地 ONNX 屏幕结构化 DOM + JEV 小脑 + 大模型纯文本极速决策」（`get_screen_map` / `click_element` / `jev_autopilot`）**：
   - **彻底消除大图思考等待（`60s -> ~0.5s`）**：内置本地 CPU ONNX `RapidOCR`（`screen_dom.py`），约 `0.5s` 将 `2560x1600` 全屏画面转化为按行对齐的 `[#1]..[#N]` 结构化文本与数据表格（`rows_view`），大模型无需看截图即可秒读各平台播放量/点赞/完播率，并通过 `click_element(id)` 零像素误差精准点击。
   - **混合自主导航（`jev_autopilot` / `run_smart_flow`）**：将 `RapidOCR` 像素级精准文本框与 **TypeSafe JEV (`jev-1.14.0`)** 的 `choice + box + noul` 视觉定位融合——有字菜单/按钮直接命中 OCR 精确框，无字图标（`×` 关闭弹窗等）自动回退 JEV 视觉框，自动确认系统 GTK `保存(S)` 弹窗并返回纯文本 `screen_map_rows` + `downloaded_files`。
   - **同屏多字段合并定位 & 站点记忆**：同一表单连续的标题框、正文框共享 **1 张截图 + 1 次 JEV 请求**；对低置信度小控件自动裁剪 `2560x1600` 原生高清局部图二次放大精定位，并缓存至 `logs/site_memory.json`。
   - **全程零 Chrome 扩展、零 `chrome.debugger` (CDP)**：所有点击和输入 100% 走系统外层 X11 + `HumanMoveMouse`，兼顾极速与最高风控隐蔽性。

1. **原生 `Xlib` 极速拟人鼠标轨迹**：
   - 基于 [`Tomotsugu-dev/HumanMoveMouse`](https://github.com/Tomotsugu-dev/HumanMoveMouse) 的真人采样统计模型（`PCA + GMM`），保留非对称加减速 `dt`、自然弧度与微颤。
   - 使用 `python-xlib` (`XTEST`) 持久连接（带断线自动重连）与单调时钟截止时间调度，单次跨屏滑行仅需 `0.2s~0.4s`。
   - 保留物理紧急中止保护：鼠标滑行期间将物理鼠标猛推至屏幕最左上角 `(0, 0)` 即可立即中断。
2. **零无障碍树 / 零浏览器自动化注入**：
   - 纯系统级 `X11` 截屏与原生输入，不依赖 `AT-SPI2` 无障碍合成点击，不向浏览器注入 CDP / WebDriver 协议，可直接操作日常已登录的真实 Chrome 与本地桌面应用。
3. **`run_batch` 批量连招执行**：
   - 支持在单次大模型轮次内连续执行“点击 -> 清空输入标题 -> 填写正文 -> 自动添加多个 `#话题` -> 拖拽/滚动页面 -> 系统文件框选文件”，大幅减少多模态往返耗时。
4. **`select_file_dialog` 安全一秒选文件 & `open_chrome_tabs` 多标签页并行**：
   - 针对 Linux GTK / Portal 文件选择框通过 `Ctrl + L` 自动粘贴绝对路径确认；内置**防误触浏览器地址栏保护**（未检测到文件弹窗时自动中止 `Ctrl + L`）。
5. **双通道轮转日志与耗时瓶颈遥测（`logs/`）**：
   - **`logs/server.log`**：人类可读的运行日志（含会话 ID、坐标换算、窗口状态、异常堆栈，自动按体积轮转）。
   - **`logs/actions.jsonl`**：结构化动作与耗时审计日志，自动记录每次调用的**本地执行耗时（`duration_ms`）**与**大模型看图思考间隔（`idle_gap_ms`）**，支持一键分析耗时瓶颈并回放坐标轨迹。
   - **`logs/error_shots/`**：工具或批量步骤失败时自动抓取现场桌面快照并自动清理旧文件（默认保留最近 30 张）。

---

## 目录结构

```text
HumanComputerUse/
├── AGENTS.md                   # Antigravity 项目级工作区规则（自动加载）
├── ROADMAP.md                  # 版本演进与下一步多平台提速路线图
├── README.md                   # 项目说明文档
├── pyproject.toml              # 包定义、脚本入口与 pytest 配置
├── requirements.txt            # 运行时依赖列表
├── .env.example                # 日志与轨迹参数环境变量模板
├── server.py                   # MCP stdio 启动入口（支持 --doctor 自检）
├── human_computer_use/         # 核心模块化包
│   ├── config.py               # 环境变量与路径配置管理
│   ├── logger.py               # 双通道轮转日志（server.log + actions.jsonl）与失败快照
│   ├── x11_driver.py           # Xlib XTEST 拟人轨迹驱动、截屏与坐标自适应缩放
│   ├── desktop_ops.py          # 窗口管理、防乱码粘贴、安全文件弹窗选择、保存弹窗确认、Chrome 标签控制
│   ├── screen_dom.py           # 本地 ONNX RapidOCR 结构化屏幕 DOM 提取与行对齐 [#ID] 映射
│   ├── jev_client.py           # TypeSafe JEV (jev-1.14.0) 视觉定位与 DOM choice 混合路由客户端
│   ├── smart_flow.py           # run_smart_flow / jev_autopilot / click_element 闭环执行引擎
│   ├── batch.py                # run_batch 多步批量执行引擎
│   └── mcp_server.py           # MCP 工具注册与遥测包装
├── scripts/
│   ├── doctor.py               # X11 显示、系统依赖、JEV Key、轨迹与截图速度自检工具
│   ├── install_customizations.py # 一键将全局提速 Rule 与 Skill 软链接挂载到 ~/.gemini/config/
│   ├── log_report.py           # actions.jsonl 耗时拆解（本地执行 vs JEV vs 大模型思考）报表工具
│   └── test_jev_vision.py      # 当前桌面 JEV 视觉定位毫秒测速与绿框预览生成工具
├── customizations/             # 跨项目生效的 Antigravity 全局提速 Rule 与 Skill 备份源码
├── tests/                      # pytest 单元测试套件
└── logs/                       # 运行时日志输出目录（已被 .gitignore 忽略）
```

---

## 系统依赖与安装部署（Debian / Ubuntu X11）

```bash
sudo apt update && sudo apt install -y xdotool wmctrl xclip x11-utils

uv venv .venv --python 3.11
uv pip install --python .venv/bin/python -r requirements.txt
uv pip install --python .venv/bin/python pytest
```

运行环境自检与单元测试：

```bash
.venv/bin/python scripts/doctor.py
.venv/bin/python -m pytest
```

---

## 接入 Antigravity (`~/.gemini/config/mcp_config.json`)

```json
{
  "mcpServers": {
    "human-computer-use": {
      "command": "/path/to/HumanComputerUse/.venv/bin/python",
      "args": [
        "/path/to/HumanComputerUse/server.py"
      ],
      "env": {
        "PATH": "/home/your-user/.local/bin:/usr/local/bin:/usr/bin:/bin"
      }
    }
  }
}
```

修改代码或配置后，在 Antigravity 界面打开 **Additional Options (`...`) > MCP Servers** 刷新连接即可生效。

同时可一键挂载跨项目全局提速规则与技能（软链接至 `~/.gemini/config/`，让其他所有项目自动优先调用 `run_smart_flow`）：

```bash
.venv/bin/python scripts/install_customizations.py
```

---

## 配置 TypeSafe JEV API Key（热生效，无需重启）

编辑项目根目录下的 `.env` 文件，填入你在 `https://console.typesafe.ai/home` 获取的 API Key（服务支持动态热读取 `.env`，保存后立即生效）：

```ini
TYPESAFE_API_KEY=你的_TypeSafe_API_Key
```

保存后可在终端一键实测当前桌面视觉定位速度与准度（不会移动鼠标，并会在 `logs/jev_last_preview.jpg` 生成带绿色边界框的预览图）：

```bash
.venv/bin/python scripts/test_jev_vision.py
# 或指定要寻找的界面控件：
.venv/bin/python scripts/test_jev_vision.py --target "上传视频按钮" --target "浏览器地址栏"
```

---

## 日志查看与耗时瓶颈分析

可复制 `.env.example` 为 `.env` 自定义日志级别、轮转大小或文本脱敏开关（`HCU_REDACT_TEXT=true`）：

```bash
# 实时查看可读运行日志
tail -f logs/server.log

# 查看结构化动作日志与“本地键鼠耗时 vs 大模型思考耗时”拆解报表
.venv/bin/python scripts/log_report.py

# 仅查看最近 30 条动作事件或导出 JSON 统计
.venv/bin/python scripts/log_report.py --tail 30
.venv/bin/python scripts/log_report.py --json
```

---

## 提供的 MCP 工具一览（共 21 个）

| 工具名 | 说明 |
| :--- | :--- |
| `get_screen_map` | **纯文本极速读屏首选**：本地 ONNX `RapidOCR`（~0.5s）将 `2560x1600` 屏幕转化为按行对齐的 `[#ID]` 结构化文本与数据表（零图片 Token 开销，可选融合 JEV 无字图标框） |
| `click_element` | **零误差 `[#ID]` 操作**：用 2D 高斯拟人轨迹精准点击 `get_screen_map` 返回的 `#element_id`（支持连带输入文本、`#话题`、选文件，并自动刷新纯文本屏幕字典） |
| `jev_autopilot` | **混合自主导航首选**：只需给一句总目标，本地 `RapidOCR + JEV (choice + box)` 每 ~0.8s 自主点菜单/切标签/点下载/回车确认保存框，结束后直接返回纯文本 `screen_map_rows` 与 `downloaded_files` |
| `run_smart_flow` | **多步/多标签闭环首选**：单轮一次性下发多平台任务流（支持 `extract_screen_map`、`click_element`、`autonomous_goal`、`optional: true` 及同屏多字段合并定位） |
| `jev_inspect` | 通过 TypeSafe JEV (`jev-1.14.0`) 单次并发定位当前桌面多个目标控件的物理像素坐标、存在概率与页面状态 |
| `screenshot` | 截取桌面画面（`detail="standard"` 默认 `1280x800`，`detail="high"` 原生分辨率） |
| `run_batch` | 在单轮调用中顺序执行多步 UI 连招（含点击、拖拽、输入、加话题、选文件等），遇错即停并保存现场快照 |
| `open_chrome_tabs` | 在当前运行中的日常 Chrome 内一次性并行打开多个 URL 标签页 |
| `switch_chrome_tab` | 快速切换 Chrome 标签页（按 `1~9` 序号或 `next` / `prev`） |
| `select_file_dialog` | 在已打开的 Linux GTK / Portal 文件选择框中通过 `Ctrl + L` 安全一秒选中本地文件 |
| `click` | 沿拟人轨迹滑行至 `(x, y)` 并模拟真实手指按压-释放时长完成点击 |
| `move_mouse` | 沿拟人轨迹平滑移动光标至 `(x, y)`（适合触发悬停展开菜单） |
| `drag` | 拟人轨迹按住拖拽（禁止用于验证码滑块） |
| `scroll` | 可选滑至指定位置后按自然节奏滚动鼠标滚轮 |
| `type_text` | 防输入法拼音乱码的中英文文本输入（支持 `clear_first=true` 先清空再粘贴） |
| `add_hashtags` | 批量输入创作者后台 `#话题` 标签（自动等待候选框弹出并回车确认） |
| `press_key` | 发送单个按键或组合快捷键（如 `Return`、`Escape`、`ctrl+a`、`ctrl+w`） |
| `list_windows` | 列出当前 X11 桌面所有窗口及焦点状态 |
| `activate_window` | 按 `window_id`、`title` 或 `wm_class` 将目标窗口切至前台 |
| `get_cursor_position` | 获取当前鼠标实时坐标与桌面物理分辨率 |
| `get_diagnostics` | 返回 X11 连接状态、系统二进制依赖检查、日志路径以及当前会话的本地执行/大模型等待耗时统计 |
