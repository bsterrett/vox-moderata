"""Private reader API, deployed as the `dense-reader-dev-api` Lambda function.

Standalone: only the Python standard library and boto3 (included in the Lambda
runtime). API Gateway has already validated the Cognito access token and scope;
this code also requires the token's subject to be the configured owner.

Routes (all for published documents only):
- GET /library: published documents from `library/catalog.json`.
- GET /documents/{documentId}: short-lived S3 links for every object listed in
  that document's published bundle manifest, and nothing else.
- GET, PUT /documents/{documentId}/position: the reading position. A save names
  the revision it replaces; if another device saved since, the save is refused
  with 409 and the newer position, so the reader can choose.
- GET, POST /documents/{documentId}/notes and PATCH, DELETE
  /documents/{documentId}/notes/{noteId}: notes anchored to sentences.
- GET, POST /queue and PATCH, DELETE /queue/{itemId}: sources the owner asked to
  have prepared. The owner's computer processes them (see
  `dense_reader.processing_queue`); the reader approves, retries, or removes them.

Reading state lives in one DynamoDB table: partition key `pk` = "DOC#<id>", sort
key `sk` = "POSITION" or "NOTE#<note id>"; queued sources use `pk` = "QUEUE" and
`sk` = "ITEM#<item id>".
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit

DOCUMENT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
VERSION = re.compile(r"[a-f0-9]{8,64}")
NOTE_ID = re.compile(r"[0-9a-f]{32}")
CATALOG_KEY = "library/catalog.json"
NOTE_KINDS = {"feedback", "research"}
MAX_NOTE_CHARACTERS = 10_000
SHORT_TEXT = 64
SENTENCE_TEXT = 4_000
QUEUE_KEY = "QUEUE"
MAX_URL_CHARACTERS = 2_000
# Statuses a queued source moves through; the owner's computer sets the middle ones.
QUEUE_ACTIVE = {"queued", "processing", "needs_approval"}
QUEUE_REMOVABLE = {"queued", "failed", "needs_approval"}
QUEUE_ACTIONS = {"approve": "needs_approval", "retry": "failed"}
QUEUE_FIELDS = ("id", "url", "kind", "status", "submitted_at", "updated_at")
QUEUE_OPTIONAL = ("message", "title", "document_id", "estimate_usd", "approved_usd")
QUEUE_ROUTES = {"GET /queue", "POST /queue", "PATCH /queue/{itemId}", "DELETE /queue/{itemId}"}

_s3_client = None
_state_table = None
_last_note_ns = 0


class BadRequest(Exception):
    pass


def _s3():
    global _s3_client
    if _s3_client is None:
        import boto3
        from botocore.config import Config

        region = os.environ.get("AWS_REGION", "us-west-2")
        # Regional, virtual-hosted URLs avoid redirects that would break browser CORS.
        _s3_client = boto3.client(
            "s3",
            region_name=region,
            endpoint_url=f"https://s3.{region}.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )
    return _s3_client


def _table():
    global _state_table
    if _state_table is None:
        import boto3

        _state_table = boto3.resource("dynamodb").Table(os.environ["STATE_TABLE"])
    return _state_table


def _plain(value):
    """DynamoDB numbers come back as Decimal; JSON needs ints and floats."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _response(status: int, body: dict | None = None) -> dict:
    response = {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"}}
    if body is not None:
        response["body"] = json.dumps(_plain(body))
    return response


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _read_json(s3, bucket: str, key: str) -> dict:
    return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())


def _body(event: dict) -> dict:
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as error:
        raise BadRequest("Body must be JSON") from error
    if not isinstance(value, dict):
        raise BadRequest("Body must be a JSON object")
    return value


def _text(value, name: str, limit: int, *, required: bool = True) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise BadRequest(f"{name} must be text of at most {limit} characters")
    return value


def _index(value, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 1_000_000:
        raise BadRequest(f"{name} must be a non-negative whole number")
    return value


def _anchor(value) -> dict:
    """Where in the document something belongs: enough to find the sentence again after re-segmentation."""
    if not isinstance(value, dict):
        raise BadRequest("anchor must be an object")
    return {
        "version": _text(value.get("version"), "anchor.version", SHORT_TEXT),
        "unit_id": _text(value.get("unit_id"), "anchor.unit_id", SHORT_TEXT),
        "unit_index": _index(value.get("unit_index"), "anchor.unit_index"),
        "block_id": _text(value.get("block_id"), "anchor.block_id", SHORT_TEXT),
        "sentence": _text(value.get("sentence"), "anchor.sentence", SENTENCE_TEXT),
    }


def _position(value) -> dict:
    if not isinstance(value, dict):
        raise BadRequest("position must be an object")
    mode = value.get("mode")
    if mode not in {"manual", "continuous"}:
        raise BadRequest("position.mode must be manual or continuous")
    return {
        **_anchor(value),
        "mode": mode,
        "device": _text(value.get("device"), "position.device", SHORT_TEXT),
        "saved_at": _text(value.get("saved_at"), "position.saved_at", SHORT_TEXT),
    }


def _conditional_failed(error: Exception) -> bool:
    response = getattr(error, "response", None) or {}
    return response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def _note_id() -> str:
    """A 32-hex-digit ID that sorts in creation order, even for notes made in the same clock tick."""
    global _last_note_ns
    _last_note_ns = max(time.time_ns(), _last_note_ns + 1)
    return f"{_last_note_ns:016x}{uuid.uuid4().hex[:16]}"


def _note_view(item: dict) -> dict:
    return {key: item[key] for key in ("id", "kind", "text", "anchor", "created_at", "updated_at")}


def source_kind(url: str) -> str:
    """How the owner's computer will capture a source: arXiv, a PDF link, or a web page."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "arxiv.org" or host.endswith(".arxiv.org"):
        return "arxiv"
    return "pdf" if parts.path.lower().endswith(".pdf") else "web"


def _source_url(value) -> str:
    text = _text(value, "url", MAX_URL_CHARACTERS).strip()
    if any(character.isspace() for character in text):
        raise BadRequest("url must not contain spaces")
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises for an invalid port
    except ValueError as error:
        raise BadRequest("url is not a valid web address") from error
    if parts.scheme not in {"http", "https"} or "." not in host:
        raise BadRequest("url must be an http or https web address")
    if parts.username or parts.password:
        raise BadRequest("url must not contain a user name or password")
    return parts._replace(fragment="").geturl()


def _queue_view(item: dict) -> dict:
    view = {key: item[key] for key in QUEUE_FIELDS}
    view.update({key: item[key] for key in QUEUE_OPTIONAL if item.get(key) is not None})
    return view


def _queue_items(table) -> list[dict]:
    items, start = [], None
    while True:
        page = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={":pk": QUEUE_KEY, ":prefix": "ITEM#"},
            **({"ExclusiveStartKey": start} if start else {}),
        )
        items.extend(page.get("Items", []))
        start = page.get("LastEvaluatedKey")
        if not start:
            return items


def _queue(route: str, event: dict, table) -> dict:
    if route == "GET /queue":
        items = sorted(_queue_items(table), key=lambda item: item["id"], reverse=True)
        return _response(200, {"items": [_queue_view(item) for item in items]})

    if route == "POST /queue":
        url = _source_url(_body(event).get("url"))
        for item in _queue_items(table):
            if item["url"] == url and item["status"] in QUEUE_ACTIVE:
                return _response(200, {"item": _queue_view(item), "duplicate": True})
        now = _now()
        item = {"id": _note_id(), "url": url, "kind": source_kind(url), "status": "queued",
                "submitted_at": now, "updated_at": now}
        table.put_item(Item={"pk": QUEUE_KEY, "sk": f"ITEM#{item['id']}", **item},
                       ConditionExpression="attribute_not_exists(pk)")
        return _response(201, {"item": item})

    item_id = (event.get("pathParameters") or {}).get("itemId", "")
    if not NOTE_ID.fullmatch(item_id):
        return _response(404, {"error": "not found"})
    key = {"pk": QUEUE_KEY, "sk": f"ITEM#{item_id}"}
    item = table.get_item(Key=key).get("Item")
    if not item:
        return _response(404, {"error": "not found"})
    unchanged = {"ConditionExpression": "#s = :expected", "ExpressionAttributeNames": {"#s": "status"},
                 "ExpressionAttributeValues": {":expected": item["status"]}}

    if route == "DELETE /queue/{itemId}":
        if item["status"] not in QUEUE_REMOVABLE:
            return _response(409, {"error": f"A source that is {item['status']} cannot be removed",
                                   "item": _queue_view(item)})
        try:
            table.delete_item(Key=key, **unchanged)
        except Exception as error:  # noqa: BLE001 - boto3 raises ClientError subclasses
            if _conditional_failed(error):
                return _response(409, {"error": "The source changed; reload the queue"})
            raise
        return _response(204)

    action = _body(event).get("action")
    if action not in QUEUE_ACTIONS:
        raise BadRequest("action must be approve or retry")
    if item["status"] != QUEUE_ACTIONS[action]:
        return _response(409, {"error": f"Only a source in {QUEUE_ACTIONS[action]} can be given {action}",
                               "item": _queue_view(item)})
    updated = {**item, "status": "queued", "updated_at": _now(), "message": None}
    if action == "approve":
        updated["approved_usd"] = item.get("estimate_usd")
    updated = {name: value for name, value in updated.items() if value is not None}
    try:
        table.put_item(Item=updated, **unchanged)
    except Exception as error:  # noqa: BLE001
        if _conditional_failed(error):
            return _response(409, {"error": "The source changed; reload the queue"})
        raise
    return _response(200, {"item": _queue_view(updated)})


def handler(event: dict, context=None, *, s3=None, table=None) -> dict:
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    if not os.environ.get("OWNER_SUB") or claims.get("sub") != os.environ["OWNER_SUB"]:
        return _response(403, {"error": "forbidden"})

    route = event.get("routeKey")
    if route in QUEUE_ROUTES:
        try:
            return _queue(route, event, table or _table())
        except BadRequest as error:
            return _response(400, {"error": str(error)})

    s3 = s3 or _s3()
    bucket = os.environ["CONTENT_BUCKET"]
    try:
        catalog = _read_json(s3, bucket, CATALOG_KEY)
    except s3.exceptions.NoSuchKey:
        catalog = {"documents": []}
    documents = {entry["id"]: entry for entry in catalog.get("documents", [])}

    if route == "GET /library":
        return _response(200, {"documents": [
            {"id": entry["id"], "title": entry["title"], "version": entry["version"]} for entry in documents.values()
        ]})

    parameters = event.get("pathParameters") or {}
    document_id = parameters.get("documentId", "")
    entry = documents.get(document_id) if DOCUMENT_ID.fullmatch(document_id) else None
    if entry is None or not VERSION.fullmatch(str(entry.get("version", ""))):
        return _response(404, {"error": "not found"})

    if route == "GET /documents/{documentId}":
        prefix = f"documents/{document_id}/{entry['version']}/"
        bundle = _read_json(s3, bucket, prefix + "bundle.json")
        ttl = int(os.environ.get("URL_TTL_SECONDS", "3600"))
        urls = {
            item["path"]: s3.generate_presigned_url(
                "get_object", Params={"Bucket": bucket, "Key": prefix + item["path"]}, ExpiresIn=ttl
            )
            for item in bundle["objects"]
        }
        return _response(200, {
            "id": document_id,
            "title": entry["title"],
            "version": entry["version"],
            "data_path": bundle["data_path"],
            "expires_in": ttl,
            "urls": urls,
        })

    table = table or _table()
    key = f"DOC#{document_id}"
    try:
        if route == "GET /documents/{documentId}/position":
            item = table.get_item(Key={"pk": key, "sk": "POSITION"}).get("Item")
            return _response(200, {
                "position": item["position"] if item else None,
                "revision": item["revision"] if item else 0,
            })

        if route == "PUT /documents/{documentId}/position":
            body = _body(event)
            position = _position(body.get("position"))
            expected = _index(body.get("revision"), "revision")
            condition = (
                {"ConditionExpression": "attribute_not_exists(pk)"}
                if expected == 0
                else {"ConditionExpression": "revision = :expected", "ExpressionAttributeValues": {":expected": expected}}
            )
            try:
                table.put_item(Item={"pk": key, "sk": "POSITION", "revision": expected + 1, "position": position},
                               **condition)
            except Exception as error:  # noqa: BLE001 - boto3 raises ClientError subclasses
                if not _conditional_failed(error):
                    raise
                current = table.get_item(Key={"pk": key, "sk": "POSITION"}).get("Item") or {}
                return _response(409, {"position": current.get("position"), "revision": current.get("revision", 0)})
            return _response(200, {"revision": expected + 1})

        if route == "GET /documents/{documentId}/notes":
            notes, start = [], None
            while True:
                page = table.query(
                    KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
                    ExpressionAttributeValues={":pk": key, ":prefix": "NOTE#"},
                    **({"ExclusiveStartKey": start} if start else {}),
                )
                notes.extend(_note_view(item) for item in page.get("Items", []))
                start = page.get("LastEvaluatedKey")
                if not start:
                    break
            notes.sort(key=lambda note: note["id"])
            return _response(200, {"notes": notes})

        if route == "POST /documents/{documentId}/notes":
            body = _body(event)
            kind = body.get("kind")
            if kind not in NOTE_KINDS:
                raise BadRequest("kind must be feedback or research")
            now = _now()
            note = {
                # Time-ordered IDs keep notes (and the table's sort keys) in creation order.
                "id": _note_id(),
                "kind": kind,
                "text": _text(body.get("text"), "text", MAX_NOTE_CHARACTERS),
                "anchor": _anchor(body.get("anchor")),
                "created_at": now,
                "updated_at": now,
            }
            table.put_item(Item={"pk": key, "sk": f"NOTE#{note['id']}", **note},
                           ConditionExpression="attribute_not_exists(pk)")
            return _response(201, {"note": note})

        note_id = parameters.get("noteId", "")
        if route in {"PATCH /documents/{documentId}/notes/{noteId}", "DELETE /documents/{documentId}/notes/{noteId}"}:
            if not NOTE_ID.fullmatch(note_id):
                return _response(404, {"error": "not found"})
            note_key = {"pk": key, "sk": f"NOTE#{note_id}"}
            if route.startswith("DELETE"):
                try:
                    table.delete_item(Key=note_key, ConditionExpression="attribute_exists(pk)")
                except Exception as error:  # noqa: BLE001
                    if _conditional_failed(error):
                        return _response(404, {"error": "not found"})
                    raise
                return _response(204)
            body = _body(event)
            item = table.get_item(Key=note_key).get("Item")
            if not item:
                return _response(404, {"error": "not found"})
            if "kind" in body:
                if body["kind"] not in NOTE_KINDS:
                    raise BadRequest("kind must be feedback or research")
                item["kind"] = body["kind"]
            if "text" in body:
                item["text"] = _text(body["text"], "text", MAX_NOTE_CHARACTERS)
            item["updated_at"] = _now()
            table.put_item(Item=item, ConditionExpression="attribute_exists(pk)")
            return _response(200, {"note": _note_view(item)})
    except BadRequest as error:
        return _response(400, {"error": str(error)})

    return _response(404, {"error": "not found"})
