#!/usr/bin/env python3
"""Build a deterministic HACS ZIP archive and its SHA-256 checksum."""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "napper"
EXTRA_ROOT_FILES = ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md")


def build_archive(output_dir: Path) -> Path:
    """Create dist/napper.zip and dist/SHA256SUMS deterministically."""
    version = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))[
        "version"
    ]
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / "napper.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        files = {
            path.relative_to(COMPONENT).as_posix(): path
            for path in COMPONENT.rglob("*")
            if path.is_file()
            and "__pycache__" not in path.parts
            and path.suffix != ".pyc"
        }
        files.update({name: ROOT / name for name in EXTRA_ROOT_FILES})
        for relative, path in sorted(files.items()):
            zip_info = zipfile.ZipInfo(relative, date_time=(2026, 1, 1, 0, 0, 0))
            zip_info.compress_type = zipfile.ZIP_DEFLATED
            zip_info.external_attr = 0o644 << 16
            archive.writestr(zip_info, path.read_bytes())
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (output_dir / "SHA256SUMS").write_text(
        f"{digest}  {target.name}\n",
        encoding="utf-8",
    )
    print(f"Prepared v{version}: HACS archive and checksum")
    return target


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    build_archive(args.output)


if __name__ == "__main__":
    main()
