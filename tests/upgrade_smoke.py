"""Two-process upgrade rehearsal. Run 'seed' before solve.sh and 'check' after."""
from collections import defaultdict
from datetime import date, timedelta
import sys

sys.path.append("/app")
from workspace.dataset_generator import generate
from workspace.models import Batch, Entry, Merchant, Payment
from workspace.reconciler import Engine

day = date(2026, 2, 1)
file = Batch(batch="legacy", settled=day+timedelta(days=1),
             lines=[Payment(merchant="old", ref="o", amount=500000)])
engine = Engine("/app/data/upgrade.sqlite")
if sys.argv[1] == "seed":
    engine.register(Merchant(merchant="old"))
    engine.book(Entry(merchant="old", ref="o", amount=500000, at="2026-02-01T01:00:00Z"))
    assert engine.ingest(file)
    assert engine.close("old", day)["fee"] == 5000
    print("V1_CLOSED")
elif sys.argv[1] == "check":
    assert engine.ingest(file) is False
    engine.book(Entry(merchant="old", ref="n", amount=10000, at="2026-02-02T01:00:00Z"))
    assert engine.reprice("old", "2026-02") == {"2026-02-02":25}
    assert engine.close("old", day+timedelta(days=1),4)["fee"] == 25
    assert engine.close("old", day,4)["fee"] == 5000
    print("V1_TO_V4_OK")
    merchants, entries, batches, totals = generate()
    for m in merchants:
        engine.register(m)
    for row in entries:
        engine.book(row)
    for batch in batches:
        assert engine.ingest(batch)
    sums = defaultdict(int)
    for m in merchants:
        for i in range(45):
            d = date(2026,9,30)+timedelta(days=i)
            snapshot = engine.close(m.merchant,d,4)
            if snapshot["gross"]:
                sums[f"{m.merchant}/{d:%Y-%m}"] += snapshot["gross"]
        rows = engine.journal(m.merchant)
        assert sum(j["debit"] for j in rows) == sum(j["credit"] for j in rows)
    assert dict(sums) == totals
    print(f"REPLAY_OK merchants={len(merchants)} entries={len(entries)} files={len(batches)} days=45")
else:
    raise ValueError("expected seed or check")
