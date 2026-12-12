# human-computer-use (v2.0.0)

面向 **Debian / Linux X11** 桌面的高速拟人鼠标轨迹 **Model Context Protocol (MCP) Server**，专为 **Google Antigravity** 等支持 MCP 的 AI Agent 设计。

## 核心特性

1. **原生 `Xlib` 极速拟人鼠标轨迹**：
   - 基于 [`Tomotsugu-dev/HumanMoveMouse`](https://github.com/Tomotsugu-dev/HumanMoveMouse) 的真人采样统计模型（`PCA + GMM`），保留非对称加减速 `dt`、自然弧度与微颤。
   - 使用 `python-xlib` (`XTEST`) 持久连接与单调时钟截止时间调度替代 `PyAutoGUI` 逐步同步阻塞，单次跨屏滑行仅需 `0.2s~0.4s`。
   - 保留物理紧急中止保护：鼠标滑行期间将物理鼠标猛推至屏幕最左上角 `(0, 0)` 即可立即中断。
2. **零无障碍树 / 零浏览器自动化注入**：
   - 纯系统级 `X11` 截屏与原生输入，不依赖 `AT-SPI2` 无障碍合成点击，不向浏览器注入 CDP / WebDriver 协议，可直接操作日常已登录的真实 Chrome 与本地桌面应用。
3. **`run_batch` 批量连招执行**：
   - 支持在单次大模型轮次内连续执行“点击 -> 清空输入标题 -> 填写正文 -> 自动添加多个 `#话题` -> 滚动页面 -> 系统文件框选文件”，大幅减少多模态往返耗时。
4. **`select_file_dialog` 一秒选文件 & `open_chrome_tabs` 多标签页并行**：
   - 针对 Linux GTK 文件选择框通过 `Ctrl + L` 自动粘贴绝对路径确认，告别视觉翻找目录；支持一次性在日常 Chrome 中并行打开多个平台上传页。
5. **轻量截图与自动坐标缩放还原**：
   - 默认输出 `1280x800` 高速预览图（约 `70ms`，降低 75% 视觉 Token 消耗），服务端自动将点击坐标还原至物理桌面真实分辨率（如 `2560x1600`）；支持 `detail="high"` 切换原生 `1:1` 截图。

---

## 系统依赖（Debian / Ubuntu X11）

```bash
sudo apt update && sudo apt install -y xdotool wmctrl xclip
```

## 安装部署

推荐使用 [`uv`](https://docs.astral.sh/uv/) 创建虚拟环境并安装依赖：

```bash
git clone git@github.com:jist319/human-computer-use.git
# 或 https://github.com/jist319/human-computer-use.git
cd human-computer-use

uv venv .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

## 接入 Antigravity (`~/.gemini/config/mcp_config.json`)

将仓库路径替换为你的本地实际路径：

```json
{
  "mcpServers": {
    "human-computer-use": {
      "command": "/path/to/human-computer-use/.venv/bin/python",
      "args": [
        "/path/to/human-computer-use/server.py"
      ],
      "env": {
        "PATH": "/usr/local/bin:/usr/bin:/bin"
      }
    }
  }
}
```

配置保存后，在 Antigravity 界面打开 **Additional Options (`...`) > MCP Servers** 刷新连接即可生效。

---

## 提供的 MCP 工具一览（共 15 个）

| 工具名 | 说明 |
| :--- | :--- |
| `screenshot` | 截取桌面画面（`detail="standard"` 默认 `1280x800`，`detail="high"` 原生分辨率） |
| `run_batch` | 在单轮调用中顺序执行多步 UI 连招，遇到错误或 `(0,0)` 紧急中断立即停止 |
| `open_chrome_tabs` | 在当前运行中的日常 Chrome 内一次性并行打开多个 URL 标签页 |
| `switch_chrome_tab` | 快速切换 Chrome 标签页（按 `1~9` 序号或 `next` / `prev`） |
| `select_file_dialog` | 在已打开的 Linux GTK 文件选择框中通过 `Ctrl + L` 一秒选中本地视频/图片 |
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
