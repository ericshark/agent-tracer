from datetime import UTC, datetime


def as_utc(dt: datetime | str | None) -> datetime | None:
    """Normalize to aware-UTC.

    PostgreSQL returns aware datetimes for timestamptz; SQLite (used in tests)
    returns naive ones (or ISO strings from aggregate queries). Naive values are
    treated as UTC.
    """
    if dt is None:
        return None
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
