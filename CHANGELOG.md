# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- SonarCloud configuration (`sonar-project.properties`) and CI coverage upload (`>=90%` gate).
- Secret scanning (Gitleaks), CodeQL workflow, Dependabot configuration, and automated Dependabot auto-merge workflow.
- Deterministic HACS ZIP release packaging (`scripts/package_release.py`), repository integrity verification (`scripts/check_repository.py`), and draft release workflow with commit-level release gate (`scripts/release_gate.cjs`).
- Repository governance documents (`CONTRIBUTING.md`, `SECURITY.md`, `SUPPORT.md`, `CODE_OF_CONDUCT.md`), GitHub issue/PR templates, `.editorconfig`, `.gitattributes`, `.pre-commit-config.yaml`, and structured `docs/` guides.
- Expanded unit and integration test suite reaching >90% branch coverage.

## [0.1.1] - 2026-12-16

### Fixed
- Fetch active daily schedule predictions from `GET /today/{babyId}/{now}` instead of `GET /predict-schedule/{babyId}/{now}` so `next_nap`, `next_nap_end`, `next_nap_duration`, and `next_bedtime` match the Napper app timeline accurately.
- Derive `next_wake_window` from `last_awake` and `next_nap` when `previousWakeWindow` is absent from `/today`.

## [0.1.0] - 2026-12-16

### Added
- Initial release of `napper-ha` targeting Napper API v6.89.0.
- Email + OTP config flow, automatic token rotation and persistence, reauth flow, and polling interval options flow.
- Full baby-care entity surface across `binary_sensor`, `sensor`, `switch`, `select`, and optional `button` platforms.
- 32 `napper.*` actions covering sleep, naps, pauses, night wakings, nursing, bottles, solids, pumping, diapers, temperature, medicine, growth measurements, sleep cues, ongoing statuses, bedtime routine checklist, and log CRUD.
- Diagnostics with strict credential and family PII redaction.
- English and Brazilian Portuguese (`pt-BR`) translations and HACS/Home Assistant branding assets.
