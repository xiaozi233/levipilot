"""Validate the Round 2 wall-glitch fetch chain directly against the PE image."""

from __future__ import annotations

import struct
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
        assert struct.unpack("<Q", image.read(0x14E855590, 8))[0] == 0x142D882D0
        assert struct.unpack("<Q", image.read(0x14EAACE20, 8))[0] == 0x143182E50
        checks += 2

        def text(va: int, count: int) -> str:
            return "\n".join(image.disassemble(va, count)).lower()

        wrapper = text(0x142D882D0, 80)
        assert "call 0x142d883c0" in wrapper
        checks += 1
        core = text(0x142D883C0, 1400)
        assert "0x142d88c88" in core or "0x142d88c" in core
        checks += 1
        provider = text(0x149638690, 220)
        assert provider.count("ucomiss") >= 6
        checks += 1
        fallback = text(0x143182E50, 260)
        assert fallback.count("ucomiss") >= 6
        checks += 1
        gather = text(0x1431C2F50, 1100)
        assert "add qword ptr [r13 + 0x60], 0x18" in gather
        assert "0x1431c34d9" in gather
        checks += 2
    finally:
        image.close()
    print(f"validated {checks} Round 2 glitch static evidence anchors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
