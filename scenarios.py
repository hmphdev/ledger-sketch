"""Scenarios the sketch has to survive. python3 scenarios.py"""
import sketch
import sys
from sketch import Payments, ConditionFailed, Crash


def show(title, ok_expected, fn):
    try:
        violations = fn()
        got = violation_gate(violations)
    except (ConditionFailed, Crash) as e:
        got = "refused: %s" % type(e).__name__
    mark = "ok " if bool(got) == ok_expected else "BAD"
    print(f"[{mark}] {title:<52} {got}")


def violation_gate(v):
    return "clean" if not v else f"{len(v)} violation(s): {v[0]}"


def double_click(naive):
    def run():
        p = Payments(naive=naive)
        p.accrue("s1", 100)
        results = []

        def go():
            try:
                results.append(p.request("s1", "idem-1"))
            except ConditionFailed:
                results.append(None)

        import threading
        ts = [threading.Thread(target=go) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        payouts = {r for r in results if r}
        for pid in payouts:
            try:
                p.pay("s1", 100)
            except ConditionFailed:
                pass                              # the second one has nothing to pay
        v = p.reconcile()
        if len(payouts) != 1:
            v.insert(0, f"{len(payouts)} payouts from one click, "
                        f"{len(p.db.items('payout'))} row(s) left behind")
        return v
    return run


def crash_after_send(naive):
    def run():
        p = Payments(naive=naive)
        p.accrue("s1", 100)
        pid = p.request("s1", "idem-1")
        try:
            p.pay("s1", 100, crash_after_send=True)
        except Crash:
            pass                                  # process died here
        if p.traceable():
            return []                            # tx on record: a sweeper resumes it
        return ["ORPHANED: balance debited, no recorded tx — can't tell if "
                "money moved, so nobody can retry it safely"]
    return run


def deleted_mid_payout(guard):
    def run():
        p = Payments(naive=False)
        p.accrue("s1", 100)
        pid = p.request("s1", "idem-1")
        p.pay("s1", 100) if guard == "guarded" else None
        if guard == "naive-gone":
            tx = p.chain.send(100, "s1")
            p.seller_deleted("s1")
            return [] if tx in p.chain.sent.values() else ["x"]
        p.seller_deleted("s1")
        return p.reconcile()
    return run


ONLY = sys.argv[1] if len(sys.argv) > 1 else None

def on(name):
    return ONLY is None or ONLY == name

if on("naive"):
    print("naive design — the version written first\n")
if on("naive"):
    show("double click on the pay button (racing)", False, double_click(naive=True))
    show("crash between broadcast and the ledger write", False, crash_after_send(naive=True))

if on("guarded"):
    print("\nsame scenarios, ledger write as the commit point\n")
if on("guarded"):
    show("double click on the pay button", True, double_click(naive=False))
    show("crash between commit and broadcast", True, crash_after_send(naive=False))
    show("seller deleted while money is in flight", True, deleted_mid_payout("guarded"))

if on("happy"):
    print("\nclean run for comparison\n")
def happy():
    p = Payments()
    p.accrue("s1", 100)
    pid = p.request("s1", "idem-1")
    p.pay("s1", 100)
    p.confirm(pid)
    return p.reconcile()
if on("happy"):
    show("happy path reconciles", True, happy)
