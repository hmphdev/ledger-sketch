# The ledger write is the commit point

Small, deterministic sketch of a payout path — stdlib only, no clock, no network.
It exists to show one decision instead of arguing about it.

Run it: `python3 scenarios.py`

```
naive design — the version written first
[BAD] double click on the pay button (racing)              2 violation(s): 2 payouts from one click, 2 row(s) left behind
[BAD] crash between broadcast and the ledger write         ORPHANED: balance debited, no recorded tx

same scenarios, ledger write as the commit point
[ok ] double click on the pay button                       clean
[ok ] crash between commit and broadcast                   clean
[ok ] seller deleted while money is in flight              clean

clean run for comparison
[ok ] happy path reconciles                                clean
```

## The bug the naive version has

Money moves first, then the row is written. So there is a window where USDC is out
and nothing on the ledger says so. Every monotonic retry through that window pays
again, and after a crash nobody can tell whether it paid or not — so nobody can
safely retry it at all.

The fix is ordering, not machinery: write the intent, then move money, then write
the tx. Now a crash leaves a row that says "in flight, here's the tx" and a sweeper
finishes it instead of a human guessing.

**Payouts settle to a treasury address**, never straight to a seller, so the ledger
and the chain agree even if the seller row is deleted mid-flight — the seller keeps
the payable, the signed money has a home.

`request()` is the other half: a rarer second bug sitting behind the first. Two
clicks both read "nothing pending", so the loser has to *join* the winner rather
than 409. Unconditional retry fails 100% and trains the caller to re-click.

## What is modelled

DynamoDB shape — conditional writes are real, read-then-write is not atomic.
Single JSON-per-test in the real system would do; a table gets us `attribute_not_exists`.
Reconciliation is the net: a stuck payout, a negative balance, an orphan row, or a
reused nonce each come back as a named violation. On-chain is faked (`Chain`) with
one nonce counter, because reused nonces are the failure worth modelling.

Not modelled, on purpose: batching, signing infrastructure, KMS, fees, confirmation
depth, partial confirmation. It's a sketch, not a service.
