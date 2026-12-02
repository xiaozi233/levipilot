"""Shared fixtures and float32 analysis for the Round 2 bounce probes."""

from __future__ import annotations

import contextlib
import math
import struct
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROBE_DIR = Path(__file__).resolve().parent
ROOT = PROBE_DIR.parents[6]
for entry in (str(ROOT), str(ROOT / "driver"), str(PROBE_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from driver.harness.facade import Harness  # noqa: E402
from driver.harness.lab import (  # noqa: E402
    IdleInterruptGuard,
    LabSession,
    RecordSession,
    fill_verified,
    settle,
)
from driver.macro import MacroTick, macro_to_json  # noqa: E402

STATE_VECTOR = 0x1B5D5238
MOVE_REQUEST = 0x4C8F7288
AABB_SHAPE = 0xBAC1B3CF
ACTOR_DATA_FLAGS = 0xC67426F3
RESOLVER_VA = 0x141E144A0
IMAGE_BASE = 0x140000000
GRAVITY = -0.08
DRAG = 0.98
BOUNCE_THRESHOLD = 0.08000011742115021
WATCH_MPD_Y = [{"component_id": STATE_VECTOR, "offset": 0x1C, "size": 4, "fmt": "f32"}]


def f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def f32_bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", float(value)))[0]


def ulp_distance(left: float, right: float) -> int:
    """Distance between finite float32 bit patterns, including signed zero."""
    a = f32_bits(left)
    b = f32_bits(right)
    if a & 0x80000000:
        a ^= 0xFFFFFFFF
    if b & 0x80000000:
        b ^= 0xFFFFFFFF
    a &= 0xFFFFFFFF
    b &= 0xFFFFFFFF
    return abs(a - b)


def mpd_y(row: dict[str, Any]) -> float | None:
    if not row.get("watch_mask", 0) & 1:
        return None
    values = row.get("watch")
    if not values:
        return None
    return struct.unpack("<f", struct.pack("<I", int(values[0]) & 0xFFFFFFFF))[0]


def gravity_remaining(req: float, actual: float) -> float:
    g = f32(GRAVITY)
    req = f32(req)
    actual = f32(actual)
    two_g = f32(abs(g) + abs(g))
    prod = f32(two_g * abs(actual))
    req_sq = f32(req * req)
    hit = f32(math.sqrt(f32(prod + req_sq)))
    quotient = f32(f32(abs(req) - hit) / g)
    t = abs(quotient)
    remaining = f32(1.0 - t)
    signed = f32((-1.0 if req < 0.0 else 1.0 if req > 0.0 else 0.0) * remaining)
    return f32(abs(g) * signed)


def static_bounce(req: float, actual: float, b: float, *, apply_drag: bool = True) -> float:
    """Static producer/consumer/correction chain, before the global order is proven."""
    dv = gravity_remaining(req, actual)
    phase = f32(f32(-f32(b) * f32(req)) + dv)
    return f32(phase * DRAG) if apply_drag else phase


def model_bounce(req: float, actual: float, b: float, *, apply_drag: bool = True) -> float:
    """Wiki Phase 1–3 evaluated in float32 operation order."""
    g = f32(GRAVITY)
    req = f32(req)
    actual = f32(actual)
    hit = f32(math.sqrt(f32(f32(req * req) + f32(f32(2.0 * abs(g)) * abs(actual)))))
    t = f32(abs(f32(abs(req) - hit)) / abs(g))
    phase2 = f32(f32(b * hit) + f32(g * f32(1.0 - t)))
    return f32(phase2 * DRAG) if apply_drag else phase2


@dataclass(frozen=True)
class Landing:
    index: int
    req: float
    actual: float
    final_mpd: float
    completed: float
    row: dict[str, Any]


def find_landings(rows: Sequence[dict[str, Any]], top: float) -> list[Landing]:
    landings: list[Landing] = []
    for index in range(1, len(rows)):
        previous = rows[index - 1]
        current = rows[index]
        before = float(previous["feet_y"])
        after = float(current["feet_y"])
        if before <= top + 1e-5 or after > top + 1e-4:
            continue
        req = mpd_y(previous)
        final = mpd_y(current)
        if req is None or final is None:
            continue
        landings.append(
            Landing(
                index=index,
                req=req,
                actual=float(current["vy"]),
                final_mpd=final,
                completed=float(rows[index + 1]["vy"]) if index + 1 < len(rows) else math.nan,
                row=current,
            )
        )
    return landings


def component_address(client: Any, state: dict[str, Any], component_id: int) -> int:
    context = int(state["context"])
    reply = client.ecs_context(context, component_id)
    address = int(reply.get("address", 0))
    if not address:
        raise RuntimeError(f"component {component_id:#x} unavailable: {reply}")
    return address


def read_component(client: Any, state: dict[str, Any], component_id: int, size: int) -> bytes:
    address = component_address(client, state, component_id)
    reply = client.mem_read(address, size)
    if reply.get("ok") is False:
        raise RuntimeError(f"mem_read component {component_id:#x} failed: {reply}")
    return bytes.fromhex(str(reply.get("hex", "")))


def clear_bouncy_hooks(client: Any) -> None:
    """Remove leftover diagnostic hooks from an earlier aborted probe."""
    for hook in client.hook_list().get("hooks", []):
        if str(hook.get("tag", "")).startswith("bouncy_"):
            client.hook_rm(int(hook["id"]))


def install_resolver_hook(client: Any) -> tuple[int, int]:
    """Capture MoveRequest at bounce-resolver entry; return hook id and ring head."""
    base = int(client.diag()["module_base"])
    hook = client.hook_install(
        va=base + RESOLVER_VA - IMAGE_BASE,
        tag="bouncy_resolver",
        mem_arg=0,
        mem_offset=-0x58,
        mem_size=128,
    )
    head = int(client.hook_list()["head"])
    return int(hook["id"]), head


def install_resolver_shape_hook(client: Any) -> int:
    """Capture the candidate shape array at the safe resolver entry."""
    base = int(client.diag()["module_base"])
    hook = client.hook_install(
        va=base + RESOLVER_VA - IMAGE_BASE,
        tag="bouncy_resolver_shapes",
        mem_arg=0,
        mem_offset=0,
        mem_size=128,
    )
    return int(hook["id"])


def drain_resolver_hits(client: Any, hook_id: int, since: int) -> tuple[list[dict[str, Any]], int]:
    reply = client.hook_drain(since=since, hook_id=hook_id, limit=65536)
    hits = [hit for hit in reply.get("hits", []) if (hit.get("mem") or {}).get("ok")]
    return hits, int(reply.get("next", since))


def move_request_snapshot(
    client: Any, address: int, *, include_shapes: bool = True
) -> dict[str, Any]:
    """Read a MoveRequest address captured by the resolver hook."""
    state = client.state()
    raw_reply = client.mem_read(address, 152)
    if raw_reply.get("ok") is False:
        raise RuntimeError(f"MoveRequest mem_read failed: {raw_reply}")
    raw = bytes.fromhex(str(raw_reply.get("hex", "")))
    if len(raw) != 152:
        raise RuntimeError(f"short MoveRequest snapshot: {len(raw)}")
    cache = struct.unpack_from("<6f", raw, 0x18)
    pre_aabb = struct.unpack_from("<6f", raw, 0x00)
    requested = struct.unpack_from("<3f", raw, 0x30)
    applied = struct.unpack_from("<3f", raw, 0x3C)
    begin, end = struct.unpack_from("<2Q", raw, 0x58)
    refs_begin = struct.unpack_from("<Q", raw, 0x70)[0]
    if begin and end < begin:
        raise RuntimeError(f"invalid candidate vector {begin:#x}..{end:#x}")
    count = (end - begin) // 24 if begin else 0
    if count > 64:
        raise RuntimeError(f"implausible candidate count {count}")
    shapes: list[tuple[float, ...]] = []
    if include_shapes and count:
        shape_reply = client.mem_read(begin, count * 24)
        if shape_reply.get("ok") is False:
            raise RuntimeError(f"candidate shape mem_read failed: {shape_reply}")
        shape_raw = bytes.fromhex(str(shape_reply.get("hex", "")))
        shapes = [struct.unpack_from("<6f", shape_raw, i * 24) for i in range(count)]
    return {
        "tick": int(state["tick"]),
        "feet_y": float(state["feet_y"]),
        "vy": float(state["vy"]),
        "on_ground": bool(state["on_ground"]),
        "address": address,
        "pre_aabb": pre_aabb,
        "cache": cache,
        "requested": requested,
        "applied": applied,
        "count": count,
        "begin": begin,
        "end": end,
        "refs_begin": refs_begin,
        "shapes": shapes,
    }


def collision_boxes(client: Any, position: Sequence[int]) -> list[tuple[float, ...]]:
    reply = client.block_shapes([position], entity_mode="none")
    blocks = reply.get("blocks", [])
    if not blocks:
        raise RuntimeError(f"no block shape for {tuple(position)}")
    boxes = blocks[0].get("collision") or blocks[0].get("boxes") or []
    if isinstance(boxes, dict):
        boxes = [boxes]
    result: list[tuple[float, ...]] = []
    for box in boxes:
        if box.get("empty"):
            continue
        low = box.get("min")
        high = box.get("max")
        if low and high and len(low) == len(high) == 3:
            result.append(tuple(float(v) for v in [*low, *high]))
    if not result:
        raise RuntimeError(f"empty collision shape for {tuple(position)}: {blocks[0]}")
    return result


def block_top(client: Any, position: Sequence[int]) -> float:
    return max(box[4] for box in collision_boxes(client, position))


def prepare_pad(client: Any, x: float = 400.5, z: float = 400.5) -> None:
    """Clear a safe vertical test volume and leave the player on an adjacent ledge."""
    client.teleport(x, -30.0, z)
    client.wait_ticks(12)
    fill_verified(client, (396, -62, 396), (404, -30, 404), "air")
    fill_verified(client, (397, -63, 397), (404, -63, 404), "stone")
    fill_verified(client, (396, -63, 396), (396, -61, 404), "stone")
    client.teleport(396.5, -60.0, z)
    client.wait_ticks(6)


def reset_inputs(client: Any) -> None:
    client.set_input()
    client.macro_stop()
    settled = settle(client, on_ground=None, still=None, min_feet_y=-64.0, timeout=8.0)
    if not settled.get("ok"):
        raise RuntimeError(f"input reset did not settle: {settled}")


def teleport_airborne(client: Any, x: float, top: float, z: float, drop: float) -> dict[str, Any]:
    client.set_input()
    client.teleport(x, top + drop, z, yaw=0.0, pitch=0.0)
    client.wait_ticks(2)
    state = client.state()
    if abs(float(state["feet_y"]) - (top + drop)) > 0.05:
        raise RuntimeError(f"airborne teleport missed target: {state}")
    if float(state["vy"]) > 0.05:
        raise RuntimeError(f"airborne teleport retained vertical velocity: {state}")
    return state


def load_ticks(client: Any, ticks: Sequence[MacroTick], name: str) -> None:
    if not ticks:
        raise ValueError("macro must not be empty")
    client.macro_save(name, macro_to_json(ticks))
    client.macro_load(name)


def play_ticks(client: Any, ticks: Sequence[MacroTick], name: str) -> None:
    load_ticks(client, ticks, name)
    client.macro_run(start=0, end=len(ticks))


def record_drop(
    client: Any,
    *,
    x: float,
    z: float,
    top: float,
    drop: float,
    ticks: int = 100,
    macro: Sequence[MacroTick] | None = None,
    macro_name: str = "bouncy_r02",
    require_airborne: bool = True,
    yaw: float = 0.0,
    extra_height: float = 0.0,
    pre_roll_ticks: int = 0,
    sneak_preroll: bool = False,
    input_during_preroll: bool = False,
    record_preroll: bool = False,
    preroll_input_amount: float = 1.0,
    preroll_input_ticks: int = 5,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rested = settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
    if not rested.get("ok"):
        raise RuntimeError(f"record_drop could not establish a resting start: {rested}")
    if macro is not None:
        load_ticks(client, macro, macro_name)
    with contextlib.ExitStack() as stack:
        session = RecordSession(client, watch=WATCH_MPD_Y)
        if record_preroll:
            stack.enter_context(session)
        if sneak_preroll:
            client.set_input(sneak=True, ticks=-1)
        else:
            client.set_input()
        client.teleport(x, top + drop + extra_height, z, yaw=yaw, pitch=0.0)
        if pre_roll_ticks:
            if input_during_preroll:
                move_ticks = min(max(1, preroll_input_ticks), pre_roll_ticks)
                lead = max(0, pre_roll_ticks - move_ticks)
                if lead:
                    client.wait_ticks(lead)
                client.set_input(preroll_input_amount, 0.0, ticks=move_ticks)
                client.wait_ticks(move_ticks)
            else:
                client.wait_ticks(pre_roll_ticks)
        if not record_preroll:
            stack.enter_context(session)
        if macro is not None:
            client.macro_run(start=0, end=len(macro))
        client.wait_ticks(ticks)
    rows = session.rows
    if len(rows) < 10:
        raise RuntimeError(f"short recording: {len(rows)} rows")
    airborne = [
        row
        for row in rows
        if abs(float(row["x"]) - x) < 5.0
        and abs(float(row["z"]) - z) < 5.0
        and float(row["feet_y"]) > top + 1e-4
    ]
    if require_airborne and not airborne:
        raise RuntimeError("recording contains no airborne row at the target")
    return rows, session.decoded_watch


def summarize_landing(landing: Landing, b: float) -> dict[str, Any]:
    predicted = static_bounce(landing.req, landing.actual, b)
    wiki = model_bounce(landing.req, landing.actual, b)
    return {
        "tick": int(landing.row["tick"]),
        "req": landing.req,
        "actual": landing.actual,
        "final_mpd": landing.final_mpd,
        "completed_next": landing.completed,
        "predicted": predicted,
        "residual": landing.final_mpd - predicted,
        "ulp": ulp_distance(landing.final_mpd, predicted),
        "wiki": wiki,
        "wiki_residual": landing.final_mpd - wiki,
        "wiki_ulp": ulp_distance(landing.final_mpd, wiki),
    }


def enter_lab(
    client: Any, *, clear_box: tuple[tuple[int, int, int], tuple[int, int, int]]
) -> LabSession:
    """Lock input and restore the entry position without deleting support under the player.

    ``clear_box`` is accepted for call-site compatibility but deliberately not passed to
    ``LabSession``: clearing the active test footprint before restoring position can drop
    the player into the void. Cleanup must happen only after a safe teleport.
    """
    return LabSession(
        client,
        lock_input=True,
        suppress_cursor_grab=True,
        suppress_focus_pause=True,
        restore_position=True,
        restore_gamemode=True,
        clear_box=None,
    )


def require_idle(guard: IdleInterruptGuard) -> None:
    if not guard.wait_idle(idle_s=8.0, max_wait_s=900.0):
        raise RuntimeError("desktop did not become idle before live bounce probe")


def check_interrupt(guard: IdleInterruptGuard) -> None:
    """Honor an explicit stop file; ignore GetLastInputInfo in locked background mode.

    Hardware HID injection and key-release housekeeping can advance GetLastInputInfo even
    when the physical user is idle. These probes run with ``--background`` plus the
    background mouse/focus guard, so only an explicit stop file is a hard interrupt.
    """
    reason = guard.interrupted()
    if reason and reason.startswith("stop_file:"):
        raise RuntimeError(f"live bounce probe interrupted: {reason}")


def open_harness() -> Harness:
    return Harness(timeout=20.0, connect_timeout=20.0)
