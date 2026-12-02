"""Round 2 group A: wall glitch, covering matrix, and horizontal threshold."""

from __future__ import annotations

import json
import statistics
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
    record_drop,
    require_idle,
    settle,
)

X = 400.5
Z = 400.5


def emit(row: dict[str, Any]) -> None:
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def build_standard(client: Any) -> dict[str, Any]:
    client.command("fill 397 -63 397 404 -61 404 stone")
    client.command("fill 400 -61 402 401 -61 402 slime")
    client.command("fill 400 -60 400 401 -58 400 stone")
    client.wait_ticks(6)
    chosen: dict[str, Any] | None = None
    for direction in range(4):
        client.command(
            f'setblock 400 -60 401 trapdoor ["direction"={direction},'
            '"open_bit"=false,"upside_down_bit"=false]'
        )
        client.wait_ticks(2)
        boxes = collision_boxes(client, (400, -60, 401))
        box = boxes[0]
        relative_min_z = box[2] - 401.0
        candidate = {"direction": direction, "box": box, "top": box[4]}
        if chosen is None or abs(relative_min_z) < abs(chosen["box"][2] - 401.0):
            chosen = candidate
        if abs(relative_min_z) < 0.01:
            chosen = candidate
            break
    assert chosen is not None
    assert abs(chosen["box"][2] - 401.0) < 0.01, chosen
    return chosen


def snapshot_summary(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "tick": snapshot["tick"],
        "feet_y": snapshot["feet_y"],
        "vy": snapshot["vy"],
        "on_ground": snapshot["on_ground"],
        "count": snapshot["count"],
        "cache": snapshot["cache"],
        "requested": snapshot["requested"],
        "applied": snapshot["applied"],
        "shapes": snapshot["shapes"],
    }


def has_slime_shape(snapshot: dict[str, Any]) -> bool:
    return any(
        box[1] <= -60.0 + 1e-4
        and box[4] >= -61.0 - 1e-4
        and box[0] <= 401.0
        and box[3] >= 400.0
        and box[2] <= 403.0
        and box[5] >= 402.0
        for box in snapshot["shapes"]
    )


def standard_trials(client: Any, fixture: dict[str, Any]) -> dict[str, Any]:
    top = float(fixture["top"])
    stand_z = 401.5
    results: list[dict[str, Any]] = []
    hook_id, head = install_resolver_hook(client)
    try:
        for label, yaw, moving in (
            ("still", 0.0, False),
            ("toward_slime", 0.0, True),
        ):
            rested = settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
            assert rested["ok"], rested
            _, head = drain_resolver_hits(client, hook_id, head)
            macro = None
            rows, _ = record_drop(
                client,
                x=X,
                z=stand_z,
                top=top,
                drop=1.0,
                ticks=28,
                macro=macro,
                macro_name=f"bouncy_r02_wall_{label}",
                yaw=yaw,
                extra_height=12.0,
                pre_roll_ticks=15,
                input_during_preroll=moving,
                record_preroll=False,
            )
            landings = find_landings(rows, top)
            assert landings, f"wall trial {label} did not land"
            landing = landings[0]
            hits, head = drain_resolver_hits(client, hook_id, head)
            assert hits, f"wall trial {label} did not reach the bounce resolver"

            def player_distance(hit: dict[str, Any], landing: Any = landing) -> float:
                hit_raw = bytes.fromhex(hit["mem"]["hex"])
                pre = struct.unpack_from("<6f", hit_raw, 0x00)
                center_x = float((pre[0] + pre[3]) * 0.5)
                center_z = float((pre[2] + pre[5]) * 0.5)
                return (center_x - float(landing.row["x"])) ** 2 + (
                    center_z - float(landing.row["z"])
                ) ** 2

            mr_hit = min(hits, key=player_distance)
            raw = bytes.fromhex(mr_hit["mem"]["hex"])
            begin, end = struct.unpack_from("<2Q", raw, 0x58)
            count = (end - begin) // 24 if begin else 0
            assert count <= 64, count
            shapes: list[tuple[float, ...]] = []
            if count:
                shape_reply = client.mem_read(begin, count * 24)
                if shape_reply.get("ok") is not False:
                    shape_raw = bytes.fromhex(str(shape_reply.get("hex", "")))
                    shapes = [
                        struct.unpack_from("<6f", shape_raw, index * 24) for index in range(count)
                    ]
                    if any(
                        not (390.0 < box[0] < 410.0 and 390.0 < box[3] < 410.0)
                        or not (-70.0 < box[1] < -40.0 and -70.0 < box[4] < -40.0)
                        or not (390.0 < box[2] < 410.0 and 390.0 < box[5] < 410.0)
                        for box in shapes
                    ):
                        shapes = []
            snapshot = {
                "tick": int(mr_hit["tick"]),
                "feet_y": float(landing.row["feet_y"]),
                "vy": float(landing.row["vy"]),
                "on_ground": bool(landing.row["on_ground"]),
                "count": count,
                "cache": struct.unpack_from("<6f", raw, 0x18),
                "requested": struct.unpack_from("<3f", raw, 0x30),
                "applied": struct.unpack_from("<3f", raw, 0x3C),
                "shapes": shapes,
            }
            result = {
                "kind": "wall",
                "label": label,
                "yaw": yaw,
                "drop": 1.0,
                "final_mpd": landing.final_mpd,
                "bounced": landing.final_mpd > 0.01,
                "resolver_count": count,
                "snapshot": snapshot_summary(snapshot),
                "snapshot_has_slime": has_slime_shape(snapshot),
                "horizontal_displacement": max(abs(float(row["z"]) - stand_z) for row in rows[:20]),
            }
            results.append(result)
            emit(result)
            check_interrupt(guard_global)
    finally:
        client.hook_rm(hook_id)
    assert not results[0]["bounced"], results[0]
    bounced = next((result for result in results[1:] if result["bounced"]), None)
    if bounced is not None:
        assert bounced["resolver_count"] > results[0]["resolver_count"], results
        if bounced["snapshot"]["shapes"]:
            assert bounced["snapshot_has_slime"], bounced
    return {
        "fixture": fixture,
        "trials": results,
        "bounced_label": bounced["label"] if bounced else None,
    }


def reset_to_ledge(client: Any) -> None:
    client.teleport(396.5, -60.0, 400.5)
    client.wait_ticks(4)
    rested = settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
    assert rested["ok"], rested


def covering_matrix(client: Any) -> list[dict[str, Any]]:
    reset_to_ledge(client)
    cases = [
        (
            "trapdoor",
            'trapdoor ["direction"=0,"open_bit"=false,"upside_down_bit"=false]',
            -61,
            True,
        ),
        ("enchanting_table", "enchanting_table", -61, True),
        ("lectern", "lectern", -61, True),
        ("chest", "chest", -61, True),
        ("daylight_detector", "daylight_detector", -60, True),
        ("bottom_slab", "minecraft:stone_slab", -61, False),
        ("full_block", "stone", -61, False),
    ]
    results: list[dict[str, Any]] = []
    for label, block_expr, y, expected in cases:
        client.command("fill 400 -61 400 401 -61 401 slime")
        client.command("fill 400 -60 400 401 -58 400 air")
        client.command("setblock 401 -61 400 stone")
        client.command(f"setblock 401 {y} 400 {block_expr}")
        client.wait_ticks(5)
        boxes = collision_boxes(client, (401, y, 400))
        top = max(box[4] for box in boxes)
        macro = None
        rows, _ = record_drop(
            client,
            x=401.8,
            z=Z,
            top=top,
            drop=1.0,
            ticks=32,
            macro=macro,
            macro_name=f"bouncy_r02_cover_{label}",
            yaw=90.0,
            extra_height=12.0,
            pre_roll_ticks=15,
            input_during_preroll=True,
            record_preroll=False,
            preroll_input_amount=0.2,
        )
        landings = find_landings(rows, top)
        assert landings, f"cover {label} did not land"
        landing = landings[0]
        result = {
            "kind": "cover",
            "label": label,
            "block": block_expr,
            "position": [401, y, 400],
            "boxes": boxes,
            "top": top,
            "final_mpd": landing.final_mpd,
            "bounced": landing.final_mpd > 0.01,
            "expected": expected,
            "horizontal_displacement": max(abs(float(row["x"]) - 401.8) for row in rows[:20]),
        }
        results.append(result)
        emit(result)
        assert result["bounced"] == expected, result
        check_interrupt(guard_global)
    return results


def horizontal_threshold(client: Any, fixture: dict[str, Any]) -> list[dict[str, Any]]:
    reset_to_ledge(client)
    top = float(fixture["top"])
    results: list[dict[str, Any]] = []
    for amount in (0.0, 0.001, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0):
        rested = settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
        assert rested["ok"], rested
        with RecordSession(client, watch=WATCH_MPD_Y) as session:
            client.set_input()
            client.teleport(X, top + 13.0, 401.5, yaw=0.0, pitch=0.0)
            client.wait_ticks(10)
            client.set_input(amount, 0.0, ticks=-1)
            client.wait_ticks(5)
            client.wait_ticks(55)
        rows = session.rows
        landings = find_landings(rows, top)
        assert landings, f"horizontal amount {amount} did not land"
        landing = landings[0]
        horizontal = [
            abs(float(row["z"]) - 401.5)
            for row in rows[: max(2, landing.index)]
            if abs(float(row["x"]) - X) < 0.05
        ]
        result = {
            "kind": "horizontal_threshold",
            "amount": amount,
            "final_mpd": landing.final_mpd,
            "bounced": landing.final_mpd > 0.01,
            "max_abs_dz": max(horizontal, default=0.0),
            "median_abs_vz": statistics.median(
                abs(float(row["vz"])) for row in rows[: max(2, landing.index)]
            ),
        }
        results.append(result)
        emit(result)
        check_interrupt(guard_global)
    assert not results[0]["bounced"], results[0]
    assert any(result["bounced"] for result in results[1:]), results
    return results


guard_global: IdleInterruptGuard


def main() -> int:
    global guard_global
    guard_global = IdleInterruptGuard()
    require_idle(guard_global)
    with open_harness() as client:
        state = client.state()
        assert state.get("in_world"), state
        with enter_lab(client, clear_box=((397, -64, 397), (404, -58, 404))):
            clear_bouncy_hooks(client)
            client.command("gamemode 1 @s")
            client.wait_ticks(3)
            prepare_pad(client)
            fixture = build_standard(client)
            emit({"kind": "fixture", **fixture})
            wall = standard_trials(client, fixture)
            covers = covering_matrix(client)
            build_standard(client)
            threshold = horizontal_threshold(client, fixture)
            check_interrupt(guard_global)
    emit(
        {
            "kind": "done",
            "ok": True,
            "wall_bounced_label": wall["bounced_label"],
            "cover_cases": len(covers),
            "threshold_first_bounce": next(
                (row["amount"] for row in threshold if row["bounced"]), None
            ),
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
