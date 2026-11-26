"""Multi-pass reconciliation with explanations and proposed journal entries.

Passes, from most to least certain:
  1. exact          same amount and reference, dates within tolerance
  2. payout         a bank deposit equals a processor payout; match it to the
                    ledger entries for that payout's charges and explain fees
  3. fx             a foreign-currency entry matches within an FX tolerance
  4. duplicate      a second identical bank line for something already matched
  5. discrepancy    same reference, different amount (flags digit transpositions)
  6. in transit     ledger entries whose payout lands after period end
  7. bank-only      bank fees and unbooked receipts
  8. ledger-only    anything left in the ledger
Every bank line and ledger entry ends up in exactly one place, and every
dollar of difference is attributed to a reason. Journal entries are proposed,
never posted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from .data import FX_REFERENCE, ReconData


@dataclass
class Match:
    bank_ids: list[str]
    ledger_ids: list[str]
    method: str
    bank_amount: float
    ledger_amount_usd: float
    note: str = ""

    @property
    def difference(self) -> float:
        return round(self.bank_amount - self.ledger_amount_usd, 2)


@dataclass
class Exception_:
    kind: str
    ids: list[str]
    bank_amount: float
    ledger_amount_usd: float
    detail: str
    action: str

    @property
    def difference(self) -> float:
        return round(self.bank_amount - self.ledger_amount_usd, 2)


@dataclass
class JournalEntry:
    debit: str
    credit: str
    amount: float
    memo: str
    status: str = "proposed - requires controller approval"


@dataclass
class ReconReport:
    period: tuple[str, str]
    matches: list[Match] = field(default_factory=list)
    exceptions: list[Exception_] = field(default_factory=list)
    journal_entries: list[JournalEntry] = field(default_factory=list)
    bank_total: float = 0.0
    ledger_total_usd: float = 0.0
    trace: list[str] = field(default_factory=list)

    @property
    def difference(self) -> float:
        return round(self.bank_total - self.ledger_total_usd, 2)

    def difference_by_reason(self) -> pd.Series:
        rows = [(m.method, m.difference) for m in self.matches if m.difference]
        rows += [(e.kind, e.difference) for e in self.exceptions]
        if not rows:
            return pd.Series(dtype=float)
        return pd.DataFrame(rows, columns=["reason", "amount"]).groupby("reason")["amount"].sum().round(2)

    @property
    def unexplained(self) -> float:
        return round(self.difference - float(self.difference_by_reason().sum()), 2)

    def to_markdown(self) -> str:
        lines = [
            f"# Cash reconciliation {self.period[0]} to {self.period[1]}",
            "",
            f"Bank receipts net: **${self.bank_total:,.2f}**. Ledger cash entries (USD): **${self.ledger_total_usd:,.2f}**. "
            f"Difference: **${self.difference:,.2f}**, unexplained: **${self.unexplained:,.2f}**.",
            "",
            "## Matched",
            "",
            "| Method | Bank | Ledger | Difference | Note |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {m.method} | {', '.join(m.bank_ids)} | {', '.join(m.ledger_ids)} | {m.difference:+,.2f} | {m.note} |"
            for m in self.matches
        ]
        lines += ["", "## Exceptions", "", "| Type | Items | Difference | Detail | Suggested action |", "|---|---|---|---|---|"]
        lines += [
            f"| {e.kind} | {', '.join(e.ids)} | {e.difference:+,.2f} | {e.detail} | {e.action} |" for e in self.exceptions
        ]
        lines += ["", "## Difference explained by reason", "", "| Reason | Amount |", "|---|---|"]
        lines += [f"| {r} | {a:+,.2f} |" for r, a in self.difference_by_reason().items()]
        lines += ["", "## Proposed journal entries", "", "| Debit | Credit | Amount | Memo | Status |", "|---|---|---|---|---|"]
        lines += [f"| {j.debit} | {j.credit} | {j.amount:,.2f} | {j.memo} | {j.status} |" for j in self.journal_entries]
        lines += ["", "## Agent trace", ""] + [f"{i}. {t}" for i, t in enumerate(self.trace, 1)]
        return "\n".join(lines) + "\n"


def _is_transposition(a: float, b: float) -> bool:
    """Two amounts that differ only by swapping two adjacent digits."""
    sa, sb = f"{a:.2f}".replace(".", ""), f"{b:.2f}".replace(".", "")
    if len(sa) != len(sb):
        return False
    diffs = [i for i, (x, y) in enumerate(zip(sa, sb)) if x != y]
    return len(diffs) == 2 and diffs[1] == diffs[0] + 1 and sa[diffs[0]] == sb[diffs[1]] and sa[diffs[1]] == sb[diffs[0]]


class ReconciliationAgent:
    def __init__(self, date_tolerance_days: int = 3, fx_tolerance: float = 0.02, fx_rates: dict[str, float] | None = None):
        self.date_tol = pd.Timedelta(days=date_tolerance_days)
        self.fx_tol = fx_tolerance
        self.fx = fx_rates or FX_REFERENCE

    def run(self, data: ReconData, period: tuple[str, str]) -> ReconReport:
        start, end = pd.Timestamp(period[0]), pd.Timestamp(period[1])
        bank = data.bank[(data.bank.date >= start) & (data.bank.date <= end)].copy()
        ledger = data.ledger[(data.ledger.date >= start) & (data.ledger.date <= end)].copy()
        ledger["amount_usd"] = (ledger["amount"] * ledger["currency"].map(self.fx)).round(2)

        r = ReconReport(period, bank_total=round(float(bank.amount.sum()), 2), ledger_total_usd=round(float(ledger.amount_usd.sum()), 2))
        r.trace.append(f"loaded {len(bank)} bank lines and {len(ledger)} ledger entries for {period[0]}..{period[1]}")
        open_bank, open_ledger = set(bank.line_id), set(ledger.entry_id)
        B, L = bank.set_index("line_id"), ledger.set_index("entry_id")

        def close(bank_ids, ledger_ids):
            open_bank.difference_update(bank_ids)
            open_ledger.difference_update(ledger_ids)

        # 1. exact ----------------------------------------------------------
        n0 = len(r.matches)
        for bid in sorted(open_bank):
            b = B.loc[bid]
            cands = L.loc[sorted(open_ledger)]
            cands = cands[(cands.currency == "USD") & (cands.amount_usd == b.amount) & ((cands.date - b.date).abs() <= self.date_tol)]
            if b.reference:
                cands = cands[cands.reference == b.reference]
            if len(cands):
                lid = cands.index[0]
                r.matches.append(Match([bid], [lid], "exact", b.amount, cands.loc[lid, "amount_usd"]))
                close([bid], [lid])
        r.trace.append(f"pass 1 exact: {len(r.matches) - n0} matches")

        # 2. processor payouts ---------------------------------------------
        n0 = len(r.matches)
        for p in data.payouts.itertuples():
            hits = [bid for bid in sorted(open_bank) if B.loc[bid, "amount"] == round(p.net, 2) and abs(B.loc[bid, "date"] - p.date_paid) <= self.date_tol]
            if not hits:
                continue
            ch = data.charges[data.charges.payout_id == p.payout_id]
            lids = [lid for lid in sorted(open_ledger) if L.loc[lid, "reference"] in set(ch.invoice_ref)]
            gross, fees = round(float(ch.gross.sum()), 2), round(float(ch.fee.sum()), 2)
            ledger_sum = round(float(L.loc[lids, "amount_usd"].sum()), 2)
            note = f"{len(ch)} charges, gross ${gross:,.2f} less fees ${fees:,.2f}"
            if abs(ledger_sum - gross) > 0.01:
                note += f"; ledger has ${ledger_sum:,.2f}, check missing charges"
            r.matches.append(Match([hits[0]], lids, "processor fees", B.loc[hits[0], "amount"], ledger_sum, note))
            r.journal_entries.append(JournalEntry("Payment processing fees", "Cash", fees, f"processor fees on payout {p.payout_id}"))
            close([hits[0]], lids)
        r.trace.append(f"pass 2 payouts: {len(r.matches) - n0} payout batches matched to ledger charges")

        # 3. foreign currency ----------------------------------------------
        n0 = len(r.matches)
        for lid in sorted(open_ledger):
            e = L.loc[lid]
            if e.currency == "USD":
                continue
            for bid in sorted(open_bank):
                b = B.loc[bid]
                if (b.reference == e.reference or not b.reference) and abs(b.amount - e.amount_usd) <= self.fx_tol * abs(e.amount_usd) and abs(b.date - e.date) <= self.date_tol:
                    implied = b.amount / e.amount
                    diff = round(b.amount - e.amount_usd, 2)
                    r.matches.append(
                        Match([bid], [lid], "fx difference", b.amount, e.amount_usd,
                              f"{e.amount:,.2f} {e.currency} booked at {self.fx[e.currency]:.4f}, settled at {implied:.4f}")
                    )
                    r.journal_entries.append(
                        JournalEntry("Cash" if diff > 0 else "FX loss", "FX gain" if diff > 0 else "Cash", abs(diff), f"FX on {e.reference}")
                    )
                    close([bid], [lid])
                    break
        r.trace.append(f"pass 3 fx: {len(r.matches) - n0} matches within {self.fx_tol:.0%} of reference rate")

        # 4. duplicates in the bank feed -----------------------------------
        matched_bank = {bid for m in r.matches for bid in m.bank_ids}
        for bid in sorted(open_bank):
            b = B.loc[bid]
            twins = [m for m in matched_bank if B.loc[m, "amount"] == b.amount and B.loc[m, "reference"] == b.reference and B.loc[m, "date"] == b.date and b.reference]
            if twins:
                r.exceptions.append(Exception_("duplicate in bank feed", [bid, twins[0]], b.amount, 0.0,
                                               f"identical to {twins[0]} ({b.description})", "confirm with bank; likely double-posted or a double payment to refund"))
                close([bid], [])
        r.trace.append(f"pass 4 duplicates: {sum(e.kind == 'duplicate in bank feed' for e in r.exceptions)} found")

        # 5. same reference, different amount ------------------------------
        for bid in sorted(open_bank):
            b = B.loc[bid]
            if not b.reference:
                continue
            same = [lid for lid in sorted(open_ledger) if L.loc[lid, "reference"] == b.reference]
            if same:
                lid = same[0]
                lam = L.loc[lid, "amount_usd"]
                trans = _is_transposition(b.amount, lam)
                detail = f"bank ${b.amount:,.2f} vs ledger ${lam:,.2f}" + ("; digits transposed in the ledger" if trans else "")
                r.exceptions.append(Exception_("amount discrepancy", [bid, lid], b.amount, lam, detail,
                                               "correct ledger entry" if trans else "confirm amount with customer / remittance"))
                if trans:
                    r.journal_entries.append(JournalEntry("Cash", "Accounts receivable", round(b.amount - lam, 2), f"correct transposed amount on {b.reference}"))
                close([bid], [lid])
        r.trace.append(f"pass 5 discrepancies: {sum(e.kind == 'amount discrepancy' for e in r.exceptions)} found")

        # 6. in transit -------------------------------------------------------
        late = data.charges[data.charges.payout_id.isin(data.payouts.loc[data.payouts.date_paid > end, "payout_id"])]
        for lid in sorted(open_ledger):
            e = L.loc[lid]
            if e.reference in set(late.invoice_ref):
                pid = late.loc[late.invoice_ref == e.reference, "payout_id"].iloc[0]
                paid = data.payouts.loc[data.payouts.payout_id == pid, "date_paid"].iloc[0].date()
                r.exceptions.append(Exception_("in transit", [lid], 0.0, e.amount_usd, f"{e.reference} is in payout {pid}, paid {paid}",
                                               "no action; clears next period"))
                close([], [lid])
        r.trace.append(f"pass 6 in transit: {sum(e.kind == 'in transit' for e in r.exceptions)} ledger entries")

        # 7. bank-only ------------------------------------------------------
        for bid in sorted(open_bank):
            b = B.loc[bid]
            if b.amount < 0 and re.search(r"FEE", b.description):
                r.exceptions.append(Exception_("unbooked bank fee", [bid], b.amount, 0.0, b.description, "book the fee"))
                r.journal_entries.append(JournalEntry("Bank fees", "Cash", -b.amount, b.description))
            else:
                r.exceptions.append(Exception_("missing in ledger", [bid], b.amount, 0.0, b.description,
                                               "identify source and book; do not guess the account"))
            close([bid], [])

        # 8. ledger-only ----------------------------------------------------
        for lid in sorted(open_ledger):
            e = L.loc[lid]
            r.exceptions.append(Exception_("missing in bank", [lid], 0.0, e.amount_usd, e.description, "confirm receipt with customer"))
            close([], [lid])
        r.trace.append(f"passes 7-8 one-sided items: {sum(e.kind in {'unbooked bank fee', 'missing in ledger', 'missing in bank'} for e in r.exceptions)}")
        r.trace.append(f"self-check: difference ${r.difference:,.2f}, unexplained ${r.unexplained:,.2f}")
        return r
