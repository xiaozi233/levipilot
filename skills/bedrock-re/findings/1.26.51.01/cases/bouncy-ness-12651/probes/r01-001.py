from pathlib import Path

root = Path(__file__).resolve().parents[1]
checks = {
    "out/bouncy-static-gravity-correction-142E0BE70.txt": [
        "0x142e0bf75",
        "0x142e0c01b",
    ],
    "out/bouncy-static-sneak-worker-14B190950.txt": [
        "0x14b190a30",
        "0x14b190a61",
    ],
    "out/bouncy-static-compute-rest-148B69440.txt": [
        "0x148b69528",
        "0x148b695d2",
        "0x148b6972e",
    ],
    "out/bouncy-static-gather-1431C3049.txt": [
        "0x1431c30b8",
        "0x1431c30c3",
        "0x1431c3107",
    ],
    "out/bouncy-static-gather-1431C324A-cache.txt": [
        "0x1431c324a",
        "0x1431c32b0",
    ],
}
for rel, needles in checks.items():
    text = (root / rel).read_text(encoding="utf-8")
    for needle in needles:
        assert needle in text, (rel, needle)
print(f"validated {sum(len(v) for v in checks.values())} static evidence anchors")
