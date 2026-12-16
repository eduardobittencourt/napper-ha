"""Diagnostics support for Napper with strict PII and credential redaction."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import NapperConfigEntry
from .const import (
    CONF_DEVICE_ID,
    CONF_EMAIL,
    CONF_ID_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
)

TO_REDACT = {
    CONF_EMAIL,
    CONF_ID_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    CONF_DEVICE_ID,
    "id",
    "baby_id",
    "name",
    "comment",
    "medicine_name",
    "email",
    "photo",
    "birthday",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: NapperConfigEntry,
) -> dict[str, Any]:
    """Return redacted diagnostics for a Napper config entry."""
    coordinator = entry.runtime_data
    babies_summary: list[dict[str, Any]] = []

    if coordinator.data:
        for idx, snap in enumerate(coordinator.data.values(), start=1):
            babies_summary.append(
                {
                    "baby_index": idx,
                    "is_owner": snap.baby.is_owner,
                    "use_autopilot": snap.baby.use_autopilot,
                    "sleep_state": snap.sleep_state,
                    "is_daymode": snap.is_daymode,
                    "is_asleep": snap.is_asleep,
                    "logs_today_count": len(snap.logs_today),
                    "logs_previous_day_count": len(snap.logs_previous_day),
                    "schedule_items_count": len(snap.schedule_items),
                    "active_statuses": [
                        st.category for st in snap.statuses if st.end is None
                    ],
                    "schedule_alternatives": [
                        alt.type for alt in snap.slow.schedule_alternatives
                    ],
                    "has_open_nap": snap.open_nap is not None,
                    "has_open_night_waking": snap.open_night_waking is not None,
                    "has_open_nursing": snap.open_nursing is not None,
                    "today_naps_count": snap.today_naps_count,
                    "today_diapers_count": snap.today_diapers_count,
                }
            )

    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "babies_count": len(babies_summary),
        "babies": babies_summary,
    }
