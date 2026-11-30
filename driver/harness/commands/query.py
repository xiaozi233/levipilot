"""World-state queries: state, chat, entities, blocks, scan, inventory, slots."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..errors import ModProtocolError
from ._protocol import PipeMixinBase

# Names that can appear for water/lava blocks (source and flowing variants).
LIQUID_BLOCKS = frozenset(
    {"minecraft:water", "minecraft:flowing_water", "minecraft:lava", "minecraft:flowing_lava"}
)


def _item_options(damage: int | None, flight: int | None) -> dict[str, int]:
    """Build optional inventory-write fields without adding keys when omitted."""
    options: dict[str, int] = {}
    if damage is not None:
        options["damage"] = int(damage)
    if flight is not None:
        options["flight"] = int(flight)
    return options


class QueryCommands(PipeMixinBase):
    def chat_history(self, limit: int = 32) -> dict[str, Any]:
        """Read the client's retained chat messages, oldest first (at most 64).

        This is a snapshot, not a durable log. Each text is capped at 2047 UTF-8
        bytes and reports truncation; the game controls history retention.
        A menu request returns ok=False/reason=no_player; the mod ends an
        unserviced request after 2 seconds with reason=chat_history_timeout.
        """
        return self.request({"cmd": "chat_history", "limit": int(limit)}, "chat_history")

    def entities(self, radius: float = 16.0, limit: int = 64) -> dict[str, Any]:
        """List nearby entities within ``radius`` blocks.

        Each row exposes ``type`` (entity identifier), scalar ``x``/``y``/``z``
        coordinates, ``runtime_id``, ``yaw``, and ``pitch`` (there is no
        ``pos`` vector field). Teleport near distant coordinates before querying
        so targets remain inside ``radius``.
        """
        return self.request(
            {"cmd": "entities", "radius": float(radius), "limit": int(limit)}, "entities"
        )

    def blocks(self, positions: Iterable[Iterable[float]]) -> dict[str, Any]:
        return self.request({"cmd": "blocks", "positions": [list(p) for p in positions]}, "blocks")

    @staticmethod
    def _shift_aabb(box: Any, ox: float, oy: float, oz: float) -> Any:
        if not isinstance(box, dict):
            return box
        bmin = box.get("min")
        bmax = box.get("max")
        if (
            isinstance(bmin, list)
            and isinstance(bmax, list)
            and len(bmin) == 3
            and len(bmax) == 3
            and not box.get("empty", False)
        ):
            updated = dict(box)
            updated["min"] = [float(bmin[0]) - ox, float(bmin[1]) - oy, float(bmin[2]) - oz]
            updated["max"] = [float(bmax[0]) - ox, float(bmax[1]) - oy, float(bmax[2]) - oz]
            return updated
        return box

    def block_shapes(
        self,
        positions: Iterable[Iterable[float]],
        *,
        entity_mode: str = "none",
        relative: bool = False,
        timeout: float | None = 10.0,
    ) -> dict[str, Any]:
        """Inspect BlockType collision, multi-box, outline, visual, friction, and bounciness.

        Note: ``collision``, ``boxes``, ``outline``, and ``visual_in_world`` are
        returned in world coordinates by default (``visual`` is always
        block-local). Pass ``relative=True`` to subtract each block's
        ``pos`` ``(x, y, z)`` so boxes become block-local in ``[0, 1]``.
        """
        reply = self.request(
            {
                "cmd": "block_shapes",
                "positions": [list(p) for p in positions],
                "entity_mode": str(entity_mode),
            },
            "block_shapes",
            timeout=timeout,
        )
        if not relative:
            return reply
        blocks = reply.get("blocks")
        if not isinstance(blocks, list):
            return reply
        shifted_blocks: list[Any] = []
        for block in blocks:
            if not isinstance(block, dict):
                shifted_blocks.append(block)
                continue
            pos = block.get("pos")
            if not isinstance(pos, list) or len(pos) != 3:
                shifted_blocks.append(block)
                continue
            ox, oy, oz = float(pos[0]), float(pos[1]), float(pos[2])
            row = dict(block)
            for key in ("collision", "outline", "visual_in_world"):
                if key in row:
                    row[key] = self._shift_aabb(row[key], ox, oy, oz)
            if isinstance(row.get("boxes"), list):
                row["boxes"] = [self._shift_aabb(box, ox, oy, oz) for box in row["boxes"]]
            row["relative"] = True
            shifted_blocks.append(row)
        out = dict(reply)
        out["blocks"] = shifted_blocks
        out["relative"] = True
        return out

    def dump_block_collisions(
        self,
        filename: str = "block-collisions.jsonl",
        *,
        pos: Iterable[float] | None = None,
        include_air: bool = False,
        entity_mode: str = "none",
        timeout: float | None = 60.0,
    ) -> dict[str, Any]:
        """Dump every registered Block permutation's shapes and properties to <modDir>/<filename>."""
        payload: dict[str, Any] = {
            "cmd": "dump_block_collisions",
            "filename": str(filename),
            "include_air": bool(include_air),
            "entity_mode": str(entity_mode),
        }
        if pos is not None:
            payload["pos"] = [float(v) for v in pos]
        return self.request(payload, "block_collisions_dumped", timeout=timeout)

    def _read_state_word(self, addr: int, length: int = 4) -> int:
        reply = self.request(
            {"cmd": "probe", "addr": int(addr) + 288, "kind": "raw", "len": int(length)},
            "probe",
        )
        if not reply.get("ok"):
            raise ModProtocolError(f"block_state_word: {reply.get('reason', reply)}")
        return int.from_bytes(bytes(reply["vals"]["u8"][:length]), "little")

    def block_state_word(self, pos: Iterable[float], *, length: int = 4) -> int:
        """Read the block's packed state word (`Block+288`) as a little-endian int.

        Use this instead of `/testforblock ... ["liquid_depth"=N]` to inspect a
        liquid level: the command matches `liquid_depth` unreliably (a whole
        pool reported `=0`), while `+288` carries the real value in its low
        byte. `length` is capped at 8 by ``probe``.
        """
        row = self.blocks([pos])["blocks"][0]
        return self._read_state_word(int(row["addr"]), length)

    def liquid_depth(self, pos: Iterable[float]) -> int | None:
        """Return the liquid level (`0` source .. `7` thinnest) or ``None`` for non-liquids."""
        row = self.blocks([pos])["blocks"][0]
        if row.get("name") not in LIQUID_BLOCKS:
            return None
        return self._read_state_word(int(row["addr"]), 2) & 0xFF

    def scan(
        self,
        start: Iterable[float],
        end: Iterable[float],
        *,
        include_air: bool = False,
        limit: int = 4096,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Scan up to 32768 cells in batches of at most 512 per game tick.

        The result includes the first/last sampling tick; a moving world can
        change during the scan. The mod ends an unfinished scan after 10 s.
        """
        return self.request(
            {
                "cmd": "scan",
                "from": [int(v) for v in start],
                "to": [int(v) for v in end],
                "include_air": bool(include_air),
                "limit": int(limit),
            },
            "scan",
            timeout=timeout,
        )

    def entity(self, runtime_id: int) -> dict[str, Any]:
        return self.request({"cmd": "entity", "runtime_id": int(runtime_id)}, "entity_info")

    def attack_entity(self, runtime_id: int) -> dict[str, Any]:
        return self.request(
            {"cmd": "attack_entity", "runtime_id": int(runtime_id)}, "entity_attacked"
        )

    def interact_entity(self, runtime_id: int) -> dict[str, Any]:
        return self.request(
            {"cmd": "interact_entity", "runtime_id": int(runtime_id)}, "entity_interacted"
        )

    def look_at_entity(self, runtime_id: int) -> dict[str, Any]:
        return self.request(
            {"cmd": "look_at_entity", "runtime_id": int(runtime_id)}, "look_at_done"
        )

    def select_slot(self, slot: int) -> dict[str, Any]:
        return self.request({"cmd": "select_slot", "slot": int(slot)}, "select_slot_ok")

    def inventory(self) -> dict[str, Any]:
        """Inventory snapshot: slots, armor, offhand and selected slot.

        Up to 256 inventory slots; ``truncated`` reports text/slot limits.
        The mod ends unserviced requests after 2 s and rejects a busy slot.
        """
        return self.request({"cmd": "inventory"}, "inventory")

    def set_item(
        self,
        slot: int,
        item: str,
        *,
        count: int = 1,
        aux: int = 0,
        container: str = "inventory",
        damage: int | None = None,
        flight: int | None = None,
    ) -> dict[str, Any]:
        """Set one slot. ``count=0`` clears it. container: inventory/armor/offhand."""
        message: dict[str, Any] = {
            "cmd": "set_item",
            "slot": int(slot),
            "item": item,
            "count": int(count),
            "aux": int(aux),
            "container": container,
            **_item_options(damage, flight),
        }
        return self.request(message, "inventory_set")

    def give(
        self,
        item: str,
        *,
        count: int = 1,
        aux: int = 0,
        damage: int | None = None,
        flight: int | None = None,
    ) -> dict[str, Any]:
        message: dict[str, Any] = {
            "cmd": "give",
            "item": item,
            "count": int(count),
            "aux": int(aux),
            **_item_options(damage, flight),
        }
        return self.request(message, "inventory_given")

    def equip(self, target: str, *, slot: int = -1) -> dict[str, Any]:
        """Move an inventory stack into a worn slot (armor/offhand).

        ``target``: head/torso/legs/feet/offhand; ``slot`` defaults to the
        selected hotbar slot. The stack is copied, so enchantments applied
        while the item was held (``/enchant``) survive the transfer, and the
        source slot is cleared.
        """
        return self.request(
            {"cmd": "equip", "target": target, "slot": int(slot)},
            "equip_done",
        )

    def clear_item(self, slot: int, *, container: str = "inventory") -> dict[str, Any]:
        return self.request(
            {"cmd": "clear_item", "slot": int(slot), "container": container},
            "inventory_set",
        )

    def clear_inventory(self) -> dict[str, Any]:
        return self.request({"cmd": "clear_inventory"}, "inventory_cleared")

    def checkpoint_save(self, name: str) -> dict[str, Any]:
        return self.request({"cmd": "checkpoint_save", "name": name}, "checkpoint_saved")

    def checkpoint_load(self, name: str, timeout: float | None = None) -> dict[str, Any]:
        return self.request(
            {"cmd": "checkpoint_load", "name": name},
            "checkpoint_loaded",
            timeout=timeout,
        )

    def checkpoint_list(self) -> dict[str, Any]:
        return self.request({"cmd": "checkpoint_list"}, "checkpoint_list")

    def checkpoint_delete(self, name: str) -> dict[str, Any]:
        return self.request({"cmd": "checkpoint_delete", "name": name}, "checkpoint_deleted")
