import json
import random
import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

CLOCKS = (time.time, time.monotonic, time.perf_counter, time.sleep)

from workspace.api import create_app
from workspace.cutoff import business_day
from workspace.dataset_generator import generate
from workspace.fee_calc import fee, incremental
from workspace.models import Batch, Entry, Merchant, Payment
from workspace.reconciler import Engine

D = date(2026, 1, 30)
ONE = timedelta(days=1)


def entry(ref="a", amount=1200, day=D, merchant="m", channel="bank"):
    return Entry(merchant=merchant, channel=channel, ref=ref, amount=amount,
                 at=f"{day}T12:00:00Z")


def line(ref="a", amount=1200, merchant="m", channel="bank"):
    return Payment(merchant=merchant, channel=channel, ref=ref, amount=amount)


def batch(*rows, day=D, name="f"):
    return Batch(batch=name, settled=day + ONE, lines=rows)


def assert_plain_dict(obj, expected):
    assert type(obj) is dict and obj == expected


@pytest.fixture
def db(tmp_path):
    engine = Engine(tmp_path / "ledger.sqlite")
    engine.register(Merchant(merchant="m"))
    return engine


def test_v1_clock():
    assert CLOCKS == (time.time, time.monotonic, time.perf_counter, time.sleep)


def test_v1_daily(db):
    assert db.book(entry(amount=1250)) == D
    assert db.ingest(batch(line(amount=1250))) is True
    expected = dict(merchant="m", day=str(D), gross=1250, received=1250, difference=0, fee=13)
    assert db.statement("m", D) is None
    assert_plain_dict(db.close("m", D), expected)
    assert_plain_dict(Engine(db.path).statement("m", D), expected)
    assert_plain_dict(db.close("m", D, version=4), expected)
    with db.connection() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with pytest.raises(ValueError):
        db.book(entry("new"))
    with pytest.raises(ValueError):
        db.ingest(batch(line("new"), name="new"))


def test_v1_difference(db):
    db.book(entry())
    db.ingest(batch(line(amount=1190)))
    db.ingest(batch(line("b", 99), day=D + ONE, name="b"))
    assert db.close("m", D)["difference"] == -10
    assert db.close("m", D + ONE)["difference"] == 99


def test_v1_contract(tmp_path):
    with TestClient(create_app(tmp_path / "api.sqlite")) as c:
        suffix = f"/m/{D}"
        assert c.post("/v1/merchants", json={"merchant": "m"}).json() == {"ok": True}
        assert c.get("/v1/statements" + suffix).status_code == 404
        body = entry().model_dump(mode="json", exclude_defaults=True)
        for invalid in (True, "12", 2.5, 0, -1):
            assert c.post("/v1/entries", json=dict(body, amount=invalid)).status_code == 422
        assert c.post("/v1/entries", json=body).json() == {"day": str(D)}
        assert c.post("/v1/entries", json=body).status_code == 409
        payload = batch(line()).model_dump(mode="json")
        assert c.post("/v1/batches", json=payload).json() == {"accepted": True}
        expected = dict(merchant="m", day=str(D), gross=1200, received=1200, difference=0, fee=12)
        for response in (c.post("/v1/close" + suffix), c.get("/v1/statements" + suffix)):
            assert response.status_code == 200 and response.json() == expected


def test_v1_generator():
    a = generate()
    assert a == generate(20261226) and a != generate(31)
    merchants, entries, batches, totals = a
    assert len(merchants) >= 3 and len(batches) > 30
    assert sum(totals.values()) == sum(row.amount for row in entries)


@pytest.mark.parametrize("zone,minute,instant", [
    ("Asia/Shanghai", 0, "2026-02-28T16:00:00Z"),
    ("Asia/Kathmandu", 310, "2026-01-01T23:25:00Z"),
    ("America/New_York", 150, "2026-03-08T07:30:00Z"),
    ("America/New_York", 200, "2026-03-08T07:20:00Z"),
    ("America/New_York", 90, "2026-11-01T05:30:00Z"),
    ("America/New_York", 150, "2026-11-01T07:30:00Z"),
    ("Europe/London", 0, "2026-07-01T23:00:00Z"),
])
def test_v2_edges(zone, minute, instant):
    merchant = Merchant(merchant="m", zone=zone, cutoff=minute)
    at = datetime.fromisoformat(instant)
    day = at.astimezone(ZoneInfo(zone)).date()
    for delta in (-1, 0, 1, 3600):
        assert business_day(at + timedelta(seconds=delta), merchant) == (day - ONE if delta < 0 else day)
    with pytest.raises(ValueError):
        business_day(datetime(2026, 1, 1), merchant)


def test_v2_fold_and_ownership(db):
    m = Merchant(merchant="east", zone="America/New_York", cutoff=90)
    db.register(m)
    at = "2026-11-01T06:05:00+00:00"
    assert business_day(datetime.fromisoformat(at), m) == date(2026, 11, 1)
    for merchant, day in [("m", D), ("east", D - ONE)]:
        row = Entry(merchant=merchant, ref="x", amount=71, at=f"{D}T07:29:59+02:00")
        assert db.book(row) == day
        db.ingest(batch(line("x", 71, merchant), name=merchant, day=day))
        snap = db.close(merchant, day, 2)
        assert type(snap) is dict
        assert snap["gross"] == 71 and snap["received"] == 71 and snap["difference"] == 0


def check_pair(rows, cid, event, debit, credit, amount):
    assert all(type(r) is dict for r in rows)
    assert rows == [
        dict(case_id=cid, event=event, account=debit, debit=amount, credit=0),
        dict(case_id=cid, event=event, account=credit, debit=0, credit=amount)]
    assert sum(r["debit"] for r in rows) == sum(r["credit"] for r in rows)
    assert all(type(r[k]) is int for r in rows for k in ("debit", "credit"))


def test_v3_suspense(db):
    db.book(entry())
    db.ingest(batch(line(amount=1100), line("a", 100, channel="card")))
    assert db.close("m", D, 3)["difference"] == 0
    cases = db.cases("m")
    assert len(cases) == 2 and all(type(c) is dict for c in cases)
    assert [c["id"] for c in cases] == sorted({c["id"] for c in cases})
    journal = db.journal("m")
    assert len(journal) == 4
    for case in cases:
        short = case["channel"] == "bank"
        cid = case["id"]
        assert cid > 0 and case == dict(id=cid, merchant="m", channel=case["channel"],
            ref="a", day=str(D), kind="SHORT" if short else "OVER", status="OPEN",
            amount=100, remaining=100)
        accounts = ("suspense", "clearing") if short else ("clearing", "suspense")
        check_pair([j for j in journal if j["case_id"] == cid], cid, "OPEN", *accounts, 100)


@pytest.mark.parametrize("amount", [400, 1200, 1222])
def test_v3_delayed(db, amount):
    db.book(entry())
    old = db.close("m", D, 3)
    db.ingest(batch(line(amount=amount), day=D + ONE))
    current = db.close("m", D + ONE, 4)
    assert current["received"] == current["difference"] == max(0, amount - 1200)
    assert db.statement("m", D) == old
    cases = db.cases("m")
    assert len(cases) == 1 + (amount > 1200)
    c = cases[0]
    assert c["remaining"] == max(0, 1200 - amount)
    assert c["status"] == ("OPEN" if amount < 1200 else "WRITTEN_OFF")
    check_pair(db.journal("m")[2:4], c["id"], "WRITEOFF", "clearing", "suspense", min(1200, amount))
    if amount < 1200:
        db.reverse(c["id"])
        check_pair(db.journal("m")[4:], c["id"], "RED", "suspense", "clearing", -800)
    else:
        with pytest.raises(ValueError):
            db.reverse(c["id"])
    if amount > 1200:
        assert cases[1]["amount"] == 22 and cases[1]["kind"] == "OVER"


def test_v3_over_not_written_off(db):
    db.ingest(batch(line(amount=1200), day=D, name="over1"))
    s1 = db.close("m", D, 3)
    assert s1["received"] == 1200 and s1["difference"] == 1200
    db.ingest(batch(line(amount=500), day=D + ONE, name="over2"))
    s2 = db.close("m", D + ONE, 3)
    assert s2["received"] == 500 and s2["difference"] == 500
    cases = db.cases("m")
    assert len(cases) == 2
    assert cases[0]["kind"] == "OVER" and cases[0]["status"] == "OPEN" and cases[0]["remaining"] == 1200
    assert cases[1]["kind"] == "OVER" and cases[1]["status"] == "OPEN" and cases[1]["remaining"] == 500
    assert all(j["event"] == "OPEN" for j in db.journal("m"))


def test_v3_no_leak(db):
    db.register(Merchant(merchant="other"))
    db.book(entry())
    db.close("m", D, 3)
    db.ingest(batch(line(merchant="other"), line(channel="card"), day=D + ONE))
    for merchant in ("m", "other"):
        assert db.close(merchant, D + ONE, 3)["received"] == 1200
    db.ingest(batch(line(), name="late", day=D + 2 * ONE))
    assert db.close("m", D + 2 * ONE, 3)["received"] == 1200
    assert all(c["status"] == "OPEN" for c in db.cases("m") + db.cases("other"))
    assert len(db.cases("m")) == 3 and len(db.cases("other")) == 1


def test_v3_reverse(db):
    db.ingest(batch(line()))
    db.close("m", D, 3)
    case, = db.cases("m")
    cid = case["id"]
    original = db.journal("m")
    with pytest.raises(ValueError):
        db.reverse(True)
    assert_plain_dict(db.reverse(cid), dict(case, remaining=0, status="REVERSED"))
    reopened = Engine(db.path)
    with pytest.raises(ValueError):
        reopened.reverse(cid)
    with pytest.raises(ValueError):
        reopened.reverse(-1)
    assert reopened.journal("m")[:2] == original
    check_pair(reopened.journal("m")[2:], cid, "RED", "clearing", "suspense", -1200)


def test_v3_atomic(db):
    with pytest.raises(ValueError):
        db.ingest(batch(line(), line()))
    with pytest.raises(ValueError):
        db.ingest(batch(line(), line(merchant="missing")))
    assert db.ingest(batch(line()))
    with pytest.raises(ValueError):
        db.ingest(batch(line(), line()))
    with pytest.raises(ValueError):
        db.ingest(batch(line("b"), line(), name="g"))
    assert db.ingest(batch(line("b"), name="g"))
    with pytest.raises(ValueError):
        db.ingest(batch(line("c")))
    with pytest.raises(ValueError):
        db.ingest(batch(line(), day=D + ONE))
    assert db.close("m", D, 3)["received"] == 2400
    assert db.ingest(batch(line())) is False


def test_v3_race(db):
    engines = [Engine(db.path) for _ in range(8)]
    def worker(i):
        rows = [line(), line("b", 38)]
        return engines[i % 8].ingest(batch(*rows[::1 if i % 2 else -1]))
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(worker, range(32)))
        assert results.count(True) == 1 and results.count(False) == 31
        closed = list(pool.map(lambda e: e.close("m", D, 3), engines))
    assert all(x["received"] == 1238 for x in closed)
    assert len(db.cases("m")) == 2 and len(db.journal("m")) == 4


def expected_fee(n):
    # Independent piecewise rational form with a common denominator of 2000.
    numerator = 20 * n if n <= 100000 else 12 * n + 800000 if n <= 500000 else 5 * n + 4300000
    q, r = divmod(numerator, 2000)
    return q + int(r >= 1000)


def test_v4_tiers():
    for limit in (100000, 500000):
        for n in range(limit - 500, limit + 501):
            assert fee(n) == expected_fee(n)
            assert type(fee(n)) is int
    for bad in (-1, True, 12.5):
        with pytest.raises(ValueError):
            fee(bad)
    assert incremental(49, 1) == 1
    assert incremental(99999, 400201) == expected_fee(500200) - 1000


def test_v4_exact():
    for n in range(10**17 - 1000, 10**17):
        assert fee(n) == expected_fee(n)


def test_v4_int64_overflow(db, tmp_path):
    big = 10**17
    for i in range(92):
        db.book(entry(f"b{i}", big, D))
    db.book(entry("tail", 23372036854775807, D))
    with pytest.raises(ValueError):
        db.book(entry("over", 1, D))
    with TestClient(create_app(tmp_path / "ov.sqlite")) as c:
        c.post("/v1/merchants", json={"merchant": "m"})
        for i in range(92):
            assert c.post("/v1/entries", json=entry(f"h{i}", big, D).model_dump(mode="json")).status_code == 200
        assert c.post("/v1/entries", json=entry("htail", 23372036854775807, D).model_dump(mode="json")).status_code == 200
        assert c.post("/v1/entries", json=entry("hover", 1, D).model_dump(mode="json")).status_code == 409


def raw(db):
    with sqlite3.connect(db.path) as conn:
        return conn.execute("SELECT * FROM statements ORDER BY day").fetchall()


def test_v4_history(db):
    # Populate real legacy rows independently of the upgraded close path.
    first = D - 3 * ONE
    for i in range(3):
        day = first + i * ONE
        db.book(entry(str(i), 200000, day))
        db.ingest(batch(line(str(i), 200000), day=day, name=str(i)))
        body = dict(day=str(day), merchant="m", gross=200000, received=200000, difference=0, fee=2000)
        with sqlite3.connect(db.path) as conn:
            conn.execute("INSERT INTO statements VALUES(?,?,?,?)", ("m", str(day), i + 1, json.dumps(body, indent=1)))
    before = raw(db)
    db = Engine(db.path)
    db.book(entry("x", 200, D))
    db.book(entry("y", 201, D + ONE))
    db.book(entry("z", 200, D + 2 * ONE))
    for _ in range(2):
        assert db.reprice("m", "2026-01") == {str(D): 1, str(D + ONE): 0}
        for i in range(3):
            assert db.close("m", first + i * ONE, 4) == json.loads(before[i][3])
        assert raw(db) == before
    assert db.close("m", D, 4)["fee"] == 1
    assert db.reprice("m", "2026-01") == {str(D + ONE): 0}
    assert db.close("m", D + ONE, 4)["fee"] == 0
    assert db.close("m", D + 2 * ONE, 4)["fee"] == 2
    assert raw(db)[:3] == before


def test_v4_months(db):
    db.register(Merchant(merchant="n"))
    for merchant in ["m", "n"]:
        for i, amount in enumerate([99000, 401000, 499999]):
            day = D + i * ONE
            db.book(entry(str(i), amount, day, merchant))
            db.book(entry(str(i), 345, day, merchant, "alt"))
    for merchant in ["n", "m"]:
        assert db.reprice(merchant, "2026-01") == {
            str(D): expected_fee(99345), str(D + ONE): expected_fee(500690) - expected_fee(99345)}
        for i, value in enumerate([expected_fee(99345), expected_fee(500690) - expected_fee(99345), expected_fee(500344)]):
            assert db.close(merchant, D + i * ONE, 4)["fee"] == value


def test_v4_http(tmp_path):
    path = tmp_path / "http.sqlite"
    with TestClient(create_app(path)) as c:
        c.post("/v1/merchants", json={"merchant": "m"})
        for i in range(2):
            assert c.post("/v1/entries", json=entry(str(i), 300000, D + i * ONE).model_dump(mode="json")).status_code == 200
        old = c.post(f"/v3/close/m/{D}").json()
        assert old["fee"] == 3000
        assert c.get("/v4/reprice/m/2026-01").json() == {str(D + ONE): 1450}
        case, = c.get("/v3/cases/m").json()
        url = f"/v3/reverse/{case['id']}"
        assert c.post(url).json()["status"] == "REVERSED"
        assert c.post(url).status_code == 409
        assert len(c.get("/v3/journal/m").json()) == 4
        payload = batch(line("0", 300000), day=D + ONE).model_dump(mode="json")
        for accepted in (True, False):
            assert c.post("/v1/batches", json=payload).json() == {"accepted": accepted}
    with TestClient(create_app(path)) as c:
        new = c.post(f"/v4/close/m/{D + ONE}").json()
        assert new == dict(merchant="m", day=str(D + ONE), gross=300000, received=300000, difference=0, fee=1450)
        assert c.get(f"/v1/statements/m/{D}").json() == old
        assert c.post(f"/v1/close/m/{D + ONE}").json() == new
        assert len(c.get("/v3/cases/m").json()) == 3


def test_dynamic_oracle(db):
    seed = secrets.randbits(64)
    print("oracle_seed", seed)
    rng = random.Random(seed)
    ny = Merchant(merchant="ny", zone="America/New_York", cutoff=90)
    db.register(ny)
    profiles = [("m", ZoneInfo("UTC"), 0), ("ny", ZoneInfo("America/New_York"), 90)]
    for merchant, zone, cutoff in profiles:
        previous = 0
        pending = {}
        for step in range(9):
            day = D + step * ONE
            if day.day == 1:
                previous = 0
            lines = []
            gross = received = 0
            expected = {}
            for ref, short in pending.items():
                paid = rng.randint(1, short + 100)
                lines.append(line(ref, paid, merchant=merchant))
                if paid > short:
                    expected[ref] = paid - short
                    received += paid - short
            pending = {}
            base_utc = (datetime.combine(day, datetime.min.time(), zone) + timedelta(minutes=cutoff)).astimezone(timezone.utc)
            for i in range(7):
                ref = str(rng.getrandbits(96))
                amt = rng.randint(1, 90000)
                paid = rng.choice([0, amt, rng.randint(1, 110000)])
                at = base_utc + timedelta(seconds=rng.randint(0, 72000))
                gross += amt
                received += paid
                assert db.book(Entry(merchant=merchant, channel="bank", ref=ref, amount=amt, at=at)) == day
                if paid:
                    lines.append(line(ref, paid, merchant=merchant))
                if paid != amt:
                    expected[ref] = paid - amt
                if paid < amt:
                    pending[ref] = amt - paid
            rng.shuffle(lines)
            db.ingest(batch(*lines, day=day, name=f"{merchant}-{step}"))
            snap = db.close(merchant, day, 4)
            assert_plain_dict(snap, dict(
                merchant=merchant, day=str(day), gross=gross, received=received,
                difference=received - gross, fee=expected_fee(previous + gross) - expected_fee(previous)))
            previous += gross
            cases = [c for c in db.cases(merchant) if c["day"] == str(day)]
            assert all(type(c) is dict for c in cases)
            assert len(cases) == len(expected)
            assert {c["ref"]: c["amount"] * (1 if c["kind"] == "OVER" else -1) for c in cases} == expected
        journal = db.journal(merchant)
        assert sum(r["debit"] for r in journal) == sum(r["credit"] for r in journal)
