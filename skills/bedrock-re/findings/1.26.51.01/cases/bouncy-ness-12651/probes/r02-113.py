"""Round 2 group D: edge shrinkage, moving snow cover, repeat bounce, cache reuse."""

from __future__ import annotations

import itertools
import json
from typing import Any

from bouncy_common import (
    IdleInterruptGuard,
    MacroTick,
    check_interrupt,
    clear_bouncy_hooks,
    collision_boxes,
    drain_resolver_hits,
    enter_lab,
    find_landings,
    install_resolver_hook,
    move_request_snapshot,
    open_harness,
    prepare_pad,
    record_drop,
    require_idle,
    static_bounce,
    summarize_landing,
)

X = 400.5
Z = 400.5


def emit(row: dict[str, Any]) -> None:
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def park(client: Any) -> None:
    """Break any ongoing bounce by returning to the adjacent stone ledge."""
    client.teleport(396.5, -60.0, 400.5)
    client.wait_ticks(3)


def place_top_slab(client: Any) -> float:
    expressions = (
        'minecraft:stone_slab ["minecraft:vertical_slot"="top"]',
        'minecraft:stone_slab ["upside_down_bit"=true]',
        'minecraft:stone_slab ["slot"="top"]',
    )
    client.command("setblock 401 -61 400 air")
    for expression in expressions:
        client.command(f"setblock 401 -61 400 {expression}")
        client.wait_ticks(3)
        name = client.blocks([(401, -61, 400)])["blocks"][0]["name"]
        if name == "minecraft:air":
            continue
        boxes = collision_boxes(client, (401, -61, 400))
        if max(box[4] for box in boxes) > -60.1:
            return max(box[4] for box in boxes)
    raise RuntimeError("could not place a top slab")


def boundary_scan(client: Any, label: str, top: float) -> dict[str, Any]:
    positions = [round(400.50 + index * 0.05, 3) for index in range(18)]
    rows: list[dict[str, Any]] = []
    for x in positions:
        recorded, _ = record_drop(client, x=x, z=Z, top=top, drop=1.0, ticks=38)
        park(client)
        landings = find_landings(recorded, top)
        if top > -60.0:
            landings += find_landings(recorded, -60.0)
            landings.sort(key=lambda landing: landing.index)
        bounced = bool(landings and landings[0].final_mpd > 0.01)
        actual_x = next(
            (
                float(row["x"])
                for row in recorded
                if abs(float(row["z"]) - Z) < 0.05 and float(row["feet_y"]) > top + 0.01
            ),
            x,
        )
        rows.append(
            {
                "requested_x": x,
                "actual_x": actual_x,
                "bounced": bounced,
                "final_mpd": landings[0].final_mpd if landings else None,
            }
        )
    bounced_positions = [row["actual_x"] for row in rows if row["bounced"]]
    assert bounced_positions, f"boundary scan {label} never bounced"
    result = {
        "kind": "boundary",
        "label": label,
        "top": top,
        "first_bounce": min(bounced_positions),
        "last_bounce": max(bounced_positions),
        "bounce_count": len(bounced_positions),
        "transitions": [
            (rows[index - 1], rows[index])
            for index in range(1, len(rows))
            if rows[index - 1]["bounced"] != rows[index]["bounced"]
        ],
    }
    emit(result)
    return result


def moving_snow_cover(client: Any) -> dict[str, Any]:
    park(client)
    client.command("fill 397 -63 397 404 -61 404 stone")
    client.command("fill 400 -61 400 402 -61 402 slime")
    client.command('fill 400 -60 400 402 -60 402 snow_layer ["height"=3]')
    client.wait_ticks(6)
    top = max(box[4] for box in collision_boxes(client, (401, -60, 401)))
    macro = [MacroTick(w=True, sprint=True) for _ in range(50)]
    rows, _ = record_drop(
        client,
        x=399.4,
        z=401.5,
        top=top,
        drop=0.5,
        ticks=55,
        macro=macro,
        macro_name="bouncy_r02_snow_sprint",
        yaw=-90.0,
    )
    landings = find_landings(rows, top)
    assert landings, "moving snow cover did not land"
    landing = landings[0]
    speed = max(abs(float(row["vx"])) for row in rows[: max(2, landing.index)])
    snapshot = move_request_snapshot(client)
    result = {
        "kind": "moving_snow",
        "top": top,
        "drop": 0.5,
        "final_mpd": landing.final_mpd,
        "bounced": landing.final_mpd > 0.01,
        "max_abs_vx": speed,
        "candidate_count": snapshot["count"],
        "candidate_shapes": snapshot["shapes"],
        "static_prediction": static_bounce(landing.req, landing.actual, 1.0),
        "residual": landing.final_mpd - static_bounce(landing.req, landing.actual, 1.0),
    }
    emit(result)
    assert speed > 0.20, result
    assert result["bounced"], result
    assert snapshot["count"] >= 1, result
    return result


def repeat_bounce(client: Any) -> dict[str, Any]:
    park(client)
    client.command("fill 397 -63 397 404 -61 404 stone")
    client.command("setblock 400 -61 400 slime")
    client.wait_ticks(5)
    macro = [MacroTick(jump=(index == 2)) for index in range(110)]
    rows, _ = record_drop(
        client,
        x=X,
        z=Z,
        top=-60.0,
        drop=0.0,
        ticks=125,
        macro=macro,
        macro_name="bouncy_r02_repeat_bounce",
        require_airborne=False,
    )
    landings = find_landings(rows, -60.0)
    assert len(landings) >= 2, f"expected two bounce landings, got {len(landings)}"
    summaries = [summarize_landing(landing, 1.0) for landing in landings[:2]]
    result = {
        "kind": "repeat_bounce",
        "landing_count": len(landings),
        "first_two": summaries,
    }
    emit(result)
    assert all(summary["final_mpd"] > 0.01 for summary in summaries), result
    assert all(summary["ulp"] <= 4 for summary in summaries), result
    return result


def cache_reuse(client: Any) -> dict[str, Any]:
    park(client)
    client.command("fill 397 -63 397 404 -61 404 stone")
    client.command("setblock 400 -61 400 slime")
    client.wait_ticks(5)
    hook_id, head = install_resolver_hook(client)
    try:
        record_drop(client, x=X, z=Z, top=-60.0, drop=0.5, ticks=20)
        hits, head = drain_resolver_hits(client, hook_id, head)
        assert hits, "cache calibration did not reach the bounce resolver"
        address = int(hits[-1]["mem"]["addr"])
        client.teleport(X, -60.0, Z)
        client.wait_ticks(8)
        macro = [MacroTick(jump=(index == 2)) for index in range(30)]
        client.macro_save(
            "bouncy_r02_cache", [[str(v).lower() for v in row.to_row()] for row in macro]
        )
        client.macro_load("bouncy_r02_cache")
        snapshots: list[dict[str, Any]] = []
        client.macro_run(start=0, end=len(macro))
        for _ in range(24):
            snapshot = move_request_snapshot(client, address)
            snapshots.append(snapshot)
            client.wait_ticks(1)
    finally:
        client.hook_rm(hook_id)
    upward = [snapshot for snapshot in snapshots if snapshot["applied"][1] > 0.001]
    unchanged = [
        (previous, current)
        for previous, current in itertools.pairwise(snapshots)
        if current["applied"][1] > 0.001
        and previous["cache"] == current["cache"]
        and previous["begin"] == current["begin"]
        and previous["count"] == current["count"]
    ]
    result = {
        "kind": "cache_reuse",
        "snapshots": len(snapshots),
        "upward_snapshots": len(upward),
        "unchanged_upward_pairs": len(unchanged),
        "rows": [
            {
                "tick": snapshot["tick"],
                "feet_y": snapshot["feet_y"],
                "vy": snapshot["vy"],
                "pre_aabb": snapshot["pre_aabb"],
                "cache": snapshot["cache"],
                "requested": snapshot["requested"],
                "applied": snapshot["applied"],
                "count": snapshot["count"],
                "begin": snapshot["begin"],
            }
            for snapshot in snapshots
        ],
    }
    emit(result)
    assert len(upward) >= 3, result
    assert all(snapshot["count"] >= 1 for snapshot in upward), result
    return result


def main() -> int:
    guard = IdleInterruptGuard()
    require_idle(guard)
    with open_harness() as client:
        state = client.state()
        assert state.get("in_world"), state
        with enter_lab(client, clear_box=((397, -64, 397), (404, -58, 404))):
            clear_bouncy_hooks(client)
            client.command("gamemode 1 @s")
            client.wait_ticks(3)
            prepare_pad(client)
            client.command("fill 397 -63 397 404 -61 404 stone")

            client.command("setblock 400 -61 400 slime")
            client.wait_ticks(4)
            isolated = boundary_scan(client, "isolated", -60.0)
            assert isolated["last_bounce"] <= 401.05, isolated
            check_interrupt(guard)

            client.command("setblock 401 -61 400 stone")
            client.wait_ticks(4)
            full = boundary_scan(client, "adjacent_full", -60.0)
            assert abs((isolated["last_bounce"] - full["last_bounce"]) - 0.3) <= 0.075, full
            check_interrupt(guard)

            client.command("setblock 401 -61 400 air")
            slab_top = place_top_slab(client)
            upper = boundary_scan(client, "adjacent_top_slab", slab_top)
            assert abs((isolated["last_bounce"] - upper["last_bounce"]) - 0.6) <= 0.075, upper
            check_interrupt(guard)

            moving_snow_cover(client)
            check_interrupt(guard)
            repeat_bounce(client)
            check_interrupt(guard)
            cache_reuse(client)
            check_interrupt(guard)
    emit({"kind": "done", "ok": True})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
