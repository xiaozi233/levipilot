"""Frame-rate limits (``gfx_max_framerate`` / ``gfx_vsync`` / ``frame_pacing_enabled``) versus the
frame cadence and the touch-look ``Σg`` (1.26.51.01).

    py -3.11 verify_touch_fps_limit.py                    # all sessions, then verify (needs LEVIPILOT_VERSION_DIR)
    py -3.11 verify_touch_fps_limit.py --only=fps30,fps60      # a subset of the sessions
    py -3.11 verify_touch_fps_limit.py --stage=live --label=fps60  # inside the session (env TFL_PROBE_CHILD=1)
    py -3.11 verify_touch_fps_limit.py --stage=verify    # re-checks the saved raw data only
    py -3.11 verify_touch_fps_limit.py --restore-backup   # (or --accept-current) settle a leftover backup

The run occupies the machine: every session launches the game, and the synthetic touches are injected
only while the game is the foreground window.  So a session is launched only after ``IDLE_REQUIRED_S``
seconds without keyboard/mouse input, and the moment real input arrives, the game loses the foreground
or ``out/touch-fps-limit-STOP`` appears, the live stage stops injecting and exits (code 3); the run
then waits for an idle machine again before relaunching (``MAX_INTERRUPTIONS`` times per session).
The ``options.txt`` bytes as found are kept in ``out/touch-fps-limit-options.orig`` until the
byte-for-byte restore at the end has been verified, so a killed run can be undone by hand.

Four VA hooks are installed once per session (the mod has four generic slots):
``Options::getMaxFrameRate`` (``0x142113D60``: ``rcx`` is the ``Options`` object, so every option
value the limiter sees can be read), look-handler slot 14, ``LocalPlayer::turn`` and the slot-15
adapter ``0x140889540`` (its ``this`` leads to the game object and its ``Timer``).  Pointer adoption
by the look control is judged by the gesture's outcome (a spot without any ``T`` is retried elsewhere).
With ``--probes`` three execution watch points inside ``MinecraftGame::update`` count which frame-limit
branch each frame takes, in ``PROBE_SESSIONS`` only (each hit is a debug exception).

Sessions, in this order: 30 / 40 / 50 / 60 (VSync off, frame pacing off), unlimited, VSync on,
60 + frame pacing, VSync on with a 40 cap,
``slider_only`` (``gfx_max_framerate:60`` but ``gfx_max_framerate_advanced:0``, which is what moving
the in-game slider leaves in ``options.txt`` while ``graphics_mode`` is 2), 37 (between two slider
steps) and 120 (above the top step; the slider's table is ``[30, 35, 40, 45, 50, 55, 60,
unlimited]``).  ``Options::getMaxFrameRate`` reads the *advanced* key when the graphics mode is 2, so
every other session sets both keys to the same value.  A value outside the table is snapped to the
nearest table entry when ``options.txt`` is loaded (``0x140921F90``).
Each session runs ``dev.py run --exec`` once with ``options.txt`` rewritten for that configuration
and restored byte-for-byte afterwards (the bytes found when the run started).  The synthetic pointer channel and the VA-hook plumbing
come from the previous case's ``verify_touch_live.py`` (imported, input lock **off**).

What is recorded per session:

* frame cadence from a hardware watchpoint (``sample=true``) on ``Timer::mAlpha`` - the field
  ``Timer::advanceTime`` (``0x1447322E0``) writes once per frame - giving a QPC timestamp and the
  alpha value after every frame, both while idle and inside every gesture;
* 12 repeated single-tick drags (``dx = 100 px``): slot 14 output ``T``, every ``LocalPlayer::turn``
  call with its game tick, the per-frame ``g = turn / (0.15·T)``, ``Σg = Σ turn / (0.15·T)`` and
  the state angle change;
* 3 continuous uniform drags (10 ticks at 50 px per tick, position a pure function of time): all
  slot 14 rows (``a2``/``a3``), all turn calls, the per-tick nominal ``0.15·T_k`` and ``Δyaw``; the
  injector's own update cadence (no pipe request is made while the pointer moves) and the
  server-side yaw for one second after the lift;
* the slider options' bounds (max / min of their table and the table itself) and the inventory
  check around ``clear @s``: the inventory is cleared first because ``LocalPlayer::turn``
  (``0x144761610``) multiplies the turn by ``0.05 / D`` (0.1 at the default ``D = 0.5``) while an
  item is in use, and a spyglass left in the save was "used" by some touch gestures.

Before any pointer frame is injected the game window must be the foreground window and
``WindowFromPoint`` must belong to the game process; otherwise the injection is refused.
Raw data: ``out/touch-fps-limit-1.26.51.01.json`` (merged per session label).
"""

from __future__ import annotations

import ctypes
import itertools
import json
import os
import re
import statistics
import struct
import subprocess
import sys
import threading
import time
from collections import Counter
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

OUT = ROOT / "out" / "touch-fps-limit-1.26.51.01.json"
VA_ADAPTER = 0x140889540  # slot-15 adapter: *(this) is the game object; it reads game[0x1268] + 8
GAME_TIMER = 0x1268  # Timer* (the one whose mAlpha feeds slot 15); a second Timer* sits at +0x1270
ALPHA = 0x08  # Timer::mAlpha, written once per frame by Timer::advanceTime
TPS = 20.0  # Timer::mTicksPerSecond
MS_PER_TICK = 1000.0 / TPS
WORLD = vt.WORLD
CHILD_MARK = "TFL_PROBE_CHILD"
VA_GET_MAX_FRAMERATE = 0x142113D60  # Options::getMaxFrameRate(): rcx = Options*, once per frame
OPTION_TABLE = 0x10  # Options: Option* table[OPTION_COUNT], indexed by OptionID (Options::get)
OPTION_VALUE = 0x18  # Option: value (int / float)
OPTION_BOOL = 0x10  # Option: bool value (Options::isHotbarOnlyTouch reads byte [opt+0x10])
OPTION_COUNT = 0x336
OPTION_HI = 0x10  # slider option (vtable 0x14E778FB0, built by 0x140921560): max of its value table
OPTION_LO = 0x14  # ... and its min; a value that is not a table entry snaps to the nearest one
OPTION_TABLE_COPY = 0x28  # std::vector<int> copy of the table (begin, end, capacity)
OPTION_BOUNDS_IDS = ("gfx_max_framerate", "gfx_max_framerate_advanced")
SLIDER_OPTION_VTABLE = 0x14E778FB0
OPTION_IDS = {  # from the code that reads them and from the settings registry 0x1420BB150
    "gfx_max_framerate": 0xF6,
    "gfx_max_framerate_advanced": 0xF7,
    "override_0x1fb": 0x1FB,
    "graphics_mode_0x2bf": 0x2BF,
    "frame_pacing_enabled": 0x314,
    "gfx_vsync": 0x34,
}
# MinecraftGame::update (0x1407D31E0..0x1407D7E13), frame-limit tail; optional execution watch points
LIMIT_FPS_LE_0 = 0x1407D66E5  # the effective frame rate is <= 0: a service supplies the frame time
LIMIT_REMAINING_POS = 0x1407D69CD  # the remaining frame budget is > 0 (fields + wait still to come)
LIMIT_SPIN = (
    0x1407D6A74  # fps >= 21 and the gating fields allow: yield-spin until the budget is spent
)
LIMIT_SLEEP = 0x1407D6B66  # fps < 21 and allowed: sleep_for(remaining microseconds)
LIMIT_STAMP_WRITE = (
    0x1407D6C40  # frame-start stamp written once per frame unless fps <= 0 without service
)
LIMIT_PATHS = (
    ("limit_fps_le_0", LIMIT_FPS_LE_0),
    ("limit_remaining_pos", LIMIT_REMAINING_POS),
    ("limit_stamp_write", LIMIT_STAMP_WRITE),
)
PROBES_MARK = "TFL_PROBES"
GAME_GATE_POINTERS = (0x1630, 0x16C8, 0x1760)  # all three must be null for the limiter to run
GAME_GATE_FIELDS = 0x2C8  # dwords at +0x2C8, +0x2CC, +0x2D0, +0x2D4; three of them gate the limiter
GAME_PLATFORM = 0x1D78  # object whose +0xB0/+0x138 can override the frame rate
G_LIMIT_GATE = 0x151D2B560  # global the limiter requires to be non-null
G_FRAME_STAMP = (
    0x151D2F6B0  # ns stamp written at the end of every update(); next frame's budget origin
)
REPEATS = 12
DRAGS = 3
DRAG_TICKS = 10
DRAG_PX_PER_TICK = 50
DRAG_STEP_S = 0.005
IDLE_SECONDS = 3.0
IDLE_REQUIRED_S = (
    8.0  # a session may launch the game only after this long without keyboard/mouse input
)
MAX_IDLE_WAIT_S = 1800.0  # the run gives up if the machine stays in use for this long
MAX_INTERRUPTIONS = 4  # sessions cut short by input / focus loss before a session is given up
EXIT_INTERRUPTED = 3  # live stage exit code: the machine is needed by its user
STOP_FILE = ROOT / "out" / "touch-fps-limit-STOP"  # create it to stop before the next session
BACKUP = ROOT / "out" / "touch-fps-limit-options.orig"  # options.txt as found (kill-safe restore)
PROBE_SESSIONS = frozenset({"fps30", "fps60", "fps0", "slider_only", "vsync"})
BASE_OPTIONS = {"gfx_vsync": "0", "frame_pacing_enabled": "0"}
# The in-game "frame rate limit" slider is a discrete table (0x14E7FC1FC): 30..60 in steps of 5,
# then 0 = "unlimited".  Options::getMaxFrameRate reads gfx_max_framerate_advanced (0xF7) when the
# graphics mode is 2 and gfx_max_framerate (0xF6) otherwise, so every capped session sets both keys.
SLIDER_TABLE = (30, 35, 40, 45, 50, 55, 60, 0)


def _cap(fps: int) -> dict[str, str]:
    return {"gfx_max_framerate": str(fps), "gfx_max_framerate_advanced": str(fps)}


SESSIONS: tuple[tuple[str, dict[str, str]], ...] = (
    ("fps30", _cap(30)),
    ("fps40", _cap(40)),
    ("fps50", _cap(50)),
    ("fps60", _cap(60)),
    ("fps0", _cap(0)),
    ("vsync", {**_cap(0), "gfx_vsync": "1"}),
    ("fps60_pacing", {**_cap(60), "frame_pacing_enabled": "1"}),
    (  # what moving the in-game slider produces while graphics_mode is 2
        "slider_only",
        {"gfx_max_framerate": "60", "gfx_max_framerate_advanced": "0"},
    ),
    ("fps40_vsync", {**_cap(40), "gfx_vsync": "1"}),
    ("fps37", _cap(37)),  # between two slider steps
    ("fps120", _cap(120)),  # above the top step
)
OPTION_KEYS = (
    "gfx_vsync",
    "gfx_max_framerate",
    "gfx_max_framerate_advanced",
    "frame_pacing_enabled",
)

vt.user32.WindowFromPoint.restype = wt.HWND
vt.user32.WindowFromPoint.argtypes = [wt.POINT]
vt.user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]


class InjectionRefused(RuntimeError):
    """The game is not the foreground window or does not own the contact point."""


class SessionInterrupted(RuntimeError):
    """The machine is needed elsewhere: real input, a lost foreground or the stop file."""


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


vt.user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
ctypes.windll.kernel32.GetTickCount.restype = wt.DWORD


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input in this desktop session (-1 if unknown)."""

    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not vt.user32.GetLastInputInfo(ctypes.byref(info)):
        return -1.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def interruption(hwnd: int) -> str | None:
    """Why the live stage must stop now, or None: stop file, another foreground window, real input."""

    if STOP_FILE.exists():
        return "stop file"
    if vt.user32.GetForegroundWindow() != hwnd:
        return "the game is no longer the foreground window"
    if vt.HARDWARE["mouse"] or vt.HARDWARE["key"]:
        return f"real input (mouse {vt.HARDWARE['mouse']}, key {vt.HARDWARE['key']})"
    return None


def wait_for_idle(limit: float) -> bool:
    """Block until the user has not touched keyboard/mouse for IDLE_REQUIRED_S; False on stop/timeout."""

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


# --------------------------------------------------------------------------- static model


def alpha_step_per_ms() -> float:
    """Timer::advanceTime adds (float)(dt_ms / 1000.0) * mAdjustTime * mTimeScale * mTicksPerSecond."""

    return 1.0 / 1000.0 * 1.0 * 1.0 * TPS


def frame_budget_ms(fps: int) -> float | None:
    return None if fps <= 0 else 1000.0 / fps


def sum_g_bound_ms() -> float:
    """|Σg − 1| ≤ (frame interval) / (ms per tick): Σg = (t_last − t_prev_last) / 50."""

    return MS_PER_TICK


def static_model() -> dict[str, Any]:
    assert ctypes.sizeof(vt.POINTER_INFO) == 96 and ctypes.sizeof(vt.POINTER_TOUCH_INFO) == 144
    assert abs(vt.f32(alpha_step_per_ms()) - 0.02) < 1e-9
    assert sum_g_bound_ms() == 50.0
    budgets = {fps: round(frame_budget_ms(fps), 6) for fps in (30, 35, 40, 50, 60, 120)}
    assert budgets[30] == 33.333333 and budgets[60] == 16.666667 and budgets[120] == 8.333333
    assert frame_budget_ms(0) is None

    def snap(value: int) -> int:  # 0x140921F90: first table entry with the least |entry - value|
        return min(SLIDER_TABLE, key=lambda entry: abs(entry - value))

    assert snap(37) == 35 and snap(120) == 60 and snap(60) == 60 and snap(0) == 0
    for (
        _label,
        values,
    ) in SESSIONS:  # every capped session is a slider step, except the flagged ones
        _fps = int(values["gfx_max_framerate_advanced"])
        assert _fps in SLIDER_TABLE or _fps in (37, 120), (_label, _fps)
    # Σg of one game tick = (last frame of the tick − last frame of the previous tick) / 50 ms, so
    # it can only miss 1 by a fraction of a frame: |Σg − 1| ≤ frame interval / 50 ms.  At 30 FPS a
    # tick holds 1 or 2 frames (33.3 ms each): Σg = 2/3 or 4/3, and two ticks sum to 2.
    assert abs(33.333 / 50 - 2 / 3) < 1e-3 and abs(66.667 / 50 - 4 / 3) < 1e-3
    # dx = 100 px at sensitivity 0.5: event 4·100/2560, k = 1108.6988525390625, T = 0.4·|A|^1.2
    k = vt.k_of(0.5)[1]
    a = k * 4.0 * 100.0 / 2560.0
    t_single = 0.4 * a**1.2
    a_tick = k * 4.0 * DRAG_PX_PER_TICK / 2560.0
    t_tick = 0.4 * a_tick**1.2
    return {
        "alpha_step_per_ms": vt.f32(alpha_step_per_ms()),
        "slider_table": list(SLIDER_TABLE),
        "budget_ms": budgets,
        "frames_per_tick": {str(fps): round(fps / TPS, 4) for fps in (30, 35, 40, 50, 60, 120)},
        "slider_snap": {"37": snap(37), "120": snap(120)},
        "t_single_dx100": round(t_single, 6),
        "tick_turn_dx100": round(0.15 * t_single, 6),
        "t_per_tick_drag50": round(t_tick, 6),
        "tick_turn_drag50": round(0.15 * t_tick, 6),
    }


# --------------------------------------------------------------------------- analysis helpers


def _stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "mean": round(statistics.fmean(ordered), 4),
        "median": round(statistics.median(ordered), 4),
        "min": round(ordered[0], 4),
        "max": round(ordered[-1], 4),
        "p05": round(ordered[int(0.05 * (len(ordered) - 1))], 4),
        "p95": round(ordered[int(0.95 * (len(ordered) - 1))], 4),
        "std": round(statistics.pstdev(ordered), 4),
    }


def _alpha(hit: dict[str, Any]) -> float | None:
    if not hit.get("value_ok") or not hit.get("value_hex"):
        return None
    return struct.unpack("<f", bytes.fromhex(hit["value_hex"]))[0]


def frame_rows(hits: list[dict[str, Any]], qpc_frequency: int) -> list[dict[str, float]]:
    """One row per frame: interval in ms and the alpha step in units of 0.02 (= 1 ms)."""

    rows: list[dict[str, float]] = []
    previous: tuple[int, float] | None = None
    for hit in hits:
        alpha = _alpha(hit)
        stamp = int(hit["qpc"])
        if previous is not None and alpha is not None:
            step = ((alpha - previous[1]) % 1.0 + 1.0) % 1.0
            rows.append(
                {
                    "ms": round((stamp - previous[0]) * 1000.0 / qpc_frequency, 4),
                    "units": round(step / alpha_step_per_ms()),
                }
            )
        if alpha is not None:
            previous = (stamp, alpha)
    return rows


def frame_summary(rows: list[dict[str, float]]) -> dict[str, Any]:
    intervals = [row["ms"] for row in rows]
    ms_hist = Counter(round(row["ms"]) for row in rows)
    units_hist = Counter(int(row["units"]) for row in rows)
    out: dict[str, Any] = {
        "stats": _stats(intervals),
        "ms_hist": {str(k): v for k, v in sorted(ms_hist.items())},
        "units_hist": {str(k): v for k, v in sorted(units_hist.items())},
        "span_ms": round(sum(intervals), 2),
    }
    out["fps"] = round(1000.0 / statistics.fmean(intervals), 2) if intervals else None
    out["max_ms"] = round(max(intervals), 4) if intervals else 0.0
    return out


def _slot14_rows(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for hit in hits:
        raw = vt._hex(hit)
        if len(raw) < 24:
            continue
        f = vt._f32(hit)
        rows.append(
            {
                "seq": int(hit["seq"]),
                "tick": int(hit["tick"]),
                "a2": int(hit["args"][1]),
                "a3": int(hit["args"][2]),
                "A": [round(v, 6) for v in f[:2]],
                "T": [round(v, 6) for v in f[2:4]],
                "n": struct.unpack_from("<i", raw, 20)[0],
            }
        )
    return rows


def _turn_rows(hits: list[dict[str, Any]]) -> list[list[float]]:
    rows = []
    for hit in hits:
        f = vt._f32(hit)
        if len(f) == 2 and any(f):
            rows.append([int(hit["seq"]), int(hit["tick"]), round(f[0], 6), round(f[1], 6)])
    return rows


def _g_values(yaws: list[float], turn: float) -> list[float]:
    """Per-frame g = turn.yaw / (0.15·T)."""

    return [round(yaw / turn, 6) for yaw in yaws] if turn else []


def g_tolerance(n: int) -> float:
    """slot 15 forms g = fl(alpha + n) - fl(prev + n): the float32 ulp of (alpha + n) bounds the noise."""

    return 1.01 * 2.0 ** (max(n, 1).bit_length() - 23)


def _is_multiple(values: list[float], unit: float, n: int = 1) -> float | None:
    """Share of values within one float32 ulp of a multiple of ``unit`` (``n`` = handler tick counter)."""

    if not values:
        return None
    tolerance = g_tolerance(n)
    hits = sum(1 for v in values if abs(v / unit - round(v / unit)) * unit <= tolerance)
    return round(hits / len(values), 4)


def drag_intervals(slot14: list[dict[str, Any]], turns: list[list[float]]) -> list[dict[str, Any]]:
    """One row per slot 14 call: the turn calls up to the next call (one T interval).

    slot 14 runs once per game tick.  Row k holds the accumulators ``A`` at entry and the T written by
    the *previous* call; slot 14 then writes ``T_k = 0.4·|A_k|^1.2`` and the turn calls that follow
    (same frame first) use ``T_k`` until the next call.  ``T_k`` is therefore the entry T of row k+1.
    """

    t_in_force = [
        slot14[i + 1]["T"][1] if i + 1 < len(slot14) else round(0.4 * abs(row["A"][1]) ** 1.2, 6)
        for i, row in enumerate(slot14)
    ]
    unit = alpha_step_per_ms()
    out: list[dict[str, Any]] = []
    for i, row in enumerate(slot14):
        stop = slot14[i + 1]["seq"] if i + 1 < len(slot14) else None
        calls = [r for r in turns if r[0] > row["seq"] and (stop is None or r[0] < stop)]
        nominal = round(0.15 * t_in_force[i], 6)
        g = _g_values([r[3] for r in calls], nominal) if nominal else []
        out.append(
            {
                "tick": row["tick"],
                "n": row["n"],
                "A": row["A"][1],
                "T": t_in_force[i],
                "nominal": nominal,
                "calls": len(calls),
                "sum_turn": round(sum(r[3] for r in calls), 6),
                "turn_ticks": sorted({r[1] for r in calls}),
                "g": g,
                "sum_g": round(sum(g), 6) if nominal else None,
                "g_multiple_of_0.02": _is_multiple(g, unit, row["n"]) if nominal else None,
                "partial": i == len(slot14) - 1,  # the window may end before the next call
            }
        )
    return out


# --------------------------------------------------------------------------- live


class SafeTouch(vt.Touch):
    """The previous case's synthetic pointer channel with a foreground/owner guard on every frame."""

    def __init__(self, owner: FpsLive) -> None:
        super().__init__()
        self.owner = owner

    def frame(self, points: list[tuple[int, int, int, int]]) -> dict[str, Any]:
        for _pointer_id, x, y, _flags in points:
            self.owner.guard(x, y)
        return super().frame(points)

    def legacy_down(self, x: int, y: int) -> dict[str, Any]:
        self.owner.guard(x, y)
        return super().legacy_down(x, y)


class FpsLive(vt.Live):
    def __init__(self, client: Any, base: int, hwnd: int, label: str) -> None:
        super().__init__(client, base, hwnd, label)
        self.touch = SafeTouch(self)
        self.game = 0
        self.timer = 0
        self.options = 0
        self.watch_id: int | None = None
        self.probes: list[int] = []
        self.qpc_frequency = 0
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
        """The game's process ids, listed once per session (the listing starts PowerShell)."""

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

    # -- frame clock
    def watch_head(self) -> int:
        page = self.call(self.client.watch_drain, since=0, limit=1)
        self.qpc_frequency = int(page.get("qpc_frequency") or self.qpc_frequency or 0)
        return int(page["head"])

    def watch_since(self, cursor: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        while True:
            page = self.call(self.client.watch_drain, since=cursor, limit=4096)
            cursor = int(page["next"])
            self.qpc_frequency = int(page.get("qpc_frequency") or self.qpc_frequency or 0)
            self.lost = max(self.lost, int(page.get("lost") or 0))
            rows += list(page.get("hits", []))
            if cursor >= int(page["head"]):
                return rows

    def measure(self, seconds: float) -> dict[str, Any]:
        """Frame cadence over ``seconds`` plus how often each limiter path was reached."""

        before = self.limiter_state()
        cursor = self.watch_head()
        started = time.perf_counter()
        vt.pump(seconds)
        hits = self.watch_since(cursor)
        elapsed = time.perf_counter() - started
        after = self.limiter_state()
        alpha = [h for h in hits if h.get("tag") == "alpha"]
        summary = frame_summary(frame_rows(alpha, self.qpc_frequency))
        paths = Counter(h.get("tag") for h in hits if h.get("tag") != "alpha")
        frames = max(summary["stats"]["n"], 1)
        summary["window_s"] = round(elapsed, 3)
        summary["limit_paths"] = dict(paths)
        summary["limit_paths_per_s"] = {k: round(v / elapsed, 2) for k, v in paths.items()}
        summary["limit_paths_per_frame"] = {k: round(v / frames, 4) for k, v in paths.items()}
        summary["limiter_before"] = before
        summary["limiter_after"] = after
        return summary

    def limiter_state(self) -> dict[str, Any]:
        """Inputs of the frame limiter's decisions, read from memory (no calls into the game)."""

        if self.interrupted:  # a paused world would time out on every read below
            raise SessionInterrupted(self.interrupted)

        def runtime(va: int) -> int:
            return self.base + (va - vt.IMAGE_BASE)

        fields = vt._read(self.client, self.game + GAME_GATE_FIELDS, 0x10)
        platform = vt._u64(self.client, self.game + GAME_PLATFORM)
        rate = vt._read(self.client, platform + 0x138, 4) if platform else b""
        raw_stamp = vt._read(self.client, runtime(G_FRAME_STAMP), 8)
        stamp = struct.unpack("<q", raw_stamp)[0] if len(raw_stamp) == 8 else 0
        return {
            "options": {name: self.option(oid) for name, oid in OPTION_IDS.items()},
            "gate_pointers_1630_16c8_1760": [
                hex(vt._u64(self.client, self.game + off)) for off in GAME_GATE_POINTERS
            ],
            "frame_stamp_raw": stamp,
            "fields_2c8_2cc_2d0_2d4": list(struct.unpack("<iiii", fields))
            if len(fields) == 0x10
            else None,
            "gate_nonnull": bool(vt._u64(self.client, runtime(G_LIMIT_GATE))),
            "frame_stamp_age_ms": round((time.perf_counter_ns() - stamp) / 1e6, 3)
            if stamp
            else None,
            "platform_0b0": vt._read(self.client, platform + 0xB0, 1)[0] if platform else None,
            "platform_138": struct.unpack("<i", rate)[0] if len(rate) == 4 else None,
        }

    def remember_game(self, by_tag: dict[str, list[dict[str, Any]]]) -> None:
        rows = by_tag.get("adapter") or []
        if rows:
            raw = vt._hex(rows[-1])
            if len(raw) == 8:
                self.game = struct.unpack("<Q", raw)[0]
        rows = by_tag.get("options") or []
        if rows:
            self.options = int((rows[-1].get("args") or [0])[0])

    def option(self, option_id: int) -> dict[str, Any] | None:
        """The value the limiter's getter chain ends on: walk parent(+8)->(+0x238) like 0x142113D60."""

        pointer = vt._u64(self.client, self.options + OPTION_TABLE + option_id * 8)
        if not pointer:
            return None
        hops = 0
        while hops < 8:
            holder = vt._u64(self.client, pointer + 8)
            nxt = vt._u64(self.client, holder + 0x238) if holder else 0
            if not nxt:
                break
            pointer, hops = nxt, hops + 1
        raw = vt._read(self.client, pointer + OPTION_VALUE, 4)
        flag = vt._read(self.client, pointer + OPTION_BOOL, 1)
        if len(raw) != 4:
            return None
        return {
            "int": struct.unpack("<i", raw)[0],
            "float": struct.unpack("<f", raw)[0],
            "byte": raw[0],
            "bool": flag[0] if flag else None,
            "hops": hops,
        }

    def option_bounds(self, option_id: int) -> dict[str, Any] | None:
        """Slider option: vtable, max / min of its table, the value and the table copy it owns."""

        pointer = vt._u64(self.client, self.options + OPTION_TABLE + option_id * 8)
        head = vt._read(self.client, pointer, 0x38) if pointer else b""
        if len(head) != 0x38:
            return None
        hi, lo, value, _copy, flag = struct.unpack_from("<iiiiB", head, OPTION_HI)
        vtable = struct.unpack_from("<Q", head, 0)[0] - (self.base - vt.IMAGE_BASE)  # static VA
        begin, end = struct.unpack_from("<QQ", head, OPTION_TABLE_COPY)
        count, rest = divmod(end - begin, 4) if end >= begin else (0, 1)
        if not 0 < count <= 64 or rest:
            return {"vtable": hex(vtable), "hi": hi, "lo": lo}
        raw = vt._read(self.client, begin, count * 4)
        return {
            "vtable": hex(vtable),
            "hi": hi,
            "lo": lo,
            "value": value,
            "has_table": flag,
            "table": list(struct.unpack(f"<{count}i", raw)) if len(raw) == count * 4 else None,
        }

    def option_table(self) -> dict[str, int]:
        """How many option slots exist and how many hold an option (two bulk reads)."""

        table = self.options + OPTION_TABLE
        size = OPTION_COUNT * 8
        raw = vt._read(self.client, table, 4096)
        raw += vt._read(self.client, table + 4096, size - 4096)
        pointers = struct.unpack(f"<{OPTION_COUNT}Q", raw) if len(raw) == size else ()
        return {"slots": len(pointers), "registered": sum(1 for pointer in pointers if pointer)}

    # -- gestures
    def _open(self, fx: float, fy: float) -> tuple[int, int, Any, Any] | None:
        """DOWN at the spot and 0.15 s of heartbeats; adoption is judged by the gesture's outcome."""

        self.own_point()
        self.mark()
        vt.HARDWARE["mouse"] = vt.HARDWARE["key"] = 0
        x0, y0 = self.screen(fx, fy)
        self.touch.down(0, x0, y0)
        self.touch.keep([(0, x0, y0)], 0.15)
        self.drain()  # keep the ring empty between gestures
        return x0, y0, self.state()

    def single(self, dx: int) -> dict[str, Any]:
        """DOWN, heartbeats, one jump of dx pixels, 0.25 s of heartbeats, UP (one game tick of turns)."""

        rejected: list[list[float]] = []
        retried: list[list[int]] = []
        spots = list(vt.LOOK_SPOTS)
        while spots:
            fx, fy = spots.pop(0)
            x0, y0, before = self._open(fx, fy)
            mode_before = self.input_mode()
            self.mark()
            cursor = self.watch_head()
            x1, y1 = x0 + dx, y0
            self.touch.move(0, x1, y1)
            self.touch.keep([(0, x1, y1)], 0.25)
            self.touch.up(0, x1, y1)
            vt.pump(0.45)
            after = self.state()
            by_tag = self.drain()
            watch = [h for h in self.watch_since(cursor) if h.get("tag") == "alpha"]
            hardware = [vt.HARDWARE["mouse"], vt.HARDWARE["key"]]
            if hardware != [0, 0] and len(retried) < 2:
                retried.append([fx, fy, *hardware])  # real input landed inside: redo the spot
                spots.insert(0, (fx, fy))
                continue
            slot14 = _slot14_rows(by_tag.get("slot14") or [])
            turns = _turn_rows(by_tag.get("apply") or [])
            peak = next((row for row in slot14 if abs(row["A"][1]) > 1e-6), None)
            index = slot14.index(peak) if peak else -1
            after_peak = slot14[index + 1] if index + 1 < len(slot14) else None
            turn = after_peak["T"][1] if after_peak else 0.0
            if not turn and len(rejected) < 4:
                rejected.append([fx, fy])  # no look control adopted the pointer at this spot
                continue
            g_values = _g_values([row[3] for row in turns], 0.15 * turn) if turn else []
            return {
                "dx": dx,
                "spot": [fx, fy],
                "rejected_spots": rejected,
                "interrupted_retries": retried,
                "mode_before": mode_before,
                "mode_after": self.input_mode(),
                "hardware_events": hardware,
                "T": round(turn, 6),
                "turns": turns,
                "calls": len(turns),
                "turn_ticks": sorted({row[1] for row in turns}),
                "g": g_values,
                "n": after_peak["n"] if after_peak else None,
                "g_tolerance": float(f"{g_tolerance(after_peak['n']):.3g}") if after_peak else None,
                "g_multiple_of_0.02": (
                    _is_multiple(g_values, alpha_step_per_ms(), after_peak["n"])
                    if after_peak
                    else None
                ),
                "sum_g": round(sum(row[3] for row in turns) / (0.15 * turn), 6) if turn else None,
                "a2_a3_zero": all(row["a2"] == 0 and row["a3"] == 0 for row in slot14),
                "slot14": slot14,
                "frames": frame_summary(frame_rows(watch, self.qpc_frequency)),
                "before": vt._angles(before),
                "after": vt._angles(after),
                "d_yaw": round(vt._d_yaw(before, after), 6),
                "d_pitch": round(float(after["pitch"]) - float(before["pitch"]), 6),
            }
        return {"dx": dx, "spot": None, "rejected_spots": rejected}

    def drag(self, ticks: int, px_per_tick: int = DRAG_PX_PER_TICK) -> dict[str, Any]:
        """Uniform horizontal drag: the pointer x is a pure function of elapsed time (50 px per tick)."""

        rejected: list[list[float]] = []
        retried: list[list[int]] = []
        spots = [(0.4, 0.5), (0.3, 0.5), (0.5, 0.5), (0.6, 0.5)]
        while spots:
            fx, fy = spots.pop(0)
            x0, y0, before = self._open(fx, fy)
            mode_before = self.input_mode()
            self.mark()
            cursor = self.watch_head()
            started = time.monotonic()
            speed = px_per_tick * 1000.0 / MS_PER_TICK  # px per second
            x = x0
            # No pipe request inside the loop: at low frame rates a state read blocks long enough
            # to bunch the pointer updates (measured: every 100 ms at 30 FPS).
            sent: list[float] = []
            while time.monotonic() - started < ticks * MS_PER_TICK / 1000.0:
                vt.pump(DRAG_STEP_S)
                x = x0 + int((time.monotonic() - started) * speed)
                self.touch.move(0, x, y0)
                sent.append(time.monotonic())
            self.touch.keep([(0, x, y0)], 0.3)
            self.touch.up(0, x, y0)
            vt.pump(0.45)
            after = self.state()
            trace: list[list[float]] = []
            for _ in range(10):  # server-side yaw for one more second after the lift
                vt.pump(0.1)
                trace.append([round(time.monotonic() - started, 3), float(self.state()["yaw"])])
            gaps = [(b - a) * 1000.0 for a, b in itertools.pairwise(sent)]
            by_tag = self.drain()
            watch = [h for h in self.watch_since(cursor) if h.get("tag") == "alpha"]
            hardware = [vt.HARDWARE["mouse"], vt.HARDWARE["key"]]
            if hardware != [0, 0] and len(retried) < 2:
                retried.append([fx, fy, *hardware])
                spots.insert(0, (fx, fy))
                continue
            slot14 = _slot14_rows(by_tag.get("slot14") or [])
            turns = _turn_rows(by_tag.get("apply") or [])
            if not any(abs(row["A"][1]) > 1e-6 for row in slot14) and len(rejected) < 4:
                rejected.append([fx, fy])  # no look control adopted the pointer at this spot
                continue
            intervals = drag_intervals(slot14, turns)
            n = [item["n"] for item in intervals] or [1]
            nominal_sum = sum(item["nominal"] for item in intervals)
            d_yaw = round(vt._d_yaw(before, after), 6)
            g_values = [value for item in intervals for value in item["g"]]
            complete = [item["sum_g"] for item in intervals if not item["partial"] and item["T"]]
            return {
                "ticks": ticks,
                "px_per_tick": px_per_tick,
                "px_total": x - x0,
                "spot": [fx, fy],
                "rejected_spots": rejected,
                "interrupted_retries": retried,
                "mode_before": mode_before,
                "mode_after": self.input_mode(),
                "hardware_events": hardware,
                "intervals": intervals,
                "nominal_sum": round(nominal_sum, 6),
                "d_yaw": d_yaw,
                "ratio": round(d_yaw / nominal_sum, 6) if nominal_sum else None,
                "sum_g": _stats(complete),
                "tick_labels_split": sum(1 for item in intervals if len(item["turn_ticks"]) > 1),
                "a2_a3_zero": all(row["a2"] == 0 and row["a3"] == 0 for row in slot14),
                "g_multiple_of_0.02": _is_multiple(g_values, alpha_step_per_ms(), max(n)),
                "calls": len(turns),
                "slot14": slot14,
                "turns": turns,
                "frames": frame_summary(frame_rows(watch, self.qpc_frequency)),
                "yaw_trace": trace,
                "updates": {
                    "sent": len(sent),
                    "gap_ms_max": round(max(gaps), 2) if gaps else None,
                    "gap_ms_mean": round(sum(gaps) / len(gaps), 2) if gaps else None,
                },
                "before": vt._angles(before),
                "after": vt._angles(after),
            }
        return {"ticks": ticks, "spot": None, "rejected_spots": rejected}


def stage_live(label: str) -> dict[str, Any]:
    from driver.harness.client import ModClient

    mouse = vt.user32.SetWindowsHookExW(14, vt._ll_mouse, None, 0)
    key = vt.user32.SetWindowsHookExW(13, vt._ll_key, None, 0)
    row: dict[str, Any] = {"label": label, "static": static_model()}
    try:
        with ModClient() as client:
            client.wait_in_world(90.0)
            base = int(client.diag()["module_base"])
            row["module_base_rel"] = hex(base - vt.IMAGE_BASE)
            row["focus_cfg"] = {
                k: v for k, v in client.focus_cfg().items() if k not in ("req_id", "event")
            }
            spyglass = "testfor @s[hasitem={item=spyglass}]"
            row["inventory"] = {  # LocalPlayer::turn damps the turn while an item is in use
                "spyglass_before": client.command(spyglass).get("success"),
                "clear": client.command("clear @s").get("success"),
            }
            vt.pump(0.3)
            row["inventory"]["spyglass_after"] = client.command(spyglass).get("success")
            client.input_lock(False)
            hwnd = vt.find_window(vt.game_pids())
            if not hwnd:
                raise RuntimeError("game window not found")
            row["probes"] = os.environ.get(PROBES_MARK) == "1"
            live = FpsLive(client, base, hwnd, label)
            live.own_point()
            # dev.py focused the game before the exec; if somebody else is at the machine now, leave
            vt.pump(0.6)
            live.interrupted = interruption(hwnd)
            live.guard(*live.screen(0.5, 0.5))
            live.interrupted = None
            vt.HARDWARE["mouse"] = vt.HARDWARE["key"] = 0
            threading.Thread(target=live._watch, name="tfl-watch", daemon=True).start()
            live.guard(*live.screen(0.5, 0.5))
            live.install("options", VA_GET_MAX_FRAMERATE)
            live.install("slot14", vt.VA_SLOT14, mem_arg=0, mem_offset=0x84, mem_size=24)
            live.install("apply", vt.VA_APPLY, mem_arg=1, mem_offset=0, mem_size=8)
            live.install("adapter", VA_ADAPTER, mem_arg=0, mem_offset=0, mem_size=8)
            try:
                row["touch_api"] = live.touch.open()
                row["window"] = [live.width, live.height]
                row["foreground_is_game"] = vt.user32.GetForegroundWindow() == hwnd
                vt.pump(0.6)
                live.mark()
                vt.pump(0.5)
                live.remember_game(live.drain())
                if not live.game or not live.options:
                    raise RuntimeError(
                        "adapter/getMaxFrameRate were not hit; no game or Options pointer"
                    )
                row["option_table"] = live.option_table()
                row["option_bounds"] = {
                    name: live.option_bounds(oid)
                    for name, oid in OPTION_IDS.items()
                    if name in OPTION_BOUNDS_IDS
                }
                live.timer = vt._u64(client, live.game + GAME_TIMER)
                head = vt._read(client, live.timer, 0x40)
                row["timer"] = {
                    "game": hex(live.game),
                    "timer": hex(live.timer),
                    "ticks_per_second": struct.unpack_from("<f", head, 0)[0]
                    if len(head) == 0x40
                    else None,
                    "time_scale": struct.unpack_from("<f", head, 0x0C)[0]
                    if len(head) == 0x40
                    else None,
                    "adjust_time": struct.unpack_from("<f", head, 0x38)[0]
                    if len(head) == 0x40
                    else None,
                    "stepping_tick": struct.unpack_from("<f", head, 0x3C)[0]
                    if len(head) == 0x40
                    else None,
                }
                watch = live.call(
                    client.watch_set,
                    live.timer + ALPHA,
                    size=4,
                    mode="w",
                    thread="both",
                    tag="alpha",
                    depth=1,
                    sample=True,
                )
                if watch.get("id") is None:
                    raise RuntimeError(f"watch_set failed: {watch}")
                live.watch_id = int(watch["id"])
                for tag, va in LIMIT_PATHS if os.environ.get(PROBES_MARK) == "1" else ():
                    probe = live.call(
                        client.watch_set,
                        live.base + (va - vt.IMAGE_BASE),
                        size=1,
                        mode="x",
                        thread="both",
                        tag=tag,
                        depth=1,
                        sample=False,
                    )
                    if probe.get("id") is None:
                        raise RuntimeError(f"watch_set {tag} failed: {probe}")
                    live.probes.append(int(probe["id"]))
                row["fps_idle"] = live.measure(IDLE_SECONDS)
                live.wake(0.6, 0.5)
                row["mode_after_wake"] = live.mode_after_wake
                row["look"] = [live.single(100) for _ in range(REPEATS)]
                row["limiter_mid"] = live.limiter_state()
                row["drag"] = [live.drag(DRAG_TICKS) for _ in range(DRAGS)]
                row["fps_after"] = live.measure(IDLE_SECONDS)
                row["touch_frames"] = live.touch.frames
                row["touch_failures"] = live.touch.failures
                row["lost"] = live.lost
                row["injections_refused"] = live.refused
                row["live_ok"] = True
            finally:
                # An unfocused world is paused and the mod does not answer: do not sit out a timeout
                # per request.  dev.py closes this session's game as soon as the exec returns.
                alive = not live.interrupted or _answers(client)
                live.touch.close()
                for watch_id in (
                    [live.watch_id] if live.watch_id is not None else []
                ) + live.probes:
                    if alive:
                        client.watch_clear(watch_id, timeout=3.0)
                for hook in live.hooks.values():
                    if alive:
                        client.request(
                            {"cmd": "hook_rm", "id": int(hook["id"])}, "hook_removed", timeout=3.0
                        )
                vt.pump(0.4)
                if alive:
                    client.state()  # the mod must still answer once the diagnostics are gone
    finally:
        vt.user32.UnhookWindowsHookEx(wt.HANDLE(mouse))
        vt.user32.UnhookWindowsHookEx(wt.HANDLE(key))
    return row


# --------------------------------------------------------------------------- orchestration


def _options_for(label: str) -> dict[str, str]:
    for name, values in SESSIONS:
        if name == label:
            return {**BASE_OPTIONS, **values}
    raise SystemExit(f"unknown session {label!r}; choose from {[s[0] for s in SESSIONS]}")


def run_session(label: str, probes: bool) -> int:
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
    if probes:
        env[PROBES_MARK] = "1"
    done = subprocess.run(cmd, cwd=str(ROOT), check=False, env=env)
    print(f"[session {label}] exit {done.returncode}", flush=True)
    if done.returncode != 0:
        # a hung game cannot save; it is this script's own instance, so drop it before finishing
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
        "out/touch-fps-limit-options.orig differs from options.txt: an earlier run was killed before "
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
    if stage == "live":
        if not child:
            raise SystemExit(
                "--stage=live runs only inside a dev.py session started by this script"
            )
        label = vt._arg(args, "label") or "adhoc"
        try:
            row = stage_live(label)
        except (SessionInterrupted, InjectionRefused) as exc:
            print(f"live {label}: interrupted ({exc})", flush=True)
            return EXIT_INTERRUPTED
        save(label, row)
        looks = [g for g in row["look"] if g.get("spot")]
        print(
            f"live {label}: ok (idle fps {row['fps_idle']['fps']}, "
            f"{len(looks)} single drags, {len(row['drag'])} continuous drags)",
            flush=True,
        )
        return 0
    if child:
        raise SystemExit("refusing to orchestrate from inside a session")
    if stage == "run":
        probes = "--probes" in args
        only = [name for name in (vt._arg(args, "only") or "").split(",") if name]
        labels = [name for name, _ in SESSIONS if not only or name in only]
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
                    code = run_session(label, probes and label in PROBE_SESSIONS)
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


def _close(got: float, want: float, rel: float) -> bool:
    return abs(got - want) <= rel * max(abs(want), 1e-9)


def _mode(rows: list[dict[str, int]] | None) -> int | None:
    return next((int(r["mode"]) for r in rows or []), None)


def _multiple(g: float, n: int) -> bool:
    """g is a whole number of milliseconds (0.02) or, when the 1/60 s alignment is active, of 1/3 tick."""

    tol = g_tolerance(n)
    return abs(g / 0.02 - round(g / 0.02)) * 0.02 <= tol or abs(g * 3 - round(g * 3)) / 3 <= tol


def verify() -> int:
    data = load()
    model = static_model()
    checks: dict[str, bool] = {}
    report: dict[str, Any] = {"sessions": {}}
    target = {name: int(values["gfx_max_framerate_advanced"]) for name, values in SESSIONS}
    checks["all_sessions"] = all(name in data and data[name].get("live_ok") for name, _ in SESSIONS)
    for name, row in sorted(data.items()):
        if not isinstance(row, dict) or not row.get("fps_idle"):
            continue
        idle, after = row["fps_idle"], row["fps_after"]
        looks = [g for g in row["look"] if g.get("spot") and g.get("sum_g") is not None]
        drags = [d for d in row["drag"] if d.get("ratio") is not None]
        fps, want = float(idle["fps"]), target.get(name)
        session: dict[str, Any] = {
            "fps_idle": fps,
            "fps_after": after["fps"],
            "frame_ms": [idle["stats"]["mean"], idle["stats"]["std"]],
            "calls": sorted({g["calls"] for g in looks}),
            "sum_g": [
                _stats([g["sum_g"] for g in looks])[k] for k in ("mean", "min", "max", "std")
            ],
            "drag_ratio": [d["ratio"] for d in drags],
            "limit_paths_per_frame": idle.get("limit_paths_per_frame", {}),
            "fps_seen": idle["limiter_before"]["options"]["gfx_max_framerate_advanced"]["int"],
        }
        ok = True
        seen = int(idle["limiter_before"]["options"]["gfx_max_framerate_advanced"]["int"])
        session["fps_seen"] = seen
        if want and name != "slider_only":  # capped: the game kept the snapped value and holds it
            expect = int(model["slider_snap"].get(str(want), want))
            ok &= seen == expect
            ok &= _close(fps, expect, 0.02) and _close(float(after["fps"]), expect, 0.02)
        else:  # unlimited or the slider key only: only recorded
            ok &= fps > 100
        if name == "vsync":
            ok &= _close(fps, round(fps / 30) * 30, 0.02)  # a whole multiple of 30 Hz
            session["vsync_rate"] = round(fps / 30) * 30
        if name == "slider_only":
            other = idle["limiter_before"]["options"]["gfx_max_framerate"]["int"]
            ok &= other == 60 and seen == 0
            session["fps_seen_other_key"] = other
        if row.get("probes"):
            if want and name != "slider_only":
                ok &= idle["limit_paths_per_frame"].get("limit_remaining_pos", 0) >= 0.95
            else:
                ok &= idle["limit_paths_per_frame"].get("limit_fps_le_0", 0) >= 0.95
                ok &= "limit_stamp_write" not in idle["limit_paths"]
        ok &= (row.get("inventory") or {}).get("spyglass_after") is False
        for key in OPTION_BOUNDS_IDS:  # both frame-rate options carry the slider's table
            bounds = (row.get("option_bounds") or {}).get(key) or {}
            ok &= (
                bounds.get("vtable") == hex(SLIDER_OPTION_VTABLE)
                and bounds.get("table") == list(SLIDER_TABLE)
                and bounds.get("hi") == max(SLIDER_TABLE)
                and bounds.get("lo") == min(SLIDER_TABLE)
            )
        # gestures: Touch mode throughout, no hardware input, every drag adopted, T as the model says
        ok &= all(
            _mode(g["mode_before"]) == 2
            and _mode(g["mode_after"]) == 2
            and g["hardware_events"] == [0, 0]
            for g in looks
        )
        ok &= (
            all(
                _mode(d["mode_before"]) == 2 and d["hardware_events"] == [0, 0] and d["a2_a3_zero"]
                for d in drags
            )
            and len(drags) == DRAGS
        )
        ok &= all(_close(g["T"], model["t_single_dx100"], 1e-5) for g in looks)
        # Σg: within a frame interval of 1; g: whole milliseconds or whole 1/60 s steps
        frame_ms = float(idle["max_ms"])
        ok &= all(abs(g["sum_g"] - 1) <= frame_ms / MS_PER_TICK + 0.03 for g in looks)
        # ... for at least 97% of them: the frame on which the alignment credit reaches its cap is a
        # one-off mixture (measured once in ~190 frames while unlimited).
        values = [(v, g["n"] or 1) for g in looks for v in g["g"]]
        values += [(v, it["n"]) for d in drags for it in d["intervals"] for v in it["g"]]
        share = sum(_multiple(v, n) for v, n in values) / len(values) if values else 0.0
        session["g_multiple_share"] = round(share, 4)
        ok &= share >= 0.97
        ok &= all(g["calls"] >= 1 for g in looks)
        # the state angle follows Σ turn.yaw (no rollback), and long drags average to the nominal
        ok &= all(abs(d["d_yaw"] - sum(t[3] for t in d["turns"])) < 0.05 for d in drags)
        whole = abs(want / TPS - round(want / TPS)) < 1e-9 if want else True
        slack = (
            0.05 if whole or not want else 0.25
        )  # 1.5 / 2.5 frames per tick: boundary ticks count
        ok &= all(abs(d["ratio"] - 1) <= slack for d in drags)
        checks[name] = bool(ok)
        session["ok"] = bool(ok)
        report["sessions"][name] = session
    failed = sorted(name for name, ok in checks.items() if not ok)
    report["failed"] = failed
    report["checks"] = checks
    print("VERIFY " + json.dumps(report, ensure_ascii=False), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
