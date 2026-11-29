"""Tap (1-tick key press) displacement baseline for Minecraft Bedrock 1.26.51.01.

Two stages share one file:

``--stage live`` (default)
    runs inside a world and writes the raw per-tick rows to
    ``out/tapping-1.26.51.01.json`` (git-ignored).
``--stage verify``
    never touches the game: it replays the float32 recursion on the saved rows
    and enforces the hard assertions, so every number in the report can be
    recomputed without a running client.

Every trial is accepted only when the recorded ``MoveInputComponent.mMoveVector``
proves that the press reached the movement system for exactly the requested
number of ticks.  Anything else is kept under ``rejected`` and retried, so a
0-tick or 2-tick artefact can never enter the 1-tick table.

Model (every operation in float32, see ``replay``):

    d(t)   = mpd(t-1) + a(t)      displacement executed in row t
    mpd(t) = d(t) * friction      what row t leaves in StateVector.mPosDelta,
                                  zeroed when |d(t)| < FLT_EPSILON
    friction = slip * 0.91 on the ground, 0.91 airborne
    a(t)   = 0.98 * speed * mMoveVector   (0.02 instead of 0.1 airborne)
"""

from __future__ import annotations

import argparse
import ctypes
import itertools
import json
import math
import struct
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "driver").is_dir())
OUT = ROOT / "out" / "tapping-1.26.51.01.json"

STATE_VECTOR = 0x1B5D5238
MOVE_INPUT = 0x018B1887
AABB_SHAPE = 0xBAC1B3CF
ITEM_IN_USE = 0x05B90AEF
SWIFT_SNEAK = 0xCDD62A2C

FLT_EPSILON = 1.1920928955078125e-07
JUMP_AIR_TICKS = 11  # airborne rows of a flat-ground jump (impulse row excluded)
CEILING_AIR_TICKS = 2
LEAD_ROWS = 8
IDLE_GATE_SECONDS = 8.0

WATCH = [
    {"component_id": STATE_VECTOR, "offset": 0x1C, "size": 4, "name": "mpd_y", "fmt": "f32"},
    {"component_id": STATE_VECTOR, "offset": 0x20, "size": 4, "name": "mpd_z", "fmt": "f32"},
    {"component_id": STATE_VECTOR, "offset": 0x18, "size": 4, "name": "mpd_x", "fmt": "f32"},
    {"component_id": MOVE_INPUT, "offset": 0x24, "size": 8, "name": "mi_xz", "fmt": "u64"},
]

# Community table under verification (MCBE_Parkour_wiki old-README, "Tap setups").
OLD_TABLE = {
    "walk": 0.21585904,
    "shift": 0.06475772,
    "sprint": 0.28061674,
    "walk_use": 0.04317181,
    "shift_use": 0.01295154,
    "sprint_use": 0.05612335,
    "a7_walk": 0.05888635,
    "a7_shift": 0.01766591,
    "a7_sprint": 0.07655225,
    "a7_walk_use": 0.01177727,
    "a7_shift_use": 0.00353318,
    "a7_sprint_use": 0.01531045,
}
SLIP = {
    "grass": 0.6,
    "soul_sand": 0.6,
    "slime": 0.8,
    "ice": 0.98,
    "packed_ice": 0.98,
    "blue_ice": 0.989,
}


def surface_scale(surface: str) -> float:
    """Ground acceleration scale of a surface relative to ordinary ground.

    Ice-family blocks scale by ``(0.6 / slip)^3``; soul sand keeps 0.6
    slipperiness but scales the acceleration by ``(0.546 / m)^3`` with
    ``m = 0.6 * 1.225 * 0.91`` (slowing-blocks-12651 section 4).
    """
    if surface == "soul_sand":
        m = fmul(fmul(f32(0.6), f32(1.225)), f32(0.91))
        ratio = fdiv(f32(0.546), m)
        return fmul(fmul(ratio, ratio), ratio)
    return slip_scale(SLIP[surface])


# Rows to keep recording after the last possible press tick, per surface.
TAIL = {
    "grass": 30,
    "soul_sand": 34,
    "slime": 50,
    "ice": 118,
    "packed_ice": 118,
    "blue_ice": 124,
}


# ------------------------------------------------------------------ float32 ----
def f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def fadd(a: float, b: float) -> float:
    return f32(a + b)


def fmul(a: float, b: float) -> float:
    return f32(a * b)


def fdiv(a: float, b: float) -> float:
    return f32(a / b)


def ulp(value: float) -> float:
    """Spacing of float32 at ``|value|``."""
    value = abs(float(value))
    if value == 0.0:
        return 2.0**-149
    return 2.0 ** (math.frexp(value)[1] - 24)


def ulps(predicted: float, observed: float) -> float:
    """Residual of ``predicted`` against ``observed`` in float32 ULP."""
    if predicted == observed:
        return 0.0
    return (predicted - observed) / max(ulp(observed), ulp(predicted))


def friction(slip: float) -> float:
    return fmul(f32(slip), f32(0.91))


def slip_scale(slip: float) -> float:
    """Ground acceleration scale ``(0.6 / slip)^3`` (exactly ``1`` on ordinary ground)."""
    ratio = fdiv(f32(0.6), f32(slip))
    return fmul(fmul(ratio, ratio), ratio)


def accel_values(kind: str, mi: float, scale: float = 1.0) -> list[float]:
    """Values ``0.98 * speed * mi [* scale]`` can take under different multiply orders."""
    if kind == "air":
        factors = [f32(0.98), f32(0.02)]
    elif kind == "air_sprint":
        factors = [f32(0.98), f32(0.02), f32(1.3)]
    elif kind == "sprint":
        factors = [f32(0.98), f32(0.1), f32(1.3)]
    else:
        factors = [f32(0.98), f32(0.1)]
    factors.append(f32(mi))
    if scale != 1.0:
        factors.append(f32(scale))
    return sorted({_ordered_product(order) for order in itertools.permutations(factors)})


def _ordered_product(order: tuple[float, ...]) -> float:
    product = 1.0
    for factor in order:
        product = fmul(product, factor)
    return product


def slide(
    slip: float, a: float, ticks: int = 1, eps_mode: str = "input", stick: bool = False
) -> dict[str, Any]:
    """Real-arithmetic reference slide on ``slip`` started by a press of ``ticks`` rows.

    Same loop as :func:`replay_axis` without float32 rounding: ``rows`` counts the
    executed displacements until ``mPosDelta`` is zeroed.
    """
    glue = (STICK["slime"][0] + STICK["slime"][1] * 0.0784) if stick else 1.0
    f = slip * 0.91 * glue
    ds: list[float] = []
    mpd = 0.0
    row = 0
    while row < 100000:
        press = row < ticks
        d = mpd + (a if press else 0.0)
        if d == 0.0:
            break
        ds.append(d)
        if eps_mode == "product":
            mpd = d * f
            if mpd < FLT_EPSILON:
                mpd = 0.0
        else:
            mpd = 0.0 if d < FLT_EPSILON else d * f
        if mpd == 0.0 and row + 1 >= ticks:
            break
        row += 1
    return {
        "rows": len(ds),
        "sum": math.fsum(ds),
        # Summing d(t) - f*d(t-1) over all rows telescopes to ``ticks * a``, and
        # the same sum is (1 - f) * total, so an N-tick press travels exactly
        # N times a 1-tick press.
        "infinite": a * ticks / (1.0 - f),
    }


# ------------------------------------------------------------------- idle ----
class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds() -> float:
    """Seconds since the last real keyboard/mouse event (``-1`` when unknown)."""
    info = _LastInputInfo()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return -1.0
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0


def idle_gate(where: str, *, wait_seconds: float = 600.0) -> float:
    """Block until the machine has been idle for ``IDLE_GATE_SECONDS``."""
    waited = 0.0
    idle = idle_seconds()
    while 0.0 <= idle < IDLE_GATE_SECONDS and waited < wait_seconds:
        time.sleep(2.0)
        waited += 2.0
        idle = idle_seconds()
    print(f"[idle] {where}: idle={idle:.1f}s waited={waited:.0f}s", flush=True)
    if 0.0 <= idle < IDLE_GATE_SECONDS:
        raise SystemExit(f"{where}: user is active (idle {idle:.1f}s); refusing to run")
    return idle


# --------------------------------------------------------------- analysis ----
def mi_active(row: dict[str, Any]) -> bool:
    return abs(row["mi_z"] or 0.0) > 1e-6 or abs(row["mi_x"] or 0.0) > 1e-6


def moved(row: dict[str, Any]) -> bool:
    """The player's position changed in this row (completed displacement).

    Only the completed displacement counts: a sprint-jump impulse lands in
    ``mPosDelta`` of the impulse row itself while the key that caused the sprint
    was seen in that same row, so ``mPosDelta`` would hide the one-row input lag.
    """
    return abs(row["vz"]) > 0.0 or abs(row["vx"]) > 0.0


def locate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    active = [i for i, row in enumerate(rows) if mi_active(row)]
    motion = [i for i, row in enumerate(rows) if moved(row)]
    impulse = [i for i, row in enumerate(rows) if (row["mpd_y"] or 0.0) > 0.4]
    landing = None
    airborne = 0
    if impulse:
        for index in range(impulse[0] + 1, len(rows)):
            if rows[index]["on_ground"]:
                landing = index
                break
            airborne += 1
    return {
        "active": active,
        "motion": motion,
        "impulse": impulse,
        "landing": landing,
        "airborne": airborne,
        "lead": (motion[0] - active[0]) if active and motion else None,
    }


def validate_ground(
    rows: list[dict[str, Any]], n: int, keys: tuple[str, ...] = ("w",)
) -> str | None:
    """Hard gate for a ground press: exactly ``n`` active ticks, starting from rest."""
    info = locate(rows)
    active = info["active"]
    if not active:
        return "press never reached mMoveVector (0 active ticks)"
    if len(active) != n:
        return f"active ticks {len(active)} != {n}"
    if active != list(range(active[0], active[0] + n)):
        return f"active ticks not contiguous: {active}"
    if info["impulse"]:
        return "unexpected jump impulse"
    if info["motion"] and info["motion"][0] < active[0]:
        return "already moving before the press"
    if info["lead"] not in (0, 1):
        return f"input/motion lead {info['lead']}"
    if any(not row["on_ground"] for row in rows):
        return "left the ground"
    for key in keys:
        count = sum(1 for row in rows if row[key])
        if count != n:
            return f"key {key} recorded in {count} rows != {n}"
    return None


def validate_hold(rows: list[dict[str, Any]], minimum: int = 20) -> str | None:
    """Gate for the sprint-then-rmb control: one contiguous forward hold of at
    least ``minimum`` active ticks (the macro releases the keys when it ends)."""
    info = locate(rows)
    active = info["active"]
    if len(active) < minimum:
        return f"active ticks {len(active)} < {minimum}"
    if active != list(range(active[0], active[0] + len(active))):
        return f"forward input is not one contiguous hold: {active[:3]}..{active[-3:]}"
    if any(not row["on_ground"] for row in rows):
        return "left the ground"
    return None


def validate_air(
    rows: list[dict[str, Any]],
    press_rows: list[int],
    air_ticks: int | None,
    keys: tuple[str, ...] = ("w",),
    allow_early: bool = False,
) -> str | None:
    """Hard gate for an airborne press.

    Requires one impulse row, ``air_ticks`` airborne rows, a landing followed by
    ground for the rest of the window, and the press landing exactly on
    ``press_rows`` (displacement rows counted from the impulse row: 0 = impulse
    tick, 1.. = airborne ticks, ``air_ticks + 1`` = the touchdown tick).
    """
    info = locate(rows)
    if len(info["impulse"]) != 1:
        return f"impulse rows {info['impulse']} (want exactly one)"
    j = info["impulse"][0]
    if not allow_early and info["motion"] and info["motion"][0] < j:
        return "already moving before the impulse"
    if info["landing"] is None:
        return "never landed inside the recording window"
    if air_ticks is not None and info["airborne"] != air_ticks:
        return f"airborne rows {info['airborne']} != {air_ticks}"
    if any(not row["on_ground"] for row in rows[info["landing"] :]):
        return "left the ground again after landing"
    active = info["active"]
    lead = int(info["lead"] or 0) if active else 0
    if active and info["lead"] not in (0, 1):
        return f"input/motion lead {info['lead']}"
    got = [index - j + lead for index in active]
    if allow_early:
        got = [value for value in got if value >= 0]
    if got != press_rows:
        return f"press displacement landed on rows {got} (want {press_rows})"
    for key in keys:
        count = sum(1 for row in rows if row[key])
        if count != len(press_rows):
            return f"key {key} recorded in {count} rows != {len(press_rows)}"
    return None


FRICTION_RULES = ("prev", "same")
EPS_MODES = ("input", "product")
GROUND_FAMILY = {"air": "ground", "air_sprint": "sprint"}
AIR_FAMILY = {"ground": "air", "sprint": "air_sprint"}
PLAIN_SPEED = {"ground": 0.1, "sprint": 0.13, "air": 0.02, "air_sprint": 0.026}
# Slime (and honey) multiply the horizontal mPosDelta of a non-sneaking entity
# standing on them by 0.4 + 0.2*|mPosDelta.y| when |mPosDelta.y| < 0.1
# (HoneyBlock::onStandOn, honey-block-12651 section 6); on the ground the
# pending vertical delta is the gravity step -0.0784, so the factor is 0.41568.
STICK = {"slime": (0.4, 0.2, 0.1)}


def row_kind(kind: str, rows: list[dict[str, Any]], index: int, friction_rule: str) -> str:
    """Acceleration family of row ``index``, selected by the ground flag that also
    selects the friction (the previous row's unless ``friction_rule`` is ``same``)."""
    grounded = rows[index]["on_ground"] if friction_rule == "same" else rows[index - 1]["on_ground"]
    return GROUND_FAMILY.get(kind, kind) if grounded else AIR_FAMILY.get(kind, kind)


def plain_accel(family: str, mi: float, scale: float) -> float:
    return 0.98 * PLAIN_SPEED[family] * mi * scale


def replay_axis(
    rows: list[dict[str, Any]],
    start: int,
    lead: int,
    *,
    axis: str,
    slip: float,
    scale: float,
    kind: str,
    eps_mode: str,
    friction_rule: str,
    impulse_row: int | None,
    impulse: float,
    rounded: bool = True,
    stick: bool = False,
) -> dict[str, Any]:
    """Replay one horizontal axis from ``start`` (float32, or plain arithmetic).

    Every press row adds the acceleration of its family (``row_kind``).  The
    value is the multiply order of ``0.98 * speed * mi [* scale]`` that
    reproduces the first press row of that family best (the residual is
    reported in ULP).  ``lead`` is how many rows the input flag runs ahead of
    the motion it causes.  ``eps_mode`` picks where ``FLT_EPSILON`` is compared
    (``input``: on ``d`` before the friction multiply; ``product``: on the
    result).  The replay covers every row with ``d != 0`` plus the row where
    ``mPosDelta`` is zeroed.
    """
    add, mul = (fadd, fmul) if rounded else (lambda a, b: a + b, lambda a, b: a * b)
    drag_ground = friction(slip) if rounded else slip * 0.91
    drag_air = f32(0.91) if rounded else 0.91
    mkey, ikey = f"mpd_{axis}", f"mi_{axis}"
    accel: dict[str, float] = {}
    accel_ulp: dict[str, float] = {}
    out: list[dict[str, Any]] = []
    mpd = 0.0
    for index in range(start, len(rows)):
        # A row is a press row exactly when the input flag is live ``lead`` rows
        # earlier; the impulse row of a sprint-jump press is replayed without one.
        press = index - lead >= 0 and mi_active(rows[index - lead])
        family = row_kind(kind, rows, index, friction_rule)
        grounded = (
            rows[index]["on_ground"] if friction_rule == "same" else rows[index - 1]["on_ground"]
        )
        drag = drag_ground if grounded else drag_air
        boost = impulse if (impulse and index == impulse_row) else 0.0
        vertical = abs(rows[index]["mpd_y"] or 0.0)
        glue = 1.0
        if stick and grounded and not rows[index]["sneak"] and vertical < STICK["slime"][2]:
            glue = add(STICK["slime"][0], mul(STICK["slime"][1], vertical))

        def after_of(
            candidate: float,
            mpd: float = mpd,
            drag: float = drag,
            boost: float = boost,
            glue: float = glue,
        ) -> float:
            value = add(mpd, candidate)
            if eps_mode == "product":
                value = mul(value, drag)
                if abs(value) < FLT_EPSILON:
                    value = 0.0
            else:
                value = 0.0 if abs(value) < FLT_EPSILON else mul(value, drag)
            # friction first, then the slime/honey factor (measured order)
            return add(mul(value, glue), boost)

        if press and family not in accel:
            mi = abs(rows[index - lead][ikey] or 0.0)
            ideal = accel_values(family, mi, scale) if rounded else [plain_accel(family, mi, scale)]
            # Both axes of a diagonal press round their acceleration a couple of
            # ULP away from every ideal product order (see the report), so the
            # search also looks a few ULP around the ideal values; the reported
            # ``accel_ulp`` is that distance (0 for every straight press).
            candidates = list(ideal)
            for value in ideal if rounded else ():
                if value <= 0.0:
                    continue
                bits = struct.unpack("<I", struct.pack("<f", value))[0]
                candidates.extend(
                    struct.unpack("<f", struct.pack("<I", bits + step))[0]
                    for step in range(-8, 9)
                    if 0 <= bits + step < 0x7F800000
                )
            best = min(candidates, key=lambda value: abs(ulps(after_of(value), rows[index][mkey])))
            accel[family] = best
            accel_ulp[family] = max(
                abs(ulps(best, min(ideal, key=lambda value: abs(value - best)))),
                abs(ulps(after_of(best), rows[index][mkey])),
            )
        d = add(mpd, accel[family] if press else 0.0)
        if d == 0.0 and index > start and not (impulse and index == impulse_row):
            break
        after = after_of(accel[family] if press else 0.0)
        out.append({"index": index, "d": d, "mpd": after, "drag": drag, "family": family})
        mpd = after
        if mpd == 0.0 and not (index + 1 - lead < len(rows) and mi_active(rows[index + 1 - lead])):
            break
    return {"rows": out, "accel": accel, "accel_ulp": accel_ulp}


def position_chain(lo: float, hi: float, steps: list[float]) -> list[float]:
    """Centres of an AABB whose ``min``/``max`` are translated by ``steps``."""
    centres = [fmul(fadd(lo, hi), 0.5)]
    for step in steps:
        lo = fadd(lo, step)
        hi = fadd(hi, step)
        centres.append(fmul(fadd(lo, hi), 0.5))
    return centres


def pos_tol(*values: float) -> float:
    """|z(t) - z(t-1) - d(t)| bound: centre re-rounding costs up to 1.5 float32 ULP."""
    return 1.6 * max(ulp(value) for value in values)


def analyse_axis(
    rows: list[dict[str, Any]],
    start: int,
    lead: int,
    *,
    axis: str,
    slip: float,
    scale: float,
    kind: str,
    eps_mode: str,
    friction_rule: str,
    impulse_row: int | None,
    impulse: float,
    lo: float | None,
    hi: float | None,
    stick: bool = False,
) -> dict[str, Any]:
    mkey = f"mpd_{axis}"
    vkey = f"v{axis}"
    common: dict[str, Any] = {
        "axis": axis,
        "slip": slip,
        "scale": scale,
        "kind": kind,
        "eps_mode": eps_mode,
        "friction_rule": friction_rule,
        "impulse_row": impulse_row if impulse else None,
        "impulse": impulse,
        "stick": stick,
    }
    pred = replay_axis(rows, start, lead, **common)
    real = replay_axis(rows, start, lead, rounded=False, **common)
    steps = pred["rows"]
    mpd_resid = [ulps(step["mpd"], rows[step["index"]][mkey]) for step in steps]
    # A server-authoritative correction rewrites position and mPosDelta mid-slide;
    # everything before that row must still replay bit-exactly.
    diverged = next((k for k, value in enumerate(mpd_resid) if abs(value) > 64.0), None)
    upto = len(steps) if diverged is None else diverged
    d_resid = [
        abs(step["d"] - rows[step["index"]][vkey])
        - pos_tol(rows[step["index"]][axis], rows[step["index"] - 1][axis])
        for step in steps[:upto]
    ]
    stop = steps[-1]["index"]
    centres = (
        position_chain(lo, hi, [step["d"] for step in steps[:upto]])
        if lo is not None and hi is not None
        else []
    )
    first = steps[0]
    intact = diverged is None
    # Rows the recording shows from ``start`` up to and including the row where
    # mPosDelta is zeroed (last non-zero row + 1); the replay must cover exactly
    # that many rows.
    last_live = max(i for i in range(start, len(rows)) if rows[i][mkey] != 0.0)
    return {
        "mi": abs(
            rows[next(i for i in range(start - lead, len(rows)) if mi_active(rows[i]))][
                f"mi_{axis}"
            ]
            or 0.0
        ),
        "obs_rows": last_live - start + 2,
        "rows_match": intact and (upto == last_live - start + 2),
        "first_d": rows[start][vkey],
        "first_mpd": rows[start][mkey],
        "first_family": first["family"],
        "accel_model": pred["accel"],
        "accel_ulp": max(pred["accel_ulp"].values(), default=0.0),
        "diverged_tick": (
            None if intact else rows[steps[diverged]["index"]]["tick"] - rows[0]["tick"]
        ),
        "chain_rows": sum(1 for step in steps[:upto] if step["d"] != 0.0),
        "moved_rows": sum(1 for step in steps[:upto] if rows[step["index"]][vkey] != 0.0),
        "mpd_last_nonzero": rows[stop - 1][mkey] if intact and stop > start else None,
        "d_last": next(step["d"] for step in reversed(steps) if step["d"] != 0.0)
        if intact
        else None,
        "mpd_zero_at_stop": intact and rows[stop][mkey] == 0.0,
        "rest_after_stop": intact
        and all(row[vkey] == 0.0 and row[mkey] == 0.0 for row in rows[stop + 1 :]),
        "mpd_max_ulp": max((abs(value) for value in mpd_resid[:upto]), default=0.0),
        "mpd_exact_rows": sum(1 for value in mpd_resid[:upto] if value == 0.0),
        "mpd_rows": upto,
        "d_max_excess": max(d_resid) if d_resid else 0.0,
        "sum_d": math.fsum(step["d"] for step in steps),
        "sum_real": math.fsum(step["d"] for step in real["rows"]),
        "rows_real": len(real["rows"]),
        "pos_rows": len(centres) if centres else 0,
        "pos_exact_rows": sum(
            1 for k, centre in enumerate(centres) if rows[start - 1 + k][axis] == centre
        ),
        "pos_final_exact": bool(centres)
        and (centres[-1] == rows[steps[upto - 1]["index"]][axis] if intact else True),
        "total": rows[-1][axis] - rows[start - 1][axis],
        "start_pos": rows[start - 1][axis],
        "series": [
            [
                rows[step["index"]]["tick"] - rows[0]["tick"],
                step["d"],
                step["mpd"],
                step["drag"],
                step["family"],
            ]
            for step in steps[:14]
        ],
    }


def analyse(
    trial: dict[str, Any],
    *,
    eps_mode: str = "input",
    friction_rule: str = "prev",
) -> dict[str, Any]:
    """Replay one accepted trial and return every residual the report needs."""
    rows = trial["rows"]
    info = locate(rows)
    active = info["active"]
    lead = int(info["lead"] or 0)
    slip = float(trial["slip"])
    impulse_row = info["impulse"][0] if info["impulse"] else None
    impulse = f32(0.2) if trial.get("jump_impulse") else 0.0
    aabb = (trial.get("rest") or {}).get("aabb") or {}
    mins, maxs = aabb.get("min"), aabb.get("max")
    flight: dict[str, Any] = {
        "kind": trial["kind"],
        "slip": slip,
        "scale": float(trial.get("scale", 1.0)),
        "lead": lead if active else None,
        "active_ticks": len(active),
        "airborne": info["airborne"],
        "landing_rel": (
            info["landing"] - impulse_row
            if info["landing"] is not None and impulse_row is not None
            else None
        ),
    }
    if not active:
        return {**flight, "active_rel": [], "press_rel": [], "no_press": True}
    # A sprint-jump control starts moving before its impulse row on purpose.
    start = info["motion"][0] if trial.get("pre_motion") else active[0] + lead
    if impulse and impulse_row is not None:
        start = min(start, impulse_row)  # the +0.2 sits in the impulse row's mPosDelta
    origin = impulse_row if impulse_row is not None else start - lead
    common: dict[str, Any] = {
        "slip": slip,
        "scale": float(trial.get("scale", 1.0)),
        "kind": trial["kind"],
        "eps_mode": eps_mode,
        "friction_rule": friction_rule,
        "impulse_row": impulse_row,
        "impulse": impulse,
        "stick": slip == SLIP["slime"],
    }
    z = analyse_axis(
        rows,
        start,
        lead,
        axis="z",
        lo=mins[2] if mins else None,
        hi=maxs[2] if maxs else None,
        **common,
    )
    out: dict[str, Any] = {
        **flight,
        "active_rel": [index - origin for index in active],
        "press_rel": [index + lead - origin for index in active],
        "z": z,
    }
    if trial.get("diag"):
        out["x"] = analyse_axis(
            rows,
            start,
            lead,
            axis="x",
            lo=mins[0] if mins else None,
            hi=maxs[0] if maxs else None,
            **common,
        )
        out["total_norm"] = math.hypot(z["total"], out["x"]["total"])
        out["sum_norm"] = math.hypot(z["sum_d"], out["x"]["sum_d"])
    return out


def trial_total(result: dict[str, Any]) -> float:
    if result.get("no_press"):
        return 0.0
    return float(result["total_norm"] if "total_norm" in result else result["z"]["total"])


AXIS_FIELDS = (
    "accel_model",
    "accel_ulp",
    "first_d",
    "first_mpd",
    "first_family",
    "diverged_tick",
    "chain_rows",
    "moved_rows",
    "d_last",
    "mpd_last_nonzero",
    "sum_d",
    "sum_real",
    "rows_real",
    "obs_rows",
    "total",
    "start_pos",
)
ALL_FIELDS = ("rows_match", "mpd_zero_at_stop", "rest_after_stop", "pos_final_exact")
MAX_FIELDS = ("accel_ulp", "mpd_max_ulp", "d_max_excess")
SUM_FIELDS = ("mpd_exact_rows", "mpd_rows", "pos_rows", "pos_exact_rows")


def summarise(
    data: dict[str, Any],
    *,
    eps_mode: str = "input",
    friction_rule: str = "prev",
) -> dict[str, Any]:
    """Per-label summary; pure, so ``--stage verify`` recomputes the same table."""
    summary: dict[str, Any] = {}
    for label, trials in data["trials"].items():
        results = [
            analyse(trial, eps_mode=eps_mode, friction_rule=friction_rule) for trial in trials
        ]
        axes = ("z", "x") if "x" in results[0] else (("z",) if "z" in results[0] else ())
        totals = [trial_total(result) for result in results]
        entry: dict[str, Any] = {
            "repeats": len(results),
            "kind": results[0]["kind"],
            "slip": results[0]["slip"],
            "scale": results[0]["scale"],
            "lead": sorted({result["lead"] for result in results}),
            "active_ticks": [result["active_ticks"] for result in results],
            "active_rel": results[0]["active_rel"],
            "press_rel": results[0]["press_rel"],
            "airborne": results[0]["airborne"],
            "landing_rel": results[0]["landing_rel"],
            "mi": {axis: results[0][axis]["mi"] for axis in axes},
            "total": totals[0],
            "total_min": min(totals),
            "total_max": max(totals),
            "bitwise_reproducible": len(set(totals)) == 1,
            "diag": [axis for axis in axes if axis != "z"],
            "corrected_repeats": sum(
                1
                for result in results
                if "z" in result and result["z"]["diverged_tick"] is not None
            ),
            "totals": sorted(set(totals)),
            "rejected": len(data.get("rejected", {}).get(label, [])),
            "series": results[0]["z"]["series"] if "z" in results[0] else [],
            "axes": {
                axis: {
                    **{field: results[0][axis][field] for field in AXIS_FIELDS},
                    **{
                        field: all(result[axis][field] for result in results)
                        for field in ALL_FIELDS
                    },
                    **{
                        field: max(result[axis][field] for result in results)
                        for field in MAX_FIELDS
                    },
                    **{
                        field: sum(result[axis][field] for result in results)
                        for field in SUM_FIELDS
                    },
                }
                for axis in axes
            },
        }
        if results[0].get("no_press"):
            entry["no_press"] = True
        summary[label] = entry
    return summary


def gate_check(spec: dict[str, Any], rows: list[dict[str, Any]]) -> str | None:
    """Run the serialisable input gate of a trial against its rows."""
    keys = tuple(spec.get("keys", ("w",)))
    kind = str(spec["type"])
    gates = {
        "ground": lambda: validate_ground(rows, int(spec["n"]), keys),
        "air": lambda: validate_air(
            rows,
            [int(v) for v in spec["rows"]],
            spec.get("air_ticks"),
            keys,
            bool(spec.get("allow_early")),
        ),
        "hold": lambda: validate_hold(rows, int(spec.get("minimum", 20))),
        "impulse": lambda: validate_impulse(rows),
    }
    if kind not in gates:
        raise ValueError(kind)
    reason = gates[kind]()
    if reason is None and spec.get("sprint_free") and any(row["sprint"] for row in rows):
        reason = "sprint flag was set although the gate demands sprint-free rows"
    return reason


def validate_impulse(rows: list[dict[str, Any]]) -> str | None:
    """Gate for calibration recordings: one jump from rest that lands again."""
    info = locate(rows)
    if len(info["impulse"]) != 1:
        return f"impulse rows {info['impulse']} (want exactly one)"
    if info["motion"] and info["motion"][0] < info["impulse"][0]:
        return "already moving before the impulse"
    if info["landing"] is None:
        return "never landed inside the recording window"
    return None


# Labels every full run must deliver; ``--only`` narrows the set for partial runs.
REQUIRED = {
    "ground": [
        "walk",
        "shift",
        "shift_pre",
        "ss1_same",
        "ss2_same",
        "ss3_same",
        "ss1_pre",
        "ss2_pre",
        "ss3_pre",
        "sprint_same",
        "sprint_prekey",
        "use_same_spyglass",
        "use_same_bread",
        "use_same_bow",
        "use_pre_spyglass",
        "use_pre_bread",
        "use_pre_bow",
        "shift_use_pre",
        "ss3_use_pre",
        "sprint_use_same",
        "sprint_use_pre",
        "sprint_then_rmb",
        "shield_shift",
        "shield_shift_rmb",
        "shield_walk_rmb",
        "diag_walk",
        "diag_shift_pre",
    ],
    # Air labels count the key tick k relative to the impulse row J: a key seen
    # on tick J+k moves the player on tick J+k+1.  A full jump has 11 airborne
    # rows J+1..J+11 and touches down on J+12, so k=11 is the old table's "A7".
    "air": [
        "jump_plain",
        "key_m1_walk",
        "key_0_walk",
        "key_1_walk",
        "key_6_walk",
        "key_10_walk",
        "key_m1_sprint",
        "key_0_sprint",
        "sprint_jump",
        "key_10_sprint",
        "key_10_shift",
        "a7_walk",
        "a7_shift",
        "a7_sprint",
        "a7_two",
        "a7_use_pre",
        "a7_use_pre_bread",
        "a7_use_pre_bow",
        "a7_use_same",
        "a7_shift_use_pre",
        "a7_sprint_use_pre",
        "a7_sprint_use_same",
        "key_10_use_pre",
        "key_10_shift_use_pre",
    ],
    # Under a 2-block ceiling the jump has 2 airborne rows and touches down on
    # J+3, so k=2 is the low-ceiling counterpart of A7.
    "ceiling": ["ceil_plain", "ceil_k0", "ceil_k1", "ceil_k2", "ceil_k01", "ceil_k12"],
    "multi": [f"multi_{mode}_{n}" for mode in ("walk", "shift_pre", "sprint") for n in range(1, 6)],
    "material": [f"mat_{surface}" for surface in SLIP],
}

# trial label -> key of OLD_TABLE ("A7" = key on the last airborne tick).
OLD_KEYS = {
    "walk": "walk",
    "shift": "shift",
    "sprint_same": "sprint",
    "use_pre_spyglass": "walk_use",
    "shift_use_pre": "shift_use",
    "sprint_use_pre": "sprint_use",
    "a7_walk": "a7_walk",
    "a7_shift": "a7_shift",
    "a7_sprint": "a7_sprint",
    "a7_use_pre": "a7_walk_use",
    "a7_shift_use_pre": "a7_shift_use",
    "a7_sprint_use_pre": "a7_sprint_use",
}


# Forward + sprint first pressed on the jump tick: the client's sprint-jump
# impulse is not reproduced by the server simulation, which pulls the player
# back mid-flight (see the report).  The replay must be bit-exactly identical
# up to that row and the correction itself must be present.
SERVER_CORRECTED = {"key_0_sprint"}
# Hold controls are not taps: they are reported row by row, not replayed as one.
CONTROL_LABELS = {"sprint_then_rmb"}


def control_rows(trial: dict[str, Any], count: int = 16) -> list[list[Any]]:
    """Rows of a hold control from its first key tick: offset, mMoveVector.z,
    sprint flag, completed displacement, pending mPosDelta.z."""
    rows = trial["rows"]
    first = next(i for i, row in enumerate(rows) if mi_active(row))
    return [
        [
            index - first,
            rows[index]["mi_z"],
            int(rows[index]["sprint"]),
            rows[index]["vz"],
            rows[index]["mpd_z"],
        ]
        for index in range(first, min(first + count, len(rows)))
    ]


def fmt(value: float) -> str:
    return repr(float(value))


VARIANTS = [(eps, rule) for eps in EPS_MODES for rule in FRICTION_RULES]


def verify(path: Path, args: argparse.Namespace) -> int:
    """Offline replay of a saved run: same gate, same model, hard assertions."""
    data = json.loads(path.read_text(encoding="utf-8"))
    sections = [name for name in args.only.split(",") if name and name in REQUIRED]
    failures: list[str] = []
    # A supplementary run (``--supplement``) replaces the trials of the labels
    # it contains, e.g. a label re-measured after a fixture fix.
    if args.supplement:
        extra = json.loads(Path(args.supplement).read_text(encoding="utf-8"))
        replaced = sorted(set(extra["trials"]) & set(data["trials"]))
        for label, trials in extra["trials"].items():
            data["trials"][label] = trials
        data["rejected"] = {
            **data.get("rejected", {}),
            **{k: v for k, v in extra.get("rejected", {}).items() if k in replaced},
        }
        data.setdefault("meta", {})["supplement"] = {
            "path": Path(args.supplement).name,
            "replaced_labels": replaced,
            "cleanup": extra.get("meta", {}).get("cleanup"),
        }
        print(f"supplement {Path(args.supplement).name} replaced labels: {replaced}")
        if extra.get("meta", {}).get("input_lock_released") is not True:
            failures.append("supplement run did not release the input lock")
        if not extra.get("meta", {}).get("cleanup", {}).get("ok"):
            failures.append(
                f"supplement cleanup incomplete: {extra.get('meta', {}).get('cleanup')}"
            )

    # The input gate is re-run from the stored rows, never trusted from the run.
    for label, items in data["trials"].items():
        for trial in items:
            reason = gate_check(trial["gate"], trial["rows"])
            if reason is not None:
                failures.append(f"{label}: stored trial fails its input gate: {reason}")

    # Two details of the engine are decided by the rows, not assumed: where
    # FLT_EPSILON is compared and which ground flag selects a row's friction.
    variants = {}
    for eps_mode, friction_rule in VARIANTS:
        summary = summarise(data, eps_mode=eps_mode, friction_rule=friction_rule)
        # A variant is judged by its worst residual and by replaying exactly as
        # many rows as the recording shows (a wrong truncation rule stops early).
        worst = max(
            (
                max(
                    axis["mpd_max_ulp"] + (0.0 if axis["rows_match"] else 1.0e6)
                    for axis in entry["axes"].values()
                )
                for label, entry in summary.items()
                if entry["axes"] and label not in SERVER_CORRECTED
            ),
            default=0.0,
        )
        variants[(eps_mode, friction_rule)] = (worst, summary)
    (eps_mode, friction_rule) = min(variants, key=lambda key: variants[key][0])
    summary = variants[(eps_mode, friction_rule)][1]
    print(
        "model variants (worst mPosDelta residual in ULP): "
        + ", ".join(
            f"eps={key[0]}/friction={key[1]}:{value[0]:g}" for key, value in variants.items()
        )
    )
    print(f"chosen: eps_mode={eps_mode}, friction_rule={friction_rule}")

    required = [label for name in sections for label in REQUIRED[name]]
    if args.labels:
        parts = args.labels.split(",")
        required = [label for label in required if any(part in label for part in parts)]
    for label in required:
        entry = summary.get(label)
        if entry is None:
            failures.append(f"{label}: no accepted trial")
            continue
        if entry["repeats"] < args.min_repeats and label not in CONTROL_LABELS:
            failures.append(f"{label}: only {entry['repeats']} accepted trials")
        if label in CONTROL_LABELS:
            continue
        corrected = label in SERVER_CORRECTED
        # The server correction is timing dependent, so a corrected label is
        # judged per repeat (exact up to the correction) and reported as a count.
        if not entry["bitwise_reproducible"] and not corrected:
            failures.append(
                f"{label}: repeats are not bit-identical "
                f"{entry['total_min']!r}..{entry['total_max']!r}"
            )
        for axis, axe in entry["axes"].items():
            if axe["mpd_max_ulp"] > args.max_ulp:
                failures.append(f"{label}/{axis}: mPosDelta residual {axe['mpd_max_ulp']:g} ULP")
            if axe["d_max_excess"] > 0.0:
                failures.append(
                    f"{label}/{axis}: displacement outside the position bound by {axe['d_max_excess']:g}"
                )
            if not corrected and not axe["rows_match"]:
                failures.append(
                    f"{label}/{axis}: replayed {axe['mpd_rows'] // entry['repeats']} rows, "
                    f"the recording shows {axe['obs_rows']}"
                )
            if not corrected and axe["diverged_tick"] is not None:
                failures.append(
                    f"{label}/{axis}: server correction inside the slide at row +{axe['diverged_tick']}"
                )
            # The engine's own multiply order for a diagonal axis or for the
            # (0.6/slip)^3 scale sits a few ULP away from every ideal product;
            # the chain replay stays bit-exact because it seeds the measured value.
            scaled = bool(entry.get("diag")) or entry["scale"] != 1.0
            limit = args.max_scaled_accel_ulp if scaled else args.max_ulp
            if axe["accel_ulp"] > limit:
                failures.append(
                    f"{label}/{axis}: acceleration {axe['accel_ulp']:g} ULP off every candidate order"
                )
            if not corrected and (not axe["mpd_zero_at_stop"] or not axe["rest_after_stop"]):
                failures.append(f"{label}/{axis}: slide did not stop cleanly")
            if not corrected and axe["pos_rows"] and not axe["pos_final_exact"]:
                failures.append(f"{label}/{axis}: predicted final position is not bit-exact")
    meta = data.get("meta", {})
    if not meta.get("input_lock_released"):
        failures.append("input lock was not released at the end of the run")
    if not meta.get("cleanup", {}).get("ok"):
        failures.append(f"cleanup incomplete: {meta.get('cleanup')}")

    def row(label: str) -> None:
        entry = summary.get(label)
        if entry is None:
            return
        if entry.get("no_press"):
            print(f"{label:22s} n={entry['repeats']} rej={entry['rejected']} (no press)")
            return
        z = entry["axes"]["z"]
        extra = ""
        if label in OLD_KEYS:
            old = OLD_TABLE[OLD_KEYS[label]]
            extra = f"  | old={old:.8f} old/measured={old / entry['total']:.5f}"
        accel = ",".join(f"{name}={value!r}" for name, value in z["accel_model"].items())
        correction = (
            ""
            if z["diverged_tick"] is None
            else f"  | server correction at row +{z['diverged_tick']}"
        )

        def sci(value: float | None) -> str:
            return "—" if value is None else f"{value:.3e}"

        print(
            f"{label:22s} n={entry['repeats']} rej={entry['rejected']} mi={fmt(entry['mi']['z'])} "
            f"a={{{accel}}} chain={z['chain_rows']} moved={z['moved_rows']} "
            f"d_last={sci(z['d_last'])} mpd_last={sci(z['mpd_last_nonzero'])} "
            f"total={entry['total']!r} sum_d={z['sum_d']:.9f} real={z['sum_real']:.9f} "
            f"({z['rows_real']}) mpd_ulp={z['mpd_max_ulp']:g}"
            f"({z['mpd_exact_rows']}/{z['mpd_rows']}) pos={z['pos_exact_rows']}/{z['pos_rows']}"
            f"{correction}"
            + (
                f"  | corrected {entry['corrected_repeats']}/{entry['repeats']} totals {entry['totals']!r}"
                if corrected
                else ""
            )
            + f"{extra}"
        )

    print(
        "\n== 1-tick ground matrix (total = position after rest minus position before the press) =="
    )
    for label in REQUIRED["ground"]:
        row(label)
    print(
        "\n== airborne (key@ = key ticks relative to the impulse row; the player "
        "moves one tick later; land@ = landing row) =="
    )
    for label in REQUIRED["air"] + REQUIRED["ceiling"]:
        entry = summary.get(label)
        if entry is not None:
            print(
                f"{label:22s} airborne rows={entry['airborne']} landing@{entry['landing_rel']} "
                f"lead={entry['lead']} key@{entry['active_rel']} moves@{entry['press_rel']}"
            )
        row(label)
    print("\n== multi-tick presses ==")
    for label in REQUIRED["multi"]:
        row(label)
    print("\n== surfaces (1-tick walk) ==")
    for label in REQUIRED["material"]:
        entry = summary.get(label)
        if entry is not None:
            print(f"{label:22s} slip={entry['slip']} accel_scale={entry['scale']!r}")
        row(label)
    print(
        "\n== hold controls (offset from the first key tick | mMoveVector.z | sprint | displacement | pending mPosDelta.z) =="
    )
    for label in sorted(CONTROL_LABELS & set(data["trials"])):
        for trial in data["trials"][label]:
            print(f"{label}:")
            for offset, mi, sprint, moved, pending in control_rows(trial):
                print(f"  {offset:+3d} mi={mi!r:22} sprint={sprint} d={moved!r:22} mpd={pending!r}")
    rejected = data.get("rejected", {})
    total_rejected = sum(len(items) for items in rejected.values())
    print(f"\nrejected attempts: {total_rejected} across {len(rejected)} labels")
    for label, items in rejected.items():
        reasons: dict[str, int] = {}
        for item in items:
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
        print(f"  {label}: {reasons}")
    # Whole-run totals, so the headline numbers of the report can be read here.
    pressed = [entry for entry in summary.values() if entry["axes"] and not entry.get("no_press")]
    replayed = [axe for entry in pressed for axe in entry["axes"].values()]
    axes = sum(len(entry["axes"]) * entry["repeats"] for entry in pressed)
    print(
        f"replayed: {sum(entry['repeats'] for entry in pressed)} trials, {axes} axes; "
        f"mPosDelta rows bit-exact {sum(a['mpd_exact_rows'] for a in replayed)}"
        f"/{sum(a['mpd_rows'] for a in replayed)} "
        f"(worst {max((a['mpd_max_ulp'] for a in replayed), default=0.0):g} ULP); "
        f"position centres bit-exact {sum(a['pos_exact_rows'] for a in replayed)}"
        f"/{sum(a['pos_rows'] for a in replayed)}; "
        f"labels bit-identical across repeats "
        f"{sum(1 for entry in pressed if entry['bitwise_reproducible'])}/{len(pressed)}"
        f" (corrected: {sorted(label for label, e in summary.items() if e.get('axes') and e['corrected_repeats'])})"
    )
    if failures:
        print(f"\nFAIL ({len(failures)}):")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nOK: every stored trial passes its input gate and the float32 model")
    summary_path = path.with_name(f"{path.stem}.summary.json")
    summary_path.write_text(
        json.dumps(
            {
                "eps_mode": eps_mode,
                "friction_rule": friction_rule,
                "labels": summary,
                "rejected": rejected,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return 0


# ------------------------------------------------------------------- live ----
LAYER = -61  # grass layer of the superflat test world; feet rest on LAYER + 1
ARENA_CANDIDATES = [
    (6, 6),
    (10, 6),
    (6, 10),
    (10, 10),
    (14, 6),
    (6, 14),
    (14, 14),
    (18, 10),
    (10, 18),
    (20, 20),
    (24, 16),
    (16, 24),
]
FLOOR_OK = {"minecraft:grass_block", "minecraft:dirt"}
STATE_KEYS = (
    "tick",
    "x",
    "y",
    "z",
    "feet_x",
    "feet_y",
    "feet_z",
    "pos_delta_x",
    "pos_delta_y",
    "pos_delta_z",
    "on_ground",
    "sneaking",
    "sprinting",
    "flying",
    "gamemode",
    "hunger",
    "selected_slot",
    "head_y",
)
# Order of the nine button strings of one macro frame.
BUTTONS = ("w", "a", "s", "d", "sprint", "sneak", "jump", "rmb", "lmb")
PRE_TICKS = 8  # pre-roll rows for "already sneaking / already using" presses
PAD = 2  # empty macro frames before the jump frame


def tap(**buttons: bool) -> dict[str, bool]:
    return {"w": True, **buttons}


def ground_frames(
    press: dict[str, bool], *, ticks: int = 1, pre: int = 0, hold: dict[str, bool] | None = None
) -> list[dict[str, bool]]:
    """Hold ``hold`` for ``pre`` ticks, press ``press`` for ``ticks`` ticks, release."""
    held = hold or {}
    return [dict(held) for _ in range(pre)] + [{**held, **press} for _ in range(ticks)] + [{}]


def air_frames(
    taps: list[tuple[int, int, dict[str, bool]]],
    *,
    lag: int,
    pre: int = 0,
    hold: dict[str, bool] | None = None,
) -> list[dict[str, bool]]:
    """Hold ``hold`` for ``pre`` ticks, jump, then press so the displacement lands
    on the wanted rows.

    ``taps`` is a list of ``(row, ticks, buttons)`` where ``row`` counts from the
    impulse row (0 = impulse tick, 1.. = airborne ticks, ``air_ticks + 1`` = the
    touchdown tick).  ``lag`` is the calibrated distance between the frame after
    the jump frame and the row its displacement lands on relative to the impulse
    row (measured 1).  ``PAD`` leading empty frames let a press precede the jump.
    """
    held = hold or {}
    jump_frame = PAD + pre
    frames: list[dict[str, bool]] = [dict(held) for _ in range(jump_frame)]
    frames.append({**held, "jump": True})
    for row, ticks, buttons in taps:
        for k in range(ticks):
            index = jump_frame + row - lag + k
            assert index >= 0, f"press on impulse row {row} needs frame {index}"
            while len(frames) <= index:
                frames.append(dict(held))
            frames[index].update(buttons)
    frames.append({})
    return frames


def compact(raw_rows: list[dict[str, Any]], since_tick: int) -> list[dict[str, Any]]:
    """Trim a record dump to the fields the model replays."""
    out: list[dict[str, Any]] = []
    for raw in raw_rows:
        if int(raw["tick"]) < since_tick:
            continue
        packed = raw.get("mi_xz")
        mi_x = mi_z = None
        if packed is not None:
            mi_x, mi_z = struct.unpack("<ff", struct.pack("<Q", int(packed) & 0xFFFFFFFFFFFFFFFF))
        inputs = raw.get("input") or {}
        out.append(
            {
                "tick": int(raw["tick"]),
                "x": raw["x"],
                "y": raw["y"],
                "z": raw["z"],
                "feet_y": raw["feet_y"],
                "vx": raw["vx"],
                "vy": raw["vy"],
                "vz": raw["vz"],
                "on_ground": bool(raw["on_ground"]),
                "sprint": bool(raw["sprint"]),
                "sneak": bool(raw["sneak"]),
                "mpd_x": raw.get("mpd_x"),
                "mpd_y": raw.get("mpd_y"),
                "mpd_z": raw.get("mpd_z"),
                "mi_x": mi_x,
                "mi_z": mi_z,
                "w": bool(inputs.get("w")),
                "a": bool(inputs.get("a")),
                "jump": bool(inputs.get("jump")),
            }
        )
    return out


def sketch(rows: list[dict[str, Any]], limit: int = 28) -> list[list[Any]]:
    """Compact per-row view for logs and rejected attempts."""
    return [
        [
            row["tick"],
            int(row["on_ground"]),
            row["mi_z"],
            int(row["w"]),
            int(row["a"]),
            row["vz"],
            row["mpd_z"],
            row["mpd_y"],
            int(row["sprint"]),
        ]
        for row in rows[:limit]
    ]


def print_rows(trial: dict[str, Any]) -> None:
    base = int(trial["rows"][0]["tick"])
    print(
        f"--- {trial['label']} attempt={trial['attempt']} rows={len(trial['rows'])} "
        f"rest={json.dumps(trial.get('rest'), default=str)}",
        flush=True,
    )
    print(
        "rel on_g mi_z                w j vz               mpd_z            mpd_y            spr snk z"
    )
    for row in trial["rows"]:
        print(
            f"{row['tick'] - base:+3d} {int(row['on_ground'])}   {row['mi_z']!s:20} {int(row['w'])} "
            f"{int(row['jump'])} {row['vz']!r:17} {row['mpd_z']!r:17} {row['mpd_y']!r:16} "
            f"{int(row['sprint'])} {int(row['sneak'])} {row['z']!r}",
            flush=True,
        )


class Lab:
    """Trial runner: parks the player, replays a tick-exact macro, gates the rows.

    Every press is a macro frame list applied by the mod on the game thread
    (``macro_run(event_level=True)`` goes through the same Hardware HID key
    edges as ``set_input``), so the tick distance between a jump and a press is
    exact; only the macro's first tick can shift by a pipe latency, which the
    gates never depend on.
    """

    def __init__(
        self,
        client: Any,
        args: argparse.Namespace,
        data: dict[str, Any],
        *,
        record_session: Callable[..., Any],
        settle: Callable[..., dict[str, Any]],
        out: Path,
        macro_path: Path,
    ) -> None:
        self.c = client
        self.args = args
        self.data = data
        self.record_session = record_session
        self.settle = settle
        self.out = out
        self.macro_path = macro_path
        self.x = 0.5
        self.y = LAYER + 1.2
        self.z = 0.5
        self.yaw = 0.0
        self.keys = {"forward": 0x57, "left": 0x41, "sneak": 0x2A, "jump": 0x20, "sprint": 0x11}
        self.floor: dict[tuple[int, int, int], str] = {}
        self.ceiling: list[tuple[int, int, int]] = []
        self.before: dict[str, Any] = {}
        self.lag = 1  # press lag, replaced by calibrate()

    # -- plumbing -------------------------------------------------------------
    def flush(self) -> None:
        self.out.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")

    def release_keys(self) -> None:
        for code in sorted(set(self.keys.values())):
            self.c.key_event(code, False, via="hardware")

    def block_names(self, positions: list[tuple[int, int, int]]) -> dict[tuple[int, int, int], str]:
        reply = self.c.blocks([list(position) for position in positions]).get("blocks", [])
        return {(int(row["x"]), int(row["y"]), int(row["z"])): str(row["name"]) for row in reply}

    def in_use(self) -> bool:
        rid = int(dict(self.c.state())["runtime_id"])
        try:
            self.c.ecs_component(rid, ITEM_IN_USE, length=8)
        except Exception as exc:  # component_not_found is the negative answer
            if "component_not_found" in str(exc):
                return False
            raise
        return True

    def read_aabb(self, state: dict[str, Any]) -> dict[str, Any] | None:
        try:
            reply = self.c.ecs_context(int(state.get("context", 0) or 0), AABB_SHAPE)
            address = int(reply.get("address", 0) or 0)
            raw = (
                bytes.fromhex(str(self.c.mem_read(address, 32).get("hex") or ""))
                if address
                else b""
            )
        except Exception:
            return None
        if len(raw) != 32:
            return None
        values = struct.unpack("<8f", raw)
        return {"min": list(values[0:3]), "max": list(values[3:6]), "size": list(values[6:9])}

    def snapshot(self) -> dict[str, Any]:
        state = dict(self.c.state())
        picked = {key: state.get(key) for key in STATE_KEYS}
        picked["item"] = (state.get("item") or {}).get("type")
        picked["in_use"] = self.in_use()
        return {"state": picked, "aabb": self.read_aabb(state)}

    def park(self) -> None:
        """Teleport to the arena start and require a verified rest state."""
        c = self.c
        c.macro_stop()
        c.set_input()
        self.release_keys()
        c.teleport(self.x, self.y, self.z, yaw=self.yaw, pitch=0.0)
        c.wait_ticks(6)
        got = self.settle(
            c, on_ground=True, input_sprint=False, sprinting=False, ticks=5, still=1e-6
        )
        if not got["ok"]:
            raise AssertionError(f"rest state not reached: {got}")

    # -- trials ---------------------------------------------------------------
    def load_macro(self, frames: list[dict[str, bool]]) -> Callable[[], Any]:
        rows = [["true" if item.get(name) else "false" for name in BUTTONS] for item in frames]
        self.macro_path.write_text(json.dumps(rows), encoding="utf-8")
        self.c.macro_load("tapping", path=str(self.macro_path))
        return lambda: self.c.macro_run(event_level=True)

    def trial(
        self,
        label: str,
        frames: list[dict[str, bool]],
        tail: int,
        gate: dict[str, Any],
        *,
        surface: str = "grass",
        kind: str = "ground",
        diag: bool = False,
        jump_impulse: bool = False,
        pre: Callable[[], dict[str, Any]] | None = None,
        show: bool = False,
        bucket: str = "trials",
        pre_motion: bool = False,
        sprint_free: bool = False,
    ) -> dict[str, Any]:
        """Replay ``frames`` until the rows satisfy ``gate``; keep every rejection.

        ``bucket`` is the data key accepted trials go to: ``trials`` for the
        measured labels, ``phase`` for calibration/smoke recordings that are only
        used to align frames.  ``--labels`` skips unmatched labels (development
        runs only; ``--stage verify`` still demands every required label).
        """
        if (
            bucket == "trials"
            and self.args.labels
            and not any(part in label for part in self.args.labels.split(","))
        ):
            return {"label": label, "skipped": True}
        if sprint_free:
            gate = {**gate, "sprint_free": True}
        run = self.load_macro(frames)
        for attempt in range(1, self.args.attempts + 1):
            self.park()
            pre_info = pre() if pre else None
            rest = self.snapshot()
            with self.record_session(self.c, period=1, watch=WATCH) as rec:
                base = int(self.c.status().get("tick", 0))
                run()
                self.c.wait_ticks(tail + len(frames) + 2)
            self.c.macro_stop()
            self.c.set_input()
            self.release_keys()
            rows = compact(rec.rows, base - LEAD_ROWS)
            reason = gate_check(gate, rows)
            trial = {
                "label": label,
                "attempt": attempt,
                "base": base,
                "frames": len(frames),
                "slip": SLIP[surface],
                "scale": surface_scale(surface),
                "kind": kind,
                "gate": gate,
                "diag": diag,
                "jump_impulse": jump_impulse,
                "pre_motion": pre_motion,
                "rest": rest,
                "pre": pre_info,
                "rows": rows,
            }
            if reason is None:
                self.data[bucket].setdefault(label, []).append(trial)
                self.flush()
                print(f"[ok] {label} attempt={attempt} rows={len(rows)}", flush=True)
                if show:
                    print_rows(trial)
                return trial
            self.data["rejected"].setdefault(label, []).append(
                {"attempt": attempt, "reason": reason, "rows": sketch(rows)}
            )
            self.flush()
            print(f"[reject] {label} attempt={attempt}: {reason}", flush=True)
        raise AssertionError(f"{label}: no valid trial in {self.args.attempts} attempts")

    def calibrate(self, reps: int = 3) -> int:
        """Measure where the frame after the jump lands relative to the impulse row."""
        frames: list[dict[str, bool]] = [{"jump": True}] + [{"w": True} for _ in range(16)]
        lags = []
        for _ in range(reps):
            trial = self.trial(
                "calibration",
                frames,
                2,
                {"type": "impulse"},
                bucket="phase",
            )
            info = locate(trial["rows"])
            j = info["impulse"][0]
            first_press = info["active"][0] + int(info["lead"] or 0)
            lags.append(first_press - j - 1)
        if len(set(lags)) != 1:
            raise AssertionError(f"calibration is not stable: {lags}")
        self.lag = lags[0]
        self.data["meta"]["calibration"] = {"lag": self.lag, "repeats": reps}
        print(
            f"[calibrate] the frame after the jump lands {self.lag + 1} rows after the impulse "
            f"(lag={self.lag})",
            flush=True,
        )
        return self.lag

    # -- fixtures -------------------------------------------------------------
    def clear_items(self) -> None:
        c = self.c
        c.clear_inventory()
        for slot in range(4):
            c.set_item(slot, "minecraft:air", count=0, container="armor")
        c.set_item(0, "minecraft:air", count=0, container="offhand")
        c.wait_ticks(3)

    def inventory_empty(self) -> bool:
        inv = self.c.inventory()
        slots = (
            list(inv.get("slots") or [])
            + list(inv.get("armor") or [])
            + list(inv.get("offhand") or [])
        )
        return not any(slot.get("item") for slot in slots)

    def held_item(self) -> str:
        return str((dict(self.c.state()).get("item") or {}).get("type"))

    def set_hand(self, item: str, *, arrows: bool = False, armor: bool = False) -> None:
        """Put ``item`` in the hand.  ``armor=True`` keeps what is worn (Swift Sneak).

        ``clear_inventory`` runs as a server task while ``set_item`` can land
        first, so the hand is re-read and the item re-issued until it holds.
        """
        c = self.c
        if armor:
            # ``clear_inventory`` also empties every armour slot, so only the
            # hotbar and the offhand are touched here.
            for slot in range(9):
                c.set_item(slot, "minecraft:air", count=0)
            c.set_item(0, "minecraft:air", count=0, container="offhand")
            c.wait_ticks(2)
        else:
            self.clear_items()
        want = item.split(":")[1]
        held = ""
        for _attempt in range(4):
            c.set_item(0, item)
            if arrows:
                c.set_item(1, "minecraft:arrow", count=32)
            c.select_slot(0)
            for _ in range(8):
                c.wait_ticks(1)
                held = self.held_item()
                if want in held:
                    return
        raise AssertionError((item, held))

    def swift_sneak(self, level: int) -> None:
        """Wear Swift Sneak ``level`` leggings and read the component back."""
        c = self.c
        self.clear_items()
        c.wait_ticks(6)  # let the server-side clear finish before equipping
        reply: dict[str, Any] = {}
        got: int | None = None
        for _attempt in range(3):
            c.set_item(0, "minecraft:leather_leggings")
            c.select_slot(0)  # /enchant acts on the held stack
            for _ in range(8):
                c.wait_ticks(1)
                if "leggings" in self.held_item():
                    break
            reply = dict(c.command(f"/enchant @s swift_sneak {level}"))
            c.wait_ticks(2)
            c.equip("legs", slot=0)
            for _ in range(8):
                c.wait_ticks(1)
                rid = int(dict(c.state())["runtime_id"])
                raw = bytes.fromhex(str(c.ecs_component(rid, SWIFT_SNEAK, length=8).get("hex", "")))
                got = int.from_bytes(raw[:4], "little") if len(raw) >= 4 else None
                if got == level:
                    return
        raise AssertionError((level, got, reply))

    def find_arena(self) -> None:
        """Smallest superflat patch near the origin with a uniform floor and clean air."""
        c = self.c
        self.data["meta"]["arena_scan"] = []
        for cx, cz in ARENA_CANDIDATES:
            c.teleport(cx + 0.5, self.y, cz + 0.5, yaw=0.0, pitch=0.0)
            c.wait_ticks(8)
            floor = [(x, LAYER, z) for x in range(cx - 3, cx + 4) for z in range(cz - 1, cz + 4)]
            air = [
                (x, y, z)
                for x in range(cx - 2, cx + 3)
                for y in range(LAYER + 1, LAYER + 6)
                for z in range(cz - 1, cz + 4)
            ]
            names = self.block_names(floor + air)
            floor_names = {names.get(position) for position in floor}
            clean_air = all(names.get(position) == "minecraft:air" for position in air)
            self.data["meta"]["arena_scan"].append(
                {
                    "cx": cx,
                    "cz": cz,
                    "floor": sorted(str(name) for name in floor_names),
                    "clean_air": clean_air,
                }
            )
            if len(floor_names) == 1 and floor_names <= FLOOR_OK and clean_air:
                self.x, self.z = cx + 0.5, cz + 0.5
                self.floor_name = str(next(iter(floor_names)))
                self.cx, self.cz = cx, cz
                return
        raise AssertionError(f"no clean arena near the origin: {self.data['meta']['arena_scan']}")

    def set_surface(self, surface: str) -> None:
        positions = [(self.cx, LAYER, self.cz + dz) for dz in (0, 1)]
        self.floor = self.block_names(positions)
        for _attempt in range(3):
            for x, y, z in positions:
                self.c.command(f"setblock {x} {y} {z} minecraft:{surface}")
            self.c.wait_ticks(3)
            if all(name == f"minecraft:{surface}" for name in self.block_names(positions).values()):
                return
        raise AssertionError(f"surface {surface} did not read back: {self.block_names(positions)}")

    def restore_surface(self) -> bool:
        if not self.floor:
            return True
        for (x, y, z), name in self.floor.items():
            self.c.command(f"setblock {x} {y} {z} {name}")
        self.c.wait_ticks(3)
        got = self.block_names(list(self.floor))
        restored = all(got.get(position) == name for position, name in self.floor.items())
        if restored:
            self.floor = {}
        return restored

    def build_ceiling(self) -> None:
        positions = [
            (x, LAYER + 3, z)
            for x in range(self.cx - 2, self.cx + 3)
            for z in range(self.cz - 1, self.cz + 3)
        ]
        for _attempt in range(3):
            for x, y, z in positions:
                self.c.command(f"setblock {x} {y} {z} minecraft:stone")
            self.c.wait_ticks(3)
            if all(name == "minecraft:stone" for name in self.block_names(positions).values()):
                self.ceiling = positions
                return
        raise AssertionError("ceiling did not read back")

    def remove_ceiling(self) -> bool:
        if not self.ceiling:
            return True
        for x, y, z in self.ceiling:
            self.c.command(f"setblock {x} {y} {z} minecraft:air")
        self.c.wait_ticks(3)
        ok = all(name == "minecraft:air" for name in self.block_names(self.ceiling).values())
        if ok:
            self.ceiling = []
        return ok

    def restore_inventory(self) -> bool:
        """Put back what the player held before the run (names and counts only)."""
        slots = [slot for slot in (self.before.get("slots") or []) if slot.get("item")]
        armor = [slot for slot in (self.before.get("armor") or []) if slot.get("item")]
        offhand = [slot for slot in (self.before.get("offhand") or []) if slot.get("item")]
        if not (slots or armor or offhand):
            return True
        for slot in slots:
            self.c.set_item(int(slot["slot"]), str(slot["item"]), count=int(slot.get("count") or 1))
        for slot in armor:
            self.c.set_item(
                int(slot["slot"]),
                str(slot["item"]),
                count=int(slot.get("count") or 1),
                container="armor",
            )
        for slot in offhand:
            self.c.set_item(
                int(slot["slot"]),
                str(slot["item"]),
                count=int(slot.get("count") or 1),
                container="offhand",
            )
        self.c.wait_ticks(3)
        return True

    # -- lifecycle ------------------------------------------------------------
    def setup(self, sections: list[str]) -> None:
        c = self.c
        state = dict(c.state())
        self.data["meta"]["state_keys"] = sorted(state)
        bindings = dict(state.get("bindings") or {})
        self.data["meta"]["bindings"] = bindings
        for name in self.keys:
            if bindings.get(name):
                self.keys[name] = int(bindings[name])
        self.before = dict(c.inventory())
        self.data["meta"]["inventory_before"] = self.before
        c.command("gamemode survival @s")
        c.wait_ticks(4)
        c.command("effect @s clear")
        c.wait_ticks(4)
        state = dict(c.state())
        assert not state.get("flying"), "flying must be off"
        hunger = float(state.get("hunger") or 0.0)
        assert hunger > 6.0, f"hunger {hunger} is too low to sprint"
        self.clear_items()
        self.find_arena()
        self.data["meta"]["arena"] = {"x": self.x, "y": self.y, "z": self.z, "layer": LAYER}
        # The first playback after launch does not apply its first frame; the
        # gate would reject it, so spend it on a throw-away run.
        self.load_macro([{}])()
        self.c.wait_ticks(4)
        self.c.macro_stop()
        self.c.set_input()
        if {"air", "ceiling", "smoke"} & set(sections):
            self.calibrate()

    def cleanup(self) -> None:
        c = self.c
        report: dict[str, Any] = {}
        try:
            c.macro_stop()
            c.set_input()
            self.release_keys()
            c.command("effect @s clear")
            report["floor_restored"] = self.restore_surface()
            report["ceiling_removed"] = self.remove_ceiling()
            had_items = any(slot.get("item") for slot in (self.before.get("slots") or [])) or any(
                slot.get("item") for slot in (self.before.get("armor") or [])
            )
            if had_items:
                report["inventory_restored"] = self.restore_inventory()
            else:
                self.clear_items()
                c.wait_ticks(2)
                report["items_cleared"] = self.inventory_empty()
            report["ok"] = bool(
                report["floor_restored"]
                and report["ceiling_removed"]
                and (
                    report.get("inventory_restored") is True or report.get("items_cleared") is True
                )
            )
        except Exception as exc:
            report["ok"] = False
            report["error"] = repr(exc)
        self.data["meta"]["cleanup"] = report

    # -- sections -------------------------------------------------------------
    def section_ground(self, reps: int) -> None:
        c = self.c

        def gate(n: int = 1, keys: tuple[str, ...] = ("w",)) -> dict[str, Any]:
            return {"type": "ground", "n": n, "keys": list(keys)}

        def pre_sprint_key() -> dict[str, Any]:
            c.key_event(self.keys["sprint"], True, via="hardware")
            c.wait_ticks(3)
            assert not dict(c.state()).get("sprinting"), (
                "the sprint key alone must not start sprint"
            )
            return {"sprinting_before": False}

        items = (
            ("minecraft:spyglass", "spyglass", False),
            ("minecraft:bread", "bread", False),
            ("minecraft:bow", "bow", True),
        )
        sneaking = {"sneak": True}
        using = {"rmb": True}
        for _ in range(reps):
            self.trial("walk", ground_frames(tap()), TAIL["grass"], gate())
            self.trial("shift", ground_frames(tap(sneak=True)), TAIL["grass"], gate())
            self.trial(
                "shift_pre",
                ground_frames(tap(), pre=PRE_TICKS, hold=sneaking),
                TAIL["grass"],
                gate(),
            )
        for level in (1, 2, 3):
            self.swift_sneak(level)
            for _ in range(reps):
                self.trial(f"ss{level}_same", ground_frames(tap(sneak=True)), TAIL["grass"], gate())
                self.trial(
                    f"ss{level}_pre",
                    ground_frames(tap(), pre=PRE_TICKS, hold=sneaking),
                    TAIL["grass"],
                    gate(),
                )
        self.clear_items()
        for _ in range(reps):
            self.trial(
                "sprint_same",
                ground_frames(tap(sprint=True)),
                TAIL["grass"],
                gate(),
                kind="sprint",
            )
            self.trial(
                "sprint_prekey",
                ground_frames(tap()),
                TAIL["grass"],
                gate(),
                pre=pre_sprint_key,
                kind="sprint",
            )
            for item, tag, arrows in items:
                self.set_hand(item, arrows=arrows)
                self.trial(f"use_same_{tag}", ground_frames(tap(rmb=True)), TAIL["grass"], gate())
                self.trial(
                    f"use_pre_{tag}",
                    ground_frames(tap(), pre=PRE_TICKS, hold=using),
                    TAIL["grass"],
                    gate(),
                )
            self.set_hand("minecraft:spyglass")
            self.trial(
                "shift_use_pre",
                ground_frames(tap(), pre=PRE_TICKS, hold={**sneaking, **using}),
                TAIL["grass"],
                gate(),
            )
            self.swift_sneak(3)
            self.set_hand("minecraft:spyglass", armor=True)
            self.trial(
                "ss3_use_pre",
                ground_frames(tap(), pre=PRE_TICKS, hold={**sneaking, **using}),
                TAIL["grass"],
                gate(),
            )
            self.clear_items()
            self.set_hand("minecraft:spyglass")
            self.trial(
                "sprint_use_same",
                ground_frames(tap(sprint=True, rmb=True)),
                TAIL["grass"],
                gate(),
                sprint_free=True,
            )
            self.trial(
                "sprint_use_pre",
                ground_frames(tap(sprint=True), pre=PRE_TICKS, hold=using),
                TAIL["grass"],
                gate(),
                sprint_free=True,
            )
            self.set_hand("minecraft:shield")
            self.trial("shield_shift", ground_frames(tap(sneak=True)), TAIL["grass"], gate())
            self.trial(
                "shield_shift_rmb",
                ground_frames(tap(sneak=True, rmb=True)),
                TAIL["grass"],
                gate(),
            )
            self.trial("shield_walk_rmb", ground_frames(tap(rmb=True)), TAIL["grass"], gate())
            self.clear_items()
            self.trial(
                "diag_walk",
                ground_frames(tap(a=True)),
                TAIL["grass"],
                gate(keys=("w", "a")),
                diag=True,
            )
            self.trial(
                "diag_shift_pre",
                ground_frames(tap(a=True), pre=PRE_TICKS, hold=sneaking),
                TAIL["grass"],
                gate(keys=("w", "a")),
                diag=True,
            )
            if _ == 0:
                self.set_hand("minecraft:spyglass")
                run = {"w": True, "sprint": True}
                frames = [dict(run) for _ in range(8)] + [{**run, "rmb": True}]
                frames += [dict(run) for _ in range(24)]
                self.trial(
                    "sprint_then_rmb",
                    frames,
                    24,
                    {"type": "hold", "minimum": 20},
                    kind="sprint",
                )

    def section_air(self, reps: int) -> None:
        """Presses around a flat-ground jump, indexed by the key tick k (impulse
        row J = 0; a key seen on J+k moves the player on J+k+1)."""
        c = self.c

        def pre_sprint_key() -> dict[str, Any]:
            c.key_event(self.keys["sprint"], True, via="hardware")
            c.wait_ticks(3)
            assert not dict(c.state()).get("sprinting"), (
                "the sprint key alone must not start sprint"
            )
            return {"sprinting_before": False}

        def run(
            label: str,
            key: int,
            buttons: dict[str, bool],
            *,
            ticks: int = 1,
            kind: str = "air",
            hold: dict[str, bool] | None = None,
            jump_impulse: bool = False,
            pre: Callable[[], dict[str, Any]] | None = None,
            air_ticks: int = JUMP_AIR_TICKS,
            allow_early: bool = False,
            pre_motion: bool = False,
            sprint_free: bool = False,
        ) -> None:
            gate = {
                "type": "air",
                "rows": list(range(key + 1, key + 1 + ticks)),
                "air_ticks": air_ticks,
                "allow_early": allow_early,
            }
            if sprint_free:
                gate["sprint_free"] = True
            self.trial(
                label,
                air_frames(
                    [(key + 1, ticks, buttons)],
                    lag=self.lag,
                    pre=PRE_TICKS if hold else 0,
                    hold=hold,
                ),
                50,
                gate,
                kind=kind,
                jump_impulse=jump_impulse,
                pre=pre,
                pre_motion=pre_motion,
            )

        last = JUMP_AIR_TICKS  # key on the last airborne tick: the old table's "A7"
        sneaking = {"sneak": True}
        using = {"rmb": True}
        items = (
            ("minecraft:spyglass", ""),
            ("minecraft:bread", "_bread"),
            ("minecraft:bow", "_bow"),
        )
        for _ in range(reps):
            self.trial(
                "jump_plain",
                air_frames([], lag=self.lag),
                20,
                {"type": "air", "rows": [], "air_ticks": JUMP_AIR_TICKS},
            )
            run("key_m1_walk", -1, tap(), kind="ground")
            run("key_0_walk", 0, tap(), kind="ground")
            run("key_1_walk", 1, tap())
            run("key_6_walk", 6, tap())
            run("key_10_walk", last - 1, tap())
            run("key_m1_sprint", -1, tap(), kind="sprint", pre=pre_sprint_key)
            # Forward + sprint on the jump tick: the sprint is live before the
            # impulse row is processed, so the +0.2 applies to a one-tick press.
            run("key_0_sprint", 0, tap(sprint=True), kind="sprint", jump_impulse=True)
            run("key_10_sprint", last - 1, tap(sprint=True), kind="air_sprint")
            run("key_10_shift", last - 1, tap(sneak=True))
            run("a7_walk", last, tap())
            run("a7_shift", last, tap(sneak=True))
            run("a7_sprint", last, tap(sprint=True), kind="air_sprint")
            run("a7_two", last - 1, tap(), ticks=2)
            # Sprint-jump control: forward + sprint held on J-1 and J so that the
            # sprint is already live when the impulse row is processed.
            run(
                "sprint_jump",
                -1,
                tap(sprint=True),
                ticks=2,
                kind="sprint",
                jump_impulse=True,
                allow_early=True,
                pre_motion=True,
            )
            for item, suffix in items:
                self.set_hand(item, arrows=suffix == "_bow")
                run(f"a7_use_pre{suffix}", last, tap(), hold=using)
            run("a7_use_same", last, tap(rmb=True))
            run("a7_shift_use_pre", last, tap(), hold={**sneaking, **using})
            run("a7_sprint_use_pre", last, tap(sprint=True), hold=using, sprint_free=True)
            run("a7_sprint_use_same", last, tap(sprint=True, rmb=True), sprint_free=True)
            run("key_10_use_pre", last - 1, tap(), hold=using)
            run("key_10_shift_use_pre", last - 1, tap(), hold={**sneaking, **using})
            self.clear_items()

    def section_ceiling(self, reps: int) -> None:
        """Presses around a jump under a 2-block ceiling (2 airborne rows, touchdown
        on J+3), indexed by the key tick like ``section_air``."""

        def run(label: str, key: int, ticks: int = 1) -> None:
            self.trial(
                label,
                air_frames([(key + 1, ticks, tap())], lag=self.lag),
                40,
                {
                    "type": "air",
                    "rows": list(range(key + 1, key + 1 + ticks)),
                    "air_ticks": CEILING_AIR_TICKS,
                },
            )

        self.build_ceiling()
        try:
            for _ in range(reps):
                self.trial(
                    "ceil_plain",
                    air_frames([], lag=self.lag),
                    16,
                    {"type": "air", "rows": [], "air_ticks": CEILING_AIR_TICKS},
                )
                run("ceil_k0", 0)
                run("ceil_k1", 1)
                run("ceil_k2", CEILING_AIR_TICKS)
                run("ceil_k01", 0, 2)
                run("ceil_k12", 1, 2)
        finally:
            self.remove_ceiling()

    def section_multi(self, reps: int) -> None:
        for n in range(1, 6):
            for _ in range(reps):
                gate = {"type": "ground", "n": n, "keys": ["w"]}
                self.trial(
                    f"multi_walk_{n}",
                    ground_frames(tap(), ticks=n),
                    TAIL["grass"],
                    gate,
                )
                self.trial(
                    f"multi_shift_pre_{n}",
                    ground_frames(tap(), ticks=n, pre=PRE_TICKS, hold={"sneak": True}),
                    TAIL["grass"],
                    gate,
                )
                self.trial(
                    f"multi_sprint_{n}",
                    ground_frames(tap(sprint=True), ticks=n),
                    TAIL["grass"],
                    gate,
                    kind="sprint",
                )

    def section_material(self, reps: int) -> None:
        """One ground tap per surface.  The natural grass floor is the baseline;
        the other surfaces replace two floor blocks and are restored afterwards."""
        gate = {"type": "ground", "n": 1, "keys": ["w"]}
        for surface in SLIP:
            replaced = surface != "grass"
            if replaced:
                self.set_surface(surface)
            try:
                for _ in range(reps):
                    self.trial(
                        f"mat_{surface}",
                        ground_frames(tap()),
                        TAIL[surface],
                        gate,
                        surface=surface,
                    )
            finally:
                if replaced:
                    self.restore_surface()

    def section_smoke(self, reps: int = 1) -> None:
        """Phase check: print every row of one ground tap, one jump and the calibration."""
        self.data["meta"]["state_sample"] = {
            key: value
            for key, value in dict(self.c.state()).items()
            if not isinstance(value, (dict, list))
        }
        self.trial(
            "smoke_walk",
            ground_frames(tap()),
            32,
            {"type": "ground", "n": 1, "keys": ["w"]},
            show=True,
            bucket="phase",
        )
        self.trial(
            "smoke_jump",
            air_frames([], lag=self.lag),
            18,
            {"type": "air", "rows": [], "air_ticks": JUMP_AIR_TICKS},
            show=True,
            bucket="phase",
        )
        self.trial(
            "smoke_last_air",
            air_frames([(JUMP_AIR_TICKS, 1, tap())], lag=self.lag),
            40,
            {"type": "air", "rows": [JUMP_AIR_TICKS], "air_ticks": JUMP_AIR_TICKS},
            show=True,
            bucket="phase",
        )
        self.trial(
            "smoke_impulse",
            air_frames([(0, 1, tap())], lag=self.lag),
            40,
            {"type": "air", "rows": [0], "air_ticks": JUMP_AIR_TICKS},
            kind="ground",
            show=True,
            bucket="phase",
        )


def live(out: Path, args: argparse.Namespace) -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from driver.harness.client import ModClient
    from driver.harness.lab import LabSession, RecordSession, settle

    idle_gate("start", wait_seconds=args.idle_wait)
    sections = [name for name in args.only.split(",") if name]
    data: dict[str, Any] = {
        "meta": {
            "version": "1.26.51.01",
            "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "repeats": args.repeats,
            "idle_gate_seconds": IDLE_GATE_SECONDS,
        },
        "trials": {},
        "rejected": {},
        "phase": {},
    }
    runners = {
        "smoke": lambda lab: lab.section_smoke(1),
        "ground": lambda lab: lab.section_ground(args.repeats),
        "air": lambda lab: lab.section_air(args.repeats),
        "ceiling": lambda lab: lab.section_ceiling(args.repeats),
        "multi": lambda lab: lab.section_multi(args.repeats),
        "material": lambda lab: lab.section_material(args.repeats),
    }
    macro_path = (out.parent / "tapping-macro.json").resolve()  # the mod reads it by absolute path
    with ModClient(timeout=60.0).connect() as client:
        client.wait_ready(timeout=90.0, require_world=True)
        lab = Lab(
            client,
            args,
            data,
            record_session=RecordSession,
            settle=settle,
            out=out,
            macro_path=macro_path,
        )
        with LabSession(client):
            try:
                lab.setup(sections)
                for name in sections:
                    idle_gate(f"section {name}", wait_seconds=args.idle_wait)
                    print(f"== section {name} ==", flush=True)
                    runners[name](lab)
            finally:
                lab.cleanup()
                lab.flush()
        final = dict(client.state())
        data["meta"]["final_state"] = {
            key: final.get(key) for key in ("tick", "on_ground", "flying", "gamemode")
        }
        data["meta"]["final_state"]["input"] = final.get("input")
        data["meta"]["input_lock_released"] = not bool((final.get("input") or {}).get("locked"))
        lab.flush()
    macro_path.unlink(missing_ok=True)
    print(f"Saved: {out}")
    return verify(out, args)


def main() -> int:
    parser = argparse.ArgumentParser(description="Tap displacement baseline (1.26.51.01)")
    parser.add_argument("--stage", choices=("live", "verify"), default="live")
    parser.add_argument(
        "--only", default="ground,air,ceiling,multi,material", help="comma separated sections"
    )
    parser.add_argument("--repeats", type=int, default=3, help="accepted trials per label")
    parser.add_argument("--attempts", type=int, default=8, help="tries before a label fails")
    parser.add_argument("--min-repeats", type=int, default=3)
    parser.add_argument(
        "--labels", default="", help="comma separated substrings; run only matching labels"
    )
    parser.add_argument(
        "--idle-wait",
        type=float,
        default=600.0,
        help="seconds to wait for an idle machine before each section (0 = never wait)",
    )
    parser.add_argument("--max-ulp", type=float, default=0.0)
    parser.add_argument(
        "--max-scaled-accel-ulp",
        type=float,
        default=4.0,
        help="allowed distance of a diagonal/scaled-surface acceleration from the ideal products",
    )
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument(
        "--supplement",
        default="",
        help="verify only: JSON whose labels replace the same labels of --out",
    )
    args = parser.parse_args()
    if args.stage == "verify":
        return verify(Path(args.out), args)
    return live(Path(args.out), args)


if __name__ == "__main__":
    raise SystemExit(main())
