# CI and code analysis

## Workflows

- **`.github/workflows/ci.yml`**:
  - `secrets`: Gitleaks scan using `.gitleaks.toml`. On `push` and `pull_request` events, the pinned action scans the event-specific commit range (`fetch-depth: 0` ensures commit history is available for range diffs rather than scanning all older history on every PR).
  - `python`: Ruff lint/format, Bandit static security scan, `scripts/check_repository.py`, Node test runner with LCOV coverage for `scripts/release_gate.cjs`, and `pytest --cov-fail-under=90`.
  - `package`: Builds `dist/napper.zip` and `dist/SHA256SUMS` via `scripts/package_release.py` and verifies them with `scripts/check_repository.py --archive dist/napper.zip`.
  - `SonarQube scan`: Combines coverage artifacts, exports `coverage.xml`, and runs SonarCloud analysis with `-Dsonar.qualitygate.wait=true`.
- **`.github/workflows/validate.yml`**: Runs Home Assistant `hassfest` and `hacs/action` (integration category).
- **`.github/workflows/codeql.yml`**: Runs GitHub CodeQL (`security-extended`) for `python` and `actions`.
- **`.github/workflows/dependabot-automerge.yml`**: Enables squash auto-merge on non-draft Dependabot PRs without checking out PR code.
- **`.github/workflows/release.yml`**: Manual `workflow_dispatch` on `main` that verifies all required checks succeeded on the exact release commit via `scripts/release_gate.cjs` before creating/updating a draft GitHub Release with `napper.zip` and `SHA256SUMS`.

All third-party GitHub Actions are pinned to full commit SHAs.
