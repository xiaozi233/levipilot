"""Stage 1 on its own: ``InitializeTouchInjection`` + ``InjectTouchInput`` with **no** synthetic
pointer device must put the game into ``InputMode::Touch`` through ``0x140098990``.

    py -3.11 verify_legacy_touch.py                 # one live session through dev.py, then verify
    py -3.11 verify_legacy_touch.py --stage=live    # inside the session (env TLV_LEGACY_CHILD=1)
    py -3.11 verify_legacy_touch.py --stage=verify  # re-checks the saved raw data only

``verify_touch_live.py`` in this directory measured the touch model with a synthetic pointer device
and only recorded that ``InjectTouchInput`` returned success once such a device existed.  Here the
device is never created: one contact is injected with the legacy entry point alone, kept alive
with UPDATE frames every 40 ms and lifted.  Two VA hooks, installed once, record ``0x140098990``
(its arguments are three integers and it returns in ``eax``; the event record is captured) and the
look handler's slot 14 (only to learn the handler pointer the input-mode reader starts from).
Input lock stays off, no option is changed.  The contact spot is checked with ``WindowFromPoint``
first, so nothing outside the game window is touched.  Raw data goes to
``out/touch-legacy-verify-1.26.51.01.json``.
"""

from __future__ import annotations

import ctypes
import json
import os
import struct
import subprocess
import sys
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any

import verify_touch_live as vt

OUT = vt.ROOT / "out" / "touch-legacy-verify-1.26.51.01.json"
VA_POINTER_HANDLER = 0x140098990  # listener slot 15: WM_POINTERUPDATE/DOWN/UP -> Multitouch
WM_POINTER = {0x246: "DOWN", 0x245: "UPDATE", 0x247: "UP"}
HEARTBEATS = 8  # 8 x 40 ms of UPDATE frames: inside the ~0.1-0.2 s auto-lift, short of a hold
CHILD_MARK = "TLV_LEGACY_CHILD"


def _inject(x: int, y: int, flags: int) -> list[int]:
    contact = vt.POINTER_TOUCH_INFO()
    contact.pointerInfo.pointerType = vt.PT_TOUCH
    contact.pointerInfo.pointerId = 0
    contact.pointerInfo.pointerFlags = flags
    contact.pointerInfo.ptPixelLocation = wt.POINT(x, y)
    contact.touchMask = vt.MASK_ALL
    contact.rcContact = wt.RECT(x - 2, y - 2, x + 2, y + 2)
    contact.orientation = 90
    contact.pressure = 512
    ctypes.set_last_error(0)
    ret = vt.user32.InjectTouchInput(1, ctypes.byref(contact))
    return [ret, ctypes.get_last_error()]


def _pointer_hits(by_tag: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    rows = []
    for hit in by_tag.get("pointer") or []:
        raw = bytes.fromhex((hit.get("mem") or {}).get("hex") or "")
        if len(raw) < 0x28:
            rows.append({"msg": None})
            continue
        wparam, lparam = struct.unpack_from("<QQ", raw, 0x18)
        rows.append(
            {
                "msg": hex(struct.unpack_from("<I", raw, 0x10)[0]),
                "pointer_id": wparam & 0xFFFF,
                "lparam": hex(lparam),
            }
        )
    return rows


def _modes(rows: list[dict[str, int]] | None) -> list[int]:
    return sorted({int(r["mode"]) for r in rows or []})


def stage_live() -> dict[str, Any]:
    from driver.harness.client import ModClient

    vt.user32.WindowFromPoint.argtypes = [wt.POINT]
    vt.user32.WindowFromPoint.restype = wt.HWND
    mouse = vt.user32.SetWindowsHookExW(14, vt._ll_mouse, None, 0)
    key = vt.user32.SetWindowsHookExW(13, vt._ll_key, None, 0)
    row: dict[str, Any] = {}
    try:
        with ModClient() as client:
            client.wait_in_world(90.0)
            base = int(client.diag()["module_base"])
            row["module_base_rel"] = hex(base - vt.IMAGE_BASE)
            row["focus_cfg"] = {
                k: v for k, v in client.focus_cfg().items() if k not in ("req_id", "event")
            }
            client.input_lock(False)
            hwnd = vt.find_window(vt.game_pids())
            if not hwnd:
                raise RuntimeError("game window not found")
            vt.user32.SetForegroundWindow(hwnd)
            vt.pump(0.6)
            row["foreground_is_game"] = vt.user32.GetForegroundWindow() == hwnd
            live = vt.Live(client, base, hwnd, "legacy")
            live.install("pointer", VA_POINTER_HANDLER, mem_arg=2, mem_offset=0, mem_size=0x28)
            live.install("slot14", vt.VA_SLOT14)
            try:
                row["window"] = [live.width, live.height]
                vt.pump(0.3)
                live.mark()
                vt.pump(0.3)
                live.drain()
                row["mode_before"] = live.input_mode()
                x, y = live.screen(0.7, 0.5)
                row["spot"] = [x, y]
                row["spot_on_game"] = vt.user32.WindowFromPoint(wt.POINT(x, y)) == hwnd
                if not row["spot_on_game"]:
                    raise RuntimeError("the contact spot is not on the game window")
                ctypes.set_last_error(0)
                row["init"] = [
                    vt.user32.InitializeTouchInjection(10, vt.TOUCH_FEEDBACK_NONE),
                    ctypes.get_last_error(),
                ]
                calls: list[list[int]] = []
                live.mark()
                held = vt.FLAG_UPDATE | vt.FLAG_INRANGE | vt.FLAG_INCONTACT
                calls.append(_inject(x, y, vt.FLAG_DOWN | vt.FLAG_INRANGE | vt.FLAG_INCONTACT))
                for beat in range(HEARTBEATS):
                    vt.pump(0.04)
                    calls.append(_inject(x, y, held))
                    if beat == 4:
                        row["mode_held"] = live.input_mode()
                        row["slots_held"] = live.touch_slots()
                calls.append(_inject(x, y, vt.FLAG_UP))
                row["calls"] = calls
                vt.pump(0.4)
                row["mode_after"] = live.input_mode()
                row["slots_after"] = live.touch_slots()
                vt.pump(1.0)
                row["mode_idle_1s"] = live.input_mode()
                by_tag = live.drain()
                row["lost"] = live.lost
                row["pointer_hits"] = _pointer_hits(by_tag)
                row["slot14_hits"] = len(by_tag.get("slot14") or [])
                row["hardware_events"] = dict(vt.HARDWARE)
            finally:
                for hook in live.hooks.values():
                    client.hook_rm(int(hook["id"]))
    finally:
        vt.user32.UnhookWindowsHookEx(wt.HANDLE(mouse))
        vt.user32.UnhookWindowsHookEx(wt.HANDLE(key))
    return row


def run_session() -> int:
    exec_cmd = f'"{sys.executable}" "{Path(__file__).resolve()}" --stage=live'
    cmd = [
        sys.executable,
        str(vt.ROOT / "driver" / "dev.py"),
        "run",
        "--world",
        vt.WORLD,
        "--no-build",
        "--exec",
        exec_cmd,
        "--stop-after",
    ]
    print("[session legacy] dev.py run --exec ...", flush=True)
    done = subprocess.run(
        cmd, cwd=str(vt.ROOT), check=False, env=dict(os.environ, **{CHILD_MARK: "1"})
    )
    print(f"[session legacy] exit {done.returncode}", flush=True)
    if done.returncode != 0:
        # a hung game cannot save; it is this script's own instance, so drop it before finishing
        subprocess.run(
            [sys.executable, str(vt.ROOT / "driver" / "dev.py"), "stop", "--force-stop"],
            cwd=str(vt.ROOT),
            check=False,
            capture_output=True,
        )
    return done.returncode


def verify() -> int:
    row = json.loads(OUT.read_text(encoding="utf-8"))
    hits = row["pointer_hits"]
    msgs = [r["msg"] for r in hits]
    counts = {name: msgs.count(hex(number)) for number, name in WM_POINTER.items()}
    first = {m: msgs.index(m) if m in msgs else -1 for m in ("0x246", "0x245")}
    last_up = max((i for i, m in enumerate(msgs) if m == "0x247"), default=-1)
    # lParam of a WM_POINTER* message is the screen point (GET_X_LPARAM / GET_Y_LPARAM)
    spot_lparam = (row["spot"][1] << 16) | row["spot"][0]
    checks = {
        "init_ok": row["init"] == [1, 0],
        "all_calls_ok": all(c == [1, 0] for c in row["calls"]),
        "handler_saw_down_update_up": counts["DOWN"] >= 1
        and counts["UPDATE"] >= 1
        and counts["UP"] >= 1,
        "handler_order": 0 <= first["0x246"] < first["0x245"] < last_up,
        "one_system_pointer_id": len({r["pointer_id"] for r in hits}) == 1,
        "lparam_is_injected_spot": all(int(r["lparam"], 16) == spot_lparam for r in hits),
        "mode_mouse_before": _modes(row["mode_before"]) == [1],
        "mode_touch_while_held": _modes(row["mode_held"]) == [2],
        "slot0_contact_while_held": any(s["slot"] == 0 and s["contact"] for s in row["slots_held"]),
        "contact_released": not any(s["contact"] for s in row["slots_after"]),
        "foreground": bool(row["foreground_is_game"]),
        "no_lost_hits": row["lost"] == 0,
    }
    failed = [name for name, ok in checks.items() if not ok]
    summary = {
        "checks": checks,
        "failed": failed,
        "counts": counts,
        "system_pointer_id": sorted({r["pointer_id"] for r in hits}),
        "mode_before": _modes(row["mode_before"]),
        "mode_held": _modes(row["mode_held"]),
        "mode_after": _modes(row["mode_after"]),
        "mode_idle_1s": _modes(row["mode_idle_1s"]),
        "calls": len(row["calls"]),
        "handler_hits": len(msgs),
        "hardware_events": row["hardware_events"],  # recorded, not a gate: hardware has no touch
    }
    print("VERIFY " + json.dumps(summary, ensure_ascii=False), flush=True)
    return 1 if failed else 0


def main() -> int:
    args = sys.argv[1:]
    stage = vt._arg(args, "stage") or "run"
    child = os.environ.get(CHILD_MARK) == "1"
    if stage == "live":
        if not child:
            raise SystemExit(
                "--stage=live runs only inside a dev.py session started by this script"
            )
        row = stage_live()
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"live legacy: ok (mode held {_modes(row['mode_held'])})", flush=True)
        return 0
    if child:
        raise SystemExit("refusing to orchestrate from inside a session")
    if stage == "run":
        code = run_session()
        if code != 0:
            return code
    return verify()


if __name__ == "__main__":
    raise SystemExit(main())
