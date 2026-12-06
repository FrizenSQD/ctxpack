"""Build a self-contained runnable Python zipapp (.pyz) for ctxpack."""

from __future__ import annotations

import argparse
import shutil
import tempfile
import zipapp
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_PKG = ROOT_DIR / "src" / "ctxpack"

ENTRYPOINT_TEMPLATE = '''"""Zipapp entrypoint for ctxpack."""

from ctxpack.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
'''


def _ignore_caches(_directory: str, entries: list[str]) -> set[str]:
    return {e for e in entries if e == "__pycache__" or e.endswith((".pyc", ".pyo"))}


def build_zipapp(output_path: Path) -> Path:
    """Package ``src/ctxpack`` into a compressed runnable ``.pyz`` archive."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ctxpack-zipapp-") as tmp:
        staging = Path(tmp) / "stage"
        staging.mkdir()
        shutil.copytree(SRC_PKG, staging / "ctxpack", ignore=_ignore_caches)
        (staging / "__main__.py").write_text(ENTRYPOINT_TEMPLATE, encoding="utf-8", newline="\n")
        zipapp.create_archive(
            source=staging,
            target=output_path,
            interpreter="/usr/bin/env python3",
            compressed=True,
        )
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a runnable ctxpack .pyz zipapp.")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT_DIR / "release-artifacts" / "ctxpack-v1.0.0.pyz",
        help="Destination path for the .pyz archive.",
    )
    args = parser.parse_args()
    built = build_zipapp(args.output)
    size = built.stat().st_size
    print(f"Built zipapp: {built} ({size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
