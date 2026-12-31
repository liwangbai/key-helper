# 连点器 AutoClicker

一个 Windows 上的鼠标/按键连点小工具：可以连点鼠标，或对指定按键反复连点，间隔时间可自定义。

## 功能

- **鼠标连点**：跟随当前光标位置，或点击固定坐标
- **按键连点**：对指定按键做「按下-抬起」的反复连点（非长按）
- **间隔时间**：毫秒级自定义
- **全局热键（默认 F6，可在界面自定义）**：随时启动/停止（即使鼠标正被连点，也能用键盘停下）

## 下载 exe

**直接下载（推荐）**：打开 <https://github.com/liwangbai/key-helper/releases>，点最新版本里的 `AutoClicker.exe` 即可下载，无需解压、无需登录。

更新版本：维护者推送 `v*` 形式的 tag（如 `git tag v1.0.1 && git push origin v1.0.1`），Actions 会自动打包并在 Releases 里发布新的 exe。

也可以从 Actions 的构建产物里拿：Actions 页 → 对应一次运行 → 页面底部 **Artifacts** → 下载 `AutoClicker-Windows` → 解压得到 `AutoClicker.exe`（需登录 GitHub）。

## 使用说明

1. 双击 `AutoClicker.exe` 打开
2. 选择「鼠标连点」或「按键连点」
   - 鼠标连点：选「跟随光标」或「固定坐标」（固定坐标可用「抓取当前位置」一键获取）
   - 按键连点：在「按键」框选择或输入要连点的键（如 `space`、`a`、`f1`）；「按住时长」是每次按下保持多久再抬起（默认 30ms，游戏里按键没反应时可调大到 50~100ms）
3. 设置「间隔时间(毫秒)」
4. （可选）点「设置热键」→ 按一个键，自定义全局启停热键（默认 F6）
5. 点「启动」，或直接按全局热键（默认 F6）启动/停止

## 在游戏中使用（剑网3 等 DirectInput 游戏）

剑网3 等游戏会**过滤所有用户态模拟输入**（`SendInput` 虚拟键/扫描码、`PostMessage` 窗口消息都会被丢弃），只有内核驱动级的输入才会被当成真实按键。本程序支持通过开源驱动 **Interception** 做驱动级按键注入，一次性安装步骤如下：

1. 从 Releases 下载 `install-interception.exe`（与 `AutoClicker.exe` 在同一页面）
2. 以**管理员身份**打开命令行，执行：
   ```
   install-interception.exe /install
   ```
3. 重启电脑（必须）
4. 打开 `AutoClicker.exe`（会自动请求管理员权限，点「是」）
5. 选「按键连点」→ 勾选 **「驱动级注入（游戏用）」**（检测到驱动时会自动勾选，驱动未安装时该项为灰色）→ 设置按键、间隔、按住时长 → 启动

说明：
- 安装成功的标志：安装器输出 `Interception successfully installed. You must reboot for this to take effect.`。若没有输出，请确认是在**管理员命令行**里带 `/install` 参数执行的（直接双击 exe 只会打印用法）；若弹出「可能未正确安装此程序」的兼容性提示，点「运行程序」继续。
- 重启后可验证：管理员 cmd 运行 `sc query keyboard`，看到 `STATE : 4 RUNNING` 即驱动在运行；或直接打开 `AutoClicker.exe`，看「驱动级注入（游戏用）」是否可用/已勾选。
- 驱动未安装/未重启时，勾选框为灰色不可用；普通桌面软件不需要勾选驱动级注入。
- 开启 Windows「内核隔离 / 内存完整性（HVCI）」或 Secure Boot 可能拒绝加载驱动，需要临时关闭后再装（重启生效）。
- 卸载驱动：管理员运行 `install-interception.exe /uninstall` 后重启。
- Interception 是开源项目（<https://github.com/oblitum/Interception>，LGPL）。部分杀软可能对驱动/安装器报毒，属误报，请加白名单或自行审查。
- ⚠️ 很多网游（包括剑网3）的用户规范禁止绕过 DirectInput 的外挂式驱动，使用驱动级注入存在**封号风险**（PVP 禁宏），请自行评估后再用。

## 常见问题

- **杀软报毒 / SmartScreen 拦截**：本程序用 PyInstaller 打包并模拟键鼠输入，被 Defender / SmartScreen 拦截属正常现象，请添加白名单或选择「仍要运行」。代码完全开源，可自行审查。
- **想改热键**：直接在界面点「设置热键」，再按下你想要的键即可（默认 `F6`）。注意不要设为正在连点的那个键；`auto_clicker.py` 顶部的 `HOTKEY` 只是默认值。
- **固定坐标不准**：程序已做 DPI 感知处理；若仍偏，请确认系统缩放为 100%，或改用「跟随光标」。
- **在游戏里连点没反应**：先确认程序以管理员运行（现在启动会自动弹 UAC）；按键连点在游戏里无效时请按上面「在游戏中使用」安装 Interception 驱动并勾选「驱动级注入（游戏用）」；「按住时长」可调到 50~100ms。
- **间隔设 1ms 极快**：实际点击速度受目标程序刷新率限制，往往达不到；建议 10ms 以上。

## 本地手动打包（Windows）

```powershell
python -m pip install --upgrade pip
pip install pyinstaller
pip install -r requirements.txt
# 需要把 interception.dll（x64，来自 Interception 发行包）放到当前目录，用于驱动级注入
pyinstaller --noconfirm --clean --onefile --windowed --uac-admin --name AutoClicker --collect-all pynput --add-binary "interception.dll;." --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 --hidden-import pynput._util.win32 auto_clicker.py
```

生成的 exe 在 `dist/AutoClicker.exe`。

> 调试时若程序闪退，去掉 `--windowed` 重新打包，即可在控制台看到报错信息；出错时也会在同目录生成 `autoclicker_error.log`。

## 技术栈

Python + tkinter + pynput，PyInstaller 打包。
