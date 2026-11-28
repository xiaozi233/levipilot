"""Reference check for the two Win32 touch-injection entry points on throw-away windows.

    py -3.11 window_inject_touch_input.py [--dpi pmv2|unaware]

Creates a small top-most popup of this process and, with ``--dpi pmv2`` (the default, physical
pixels), the same popup in a child process.  With one of them under the contact the script records:

* ``InitializeTouchInjection`` + ``InjectTouchInput`` for feedback modes ``0..3``: return value and
  ``GetLastError`` of a DOWN / UPDATE / UPDATE / UP sequence - own window, own window after a
  synthetic pointer device exists, the ``pointerId``/``frameId`` values, and the child-process
  window (where ``frameId != 0`` is rejected with ``ERROR_INVALID_PARAMETER``);
* ``CreateSyntheticPointerDevice`` + ``InjectSyntheticPointerInput``: what each popup receives for
  the same sequence, once with the injector idle and once while it pumps its own messages;
* where each entry point's contact lands, in the window's own coordinates, against the point that
  was injected (``--dpi unaware`` enlarges the popup so that both candidate spots are on it).

Before anything is injected the popup must be the top window at the contact (checked with
``WindowFromPoint``; the script stops otherwise), so nothing else on the desktop is touched.  No
game needed; the popups never take the foreground.
"""

from __future__ import annotations

import argparse
import ctypes
import subprocess
import sys
import time
from collections import Counter
from ctypes import wintypes as wt

PT_TOUCH = 2
FLAG_INRANGE = 0x00000002
FLAG_INCONTACT = 0x00000004
FLAG_DOWN = 0x00010000
FLAG_UPDATE = 0x00020000
FLAG_UP = 0x00040000
HELD = FLAG_INRANGE | FLAG_INCONTACT
WM_CLOSE = 0x0010
WM_QUIT = 0x0012
NAMES = {0x249: "ENTER", 0x246: "DOWN", 0x245: "UPDATE", 0x247: "UP", 0x24A: "LEAVE"}
OWN_RECT = {"pmv2": (60, 200, 240, 240), "unaware": (0, 0, 900, 700)}  # x, y, w, h
CHILD_RECT = (320, 200, 240, 240)  # pmv2 only; sits to the right of the small own popup
AWARENESS = ("unaware", "system", "per-monitor")


class POINTER_INFO(ctypes.Structure):
    # winuser.h tagPOINTER_INFO (x64); offsets are asserted below
    _fields_ = [
        ("pointerType", ctypes.c_uint32),  # 0
        ("pointerId", ctypes.c_uint32),  # 4
        ("frameId", ctypes.c_uint32),  # 8
        ("pointerFlags", ctypes.c_uint32),  # 12
        ("hSourceDevice", wt.HANDLE),  # 16
        ("hwndTarget", wt.HWND),  # 24
        ("ptPixelLocation", wt.POINT),  # 32
        ("ptPixelLocationRaw", wt.POINT),  # 40
        ("ptHimetricLocation", wt.POINT),  # 48
        ("ptHimetricLocationRaw", wt.POINT),  # 56
        ("time", ctypes.c_uint32),  # 64
        ("historyCount", ctypes.c_uint32),  # 68
        ("InputData", ctypes.c_int32),  # 72
        ("dwKeyStates", ctypes.c_uint32),  # 76
        ("PerformanceCount", ctypes.c_uint64),  # 80
        ("ButtonChangeType", ctypes.c_int32),  # 88
    ]


class POINTER_TOUCH_INFO(ctypes.Structure):
    _fields_ = [
        ("pointerInfo", POINTER_INFO),
        ("touchFlags", ctypes.c_uint32),
        ("touchMask", ctypes.c_uint32),
        ("rcContact", wt.RECT),
        ("rcContactRaw", wt.RECT),
        ("orientation", ctypes.c_uint32),
        ("pressure", ctypes.c_uint32),
    ]


class POINTER_PEN_INFO(ctypes.Structure):
    _fields_ = [
        ("pointerInfo", POINTER_INFO),
        ("penFlags", ctypes.c_uint32),
        ("penMask", ctypes.c_uint32),
        ("pressure", ctypes.c_uint32),
        ("rotation", ctypes.c_uint32),
        ("tiltX", ctypes.c_int32),
        ("tiltY", ctypes.c_int32),
    ]


class _POINTER_UNION(ctypes.Union):
    _fields_ = [
        ("pointerInfo", POINTER_INFO),
        ("touchInfo", POINTER_TOUCH_INFO),
        ("penInfo", POINTER_PEN_INFO),
    ]


class POINTER_TYPE_INFO(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _POINTER_UNION)]


class WNDCLASSEX(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("style", ctypes.c_uint),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("message", ctypes.c_uint),
        ("wParam", wt.WPARAM),
        ("lParam", wt.LPARAM),
        ("time", ctypes.c_uint),
        ("pt", wt.POINT),
    ]


assert ctypes.sizeof(POINTER_INFO) == 96
assert ctypes.sizeof(POINTER_TOUCH_INFO) == 144
assert ctypes.sizeof(POINTER_TYPE_INFO) == 152
assert POINTER_INFO.pointerFlags.offset == 12
assert POINTER_INFO.hwndTarget.offset == 24
assert POINTER_INFO.ptPixelLocation.offset == 32
assert POINTER_INFO.PerformanceCount.offset == 80

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext.restype = wt.BOOL
user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
user32.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.GetAwarenessFromDpiAwarenessContext.restype = ctypes.c_int
user32.InitializeTouchInjection.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
user32.InitializeTouchInjection.restype = ctypes.c_long
user32.InjectTouchInput.argtypes = [ctypes.c_uint32, ctypes.POINTER(POINTER_TOUCH_INFO)]
user32.InjectTouchInput.restype = ctypes.c_long  # BOOL-like
user32.CreateSyntheticPointerDevice.restype = wt.HANDLE
user32.CreateSyntheticPointerDevice.argtypes = [ctypes.c_uint, ctypes.c_ulong, ctypes.c_uint]
user32.InjectSyntheticPointerInput.restype = wt.BOOL
user32.InjectSyntheticPointerInput.argtypes = [
    wt.HANDLE,
    ctypes.POINTER(POINTER_TYPE_INFO),
    ctypes.c_uint32,
]
user32.WindowFromPoint.restype = wt.HWND
user32.WindowFromPoint.argtypes = [wt.POINT]
user32.SetWindowPos.argtypes = [
    wt.HWND,
    wt.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wt.UINT,
]
user32.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
user32.PeekMessageW.argtypes = [
    ctypes.c_void_p,
    wt.HWND,
    ctypes.c_uint,
    ctypes.c_uint,
    ctypes.c_uint,
]
user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM)
SEEN: list[tuple[int, int, int]] = []  # (message, x, y) in the receiving window's coordinates
_ANNOUNCE = False  # child mode echoes every pointer message on stdout


def _s16(value: int) -> int:
    return value - 0x10000 if value >= 0x8000 else value


@WNDPROC
def _proc(hwnd: int, msg: int, wp: int, lp: int) -> int:
    if msg in NAMES:
        x, y = _s16(lp & 0xFFFF), _s16((lp >> 16) & 0xFFFF)
        SEEN.append((msg, x, y))
        if _ANNOUNCE:
            print(f"{NAMES[msg]} {time.time():.3f} {x} {y}", flush=True)
    if msg == WM_CLOSE:  # explicit, so the child's exit does not depend on DefWindowProc
        user32.DestroyWindow(wt.HWND(hwnd))
        user32.PostQuitMessage(0)
        return 0
    return int(user32.DefWindowProcW(hwnd, msg, wp, lp))


def pump(seconds: float) -> bool:
    """Dispatch this thread's messages for ``seconds``; False once WM_QUIT showed up."""
    msg = MSG()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            if msg.message == WM_QUIT:
                return False
            user32.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.004)
    return True


def take() -> list[tuple[int, int, int]]:
    rows, SEEN[:] = SEEN[:], []
    return rows


def describe(rows: list[tuple[int, int, int]]) -> str:
    names = Counter(NAMES[m] for m, _, _ in rows)
    body = " ".join(f"{n}×{names[n]}" for n in NAMES.values() if names[n])
    down = next(((x, y) for m, x, y in rows if m == 0x246), None)
    return f"{len(rows)} messages [{body}]; DOWN at {down}"


def create_device() -> int:
    ctypes.set_last_error(0)
    dev = user32.CreateSyntheticPointerDevice(PT_TOUCH, 10, 3)  # TOUCH_FEEDBACK_NONE
    print(f"CreateSyntheticPointerDevice -> {dev:#x} (gle {ctypes.get_last_error()})")
    return int(dev or 0)


def init(mode: int) -> tuple[int, int]:
    ctypes.set_last_error(0)
    ret = user32.InitializeTouchInjection(10, mode)
    return ret, ctypes.get_last_error()


def legacy(x: int, y: int, flags: int, pointer_id: int = 0, frame_id: int = 0) -> tuple[int, int]:
    contact = POINTER_TOUCH_INFO()
    contact.pointerInfo.pointerType = PT_TOUCH
    contact.pointerInfo.pointerId = pointer_id
    contact.pointerInfo.frameId = frame_id
    contact.pointerInfo.pointerFlags = flags
    contact.pointerInfo.ptPixelLocation = wt.POINT(x, y)
    contact.touchMask = 0x0007
    contact.rcContact = wt.RECT(x - 2, y - 2, x + 2, y + 2)
    contact.orientation = 90
    contact.pressure = 512
    ctypes.set_last_error(0)
    ret = user32.InjectTouchInput(1, ctypes.byref(contact))
    return ret, ctypes.get_last_error()


def synthetic(dev: int, frame: int, x: int, y: int, flags: int) -> bool:
    info = POINTER_TYPE_INFO()
    info.type = PT_TOUCH
    info.pointerInfo.pointerType = PT_TOUCH
    info.pointerInfo.pointerId = 0
    info.pointerInfo.frameId = frame
    info.pointerInfo.pointerFlags = flags
    info.pointerInfo.ptPixelLocation = wt.POINT(x, y)
    info.touchMask = 0x0007
    info.rcContact = wt.RECT(x - 2, y - 2, x + 2, y + 2)
    info.orientation = 90
    info.pressure = 512
    return bool(user32.InjectSyntheticPointerInput(dev, ctypes.byref(info), 1))


def legacy_sequence(label: str, cx: int, cy: int, **fields: int) -> None:
    rows = [
        ("DOWN", legacy(cx, cy, FLAG_DOWN | HELD, **fields)),
        ("UPDATE", legacy(cx + 10, cy, FLAG_UPDATE | HELD, **fields)),
        ("UPDATE", legacy(cx + 20, cy, FLAG_UPDATE | HELD, **fields)),
        ("UP", legacy(cx + 20, cy, FLAG_UP, **fields)),
    ]
    print(f"{label}: " + "  ".join(f"{n}:{r:#x}/{g}" for n, (r, g) in rows))


def synthetic_sequence(dev: int, cx: int, cy: int, step: tuple[int, int] = (10, 0)) -> list[bool]:
    moves = (0, 1, 2, 2, 2)
    flags = (FLAG_DOWN | HELD, FLAG_UPDATE | HELD, FLAG_UPDATE | HELD, FLAG_UPDATE | HELD, FLAG_UP)
    return [
        synthetic(dev, frame, cx + k * step[0], cy + k * step[1], flag)
        for frame, (k, flag) in enumerate(zip(moves, flags, strict=True))
    ]


def set_dpi(mode: str) -> str:
    if mode == "pmv2":
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # physical pixels
    ctx = user32.GetThreadDpiAwarenessContext()
    return AWARENESS[user32.GetAwarenessFromDpiAwarenessContext(ctx)]


def require_on_top(hwnd: int, x: int, y: int) -> bool:
    """A background process's new top-most window is not always above the foreground one at once.

    Retry for up to two seconds and report, so that no contact is ever injected onto a window that
    is not ours.
    """
    point = wt.POINT(x, y)
    # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW
    for _ in range(40):
        user32.SetWindowPos(
            wt.HWND(hwnd), wt.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040
        )
        pump(0.05)
        if user32.WindowFromPoint(point) == hwnd:
            return True
    return False


def create_popup(rect: tuple[int, int, int, int]) -> int:
    wc = WNDCLASSEX()
    wc.cbSize = ctypes.sizeof(WNDCLASSEX)
    wc.lpfnWndProc = ctypes.cast(_proc, ctypes.c_void_p)
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.hbrBackground = 6
    wc.lpszClassName = "TouchInjectionReferenceWnd"
    if not user32.RegisterClassExW(ctypes.byref(wc)) and ctypes.get_last_error() != 1410:
        raise SystemExit(f"RegisterClassExW failed: {ctypes.get_last_error()}")
    x, y, w, h = rect
    # WS_POPUP | WS_VISIBLE, WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
    hwnd = user32.CreateWindowExW(
        0x08000080, wc.lpszClassName, "", 0x90000000, x, y, w, h, None, None, wc.hInstance, None
    )
    if not hwnd:
        raise SystemExit(f"CreateWindowExW failed: {ctypes.get_last_error()}")
    return int(hwnd)


def child_window() -> None:
    """Child mode: own the popup, announce each pointer message, exit on WM_CLOSE."""
    global _ANNOUNCE
    _ANNOUNCE = True
    set_dpi("pmv2")  # same coordinate space as the injecting parent
    x, y, w, h = CHILD_RECT
    hwnd = create_popup(CHILD_RECT)
    on_top = require_on_top(hwnd, x + w // 2, y + h // 2)
    print(f"hwnd {hwnd} on_top {on_top}", flush=True)
    while pump(0.5):
        pass


def cross_process() -> None:
    proc = subprocess.Popen(
        [sys.executable, __file__, "--child-window"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        first = proc.stdout.readline().split()
        if first[:1] != ["hwnd"]:
            raise SystemExit(f"child window failed: {proc.stderr.read().strip()[-300:]}")
        hwnd = int(first[1])
        x, y, w, h = CHILD_RECT
        cx, cy = x + w // 2, y + h // 2
        on_top = user32.WindowFromPoint(wt.POINT(cx, cy)) == hwnd
        ret, gle = init(3)
        print(f"child window under the contact: {on_top} (child says {first[3]})")
        if not (on_top and first[3] == "True"):
            raise SystemExit("the child popup is not the top window at the contact; not injecting")
        print(f"[feedback 3, child window] InitializeTouchInjection -> {ret:#x} (gle {gle})")
        marks: list[tuple[float, str]] = []
        marks.append((time.time(), "InjectTouchInput, moves +x, injector idle"))
        legacy_sequence("[feedback 3, child window] InjectTouchInput", cx, cy)
        pair = [legacy(cx, cy, FLAG_DOWN | HELD, frame_id=1), legacy(cx, cy, FLAG_UP, frame_id=1)]
        print(
            "[feedback 3, child window] InjectTouchInput frameId=1: "
            + "  ".join(f"{n}:{r:#x}/{g}" for n, (r, g) in zip(("DOWN", "UP"), pair, strict=True))
        )
        time.sleep(0.3)
        dev = create_device()
        marks.append((time.time(), "InjectSyntheticPointerInput, moves +y, injector idle"))
        oks = synthetic_sequence(dev, cx, cy, (0, 10))
        time.sleep(1.0)
        marks.append((time.time(), "InjectSyntheticPointerInput, moves -x, injector pumps"))
        oks += synthetic_sequence(dev, cx, cy, (-10, 0))
        pump(0.3)
        user32.PostMessageW(wt.HWND(hwnd), WM_CLOSE, 0, 0)
        try:
            out = proc.communicate(timeout=5)[0]
        except subprocess.TimeoutExpired:  # the child's exit path is not what is measured here
            out = ""
        print("InjectSyntheticPointerInput -> child ok per frame:", oks)
        for stamp, what in marks:
            print(f"  injected at {stamp:.3f}: {what}")
        print("child popup received [message time x y]:", " | ".join(out.splitlines()))
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def own_process(dpi: str) -> None:
    rect = OWN_RECT[dpi]
    cx, cy = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
    awareness = set_dpi(dpi)  # before the window exists, so it is placed in this coordinate space
    hwnd = create_popup(rect)
    try:
        on_top = require_on_top(hwnd, cx, cy)
        print(f"dpi awareness: {awareness}; own popup under the contact: {on_top}")
        if not on_top:
            raise SystemExit("the own popup is not the top window at the contact; not injecting")
        for mode in (0, 1, 2, 3):
            ret, gle = init(mode)
            print(f"[feedback {mode}] InitializeTouchInjection -> {ret:#x} (gle {gle})")
            legacy_sequence(f"[feedback {mode}] InjectTouchInput", cx, cy)
            pump(0.2)
        dev = create_device()
        legacy_sequence("[feedback 3, synthetic device exists] InjectTouchInput", cx, cy)
        for fields in ({"pointer_id": 1}, {"frame_id": 1}, {"pointer_id": 10}):
            legacy_sequence(f"[feedback 3] InjectTouchInput {fields}", cx, cy)
        pump(0.3)
        print(f"own popup, InjectTouchInput sequences delivered: {describe(take())}")
        oks = synthetic_sequence(dev, cx, cy)
        pump(0.3)
        print("InjectSyntheticPointerInput ok per frame:", oks)
        print(f"own popup, synthetic sequence delivered: {describe(take())}")
        print(f"contact injected at ({cx}, {cy}) in this process's coordinates")
    finally:
        user32.DestroyWindow(wt.HWND(hwnd))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dpi", choices=("pmv2", "unaware"), default="pmv2")
    parser.add_argument("--child-window", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child_window:
        child_window()
        return
    own_process(args.dpi)
    if args.dpi == "pmv2":
        cross_process()  # an unaware process cannot say where its contact lands


if __name__ == "__main__":
    main()
