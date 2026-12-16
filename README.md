<p align="center">
  <img src="custom_components/napper/brand/icon.png" alt="Napper" width="128" height="128" />
</p>

<h1 align="center">Napper for Home Assistant</h1>

<p align="center">Unofficial Home Assistant custom integration for the <strong>Napper</strong> baby tracking app, built from the Napper <code>6.89.0</code> API contract with multi-baby read and write support.</p>

<p align="center">
  <a href="https://github.com/eduardobittencourt/napper-ha/actions/workflows/ci.yml"><img src="https://github.com/eduardobittencourt/napper-ha/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/eduardobittencourt/napper-ha/actions/workflows/validate.yml"><img src="https://github.com/eduardobittencourt/napper-ha/actions/workflows/validate.yml/badge.svg" alt="HACS validation" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License MIT" /></a>
</p>

> [!IMPORTANT]
> **Unofficial integration — no affiliation:** This is an independent community
> project with **no relationship, affiliation, authorization, or endorsement**
> from **Napper AB** or the official Napper app. It communicates with Napper's
> private REST API and may require updates if the mobile app changes its
> protocol.

## Features

- **1:1 Sleep State Machine:** Accurately derives `awake`, `napping`, `nap_paused`, `night_sleeping`, and `night_waking` across midnight rollovers using `/logs-by-day` (including `bedTimePreviousDay`, `openLogsPreviousDay`, pauses, and `skipped` naps).
- **Schedule & Wake Windows:** Next nap, expected end time, expected duration, **next wake window (`previousWakeWindow`)**, next bedtime, scheduled wake up, and daily schedule alternatives (`select`).
- **Complete Baby Care Tracking:** Sleep, night wakings, diapers (`DRY`/`WET`/`DIRTY`/`MIXED` + weight), nursing (left/right side + pause/resume/switch), bottles (`FORMULA`/`BREAST_MILK`/`OTHER`), solids, pumping, temperature, medicine (`medicineName`), growth measurements, bedtime routine checklist, sleep cues, and ongoing baby statuses (`switch`).
- **Optional 1-Click Shortcuts:** Shortcut `button` entities for sleep and night-waking actions (disabled by default to avoid accidental taps; enable only the ones you want).
- **Multi-Baby & Shared Caregiver Safe:** Creates one Home Assistant device per baby in the account and handles shared caregiver (`isOwner: false`) profiles cleanly.
- **Two-Cadence Cloud Polling:** Fast polling (default `60s`, configurable `30–3600s`) for live state/schedule/statuses and slow polling (`15 min`) for patterns, growth, routines, and transitions.
- **Resilient Auth & Writes:** Email + OTP login, locked atomic token refresh, `429` rate-limit backoff, URL-encoded comments, post-midnight `BED_TIME` anchoring, and PII-redacted diagnostics.

## Installation (HACS)

1. Open **HACS → Integrations → ⋮ → Custom repositories**.
2. Add `https://github.com/eduardobittencourt/napper-ha` as type **Integration**.
3. Install **Napper** and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration → Napper**, enter your email, and confirm the OTP code.

## Development

```bash
uv venv .venv
source .venv/bin/activate
ruff check .
ruff format --check .
bandit -r custom_components/napper
pytest
```

See [docs/NAPPER-API.md](docs/NAPPER-API.md) for the documented API contract.

## Trademarks & Legal Notices

**Napper** and the Napper app icon are trademarks and artwork of **Napper AB**
and their respective owners. The icon files in `custom_components/napper/brand/`
are excluded from this repository's MIT software license and are included solely
for product identification. This project is not affiliated with, endorsed by, or
connected to Napper AB or Home Assistant.

See [NOTICE](NOTICE), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), and
[custom_components/napper/BRAND_ASSETS.md](custom_components/napper/BRAND_ASSETS.md)
for full provenance and notices.
