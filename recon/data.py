"""A month of October 2026 cash activity with the usual reconciliation problems built in.

- card payments: the ledger books the gross invoice amount, the processor pays
  out batches net of fees two days later
- a EUR invoice settled in USD at a slightly different rate
- a wire booked with transposed digits (4,250 vs 4,520)
- a wire duplicated in the bank feed
- a vendor refund in the bank that nobody booked
- a bank wire fee that nobody booked
- two late-October card payments whose payout lands in November (in transit)
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

PERIOD = ("2026-10-01", "2026-10-31")
FX_REFERENCE = {"USD": 1.0, "EUR": 1.08}


@dataclass
class ReconData:
    bank: pd.DataFrame
    ledger: pd.DataFrame
    charges: pd.DataFrame
    payouts: pd.DataFrame


def _fee(gross: float) -> float:
    return round(gross * 0.029 + 0.30, 2)


def sample_period() -> ReconData:
    card = [
        ("INV-1001", "2026-10-03", 1200.00, "P-1"),
        ("INV-1002", "2026-10-03", 349.99, "P-1"),
        ("INV-1003", "2026-10-04", 2400.00, "P-1"),
        ("INV-1004", "2026-10-05", 89.50, "P-1"),
        ("INV-1005", "2026-10-05", 760.00, "P-1"),
        ("INV-1006", "2026-10-14", 1850.00, "P-2"),
        ("INV-1007", "2026-10-15", 420.00, "P-2"),
        ("INV-1008", "2026-10-15", 3125.00, "P-2"),
        ("INV-1009", "2026-10-16", 99.00, "P-2"),
        ("INV-1010", "2026-10-16", 640.00, "P-2"),
        ("INV-1011", "2026-10-30", 1500.00, "P-3"),
        ("INV-1012", "2026-10-31", 275.00, "P-3"),
    ]
    charges = pd.DataFrame(
        [(f"ch_{i:03d}", d, g, _fee(g), p, inv) for i, (inv, d, g, p) in enumerate(card)],
        columns=["charge_id", "date", "gross", "fee", "payout_id", "invoice_ref"],
    )
    payout_dates = {"P-1": "2026-10-07", "P-2": "2026-10-18", "P-3": "2026-11-03"}
    payouts = (
        charges.assign(net=charges.gross - charges.fee)
        .groupby("payout_id", as_index=False)["net"].sum()
        .assign(date_paid=lambda d: d.payout_id.map(payout_dates))
    )
    payouts["net"] = payouts["net"].round(2)

    ledger_rows = [(f"L-{i:03d}", d, g, "USD", f"Card payment {inv}", inv) for i, (inv, d, g, _) in enumerate(card)]
    ledger_rows += [
        ("L-100", "2026-10-09", 15000.00, "USD", "Wire from Northwind Ltd", "INV-2001"),
        ("L-101", "2026-10-21", 4250.00, "USD", "Wire from Contoso", "INV-2002"),
        ("L-102", "2026-10-22", 2000.00, "USD", "Wire from Fabrikam", "INV-2003"),
        ("L-103", "2026-10-24", 8000.00, "EUR", "SEPA from Bergmann GmbH", "INV-3001"),
    ]
    ledger = pd.DataFrame(ledger_rows, columns=["entry_id", "date", "amount", "currency", "description", "reference"])

    p = payouts.set_index("payout_id")
    bank = pd.DataFrame(
        [
            ("B-01", "2026-10-07", p.loc["P-1", "net"], "STRIPE PAYOUT P-1", "P-1"),
            ("B-02", "2026-10-10", 15000.00, "WIRE IN NORTHWIND LTD INV-2001", "INV-2001"),
            ("B-03", "2026-10-10", -25.00, "INCOMING WIRE FEE", ""),
            ("B-04", "2026-10-18", p.loc["P-2", "net"], "STRIPE PAYOUT P-2", "P-2"),
            ("B-05", "2026-10-21", 4520.00, "WIRE IN CONTOSO INV-2002", "INV-2002"),
            ("B-06", "2026-10-22", 2000.00, "WIRE IN FABRIKAM INV-2003", "INV-2003"),
            ("B-07", "2026-10-22", 2000.00, "WIRE IN FABRIKAM INV-2003", "INV-2003"),
            ("B-08", "2026-10-27", 8672.00, "INTL WIRE BERGMANN GMBH INV-3001", "INV-3001"),
            ("B-09", "2026-10-29", 1200.00, "ACH CREDIT REFUND ACME SUPPLY", ""),
        ],
        columns=["line_id", "date", "amount", "description", "reference"],
    )
    for df in (bank, ledger, charges, payouts):
        date_col = "date_paid" if "date_paid" in df else "date"
        df[date_col] = pd.to_datetime(df[date_col])
    return ReconData(bank, ledger, charges, payouts)
