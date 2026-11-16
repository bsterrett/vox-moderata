"""Private reader API, deployed as the `dense-reader-dev-api` Lambda function.

Standalone: only the Python standard library and boto3 (included in the Lambda
runtime). API Gateway has already validated the Cognito access token and scope;
this code also requires the token's subject to be the configured owner.

Routes:
- GET /library: published documents from `library/catalog.json`.
- GET /documents/{documentId}: short-lived S3 links for every object listed in
  that document's published bundle manifest, and nothing else.
"""

from __future__ import annotations

import json
import os
import re

DOCUMENT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
VERSION = re.compile(r"[a-f0-9]{8,64}")
CATALOG_KEY = "library/catalog.json"

_s3_client = None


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


def _response(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body),
    }


def _read_json(s3, bucket: str, key: str) -> dict:
    return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())


def handler(event: dict, context=None, *, s3=None) -> dict:
    s3 = s3 or _s3()
    bucket = os.environ["CONTENT_BUCKET"]
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    if not os.environ.get("OWNER_SUB") or claims.get("sub") != os.environ["OWNER_SUB"]:
        return _response(403, {"error": "forbidden"})

    route = event.get("routeKey")
    try:
        catalog = _read_json(s3, bucket, CATALOG_KEY)
    except s3.exceptions.NoSuchKey:
        catalog = {"documents": []}
    documents = {entry["id"]: entry for entry in catalog.get("documents", [])}

    if route == "GET /library":
        return _response(200, {"documents": [
            {"id": entry["id"], "title": entry["title"], "version": entry["version"]} for entry in documents.values()
        ]})

    if route == "GET /documents/{documentId}":
        document_id = (event.get("pathParameters") or {}).get("documentId", "")
        entry = documents.get(document_id) if DOCUMENT_ID.fullmatch(document_id) else None
        if entry is None or not VERSION.fullmatch(str(entry.get("version", ""))):
            return _response(404, {"error": "not found"})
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

    return _response(404, {"error": "not found"})
