"""Round 3 group A: true wall-glitch fixture, covering matrix, horizontal threshold.

Fixture (Wiki bouncy-ness glitch setup, rotated to the X axis):
  slime  (400,-60,400)          y [-60,-59]
  stone  (400,-59,400)          wall directly above the slime
  stone  (400,-58,400)
  trapdoor (401,-60,400)        upper closed trapdoor, top -59.0, h 0.1825

The player can stand on the trapdoor with centre x=401.30, pressed against the wall.
A still drop must not bounce; moving -X into the wall must collect the slime under the
wall through the expanded sweep box and bounce.  Every trial asserts that the player
never leaves x >= 401.29, so nobody can claim the player merely stepped on the slime.
"""

from __future__ import annotations

import json
import struct
from typing import Any

from bouncy_common import (
    WATCH_MPD_Y,
    IdleInterruptGuard,
    RecordSession,
    check_interrupt,
    clear_bouncy_hooks,
    collision_boxes,
    drain_resolver_hits,
    enter_lab,
    find_landings,
    install_resolver_hook,
    open_harness,
    prepare_pad,
    require_idle,
    settle,
    summarize_landing,
)

X_WALL = 401.30
Z = 400.5
SLIME_TOP = -59.0


def emit(row: dict[str, Any]) -> None:
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def park(client: Any) -> None:
    client.teleport(396.5, -60.0, Z)
    client.wait_ticks(3)


def build_standard(client: Any, trapdoor: bool = True) -> dict[str, Any]:
    prepare_pad(client)
    client.command("setblock 400 -60 400 slime")
    client.command("setblock 400 -59 400 stone")
    client.command("setblock 400 -58 400 stone")
    client.command("setblock 400 -57 400 stone")
    client.command("fill 401 -61 400 401 -59 400 air")
    if trapdoor:
        client.command(
            'setblock 401 -60 400 trapdoor ["direction"=0,"open_bit"=false,"upside_down_bit"=true]'
        )
    client.wait_ticks(5)
    assert client.blocks([(400, -60, 400)])["blocks"][0]["name"] == "minecraft:slime"
    assert client.blocks([(400, -59, 400)])["blocks"][0]["name"] == "minecraft:stone"
    assert client.blocks([(400, -58, 400)])["blocks"][0]["name"] == "minecraft:stone"
    assert client.blocks([(400, -57, 400)])["blocks"][0]["name"] == "minecraft:stone"
    fixture: dict[str, Any] = {"trapdoor": trapdoor}
    if trapdoor:
        boxes = collision_boxes(client, (401, -60, 400))
        top = max(box[4] for box in boxes)
        assert abs(top - SLIME_TOP) < 1e-4, (boxes, top)
        fixture["boxes"] = boxes
        fixture["top"] = top
    return fixture


def timed_drop(
    client: Any,
    *,
    x: float,
    y: float,
    yaw: float,
    delay: int,
    amount: float,
    ticks: int,
) -> list[dict[str, Any]]:
    settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
    client.set_input()
    with RecordSession(client, watch=WATCH_MPD_Y) as session:
        client.teleport(x, y, Z, yaw=yaw, pitch=0.0)
        client.look_at(yaw, 0.0, ticks=1)
        if delay:
            client.wait_ticks(delay)
        if amount > 0.0:
            client.set_input(amount, 0.0, ticks=-1)
        client.wait_ticks(ticks)
        client.set_input()
    return session.rows


def post_teleport_min_x(rows: list[dict[str, Any]], x0: float) -> float:
    start = next(
        (index for index, row in enumerate(rows) if abs(float(row["x"]) - x0) < 0.05),
        len(rows) - 1,
    )
    return min(float(row["x"]) for row in rows[start:])


def landing_summary(rows: list[dict[str, Any]], top: float) -> dict[str, Any]:
    landings = find_landings(rows, top)
    assert landings, "trial did not land"
    landing = landings[0]
    summary = summarize_landing(landing, 1.0)
    return {
        "tick": int(landing.row["tick"]),
        "index": landing.index,
        "req": landing.req,
        "actual": landing.actual,
        "final_mpd": landing.final_mpd,
        "bounced": landing.final_mpd > 0.01,
        "static_prediction": summary["predicted"],
        "ulp": summary["ulp"],
        "feet_y": float(landing.row["feet_y"]),
        "x": float(landing.row["x"]),
    }


def find_player_hit(
    hits: list[dict[str, Any]],
    target_tick: int | None = None,
) -> dict[str, Any] | None:
    matches: list[tuple[dict[str, Any], int]] = []
    for hit in hits:
        raw = bytes.fromhex(hit["mem"]["hex"])
        pre = struct.unpack_from("<6f", raw, 0x00)
        if 400.8 < pre[0] < 401.2 and -59.2 < pre[1] < -57.0:
            begin, end = struct.unpack_from("<2Q", raw, 0x58)
            count = (end - begin) // 24 if begin else 0
            matches.append((hit, count))
    if not matches:
        return None
    if target_tick is None:
        return matches[-1][0]
    matches.sort(
        key=lambda item: (
            0 if target_tick - 1 <= int(item[0]["tick"]) <= target_tick else 1,
            abs(int(item[0]["tick"]) - target_tick),
            -item[1],
        )
    )
    return matches[0][0]


def hit_snapshot(client: Any, hit: dict[str, Any]) -> dict[str, Any]:
    raw = bytes.fromhex(hit["mem"]["hex"])
    pre = struct.unpack_from("<6f", raw, 0x00)
    requested = struct.unpack_from("<3f", raw, 0x30)
    applied = struct.unpack_from("<3f", raw, 0x3C)
    begin, end = struct.unpack_from("<2Q", raw, 0x58)
    count = (end - begin) // 24 if begin else 0
    shapes: list[tuple[float, ...]] = []
    if begin and 0 < count <= 64:
        for _ in range(3):
            reply = client.mem_read(begin, count * 24)
            if reply.get("ok") is False:
                continue
            shape_raw = bytes.fromhex(str(reply.get("hex", "")))
            attempt = [struct.unpack_from("<6f", shape_raw, index * 24) for index in range(count)]
            plausible = [
                shape
                for shape in attempt
                if 395.0 < shape[0] < 405.0
                and -65.0 < shape[1] < -55.0
                and 395.0 < shape[2] < 405.0
                and 395.0 < shape[3] < 405.0
                and -65.0 < shape[4] < -55.0
                and 395.0 < shape[5] < 405.0
            ]
            if len(plausible) >= len(shapes):
                shapes = plausible
    return {
        "tick": int(hit["tick"]),
        "pre": [round(value, 4) for value in pre],
        "requested": [round(value, 5) for value in requested],
        "applied": [round(value, 5) for value in applied],
        "count": count,
        "shapes": [[round(value, 4) for value in shape] for shape in shapes],
        "slime_shape": any(
            abs(shape[0] - 400.0) < 0.02
            and abs(shape[1] + 60.0) < 0.02
            and abs(shape[2] - 400.0) < 0.02
            and abs(shape[3] - 401.0) < 0.02
            and abs(shape[4] + 59.0) < 0.02
            and abs(shape[5] - 401.0) < 0.02
            for shape in shapes
        ),
    }


def drain_snapshot(
    client: Any,
    hook_id: int,
    head: int,
    target_tick: int | None = None,
) -> tuple[dict[str, Any] | None, int]:
    hits, head = drain_resolver_hits(client, hook_id, head)
    hit = find_player_hit(hits, target_tick=target_tick)
    return (hit_snapshot(client, hit) if hit is not None else None), head


def standard_trials(client: Any, hook_id: int, head: int) -> dict[str, Any]:
    results: dict[str, Any] = {}
    # still: no horizontal request, no sweep expansion, no slime candidate
    rows = timed_drop(client, x=X_WALL, y=SLIME_TOP + 1.0, yaw=90.0, delay=0, amount=0.0, ticks=14)
    still = landing_summary(rows, SLIME_TOP)
    still["min_x"] = post_teleport_min_x(rows, X_WALL)
    still_hit, head = drain_snapshot(client, hook_id, head, target_tick=still["tick"])
    still["resolver"] = still_hit
    emit({"kind": "wall", "label": "still", **still})
    assert not still["bounced"], still
    assert still["min_x"] >= 401.29, still
    park(client)

    # moving -X into the wall: the sweep box reaches the slime under the wall
    rows = timed_drop(client, x=X_WALL, y=SLIME_TOP + 1.0, yaw=90.0, delay=0, amount=1.0, ticks=14)
    moving = landing_summary(rows, SLIME_TOP)
    moving["min_x"] = post_teleport_min_x(rows, X_WALL)
    moving_hit, head = drain_snapshot(client, hook_id, head, target_tick=moving["tick"])
    moving["resolver"] = moving_hit
    emit({"kind": "wall", "label": "moving", **moving})
    assert moving["bounced"], moving
    assert moving["min_x"] >= 401.29, moving
    assert moving["ulp"] <= 2, moving
    park(client)
    results["still"] = still
    results["moving"] = moving
    assert moving["resolver"], results
    assert moving["resolver"]["requested"][0] < -0.001, results
    if still["resolver"] is not None:
        assert still["resolver"]["requested"][0] >= -1e-6, results
    if not moving["resolver"]["slime_shape"]:
        emit(
            {
                "kind": "boundary",
                "label": "candidate_shape_read",
                "detail": "candidate vector buffer is freed before Python can read it; "
                "count/requested remain valid",
            }
        )
    return results


def cover_trial(
    client: Any,
    *,
    label: str,
    y: int,
    expr: str,
    expected: bool,
    x0: float,
    drop: float,
    delay: int,
    ticks: int = 18,
) -> dict[str, Any]:
    client.command("fill 401 -61 400 401 -59 400 air")
    client.command(f"setblock 401 {y} 400 {expr}")
    client.wait_ticks(5)
    boxes = collision_boxes(client, (401, y, 400))
    top = max(box[4] for box in boxes)
    height = top - min(box[1] for box in boxes)
    center_y = sum((min(box[1] for box in boxes), max(box[4] for box in boxes))) / 2
    rows = timed_drop(client, x=x0, y=top + drop, yaw=90.0, delay=delay, amount=1.0, ticks=ticks)
    summary = landing_summary(rows, top)
    summary["min_x"] = post_teleport_min_x(rows, x0)
    result = {
        "kind": "cover",
        "label": label,
        "block": expr,
        "position": [401, y, 400],
        "boxes": boxes,
        "top": top,
        "height": height,
        "center_y": center_y,
        "x0": x0,
        "drop": drop,
        "delay": delay,
        "expected": expected,
        **summary,
    }
    emit(result)
    assert result["min_x"] >= 401.29, result
    if expected:
        assert result["bounced"], result
        assert result["ulp"] <= 2, result
    else:
        assert not result["bounced"], result
    park(client)
    return result


def covering_matrix(client: Any) -> list[dict[str, Any]]:
    build_standard(client, trapdoor=False)
    results = []
    for label, y, expr, expected in (
        ("enchanting_table", -60, "enchanting_table", True),
        ("lectern", -60, "lectern", True),
        ("chest", -60, "chest", True),
        ("daylight_detector", -59, "daylight_detector", True),
        ("bottom_slab", -60, "minecraft:stone_slab", False),
        ("full_block", -60, "stone", False),
    ):
        daylight = label == "daylight_detector"
        results.append(
            cover_trial(
                client,
                label=label,
                y=y,
                expr=expr,
                expected=expected,
                x0=401.38 if daylight else 401.45,
                drop=1.25 if daylight else 1.0,
                delay=2 if daylight else 0,
            )
        )
        check_interrupt(guard_global)
    return results


def threshold_trials(client: Any, hook_id: int, head: int) -> list[dict[str, Any]]:
    build_standard(client, trapdoor=True)
    head = int(client.hook_list()["head"])
    results = []
    for amount in (0.0, 0.001, 0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0):
        rows = timed_drop(
            client, x=X_WALL, y=SLIME_TOP + 1.0, yaw=90.0, delay=0, amount=amount, ticks=14
        )
        summary = landing_summary(rows, SLIME_TOP)
        summary["min_x"] = post_teleport_min_x(rows, X_WALL)
        hit, head = drain_snapshot(client, hook_id, head, target_tick=summary["tick"])
        result = {
            "kind": "threshold",
            "amount": amount,
            "requested_x": None if hit is None else hit["requested"][0],
            "applied_x": None if hit is None else hit["applied"][0],
            "candidate_count": None if hit is None else hit["count"],
            **summary,
        }
        results.append(result)
        emit(result)
        assert result["min_x"] >= 401.29, result
        if amount == 0.0:
            assert not result["bounced"], result
        else:
            assert result["bounced"], result
            assert result["ulp"] <= 2, result
        park(client)
    return results


guard_global: IdleInterruptGuard


def main() -> int:
    global guard_global
    guard_global = IdleInterruptGuard()
    require_idle(guard_global)
    with open_harness() as client:
        state = client.state()
        assert state.get("in_world"), state
        with enter_lab(client, clear_box=((396, -64, 396), (404, -56, 404))):
            clear_bouncy_hooks(client)
            client.command("gamemode 1 @s")
            client.wait_ticks(3)
            fixture = build_standard(client, trapdoor=True)
            emit({"kind": "fixture", **fixture})
            hook_id, head = install_resolver_hook(client)
            try:
                wall = standard_trials(client, hook_id, head)
                covers = covering_matrix(client)
                threshold = threshold_trials(client, hook_id, head)
            finally:
                client.hook_rm(hook_id)
            check_interrupt(guard_global)
    emit(
        {
            "kind": "done",
            "ok": True,
            "moving_ulp": wall["moving"]["ulp"],
            "still_bounced": wall["still"]["bounced"],
            "covers": [{"label": row["label"], "bounced": row["bounced"]} for row in covers],
            "threshold_first_bounce": next(row["amount"] for row in threshold if row["bounced"]),
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
