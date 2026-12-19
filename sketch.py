"""Ledger sketch — the money path reduced to its invariants.

Deterministic, stdlib only, no network, no clock. Two modes:
  Payments(naive=True)   the version everybody writes first
  Payments(naive=False)  the one that survives retries, replay and a crash

The point is not the currency adapter, it's which write is the commit point.
Run scenarios.py.
"""
import itertools
import threading
import time


class ConditionFailed(Exception):
    pass


class Table:
    """DynamoDB-shaped: conditional writes, read-then-write is not atomic."""

    def __init__(self):
        self.d = {}
        self.lock = threading.RLock()

    def get(self, key):
        with self.lock:
            return self.d.get(key)

    def put(self, key, value):
        with self.lock:
            self.d[key] = value

    def put_if_absent(self, key, value):
        with self.lock:
            if key in self.d:
                raise ConditionFailed(key)
            self.d[key] = value

    def items(self, prefix=""):
        with self.lock:
            return [(k, v) for k, v in self.d.items() if k[0] == prefix]


class Chain:
    """Treasury account. One nonce counter, so two sends on one nonce is a fault."""

    def __init__(self):
        self.nonces = itertools.count()
        self.sent = {}
        self.confirmed = set()
        self.replaced = 0

    def send(self, amount, to):
        nonce = next(self.nonces)
        tx = "0x%04d" % nonce
        self.sent[nonce] = {"tx": tx, "amount": amount, "to": to}
        return tx

    def confirm(self, tx):
        self.confirmed.add(tx)


class Payments:
    def __init__(self, naive=False):
        self.naive = naive
        self.db = Table()
        self.chain = Chain()
        self.treasury = "0xTREASURY"
        self._n = itertools.count()
        self._lock = threading.Lock()

    # ---- accrual: the ONLY writer of `available` -------------------------
    def accrue(self, seller, amount):
        bal = self.db.get(("bal", seller)) or 0
        self.db.put(("bal", seller), bal + amount)
        n = next(self._n)
        self.db.put(("ledger", n), {"kind": "accrue", "seller": seller, "amount": amount})

    # ---- request: one idempotency key must never become two payments ----
    def request(self, seller, idem):
        payout = "po_%d" % next(self._n)

        if self.naive:
            # read-then-write: two clicks both see "nothing pending" and both win
            busy = any(p["state"] == "PENDING" for _, p in self.db.items("pending"))
            time.sleep(0.002)          # the read-to-write window, in the real world
            if busy:
                raise ConditionFailed("already pending")
            self.db.put(("idem", idem), {"seller": seller, "payout": payout})
            self.db.put(("pending", seller), {"id": payout, "state": "PENDING"})
            self.db.put(("payout", payout), {
                "id": payout, "seller": seller, "state": "PENDING", "tx": None})
            return payout

        try:
            self.db.put_if_absent(("idem", idem), {"seller": seller, "payout": payout})
        except ConditionFailed:
            return self.db.get(("idem", idem))["payout"]  # loser joins the winner

        self.db.put_if_absent(("pending", seller), {"id": payout, "state": "PENDING"})
        self.db.put_if_absent(("payout", payout), {
            "id": payout, "seller": seller, "state": "PENDING", "tx": None})
        return payout

    # ---- pay: the ledger row is the commit point, before money moves ----
    def pay(self, seller, amount, crash_after_send=False):
        payout = (self.db.get(("pending", seller)) or {}).get("id")
        if payout is None:
            raise ConditionFailed("no pending payout")

        self.db.put(("bal", seller), (self.db.get(("bal", seller)) or 0) - amount)

        if self.naive:
            tx = self.chain.send(amount, seller)          # money moves first
            if crash_after_send:
                raise Crash(tx)
            rec = self.db.get(("payout", payout))
            rec.update(state="SENT", tx=tx)
            self.db.put(("payout", payout), rec)
        else:
            rec = self.db.get(("payout", payout))
            rec["state"] = "PENDING_BROADCAST"            # ...this row is the money
            self.db.put(("payout", payout), rec)
            tx = self.chain.send(amount, self.treasury)   # settle to treasury
            rec.update(state="SENT", tx=tx, to=self.treasury)
            self.db.put(("payout", payout), rec)
            if crash_after_send:
                raise Crash(tx)

        self.db.put(("pending", seller), None)
        return tx

    def confirm(self, payout):
        rec = self.db.get(("payout", payout))
        rec["state"] = "CONFIRMED"
        self.db.put(("payout", payout), rec)
        self.chain.confirm(rec["tx"])

    def seller_deleted(self, seller):
        self.db.put(("gone", seller), True)
        # naive: the payee is the seller address, so a live payout is orphaned.
        # guarded: payee was treasury, so ledger and chain still agree.

    def traceable(self):
        """Can the table alone say what happened to every debited cent?"""
        for _, rec in self.db.items("payout"):
            if rec.get("tx") is None:
                return False                     # no tx anywhere: did money move?
        return True

    # ---- reconcile: the net. Empty list means we can go home ------------
    def reconcile(self):
        v = []
        ledger = [r for _, r in self.db.items("ledger")]

        for key, rec in self.db.items("payout"):
            pid = rec["id"]
            if rec.get("tx") and rec["tx"] not in self.chain.confirmed \
                    and rec["state"] == "CONFIRMED":
                v.append(f"{pid}: marked confirmed, chain disagrees")
            if rec.get("tx") and rec["tx"] not in {x["tx"] for x in self.chain.sent.values()}:
                v.append(f"{pid}: has tx, chain has no such tx")
            if rec["state"] in ("SENT", "PENDING_BROADCAST") and not rec.get("tx"):
                v.append(f"{pid}: in flight with no recorded tx")

        for seller, bal in self.db.items("bal"):
            acc = sum(r["amount"] for r in ledger
                      if r["kind"] == "accrue" and r["seller"] == seller)
            if bal < 0:
                v.append(f"{seller}: negative balance")
            if self.db.get(("gone", seller)) and bal > 0 and not self.db.get(("pending", seller)):
                v.append(f"{seller}: owes {bal} but is gone with no payout")

        for _, rec in self.db.items("payout"):
            pointer = (self.db.get(("pending", rec["seller"])) or {}).get("id")
            if rec["state"] == "PENDING" and rec["id"] != pointer:
                v.append(f"{rec['id']}: orphan PENDING row nothing points at")

        live = sum(1 for _, r in self.db.items("payout")
                   if r["state"] == "PENDING_BROADCAST")
        if live > 0:
            v.append(f"{live} payout(s) in flight past the commit point — aged, needs a look")

        nonces = [n for n in self.chain.sent]
        if len(nonces) != len(set(nonces)):
            v.append("nonce reused")
        return v


class Crash(Exception):
    def __init__(self, tx):
        self.tx = tx
