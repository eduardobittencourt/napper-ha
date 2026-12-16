"""Typed data models and wire-format helpers for Napper API v6.89.0."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from typing import Any
from urllib.parse import quote, unquote

from ..const import (
    DEFAULT_TOKEN_LIFETIME_SECONDS,
    LOG_CATEGORY_BED_TIME,
    LOG_CATEGORY_WOKE_UP,
)


def parse_iso_datetime(
    value: Any,
    *,
    default_tz: tzinfo | None = None,
) -> datetime | None:
    """Parse an ISO-8601 string or epoch milliseconds into a datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ts = float(value)
        if ts > 1_000_000_000_000:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=default_tz)
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None and default_tz is not None:
        dt = dt.replace(tzinfo=default_tz)
    return dt


def format_iso_datetime(dt: datetime) -> str:
    """Format an aware datetime as ISO-8601 with millisecond precision."""
    return dt.isoformat(timespec="milliseconds")


def encode_comment(comment: str) -> str:
    """URL-encode a log comment as expected by the Napper API."""
    if not comment:
        return ""
    return quote(comment, safe="")


def decode_comment(comment: Any) -> str:
    """Decode a URL-encoded log comment returned by the Napper API."""
    if not isinstance(comment, str) or not comment:
        return ""
    return unquote(comment)


def create_log_id(category: str, start: datetime) -> str:
    """Generate a Napper log ID matching official app rules (createLogId)."""
    if category in (LOG_CATEGORY_WOKE_UP, LOG_CATEGORY_BED_TIME):
        day_str = start.strftime("%Y-%m-%d")
        return f"LOG_{day_str}_{category}"
    return f"LOG_{uuid.uuid4()}_{category}"


def adjust_bedtime_for_wire(start: datetime) -> tuple[datetime, int]:
    """Apply Napper's post-midnight BED_TIME anchoring rule.

    If a BED_TIME occurs after midnight (hour < 12), Napper anchors `start` at
    23:59:59.999 of the previous day and stores elapsed minutes in
    `startMinutesAfterMidnight`.
    """
    if start.hour >= 12:
        return start, 0
    prev_day = start - timedelta(days=1)
    anchor = prev_day.replace(hour=23, minute=59, second=59, microsecond=999000)
    minutes_after = max(0, int((start - anchor).total_seconds() // 60))
    return anchor, minutes_after


def reconstruct_bedtime_from_wire(
    start: datetime | None,
    start_minutes_after_midnight: int | None,
) -> datetime | None:
    """Reconstruct actual BED_TIME wall-clock datetime from wire values."""
    if start is None:
        return None
    if start_minutes_after_midnight and start_minutes_after_midnight > 0:
        return start + timedelta(
            minutes=start_minutes_after_midnight,
            milliseconds=1,
        )
    return start


@dataclass(slots=True)
class TokenSet:
    """Napper authentication token pair and metadata."""

    id_token: str
    refresh_token: str
    expires_at: int
    user_id: str = ""

    @classmethod
    def from_api_item(
        cls,
        item: dict[str, Any],
        *,
        fallback_refresh_token: str = "",
        fallback_user_id: str = "",
        now_ts: int | None = None,
    ) -> TokenSet:
        """Parse idToken/refreshToken envelope from login or refresh."""
        id_token_obj = item.get("idToken") or {}
        refresh_token_obj = item.get("refreshToken") or {}

        id_token = str(id_token_obj.get("token") or "")
        refresh_token = str(refresh_token_obj.get("token") or fallback_refresh_token)
        payload = id_token_obj.get("payload") or {}
        user_id = str(payload.get("sub") or fallback_user_id)

        raw_exp = payload.get("exp")
        try:
            expires_at = int(raw_exp)
        except TypeError, ValueError:
            base = now_ts if now_ts is not None else int(datetime.now().timestamp())
            expires_at = base + DEFAULT_TOKEN_LIFETIME_SECONDS

        return cls(
            id_token=id_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            user_id=user_id,
        )


@dataclass(slots=True)
class Baby:
    """Napper baby profile."""

    id: str
    name: str
    gender: str | None = None
    birthday: datetime | None = None
    is_owner: bool = False
    is_nursing: bool = False
    use_autopilot: bool = False
    use_desired_bedtime: bool = False
    selected_num_of_naps: int | None = None
    bedtime_range_min: int | None = None
    bedtime_range_max: int | None = None
    premium_entitlement: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Baby:
        """Build a Baby from a /babies item."""
        bt_range = data.get("bedTimeRange")
        bt_min = bt_range.get("min") if isinstance(bt_range, dict) else None
        bt_max = bt_range.get("max") if isinstance(bt_range, dict) else None
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or "Baby"),
            gender=data.get("gender"),
            birthday=parse_iso_datetime(data.get("birthday")),
            is_owner=bool(data.get("isOwner", False)),
            is_nursing=bool(data.get("isNursing", False)),
            use_autopilot=bool(data.get("useAutopilot", False)),
            use_desired_bedtime=bool(data.get("useDesiredBedtime", False)),
            selected_num_of_naps=(
                int(data["selectedNumOfNaps"])
                if data.get("selectedNumOfNaps") is not None
                else None
            ),
            bedtime_range_min=int(bt_min) if bt_min is not None else None,
            bedtime_range_max=int(bt_max) if bt_max is not None else None,
            premium_entitlement=data.get("premiumEntitlement"),
            raw=dict(data),
        )


@dataclass(slots=True)
class Pause:
    """An interruption within a nap or nursing session."""

    start: datetime
    end: datetime | None = None
    breast: str | None = None

    @property
    def is_open(self) -> bool:
        """Return True while the pause is active (no end timestamp)."""
        return self.end is None

    def duration_seconds(self, now: datetime) -> float:
        """Return pause duration in seconds, clamping to >= 0."""
        end_dt = self.end or now
        return max(0.0, (end_dt - self.start).total_seconds())

    def to_wire(self) -> dict[str, Any]:
        """Serialize pause to epoch milliseconds as used by Napper."""
        payload: dict[str, Any] = {
            "start": int(self.start.timestamp() * 1000),
            "end": int(self.end.timestamp() * 1000) if self.end is not None else None,
        }
        if self.breast is not None:
            payload["breast"] = self.breast
        return payload

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        default_tz: tzinfo | None = None,
    ) -> Pause | None:
        """Parse a pause dict supporting both epoch ms and ISO strings."""
        start_dt = parse_iso_datetime(data.get("start"), default_tz=default_tz)
        if start_dt is None:
            return None
        end_dt = parse_iso_datetime(data.get("end"), default_tz=default_tz)
        return cls(
            start=start_dt,
            end=end_dt,
            breast=data.get("breast"),
        )


@dataclass(slots=True)
class LogEntry:
    """A Napper activity log entry."""

    id: str
    category: str
    start: datetime | None
    end: datetime | None
    is_open: bool = False
    skipped: bool = False
    comment: str = ""
    start_minutes_after_midnight: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    created_by_user_id: str | None = None
    pauses: list[Pause] = field(default_factory=list)

    # Category-specific fields
    diaper_content: str | None = None
    diaper_weight: float | None = None
    bottle_feeding_type: str | None = None
    feeding_amount: float | None = None
    active_breast: str | None = None
    breast_left_seconds: int | None = None
    breast_right_seconds: int | None = None
    amount_pumped_left: float | None = None
    amount_pumped_right: float | None = None
    temperature: float | None = None
    medicine_name: str | None = None
    how_baby_slept: str | None = None
    how_baby_woke: str | None = None
    baby_mood_on_sleep: list[str] | None = None
    baby_mood_on_wake_up: str | int | None = None
    time_to_fall_asleep: str | None = None
    overall_happiness: int | None = None

    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def has_open_pause(self) -> bool:
        """Return True if any pause in this log is currently open."""
        return any(p.is_open for p in self.pauses)

    def net_duration_minutes(self, now: datetime) -> float:
        """Return active duration in minutes minus pause time."""
        if self.start is None:
            return 0.0
        end_dt = now if self.is_open or self.end is None else self.end
        total_sec = max(0.0, (end_dt - self.start).total_seconds())
        pause_sec = sum(p.duration_seconds(now) for p in self.pauses)
        return max(0.0, (total_sec - pause_sec) / 60.0)

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        default_tz: tzinfo | None = None,
    ) -> LogEntry:
        """Parse a raw Napper log dict into a typed LogEntry."""
        category = str(data.get("category") or "")
        raw_start = parse_iso_datetime(data.get("start"), default_tz=default_tz)
        raw_end = parse_iso_datetime(data.get("end"), default_tz=default_tz)

        start_mins = data.get("startMinutesAfterMidnight")
        start_mins_int = int(start_mins) if start_mins is not None else None
        if category == LOG_CATEGORY_BED_TIME:
            effective_start = reconstruct_bedtime_from_wire(raw_start, start_mins_int)
            effective_end = (
                effective_start
                if raw_end == raw_start
                else reconstruct_bedtime_from_wire(raw_end, start_mins_int)
            )
        else:
            effective_start = raw_start
            effective_end = raw_end

        pauses: list[Pause] = []
        raw_pauses = data.get("pauses")
        if isinstance(raw_pauses, list):
            for p_item in raw_pauses:
                if isinstance(p_item, dict):
                    parsed_p = Pause.from_dict(p_item, default_tz=default_tz)
                    if parsed_p is not None:
                        pauses.append(parsed_p)

        mood_sleep = data.get("babyMoodOnSleep")
        mood_sleep_list = (
            [str(m) for m in mood_sleep] if isinstance(mood_sleep, list) else None
        )

        return cls(
            id=str(data.get("id") or ""),
            category=category,
            start=effective_start,
            end=effective_end,
            is_open=bool(data.get("isOpen", False)),
            skipped=bool(data.get("skipped", False)),
            comment=decode_comment(data.get("comment")),
            start_minutes_after_midnight=start_mins_int,
            created_at=parse_iso_datetime(data.get("createdAt"), default_tz=default_tz),
            updated_at=parse_iso_datetime(data.get("updatedAt"), default_tz=default_tz),
            created_by_user_id=data.get("createdByUserId"),
            pauses=pauses,
            diaper_content=data.get("diaperContent"),
            diaper_weight=_opt_float(data.get("diaperWeight")),
            bottle_feeding_type=data.get("bottleFeedingType"),
            feeding_amount=_opt_float(data.get("feedingAmount")),
            active_breast=data.get("activeBreast"),
            breast_left_seconds=_opt_int(data.get("breastLeftMinutes")),
            breast_right_seconds=_opt_int(data.get("breastRightMinutes")),
            amount_pumped_left=_opt_float(data.get("amountPumpedLeft")),
            amount_pumped_right=_opt_float(data.get("amountPumpedRight")),
            temperature=_opt_float(data.get("temperature")),
            medicine_name=data.get("medicineName"),
            how_baby_slept=data.get("howBabySlept"),
            how_baby_woke=data.get("howBabyWoke"),
            baby_mood_on_sleep=mood_sleep_list,
            baby_mood_on_wake_up=data.get("babyMoodOnWakeUp"),
            time_to_fall_asleep=data.get("timeToFallAsleep"),
            overall_happiness=_opt_int(data.get("overallHappiness")),
            raw=dict(data),
        )

    def to_wire_payload(self) -> dict[str, Any]:
        """Serialize log entry for PUT /logs/{babyId} matching createLogRequest."""
        if self.start is None:
            raise ValueError("LogEntry.start is required for wire serialization")

        if self.category == LOG_CATEGORY_BED_TIME:
            wire_start, mins_after = adjust_bedtime_for_wire(self.start)
            wire_end = (
                wire_start if self.end is None or self.end == self.start else self.end
            )
        else:
            wire_start = self.start
            wire_end = self.end if self.end is not None else self.start
            mins_after = self.start_minutes_after_midnight

        payload: dict[str, Any] = {
            "id": self.id or create_log_id(self.category, wire_start),
            "category": self.category,
            "start": format_iso_datetime(wire_start),
            "end": format_iso_datetime(wire_end),
            "comment": encode_comment(self.comment),
            "isOpen": self.is_open,
            "skipped": self.skipped,
            "pauses": [p.to_wire() for p in self.pauses],
        }

        if mins_after is not None:
            payload["startMinutesAfterMidnight"] = mins_after
        if self.created_by_user_id is not None:
            payload["createdByUserId"] = self.created_by_user_id
        if self.diaper_content is not None:
            payload["diaperContent"] = self.diaper_content
        if self.diaper_weight is not None:
            payload["diaperWeight"] = self.diaper_weight
        if self.bottle_feeding_type is not None:
            payload["bottleFeedingType"] = self.bottle_feeding_type
        if self.feeding_amount is not None:
            payload["feedingAmount"] = self.feeding_amount
        if self.active_breast is not None:
            payload["activeBreast"] = self.active_breast
        if self.breast_left_seconds is not None:
            payload["breastLeftMinutes"] = self.breast_left_seconds
        if self.breast_right_seconds is not None:
            payload["breastRightMinutes"] = self.breast_right_seconds
        if self.amount_pumped_left is not None:
            payload["amountPumpedLeft"] = self.amount_pumped_left
        if self.amount_pumped_right is not None:
            payload["amountPumpedRight"] = self.amount_pumped_right
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.medicine_name is not None:
            payload["medicineName"] = self.medicine_name
        if self.how_baby_slept is not None:
            payload["howBabySlept"] = self.how_baby_slept
        if self.how_baby_woke is not None:
            payload["howBabyWoke"] = self.how_baby_woke
        if self.baby_mood_on_sleep is not None:
            payload["babyMoodOnSleep"] = self.baby_mood_on_sleep
        if self.baby_mood_on_wake_up is not None:
            payload["babyMoodOnWakeUp"] = self.baby_mood_on_wake_up
        if self.time_to_fall_asleep is not None:
            payload["timeToFallAsleep"] = self.time_to_fall_asleep
        if self.overall_happiness is not None:
            payload["overallHappiness"] = self.overall_happiness

        return payload


@dataclass(slots=True)
class ScheduleItem:
    """A predicted schedule entry (NAP, BED_TIME, or WOKE_UP)."""

    type: str
    time: datetime | None
    duration_minutes: int | None = None
    nap_number: int | None = None
    completed: bool = False
    previous_wake_window_minutes: int | None = None

    @property
    def expected_end(self) -> datetime | None:
        """Expected end time if both start time and duration are present."""
        if self.time is None or self.duration_minutes is None:
            return None
        return self.time + timedelta(minutes=self.duration_minutes)

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        default_tz: tzinfo | None = None,
    ) -> ScheduleItem:
        """Parse a scheduleItem dict from /predict-schedule or /today."""
        return cls(
            type=str(data.get("type") or ""),
            time=parse_iso_datetime(data.get("time"), default_tz=default_tz),
            duration_minutes=_opt_int(data.get("duration")),
            nap_number=_opt_int(data.get("napNumber")),
            completed=bool(data.get("completed", False)),
            previous_wake_window_minutes=_opt_int(data.get("previousWakeWindow")),
        )


@dataclass(slots=True)
class LogsByDay:
    """Structured response from GET /logs-by-day/{babyId}/{day}."""

    logs: list[LogEntry] = field(default_factory=list)
    logs_previous_day: list[LogEntry] = field(default_factory=list)
    open_logs_previous_day: list[LogEntry] = field(default_factory=list)
    bedtime_previous_day: LogEntry | None = None
    latest_waking_previous_day: LogEntry | None = None
    night_wakings_previous_day: list[LogEntry] = field(default_factory=list)

    @classmethod
    def from_item(
        cls,
        item: dict[str, Any],
        *,
        default_tz: tzinfo | None = None,
    ) -> LogsByDay:
        """Parse /logs-by-day response item."""

        def _parse_list(key: str) -> list[LogEntry]:
            raw = item.get(key)
            if not isinstance(raw, list):
                return []
            return [
                LogEntry.from_dict(entry, default_tz=default_tz)
                for entry in raw
                if isinstance(entry, dict)
            ]

        bt_prev = item.get("bedTimePreviousDay")
        lw_prev = item.get("latestWakingPreviousDay")
        return cls(
            logs=_parse_list("logs"),
            logs_previous_day=_parse_list("logsPreviousDay"),
            open_logs_previous_day=_parse_list("openLogsPreviousDay"),
            bedtime_previous_day=(
                LogEntry.from_dict(bt_prev, default_tz=default_tz)
                if isinstance(bt_prev, dict)
                else None
            ),
            latest_waking_previous_day=(
                LogEntry.from_dict(lw_prev, default_tz=default_tz)
                if isinstance(lw_prev, dict)
                else None
            ),
            night_wakings_previous_day=_parse_list("nightWakingsPreviousDay"),
        )


@dataclass(slots=True)
class BabyStatus:
    """An ongoing baby status (e.g. TEETHING, FEVER, COMMON_COLD)."""

    id: str
    category: str
    start: datetime | None = None
    end: datetime | None = None

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        default_tz: tzinfo | None = None,
    ) -> BabyStatus:
        """Parse a status item from /babies/{babyId}/statuses."""
        return cls(
            id=str(data.get("id") or ""),
            category=str(data.get("category") or ""),
            start=parse_iso_datetime(data.get("start"), default_tz=default_tz),
            end=parse_iso_datetime(data.get("end"), default_tz=default_tz),
        )


@dataclass(slots=True)
class ScheduleAlternative:
    """An alternative daily schedule option from /schedule-alternatives."""

    type: str
    items: list[ScheduleItem] = field(default_factory=list)

    @property
    def num_naps(self) -> int:
        """Number of naps in this alternative."""
        return sum(1 for item in self.items if item.type == "NAP")

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        default_tz: tzinfo | None = None,
    ) -> ScheduleAlternative:
        """Parse a schedule alternative entry."""
        raw_items = data.get("items")
        items = (
            [
                ScheduleItem.from_dict(it, default_tz=default_tz)
                for it in raw_items
                if isinstance(it, dict)
            ]
            if isinstance(raw_items, list)
            else []
        )
        return cls(type=str(data.get("type") or ""), items=items)


def _opt_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except TypeError, ValueError:
        return None


def _opt_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None
