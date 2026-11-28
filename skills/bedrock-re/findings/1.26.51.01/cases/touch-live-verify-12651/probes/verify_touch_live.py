"""Native touch injection + live verification of the touch look / joystick model (1.26.51.01).

Without arguments the script orchestrates the whole experiment::

    py -3.11 verify_touch_live.py            # needs LEVIPILOT_VERSION_DIR in the environment

1. ``static_model`` re-evaluates the formulas read from the disassembly and asserts the properties
   the report states. It checks the *write-up*, not the game.
2. Six live sessions against ``dev.py run --exec`` (world entered, window foreground, input lock
   **off**: the lock hooks ``MouseDevice::feed``, which is also the touch feed). ``options.txt`` is
   restored byte-for-byte afterwards.

Touch is injected with ``CreateSyntheticPointerDevice`` + ``InjectSyntheticPointerInput`` (Win32,
no driver). ``InjectTouchInput`` is also tried once per session and its result recorded. A synthetic
contact that is not refreshed every ~50 ms is lifted by the system, so every gesture keeps sending
UPDATE frames ("heartbeats").

Each live session installs four VA hooks once (generic detours suspend every thread, so every
install is a small deadlock risk): ``TouchMapper::$tick`` (gives the mapper pointer),
``TouchMoveAndTurnInteractControl::$tick`` (control state), look-handler slot 14 (accumulators) and
``LocalPlayer::turn``. Slot 15 is not hooked: its second argument is a float in ``xmm1`` and the
touch branch needs it. Raw rows go to ``out/touch-live-verify-1.26.51.01.json``.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import struct
import subprocess
import sys
import time
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "driver").is_dir())
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT = ROOT / "out" / "touch-live-verify-1.26.51.01.json"
IMAGE_BASE = 0x140000000
VA_TOUCH_TICK = 0x140707990  # TouchMapper::$tick (vtable 0x14E76CFA0 slot 5)
VA_MOVE_TURN_TICK = 0x140708A60  # TouchMoveAndTurnInteractControl::$tick
VA_SLOT14 = 0x1404BF490  # look handler vtable 0x14E760FA0 slot 14
VA_APPLY = 0x144761610  # LocalPlayer::turn
MT_DEVICES = (
    0x151D29F80  # Multitouch: MouseDevice[12] (56 bytes each), fed by the WM_POINTER handler
)
WORLD = "超平坦测试"
SESSIONS: tuple[tuple[str, dict[str, str], tuple[str, ...]], ...] = (
    ("base", {}, ("look", "width")),
    ("sens08", {"ctrl_sensitivity2_touch": "0.8"}, ("look",)),
    ("invert", {"ctrl_invertmouse_touch": "1"}, ("look",)),
    ("hotbar", {"ctrl_hotbarOnlyTouch": "1"}, ("hotbar",)),
    ("joy", {"ctrl_sprintonmovement": "1"}, ("joystick",)),
    ("dpad", {"ctrl_usetouchjoypad": "1"}, ("dpad",)),
)
LOOK_STEPS = ((100, 0), (200, 0), (400, 0), (50, 0), (0, 100), (0, 200), (0, 50))
LOOK_SHORT = ((100, 0), (0, 100), (200, 0))
LOOK_SPOTS = (
    (0.7, 0.5),
    (0.6, 0.5),
    (0.5, 0.5),
    (0.7, 0.3),
    (0.7, 0.7),
)  # a touch that starts at (0.80W..0.85W, 0.5H) is swallowed by a HUD element
RESULTS: dict[str, Any] = {}

PT_TOUCH = 2
FLAG_INRANGE = 0x00000002
FLAG_INCONTACT = 0x00000004
FLAG_DOWN = 0x00010000
FLAG_UPDATE = 0x00020000
FLAG_UP = 0x00040000
MASK_ALL = 0x0001 | 0x0002 | 0x0004
TOUCH_FEEDBACK_NONE = 0x0003


# --------------------------------------------------------------------------- static model


def f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def derived_sensitivity(sensitivity: float) -> float:
    """Options::vtable[+0x1B8]: ``v = 0.81 * (1.1 * S)^0.6125`` (input-joystick-strafe-12651), float32."""

    scaled = f32(f32(1.1) * f32(sensitivity))
    return f32(f32(0.81) * f32(scaled ** f32(0.6125)))


def k_of(sensitivity: float) -> tuple[float, float]:
    """slot 15 with the derived sensitivity ``v``: ``(v, k = 9600 * (0.15 + 0.6 v)^3)`` (no 0.3 yet)."""

    v = derived_sensitivity(sensitivity)
    inner = f32(f32(f32(0.6) * v) + f32(0.15))
    return v, f32(f32(9600.0) * f32(f32(inner * inner) * inner))


def inversion_factor(invert: bool) -> int:
    """TouchMapper::$setMapping 0x1406FDFEC..0x1406FDFF9: ``(-invertYAxis) | 1`` (mouse uses (b-1)|1)."""

    return (-int(invert)) | 1


def turn_event(
    dx: float, dy: float, width: float, height: float, invert: bool
) -> tuple[float, float]:
    """TouchMoveAndTurnInteractControl::$tick 0x140709AD4..0x140709B30 (same in TouchTurnInteractControl):
    ``x = 4 dx / W``, ``y = -f * 2 dy / H``."""

    factor = inversion_factor(invert)
    return 4.0 * dx / width, -factor * 2.0 * dy / height


def slot14(value: float, a2: int) -> float:
    """slot 14: ``sign(A) * 0.4 * |A|^1.2 / (a2 + 1)``."""

    return (1.0 if value >= 0 else -1.0) * 0.4 * abs(value) ** 1.2 / (a2 + 1)


def slot15_touch(turn_pitch: float, turn_yaw: float, g: float) -> tuple[float, float]:
    """slot 15 touch branch: ``LocalPlayer::turn({g * T.pitch * 0.15, g * T.yaw * 0.15})``."""

    return g * turn_pitch * 0.15, g * turn_yaw * 0.15


def look_degrees(dx: float, width: float, sensitivity: float, a2: int = 0, g: float = 1.0) -> float:
    """One isolated drag step in full touch mode: yaw degrees applied (slot 27 -> 15 -> 14 -> 15)."""

    event_x, _event_y = turn_event(dx, 0.0, width, 1.0, False)
    return slot15_touch(0.0, slot14(event_x * k_of(sensitivity)[1], a2), g)[1]


def hotbar_only_degrees(
    dx: float, dy: float, width: float, height: float, sensitivity: float
) -> tuple[float, float]:
    """Touch + hotbar_only_touch: no slot 14, linear like the mouse with pitch scaled by 0.7
    (``player->turn({p * 0.3 * 0.7, y * 0.3})``; ``d_pitch = -turn.x``).  The sensitivity entry is the
    one key 3 selects (the gamepad curve), so only the pitch/yaw ratio is asserted."""

    event_x, event_y = turn_event(dx, dy, width, height, False)
    k = k_of(sensitivity)[1]
    return -(0.7 * 0.3 * k * event_y), 0.3 * k * event_x


def joystick_axial(dist: float, radius: float, deadzone: float = 25.0, lift: float = 0.3) -> float:
    """Live axial response of the static joystick (2560x1494): dead zone 25, then
    ``(min(d, R) - 25) / (R - 25)`` (0x140709000..0x140709075) plus a constant 0.3 added by the
    inline shaping step (0x14070BDD9..0x14070BE99), clamped to 1.  Mixed directions get an extra
    boost of the smaller component (measured, shape unresolved)."""

    if dist <= deadzone or radius <= deadzone:
        return 0.0
    return min(1.0, (min(dist, radius) - deadzone) / (radius - deadzone) + lift)


def static_model() -> dict[str, Any]:
    assert ctypes.sizeof(POINTER_INFO) == 96 and ctypes.sizeof(POINTER_TOUCH_INFO) == 144
    assert ctypes.sizeof(POINTER_TYPE_INFO) == 152
    assert POINTER_INFO.pointerFlags.offset == 12 and POINTER_INFO.hSourceDevice.offset == 16
    assert POINTER_INFO.hwndTarget.offset == 24 and POINTER_INFO.ptPixelLocation.offset == 32
    assert POINTER_INFO.PerformanceCount.offset == 80
    assert inversion_factor(False) == 1 and inversion_factor(True) == -1

    width, height = 2560.0, 1494.0
    assert turn_event(100, 100, width, height, False) == (400.0 / width, -200.0 / height)
    assert turn_event(100, 100, width, height, True) == (400.0 / width, 200.0 / height)
    v, k = k_of(0.5)
    assert abs(k - 1108.6988525390625) < 1e-6, k
    assert abs(v - 0.563) < 2e-3, v
    one = look_degrees(100, width, 0.5)
    two = look_degrees(200, width, 0.5)
    assert abs(two / one - 2.0**1.2) < 1e-9, (two / one, 2.0**1.2)  # 2.2974
    assert abs(2.0**1.2 - 2.29739670999407) < 1e-12
    wide = look_degrees(100, width / 2, 0.5)
    assert abs(wide / one - 2.0**1.2) < 1e-9  # halving W doubles d/W: same exponent
    ratio = look_degrees(100, width, 0.8) / one

    def inner(value: float) -> float:
        return 0.15 + 0.6 * derived_sensitivity(value)

    expected = (inner(0.8) / inner(0.5)) ** 3.6
    assert abs(ratio / expected - 1) < 1e-6, (ratio, expected)  # 2.1122 on this curve
    pitch, yaw = hotbar_only_degrees(100, 100, width, height, 0.5)
    assert abs(yaw - 0.3 * k * 400.0 / width) < 1e-9
    assert abs(pitch / yaw - 0.7 * 200.0 / height * width / 400.0) < 1e-12
    assert abs(pitch / yaw - 0.7 * (width / height) / 2.0) < 1e-12

    radius = 25.0 + 2560.0 / 8.0  # measured slope 1/320.2 px at W = 2560
    mags = {d: joystick_axial(d, radius) for d in (12.0, 25.0, 40.0, 80.0, 160.0, 240.0)}
    assert mags[12.0] == 0.0 and mags[25.0] == 0.0
    assert abs(mags[40.0] - 0.3469) < 2e-4 and abs(mags[240.0] - 0.9719) < 2e-4, mags
    slope = (mags[240.0] - mags[40.0]) / 200.0
    assert (
        abs(slope * (2560.0 / 8.0) - 1.0) < 1e-9 and abs(slope * 320.2 - 1.0) < 1e-3
    )  # R - 25 = W/8
    # diagonal 26.565: Up (0,1) + UpLeft (-1,1) -> (-1,2)/sqrt(5) (not exercised live: no D-pad layout)
    vec = (-1.0 / 5.0**0.5, 2.0 / 5.0**0.5)
    assert abs(vec[0] + 0.4472135955) < 1e-9 and abs(vec[1] - 0.894427191) < 1e-9
    return {
        "v_k_sensitivity_0.5": [v, k],
        "v_k_sensitivity_0.8": list(k_of(0.8)),
        "inner_0.8_over_0.5": inner(0.8) / inner(0.5),
        "look_yaw_100px_2560_sens0.5": one,
        "look_yaw_200px_over_100px": two / one,
        "two_pow_1_2": 2.0**1.2,
        "sensitivity_ratio_0.8_over_0.5": ratio,
        "hotbar_only_yaw_pitch_100px_mouse_key": [pitch, yaw],
        "joystick_axial_samples_R345": mags,
        "joystick_radius": radius,
        "up_plus_upleft_move": list(vec),
        "inversion_factor_off_on": [inversion_factor(False), inversion_factor(True)],
    }


# --------------------------------------------------------------------------- win32 touch injection


class POINTER_INFO(ctypes.Structure):
    # winuser.h tagPOINTER_INFO (x64).  The size alone (96) does not pin the layout down
    # (a 16-byte-short variant has the same size and fails with ERROR_INVALID_PARAMETER),
    # so the field offsets are asserted in static_model().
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


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("message", ctypes.c_uint),
        ("wParam", wt.WPARAM),
        ("lParam", wt.LPARAM),
        ("time", ctypes.c_uint),
        ("pt", wt.POINT),
    ]


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext.restype = wt.BOOL
with __import__("contextlib").suppress(Exception):
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # physical pixels everywhere
user32.InitializeTouchInjection.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
user32.InitializeTouchInjection.restype = ctypes.c_long
user32.InjectTouchInput.argtypes = [ctypes.c_uint32, ctypes.POINTER(POINTER_TOUCH_INFO)]
user32.InjectTouchInput.restype = ctypes.c_long  # BOOL-like: non-zero on success
user32.CreateSyntheticPointerDevice.restype = wt.HANDLE
user32.CreateSyntheticPointerDevice.argtypes = [ctypes.c_uint, ctypes.c_ulong, ctypes.c_uint]
user32.InjectSyntheticPointerInput.restype = wt.BOOL
user32.InjectSyntheticPointerInput.argtypes = [
    wt.HANDLE,
    ctypes.POINTER(POINTER_TYPE_INFO),
    ctypes.c_uint32,
]
user32.DestroySyntheticPointerDevice.argtypes = [wt.HANDLE]
user32.GetForegroundWindow.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
user32.SetWindowPos.argtypes = [
    wt.HWND,
    wt.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wt.UINT,
]
user32.PeekMessageW.argtypes = [
    ctypes.c_void_p,
    wt.HWND,
    ctypes.c_uint,
    ctypes.c_uint,
    ctypes.c_uint,
]
user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.restype = wt.HANDLE
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = [wt.HANDLE, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [wt.HANDLE]

HARDWARE: dict[str, int] = {"mouse": 0, "key": 0}


@HOOKPROC
def _ll_mouse(code: int, wp: int, lp: int) -> int:
    if code == 0:
        HARDWARE["mouse"] += 1
    return int(user32.CallNextHookEx(None, code, wp, lp))


@HOOKPROC
def _ll_key(code: int, wp: int, lp: int) -> int:
    if code == 0:
        HARDWARE["key"] += 1
    return int(user32.CallNextHookEx(None, code, wp, lp))


def pump(seconds: float) -> None:
    """Sleep while running a message loop (the low-level hooks need one)."""

    msg = MSG()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            user32.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.004)


def game_pids() -> set[int]:
    out = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "(Get-Process Minecraft.Windows -ErrorAction SilentlyContinue).Id",
        ],
        capture_output=True,
        text=True,
        errors="ignore",
        timeout=20,
    ).stdout
    return {int(v) for v in "".join(c if c.isdigit() else " " for c in out).split()}


def find_window(pids: set[int]) -> int | None:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _visit(hwnd: int, _param: int) -> bool:
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            cls = ctypes.create_unicode_buffer(100)
            user32.GetClassNameW(hwnd, cls, 100)
            if cls.value == "Bedrock" and user32.IsWindowVisible(hwnd):
                found.append(int(hwnd))
        return True

    user32.EnumWindows(_visit, 0)
    return found[0] if found else None


class Touch:
    """Synthetic pointer device; frames are lists of ``(pointerId, x, y, flags)`` in screen pixels."""

    def __init__(self) -> None:
        self.dev: int | None = None
        self.frame_id = 0
        self.frames = 0
        self.failures: list[dict[str, Any]] = []

    def open(self, max_contacts: int = 10) -> dict[str, Any]:
        ctypes.set_last_error(0)
        init = user32.InitializeTouchInjection(10, TOUCH_FEEDBACK_NONE)
        ctypes.set_last_error(0)
        self.dev = user32.CreateSyntheticPointerDevice(PT_TOUCH, max_contacts, TOUCH_FEEDBACK_NONE)
        return {"init_ret": init, "dev_gle": ctypes.get_last_error()}

    def legacy_down(self, x: int, y: int) -> dict[str, Any]:
        """InjectTouchInput DOWN + UP at one point; ``ret`` is its BOOL-like result, ``gle`` GetLastError."""

        contact = POINTER_TOUCH_INFO()
        contact.pointerInfo.pointerType = PT_TOUCH
        contact.pointerInfo.pointerId = 0
        contact.pointerInfo.pointerFlags = FLAG_DOWN | FLAG_INRANGE | FLAG_INCONTACT
        contact.pointerInfo.ptPixelLocation = wt.POINT(x, y)
        contact.touchMask = MASK_ALL
        contact.rcContact = wt.RECT(x - 2, y - 2, x + 2, y + 2)
        contact.orientation = 90
        contact.pressure = 512
        ctypes.set_last_error(0)
        ret = user32.InjectTouchInput(1, ctypes.byref(contact))
        result: dict[str, Any] = {"ret": ret, "gle": ctypes.get_last_error()}
        if ret == 0:
            return result  # failed: nothing was injected, no contact to lift
        ctypes.set_last_error(0)
        contact.pointerInfo.pointerFlags = FLAG_UP
        up = user32.InjectTouchInput(1, ctypes.byref(contact))
        result["up"] = [up, ctypes.get_last_error()]
        return result

    def frame(self, points: list[tuple[int, int, int, int]]) -> dict[str, Any]:
        array = (POINTER_TYPE_INFO * len(points))()
        for index, (pointer_id, x, y, flags) in enumerate(points):
            info = array[index]
            info.type = PT_TOUCH
            info.pointerInfo.pointerType = PT_TOUCH
            info.pointerInfo.pointerId = pointer_id
            info.pointerInfo.frameId = self.frame_id
            info.pointerInfo.pointerFlags = flags
            info.pointerInfo.ptPixelLocation = wt.POINT(x, y)
            info.touchMask = MASK_ALL
            info.rcContact = wt.RECT(x - 2, y - 2, x + 2, y + 2)
            info.orientation = 90
            info.pressure = 512
        self.frame_id += 1
        ctypes.set_last_error(0)
        ok = user32.InjectSyntheticPointerInput(self.dev, array, len(points))
        self.frames += 1
        if not ok:
            self.failures.append(
                {"frame": self.frame_id, "gle": ctypes.get_last_error(), "points": points}
            )
        return {"ok": bool(ok), "gle": ctypes.get_last_error()}

    def down(self, pointer_id: int, x: int, y: int) -> dict[str, Any]:
        return self.frame([(pointer_id, x, y, FLAG_DOWN | FLAG_INRANGE | FLAG_INCONTACT)])

    def move(self, pointer_id: int, x: int, y: int) -> dict[str, Any]:
        return self.frame([(pointer_id, x, y, FLAG_UPDATE | FLAG_INRANGE | FLAG_INCONTACT)])

    def up(self, pointer_id: int, x: int, y: int) -> dict[str, Any]:
        return self.frame([(pointer_id, x, y, FLAG_UP)])

    def keep(self, points: list[tuple[int, int, int]], seconds: float, step: float = 0.04) -> None:
        """Re-send the same contacts every ``step`` seconds.

        A synthetic contact that is not refreshed within ~0.1-0.2 s is lifted by the system
        (measured: Multitouch slot ``_buttonStates[1]`` back to 0, active count 0), which flips
        InputMode back to Mouse and makes the next frame look like a brand-new pointer.
        """

        end = time.monotonic() + seconds
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            pump(min(step, remaining))
            if time.monotonic() < end:
                self.frame(
                    [
                        (pid, x, y, FLAG_UPDATE | FLAG_INRANGE | FLAG_INCONTACT)
                        for pid, x, y in points
                    ]
                )

    def close(self) -> None:
        if self.dev:
            user32.DestroySyntheticPointerDevice(self.dev)
            self.dev = None


# --------------------------------------------------------------------------- live helpers


def _read(client: Any, addr: int, size: int) -> bytes:
    reply = client.mem_read(addr, size)
    if not reply.get("ok", True) or not reply.get("hex") or reply.get("bad_addr"):
        return b""
    return bytes.fromhex(reply["hex"])


def _u64(client: Any, addr: int) -> int:
    raw = _read(client, addr, 8)
    return struct.unpack("<Q", raw)[0] if len(raw) == 8 else 0


def _f32(hit: dict[str, Any]) -> list[float]:
    return list((hit.get("mem") or {}).get("f32") or [])


def _hex(hit: dict[str, Any]) -> bytes:
    return bytes.fromhex((hit.get("mem") or {}).get("hex") or "")


def _s32(raw: bytes, off: int) -> int:
    return struct.unpack_from("<i", raw, off - 0x538)[0]


def _sf32(raw: bytes, off: int) -> float:
    return round(struct.unpack_from("<f", raw, off - 0x538)[0], 3)


def _d_yaw(before: dict[str, Any], after: dict[str, Any]) -> float:
    return ((float(after["yaw"]) - float(before["yaw"]) + 180.0) % 360.0) - 180.0


def _angles(state: dict[str, Any]) -> dict[str, float]:
    return {"yaw": float(state["yaw"]), "pitch": float(state["pitch"])}


def _input(state: dict[str, Any]) -> dict[str, Any]:
    data = state.get("input") or {}
    return {
        key: data.get(key)
        for key in ("w", "a", "s", "d", "move_x", "move_y", "sprint", "jump", "sneak")
    }


class SessionHung(RuntimeError):
    """The mod stopped answering (a thread-suspending hook install deadlocked the game)."""


VT_NAMES = {
    0x14E76D010: "TouchMoveAndTurnInteractControl",
    0x14E76CE80: "TouchTurnInteractControl",
    0x14E76CDC0: "TouchGlyphButtonControl",
    0x14E76CE40: "TouchTextButtonControl",
    0x14E76CE00: "TouchTapOrHoldGlyphButtonControl",
    0x14E76CD80: "TouchTapOrHoldTextButtonControl",
}


class Live:
    def __init__(self, client: Any, base: int, hwnd: int, label: str) -> None:
        self.client = client
        self.base = base
        self.hwnd = hwnd
        self.label = label
        self.touch = Touch()
        self.hooks: dict[str, dict[str, Any]] = {}
        self.head = 0
        self.lost = 0
        self.mapper = 0
        self.handler = 0
        self.control = 0
        self.mode_after_wake: list[dict[str, int]] | None = None
        self.geom()

    # -- plumbing
    def call(self, function: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return function(*args, **kwargs)
        except Exception as exc:  # the mod's own timeout type is only reachable by name here
            if type(exc).__name__ == "ModTimeout":
                raise SessionHung(str(exc)) from exc
            raise

    def install(self, tag: str, va: int, **mem: Any) -> None:
        message: dict[str, Any] = {"va": hex(va - IMAGE_BASE + self.base), "tag": tag}
        message.update(mem)
        reply = self.call(self.client.hook_install, **message)
        if reply.get("id") is None:
            raise RuntimeError(f"hook_install {tag} failed: {reply}")
        self.hooks[tag] = reply

    def mark(self) -> None:
        self.head = int(self.client.hook_list().get("head") or 0)

    def drain(self) -> dict[str, list[dict[str, Any]]]:
        drain = self.call(self.client.hook_drain, since=self.head, limit=65536)
        self.lost = int(drain.get("lost") or 0)
        by_tag: dict[str, list[dict[str, Any]]] = {}
        for hit in drain.get("hits", []):
            by_tag.setdefault(str(hit.get("tag")), []).append(hit)
        rows = by_tag.get("slot14") or []
        if rows:
            self.handler = int((rows[0].get("args") or [0])[0])
        rows = by_tag.get("move_turn") or []
        if rows:
            self.control = int((rows[-1].get("args") or [0])[0])
        return by_tag

    def state(self) -> dict[str, Any]:
        return self.call(self.client.state)

    def geom(self) -> None:
        rect = wt.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(rect))
        origin = wt.POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(origin))
        self.width, self.height = int(rect.right), int(rect.bottom)
        self.origin = (int(origin.x), int(origin.y))

    def screen(self, fx: float, fy: float) -> tuple[int, int]:
        return self.origin[0] + int(self.width * fx), self.origin[1] + int(self.height * fy)

    def remember_mapper(self, by_tag: dict[str, list[dict[str, Any]]]) -> None:
        rows = by_tag.get("touch_tick") or []
        if rows:
            self.mapper = int((rows[0].get("args") or [0])[0])

    # -- game-side state
    def input_mode(self) -> list[dict[str, int]] | None:
        """InputHandler::mPerIdState (IClientInstance +0x1E0 -> MinecraftInputHandler +0x18 -> +0x2D0)."""

        if not self.handler:
            return None
        client = _u64(self.client, self.handler + 0x1B8)
        ih = _u64(self.client, _u64(self.client, client + 0x1E0) + 0x18)
        head = _u64(self.client, ih + 0x2D0)
        rows: list[dict[str, int]] = []
        node = _u64(self.client, head + 8) if head else 0
        while node and node != head and len(rows) < 8:
            raw = _read(self.client, node + 0x10, 0x10)
            if len(raw) < 0x10:
                break
            rows.append(
                {
                    "controller": struct.unpack_from("<i", raw, 0)[0],
                    "mode": struct.unpack_from("<i", raw, 8)[0],
                }
            )
            node = _u64(self.client, node + 8)
        return rows

    def touch_slots(self) -> list[dict[str, Any]]:
        raw = _read(self.client, self.base + (MT_DEVICES - IMAGE_BASE), 12 * 56)
        rows = []
        for index in range(12 if raw else 0):
            dev = raw[index * 56 : (index + 1) * 56]
            x, y, btn = (
                struct.unpack_from("<h", dev, 4)[0],
                struct.unpack_from("<h", dev, 6)[0],
                dev[0x11],
            )
            if x or y or btn:
                rows.append(
                    {
                        "slot": index,
                        "x": x,
                        "y": y,
                        "contact": btn,
                        "first": struct.unpack_from("<i", dev, 0x30)[0],
                    }
                )
        return rows

    def adopted(self) -> bool:
        """True once TouchMoveAndTurnInteractControl holds a turn pointer (+0x550 != -1)."""

        if not self.control:
            return False
        raw = _read(self.client, self.control + 0x544, 0x10)
        return len(raw) == 0x10 and struct.unpack_from("<i", raw, 0xC)[0] != -1

    def control_set(self) -> dict[str, Any]:
        """TouchMapper::mTouchControlSet: counts, screen size and the control classes."""

        if not self.mapper:
            return {}
        raw = _read(self.client, self.mapper, 0x60)
        out: dict[str, Any] = {}
        if len(raw) == 0x60:
            out["mapper_w"], out["mapper_h"] = struct.unpack_from("<ii", raw, 8)
            out["invert"] = struct.unpack_from("<i", raw, 0x58)[0]
        ctrl_set = _u64(self.client, self.mapper + 0x50)
        if not ctrl_set:
            return out
        cs = _read(self.client, ctrl_set, 0x60)
        if len(cs) < 0x60:
            return out
        begin, end = struct.unpack_from("<QQ", cs, 0x18)
        out["controls"] = int((end - begin) // 8)
        out["set_w"], out["set_h"] = struct.unpack_from("<ii", cs, 0x40)
        classes: dict[str, int] = {}
        for addr in range(begin, min(end, begin + 64 * 8), 8):
            control = _u64(self.client, addr)
            vt = _u64(self.client, control) - self.base + IMAGE_BASE if control else 0
            name = VT_NAMES.get(vt, hex(vt) if vt else "?")
            classes[name] = classes.get(name, 0) + 1
        out["classes"] = classes
        return out

    def control_width(self, by_tag: dict[str, list[dict[str, Any]]]) -> int | None:
        rows = by_tag.get("move_turn") or []
        if not rows:
            return None
        raw = _read(self.client, int((rows[0].get("args") or [0])[0]) + 0x48, 8)
        return struct.unpack("<ii", raw)[0] if len(raw) == 8 else None

    # -- gestures
    def wake(self, fx: float = 0.7, fy: float = 0.5) -> None:
        """A short refreshed touch switches InputHandler to Touch (last mapper whose tick() is true)."""

        self.mark()
        x, y = self.screen(fx, fy)
        self.touch.down(0, x, y)
        self.touch.keep([(0, x, y)], 0.24)
        self.touch.up(0, x, y)
        pump(0.35)
        by_tag = self.drain()
        self.remember_mapper(by_tag)
        self.mode_after_wake = self.input_mode()

    def look(self, dx: int, dy: int) -> dict[str, Any]:
        """DOWN, 0.15 s of zero-delta heartbeats (the control adopts the pointer at DOWN with its
        origin there), one jump of (dx, dy) pixels, 0.25 s more heartbeats, UP.

        The start point matters: a touch that begins at (0.80W..0.85W, 0.5H) is swallowed by a HUD
        element and never reaches the look control, so the adoption is checked and the next
        ``LOOK_SPOTS`` entry is tried.
        """

        attempts: list[list[float]] = []
        hardware: list[list[int]] = []
        spots = list(LOOK_SPOTS)
        while spots:
            fx, fy = spots.pop(0)
            self.mark()
            HARDWARE["mouse"] = HARDWARE["key"] = 0
            before = self.state()
            mode_before = self.input_mode()
            x0, y0 = self.screen(fx, fy)
            self.touch.down(0, x0, y0)
            self.touch.keep([(0, x0, y0)], 0.15)
            by_tag = self.drain()
            control = self.control_snapshot(by_tag) or {}
            slots = self.touch_slots()
            if control.get("turn_pointer") in (None, -1):
                attempts.append([fx, fy])
                self.touch.up(0, x0, y0)
                pump(0.45)
                continue
            self.mark()
            x1, y1 = x0 + dx, y0 + dy
            self.touch.move(0, x1, y1)
            self.touch.keep([(0, x1, y1)], 0.25)
            self.touch.up(0, x1, y1)
            pump(0.45)
            after = self.state()
            by_tag = self.drain()
            self.remember_mapper(by_tag)
            if [HARDWARE["mouse"], HARDWARE["key"]] != [0, 0] and len(hardware) < 2:
                # real mouse/keyboard input landed inside the gesture: redo the same start point
                hardware.append([fx, fy, HARDWARE["mouse"], HARDWARE["key"]])
                spots.insert(0, (fx, fy))
                continue
            slot = [
                {
                    "a2": int(h["args"][1]),
                    "a3": int(h["args"][2]),
                    "A": [round(v, 6) for v in _f32(h)[:2]],
                    "T": [round(v, 6) for v in _f32(h)[2:4]],
                    "n": struct.unpack_from("<i", _hex(h), 20)[0] if len(_hex(h)) >= 24 else None,
                }
                for h in by_tag.get("slot14", [])
            ]
            raw_turns = [_f32(h) for h in by_tag.get("apply", []) if any(_f32(h))]
            turns = [[round(v, 6) for v in row] for row in raw_turns]
            peak = max(slot, key=lambda row: abs(row["A"][0]) + abs(row["A"][1])) if slot else None
            index = slot.index(peak) if peak else -1
            after_peak = slot[index + 1] if index + 1 < len(slot) else None
            return {
                "dx": dx,
                "dy": dy,
                "spot": [fx, fy],
                "rejected_spots": attempts,
                "interrupted_retries": hardware,
                "window": [self.width, self.height],
                "control_w": self.control_width(by_tag),
                "hardware_events": [HARDWARE["mouse"], HARDWARE["key"]],
                "slot14_hits": len(slot),
                "slot14_peak": peak,
                "slot14_after_peak": after_peak,  # enters with T = 0.4 * |A|^1.2 of the peak
                "slot14_nonzero": [row for row in slot if any(row["A"])],
                "turns": turns[:10],
                "turn_frames": len(turns),
                "turn_sum": [
                    round(sum(row[0] for row in raw_turns), 6),
                    round(sum(row[1] for row in raw_turns), 6),
                ],
                "move_turn_hits": len(by_tag.get("move_turn", [])),
                "control": control,
                "mode_before": mode_before,
                "mode_after": self.input_mode(),
                "slots_holding": slots,
                "lost": self.lost,
                "before": _angles(before),
                "after": _angles(after),
                "d_yaw": round(_d_yaw(before, after), 6),
                "d_pitch": round(float(after["pitch"]) - float(before["pitch"]), 6),
            }
        return {"dx": dx, "dy": dy, "spot": None, "rejected_spots": attempts}

    def hold(self, points: list[tuple[int, float, float]], seconds: float) -> dict[str, Any]:
        """Down every (pointerId, fx, fy) in one frame, keep them refreshed, read ``state`` and the
        control snapshot, up."""

        self.mark()
        before = self.state()
        placed = [(pointer_id, *self.screen(fx, fy)) for pointer_id, fx, fy in points]
        self.touch.frame(
            [(pid, x, y, FLAG_DOWN | FLAG_INRANGE | FLAG_INCONTACT) for pid, x, y in placed]
        )
        self.touch.keep(placed, seconds)
        held = self.state()
        self.touch.frame([(pid, x, y, FLAG_UP) for pid, x, y in placed])
        pump(0.3)
        by_tag = self.drain()
        self.remember_mapper(by_tag)
        return {
            "points": [[pid, round(fx, 4), round(fy, 4)] for pid, fx, fy in points],
            "window": [self.width, self.height],
            "held": _input(held),
            "idle": _input(before),
            "control": self.control_snapshot(by_tag),
            "touch_failures": len(self.touch.failures),
            "lost": self.lost,
        }

    def drag(
        self, fx0: float, fy0: float, fx1: float, fy1: float, seconds: float = 0.3
    ) -> dict[str, Any]:
        """Down at (fx0, fy0), 0.12 s of heartbeats, one UPDATE to (fx1, fy1), hold refreshed, up."""

        self.mark()
        x0, y0 = self.screen(fx0, fy0)
        x1, y1 = self.screen(fx1, fy1)
        self.touch.down(0, x0, y0)
        self.touch.keep([(0, x0, y0)], 0.12)
        self.touch.move(0, x1, y1)
        self.touch.keep([(0, x1, y1)], seconds)
        held = self.state()
        self.touch.up(0, x1, y1)
        pump(0.3)
        by_tag = self.drain()
        self.remember_mapper(by_tag)
        return {
            "from": [x0 - self.origin[0], y0 - self.origin[1]],
            "to": [x1 - self.origin[0], y1 - self.origin[1]],
            "pixels": [x1 - x0, y1 - y0],
            "window": [self.width, self.height],
            "held": _input(held),
            "control": self.control_snapshot(by_tag),
            "touch_failures": len(self.touch.failures),
            "lost": self.lost,
        }

    def drag_px(
        self, start: tuple[float, float], end: tuple[float, float], seconds: float = 0.3
    ) -> dict[str, Any]:
        """Like ``drag`` with client-pixel coordinates (the joystick centre is only known in px)."""

        self.mark()
        x0, y0 = int(self.origin[0] + start[0]), int(self.origin[1] + start[1])
        x1, y1 = int(self.origin[0] + end[0]), int(self.origin[1] + end[1])
        self.touch.down(0, x0, y0)
        self.touch.keep([(0, x0, y0)], 0.15)
        self.touch.move(0, x1, y1)
        self.touch.keep([(0, x1, y1)], seconds)
        held = self.state()
        self.touch.up(0, x1, y1)
        pump(0.35)
        by_tag = self.drain()
        self.remember_mapper(by_tag)
        return {
            "from": [round(start[0], 2), round(start[1], 2)],
            "to": [round(end[0], 2), round(end[1], 2)],
            "held": _input(held),
            "control": self.control_snapshot(by_tag),
            "window": [self.width, self.height],
            "lost": self.lost,
        }

    def mouse_look(self, dx: int, dy: int, touch_held: bool) -> dict[str, Any]:
        """``mouse_event`` while a refreshed touch keeps InputMode::Touch (or with no touch for contrast)."""

        self.mark()
        HARDWARE["mouse"] = HARDWARE["key"] = 0
        before = self.state()
        mode_before = self.input_mode()
        x, y = self.screen(0.7, 0.5)
        if touch_held:
            self.touch.down(0, x, y)
            self.touch.keep([(0, x, y)], 0.15)
            self.mark()
        mode_held = self.input_mode()
        self.call(self.client.mouse_event, "move", dx=dx, dy=dy)
        if touch_held:
            self.touch.keep([(0, x, y)], 0.3)
            self.touch.up(0, x, y)
        pump(0.45)
        after = self.state()
        by_tag = self.drain()
        raw_turns = [_f32(h) for h in by_tag.get("apply", []) if any(_f32(h))]
        return {
            "dx": dx,
            "dy": dy,
            "touch_held": touch_held,
            "window": [self.width, self.height],
            "mode_before": mode_before,
            "mode_held": mode_held,
            "mode_after": self.input_mode(),
            "hardware_events": [HARDWARE["mouse"], HARDWARE["key"]],
            "turns": [[round(v, 6) for v in row] for row in raw_turns[:10]],
            "turn_sum": [
                round(sum(row[0] for row in raw_turns), 6),
                round(sum(row[1] for row in raw_turns), 6),
            ],
            "slot14_nonzero": len([h for h in by_tag.get("slot14", []) if any(_f32(h)[:2])]),
            "before": _angles(before),
            "after": _angles(after),
            "d_yaw": round(_d_yaw(before, after), 6),
            "d_pitch": round(float(after["pitch"]) - float(before["pitch"]), 6),
        }

    def control_snapshot(self, by_tag: dict[str, list[dict[str, Any]]]) -> dict[str, Any] | None:
        """Joystick/turn control state from the last ticks of a gesture (hook snapshot: this+0x538..0x5B8,
        plus one post-gesture read of the fields beyond it)."""

        rows = by_tag.get("move_turn") or []
        best: tuple[float, dict[str, Any]] | None = None
        control = 0
        for hit in rows[-12:]:
            raw = _hex(hit)
            if len(raw) < 0x80:
                continue
            control = int((hit.get("args") or [0])[0])
            row: dict[str, Any] = {
                "state": _s32(raw, 0x540),
                "move_state": _s32(raw, 0x54C),
                "turn_pointer": _s32(raw, 0x550),
                "turn_state": _s32(raw, 0x544),
                "move_pointer": _s32(raw, 0x558),
                "move_xy": [_sf32(raw, 0x594), _sf32(raw, 0x598)],
                "turn_xy": [_sf32(raw, 0x59C), _sf32(raw, 0x5A0)],
                "move_origin": [_sf32(raw, 0x5AC), _sf32(raw, 0x5B0)],
            }
            score = (
                abs(row["move_xy"][0])
                + abs(row["move_xy"][1])
                + (row["move_state"] != 0)
                + (row["turn_pointer"] != -1)
            )
            if best is None or score >= best[0]:
                best = (score, row)
        if best and control:
            raw = _read(self.client, control + 0x5C4, 8)
            if len(raw) == 8:
                best[1]["turn_origin"] = [round(v, 3) for v in struct.unpack("<ff", raw)]
        return best[1] if best else None

    def resize(self, width: int, height: int) -> None:
        """Restore the window and give the client area the requested size (the game handles WM_SIZE)."""

        wr, cr = wt.RECT(), wt.RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(wr))
        user32.GetClientRect(self.hwnd, ctypes.byref(cr))
        extra_w, extra_h = (wr.right - wr.left) - cr.right, (wr.bottom - wr.top) - cr.bottom
        user32.ShowWindow(self.hwnd, 9)  # SW_RESTORE
        pump(0.4)
        user32.SetWindowPos(
            self.hwnd, None, 40, 40, width + extra_w, height + extra_h, 0x0004 | 0x0010
        )
        pump(1.5)
        self.geom()

    def maximize(self) -> None:
        user32.ShowWindow(self.hwnd, 3)  # SW_MAXIMIZE
        pump(1.5)
        user32.SetForegroundWindow(self.hwnd)
        pump(0.4)
        self.geom()


# --------------------------------------------------------------------------- session runners


def run_look(live: Live, steps: tuple[tuple[int, int], ...]) -> list[dict[str, Any]]:
    rows = []
    for dx, dy in steps:
        row = live.look(dx, dy)
        row["set"] = live.control_set()
        rows.append(row)
        pump(0.5)
    return rows


def run_width(live: Live) -> dict[str, Any]:
    out: dict[str, Any] = {}
    live.resize(1280, 720)
    out["window"] = [live.width, live.height]
    out["set"] = live.control_set()
    live.wake()
    out["look"] = [live.look(100, 0), live.look(0, 100)]
    pump(0.3)
    out["control_w"] = out["look"][0]["control_w"]
    live.maximize()
    out["restored_window"] = [live.width, live.height]
    live.wake()
    out["look_restored_100"] = live.look(100, 0)
    return out


def _linear_fit(points: list[tuple[int, float]]) -> dict[str, float] | None:
    if len(points) < 2:
        return None
    n = len(points)
    sx = sum(p[0] for p in points)
    sy = sum(p[1] for p in points)
    sxx = sum(p[0] * p[0] for p in points)
    sxy = sum(p[0] * p[1] for p in points)
    slope = (n * sxy - sx * sy) / (n * sxx - sx * sx)
    return {"slope": slope, "intercept": sy / n - slope * sx / n}


def run_joystick(live: Live) -> dict[str, Any]:
    """Radial drags from the static joystick centre: m(d) on both axes and the diagonal, then two
    fingers in one frame, then the sprint ring."""

    out: dict[str, Any] = {}
    probe = live.drag(0.12, 0.66, 0.17, 0.66, 0.2)
    out["probe"] = probe
    origin = (probe.get("control") or {}).get("move_origin") or [0.0, 0.0]
    out["origin"] = origin
    cx, cy = origin[0], origin[1]
    rows = []
    for dist in (12, 40, 80, 120, 160, 200, 240):
        for name, end in (
            ("y+", (cx, cy + dist)),
            ("x+", (cx + dist, cy)),
            ("diag", (cx + dist / 2**0.5, cy + dist / 2**0.5)),
        ):
            row = live.drag_px((cx, cy), end, 0.3)
            row.update({"dist": dist, "axis": name})
            rows.append(row)
            pump(0.35)
    out["samples"] = rows
    axial = [
        (row["dist"], (row["held"]["move_x"] ** 2 + row["held"]["move_y"] ** 2) ** 0.5)
        for row in rows
        if row["axis"] == "y+"
    ]
    out["axial"] = axial
    fit = _linear_fit([point for point in axial if point[0] > 25])
    out["fit"] = fit  # |v| = slope * d + intercept for d > 25; R = 25 + 1 / slope

    # two fingers in one frame: the stick finger starts at the centre and moves 160 px forward
    # (up), the look finger starts on the right and jumps 100 px; both stay down together
    live.mark()
    HARDWARE["mouse"] = HARDWARE["key"] = 0
    before = live.state()
    ax, ay = int(live.origin[0] + cx), int(live.origin[1] + cy)
    lx, ly = live.screen(0.7, 0.5)
    down = FLAG_DOWN | FLAG_INRANGE | FLAG_INCONTACT
    update = FLAG_UPDATE | FLAG_INRANGE | FLAG_INCONTACT
    live.touch.frame([(0, ax, ay, down), (1, lx, ly, down)])
    live.touch.keep([(0, ax, ay), (1, lx, ly)], 0.15)
    live.mark()
    live.touch.frame([(0, ax, ay - 160, update), (1, lx + 100, ly, update)])
    live.touch.keep([(0, ax, ay - 160), (1, lx + 100, ly)], 0.25)
    held = live.state()
    live.touch.frame([(0, ax, ay - 160, FLAG_UP), (1, lx + 100, ly, FLAG_UP)])
    pump(0.45)
    after = live.state()
    by_tag = live.drain()
    raw_turns = [_f32(h) for h in by_tag.get("apply", []) if any(_f32(h))]
    accumulators = [_f32(h)[:2] for h in by_tag.get("slot14", []) if len(_f32(h)) >= 2]
    out["two_fingers"] = {
        "held": _input(held),
        "turn_sum": [
            round(sum(row[0] for row in raw_turns), 6),
            round(sum(row[1] for row in raw_turns), 6),
        ],
        "turn_frames": len(raw_turns),
        "A": [round(v, 6) for v in max(accumulators, key=lambda a: abs(a[0]) + abs(a[1]))]
        if accumulators
        else None,
        "d_yaw": round(_d_yaw(before, after), 6),
        "hardware_events": [HARDWARE["mouse"], HARDWARE["key"]],
    }

    sprint = []
    if fit:
        radius = 25.0 + 1.0 / fit["slope"]
        out["radius_fit"] = radius
        for factor in (1.12, 1.3):
            dist = factor * radius
            row = live.drag_px((cx, cy), (cx, cy + dist), 0.8)
            row["dist"] = round(dist, 1)
            sprint.append(row)
            pump(0.4)
    out["sprint_zone"] = sprint
    return out


def run_hotbar(live: Live) -> dict[str, Any]:
    """hotbar_only_touch: no touch look at all; the linear 0.7-pitch branch needs mouse events while a
    touch keeps InputMode::Touch, plus the same mouse event with no touch for contrast."""

    out: dict[str, Any] = {}
    out["touch_look"] = [live.look(100, 0)]
    out["mouse_touch_held"] = [
        live.mouse_look(100, 100, True),
        live.mouse_look(100, 0, True),
        live.mouse_look(0, 100, True),
    ]
    out["mouse_no_touch"] = [live.mouse_look(100, 100, False)]
    return out


def run_dpad(live: Live) -> dict[str, Any]:
    """ctrl_usetouchjoypad=1: grid of one-finger holds over the lower-left quadrant, looking for
    directional cells (the D-pad layout of the previous case)."""

    out: dict[str, Any] = {"scan": []}
    for iy in range(10):
        fy = 0.5 + 0.05 * iy
        for ix in range(11):
            fx = 0.03 + 0.03 * ix
            row = live.hold([(0, fx, fy)], 0.12)
            out["scan"].append([round(fx, 3), round(fy, 3), row["held"]])
            pump(0.06)
    cells: dict[str, list[list[float]]] = {}
    for fx, fy, held in out["scan"]:
        flags = "".join(k for k in ("w", "a", "s", "d") if held.get(k))
        if flags and abs(held.get("move_x") or 0.0) + abs(held.get("move_y") or 0.0) > 0.9:
            cells.setdefault(flags, []).append([fx, fy])
    out["cells"] = {
        flags: {
            "n": len(pts),
            "x": [min(p[0] for p in pts), max(p[0] for p in pts)],
            "y": [min(p[1] for p in pts), max(p[1] for p in pts)],
        }
        for flags, pts in cells.items()
    }
    return out


def stage_live(label: str, kinds: tuple[str, ...]) -> dict[str, Any]:
    from driver.harness.client import ModClient

    hm = user32.SetWindowsHookExW(14, _ll_mouse, None, 0)
    hk = user32.SetWindowsHookExW(13, _ll_key, None, 0)
    row: dict[str, Any] = {"label": label}
    try:
        with ModClient() as client:
            client.wait_in_world(90.0)
            base = int(client.diag()["module_base"])
            row["module_base_rel"] = hex(base - IMAGE_BASE)
            row["focus_cfg"] = {
                k: v for k, v in client.focus_cfg().items() if k not in ("req_id", "event")
            }
            client.input_lock(False)
            hwnd = find_window(game_pids())
            if not hwnd:
                raise RuntimeError("game window not found")
            user32.SetForegroundWindow(hwnd)
            pump(0.6)
            row["foreground_is_game"] = user32.GetForegroundWindow() == hwnd
            live = Live(client, base, hwnd, label)
            live.install("touch_tick", VA_TOUCH_TICK)
            live.install("move_turn", VA_MOVE_TURN_TICK, mem_arg=0, mem_offset=0x538, mem_size=128)
            live.install("slot14", VA_SLOT14, mem_arg=0, mem_offset=0x84, mem_size=24)
            live.install("apply", VA_APPLY, mem_arg=1, mem_offset=0, mem_size=8)
            try:
                row["touch_api"] = live.touch.open()
                x, y = live.screen(0.7, 0.5)
                row["legacy_inject_touch_input"] = live.touch.legacy_down(x, y)
                pump(0.4)
                row["window"] = [live.width, live.height]
                live.mark()
                live.drain()
                live.wake()
                row["mode_after_wake"] = live.mode_after_wake
                row["set_after_wake"] = live.control_set()
                for kind in kinds:
                    if kind == "look":
                        row["look"] = run_look(live, LOOK_STEPS if label == "base" else LOOK_SHORT)
                    elif kind == "width":
                        row["narrow"] = run_width(live)
                    elif kind == "joystick":
                        row["joystick"] = run_joystick(live)
                    elif kind == "hotbar":
                        row["hotbar"] = run_hotbar(live)
                    elif kind == "dpad":
                        row["dpad"] = run_dpad(live)
                row["touch_frames"] = live.touch.frames
                row["touch_failures"] = live.touch.failures
            finally:
                live.touch.close()
                for hook in live.hooks.values():
                    client.hook_rm(int(hook["id"]))
    finally:
        user32.UnhookWindowsHookEx(wt.HANDLE(hm))
        user32.UnhookWindowsHookEx(wt.HANDLE(hk))
    return row


# --------------------------------------------------------------------------- orchestration


def options_path() -> Path:
    version_dir = os.environ.get("LEVIPILOT_VERSION_DIR")
    if not version_dir:
        raise SystemExit("set LEVIPILOT_VERSION_DIR to the game instance directory")
    hits = sorted(
        Path(version_dir).glob("Minecraft Bedrock/Users/*/games/com.mojang/minecraftpe/options.txt")
    )
    if len(hits) != 1:
        raise SystemExit(f"expected exactly one options.txt under the instance, found {len(hits)}")
    return hits[0]


def _option_replacer(value: str) -> Any:
    replacement = b":" + value.encode()

    def replace(match: Any) -> bytes:
        return match.group(1) + replacement

    return replace


def with_options(original: bytes, values: dict[str, str]) -> bytes:
    text = original
    for key, value in values.items():
        pattern = rb"(" + key.encode() + rb"):[^\r\n]*"
        if not re.search(pattern, text):
            raise SystemExit(f"{key} is not present in options.txt; refusing to add it")
        text = re.sub(pattern, _option_replacer(value), text, count=1)
    return text


def run_session(label: str) -> int:
    exec_cmd = f'"{sys.executable}" "{Path(__file__).resolve()}" --stage=live --label={label}'
    cmd = [
        sys.executable,
        str(ROOT / "driver" / "dev.py"),
        "run",
        "--world",
        WORLD,
        "--no-build",
        "--exec",
        exec_cmd,
        "--stop-after",
    ]
    print(f"[session {label}] dev.py run --exec ...", flush=True)
    env = dict(os.environ, TLV_PROBE_CHILD="1")
    done = subprocess.run(cmd, cwd=str(ROOT), check=False, env=env)
    print(f"[session {label}] exit {done.returncode}", flush=True)
    if done.returncode != 0:
        # a hung game cannot save; it is this script's own instance, so drop it before the next one
        subprocess.run(
            [sys.executable, str(ROOT / "driver" / "dev.py"), "stop", "--force-stop"],
            cwd=str(ROOT),
            check=False,
            capture_output=True,
        )
    return done.returncode


def _arg(args: list[str], name: str) -> str | None:
    """``--name=value`` or ``--name value``."""

    for index, item in enumerate(args):
        if item == f"--{name}" and index + 1 < len(args):
            return args[index + 1]
        if item.startswith(f"--{name}="):
            return item.split("=", 1)[1]
    return None


def dump() -> None:
    """Merge ``RESULTS`` into the file on disk (live children and orchestrator are different processes)."""

    OUT.parent.mkdir(parents=True, exist_ok=True)
    merged: dict[str, Any] = {}
    if OUT.exists():
        with __import__("contextlib").suppress(OSError, json.JSONDecodeError):
            merged = json.loads(OUT.read_text(encoding="utf-8"))
    for key, value in RESULTS.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    OUT.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    RESULTS.clear()
    RESULTS.update(merged)


def save(label: str, row: dict[str, Any]) -> None:
    merged: dict[str, Any] = {}
    if OUT.exists():
        with __import__("contextlib").suppress(OSError, json.JSONDecodeError):
            merged = json.loads(OUT.read_text(encoding="utf-8"))
    merged.setdefault("live", {})[label] = row
    OUT.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")


def _option(original: bytes, key: str) -> str | None:
    match = re.search(rb"" + key.encode() + rb":([^\r\n]*)", original)
    return match.group(1).decode() if match else None


def main() -> None:
    args = sys.argv[1:]
    stage = _arg(args, "stage") or "all"
    label = _arg(args, "label") or ""
    labels = {name for name, _values, _kinds in SESSIONS}
    if stage not in ("all", "live"):
        raise SystemExit(f"unknown --stage {stage!r}")
    if stage == "live" and label not in labels:
        raise SystemExit(f"--stage live needs --label in {sorted(labels)}")
    if stage == "live":
        kinds = next(kinds for name, _values, kinds in SESSIONS if name == label)
        row: dict[str, Any] = {"label": label, "kinds": list(kinds)}
        try:
            row = stage_live(label, kinds)
            row["kinds"] = list(kinds)
            row["ok"] = True
        except SessionHung as exc:
            row.update({"ok": False, "hung": str(exc)[:200]})
            raise
        finally:
            save(label, row)
        print(f"live {label}: ok", flush=True)
        return

    # Recursion guard: the exec child of ``dev.py run`` must never orchestrate again
    # (a stage parsed as "all" inside a session would relaunch the game in a loop).
    if os.environ.get("TLV_PROBE_CHILD"):
        raise SystemExit("refusing to orchestrate from inside a dev.py --exec child")
    if OUT.exists():
        OUT.unlink()
    RESULTS["static_model"] = static_model()
    path = options_path()
    original = path.read_bytes()
    keys = sorted({key for _name, values, _kinds in SESSIONS for key in values})
    RESULTS["options"] = {"keys": keys, "original": {key: _option(original, key) for key in keys}}
    codes: dict[str, int] = {}
    try:
        for name, values, _kinds in SESSIONS:
            for attempt in range(2):
                path.write_bytes(with_options(original, values) if values else original)
                codes[name] = run_session(name)
                if codes[name] == 0:
                    break
                print(f"[session {name}] attempt {attempt + 1} failed; retrying", flush=True)
    finally:
        path.write_bytes(original)
        RESULTS["options"]["restored"] = {key: _option(path.read_bytes(), key) for key in keys}
        RESULTS["session_exit_codes"] = codes
        dump()
    verify()


def _close(got: float, want: float, rel: float) -> bool:
    return abs(got - want) <= rel * max(1e-9, abs(want))


def _mode(rows: list[dict[str, int]] | None) -> int | None:
    return rows[0].get("mode") if rows else None


def verify_look(
    name: str, row: dict[str, Any], sensitivity: float, invert: bool, width: int, height: int
) -> None:
    assert row.get("spot") is not None, (name, "touch never adopted", row)
    assert not row["rejected_spots"], (name, row["rejected_spots"])
    assert _mode(row["mode_before"]) == 2 and _mode(row["mode_after"]) == 2, (
        name,
        row["mode_before"],
        row["mode_after"],
    )
    assert row["hardware_events"] == [0, 0], (
        name,
        "hardware input during the gesture",
        row["hardware_events"],
    )
    assert row["control_w"] == width and row["window"] == [width, height], (name, row["control_w"])
    assert row["lost"] == 0, (name, row["lost"])
    k = k_of(sensitivity)[1]
    event_x, event_y = turn_event(row["dx"], row["dy"], width, height, invert)
    peak = row["slot14_peak"]
    assert peak["a2"] == 0 and peak["a3"] == 0, (name, peak)
    # slot 14 entry: the accumulators hold k * event exactly
    assert _close(peak["A"][1], event_x * k, 3e-6), (name, peak["A"][1], event_x * k)
    assert _close(peak["A"][0], event_y * k, 3e-6), (name, peak["A"][0], event_y * k)
    # the next slot 14 call enters with the previous output: T = 0.4 * |A|^1.2 exactly
    after_peak = row["slot14_after_peak"]
    assert after_peak is not None, (name, "no slot 14 hit after the peak")
    for axis in (0, 1):
        if abs(peak["A"][axis]) > 1e-9:
            assert _close(after_peak["T"][axis], slot14(peak["A"][axis], 0), 2e-5), (
                name,
                axis,
                after_peak,
            )
    # per-tick nominal turn 0.15 * T, and the measured sum of g = turn arguments / nominal
    row["tick_turn"] = [0.15 * after_peak["T"][0], 0.15 * after_peak["T"][1]]
    row["g_sum"] = [
        row["turn_sum"][axis] / row["tick_turn"][axis]
        if abs(row["tick_turn"][axis]) > 1e-9
        else None
        for axis in (0, 1)
    ]
    assert 4 <= row["turn_frames"] <= 12, (name, row["turn_frames"])
    for axis in (0, 1):
        if row["g_sum"][axis] is not None:
            assert 0.75 <= row["g_sum"][axis] <= 1.15, (
                name,
                axis,
                row["g_sum"],
            )  # where the frames fall
        else:
            assert abs(row["turn_sum"][axis]) < 1e-6, (name, row["turn_sum"])
    assert abs(row["d_yaw"] - row["turn_sum"][1]) <= 0.02 * max(1.0, abs(row["turn_sum"][1])), (
        name,
        row["d_yaw"],
        row["turn_sum"],
    )
    # d_pitch = -turn.x unless the 89.9 clamp is hit
    wanted_pitch = -row["turn_sum"][0]
    if wanted_pitch <= 89.9 - row["before"]["pitch"] + 0.05:
        assert abs(row["d_pitch"] - wanted_pitch) <= 0.02 * max(1.0, abs(wanted_pitch)), (
            name,
            row["d_pitch"],
        )
    else:
        assert abs(row["after"]["pitch"] - 89.9) < 1e-3, (name, row["after"])


def verify() -> None:
    dump()
    live = RESULTS["live"]
    missing = [name for name, _values, _kinds in SESSIONS if not live.get(name, {}).get("ok")]
    assert not missing, f"live sessions failed: {missing} {RESULTS.get('session_exit_codes')}"
    assert RESULTS["options"]["original"] == RESULTS["options"]["restored"], RESULTS["options"]
    for name, _values, _kinds in SESSIONS:
        row = live[name]
        assert not row["touch_failures"], (name, row["touch_failures"])
        assert row.get("foreground_is_game"), (name, "game window was not in the foreground")
        assert row["legacy_inject_touch_input"]["ret"] != 0, (
            name,
            row["legacy_inject_touch_input"],
        )
        assert (row.get("set_after_wake") or {}).get("controls") == 22, (
            name,
            row.get("set_after_wake"),
        )
    width, height = live["base"]["window"]
    ratio = 2.0**1.2
    g_sums: list[float] = []

    def collect(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            g_sums.extend(g for g in row["g_sum"] if g is not None)

    # ---- displacement nonlinearity on the per-tick nominal turn 0.15 * T (T measured in slot 14):
    # turn(2d) / turn(d) = 2^1.2 on both axes
    base = {(g["dx"], g["dy"]): g for g in live["base"]["look"]}
    for g in base.values():
        verify_look("base", g, 0.5, False, width, height)
    collect(list(base.values()))
    yaw = {key[0]: g["tick_turn"][1] for key, g in base.items() if key[1] == 0}
    pitch = {key[1]: -g["tick_turn"][0] for key, g in base.items() if key[0] == 0}
    assert _close(yaw[200] / yaw[100], ratio, 2e-4), yaw
    assert _close(yaw[100] / yaw[50], ratio, 2e-4), yaw
    assert _close(yaw[400] / yaw[100], 4.0**1.2, 2e-4), yaw
    assert _close(pitch[200] / pitch[100], ratio, 2e-4), pitch
    assert _close(pitch[100] / pitch[50], ratio, 2e-4), pitch
    assert _close(pitch[100] / yaw[100], ((2.0 / height) / (4.0 / width)) ** 1.2, 4e-4), (
        pitch[100],
        yaw[100],
    )
    assert _close(yaw[100], look_degrees(100, width, 0.5), 2e-4), (
        yaw[100],
        look_degrees(100, width, 0.5),
    )

    # ---- sensitivity: v = 0.81 (1.1 S)^0.6125, turn proportional to (0.15 + 0.6 v)^3.6
    sens = {(g["dx"], g["dy"]): g for g in live["sens08"]["look"]}
    for g in sens.values():
        verify_look("sens08", g, 0.8, False, width, height)
    collect(list(sens.values()))
    sens_yaw = sens[100, 0]["tick_turn"][1]
    inner = lambda value: 0.15 + 0.6 * derived_sensitivity(value)  # noqa: E731
    expected = (inner(0.8) / inner(0.5)) ** 3.6
    assert _close(sens_yaw / yaw[100], expected, 5e-4), (sens_yaw / yaw[100], expected)
    assert _close(sens[200, 0]["tick_turn"][1] / sens_yaw, ratio, 2e-4)
    assert _close(
        sens[100, 0]["slot14_peak"]["A"][1] / base[100, 0]["slot14_peak"]["A"][1],
        k_of(0.8)[1] / k_of(0.5)[1],
        1e-5,
    )

    # ---- inverted Y: f = (-invert)|1 flips the pitch event, the yaw event is untouched
    inv = {(g["dx"], g["dy"]): g for g in live["invert"]["look"]}
    for g in inv.values():
        verify_look("invert", g, 0.5, True, width, height)
    collect(list(inv.values()))
    assert _close(inv[0, 100]["slot14_peak"]["A"][0], -base[0, 100]["slot14_peak"]["A"][0], 1e-6)
    assert _close(inv[100, 0]["slot14_peak"]["A"][1], base[100, 0]["slot14_peak"]["A"][1], 1e-6)
    assert _close(
        inv[0, 100]["tick_turn"][0], pitch[100], 5e-4
    )  # pitch event flipped: turn.x is now +
    assert _close(inv[100, 0]["tick_turn"][1], yaw[100], 5e-4)
    assert _close(inv[200, 0]["tick_turn"][1], yaw[200], 5e-4)
    assert inv[0, 100]["d_pitch"] < 0 < base[0, 100]["d_pitch"]

    # ---- window width: x by W, y by H
    narrow = {(g["dx"], g["dy"]): g for g in live["base"]["narrow"]["look"]}
    for g in narrow.values():
        verify_look("narrow", g, 0.5, False, 1280, 720)
    collect(list(narrow.values()))
    assert _close(
        narrow[100, 0]["slot14_peak"]["A"][1], 2.0 * base[100, 0]["slot14_peak"]["A"][1], 1e-6
    )
    assert _close(narrow[100, 0]["tick_turn"][1], yaw[200], 5e-4)
    assert _close(narrow[0, 100]["slot14_peak"]["A"][0], k_of(0.5)[1] * (-200.0 / 720.0), 1e-6)
    assert _close(-narrow[0, 100]["tick_turn"][0], pitch[100] * ((1494.0 / 720.0) ** 1.2), 3e-3)
    assert abs(narrow[0, 100]["after"]["pitch"] - 89.9) < 1e-3, narrow[0, 100][
        "after"
    ]  # pitch clamp
    restored = live["base"]["narrow"]["look_restored_100"]
    verify_look("restored", restored, 0.5, False, width, height)
    collect([restored])
    assert restored["control_w"] == width and _close(restored["tick_turn"][1], yaw[100], 5e-4)

    # ---- hotbar_only_touch: no touch look; mouse events while a touch holds InputMode::Touch take
    # the linear branch with the pitch scaled by 0.7 (key 3 = the gamepad sensitivity entry)
    hot = live["hotbar"]["hotbar"]
    assert all(
        g["spot"] is None and len(g["rejected_spots"]) == len(LOOK_SPOTS) for g in hot["touch_look"]
    ), hot["touch_look"]
    held = hot["mouse_touch_held"]
    for g in held:
        assert _mode(g["mode_held"]) == 2 and _mode(g["mode_before"]) == 2, g
        assert len(g["turns"]) == 1, (
            g["dx"],
            g["dy"],
            g["turns"],
        )  # linear: one turn per tick, no burst
        assert g["hardware_events"] == [0, 0]
    both, only_x, only_y = held
    assert _close(abs(both["turn_sum"][0]) / both["turn_sum"][1], 0.7, 1e-4), both
    assert _close(both["d_yaw"], both["turn_sum"][1], 1e-4)
    assert _close(both["d_pitch"], -both["turn_sum"][0], 1e-4)
    assert (
        _close(only_x["turn_sum"][1], both["turn_sum"][1], 1e-5)
        and abs(only_x["turn_sum"][0]) < 1e-6
    )
    assert (
        _close(-only_y["turn_sum"][0], abs(both["turn_sum"][0]), 1e-5)
        and abs(only_y["turn_sum"][1]) < 1e-6
    )
    gamepad_key_k = both["turn_sum"][1] * width / (0.3 * 100.0)
    alone = hot["mouse_no_touch"][0]
    assert _mode(alone["mode_after"]) == 1, alone
    assert _close(abs(alone["turn_sum"][0]) / alone["turn_sum"][1], 1.0, 1e-5), alone
    assert _close(alone["turn_sum"][1], 0.3 * k_of(0.5)[1] * 100.0 / width, 1e-5), (
        alone
    )  # plain mouse formula
    assert (
        gamepad_key_k > k_of(0.5)[1] * 1.2
    )  # key 3 reads the gamepad curve, not the mouse/touch one

    # ---- static joystick (ctrl_staticJoystick=1): dead zone 25, then (d-25)/(R-25) + 0.3
    joy = live["joy"]["joystick"]
    cx = joy["origin"][0]
    assert _close(cx, 0.15 * width, 2e-3), joy["origin"]
    rows = {(r["axis"], r["dist"]): r for r in joy["samples"]}
    for axis in ("y+", "x+", "diag"):
        assert (
            rows[axis, 12]["held"]["move_x"] == 0.0 and rows[axis, 12]["held"]["move_y"] == 0.0
        ), rows[axis, 12]
    fit = joy["fit"]
    assert _close(1.0 / fit["slope"], width / 8.0, 0.02), fit  # R - 25 = W/8
    assert _close(fit["intercept"], 0.3 - 25.0 * fit["slope"], 0.02), fit  # dead zone 25, lift 0.3
    for dist in (40, 80, 120, 160, 200, 240):
        ymag = abs(rows["y+", dist]["held"]["move_y"])
        xmag = abs(rows["x+", dist]["held"]["move_x"])
        assert _close(xmag, ymag, 0.01), (dist, xmag, ymag)
        assert _close(ymag, joystick_axial(dist, 25.0 + 1.0 / fit["slope"]), 0.015), (dist, ymag)
        assert (
            abs(rows["y+", dist]["held"]["move_x"]) < 0.01
            and abs(rows["x+", dist]["held"]["move_y"]) < 0.01
        )
        diag = rows["diag", dist]["held"]
        dmag = (diag["move_x"] ** 2 + diag["move_y"] ** 2) ** 0.5
        assert ymag <= dmag <= 1.0 + 1e-6, (
            dist,
            ymag,
            dmag,
        )  # mixed directions are boosted, never above 1
    sprint = joy["sprint_zone"]
    two = joy["two_fingers"]
    # sprint ring (ctrl_sprintonmovement=1): past 1.05 R the stick clamps to 1 and auto-sprint latches
    assert sprint and joy["radius_fit"] * 1.05 < sprint[0]["dist"], (sprint, joy["radius_fit"])
    assert all(
        r["held"]["sprint"] and _close(abs(r["held"]["move_y"]), 1.0, 1e-3) for r in sprint
    ), sprint
    # two fingers in one frame: the stick keeps its 160 px forward vector while the right finger
    # delivers the 100 px Turn event (accumulator exact); the applied yaw depends on how many
    # frames fall into that tick (sum of g), so it is only bounded
    assert _close(two["held"]["move_y"], abs(rows["y+", 160]["held"]["move_y"]), 0.02), two
    assert _close(two["A"][1], k_of(0.5)[1] * 400.0 / width, 3e-6), two
    assert 0.6 * yaw[100] <= two["d_yaw"] <= 1.2 * yaw[100], (two, yaw[100])
    assert two["hardware_events"] == [0, 0], two
    # ctrl_usetouchjoypad=1 does not select a D-pad layout: same control set, no directional cells
    assert live["dpad"]["set_after_wake"]["classes"] == live["base"]["set_after_wake"]["classes"]
    assert live["dpad"]["dpad"]["cells"] == {} and len(live["dpad"]["dpad"]["scan"]) == 110

    results = {
        "tick_turn_yaw_px": {dx: round(value, 6) for dx, value in sorted(yaw.items())},
        "tick_turn_pitch_px": {dy: round(value, 6) for dy, value in sorted(pitch.items())},
        "yaw_ratio_200_100": yaw[200] / yaw[100],
        "yaw_ratio_100_50": yaw[100] / yaw[50],
        "yaw_ratio_400_100": yaw[400] / yaw[100],
        "pitch_ratio_200_100": pitch[200] / pitch[100],
        "pitch_ratio_100_50": pitch[100] / pitch[50],
        "raw_turn_sum_yaw_px": {
            key[0]: round(g["turn_sum"][1], 6) for key, g in base.items() if key[1] == 0
        },
        "raw_turn_sum_pitch_px": {
            key[1]: -round(g["turn_sum"][0], 6) for key, g in base.items() if key[0] == 0
        },
        "g_sum_range": [min(g_sums), max(g_sums)],
        "g_sum_base": {
            f"{dx},{dy}": [None if v is None else round(v, 4) for v in base[dx, dy]["g_sum"]]
            for dx, dy in base
        },
        "sensitivity_tick_turn_100px_sens0.8": sens_yaw,
        "sensitivity_ratio_0.8_0.5": sens_yaw / yaw[100],
        "invert_tick_turn": [[round(v, 6) for v in g["tick_turn"]] for g in live["invert"]["look"]],
        "invert_d_yaw_pitch": [[g["d_yaw"], g["d_pitch"]] for g in live["invert"]["look"]],
        "base_d_yaw_pitch": [[g["d_yaw"], g["d_pitch"]] for g in live["base"]["look"]],
        "narrow_tick_turn": [
            [round(v, 6) for v in g["tick_turn"]] for g in live["base"]["narrow"]["look"]
        ],
        "narrow_over_wide_100px": narrow[100, 0]["tick_turn"][1] / yaw[100],
        "hotbar_turn_sum": [[g["dx"], g["dy"], g["turn_sum"]] for g in held],
        "hotbar_pitch_over_yaw": abs(both["turn_sum"][0]) / both["turn_sum"][1],
        "hotbar_key3_k": gamepad_key_k,
        "mouse_no_touch": [alone["turn_sum"], [alone["d_yaw"], alone["d_pitch"]]],
        "joystick": {
            "origin": joy["origin"],
            "fit": fit,
            "radius": joy["radius_fit"],
            "axial": [[d, round(m, 4)] for d, m in joy["axial"]],
            "diag": [
                [r["dist"], round((r["held"]["move_x"] ** 2 + r["held"]["move_y"] ** 2) ** 0.5, 4)]
                for r in joy["samples"]
                if r["axis"] == "diag"
            ],
            "sprint": [
                (r["dist"], r["held"]["sprint"], round(r["held"]["move_y"], 4)) for r in sprint
            ],
            "two_fingers": two,
        },
        "dpad": {
            "classes": live["dpad"]["set_after_wake"]["classes"],
            "cells": live["dpad"]["dpad"]["cells"],
            "scanned": len(live["dpad"]["dpad"]["scan"]),
        },
        "legacy_inject_touch_input": {
            name: row["legacy_inject_touch_input"] for name, row in live.items()
        },
    }
    print("VERIFY " + json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
