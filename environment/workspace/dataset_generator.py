"""Generate synthetic postings and daily channel batches as JSON."""
import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from random import Random
from zoneinfo import ZoneInfo

from .models import Batch, Entry, Merchant, Payment


def generate(seed=20261226):
    rng = Random(seed)
    merchants = [Merchant(merchant=f"shop{i}", zone=zone, cutoff=cut)
                 for i, (zone, cut) in enumerate([
                     ("UTC", 0), ("Asia/Shanghai", 240),
                     ("America/New_York", 90), ("Europe/London", 0)])]
    entries, files, cumulative = [], defaultdict(list), defaultdict(int)
    for index in range(42):
        day = date(2026, 10, 1) + timedelta(days=index)
        for profile in merchants:
            start = datetime.combine(day, time.min, ZoneInfo(profile.zone))
            start += timedelta(minutes=profile.cutoff)
            for seq, offset in enumerate((-1, 0, 1, 3600)):
                at = start.astimezone(timezone.utc) + timedelta(seconds=offset)
                owner = day - timedelta(days=int(offset < 0))
                amount = rng.randrange(1000, 35000)
                channel = ("bank", "card")[seq % 2]
                merchant = profile.merchant
                ref = f"p{index}-{seq}"
                entries.append(Entry(merchant=merchant, at=at, ref=ref, channel=channel, amount=amount))
                cumulative[f"{merchant}/{owner:%Y-%m}"] += amount
                kind = rng.randrange(10)
                if kind == 0:
                    continue
                settled = owner + timedelta(days=2 if kind == 1 else 1)
                delta = {2: -17, 3: 29}.get(kind, 0)
                files[settled, channel].append(Payment(merchant=merchant, channel=channel,
                                                       ref=ref, amount=amount + delta))
    batches = [Batch(batch=f"{d}-{c}", settled=d, lines=files[d, c])
               for d, c in sorted(files)]
    return merchants, entries, batches, dict(cumulative)


if __name__ == "__main__":
    profiles, entries, batches, totals = generate()
    print(json.dumps({"merchants": [m.model_dump(mode="json") for m in profiles],
                      "entries": [e.model_dump(mode="json") for e in entries],
                      "batches": [b.model_dump(mode="json") for b in batches],
                      "monthly_gmv": totals}, sort_keys=True))
