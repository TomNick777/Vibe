# Vibe

<img src="assets/brand/vibe-icon.png" alt="Vibe 圆环眼睛 Logo" width="180">

Vibe 是基于 **M5Stack StopWatch** 的桌面语音伙伴：集 **BLE 蓝牙语音输入**、**Grok Bot 订阅语音对讲与回复播报**、**AI 额度圆环面板**、**23 套长眼睛表情** 与 **Windows Bridge 原生桌面端** 于一体，保留官方出厂应用与双 OTA 分区。

当前版本：**0.2**（开发中包含桌面仪表盘、双主题、表情管理与 Wi-Fi Grok 对话）。

---

## 核心特性

- **双模式语音输入**：轻触圆屏在 `VOICE INPUT`（普通语音输入）与 `GROK VOICE`（Grok 订阅语音对话）之间切换，顶部常驻显示当前模式。
- **AI 额度圆环**：左半环以青色外线显示 Codex 周剩余、橙色内线显示 5 小时剩余（同轨双线），右半环以紫色显示 X 共享周剩余；缺失显示 `--`，缓存或过期数据暗显。
- **长眼睛表情系统**：纯色无高光长胶囊眼睛，支持连接睁眼、待机微动作与语音/异常/确认状态反馈；内置 23 套表情，可在电脑端预览与勾选待机轮播。
- **Grok Bot 订阅语音与伴读气泡**：在 `GROK VOICE` 模式下按住 A 键提问，通过局域网 Wi-Fi/TLS 音频通道直连 Bridge 与 Grok Bot，支持深色 24px 中文伴读气泡与 ADPCM 边收边播。
- **Windows Bridge 原生桌面端**：系统托盘常驻，提供设备概览、表情管理、偏好设置与 Wi-Fi 配网，支持 **经典 / 新野兽派** 双主题即时切换与记忆。

---

## 工作模式与双通道架构

| 模式 | 触发方式 | 传输链路 | 用途与行为 |
| --- | --- | --- | --- |
| **VOICE INPUT**（默认） | 按住 A 键说话，松开结束 | 设备 → BLE HID/音频 → Bridge → `CABLE Input` → `CABLE Output` | 映射 `Ctrl+Win`（HID `0x09`），驱动微信输入法等语音转文字；B 键发送 `Return`（长按 `Ctrl+Return`）。不改系统默认播放设备，不保存或上传录音。 |
| **GROK VOICE** | 轻触屏幕切换后，按住 A 键说话（最长 30 秒），松开提交 | 设备 → 2.4GHz Wi-Fi（固定证书 TLS + 随机令牌，TCP `18744`）→ Bridge → Grok Bot 0.72.1 | 复用桌面端已有登录（无需开发者 API Key），支持上下文记忆、历史查询、任务交办与结果回流；不发送普通输入键盘按键，B 键不发送输入，A+B 退出保留。 |

在 `GROK VOICE` 模式下，Bridge 收齐最长 20 秒原生语音回复后，设备眼睛在 420ms 内缩小并退至左侧，右侧弹出深色伴读气泡（24px Medium 白字），支持上下滚动、展开/返回阅读、手动收起以及按住 A 键继续提问；同步以 IMA-ADPCM 约 640ms 缓冲后边收边播。

---

## 圆屏界面与设计

<img src="docs/images/vibe-0.2-home.png" alt="Vibe 0.2 当前界面：左侧青橙双线、右侧紫环与中央眼睛" width="320">

> 上图为依据固件绘制几何逻辑还原的界面预览截图（使用示例额度，非设备实拍）。当前开发版在此基础上于顶部增加了输入模式标识，支持轻触切换。

- 蓝牙名称为 `Vibe-*`，Bridge 同时兼容旧前缀 `M5Codex-*`。
- 此前的三套淘汰方案与原始设计预览保存在 [设计归档](docs/designs/README.md)，仅供查看设计演进过程。

---

## Windows Bridge 桌面端

Bridge 运行于 Windows 系统托盘，提供以下核心能力：

- **浅色侧栏与圆角卡片布局**：包含 **设备概览**（圆屏状态示意、BLE 连接、虚拟麦克风、录音阶段、三项独立额度进度条与重置倒计时、最近活动）、**表情管理** 与 **偏好设置** 三页。
- **双主题即时切换**：窗口顶部支持 **经典**（`classic`）与 **新野兽派**（`brutalist`）即时切换并自动保存到 `desktop_theme`，切换时保留当前页面、窗口大小及未保存草稿。
- **23 套长眼睛表情管理**：17 个可选待机轮播表情 + 6 个仅试播功能候选，支持按全部/已应用/未应用/仅试播筛选与设备上实时试播，并单独展示 8 种既有自动功能状态的真实触发条件。
- **Grok Wi-Fi 配网**：在偏好设置“Grok Wi-Fi 配网”中填写 2.4GHz SSID、密码与电脑局域网 IPv4，首次通过已配对加密 BLE 下发至设备独立 NVS；之后离开蓝牙范围仍可通过局域网对话。
- **X 共享周额度自动续期**：从官方 `~/.grok/auth.json` 只读账单接口读取统一计费周池；凭据接近到期时通过官方 `grok agent --no-leader stdio` 认证接口请求静默续期，不向配置或日志写入密钥。
- **单实例与启动模式**：使用 `127.0.0.1:18743/health` 作为只读单实例存活检查（不接受 HTTP 控制请求）；支持 `-ShowWindow` 直接打开状态页，以及 `-Headless` 纯后台运行。

---

## 快速开始

### 1. 安装并检查 Windows Bridge

```powershell
uv venv --python 3.12 windows_bridge/.venv
uv pip install --python windows_bridge/.venv/Scripts/python.exe -e "windows_bridge[dev]"
./scripts/start-vibe.ps1 init
./scripts/start-vibe.ps1 doctor
./scripts/start-vibe.ps1 run
```

> 原命令 `start-vibecoding.ps1` 保留为兼容入口。

### 2. 配置 BLE 语音输入（普通模式）

1. 安装第三方的 [VB-Audio Virtual Cable](https://vb-audio.com/Cable/)。
2. Windows 系统**默认播放设备**保持为你的实际扬声器或耳机（不要把 `CABLE Input` 设为默认播放设备）。
3. 微信输入法等目标软件的麦克风选择 `CABLE Output (VB-Audio Virtual Cable)`，按住说话快捷键设为 `Ctrl+Win`。

### 3. 配置 X 共享周额度

1. 安装官方 Grok CLI（确保 `grok` 在 `PATH` 中），运行 `grok login --oauth` 完成登录。
2. Bridge 会自动读取 `~/.grok/auth.json` 并在接近到期时由官方 CLI 静默续期；如需关闭，可在本地配置文件中设置 `"grok_usage": false`。

### 4. 配置 Grok Bot 订阅语音与 Wi-Fi 配网

1. 本机安装并登录 **Grok Bot**（当前适配桌面端 0.72.1）。
2. 在被 Git 忽略的 `windows_bridge/config.local.json` 中填写自己的 Bot ID：

```json
{
  "grokbot_voice_agent_id": "<自己的 Bot ID>"
}
```

3. 打开 Bridge 桌面端 → **偏好设置** → **Grok Wi-Fi 配网**，填写 2.4GHz Wi-Fi 名称、密码与电脑局域网 IPv4，在手表保持蓝牙连接时保存下发；确保 Windows 防火墙允许局域网访问 TCP `18744`。

---

## 固件构建与验证

依赖 ESP-IDF v5.5.4 与 LVGL v9.5.0（工具链位于本地 `.tools/esp-idf` 与 `.tools/espressif`）。通过 `python fetch_repos.py` 拉取依赖后执行：

```powershell
./scripts/build-firmware.ps1 reconfigure
./scripts/build-firmware.ps1 build
windows_bridge/.venv/Scripts/python.exe -m pytest windows_bridge/tests -q
windows_bridge/.venv/Scripts/python.exe -m ruff check windows_bridge/m5vibe windows_bridge/tests
```

- 本项目保留官方应用、双 OTA 分区与图片存储布局；烧录应用分区请使用带完整备份与分区表校验的 `scripts/flash-app.ps1`。
- 版本号统一由根目录 [version.txt](version.txt) 管理，设备直接读取固件描述，Bridge 可通过 `python -m m5vibe --version` 查询。

---

## 当前状态与验证边界

- **已通过真机确认**：菜单新图标、双线环对齐、BLE 连接与退出重进、长眼睛与待机动作、表情试播、A 键短句语音输入、X 共享周额度读取，以及两轮订阅语音播报与上下文记忆。
- **仍待真机验证 / 尚未接入**：Wi-Fi Grok 对话试用版的真机范围与稳定性、长段连续录音与长期运行稳定性、手表端任务结果回流、Grokbot 独立宠物状态，以及 Codex 桌面端实时等待确认状态源（当前眼睛确认红灯仅依赖明确的电脑端标记）。

---

## 相关文档与来源致谢

- [Vibe 产品与技术说明](docs/vibe.md)
- [Windows Bridge 详细说明](windows_bridge/README.md)
- [Logo 与图标资源生成](assets/brand/README.md)
- [设计归档](docs/designs/README.md)
- [更新日志](CHANGELOG.md)
- [第三方版本与许可证](docs/third-party/README.md)

项目基于 [M5Stack 官方出厂固件](https://github.com/m5stack/M5StopWatch-UserDemo) 构建，BLE 语音与面板移植基础源自 [M5stopwatch-vibecoding](https://github.com/liptoxli/M5stopwatch-vibecoding)。
