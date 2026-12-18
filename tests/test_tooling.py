"""Tests for repository verification and HACS release packaging scripts."""

from __future__ import annotations

import shutil
import sys
from unittest.mock import patch

import pytest

from scripts import check_repository, package_release


def test_check_repository_and_package_release() -> None:
    manifest = check_repository.check_repository()
    assert manifest["domain"] == "napper"

    dist_dir = package_release.DIST_DIR
    existed = dist_dir.exists()
    try:
        package_release.main()
        archive_path = dist_dir / "napper.zip"
        assert archive_path.is_file()
        check_repository.check_archive(archive_path, manifest)

        with patch.object(
            sys,
            "argv",
            ["check_repository.py", "--archive", str(archive_path)],
        ):
            check_repository.main()

        with patch.object(sys, "argv", ["check_repository.py"]):
            check_repository.main()
    finally:
        if not existed and dist_dir.exists():
            shutil.rmtree(dist_dir)


def test_check_repository_require_raises_system_exit() -> None:
    with pytest.raises(SystemExit, match="boom"):
        check_repository.require(False, "boom")
