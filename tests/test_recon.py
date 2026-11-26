import pandas as pd
import pytest

from recon import ReconciliationAgent
from recon.agent import _is_transposition
from recon.data import PERIOD, ReconData, sample_period


@pytest.fixture(scope="module")
def report():
    return ReconciliationAgent().run(sample_period(), PERIOD)


def kinds(report):
    return {e.kind for e in report.exceptions}


def test_every_line_accounted_for_exactly_once(report):
    data = sample_period()
    bank_ids = [b for m in report.matches for b in m.bank_ids] + [
        i for e in report.exceptions for i in e.ids if i.startswith("B-") and e.kind != "duplicate in bank feed"
    ] + [e.ids[0] for e in report.exceptions if e.kind == "duplicate in bank feed"]
    ledger_ids = [lid for m in report.matches for lid in m.ledger_ids] + [i for e in report.exceptions for i in e.ids if i.startswith("L-")]
    assert sorted(bank_ids) == sorted(data.bank.line_id)
    assert sorted(ledger_ids) == sorted(data.ledger.entry_id)


def test_difference_fully_explained(report):
    assert report.unexplained == 0.0
    assert report.difference != 0.0


def test_payouts_matched_and_fees_explained(report):
    payouts = [m for m in report.matches if m.method == "processor fees"]
    assert len(payouts) == 2
    assert all(len(m.ledger_ids) == 5 for m in payouts)
    data = sample_period()
    fees = data.charges[data.charges.payout_id.isin(["P-1", "P-2"])].fee.sum()
    assert sum(-m.difference for m in payouts) == pytest.approx(fees, abs=0.01)


def test_fx_difference_found(report):
    fx = [m for m in report.matches if m.method == "fx difference"]
    assert len(fx) == 1 and fx[0].difference == pytest.approx(8672 - 8640)


def test_expected_exceptions(report):
    assert {"duplicate in bank feed", "amount discrepancy", "in transit", "unbooked bank fee", "missing in ledger"} <= kinds(report)
    in_transit = [e for e in report.exceptions if e.kind == "in transit"]
    assert len(in_transit) == 2


def test_transposition_detected_and_correction_proposed(report):
    disc = next(e for e in report.exceptions if e.kind == "amount discrepancy")
    assert "transposed" in disc.detail
    assert any("transposed" in j.memo and j.amount == pytest.approx(270.0) for j in report.journal_entries)


def test_journal_entries_are_only_proposed(report):
    assert report.journal_entries
    assert all(j.status.startswith("proposed") for j in report.journal_entries)


@pytest.mark.parametrize("a,b,expected", [(4250, 4520, True), (1234.56, 1243.56, True), (100, 200, False), (4250, 4250, False)])
def test_is_transposition(a, b, expected):
    assert _is_transposition(a, b) is expected



def test_fx_matching_uses_absolute_tolerance_for_negative_entries():
    data = sample_period()
    data.bank = pd.DataFrame(
        [("B-CREDIT", "2026-10-10", -108.50, "EUR refund", "REFUND-1")],
        columns=["line_id", "date", "amount", "description", "reference"],
    )
    data.ledger = pd.DataFrame(
        [("L-CREDIT", "2026-10-09", -100.00, "EUR", "EUR refund", "REFUND-1")],
        columns=["entry_id", "date", "amount", "currency", "description", "reference"],
    )
    data.charges = data.charges.iloc[0:0].copy()
    data.payouts = data.payouts.iloc[0:0].copy()
    data.bank["date"] = pd.to_datetime(data.bank["date"])
    data.ledger["date"] = pd.to_datetime(data.ledger["date"])

    report = ReconciliationAgent().run(data, ("2026-10-01", "2026-10-31"))

    assert len(report.matches) == 1
    assert report.matches[0].method == "fx difference"
    assert report.matches[0].difference == pytest.approx(-0.50)
    assert report.unexplained == 0.0
