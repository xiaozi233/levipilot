"""Round 2 group C: Slime/Bed/Shelf Mushroom and head/side non-bounces."""

from __future__ import annotations

import json
from typing import Any

from bouncy_common import (
    IdleInterruptGuard,
    MacroTick,
    check_interrupt,
    collision_boxes,
    enter_lab,
    find_landings,
    mpd_y,
    open_harness,
    prepare_pad,
    record_drop,
    require_idle,
    static_bounce,
    summarize_landing,
    ulp_distance,
)

X = 400.5
Z = 400.5


def emit(row: dict[str, Any]) -> None:
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def shape_metadata(client: Any, position: tuple[int, int, int]) -> dict[str, Any]:
    reply = client.block_shapes([position], entity_mode="none")
    block = reply["blocks"][0]
    return {
        "name": block.get("name"),
        "bounciness": block.get("bounciness"),
        "solid": block.get("solid"),
        "air": block.get("air"),
        "collision": block.get("collision"),
        "boxes": block.get("boxes"),
    }


def fit_factor(landing: Any) -> float:
    # The static chain is linear in b before the common air-drag step.
    zero = static_bounce(landing.req, landing.actual, 0.0)
    one = static_bounce(landing.req, landing.actual, 1.0)
    return (landing.final_mpd - zero) / (one - zero)


def block_trial(client: Any, label: str, block_expr: str, expected_b: float) -> dict[str, Any]:
    client.command("fill 397 -63 397 404 -61 404 stone")
    client.command(f"setblock 400 -61 400 {block_expr}")
    client.wait_ticks(6)
    metadata = shape_metadata(client, (400, -61, 400))
    assert not metadata["air"], metadata
    assert abs(float(metadata["bounciness"]) - expected_b) < 1e-6, metadata
    top = max(box[4] for box in collision_boxes(client, (400, -61, 400)))
    rows, _ = record_drop(
        client,
        x=X,
        z=Z,
        top=top,
        drop=2.0,
        ticks=120 if expected_b > 0.0 else 80,
        extra_height=1.5 if expected_b > 0.0 else 0.0,
        pre_roll_ticks=15 if expected_b > 0.0 else 0,
    )
    landings = find_landings(rows, top)
    assert landings, f"{label} did not land"
    landing = landings[0]
    summary = summarize_landing(landing, expected_b)
    fitted = fit_factor(landing)
    wiki = summary["wiki"]
    result = {
        "kind": "block",
        "label": label,
        "block": block_expr,
        "metadata": metadata,
        "top": top,
        "drop": 2.0,
        "fitted_b": fitted,
        "fitted_b_error": fitted - expected_b,
        "static": summary,
        "wiki_residual": landing.final_mpd - wiki,
        "wiki_ulp": ulp_distance(landing.final_mpd, wiki),
        "bounced": landing.final_mpd > 0.01,
    }
    emit(result)
    if expected_b > 0.0:
        assert result["bounced"], result
        assert abs(result["fitted_b_error"]) < 0.01, result
        assert summary["ulp"] <= 4, result
    else:
        assert not result["bounced"], result
    return result


def directional_trials(client: Any, label: str, block_expr: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for direction in ("head", "side"):
        client.command("fill 397 -63 397 404 -59 404 air")
        client.command("fill 397 -63 397 404 -61 404 stone")
        client.wait_ticks(4)
        if direction == "head":
            client.command(f"setblock 400 -58 400 {block_expr}")
            client.wait_ticks(4)
            macro = [MacroTick(jump=(index < 10)) for index in range(40)]
            rows, _ = record_drop(
                client,
                x=X,
                z=Z,
                top=-60.0,
                drop=0.0,
                ticks=55,
                macro=macro,
                macro_name=f"bouncy_r02_{label}_head",
                require_airborne=False,
                pre_roll_ticks=5,
            )
            contact_index = next(
                (
                    index
                    for index in range(1, len(rows))
                    if float(rows[index - 1]["feet_y"]) > -59.79
                    and float(rows[index]["feet_y"]) <= -59.79
                ),
                None,
            )
            assert contact_index is not None, "head trial did not reach the ceiling"
            positive_after_contact = [
                mpd_y(row)
                for row in rows[contact_index:]
                if mpd_y(row) is not None and mpd_y(row) > 0.05
            ]
            result = {
                "kind": "direction",
                "block": label,
                "direction": direction,
                "contact_index": contact_index,
                "positive_mpd_samples": len(positive_after_contact),
                "max_positive_mpd": max(positive_after_contact, default=0.0),
            }
        else:
            client.command(f"fill 401 -61 400 401 -59 400 {block_expr}")
            client.wait_ticks(4)
            macro = [MacroTick(w=True) for _ in range(40)]
            rows, _ = record_drop(
                client,
                x=X,
                z=Z,
                top=-60.0,
                drop=0.0,
                ticks=45,
                macro=macro,
                macro_name=f"bouncy_r02_{label}_side",
                require_airborne=False,
                yaw=-90.0,
                pre_roll_ticks=5,
            )
            vertical = [mpd_y(row) for row in rows if mpd_y(row) is not None]
            result = {
                "kind": "direction",
                "block": label,
                "direction": direction,
                "max_mpd_y": max(vertical, default=0.0),
                "max_abs_vx": max(abs(float(row["vx"])) for row in rows),
            }
        results.append(result)
        emit(result)
        if direction == "head":
            assert result["positive_mpd_samples"] == 0, result
        else:
            assert result["max_mpd_y"] < 0.05, result
    return results


def main() -> int:
    guard = IdleInterruptGuard()
    require_idle(guard)
    with open_harness() as client:
        state = client.state()
        assert state.get("in_world"), state
        with enter_lab(client, clear_box=((397, -64, 397), (404, -57, 404))):
            client.command("gamemode 1 @s")
            client.wait_ticks(3)
            prepare_pad(client)
            block_trial(client, "slime", "minecraft:slime", 1.0)
            check_interrupt(guard)
            block_trial(client, "bed", "minecraft:bed", 0.75)
            check_interrupt(guard)
            block_trial(client, "straw_bed", "minecraft:straw_bed", 0.0)
            check_interrupt(guard)
            block_trial(client, "shelf_growth_0", 'minecraft:shelf_mushroom ["growth"=0]', 0.75)
            check_interrupt(guard)
            block_trial(client, "shelf_growth_1", 'minecraft:shelf_mushroom ["growth"=1]', 0.75)
            check_interrupt(guard)
            directional_trials(client, "slime", "minecraft:slime")
            check_interrupt(guard)
            directional_trials(client, "shelf_mushroom", 'minecraft:shelf_mushroom ["growth"=1]')
            check_interrupt(guard)
    emit({"kind": "done", "ok": True})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
