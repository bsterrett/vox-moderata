"""Test doubles shared by the hosting and processing-queue tests."""

from decimal import Decimal
from types import SimpleNamespace


def _failed():
    from botocore.exceptions import ClientError

    return ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")


# Each condition expression the code uses, evaluated against the stored item.
CONDITIONS = {
    None: lambda current, values: True,
    "attribute_not_exists(pk) OR #digest = :digest": lambda current, values: current is None or current["digest"] == values[":digest"],
    "attribute_not_exists(pk)": lambda current, values: current is None,
    "attribute_exists(pk)": lambda current, values: current is not None,
    "revision = :expected": lambda current, values: current is not None and current["revision"] == values[":expected"],
    "#s = :expected": lambda current, values: current is not None and current["status"] == values[":expected"],
    "#s = :queued OR (#s = :processing AND claimed_at < :stale)": lambda current, values: current is not None and (
        current["status"] == values[":queued"]
        or (current["status"] == values[":processing"] and str(current.get("claimed_at", "")) < values[":stale"])
    ),
    "#s = :processing AND claim_token = :token": lambda current, values: current is not None
    and current["status"] == values[":processing"] and current.get("claim_token") == values[":token"],
}
NAMES = {None: None, "#s": "status", "#digest": "digest"}


def _copy(item):
    """A copy as DynamoDB returns it: every number is a Decimal."""
    if isinstance(item, dict):
        return {key: _copy(value) for key, value in item.items()}
    if isinstance(item, list):
        return [_copy(value) for value in item]
    if isinstance(item, (int, float)) and not isinstance(item, bool):
        return Decimal(str(item))
    return item


class FakeTable:
    """The subset of a DynamoDB Table resource the code uses, with its conditions."""

    def __init__(self) -> None:
        self.name = "test-state"
        self.meta = SimpleNamespace(client=self)
        self.items: dict[tuple[str, str], dict] = {}

    def _check(self, key, condition, values, names):
        for alias, name in (names or {}).items():
            assert NAMES.get(alias) == name, (alias, name)
        if condition not in CONDITIONS:
            raise AssertionError(f"FakeTable does not know the condition {condition!r}")
        if not CONDITIONS[condition](self.items.get(key), values or {}):
            raise _failed()

    def get_item(self, Key, ConsistentRead=False):  # noqa: N803 - boto3 names
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": _copy(item)} if item else {}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeValues=None,  # noqa: N803
                 ExpressionAttributeNames=None):
        for value in Item.values():
            assert not isinstance(value, float), "DynamoDB rejects floats; use Decimal"
        key = (Item["pk"], Item["sk"])
        self._check(key, ConditionExpression, ExpressionAttributeValues, ExpressionAttributeNames)
        self.items[key] = _copy(Item)

    def delete_item(self, Key, ConditionExpression=None, ExpressionAttributeValues=None,  # noqa: N803
                    ExpressionAttributeNames=None):
        key = (Key["pk"], Key["sk"])
        self._check(key, ConditionExpression, ExpressionAttributeValues, ExpressionAttributeNames)
        self.items.pop(key, None)

    def query(self, KeyConditionExpression, ExpressionAttributeValues, ExclusiveStartKey=None, ConsistentRead=False):  # noqa: N803
        assert KeyConditionExpression in {"pk = :pk", "pk = :pk AND begins_with(sk, :prefix)"}
        values = ExpressionAttributeValues
        return {"Items": [_copy(item) for (pk, sk), item in sorted(self.items.items())
                          if pk == values[":pk"] and sk.startswith(values.get(":prefix", ""))]}

    def transact_write_items(self, TransactItems):
        from botocore.exceptions import ClientError

        previous = self.items.copy()
        try:
            for action in TransactItems:
                put = dict(action["Put"])
                assert put.pop("TableName") == self.name
                self.put_item(**put)
        except ClientError as error:
            self.items = previous
            raise ClientError({"Error": {"Code": "TransactionCanceledException"},
                               "CancellationReasons": [{"Code": "ConditionalCheckFailed"}]}, "TransactWriteItems") from error
