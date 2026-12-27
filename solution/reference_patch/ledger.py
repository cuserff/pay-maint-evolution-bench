import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import timedelta

from .cutoff import business_day
from .models import Batch, Merchant

MAX_INT64 = (1 << 63) - 1


class Ledger:
    def __init__(self, path):
        self.path = str(path)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS merchants(
                  merchant TEXT PRIMARY KEY, zone TEXT, cutoff INTEGER);
                CREATE TABLE IF NOT EXISTS entries(
                  merchant TEXT, channel TEXT, ref TEXT, day TEXT, amount INTEGER,
                  PRIMARY KEY(merchant,channel,ref));
                CREATE TABLE IF NOT EXISTS batches(batch TEXT PRIMARY KEY, payload TEXT);
                CREATE TABLE IF NOT EXISTS receipts(
                  merchant TEXT, channel TEXT, ref TEXT, day TEXT, amount INTEGER,
                  PRIMARY KEY(merchant,channel,ref,day));
                CREATE TABLE IF NOT EXISTS statements(
                  merchant TEXT, day TEXT, version INTEGER, body TEXT,
                  PRIMARY KEY(merchant,day));
                CREATE TABLE IF NOT EXISTS cases(
                  id INTEGER PRIMARY KEY, merchant TEXT, channel TEXT, ref TEXT,
                  day TEXT, kind TEXT, amount INTEGER, remaining INTEGER, status TEXT,
                  UNIQUE(merchant,channel,ref,day));
                CREATE TABLE IF NOT EXISTS journal(
                  id INTEGER PRIMARY KEY, case_id INTEGER, event TEXT, account TEXT,
                  debit INTEGER NOT NULL, credit INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS entries_by_day ON entries(merchant,day);
                CREATE INDEX IF NOT EXISTS receipts_by_day ON receipts(merchant,day);
                CREATE INDEX IF NOT EXISTS journal_by_case ON journal(case_id);
                CREATE TRIGGER IF NOT EXISTS statements_no_update BEFORE UPDATE ON statements
                  BEGIN SELECT RAISE(ABORT,'immutable statement'); END;
                CREATE TRIGGER IF NOT EXISTS statements_no_delete BEFORE DELETE ON statements
                  BEGIN SELECT RAISE(ABORT,'immutable statement'); END;
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        except sqlite3.IntegrityError as exc:
            raise ValueError("conflicting record") from exc
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def register(self, profile):
        with self.transaction() as db:
            db.execute("INSERT INTO merchants VALUES(?,?,?)",
                       (profile.merchant, profile.zone, profile.cutoff))

    @staticmethod
    def profile(db, merchant):
        row = db.execute("SELECT * FROM merchants WHERE merchant=?", (merchant,)).fetchone()
        if row is None:
            raise ValueError("unknown merchant")
        return Merchant(**dict(row))

    @staticmethod
    def check_open(db, merchant, day):
        if db.execute("SELECT 1 FROM statements WHERE merchant=? AND day>=?",
                      (merchant, day.isoformat())).fetchone():
            raise ValueError("period closed")

    def book(self, entry):
        with self.transaction() as db:
            day = business_day(entry.at, self.profile(db, entry.merchant))
            self.check_open(db, entry.merchant, day)
            month = day.isoformat()[:7]
            month_total = sum(
                row[0] for row in db.execute(
                    "SELECT amount FROM entries WHERE merchant=? AND day BETWEEN ? AND ?",
                    (entry.merchant, month + "-01", month + "-31"),
                )
            )
            if month_total + entry.amount > MAX_INT64:
                raise ValueError("int64 overflow")
            db.execute("INSERT INTO entries VALUES(?,?,?,?,?)",
                       (entry.merchant, entry.channel, entry.ref, day.isoformat(), entry.amount))
            return day

    def ingest(self, batch):
        day = batch.settled - timedelta(days=1)
        day_iso = day.isoformat()
        with self.transaction() as db:
            old = db.execute("SELECT payload FROM batches WHERE batch=?", (batch.batch,)).fetchone()
            if old:
                previous = Batch.model_validate_json(old[0])
                if previous.settled != batch.settled or Counter(previous.lines) != Counter(batch.lines):
                    raise ValueError("batch identity conflict")
                return False
            db.execute("INSERT INTO batches VALUES(?,?)", (batch.batch, batch.model_dump_json()))
            added_by_merchant = defaultdict(int)
            for line in batch.lines:
                self.profile(db, line.merchant)
                self.check_open(db, line.merchant, day)
                added_by_merchant[line.merchant] += line.amount
                db.execute("INSERT INTO receipts VALUES(?,?,?,?,?)",
                           (line.merchant, line.channel, line.ref, day_iso, line.amount))
            for merchant, added in added_by_merchant.items():
                day_total = sum(
                    row[0] for row in db.execute(
                        "SELECT amount FROM receipts WHERE merchant=? AND day=?",
                        (merchant, day_iso),
                    )
                )
                if day_total > MAX_INT64 or added > MAX_INT64:
                    raise ValueError("int64 overflow")
            return True

    def statement(self, merchant, day):
        with self.connection() as db:
            row = db.execute("SELECT body FROM statements WHERE merchant=? AND day=?",
                             (merchant, day.isoformat())).fetchone()
            return json.loads(row[0]) if row else None
