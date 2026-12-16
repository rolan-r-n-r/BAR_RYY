"""Storage abstraction layer for client and server storage."""
from datetime import datetime, timezone
from typing import Union


def parse_utc_datetime(value: Union[str, datetime]) -> datetime:
    """
    Parse an ISO-8601 timestamp string or datetime into a timezone-aware UTC datetime.

    Handles trailing 'Z', explicit UTC offsets, and naive strings/datetimes uniformly
    across both client and server storage validators.
    """
    if isinstance(value, str):
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        dt = datetime.fromisoformat(normalized)
    elif isinstance(value, datetime):
        dt = value
    else:
        raise TypeError(f"Expected str or datetime, got {type(value).__name__}")

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
