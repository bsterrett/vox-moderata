"""The spend ledger: what paid requests cost, held against the owner's allowance.

It lives in the reading-state table's ``QUEUE`` partition, where the builder role
and the queue worker may write (decision 2026-12-08, “Move the processing queue
into AWS, with GPT-6 Luna writing narration policies”):

- ``LEDGER#TOTAL`` holds the running total, the overall allowance, and a revision
  number that every change to it must match;
- ``LEDGER#ITEM#<queue item id>#<request id>`` and
  ``LEDGER#DOC#<document>#<request id>`` hold one entry per paid request, under
  the queue item or the hand-run document that paid for it.

A request's cost is added to the total by a conditional write before the request
is made, and refused if it would pass the allowance, so two workers cannot pass
it between them. The entry is written once the request returns, and a request
that fails gives its cost back. If a run stops between those writes, the total
is ahead of its entries by that request, never behind.

The ledger began as ``runs/polly-spend-ledger.jsonl`` on the owner's computer;
``import_file`` copies it in once, and the file is kept only as a record.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

PARTITION = "QUEUE"
TOTAL_KEY = "LEDGER#TOTAL"
ATTEMPTS = 20
CENT_FRACTION = Decimal("0.000001")


class LedgerMissing(RuntimeError):
    """The state table has no spend ledger yet."""


class AllowanceExceeded(ValueError):
    """A request would take the ledger past the allowance."""


def usd(value) -> Decimal:
    """An amount as DynamoDB stores it: a Decimal to a millionth of a dollar."""
    return Decimal(str(value)).quantize(CENT_FRACTION, rounding=ROUND_HALF_UP)


def entry_key(*, request_id: str, queue_item_id: str | None = None, document: str | None = None) -> str:
    if queue_item_id:
        return f"LEDGER#ITEM#{queue_item_id}#{request_id}"
    if document:
        return f"LEDGER#DOC#{document}#{request_id}"
    raise ValueError("A ledger entry needs the queue item or document that paid for it")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _conditional_failed(error: Exception) -> bool:
    response = getattr(error, "response", None) or {}
    return response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


class SpendLedger:
    """The spend ledger in a DynamoDB table (a boto3 Table resource)."""

    def __init__(self, table) -> None:
        self.table = table
        self._total: dict | None = None  # the last total this process read or wrote

    def total(self) -> dict:
        found = self.table.get_item(Key={"pk": PARTITION, "sk": TOTAL_KEY}, ConsistentRead=True).get("Item")
        if not found:
            raise LedgerMissing("The spend ledger is not in the state table yet; "
                                "copy it there with `dense-reader ledger import`")
        self._total = found
        return found

    def balance(self) -> tuple[float, float]:
        """What has been spent and the allowance, in dollars, from one read."""
        total = self.total()
        return float(total["spent_usd"]), float(total["allowance_usd"])

    def item_spent_usd(self, queue_item_id: str) -> float:
        """What the requests paid for by one queue item cost."""
        spent, start = Decimal(0), None
        while True:
            page = self.table.query(
                ConsistentRead=True,
                KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
                ExpressionAttributeValues={":pk": PARTITION, ":prefix": f"LEDGER#ITEM#{queue_item_id}#"},
                **({"ExclusiveStartKey": start} if start else {}),
            )
            spent += sum((Decimal(str(entry["estimated_usd"])) for entry in page.get("Items", [])), Decimal(0))
            start = page.get("LastEvaluatedKey")
            if not start:
                return float(spent)

    def _change(self, spend, *, allowance=None, check: bool) -> dict:
        delta = usd(spend)
        for _ in range(ATTEMPTS):
            fresh = self._total is None
            current = self.total() if fresh else self._total
            spent = usd(current["spent_usd"]) + delta
            limit = usd(current["allowance_usd"] if allowance is None else allowance)
            if check and spent > limit:
                if not fresh:  # the allowance may have been raised since this run last read it
                    self._total = None
                    continue
                raise AllowanceExceeded(
                    f"Ledger shows ${float(current['spent_usd']):.4f} spent; ${float(delta):.4f} more would pass "
                    f"the ${float(limit):.2f} allowance"
                )
            revision = current["revision"]
            updated = {**current, "spent_usd": spent, "allowance_usd": limit, "revision": int(revision) + 1,
                       "updated_at": _now()}
            try:
                self.table.put_item(Item=updated, ConditionExpression="revision = :expected",
                                    ExpressionAttributeValues={":expected": revision})
            except Exception as error:  # noqa: BLE001 - boto3 raises ClientError subclasses
                if not _conditional_failed(error):
                    raise
                self._total = None  # another run changed it; read it again
                continue
            self._total = updated
            return updated
        raise RuntimeError("The spend ledger kept changing while this run tried to update it; try again")

    def charge(self, cost_usd) -> dict:
        """Add a request's cost before making it; refused past the allowance."""
        return self._change(cost_usd, check=True)

    def refund(self, cost_usd) -> dict:
        """Give back the cost of a request that failed."""
        return self._change(-usd(cost_usd), check=False)

    def set_allowance(self, allowance_usd) -> dict:
        return self._change(0, allowance=allowance_usd, check=False)

    def record(self, entry: dict, *, request_id: str | None = None) -> str:
        """Save one paid request; recording the same request twice keeps the first."""
        request_id = request_id or entry.get("request_id") or uuid.uuid4().hex
        key = entry_key(request_id=request_id, queue_item_id=entry.get("queue_item_id"),
                        document=entry.get("document"))
        fields = {name: Decimal(str(value)) if isinstance(value, float) else value
                  for name, value in entry.items() if value is not None}
        item = {"pk": PARTITION, "sk": key, **fields, "request_id": request_id,
                "estimated_usd": usd(entry["estimated_usd"])}
        try:
            self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
        except Exception as error:  # noqa: BLE001
            if not _conditional_failed(error):
                raise
        return key

    def create(self, *, spent_usd, allowance_usd) -> dict:
        total = {"pk": PARTITION, "sk": TOTAL_KEY, "spent_usd": usd(spent_usd), "allowance_usd": usd(allowance_usd),
                 "revision": 0, "updated_at": _now()}
        try:
            self.table.put_item(Item=total, ConditionExpression="attribute_not_exists(pk)")
        except Exception as error:  # noqa: BLE001
            if _conditional_failed(error):
                raise RuntimeError("The spend ledger is already in the state table") from error
            raise
        self._total = total
        return total

    def import_file(self, path: Path, *, allowance_usd) -> tuple[int, dict]:
        """Copy the ledger file's entries in, then create the total from their sum.

        Safe to run again after an interruption: entries already copied are kept,
        and the total is created only once.
        """
        try:
            self.total()
        except LedgerMissing:
            pass
        else:
            raise RuntimeError("The spend ledger is already in the state table")
        entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        spent = Decimal(0)
        for entry in entries:
            self.record(entry)
            spent += usd(entry["estimated_usd"])
        return len(entries), self.create(spent_usd=spent, allowance_usd=allowance_usd)
