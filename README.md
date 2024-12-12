# FinOps Reconciliation Agent

Month-end cash reconciliation means matching the bank feed against the general ledger, with the payment processor sitting in between. Most of the work is explaining why the numbers don't match: processor fees, FX, timing, typos, duplicates, things nobody booked. This agent works through those passes and leaves **zero unexplained difference**. It **proposes** journal entries for a controller to approve and never posts them itself.

Part of an applied line of work that builds on [Governed Decision-Intelligence (2023)](https://github.com/mesbas/governed-decision-intelligence) and the [governed agentic platform (2023)](https://github.com/mesbas/governed-agentic-platform): automation does the matching, and accountable people approve anything that changes the books.

## Passes

| # | Pass | Catches |
|---|---|---|
| 1 | Exact | Same amount and reference, dates within 3 days |
| 2 | Processor payout | One net bank deposit matched to the N gross ledger entries in that payout, with fees separated out |
| 3 | FX | A foreign-currency entry that settled within 2% of the reference rate, with the FX gain or loss computed |
| 4 | Duplicate | A second identical bank line for something already matched |
| 5 | Discrepancy | Same reference with a different amount, including detection of digit transpositions |
| 6 | In transit | Ledger entries whose payout lands after period end |
| 7 | Bank-only | Unbooked bank fees, plus receipts nobody booked |
| 8 | Ledger-only | Expected receipts that never arrived |

Every bank line and ledger entry ends up in exactly one place, and the difference is broken down by reason. The tests enforce both.

## Quick start

```bash
pip install -e ".[dev]"
python -m recon.demo
pytest
```

October 2026 sample (9 bank lines, 16 ledger entries, 3 processor payouts):

```
Bank receipts net: $43,980.42. Ledger cash entries (USD): $42,598.49.
Difference: $1,381.93, unexplained: $0.00.

| Reason                 | Amount    |
|------------------------|-----------|
| amount discrepancy     | +270.00   |   4,250 booked, 4,520 received: transposed digits
| duplicate in bank feed | +2,000.00 |   same wire posted twice
| fx difference          | +32.00    |   EUR settled at 1.0840 vs 1.0800 booked
| in transit             | -1,775.00 |   late-October card payments paid out Nov 3
| missing in ledger      | +1,200.00 |   vendor refund nobody booked
| processor fees         | -320.07   |   two payouts net of fees
| unbooked bank fee      | -25.00    |   incoming wire fee
```

It also produces five proposed journal entries (processor fees, FX gain, the transposition correction, the bank fee), each marked *proposed, requires controller approval*. The agent doesn't guess an account for the unexplained $1,200 refund. It flags the refund for a person to identify.

## Inputs

| Table | Columns |
|---|---|
| bank | `line_id, date, amount, description, reference` |
| ledger | `entry_id, date, amount, currency, description, reference` |
| charges | `charge_id, date, gross, fee, payout_id, invoice_ref` |
| payouts | `payout_id, date_paid, net` |

## License

MIT
