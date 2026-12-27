import json

from .fee_calc import incremental
from .ledger import Ledger


class Engine(Ledger):
    def close(self, merchant, day, version=1):
        key = (merchant, day.isoformat())
        with self.transaction() as db:
            self.profile(db, merchant)
            saved = db.execute("SELECT body FROM statements WHERE merchant=? AND day=?", key).fetchone()
            if saved:
                return json.loads(saved[0])
            self.check_open(db, merchant, day)
            gross = db.execute("SELECT coalesce(sum(amount),0) FROM entries WHERE merchant=? AND day=?", key).fetchone()[0]
            received = db.execute("SELECT coalesce(sum(amount),0) FROM receipts WHERE merchant=? AND day=?", key).fetchone()[0]
            result = dict(merchant=merchant, day=key[1], gross=gross, received=received,
                          difference=received - gross, fee=incremental(0, gross))
            db.execute("INSERT INTO statements VALUES(?,?,?,?)", (*key, version, json.dumps(result)))
            return result

    def cases(self, merchant):
        return []

    def journal(self, merchant):
        return []

    def reverse(self, case_id):
        raise ValueError("no such case")

    def reprice(self, merchant, month):
        return {}
