"""Split the test files into parts for the CI (#202): ``python tools/test_shard.py <part> <parts>``.

The files are the ``test_*.py`` under the pytest ``testpaths`` of ``pyproject.toml``. They are packed
by size (a stand-in for their weight), the largest first, each into the lightest part, so the split
is the same on every run and every file is in exactly one part. ``--check <parts>`` verifies that.
The part's files are printed one per line, for ``pytest $(python tools/test_shard.py 1 2)``.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_files() -> list[Path]:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    files: set[Path] = set()
    for pattern in config["tool"]["pytest"]["ini_options"]["testpaths"]:
        for folder in ROOT.glob(pattern):
            files.update(path for path in folder.rglob("test_*.py") if "var" not in path.parts)
    return sorted(files)


def split(parts: int) -> list[list[Path]]:
    buckets: list[list[Path]] = [[] for _ in range(parts)]
    weights = [0] * parts
    for path in sorted(test_files(), key=lambda item: (-item.stat().st_size, item.as_posix())):
        lightest = weights.index(min(weights))
        buckets[lightest].append(path)
        weights[lightest] += path.stat().st_size
    return [sorted(bucket) for bucket in buckets]


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "--check" and argv[1].isdigit() and int(argv[1]) >= 1:
        buckets = split(int(argv[1]))
        listed = [path for bucket in buckets for path in bucket]
        if sorted(listed) != test_files() or len(listed) != len(set(listed)):
            print("As partes não cobrem a coleção uma vez só.", file=sys.stderr)
            return 1
        for number, bucket in enumerate(buckets, start=1):
            print(f"parte {number}: {len(bucket)} arquivos")
        return 0
    if len(argv) != 2 or not all(value.isdigit() for value in argv) or not 1 <= int(argv[0]) <= int(argv[1]):
        print("Uso: python tools/test_shard.py <parte> <partes> | --check <partes>", file=sys.stderr)
        return 2
    for path in split(int(argv[1]))[int(argv[0]) - 1]:
        print(path.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
