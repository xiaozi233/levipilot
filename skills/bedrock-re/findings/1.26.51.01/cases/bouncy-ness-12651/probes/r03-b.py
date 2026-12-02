"""Round 3 group B jump: same-tick jump vs bounce, per-tick phase table.

Round 2 compared a held-jump run against a baseline run and read only the final
``final_mpd``; the two runs had different landing rows.  This probe presses jump at
exactly T-1/T/T+1 (T = baseline landing row) and prints the landing +/-6 tick table
with feet_y, vy, on_ground, mpd_y, req, actual and input_jump.  It also installs
entry hooks on the jump body, the two movement-drag systems and the restitution
consumer so the same-tick system order is visible.
"""

from __future__ import annotations

import json
from typing import Any

from bouncy_common import (
    IMAGE_BASE,
    IdleInterruptGuard,
    MacroTick,
    check_interrupt,
    clear_bouncy_hooks,
    enter_lab,
    find_landings,
    mpd_y,
    open_harness,
    prepare_pad,
    record_drop,
    require_idle,
    settle,
    summarize_landing,
    ulp_distance,
)

TOP = -60.0
X = 400.5
Z = 400.5
JUMP_TICK_VA = 0x149610170
JUMP_SINGLE_VA = 0x1496169C0
DRAG_A_VA = 0x142DF22C0
DRAG_B_VA = 0x142DF3C60
RESTITUTION_TICK_VA = 0x149042800
RESTITUTION_SINGLE_VA = 0x149042AF0


def emit(row: dict[str, Any]) -> None:
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))


def install_order_hooks(client: Any) -> dict[int, str]:
    base = int(client.diag()["module_base"])
    tags = {
        JUMP_TICK_VA: "bouncy_jump_tick",
        JUMP_SINGLE_VA: "bouncy_jump_single",
        DRAG_A_VA: "bouncy_drag_a",
        DRAG_B_VA: "bouncy_drag_b",
        RESTITUTION_TICK_VA: "bouncy_rest_tick",
        RESTITUTION_SINGLE_VA: "bouncy_rest_single",
    }
    installed: dict[int, str] = {}
    for va, tag in tags.items():
        hook = client.hook_install(
            va=base + va - IMAGE_BASE,
            tag=tag,
        )
        installed[int(hook["id"])] = tag
    return installed


def drain_order_hooks(client: Any, since: int) -> tuple[list[dict[str, Any]], int]:
    reply = client.hook_drain(since=since, limit=200000)
    return list(reply.get("hits", [])), int(reply.get("next", since))


def row_table(rows: list[dict[str, Any]], landing: Any) -> list[dict[str, Any]]:
    table = []
    for index in range(max(0, landing.index - 6), min(len(rows), landing.index + 7)):
        row = rows[index]
        table.append(
            {
                "i": index,
                "tick": int(row["tick"]),
                "feet_y": round(float(row["feet_y"]), 6),
                "vy": round(float(row["vy"]), 6),
                "on_ground": bool(row["on_ground"]),
                "mpd_y": None if mpd_y(row) is None else mpd_y(row),
                "req": landing.req if index == landing.index else None,
                "actual": landing.actual if index == landing.index else None,
                "input_jump": bool(row["input"]["jump"]),
                "jump_edge": bool(row.get("jump_edge", False)),
            }
        )
    return table


def baseline(client: Any, drop: float) -> dict[str, Any]:
    settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
    rows, _ = record_drop(
        client, x=X, z=Z, top=TOP, drop=drop, ticks=60, extra_height=1.5, pre_roll_ticks=15
    )
    landings = find_landings(rows, TOP)
    assert landings, f"baseline drop {drop} did not land"
    landing = landings[0]
    summary = summarize_landing(landing, 1.0)
    result = {
        "kind": "baseline",
        "drop": drop,
        "landing_index": landing.index,
        "tick": int(landing.row["tick"]),
        "req": landing.req,
        "actual": landing.actual,
        "final_mpd": landing.final_mpd,
        "predicted": summary["predicted"],
        "ulp": summary["ulp"],
        "table": row_table(rows, landing),
    }
    emit({key: value for key, value in result.items() if key != "table"})
    return result


def jump_run(
    client: Any,
    drop: float,
    *,
    label: str,
    press: int | None,
    press_window: tuple[int, int] | None = None,
    hold: bool = False,
    order_hooks: dict[int, str] | None = None,
    since: int = 0,
) -> tuple[dict[str, Any], int]:
    if hold:
        macro = [MacroTick(jump=True) for _ in range(60)]
    elif press_window is not None:
        lo, hi = press_window
        macro = [MacroTick(jump=(lo <= index <= hi)) for index in range(60)]
    elif press is not None:
        macro = [MacroTick(jump=(index == press)) for index in range(60)]
    else:
        macro = None
    settle(client, on_ground=True, still=1e-3, min_feet_y=-64.0, timeout=8.0)
    rows, _ = record_drop(
        client,
        x=X,
        z=Z,
        top=TOP,
        drop=drop,
        ticks=60,
        extra_height=1.5,
        pre_roll_ticks=15,
        macro=macro,
        macro_name=f"bouncy_r03_{label}",
    )
    landings = find_landings(rows, TOP)
    assert landings, f"{label} did not land"
    landing = landings[0]
    summary = summarize_landing(landing, 1.0)
    order: list[dict[str, Any]] = []
    if order_hooks is not None:
        hits, since = drain_order_hooks(client, since)
        tick = int(landing.row["tick"])
        for hit in hits:
            if int(hit.get("tick", -1)) == tick:
                order.append({"seq": int(hit["seq"]), "tag": str(hit["tag"])})
        order.sort(key=lambda item: item["seq"])
    result = {
        "kind": "jump",
        "label": label,
        "drop": drop,
        "press": press,
        "hold": hold,
        "landing_index": landing.index,
        "tick": int(landing.row["tick"]),
        "req": landing.req,
        "actual": landing.actual,
        "final_mpd": landing.final_mpd,
        "predicted": summary["predicted"],
        "ulp": summary["ulp"],
        "landing_input_jump": bool(landing.row["input"]["jump"]),
        "table": row_table(rows, landing),
        "system_order_in_tick": order,
    }
    emit(
        {
            key: value
            for key, value in result.items()
            if key not in ("table", "system_order_in_tick")
        }
    )
    return result, since


def low_high(drop: float, value: float) -> str:
    return "low" if value < 0.42 else "high"


guard_global: IdleInterruptGuard


def main() -> int:
    global guard_global
    guard_global = IdleInterruptGuard()
    require_idle(guard_global)
    with open_harness() as client:
        state = client.state()
        assert state.get("in_world"), state
        with enter_lab(client, clear_box=((397, -64, 397), (404, -59, 404))):
            clear_bouncy_hooks(client)
            client.command("gamemode 1 @s")
            client.wait_ticks(3)
            prepare_pad(client)
            client.command("fill 397 -63 397 404 -61 404 stone")
            client.command("fill 400 -60 400 402 -60 402 air")
            client.command("setblock 400 -61 400 slime")
            client.wait_ticks(8)
            assert client.blocks([(400, -61, 400)])["blocks"][0]["name"] == "minecraft:slime"

            def at_landing(
                kind_name: str,
                drop_val: float,
                base_run: dict[str, Any],
                runs_map: dict[str, Any],
            ) -> dict[str, Any]:
                ref = runs_map.get("T-1") or runs_map["T"]
                for _attempt in range(5):
                    candidates = [run for run in runs_map.values() if run["landing_input_jump"]]
                    if candidates:
                        candidates.sort(key=lambda r: abs(float(r["req"]) - float(base_run["req"])))
                        return candidates[0]
                    jump_rows = [row["i"] for row in ref["table"] if row["input_jump"]]
                    if jump_rows and ref.get("press") is not None:
                        delta = int(ref["landing_index"]) - int(jump_rows[0])
                        new_press = max(0, int(ref["press"]) + delta)
                    else:
                        new_press = max(0, int(base_run["landing_index"]) - 1)
                    exact, _ = jump_run(
                        client,
                        drop_val,
                        label=f"{kind_name}_T_exact_{_attempt}",
                        press=new_press,
                    )
                    runs_map[f"T_exact_{_attempt}"] = exact
                    ref = exact
                    check_interrupt(guard_global)
                # Final deterministic fallback: hold Space across the expected landing window.
                t_base = int(base_run["landing_index"])
                held, _ = jump_run(
                    client,
                    drop_val,
                    label=f"{kind_name}_T_window",
                    press=None,
                    press_window=(max(0, t_base - 3), t_base + 1),
                )
                runs_map["T_window"] = held
                assert held["landing_input_jump"], runs_map
                return held

            report: dict[str, Any] = {}
            for drop in (0.22, 1.50):
                base = baseline(client, drop)
                kind = low_high(drop, base["final_mpd"])
                t = base["landing_index"]
                runs: dict[str, Any] = {}
                for label, press in (
                    ("T-2", max(0, t - 2)),
                    ("T-1", max(0, t - 1)),
                    ("T", t),
                    ("T+1", t + 1),
                ):
                    run, _ = jump_run(client, drop, label=f"{kind}_{label}", press=press)
                    runs[label] = run
                    check_interrupt(guard_global)
                chosen = at_landing(kind, drop, base, runs)
                # Hook-order trial covering the landing tick with the safe entry hooks installed.
                anchor_press = (
                    int(chosen["press"]) if chosen.get("press") is not None else max(0, int(t) - 1)
                )
                hooks = install_order_hooks(client)
                ordered: dict[str, Any] = {}
                try:
                    for attempt in range(2):
                        since = int(client.hook_list()["head"])
                        ordered, _ = jump_run(
                            client,
                            drop,
                            label=f"{kind}_T_hooks",
                            press=None,
                            press_window=(
                                max(0, anchor_press - 3),
                                anchor_press + 2 + attempt,
                            ),
                            order_hooks=hooks,
                            since=since,
                        )
                        if ordered["landing_input_jump"] and ordered["system_order_in_tick"]:
                            break
                finally:
                    for hook_id in hooks:
                        client.hook_rm(hook_id)
                assert ordered["landing_input_jump"], ordered
                assert ordered["system_order_in_tick"], ordered
                runs["T_hooks"] = ordered
                report[kind] = {"drop": drop, "baseline": base, "runs": runs, "chosen": chosen}
                check_interrupt(guard_global)

            low = report["low"]
            high = report["high"]

            low_landing = low["chosen"]
            high_landing = high["chosen"]
            low_base = low["baseline"]["final_mpd"]
            high_base = high["baseline"]["final_mpd"]
            assert low_base < 0.42 - 0.005, low_base
            assert low_landing["predicted"] < 0.42 - 0.005, low_landing
            assert high_base > 0.42 + 0.005, high_base
            assert high_landing["final_mpd"] > 0.42 + 0.005, high_landing
            assert abs(low_landing["final_mpd"] - 0.42) <= 1e-7, low_landing
            assert ulp_distance(low_landing["final_mpd"], 0.41999998688697815) <= 1, low_landing
            assert ulp_distance(high_landing["final_mpd"], high_landing["predicted"]) <= 4, (
                high_landing,
                high_base,
            )
            emit(
                {
                    "kind": "result",
                    "low_base": low_base,
                    "low_jump_label": low_landing["label"],
                    "low_jump_predicted": low_landing["predicted"],
                    "low_jump_final": low_landing["final_mpd"],
                    "low_jump_ulp_from_0_42": ulp_distance(
                        low_landing["final_mpd"], 0.41999998688697815
                    ),
                    "high_base": high_base,
                    "high_jump_label": high_landing["label"],
                    "high_jump_predicted": high_landing["predicted"],
                    "high_jump_final": high_landing["final_mpd"],
                    "high_jump_ulp_from_predicted": ulp_distance(
                        high_landing["final_mpd"], high_landing["predicted"]
                    ),
                    "high_jump_ulp_from_base": ulp_distance(high_landing["final_mpd"], high_base),
                    "low_T_table": low_landing["table"],
                    "high_T_table": high_landing["table"],
                    "order_low": low["runs"]["T_hooks"]["system_order_in_tick"],
                    "order_high": high["runs"]["T_hooks"]["system_order_in_tick"],
                }
            )
    emit({"kind": "done", "ok": True})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
