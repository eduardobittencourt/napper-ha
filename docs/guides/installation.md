# Installation

## Requirements

- Home Assistant `2026.9.0` or newer
- A Napper account (owner or shared caregiver) using email OTP login

## Install via HACS (recommended)

1. Open **HACS** in Home Assistant.
2. Add `https://github.com/eduardobittencourt/napper-ha` as a custom repository with category **Integration**.
3. Search for **Napper** and install the latest published release.
4. Restart Home Assistant.
5. Go to **Settings -> Devices & services -> Add integration -> Napper**.

## Manual installation

1. Download `napper.zip` from the [GitHub Releases](https://github.com/eduardobittencourt/napper-ha/releases) page and verify its checksum against `SHA256SUMS`.
2. Extract its contents into `<config>/custom_components/napper/`.
3. Restart Home Assistant and add the **Napper** integration from the UI.

## Migrating from `ha-napper`

Remove the previous config entry and uninstall the old custom repository before installing `napper-ha`, since both use the `napper` domain. Core entity `unique_id` values and service names (`log_bedtime`, `log_wake_up`, `log_night_waking`, `delete_log`) were kept compatible where possible; review any dashboard cards referencing renamed sensors (`current_sleep_start`, `last_diaper`, `next_nap_duration`, `next_nap_end`).
