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
   - 按键连点：在「按键」框选择或输入要连点的键（如 `space`、`a`、`f1`）
3. 设置「间隔时间(毫秒)」
4. （可选）点「设置热键」→ 按一个键，自定义全局启停热键（默认 F6）
5. 点「启动」，或直接按全局热键（默认 F6）启动/停止

## 常见问题

- **杀软报毒 / SmartScreen 拦截**：本程序用 PyInstaller 打包并模拟键鼠输入，被 Defender / SmartScreen 拦截属正常现象，请添加白名单或选择「仍要运行」。代码完全开源，可自行审查。
- **想改热键**：直接在界面点「设置热键」，再按下你想要的键即可（默认 `F6`）。注意不要设为正在连点的那个键；`auto_clicker.py` 顶部的 `HOTKEY` 只是默认值。
- **固定坐标不准**：程序已做 DPI 感知处理；若仍偏，请确认系统缩放为 100%，或改用「跟随光标」。
- **间隔设 1ms 极快**：实际点击速度受目标程序刷新率限制，往往达不到；建议 10ms 以上。

## 本地手动打包（Windows）

```powershell
python -m pip install --upgrade pip
pip install pyinstaller
pip install -r requirements.txt
pyinstaller --noconfirm --clean --onefile --windowed --name AutoClicker --collect-all pynput --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 --hidden-import pynput._util.win32 auto_clicker.py
```

生成的 exe 在 `dist/AutoClicker.exe`。

> 调试时若程序闪退，去掉 `--windowed` 重新打包，即可在控制台看到报错信息；出错时也会在同目录生成 `autoclicker_error.log`。

## 技术栈

Python + tkinter + pynput，PyInstaller 打包。
