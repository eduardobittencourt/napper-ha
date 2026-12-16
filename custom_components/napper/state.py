"""Pure baby state derivation matching Napper TodayStore v6.89.0."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .api.models import (
    Baby,
    BabyStatus,
    LogEntry,
    LogsByDay,
    ScheduleAlternative,
    ScheduleItem,
)
from .const import (
    BOTTLE_BREAST_MILK,
    BOTTLE_FORMULA,
    BOTTLE_OTHER,
    DIAPER_DIRTY,
    DIAPER_DRY,
    DIAPER_MIXED,
    DIAPER_WET,
    LOG_CATEGORY_BED_TIME,
    LOG_CATEGORY_BOTTLE,
    LOG_CATEGORY_CHANGED_DIAPER,
    LOG_CATEGORY_MEDICINE,
    LOG_CATEGORY_NAP,
    LOG_CATEGORY_NIGHT_WAKING,
    LOG_CATEGORY_NURSING,
    LOG_CATEGORY_PUMPING,
    LOG_CATEGORY_SOLIDS,
    LOG_CATEGORY_TEMPERATURE,
    LOG_CATEGORY_WOKE_UP,
    SLEEP_STATE_AWAKE,
    SLEEP_STATE_NAP_PAUSED,
    SLEEP_STATE_NAPPING,
    SLEEP_STATE_NIGHT_SLEEPING,
    SLEEP_STATE_NIGHT_WAKING,
)

_FEEDING_CATEGORIES = frozenset(
    {LOG_CATEGORY_NURSING, LOG_CATEGORY_BOTTLE, LOG_CATEGORY_SOLIDS}
)
_NAP_MATCH_WINDOW_SECONDS = 30 * 60


@dataclass(slots=True)
class SlowBabyData:
    """Secondary baby data refreshed on the slow polling cadence."""

    schedule_alternatives: list[ScheduleAlternative] = field(default_factory=list)
    sleep_patterns: dict[str, Any] = field(default_factory=dict)
    sleep_stats: list[dict[str, Any]] = field(default_factory=list)
    nap_transitions: list[dict[str, Any]] = field(default_factory=list)
    measurements: list[dict[str, Any]] = field(default_factory=list)
    sleep_cues: list[str] = field(default_factory=list)
    routines: list[dict[str, Any]] = field(default_factory=list)
    routine_logs_today: list[dict[str, Any]] = field(default_factory=list)
    logs_summary: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class BabySnapshot:
    """Complete derived state for a single baby."""

    baby: Baby
    logs_today: list[LogEntry]
    logs_previous_day: list[LogEntry]
    all_recent_logs: list[LogEntry]
    schedule_items: list[ScheduleItem]
    statuses: list[BabyStatus]
    slow: SlowBabyData

    # Sleep state (1:1 with TodayStore)
    is_daymode: bool
    is_asleep: bool
    is_asleep_for_night: bool
    is_napping: bool
    is_nap_paused: bool
    sleep_state: str

    # Active open timers
    open_nap: LogEntry | None
    open_night_waking: LogEntry | None
    open_nursing: LogEntry | None
    open_bedtime: LogEntry | None

    # Sleep timestamps & schedule predictions
    current_sleep_start: datetime | None
    last_awake: datetime | None
    matched_nap_schedule: ScheduleItem | None
    next_nap: ScheduleItem | None
    next_bedtime: ScheduleItem | None
    scheduled_wake_up: ScheduleItem | None
    expected_nap_duration_minutes: int | None
    expected_nap_end: datetime | None
    next_wake_window_minutes: int | None
    active_schedule_alternative: str | None

    # Latest events by category (sorted by start, excluding skipped)
    last_wake_up: LogEntry | None
    last_bedtime: LogEntry | None
    last_nap: LogEntry | None
    last_night_waking: LogEntry | None
    last_diaper: LogEntry | None
    last_wet_diaper: LogEntry | None
    last_dry_diaper: LogEntry | None
    last_dirty_diaper: LogEntry | None
    last_mixed_diaper: LogEntry | None
    last_feeding: LogEntry | None
    last_nursing: LogEntry | None
    last_bottle: LogEntry | None
    last_solids: LogEntry | None
    last_pumping: LogEntry | None
    last_temperature: LogEntry | None
    previous_temperature: LogEntry | None
    last_medicine: LogEntry | None

    # Daily totals (today, non-skipped)
    today_naps_count: int
    today_night_wakings_count: int
    today_diapers_count: int
    today_day_sleep_minutes: int
    today_bottle_total: float
    today_bottle_formula: float
    today_bottle_breast_milk: float
    today_bottle_other: float
    today_solids_total: float
    today_pumped_total: float

    def status_by_category(self, category: str) -> BabyStatus | None:
        """Return active BabyStatus for a category, if present."""
        for status in self.statuses:
            if status.category == category and status.end is None:
                return status
        return None


def _sort_logs_desc(logs: list[LogEntry]) -> list[LogEntry]:
    """Sort logs newest-first by event start timestamp (never createdAt)."""

    def _key(entry: LogEntry) -> float:
        if entry.start is not None:
            return entry.start.timestamp()
        if entry.created_at is not None:
            return entry.created_at.timestamp()
        return 0.0

    return sorted(logs, key=_key, reverse=True)


def _dedupe_and_sort(
    primary: list[LogEntry],
    secondary: list[LogEntry],
    extra: list[LogEntry],
) -> list[LogEntry]:
    """Deduplicate logs by ID (keeping primary precedence) and sort newest-first."""
    by_id: dict[str, LogEntry] = {}
    unnamed: list[LogEntry] = []
    for group in (primary, secondary, extra):
        for entry in group:
            if entry.id:
                if entry.id not in by_id:
                    by_id[entry.id] = entry
            else:
                unnamed.append(entry)
    return _sort_logs_desc([*by_id.values(), *unnamed])


def _first_by_category(
    logs: list[LogEntry],
    category: str,
    *,
    include_skipped: bool = False,
) -> LogEntry | None:
    for log in logs:
        if log.category != category:
            continue
        if not include_skipped and log.skipped:
            continue
        return log
    return None


def _find_open_log(logs: list[LogEntry], category: str) -> LogEntry | None:
    for log in logs:
        if log.category == category and log.is_open and not log.skipped:
            return log
    return None


def _match_nap_with_schedule(
    nap_log: LogEntry,
    schedule_items: list[ScheduleItem],
) -> ScheduleItem | None:
    """Find the closest scheduled NAP within 30 minutes of nap start."""
    if nap_log.start is None:
        return None
    best: ScheduleItem | None = None
    best_diff: float | None = None
    for item in schedule_items:
        if item.type != LOG_CATEGORY_NAP or item.time is None:
            continue
        diff = abs((nap_log.start - item.time).total_seconds())
        if diff <= _NAP_MATCH_WINDOW_SECONDS and (
            best_diff is None or diff < best_diff
        ):
            best_diff = diff
            best = item
    return best


def _match_active_alternative(
    schedule_items: list[ScheduleItem],
    alternatives: list[ScheduleAlternative],
) -> str | None:
    """Identify which schedule alternative matches the current schedule."""
    if not alternatives:
        return None
    current_naps = sum(1 for item in schedule_items if item.type == LOG_CATEGORY_NAP)
    for alt in alternatives:
        if alt.num_naps == current_naps:
            return alt.type
    return alternatives[0].type


def derive_baby_snapshot(
    baby: Baby,
    logs_by_day: LogsByDay,
    schedule_items: list[ScheduleItem],
    statuses: list[BabyStatus],
    *,
    now: datetime,
    slow: SlowBabyData | None = None,
) -> BabySnapshot:
    """Derive complete baby state from raw API structures."""
    slow_data = slow or SlowBabyData()

    logs_today = _sort_logs_desc(logs_by_day.logs)
    logs_prev = _sort_logs_desc(logs_by_day.logs_previous_day)
    all_recent = _dedupe_and_sort(
        logs_today,
        logs_by_day.open_logs_previous_day,
        logs_prev,
    )

    # Core day/night markers (matching TodayStore [22300..22331])
    woke_up_today = _first_by_category(logs_today, LOG_CATEGORY_WOKE_UP)
    bedtime_today = _first_by_category(logs_today, LOG_CATEGORY_BED_TIME)
    woke_up_prev = _first_by_category(logs_prev, LOG_CATEGORY_WOKE_UP)
    bedtime_prev = logs_by_day.bedtime_previous_day or _first_by_category(
        logs_prev, LOG_CATEGORY_BED_TIME
    )

    has_any_sleep_marker = any(
        m is not None
        for m in (woke_up_today, bedtime_today, woke_up_prev, bedtime_prev)
    )

    # Official TodayStore.isDaymode [22329], with safe default for brand-new accounts
    if not has_any_sleep_marker:
        is_daymode = True
    else:
        is_daymode = (woke_up_today is not None and bedtime_today is None) or (
            bedtime_prev is None and bedtime_today is None and woke_up_prev is not None
        )

    open_nap = _find_open_log(all_recent, LOG_CATEGORY_NAP)
    open_night_waking = _find_open_log(all_recent, LOG_CATEGORY_NIGHT_WAKING)
    open_nursing = _find_open_log(all_recent, LOG_CATEGORY_NURSING)
    open_bedtime = _find_open_log(all_recent, LOG_CATEGORY_BED_TIME)

    is_nap_paused = open_nap is not None and open_nap.has_open_pause
    is_napping = open_nap is not None and not is_nap_paused
    is_asleep_for_night = (
        bedtime_today is not None or bedtime_prev is not None
    ) and not is_daymode

    # Official TodayStore.isAsleep [22330]
    if is_daymode:
        is_asleep = is_napping
        if is_nap_paused:
            sleep_state = SLEEP_STATE_NAP_PAUSED
        elif is_napping:
            sleep_state = SLEEP_STATE_NAPPING
        else:
            sleep_state = SLEEP_STATE_AWAKE
    else:
        if open_night_waking is not None:
            is_asleep = False
            sleep_state = SLEEP_STATE_NIGHT_WAKING
        elif is_asleep_for_night:
            is_asleep = True
            sleep_state = SLEEP_STATE_NIGHT_SLEEPING
        else:
            is_asleep = is_napping
            sleep_state = SLEEP_STATE_NAPPING if is_napping else SLEEP_STATE_AWAKE

    # Latest events by category (strictly by event start, ignoring skipped)
    last_wake_up = _first_by_category(all_recent, LOG_CATEGORY_WOKE_UP)
    last_bedtime = _first_by_category(all_recent, LOG_CATEGORY_BED_TIME) or bedtime_prev
    last_nap = _first_by_category(all_recent, LOG_CATEGORY_NAP)
    last_night_waking = (
        _first_by_category(all_recent, LOG_CATEGORY_NIGHT_WAKING)
        or logs_by_day.latest_waking_previous_day
    )
    last_diaper = _first_by_category(all_recent, LOG_CATEGORY_CHANGED_DIAPER)
    last_nursing = _first_by_category(all_recent, LOG_CATEGORY_NURSING)
    last_bottle = _first_by_category(all_recent, LOG_CATEGORY_BOTTLE)
    last_solids = _first_by_category(all_recent, LOG_CATEGORY_SOLIDS)
    last_pumping = _first_by_category(all_recent, LOG_CATEGORY_PUMPING)
    last_medicine = _first_by_category(all_recent, LOG_CATEGORY_MEDICINE)

    last_feeding: LogEntry | None = None
    for log in all_recent:
        if not log.skipped and log.category in _FEEDING_CATEGORIES:
            last_feeding = log
            break

    temps = [
        log
        for log in all_recent
        if not log.skipped
        and log.category == LOG_CATEGORY_TEMPERATURE
        and log.temperature is not None
    ]
    last_temperature = temps[0] if temps else None
    previous_temperature = temps[1] if len(temps) > 1 else None

    last_wet: LogEntry | None = None
    last_dry: LogEntry | None = None
    last_dirty: LogEntry | None = None
    last_mixed: LogEntry | None = None
    for log in all_recent:
        if log.skipped or log.category != LOG_CATEGORY_CHANGED_DIAPER:
            continue
        content = (log.diaper_content or "").upper()
        if content == DIAPER_WET and last_wet is None:
            last_wet = log
        elif content == DIAPER_DRY and last_dry is None:
            last_dry = log
        elif content in (DIAPER_DIRTY, "POOP") and last_dirty is None:
            last_dirty = log
        elif content == DIAPER_MIXED and last_mixed is None:
            last_mixed = log

    # Current sleep start & last awake timestamp
    current_sleep_start: datetime | None = None
    if open_nap is not None and is_napping:
        current_sleep_start = open_nap.start
    elif is_asleep_for_night and is_asleep:
        if (
            last_night_waking is not None
            and not last_night_waking.is_open
            and last_night_waking.end is not None
            and last_bedtime is not None
            and last_bedtime.start is not None
            and last_night_waking.end > last_bedtime.start
        ):
            current_sleep_start = last_night_waking.end
        elif last_bedtime is not None:
            current_sleep_start = last_bedtime.start

    last_awake: datetime | None = None
    if not is_asleep:
        if open_night_waking is not None:
            last_awake = open_night_waking.start
        elif is_nap_paused and open_nap is not None:
            open_pauses = [p for p in open_nap.pauses if p.is_open]
            last_awake = open_pauses[-1].start if open_pauses else None
        else:
            candidates: list[datetime] = []
            if last_wake_up is not None and last_wake_up.start is not None:
                candidates.append(last_wake_up.start)
            for log in all_recent:
                if (
                    log.category == LOG_CATEGORY_NAP
                    and not log.skipped
                    and not log.is_open
                    and log.end is not None
                ):
                    candidates.append(log.end)
                    break
            if candidates:
                last_awake = max(candidates)

    # Schedule items & predictions
    matched_nap_schedule = (
        _match_nap_with_schedule(open_nap, schedule_items)
        if open_nap is not None
        else None
    )
    next_nap = next(
        (
            item
            for item in schedule_items
            if item.type == LOG_CATEGORY_NAP and not item.completed
        ),
        None,
    )
    next_bedtime = next(
        (
            item
            for item in schedule_items
            if item.type == LOG_CATEGORY_BED_TIME and not item.completed
        ),
        None,
    )
    scheduled_wake_up = next(
        (item for item in schedule_items if item.type == LOG_CATEGORY_WOKE_UP),
        None,
    )

    expected_nap_duration: int | None = None
    expected_nap_end: datetime | None = None
    if open_nap is not None and matched_nap_schedule is not None:
        expected_nap_duration = matched_nap_schedule.duration_minutes
        if open_nap.start is not None and expected_nap_duration is not None:
            expected_nap_end = open_nap.start + timedelta(minutes=expected_nap_duration)
    elif next_nap is not None:
        expected_nap_duration = next_nap.duration_minutes
        expected_nap_end = next_nap.expected_end

    next_wake_window: int | None = None
    if next_nap is not None and next_nap.previous_wake_window_minutes is not None:
        next_wake_window = next_nap.previous_wake_window_minutes
    elif (
        next_bedtime is not None
        and next_bedtime.previous_wake_window_minutes is not None
    ):
        next_wake_window = next_bedtime.previous_wake_window_minutes
    elif last_awake is not None:
        target_sleep = (
            next_nap.time
            if next_nap is not None and next_nap.time is not None
            else (next_bedtime.time if next_bedtime is not None else None)
        )
        if target_sleep is not None and target_sleep > last_awake:
            next_wake_window = round((target_sleep - last_awake).total_seconds() / 60)

    active_alt = _match_active_alternative(
        schedule_items,
        slow_data.schedule_alternatives,
    )

    # Daily totals (today, non-skipped)
    today_naps = [
        log
        for log in logs_today
        if log.category == LOG_CATEGORY_NAP and not log.skipped
    ]
    today_day_sleep_min = round(
        sum(log.net_duration_minutes(now) for log in today_naps)
    )
    today_night_wakings_count = sum(
        1
        for log in logs_today
        if log.category == LOG_CATEGORY_NIGHT_WAKING and not log.skipped
    )
    today_diapers_count = sum(
        1
        for log in logs_today
        if log.category == LOG_CATEGORY_CHANGED_DIAPER and not log.skipped
    )

    bottle_formula = 0.0
    bottle_bm = 0.0
    bottle_other = 0.0
    solids_total = 0.0
    pumped_total = 0.0
    for log in logs_today:
        if log.skipped:
            continue
        if log.category == LOG_CATEGORY_BOTTLE and log.feeding_amount:
            btype = (log.bottle_feeding_type or "").upper()
            if btype == BOTTLE_FORMULA:
                bottle_formula += log.feeding_amount
            elif btype == BOTTLE_BREAST_MILK:
                bottle_bm += log.feeding_amount
            elif btype == BOTTLE_OTHER:
                bottle_other += log.feeding_amount
            else:
                bottle_other += log.feeding_amount
        elif log.category == LOG_CATEGORY_SOLIDS and log.feeding_amount:
            solids_total += log.feeding_amount
        elif log.category == LOG_CATEGORY_PUMPING:
            pumped_total += (log.amount_pumped_left or 0.0) + (
                log.amount_pumped_right or 0.0
            )

    bottle_total = bottle_formula + bottle_bm + bottle_other

    return BabySnapshot(
        baby=baby,
        logs_today=logs_today,
        logs_previous_day=logs_prev,
        all_recent_logs=all_recent,
        schedule_items=schedule_items,
        statuses=statuses,
        slow=slow_data,
        is_daymode=is_daymode,
        is_asleep=is_asleep,
        is_asleep_for_night=is_asleep_for_night,
        is_napping=is_napping,
        is_nap_paused=is_nap_paused,
        sleep_state=sleep_state,
        open_nap=open_nap,
        open_night_waking=open_night_waking,
        open_nursing=open_nursing,
        open_bedtime=open_bedtime,
        current_sleep_start=current_sleep_start,
        last_awake=last_awake,
        matched_nap_schedule=matched_nap_schedule,
        next_nap=next_nap,
        next_bedtime=next_bedtime,
        scheduled_wake_up=scheduled_wake_up,
        expected_nap_duration_minutes=expected_nap_duration,
        expected_nap_end=expected_nap_end,
        next_wake_window_minutes=next_wake_window,
        active_schedule_alternative=active_alt,
        last_wake_up=last_wake_up,
        last_bedtime=last_bedtime,
        last_nap=last_nap,
        last_night_waking=last_night_waking,
        last_diaper=last_diaper,
        last_wet_diaper=last_wet,
        last_dry_diaper=last_dry,
        last_dirty_diaper=last_dirty,
        last_mixed_diaper=last_mixed,
        last_feeding=last_feeding,
        last_nursing=last_nursing,
        last_bottle=last_bottle,
        last_solids=last_solids,
        last_pumping=last_pumping,
        last_temperature=last_temperature,
        previous_temperature=previous_temperature,
        last_medicine=last_medicine,
        today_naps_count=len(today_naps),
        today_night_wakings_count=today_night_wakings_count,
        today_diapers_count=today_diapers_count,
        today_day_sleep_minutes=today_day_sleep_min,
        today_bottle_total=round(bottle_total, 2),
        today_bottle_formula=round(bottle_formula, 2),
        today_bottle_breast_milk=round(bottle_bm, 2),
        today_bottle_other=round(bottle_other, 2),
        today_solids_total=round(solids_total, 2),
        today_pumped_total=round(pumped_total, 2),
    )
