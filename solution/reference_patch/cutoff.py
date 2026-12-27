from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def business_day(at, merchant):
    if at.utcoffset() is None:
        raise ValueError("timestamp requires offset")
    zone = ZoneInfo(merchant.zone)
    day = at.astimezone(zone).date()
    # fold=0 picks the early overlap and uses the pre-gap offset in spring.
    boundary = datetime.combine(day, time.min, zone) + timedelta(minutes=merchant.cutoff)
    before = at.astimezone(timezone.utc) < boundary.astimezone(timezone.utc)
    return day - timedelta(days=int(before))
