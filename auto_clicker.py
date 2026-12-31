#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连点器 AutoClicker

鼠标连点 / 按键连点小工具，可设置两次连点之间的间隔（毫秒）。

- 全局热键 F6 随时启动/停止（避免鼠标被连点时无法用鼠标点按钮）
- 鼠标连点：跟随光标，或点击固定坐标
- 按键连点：对指定按键做「按下-抬起」的反复连点（非长按）
"""

import ctypes
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass

import tkinter as tk
from tkinter import ttk, messagebox

from pynput import mouse, keyboard

HOTKEY = "<f6>"            # 全局启停热键
UI_QUEUE_POLL_MS = 50      # 主线程轮询队列间隔（毫秒）
POLL_SLEEP_S = 0.0005      # 延时分片精度（秒）

# 预设按键（下拉框可选，也可手动输入任意键名）
KEY_PRESETS = [
    "a", "b", "c", "d", "e", "f", "g", "h", "i", "j",
    "space", "enter", "tab", "esc",
    "f1", "f2", "f3", "f4", "f5", "f7", "f8", "f9", "f10", "f11", "f12",
    "up", "down", "left", "right", "shift", "ctrl", "alt",
    "backspace", "delete", "home", "end", "page_up", "page_down",
]

MOUSE_BUTTONS = {
    "左键": mouse.Button.left,
    "右键": mouse.Button.right,
    "中键": mouse.Button.middle,
}

# 不能单独作为全局热键的修饰键
MODIFIER_KEYS = {
    "ctrl", "ctrl_l", "ctrl_r",
    "alt", "alt_l", "alt_r",
    "shift", "shift_l", "shift_r",
    "cmd", "cmd_l", "cmd_r",
}


KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
INPUT_KEYBOARD = 1
MAPVK_VK_TO_VSC_EX = 4

# Interception 驱动按键状态（与 interception.h 的 InterceptionKeyState 一致）
ICE_KEY_DOWN = 0x00
ICE_KEY_UP = 0x01
ICE_KEY_E0 = 0x02
ICE_KEY_E1 = 0x04


def _key_to_vsc(key, user32):
    """把 key（单字符 str 或 pynput Key 枚举）解析为完整扫描码；扩展键高字节为 0xE0/0xE1。"""
    if isinstance(key, str):
        res = user32.VkKeyScanW(key)
        if res == -1:
            raise ValueError(f"无法在键盘布局中找到按键: {key}")
        vk = res & 0xFF
    else:
        kc = key.value  # pynput KeyCode
        vk = kc.vk or 0
        if not vk:
            char = getattr(kc, "char", None)
            if not char:
                raise ValueError(f"无法解析按键: {key}")
            res = user32.VkKeyScanW(char)
            if res == -1:
                raise ValueError(f"无法在键盘布局中找到按键: {char}")
            vk = res & 0xFF
    return user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC_EX) & 0xFFFF


class ScanKeySender:
    """Windows 扫描码模式按键发送器。

    pynput 默认的 SendInput 只发送虚拟键（wVk，flags=0）；不少游戏用
    DirectInput / Raw Input 读键盘，只认硬件扫描码，导致按键在游戏内无效。
    这里改为发送 KEYEVENTF_SCANCODE 的扫描码事件（经典 DirectInput 兼容方案）。
    """

    def __init__(self):
        from ctypes import wintypes

        ulong_ptr = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ulong_ptr),
            ]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ulong_ptr),
            ]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [
                ("uMsg", wintypes.DWORD),
                ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD),
            ]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

        self._KEYBDINPUT = KEYBDINPUT
        self._INPUT = INPUT
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.SendInput.argtypes = [
            wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self._user32.SendInput.restype = wintypes.UINT
        self._user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self._user32.MapVirtualKeyW.restype = wintypes.UINT
        self._user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
        self._user32.VkKeyScanW.restype = ctypes.c_short

    def _vk_scan_flags(self, key):
        """返回 (扫描码, 基础 flags)。key 为单字符 str 或 pynput Key 枚举。"""
        vsc = _key_to_vsc(key, self._user32)
        ext = (vsc >> 8) in (0xE0, 0xE1)
        if not isinstance(key, str):
            ext = ext or bool(
                (getattr(key.value, "_flags", 0) or 0) & KEYEVENTF_EXTENDEDKEY)
        scan = vsc & 0xFF
        flags = KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if ext else 0)
        return scan, flags

    def _send(self, key, up):
        scan, flags = self._vk_scan_flags(key)
        if up:
            flags |= KEYEVENTF_KEYUP
        inp = self._INPUT(type=INPUT_KEYBOARD,
                          ki=self._KEYBDINPUT(wVk=0, wScan=scan, dwFlags=flags,
                                              time=0, dwExtraInfo=0))
        sent = self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
        if sent != 1:
            raise OSError(f"SendInput 失败（错误码 {ctypes.get_last_error()}）")

    def press(self, key):
        self._send(key, up=False)

    def release(self, key):
        self._send(key, up=True)


def _create_key_sender():
    """Windows 上优先使用扫描码发送器；其它平台/初始化失败返回 None（回退 pynput）。"""
    if sys.platform != "win32":
        return None
    try:
        return ScanKeySender()
    except Exception:
        return None


class InterceptionKeySender:
    """Interception 内核驱动按键发送器（驱动级注入）。

    剑网3 等游戏会过滤用户态 SendInput 注入（带注入标记），只有驱动级注入
    （写入内核输入流、无注入标记）才会被当作真实按键。需要先安装 Interception 驱动
    （install-interception.exe /install 并重启），且本程序以管理员运行。
    """

    KEYBOARD_DEVICE = 1  # INTERCEPTION_KEYBOARD(0) = 1

    def __init__(self, dll_path):
        from ctypes import wintypes

        class KEY_STROKE(ctypes.Structure):
            # InterceptionKeyStroke 8 字节，填充到 InterceptionStroke 大小 16 字节
            _fields_ = [
                ("code", wintypes.USHORT),
                ("state", wintypes.USHORT),
                ("information", wintypes.UINT),
                ("_pad", wintypes.UINT * 2),
            ]

        self._STROKE = KEY_STROKE
        self._dll = ctypes.WinDLL(dll_path)
        self._dll.interception_create_context.restype = ctypes.c_void_p
        self._dll.interception_create_context.argtypes = []
        self._dll.interception_destroy_context.argtypes = [ctypes.c_void_p]
        self._dll.interception_destroy_context.restype = None
        self._dll.interception_send.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(KEY_STROKE), ctypes.c_uint]
        self._dll.interception_send.restype = ctypes.c_int

        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self._user32.MapVirtualKeyW.restype = wintypes.UINT
        self._user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
        self._user32.VkKeyScanW.restype = ctypes.c_short

        ctx = self._dll.interception_create_context()
        if not ctx:
            raise OSError("无法创建 Interception 上下文（驱动未安装或未运行）")
        self._ctx = ctx

    def close(self):
        if getattr(self, "_ctx", None):
            try:
                self._dll.interception_destroy_context(self._ctx)
            except Exception:
                pass
            self._ctx = None

    def _send(self, key, up):
        vsc = _key_to_vsc(key, self._user32)
        state = ICE_KEY_UP if up else ICE_KEY_DOWN
        high = vsc >> 8
        if high == 0xE0:
            state |= ICE_KEY_E0
        elif high == 0xE1:
            state |= ICE_KEY_E1
        stroke = self._STROKE(code=vsc & 0xFF, state=state, information=0)
        sent = self._dll.interception_send(
            self._ctx, self.KEYBOARD_DEVICE, ctypes.byref(stroke), 1)
        if sent != 1:
            raise OSError(f"Interception 发送失败（返回 {sent}）")

    def press(self, key):
        self._send(key, up=False)

    def release(self, key):
        self._send(key, up=True)


def _find_interception_dll():
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, "interception.dll"))
        candidates.append(os.path.join(os.path.dirname(sys.executable), "interception.dll"))
    else:
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "interception.dll"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def _create_interception_sender():
    """加载 interception.dll 并创建上下文；dll 缺失或驱动未安装时返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        dll_path = _find_interception_dll()
        if dll_path is None:
            return None
        return InterceptionKeySender(dll_path)
    except Exception:
        return None


@dataclass
class ClickConfig:
    mode: str            # 'mouse' | 'keyboard'
    pos_mode: str        # 'follow' | 'fixed'（仅鼠标模式）
    x: int
    y: int
    key: str             # 仅键盘模式
    interval_s: float
    mouse_btn: object = mouse.Button.left
    hold_s: float = 0.0  # 仅键盘模式：按下后保持多久再抬起（秒）
    driver_mode: bool = False  # 仅键盘模式：是否用 Interception 驱动级注入


def enable_dpi_awareness():
    """声明进程 DPI 感知，保证固定坐标在高缩放屏上准确（仅 Windows）。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class AutoClicker:
    def __init__(self, root):
        self.root = root
        self.stop_event = threading.Event()
        self.ui_queue = queue.Queue()
        self.worker = None
        self.running = False
        self.hotkey = None
        self.hotkey_str = HOTKEY          # 当前全局热键（可在界面修改）
        self._capture_listener = None     # 设置热键时的临时捕获监听器

        self.mouse_ctl = mouse.Controller()
        self.key_ctl = keyboard.Controller()
        self.key_sender = _create_key_sender()  # Windows: 扫描码发送（兼容 DirectInput 游戏）
        self.ice_sender = _create_interception_sender()  # Windows: Interception 驱动级注入

        self._config_widgets = []

        self._build_ui()
        self._start_hotkey_listener()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._drain_queue()

    # ---------------- UI ----------------
    def _build_ui(self):
        self.root.title("连点器 AutoClicker")
        self.root.resizable(False, False)

        frame = ttk.Frame(self.root, padding=12)
        frame.grid(row=0, column=0, sticky="nsew")

        # —— 模式 ——
        mode_frame = ttk.LabelFrame(frame, text="模式", padding=8)
        mode_frame.grid(row=0, column=0, sticky="ew", pady=4)
        self.mode_var = tk.StringVar(value="mouse")
        rb_mouse = ttk.Radiobutton(mode_frame, text="鼠标连点", variable=self.mode_var,
                                   value="mouse", command=self._on_mode_change)
        rb_mouse.grid(row=0, column=0, padx=6)
        rb_keyboard = ttk.Radiobutton(mode_frame, text="按键连点", variable=self.mode_var,
                                      value="keyboard", command=self._on_mode_change)
        rb_keyboard.grid(row=0, column=1, padx=6)
        self._add_config(rb_mouse)
        self._add_config(rb_keyboard)

        # —— 鼠标设置 ——
        self.mouse_frame = ttk.LabelFrame(frame, text="鼠标设置", padding=8)
        self.mouse_frame.grid(row=1, column=0, sticky="ew", pady=4)
        self.pos_mode_var = tk.StringVar(value="follow")
        rb_follow = ttk.Radiobutton(self.mouse_frame, text="跟随光标", variable=self.pos_mode_var,
                                    value="follow", command=self._on_pos_mode_change)
        rb_follow.grid(row=0, column=0, padx=6)
        rb_fixed = ttk.Radiobutton(self.mouse_frame, text="固定坐标", variable=self.pos_mode_var,
                                   value="fixed", command=self._on_pos_mode_change)
        rb_fixed.grid(row=0, column=1, padx=6)
        self._add_config(rb_follow)
        self._add_config(rb_fixed)

        # 固定坐标输入行
        self.pos_frame = ttk.Frame(self.mouse_frame)
        ttk.Label(self.pos_frame, text="X:").grid(row=0, column=0)
        self.entry_x = ttk.Entry(self.pos_frame, width=6)
        self.entry_x.grid(row=0, column=1, padx=2)
        ttk.Label(self.pos_frame, text="Y:").grid(row=0, column=2, padx=(8, 0))
        self.entry_y = ttk.Entry(self.pos_frame, width=6)
        self.entry_y.grid(row=0, column=3, padx=2)
        self.grab_btn = ttk.Button(self.pos_frame, text="抓取当前位置(3秒)", command=self.grab_position)
        self.grab_btn.grid(row=0, column=4, padx=8)
        self._add_config(self.entry_x)
        self._add_config(self.entry_y)
        self._add_config(self.grab_btn)

        # 鼠标键选择行
        btn_row = ttk.Frame(self.mouse_frame)
        btn_row.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(btn_row, text="点击键:").grid(row=0, column=0)
        self.mouse_btn_var = tk.StringVar(value="左键")
        self.mouse_btn = ttk.Combobox(btn_row, textvariable=self.mouse_btn_var,
                                      values=list(MOUSE_BUTTONS.keys()), state="readonly", width=6)
        self.mouse_btn.grid(row=0, column=1, padx=4)
        self._add_config(self.mouse_btn, "readonly")

        # —— 按键设置（与 mouse_frame 同处 row=1，按需显隐）——
        self.keyboard_frame = ttk.LabelFrame(frame, text="按键设置", padding=8)
        self.keyboard_frame.grid(row=1, column=0, sticky="ew", pady=4)
        ttk.Label(self.keyboard_frame, text="按键:").grid(row=0, column=0)
        self.key_var = tk.StringVar(value="space")
        self.key_cb = ttk.Combobox(self.keyboard_frame, textvariable=self.key_var,
                                   values=KEY_PRESETS, width=12)
        self.key_cb.grid(row=0, column=1, padx=4)
        self._add_config(self.key_cb, "normal")

        # 按住时长：游戏每帧轮询键盘状态，按下后需保持一小段时间才不会被漏掉
        ttk.Label(self.keyboard_frame, text="按住时长(毫秒):").grid(row=1, column=0, pady=(6, 0))
        self.hold_var = tk.StringVar(value="30")
        self.entry_hold = ttk.Entry(self.keyboard_frame, textvariable=self.hold_var, width=8)
        self.entry_hold.grid(row=1, column=1, padx=4, pady=(6, 0), sticky="w")
        self._add_config(self.entry_hold)

        # 驱动级注入（游戏用）：剑网3 等游戏会过滤用户态发送的按键，需走 Interception 驱动
        self.driver_var = tk.BooleanVar(value=self.ice_sender is not None)
        self.chk_driver = ttk.Checkbutton(
            self.keyboard_frame, text="驱动级注入（游戏用）", variable=self.driver_var)
        self.chk_driver.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        if self.ice_sender is None:
            self.chk_driver.config(state="disabled")
        self._add_config(self.chk_driver)
        if self.ice_sender is None:
            ttk.Label(self.keyboard_frame,
                      text="未检测到 Interception 驱动，需先安装（见 README）",
                      foreground="gray").grid(row=3, column=0, columnspan=2, sticky="w")

        # —— 间隔 ——
        interval_frame = ttk.Frame(frame)
        interval_frame.grid(row=2, column=0, sticky="ew", pady=4)
        ttk.Label(interval_frame, text="间隔时间(毫秒):").grid(row=0, column=0)
        self.interval_var = tk.StringVar(value="100")
        self.entry_interval = ttk.Entry(interval_frame, textvariable=self.interval_var, width=8)
        self.entry_interval.grid(row=0, column=1, padx=4)
        self._add_config(self.entry_interval)

        # —— 全局热键 ——
        hotkey_frame = ttk.Frame(frame)
        hotkey_frame.grid(row=3, column=0, sticky="ew", pady=4)
        ttk.Label(hotkey_frame, text="全局热键:").grid(row=0, column=0)
        self.hotkey_var = tk.StringVar(value=self._hotkey_display(self.hotkey_str))
        self.hotkey_label = ttk.Label(hotkey_frame, textvariable=self.hotkey_var,
                                      width=12, relief="sunken", anchor="center")
        self.hotkey_label.grid(row=0, column=1, padx=4)
        self.hotkey_btn = ttk.Button(hotkey_frame, text="设置热键", command=self.set_hotkey)
        self.hotkey_btn.grid(row=0, column=2, padx=4)
        self._add_config(self.hotkey_btn)

        # —— 启停 ——
        ctrl_frame = ttk.Frame(frame)
        ctrl_frame.grid(row=4, column=0, sticky="ew", pady=4)
        self.btn_start_stop = ttk.Button(ctrl_frame,
                                         text=f"启动 ({self._hotkey_display(self.hotkey_str)})",
                                         command=self.toggle)
        self.btn_start_stop.grid(row=0, column=0)
        self.status_var = tk.StringVar(value="已停止")
        self.status_label = ttk.Label(ctrl_frame, textvariable=self.status_var, foreground="gray")
        self.status_label.grid(row=0, column=1, padx=10)

        hint = ttk.Label(frame, text="提示：游戏内按键无效可调大「按住时长」；连点目标键请勿与全局热键相同",
                         foreground="gray")
        hint.grid(row=5, column=0, sticky="w", pady=(4, 0))

        self._on_mode_change()

    def _add_config(self, widget, normal_state="normal"):
        self._config_widgets.append((widget, normal_state))

    def _set_config_enabled(self, enabled):
        for widget, normal_state in self._config_widgets:
            widget.config(state=(normal_state if enabled else "disabled"))

    def _on_mode_change(self):
        if self.mode_var.get() == "mouse":
            self.keyboard_frame.grid_remove()
            self.mouse_frame.grid()
        else:
            self.mouse_frame.grid_remove()
            self.keyboard_frame.grid()
        self._on_pos_mode_change()

    def _on_pos_mode_change(self):
        if self.pos_mode_var.get() == "fixed":
            self.pos_frame.grid()
        else:
            self.pos_frame.grid_remove()

    # ---------------- 热键 ----------------
    def _start_hotkey_listener(self):
        try:
            self.hotkey = keyboard.GlobalHotKeys({self.hotkey_str: self._on_hotkey})
            self.hotkey.start()
        except Exception:
            self.hotkey = None  # 热键不可用（如无权限）时仍可用按钮

    def _on_hotkey(self):
        # 运行在 Listener 线程，只入队，不碰 GUI
        self.ui_queue.put(("toggle",))

    # ---------------- 热键设置（界面内修改） ----------------
    def set_hotkey(self):
        # 捕获期间临时停用现有热键，避免旧热键在捕获时误触发
        if self.hotkey is not None:
            try:
                self.hotkey.stop()
            except Exception:
                pass
            self.hotkey = None
        self.hotkey_btn.config(state="disabled", text="请按下新热键…")
        try:
            self._capture_listener = keyboard.Listener(on_press=self._on_capture_press)
            self._capture_listener.start()
        except Exception:
            self.hotkey_btn.config(state="normal", text="设置热键")
            self._start_hotkey_listener()
            messagebox.showerror("错误", "无法监听按键，可能缺少权限")

    def _on_capture_press(self, key):
        # 运行在捕获 Listener 线程
        hotkey_str = self._key_to_hotkey(key)
        if hotkey_str is None:
            self.ui_queue.put(("capture_invalid",))
            return True  # 继续捕获
        self.ui_queue.put(("hotkey_changed", hotkey_str))
        return False  # 停止捕获

    @staticmethod
    def _key_to_hotkey(key):
        if isinstance(key, keyboard.Key):
            if key.name in MODIFIER_KEYS:
                return None
            return "<" + key.name + ">"
        if isinstance(key, keyboard.KeyCode):
            return key.char.lower() if key.char else None
        return None

    def _apply_hotkey(self, hotkey_str):
        self.hotkey_str = hotkey_str
        if self.hotkey is not None:
            try:
                self.hotkey.stop()
            except Exception:
                pass
        self._start_hotkey_listener()
        self.hotkey_var.set(self._hotkey_display(hotkey_str))
        self.hotkey_btn.config(state="normal", text="设置热键")
        self._update_button_text()

    def _on_capture_invalid(self):
        # 捕获到修饰键，提示后继续捕获
        messagebox.showinfo("提示",
                            "请按普通按键（字母/数字/F键/空格等），"
                            "Ctrl / Alt / Shift / Win 不能单独作热键")

    @staticmethod
    def _hotkey_display(s):
        s = s.strip()
        if s.startswith("<") and s.endswith(">"):
            s = s[1:-1]
        return s.upper()

    # ---------------- 主线程队列 ----------------
    def _drain_queue(self):
        try:
            while True:
                msg = self.ui_queue.get_nowait()
                kind = msg[0]
                if kind == "toggle":
                    self.toggle()
                elif kind == "worker_done":
                    self._on_worker_done()
                elif kind == "error":
                    messagebox.showerror("连点出错", msg[1])
                elif kind == "hotkey_changed":
                    self._apply_hotkey(msg[1])
                elif kind == "capture_invalid":
                    self._on_capture_invalid()
        except queue.Empty:
            pass
        self.root.after(UI_QUEUE_POLL_MS, self._drain_queue)

    # ---------------- 启停 ----------------
    def toggle(self):
        if self.running:
            self.stop_clicking()
        else:
            self.start_clicking()

    def start_clicking(self):
        if self.running:
            return
        cfg = self._read_config()
        if cfg is None:
            return
        self.stop_event.clear()
        self.running = True
        self._set_running_ui()
        self.worker = threading.Thread(target=self._click_loop, args=(cfg,), daemon=True)
        self.worker.start()

    def stop_clicking(self):
        self.stop_event.set()

    def _on_worker_done(self):
        self.running = False
        self._set_stopped_ui()

    def _set_running_ui(self):
        self.status_var.set("运行中")
        self.status_label.config(foreground="green")
        self._update_button_text()
        self._set_config_enabled(False)

    def _set_stopped_ui(self):
        self.status_var.set("已停止")
        self.status_label.config(foreground="gray")
        self._update_button_text()
        self._set_config_enabled(True)
        if self.ice_sender is None:
            self.chk_driver.config(state="disabled")

    def _update_button_text(self):
        label = "停止" if self.running else "启动"
        self.btn_start_stop.config(text=f"{label} ({self._hotkey_display(self.hotkey_str)})")

    # ---------------- 连点循环（后台线程） ----------------
    def _click_loop(self, cfg):
        try:
            while not self.stop_event.is_set():
                t0 = time.perf_counter()
                self._do_click(cfg)
                elapsed = time.perf_counter() - t0
                remaining = cfg.interval_s - elapsed  # 按住时长计入间隔，保持真实周期≈interval
                if remaining > 0 and self._interruptible_sleep(remaining, self.stop_event):
                    break
        except Exception as exc:
            self.ui_queue.put(("error", str(exc)))
        finally:
            self.ui_queue.put(("worker_done",))

    def _do_click(self, cfg):
        if cfg.mode == "mouse":
            if cfg.pos_mode == "fixed":
                self.mouse_ctl.position = (cfg.x, cfg.y)
            self.mouse_ctl.click(cfg.mouse_btn, 1)
        else:
            key = self._resolve_key(cfg.key)
            if cfg.driver_mode and self.ice_sender is not None:
                sender = self.ice_sender
            elif self.key_sender is not None:
                sender = self.key_sender
            else:
                sender = self.key_ctl
            sender.press(key)
            try:
                if cfg.hold_s > 0:
                    self._interruptible_sleep(cfg.hold_s, self.stop_event)
            finally:
                sender.release(key)

    @staticmethod
    def _interruptible_sleep(interval_s, stop_event, poll=POLL_SLEEP_S):
        """高精度且可中断的延时。返回 True 表示被提前中断，False 表示睡满。"""
        deadline = time.perf_counter() + interval_s
        while not stop_event.is_set():
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return False
            if remaining <= 0.001:  # 最后 1ms busy-wait 保证精度
                while time.perf_counter() < deadline and not stop_event.is_set():
                    pass
                return stop_event.is_set()
            time.sleep(min(remaining, poll))
        return True

    def _resolve_key(self, name):
        name = name.strip().lower()
        if len(name) == 1:
            return name
        try:
            return getattr(keyboard.Key, name)
        except AttributeError:
            raise ValueError(f"无法识别的按键: {name}")

    # ---------------- 抓取坐标 ----------------
    def grab_position(self):
        self.grab_btn.config(state="disabled")
        self._countdown(3)

    def _countdown(self, n):
        if n <= 0:
            x, y = self.mouse_ctl.position
            self.entry_x.delete(0, "end")
            self.entry_x.insert(0, str(x))
            self.entry_y.delete(0, "end")
            self.entry_y.insert(0, str(y))
            self.grab_btn.config(state="normal", text="抓取当前位置(3秒)")
            return
        self.grab_btn.config(text=f"{n} 秒后记录...")
        self.root.after(1000, self._countdown, n - 1)

    # ---------------- 配置读取 ----------------
    def _read_config(self):
        mode = self.mode_var.get()

        try:
            interval_ms = float(self.interval_var.get())
        except ValueError:
            messagebox.showerror("参数错误", "间隔时间必须是数字（毫秒）")
            return None
        if interval_ms < 1:
            messagebox.showerror("参数错误", "间隔时间不能小于 1 毫秒")
            return None
        interval_s = interval_ms / 1000.0

        if mode == "mouse":
            pos_mode = self.pos_mode_var.get()
            x = y = 0
            if pos_mode == "fixed":
                try:
                    x = int(self.entry_x.get())
                    y = int(self.entry_y.get())
                except ValueError:
                    messagebox.showerror("参数错误", "固定坐标 X / Y 必须是整数")
                    return None
            mouse_btn = MOUSE_BUTTONS.get(self.mouse_btn_var.get(), mouse.Button.left)
            return ClickConfig(mode="mouse", pos_mode=pos_mode, x=x, y=y,
                               key="", interval_s=interval_s, mouse_btn=mouse_btn)
        else:
            key_name = self.key_var.get().strip()
            if not key_name:
                messagebox.showerror("参数错误", "请填写要连点的按键")
                return None
            try:
                self._resolve_key(key_name)
            except ValueError as exc:
                messagebox.showerror("参数错误", str(exc))
                return None
            try:
                hold_ms = float(self.hold_var.get())
            except ValueError:
                messagebox.showerror("参数错误", "按住时长必须是数字（毫秒）")
                return None
            if hold_ms < 0:
                messagebox.showerror("参数错误", "按住时长不能为负数")
                return None
            driver_mode = bool(self.driver_var.get())
            if driver_mode and self.ice_sender is None:
                messagebox.showerror(
                    "驱动未安装",
                    "未检测到 Interception 驱动。请先以管理员身份运行 "
                    "install-interception.exe /install 并重启电脑（详见 README）。")
                return None
            return ClickConfig(mode="keyboard", pos_mode="", x=0, y=0,
                               key=key_name, interval_s=interval_s,
                               hold_s=hold_ms / 1000.0, driver_mode=driver_mode)

    # ---------------- 退出 ----------------
    def _on_close(self):
        try:
            self.stop_event.set()
            if self.hotkey is not None:
                self.hotkey.stop()
            if self._capture_listener is not None and self._capture_listener.is_alive():
                self._capture_listener.stop()
            if self.ice_sender is not None:
                self.ice_sender.close()
        finally:
            self.root.destroy()


def _install_excepthook():
    def hook(exc_type, exc_value, tb):
        import traceback
        text = "".join(traceback.format_exception(exc_type, exc_value, tb))
        try:
            with open("autoclicker_error.log", "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except Exception:
            pass
        try:
            messagebox.showerror("程序出错", text[-2000:])
        except Exception:
            pass
    sys.excepthook = hook


def main():
    enable_dpi_awareness()
    _install_excepthook()
    root = tk.Tk()
    AutoClicker(root)
    root.mainloop()


if __name__ == "__main__":
    main()
