"""Validate Round 2 static bounce evidence directly against the version PE image."""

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
        assert image.read(0x14EA350B0, 4) == bytes.fromhex("1a d7 a3 3d")
        checks += 1

        def text(va: int, count: int) -> str:
            return "\n".join(image.disassemble(va, count)).lower()

        getter = text(0x142E01090, 120)
        assert "0x48c5d5fe" in getter
        checks += 1
        caller = text(0x142E0C510, 420)
        assert "call 0x142e01090" in caller
        assert "shl edx, 3" in caller
        checks += 2

        correction = text(0x142E0BE70, 120)
        for needle in ("sqrtss", "mulss xmm6, xmm8", "[r9 + 0x1c]"):
            assert needle in correction, needle
            checks += 1

        removal = text(0x142E0CF70, 40)
        assert "[rsi + 0x28]" in removal and "[rsi + 0x20]" in removal
        checks += 1

        consumer = text(0x149042AF0, 100)
        assert consumer.count("addss") >= 3
        assert "[rdx + r8*4 + 0x1c]" in consumer
        checks += 2

        jump = text(0x1495E9200, 190)
        assert "maxss xmm0, dword ptr [r12 + 0x1c]" in jump
        assert "0x14e85af30" in jump  # 0.42f
        checks += 2
    finally:
        image.close()
    print(f"validated {checks} Round 2 static evidence anchors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
