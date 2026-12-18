"""Tests for repository verification and HACS release packaging scripts."""

from __future__ import annotations

import shutil
from pathlib import Path

from scripts import check_repository, package_release


def test_check_repository_and_package_release(tmp_path: Path) -> None:
    manifest = check_repository.check_repository()
    assert manifest["domain"] == "napper"

    dist_dir = check_repository.ROOT / "dist"
    existed = dist_dir.exists()
    try:
        archive_path = package_release.build_archive(dist_dir)
        assert archive_path.is_file()
        check_repository.check_archive(archive_path, manifest)
    finally:
        if not existed and dist_dir.exists():
            shutil.rmtree(dist_dir)
