from datetime import timezone


def business_day(at, merchant):
    if at.utcoffset() is None:
        raise ValueError("timestamp requires offset")
    return at.astimezone(timezone.utc).date()
