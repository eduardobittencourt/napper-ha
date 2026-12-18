"""Tests for repository verification and HACS release packaging scripts."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import check_repository, package_release


def test_check_repository_and_package_release(tmp_path: Path) -> None:
    manifest = check_repository.check_repository()
    assert manifest["domain"] == "napper"

    # Build and verify release artifacts inside an isolated temporary checkout.
    tmp_root = tmp_path / "repo"
    tmp_component = tmp_root / "custom_components" / "napper"
    shutil.copytree(
        package_release.COMPONENT,
        tmp_component,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    for extra in package_release.EXTRA_ROOT_FILES:
        shutil.copy2(package_release.ROOT / extra, tmp_root / extra)

    tmp_dist = tmp_root / "dist"
    with (
        patch.object(package_release, "ROOT", tmp_root),
        patch.object(package_release, "COMPONENT", tmp_component),
        patch.object(package_release, "DIST_DIR", tmp_dist),
        patch.object(check_repository, "ROOT", tmp_root),
        patch.object(check_repository, "COMPONENT", tmp_component),
    ):
        package_release.main()
        archive_path = tmp_dist / "napper.zip"
        assert archive_path.is_file()
        check_repository.check_archive(archive_path, manifest)

        with (
            patch.object(check_repository, "check_repository", return_value=manifest),
            patch.object(
                sys,
                "argv",
                ["check_repository.py", "--archive", str(archive_path)],
            ),
        ):
            check_repository.main()

    with patch.object(sys, "argv", ["check_repository.py"]):
        check_repository.main()


def test_check_repository_require_raises_system_exit() -> None:
    with pytest.raises(SystemExit, match="boom"):
        check_repository.require(False, "boom")
