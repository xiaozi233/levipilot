"""Validate ResetVerticalVelocity and the closed bounce formula against the PE image."""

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

        registration = text(0x14681AC20, 1700)
        ordered = ("0x14681b820", "0x148b5de50", "0x147cb7270", "0x149025100")
        positions = [registration.index(needle) for needle in ordered]
        assert positions == sorted(positions)
        checks += 1

        leaf = text(0x147CD7160, 12)
        assert "mov dword ptr [rdx + 0x1c], 0" in leaf
        checks += 1
        view = text(0x147CD6EB0, 180)
        assert "0x4c8f7288c6a02a9a" in view and "0x1b5d5238" in view
        checks += 2

        finalize = text(0x1463B39A0, 420)
        assert "0xc6a02a9a" in finalize
        assert "0x1463b3d1d" in finalize
        checks += 2

        consumer = text(0x1490426E0, 20)
        assert "addss xmm0, dword ptr [r8 + 0x1c]" in consumer
        checks += 1
    finally:
        image.close()
    print(f"validated {checks} Round 2 reset/formula static evidence anchors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
