"""Validate Round 2 E14 registration/order evidence directly against the PE image."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[7]
for entry in (str(ROOT), str(ROOT / "driver")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import pe_map  # noqa: E402


def main() -> int:
    image = pe_map.PeImage(Path(pe_map.default_exe()))
    checks = 0
    try:

        def text(va: int, count: int) -> str:
            return "\n".join(image.disassemble(va, count)).lower()

        setup = text(0x146822800, 4200)
        ordered = ("0x146823ef1", "0x14682655b", "0x1468265a3", "0x1468265af")
        positions = [setup.index(needle) for needle in ordered]
        assert positions == sorted(positions)
        checks += 1

        gravity = text(0x142DE36A0, 1900)
        gravity_order = ("0x142de46e0", "0x142de48ae", "0x142de4a85", "0x142de4c45")
        gravity_positions = [gravity.index(needle) for needle in gravity_order]
        assert gravity_positions == sorted(gravity_positions)
        checks += 1

        foreach = text(0x1425C6CF0, 140)
        assert "+ 0x38" in foreach
        walk = text(0x1425C82D0, 180)
        assert "add rsi, 4" in walk
        main_pass = text(0x1463B0B00, 140)
        assert "0x151db9e14" in main_pass
        checks += 3

        jump = text(0x1495E9200, 190)
        assert "maxss xmm0, dword ptr [r12 + 0x1c]" in jump
        checks += 1
    finally:
        image.close()
    print(f"validated {checks} Round 2 schedule static evidence anchors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
