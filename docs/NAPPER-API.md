# Napper Unofficial API Reference (v6.89.0)

> This documentation describes the private REST API used by the Napper mobile app (verified against app version `6.89.0` on December 16, 2026). Napper provides no official public API; schemas and endpoints may change with future app updates.

## Base URL & Transport

- **Base URL:** `https://api.napper.app`
- **Protocol:** REST over HTTPS (no WebSocket/SSE channel). Mobile clients receive silent push notifications to invalidate caches and fall back to polling.
- **Content-Type quirk:** Most endpoints return `Content-Type: text/plain; charset=utf-8` with a JSON payload in the response body. Responses must be read as text and parsed with `json.loads`.

### Standard Request Headers

```text
Authorization: Bearer <idToken>
Content-Type: application/json
source: APP
version: 6.89.0
native-version: 6.89.0
device: <stable-uuid>
platform: android
language: en
locale: en-US
local-timestamp: <ISO-8601 timestamp with local timezone offset>
```

## Authentication

Napper uses passwordless email OTP authentication:

| Method | Path | Body / Notes |
| --- | --- | --- |
| `POST` | `/auth/send-otp` | `{"email", "useDeviceId": false, "source": "APP", "language": "en"}` |
| `POST` | `/auth/email-login` | `{"email", "otp", "useDeviceId": false}` → returns `item.idToken` and `item.refreshToken` |
| `POST` | `/auth/refresh-token` | `{"idToken", "refreshToken"}` → rotates both tokens; old refresh token is invalidated |
| `GET` | `/auth/device-status` | Returns `{"item": {"status": "active"}}` |
| `POST` | `/auth/signout` | `{"refreshToken"}` |

## Core Baby Care Endpoints

### Babies & Caretakers

- `GET /babies` — lists all babies visible to the account (`id`, `name`, `gender`, `birthday`, `isOwner`, `isNursing`, `useAutopilot`, `useDesiredBedtime`, `selectedNumOfNaps`, `bedTimeRange`, `allowCatNapPreference`, `allowNapRemovalPreference`, `premiumEntitlement`, `premiumExpirationDate`).
- `PUT /babies/{babyId}` — updates baby profile and sleep preferences.
- `GET /babies/{babyId}/caretakers` — lists caretakers.
- `GET /babies/{babyId}/caregiver-passes` — owner-only (`isOwner: true`; returns `401` for shared caregivers).

### Logs & History

- `GET /logs-by-day/{babyId}/{YYYY-MM-DD}` — returns `item.logs`, `item.logsPreviousDay`, `item.openLogsPreviousDay`, `item.bedTimePreviousDay`, `item.latestWakingPreviousDay`, `item.nightWakingsPreviousDay`.
- `GET /today/{babyId}/{isoTimestamp}` — returns `item.logs` and `item.scheduleItems`.
- `GET /logs-between-days/{babyId}/{fromYYYYMMDD}/{toYYYYMMDD}` — inclusive range (`items`).
- `GET /days-with-logs/{babyId}?from=YYYY-MM-DD&to=YYYY-MM-DD` — days with data (`items`).
- `GET /logs-summary/{babyId}` — aggregate counters and `perCategory`.
- `PUT /logs/{babyId}` — creates or replaces a log entry (idempotent by `id`).
- `DELETE /logs/{babyId}/{logId}` — deletes a log entry; optional `?cascadeNightWakings=true`.

### Schedule, Sleep Patterns & Stats

- `GET /predict-schedule/{babyId}/{isoTimestamp}` — returns `item.scheduleItems` with `type`, `time`, `duration`, `napNumber`, `completed`, and `previousWakeWindow` (minutes).
- `GET /schedule-alternatives/{babyId}/{YYYY-MM-DD}` — daily schedule alternatives (`items`).
- `POST /schedule-alternatives/{babyId}/{YYYY-MM-DD}` — selects an alternative (`{"type": ...}`).
- `GET /sleep-patterns-v2/{babyId}/{isPremium}` — sleep averages, `bedTimeRange`, `numberOfNapsForBaby`, and personal/average schedules.
- `GET /babies/{babyId}/sleep-stats/{YYYY-MM-DD}` — 16-day sleep completion statistics.
- `GET /babies/{babyId}/nap-transitions` — upcoming and past nap transition windows.

### Growth, Statuses, Routines & Sleep Cues

- `GET /babies/{babyId}/measurement` / `PUT` / `DELETE /babies/{babyId}/measurement/{dateOfMeasurement}` — `weight`, `height`, `headCircumference`.
- `GET /babies/{babyId}/statuses` / `PUT` / `DELETE /babies/{babyId}/statuses/{category}/{id}` — ongoing baby statuses (`TEETHING`, `TRAVELING`, `UPSET_TUMMY`, `COMMON_COLD`, `FEVER`).
- `GET /babies/{babyId}/routines` / `PUT /babies/{babyId}/routines/{type}` — bedtime routine configuration.
- `GET /babies/{babyId}/routine-logs/{YYYY-MM-DD}` / `PUT /babies/{babyId}/routine-logs/{type}/{YYYY-MM-DD}` — daily bedtime routine checklist.
- `GET /babies/{babyId}/sleep-cues` / `PUT /babies/{babyId}/sleep-cues` — baby sleep cues.

## Log Write Contract & Business Rules

1. **ID format:**
   - `WOKE_UP` and `BED_TIME`: `LOG_<YYYY-MM-DD>_<CATEGORY>` (at most one per day; overwrites on repeat `PUT`).
   - All other categories: `LOG_<uuid4>_<CATEGORY>`.
2. **Comments:** URL percent-encoded on write (`quote(text, safe="")`) and decoded on read (`unquote`).
3. **Post-midnight `BED_TIME`:** If `start.hour < 12`, `start` is anchored at `23:59:59.999` of the previous day and `startMinutesAfterMidnight` stores elapsed minutes after midnight. On read, reconstruct `start + timedelta(minutes=startMinutesAfterMidnight, milliseconds=1)`.
4. **Nursing duration units:** `breastLeftMinutes` and `breastRightMinutes` are wire-encoded in **seconds**.
5. **Medicine:** Supports dedicated `medicineName` field alongside `comment`.
6. **Skipped naps:** Skipped naps are stored as `NAP` entries with `skipped: true` and must be excluded from active sleep and last-nap calculations.
7. **Official sleep state derivation (`TodayStore`):**
   - `is_daymode = (woke_up and not bed_time) or (not bed_time_prev and not bed_time and woke_up_prev)`
   - When `not is_daymode`: sleeping unless an open `NIGHT_WAKING` exists.
   - When `is_daymode`: sleeping only if an open `NAP` exists with no open pause (`p.end is None`).
