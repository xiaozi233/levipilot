"""Experiment helpers: verified building, recording sessions, tick-data fits.

These wrap :class:`ModClient` so a one-off in-game experiment does not repeat
the same footwork every time:

* building is fragile in this world (fills into unloaded chunks fail silently,
  chunk reload can roll edits back, and ``/setblock`` water never spreads
  until a neighbour update), so :class:`Builder` runs commands, reads the
  blocks back and retries, and offers :meth:`Builder.poke` to wake liquids;
* the binary tick ring resets its head on every ``record_start`` (``since`` is
  a ring position, not a game tick), so :class:`RecordSession` always dumps
  from 0 and hands back the session's entries;
* ``set_input``/``move`` return before their ticks have elapsed, so
  :func:`move_and_wait` blocks for the input window.

Analysis helpers are pure functions so they can be unit-tested offline.
"""

from __future__ import annotations

import contextlib
import ctypes
import itertools
import json
import math
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .errors import ModPipeError
from .record import RecordEntry, WatchSample, decode_watch_row

if TYPE_CHECKING:
    from .client import ModClient


def fnv1a(name: str) -> int:
    """FNV-1a 32 of a block type name, matching the record ring's block hashes."""
    value = 0x811C9DC5
    for byte in name.encode():
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    return value


WATER_HASH = fnv1a("minecraft:water")
FLOWING_WATER_HASH = fnv1a("minecraft:flowing_water")
LAVA_HASH = fnv1a("minecraft:lava")
FLOWING_LAVA_HASH = fnv1a("minecraft:flowing_lava")


@dataclass
class BlockCheck:
    position: tuple[int, int, int]
    expected: str
    actual: str | None

    @property
    def ok(self) -> bool:
        return self.actual == self.expected


class Builder:
    """Command building with chunk-load awareness, readback and liquid poke."""

    def __init__(self, client: ModClient, *, settle_ticks: int = 15) -> None:
        self.client = client
        self.settle_ticks = settle_ticks

    def ensure_loaded(self, x: float, z: float, *, y: float = -58.0) -> Any:
        """Teleport near ``(x, z)`` so fills target loaded, simulating chunks."""
        self.client.teleport(float(x), float(y), float(z))
        self.client.wait_ticks(self.settle_ticks)
        return self.client.state()

    def run(self, *commands: str) -> None:
        for command in commands:
            self.client.command(command)

    def blocks(self, positions: Iterable[Sequence[int]]) -> dict[tuple[int, int, int], str]:
        payload = [list(position) for position in positions]
        reply = self.client.blocks(payload)
        return {
            (int(block["x"]), int(block["y"]), int(block["z"])): str(block["name"])
            for block in reply.get("blocks", [])
        }

    def check(self, expect: dict[Sequence[int], str]) -> list[BlockCheck]:
        expected: dict[tuple[int, int, int], str] = {}
        for position, name in expect.items():
            px, py, pz = position
            expected[(int(px), int(py), int(pz))] = name
        actual = self.blocks(expected)
        return [
            BlockCheck(position, name, actual.get(position)) for position, name in expected.items()
        ]

    def build(
        self,
        commands: Sequence[str],
        expect: dict[Sequence[int], str],
        *,
        retries: int = 2,
    ) -> list[BlockCheck]:
        """Run ``commands`` until ``expect`` reads back, re-running on mismatch.

        Unloaded chunks swallow fills silently, so the first attempt after a
        teleport may land before simulation reaches the area; the retry costs
        one settle window and usually fixes it.
        """
        checks: list[BlockCheck] = []
        for attempt in range(retries + 1):
            self.run(*commands)
            self.client.wait_ticks(self.settle_ticks)
            checks = self.check(expect)
            if all(check.ok for check in checks):
                return checks
            if attempt < retries:
                self.client.wait_ticks(self.settle_ticks)
        return checks

    def poke(self, x: int, y: int, z: int, *, settle_ticks: int = 10) -> None:
        """Force a neighbour update so command-placed liquids start flowing."""
        self.client.command(f"setblock {x} {y} {z} stone")
        self.client.wait_ticks(2)
        self.client.command(f"setblock {x} {y} {z} air")
        self.client.wait_ticks(settle_ticks)

    def flow_sheet(
        self,
        source: tuple[int, int, int],
        *,
        poke: tuple[int, int, int] | None = None,
        settle_ticks: int = 40,
    ) -> dict[tuple[int, int, int], str]:
        """Place one liquid source, poke it and return the spread row it made."""
        x, y, z = source
        self.client.command(f"setblock {x} {y} {z} water")
        self.client.wait_ticks(2)
        px, py, pz = poke if poke is not None else (x, y, z + 1)
        self.poke(px, py, pz, settle_ticks=settle_ticks)
        return self.blocks([(sx, y, z) for sx in range(x - 1, x + 9)])


class RecordSession:
    """Binary ring session with automatic cursor (``record_start`` resets head).

    Sampling phase (``ProbeMod::safeTickPost``): rows are recorded at the end
    of the client player tick. ``vx/vy/vz`` are the *completed* displacement for
    the current tick; watch samples on ``StateVectorComponent::mPosDelta``
    (``mpd_x/y/z``) hold the *pending* friction-scaled displacement for the next
    tick; and ``input.*`` edges enter on tick ``T`` before producing displacement
    on tick ``T+1``.
    """

    def __init__(
        self,
        client: ModClient,
        *,
        period: int = 1,
        watch: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        self.client = client
        self.period = period
        self.watch = list(watch) if watch else None
        self.entries: list[RecordEntry] = []
        self.watch_entries: list[WatchSample] = []
        self.record_id: int | None = None

    def __enter__(self) -> RecordSession:
        started = (
            self.client.record_bin_start(period=self.period, watch=self.watch)
            if self.watch
            else self.client.record_bin_start(period=self.period)
        )
        self.record_id = started.get("record_id")
        return self

    def __exit__(self, *exc: Any) -> None:
        failure: ModPipeError | None = None
        try:
            self.client.record_bin_stop()
        except ModPipeError as error:
            failure = error
        try:
            if self.watch:
                self.entries, self.watch_entries = self.client.record_dump_all(
                    since=0,
                    chunk=8192,
                    allow_partial=failure is not None,
                    record_id=self.record_id,
                    include_watch=True,
                )
            else:
                self.entries = self.client.record_dump_all(
                    since=0,
                    chunk=8192,
                    allow_partial=failure is not None,
                    record_id=self.record_id,
                )
        except ModPipeError as error:
            if failure is None:
                failure = error
                with contextlib.suppress(ModPipeError):
                    if self.watch:
                        self.entries, self.watch_entries = self.client.record_dump_all(
                            since=0,
                            chunk=8192,
                            allow_partial=True,
                            record_id=self.record_id,
                            include_watch=True,
                        )
                    else:
                        self.entries = self.client.record_dump_all(
                            since=0,
                            chunk=8192,
                            allow_partial=True,
                            record_id=self.record_id,
                        )
            else:
                failure.add_note(f"partial dump also failed: {error}")
        if failure is not None:
            if exc and isinstance(exc[1], BaseException):
                exc[1].add_note(f"recording cleanup also failed: {failure}")
            else:
                raise failure

    @property
    def decoded_watch(self) -> list[dict[str, Any]]:
        if not self.watch or not self.watch_entries:
            return []
        return [decode_watch_row(sample, self.watch) for sample in self.watch_entries]

    @property
    def rows(self) -> list[dict[str, Any]]:
        base = [entry.to_dict() for entry in self.entries]
        if self.watch and len(self.watch_entries) == len(base):
            for row, sample in zip(base, self.watch_entries, strict=True):
                row["watch"] = list(sample.values)
                row["watch_mask"] = sample.valid_mask
                row.update(decode_watch_row(sample, self.watch))
        return base


def record_session(
    client: ModClient,
    *,
    period: int = 1,
    watch: Sequence[Mapping[str, Any]] | None = None,
) -> RecordSession:
    return RecordSession(client, period=period, watch=watch)


def move_and_wait(
    client: ModClient,
    forward: float = 1.0,
    strafe: float = 0.0,
    ticks: int = 20,
    *,
    sprint: bool = False,
    sneak: bool = False,
    jump: bool = False,
    settle: int = 2,
) -> None:
    """Hold an input for ``ticks`` game ticks, then return.

    ``set_input`` only queues the window; callers that record immediately need
    the wait, otherwise the recording stops while the input is still running.
    """
    client.set_input(
        forward,
        strafe,
        sprint=sprint,
        sneak=sneak,
        jump=jump,
        ticks=int(ticks),
    )
    client.wait_ticks(int(ticks) + settle)


def hold(
    client: ModClient,
    forward: float = 0.0,
    strafe: float = 0.0,
    *,
    sprint: bool = False,
    sneak: bool = False,
    jump: bool = False,
    rmb: bool = False,
    lmb: bool = False,
) -> dict[str, Any]:
    """Hold desired controls continuously (``ticks=-1``) until the next ``set_input``."""
    return client.set_input(
        forward,
        strafe,
        sprint=sprint,
        sneak=sneak,
        jump=jump,
        rmb=rmb,
        lmb=lmb,
        ticks=-1,
    )


def heal_clean(client: ModClient, *, settle_ticks: int = 2) -> Mapping[str, Any]:
    """Restore full health cleanly without leaving lingering instant_health effects."""
    client.command("effect @s instant_health 1 10 true")
    client.wait_ticks(int(settle_ticks))
    client.command("effect @s clear")
    client.wait_ticks(int(settle_ticks))
    return client.state()


def clear_armor_and_wait(
    client: ModClient,
    *,
    settle_ticks: int = 6,
    max_wait_ticks: int = 16,
) -> list[dict[str, Any]]:
    """Clear inventory and wait until armor slots read empty plus ``settle_ticks``."""
    client.clear_inventory()
    armor: list[dict[str, Any]] = []
    waited = 0
    while True:
        client.wait_ticks(2)
        waited += 2
        armor = list(client.inventory().get("armor", []))
        if all(slot.get("item") is None for slot in armor) or waited >= max_wait_ticks:
            break
    if settle_ticks > 0:
        client.wait_ticks(int(settle_ticks))
    return armor


FILL_VOLUME_LIMIT = 32768
FILL_AXIS_LIMIT = 60


def _fill_chunks(
    p1: tuple[int, int, int],
    p2: tuple[int, int, int],
    *,
    max_blocks: int = FILL_VOLUME_LIMIT,
    max_axis: int = FILL_AXIS_LIMIT,
) -> list[tuple[tuple[int, int, int], tuple[int, int, int]]]:
    """Split an inclusive box into <= ``max_blocks`` and <= ``max_axis``-span chunks."""
    if max_blocks < 1:
        raise ValueError(f"max_blocks must be >= 1, got {max_blocks}")
    if max_axis < 1:
        raise ValueError(f"max_axis must be >= 1, got {max_axis}")
    lo = [min(int(p1[i]), int(p2[i])) for i in range(3)]
    hi = [max(int(p1[i]), int(p2[i])) for i in range(3)]
    chunks: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = []

    def split(a: list[int], b: list[int]) -> None:
        dims = [b[i] - a[i] + 1 for i in range(3)]
        if dims[0] * dims[1] * dims[2] <= max_blocks and all(d <= max_axis for d in dims):
            chunks.append(((a[0], a[1], a[2]), (b[0], b[1], b[2])))
            return
        axis = max(range(3), key=lambda i: dims[i])
        mid = a[axis] + (dims[axis] // 2) - 1
        left_hi = list(b)
        left_hi[axis] = mid
        right_lo = list(a)
        right_lo[axis] = mid + 1
        split(a, left_hi)
        split(right_lo, b)

    split(lo, hi)
    return chunks


def _sample_box_points(
    lo: tuple[int, int, int], hi: tuple[int, int, int]
) -> list[tuple[int, int, int]]:
    dx = hi[0] - lo[0] + 1
    dy = hi[1] - lo[1] + 1
    dz = hi[2] - lo[2] + 1
    if dx * dy * dz <= 64:
        return [
            (x, y, z)
            for x in range(lo[0], hi[0] + 1)
            for y in range(lo[1], hi[1] + 1)
            for z in range(lo[2], hi[2] + 1)
        ]

    def axis_samples(a: int, b: int) -> list[int]:
        span = b - a + 1
        pts = {a, (a + b) // 2, b}
        if span > 8:
            step = max(1, span // 4)
            pts.update(range(a, b + 1, step))
        return sorted(pts)

    return [
        (x, y, z)
        for x in axis_samples(lo[0], hi[0])
        for y in axis_samples(lo[1], hi[1])
        for z in axis_samples(lo[2], hi[2])
    ]


def fill_verified(
    client: ModClient,
    p1: tuple[int, int, int],
    p2: tuple[int, int, int],
    block_expr: str,
    *,
    expect_name: str | None = None,
    retries: int = 3,
    settle_ticks: int = 4,
    max_axis: int = FILL_AXIS_LIMIT,
) -> list[tuple[tuple[int, int, int], tuple[int, int, int]]]:
    """Chunk-split ``/fill``, sample interior + edge points, and retry incomplete chunks."""
    if expect_name is None:
        token = block_expr.strip().split()[0]
        expect_name = token if ":" in token else f"minecraft:{token}"
    chunks = _fill_chunks(p1, p2, max_blocks=FILL_VOLUME_LIMIT, max_axis=max_axis)
    pending = list(chunks)
    for attempt in range(max(1, retries)):
        for lo, hi in pending:
            client.command(f"fill {lo[0]} {lo[1]} {lo[2]} {hi[0]} {hi[1]} {hi[2]} {block_expr}")
        if settle_ticks > 0:
            client.wait_ticks(int(settle_ticks))
        next_pending: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = []
        for lo, hi in pending:
            pts = _sample_box_points(lo, hi)
            reply = client.blocks(pts)
            got = {
                (int(b["x"]), int(b["y"]), int(b["z"])): str(b["name"])
                for b in reply.get("blocks", [])
            }
            if any(got.get(pt) != expect_name for pt in pts):
                next_pending.append((lo, hi))
        pending = next_pending
        if not pending:
            return chunks
        if attempt + 1 < retries and settle_ticks > 0:
            client.wait_ticks(int(settle_ticks))
    raise RuntimeError(f"fill_verified({block_expr}) incomplete for {len(pending)} chunk(s)")


def ensure_ground(
    client: ModClient,
    x: float,
    z: float,
    ground_y: int = -61,
    *,
    block: str = "minecraft:grass_block",
    radius: int = 1,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Load the target pad, repair missing floor blocks, and settle safely above void."""
    fx = math.floor(float(x))
    fz = math.floor(float(z))
    client.teleport(float(x), float(ground_y + 1), float(z))
    client.wait_ticks(4)
    pad = [
        (px, int(ground_y), pz)
        for px in range(fx - radius, fx + radius + 1)
        for pz in range(fz - radius, fz + radius + 1)
    ]
    shapes = client.block_shapes([(fx, int(ground_y), fz)], entity_mode="none").get("blocks", [])
    center_bad = not shapes or shapes[0].get("air") or not shapes[0].get("solid", True)
    names = {
        (int(b["x"]), int(b["y"]), int(b["z"])): str(b.get("name", ""))
        for b in client.blocks(pad).get("blocks", [])
    }
    if center_bad or any(names.get(pt, "minecraft:air") in ("", "minecraft:air") for pt in pad):
        fill_verified(
            client,
            (fx - radius, int(ground_y), fz - radius),
            (fx + radius, int(ground_y), fz + radius),
            block,
        )
        client.teleport(float(x), float(ground_y + 1), float(z))
    res = settle(client, min_feet_y=float(ground_y) + 0.5, timeout=timeout)
    if not res.get("ok"):
        raise RuntimeError(f"ensure_ground failed to settle at ({x}, {ground_y + 1}, {z}): {res}")
    return res


def teleport_settle(
    client: ModClient,
    x: float,
    y: float,
    z: float,
    *,
    yaw: float = 0.0,
    pitch: float = 0.0,
    jitter: float = 0.25,
    min_feet_y: float | None = -64.0,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Teleport (breaking same-coordinate no-ops so yaw/pitch update) and wait until settled."""
    st = client.state()
    if (
        abs(float(st.get("feet_x", 1e9)) - float(x)) < 1e-3
        and abs(float(st.get("feet_y", 1e9)) - float(y)) < 1e-3
        and abs(float(st.get("feet_z", 1e9)) - float(z)) < 1e-3
    ):
        client.teleport(float(x) + float(jitter), float(y), float(z), yaw=yaw, pitch=pitch)
        client.wait_ticks(1)
    client.teleport(float(x), float(y), float(z), yaw=yaw, pitch=pitch)
    return settle(client, min_feet_y=min_feet_y, timeout=timeout)


def set_hand_verified(
    client: ModClient,
    item: str | None,
    *,
    slot: int = 0,
    count: int = 1,
    aux: int = 0,
    damage: int | None = None,
    flight: int | None = None,
    keep_armor: bool = True,
    retries: int = 4,
    wait_ticks: int = 2,
) -> dict[str, Any]:
    """Select ``slot``, set ``item``, and read back ``inventory()`` until matched."""
    if not keep_armor:
        clear_armor_and_wait(client)
    expected = item if item is None or ":" in item else f"minecraft:{item}"
    for _ in range(max(1, retries)):
        client.select_slot(int(slot))
        if item is None:
            client.set_item(int(slot), "minecraft:air", count=0)
        else:
            client.set_item(
                int(slot),
                item,
                count=int(count),
                aux=int(aux),
                damage=damage,
                flight=flight,
            )
        if wait_ticks > 0:
            client.wait_ticks(int(wait_ticks))
        inv = client.inventory()
        slots = list(inv.get("slots", []))
        entry = next(
            (row for row in slots if isinstance(row, dict) and row.get("slot") == int(slot)),
            slots[int(slot)] if 0 <= int(slot) < len(slots) else None,
        )
        if isinstance(entry, dict):
            current = entry.get("item")
            if expected is None and current is None:
                return entry
            if expected is not None and (
                (isinstance(current, dict) and current.get("type") == expected)
                or current == expected
            ):
                return entry
    raise RuntimeError(f"set_hand_verified({item!r}, slot={slot}) failed after {retries} attempts")


def summon_near(
    client: ModClient,
    entity_type: str,
    x: float,
    y: float,
    z: float,
    *,
    radius: float = 16.0,
    wait_ticks: int = 2,
    retries: int = 3,
) -> dict[str, Any]:
    """Ensure player is inside ``radius``, run ``/summon``, and return the spawned entity."""
    st = client.state()
    dx = float(st.get("feet_x", 0.0)) - float(x)
    dy = float(st.get("feet_y", 0.0)) - float(y)
    dz = float(st.get("feet_z", 0.0)) - float(z)
    if (dx * dx + dy * dy + dz * dz) ** 0.5 > max(4.0, float(radius) - 4.0):
        client.teleport(float(x), float(y), float(z))
        client.wait_ticks(2)
    short_name = entity_type.removeprefix("minecraft:")
    for _ in range(max(1, retries)):
        client.command(f"/summon {entity_type} {x:g} {y:g} {z:g}")
        if wait_ticks > 0:
            client.wait_ticks(int(wait_ticks))
        rows = list(client.entities(radius=float(radius)).get("entities", []))
        matches = [
            row for row in rows if str(row.get("type", "")).removeprefix("minecraft:") == short_name
        ]
        if matches:
            return min(
                matches,
                key=lambda r: (
                    (float(r.get("x", 0.0)) - x) ** 2
                    + (float(r.get("y", 0.0)) - y) ** 2
                    + (float(r.get("z", 0.0)) - z) ** 2
                ),
            )
    raise RuntimeError(f"summon_near({entity_type!r}) not observed within radius {radius}")


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


class IdleInterruptGuard:
    """Wait for user input idleness before a phase and detect physical interference."""

    def __init__(self, *, stop_file: str | Path | None = None) -> None:
        self.stop_file = Path(stop_file) if stop_file is not None else None
        self._baseline_input_ms: int | None = None

    @staticmethod
    def _last_input_tick_ms() -> int | None:
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return None
        info = _LastInputInfo()
        info.cbSize = ctypes.sizeof(_LastInputInfo)
        if not windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        return int(info.dwTime)

    @staticmethod
    def idle_seconds() -> float | None:
        windll = getattr(ctypes, "windll", None)
        last_ms = IdleInterruptGuard._last_input_tick_ms()
        if windll is None or last_ms is None:
            return None
        now_ms = int(windll.kernel32.GetTickCount())
        return float((now_ms - last_ms) & 0xFFFFFFFF) / 1000.0

    def arm(self) -> None:
        """Record current OS last-input timestamp so subsequent physical input triggers interrupt."""
        self._baseline_input_ms = self._last_input_tick_ms()

    def interrupted(self) -> str | None:
        """Return a reason string if a stop file appeared or real user input occurred."""
        if self.stop_file is not None and self.stop_file.exists():
            return f"stop_file:{self.stop_file}"
        current = self._last_input_tick_ms()
        if (
            self._baseline_input_ms is not None
            and current is not None
            and current != self._baseline_input_ms
        ):
            return "user_input"
        return None

    def wait_idle(
        self,
        idle_s: float = 8.0,
        *,
        max_wait_s: float = 1800.0,
        poll_s: float = 0.25,
    ) -> bool:
        """Block until the desktop has been idle for ``idle_s`` (arms tracker on success)."""
        deadline = time.monotonic() + float(max_wait_s)
        while True:
            if self.stop_file is not None and self.stop_file.exists():
                return False
            idle = self.idle_seconds()
            if idle is None or idle >= float(idle_s):
                self.arm()
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(float(poll_s))


class OptionsBackup:
    """Byte-exact backup/restore context manager for Bedrock ``options.txt``."""

    def __init__(
        self,
        options_path: str | Path,
        updates: Mapping[str, str] | None = None,
    ) -> None:
        self.path = Path(options_path)
        self.updates = dict(updates or {})
        self.original_bytes: bytes | None = None
        self.existed = False

    def __enter__(self) -> OptionsBackup:
        self.existed = self.path.exists()
        self.original_bytes = self.path.read_bytes() if self.existed else None
        if self.updates:
            lines = (
                self.original_bytes.decode("utf-8", errors="replace").splitlines()
                if self.original_bytes is not None
                else []
            )
            remaining = dict(self.updates)
            out_lines: list[str] = []
            for line in lines:
                key, sep, _ = line.partition(":")
                if sep and key in remaining:
                    out_lines.append(f"{key}:{remaining.pop(key)}")
                else:
                    out_lines.append(line)
            for key, value in remaining.items():
                out_lines.append(f"{key}:{value}")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_bytes(("\n".join(out_lines) + "\n").encode("utf-8"))
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.existed and self.original_bytes is not None:
            self.path.write_bytes(self.original_bytes)
        elif not self.existed and self.path.exists():
            self.path.unlink()


class LabSession:
    """Context manager that locks hardware input, sets focus flags, and restores state."""

    def __init__(
        self,
        client: ModClient,
        *,
        lock_input: bool = True,
        suppress_cursor_grab: bool = True,
        suppress_focus_pause: bool = True,
        restore_position: bool = True,
        restore_gamemode: bool = True,
        clear_box: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None,
        clear_inventory: bool = False,
    ) -> None:
        self.client = client
        self.lock_input = lock_input
        self.suppress_cursor_grab = suppress_cursor_grab
        self.suppress_focus_pause = suppress_focus_pause
        self.restore_position = restore_position
        self.restore_gamemode = restore_gamemode
        self.clear_box = clear_box
        self.clear_inventory = clear_inventory
        self.orig_focus_cfg: dict[str, Any] = {}
        self.orig_state: dict[str, Any] = {}
        self.orig_gamemode: int = 1

    def __enter__(self) -> LabSession:
        self.orig_focus_cfg = self.client.focus_cfg()
        self.orig_state = dict(self.client.state())
        self.orig_gamemode = int(self.orig_state.get("gamemode", 1))
        self.client.focus_cfg(
            suppress_cursor_grab=self.suppress_cursor_grab,
            suppress_focus_pause=self.suppress_focus_pause,
        )
        if self.lock_input:
            self.client.input_lock(True)
        return self

    def __exit__(self, *exc: Any) -> None:
        in_exception = bool(exc and isinstance(exc[1], BaseException))
        first_error: BaseException | None = None

        def step(fn: Callable[[], Any]) -> None:
            nonlocal first_error
            try:
                fn()
            except ModPipeError as err:
                if in_exception:
                    with contextlib.suppress(Exception):
                        exc[1].add_note(f"lab cleanup failed: {err}")
                elif first_error is None:
                    first_error = err

        step(lambda: self.client.set_input())
        if self.clear_inventory:
            step(lambda: self.client.clear_inventory())
        if self.clear_box is not None:
            p1, p2 = self.clear_box
            cmds = [
                f"fill {lo[0]} {lo[1]} {lo[2]} {hi[0]} {hi[1]} {hi[2]} air"
                for lo, hi in _fill_chunks(p1, p2)
            ]

            def run_clear() -> None:
                for cmd in cmds:
                    self.client.command(cmd)
                self.client.wait_ticks(3)

            step(run_clear)
        if self.restore_gamemode and self.orig_state:
            gm = self.orig_gamemode
            step(lambda: (self.client.command(f"gamemode {gm} @s"), self.client.wait_ticks(2)))
        if self.restore_position and "feet_x" in self.orig_state:
            st = self.orig_state
            step(
                lambda: self.client.teleport(
                    float(st["feet_x"]),
                    float(st["feet_y"]),
                    float(st["feet_z"]),
                    yaw=float(st.get("yaw", 0.0)),
                    pitch=float(st.get("pitch", 0.0)),
                )
            )
        if self.orig_focus_cfg:
            fc = self.orig_focus_cfg
            step(
                lambda: self.client.focus_cfg(
                    background_guard=bool(fc.get("background_guard", True)),
                    suppress_cursor_grab=bool(fc.get("suppress_cursor_grab", False)),
                    suppress_focus_pause=bool(fc.get("suppress_focus_pause", False)),
                )
            )
        if self.lock_input:
            step(lambda: self.client.input_lock(False))
        if first_error is not None:
            raise first_error


# -- analysis -----------------------------------------------------------------


def fit_recursion(pairs: Iterable[tuple[float, float]]) -> tuple[float, float, float]:
    """Least-squares fit of ``v(n+1) = a*v(n) + b``; returns (a, b, max_residual)."""
    values = list(pairs)
    if len(values) < 3:
        return (math.nan, math.nan, math.nan)
    n = len(values)
    sx = sum(x for x, _ in values)
    sy = sum(y for _, y in values)
    sxx = sum(x * x for x, _ in values)
    sxy = sum(x * y for x, y in values)
    denom = n * sxx - sx * sx
    if denom == 0:
        return (math.nan, math.nan, math.nan)
    a = (n * sxy - sx * sy) / denom
    b = (sy - a * sx) / n
    residual = max(abs(y - (a * x + b)) for x, y in values)
    return (a, b, residual)


def recursion(
    rows: Sequence[RecordEntry],
    attr: str,
    pred: Callable[[RecordEntry], bool] | None = None,
) -> list[tuple[float, float]]:
    """Consecutive pairs of ``attr``, optionally restricted to matching rows."""
    pairs: list[tuple[float, float]] = []
    for previous, current in itertools.pairwise(rows):
        if pred is not None and not (pred(previous) and pred(current)):
            continue
        pairs.append((float(getattr(previous, attr)), float(getattr(current, attr))))
    return pairs


def steady(rows: Sequence[RecordEntry], attr: str, n: int = 20) -> float:
    """Mean of the last ``n`` samples of ``attr``."""
    tail = rows[-n:] if n > 0 else []
    if not tail:
        return math.nan
    return sum(float(getattr(row, attr)) for row in tail) / len(tail)


def segments(
    rows: Sequence[RecordEntry],
    pred: Callable[[RecordEntry], bool],
) -> Iterator[list[RecordEntry]]:
    """Yield maximal consecutive runs of rows matching ``pred``."""
    run: list[RecordEntry] = []
    for row in rows:
        if pred(row):
            run.append(row)
        elif run:
            yield run
            run = []
    if run:
        yield run


def liquid_kind(entry: RecordEntry) -> str:
    """'water' / 'lava' / '' from the medium bits."""
    if entry.in_water:
        return "water"
    if entry.in_lava:
        return "lava"
    return ""


# -- player-faithful state drives --------------------------------------------
#
# Movement states are reproduced with the *keys a player would press* (HID key
# events), never by writing state: SWIMMING only exists when the game's own
# input pipeline puts it there, which keeps experiments on reachable ground.

ACTOR_DATA_FLAG_COMPONENT = fnv1a("ActorDataFlagComponent")
SWIMMING_FLAG_BIT = 57  # index into the ADF flag names table (SWIMMING)

KEY_W = 0x57
KEY_SPRINT = 0x11  # default sprint binding (Ctrl)
KEY_SPACE = 0x20


# The disconnect error page is also an HBUI screen (``ui://./hbui/index.html``),
# so the screen URL alone proves neither a safe main menu nor completed teardown.
def world_state(client: ModClient) -> str:
    """Classify where the client is: ``world``/``menu``/``disconnect_error``/``exiting``.

    ``disconnect_error`` is a candidate error page: HBUI with no ready menu and
    all server objects explicitly absent. It is not proof of a specific error
    or completed disk writes. Callers must not auto-enter or force-stop from
    this classification alone. Missing/failed probes stay ``exiting``.
    """
    if client.state().get("in_world") is True:
        return "world"
    try:
        ready = client.worlds().get("ready") is True
    except ModPipeError:
        return "exiting"
    if ready:
        return "menu"
    try:
        screen = str(client.screen().get("name") or "")
        if "hbui" not in screen.lower() or "progress_screen" in screen.lower():
            return "exiting"
        diag = client.diag()
    except ModPipeError:
        return "exiting"
    absent = all(
        diag.get(field) is False
        for field in ("minecraft", "server_instance", "level", "server_level")
    )
    return "disconnect_error" if absent else "exiting"


def capture_disconnect_report(
    client: ModClient, directory: str | Path, *, tag: str = "disconnect", tap_limit: int = 8192
) -> Path:
    """Snapshot everything the pipe can still answer after a lost level.

    The interesting failure (a protocol violation that closed the connection) is
    over by the time anyone looks, and the game then sits on the error page with
    no level. This writes state/status/screen/worlds/diag plus the packet
    identity ring so the next investigation starts from evidence, not memory.
    Every probe is best-effort: a pipe that dies mid-report still yields a file.
    """
    captured = time.strftime("%Y%m%d-%H%M%S", time.localtime())

    def probe(name: str, call: Callable[[], Any]) -> Any:
        try:
            return call()
        except (ModPipeError, OSError) as exc:  # ModTimeout is a ModPipeError
            return {"event": "probe_failed", "probe": name, "error": str(exc)}

    report: dict[str, Any] = {
        "captured_at": captured,
        "world_state": probe("world_state", lambda: world_state(client)),
        "state": probe("state", client.state),
        "screen": probe("screen", client.screen),
        "worlds": probe("worlds", client.worlds),
        "status": probe("status", client.status),
        "diag": probe("diag", client.diag),
        "packet_stats": probe("packet_stats", client.packet_stats),
        "packet_tap": probe("packet_tap", lambda: client.packet_drain(0, tap_limit)),
    }
    # The mod writes in the game's working directory, not the driver's cwd.
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{tag}-{captured}.json"
    # The parse-boundary ring is the only place the offending frame was seen, and
    # the violation is over by now. Ask the mod to write it itself: with more than
    # one client attached a pipe reply can be delivered to another connection.
    inbound_path = path.with_suffix(".inbound.json")
    try:
        reply = client.request(
            {"cmd": "inbound_dump", "path": str(inbound_path)}, "inbound_dump", timeout=15.0
        )
        report["inbound_dump"] = {"path": str(inbound_path), "ok": reply.get("ok") is True}
    except (ModPipeError, OSError) as exc:
        report["inbound_dump"] = {"path": str(inbound_path), "error": str(exc)}
    rows = probe("inbound_slices", lambda: inbound_slices(client, since=0, limit=256))
    report["inbound_summary"] = summarize_inbound_slices(rows) if isinstance(rows, list) else rows
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def ensure_protection(client: ModClient, *, seconds: int = 900) -> dict[str, Any]:
    """Fire resistance + water breathing so lava/water experiments cannot kill
    the player.

    The effects show up in ``state.effects``; keep them out of runs that assert
    an effect-free state (the selftest does).
    """
    return {
        "fire_resistance": client.command(f"effect @s fire_resistance {int(seconds)} 0 true"),
        "water_breathing": client.command(f"effect @s water_breathing {int(seconds)} 0 true"),
    }


def jump_key(client: ModClient, *, hold_ticks: int = 2) -> dict[str, Any]:
    """Tap Space exactly like a player press (needs ``allow_input_inject``).

    The selftest compares the resulting arc with the ``jump`` impulse path
    (``jump_motion_matches_space``, 1e-4 blocks).
    """
    client.key_event(KEY_SPACE, True)
    client.wait_ticks(hold_ticks)
    client.key_event(KEY_SPACE, False)
    return {"event": "jump_ok", "via": "hid"}


def double_space_fly(
    client: ModClient,
    *,
    hold_ticks: int = 1,
    gap_ticks: int = 2,
    settle: int = 6,
    attempts: int = 3,
) -> dict[str, Any]:
    """Double-tap Space and report whether the flight gate engaged.

    ``via="hardware"`` is mandatory: measured on 1.26.51.01, a Virtual (``hid``)
    press jumps but never flips flight, while the Hardware origin toggles it.
    Each press must also stay down for at least one tick -- a zero-length
    down/up pair in the same tick is dropped (measured).
    Pressed while input_lock is on: our injections carry ``mInjectingInput``,
    so they still pass while the guest's own keyboard is dropped.
    """
    flying = False
    mayfly = False
    for _ in range(max(1, attempts)):
        for _ in range(2):
            client.key_event(KEY_SPACE, True, via="hardware")
            client.wait_ticks(max(hold_ticks, 1))
            client.key_event(KEY_SPACE, False, via="hardware")
            client.wait_ticks(max(gap_ticks, 1))
        client.wait_ticks(settle)
        state = client.state()
        flying = bool(state.get("flying"))
        mayfly = bool(state.get("mayfly"))
        if flying:
            break
    return {"event": "double_space", "flying": flying, "mayfly": mayfly}


def swimming_state(client: ModClient) -> bool | None:
    """ActorDataFlag bit 57 (SWIMMING) for the local player, or None."""
    state = client.state()
    context = int(state.get("context", 0))
    if not context:
        return None
    reply = client.ecs_context(context, ACTOR_DATA_FLAG_COMPONENT)
    address = int(reply.get("address", 0) or 0)
    if not address:
        return None
    data = bytes.fromhex(str(client.mem_read(address, 24).get("hex") or ""))
    if len(data) * 8 <= SWIMMING_FLAG_BIT:
        return None
    return bool(data[SWIMMING_FLAG_BIT // 8] & (1 << (SWIMMING_FLAG_BIT % 8)))


def swim_stop(client: ModClient, *, settle: int = 10) -> dict[str, Any]:
    """Release the swim drive; SWIMMING clears within a few ticks."""
    client.set_input()  # drops forward/sprint flags and toggles sprint back off
    for code in (KEY_W, KEY_SPRINT, KEY_SPACE):
        client.key_event(code, False)
    client.wait_ticks(settle)
    return {"event": "swim_stop", "swimming": swimming_state(client)}


def swim_drive(
    client: ModClient,
    *,
    sprint: bool = True,
    timeout: float = 2.0,
    hold: bool = True,
    poll_ticks: int = 4,
) -> dict[str, Any]:
    """Enter SWIMMING the way the sprint key does: forward + sprint key.

    ``set_input(forward=1, sprint=True)`` now synthesizes Hardware HID edges for
    the guest's current forward and sprint bindings (read from
    ``IOptionRegistry``; visible as ``state.bindings``). If a pure key drive does
    not enter SWIMMING, fix the injection path; do not fall back to writing
    ``MoveInputComponentSprinting`` / ``MoveInputStateSprintDown`` directly.
    Water must be deep enough that the player is off the ground; from the bottom
    hold Space to swim up. ``hold=False`` stops right after entering (the state
    then clears); the drive is always released when the trigger does not fire.
    """
    client.set_input(forward=1.0, sprint=sprint, ticks=-1)
    entered = False
    elapsed = 0
    limit = max(poll_ticks, int(timeout * 20))
    while elapsed < limit:
        client.wait_ticks(poll_ticks)
        elapsed += poll_ticks
        if swimming_state(client):
            entered = True
            break
    if entered and hold:
        held = True
    else:
        held = False
        client.set_input()
    return {
        "event": "swim_drive",
        "entered": entered,
        "swimming": swimming_state(client),
        "ticks": elapsed,
        "held": held,
    }


def settle(
    client: ModClient,
    *,
    ticks: int = 5,
    timeout: float = 6.0,
    on_ground: bool | None = True,
    still: float | None = 1e-3,
    include_vertical: bool = True,
    in_water: bool | None = None,
    in_lava: bool | None = None,
    sprinting: bool | None = None,
    input_sprint: bool | None = None,
    min_feet_y: float | None = -64.0,
    clear_input: bool = True,
) -> dict[str, Any]:
    """Release inputs, then require the requested state for N consecutive ticks.

    Every experiment step should start from a *verified* state instead of
    "probably still". ``still`` applies to ``vx``/``vz`` (and ``vy`` when
    ``include_vertical``). ``in_water`` / ``in_lava`` / ``sprinting`` are read
    from the same ``state`` reply (no extra record session), so the gate does
    not disturb the tick it is checking. ``input_sprint`` checks the
    ``MoveInput`` sprint flag separately from the actor's SPRINTING bit: the
    flag can stay latched after a previous experiment and silently turn the
    next "walk" baseline into a sprint.

    Returns ``{"ok", "ticks", "state"}``; callers assert ``ok``.
    A liquid precondition usually needs ``on_ground=None`` and
    ``include_vertical=False`` (passive sink is not zero).
    """
    if clear_input:
        client.set_input()
        for code in (KEY_W, KEY_SPRINT, KEY_SPACE):
            client.key_event(code, False)
    deadline = time.monotonic() + timeout
    streak = 0
    last_tick: int | None = None
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        state = client.state()
        last = dict(state)
        tick = int(state.get("tick", -1))
        if tick == last_tick:
            time.sleep(0.01)
            continue
        last_tick = tick
        ok = True
        if on_ground is not None:
            ok = ok and bool(state.get("on_ground")) == on_ground
        if still is not None:
            ok = ok and abs(float(state.get("vx", 0.0))) <= still
            ok = ok and abs(float(state.get("vz", 0.0))) <= still
            if include_vertical:
                ok = ok and abs(float(state.get("vy", 0.0))) <= still
        if in_water is not None:
            ok = ok and bool(state.get("in_water")) == in_water
        if in_lava is not None:
            feet = str(state.get("block_feet", ""))
            head = str(state.get("block_head", ""))
            lava = feet in ("minecraft:lava", "minecraft:flowing_lava") or head in (
                "minecraft:lava",
                "minecraft:flowing_lava",
            )
            ok = ok and lava == in_lava
        if sprinting is not None:
            ok = ok and bool(state.get("sprinting")) == sprinting
        if input_sprint is not None:
            inputs = state.get("input")
            ok = ok and isinstance(inputs, dict) and bool(inputs.get("sprint")) == input_sprint
        if min_feet_y is not None and "feet_y" in state:
            ok = ok and float(state["feet_y"]) >= float(min_feet_y)
        streak = streak + 1 if ok else 0
        if streak >= ticks:
            break
    return {
        "event": "settle",
        "ok": streak >= ticks,
        "ticks": streak,
        "state": last,
    }


def remove_entities(
    client: ModClient,
    selector: str,
    *,
    void_pos: tuple[float, float, float] = (400.0, -100.0, 400.0),
    wait_ticks: int = 2,
) -> None:
    """Teleport matching entities out of scan/collision range before ``/kill``.

    ``/kill`` leaves a brief dying-corpse entity that still participates in AABB
    and hitbox scans for several ticks; teleporting away first clears it at once.
    """
    vx, vy, vz = void_pos
    client.command(f"/tp {selector} {vx:g} {vy:g} {vz:g}")
    client.command(f"/kill {selector}")
    if wait_ticks > 0:
        client.wait_ticks(wait_ticks)


# --- inbound slice decoding -------------------------------------------------
#
# The parse boundary (``Packet::readNoHeader`` entry) receives a deep-copy
# stream per packet. It starts at the packet id and this local path has no frame
# length prefix. Bytes before the allocation are unrelated heap neighbours:
# retain them as raw evidence, never decode them as a declared length.


def read_varint(data: bytes, offset: int = 0) -> tuple[int | None, int]:
    """Decode an unsigned LEB128 varint; return ``(value, bytes_used)``."""
    value = 0
    shift = 0
    index = offset
    while index < len(data) and shift < 35:
        byte = data[index]
        value |= (byte & 0x7F) << shift
        index += 1
        if not byte & 0x80:
            return value, index - offset
        shift += 7
    return None, 0


def declared_length(before_hex: str) -> dict[str, Any] | None:
    """Decode prefix candidates only for a path proven to have frame varints.

    Do not call this for the local deep-copy parse stream. Several candidates
    may end at the supplied boundary, so callers must compare all of them with
    the delivered size rather than trusting the first one blindly.
    """
    try:
        data = bytes.fromhex(before_hex or "")
    except ValueError:
        return None
    if not data:
        return None
    candidates = []
    for used in (1, 2, 3, 4):
        if used > len(data):
            break
        value, consumed = read_varint(data, len(data) - used)
        if value is None or consumed != used:
            continue
        candidates.append({"bytes": used, "value": value})
    return {"candidates": candidates} if candidates else None


def decode_inbound_slice(hex_text: str, before_hex: str = "") -> dict[str, Any] | None:
    """Split the local parse-boundary copy into packet id and captured payload.

    ``before_hex`` remains in the signature for caller compatibility, but is
    deliberately not interpreted. The legacy ``declared*`` fields also remain,
    with no declaration and ``framing_applicable=false`` on this path.
    """
    try:
        data = bytes.fromhex(hex_text or "")
    except ValueError:
        return None
    if len(data) < 1:
        return None
    packet_id, id_bytes = read_varint(data, 0)
    if packet_id is None or id_bytes == 0:
        return None
    return {
        "packet_id": packet_id,
        "id_bytes": id_bytes,
        "slice_bytes": len(data),
        "captured_bytes": len(data),
        "payload_bytes": len(data) - id_bytes,
        "sample_complete": None,
        "truncated": None,
        "declared": None,
        "declared_candidates": [],
        "declared_with_id": False,
        "declared_as_body": False,
        "framing_applicable": False,
        "framing_source": "not_present_on_deep_copy_path",
    }


def decode_framed_slice(hex_text: str, before_hex: str) -> dict[str, Any] | None:
    """Decode a slice with an exact capture starting at the real prefix byte.

    ``before_hex`` must start at the frame varint, not merely contain one as a
    suffix. Only a candidate spanning that whole capture is accepted; otherwise
    the declaration stays unknown and suffix coincidences remain diagnostic
    candidates rather than evidence.
    """
    decoded = decode_inbound_slice(hex_text)
    if decoded is None:
        return None
    frame = declared_length(before_hex)
    try:
        prefix_bytes = len(bytes.fromhex(before_hex or ""))
    except ValueError:
        prefix_bytes = 0
    spanning = (
        [candidate for candidate in frame["candidates"] if candidate["bytes"] == prefix_bytes]
        if frame
        else []
    )
    declared = spanning[0]["value"] if len(spanning) == 1 else None
    decoded.update(
        {
            "declared": declared,
            "declared_candidates": frame["candidates"] if frame else [],
            "declared_with_id": declared == decoded["slice_bytes"]
            if declared is not None
            else False,
            "declared_as_body": declared == decoded["payload_bytes"]
            if declared is not None
            else False,
            "framing_applicable": True,
            "framing_source": "captured_prefix_varint_with_start",
        }
    )
    return decoded


def slice_verdict(decoded: dict[str, Any] | None) -> str:
    """Classify real framing evidence; local deep copies stay ``unknown``."""
    if not decoded or decoded["declared"] in (None, 0):
        return "unknown"
    if decoded["declared_with_id"] or decoded["declared_as_body"]:
        return "framed"
    if decoded["declared"] > decoded["payload_bytes"]:
        return "clipped"
    return "over"


def summarize_inbound_slices(rows: Sequence[dict[str, Any]], limit: int = 12) -> dict[str, Any]:
    """Compact decoded ids, actual boundaries, completeness and the tail."""
    decoded = [row for row in rows if row.get("decoded")]
    counts: dict[str, int] = {}
    for row in decoded:
        item = row["decoded"]
        key = f"{item['packet_id']}:{row.get('size', item['slice_bytes'])}"
        counts[key] = counts.get(key, 0) + 1
    tail = [
        {
            "index": row.get("index"),
            "seq": row.get("seq"),
            "tick": row.get("tick"),
            "tid": row.get("tid"),
            "packet_id": row["decoded"]["packet_id"],
            "slice_bytes": row.get("size", row["decoded"]["slice_bytes"]),
            "captured_bytes": row["decoded"]["captured_bytes"],
            "payload_bytes": row["decoded"]["payload_bytes"],
            "sample_complete": row["decoded"]["sample_complete"],
            "truncated": row["decoded"]["truncated"],
            "verdict": row.get("verdict"),
            "slice_hex": row["slice_hex"][:48],
        }
        for row in decoded[-limit:]
    ]
    return {
        "rows": len(rows),
        "decoded": len(decoded),
        "complete": sum(row["decoded"]["sample_complete"] is True for row in decoded),
        "truncated": sum(row["decoded"]["truncated"] is True for row in decoded),
        "framing_applicable": sum(row["decoded"]["framing_applicable"] for row in decoded),
        "by_id_size": dict(sorted(counts.items(), key=lambda kv: -kv[1])[:8]),
        "tail": tail,
    }


def inbound_slices(client: ModClient, *, since: int = 0, limit: int = 512) -> list[dict[str, Any]]:
    """Drain parse copies with their actual extent, capture extent and sequence.

    A truncated header keeps ``decoded=None`` because it is evidence too. A
    decoded payload describes only captured bytes; ``sample_complete`` says
    whether those bytes cover the actual stream size.
    """
    reply = client.inbound_drain(since, limit)
    hits = reply.get("hits")
    if not isinstance(hits, list):  # a stub or an error reply has no rows
        return []
    rows: list[dict[str, Any]] = []
    for row in hits:
        if row.get("source") != "inbound":
            continue
        decoded = decode_inbound_slice(
            str(row.get("context_hex") or ""), str(row.get("before_hex") or "")
        )
        actual_size = int(row.get("packet_size") or 0)
        if decoded is not None:
            decoded["sample_complete"] = (
                not row.get("context_truncated") and decoded["captured_bytes"] == actual_size
            )
            decoded["truncated"] = (
                bool(row.get("context_truncated")) or decoded["captured_bytes"] < actual_size
            )
        rows.append(
            {
                "index": row.get("index"),
                "seq": row.get("seq"),
                "tick": row.get("tick"),
                "tid": row.get("tid"),
                "size": actual_size,
                "slot": row.get("packet_id"),
                "overflow": row.get("response"),
                "read_ptr": row.get("error_value"),
                "copies": row.get("copies"),
                "assign_size": row.get("assign_size"),
                "parent_view": row.get("parent_view"),
                "parent_size": row.get("parent_size"),
                "parent_read_ptr": row.get("parent_read_ptr"),
                "slice_hex": row.get("context_hex") or "",
                "before_hex": row.get("before_hex") or "",
                "after_hex": row.get("detail_hex") or "",
                "decoded": decoded,
                "verdict": slice_verdict(decoded),
            }
        )
    return rows
