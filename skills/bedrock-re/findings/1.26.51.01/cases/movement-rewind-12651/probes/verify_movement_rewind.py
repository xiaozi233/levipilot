"""Server-authoritative movement correction and the client rewind (1.26.51.01) - live probe.

    py -3.11 verify_movement_rewind.py                 # idle gate, one game session, verify
    py -3.11 verify_movement_rewind.py --stage=live    # inside the session (env MR_PROBE_CHILD=1)
    py -3.11 verify_movement_rewind.py --stage=verify  # re-check the saved raw data only
    py -3.11 verify_movement_rewind.py --only=background --tag=<name>  # one background session only

Sessions in ``超平坦测试`` (``dev.py run``); each phase writes what it collected before the next
one starts, so an aborted session still leaves its data:

* a **background** session (``--background``, no focus stealing, world keeps ticking): the runtime
  ``PlayerMovementSettings`` (a context component of each entity registry: the server level's and the
  client level's), the ``ReplayStateComponent`` / policy / ``ActorHistory`` of the server player
  entity and of the client's local player, the packet tap while standing (144 and 161), a probe of
  whether injected movement works without the foreground, the controlled divergence trials
  described below (a ladder bracketing the three thresholds of the server player's own policy), and
  a run that shoves the client sideways while the movement key is held;
* a **focused** session, only when the background session could not move the player: the packet tap
  while walking and sprint-jumping.

The packet tap is the mod's ``packet_capture`` (send = ``LoopbackPacketSender::$sendToServer``,
recv = the ``Packet::sendTo*`` helpers and the loopback ``sendToClient``).  A trial moves one side of the pair by a controlled offset (its ``AABBShapeComponent`` and
``StateVectorComponent::mPos``/``mPosPrev``, nothing else) on both sides of the thresholds that
the server player's policy holds, and records, tick by tick, the client position, the server
position, the server's accept-teleport optional and divergence counter, together with every
packet 161 the server answers with (re-serialized through ``Packet::write``; 144 is
re-serialized too).  The ladder moves the *server* player, which keeps the client's packets
clean; the first session moved the *client*, which turned out to report ``2d`` for one tick
with a claimed velocity (two writes landing in different ticks).

The run occupies the machine: a background session is launched only after ``IDLE_REQUIRED_S``
seconds without keyboard/mouse input, a focused one only after ``LONG_IDLE_S`` seconds.  A focused
session stops writing and exits (code 3) the moment real input arrives or it loses the foreground; a
background session takes neither the foreground nor the real keyboard/mouse and only honors
``out/movement-rewind-STOP``.  Every session restores the player's position and game mode on exit.
``options.txt`` is never touched.

Raw data: ``out/movement-rewind-1.26.51.01.json`` (gitignored).
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import math
import os
import struct
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "driver").is_dir())
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from driver.harness.client import ModClient  # noqa: E402
from driver.harness.errors import ModProtocolError  # noqa: E402
from driver.harness.lab import LabSession, RecordSession, settle  # noqa: E402

WORLD = "超平坦测试"
OUT = ROOT / "out" / "movement-rewind-1.26.51.01.json"  # merged: one entry per session mode
STOP_FILE = ROOT / "out" / "movement-rewind-STOP"
MARK = ROOT / "out" / "movement-rewind-live-started"  # set once the live stage is running
CHILD_MARK = "MR_PROBE_CHILD"
MODE_MARK = "MR_PROBE_MODE"  # background (no focus) or focused (injected movement works)
TAG_MARK = "MR_PROBE_TAG"  # name of the entry the session is stored under
SHIFT_MARK = "MR_PROBE_SHIFT"  # which side of the pair the divergence ladder moves
IDLE_REQUIRED_S = 8.0  # a background session may launch only after this long without input
LONG_IDLE_S = 45.0  # a session that takes the foreground needs this long without input
MAX_IDLE_WAIT_S = 1800.0
MAX_LAUNCHES = 3
EXIT_INTERRUPTED = 3

# Static addresses (image base 0x140000000); runtime = module_base + (va - base).
IMAGE_BASE = 0x140000000
SETTINGS_TYPE_ID = (-1307381881) & 0xFFFFFFFF  # key of PlayerMovementSettingsComponent's entry
SETTINGS_INVALID_VA = 0x14E82C190  # PlayerMovementSettings::INVALID()

STATE_VECTOR = 0x1B5D5238
AABB_SHAPE = 0xBAC1B3CF
REPLAY_STATE = 0x9FC78512
SERVER_PLAYER_MOVEMENT = 0x70CA8F01

PKT_AUTH_INPUT = 144
PKT_CORRECT_MOVE = 161

SOLID = {"minecraft:grass_block", "minecraft:dirt", "minecraft:stone", "minecraft:bedrock"}
AIR = "minecraft:air"
LINE_HALF_WIDTH = 2  # the clear line spans x0 - 2 .. x0 + 25


# --------------------------------------------------------------------------- machine gate


class SessionInterrupted(RuntimeError):
    """The machine is needed elsewhere: real input, a lost foreground or the stop file."""


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_ulong)]


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_kernel32 = ctypes.WinDLL("kernel32")
_kernel32.GetTickCount.restype = wintypes.DWORD
ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def idle_seconds() -> float:
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not _user32.GetLastInputInfo(ctypes.byref(info)):
        return -1.0
    return ((_kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def game_pids() -> set[int]:
    from driver import dev

    return set(dev.game_pids(dev._default_version_dir() / "Minecraft.Windows.exe"))


def game_window(pids: set[int]) -> int:
    """The game's visible top-level window with a title (the foreground one if there is any)."""

    found: list[tuple[int, int]] = []
    foreground = int(_user32.GetForegroundWindow() or 0)

    @ENUMPROC
    def visit(hwnd: int, _lparam: int) -> bool:
        owner = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value in pids and _user32.IsWindowVisible(hwnd):
            found.append((1 if hwnd == foreground else 0, hwnd))
        return True

    _user32.EnumWindows(visit, 0)
    titled = [pair for pair in found if _user32.GetWindowTextLengthW(pair[1]) > 0] or found
    return max(titled)[1] if titled else 0


def wait_for_idle(limit: float, required: float = IDLE_REQUIRED_S) -> bool:
    started = time.monotonic()
    shown = -10.0
    while True:
        if STOP_FILE.exists():
            return False
        idle = idle_seconds()
        if idle >= required:
            return True
        if time.monotonic() - started > limit:
            return False
        if idle - shown >= 5.0:
            print(f"[gate] waiting for an idle machine (last input {idle:.1f} s ago)", flush=True)
            shown = idle
        time.sleep(0.4)


class Guard:
    """Aborts the live stage the moment the user needs the machine."""

    def __init__(self, client: ModClient) -> None:
        self.client = client
        self.mode = os.environ.get(MODE_MARK, "background")
        self.hwnd = 0

    def bind_window(self) -> str:
        try:
            pids = game_pids()
        except Exception as exc:  # the window check degrades to the idle check only
            return f"window lookup unavailable ({exc})"
        self.hwnd = game_window(pids) if pids else 0
        return f"game window {self.hwnd:#x} of {sorted(pids)}" if self.hwnd else "no game window"

    def check(self) -> None:
        """A focused session yields at once; a background one only honors the stop file.

        The background session takes neither the foreground nor the real keyboard/mouse (the mod
        locks hardware input while the harness is connected), so the user's input does not disturb
        it and it does not disturb the user's input.
        """

        if STOP_FILE.exists():
            raise SessionInterrupted("stop file")
        if self.mode != "focused":
            return
        idle = idle_seconds()
        if 0.0 <= idle < IDLE_REQUIRED_S:
            raise SessionInterrupted(f"real input {idle:.1f} s ago")
        if self.hwnd and _user32.GetForegroundWindow() != self.hwnd:
            raise SessionInterrupted("the game is no longer the foreground window")

    def wait(self, ticks: int) -> None:
        """Wait in short slices so an interruption is seen within a few ticks."""
        left = ticks
        while left > 0:
            self.check()
            step = min(5, left)
            self.client.wait_ticks(step)
            left -= step
        self.check()


# --------------------------------------------------------------------------- raw reads


def mem(client: ModClient, addr: int, length: int) -> bytes:
    reply = client.mem_read(addr, length)
    if reply.get("ok") is False:
        raise RuntimeError(f"mem_read {addr:#x}: {reply.get('reason')}")
    return bytes.fromhex(str(reply.get("hex") or ""))


def component_address(
    client: ModClient,
    component_id: int,
    *,
    context: int | None = None,
    runtime_id: int | None = None,
) -> int | None:
    """Address of a component in the client context or the server registry (None if absent)."""

    try:
        if context is not None:
            reply = client.ecs_context(context, component_id)
        else:
            reply = client.ecs_component(int(runtime_id or 0), component_id)
    except ModProtocolError:
        return None
    if reply.get("ok") is False:
        return None
    address = reply.get("address")
    return int(address) if address else None


def f32(raw: bytes, off: int) -> float:
    return struct.unpack_from("<f", raw, off)[0]


def u32(raw: bytes, off: int) -> int:
    return struct.unpack_from("<I", raw, off)[0]


def u64(raw: bytes, off: int) -> int:
    return struct.unpack_from("<Q", raw, off)[0]


def round3(values: tuple[float, ...] | list[float]) -> list[float]:
    return [round(float(v), 6) for v in values]


# --------------------------------------------------------------------------- decoders


def decode_settings(raw: bytes) -> dict[str, Any]:
    """``PlayerMovementSettings`` (64 B)."""
    threshold, acceptance, persuasion = struct.unpack_from("<3f", raw, 4)
    max_batched, max_credit = struct.unpack_from("<QQ", raw, 32)
    return {
        "hex": raw.hex(),
        "action_direction_threshold": f32(raw, 0),
        "replay_position_threshold": threshold,
        "replay_position_acceptance": acceptance,
        "replay_position_persuasion": persuasion,
        "replay_mode": raw[16],
        "replay_min_correction_delay": raw[17],
        "replay_max_correction_delay": raw[18],
        "replay_history_size": struct.unpack_from("<H", raw, 20)[0],
        "tick_policy": raw[24],
        "tick_max_batched": max_batched,
        "tick_max_credit": max_credit,
        "strict_movement": bool(raw[48]),
        "strict_dismount": bool(raw[49]),
        "strict_entity_interactions": bool(raw[50]),
        "server_auth_block_breaking": bool(raw[56]),
        "server_player_pick_range": f32(raw, 60),
    }


def decode_history(raw: bytes) -> dict[str, Any]:
    """``ActorHistory`` (96 B): window, ``std::deque<Snapshot>`` (proxy, map, mapsize, off, size)."""
    queued_begin, queued_end = struct.unpack_from("<QQ", raw, 64)
    return {
        "hex": raw.hex(),
        "history_window": u64(raw, 0),
        "deque_map_size": u64(raw, 24),
        "snapshots": u64(raw, 40),
        "oldest_frame": u64(raw, 48),
        "pending_corrections": u32(raw, 56),
        "queued_corrections": (queued_end - queued_begin) // 16,
        "has_next_input": bool(u64(raw, 88)),
    }


def decode_replay(raw: bytes) -> dict[str, Any]:
    """``ReplayStateComponent`` (32 B)."""
    return {
        "hex": raw.hex(),
        "force_correction": bool(raw[0]),
        "should_report_next_telemetry": bool(raw[1]),
        "telemetry_enabled": bool(raw[2]),
        "divergence_counter": raw[3],
        "history": u64(raw, 8),
        "policy": u64(raw, 16),
        "current_tick": u64(raw, 24),
    }


def decode_server_policy(raw: bytes) -> dict[str, Any]:
    """``ServerCorrectionPolicy`` (56 B): vft, mLastCorrection, optional, ReplayStateConfig."""
    return {
        "hex": raw.hex(),
        "last_correction": u64(raw, 8),
        "last_external_correction": u64(raw, 16) if raw[24] else None,
        "position_threshold": f32(raw, 32),
        "position_acceptance": f32(raw, 36),
        "position_persuasion": f32(raw, 40),
        "mode": raw[44],
        "min_correction_delay": raw[45],
        "max_correction_delay": raw[46],
        "history_size": struct.unpack_from("<H", raw, 48)[0],
    }


def decode_client_policy(raw: bytes) -> dict[str, Any]:
    """``ClientReplayStatePolicy`` (40 B): vft, optional<DimensionType>, ReplayStateConfig."""
    return {
        "hex": raw.hex(),
        "last_dimension": struct.unpack_from("<i", raw, 8)[0] if raw[12] else None,
        "position_threshold": f32(raw, 16),
        "position_acceptance": f32(raw, 20),
        "position_persuasion": f32(raw, 24),
        "mode": raw[28],
        "min_correction_delay": raw[29],
        "max_correction_delay": raw[30],
        "history_size": struct.unpack_from("<H", raw, 32)[0],
    }


def decode_server_movement(raw: bytes) -> dict[str, Any]:
    """``ServerPlayerMovementComponent`` (72 B)."""
    return {
        "hex": raw.hex(),
        "movement_authority_bits": u32(raw, 0),
        "inventory_authority": bool(raw[4]),
        "accept_client_pos_if_within_distance_sq": f32(raw, 8) if raw[12] else None,
        "player_tick_credits": u64(raw, 16),
        "policy": u64(raw, 24),
        "queued_updates": u64(raw, 64),
    }


def find_float_triple(raw: bytes, target: list[float] | None) -> int | None:
    """Offset of the little-endian float triple equal to ``target`` (within 1e-3 per axis)."""
    if target is None:
        return None
    for offset in range(0, len(raw) - 11):
        values = struct.unpack_from("<3f", raw, offset)
        if all(abs(value - want) <= 1e-3 for value, want in zip(values, target, strict=True)):
            return offset
    return None


def decode_correction_packet(raw: bytes, *, tick_hint: int | None = None) -> dict[str, Any]:
    """Packet 161 as ``Packet::write`` re-serialized it.

    Field order is the legacy branch of ``CorrectPlayerMovePredictionPacket::
    writeWithSerializationMode`` (``0x143901AE0``): mPredictionType (u8), mPos (3 f32), mPosDelta
    (3 f32), mVehicleRotation (2 f32), "has angular velocity" (u8, then the f32), mOnGround (u8),
    mTick (unsigned varint64).
    """

    out: dict[str, Any] = {"size": len(raw), "hex": raw.hex()}
    if len(raw) < 34:
        out["error"] = "short"
        return out
    out["prediction_type"] = raw[0]
    out["pos"] = round3(struct.unpack_from("<3f", raw, 1))
    out["pos_delta"] = round3(struct.unpack_from("<3f", raw, 13))
    out["vehicle_rotation"] = round3(struct.unpack_from("<2f", raw, 25))
    has_angular = raw[33]
    cursor = 34
    if has_angular:
        out["vehicle_angular_velocity"] = f32(raw, cursor)
        cursor += 4
    out["on_ground"] = bool(raw[cursor])
    cursor += 1
    tick = 0
    shift = 0
    while cursor < len(raw) and shift < 64:
        byte = raw[cursor]
        cursor += 1
        tick |= (byte & 0x7F) << shift
        if not byte & 0x80:
            break
        shift += 7
    out["tick"] = tick
    out["tick_minus_hint"] = None if tick_hint is None else tick - tick_hint
    out["trailing_hex"] = raw[cursor:].hex()
    return out


def decode_auth_input_packet(raw: bytes, *, position: list[float] | None) -> dict[str, Any]:
    """Packet 144: the floats as written (rotation pair, then the reported position), plus where
    an expected position occurs.  The static write order of 144 was not read; the layout is taken
    from the bytes themselves."""

    out: dict[str, Any] = {"size": len(raw), "hex": raw.hex()[:104]}
    if len(raw) >= 20:
        out["floats"] = [round(v, 5) for v in struct.unpack_from("<5f", raw, 0)]
    offset = find_float_triple(raw, position)
    out["reported_position_offset"] = offset
    return out


# --------------------------------------------------------------------------- live


def read_settings(client: ModClient, base: int, registry: int, scope: str) -> dict[str, Any]:
    """``PlayerMovementSettings`` as one registry's context holds it.

    The component is an entt context component of the registry: a dense map whose sparse table
    and dense entries are two pointer pairs inside the registry object (expected at +48/+56 and
    +80/+88).  Each 48-byte entry is ``{next, key, data*, copy, erase, type, state}``, keyed by
    ``SETTINGS_TYPE_ID``.  The map's offset is located by validity rather than assumed and then
    recorded in ``map_offset``.
    """

    slide = base - IMAGE_BASE
    out: dict[str, Any] = {
        "scope": scope,
        "registry": hex(registry),
        "module_base": hex(base),
        "invalid_static": None,
        "component": None,
        "map_offset": None,
    }
    try:
        out["invalid_static"] = decode_settings(mem(client, SETTINGS_INVALID_VA + slide, 64))
    except Exception as exc:  # reported, the probe goes on
        out["invalid_static"] = {"error": repr(exc)}
    for offset in range(0, 0x100, 8):
        try:
            raw = mem(client, registry + offset, 48)
        except Exception:
            continue
        table, table_end = u64(raw, 0), u64(raw, 8)
        entries, entries_end = u64(raw, 32), u64(raw, 40)
        slots = table_end - table
        if not table or slots % 8 or not 0 < slots <= 0x8000:
            continue
        span = entries_end - entries
        if span % 48 or not 0 < span <= 48 * 512:
            continue
        for index in range(span // 48):
            try:
                entry = mem(client, entries + 48 * index, 48)
            except Exception:
                break
            key, data = u32(entry, 8), u64(entry, 16)  # no struct padding in the entry
            if key == SETTINGS_TYPE_ID and data and u32(entry, 40) == SETTINGS_TYPE_ID:
                out["map_offset"] = offset
                out["table_slots"] = slots // 8
                out["entries"] = span // 48
                found: dict[str, Any] = {
                    "entry_index": index,
                    "entry_state": entry[44],
                    "entry_hex": entry.hex(),
                    "data_address": hex(data),
                }
                try:
                    found.update(decode_settings(mem(client, data, 64)))
                except Exception as exc:  # the entry matched but its data pointer is not readable
                    found["error"] = repr(exc)
                out["component"] = found
                return out
    return out


def read_replay_state(
    client: ModClient, *, context: int | None = None, runtime_id: int | None = None
) -> dict[str, Any]:
    """ReplayStateComponent plus what it points at (policy, history); empty when absent."""

    out: dict[str, Any] = {}
    replay_addr = component_address(client, REPLAY_STATE, context=context, runtime_id=runtime_id)
    if replay_addr is not None:
        replay = decode_replay(mem(client, replay_addr, 32))
        out["replay"] = replay
        if replay["history"]:
            out["history"] = decode_history(mem(client, replay["history"], 96))
        if replay["policy"]:
            policy = mem(client, replay["policy"], 56)
            out["policy_server_layout"] = decode_server_policy(policy)
            out["policy_client_layout"] = decode_client_policy(policy[:40])
    if runtime_id is not None:
        movement_addr = component_address(client, SERVER_PLAYER_MOVEMENT, runtime_id=runtime_id)
        if movement_addr is not None:
            out["server_movement"] = decode_server_movement(mem(client, movement_addr, 72))
    return out


def block_map(
    client: ModClient, positions: list[tuple[int, int, int]]
) -> dict[tuple[int, int, int], str]:
    rows = client.blocks([list(p) for p in positions]).get("blocks", [])
    return {(int(r["x"]), int(r["y"]), int(r["z"])): str(r.get("name", "")) for r in rows}


def find_clear_line(
    client: ModClient, guard: Guard, feet: tuple[float, float, float]
) -> dict[str, Any]:
    """A 28-block line along +x whose feet/head are air and whose ground is solid."""

    base_y = math.floor(feet[1] + 0.001)
    x0 = math.floor(feet[0])
    xs = list(range(x0 - LINE_HALF_WIDTH, x0 + 26))
    tried: list[dict[str, Any]] = []
    for dz in (0, 8, -8, 16, -16, 24, -24):
        z = math.floor(feet[2]) + dz
        client.teleport(x0 + 0.5, float(base_y), z + 0.5, yaw=0.0, pitch=0.0)
        guard.wait(8)
        names = block_map(
            client,
            [(x, base_y, z) for x in xs]
            + [(x, base_y + 1, z) for x in xs]
            + [(x, base_y - 1, z) for x in xs],
        )
        air_ok = all(names.get((x, y, z)) == AIR for x in xs for y in (base_y, base_y + 1))
        ground_ok = all(names.get((x, base_y - 1, z)) in SOLID for x in xs)
        state = client.state()
        tried.append(
            {
                "z": z,
                "air_ok": air_ok,
                "ground_ok": ground_ok,
                "ground_names": sorted({names.get((x, base_y - 1, z), "?") for x in xs}),
                "feet_y": state.get("feet_y"),
            }
        )
        if air_ok and ground_ok:
            return {
                "x0": x0,
                "y": float(base_y),
                "z": z,
                "tried": tried,
                "feet_y_after_teleport": state.get("feet_y"),
                "on_ground": state.get("on_ground"),
            }
    raise RuntimeError(f"no clear 28-block line near {feet}: {tried}")


def summarize_hits(hits: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    ticks: dict[str, list[int]] = {}
    threads: dict[str, set[int]] = {}
    for hit in hits:
        key = f"{hit.get('id')}:{hit.get('dir')}"
        counts[key] = counts.get(key, 0) + 1
        ticks.setdefault(key, []).append(int(hit.get("tick", -1)))
        threads.setdefault(key, set()).add(int(hit.get("tid", 0)))
    return {
        "counts": counts,
        "lost": None,
        "tick_span": {key: [min(v), max(v)] for key, v in ticks.items()},
        "threads": {key: sorted(v) for key, v in threads.items()},
        "correction_rows": [hit for hit in hits if int(hit.get("id", 0)) == PKT_CORRECT_MOVE],
    }


def drain_packets(client: ModClient, cursor: int) -> tuple[dict[str, Any], int]:
    reply = client.packet_drain(cursor, 4096)
    summary = summarize_hits(reply.get("hits", []))
    summary["lost"] = reply.get("lost")
    summary["head"] = reply.get("head")
    return summary, int(reply.get("next", cursor))


def drain_bytes(
    client: ModClient, cursor: int, *, tick_hint: int | None, position: list[float] | None
) -> tuple[list[dict[str, Any]], int]:
    reply = client.packet_bytes(cursor, 512)
    out: list[dict[str, Any]] = []
    for row in reply.get("hits", []):
        packet_id = int(row.get("id", 0))
        if packet_id not in (PKT_CORRECT_MOVE, PKT_AUTH_INPUT):
            continue
        raw = bytes.fromhex(str(row.get("hex") or ""))
        decoded = (
            decode_correction_packet(raw, tick_hint=tick_hint)
            if packet_id == PKT_CORRECT_MOVE
            else decode_auth_input_packet(raw, position=position)
        )
        out.append(
            {
                "seq": row.get("seq"),
                "dir": row.get("dir"),
                "serialized": row.get("serialized"),
                **decoded,
            }
        )
    return out, int(reply.get("next", cursor))


def watch_specs(
    *,
    server_state_vector: int | None,
    server_movement: int | None = None,
    server_replay: int | None = None,
) -> list[dict[str, Any]]:
    """Server position, the accept-teleport optional and the replay flags, read on the tick thread."""

    specs: list[dict[str, Any]] = []
    if server_state_vector:
        specs.append({"addr": server_state_vector, "size": 8, "name": "srv_xy", "fmt": "u64"})
        specs.append({"addr": server_state_vector + 8, "size": 8, "name": "srv_yz", "fmt": "u64"})
    if server_movement:
        specs.append({"addr": server_movement + 8, "size": 8, "name": "spm_accept", "fmt": "u64"})
    if server_replay:
        specs.append({"addr": server_replay, "size": 4, "name": "replay_flags", "fmt": "u32"})
    return specs[:4]


def pair(value: int) -> tuple[float, float]:
    return struct.unpack("<ff", struct.pack("<Q", value))


def trajectory(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per tick: the client (record ring) and the watched server state."""

    out = []
    for row in rows:
        item: dict[str, Any] = {
            "tick": int(row["tick"]),
            "cli": round3([row["x"], row["y"], row["z"]]),
            "cli_vx": round(float(row["vx"]), 5),
            "cli_vy": round(float(row["vy"]), 5),
            "input": {k: bool(v) for k, v in dict(row.get("input", {})).items()},
            "on_ground": bool(row.get("on_ground")),
        }
        if isinstance(row.get("srv_xy"), int) and isinstance(row.get("srv_yz"), int):
            xy, yz = pair(row["srv_xy"]), pair(row["srv_yz"])
            item["srv"] = round3([xy[0], xy[1], yz[0]])  # +8..+16 = (mPos.z, mPosPrev.x)
        accept = row.get("spm_accept")
        if isinstance(accept, int):
            raw = struct.pack("<Q", accept)
            item["accept_engaged"] = bool(raw[4])
            item["accept_client_pos_sq"] = f32(raw, 0) if raw[4] else None
        flags = row.get("replay_flags")
        if isinstance(flags, int):
            item["replay_force"] = bool(flags & 0xFF)
            item["replay_counter"] = (flags >> 24) & 0xFF
        out.append(item)
    return out


def gap(row: dict[str, Any]) -> float | None:
    return math.dist(row["cli"], row["srv"]) if "srv" in row else None


def max_gap(track: list[dict[str, Any]]) -> float | None:
    gaps = [value for value in (gap(row) for row in track) if value is not None]
    return round(max(gaps), 5) if gaps else None


def shift_client(
    client: ModClient, aabb: int, state_vector: int, delta: tuple[float, float, float]
) -> None:
    """Move the client's player by ``delta``: the collision box first, then mPos/mPosPrev.

    Each write is one client-thread task, so both land within a tick; the box goes first because
    the client's finalize step rewrites the position from the box every tick.
    """

    for address in (aabb, state_vector):
        raw = bytearray(mem(client, address, 24))
        for base in (0, 12):
            for axis in range(3):
                struct.pack_into(
                    "<f",
                    raw,
                    base + 4 * axis,
                    struct.unpack_from("<f", raw, base + 4 * axis)[0] + delta[axis],
                )
        client.mem_write(address, bytes(raw))


def component_set(client: ModClient, state: dict[str, Any]) -> dict[str, int | None]:
    """The component addresses the trials read or write, for one player snapshot."""

    runtime_id = int(state["runtime_id"])
    context = int(state["context"])
    return {
        "client_state_vector": component_address(client, STATE_VECTOR, context=context),
        "client_aabb": component_address(client, AABB_SHAPE, context=context),
        "client_replay": component_address(client, REPLAY_STATE, context=context),
        "server_state_vector": component_address(client, STATE_VECTOR, runtime_id=runtime_id),
        "server_replay": component_address(client, REPLAY_STATE, runtime_id=runtime_id),
        "server_movement": component_address(client, SERVER_PLAYER_MOVEMENT, runtime_id=runtime_id),
    }


def server_position(client: ModClient, address: int) -> list[float]:
    return round3(struct.unpack("<3f", mem(client, address, 12)))


def sides(client: ModClient, runtime_id: int, context: int) -> dict[str, Any]:
    return {
        "server_side": read_replay_state(client, runtime_id=runtime_id),
        "client_side": read_replay_state(client, context=context),
    }


def divergence_trial(
    client: ModClient,
    guard: Guard,
    *,
    label: str,
    anchor: tuple[float, float, float],
    distance: float,
    cursor: int,
    byte_cursor: int,
    side: str = "server",
    ticks: int = 40,
) -> tuple[dict[str, Any], int, int]:
    """Stand at ``anchor`` and move one side of the pair ``distance`` along +x.

    ``side="server"`` moves the server player (its collision box and ``StateVector``) and leaves
    the client untouched, so every packet still reports the true client position with no claimed
    velocity.  ``shouldCorrectMovement`` only looks at the difference of the two positions, so
    this measures the same thresholds without the artefact of a client-side shift (two writes
    that can land in different ticks: the client then reports ``2d`` for one tick with a
    velocity of ``+d``, and the server answers that differently).  ``side="client"`` moves the
    client, as the first session did.
    """

    client.teleport(*anchor, yaw=0.0, pitch=0.0)
    guard.wait(6)
    settled = settle(client, on_ground=True, input_sprint=False)
    if not settled["ok"]:
        raise RuntimeError(f"{label}: could not settle at the anchor: {settled['state']}")
    state = client.state()
    runtime_id = int(state["runtime_id"])
    context = int(state["context"])
    addresses = component_set(client, state)
    if side == "server":
        state_vector = addresses["server_state_vector"]
        aabb = component_address(client, AABB_SHAPE, runtime_id=runtime_id)
    else:
        state_vector = addresses["client_state_vector"]
        aabb = addresses["client_aabb"]
    if not (state_vector and aabb and addresses["server_state_vector"]):
        raise RuntimeError(f"{label}: state vector / collision box not found")
    server_pos = int(addresses["server_state_vector"])
    before = {
        "client": [state.get("x"), state.get("y"), state.get("z")],
        "server": server_position(client, server_pos),
        **sides(client, runtime_id, context),
    }
    specs = watch_specs(
        server_state_vector=server_pos,
        server_movement=addresses["server_movement"],
        server_replay=addresses["server_replay"],
    )
    start_tick = int(state["tick"])
    with RecordSession(client, period=1, watch=specs) as rec:
        shift_client(client, int(aabb), int(state_vector), (distance, 0.0, 0.0))
        guard.wait(ticks)
    packets, cursor = drain_packets(client, cursor)
    decoded, byte_cursor = drain_bytes(client, byte_cursor, tick_hint=start_tick, position=None)
    end_state = client.state()
    after = {
        "client": [end_state.get("x"), end_state.get("y"), end_state.get("z")],
        "server": server_position(client, server_pos),
        **sides(client, runtime_id, context),
    }
    track = trajectory(rec.rows)
    anchor_x = float(anchor[0])
    corrections = [row for row in decoded if "pos_delta" in row]
    result: dict[str, Any] = {
        "label": label,
        "side": side,
        "distance": distance,
        "start_tick": start_tick,
        "before": before,
        "after": after,
        "packets": packets,
        "correction_packets": corrections,
        "corrections_sent": int(packets.get("counts", {}).get("161:recv", 0)),
        "auth_input_bytes": [row for row in decoded if "floats" in row][:4],
        "client_final_offset": round(float(after["client"][0]) - anchor_x, 5),
        "server_final_offset": round(float(after["server"][0]) - anchor_x, 5),
        "max_client_server_gap": max_gap(track),
        "final_gap": gap(track[-1]) if track else None,
        "track": track,
    }
    moved = (lambda row: row["srv"][0]) if side == "server" else (lambda row: row["cli"][0])
    other = (lambda row: row["cli"][0]) if side == "server" else (lambda row: row["srv"][0])
    first = next(
        (
            index
            for index, row in enumerate(track)
            if "srv" in row and abs(moved(row) - anchor_x) > 0.002
        ),
        None,
    )
    if first is not None:
        off_tick = track[first]["tick"]
        result["first_off_tick"] = off_tick
        result["first_off_delay_ticks"] = off_tick - start_tick
        result["moved_side_steps"] = [
            round(moved(track[i]) - moved(track[i - 1]), 5)
            for i in range(first + 1, min(first + 16, len(track)))
            if "srv" in track[i] and "srv" in track[i - 1]
        ]
        reply = next(
            (row for row in track if row["tick"] > off_tick and abs(other(row) - anchor_x) > 0.002),
            None,
        )
        if reply:
            result["reply_tick"] = reply["tick"]
            result["reply_delay_ticks"] = reply["tick"] - off_tick
        result["counter_series"] = [
            row.get("replay_counter")
            for row in track[first : first + 16]
            if "replay_counter" in row
        ]
        result["accept_engaged_rows"] = sum(1 for row in track[first:] if row.get("accept_engaged"))
    if corrections:
        packet = corrections[0]
        result["packet"] = {
            k: packet.get(k) for k in ("pos", "pos_delta", "tick", "on_ground", "prediction_type")
        }
        if first is not None:
            result["packet_tick_minus_first_off"] = packet["tick"] - track[first]["tick"]
            recv = (packets.get("tick_span") or {}).get("161:recv")
            result["recv_tick_minus_first_off"] = recv[0] - track[first]["tick"] if recv else None
    return result, cursor, byte_cursor


def trial_offsets(policy: dict[str, Any]) -> list[tuple[str, float]]:
    """Offsets on both sides of the three thresholds of the server policy, then fixed marks.

    ``mPositionAcceptance`` and ``mPositionThreshold`` are compared with the squared distance, so
    their square roots are the distances to bracket; ``mPositionPersuasion`` is a per-tick step and
    ``mMaxCorrectionDelay`` bounds how many persuasion ticks can accumulate before a forced
    correction, so ``persuasion * max_delay`` is the largest offset that can be followed silently.
    """

    candidates: list[tuple[str, float]] = []
    acceptance = float(policy.get("position_acceptance") or 0.0)
    threshold = float(policy.get("position_threshold") or 0.0)
    persuasion = float(policy.get("position_persuasion") or 0.0)
    max_delay = int(policy.get("max_correction_delay") or 0)
    if acceptance > 0.0:
        root = math.sqrt(acceptance)
        candidates += [("acc*0.8", root * 0.8), ("acc*1.2", root * 1.2)]
    if persuasion > 0.0 and max_delay:
        reach = persuasion * max_delay
        candidates += [
            ("per*4", persuasion * 4),
            ("per*max*0.98", reach * 0.98),
            ("per*max*1.02", reach * 1.02),
        ]
    if threshold > 0.0:
        root = math.sqrt(threshold)
        candidates += [
            ("thr*0.98", root * 0.98),
            ("thr*0.995", root * 0.995),
            ("thr*1.005", root * 1.005),
            ("thr*1.02", root * 1.02),
        ]
    fixed = [
        ("0.30", 0.3),
        ("1.00", 1.0),
        ("3.95", 3.95),
        ("4.05", 4.05),
        ("15.95", 15.95),
        ("16.05", 16.05),
    ]
    if not candidates:
        candidates = [("0.05", 0.05), ("0.30", 0.3), ("0.60", 0.6), ("2.00", 2.0)]
    candidates += fixed
    chosen: list[tuple[str, float]] = []
    for name, value in candidates:
        if value <= 0.0 or value > 16.5:
            continue
        if all(abs(value - other) > 0.0005 for _n, other in chosen):
            chosen.append((name, round(value, 4)))
    chosen.sort(key=lambda item: item[1])
    return chosen


def attempt(results: dict[str, Any], name: str, read: Callable[[], Any]) -> Any:
    """Store what ``read`` returns; a failing read is recorded and the session goes on."""

    try:
        value = read()
    except SessionInterrupted:
        raise
    except Exception as exc:
        results[name] = {"error": repr(exc)}
        print(f"[read {name}] {exc!r}", flush=True)
        return None
    results[name] = value
    return value


def movement_phases(
    client: ModClient,
    guard: Guard,
    results: dict[str, Any],
    *,
    anchor: tuple[float, float, float],
    cursor: int,
) -> int:
    """Walking and sprint-jumping along the clear line (+x is yaw -90 on this version).

    Without the foreground the game may tick but ignore injected movement; the background
    session measures that first and only records the two runs when the player really moves.
    """

    state = client.state()
    runtime_id = int(state["runtime_id"])
    specs = watch_specs(
        server_state_vector=component_address(client, STATE_VECTOR, runtime_id=runtime_id),
        server_movement=component_address(client, SERVER_PLAYER_MOVEMENT, runtime_id=runtime_id),
        server_replay=component_address(client, REPLAY_STATE, runtime_id=runtime_id),
    )

    def run(inputs: dict[str, Any], ticks: int) -> tuple[dict[str, Any], int]:
        client.teleport(anchor[0] - 1.5, anchor[1], anchor[2], yaw=-90.0, pitch=0.0)
        guard.wait(6)
        settled = settle(client, on_ground=True, input_sprint=False)
        with RecordSession(client, period=1, watch=specs) as rec:
            client.set_input(**inputs, ticks=ticks)
            guard.wait(ticks + 4)
            client.set_input()
            guard.wait(6)
        track = trajectory(rec.rows)
        return (
            {"settled": settled["ok"], "max_client_server_gap": max_gap(track), "track": track},
            track,
        )

    if guard.mode != "focused":
        _probe, track = run({"forward": 1.0}, 10)
        origin = track[0]["cli"] if track else None
        moved = max(
            (
                abs(row["cli"][0] - origin[0]) + abs(row["cli"][2] - origin[2])
                for row in track
                if origin
            ),
            default=0.0,
        )
        packets, cursor = drain_packets(client, cursor)
        results["movement_probe"] = {"moved": moved > 0.05, "max_displacement": moved, **packets}
        if moved <= 0.05:
            return cursor
    for name, inputs in (
        ("walk", {"forward": 1.0}),
        ("sprint_jump", {"forward": 1.0, "sprint": True, "jump": True}),
    ):
        row, _track = run(inputs, 20)
        packets, cursor = drain_packets(client, cursor)
        results[name] = {**row, **packets}
    return cursor


def walk_shift_trial(
    client: ModClient,
    guard: Guard,
    *,
    anchor: tuple[float, float, float],
    cursor: int,
    byte_cursor: int,
    side: float = 1.5,
    lead: int = 8,
    ticks: int = 40,
) -> tuple[dict[str, Any], int, int]:
    """Walk along +x; ``lead`` ticks in, shove the client sideways (z) by ``side`` blocks.

    Shows what a correction does to a player that keeps holding the movement key: the client
    is pulled back onto the server's path and the held input keeps being applied afterwards.
    """

    client.teleport(anchor[0] - 1.5, anchor[1], anchor[2], yaw=-90.0, pitch=0.0)
    guard.wait(6)
    settled = settle(client, on_ground=True, input_sprint=False)
    state = client.state()
    addresses = component_set(client, state)
    if not (
        addresses["client_state_vector"]
        and addresses["client_aabb"]
        and addresses["server_state_vector"]
    ):
        raise RuntimeError("state vector / collision box not found")
    server_pos = int(addresses["server_state_vector"])
    specs = watch_specs(
        server_state_vector=server_pos,
        server_movement=addresses["server_movement"],
        server_replay=addresses["server_replay"],
    )
    start_tick = int(state["tick"])
    with RecordSession(client, period=1, watch=specs) as rec:
        client.set_input(forward=1.0, ticks=ticks + 10)
        guard.wait(lead)
        shift_client(
            client, addresses["client_aabb"], addresses["client_state_vector"], (0.0, 0.0, side)
        )
        guard.wait(ticks - lead)
        client.set_input()
        guard.wait(4)
    packets, cursor = drain_packets(client, cursor)
    decoded, byte_cursor = drain_bytes(client, byte_cursor, tick_hint=start_tick, position=None)
    track = trajectory(rec.rows)
    off = next((i for i, row in enumerate(track) if abs(row["cli"][2] - anchor[2]) > 0.05), None)
    result: dict[str, Any] = {
        "side": side,
        "lead": lead,
        "start_tick": start_tick,
        "settled": settled["ok"],
        **packets,
        "correction_packets": [row for row in decoded if "pos_delta" in row],
        "corrections_sent": int(packets.get("counts", {}).get("161:recv", 0)),
        "max_client_server_gap": max_gap(track),
        "track": track,
    }
    if off is not None:
        back = next(
            (
                row
                for row in track
                if row["tick"] > track[off]["tick"] and abs(row["cli"][2] - anchor[2]) < 0.02
            ),
            None,
        )
        held = [
            row["input"].get("w")
            for row in track[off:]
            if back is None or row["tick"] <= back["tick"]
        ]
        result["first_off_tick"] = track[off]["tick"]
        result["back_tick"] = back["tick"] if back else None
        result["back_delay_ticks"] = back["tick"] - track[off]["tick"] if back else None
        result["input_held_across_correction"] = all(held) if held else None
        result["client_z_after_shift"] = [row["cli"][2] for row in track[off : off + 6]]
        if back is not None:
            result["gap_at_back"] = gap(back)
            later = [
                g
                for g in (gap(row) for row in track if row["tick"] >= back["tick"])
                if g is not None
            ]
            result["max_gap_after_back"] = round(max(later), 5) if later else None
            result["end_gap"] = later[-1] if later else None
    return result, cursor, byte_cursor


def stage_live(client: ModClient) -> dict[str, Any]:
    """Everything that runs inside the world; partial data is kept when a step fails."""

    results: dict[str, Any] = {
        "label": "movement-rewind",
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    MARK.parent.mkdir(parents=True, exist_ok=True)
    MARK.write_text(str(os.getpid()), encoding="ascii")
    try:
        run_stages(client, results)
    except SessionInterrupted as exc:
        results["interrupted"] = repr(exc)
        print(f"live: interrupted ({exc}); keeping the data collected so far", flush=True)
    except Exception as exc:
        results["error"] = repr(exc)
        results["traceback"] = traceback.format_exc()
        print(f"live: failed ({exc!r}), keeping the data collected so far", flush=True)
    return results


def run_stages(client: ModClient, results: dict[str, Any]) -> None:
    guard = Guard(client)
    with LabSession(client):
        guard.wait(10)
        results["guard"] = guard.bind_window()
        state = client.state()
        if not state.get("in_world"):
            raise RuntimeError("not in a world")
        results["entry"] = {
            key: state.get(key)
            for key in (
                "tick",
                "x",
                "y",
                "z",
                "feet_x",
                "feet_y",
                "feet_z",
                "gamemode",
                "on_ground",
                "runtime_id",
                "context",
                "flying",
                "sprinting",
            )
        }
        if int(state.get("gamemode", 0)) != 0:
            client.command("gamemode survival @s")
            guard.wait(4)
        client.toggle_fly(False)
        base = attempt(results, "diag", lambda: int(str(client.diag().get("module_base", "0")), 0))
        runtime_id = int(state["runtime_id"])
        context = int(state["context"])
        # the settings are a context component of each registry (server and client level)
        results["settings"] = {}
        registries = (
            attempt(results, "registries", lambda: client.ecs_registries(scope="all")) or {}
        )
        for registry_info in registries.get("registries", []):
            if registry_info.get("scope") is None:
                continue
            scope = str(registry_info["scope"])
            pointer = int(registry_info.get("registry", 0) or 0)
            if pointer and base:
                attempt(
                    results["settings"],
                    scope,
                    lambda b=base, ptr=pointer, sc=scope: read_settings(client, b, ptr, sc),
                )
        attempt(results, "server", lambda: read_replay_state(client, runtime_id=runtime_id))
        attempt(results, "client", lambda: read_replay_state(client, context=context))
        results["packet_capture_start"] = client.packet_capture(
            True,
            ids=[PKT_AUTH_INPUT, PKT_CORRECT_MOVE],
            sample=1,
            serialize_ids=[PKT_CORRECT_MOVE],
            directions=["send", "recv"],
        )
        cursor = 0
        byte_cursor = 0
        try:
            feet = (float(state["feet_x"]), float(state["feet_y"]), float(state["feet_z"]))
            line = find_clear_line(client, guard, feet)
            results["line"] = line
            anchor = (line["x0"] + 0.5, line["y"], line["z"] + 0.5)

            # standing still: the client still reports every tick
            client.teleport(*anchor, yaw=0.0, pitch=0.0)
            guard.wait(8)
            results["standing_settled"] = settle(client, on_ground=True, input_sprint=False)["ok"]
            _, cursor = drain_packets(client, cursor)
            guard.wait(30)
            standing, cursor = drain_packets(client, cursor)
            results["standing"] = standing

            cursor = movement_phases(client, guard, results, anchor=anchor, cursor=cursor)

            # controlled divergence on both sides of the thresholds read at runtime
            results["packet_capture_trials"] = client.packet_capture(
                True,
                ids=[PKT_AUTH_INPUT, PKT_CORRECT_MOVE],
                sample=1,
                serialize_ids=[PKT_CORRECT_MOVE, PKT_AUTH_INPUT],
                directions=["send", "recv"],
                serialize_budget_us=0,  # explicit diagnostic: every 144/161 is re-serialized
            )
            cursor = 0
            byte_cursor = 0
            # the thresholds as the server player's own policy holds them; the registry context
            # component is only the fallback
            server_side = results.get("server") if isinstance(results.get("server"), dict) else {}
            policy = server_side.get("policy_server_layout") or next(
                (
                    row["component"]
                    for row in results["settings"].values()
                    if isinstance(row, dict)
                    and isinstance(row.get("component"), dict)
                    and "error" not in row["component"]
                ),
                {},
            )
            results["policy_used_for_offsets"] = policy
            results["shift_side"] = shift_side = os.environ.get(SHIFT_MARK, "server")
            chosen = trial_offsets(policy)
            results["trial_offsets"] = chosen
            trials: list[dict[str, Any]] = []
            results["trials"] = trials
            for name, value in chosen:
                try:
                    trial, cursor, byte_cursor = divergence_trial(
                        client,
                        guard,
                        label=name,
                        anchor=anchor,
                        distance=value,
                        cursor=cursor,
                        byte_cursor=byte_cursor,
                        side=shift_side,
                    )
                except SessionInterrupted:
                    raise
                except Exception as exc:  # one bad trial must not cost the others
                    trials.append({"label": name, "distance": value, "error": repr(exc)})
                    print(f"[trial {name}] failed: {exc!r}", flush=True)
                    continue
                trials.append(trial)
                print(
                    f"[trial {name}] d={value:.4f} 161_packets={len(trial['correction_packets'])} "
                    f"client_off={trial['client_final_offset']} "
                    f"server_off={trial['server_final_offset']} "
                    f"reply_delay={trial.get('reply_delay_ticks')} "
                    f"steps={trial.get('moved_side_steps', [])[:4]} "
                    f"counter={trial.get('counter_series', [])[:12]}",
                    flush=True,
                )
            try:
                shifted, cursor, byte_cursor = walk_shift_trial(
                    client, guard, anchor=anchor, cursor=cursor, byte_cursor=byte_cursor
                )
                results["walk_shift"] = shifted
                print(
                    f"[walk_shift] 161_packets={len(shifted['correction_packets'])} "
                    f"back_delay={shifted.get('back_delay_ticks')} "
                    f"input_held={shifted.get('input_held_across_correction')} "
                    f"end_gap={shifted.get('end_gap')}",
                    flush=True,
                )
            except SessionInterrupted:
                raise
            except Exception as exc:
                results["walk_shift"] = {"error": repr(exc)}
                print(f"[walk_shift] failed: {exc!r}", flush=True)
            client.teleport(*anchor, yaw=0.0, pitch=0.0)
            guard.wait(6)
            attempt(
                results, "final_server", lambda: read_replay_state(client, runtime_id=runtime_id)
            )
            attempt(results, "final_client", lambda: read_replay_state(client, context=context))
            stats = client.packet_stats()
            results["packet_stats"] = {
                key: stats.get(key)
                for key in sorted(stats)
                if "anchor" in key
                or key
                in (
                    "records",
                    "lost",
                    "recv_records",
                    "denied",
                    "serialize_samples",
                    "serialize_skipped",
                    "serialize_max_us",
                    "serialization",
                )
            }
        finally:
            with contextlib.suppress(Exception):
                client.set_input()
            with contextlib.suppress(Exception):
                client.packet_capture(False)


# --------------------------------------------------------------------------- orchestration


def load() -> dict[str, Any]:
    if OUT.exists():
        data = json.loads(OUT.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {}


def session_out(mode: str) -> Path:
    return OUT.with_name(f"{OUT.stem}.{mode}.json")


def save(data: dict[str, Any]) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def run_session(mode: str, tag: str) -> int:
    exec_cmd = f'"{sys.executable}" "{Path(__file__).resolve()}" --stage=live'
    cmd = [
        sys.executable,
        str(ROOT / "driver" / "dev.py"),
        "run",
        "--world",
        WORLD,
        "--no-build",
        "--allow",
        "allow_input_inject=1",
        "--allow",
        "allow_packet_capture=1",
        "--allow",
        "allow_write=1",
    ]
    if mode != "focused":
        cmd.append("--background")
    cmd += ["--exec", exec_cmd, "--stop-after"]
    print(f"[session {mode}] dev.py run {' '.join(cmd[5:])}", flush=True)
    env = dict(os.environ, **{CHILD_MARK: "1", MODE_MARK: mode, TAG_MARK: tag})
    done = subprocess.run(cmd, cwd=str(ROOT), check=False, env=env)
    print(f"[session {mode}] exit {done.returncode}", flush=True)
    return done.returncode


def main() -> int:
    args = sys.argv[1:]
    stage = args[0].split("=", 1)[1] if args and args[0].startswith("--stage=") else "run"
    child = os.environ.get(CHILD_MARK) == "1"
    if stage == "live":
        if not child:
            raise SystemExit(
                "--stage=live runs only inside a dev.py session started by this script"
            )
        target = session_out(os.environ.get(TAG_MARK) or os.environ.get(MODE_MARK, "background"))
        target.unlink(missing_ok=True)
        with ModClient() as client:  # the context manager connects to the pipe
            try:
                client.wait_in_world(timeout=120)
                data = stage_live(client)
            except SessionInterrupted as exc:
                print(f"live: interrupted ({exc})", flush=True)
                return EXIT_INTERRUPTED
        data["live_ok"] = not any(key in data for key in ("error", "interrupted", "traceback"))
        target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print(f"Saved: {target}", flush=True)
        return EXIT_INTERRUPTED if "interrupted" in data else 0
    if child:
        raise SystemExit("refusing to orchestrate from inside a session")
    if stage == "verify":
        return verify(load())
    print(
        f"[run] {WORLD!r}: a background session (about 3 minutes of game time) is launched only "
        f"after {IDLE_REQUIRED_S:g} s without keyboard/mouse input; a focused one (about 2 minutes) "
        f"only after {LONG_IDLE_S:g} s and only if the background session could not move the "
        f"player.  Any input or focus loss stops a focused session at once.  Create {STOP_FILE} "
        "to stop before the next launch.",
        flush=True,
    )
    only = next((a.split("=", 1)[1] for a in args if a.startswith("--only=")), "")
    tag = next((a.split("=", 1)[1] for a in args if a.startswith("--tag=")), None)
    modes = [("background", IDLE_REQUIRED_S)]
    if only != "background":
        modes.append(("focused", LONG_IDLE_S))
    data = load()
    for mode, required in modes:
        name = tag or mode
        if mode == "focused" and any(
            isinstance(row, dict) and row.get("walk") for row in data.values()
        ):
            break  # an earlier session already recorded the walking runs
        launches = 0
        while True:
            if not wait_for_idle(MAX_IDLE_WAIT_S, required):
                print("[stop] the machine stayed in use", flush=True)
                return 1
            launches += 1
            MARK.unlink(missing_ok=True)
            code = run_session(mode, name)
            if session_out(name).exists():
                data[name] = json.loads(session_out(name).read_text(encoding="utf-8"))
                save(data)
            reached_live = MARK.exists()
            MARK.unlink(missing_ok=True)
            row = data.get(name) or {}
            if code == 0 and row.get("live_ok"):
                break
            if not reached_live:
                # dev.py never got to run the live stage (sign-in, focus, world entry): try again
                if launches < MAX_LAUNCHES:
                    print(
                        f"[session {mode}] no live stage (exit {code}); waiting for an idle machine",
                        flush=True,
                    )
                    continue
                return 1
            if "error" in row or "traceback" in row:
                print(
                    f"[session {mode}] the live stage failed; see the saved traceback", flush=True
                )
                return 1
            if code == EXIT_INTERRUPTED and launches < MAX_LAUNCHES:
                print(
                    f"[session {mode}] interrupted ({launches}/{MAX_LAUNCHES}); "
                    "waiting for an idle machine",
                    flush=True,
                )
                continue
            return 1
    return verify(data)


# --------------------------------------------------------------------------- verification


def corrected(trial: dict[str, Any]) -> int:
    """Packet 161 count of a trial: the recorded count, else the identity ring, else the bytes.

    The identity ring survives without the re-serialized bytes (the serialization budget can
    run out), so it is the count the notes quote.
    """

    packets = trial.get("packets") or {}
    return int(
        trial.get(
            "corrections_sent",
            (packets.get("counts") or {}).get(
                "161:recv", len(trial.get("correction_packets") or [])
            ),
        )
    )


def verify(data: dict[str, Any]) -> int:
    if not data:
        print("no live data")
        return 1

    def session(row: dict[str, Any]) -> dict[str, Any]:
        settings = row.get("settings") or {}
        server = row.get("server") or {}
        client = row.get("client") or {}
        trials = row.get("trials") or []
        return {
            "live_ok": row.get("live_ok"),
            "error": row.get("error"),
            "entry": row.get("entry"),
            "guard": row.get("guard"),
            "line": {k: v for k, v in (row.get("line") or {}).items() if k != "tried"},
            "settings": {scope: (item or {}).get("component") for scope, item in settings.items()},
            "settings_map_offsets": {
                scope: (item or {}).get("map_offset") for scope, item in settings.items()
            },
            "server_replay": server.get("replay"),
            "server_history": server.get("history"),
            "server_policy": server.get("policy_server_layout"),
            "server_movement": server.get("server_movement"),
            "client_replay": client.get("replay"),
            "client_history": client.get("history"),
            "client_policy": client.get("policy_client_layout"),
            "standing": (row.get("standing") or {}).get("counts"),
            "standing_span": (row.get("standing") or {}).get("tick_span"),
            "movement_probe": {
                k: v for k, v in (row.get("movement_probe") or {}).items() if k != "tick_span"
            },
            "walk": {k: v for k, v in (row.get("walk") or {}).items() if k != "track"},
            "sprint_jump": {
                k: v for k, v in (row.get("sprint_jump") or {}).items() if k != "track"
            },
            "policy_used_for_offsets": row.get("policy_used_for_offsets"),
            "trial_offsets": row.get("trial_offsets"),
            "shift_side": row.get("shift_side"),
            "walk_shift": {k: v for k, v in (row.get("walk_shift") or {}).items() if k != "track"},
            "trials": [
                {
                    "label": trial.get("label"),
                    "distance": trial.get("distance"),
                    "error": trial.get("error"),
                    "corrected": corrected(trial),
                    "recv_ticks_161": [
                        hit.get("tick")
                        for hit in ((trial.get("packets") or {}).get("correction_rows") or [])
                    ],
                    "first_off_tick": trial.get("first_off_tick"),
                    "packet": trial.get("packet"),
                    "packet_tick_minus_first_off": trial.get("packet_tick_minus_first_off"),
                    "recv_tick_minus_first_off": trial.get("recv_tick_minus_first_off"),
                    "client_final_offset": trial.get("client_final_offset"),
                    "server_final_offset": trial.get("server_final_offset"),
                    "reply_delay_ticks": trial.get("reply_delay_ticks"),
                    "moved_side_steps": trial.get("moved_side_steps"),
                    "counter_series": trial.get("counter_series"),
                    "accept_engaged_rows": trial.get("accept_engaged_rows"),
                    "final_gap": trial.get("final_gap"),
                }
                for trial in trials
            ],
        }

    print(
        json.dumps(
            {mode: session(row) for mode, row in data.items() if isinstance(row, dict)},
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
