"""Copy the owner's positions and notes to the per-reader layout, from AWS CloudShell.

Before invited readers, reading state lived under `pk = "DOC#<document>"`. The
API now reads `pk = "USER#<sub>#DOC#<document>"` (decision “Let invited readers
use the hosted reader, starting with one friend”). The builder role may write
only queue items, so an administrator runs this copy once, right before the API
that reads the new layout is deployed. Close the reader during cutover.

A missing or older copy is updated. Documents verified by the deployment
check are skipped on reruns, preserving later edits and deletions. The originals stay in place for rollback: deploying
the previous API package reads them again.

Default: list what would be copied, changing nothing. Add --apply to copy.
"""
from __future__ import annotations

import argparse
import re
import sys

REGION = "us-west-2"
TABLE = "dense-reader-dev-state"
SUB = re.compile(r"[0-9a-f-]{36}")


def legacy_items(table) -> list[dict]:
    from boto3.dynamodb.conditions import Attr

    items, start = [], None
    while True:
        page = table.scan(ConsistentRead=True, FilterExpression=Attr("pk").begins_with("DOC#"),
                          **({"ExclusiveStartKey": start} if start else {}))
        items.extend(page.get("Items", []))
        start = page.get("LastEvaluatedKey")
        if not start:
            return items


def copy_items(table, items: list[dict], owner_sub: str, *, apply: bool) -> dict[str, int]:
    counts = {"positions": 0, "notes": 0, "already_copied": 0}
    verified = set()
    for pk in {item["pk"] for item in items}:
        receipt = {"pk": "QUEUE", "sk": f"MIGRATION#{owner_sub}#{pk}"}
        if table.get_item(Key=receipt, ConsistentRead=True).get("Item"):
            verified.add(pk)
    for item in items:
        if item["pk"] in verified:
            counts["already_copied"] += 1
            continue
        copy = {**item, "pk": f"USER#{owner_sub}#{item['pk']}"}
        kind = "positions" if item["sk"] == "POSITION" else "notes"
        if not apply:
            counts[kind] += 1
            continue
        try:
            field = "revision" if kind == "positions" else "updated_at"
            condition = {"ConditionExpression": "attribute_not_exists(pk)"}
            if field in item:
                condition = {"ConditionExpression": "attribute_not_exists(pk) OR #v < :old",
                             "ExpressionAttributeNames": {"#v": field},
                             "ExpressionAttributeValues": {":old": item[field]}}
            table.put_item(Item=copy, **condition)
        except Exception as error:  # noqa: BLE001 - boto3 raises ClientError subclasses
            if (getattr(error, "response", None) or {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            counts["already_copied"] += 1
            continue
        counts[kind] += 1
    return counts


def main(argv=None, *, table=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--owner-sub", required=True, help="OwnerSub from the foundation outputs")
    parser.add_argument("--table", default=TABLE)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if not SUB.fullmatch(args.owner_sub):
        parser.error("--owner-sub should be the owner's 36-character Cognito user ID")
    if table is None:
        import boto3

        table = boto3.resource("dynamodb", region_name=REGION).Table(args.table)
    items = legacy_items(table)
    counts = copy_items(table, items, args.owner_sub, apply=args.apply)
    verb = "Copied" if args.apply else "Would copy"
    print(f"{verb} {counts['positions']} positions and {counts['notes']} notes"
          + (f"; {counts['already_copied']} were already copied" if args.apply else "")
          + f". {len(items)} original items are left in place.")
    if not args.apply:
        print("No changes made. Add --apply to copy.")
    else:
        print("MIGRATION_COMPLETE")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"MIGRATION_STOPPED: {exc}", file=sys.stderr)
        raise SystemExit(1)
