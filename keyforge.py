"""
KeyForge - a simple, dark key remapper for Windows.

Run:    pip install customtkinter
        python keyforge.py
Build:  see README (PyInstaller one-liner)
Optional: pip install pystray pillow   (adds system-tray support)
"""
import sys
import os
import re
import json
import time
import queue
import ctypes
import threading
from ctypes import wintypes

if sys.platform != "win32":
    sys.exit("KeyForge runs on Windows only.")

try:
    import customtkinter as ctk
except ImportError:
    import tkinter
    import tkinter.messagebox as _mb
    _r = tkinter.Tk()
    _r.withdraw()
    _mb.showerror("KeyForge", "Missing dependency.\n\nRun:  pip install customtkinter")
    sys.exit(1)

import tkinter as tk
from tkinter import messagebox, filedialog

APP = "KeyForge"
DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP)
PROF_DIR = os.path.join(DATA_DIR, "profiles")
CFG_FILE = os.path.join(DATA_DIR, "config.json")
os.makedirs(PROF_DIR, exist_ok=True)

# ----------------------------------------------------------------------------
# Theme
# ----------------------------------------------------------------------------
BG, SIDE, CARD = "#0d0e13", "#12141b", "#1a1d29"
KEY, KEY_HOVER, KEY_LINE = "#252a3a", "#31384f", "#323852"
MAPPED, DISABLED = "#3b2f7a", "#4a1f2c"
ACCENT, ACCENT2, DANGER = "#7c5cff", "#22d3ee", "#ef4565"
TEXT, MUTED = "#e8eaf2", "#8b90a7"

# ----------------------------------------------------------------------------
# Win32 plumbing
# ----------------------------------------------------------------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
hidlib = ctypes.WinDLL("hid")
shell32 = ctypes.WinDLL("shell32")

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
TIMERPROC = ctypes.WINFUNCTYPE(None, wintypes.HWND, wintypes.UINT, ctypes.c_size_t, wintypes.DWORD)
TAG = 0x4B465247  # marks events we inject so we never remap our own output


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUT_U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_U)]


class RIDL(ctypes.Structure):
    _fields_ = [("hDevice", ctypes.c_void_p), ("dwType", wintypes.DWORD)]


class _RID_KB(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD), ("dwSubType", wintypes.DWORD),
                ("dwKeyboardMode", wintypes.DWORD), ("dwNumberOfFunctionKeys", wintypes.DWORD),
                ("dwNumberOfIndicators", wintypes.DWORD), ("dwNumberOfKeysTotal", wintypes.DWORD)]


class _RID_U(ctypes.Union):
    _fields_ = [("keyboard", _RID_KB), ("pad", wintypes.DWORD * 6)]


class RID_DEVICE_INFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("dwType", wintypes.DWORD), ("u", _RID_U)]


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, TIMERPROC]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetKeyNameTextW.argtypes = [wintypes.LONG, wintypes.LPWSTR, ctypes.c_int]
user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
user32.GetKeyboardLayout.restype = ctypes.c_size_t
user32.GetRawInputDeviceList.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT]
user32.GetRawInputDeviceInfoW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
                                          ctypes.POINTER(wintypes.UINT)]
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = ctypes.c_void_p
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
kernel32.CreateFileW.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
hidlib.HidD_GetProductString.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
hidlib.HidD_GetManufacturerString.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]


def send_key(sc, ext, vk, up):
    """Inject a key event. vk != 0 -> virtual-key mode (media keys); else scan-code mode."""
    flags = 0x0002 if up else 0
    if ext:
        flags |= 0x0001
    if vk:
        wvk, wsc = vk, user32.MapVirtualKeyW(vk, 0)
    else:
        wvk, wsc = 0, sc
        flags |= 0x0008
    inp = INPUT(type=1)
    inp.u.ki = KEYBDINPUT(wvk, wsc, flags, 0, TAG)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def send_unit(unit, up):
    """Type one UTF-16 code unit (works for any character)."""
    inp = INPUT(type=1)
    inp.u.ki = KEYBDINPUT(0, unit, 0x0004 | (0x0002 if up else 0), 0, TAG)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


CLICK_FLAGS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}


def send_click(button):
    for flag in CLICK_FLAGS[button]:
        inp = INPUT(type=0)
        inp.u.mi = MOUSEINPUT(0, 0, 0, flag, 0, TAG)
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


_MISSING = object()


class KeyHook(threading.Thread):
    """Global low-level keyboard hook on its own message-loop thread.

    Remap state (tap/hold tracking, timers) is only ever touched from this thread:
    from the hook callback and from SetTimer callbacks, which are dispatched by the
    same message loop. That keeps it lock-free and deadlock-free.
    Compiled map values:
        None                         key disabled
        ("key", sc, ext, vk)         plain remap
        ("th", tap, hold, term_ms)   tap/hold; tap/hold are (sc, ext, vk) or None
        ("macro", steps, repeat)     macro (runs on a worker thread)
    """

    def __init__(self):
        super().__init__(daemon=True)
        self.map = {}
        self.enabled = True
        self.capture = False   # next physical key-down is reported & swallowed
        self.monitor = False   # report every key (Key Inspector)
        self.abort = False
        self.record = False    # macro recorder: report & swallow every key
        self.layer_maps = {}   # layer id -> compiled map
        self.events = queue.Queue()
        self._swallow = set()
        self._th = {}          # key -> tap/hold state
        self._timers = {}      # timer id -> key
        self._macro_down = set()
        self._macro_running = set()
        self._layer_keys = {}  # held layer keys -> state
        self._active = []      # active layer ids, oldest first
        self._down_tgt = {}    # what each key did when pressed, so its release matches
        self._hook = None
        self._tid = None
        self._proc = HOOKPROC(self._callback)
        self._timer_proc = TIMERPROC(self._on_timer)
        self.ready = threading.Event()

    def run(self):
        self._tid = kernel32.GetCurrentThreadId()
        self._hook = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
        self.ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)

    def stop(self):
        self.abort = True
        if self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)

    # ---- hook callback -----------------------------------------------------
    def _callback(self, n, w, l):
        try:
            if n == 0:
                kb = ctypes.cast(l, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if not (kb.flags & 0x10) and kb.dwExtraInfo != TAG:   # ignore injected input
                    up = w in (0x101, 0x105)
                    key = (kb.scanCode & 0xFF, kb.flags & 1)
                    if self.monitor:
                        self.events.put(("mon", key, kb.vkCode, up))
                    if self.record:
                        self.events.put(("rec", key, kb.vkCode, up, time.time()))
                        return 1
                    if self.capture and not up:
                        self.capture = False
                        self._swallow.add(key)
                        self.events.put(("cap", key, kb.vkCode, False))
                        return 1
                    if up and key in self._swallow:
                        self._swallow.discard(key)
                        return 1
                    # Panic hotkey: Ctrl+Alt+Shift+F12 toggles remapping
                    if (not up and kb.vkCode == 0x7B and user32.GetAsyncKeyState(0x11) & 0x8000
                            and user32.GetAsyncKeyState(0x12) & 0x8000
                            and user32.GetAsyncKeyState(0x10) & 0x8000):
                        self.enabled = not self.enabled
                        self.events.put(("panic", self.enabled))
                        return 1
                    if self._process(key, up):
                        return 1
        except Exception:
            pass
        return user32.CallNextHookEx(None, n, w, l)

    def _lookup(self, key):
        for lid in reversed(self._active):               # newest layer wins, then fall through
            m = self.layer_maps.get(lid)
            if m is not None and key in m:
                return m[key]
        return self.map.get(key, _MISSING)

    def _process(self, key, up):
        """Return True to swallow the physical event."""
        # 1) A tap/hold key we are already tracking
        st = self._th.get(key)
        if st is not None:
            if not up:
                return True                      # swallow auto-repeat
            self._th.pop(key, None)
            self._kill_timer(st)
            if st["state"] == "pending":         # released before the threshold -> TAP
                if st["tap"]:
                    send_key(*st["tap"], False)
                    send_key(*st["tap"], True)
            elif st["hold"]:                     # release a HOLD
                send_key(*st["hold"], True)
            return True
        # 2) A layer key we are already tracking
        lk = self._layer_keys.get(key)
        if lk is not None:
            if not up:
                return True
            self._layer_keys.pop(key, None)
            if lk["layer"] in self._active:
                self._active.remove(lk["layer"])
            if not lk["used"] and lk["tap"] and (time.time() - lk["t0"]) * 1000 < lk["term"]:
                send_key(*lk["tap"], False)      # tapped on its own -> tap action
                send_key(*lk["tap"], True)
            return True
        # 3) A macro key that is still physically down
        if key in self._macro_down:
            if up:
                self._macro_down.discard(key)
            return True
        # 4) Releases: do exactly what the matching press did (prevents stuck keys when
        #    layers change or remapping is toggled between press and release)
        if up:
            tgt = self._down_tgt.pop(key, _MISSING)
            if tgt is _MISSING:
                return False                     # press was never remapped -> pass release through
            if tgt is not None:
                send_key(tgt[1], tgt[2], tgt[3], True)
            return True
        # 5) Presses
        if not self.enabled:
            return False
        for held in self._layer_keys.values():   # any other key makes a layer key "used"
            held["used"] = True
        resolved = False
        for other in self._th.values():          # permissive hold
            if other["state"] == "pending":
                self._resolve_hold(other)
                resolved = True
        tgt = self._lookup(key)
        if tgt is _MISSING:
            if resolved:                         # re-inject so it lands AFTER the hold key
                send_key(key[0], key[1], 0, False)
                return True
            return False
        if tgt is None:
            self._down_tgt[key] = None
            return True
        kind = tgt[0]
        if kind == "key":
            self._down_tgt[key] = tgt
            send_key(tgt[1], tgt[2], tgt[3], False)
        elif kind == "th":
            tid = user32.SetTimer(None, 0, tgt[3], self._timer_proc)
            self._th[key] = {"state": "pending", "tap": tgt[1], "hold": tgt[2], "timer": tid}
            if tid:
                self._timers[tid] = key
        elif kind == "layer":
            self._layer_keys[key] = {"layer": tgt[1], "tap": tgt[2], "term": tgt[3],
                                     "t0": time.time(), "used": False}
            self._active.append(tgt[1])
        elif kind == "macro":
            self._macro_down.add(key)
            if key not in self._macro_running:
                self._macro_running.add(key)
                threading.Thread(target=self._run_macro, args=(key, tgt[1], tgt[2]),
                                 daemon=True).start()
        return True

    # ---- tap/hold helpers --------------------------------------------------
    def _kill_timer(self, st):
        tid = st.get("timer")
        if tid:
            user32.KillTimer(None, tid)
            self._timers.pop(tid, None)
            st["timer"] = 0

    def _resolve_hold(self, st):
        st["state"] = "hold"
        self._kill_timer(st)
        if st["hold"]:
            send_key(*st["hold"], False)

    def _on_timer(self, hwnd, msg, tid, tick):
        try:
            user32.KillTimer(None, tid)
            key = self._timers.pop(tid, None)
            st = self._th.get(key)
            if st is not None and st["state"] == "pending":
                st["timer"] = 0
                self._resolve_hold(st)
        except Exception:
            pass

    # ---- macros ------------------------------------------------------------
    def _sleep(self, sec):
        end = time.time() + sec
        while time.time() < end and not self.abort and self.enabled:
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def _run_macro(self, key, steps, repeat):
        try:
            while True:
                for step in steps:
                    if self.abort or not self.enabled:
                        return
                    kind = step[0]
                    if kind == "combo":
                        for k in step[1]:
                            send_key(k[0], k[1], k[2], False)
                            time.sleep(0.008)
                        for k in reversed(step[1]):
                            send_key(k[0], k[1], k[2], True)
                            time.sleep(0.008)
                    elif kind == "type":
                        data = step[1].encode("utf-16-le")
                        for i in range(0, len(data), 2):
                            unit = data[i] | (data[i + 1] << 8)
                            send_unit(unit, False)
                            send_unit(unit, True)
                            time.sleep(0.004)
                    elif kind == "wait":
                        self._sleep(step[1] / 1000.0)
                    elif kind == "click":
                        send_click(step[1])
                if not (repeat and key in self._macro_down):
                    return
                self._sleep(0.03)
        finally:
            self._macro_running.discard(key)


# ----------------------------------------------------------------------------
# Keyboard layout data (physical keys by scan code)
# ----------------------------------------------------------------------------
def build_layout():
    L = []

    def add(label, sc, ext, x, y, w=1, h=1, name=None):
        L.append((label, sc, ext, x, y, w, h, name or label))

    add("Esc", 0x01, 0, 0, 0, name="Escape")
    for i, sc in enumerate((0x3B, 0x3C, 0x3D, 0x3E)):
        add(f"F{i + 1}", sc, 0, 2 + i, 0)
    for i, sc in enumerate((0x3F, 0x40, 0x41, 0x42)):
        add(f"F{i + 5}", sc, 0, 6.5 + i, 0)
    for i, sc in enumerate((0x43, 0x44, 0x57, 0x58)):
        add(f"F{i + 9}", sc, 0, 11 + i, 0)
    add("PrtSc", 0x37, 1, 15.5, 0, name="Print Screen")
    add("ScrLk", 0x46, 0, 16.5, 0, name="Scroll Lock")
    add("Pause", 0x45, 0, 17.5, 0)

    add("`", 0x29, 0, 0, 1.5)
    for i in range(10):
        add(str((i + 1) % 10), 0x02 + i, 0, 1 + i, 1.5)
    add("-", 0x0C, 0, 11, 1.5)
    add("=", 0x0D, 0, 12, 1.5)
    add("Backspace", 0x0E, 0, 13, 1.5, 2)
    add("Ins", 0x52, 1, 15.5, 1.5, name="Insert")
    add("Home", 0x47, 1, 16.5, 1.5)
    add("PgUp", 0x49, 1, 17.5, 1.5, name="Page Up")
    add("Num", 0x45, 1, 19, 1.5, name="Num Lock")
    add("/", 0x35, 1, 20, 1.5, name="Numpad /")
    add("*", 0x37, 0, 21, 1.5, name="Numpad *")
    add("-", 0x4A, 0, 22, 1.5, name="Numpad -")

    add("Tab", 0x0F, 0, 0, 2.5, 1.5)
    for i, ch in enumerate("QWERTYUIOP"):
        add(ch, 0x10 + i, 0, 1.5 + i, 2.5)
    add("[", 0x1A, 0, 11.5, 2.5)
    add("]", 0x1B, 0, 12.5, 2.5)
    add("\\", 0x2B, 0, 13.5, 2.5, 1.5)
    add("Del", 0x53, 1, 15.5, 2.5, name="Delete")
    add("End", 0x4F, 1, 16.5, 2.5)
    add("PgDn", 0x51, 1, 17.5, 2.5, name="Page Down")
    for i, (ch, sc) in enumerate((("7", 0x47), ("8", 0x48), ("9", 0x49))):
        add(ch, sc, 0, 19 + i, 2.5, name=f"Numpad {ch}")
    add("+", 0x4E, 0, 22, 2.5, 1, 2, name="Numpad +")

    add("Caps", 0x3A, 0, 0, 3.5, 1.75, name="Caps Lock")
    for i, ch in enumerate("ASDFGHJKL"):
        add(ch, 0x1E + i, 0, 1.75 + i, 3.5)
    add(";", 0x27, 0, 10.75, 3.5)
    add("'", 0x28, 0, 11.75, 3.5)
    add("Enter", 0x1C, 0, 12.75, 3.5, 2.25)
    for i, (ch, sc) in enumerate((("4", 0x4B), ("5", 0x4C), ("6", 0x4D))):
        add(ch, sc, 0, 19 + i, 3.5, name=f"Numpad {ch}")

    add("Shift", 0x2A, 0, 0, 4.5, 2.25, name="Left Shift")
    for i, ch in enumerate("ZXCVBNM"):
        add(ch, 0x2C + i, 0, 2.25 + i, 4.5)
    add(",", 0x33, 0, 9.25, 4.5)
    add(".", 0x34, 0, 10.25, 4.5)
    add("/", 0x35, 0, 11.25, 4.5)
    add("Shift", 0x36, 0, 12.25, 4.5, 2.75, name="Right Shift")
    add("\u2191", 0x48, 1, 16.5, 4.5, name="Up Arrow")
    for i, (ch, sc) in enumerate((("1", 0x4F), ("2", 0x50), ("3", 0x51))):
        add(ch, sc, 0, 19 + i, 4.5, name=f"Numpad {ch}")
    add("Ent", 0x1C, 1, 22, 4.5, 1, 2, name="Numpad Enter")

    add("Ctrl", 0x1D, 0, 0, 5.5, 1.25, name="Left Ctrl")
    add("Win", 0x5B, 1, 1.25, 5.5, 1.25, name="Left Win")
    add("Alt", 0x38, 0, 2.5, 5.5, 1.25, name="Left Alt")
    add("Space", 0x39, 0, 3.75, 5.5, 6.25)
    add("AltGr", 0x38, 1, 10, 5.5, 1.25, name="Right Alt / AltGr")
    add("Win", 0x5C, 1, 11.25, 5.5, 1.25, name="Right Win")
    add("Menu", 0x5D, 1, 12.5, 5.5, 1.25)
    add("Ctrl", 0x1D, 1, 13.75, 5.5, 1.25, name="Right Ctrl")
    add("\u2190", 0x4B, 1, 15.5, 5.5, name="Left Arrow")
    add("\u2193", 0x50, 1, 16.5, 5.5, name="Down Arrow")
    add("\u2192", 0x4D, 1, 17.5, 5.5, name="Right Arrow")
    add("0", 0x52, 0, 19, 5.5, 2, name="Numpad 0")
    add(".", 0x53, 0, 21, 5.5, name="Numpad .")
    return L


LAYOUT = build_layout()
NAMES = {(sc, ext): name for (_l, sc, ext, _x, _y, _w, _h, name) in LAYOUT}
KB_UNITS_W, KB_UNITS_H = 23, 6.5

# Targets that need virtual-key injection (media keys etc.)
SPECIAL = {
    "Mute": (0xAD, 1), "Volume Down": (0xAE, 1), "Volume Up": (0xAF, 1),
    "Next Track": (0xB0, 1), "Previous Track": (0xB1, 1), "Stop Media": (0xB2, 1),
    "Play / Pause": (0xB3, 1), "Open Mail": (0xB4, 1), "Media Player": (0xB5, 1),
    "My Computer": (0xB6, 1), "Calculator": (0xB7, 1), "Browser Back": (0xA6, 1),
    "Browser Forward": (0xA7, 1), "Browser Refresh": (0xA8, 1),
    "Browser Search": (0xAA, 1), "Browser Home": (0xAC, 1),
}
for _i in range(12):
    SPECIAL[f"F{13 + _i}"] = (0x7C + _i, 0)
SPECIAL_PLACEHOLDER = "Media / special keys..."


def name_of(key):
    if key in NAMES:
        return NAMES[key]
    buf = ctypes.create_unicode_buffer(64)
    if user32.GetKeyNameTextW((key[0] << 16) | (key[1] << 24), buf, 64):
        return buf.value
    return f"Key 0x{key[0]:02X}{' (ext)' if key[1] else ''}"


# ----------------------------------------------------------------------------
# Macros, key-name lookup and compiling mappings for the hook
# ----------------------------------------------------------------------------
MAX_STEPS, MAX_TYPE, MAX_WAIT = 200, 500, 10000


_SYM = {"/": "divide", "*": "multiply", "-": "minus", "+": "plus", ".": "decimal"}


def _norm(text):
    t = text.lower()
    if t.strip().startswith("numpad"):
        for a, b in _SYM.items():
            t = t.replace(a, b)
    return re.sub(r"[^a-z0-9]", "", t)


def _build_keymaps():
    raw, norm = {}, {}
    for label, sc, ext, _x, _y, _w, _h, name in LAYOUT:
        numpad = name.startswith("Numpad")
        if not numpad and len(label) == 1:
            raw.setdefault(label.lower(), (sc, ext))
        for text in ((name,) if numpad else (name, label)):
            n = _norm(text)
            if n:
                norm.setdefault(n, (sc, ext))
    norm.update({
        "control": (0x1D, 0), "lctrl": (0x1D, 0), "rctrl": (0x1D, 1),
        "lshift": (0x2A, 0), "rshift": (0x36, 0), "lalt": (0x38, 0), "ralt": (0x38, 1),
        "lwin": (0x5B, 1), "rwin": (0x5C, 1), "windows": (0x5B, 1), "super": (0x5B, 1),
        "return": (0x1C, 0), "escape": (0x01, 0), "bksp": (0x0E, 0), "apps": (0x5D, 1),
        "up": (0x48, 1), "down": (0x50, 1), "left": (0x4B, 1), "right": (0x4D, 1),
        "pgup": (0x49, 1), "pgdn": (0x51, 1), "capslock": (0x3A, 0), "printscreen": (0x37, 1),
        "altgr": (0x38, 1), "numlock": (0x45, 1),
    })
    return raw, norm


_KEYMAP, _NORMMAP = _build_keymaps()
_SPECNORM = {_norm(n): (0, ext, vk) for n, (vk, ext) in SPECIAL.items()}


def lookup_key(token):
    """Key name -> (scan, ext, vk) or None."""
    t = token.strip().lower()
    if t in _KEYMAP:
        return _KEYMAP[t] + (0,)
    n = _norm(t)
    if n in _NORMMAP:
        return _NORMMAP[n] + (0,)
    return _SPECNORM.get(n)


def parse_macro(script):
    """Return (steps, errors). Steps are tuples understood by KeyHook._run_macro."""
    steps, errs = [], []
    for num, raw in enumerate(script.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cmd, _, arg = line.partition(" ")
        cmd, arg = cmd.lower(), arg.strip()
        if cmd == "key":
            keys, bad = [], None
            for part in arg.split("+"):
                k = lookup_key(part) if part.strip() else None
                if k is None:
                    bad = part.strip() or "(empty)"
                    break
                keys.append(k)
            if not arg:
                errs.append(f"Line {num}: 'key' needs a key, e.g. key ctrl+c")
            elif bad:
                errs.append(f"Line {num}: unknown key '{bad}' (for '+' itself use: type +)")
            else:
                steps.append(("combo", keys))
        elif cmd == "type":
            if not arg:
                errs.append(f"Line {num}: 'type' needs some text")
            elif len(arg) > MAX_TYPE:
                errs.append(f"Line {num}: text is longer than {MAX_TYPE} characters")
            else:
                steps.append(("type", arg))
        elif cmd == "wait":
            try:
                ms = int(arg)
                if not 0 <= ms <= MAX_WAIT:
                    raise ValueError
                steps.append(("wait", ms))
            except ValueError:
                errs.append(f"Line {num}: 'wait' needs milliseconds between 0 and {MAX_WAIT}")
        elif cmd == "click":
            if arg.lower() in CLICK_FLAGS:
                steps.append(("click", arg.lower()))
            else:
                errs.append(f"Line {num}: use click left, click right or click middle")
        else:
            errs.append(f"Line {num}: unknown command '{cmd}'")
    if len(steps) > MAX_STEPS:
        errs.append(f"Too many steps (max {MAX_STEPS})")
    if not steps and not errs:
        errs.append("The macro is empty.")
    return steps, errs


def _key_tuple(t):
    return None if t is None else (int(t["sc"]), int(t["ext"]), int(t.get("vk", 0)))


def compile_target(v):
    if v is None:
        return None
    kind = v.get("type", "key")
    if kind == "key":
        return ("key",) + _key_tuple(v)
    if kind == "taphold":
        term = max(80, min(1000, int(v.get("term", 200))))
        return ("th", _key_tuple(v.get("tap")), _key_tuple(v.get("hold")), term)
    if kind == "macro":
        steps, errs = parse_macro(v.get("script", ""))
        if errs:
            raise ValueError(errs[0])
        return ("macro", steps, bool(v.get("repeat")))
    if kind == "layer":
        lid = int(v["layer"])
        if lid not in (1, 2, 3):
            raise ValueError("bad layer")
        return ("layer", lid, _key_tuple(v.get("tap")), max(80, min(1000, int(v.get("term", 200)))))
    raise ValueError("unknown mapping type")


def compile_all(maps):
    out = {}
    for k, v in maps.items():
        try:
            out[k] = compile_target(v)
        except Exception:
            continue          # invalid entries (e.g. from a hand-edited profile) are skipped
    return out


_TOKEN_CACHE = {}


def key_token(key):
    """(scan, ext) -> a key name that lookup_key() understands, or None."""
    if key in _TOKEN_CACHE:
        return _TOKEN_CACHE[key]
    cands = set()
    for label, sc, ext, _x, _y, _w, _h, name in LAYOUT:
        if (sc, ext) == key:
            cands |= {label.lower(), name.lower(), _norm(name), _norm(label)}
    cands |= {n for n, k in _NORMMAP.items() if k == key}
    ok = [c for c in cands if c and c.isascii() and "+" not in c and lookup_key(c) == key + (0,)]
    tok = min(ok, key=lambda c: (len(c), c)) if ok else None
    _TOKEN_CACHE[key] = tok
    return tok


def events_to_script(events, with_waits=True):
    """Turn recorded key events [((scan, ext), is_up, time_sec)] into macro text.
    Returns (script, number_of_keys_that_could_not_be_named)."""
    cmds, held, emitted = [], [], set()
    for key, up, t in events:
        if not up:
            if all(k != key for k, _ in held):          # ignore auto-repeat
                held.append((key, t))
        else:
            if all(k != key for k, _ in held):
                continue
            if key not in emitted:                       # first release emits the whole chord
                cmds.append(([k for k, _ in held], held[0][1], t))
                emitted.update(k for k, _ in held)
            held = [(k, td) for k, td in held if k != key]
            emitted.discard(key)
    if any(k not in emitted for k, _ in held):
        cmds.append(([k for k, _ in held], held[0][1], events[-1][2]))

    skipped, items = 0, []
    for keys, start, end in cmds:
        toks = [key_token(k) for k in keys]
        if any(t is None for t in toks):
            skipped += 1
            continue
        items.append((toks, start, end))

    def is_text(toks):
        return len(toks) == 1 and (toks[0] == "space" or (len(toks[0]) == 1 and toks[0].isalnum()))

    def ch(tok):
        return " " if tok == "space" else tok

    out, prev_end, i = [], None, 0
    while i < len(items):
        toks, start, end = items[i]
        if with_waits and prev_end is not None:
            gap = int(round((start - prev_end) * 100)) * 10
            if gap >= 150:
                out.append(f"wait {min(gap, MAX_WAIT)}")
        if is_text(toks):                                # merge plain typing into one 'type' line
            text, j = ch(toks[0]), i + 1
            while j < len(items) and is_text(items[j][0]) and items[j][1] - items[j - 1][2] < 0.7:
                text += ch(items[j][0][0])
                j += 1
            body = text.strip(" ")
            if not body:
                out.extend(["key space"] * len(text))
            else:
                out.extend(["key space"] * (len(text) - len(text.lstrip(" "))))
                out.append("type " + body)
                out.extend(["key space"] * (len(text) - len(text.rstrip(" "))))
            prev_end, i = items[j - 1][2], j
        else:
            out.append("key " + "+".join(toks))
            prev_end, i = end, i + 1
    return "\n".join(out), skipped


def short_label(v):
    if v is None:
        return "off"
    kind = v.get("type", "key")
    if kind == "taphold":
        return "tap/hold"
    if kind == "macro":
        return "macro"
    if kind == "layer":
        return f"layer {v.get('layer')}"
    return "\u2192 " + v["name"][:7]


def describe(v):
    kind = v.get("type", "key")
    if kind == "taphold":
        tap, hold = v.get("tap"), v.get("hold")
        return (f"Tap \u2192 {tap['name'] if tap else 'nothing'}     "
                f"Hold \u2192 {hold['name'] if hold else 'nothing'}     ({v.get('term', 200)} ms)")
    if kind == "layer":
        tap = v.get("tap")
        return f"Hold \u2192 Layer {v.get('layer')}" + (f"     Tap \u2192 {tap['name']}" if tap else "")
    if kind == "macro":
        return f"Runs a macro: {v.get('name', '')}" + ("  \u2022  repeats while held" if v.get("repeat") else "")
    return f"Acts as  \u2192  {v['name']}"


# ----------------------------------------------------------------------------
# Keyboard detection
# ----------------------------------------------------------------------------
VENDORS = {
    0x046D: "Logitech", 0x1532: "Razer", 0x1B1C: "Corsair", 0x046A: "Cherry",
    0x1038: "SteelSeries", 0x0951: "HyperX / Kingston", 0x0B05: "ASUS", 0x045E: "Microsoft",
    0x05AC: "Apple", 0x17EF: "Lenovo", 0x03F0: "HP", 0x413C: "Dell", 0x04D9: "Holtek",
    0x258A: "SINO WEALTH", 0x0C45: "Microdia", 0x24F0: "Royal Kludge / Generic",
    0x3434: "Keychron", 0x320F: "Evision / Redragon", 0x04F2: "Chicony", 0x1A2C: "China Resource",
    0x0416: "Winbond", 0x1EA7: "SHARKOON", 0x2516: "Cooler Master", 0x3297: "ZSA",
    0x4B42: "Ducky / Generic", 0x0483: "STMicroelectronics (custom boards)",
    0xFEED: "QMK (custom)", 0x1209: "Open-source (QMK/VIA)", 0x04B3: "IBM / Lenovo",
}
KB_TYPES = {1: "IBM PC/XT (83-key)", 2: "Olivetti ICO (102-key)", 3: "IBM PC/AT (84-key)",
            4: "Enhanced 101/102-key", 5: "Nokia 1050", 6: "Nokia 9140", 7: "Japanese"}


def _dev_strings(path):
    h = kernel32.CreateFileW(path, 0, 3, None, 3, 0, None)
    if h in (None, 0, ctypes.c_void_p(-1).value):
        return "", ""
    try:
        a, b = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
        hidlib.HidD_GetProductString(h, a, 512)
        hidlib.HidD_GetManufacturerString(h, b, 512)
        return a.value.strip(), b.value.strip()
    finally:
        kernel32.CloseHandle(h)


def _reg_desc(path):
    try:
        import winreg
        p = path[4:].split("#")
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                           rf"SYSTEM\CurrentControlSet\Enum\{p[0]}\{p[1]}\{p[2]}")
        v = winreg.QueryValueEx(k, "DeviceDesc")[0]
        return v.split(";")[-1]
    except Exception:
        return ""


def detect_keyboards():
    n = wintypes.UINT(0)
    user32.GetRawInputDeviceList(None, ctypes.byref(n), ctypes.sizeof(RIDL))
    if not n.value:
        return []
    arr = (RIDL * n.value)()
    user32.GetRawInputDeviceList(arr, ctypes.byref(n), ctypes.sizeof(RIDL))
    found = {}
    for d in arr:
        if d.dwType != 1:
            continue
        size = wintypes.UINT(0)
        user32.GetRawInputDeviceInfoW(d.hDevice, 0x20000007, None, ctypes.byref(size))
        buf = ctypes.create_unicode_buffer(size.value + 1)
        user32.GetRawInputDeviceInfoW(d.hDevice, 0x20000007, buf, ctypes.byref(size))
        path = buf.value
        info = RID_DEVICE_INFO()
        info.cbSize = ctypes.sizeof(info)
        sz = wintypes.UINT(ctypes.sizeof(info))
        user32.GetRawInputDeviceInfoW(d.hDevice, 0x2000000B, ctypes.byref(info), ctypes.byref(sz))
        kb = info.u.keyboard
        m = (re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", path, re.I)
             or re.search(r"VID&[0-9A-F]{4}([0-9A-F]{4})_PID&([0-9A-F]{4})", path, re.I))
        vid = int(m.group(1), 16) if m else None
        pid = int(m.group(2), 16) if m else None
        up = path.upper()
        if "RDP" in up:
            conn = "Remote Desktop (virtual)"
        elif "BTHENUM" in up or "BTHLE" in up or "00001124" in up or "&PID&" in up or "VID&0" in up:
            conn = "Bluetooth"
        elif "ACPI" in up or "PNP0303" in up:
            conn = "Built-in (laptop / PS/2)"
        elif vid is not None:
            conn = "USB (cable or wireless dongle)"
        else:
            conn = "Unknown"
        product, maker = _dev_strings(path)
        if not product:
            product = _reg_desc(path)
        entry = {
            "product": product or "Keyboard", "maker": maker or VENDORS.get(vid, "Unknown"),
            "vid": vid, "pid": pid, "conn": conn,
            "type": KB_TYPES.get(kb.dwType, f"Type {kb.dwType}"), "subtype": kb.dwSubType,
            "fkeys": kb.dwNumberOfFunctionKeys, "keys": kb.dwNumberOfKeysTotal, "ifaces": 1,
        }
        ident = (vid, pid) if vid is not None else path
        if ident in found:
            found[ident]["ifaces"] += 1
            if len(entry["product"]) > len(found[ident]["product"]) and "HID" not in entry["product"]:
                found[ident]["product"] = entry["product"]
            found[ident]["keys"] = max(found[ident]["keys"], entry["keys"])
        else:
            found[ident] = entry
    return list(found.values())


def layout_info():
    hkl = user32.GetKeyboardLayout(0)
    lang = hkl & 0xFFFF
    klid = ctypes.create_unicode_buffer(9)
    user32.GetKeyboardLayoutNameW(klid)
    loc = ctypes.create_unicode_buffer(85)
    kernel32.GetLocaleInfoW(lang, 0x72, loc, 85)
    return loc.value or "Unknown", klid.value


# ----------------------------------------------------------------------------
# Storage helpers
# ----------------------------------------------------------------------------
def load_cfg():
    cfg = {"active": "Default", "enabled": True, "autostart": False}
    try:
        with open(CFG_FILE, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    with open(CFG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def clean_name(s):
    return re.sub(r"[^\w\- ]", "", s or "").strip()[:40]


def list_profiles():
    return sorted(f[:-5] for f in os.listdir(PROF_DIR) if f.endswith(".json"))


def _read_list(items):
    out = {}
    for m in items:
        k = (int(m["from"]["sc"]), int(m["from"]["ext"]))
        out[k] = None if m["to"] is None else dict(m["to"])
    return out


def read_profile(path):
    """Return (base_mappings, {1: {...}, 2: {...}, 3: {...}})."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    layers = {1: {}, 2: {}, 3: {}}
    for lid, items in (data.get("layers") or {}).items():
        if int(lid) in layers:
            layers[int(lid)] = _read_list(items)
    return _read_list(data.get("mappings", [])), layers


def _write_list(maps):
    return [{"from": {"sc": k[0], "ext": k[1]}, "to": v} for k, v in maps.items()]


def write_profile(path, maps, layers=None):
    data = {"app": APP, "version": 2, "mappings": _write_list(maps),
            "layers": {str(i): _write_list(m) for i, m in (layers or {}).items() if m}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def set_autostart(on):
    import winreg
    run = r"Software\Microsoft\Windows\CurrentVersion\Run"
    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, run, 0, winreg.KEY_SET_VALUE)
    if on:
        if getattr(sys, "frozen", False):
            cmd = f'"{sys.executable}" --minimized'
        else:
            exe = sys.executable.replace("python.exe", "pythonw.exe")
            cmd = f'"{exe}" "{os.path.abspath(__file__)}" --minimized'
        winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, cmd)
    else:
        try:
            winreg.DeleteValue(k, APP)
        except FileNotFoundError:
            pass


def is_admin():
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------
def rrect(c, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return c.create_polygon(pts, smooth=True, **kw)


TUT_MACRO_EXAMPLE = "# open a new browser tab and search\nkey ctrl+t\nwait 300\ntype keyforge remapper\nkey enter"

# (title, body, example box or None, closing note or None)
TUTORIAL = [
    ("1.  Quick start",
     "1.  Click a key on the on-screen keyboard. Or press \u201cDetect key by pressing it\u201d and hit the real key.\n"
     "2.  Click \u201cRemap: press new key\u201d, then press the key it should become.\n"
     "3.  That\u2019s it. The change works immediately and is saved automatically. Remapped keys are tinted and show "
     "their new job.",
     None,
     "KeyForge has to keep running for remaps to work. The pill at the bottom left shows Active or Paused."),
    ("2.  Swap, disable and media keys",
     "\u2022  Swap with\u2026 trades two keys in one go.\n"
     "\u2022  The Media / special keys menu maps a key to volume, play/pause, browser back, calculator, F13\u2013F24 and more.\n"
     "\u2022  Disable key makes a key do nothing.\n"
     "\u2022  Reset key (or the \u2715 in the Active remaps list) undoes a change.",
     None, None),
    ("3.  Tap / Hold  (one key, two jobs)",
     "A quick tap does one thing; holding the key does another.\n\n"
     "1.  Select the key (Caps Lock is a classic choice) and click Tap / Hold\u2026\n"
     "2.  Choose what a tap does and what a hold does, with Press a key\u2026 or the media menu.\n"
     "3.  Adjust the hold threshold with the slider (default 200 ms), then Save.",
     "Example:   Caps Lock     tap \u2192 Esc      hold \u2192 Left Ctrl",
     "Tips: pressing another key while you hold also counts as a hold, so Caps+C works as Ctrl+C. It works best on "
     "modifier keys and keys you rarely tap on their own. A held key doesn\u2019t auto-repeat."),
    ("4.  Macros  (one key, many actions)",
     "A macro runs a list of actions when you press its key.\n\n"
     "1.  Select a key and click Macro\u2026\n"
     "2.  Write the script, or click \u25cf Record keys, type what you want, and click \u25a0 Stop. Recording captures "
     "your keys without sending them to other apps. Review the result before saving.\n"
     "3.  Tick \u201cRepeat while the key is held\u201d if you want it to loop, then Save.\n\n"
     "Commands, one per line:\n"
     "    key ctrl+c        press a key or combination\n"
     "    type Hello        type text\n"
     "    wait 250          pause, in milliseconds\n"
     "    click left        mouse click (left / right / middle)\n"
     "    # note            comment",
     TUT_MACRO_EXAMPLE,
     "Key names: ctrl, shift, alt, win, enter, esc, tab, space, f1\u2013f24, up/down/left/right, a\u2013z, 0\u20139, "
     "volume up, play pause\u2026  Limits: 200 steps per macro, 500 characters per type line. The panic hotkey "
     "stops macros instantly. Only import profiles containing macros from people you trust."),
    ("5.  Layers  (a whole second keyboard)",
     "Hold a layer key and other keys do something different, like arrow keys under your right hand.\n\n"
     "1.  On the Base tab, select a key (try Caps Lock) and click Layer key\u2026 Pick Layer 1 and, if you like, a "
     "tap action such as Esc. Save.\n"
     "2.  Click the Layer 1 tab at the top and remap keys as usual.\n"
     "3.  Hold the layer key and press those keys. A quick tap of the layer key gives its tap action.",
     "Layer 1:    I \u2192 \u2191     J \u2192 \u2190     K \u2192 \u2193     L \u2192 \u2192",
     "Keys you don\u2019t set in a layer behave like the base layer. Layer keys can only be placed on the Base tab."),
    ("6.  Profiles",
     "Use the Profile menu at the top of Remap keys to switch between sets of remaps (work, gaming\u2026). The \uff0b "
     "button creates one and Delete removes it. Import and Export live under Profiles & settings so you can back "
     "up or share them.",
     None, None),
    ("7.  My keyboard and the Key inspector",
     "My keyboard lists the keyboards Windows sees: name, maker, USB IDs and how they connect. Switch on the Key "
     "inspector to see the scan code of any key you press, which is useful for unusual keys. A key that isn\u2019t "
     "on the on-screen map can still be remapped with Detect key.",
     None, None),
    ("8.  Safety and troubleshooting",
     "\u2022  Panic hotkey: Ctrl+Alt+Shift+F12 pauses all remapping. Press it again to resume. Closing KeyForge "
     "also removes every remap.\n"
     "\u2022  Ctrl+Alt+Del and Win+L can\u2019t be remapped; Windows handles them itself.\n"
     "\u2022  Remaps don\u2019t reach apps running as administrator unless KeyForge does too (Profiles & settings "
     "\u2192 Restart as administrator).\n"
     "\u2022  Laptop Fn keys are usually invisible to Windows.\n"
     "\u2022  Some games with anti-cheat block software that sends keys.\n"
     "\u2022  Nothing happening? Check that the pill says Active and that the right profile and layer tab are selected.",
     None, None),
]


class _Dialog(ctk.CTkToplevel):
    def __init__(self, app, title, size):
        super().__init__(app)
        self.app = app
        self.title(title)
        self.geometry(size)
        self.configure(fg_color=BG)
        self.resizable(False, False)
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(120, self._front)

    def _front(self):
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def close(self):
        self.app.hook.record = False
        if self.app.cap_mode in ("th_tap", "th_hold"):
            self.app.cancel_capture()
        self.destroy()


class TapHoldDialog(_Dialog):
    def __init__(self, app, src, existing):
        super().__init__(app, "Tap / Hold", "540x520")
        self.src = src
        ex = existing if isinstance(existing, dict) and existing.get("type") == "taphold" else {}
        self.t = {"tap": ex.get("tap"), "hold": ex.get("hold")}
        ctk.CTkLabel(self, text=f"Tap / Hold  \u2022  {name_of(src)}",
                     font=ctk.CTkFont("Segoe UI", 18, "bold")).pack(anchor="w", padx=22, pady=(18, 2))
        ctk.CTkLabel(self, text="One key, two jobs: a quick tap does one thing, holding does another.",
                     text_color=MUTED).pack(anchor="w", padx=22, pady=(0, 10))
        self.lbls, self.menus = {}, {}
        for which, title in (("tap", "When tapped"), ("hold", "When held")):
            card = ctk.CTkFrame(self, fg_color=CARD, corner_radius=12)
            card.pack(fill="x", padx=20, pady=6)
            ctk.CTkLabel(card, text=title, font=ctk.CTkFont("Segoe UI", 13, "bold")
                         ).pack(anchor="w", padx=14, pady=(10, 0))
            self.lbls[which] = ctk.CTkLabel(card, text="", text_color=ACCENT2)
            self.lbls[which].pack(anchor="w", padx=14)
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(anchor="w", padx=10, pady=(4, 10))
            ctk.CTkButton(row, text="Press a key\u2026", width=120, fg_color=ACCENT, hover_color="#6a4be8",
                          command=lambda w=which: self.capture(w)).pack(side="left", padx=4)
            self.menus[which] = ctk.CTkOptionMenu(
                row, values=[SPECIAL_PLACEHOLDER] + list(SPECIAL), width=190, fg_color=KEY,
                button_color=KEY_HOVER, button_hover_color=ACCENT,
                command=lambda c, w=which: self.pick_special(w, c))
            self.menus[which].pack(side="left", padx=4)
            ctk.CTkButton(row, text="Nothing", width=80, fg_color=KEY, hover_color=KEY_HOVER,
                          command=lambda w=which: self.set_target(w, None)).pack(side="left", padx=4)

        self.term = ctk.IntVar(value=int(ex.get("term", 200)))
        self.term_lbl = ctk.CTkLabel(self, text="")
        self.term_lbl.pack(anchor="w", padx=22, pady=(10, 0))
        ctk.CTkSlider(self, from_=100, to=500, number_of_steps=40, variable=self.term,
                      command=lambda v: self._term_changed(), progress_color=ACCENT,
                      button_color=ACCENT).pack(fill="x", padx=22, pady=4)
        ctk.CTkLabel(self, text="Pressing another key while holding also counts as a hold.",
                     text_color=MUTED, font=ctk.CTkFont("Segoe UI", 11)).pack(anchor="w", padx=22)
        self.status = ctk.CTkLabel(self, text="", text_color=ACCENT2)
        self.status.pack(anchor="w", padx=22, pady=(8, 0))
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(side="bottom", fill="x", padx=20, pady=16)
        ctk.CTkButton(row, text="Save", fg_color=ACCENT, hover_color="#6a4be8",
                      command=self.save).pack(side="right", padx=4)
        ctk.CTkButton(row, text="Cancel", fg_color=KEY, hover_color=KEY_HOVER,
                      command=self.close).pack(side="right", padx=4)
        self.refresh()
        self._term_changed()

    def _term_changed(self):
        self.term_lbl.configure(text=f"Hold threshold: {int(self.term.get())} ms")

    def refresh(self):
        for which, lbl in self.lbls.items():
            t = self.t[which]
            lbl.configure(text=t["name"] if t else "Nothing")

    def capture(self, which):
        self.app.begin_capture("th_" + which)
        self.status.configure(text="Press the key now\u2026", text_color=ACCENT2)

    def pick_special(self, which, choice):
        self.menus[which].set(SPECIAL_PLACEHOLDER)
        if choice != SPECIAL_PLACEHOLDER:
            vk, ext = SPECIAL[choice]
            self.set_target(which, {"sc": 0, "ext": ext, "vk": vk, "name": choice})

    def set_target(self, which, tgt):
        self.t[which] = tgt
        self.status.configure(text="")
        self.refresh()

    def save(self):
        tap, hold = self.t["tap"], self.t["hold"]
        if not tap and not hold:
            self.status.configure(text="Choose at least one action.", text_color=DANGER)
            return
        name = f"Tap {tap['name'] if tap else '-'} / Hold {hold['name'] if hold else '-'}"
        self.app.set_map(self.src, {"type": "taphold", "term": int(self.term.get()),
                                    "tap": tap, "hold": hold, "name": name})
        self.app.toast(f"{name_of(self.src)}: tap/hold saved.")
        self.close()


class LayerDialog(_Dialog):
    def __init__(self, app, src, existing):
        super().__init__(app, "Layer key", "540x440")
        self.src = src
        ex = existing if isinstance(existing, dict) and existing.get("type") == "layer" else {}
        self.t = {"tap": ex.get("tap")}
        ctk.CTkLabel(self, text=f"Layer key  \u2022  {name_of(src)}",
                     font=ctk.CTkFont("Segoe UI", 18, "bold")).pack(anchor="w", padx=22, pady=(18, 2))
        ctk.CTkLabel(self, justify="left", text_color=MUTED,
                     text="While you hold this key, the chosen layer's remaps are active.\n"
                          "Keys that aren't set in that layer behave like the base layer."
                     ).pack(anchor="w", padx=22, pady=(0, 10))
        self.seg = ctk.CTkSegmentedButton(self, values=["Layer 1", "Layer 2", "Layer 3"], fg_color=CARD,
                                          selected_color=ACCENT, selected_hover_color="#6a4be8",
                                          unselected_color=KEY, unselected_hover_color=KEY_HOVER)
        self.seg.set(f"Layer {int(ex.get('layer', 1))}")
        self.seg.pack(anchor="w", padx=22, pady=4)
        card = ctk.CTkFrame(self, fg_color=CARD, corner_radius=12)
        card.pack(fill="x", padx=20, pady=10)
        ctk.CTkLabel(card, text="When tapped on its own (optional)", font=ctk.CTkFont("Segoe UI", 13, "bold")
                     ).pack(anchor="w", padx=14, pady=(10, 0))
        self.lbl = ctk.CTkLabel(card, text="", text_color=ACCENT2)
        self.lbl.pack(anchor="w", padx=14)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(anchor="w", padx=10, pady=(4, 10))
        ctk.CTkButton(row, text="Press a key\u2026", width=120, fg_color=ACCENT, hover_color="#6a4be8",
                      command=self.capture).pack(side="left", padx=4)
        self.menu = ctk.CTkOptionMenu(row, values=[SPECIAL_PLACEHOLDER] + list(SPECIAL), width=190,
                                      fg_color=KEY, button_color=KEY_HOVER, button_hover_color=ACCENT,
                                      command=self.pick_special)
        self.menu.pack(side="left", padx=4)
        ctk.CTkButton(row, text="Nothing", width=80, fg_color=KEY, hover_color=KEY_HOVER,
                      command=lambda: self.set_target("tap", None)).pack(side="left", padx=4)
        ctk.CTkLabel(self, text="Tap = quick press and release without pressing any other key.",
                     text_color=MUTED, font=ctk.CTkFont("Segoe UI", 11)).pack(anchor="w", padx=22)
        self.status = ctk.CTkLabel(self, text="", text_color=ACCENT2)
        self.status.pack(anchor="w", padx=22, pady=(8, 0))
        brow = ctk.CTkFrame(self, fg_color="transparent")
        brow.pack(side="bottom", fill="x", padx=20, pady=16)
        ctk.CTkButton(brow, text="Save", fg_color=ACCENT, hover_color="#6a4be8",
                      command=self.save).pack(side="right", padx=4)
        ctk.CTkButton(brow, text="Cancel", fg_color=KEY, hover_color=KEY_HOVER,
                      command=self.close).pack(side="right", padx=4)
        self.refresh()

    def refresh(self):
        t = self.t["tap"]
        self.lbl.configure(text=t["name"] if t else "Nothing")

    def capture(self):
        self.app.begin_capture("th_tap")
        self.status.configure(text="Press the key now\u2026", text_color=ACCENT2)

    def pick_special(self, choice):
        self.menu.set(SPECIAL_PLACEHOLDER)
        if choice != SPECIAL_PLACEHOLDER:
            vk, ext = SPECIAL[choice]
            self.set_target("tap", {"sc": 0, "ext": ext, "vk": vk, "name": choice})

    def set_target(self, which, tgt):
        self.t["tap"] = tgt
        self.status.configure(text="")
        self.refresh()

    def save(self):
        lid = int(self.seg.get().split()[1])
        tap = self.t["tap"]
        name = f"Layer {lid}" + (f" / Tap {tap['name']}" if tap else "")
        self.app.set_map(self.src, {"type": "layer", "layer": lid, "tap": tap, "term": 200, "name": name})
        self.app.toast(f"{name_of(self.src)} is now a layer key for Layer {lid}.")
        self.close()


MACRO_HELP = (
    "Commands, one per line:\n"
    "  key ctrl+shift+t     press a key or a combination\n"
    "  type Hello world     type text\n"
    "  wait 250             pause (milliseconds)\n"
    "  click left           mouse click: left / right / middle\n"
    "  # note               comment"
)


class MacroDialog(_Dialog):
    def __init__(self, app, src, existing):
        super().__init__(app, "Macro", "600x610")
        self.src = src
        ex = existing if isinstance(existing, dict) and existing.get("type") == "macro" else {}
        ctk.CTkLabel(self, text=f"Macro  \u2022  {name_of(src)}",
                     font=ctk.CTkFont("Segoe UI", 18, "bold")).pack(anchor="w", padx=22, pady=(18, 2))
        ctk.CTkLabel(self, text="Runs when you press this key.", text_color=MUTED
                     ).pack(anchor="w", padx=22, pady=(0, 8))
        self.box = ctk.CTkTextbox(self, height=210, fg_color=CARD, corner_radius=10,
                                  font=ctk.CTkFont("Consolas", 13))
        self.box.pack(fill="x", padx=20)
        self.box.insert("1.0", ex.get("script", ""))
        self.events, self.recording = [], False
        rrow = ctk.CTkFrame(self, fg_color="transparent")
        rrow.pack(anchor="w", padx=18, pady=(8, 0))
        self.rec_btn = ctk.CTkButton(rrow, text="\u25cf Record keys", width=130, fg_color="#3a2230",
                                     hover_color=DANGER, command=self.start_record)
        self.rec_btn.pack(side="left", padx=4)
        self.pause_chk = ctk.CTkCheckBox(rrow, text="Include pauses", fg_color=ACCENT)
        self.pause_chk.select()
        self.pause_chk.pack(side="left", padx=12)
        ctk.CTkLabel(self, text=MACRO_HELP, justify="left", text_color=MUTED,
                     font=ctk.CTkFont("Consolas", 12)).pack(anchor="w", padx=22, pady=10)
        self.rep = ctk.CTkCheckBox(self, text="Repeat while the key is held", fg_color=ACCENT)
        if ex.get("repeat"):
            self.rep.select()
        self.rep.pack(anchor="w", padx=22)
        self.status = ctk.CTkLabel(self, text="", text_color=DANGER, justify="left", wraplength=540)
        self.status.pack(anchor="w", padx=22, pady=(8, 0))
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(side="bottom", fill="x", padx=20, pady=16)
        ctk.CTkButton(row, text="Save", fg_color=ACCENT, hover_color="#6a4be8",
                      command=self.save).pack(side="right", padx=4)
        ctk.CTkButton(row, text="Cancel", fg_color=KEY, hover_color=KEY_HOVER,
                      command=self.close).pack(side="right", padx=4)

    def start_record(self):
        self.events, self.recording = [], True
        self.app.hook.record = True
        self.rec_btn.configure(text="\u25a0 Stop", fg_color=DANGER, command=self.stop_record)
        self.status.configure(text="Recording\u2026 type your keys (they are NOT sent to other apps). "
                                   "Click Stop when done.", text_color=ACCENT2)

    def on_record(self, ev):
        if self.recording and len(self.events) < 2000:
            self.events.append((ev[1], ev[3], ev[4]))

    def stop_record(self):
        self.app.hook.record = False
        self.recording = False
        self.rec_btn.configure(text="\u25cf Record keys", fg_color="#3a2230", command=self.start_record)
        script, skipped = events_to_script(self.events, bool(self.pause_chk.get()))
        if not script:
            self.status.configure(text="Nothing recorded.", text_color=DANGER)
            return
        cur = self.box.get("1.0", "end").strip()
        self.box.delete("1.0", "end")
        self.box.insert("1.0", (cur + "\n" if cur else "") + script)
        note = f"  ({skipped} unrecognised key press(es) skipped.)" if skipped else ""
        self.status.configure(text="Recorded. Review the script below, then Save." + note, text_color=ACCENT2)

    def save(self):
        script = self.box.get("1.0", "end").strip()
        steps, errs = parse_macro(script)
        if errs:
            self.status.configure(text="\n".join(errs[:4]))
            return
        self.app.set_map(self.src, {"type": "macro", "script": script, "repeat": bool(self.rep.get()),
                                    "name": f"Macro ({len(steps)} steps)"})
        self.app.toast(f"{name_of(self.src)}: macro saved.")
        self.close()


class App(ctk.CTk):
    def __init__(self, start_min=False):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.title(APP)
        self.geometry("1260x870")
        self.minsize(1120, 800)
        self.configure(fg_color=BG)

        self.hook = KeyHook()
        self.hook.start()
        self.hook.ready.wait(2)
        self.ui_q = queue.Queue()
        self.cfg = load_cfg()
        self.maps = {}
        self.layers = {1: {}, 2: {}, 3: {}}
        self.cur_layer = 0
        self.sel = None
        self.cap_mode = None
        self.dialog = None
        self.rects = {}
        self.tray = None
        try:
            self.scale = float(ctk.ScalingTracker.get_window_scaling(self))
        except Exception:
            self.scale = 1.0
        self.U = int(37 * self.scale)

        self._build_shell()
        self._build_remap_page()
        self._build_keyboard_page()
        self._build_settings_page()
        self._build_tutorial_page()
        first_run = not self.cfg.get("seen_tutorial")
        self.show_page("help" if first_run else "remap")
        if first_run:
            self.cfg["seen_tutorial"] = True
            save_cfg(self.cfg)

        if not list_profiles():
            write_profile(os.path.join(PROF_DIR, "Default.json"), {})
        if self.cfg["active"] not in list_profiles():
            self.cfg["active"] = list_profiles()[0]
        self.load_active()
        self.hook.enabled = bool(self.cfg.get("enabled", True))
        self.sync_enabled_ui()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.tray = self._make_tray()
        self.after(25, self._poll)
        if start_min:
            self.after(200, self.withdraw if self.tray else self.iconify)

    # ---- shell -------------------------------------------------------------
    def _build_shell(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        side = ctk.CTkFrame(self, width=210, fg_color=SIDE, corner_radius=0)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        ctk.CTkLabel(side, text="\u2328  KeyForge", font=ctk.CTkFont("Segoe UI", 22, "bold"),
                     text_color=TEXT).pack(anchor="w", padx=22, pady=(26, 22))
        self.nav = {}
        for key, label in (("remap", "Remap keys"), ("keyboard", "My keyboard"),
                           ("settings", "Profiles & settings"), ("help", "Tutorial")):
            b = ctk.CTkButton(side, text=label, anchor="w", height=40, corner_radius=10,
                              fg_color="transparent", hover_color=CARD, text_color=TEXT,
                              font=ctk.CTkFont("Segoe UI", 14),
                              command=lambda k=key: self.show_page(k))
            b.pack(fill="x", padx=14, pady=3)
            self.nav[key] = b

        pill = ctk.CTkFrame(side, fg_color=CARD, corner_radius=14)
        pill.pack(side="bottom", fill="x", padx=14, pady=18)
        self.pill_lbl = ctk.CTkLabel(pill, text="", font=ctk.CTkFont("Segoe UI", 13, "bold"))
        self.pill_lbl.pack(anchor="w", padx=16, pady=(14, 4))
        self.master_sw = ctk.CTkSwitch(pill, text="Remapping", progress_color=ACCENT,
                                       command=self.on_master_toggle)
        self.master_sw.pack(anchor="w", padx=16, pady=(0, 6))
        ctk.CTkLabel(pill, text="Panic: Ctrl+Alt+Shift+F12", text_color=MUTED,
                     font=ctk.CTkFont("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(0, 12))

        self.content = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)
        self.pages = {}
        for k in ("remap", "keyboard", "settings", "help"):
            f = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
            f.grid(row=0, column=0, sticky="nsew", padx=22, pady=18)
            self.pages[k] = f

    def show_page(self, key):
        self.pages[key].tkraise()
        for k, b in self.nav.items():
            b.configure(fg_color=ACCENT if k == key else "transparent")
        if key == "keyboard":
            self.refresh_keyboards()

    def toast(self, msg, color=ACCENT2):
        self.toast_lbl.configure(text=msg, text_color=color)
        if getattr(self, "_toast_job", None):
            self.after_cancel(self._toast_job)
        self._toast_job = self.after(3500, lambda: self.toast_lbl.configure(text=""))

    # ---- remap page --------------------------------------------------------
    def _build_remap_page(self):
        pg = self.pages["remap"]
        pg.grid_columnconfigure(0, weight=1)
        pg.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(pg, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(head, text="Profile", text_color=MUTED).pack(side="left")
        self.prof_menu = ctk.CTkOptionMenu(head, values=["Default"], width=170, fg_color=CARD,
                                           button_color=KEY, button_hover_color=KEY_HOVER,
                                           command=self.switch_profile)
        self.prof_menu.pack(side="left", padx=10)
        for txt, cmd, col in (("\uff0b", self.new_profile, KEY), ("Delete", self.delete_profile, KEY)):
            ctk.CTkButton(head, text=txt, width=40 if txt == "\uff0b" else 70, fg_color=col,
                          hover_color=KEY_HOVER, command=cmd).pack(side="left", padx=3)
        self.layer_seg = ctk.CTkSegmentedButton(
            head, values=["Base", "Layer 1", "Layer 2", "Layer 3"], command=self.on_layer_change,
            fg_color=CARD, selected_color=ACCENT, selected_hover_color="#6a4be8",
            unselected_color=KEY, unselected_hover_color=KEY_HOVER)
        self.layer_seg.set("Base")
        self.layer_seg.pack(side="left", padx=18)
        ctk.CTkButton(head, text="Detect key by pressing it", fg_color=ACCENT, hover_color="#6a4be8",
                      command=lambda: self.start_capture("select")).pack(side="right")

        kbcard = ctk.CTkFrame(pg, fg_color=CARD, corner_radius=16)
        kbcard.grid(row=1, column=0, sticky="ew", pady=14)
        w = int(KB_UNITS_W * self.U + 28)
        h = int(KB_UNITS_H * self.U + 22)
        self.canvas = tk.Canvas(kbcard, width=w, height=h, bg=CARD, highlightthickness=0)
        self.canvas.pack(padx=14, pady=12)

        bottom = ctk.CTkFrame(pg, fg_color="transparent")
        bottom.grid(row=2, column=0, sticky="nsew")
        bottom.grid_columnconfigure(0, weight=3, uniform="b")
        bottom.grid_columnconfigure(1, weight=2, uniform="b")
        bottom.grid_rowconfigure(0, weight=1)

        panel = ctk.CTkFrame(bottom, fg_color=CARD, corner_radius=16)
        panel.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.lbl_from = ctk.CTkLabel(panel, text="No key selected", text_color=TEXT,
                                     font=ctk.CTkFont("Segoe UI", 22, "bold"))
        self.lbl_from.pack(anchor="w", padx=20, pady=(16, 0))
        self.lbl_to = ctk.CTkLabel(panel, text="Click a key above, or use \u201cDetect key\u201d.",
                                   text_color=MUTED, font=ctk.CTkFont("Segoe UI", 13))
        self.lbl_to.pack(anchor="w", padx=20, pady=(2, 10))

        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(anchor="w", padx=16, pady=4)
        self.btn_assign = ctk.CTkButton(row, text="Remap: press new key", fg_color=ACCENT,
                                        hover_color="#6a4be8", command=lambda: self.start_capture("assign"))
        self.btn_assign.pack(side="left", padx=4)
        ctk.CTkButton(row, text="Swap with\u2026", fg_color=KEY, hover_color=KEY_HOVER,
                      command=lambda: self.start_capture("swap")).pack(side="left", padx=4)
        row2 = ctk.CTkFrame(panel, fg_color="transparent")
        row2.pack(anchor="w", padx=16, pady=4)
        self.media_menu = ctk.CTkOptionMenu(row2, values=[SPECIAL_PLACEHOLDER] + list(SPECIAL), width=200,
                                            fg_color=KEY, button_color=KEY_HOVER,
                                            button_hover_color=ACCENT, command=self.on_special)
        self.media_menu.pack(side="left", padx=4)
        ctk.CTkButton(row2, text="Disable key", fg_color="#3a2230", hover_color=DANGER,
                      command=self.disable_selected).pack(side="left", padx=4)
        ctk.CTkButton(row2, text="Reset key", fg_color=KEY, hover_color=KEY_HOVER,
                      command=self.reset_selected).pack(side="left", padx=4)
        row3 = ctk.CTkFrame(panel, fg_color="transparent")
        row3.pack(anchor="w", padx=16, pady=4)
        ctk.CTkButton(row3, text="Tap / Hold\u2026", width=130, fg_color=KEY, hover_color=ACCENT,
                      command=lambda: self.open_dialog(TapHoldDialog)).pack(side="left", padx=4)
        ctk.CTkButton(row3, text="Macro\u2026", width=130, fg_color=KEY, hover_color=ACCENT,
                      command=lambda: self.open_dialog(MacroDialog)).pack(side="left", padx=4)
        ctk.CTkButton(row3, text="Layer key\u2026", width=130, fg_color=KEY, hover_color=ACCENT,
                      command=lambda: self.open_dialog(LayerDialog)).pack(side="left", padx=4)

        self.cap_frame = ctk.CTkFrame(panel, fg_color="#241d4d", corner_radius=10)
        self.cap_lbl = ctk.CTkLabel(self.cap_frame, text="", text_color=TEXT)
        self.cap_lbl.pack(side="left", padx=14, pady=8)
        ctk.CTkButton(self.cap_frame, text="Cancel", width=70, fg_color=KEY, hover_color=KEY_HOVER,
                      command=self.cancel_capture).pack(side="right", padx=10)
        self.cap_frame.pack(anchor="w", fill="x", padx=20, pady=(10, 0))
        self.cap_frame.pack_forget()
        self.toast_lbl = ctk.CTkLabel(panel, text="", font=ctk.CTkFont("Segoe UI", 12), text_color=ACCENT2,
                                      justify="left", wraplength=520)
        self.toast_lbl.pack(anchor="w", padx=20, pady=(8, 10))

        right = ctk.CTkFrame(bottom, fg_color=CARD, corner_radius=16)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        ctk.CTkLabel(right, text="Active remaps", font=ctk.CTkFont("Segoe UI", 15, "bold")
                     ).pack(anchor="w", padx=18, pady=(14, 2))
        self.list_frame = ctk.CTkScrollableFrame(right, fg_color="transparent")
        self.list_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    # ---- keyboard drawing --------------------------------------------------
    def key_style(self, k):
        layer = self.cur_layer > 0
        fill = "#164a55" if layer else MAPPED
        line = ACCENT2 if layer else ACCENT
        if k == self.sel:
            return (KEY_HOVER if k not in self.cur else fill), ACCENT2, 2
        if k in self.cur:
            gone = self.cur[k] is None
            return (DISABLED if gone else fill), (DANGER if gone else line), 1
        return KEY, KEY_LINE, 1

    def draw_keyboard(self):
        c = self.canvas
        c.delete("all")
        self.rects = {}
        U, pad, g = self.U, 14, 3
        for (label, sc, ext, x, y, w, h, _n) in LAYOUT:
            k = (sc, ext)
            x0, y0 = pad + x * U + g / 2, 8 + y * U + g / 2
            x1, y1 = pad + (x + w) * U - g / 2, 8 + (y + h) * U - g / 2
            fill, line, lw = self.key_style(k)
            tag = f"k{sc}_{ext}_{x}_{y}"
            rid = rrect(c, x0, y0, x1, y1, 7, fill=fill, outline=line, width=lw, tags=(tag,))
            self.rects.setdefault(k, []).append(rid)
            mapped = k in self.cur
            cy = (y0 + y1) / 2
            c.create_text((x0 + x1) / 2, cy - (7 if mapped else 0), text=label, fill=TEXT,
                          font=("Segoe UI", 9 if len(label) > 4 else 10, "bold"), tags=(tag,))
            if mapped:
                tgt = self.cur[k]
                small = short_label(tgt)
                c.create_text((x0 + x1) / 2, cy + 9, text=small,
                              fill=DANGER if tgt is None else ACCENT2, font=("Segoe UI", 7), tags=(tag,))
            c.tag_bind(tag, "<Button-1>", lambda e, k=k: self.select(k))
            c.tag_bind(tag, "<Enter>", lambda e, k=k: self._hover(k, True))
            c.tag_bind(tag, "<Leave>", lambda e, k=k: self._hover(k, False))

    def _hover(self, k, on):
        if k == self.sel or k in self.cur:
            return
        for rid in self.rects.get(k, []):
            self.canvas.itemconfigure(rid, fill=KEY_HOVER if on else KEY)

    # ---- selection / mapping ----------------------------------------------
    def select(self, k):
        self.sel = k
        self.refresh_all()

    def refresh_all(self):
        self.draw_keyboard()
        self.update_panel()
        self.rebuild_list()

    def update_panel(self):
        if not self.sel:
            self.lbl_from.configure(text="No key selected")
            self.lbl_to.configure(
                text=("Click a key above, or use \u201cDetect key\u201d." if not self.cur_layer else
                      f"Editing Layer {self.cur_layer}. Click a key to set what it does while the layer is active."),
                text_color=MUTED)
            return
        self.lbl_from.configure(text=name_of(self.sel))
        if self.sel not in self.cur:
            self.lbl_to.configure(text=("Not remapped. Works normally." if not self.cur_layer else
                                        "Not set here. Acts like the base layer."), text_color=MUTED)
        elif self.cur[self.sel] is None:
            self.lbl_to.configure(text="Disabled. This key does nothing.", text_color=DANGER)
        else:
            self.lbl_to.configure(text=describe(self.cur[self.sel]), text_color=ACCENT2)

    def rebuild_list(self):
        for w in self.list_frame.winfo_children():
            w.destroy()
        if not self.cur:
            ctk.CTkLabel(self.list_frame, text="Nothing remapped yet.", text_color=MUTED).pack(pady=12)
            return
        for k in sorted(self.cur, key=lambda z: name_of(z).lower()):
            tgt = self.cur[k]
            r = ctk.CTkFrame(self.list_frame, fg_color=KEY, corner_radius=8)
            r.pack(fill="x", pady=3, padx=2)
            txt = f"{name_of(k)}  \u2192  {'(disabled)' if tgt is None else tgt['name']}"
            ctk.CTkButton(r, text=txt, anchor="w", fg_color="transparent", hover_color=KEY_HOVER,
                          text_color=TEXT, command=lambda k=k: self.select(k)).pack(side="left", fill="x",
                                                                                  expand=True)
            ctk.CTkButton(r, text="\u2715", width=30, fg_color="transparent", hover_color=DANGER,
                          command=lambda k=k: self.remove_map(k)).pack(side="right", padx=4)

    @property
    def cur(self):
        """The mapping dict for the layer currently being edited."""
        return self.maps if self.cur_layer == 0 else self.layers[self.cur_layer]

    def push_to_hook(self):
        self.hook.map = compile_all(self.maps)
        self.hook.layer_maps = {i: compile_all(m) for i, m in self.layers.items()}

    def on_layer_change(self, value):
        self.cur_layer = 0 if value == "Base" else int(value.split()[1])
        self.refresh_all()
        self.toast("Editing the base layer." if not self.cur_layer else
                   f"Layer {self.cur_layer}: these keys change only while its layer key is held.")

    def commit(self):
        self.push_to_hook()
        write_profile(os.path.join(PROF_DIR, self.cfg["active"] + ".json"), self.maps, self.layers)
        self.refresh_all()

    def set_map(self, src, tgt):
        if (tgt is not None and tgt.get("type", "key") == "key"
                and (tgt["sc"], tgt["ext"]) == src and not tgt.get("vk")):
            self.cur.pop(src, None)
        else:
            self.cur[src] = tgt
        self.commit()

    def need_sel(self):
        if not self.sel:
            self.toast("Select a key first.", DANGER)
            return False
        return True

    def key_target(self, key):
        return {"sc": key[0], "ext": key[1], "name": name_of(key)}

    def on_special(self, choice):
        self.media_menu.set(SPECIAL_PLACEHOLDER)
        if choice == SPECIAL_PLACEHOLDER or not self.need_sel():
            return
        vk, ext = SPECIAL[choice]
        self.set_map(self.sel, {"sc": 0, "ext": ext, "vk": vk, "name": choice})
        self.toast(f"{name_of(self.sel)} \u2192 {choice}")

    def disable_selected(self):
        if self.need_sel():
            self.set_map(self.sel, None)
            self.toast(f"{name_of(self.sel)} disabled.")

    def reset_selected(self):
        if self.need_sel():
            self.remove_map(self.sel)

    def remove_map(self, k):
        self.cur.pop(k, None)
        self.commit()

    # ---- capture -----------------------------------------------------------
    def begin_capture(self, mode):
        self.cap_mode = mode
        self.hook.capture = True

    def start_capture(self, mode):
        if mode != "select" and not self.need_sel():
            return
        self.begin_capture(mode)
        self.cap_lbl.configure(text={"select": "Press the physical key you want to select\u2026",
                                     "assign": f"Press the key that {name_of(self.sel) if self.sel else ''} should become\u2026",
                                     "swap": "Press the key to swap with\u2026"}[mode])
        self.cap_frame.pack(anchor="w", fill="x", padx=20, pady=(10, 0), before=self.toast_lbl)

    def cancel_capture(self):
        self.hook.capture = False
        self.cap_mode = None
        self.cap_frame.pack_forget()

    def open_dialog(self, cls):
        if not self.need_sel():
            return
        if cls is LayerDialog and self.cur_layer != 0:
            return self.toast("Layer keys can only be set on the Base layer.", DANGER)
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.destroy()
        self.dialog = cls(self, self.sel, self.cur.get(self.sel))

    def _on_captured(self, key):
        mode = self.cap_mode
        self.cancel_capture()
        if mode in ("th_tap", "th_hold"):
            if self.dialog is not None and self.dialog.winfo_exists():
                self.dialog.set_target(mode[3:], self.key_target(key))
            return
        if mode == "select":
            self.select(key)
        elif mode == "assign" and self.sel:
            self.set_map(self.sel, self.key_target(key))
            self.toast(f"{name_of(self.sel)} \u2192 {name_of(key)}")
        elif mode == "swap" and self.sel:
            a, b = self.sel, key
            if a != b:
                self.cur[a] = self.key_target(b)
                self.cur[b] = self.key_target(a)
                self.commit()
                self.toast(f"Swapped {name_of(a)} \u2194 {name_of(b)}")

    # ---- profiles ----------------------------------------------------------
    def load_active(self):
        name = self.cfg["active"]
        try:
            self.maps, self.layers = read_profile(os.path.join(PROF_DIR, name + ".json"))
        except Exception:
            self.maps, self.layers = {}, {1: {}, 2: {}, 3: {}}
        self.cur_layer = 0
        self.layer_seg.set("Base")
        self.prof_menu.configure(values=list_profiles())
        self.prof_menu.set(name)
        self.sel = None
        self.push_to_hook()
        save_cfg(self.cfg)
        self.refresh_all()
        bad = (len(self.maps) - len(self.hook.map)
               + sum(len(self.layers[i]) - len(self.hook.layer_maps[i]) for i in self.layers))
        if bad:
            self.toast(f"{bad} invalid entr{'y' if bad == 1 else 'ies'} in this profile ignored.", DANGER)

    def switch_profile(self, name):
        self.cfg["active"] = name
        self.load_active()

    def new_profile(self):
        name = clean_name(ctk.CTkInputDialog(text="Name for the new profile:", title="New profile").get_input())
        if not name:
            return
        if name in list_profiles():
            return self.toast("That profile already exists.", DANGER)
        write_profile(os.path.join(PROF_DIR, name + ".json"), {})
        self.switch_profile(name)

    def delete_profile(self):
        ps = list_profiles()
        if len(ps) <= 1:
            return self.toast("You need at least one profile.", DANGER)
        if messagebox.askyesno(APP, f"Delete profile \u201c{self.cfg['active']}\u201d?"):
            os.remove(os.path.join(PROF_DIR, self.cfg["active"] + ".json"))
            self.switch_profile(list_profiles()[0])

    def import_profile(self):
        p = filedialog.askopenfilename(filetypes=[("KeyForge profile", "*.json")])
        if not p:
            return
        try:
            imported, imp_layers = read_profile(p)
            imported = list(imported.values()) + [v for m in imp_layers.values() for v in m.values()]
        except Exception:
            return messagebox.showerror(APP, "That file isn't a valid KeyForge profile.")
        if any(isinstance(v, dict) and v.get("type") == "macro" for v in imported):
            if not messagebox.askyesno(APP, "This profile contains macros, which can type keystrokes and "
                                            "click the mouse.\n\nOnly import profiles from sources you "
                                            "trust. Import anyway?"):
                return
        name = clean_name(os.path.splitext(os.path.basename(p))[0]) or "Imported"
        while name in list_profiles():
            name += "_2"
        with open(p, "r", encoding="utf-8") as s, open(os.path.join(PROF_DIR, name + ".json"), "w",
                                                       encoding="utf-8") as d:
            d.write(s.read())
        self.switch_profile(name)

    def export_profile(self):
        p = filedialog.asksaveasfilename(defaultextension=".json", initialfile=self.cfg["active"] + ".json",
                                         filetypes=[("KeyForge profile", "*.json")])
        if p:
            write_profile(p, self.maps, self.layers)
            self.toast("Profile exported.")

    # ---- keyboard page -----------------------------------------------------
    def _build_keyboard_page(self):
        pg = self.pages["keyboard"]
        pg.grid_columnconfigure(0, weight=1)
        pg.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(pg, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(head, text="Detected keyboards", font=ctk.CTkFont("Segoe UI", 20, "bold")).pack(side="left")
        ctk.CTkButton(head, text="Refresh", width=80, fg_color=KEY, hover_color=KEY_HOVER,
                      command=self.refresh_keyboards).pack(side="right")
        self.kb_list = ctk.CTkScrollableFrame(pg, fg_color="transparent")
        self.kb_list.grid(row=1, column=0, sticky="nsew", pady=10)

        insp = ctk.CTkFrame(pg, fg_color=CARD, corner_radius=16)
        insp.grid(row=2, column=0, sticky="ew")
        top = ctk.CTkFrame(insp, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(14, 0))
        ctk.CTkLabel(top, text="Key inspector", font=ctk.CTkFont("Segoe UI", 15, "bold")).pack(side="left")
        self.insp_sw = ctk.CTkSwitch(top, text="On", progress_color=ACCENT, command=self.on_inspect)
        self.insp_sw.pack(side="right")
        self.insp_main = ctk.CTkLabel(insp, text="Turn on, then press any key to see its scan code.",
                                      font=ctk.CTkFont("Segoe UI", 18, "bold"), text_color=ACCENT2)
        self.insp_main.pack(anchor="w", padx=18, pady=(8, 0))
        self.insp_sub = ctk.CTkLabel(insp, text="", text_color=MUTED, justify="left")
        self.insp_sub.pack(anchor="w", padx=18, pady=(2, 14))

    def refresh_keyboards(self):
        for w in self.kb_list.winfo_children():
            w.destroy()
        lang, klid = layout_info()
        t = user32.GetKeyboardType(0)
        info = ctk.CTkFrame(self.kb_list, fg_color=CARD, corner_radius=14)
        info.pack(fill="x", pady=5)
        ctk.CTkLabel(info, text="Active input layout", font=ctk.CTkFont("Segoe UI", 14, "bold")
                     ).pack(anchor="w", padx=18, pady=(12, 0))
        ctk.CTkLabel(info, text=f"{lang}   \u2022   layout ID {klid}   \u2022   keyboard class {t}",
                     text_color=MUTED).pack(anchor="w", padx=18, pady=(0, 12))
        try:
            devs = detect_keyboards()
        except Exception as e:
            devs = []
            ctk.CTkLabel(self.kb_list, text=f"Detection failed: {e}", text_color=DANGER).pack()
        for d in devs:
            card = ctk.CTkFrame(self.kb_list, fg_color=CARD, corner_radius=14)
            card.pack(fill="x", pady=5)
            ctk.CTkLabel(card, text=d["product"], font=ctk.CTkFont("Segoe UI", 17, "bold")
                         ).pack(anchor="w", padx=18, pady=(14, 0))
            ids = f"{d['vid']:04X}:{d['pid']:04X}" if d["vid"] is not None else "n/a"
            rows = [("Manufacturer", d["maker"]), ("Connection", d["conn"]), ("Vendor : Product ID", ids),
                    ("Reported type", d["type"]),
                    ("Function keys / total keys", f"{d['fkeys']} / {d['keys']}  (as reported by the driver)"),
                    ("HID interfaces", str(d["ifaces"]))]
            for a, b in rows:
                r = ctk.CTkFrame(card, fg_color="transparent")
                r.pack(fill="x", padx=18)
                ctk.CTkLabel(r, text=a, text_color=MUTED, width=200, anchor="w").pack(side="left")
                ctk.CTkLabel(r, text=b, text_color=TEXT, anchor="w").pack(side="left")
            ctk.CTkLabel(card, text="").pack(pady=3)
        if not devs:
            ctk.CTkLabel(self.kb_list, text="No keyboards reported by Windows.", text_color=MUTED).pack(pady=20)

    def on_inspect(self):
        self.hook.monitor = bool(self.insp_sw.get())

    # ---- settings page -----------------------------------------------------
    def _build_tutorial_page(self):
        pg = self.pages["help"]
        pg.grid_columnconfigure(0, weight=1)
        pg.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(pg, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(head, text="Tutorial", font=ctk.CTkFont("Segoe UI", 20, "bold")).pack(side="left")
        ctk.CTkButton(head, text="Start remapping", fg_color=ACCENT, hover_color="#6a4be8",
                      command=lambda: self.show_page("remap")).pack(side="right")
        body = ctk.CTkScrollableFrame(pg, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", pady=10)
        for title, text, example, note in TUTORIAL:
            card = ctk.CTkFrame(body, fg_color=CARD, corner_radius=14)
            card.pack(fill="x", pady=6, padx=2)
            ctk.CTkLabel(card, text=title, font=ctk.CTkFont("Segoe UI", 16, "bold"), text_color=TEXT
                         ).pack(anchor="w", padx=18, pady=(14, 4))
            ctk.CTkLabel(card, text=text, justify="left", anchor="w", wraplength=780, text_color="#c4c8dc",
                         font=ctk.CTkFont("Segoe UI", 13)).pack(anchor="w", padx=18, pady=(0, 6))
            if example:
                box = ctk.CTkFrame(card, fg_color=BG, corner_radius=8)
                box.pack(anchor="w", padx=18, pady=(2, 8))
                ctk.CTkLabel(box, text=example, justify="left", anchor="w", text_color=ACCENT2,
                             font=ctk.CTkFont("Consolas", 12)).pack(padx=14, pady=10)
            if note:
                ctk.CTkLabel(card, text=note, justify="left", anchor="w", wraplength=780, text_color=MUTED,
                             font=ctk.CTkFont("Segoe UI", 12)).pack(anchor="w", padx=18, pady=(0, 6))
            ctk.CTkLabel(card, text="").pack(pady=2)

    def _build_settings_page(self):
        pg = self.pages["settings"]
        ctk.CTkLabel(pg, text="Profiles & settings", font=ctk.CTkFont("Segoe UI", 20, "bold")
                     ).pack(anchor="w", pady=(0, 12))
        c1 = ctk.CTkFrame(pg, fg_color=CARD, corner_radius=14)
        c1.pack(fill="x", pady=6)
        ctk.CTkLabel(c1, text="Profiles", font=ctk.CTkFont("Segoe UI", 14, "bold")).pack(anchor="w", padx=18, pady=(14, 4))
        r = ctk.CTkFrame(c1, fg_color="transparent")
        r.pack(anchor="w", padx=14, pady=(0, 14))
        ctk.CTkButton(r, text="Import profile\u2026", fg_color=KEY, hover_color=KEY_HOVER,
                      command=self.import_profile).pack(side="left", padx=4)
        ctk.CTkButton(r, text="Export current\u2026", fg_color=KEY, hover_color=KEY_HOVER,
                      command=self.export_profile).pack(side="left", padx=4)

        c2 = ctk.CTkFrame(pg, fg_color=CARD, corner_radius=14)
        c2.pack(fill="x", pady=6)
        ctk.CTkLabel(c2, text="General", font=ctk.CTkFont("Segoe UI", 14, "bold")).pack(anchor="w", padx=18, pady=(14, 4))
        self.auto_sw = ctk.CTkSwitch(c2, text="Start KeyForge with Windows", progress_color=ACCENT,
                                     command=self.on_autostart)
        self.auto_sw.pack(anchor="w", padx=18, pady=6)
        if self.cfg.get("autostart"):
            self.auto_sw.select()
        adm = "Running as administrator" if is_admin() else "Not running as administrator"
        ctk.CTkLabel(c2, text=adm, text_color=ACCENT2 if is_admin() else MUTED).pack(anchor="w", padx=18)
        if not is_admin():
            ctk.CTkLabel(c2, text="Remaps won't reach windows that run as admin (Task Manager, some games,\n"
                                  "installers) unless KeyForge is elevated too.", text_color=MUTED,
                         justify="left").pack(anchor="w", padx=18, pady=(2, 4))
            ctk.CTkButton(c2, text="Restart as administrator", fg_color=KEY, hover_color=KEY_HOVER,
                          command=self.relaunch_admin).pack(anchor="w", padx=18, pady=(4, 14))

        c3 = ctk.CTkFrame(pg, fg_color=CARD, corner_radius=14)
        c3.pack(fill="x", pady=6)
        ctk.CTkLabel(c3, text="Good to know", font=ctk.CTkFont("Segoe UI", 14, "bold")).pack(anchor="w", padx=18, pady=(14, 4))
        ctk.CTkLabel(c3, justify="left", text_color=MUTED, text=(
            "\u2022 Remaps apply to every keyboard connected to this PC, and only while KeyForge is running.\n"
            "\u2022 Ctrl+Alt+Del and Win+L are handled by Windows itself and can't be remapped.\n"
            "\u2022 Remapped something badly? Press Ctrl+Alt+Shift+F12 to switch remapping off, or just close the app.\n"
            "\u2022 Keys with built-in firmware layers (Fn on laptops) usually can't be seen by Windows.\n"
            "\u2022 Some games with anti-cheat block or flag software that injects keys.\n"
            "\u2022 Macros run on a separate thread and stop immediately if you hit the panic hotkey.\n"
            "\u2022 Layer keys can only be placed on the Base layer; layers fall through to Base for unset keys."
        )).pack(anchor="w", padx=18, pady=(0, 14))

    def on_autostart(self):
        on = bool(self.auto_sw.get())
        try:
            set_autostart(on)
            self.cfg["autostart"] = on
            save_cfg(self.cfg)
        except Exception as e:
            messagebox.showerror(APP, f"Couldn't change startup setting:\n{e}")

    def relaunch_admin(self):
        if getattr(sys, "frozen", False):
            exe, params = sys.executable, ""
        else:
            exe, params = sys.executable, f'"{os.path.abspath(__file__)}"'
        if shell32.ShellExecuteW(None, "runas", exe, params, None, 1) > 32:
            self.quit_app()

    # ---- enable / disable --------------------------------------------------
    def on_master_toggle(self):
        self.hook.enabled = bool(self.master_sw.get())
        self.sync_enabled_ui()

    def sync_enabled_ui(self):
        on = self.hook.enabled
        self.cfg["enabled"] = on
        save_cfg(self.cfg)
        self.master_sw.select() if on else self.master_sw.deselect()
        self.pill_lbl.configure(text="\u25cf  Active" if on else "\u25cf  Paused",
                                text_color="#3ddc97" if on else DANGER)

    # ---- tray --------------------------------------------------------------
    def _make_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
        except Exception:
            return None
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((3, 14, 61, 50), 9, fill=(124, 92, 255, 255))
        for i in range(5):
            d.rectangle((10 + i * 10, 22, 16 + i * 10, 28), fill=(255, 255, 255, 230))
        d.rectangle((16, 36, 48, 42), fill=(255, 255, 255, 230))

        def toggle(icon, item):
            self.ui_q.put(lambda: (setattr(self.hook, "enabled", not self.hook.enabled), self.sync_enabled_ui()))

        menu = pystray.Menu(
            pystray.MenuItem("Open KeyForge", lambda i, it: self.ui_q.put(self.show_window), default=True),
            pystray.MenuItem("Remapping enabled", toggle, checked=lambda it: self.hook.enabled),
            pystray.MenuItem("Quit", lambda i, it: self.ui_q.put(self.quit_app)))
        icon = pystray.Icon(APP, img, APP, menu)
        icon.run_detached()
        return icon

    def show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def on_close(self):
        if self.tray:
            self.withdraw()
        else:
            self.quit_app()

    def quit_app(self):
        self.hook.stop()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.destroy()

    # ---- event pump --------------------------------------------------------
    def _poll(self):
        try:
            while True:
                ev = self.hook.events.get_nowait()
                if ev[0] == "cap" and self.cap_mode:
                    self._on_captured(ev[1])
                elif ev[0] == "rec":
                    if isinstance(self.dialog, MacroDialog) and self.dialog.winfo_exists():
                        self.dialog.on_record(ev)
                elif ev[0] == "mon":
                    _, key, vk, up = ev
                    self.insp_main.configure(text=f"{name_of(key)}   {'released' if up else 'pressed'}")
                    self.insp_sub.configure(
                        text=f"Scan code: 0x{key[0]:02X}    Extended: {'yes' if key[1] else 'no'}    "
                             f"Virtual-key: 0x{vk:02X}")
                elif ev[0] == "panic":
                    self.sync_enabled_ui()
                    self.toast("Remapping " + ("ON" if ev[1] else "PAUSED (panic hotkey)"),
                               ACCENT2 if ev[1] else DANGER)
        except queue.Empty:
            pass
        try:
            while True:
                self.ui_q.get_nowait()()
        except queue.Empty:
            pass
        self.after(25, self._poll)


def main():
    # single instance
    kernel32.CreateMutexW(None, False, "KeyForgeSingleInstanceMutex")
    if ctypes.get_last_error() == 183 or kernel32.GetLastError() == 183:
        messagebox.showinfo(APP, "KeyForge is already running (check the system tray).")
        return
    App(start_min="--minimized" in sys.argv).mainloop()


if __name__ == "__main__":
    main()