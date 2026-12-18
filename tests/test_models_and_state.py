"""Unit tests for Napper models, wire serialization, and TodayStore state machine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from custom_components.napper.api.models import (
    BabyStatus,
    LogEntry,
    LogsByDay,
    Pause,
    ScheduleItem,
    adjust_bedtime_for_wire,
    create_log_id,
    decode_comment,
    encode_comment,
    reconstruct_bedtime_from_wire,
)
from custom_components.napper.const import (
    LOG_CATEGORY_BED_TIME,
    LOG_CATEGORY_CHANGED_DIAPER,
    LOG_CATEGORY_NAP,
    LOG_CATEGORY_NIGHT_WAKING,
    LOG_CATEGORY_WOKE_UP,
    SLEEP_STATE_AWAKE,
    SLEEP_STATE_NAP_PAUSED,
    SLEEP_STATE_NAPPING,
    SLEEP_STATE_NIGHT_SLEEPING,
    SLEEP_STATE_NIGHT_WAKING,
)
from custom_components.napper.state import derive_baby_snapshot

from .conftest import make_baby

BRT = timezone(timedelta(hours=-3))


def test_create_log_id_rules() -> None:
    dt = datetime(2026, 12, 16, 7, 15, tzinfo=BRT)
    assert create_log_id(LOG_CATEGORY_WOKE_UP, dt) == "LOG_2026-12-16_WOKE_UP"
    assert create_log_id(LOG_CATEGORY_BED_TIME, dt) == "LOG_2026-12-16_BED_TIME"
    nap_id = create_log_id(LOG_CATEGORY_NAP, dt)
    assert nap_id.startswith("LOG_")
    assert nap_id.endswith("_NAP")
    assert nap_id != create_log_id(LOG_CATEGORY_NAP, dt)


def test_comment_roundtrip() -> None:
    raw = "Purê de abóbora & maçã (100%)"
    encoded = encode_comment(raw)
    assert "%20" in encoded
    assert "&" not in encoded
    assert decode_comment(encoded) == raw
    assert encode_comment("") == ""
    assert decode_comment(None) == ""


def test_bedtime_post_midnight_wire_roundtrip() -> None:
    # Baby fell asleep at 00:25 on Dec 16 -> anchored to Dec 15 23:59:59.999 + 25 min
    after_midnight = datetime(2026, 12, 16, 0, 25, 0, tzinfo=BRT)
    anchor, mins = adjust_bedtime_for_wire(after_midnight)
    assert anchor.strftime("%Y-%m-%d") == "2026-12-15"
    assert anchor.hour == 23
    assert anchor.minute == 59
    assert mins == 25

    reconstructed = reconstruct_bedtime_from_wire(anchor, mins)
    assert reconstructed == after_midnight

    entry = LogEntry(
        id="",
        category=LOG_CATEGORY_BED_TIME,
        start=after_midnight,
        end=after_midnight,
    )
    wire = entry.to_wire_payload()
    assert wire["id"] == "LOG_2026-12-15_BED_TIME"
    assert wire["startMinutesAfterMidnight"] == 25

    parsed = LogEntry.from_dict(wire)
    assert parsed.start == after_midnight

    # Before midnight keeps same date and 0 minutes
    before_midnight = datetime(2026, 12, 15, 20, 30, 0, tzinfo=BRT)
    anchor2, mins2 = adjust_bedtime_for_wire(before_midnight)
    assert anchor2 == before_midnight
    assert mins2 == 0


def test_pause_parsing_epoch_ms_and_iso() -> None:
    ms_start = int(datetime(2026, 12, 16, 10, 0, tzinfo=UTC).timestamp() * 1000)
    ms_end = int(datetime(2026, 12, 16, 10, 10, tzinfo=UTC).timestamp() * 1000)
    closed = Pause.from_dict({"start": ms_start, "end": ms_end}, default_tz=UTC)
    assert closed is not None
    assert not closed.is_open
    assert closed.duration_seconds(datetime(2026, 12, 16, 10, 30, tzinfo=UTC)) == 600.0

    open_pause = Pause.from_dict(
        {"start": "2026-12-16T10:15:00.000Z", "end": None, "breast": "LEFT"},
        default_tz=UTC,
    )
    assert open_pause is not None
    assert open_pause.is_open
    assert open_pause.breast == "LEFT"


def test_state_sorting_uses_event_start_not_created_at() -> None:
    now = datetime(2026, 12, 16, 15, 0, tzinfo=BRT)
    # Earlier diaper logged retroactively (newer createdAt)
    retro_diaper = LogEntry(
        id="LOG_retro_CHANGED_DIAPER",
        category=LOG_CATEGORY_CHANGED_DIAPER,
        start=now - timedelta(hours=4),
        end=now - timedelta(hours=4),
        created_at=now - timedelta(minutes=1),
        diaper_content="WET",
    )
    # Newer diaper logged earlier
    recent_diaper = LogEntry(
        id="LOG_recent_CHANGED_DIAPER",
        category=LOG_CATEGORY_CHANGED_DIAPER,
        start=now - timedelta(hours=1),
        end=now - timedelta(hours=1),
        created_at=now - timedelta(hours=1),
        diaper_content="DIRTY",
    )
    snap = derive_baby_snapshot(
        make_baby(),
        LogsByDay(logs=[retro_diaper, recent_diaper]),
        [],
        [],
        now=now,
    )
    assert snap.last_diaper is not None
    assert snap.last_diaper.id == "LOG_recent_CHANGED_DIAPER"
    assert snap.last_diaper.diaper_content == "DIRTY"
    assert snap.last_wet_diaper is not None
    assert snap.last_dirty_diaper is not None


def test_state_machine_sleep_transitions_and_midnight_rollover() -> None:
    baby = make_baby()
    now = datetime(2026, 12, 16, 2, 0, tzinfo=BRT)

    # 1. Empty account -> awake, not falsely sleeping
    empty_snap = derive_baby_snapshot(baby, LogsByDay(), [], [], now=now)
    assert empty_snap.sleep_state == SLEEP_STATE_AWAKE
    assert not empty_snap.is_asleep

    # 2. Overnight after midnight (bedTimePreviousDay present, no WOKE_UP today)
    bt_prev = LogEntry(
        id="LOG_2026-12-15_BED_TIME",
        category=LOG_CATEGORY_BED_TIME,
        start=datetime(2026, 12, 15, 20, 0, tzinfo=BRT),
        end=datetime(2026, 12, 15, 20, 0, tzinfo=BRT),
    )
    night_snap = derive_baby_snapshot(
        baby,
        LogsByDay(bedtime_previous_day=bt_prev),
        [],
        [],
        now=now,
    )
    assert not night_snap.is_daymode
    assert night_snap.is_asleep
    assert night_snap.is_asleep_for_night
    assert night_snap.sleep_state == SLEEP_STATE_NIGHT_SLEEPING
    assert night_snap.current_sleep_start == bt_prev.start

    # 3. Open NIGHT_WAKING during night -> awake (night_waking)
    nw_open = LogEntry(
        id="LOG_nw1_NIGHT_WAKING",
        category=LOG_CATEGORY_NIGHT_WAKING,
        start=now - timedelta(minutes=10),
        end=now - timedelta(minutes=10),
        is_open=True,
    )
    nw_snap = derive_baby_snapshot(
        baby,
        LogsByDay(logs=[nw_open], bedtime_previous_day=bt_prev),
        [],
        [],
        now=now,
    )
    assert not nw_snap.is_daymode
    assert not nw_snap.is_asleep
    assert nw_snap.sleep_state == SLEEP_STATE_NIGHT_WAKING
    assert nw_snap.last_awake == nw_open.start

    # 4. Daytime open NAP with open pause -> nap_paused (not asleep)
    day_now = datetime(2026, 12, 16, 11, 0, tzinfo=BRT)
    woke = LogEntry(
        id="LOG_2026-12-16_WOKE_UP",
        category=LOG_CATEGORY_WOKE_UP,
        start=datetime(2026, 12, 16, 7, 0, tzinfo=BRT),
        end=datetime(2026, 12, 16, 7, 0, tzinfo=BRT),
    )
    nap_running = LogEntry(
        id="LOG_nap1_NAP",
        category=LOG_CATEGORY_NAP,
        start=day_now - timedelta(minutes=30),
        end=day_now - timedelta(minutes=30),
        is_open=True,
        pauses=[
            Pause(
                start=day_now - timedelta(minutes=20),
                end=day_now - timedelta(minutes=15),
            )
        ],
    )
    skipped_nap = LogEntry(
        id="LOG_skip_NAP",
        category=LOG_CATEGORY_NAP,
        start=day_now - timedelta(minutes=5),
        end=day_now - timedelta(minutes=5),
        is_open=False,
        skipped=True,
    )
    sched = [
        ScheduleItem(
            type="NAP",
            time=day_now - timedelta(minutes=25),
            duration_minutes=60,
            nap_number=1,
            completed=False,
            previous_wake_window_minutes=140,
        )
    ]
    napping_snap = derive_baby_snapshot(
        baby,
        LogsByDay(logs=[woke, nap_running, skipped_nap], bedtime_previous_day=bt_prev),
        sched,
        [BabyStatus(id="s1", category="FEVER", start=day_now)],
        now=day_now,
    )
    assert napping_snap.is_daymode
    assert napping_snap.is_asleep
    assert napping_snap.is_napping
    assert napping_snap.sleep_state == SLEEP_STATE_NAPPING
    assert napping_snap.today_naps_count == 1  # skipped nap excluded
    assert napping_snap.today_day_sleep_minutes == 25  # 30m - 5m pause
    assert napping_snap.expected_nap_duration_minutes == 60
    assert napping_snap.expected_nap_end == nap_running.start + timedelta(minutes=60)
    assert napping_snap.next_wake_window_minutes == 140
    assert napping_snap.status_by_category("FEVER") is not None

    # Open pause flips napping -> nap_paused and is_asleep -> False
    nap_paused = LogEntry(
        id="LOG_nap1_NAP",
        category=LOG_CATEGORY_NAP,
        start=day_now - timedelta(minutes=30),
        end=day_now - timedelta(minutes=30),
        is_open=True,
        pauses=[Pause(start=day_now - timedelta(minutes=5), end=None)],
    )
    paused_snap = derive_baby_snapshot(
        baby,
        LogsByDay(logs=[woke, nap_paused], bedtime_previous_day=bt_prev),
        sched,
        [],
        now=day_now,
    )
    assert paused_snap.sleep_state == SLEEP_STATE_NAP_PAUSED
    assert paused_snap.is_nap_paused
    assert not paused_snap.is_asleep


def test_models_wire_fields_and_parsing_edge_cases() -> None:
    from custom_components.napper.api.models import (
        Baby,
        ScheduleAlternative,
        TokenSet,
        parse_iso_datetime,
    )

    assert parse_iso_datetime(None) is None
    assert parse_iso_datetime("") is None
    assert parse_iso_datetime("not-a-date") is None
    assert parse_iso_datetime("2026-12-16T10:00:00", default_tz=UTC) == datetime(
        2026, 12, 16, 10, 0, tzinfo=UTC
    )
    assert parse_iso_datetime(
        int(datetime(2026, 12, 16, 10, 0, tzinfo=UTC).timestamp() * 1000),
        default_tz=UTC,
    ) == datetime(2026, 12, 16, 10, 0, tzinfo=UTC)

    now = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    full_entry = LogEntry(
        id="LOG_full_NAP",
        category="NAP",
        start=now,
        end=now + timedelta(minutes=45),
        is_open=False,
        skipped=True,
        comment="hello world",
        created_by_user_id="user-1",
        pauses=[
            Pause(
                start=now + timedelta(minutes=5),
                end=now + timedelta(minutes=10),
                breast="LEFT",
            )
        ],
        diaper_content="WET",
        diaper_weight=42.0,
        bottle_feeding_type="FORMULA",
        feeding_amount=120.0,
        active_breast="LEFT",
        breast_left_seconds=300,
        breast_right_seconds=240,
        amount_pumped_left=60.0,
        amount_pumped_right=55.0,
        temperature=37.1,
        medicine_name="Drops",
        how_baby_slept="IN_BED",
        how_baby_woke="WOKE_UP_NATURALLY",
        time_to_fall_asleep="QUICK",
        baby_mood_on_wake_up="GOOD",
    )
    wire = full_entry.to_wire_payload()
    assert wire["diaperContent"] == "WET"
    assert wire["diaperWeight"] == 42.0
    assert wire["bottleFeedingType"] == "FORMULA"
    assert wire["feedingAmount"] == 120.0
    assert wire["activeBreast"] == "LEFT"
    assert wire["breastLeftMinutes"] == 300
    assert wire["breastRightMinutes"] == 240
    assert wire["amountPumpedLeft"] == 60.0
    assert wire["amountPumpedRight"] == 55.0
    assert wire["temperature"] == 37.1
    assert wire["medicineName"] == "Drops"
    assert wire["howBabySlept"] == "IN_BED"
    assert wire["howBabyWoke"] == "WOKE_UP_NATURALLY"
    assert wire["timeToFallAsleep"] == "QUICK"
    assert wire["babyMoodOnWakeUp"] == "GOOD"
    assert wire["skipped"] is True

    roundtripped = LogEntry.from_dict(wire, default_tz=UTC)
    assert roundtripped.medicine_name == "Drops"
    assert roundtripped.temperature == 37.1
    assert roundtripped.comment == "hello world"

    # Baby, BabyStatus, ScheduleAlternative, TokenSet edge cases
    baby = Baby.from_dict(
        {"id": "b2", "name": "Noah", "birthday": "2026-01-01", "isOwner": True}
    )
    assert baby.id == "b2"
    st = BabyStatus.from_dict(
        {"id": "s1", "category": "FEVER", "start": now.isoformat()}, default_tz=UTC
    )
    assert st.category == "FEVER"
    alt = ScheduleAlternative.from_dict(
        {"type": "two_naps", "items": [{"type": "NAP", "time": now.isoformat()}]},
        default_tz=UTC,
    )
    assert alt.type == "two_naps"
    assert len(alt.items) == 1
    tok = TokenSet.from_api_item(
        {"idToken": {"token": "t", "payload": {}}, "refreshToken": {"token": "r"}},
        fallback_user_id="u-fallback",
    )
    assert tok.user_id == "u-fallback"
    assert Pause.from_dict({"start": "invalid"}) is None
    assert Pause.from_dict({}) is None


def test_state_additional_branches() -> None:
    now = datetime(2026, 12, 16, 15, 0, tzinfo=BRT)
    baby = make_baby()
    # Pumping, solids, mixed/dry diapers, bottles, temperatures, wake-window fallback
    logs = [
        LogEntry(
            id="LOG_2026-12-16_WOKE_UP",
            category=LOG_CATEGORY_WOKE_UP,
            start=now - timedelta(hours=3),
            end=now - timedelta(hours=3),
        ),
        LogEntry(
            id="l_dry",
            category=LOG_CATEGORY_CHANGED_DIAPER,
            start=now - timedelta(hours=2),
            end=now - timedelta(hours=2),
            diaper_content="DRY",
        ),
        LogEntry(
            id="l_mix",
            category=LOG_CATEGORY_CHANGED_DIAPER,
            start=now - timedelta(hours=1),
            end=now - timedelta(hours=1),
            diaper_content="MIXED",
        ),
        LogEntry(
            id="l_bm",
            category="BOTTLE",
            start=now - timedelta(minutes=50),
            end=now - timedelta(minutes=50),
            bottle_feeding_type="BREAST_MILK",
            feeding_amount=100.0,
        ),
        LogEntry(
            id="l_oth",
            category="BOTTLE",
            start=now - timedelta(minutes=45),
            end=now - timedelta(minutes=45),
            bottle_feeding_type="OTHER",
            feeding_amount=50.0,
        ),
        LogEntry(
            id="l_sol",
            category="SOLIDS",
            start=now - timedelta(minutes=40),
            end=now - timedelta(minutes=40),
            feeding_amount=80.0,
        ),
        LogEntry(
            id="l_pump",
            category="PUMPING",
            start=now - timedelta(minutes=30),
            end=now - timedelta(minutes=30),
            amount_pumped_left=40.0,
            amount_pumped_right=60.0,
        ),
        LogEntry(
            id="l_t1",
            category="TEMPERATURE",
            start=now - timedelta(minutes=25),
            end=now - timedelta(minutes=25),
            temperature=36.5,
        ),
        LogEntry(
            id="l_t2",
            category="TEMPERATURE",
            start=now - timedelta(minutes=10),
            end=now - timedelta(minutes=10),
            temperature=37.2,
        ),
    ]
    sched = [
        ScheduleItem(
            type="WOKE_UP",
            time=now - timedelta(hours=3),
            completed=True,
        ),
        ScheduleItem(
            type="NAP",
            time=now + timedelta(minutes=30),
            duration_minutes=60,
            completed=False,
            previous_wake_window_minutes=None,
        ),
    ]
    snap = derive_baby_snapshot(baby, LogsByDay(logs=logs), sched, [], now=now)
    assert snap.last_dry_diaper is not None
    assert snap.last_mixed_diaper is not None
    assert snap.today_bottle_breast_milk == 100.0
    assert snap.today_bottle_other == 50.0
    assert snap.today_solids_total == 80.0
    assert snap.today_pumped_total == 100.0
    assert (
        snap.last_temperature is not None and snap.last_temperature.temperature == 37.2
    )
    assert (
        snap.previous_temperature is not None
        and snap.previous_temperature.temperature == 36.5
    )
    assert snap.scheduled_wake_up is not None
    # Computed fallback wake window from last_awake -> next_nap (3h30m = 210m)
    assert snap.next_wake_window_minutes == 210
