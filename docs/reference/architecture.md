# Architecture

## Layer overview

- **`custom_components/napper/api/`**: Pure async HTTP client (`client.py`), typed domain models and wire codecs (`models.py`), and exception hierarchy (`exceptions.py`). Handles v6.89.0 headers, `text/plain` JSON decoding, locked token refresh with immediate persistence, and bounded HTTP 429/5xx retries.
- **`custom_components/napper/state.py`**: Pure, side-effect-free `TodayStore`-equivalent state derivation (`derive_baby_snapshot`) handling overnight `BED_TIME` anchoring (`startMinutesAfterMidnight`), midnight rollover via `logsPreviousDay` / `bedTimePreviousDay`, open pauses, night wakings, and daily aggregates.
- **`custom_components/napper/coordinator.py`**: Two-tier `DataUpdateCoordinator` combining fast polling (`/logs-by-day`, `/today`, `/statuses`) with fault-isolated 15-minute slow polling (`/schedule-alternatives`, `/sleep-patterns`, `/sleep-stats`, `/nap-transitions`, `/measurement`, `/sleep-cues`, `/routines`, `/routine-logs`, `/logs-summary`).
- **Platforms (`binary_sensor.py`, `sensor.py`, `switch.py`, `select.py`, `button.py`)**: Declarative entity descriptions bound to `BabySnapshot`.
- **`services.py`**: 32 domain actions with explicit target resolution for multi-baby accounts, strict timer guards, and immediate coordinator refreshes.

See [NAPPER-API.md](../NAPPER-API.md) for the full reverse-engineered Napper v6.89.0 REST contract.
