import json
from decimal import Decimal

import pytest

from dense_reader.spend_ledger import AllowanceExceeded, LedgerMissing, SpendLedger
from fakes import FakeTable


def _ledger(table=None, *, spent=0, allowance=10) -> SpendLedger:
    ledger = SpendLedger(table or FakeTable())
    ledger.create(spent_usd=spent, allowance_usd=allowance)
    return ledger


def test_concurrent_charges_cannot_pass_the_allowance() -> None:
    first = _ledger(allowance=5)
    second = SpendLedger(first.table)
    second.balance()  # both runs have read the same total
    first.charge(3)
    with pytest.raises(AllowanceExceeded, match="would pass the \\$5.00 allowance"):
        second.charge(3)  # its stale total is refused, and the fresh one has no room
    second.charge(2)
    assert first.balance() == (5.0, 5.0)


def test_a_raised_allowance_reaches_a_run_that_read_the_old_one() -> None:
    worker = _ledger(allowance=1)
    worker.charge(0.5)
    SpendLedger(worker.table).set_allowance(3)  # the owner raises it from another process
    worker.charge(2)
    assert worker.balance() == (2.5, 3.0)


def test_a_refund_lowers_the_total_and_amounts_stay_exact() -> None:
    ledger = _ledger()
    for _ in range(3):
        ledger.charge(0.000016)
    ledger.refund(0.000016)
    total = ledger.table.items[("QUEUE", "LEDGER#TOTAL")]
    assert total["spent_usd"] == Decimal("0.000032") and total["revision"] == 4


def test_without_a_ledger_nothing_can_be_charged() -> None:
    with pytest.raises(LedgerMissing, match="dense-reader ledger import"):
        SpendLedger(FakeTable()).charge(0.01)
    with pytest.raises(RuntimeError, match="already"):
        _ledger(_ledger().table)


def test_entries_belong_to_the_item_or_document_that_paid() -> None:
    ledger = _ledger()
    item = "0" * 31 + "1"
    ledger.record({"document": "essay", "queue_item_id": item, "estimated_usd": 0.25}, request_id="a")
    ledger.record({"document": "essay", "queue_item_id": item, "estimated_usd": 0.5}, request_id="b")
    ledger.record({"document": "essay", "queue_item_id": item, "estimated_usd": 0.5}, request_id="b")  # retried
    ledger.record({"document": "essay", "estimated_usd": 1.0}, request_id="c")  # a hand run
    ledger.record({"document": "other", "queue_item_id": "0" * 31 + "2", "estimated_usd": 2.0}, request_id="d")
    assert ledger.item_spent_usd(item) == 0.75
    assert ("QUEUE", "LEDGER#DOC#essay#c") in ledger.table.items
    assert ledger.table.items[("QUEUE", f"LEDGER#ITEM#{item}#b")]["estimated_usd"] == Decimal("0.5")


def test_importing_the_file_reproduces_its_total_once(tmp_path) -> None:
    rows = [
        {"at": "2026-11-14T10:00:00+00:00", "document": "hidden-messages", "unit_id": "u1", "voice": "Joanna",
         "characters": 120, "estimated_usd": 0.00192, "request_id": "r1"},
        {"at": "2026-11-18T10:00:00+00:00", "document": "essay", "queue_item_id": "f" * 32, "unit_id": "u2",
         "voice": "Joanna", "characters": 50, "estimated_usd": 0.0008, "request_id": "r2"},
    ]
    path = tmp_path / "polly-spend-ledger.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    table = FakeTable()

    # An interrupted import copied the first entry but never created the total.
    SpendLedger(table).record(rows[0])
    count, total = SpendLedger(table).import_file(path, allowance_usd=10)
    assert count == 2 and total["spent_usd"] == Decimal("0.00272") and total["allowance_usd"] == Decimal("10")
    assert SpendLedger(table).item_spent_usd("f" * 32) == 0.0008
    entry = table.items[("QUEUE", "LEDGER#DOC#hidden-messages#r1")]
    assert entry["characters"] == 120 and entry["at"] == rows[0]["at"]
    with pytest.raises(RuntimeError, match="already"):
        SpendLedger(table).import_file(path, allowance_usd=10)
    assert len([key for key in table.items if key[1].startswith("LEDGER#")]) == 3
