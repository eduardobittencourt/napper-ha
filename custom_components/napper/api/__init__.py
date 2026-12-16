"""Napper unofficial REST API client package."""

from .client import NapperClient, parse_json_response
from .exceptions import (
    NapperApiError,
    NapperAuthError,
    NapperConnectionError,
    NapperError,
    NapperRateLimitError,
)
from .models import (
    Baby,
    BabyStatus,
    LogEntry,
    LogsByDay,
    Pause,
    ScheduleAlternative,
    ScheduleItem,
    TokenSet,
    adjust_bedtime_for_wire,
    create_log_id,
    decode_comment,
    encode_comment,
    format_iso_datetime,
    parse_iso_datetime,
    reconstruct_bedtime_from_wire,
)

__all__ = [
    "Baby",
    "BabyStatus",
    "LogEntry",
    "LogsByDay",
    "NapperApiError",
    "NapperAuthError",
    "NapperClient",
    "NapperConnectionError",
    "NapperError",
    "NapperRateLimitError",
    "Pause",
    "ScheduleAlternative",
    "ScheduleItem",
    "TokenSet",
    "adjust_bedtime_for_wire",
    "create_log_id",
    "decode_comment",
    "encode_comment",
    "format_iso_datetime",
    "parse_iso_datetime",
    "parse_json_response",
    "reconstruct_bedtime_from_wire",
]
