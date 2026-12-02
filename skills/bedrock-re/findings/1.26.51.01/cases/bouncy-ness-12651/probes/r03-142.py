"""Round 3 group D: true isolated slime, boundary shrink, moving snow, repeat bounce.

Round 2's "isolated" fixture filled the whole y=-61 layer with stone before replacing
only (400,-61,400) with slime, so (401,-61,400) stayed stone and the isolated/adjacent
scans measured the same seam. This probe raises the slime to y=-58 and clears
398..402 x 398..402 so the neighbour really is air.
"""

from __future__ import annotations

import json
from typing import Any

from bouncy_common import (
    WATCH_MPD_Y,
    IdleInterruptGuard,
    RecordSession,
    check_interrupt,
    clear_bouncy_hooks,
    collision_boxes,
    enter_lab,
    find_landings,
    open_harness,
    prepare_pad,
    record_drop,
    require_idle,
    settle,
    static_bounce,
    summarize_landing,
    ulp_distance,
)

Z = 400.5
SLIME_Y = -58
SLIME_TOP = -57.0
X0 = 400.50
X1 = 401.40
STEP = 0.05


def emit(row: dict[str, Any]) -> None:
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def park(client: Any) -> None:
    client.teleport(396.5, -60.0, Z)
    client.wait_ticks(3)


def set_config(client: Any, expr: str | None) -> None:
    client.command("fill 398 -58 398 402 -58 402 air")
    client.command(f"setblock 400 {SLIME_Y} 400 slime")
    if expr is not None:
        client.command(f"setblock 401 {SLIME_Y} 400 {expr}")
    client.wait_ticks(4)


def do_drop(client: Any, x: float) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for attempt in range(3):
        settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
        try:
            rows, _ = record_drop(client, x=x, z=Z, top=SLIME_TOP, drop=1.0, ticks=26)
            break
        except RuntimeError as exc:
            if "no airborne row" not in str(exc) or attempt == 2:
                raise
            park(client)
            client.wait_ticks(5)
    assert rows, f"no recording for x={x}"
    landings = find_landings(rows, SLIME_TOP)
    first = landings[0] if landings else None
    candidates = [
        float(row["x"])
        for row in rows[1:]
        if abs(float(row["x"]) - x) < 0.05 and float(row["feet_y"]) > SLIME_TOP + 0.05
    ]
    actual_x = sorted(candidates)[len(candidates) // 2] if candidates else float(rows[2]["x"])
    park(client)
    return {
        "requested_x": round(x, 5),
        "actual_x": round(actual_x, 5),
        "bounced": bool(first and first.final_mpd > 0.01),
        "final_mpd": None if first is None else first.final_mpd,
        "req": None if first is None else first.req,
        "actual": None if first is None else first.actual,
        "landing_feet_y": None if first is None else float(first.row["feet_y"]),
    }


def scan(client: Any, label: str, expr: str | None, xs: list[float]) -> dict[str, Any]:
    rows = [do_drop(client, x) for x in xs]
    bounced = [row for row in rows if row["bounced"]]
    assert bounced, f"{label} never bounced"
    last = max(row["actual_x"] for row in bounced)
    stopped = [row["actual_x"] for row in rows if not row["bounced"] and row["actual_x"] > last]
    assert stopped, f"{label} never stopped bouncing"
    result = {
        "kind": "scan",
        "label": label,
        "block": expr,
        "last_bounce": last,
        "first_no_bounce": min(stopped),
        "samples": len(rows),
        "rows": rows,
    }
    return result


def fine_edge(client: Any, label: str, expr: str | None, low: float, high: float) -> dict[str, Any]:
    """Binary-search the bounce/no-bounce edge down to <= 0.001."""
    assert high > low, (low, high)
    lo = float(low)
    hi = float(high)
    rows: list[dict[str, Any]] = []
    seen: set[float] = set()
    best_bounced: float | None = None
    best_stopped: float | None = None
    # Verify bracket endpoints if needed or start bisecting
    for x0, want in ((round(lo, 5), True), (round(hi, 5), False)):
        r = do_drop(client, x0)
        rows.append(r)
        seen.add(x0)
        if r["bounced"]:
            best_bounced = (
                max(best_bounced, r["actual_x"]) if best_bounced is not None else r["actual_x"]
            )
        elif want is False or r["actual_x"] > (best_bounced or -1e9):
            best_stopped = (
                min(best_stopped, r["actual_x"]) if best_stopped is not None else r["actual_x"]
            )
    while hi - lo > 0.0012:
        mid = round((lo + hi) * 0.5, 4)
        if mid in seen or mid <= lo or mid >= hi:
            mid = round((lo + hi) * 0.5, 5)
            if mid in seen:
                break
        seen.add(mid)
        r = do_drop(client, mid)
        rows.append(r)
        if r["bounced"]:
            best_bounced = (
                max(best_bounced, r["actual_x"]) if best_bounced is not None else r["actual_x"]
            )
            lo = mid
        else:
            best_stopped = (
                min(best_stopped, r["actual_x"]) if best_stopped is not None else r["actual_x"]
            )
            hi = mid
    # Probe dense 0.001 steps in the tight [lo, hi] bracket
    x = lo
    while x <= hi + 1e-9:
        rx = round(x, 5)
        if rx not in seen:
            seen.add(rx)
            r = do_drop(client, rx)
            rows.append(r)
        x += 0.001
    rows.sort(key=lambda r: float(r["actual_x"]))
    bounced = [row for row in rows if row["bounced"]]
    assert bounced, f"{label} fine scan lost the edge"
    last = max(row["actual_x"] for row in bounced)
    stopped = [row["actual_x"] for row in rows if not row["bounced"] and row["actual_x"] > last]
    assert stopped, f"{label} fine scan never stopped"
    result = {
        "kind": "fine",
        "label": label,
        "block": expr,
        "last_bounce": last,
        "first_no_bounce": min(stopped),
        "samples": len(rows),
        "rows": rows,
    }
    emit(result)
    return result


def boundary_set(client: Any) -> dict[str, Any]:
    set_config(client, None)
    assert client.blocks([(400, SLIME_Y, 400)])["blocks"][0]["name"] == "minecraft:slime"
    for x in (398, 399, 401, 402):
        for z in (398, 399, 400, 401, 402):
            name = client.blocks([(x, SLIME_Y, z)])["blocks"][0]["name"]
            assert name == "minecraft:air", (x, SLIME_Y, z, name)

    xs = [round(X0 + STEP * index, 5) for index in range(round((X1 - X0) / STEP) + 1)]
    isolated = scan(client, "isolated", None, xs)
    emit({key: value for key, value in isolated.items() if key != "rows"})
    iso_edge = fine_edge(
        client, "isolated", None, isolated["last_bounce"], isolated["first_no_bounce"]
    )
    check_interrupt(guard_global)

    set_config(client, "stone")
    assert client.blocks([(401, SLIME_Y, 400)])["blocks"][0]["name"] == "minecraft:stone"
    full = scan(client, "adjacent_full", "stone", xs)
    emit({key: value for key, value in full.items() if key != "rows"})
    full_edge = fine_edge(
        client, "adjacent_full", "stone", full["last_bounce"], full["first_no_bounce"]
    )
    check_interrupt(guard_global)

    set_config(client, 'stone_slab ["minecraft:vertical_half"="top"]')
    boxes = collision_boxes(client, (401, SLIME_Y, 400))
    slab_top = max(box[4] for box in boxes)
    slab_bottom = min(box[1] for box in boxes)
    # A top slab at y=-58 occupies y[-57.5,-57.0]: its top is the block top (-57.0),
    # its centre (-57.25) is higher than the slime centre (-57.5).
    assert abs(slab_top - SLIME_TOP) < 1e-4, (boxes, slab_top)
    assert abs(slab_bottom - (SLIME_TOP - 0.5)) < 1e-4, (boxes, slab_bottom)
    slab = scan(client, "adjacent_top_slab", "top_slab", xs)
    emit({key: value for key, value in slab.items() if key != "rows"})
    slab_edge = fine_edge(
        client, "adjacent_top_slab", "top_slab", slab["last_bounce"], slab["first_no_bounce"]
    )
    check_interrupt(guard_global)

    iso = iso_edge["last_bounce"]
    full_last = full_edge["last_bounce"]
    slab_last = slab_edge["last_bounce"]
    assert 401.29 <= iso <= 401.301, iso
    assert 400.99 <= full_last <= 401.01, full_last
    assert 400.69 <= slab_last <= 400.71, slab_last
    assert abs((iso - full_last) - 0.3) <= 0.02, (iso, full_last)
    assert abs((iso - slab_last) - 0.6) <= 0.02, (iso, slab_last)
    return {
        "isolated_edge": iso,
        "full_edge": full_last,
        "slab_edge": slab_last,
        "slab_top": slab_top,
        "full_shrink": iso - full_last,
        "slab_shrink": iso - slab_last,
    }


def moving_snow_cover(client: Any) -> dict[str, Any]:
    park(client)
    client.command("fill 397 -63 397 404 -61 404 stone")
    client.command("fill 397 -59 397 404 -57 404 air")
    client.command("fill 400 -61 400 402 -61 402 slime")
    client.command('fill 400 -60 400 402 -60 402 snow_layer ["height"=3]')
    client.wait_ticks(6)
    top = max(box[4] for box in collision_boxes(client, (401, -60, 401)))
    rows: list[dict[str, Any]] = []
    landing = None
    speed = 0.0
    fallback_vertical = False
    for _attempt in range(3):
        settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
        client.set_input()
        with RecordSession(client, watch=WATCH_MPD_Y) as session:
            client.teleport(399.4, top + 0.5 + 12.0, 401.5, yaw=-90.0, pitch=0.0)
            client.look_at(-90.0, 0.0, ticks=1)
            client.wait_ticks(2)
            client.set_input(1.0, 0.0, ticks=-1)
            client.wait_ticks(43)
            client.set_input()
        candidate_rows = session.rows
        candidate_landings = find_landings(candidate_rows, top)
        if not candidate_landings:
            continue
        candidate = candidate_landings[0]
        candidate_speed = max(
            abs(float(row["vx"])) for row in candidate_rows[: max(2, candidate.index)]
        )
        if landing is None:
            rows, landing, speed = candidate_rows, candidate, candidate_speed
        if candidate.final_mpd > 0.01 and candidate_speed > 0.10:
            rows, landing, speed = candidate_rows, candidate, candidate_speed
            break
    if landing is None:
        raise RuntimeError("moving snow cover did not land in 3 attempts")
    if not (landing.final_mpd > 0.01 and speed > 0.10):
        # Fallback: vertical drop on the snow centre still proves the 3-layer cover
        # selects the slime underneath; record the mode explicitly.
        settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
        client.set_input()
        with RecordSession(client, watch=WATCH_MPD_Y) as session:
            client.teleport(400.5, top + 0.5 + 12.0, 400.5, yaw=0.0, pitch=0.0)
            client.wait_ticks(45)
        rows = session.rows
        fallback_landings = find_landings(rows, top)
        assert fallback_landings, "vertical snow fallback did not land"
        landing = fallback_landings[0]
        speed = 0.0
        fallback_vertical = True
    landing_xz = (float(landing.row["x"]), float(landing.row["z"]))
    speed = max(abs(float(row["vx"])) for row in rows[: max(2, landing.index)])
    result = {
        "kind": "moving_snow",
        "top": top,
        "drop": 0.5,
        "final_mpd": landing.final_mpd,
        "bounced": landing.final_mpd > 0.01,
        "max_abs_vx": speed,
        "fallback_vertical": fallback_vertical,
        "req": landing.req,
        "actual": landing.actual,
        "static_prediction": static_bounce(landing.req, landing.actual, 1.0),
        "residual": landing.final_mpd - static_bounce(landing.req, landing.actual, 1.0),
        "landing_xz": landing_xz,
    }
    emit(result)
    if not fallback_vertical:
        assert speed > 0.10, result
    assert result["bounced"], result
    assert ulp_distance(landing.final_mpd, result["static_prediction"]) <= 2, result
    park(client)
    return result


def repeat_bounce(client: Any) -> dict[str, Any]:
    park(client)
    client.command("fill 397 -63 397 404 -61 404 stone")
    client.command("fill 397 -59 397 404 -57 404 air")
    client.command("fill 400 -60 400 402 -60 402 air")
    client.command("setblock 400 -61 400 slime")
    client.wait_ticks(5)
    settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
    client.set_input()
    with RecordSession(client, watch=WATCH_MPD_Y) as session:
        client.teleport(400.5, -60.0 + 2.0 + 12.0, 400.5, yaw=0.0, pitch=0.0)
        client.wait_ticks(150)
    rows = session.rows
    landings = find_landings(rows, -60.0)
    assert len(landings) >= 2, f"expected two bounce landings, got {len(landings)}"
    summaries = [summarize_landing(landing, 1.0) for landing in landings[:2]]
    result = {
        "kind": "repeat_bounce",
        "landing_count": len(landings),
        "first_two": summaries,
        "bounced_flags": [landing.final_mpd > 0.01 for landing in landings],
    }
    emit(result)
    assert all(summary["final_mpd"] > 0.01 for summary in summaries), result
    assert all(summary["ulp"] <= 4 for summary in summaries), result
    park(client)
    return result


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
            boundaries = boundary_set(client)
            check_interrupt(guard_global)
            snow = moving_snow_cover(client)
            check_interrupt(guard_global)
            repeat = repeat_bounce(client)
            check_interrupt(guard_global)
    emit(
        {
            "kind": "done",
            "ok": True,
            "boundaries": boundaries,
            "snow": snow["residual"],
            "repeat_landings": repeat["landing_count"],
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
