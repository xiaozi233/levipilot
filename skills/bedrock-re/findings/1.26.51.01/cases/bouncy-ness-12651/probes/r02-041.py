"""Round 2 group B: threshold, four-phase velocity, jump max, and Sneak suppression."""

from __future__ import annotations

import json
import math
import statistics
import struct
from typing import Any

from bouncy_common import (
    BOUNCE_THRESHOLD,
    DRAG,
    GRAVITY,
    IdleInterruptGuard,
    MacroTick,
    check_interrupt,
    enter_lab,
    f32,
    find_landings,
    gravity_remaining,
    open_harness,
    prepare_pad,
    read_component,
    record_drop,
    require_idle,
    static_bounce,
    summarize_landing,
    ulp_distance,
)

X = 400.5
Z = 400.5
TOP = -60.0


def emit(row: dict[str, Any]) -> None:
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def impact(req: float, actual: float) -> tuple[float, float]:
    g = f32(GRAVITY)
    hit = f32(math.sqrt(f32(f32(req * req) + f32(f32(2.0 * abs(g)) * abs(f32(actual))))))
    t = f32(abs(f32(abs(f32(req)) - hit)) / abs(g))
    return hit, t


def fit_b(landing: Any) -> tuple[float, float]:
    dv = gravity_remaining(landing.req, landing.actual)
    implied = f32(f32(landing.final_mpd / DRAG) - dv) / f32(-landing.req)
    predicted = static_bounce(landing.req, landing.actual, implied)
    return implied, landing.final_mpd - predicted


def trajectory_residual(
    rows: list[dict[str, Any]], landing_index: int, top: float
) -> dict[str, Any]:
    ulps: list[int] = []
    residuals: list[float] = []
    for index in range(landing_index + 1, len(rows) - 1):
        current = rows[index]
        following = rows[index + 1]
        if float(current["feet_y"]) <= top + 1e-4 or float(following["feet_y"]) <= top + 1e-4:
            break
        current_vy = float(current["vy"])
        next_vy = float(following["vy"])
        predicted = f32(f32(current_vy + GRAVITY) * DRAG)
        ulps.append(ulp_distance(next_vy, predicted))
        residuals.append(next_vy - predicted)
    return {
        "samples": len(ulps),
        "max_ulp": max(ulps, default=-1),
        "median_ulp": statistics.median(ulps) if ulps else -1,
        "max_abs_residual": max((abs(v) for v in residuals), default=math.nan),
    }


def jump_trials(client: Any, drop: float) -> dict[str, Any]:
    baseline_rows, _ = record_drop(
        client, x=X, z=Z, top=TOP, drop=drop, ticks=80, extra_height=5.0, pre_roll_ticks=15
    )
    baseline = find_landings(baseline_rows, TOP)
    assert baseline, f"no baseline landing for drop {drop}"
    base_index = baseline[0].index
    base_final = baseline[0].final_mpd
    trials: list[dict[str, Any]] = []
    for offset in range(-2, 4):
        jump_at = max(0, base_index + offset)
        macro = [MacroTick(jump=(index == jump_at)) for index in range(45)]
        rows, _ = record_drop(
            client,
            x=X,
            z=Z,
            top=TOP,
            drop=drop,
            ticks=80,
            macro=macro,
            macro_name=f"bouncy_r02_jump_{drop:g}_{offset}",
            extra_height=5.0,
            pre_roll_ticks=15,
        )
        landings = find_landings(rows, TOP)
        if not landings:
            continue
        landing = landings[0]
        trials.append(
            {
                "offset": offset,
                "jump_at": jump_at,
                "landing_index": landing.index,
                "jump_edge": bool(landing.row["jump_edge"]),
                "input_jump": bool(landing.row["input"]["jump"]),
                "final_mpd": landing.final_mpd,
                "baseline_final": base_final,
                "delta": landing.final_mpd - base_final,
            }
        )
    same_tick = [trial for trial in trials if trial["jump_edge"]]
    assert same_tick, f"no same-tick jump alignment for drop {drop}: {trials}"
    chosen = max(same_tick, key=lambda trial: trial["final_mpd"])
    return {
        "drop": drop,
        "baseline_final": base_final,
        "trials": trials,
        "chosen": chosen,
    }


def main() -> int:
    guard = IdleInterruptGuard()
    require_idle(guard)
    with open_harness() as client:
        state = client.state()
        assert state.get("in_world"), state
        with enter_lab(client, clear_box=((397, -64, 397), (404, -59, 404))):
            client.command("gamemode 1 @s")
            client.wait_ticks(3)
            prepare_pad(client)
            client.command("fill 397 -63 397 404 -61 404 stone")
            client.command("setblock 400 -61 400 slime")
            client.wait_ticks(8)
            assert client.blocks([(400, -61, 400)])["blocks"][0]["name"] == "minecraft:slime"
            movement_attrs = read_component(client, client.state(), 0xA795A68C, 0x40)
            emit(
                {
                    "kind": "player_movement_attributes",
                    "bounciness_has_value": movement_attrs[0x3C],
                    "bounciness_value": struct.unpack_from("<f", movement_attrs, 0x38)[0],
                }
            )
            bounciness_value = struct.unpack_from("<f", movement_attrs, 0x38)[0]
            assert movement_attrs[0x3C] == 1, movement_attrs.hex()
            assert abs(bounciness_value) <= 1.1920928955078125e-7, movement_attrs.hex()

            threshold: list[dict[str, Any]] = []
            for drop in (0.05, 0.078, 0.079):
                rows, _ = record_drop(
                    client, x=X, z=Z, top=TOP, drop=drop, ticks=35, require_airborne=False
                )
                landings = find_landings(rows, TOP)
                landing = landings[0] if landings else None
                threshold.append(
                    {
                        "drop": drop,
                        "req": landing.req if landing else None,
                        "actual": landing.actual if landing else None,
                        "final_mpd": landing.final_mpd if landing else 0.0,
                        "bounced": bool(landing and landing.final_mpd > 0.01),
                        "threshold": BOUNCE_THRESHOLD,
                    }
                )
                emit({"kind": "threshold", **threshold[-1]})
                check_interrupt(guard)
            assert not threshold[0]["bounced"], threshold
            assert not threshold[1]["bounced"], threshold
            assert threshold[2]["bounced"], threshold

            drops = (0.22, 0.31, 0.47, 0.68, 0.93, 1.24, 1.61, 2.08, 2.72, 3.41)
            samples: list[dict[str, Any]] = []
            no_bounce: list[dict[str, Any]] = []
            phases: list[float] = []
            for drop in drops:
                rows, _ = record_drop(
                    client,
                    x=X,
                    z=Z,
                    top=TOP,
                    drop=drop,
                    ticks=120,
                    extra_height=5.0,
                    pre_roll_ticks=15,
                )
                landings = find_landings(rows, TOP)
                assert landings, f"drop {drop} did not land"
                landing = landings[0]
                hit, t = impact(landing.req, landing.actual)
                assert -1e-5 <= t <= 1.00001, (drop, t)
                if landing.final_mpd <= 0.01:
                    result = {
                        "kind": "no_bounce_phase",
                        "drop": drop,
                        "req": landing.req,
                        "actual": landing.actual,
                        "final_mpd": landing.final_mpd,
                        "hit": hit,
                        "t": t,
                    }
                    no_bounce.append(result)
                    emit(result)
                    check_interrupt(guard)
                    continue
                phases.append(t)
                summary = summarize_landing(landing, 1.0)
                implied, implied_residual = fit_b(landing)
                summary.update(
                    {
                        "kind": "phase",
                        "drop": drop,
                        "hit": hit,
                        "t": t,
                        "b_implied": implied,
                        "b_implied_residual": implied_residual,
                        "trajectory": trajectory_residual(rows, landing.index, TOP),
                    }
                )
                samples.append(summary)
                emit(summary)
                check_interrupt(guard)
            assert len(samples) >= 5, samples
            assert len({round(t, 2) for t in phases}) >= 5, phases
            assert max(sample["ulp"] for sample in samples) <= 4, samples
            assert max(abs(sample["b_implied_residual"]) for sample in samples) <= 1e-6, samples
            wiki_ulps = [sample["wiki_ulp"] for sample in samples]
            emit(
                {
                    "kind": "formula_summary",
                    "samples": len(samples),
                    "no_bounce_samples": len(no_bounce),
                    "static_max_ulp": max(sample["ulp"] for sample in samples),
                    "static_median_ulp": statistics.median(sample["ulp"] for sample in samples),
                    "wiki_max_ulp": max(wiki_ulps),
                    "wiki_median_ulp": statistics.median(wiki_ulps),
                    "b_implied_min": min(sample["b_implied"] for sample in samples),
                    "b_implied_max": max(sample["b_implied"] for sample in samples),
                    "b_implied_max_abs_residual": max(
                        abs(sample["b_implied_residual"]) for sample in samples
                    ),
                    "trajectory_max_median_ulp": max(
                        sample["trajectory"]["median_ulp"] for sample in samples
                    ),
                }
            )

            low_jump = jump_trials(client, 0.35)
            high_jump = jump_trials(client, 1.50)
            emit({"kind": "jump_low", **low_jump})
            emit({"kind": "jump_high", **high_jump})
            assert abs(low_jump["chosen"]["final_mpd"] - 0.42) < 0.003, low_jump
            assert abs(high_jump["chosen"]["final_mpd"] - high_jump["baseline_final"]) < 0.003, (
                high_jump
            )

            sneak_results: list[dict[str, Any]] = []
            for mode in ("held", "air"):
                if mode == "held":
                    macro = [MacroTick(sneak=True) for _ in range(50)]
                else:
                    baseline_rows, _ = record_drop(
                        client,
                        x=X,
                        z=Z,
                        top=TOP,
                        drop=1.0,
                        ticks=55,
                        extra_height=5.0,
                        pre_roll_ticks=15,
                    )
                    baseline = find_landings(baseline_rows, TOP)
                    assert baseline, "sneak calibration did not land"
                    jump_at = baseline[0].index
                    macro = [MacroTick(sneak=(index == jump_at)) for index in range(50)]
                rows, _ = record_drop(
                    client,
                    x=X,
                    z=Z,
                    top=TOP,
                    drop=1.0,
                    ticks=70,
                    macro=macro,
                    macro_name=f"bouncy_r02_sneak_{mode}",
                    extra_height=5.0,
                    pre_roll_ticks=15,
                )
                landings = find_landings(rows, TOP)
                assert landings, f"sneak {mode} did not land"
                landing = landings[0]
                result = {
                    "kind": "sneak",
                    "mode": mode,
                    "final_mpd": landing.final_mpd,
                    "sneak_flag": bool(landing.row["sneak"]),
                    "bounced": landing.final_mpd > 0.01,
                }
                sneak_results.append(result)
                emit(result)
            assert all(not result["bounced"] for result in sneak_results), sneak_results
            assert all(result["sneak_flag"] for result in sneak_results), sneak_results
            check_interrupt(guard)
    emit({"kind": "done", "ok": True})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
