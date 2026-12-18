# Entities and actions

## Enabled by default

- **Binary sensors**: `sleeping`, `night_sleeping`, `day_mode`, `napping`, `nap_paused`, `night_waking`, `nursing`
- **Core sleep & schedule sensors**: `sleep_state`, `current_sleep_start`, `last_awake`, `next_nap`, `next_nap_end`, `next_nap_duration`, `next_wake_window`, `next_bedtime`, `scheduled_wake_up`
- **Latest event sensors**: `last_wake_up`, `last_bedtime`, `last_nap`, `last_night_waking`, `last_diaper`, `last_diaper_content`, `last_feeding`, `last_nursing`, `last_bottle`, `last_solids`, `last_temperature`, `last_medicine`
- **Daily total sensors**: `today_day_sleep_minutes`, `today_naps_count`, `today_night_wakings_count`, `today_diapers_count`, `today_bottle_total`
- **Switches**: ongoing baby statuses (`status_teething`, `status_fever`, `status_common_cold`, `status_upset_tummy`, `status_traveling`)
- **Select**: daily schedule alternative (`schedule_alternative`)

## Disabled by default (opt-in via Entity Registry)

- Per-type diaper timestamps (`last_wet_diaper`, `last_dry_diaper`, `last_dirty_diaper`, `last_mixed_diaper`)
- `last_pumping`, `today_solids_total`, `today_pumped_total`
- Growth measurements (`latest_weight`, `latest_height`, `latest_head_circumference`)
- `bedtime_routine_progress`, `average_day_sleep`, `average_night_sleep`, `average_naps_per_day`, `next_nap_transition`, `sleep_cues`
- 8 one-click sleep shortcut **buttons** (`start_nap`, `pause_resume_nap`, `end_nap`, `skip_next_nap`, `log_wake_up`, `log_bedtime`, `start_night_waking`, `end_night_waking`)

## Actions (`napper.*`)

All 32 actions are registered under the `napper` domain and documented in [services.yaml](../../custom_components/napper/services.yaml), covering sleep/nap/pause/night-waking timers, nursing timers, bottles, solids, pumping, diapers, temperature, medicine, growth measurements, sleep cues, baby statuses, bedtime routine items, and log updates/deletes/queries. For multi-baby accounts, pass `device_id` (or `baby_id`) to target a specific baby.
