import json
from collections import defaultdict
from datetime import date, timedelta

from .fee_calc import MAX_INT64, incremental
from .ledger import Ledger


class Engine(Ledger):
    def cases(self, merchant):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM cases WHERE merchant=? ORDER BY id", (merchant,))]

    def journal(self, merchant):
        with self.connection() as db:
            return [dict(row) for row in db.execute("""
                SELECT case_id,event,account,debit,credit FROM journal j
                JOIN cases c ON j.case_id=c.id WHERE c.merchant=? ORDER BY j.id
            """, (merchant,))]

    @staticmethod
    def _post(db, cid, kind, event, amount):
        debit, credit = "suspense", "clearing"
        if kind == "OVER":
            debit, credit = credit, debit
        if event == "WRITEOFF":
            debit, credit = credit, debit
        if event == "RED":
            amount = -amount
        db.executemany(
            "INSERT INTO journal(case_id,event,account,debit,credit) VALUES(?,?,?,?,?)",
            [(cid, event, debit, amount, 0), (cid, event, credit, 0, amount)])

    def reverse(self, case_id):
        if type(case_id) is not int or case_id <= 0:
            raise ValueError("invalid case id")
        with self.transaction() as db:
            case = db.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            if not case or case["status"] != "OPEN":
                raise ValueError("case not open")
            self._post(db, case_id, case["kind"], "RED", case["remaining"])
            db.execute("UPDATE cases SET remaining=0,status='REVERSED' WHERE id=?", (case_id,))
            return dict(case, remaining=0, status="REVERSED")

    def _apply_late(self, db, merchant, day, channel, ref, cash):
        prior = (day - timedelta(days=1)).isoformat()
        case = db.execute("""
            SELECT id,remaining FROM cases WHERE merchant=? AND day=?
            AND channel=? AND ref=? AND status='OPEN' AND kind='SHORT'
        """, (merchant, prior, channel, ref)).fetchone()
        if not case:
            return cash
        offset = min(cash, case["remaining"])
        left = case["remaining"] - offset
        status = "OPEN" if left else "WRITTEN_OFF"
        db.execute("UPDATE cases SET remaining=?,status=? WHERE id=?", (left, status, case["id"]))
        self._post(db, case["id"], "SHORT", "WRITEOFF", offset)
        return cash - offset

    def _reconcile(self, db, merchant, day, version):
        key = (merchant, day.isoformat())
        entries = {(c, r): n for c, r, n in db.execute(
            "SELECT channel,ref,amount FROM entries WHERE merchant=? AND day=?", key)}
        receipts = {(c, r): n for c, r, n in db.execute(
            "SELECT channel,ref,amount FROM receipts WHERE merchant=? AND day=?", key)}
        if version >= 3:
            for channel, ref in sorted(entries.keys() | receipts.keys()):
                pair = (channel, ref)
                if pair in receipts:
                    receipts[pair] = self._apply_late(db, merchant, day, channel, ref, receipts[pair])
                delta = receipts.get(pair, 0) - entries.get(pair, 0)
                if delta:
                    kind = "SHORT" if delta < 0 else "OVER"
                    amount = abs(delta)
                    cid = db.execute("""
                        INSERT INTO cases(merchant,channel,ref,day,kind,amount,remaining,status)
                        VALUES(?,?,?,?,?,?,?,'OPEN')
                    """, (merchant, channel, ref, key[1], kind, amount, amount)).lastrowid
                    self._post(db, cid, kind, "OPEN", amount)
        gross = sum(entries.values())
        received = sum(receipts.values())
        if gross > MAX_INT64 or received > MAX_INT64:
            raise ValueError("int64 overflow")
        return gross, received

    def close(self, merchant, day, version=1):
        if type(version) is not int or version not in range(1, 5):
            raise ValueError("unsupported version")
        key = (merchant, day.isoformat())
        with self.transaction() as db:
            self.profile(db, merchant)
            saved = db.execute("SELECT body FROM statements WHERE merchant=? AND day=?", key).fetchone()
            if saved:
                return json.loads(saved[0])
            self.check_open(db, merchant, day)
            gross, received = self._reconcile(db, merchant, day, version)
            charge = (gross * 100 + 5000) // 10000
            if version == 4:
                first = day.replace(day=1).isoformat()
                previous = sum(
                    row[0] for row in db.execute(
                        "SELECT amount FROM entries WHERE merchant=? AND day>=? AND day<?",
                        (merchant, first, key[1]),
                    )
                )
                if previous + gross > MAX_INT64:
                    raise ValueError("int64 overflow")
                charge = incremental(previous, gross)
            result = dict(merchant=merchant, day=key[1], gross=gross, received=received,
                          difference=received - gross, fee=charge)
            db.execute("INSERT INTO statements VALUES(?,?,?,?)", (*key, version, json.dumps(result)))
            return result

    def reprice(self, merchant, month):
        first = date.fromisoformat(month + "-01")
        if first.isoformat()[:7] != month:
            raise ValueError("invalid month")
        with self.connection() as db:
            self.profile(db, merchant)
            max_closed_row = db.execute(
                "SELECT max(day) FROM statements WHERE merchant=?", (merchant,)
            ).fetchone()
            max_closed = max_closed_row[0] if max_closed_row else None
            closed_days = {
                row[0] for row in db.execute(
                    "SELECT day FROM statements WHERE merchant=? AND day BETWEEN ? AND ?",
                    (merchant, month + "-01", month + "-31"),
                )
            }
            by_day = defaultdict(int)
            for day, amount in db.execute(
                "SELECT day,amount FROM entries WHERE merchant=? AND day BETWEEN ? AND ?",
                (merchant, month + "-01", month + "-31"),
            ):
                by_day[day] += amount
            result = {}
            previous = 0
            for day in sorted(by_day):
                gross = by_day[day]
                if previous + gross > MAX_INT64:
                    raise ValueError("int64 overflow")
                if day not in closed_days and (max_closed is None or day > max_closed):
                    result[day] = incremental(previous, gross)
                previous += gross
            return result
