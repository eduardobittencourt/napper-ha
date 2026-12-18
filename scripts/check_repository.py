#!/usr/bin/env python3
"""Check public documentation, branding, metadata, and HACS release archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import tomllib
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "napper"
MANIFEST_NAME = "manifest.json"
EXTRA_ROOT_FILES = ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md")
REQUIRED = (
    "README.md",
    "CHANGELOG.md",
    "LICENSE",
    "NOTICE",
    "THIRD_PARTY_NOTICES.md",
    "SECURITY.md",
    "SUPPORT.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "AGENTS.md",
    "sonar-project.properties",
    ".coderabbit.yaml",
    ".gitleaks.toml",
    ".github/CODEOWNERS",
    ".github/FUNDING.yml",
    ".github/dependabot.yml",
    ".github/PULL_REQUEST_TEMPLATE.md",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
    ".github/workflows/ci.yml",
    ".github/workflows/validate.yml",
    ".github/workflows/release.yml",
    ".github/workflows/dependabot-automerge.yml",
    ".github/workflows/codeql.yml",
    "docs/README.md",
    "docs/NAPPER-API.md",
    "docs/guides/overview.pt-BR.md",
    "docs/guides/installation.md",
    "docs/guides/configuration.md",
    "docs/guides/entities.md",
    "docs/guides/troubleshooting.md",
    "docs/reference/architecture.md",
    "docs/reference/security.md",
    "docs/reference/branding.md",
    "docs/development/testing.md",
    "docs/development/releasing.md",
    "docs/development/ci.md",
)


def require(condition: bool, message: str) -> None:
    """Exit with an error message when a repository check fails."""
    if not condition:
        raise SystemExit(message)


def check_repository() -> dict[str, object]:
    """Validate public docs, links, version parity, HACS config, and brand PNGs."""
    for name in REQUIRED:
        require((ROOT / name).is_file(), f"Missing public file: {name}")

    documents = [ROOT / name for name in REQUIRED if name.endswith(".md")]
    documents.append(COMPONENT / "BRAND_ASSETS.md")
    for path in documents:
        text = path.read_text(encoding="utf-8")
        links = [
            body.split(maxsplit=1)[0]
            for body in re.findall(r"\]\(([^)]*)\)", text)
            if body.strip()
        ]
        links.extend(re.findall(r'<img\b[^>]*\bsrc="([^"]+)"', text))
        for link in links:
            url = urlsplit(link.strip("<>"))
            if url.scheme or url.netloc or not url.path:
                continue
            target = (path.parent / unquote(url.path)).resolve()
            require(
                target.is_relative_to(ROOT) and target.exists(),
                f"Broken relative link in {path.relative_to(ROOT)}: {link}",
            )

    manifest = json.loads((COMPONENT / MANIFEST_NAME).read_text(encoding="utf-8"))
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    require(manifest["version"] == project["version"], "Release versions differ")
    require(
        f'VERSION = "{manifest["version"]}"'
        in (COMPONENT / "__init__.py").read_text(encoding="utf-8"),
        "Runtime version differs from manifest",
    )

    integrations = [
        p
        for p in (ROOT / "custom_components").iterdir()
        if (p / MANIFEST_NAME).exists()
    ]
    require(
        integrations == [COMPONENT],
        "HACS repository must contain exactly one integration",
    )
    catalog_manifests = list((ROOT / "custom_components").rglob("*manifest.json"))
    require(
        catalog_manifests == [COMPONENT / MANIFEST_NAME],
        "HACS catalog discovery must find only the integration manifest",
    )
    require(
        manifest["domain"] == COMPONENT.name,
        "Integration domain differs from its directory",
    )
    require(
        bool(hacs.get("zip_release")) and hacs.get("filename") == "napper.zip",
        "HACS release ZIP configuration is incorrect",
    )
    require(
        bool(hacs.get("hide_default_branch")),
        "Development branch must not bypass release assets",
    )
    require(
        bool(
            manifest.get("codeowners")
            and manifest.get("issue_tracker")
            and manifest.get("documentation")
        ),
        "Missing integration support metadata",
    )

    for name, expected in {
        "icon.png": (256, 256),
        "icon@2x.png": (512, 512),
    }.items():
        data = (COMPONENT / "brand" / name).read_bytes()
        require(
            data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR",
            f"Invalid PNG: {name}",
        )
        require(
            struct.unpack(">II", data[16:24]) == expected,
            f"Unexpected brand dimensions: {name}",
        )
    return manifest


def check_archive(path: Path, manifest: dict[str, object]) -> None:
    """Inspect dist/napper.zip without trusting caller paths or sizes."""
    release_directory = ROOT.resolve() / "dist"
    require(
        release_directory.resolve() == release_directory,
        "Release directory must not be a symlink",
    )
    archive_path = release_directory / "napper.zip"
    require(
        path.resolve() == archive_path,
        "Archive must be the repository's dist/napper.zip",
    )
    expected = {
        p.relative_to(COMPONENT).as_posix(): p
        for p in COMPONENT.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    }
    expected.update({name: ROOT / name for name in EXTRA_ROOT_FILES})
    contents = {name: source.read_bytes() for name, source in expected.items()}
    maximum_size = sum(map(len, contents.values())) + 65536 + 2048 * len(contents)
    require(archive_path.is_file(), "Archive must be a regular file")
    require(
        archive_path.stat().st_size <= maximum_size,
        "Archive exceeds the release size limit",
    )

    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), "Archive has duplicate entries")
        for name in names:
            member = PurePosixPath(name)
            require(
                not member.is_absolute()
                and ".." not in member.parts
                and "\\" not in name,
                f"Unsafe archive path: {name}",
            )
        require(
            set(names) == set(expected),
            "Archive files differ from the reviewed integration",
        )
        for name, content in contents.items():
            require(
                archive.getinfo(name).file_size == len(content),
                f"Archive member size differs: {name}",
            )
            with archive.open(name) as member:
                require(
                    member.read(len(content) + 1) == content,
                    f"Archive content differs: {name}",
                )
        require(
            json.loads(contents[MANIFEST_NAME]) == manifest, "Archive manifest differs"
        )

    with archive_path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    sums = f"{digest}  {archive_path.name}\n"
    checksum = release_directory / "SHA256SUMS"
    require(
        checksum.resolve() == checksum,
        "Published archive checksum must not be a symlink",
    )
    require(checksum.is_file(), "Published archive checksum must be a regular file")
    expected_sum = sums.encode("utf-8")
    with checksum.open("rb") as stream:
        require(
            stream.read(len(expected_sum) + 1) == expected_sum,
            "Published archive checksum differs",
        )


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--archive",
        type=Path,
        help="Validate dist/napper.zip in this repository",
    )
    args = parser.parse_args()
    manifest = check_repository()
    if args.archive:
        check_archive(args.archive, manifest)
    print(
        f"Public repository checks passed for {manifest['version']}"
        + ("; HACS ZIP verified" if args.archive else "")
    )


if __name__ == "__main__":
    main()
