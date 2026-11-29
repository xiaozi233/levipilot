"""Gamepad sticks (static model + runtime option tables) and the touch joystick's shaping, sprint
timing and dynamic origin (1.26.51.01).

    py -3.11 verify_stick_joystick.py                     # all sessions, then verify (needs LEVIPILOT_VERSION_DIR)
    py -3.11 verify_stick_joystick.py --only=dynamic      # a subset of the sessions
    py -3.11 verify_stick_joystick.py --stage=live --label=static  # inside the session (env SJ_PROBE_CHILD=1)
    py -3.11 verify_stick_joystick.py --stage=model       # the static model's self-check only (no game)
    py -3.11 verify_stick_joystick.py --stage=verify      # re-checks the saved raw data only
    py -3.11 verify_stick_joystick.py --restore-backup    # (or --accept-current) settle a leftover backup

No gamepad is attached to this machine: every gamepad number below is read from the binary
(``static_model``), never measured.  The live part only reads what the game holds in memory
(the per-mode sensitivity options, the ``GamePadMapper`` mapping tables) and drives the *touch*
joystick with the synthetic pointer channel of the previous case (``verify_touch_live.py``,
imported; input lock **off**).

Four VA hooks are installed once per session, all on functions whose arguments are integers:
``TouchMoveAndTurnInteractControl::$tick`` (``rcx`` = control; 128 bytes of its state are copied on
every hit), look-handler slot 14 (``rcx`` leads to the client, its input handler and ``GuiData``),
``Options::getMaxFrameRate`` (``rcx`` = ``Options*``) and the screen-fit helper ``0x14434EAF0``
(``r8`` = the rectangle an area lambda just built, copied on sampled hits).  The gamepad mapping
tables are reached by pointer reads through the input handler's mapper vector.

The run occupies the machine: a session is launched only after ``IDLE_REQUIRED_S`` seconds without
keyboard/mouse input, and the moment real input arrives, the game loses the foreground or
``out/stick-joystick-STOP`` appears, the live stage stops injecting and exits (code 3).  Every
pointer frame is refused unless the game is the foreground window and owns the contact point.
The ``options.txt`` bytes as found are kept in ``out/stick-joystick-options.orig`` until the
byte-for-byte restore at the end has been verified.

Sessions:

* ``static`` (``ctrl_staticJoystick:1``, ``ctrl_sprintonmovement:1``): the runtime option tables
  (``0x183`` / ``0x18D`` per input mode) and the gamepad mapping tables, the joystick output on both
  axes, the 45° / 30° / 60° diagonals, the sprint-zone boundary (a scan across ``1.05 R``), the
  latency from "finger enters the sprint zone" to ``state.input.sprint``, step holds of increasing
  length, and what happens when the finger drops back below the zone.
* ``dynamic`` (``ctrl_staticJoystick:0``): three landing points inside the joystick half of
  ``mArea()``, each dragged radially; a long drag followed by a further drag (does the origin
  follow?); a drag that leaves ``mArea()``; a landing point in the look half; the 25 px dead zone from
  both sides.
* ``gamepad`` (``ctrl_sensitivity2_gamepad:0.8``) and ``invert`` (``ctrl_invertmouse_gamepad:1``):
  the runtime tables only - whether the stored gamepad slider reaches the key-3 derived entry, and
  whether the option flips the turn stick's y axis in the mapping.

Raw data: ``out/stick-joystick-1.26.51.01.json`` (merged per session label).
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import re
import struct
import subprocess
import sys
import threading
import time
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "driver").is_dir())
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PREV = ROOT / "skills/bedrock-re/findings/1.26.51.01/cases/touch-live-verify-12651/probes"
sys.dont_write_bytecode = True  # never leave __pycache__ in the previous case
sys.path.insert(0, str(PREV))

import verify_touch_live as vt  # noqa: E402  (synthetic pointer channel + Live plumbing)

OUT = ROOT / "out" / "stick-joystick-1.26.51.01.json"
IMAGE_BASE = 0x140000000
WORLD = vt.WORLD
CHILD_MARK = "SJ_PROBE_CHILD"
VA_OPTIONS_GET_MAX_FRAMERATE = (
    0x142113D60  # Options::getMaxFrameRate(): rcx = Options*, once a frame
)
VA_GAMEPAD_VTABLE = 0x14E758EA0  # GamePadMapper: reached through InputHandler::mInputDeviceMappers
VA_AREA_FIT = 0x14434EAF0  # fits a RectangleArea into the screen; r8 = the area a lambda just built
OPTION_TABLE = 0x10  # Options: Option* table indexed by OptionID (Options::get)
OPTION_IDS = {  # sensitivity 0x183 (raw slider), 0x18D (derived); invert Y 0x185; spyglass 0x256
    "sensitivity_raw_0x183": 0x183,
    "invert_y_0x185": 0x185,
    "sensitivity_derived_0x18d": 0x18D,
    "spyglass_damping_0x256": 0x256,
}
LAYOUT_OPTION_IDS = {  # read by the default-move-stick-area lambda 0x14436FD00
    "frame_a_0x0fe": 0x0FE,
    "frame_b_0x101": 0x101,
    "stick_x_0x286": 0x286,
    "stick_y_0x287": 0x287,
    "stick_size_0x288": 0x288,
}
# --- gamepad front end (all [代码]/[常量], read from the binary) ---
PAD_AXIS_DEADZONE = (
    0.2395397971868515  # 0x3E7549EB @ 0x14E6A5658 (= 7849 / 32767): left stick, per axis
)
PAD_RADIAL_DEADZONE = 0.3977629840373993  # 0x3ECBA797 @ 0x14E6A565C: right stick, radial
PAD_TURN_GAIN = (
    0.45  # 0x14E758C30: GameControllerMapper::$tick multiplies the turn stick by dt * 0.45
)
PAD_DIGITAL_REPEAT_S = 0.2  # 0x14E69E280: TurnUp/Down/Left/Right repeat while |axis| > 0.3
PAD_DIGITAL_THRESHOLD = 0.3  # 0x14E758C38 / -0.3 @ 0x14E758C3C
PAD_DIGITAL_RESET_SQ = 0.04  # 0x14E758C34: |stick|^2 below this restarts the repeat timer
# OptionID 0x18D (derived sensitivity) is built by 0x14091F240 with the default 0x3F20C49C
# (0x1420E84FE): the value getGameSensitivity(key) returns when the per-mode table has no entry.
SENS_DERIVED_DEFAULT = 0.628000020980835
# --- touch joystick ---
JOY_DEADZONE = 25.0  # 0x14E758C10
JOY_SPRINT_RING = 1.05  # 0x14E76CD6C: sprint button down while dist > 1.05 * R
JOY_LIFT = 0.3  # 0x14E758C38: calibrateMoveDelta
# TouchMoveAndTurnInteractControl fields (binary offsets; the hook copies 0x538..0x5B8)
CTRL_SNAPSHOT = 0x538
CTRL = {
    "turn_interact_button_0x530": (0x530, "i32"),
    "tap_button_0x534": (0x534, "i32"),
    "hold_button_0x538": (0x538, "i32"),
    "sprint_button_0x53c": (0x53C, "i32"),
    "move_initialized_0x540": (0x540, "u8"),
    "turn_state": (0x544, "i32"),
    "alt_turn_state": (0x548, "i32"),
    "move_state": (0x54C, "i32"),
    "turn_pointer": (0x550, "i32"),
    "alt_turn_pointer": (0x554, "i32"),
    "move_pointer": (0x558, "i32"),
    "hold_pointer": (0x55C, "i32"),
    "previous_active_pointer": (0x560, "i32"),
    "start_turn_time": (0x568, "f64"),
    "start_alt_turn_time": (0x570, "f64"),
    "start_move_time": (0x578, "f64"),
    "unused_0x580": (0x580, "i64"),
    "unused_0x588": (0x588, "i64"),
    "hold_gesture": (0x590, "u8"),
    "rollback_action_pointer": (0x591, "u8"),
    "move_xy": (0x594, "2f32"),
    "turn_xy": (0x59C, "2f32"),
    "alt_turn_xy": (0x5A4, "2f32"),
    "move_origin": (0x5AC, "2f32"),
}
# std::function members of the control: [off] is _Ptr (points at the impl; vtable slot 2 = _Do_call)
CTRL_FUNCTIONS = {
    "area": 0x40,
    "condition": 0xA8,
    "is_left_handed": 0xE8,
    "flag_0x128": 0x128,
    "alt_stick_enabled": 0x1A8,
    "static_joystick": 0x228,
    "default_move_stick_area": 0x2A8,
    "default_alt_stick_area": 0x2E8,
    "inactive_areas": 0x328,
    "show_action_button": 0x3E8,
    "sprint_on_movement": 0x428,
    "is_input_sprinting": 0x468,
    "client_active_pointer": 0x4A8,
    "flag_0x4e8": 0x4E8,
    "inactive_area_0x528": 0x528,
}
SESSIONS: tuple[tuple[str, dict[str, str], tuple[str, ...]], ...] = (
    (
        "static",
        {"ctrl_staticJoystick": "1", "ctrl_sprintonmovement": "1"},
        ("runtime", "shape", "sprint"),
    ),
    (
        "dynamic",
        {"ctrl_staticJoystick": "0", "ctrl_sprintonmovement": "0"},
        ("runtime", "dynamic"),
    ),
    (
        "gamepad",
        {"ctrl_sensitivity2_gamepad": "0.8"},
        ("runtime",),
    ),
    (
        "invert",
        {"ctrl_invertmouse_gamepad": "1"},
        ("runtime",),
    ),
)
OPTION_KEYS = (
    "ctrl_staticJoystick",
    "ctrl_sprintonmovement",
    "ctrl_sensitivity2_gamepad",
    "ctrl_invertmouse_gamepad",
)
# shape session: distances in px from the static centre (finger down = backward, up = forward)
SHAPE_AXIAL = (30, 60, 120, 180, 240)
SHAPE_DIAG = (80, 160, 240)
SHAPE_ANGLES = (30.0, 45.0, 60.0, 135.0)
# sprint session: scan distances around 1.05 R (R = 249.17 px at 2560x1494), holds in seconds
SPRINT_SCAN = (200, 230, 245, 252, 256, 258, 260, 261, 262, 263, 264, 266, 270, 285)
SPRINT_STEPS = (0.02, 0.04, 0.06, 0.08, 0.10, 0.15, 0.20, 0.30, 0.50)
SPRINT_INSIDE = 220  # below the sprint ring but well above the dead zone
SPRINT_ZONE = 285  # above the ring
IDLE_REQUIRED_S = 8.0  # a session may launch the game only after this long without input
MAX_IDLE_WAIT_S = 1800.0
MAX_INTERRUPTIONS = 4
EXIT_INTERRUPTED = 3
STOP_FILE = ROOT / "out" / "stick-joystick-STOP"
BACKUP = ROOT / "out" / "stick-joystick-options.orig"
RECENTER_BLOCKS = 6.0  # walk the player back home beyond this distance (no touch is held then)
# landing points inside the joystick half (x <= centre x = 384) of the control area
# [10.25, 757.75] x [448.5, 1196] at 2560x1494, each with three drags that stay inside the area
DYNAMIC_POINTS: tuple[tuple[tuple[float, float], tuple[tuple[float, float], ...]], ...] = (
    ((120.0, 700.0), ((0.0, -120.0), (141.0, 141.0), (-60.0, 0.0))),
    ((300.0, 1050.0), ((0.0, -120.0), (-141.0, 141.0), (120.0, -80.0))),
    ((80.0, 1150.0), ((0.0, -120.0), (141.0, -141.0), (-60.0, -60.0))),
)

vt.user32.WindowFromPoint.restype = wt.HWND
vt.user32.WindowFromPoint.argtypes = [wt.POINT]
vt.user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]


# --------------------------------------------------------------------------- static model


def f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def pad_axis(raw: float, deadzone: float = PAD_AXIS_DEADZONE) -> float:
    """GameControllerHandler_GameCore::normalizeAxis (0x14008E4D0; xmm1 = raw, xmm2 = deadzone).

    ``|raw| < deadzone -> 0``; otherwise ``sign(raw) * (|raw| - deadzone) / (1 - deadzone)``.
    """

    raw, deadzone = f32(raw), f32(deadzone)
    magnitude = f32(abs(raw))
    if magnitude < deadzone:  # cmpltss / andnps: the scaled value is masked out entirely
        return 0.0
    scaled = f32(f32(raw / magnitude) * f32(magnitude - deadzone))
    return f32(scaled / f32(1.0 - deadzone))


def pad_axes(x: float, y: float, deadzone: float = PAD_RADIAL_DEADZONE) -> tuple[float, float]:
    """normalizeAxes (0x14008E510; rdx = &x, r8 = &y, xmm3 = deadzone): radial, direction kept.

    ``len <= deadzone -> (0, 0)``; otherwise each component ``(v - (v / len) * deadzone) / (1 - deadzone)``.
    """

    x, y, deadzone = f32(x), f32(y), f32(deadzone)
    length = f32(math.sqrt(f32(f32(x * x) + f32(y * y))))
    if deadzone >= length:
        return 0.0, 0.0
    span = f32(1.0 - deadzone)
    out_x = f32(f32(x - f32(f32(x / length) * deadzone)) / span)
    out_y = f32(f32(y - f32(f32(y / length) * deadzone)) / span)
    return out_x, out_y


def pad_turn_event(pos_x: float, pos_y: float, dt: float) -> tuple[float, float]:
    """GameControllerMapper::$tick 0x14034B45E..0x14034B46C: ``lastTurnStickPos * dt * 0.45``."""

    dt = f32(dt)
    return f32(f32(f32(pos_x * dt)) * PAD_TURN_GAIN), f32(f32(f32(pos_y * dt)) * PAD_TURN_GAIN)


def sensitivity_k(v: float) -> float:
    """slot 15 (0x1404B91F0): ``k = 9600 * (0.15 + 0.6 v)^3`` with v = getGameSensitivity(key)."""

    inner = f32(f32(0.6 * f32(v)) + 0.15)
    return f32(9600.0 * f32(f32(inner * inner) * inner))


def pad_look(
    pos_x: float, pos_y: float, dt: float, v: float = SENS_DERIVED_DEFAULT
) -> dict[str, Any]:
    """GamePad per slot-15 call: yaw ``0.3 k x`` and pitch ``0.7 * 0.3 k y`` of the Turn event."""

    event_x, event_y = pad_turn_event(pos_x, pos_y, dt)
    k = sensitivity_k(v)
    yaw = f32(f32(event_x * k) * 0.3)
    pitch = f32(f32(f32(event_y * k) * 0.3) * 0.7)
    return {"event": [event_x, event_y], "k": k, "yaw": yaw, "pitch": pitch}


def joystick_vector(
    x: float, y: float, x0: float, y0: float, radius: float
) -> tuple[float, float, float]:
    """TouchMoveAndTurnInteractControl::$tick 0x140708FCF..0x140709075: ``(dist, mx, my)``.

    ``dist <= 25 -> 0``; otherwise ``unit * (min(dist, R) - 25) / (R - 25)``.
    """

    dx, dy = f32(x - x0), f32(y - y0)
    dist = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    if dist <= JOY_DEADZONE:
        return dist, 0.0, 0.0
    ux, uy = f32(dx / dist), f32(dy / dist)
    span = f32(f32(radius) + -25.0)
    mx, my = ux, uy
    if span > 0.0:
        reach = f32(f32(min(f32(radius), dist)) + -25.0)
        mx, my = f32(f32(ux * reach) / span), f32(f32(uy * reach) / span)
    return dist, mx, my


def calibrate(mx: float, my: float) -> tuple[float, float]:
    """calibrateMoveDelta (0x1407089A0, inlined at 0x14070BDD9..0x14070BE96).

    ``out = -( v * (1 - 0.3 * |u_c|) + 0.3 * u_c )`` per component ``c`` (``v = (mx, my)``,
    ``u = v / |v|``); a zero vector stays zero.  Axial: ``0.7 m + 0.3``; 45 deg: ``0.7879 m + 0.3``.
    """

    mx, my = f32(mx), f32(my)
    if mx == 0.0 and my == 0.0:
        return 0.0, 0.0
    neg_x, neg_y = f32(-mx), f32(-my)
    length = f32(math.sqrt(f32(f32(mx * mx) + f32(my * my))))
    ax = f32(f32(neg_x / length) * JOY_LIFT)
    ay = f32(f32(neg_y / length) * JOY_LIFT)
    out_x = f32(ax - f32(f32(1.0 - abs(ax)) * mx))
    out_y = f32(ay - f32(f32(1.0 - abs(ay)) * my))
    return out_x, out_y


def unit_limit(x: float, y: float) -> tuple[float, float]:
    """MoveInput leaf 0x1404495E0: only ``len^2 > 1`` is scaled to unit length."""

    length2 = f32(f32(x * x) + f32(y * y))
    if length2 <= 1.0:
        return x, y
    length = f32(math.sqrt(length2))
    return f32(x / length), f32(y / length)


def joystick_output(x: float, y: float, x0: float, y0: float, radius: float) -> dict[str, Any]:
    dist, mx, my = joystick_vector(x, y, x0, y0, radius)
    raw_x, raw_y = calibrate(mx, my)
    out_x, out_y = unit_limit(raw_x, raw_y)
    return {
        "dist": dist,
        "pre": [mx, my],
        "raw": [raw_x, raw_y],
        "out": [out_x, out_y],
    }


def static_model() -> dict[str, Any]:
    """Self-check of every formula above against the numbers they were read from (no game)."""

    axis = {raw: pad_axis(raw) for raw in (0.0, 0.1, 0.2395398, 0.3, 0.5, 0.75, 1.0, -0.5, -1.0)}
    assert axis[0.0] == 0.0 and axis[0.1] == 0.0 and axis[0.2395398] == 0.0
    assert abs(axis[1.0] - 1.0) < 1e-6 and abs(axis[-1.0] + 1.0) < 1e-6
    assert abs(axis[0.5] - (0.5 - PAD_AXIS_DEADZONE) / (1 - PAD_AXIS_DEADZONE)) < 3e-8
    assert abs(axis[-0.5] + axis[0.5]) < 1e-9  # linear rescale, symmetric, no curve
    radial = {
        "in_deadzone": pad_axes(0.28, 0.28),
        "unit_x": pad_axes(1.0, 0.0),
        "unit_diag": pad_axes(2**-0.5, 2**-0.5),
        "corner": pad_axes(1.0, 1.0),
    }
    assert radial["in_deadzone"] == (0.0, 0.0)  # |(0.28, 0.28)| = 0.396 < 0.3978
    assert abs(radial["unit_x"][0] - 1.0) < 1e-6
    diag_mag = f32(math.sqrt(f32(radial["unit_diag"][0] ** 2) + f32(radial["unit_diag"][1] ** 2)))
    assert (
        abs(diag_mag - 1.0) < 1e-6
    )  # a radial deadzone keeps the direction: diagonal is not faster
    corner_mag = math.hypot(*radial["corner"])
    assert corner_mag > 1.4  # square stick: the corner overshoots; the mapper does not clamp it
    k = sensitivity_k(SENS_DERIVED_DEFAULT)
    assert k == 1403.4873046875, k  # the earlier hotbar_only_touch session measured 1403.4878
    assert sensitivity_k(f32(0.81 * f32(f32(1.1 * 0.5) ** f32(0.6125)))) == 1108.69873046875
    look = pad_look(1.0, 1.0, 1 / 60)
    assert look["event"] == [f32(f32(1 / 60) * 0.45)] * 2
    yaw_rate = f32(look["yaw"] * 60)
    pitch_rate = f32(look["pitch"] * 60)
    assert abs(yaw_rate / 189.4708) - 1 < 1e-6 and abs(pitch_rate / yaw_rate - 0.7) < 1e-6
    radius = 249.1667  # fitted on the earlier joy session; 3R = 747.5 px = (1494 + 1) / 2
    axial = {
        d: joystick_output(384.0, 822.0 + d, 384.0, 822.25, radius)["out"][1]
        for d in (24, 25, 40, 240)
    }
    assert axial[24] == 0.0 and axial[25] == 0.0
    for d in (40, 240):  # axial: 0.7 m + 0.3 with m = (dist - 25) / (R - 25)
        m = (d - 0.25 - 25) / (radius - 25)
        assert abs(axial[d] + (0.7 * m + 0.3)) < 2e-6, (d, axial[d])
    diag = joystick_output(553.0, 991.0, 384.0, 822.25, radius)
    assert math.hypot(*diag["raw"]) > 1.05 and math.hypot(*diag["out"]) <= 1.0000001  # clamped
    old = old_session_check()  # every sample of the earlier session, bit for bit
    assert old["available"] and old["worst"] <= 1.2e-7, old
    return {
        "pad_axis": axis,
        "pad_axes": radial,
        "pad_corner_magnitude": corner_mag,
        "k_default_derived": k,
        "k_from_slider_0.5": sensitivity_k(f32(0.81 * f32(f32(1.1 * 0.5) ** f32(0.6125)))),
        "pad_look_full_deflection_1_frame_60fps": look,
        "pad_yaw_deg_per_s": yaw_rate,
        "pad_pitch_deg_per_s": pitch_rate,
        "joy_axial": axial,
        "joy_diag_240": diag,
        "joy_radius_used": radius,
    }


def old_session_check() -> dict[str, Any]:
    """Every sample of the earlier ``joy`` session (out/touch-live-verify-1.26.51.01.json) must
    reproduce bit-for-bit with one radius; returns the radius and the worst residual."""

    path = ROOT / "out" / "touch-live-verify-1.26.51.01.json"
    if not path.exists():
        return {"available": False}
    data = json.loads(path.read_text(encoding="utf-8"))
    samples = data["live"]["joy"]["joystick"]["samples"]

    def worst(radius: float) -> float:
        error = 0.0
        for row in samples:
            control = row["control"]
            out = joystick_output(*control["move_xy"], *control["move_origin"], radius)["out"]
            held = row["held"]
            error = max(error, abs(out[0] - held["move_x"]), abs(out[1] - held["move_y"]))
        return error

    lo, hi = 240.0, 260.0
    for _ in range(60):
        m1, m2 = lo + (hi - lo) / 3, hi - (hi - lo) / 3
        if worst(m1) < worst(m2):
            hi = m2
        else:
            lo = m1
    radius = (lo + hi) / 2
    return {"available": True, "samples": len(samples), "radius": radius, "worst": worst(radius)}


# --------------------------------------------------------------------------- gates


class InjectionRefused(RuntimeError):
    """The game is not the foreground window or does not own the contact point."""


class SessionInterrupted(RuntimeError):
    """The machine is needed elsewhere: real input, a lost foreground or the stop file."""


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


vt.user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
ctypes.windll.kernel32.GetTickCount.restype = wt.DWORD


def idle_seconds() -> float:
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not vt.user32.GetLastInputInfo(ctypes.byref(info)):
        return -1.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def interruption(hwnd: int) -> str | None:
    if STOP_FILE.exists():
        return "stop file"
    if vt.user32.GetForegroundWindow() != hwnd:
        return "the game is no longer the foreground window"
    if vt.HARDWARE["mouse"] or vt.HARDWARE["key"]:
        return f"real input (mouse {vt.HARDWARE['mouse']}, key {vt.HARDWARE['key']})"
    return None


def wait_for_idle(limit: float) -> bool:
    started = time.monotonic()
    shown = -10.0
    while True:
        if STOP_FILE.exists():
            return False
        idle = idle_seconds()
        if idle >= IDLE_REQUIRED_S:
            return True
        if time.monotonic() - started > limit:
            return False
        if idle - shown >= 5.0:
            print(f"[gate] waiting for an idle machine (last input {idle:.1f} s ago)", flush=True)
            shown = idle
        time.sleep(0.4)


# --------------------------------------------------------------------------- live


def _s32(raw: bytes, off: int) -> int:
    return struct.unpack_from("<i", raw, off - CTRL_SNAPSHOT)[0]


def _f32(raw: bytes, off: int) -> float:
    return struct.unpack_from("<f", raw, off - CTRL_SNAPSHOT)[0]


def _f64(raw: bytes, off: int) -> float:
    return struct.unpack_from("<d", raw, off - CTRL_SNAPSHOT)[0]


def _u8(raw: bytes, off: int) -> int:
    return raw[off - CTRL_SNAPSHOT]


def _i64(raw: bytes, off: int) -> int:
    return struct.unpack_from("<q", raw, off - CTRL_SNAPSHOT)[0]


def _field(raw: bytes, spec: tuple[int, str]) -> Any:
    off, kind = spec
    if kind == "2f32":
        return [_f32(raw, off), _f32(raw, off + 4)]
    return {"i32": _s32, "u8": _u8, "f64": _f64, "i64": _i64}[kind](raw, off)


def _u64_at(raw: bytes, off: int) -> int:
    return struct.unpack_from("<Q", raw, off)[0]


def control_snapshot(hit: dict[str, Any]) -> dict[str, Any] | None:
    raw = vt._hex(hit)
    if len(raw) < 0x80:
        return None
    out: dict[str, Any] = {name: _field(raw, spec) for name, spec in CTRL.items()}
    out["tick"] = int(hit.get("tick") or 0)
    return out


class SafeTouch(vt.Touch):
    """The previous case's synthetic pointer channel with a foreground/owner guard on every frame."""

    def __init__(self, owner: StickLive) -> None:
        super().__init__()
        self.owner = owner

    def frame(self, points: list[tuple[int, int, int, int]]) -> dict[str, Any]:
        for _pointer_id, x, y, _flags in points:
            self.owner.guard(x, y)
        return super().frame(points)

    def legacy_down(self, x: int, y: int) -> dict[str, Any]:
        self.owner.guard(x, y)
        return super().legacy_down(x, y)


class StickLive(vt.Live):
    def __init__(self, client: Any, base: int, hwnd: int, label: str) -> None:
        super().__init__(client, base, hwnd, label)
        self.touch = SafeTouch(self)
        self.options = 0
        self.areas: set[tuple[float, ...]] = set()  # rectangles handed to the screen-fit helper
        self.home: tuple[float, float, float] | None = None
        self.recenters = 0
        self.refused = 0
        self.pids: set[int] = set()
        self.interrupted: str | None = None

    def _watch(self) -> None:
        """Notice input / focus loss within 0.2 s; every later guard and pipe call raises."""

        while self.interrupted is None:
            self.interrupted = interruption(self.hwnd)
            time.sleep(0.2)

    def call(self, function: Any, *args: Any, **kwargs: Any) -> Any:
        if self.interrupted:
            raise SessionInterrupted(self.interrupted)
        return super().call(function, *args, **kwargs)

    def own_point(self) -> None:
        if not self.pids:
            self.pids = vt.game_pids()

    def guard(self, x: int, y: int) -> None:
        """Never inject unless the game is the foreground window and owns the contact point."""

        if self.interrupted:
            raise SessionInterrupted(self.interrupted)
        pid = wt.DWORD()
        hwnd = vt.user32.WindowFromPoint(wt.POINT(x, y))
        vt.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if vt.user32.GetForegroundWindow() != self.hwnd or pid.value not in self.pids:
            self.refused += 1
            raise InjectionRefused(f"({x}, {y}) is not owned by the foreground game window")

    # -- plumbing
    def remember(self, by_tag: dict[str, list[dict[str, Any]]]) -> None:
        rows = by_tag.get("options") or []
        if rows:
            self.options = int((rows[-1].get("args") or [0])[0])
        rows = by_tag.get("slot14") or []
        if rows:
            self.handler = int((rows[0].get("args") or [0])[0])
        for hit in by_tag.get("area_rect") or []:
            raw = vt._hex(hit)
            if len(raw) == 16:  # x0, x1, y0, y1 as the lambda built it (before the screen fit)
                self.areas.add(tuple(round(v, 4) for v in struct.unpack("<4f", raw)))

    def last_snapshot(self, by_tag: dict[str, list[dict[str, Any]]]) -> dict[str, Any] | None:
        for hit in reversed(by_tag.get("move_turn") or []):
            snap = control_snapshot(hit)
            if snap is not None:
                self.control = int((hit.get("args") or [0])[0])
                return snap
        return None

    def recenter(self) -> None:
        """Walk the player home after the joystick moved them (never while a touch is held)."""

        state = self.state()
        feet = (float(state["feet_x"]), float(state["feet_y"]), float(state["feet_z"]))
        if self.home is None:
            self.home = feet
            return
        moved = math.hypot(feet[0] - self.home[0], feet[2] - self.home[2])
        if moved < RECENTER_BLOCKS:
            return
        self.call(self.client.teleport, *self.home)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            state = self.state()
            still = abs(float(state["vx"])) + abs(float(state["vz"])) < 0.05
            near = (
                math.hypot(
                    float(state["feet_x"]) - self.home[0], float(state["feet_z"]) - self.home[2]
                )
                < 1.5
            )
            if state.get("on_ground") and still and near:
                break
            vt.pump(0.05)
        self.recenters += 1

    # -- gestures
    def gesture(
        self,
        start: tuple[float, float],
        steps: list[tuple[tuple[float, float] | None, float]],
        pre: float = 0.15,
    ) -> dict[str, Any]:
        """DOWN at ``start`` (client px), keep ``pre`` s; then for every step UPDATE to its point
        (``None``: stay), keep it refreshed for the given seconds and, *while still holding*, read
        ``state`` and the hook snapshot; finally UP."""

        self.mark()
        x, y = int(self.origin[0] + start[0]), int(self.origin[1] + start[1])
        self.touch.down(0, x, y)
        self.touch.keep([(0, x, y)], pre)
        rows: list[dict[str, Any]] = []
        injected = time.perf_counter()
        for end, hold in steps:
            if end is not None:
                x, y = int(self.origin[0] + end[0]), int(self.origin[1] + end[1])
                self.touch.move(0, x, y)
                injected = time.perf_counter()
            self.touch.keep([(0, x, y)], hold)
            read = time.perf_counter()
            held = self.state()
            by_tag = self.drain()
            self.remember(by_tag)
            rows.append(
                {
                    "to": [x - self.origin[0], y - self.origin[1]],  # client px
                    "hold_s": hold,
                    "held_after_s": round(read - injected, 4),
                    "read_s": round(time.perf_counter() - read, 4),
                    "tick": held.get("tick"),
                    "held": vt._input(held),
                    "control": self.last_snapshot(by_tag),
                }
            )
        self.touch.up(0, x, y)
        vt.pump(0.35)
        after = self.state()
        by_tag = self.drain()
        self.remember(by_tag)
        return {
            "from": [round(start[0], 2), round(start[1], 2)],
            "steps": rows,
            "after": vt._input(after),
            "control_after": self.last_snapshot(by_tag),
            "window": [self.width, self.height],
            "lost": self.lost,
        }

    def drag(
        self, start: tuple[float, float], end: tuple[float, float], hold: float, pre: float = 0.15
    ) -> dict[str, Any]:
        return self.gesture(start, [(end, hold)], pre)

    def hold(self, start: tuple[float, float], seconds: float = 0.25) -> dict[str, Any]:
        return self.gesture(start, [(None, seconds)], pre=0.0)

    def poll_sprint(
        self, start: tuple[float, float], end: tuple[float, float], window: float
    ) -> dict[str, Any]:
        """Jump into the sprint zone and poll ``state`` every ~10 ms while the contact is refreshed."""

        self.mark()
        x, y = int(self.origin[0] + start[0]), int(self.origin[1] + start[1])
        self.touch.down(0, x, y)
        self.touch.keep([(0, x, y)], 0.15)
        before = self.state()
        x, y = int(self.origin[0] + end[0]), int(self.origin[1] + end[1])
        injected = time.perf_counter()
        self.touch.move(0, x, y)
        rows: list[dict[str, Any]] = []
        next_read = next_frame = 0.0
        while True:
            now = time.perf_counter() - injected
            if now >= window:
                break
            if now >= next_read:
                sent = time.perf_counter()
                state = self.state()
                rows.append(
                    {
                        "t": round(time.perf_counter() - injected, 4),
                        "latency": round(time.perf_counter() - sent, 4),
                        "tick": state.get("tick"),
                        "input": vt._input(state),
                    }
                )
                next_read = time.perf_counter() - injected + 0.010
            if now >= next_frame:
                self.touch.move(0, x, y)
                next_frame = time.perf_counter() - injected + 0.030
            vt.pump(0.002)
        by_tag = self.drain()
        self.remember(by_tag)
        # game ticks on which the control already saw the contact at the zone point
        zone_ticks = [
            snap["tick"]
            for snap in (control_snapshot(hit) for hit in by_tag.get("move_turn") or [])
            if snap and snap["move_xy"] == [float(x - self.origin[0]), float(y - self.origin[1])]
        ]
        self.touch.up(0, x, y)
        vt.pump(0.4)
        after = self.state()
        return {
            "from": list(start),
            "to": [x - self.origin[0], y - self.origin[1]],  # client px
            "tick_before": before.get("tick"),
            "rows": rows,
            "first_true": next((row for row in rows if row["input"].get("sprint")), None),
            "zone_ticks": zone_ticks[:4],
            "after": vt._input(after),
            "lost": self.lost,
        }

    # -- runtime tables (reads only; nothing in the game is called or written)
    def option_tail(self, option_id: int) -> int:
        """The option a getter chain ends on: parent(+8)->(+0x238), like 0x140FB5BA0."""

        pointer = vt._u64(self.client, self.options + OPTION_TABLE + option_id * 8)
        hops = 0
        while pointer and hops < 8:
            holder = vt._u64(self.client, pointer + 8)
            follow = vt._u64(self.client, holder + 0x238) if holder else 0
            if not follow:
                break
            pointer, hops = follow, hops + 1
        return pointer

    def option_value(self, option_id: int) -> dict[str, Any] | None:
        """A plain option: bounds +0x10/+0x14 and the value +0x18 (float, int and raw bits)."""

        pointer = self.option_tail(option_id)
        raw = vt._read(self.client, pointer, 0x20) if pointer else b""
        if len(raw) != 0x20:
            return None
        lo, hi, bits = struct.unpack_from("<ffI", raw, 0x10)
        return {
            "vtable": hex(_u64_at(raw, 0) - self.base + IMAGE_BASE),
            "bound_10": lo,
            "bound_14": hi,
            "value_float": struct.unpack("<f", struct.pack("<I", bits))[0],
            "value_int": struct.unpack("<i", struct.pack("<I", bits))[0],
            "value_bits": hex(bits),
        }

    def per_mode_option(self, option_id: int) -> dict[str, Any] | None:
        """An option with a per-input-mode table (head +0x20, size +0x28, mask +0x48; nodes: key
        +0x10, value +0x14).  A getter returns the entry for its key when one exists, otherwise the
        sentinel node's +0x14 (``sentinel_14``), which is only meaningful when it was seeded."""

        pointer = self.option_tail(option_id)
        head = vt._read(self.client, pointer, 0x60) if pointer else b""
        if len(head) != 0x60:
            return None if not pointer else {"tail": hex(pointer)}
        out: dict[str, Any] = {"tail": hex(pointer)}
        out["vtable"] = hex(_u64_at(head, 0) - self.base + IMAGE_BASE)
        out["bound_10"], out["bound_14"] = struct.unpack_from("<ff", head, 0x10)
        out["value_18"] = struct.unpack_from("<I", head, 0x18)[0]
        list_head = _u64_at(head, 0x20)
        out["per_mode_size"] = _u64_at(head, 0x28)
        out["per_mode_mask"] = hex(_u64_at(head, 0x48))
        base_raw = vt._read(self.client, list_head, 0x18)
        out["sentinel_14"] = hex(struct.unpack_from("<I", base_raw, 0x14)[0]) if base_raw else None
        entries = []
        for node in self.nodes(list_head):
            raw = vt._read(self.client, node, 0x18)
            if len(raw) != 0x18:
                break
            key, bits = struct.unpack_from("<iI", raw, 0x10)
            entries.append(
                {
                    "key": key,
                    "value": struct.unpack("<f", struct.pack("<I", bits))[0],
                    "bits": hex(bits),
                }
            )
        out["entries"] = entries
        return out

    def nodes(self, list_head: int, limit: int = 64) -> list[int]:
        """MSVC hash-map list walk from the sentinel via ``_Next`` (node +0)."""

        out = []
        node = vt._u64(self.client, list_head) if list_head else 0
        while node and node != list_head and len(out) < limit:
            out.append(node)
            node = vt._u64(self.client, node)
        return out

    def vtable_of(self, obj: int) -> str:
        return hex(vt._u64(self.client, obj) - self.base + IMAGE_BASE)

    def mappers(self) -> list[int]:
        """InputHandler::mInputDeviceMappers (+0x2A0..+0x2A8 of the input handler, 0x140355F4E):
        object pointers, in the order InputHandler::tick polls them."""

        if not self.handler:
            return []
        client = vt._u64(self.client, self.handler + 0x1B8)  # IClientInstance
        handler = vt._u64(self.client, vt._u64(self.client, client + 0x1E0) + 0x18)
        begin, end = vt._u64(self.client, handler + 0x2A0), vt._u64(self.client, handler + 0x2A8)
        if not begin or not 0 < end - begin <= 0x100:
            return []
        return [
            mapper for mapper in (vt._u64(self.client, at) for at in range(begin, end, 8)) if mapper
        ]

    def gamepad(self, mapper: int) -> dict[str, Any]:
        """GameControllerMapper members: mLastTime +0x50, mLastTurnButtonTimeSeconds +0x58,
        mStickTurnData +0x98, mPerIdMappings +0xB0 (per id: stick->direction +0xA0, previous stick
        events +0x168, mapping-changed +0x1A8; all relative to the map node)."""

        raw = vt._read(self.client, mapper, 0x100)
        out: dict[str, Any] = {"mapper": hex(mapper), "vtable": self.vtable_of(mapper)}
        if len(raw) != 0x100:
            return out
        out["mLastTime"] = struct.unpack_from("<d", raw, 0x50)[0]
        out["last_turn_button_time"] = [
            {
                "controller": struct.unpack("<i", vt._read(self.client, node + 0x10, 4))[0],
                "time": struct.unpack("<d", vt._read(self.client, node + 0x18, 8))[0],
            }
            for node in self.nodes(_u64_at(raw, 0x60))
        ]
        out["stick_turn_data"] = []
        begin, end = _u64_at(raw, 0x98), _u64_at(raw, 0xA0)
        for address in range(begin, min(end, begin + 16 * 16), 16):
            row = vt._read(self.client, address, 16)
            if len(row) == 16:
                out["stick_turn_data"].append(
                    {
                        "active": row[0],
                        "pos": list(struct.unpack_from("<ff", row, 4)),
                        "controller": struct.unpack_from("<i", row, 12)[0],
                    }
                )
        out["per_id_size"] = _u64_at(raw, 0xC0)
        out["per_id"] = []
        for node in self.nodes(_u64_at(raw, 0xB8)):
            entry: dict[str, Any] = {
                "controller": struct.unpack("<i", vt._read(self.client, node + 0x10, 4))[0]
            }
            entry["stick_to_direction"] = []
            for item in self.nodes(vt._u64(self.client, node + 0xA0)):
                row = vt._read(self.client, item, 0x28)
                if len(row) != 0x28:
                    break
                entry["stick_to_direction"].append(
                    {
                        "stick": struct.unpack_from("<i", row, 0x10)[0],
                        "direction": row[0x14],
                        "x_axis": struct.unpack_from("<i", row, 0x18)[0],
                        "y_axis": struct.unpack_from("<i", row, 0x1C)[0],
                        "raise_turn_events": row[0x20],
                    }
                )
            entry["previous_stick_events"] = []
            for item in self.nodes(vt._u64(self.client, node + 0x168)):
                row = vt._read(self.client, item, 0x24)
                if len(row) != 0x24:
                    break
                entry["previous_stick_events"].append(
                    {
                        "stick": struct.unpack_from("<i", row, 0x10)[0],
                        "id": struct.unpack_from("<i", row, 0x14)[0],
                        "state": struct.unpack_from("<i", row, 0x18)[0],
                        "x": struct.unpack_from("<f", row, 0x1C)[0],
                        "y": struct.unpack_from("<f", row, 0x20)[0],
                    }
                )
            changed = vt._read(self.client, node + 0x1A8, 1)
            entry["mapping_changed"] = changed[0] if changed else None
            out["per_id"].append(entry)
        return out

    def control_functions(self) -> dict[str, Any]:
        """std::function members of the joystick control: the impl's vtable and ``_Do_call`` (slot 2)
        as static VAs, so the bound lambdas can be read statically afterwards."""

        raw = vt._read(self.client, self.control, 0x560)  # the last member ends at +0x548
        out: dict[str, Any] = {}
        if len(raw) != 0x560:
            return out
        for name, offset in CTRL_FUNCTIONS.items():
            impl = _u64_at(raw, offset)
            table = vt._u64(self.client, impl) if impl else 0
            do_call = vt._u64(self.client, table + 0x10) if table else 0
            out[name] = {
                "funcs_vtable": hex(table - self.base + IMAGE_BASE) if table else None,
                "do_call": hex(do_call - self.base + IMAGE_BASE) if do_call else None,
                "storage": list(struct.unpack_from("<QQ", raw, offset + 8)),
            }
        return out

    def area_rect(self) -> list[float] | None:
        """``mArea()`` (lambda 0x14436C860): the RectangleArea kept at +0x98 of the captured layout
        object (x0, x1, y0, y1)."""

        impl = vt._u64(self.client, self.control + 0x40)
        captured = vt._u64(self.client, impl + 8) if impl else 0
        raw = vt._read(self.client, captured + 0x98, 16) if captured else b""
        return list(struct.unpack("<4f", raw)) if len(raw) == 16 else None

    def gui_data(self) -> dict[str, Any] | None:
        """ClientInstance::getGuiData (0x145DC5760) hands out ``[client+0x650]`` (written to
        out+0x10, which is what the layout lambdas read); the size is the float pair +0x48/+0x4C."""

        if not self.handler:
            return None
        client = vt._u64(self.client, self.handler + 0x1B8)
        gui = vt._u64(self.client, client + 0x650)
        raw = vt._read(self.client, gui + 0x48, 8) if gui else b""
        if len(raw) != 8:
            return None
        width, height = struct.unpack("<ff", raw)
        return {"width": width, "height": height, "client": [self.width, self.height]}

    def runtime(self) -> dict[str, Any]:
        out: dict[str, Any] = {"mode": self.input_mode()}
        out["recorders"] = len(self.hooks)
        readers: tuple[tuple[str, Any], ...] = (
            (
                "options",
                lambda: {
                    **{n: self.per_mode_option(o) for n, o in OPTION_IDS.items()},
                    **{n: self.option_value(o) for n, o in LAYOUT_OPTION_IDS.items()},
                },
            ),
            ("mapper_vtables", lambda: [self.vtable_of(m) for m in self.mappers()]),
            (
                "gamepad",
                lambda: [
                    self.gamepad(m)
                    for m in self.mappers()
                    if self.vtable_of(m) == hex(VA_GAMEPAD_VTABLE)
                ],
            ),
            ("control_functions", self.control_functions),
            ("area_rect", self.area_rect),
            ("gui", self.gui_data),
            ("area_rects_seen", lambda: sorted(self.areas)),
        )
        for name, reader in readers:
            try:
                out[name] = reader()
            except Exception as exc:  # one unreadable table must not cost the others
                out[name] = {"error": repr(exc)}
        return out


# --------------------------------------------------------------------------- session runners


def run_runtime(live: StickLive) -> dict[str, Any]:
    vt.pump(0.6)  # let the sampled Options / GamePadMapper hooks fire a few times
    live.mark()
    vt.pump(0.4)
    live.remember(live.drain())
    if not live.options:
        raise RuntimeError("Options::getMaxFrameRate was not hit; no Options pointer")
    if not live.control:
        raise RuntimeError("TouchMoveAndTurnInteractControl::$tick was not hit; no control pointer")
    return live.runtime()


def centre_of(live: StickLive) -> tuple[float, float]:
    """The static joystick's origin: the centre of ``mArea()`` (read from the hook snapshot)."""

    row = live.drag((384.0, 822.0), (384.0, 900.0), 0.2)
    origin = (row["steps"][0]["control"] or {}).get("move_origin")
    if not origin:
        raise RuntimeError("no control snapshot from the probe drag")
    return float(origin[0]), float(origin[1])


def run_shape(live: StickLive, centre: tuple[float, float]) -> dict[str, Any]:
    out: dict[str, Any] = {"centre": list(centre), "samples": []}
    plan: list[tuple[float, float, float]] = []
    for dist in SHAPE_AXIAL:
        for angle in (90.0, 270.0, 0.0, 180.0):
            plan.append((dist, angle, 0.25))
    for dist in SHAPE_DIAG:
        for angle in SHAPE_ANGLES:
            plan.append((dist, angle, 0.25))
    cx, cy = centre
    for dist, angle, hold in plan:
        rad = math.radians(angle)
        end = (cx + dist * math.cos(rad), cy + dist * math.sin(rad))
        row = live.drag(centre, end, hold)
        row.update({"dist": dist, "angle": angle})
        out["samples"].append(row)
        live.recenter()
        vt.pump(0.2)
    return out


def run_sprint(live: StickLive, centre: tuple[float, float]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    cx, cy = centre
    down = lambda dist: (cx, cy + dist)  # noqa: E731  (finger down = backward)
    out["scan"] = []
    for dist in SPRINT_SCAN:
        row = live.drag(centre, down(dist), 0.3)
        row["dist"] = dist
        out["scan"].append(row)
        live.recenter()
        vt.pump(0.2)
    out["latency"] = live.poll_sprint(centre, down(SPRINT_ZONE), 0.45)
    live.recenter()
    out["steps"] = []
    for hold in SPRINT_STEPS:
        row = live.drag(centre, down(SPRINT_ZONE), hold)
        row["hold"] = hold
        out["steps"].append(row)
        live.recenter()
        vt.pump(0.2)
    out["exit"] = live.gesture(
        centre,
        [
            (down(SPRINT_ZONE), 0.3),  # in the ring: sprint button down
            (down(SPRINT_INSIDE), 0.3),  # back below the ring, still moving
            (down(10.0), 0.3),  # into the dead zone
        ],
    )
    live.recenter()
    return out


def _inside_window(live: StickLive, point: tuple[float, ...]) -> bool:
    return 0 <= point[0] < live.width and 0 <= point[1] < live.height


def outside_point(area: list[float] | None, live: StickLive) -> tuple[float, float] | None:
    """A client point 30 px outside ``mArea()`` (x0, x1, y0, y1) but inside the window, if any."""

    if not area:
        return None
    x0, x1, y0, y1 = area
    for point in ((200.0, y0 - 30.0), (x0 - 30.0, 800.0), (200.0, y1 + 30.0), (x1 + 30.0, 800.0)):
        if _inside_window(live, point):
            return point
    return None


def look_half_point(area: list[float] | None, live: StickLive) -> tuple[float, float] | None:
    """A point in the look half of ``mArea()`` (right of its centre line for a right-handed layout)."""

    if not area:
        return None
    x0, x1, y0, y1 = area
    point = ((x0 + x1) / 2 + x1) / 2, min(max(800.0, y0 + 20.0), y1 - 20.0)
    return point if _inside_window(live, point) else None


def run_dynamic(live: StickLive, area: list[float] | None) -> dict[str, Any]:
    out: dict[str, Any] = {"points": [], "area": area}
    for point, drags in DYNAMIC_POINTS:
        rows = []
        for dx, dy in drags:
            end = (point[0] + dx, point[1] + dy)
            rows.append(live.drag(point, end, 0.3))
            live.recenter()
            vt.pump(0.2)
        out["points"].append({"landing": list(point), "drags": rows})
    # does the origin follow a long drag?  positions of one contact, read while holding
    start = (200.0, 1000.0)
    steps: list[tuple[tuple[float, float] | None, float]] = [
        ((200.0, 700.0), 0.3),  # 300 px: beyond R, output clamped at 1
        ((200.0, 640.0), 0.3),  # 360 px from the landing point
    ]
    outside = outside_point(area, live)
    if outside is not None:
        steps.append((outside, 0.3))  # leaves mArea(): the joystick must let go
    out["outside_point"] = list(outside) if outside else None
    out["follow"] = live.gesture(start, steps)
    live.recenter()
    # a landing point in the look half of mArea() is not a joystick touch
    look = look_half_point(area, live)
    out["look_half_point"] = list(look) if look else None
    out["look_half"] = live.hold(look, 0.25) if look else None
    # the dead zone from both sides (short holds: a still finger turns into "hold" after 0.3 s)
    point = (120.0, 700.0)
    out["dead_zone"] = [
        live.drag(point, (120.0, 680.0), 0.12, pre=0.08),  # 20 px: inside
        live.drag(point, (120.0, 671.0), 0.12, pre=0.08),  # 29 px: just outside
    ]
    return out


def stage_live(label: str, kinds: tuple[str, ...]) -> dict[str, Any]:
    from driver.harness.client import ModClient

    mouse = vt.user32.SetWindowsHookExW(14, vt._ll_mouse, None, 0)
    key = vt.user32.SetWindowsHookExW(13, vt._ll_key, None, 0)
    row: dict[str, Any] = {
        "label": label,
        "static": static_model(),
        "old_session": old_session_check(),
    }
    try:
        with ModClient() as client:
            client.wait_in_world(90.0)
            base = int(client.diag()["module_base"])
            row["module_base_rel"] = hex(base - IMAGE_BASE)
            row["focus_cfg"] = {
                k: v for k, v in client.focus_cfg().items() if k not in ("req_id", "event")
            }
            client.input_lock(False)
            hwnd = vt.find_window(vt.game_pids())
            if not hwnd:
                raise RuntimeError("game window not found")
            live = StickLive(client, base, hwnd, label)
            live.own_point()
            # dev.py focused the game before the exec; if somebody else is at the machine now, leave
            vt.pump(0.6)
            live.interrupted = interruption(hwnd)
            live.guard(*live.screen(0.5, 0.5))
            live.interrupted = None
            vt.HARDWARE["mouse"] = vt.HARDWARE["key"] = 0
            threading.Thread(target=live._watch, name="sj-watch", daemon=True).start()
            live.guard(*live.screen(0.5, 0.5))
            # the four generic slots, once: all four functions take integer arguments only
            live.install(
                "move_turn", vt.VA_MOVE_TURN_TICK, mem_arg=0, mem_offset=CTRL_SNAPSHOT, mem_size=128
            )
            live.install("slot14", vt.VA_SLOT14, sample=16)
            live.install("options", VA_OPTIONS_GET_MAX_FRAMERATE, sample=16)
            # every 7th call: with a fixed number of calls per frame a divisor would alias one caller
            live.install("area_rect", VA_AREA_FIT, sample=7, mem_arg=2, mem_offset=0, mem_size=16)
            try:
                row["touch_api"] = live.touch.open()
                row["window"] = [live.width, live.height]
                row["foreground_is_game"] = vt.user32.GetForegroundWindow() == hwnd
                live.wake(0.7, 0.5)
                row["mode_after_wake"] = live.mode_after_wake
                for kind in kinds:
                    if kind == "runtime":
                        row["runtime"] = run_runtime(live)
                    elif kind in ("shape", "sprint"):
                        centre = row.get("centre") or list(centre_of(live))
                        row["centre"] = list(centre)
                        live.recenter()
                        row[kind] = (
                            run_shape(live, centre) if kind == "shape" else run_sprint(live, centre)
                        )
                    elif kind == "dynamic":
                        live.recenter()
                        row["dynamic"] = run_dynamic(live, live.area_rect())
                row["area_rects_seen"] = sorted(live.areas)
                row["touch_frames"] = live.touch.frames
                row["touch_failures"] = live.touch.failures
                row["lost"] = live.lost
                row["injections_refused"] = live.refused
                row["recenters"] = live.recenters
                row["live_ok"] = True
            finally:
                # An unfocused world is paused and the mod does not answer: do not sit out a timeout
                # per request.  dev.py closes this session's game as soon as the exec returns.
                alive = not live.interrupted or _answers(client)
                live.touch.close()
                for hook in live.hooks.values():
                    if alive:
                        client.request(
                            {"cmd": "hook_rm", "id": int(hook["id"])}, "hook_removed", timeout=3.0
                        )
                vt.pump(0.4)
                if alive:
                    client.state()
    finally:
        vt.user32.UnhookWindowsHookEx(wt.HANDLE(mouse))
        vt.user32.UnhookWindowsHookEx(wt.HANDLE(key))
    return row


# --------------------------------------------------------------------------- orchestration


def _options_for(label: str) -> dict[str, str]:
    for name, values, _kinds in SESSIONS:
        if name == label:
            return dict(values)
    raise SystemExit(f"unknown session {label!r}; choose from {[s[0] for s in SESSIONS]}")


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
    env = dict(os.environ, **{CHILD_MARK: "1"})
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


def load() -> dict[str, Any]:
    if OUT.exists():
        data = json.loads(OUT.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {}


def save(label: str, row: dict[str, Any]) -> None:
    data = load()  # merge with what earlier sessions left on disk
    data[label] = row
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _option(original: bytes, key: str) -> str | None:
    match = re.search(rb"(?m)^" + key.encode() + rb":([^\r\n]*)", original)
    return match.group(1).decode() if match else None


def _answers(client: Any) -> bool:
    try:
        client.request({"cmd": "state"}, "state", timeout=1.5)
        return True
    except Exception:  # any timeout / protocol error means the mod is paused
        return False


def _settle_backup(args: list[str]) -> bytes:
    """options.txt as it must be restored: a leftover backup from a killed run must be dealt with."""

    current = vt.options_path().read_bytes()
    if not BACKUP.exists() or BACKUP.read_bytes() == current:
        return current
    print(
        "out/stick-joystick-options.orig differs from options.txt: an earlier run was killed before "
        "restoring it.  Pass --restore-backup to put those bytes back or --accept-current to keep "
        "the file as it is now.",
        flush=True,
    )
    for key in OPTION_KEYS:
        print(
            f"  {key}: backup {_option(BACKUP.read_bytes(), key)!r} now {_option(current, key)!r}"
        )
    if "--restore-backup" in args:
        vt.options_path().write_bytes(BACKUP.read_bytes())
        print("restored the backup", flush=True)
        return BACKUP.read_bytes()
    if "--accept-current" in args:
        return current
    raise SystemExit(2)


def main() -> int:
    args = sys.argv[1:]
    stage = vt._arg(args, "stage") or "run"
    child = os.environ.get(CHILD_MARK) == "1"
    if stage == "model":
        print(json.dumps({"static": static_model(), "old_session": old_session_check()}, indent=1))
        return 0
    if stage == "live":
        if not child:
            raise SystemExit(
                "--stage=live runs only inside a dev.py session started by this script"
            )
        label = vt._arg(args, "label") or "adhoc"
        try:
            row = stage_live(label, session_kinds(label))
        except (SessionInterrupted, InjectionRefused) as exc:
            print(f"live {label}: interrupted ({exc})", flush=True)
            return EXIT_INTERRUPTED
        except Exception as exc:  # keep whatever was collected for the ledger
            save(label, {"label": label, "error": repr(exc)})
            raise
        save(label, row)
        print(
            f"live {label}: ok ({', '.join(sorted(k for k in row if k not in ('label', 'static', 'old_session')))})",
            flush=True,
        )
        return 0
    if child:
        raise SystemExit("refusing to orchestrate from inside a session")
    if stage == "run":
        only = [name for name in (vt._arg(args, "only") or "").split(",") if name]
        labels = [name for name, _v, _k in SESSIONS if not only or name in only]
        if not labels:
            raise SystemExit("no session selected")
        original = _settle_backup(args)
        BACKUP.write_bytes(original)
        print(
            f"[run] {len(labels)} sessions: {', '.join(labels)}.  The game is launched only after "
            f"{IDLE_REQUIRED_S:g} s without keyboard/mouse input; any input or focus loss stops the "
            f"current session at once and the run waits for an idle machine.  Create {STOP_FILE} "
            "to stop before the next session.",
            flush=True,
        )
        codes: dict[str, int] = {}
        stopped = ""
        try:
            for label in labels:
                values = _options_for(label)
                code, interruptions, failures = 0, 0, 0
                while True:
                    if not wait_for_idle(MAX_IDLE_WAIT_S):
                        stopped = "stop file" if STOP_FILE.exists() else "the machine stayed in use"
                        break
                    vt.options_path().write_bytes(vt.with_options(original, values))
                    code = run_session(label)
                    vt.options_path().write_bytes(original)  # the game rewrites the file on exit
                    if code == 0 and load().get(label, {}).get("live_ok"):
                        break
                    if code == EXIT_INTERRUPTED and interruptions < MAX_INTERRUPTIONS:
                        interruptions += 1
                        print(
                            f"[session {label}] interrupted ({interruptions}/"
                            f"{MAX_INTERRUPTIONS}); waiting for an idle machine",
                            flush=True,
                        )
                        continue
                    failures += 1
                    if failures >= 2:
                        break
                    print(f"[session {label}] failed (exit {code}); retrying", flush=True)
                codes[label] = code
                data = load()
                if label in data:
                    data[label]["options"] = {
                        key: {"original": _option(original, key), "set": values.get(key)}
                        for key in OPTION_KEYS
                    }
                    data[label]["exit_code"] = code
                    OUT.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                if stopped:
                    break
        finally:
            vt.options_path().write_bytes(original)
            restored = vt.options_path().read_bytes() == original
            if restored:
                BACKUP.unlink(missing_ok=True)
            data = load()
            for row in data.values():
                if isinstance(row, dict) and "options" in row:
                    for key in OPTION_KEYS:
                        row["options"][key]["restored"] = _option(original, key)
            OUT.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            print(f"options.txt restored byte-for-byte: {restored}", flush=True)
        if stopped:
            print(f"[stop] {stopped}; not run: {[n for n in labels if n not in codes]}", flush=True)
            return 1
        if not all(code == 0 and load()[name].get("live_ok") for name, code in codes.items()):
            return 1
    return verify()


def session_kinds(label: str) -> tuple[str, ...]:
    for name, _values, kinds in SESSIONS:
        if name == label:
            return kinds
    return ()


# --------------------------------------------------------------------------- verification


def _last(row: dict[str, Any]) -> dict[str, Any]:
    return (row.get("steps") or [{}])[-1]


def _moved(rows: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """``(control snapshot, state.input)`` of every step that was in the Move state."""

    out = []
    for row in rows:
        step = _last(row)
        control, held = step.get("control") or {}, step.get("held") or {}
        if control.get("move_state") == 4:
            out.append((control, held))
    return out


def fit_radius(samples: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
    """One radius for every sample of a session: golden-section on the worst component residual
    between the closed form and the measured ``mMove`` (float32 step by step)."""

    def worst(radius: float) -> float:
        error = 0.0
        for control, held in samples:
            out = joystick_output(*control["move_xy"], *control["move_origin"], radius)["out"]
            error = max(error, abs(out[0] - held["move_x"]), abs(out[1] - held["move_y"]))
        return error

    if not samples:
        return {"radius": None, "worst": None, "samples": 0}
    lo, hi = 100.0, 400.0
    for _ in range(60):
        m1, m2 = lo + (hi - lo) / 3, hi - (hi - lo) / 3
        if worst(m1) < worst(m2):
            hi = m2
        else:
            lo = m1
    radius = (lo + hi) / 2
    return {"radius": round(radius, 4), "worst": worst(radius), "samples": len(samples)}


def verify() -> int:
    data = load()
    report: dict[str, Any] = {"old_session": old_session_check(), "static": static_model()}
    checks: list[list[Any]] = []

    def check(name: str, passed: Any, detail: Any = None) -> None:
        checks.append([name, bool(passed), detail])

    old = report["old_session"]
    check(
        "the earlier joy session is reproduced by the closed form (one radius, float32)",
        old.get("available") and old["worst"] <= 1.2e-7,
        old,
    )
    radii: dict[str, float] = {}
    centres: dict[str, list[float]] = {}
    for label, _values, _session_kinds in SESSIONS:
        row = data.get(label) or {}
        if not row.get("live_ok"):
            continue  # a session that was not run (--only) is not judged here
        entry: dict[str, Any] = {}
        mode = (row.get("mode_after_wake") or [{}])[0].get("mode")
        entry["mode_after_wake"] = mode
        check(f"{label}: InputMode is Touch after the wake touch", mode == 2, mode)

        runtime = row.get("runtime") or {}
        options = runtime.get("options") or {}
        derived = options.get("sensitivity_derived_0x18d") or {}
        raw = options.get("sensitivity_raw_0x183") or {}
        entry["derived_entries"] = derived.get("entries")
        entry["raw_entries"] = raw.get("entries")
        entry["layout_options"] = {
            name: (options.get(name) or {}).get("value_float") for name in LAYOUT_OPTION_IDS
        }
        entry["gamepad"] = runtime.get("gamepad")
        entry["mapper_vtables"] = runtime.get("mapper_vtables")
        entry["gui"] = runtime.get("gui")
        entry["area_rect"] = runtime.get("area_rect")
        entry["area_rects_seen"] = runtime.get("area_rects_seen")
        entry["control_functions"] = {
            name: (item or {}).get("do_call")
            for name, item in (runtime.get("control_functions") or {}).items()
        }
        key3 = next((e for e in derived.get("entries") or [] if e["key"] == 3), None)
        raw_key3 = next((e for e in raw.get("entries") or [] if e["key"] == 3), None)
        if key3 is not None and raw_key3 is not None and raw_key3["value"] == 0.5:
            entry["k_key3"] = sensitivity_k(key3["value"])
            check(
                f"{label}: with the stored gamepad slider at 0.5 the key-3 entry of OptionID 0x18D "
                "is 0x3F20C49C, k = 1403.4873 (the hotbar_only_touch session measured 1403.4878)",
                key3["bits"] == "0x3f20c49c"
                and abs(sensitivity_k(key3["value"]) / 1403.4878293333336 - 1) <= 2e-6,
                {
                    "key3": key3,
                    "raw_key3": next((e for e in raw.get("entries") or [] if e["key"] == 3), None),
                },
            )
        pads = runtime.get("gamepad") or []
        if label != "invert" and pads:
            sticks = pads[0].get("per_id") or []
            flat = [b for p in sticks for b in p.get("stick_to_direction") or []]
            entry["stick_bindings"] = flat
            by_stick = {b["stick"]: b for b in flat}
            check(
                f"{label}: stick 0 -> Move (x -1, y +1), stick 1 -> Turn with raised turn events "
                "(x +1, y +1)",
                by_stick.get(0, {}).get("direction") == 0
                and by_stick.get(0, {}).get("raise_turn_events") == 0
                and by_stick.get(1, {}).get("direction") == 1
                and by_stick.get(1, {}).get("raise_turn_events") == 1
                and [by_stick[0]["x_axis"], by_stick[0]["y_axis"]] == [-1, 1]
                and [by_stick[1]["x_axis"], by_stick[1]["y_axis"]] == [1, 1],
                flat,
            )

        samples: list[tuple[dict[str, Any], dict[str, Any]]] = []
        if "shape" in row:
            samples += _moved(row["shape"]["samples"])
        if "dynamic" in row:
            samples += _moved(
                [drag for point in row["dynamic"]["points"] for drag in point["drags"]]
            )
            samples += _moved([row["dynamic"]["dead_zone"][1]])
        fit = fit_radius(samples)
        entry["fit"] = fit
        if fit["radius"] is not None:
            radii[label] = fit["radius"]
            check(
                f"{label}: every joystick sample follows the closed form (worst residual)",
                fit["worst"] <= 1e-6,
                fit,
            )

        # the radius and (in static mode) the centre come from mDefaultMoveStickArea(): the
        # lambda 0x14436FD00 builds it from GuiData and five options, then 0x14434EAF0 fits it
        seen = sorted(
            {
                tuple(r)
                for r in (runtime.get("area_rects_seen") or []) + (row.get("area_rects_seen") or [])
            }
        )
        gui = runtime.get("gui") or {}
        layout = entry["layout_options"]
        entry["areas_seen"] = [list(r) for r in seen]
        model = None
        if gui.get("height") and gui.get("width") and all(v is not None for v in layout.values()):
            a, b, d, e, f = (
                layout["frame_a_0x0fe"],
                layout["frame_b_0x101"],
                layout["stick_x_0x286"],
                layout["stick_y_0x287"],
                layout["stick_size_0x288"],
            )
            height = gui["height"]
            span = height - (1.0 - a) * height  # (H - top) + bottom - (bottom + top)
            middle_y = e * span + (b * height / 2 + (1.0 - a) * height / 2)
            side = 0.5 * f * span  # twice half = (f * span / 2) / 2
            model = [
                d * gui["width"] - side / 2,
                d * gui["width"] + side / 2,
                middle_y - side / 2,
                middle_y + side / 2,
            ]
            entry["default_move_stick_area_model"] = model
            entry["gui"] = gui

            def matches(rect: tuple[float, ...], model: list[float] = model) -> bool:
                return all(abs(m - s) <= 0.05 for m, s in zip(model, rect, strict=True))

            stick_area = next((r for r in seen if matches(r)), None)
            entry["default_move_stick_area"] = list(stick_area) if stick_area else None
            if (
                len(seen) > 1
            ):  # the sampled hook saw several areas; the stick area must be among them
                check(
                    f"{label}: the screen-fit helper received the default move stick area that "
                    "the lambda 0x14436FD00 builds from GuiData",
                    stick_area is not None,
                    {"model": model, "gui": gui, "layout": layout, "seen": [list(r) for r in seen]},
                )
            if fit["radius"] is not None:
                check(
                    f"{label}: R is one third of the default move stick area's width (a square)",
                    abs((model[1] - model[0]) / 3 - fit["radius"]) <= 0.05
                    and abs((model[3] - model[2]) - (model[1] - model[0])) <= 0.01,
                    {"model": model, "R": fit["radius"]},
                )

        if "shape" in row:
            centre = row["centre"]
            centres[label] = centre
            angles: dict[str, float] = {}
            for sample in row["shape"]["samples"]:
                step = _last(sample)
                control, held = step.get("control") or {}, step.get("held") or {}
                if control.get("move_state") != 4 or not fit["radius"]:
                    continue
                out = joystick_output(*control["move_xy"], *control["move_origin"], fit["radius"])
                angles[str(sample["angle"])] = max(
                    angles.get(str(sample["angle"]), 0.0),
                    abs(out["out"][0] - held["move_x"]),
                    abs(out["out"][1] - held["move_y"]),
                )
            entry["shape_worst_by_angle"] = angles
            entry["centre"] = centre
            check(
                f"{label}: axial and diagonal samples all reproduced",
                len(angles) >= 6 and max(angles.values()) <= 1e-6,
                angles,
            )
            if model is not None:
                middle = [(model[0] + model[1]) / 2, (model[2] + model[3]) / 2]
                entry["static_origin_minus_area_centre"] = [
                    centre[0] - middle[0],
                    centre[1] - middle[1],
                ]
                check(
                    f"{label}: the static origin is the centre of the default move stick area",
                    all(abs(v) <= 0.01 for v in entry["static_origin_minus_area_centre"]),
                    {"centre": centre, "area": model},
                )

        if "sprint" in row and fit["radius"]:
            sprint = row["sprint"]
            scan = []
            for row_ in sprint["scan"]:
                step = _last(row_)
                control, held = step.get("control") or {}, step.get("held") or {}
                if control.get("move_state") != 4:
                    continue
                scan.append(
                    (
                        control["move_xy"][1] - control["move_origin"][1],
                        bool(held.get("sprint")),
                    )
                )
            scan.sort()
            entry["scan"] = scan
            flags = [flag for _dist, flag in scan]
            first_true = flags.index(True) if True in flags else None
            monotone = (
                first_true is not None and all(flags[first_true:]) and not any(flags[:first_true])
            )
            check(f"{label}: the sprint flag flips once along the scan", monotone, scan)
            if monotone:
                off = scan[first_true - 1][0] if first_true > 0 else 0.0
                on = scan[first_true][0]
                ring = 1.05 * fit["radius"]
                check(
                    f"{label}: the flip lies at 1.05 R (sprint while dist > 1.05 R)",
                    off - 0.05 <= ring <= on + 0.05,  # sprint while dist > ring
                    {"last_off": off, "first_on": on, "1.05R": ring},
                )
            latency = sprint["latency"]
            first = latency.get("first_true")
            entry["sprint_latency"] = {
                "first_true": first,
                "tick_before": latency.get("tick_before"),
                "zone_ticks": latency.get("zone_ticks"),
            }
            check(
                f"{label}: sprint is on within 0.12 s of the finger entering the zone",
                first is not None and first["t"] <= 0.12,
                entry["sprint_latency"],
            )
            steps = sprint["steps"]
            held = [
                (s["hold"], bool(_last(s)["held"].get("sprint")), _last(s)["held_after_s"])
                for s in steps
            ]
            entry["steps"] = held
            check(
                f"{label}: every hold of >= 0.08 s in the zone reports sprint",
                all(flag for hold, flag, _after in held if hold >= 0.08),
                held,
            )
            exit_ = sprint["exit"]["steps"]
            entry["exit"] = [
                {
                    "move_state": s["control"]["move_state"],
                    "sprint": s["held"].get("sprint"),
                    "move": [s["held"].get("move_x"), s["held"].get("move_y")],
                }
                for s in exit_
            ]
            check(
                f"{label}: back inside the ring the sprint button is released (still moving)",
                exit_[0]["held"].get("sprint") is True
                and exit_[1]["held"].get("sprint") is False
                and exit_[1]["control"]["move_state"] == 4
                and exit_[2]["held"].get("sprint") is False,
                entry["exit"],
            )
            # a lift only releases the button when isInputSprinting() && !sprintOnMovement()
            # (0x1407095BD): with sprint-on-movement the last emitted state stays latched
            latched = [
                (bool(_last(s)["held"].get("sprint")), bool(s["after"].get("sprint")))
                for s in steps + sprint["scan"]
                if _last(s)["control"]["move_state"] == 4
            ]
            entry["latch_held_after"] = latched[:6]
            check(
                f"{label}: a lift inside the ring leaves the sprint flag latched and a lift outside "
                "the ring leaves it clear (no release on lift while sprint-on-movement is on)",
                len(latched) >= 10
                and all(held == after for held, after in latched)
                and any(held for held, _after in latched)  # lifts inside the ring
                and not all(held for held, _after in latched),  # ... and outside it
                latched,
            )
            check(
                f"{label}: leaving the ring before the lift clears the flag",
                sprint["exit"]["after"].get("sprint") is False
                and exit_[2]["held"].get("sprint") is False,
                sprint["exit"]["after"],
            )

        if "dynamic" in row:
            dynamic = row["dynamic"]
            area = dynamic.get("area") or entry["area_rect"]
            entry["joystick_adoption_rect"] = (
                [area[0], (area[0] + area[1]) / 2, area[2], area[3]] if area else None
            )
            origins = []
            for point in dynamic["points"]:
                for drag in point["drags"]:
                    step = _last(drag)
                    origins.append(
                        (point["landing"], (step.get("control") or {}).get("move_origin"), step)
                    )
            entry["dynamic_origins"] = [[landing, origin] for landing, origin, _step in origins]
            check(
                f"{label}: the dynamic origin is the landing point of every drag",
                all(origin == list(landing) for landing, origin, _step in origins)
                and all(step["control"]["move_state"] == 4 for _l, _o, step in origins),
                entry["dynamic_origins"],
            )
            follow = dynamic["follow"]["steps"]
            entry["follow"] = [
                {
                    "to": s["to"],
                    "origin": s["control"]["move_origin"],
                    "move_state": s["control"]["move_state"],
                    "move": [s["held"].get("move_x"), s["held"].get("move_y")],
                }
                for s in follow
            ]
            entry["outside_point"] = dynamic.get("outside_point")
            check(
                f"{label}: the origin does not follow a long drag",
                all(s["control"]["move_origin"] == [200.0, 1000.0] for s in follow[:2])
                and all(
                    abs(s["held"].get("move_x") or 0.0) <= 1e-6
                    and abs((s["held"].get("move_y") or 0.0) - 1.0) <= 1e-6
                    for s in follow[:2]
                ),
                entry["follow"],
            )
            if dynamic.get("outside_point") is not None:
                last = follow[-1]
                check(
                    f"{label}: leaving mArea() releases the joystick",
                    last["control"]["move_state"] == 0
                    and last["control"]["move_pointer"] == -1
                    and (last["held"].get("move_y") or 0.0) == 0.0
                    and (last["held"].get("move_x") or 0.0) == 0.0,
                    entry["follow"][-1],
                )
            look = _last(dynamic["look_half"]) if dynamic.get("look_half") else None
            entry["look_half"] = (
                {
                    "point": dynamic.get("look_half_point"),
                    "move_state": look["control"]["move_state"],
                    "move_pointer": look["control"]["move_pointer"],
                    "turn_pointer": look["control"]["turn_pointer"],
                    "turn_state": look["control"]["turn_state"],
                }
                if look
                else None
            )
            if look:
                check(
                    f"{label}: a landing point in the look half of mArea() is not a joystick touch",
                    look["control"]["move_state"] == 0
                    and look["control"]["move_pointer"] == -1
                    and (look["held"].get("move_x") or 0.0) == 0.0
                    and (look["held"].get("move_y") or 0.0) == 0.0,
                    entry["look_half"],
                )
            zone_in, zone_out = (_last(d) for d in dynamic["dead_zone"])
            entry["dead_zone"] = [
                {
                    "move_state": s["control"]["move_state"],
                    "move": [s["held"].get("move_x"), s["held"].get("move_y")],
                }
                for s in (zone_in, zone_out)
            ]
            model = (
                joystick_output(120.0, 671.0, 120.0, 700.0, fit["radius"])["out"]
                if fit["radius"]
                else None
            )
            check(
                f"{label}: dead zone 25 px: 20 px gives nothing, 29 px gives {model}",
                zone_in["control"]["move_state"] != 4
                and (zone_in["held"].get("move_x") or 0.0) == 0.0
                and (zone_in["held"].get("move_y") or 0.0) == 0.0
                and zone_out["control"]["move_state"] == 4
                and model is not None
                and abs(zone_out["held"]["move_y"] - model[1]) <= 1e-6,
                entry["dead_zone"],
            )
        report[label] = entry
    if len(radii) > 1:
        check(
            "the radius is the same in every session",
            max(radii.values()) - min(radii.values()) <= 0.01,
            radii,
        )

    def _binding(row: dict[str, Any], stick: int) -> dict[str, Any] | None:
        return next(
            (
                b
                for p in (row.get("runtime") or {}).get("gamepad") or []
                for per in p.get("per_id") or []
                for b in per.get("stick_to_direction") or []
                if b["stick"] == stick
            ),
            None,
        )

    def _entry(row: dict[str, Any], table: str, key: int) -> dict[str, Any] | None:
        option = ((row.get("runtime") or {}).get("options") or {}).get(table) or {}
        return next((e for e in option.get("entries") or [] if e["key"] == key), None)

    if data.get("invert", {}).get("live_ok"):
        base = data["static"] if data.get("static", {}).get("live_ok") else data["invert"]
        report["invert_effect"] = {
            "default": [_binding(base, 0), _binding(base, 1)],
            "inverted": [_binding(data["invert"], 0), _binding(data["invert"], 1)],
        }
        check(
            "ctrl_invertmouse_gamepad=1 leaves both stick bindings unchanged (the per-mode "
            "invert option is not consumed by the mapper's stick bindings)",
            report["invert_effect"]["default"] == report["invert_effect"]["inverted"]
            and (report["invert_effect"]["inverted"][1] or {}).get("y_axis") == 1,
            report["invert_effect"],
        )
    if data.get("gamepad", {}).get("live_ok"):
        rows = {
            label: data.get(label)
            for label in ("static", "invert", "gamepad")
            if (data.get(label) or {}).get("live_ok")
        }
        report["gamepad_sensitivity"] = {
            label: {
                "raw_key3": _entry(row, "sensitivity_raw_0x183", 3),
                "derived_key3": _entry(row, "sensitivity_derived_0x18d", 3),
                "derived_key1": _entry(row, "sensitivity_derived_0x18d", 1),
            }
            for label, row in rows.items()
        }
        table = report["gamepad_sensitivity"]
        seeded = [
            row
            for row in table.values()
            if (row["raw_key3"] or {}).get("value") == 0.5  # the raw slider's default
        ]
        changed = [row for row in table.values() if (row["raw_key3"] or {}).get("value") != 0.5]
        check(
            "with the stored gamepad slider at the raw default (0.5) the key-3 derived entry "
            "keeps its seed 0x3F20C49C while keys 1/2 hold curve(0.5)",
            bool(seeded)
            and all(row["derived_key3"]["bits"] == "0x3f20c49c" for row in seeded)
            and all(
                abs(row["derived_key1"]["value"] - vt.derived_sensitivity(0.5)) <= 1e-7
                for row in seeded
            ),
            {k: v for k, v in table.items() if k != "gamepad"},
        )
        check(
            "a stored gamepad slider other than the default is run through "
            "v = 0.81 * (1.1 * S)^0.6125 (0.8 -> 0.748998)",
            bool(changed)
            and all(
                abs(row["derived_key3"]["value"] - vt.derived_sensitivity(row["raw_key3"]["value"]))
                <= 1e-7
                for row in changed
            ),
            {k: v for k, v in table.items() if k == "gamepad"},
        )
    report["checks"] = checks
    failed = [name for name, passed, _detail in checks if not passed]
    report["ok"] = not failed
    print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    print(f"{len(checks) - len(failed)}/{len(checks)} checks passed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
