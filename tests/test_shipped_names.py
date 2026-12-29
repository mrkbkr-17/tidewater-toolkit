"""The shipped code never names the internal work queue (decided 2026-12-22): no file under src/ holds it, in any case."""

from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
WORDS = ("in" + "let", "l" + "lq")


def test_no_shipped_file_names_the_work_queue():
    found = []
    for path in sorted(SRC.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        text = path.read_bytes().decode("utf-8", "replace").lower()
        found += [f"{path.relative_to(SRC)}: {word}" for word in WORDS if word in text or word in path.name.lower()]
    assert found == [], found
