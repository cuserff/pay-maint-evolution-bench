import json
import sqlite3
from contextlib import contextmanager
from datetime import timedelta

from .cutoff import business_day
from .models import Merchant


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
            db.execute("INSERT INTO entries VALUES(?,?,?,?,?)",
                       (entry.merchant, entry.channel, entry.ref, day.isoformat(), entry.amount))
            return day

    def ingest(self, batch):
        day = batch.settled - timedelta(days=1)
        with self.transaction() as db:
            db.execute("INSERT INTO batches VALUES(?,?)", (batch.batch, batch.model_dump_json()))
            for line in batch.lines:
                self.profile(db, line.merchant)
                self.check_open(db, line.merchant, day)
                db.execute("INSERT INTO receipts VALUES(?,?,?,?,?)",
                           (line.merchant, line.channel, line.ref, day.isoformat(), line.amount))
            return True

    def statement(self, merchant, day):
        with self.connection() as db:
            row = db.execute("SELECT body FROM statements WHERE merchant=? AND day=?",
                             (merchant, day.isoformat())).fetchone()
            return json.loads(row[0]) if row else None
