# Releasing

1. Update the version consistently in:
   - `custom_components/napper/manifest.json`
   - `custom_components/napper/__init__.py` (`VERSION`)
   - `pyproject.toml` (`[project].version`)
2. Move release notes from `[Unreleased]` into a dated section in `CHANGELOG.md`.
3. Open a pull request to `main` and wait for all required checks (`CI`, `HACS`, `Hassfest`, `CodeQL`, `SonarQube scan`, `CodeRabbit`) to pass before merging.
4. After `main` checks are green on the release commit, trigger **Release integration** (`.github/workflows/release.yml`) from GitHub Actions on `main`.
5. Review the generated draft release (`napper.zip`, `SHA256SUMS`, and release notes) and publish it. Version tags (`v*`) are protected against deletion and force updates.
