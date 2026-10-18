# Vibe Windows Bridge

Windows 原生 BLE Bridge，将设备麦克风音频写入 VB-CABLE，并回传 Codex 额度。
当前状态与验收边界见 [Vibe 说明](../docs/vibe.md)。

X 共享周额度通过官方 Grok CLI 使用的账单接口读取；先运行 `grok login --oauth` 登录。
Bridge 默认从 `~/.grok/auth.json` 读取当前登录，仅向官方账单地址发起只读查询。
配置 `grok_usage: false` 可关闭；`grok_auth_file` 可指定官方登录文件位置。
不要把 token 或 refresh token 填进项目配置。每次轮询重新读取 CLI 登录文件；
当前适配器不自行刷新或改写官方凭据。登录失效时运行 `grok login --oauth` 恢复，
同一账户的旧读数会标为过期；跨账户、缺失百分比或周窗口结束则显示未知。
该数据与 Codex 独立轮询和缓存，一方失败不会阻断另一方。

```powershell
uv venv --python 3.12 windows_bridge/.venv
uv pip install --python windows_bridge/.venv/Scripts/python.exe -e "windows_bridge[dev]"
./scripts/start-vibe.ps1 init
./scripts/start-vibe.ps1 doctor
./scripts/start-vibe.ps1 run
```

电脑重启后需再次启动 Bridge；也可由本地进程管理器运行上面的 `run` 命令。
Bridge 使用 `127.0.0.1:18743/health` 检查自身进程并防止重复启动，HTTP 不接受控制请求。
进程管理器显示运行中只表示 Bridge 进程可用，手表连接及额度同步以状态页和日志为准。

## 托盘、状态与互动设置

`run` 默认显示 Windows 托盘图标。双击图标或右键选择“状态与设置”，查看 BLE 连接、
虚拟麦克风、录音阶段、Codex 两项额度和 X 共享周额度；缓存和过期读数会标明。
关闭窗口只收起到托盘，右键“退出 Bridge”才会停止音频、断开连接并退出。
原 Harbor 启动命令继续可用；重复启动不会额外连接设备。
首次启动时直接打开状态页可用 `./scripts/start-vibe.ps1 run -ShowWindow`。

“设置与互动”可保存空闲动作开关、动作间隔（8–120 秒）、额度轮询间隔（60–3600 秒）
和 X 额度读取开关；设置在当前进程生效，并保留其余本地配置。
设备表情试播包括眨眼、好奇、开心、侧看、双眨和点头，需要本轮新版固件。
录音时拒绝试播或手动重连；表情请求五秒后失效，同一请求只播放一次。
自动待机动作受语音、异常、确认状态和额度详情页优先级约束。

需要纯后台命令行模式时使用：

```powershell
./scripts/start-vibe.ps1 run -Headless
```

此轮不新增自动开机启动，也不改变输入法或 Windows 默认音频设备。

在设备菜单打开 Vibe；微信输入法使用“按住 Ctrl+Win 说话”和
`CABLE Output (VB-Audio Virtual Cable)`。默认 A 按住/松开控制语音，B 为 Return，
B 长按为 Ctrl+Return。配置保存在忽略的 `config.local.json`。

Windows 默认播放设备选择实际扬声器或耳机；Bridge 会单独向 `CABLE Input` 输出，
不需要将它设为系统默认播放设备。

VB-CABLE 是用户独立安装的 [第三方驱动](https://vb-audio.com/Cable/)，不包含在项目中。
Bridge 只写指定的虚拟输出，不修改默认音频设备，不保存录音，不上传音频。
设备只保留标准键盘 HID，已删除专用 Vendor HID 与三项控制。扫描兼容
`Vibe-*` 和旧 `M5Codex-*`，旧启动脚本仍可用。CLI 版本查询：`windows_bridge/.venv/Scripts/python.exe -m m5vibe --version`。
