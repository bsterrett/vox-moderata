"""Build and publish a private document bundle.

A bundle is an immutable version of one prepared document: the player data plus
every audio and image file it references, listed with hashes in `bundle.json`.
Only listed files are uploaded, each under `documents/<id>/<version>/`. The
library catalog is updated last, with a conditional write, so an interrupted
upload never exposes a partial document.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from ..models import SpikeDocument
from ..player import player_payload

SCHEMA = "dense-reader-bundle-spike-v1"
CATALOG_KEY = "library/catalog.json"
DATA_PATH = "player-data.json"
DOCUMENT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
CONTENT_TYPES = {
    ".json": "application/json",
    ".wav": "audio/wav",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}


def _checked_file(run_dir: Path, relative: str) -> Path:
    candidate = PurePosixPath(relative)
    if candidate.is_absolute() or ".." in candidate.parts or "\\" in relative or not relative:
        raise ValueError(f"Unsafe bundle path: {relative!r}")
    if candidate.suffix.lower() not in CONTENT_TYPES:
        raise ValueError(f"File type not allowed in a bundle: {relative!r}")
    path = run_dir / Path(*candidate.parts)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Bundle file is missing or a link: {relative!r}")
    path.resolve().relative_to(run_dir.resolve())  # raises if it escapes the run
    return path


def referenced_paths(payload: dict) -> set[str]:
    paths = {unit["audio_path"] for unit in payload["units"]}
    tracks = payload.get("sectionTracks") or {}
    paths.update(tracks.get("gap_files", {}).values())
    for section in tracks.get("sections", []):
        paths.update(variant["path"] for variant in section["variants"].values())
    for block in payload["blocks"]:
        image = (block["source"].get("attributes") or {}).get("local_image_path")
        if image:
            paths.add(image)
    return paths


def build_bundle(run_dir: Path, document_id: str) -> tuple[dict, dict[str, bytes | Path]]:
    if not DOCUMENT_ID.fullmatch(document_id):
        raise ValueError("Document IDs use lowercase letters, digits, and hyphens")
    document = SpikeDocument.from_dict(json.loads((run_dir / "document.spike.json").read_text(encoding="utf-8")))
    manifest = json.loads((run_dir / "audio" / "manifest.json").read_text(encoding="utf-8"))
    sections_path = run_dir / "audio" / "sections.json"
    tracks = json.loads(sections_path.read_text(encoding="utf-8")) if sections_path.exists() else None
    payload = player_payload(document, manifest, tracks)
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    files: dict[str, bytes | Path] = {DATA_PATH: data}
    for relative in sorted(referenced_paths(payload)):
        files[relative] = _checked_file(run_dir, relative)
    objects = []
    for relative, source in files.items():
        content = source if isinstance(source, bytes) else source.read_bytes()
        objects.append({
            "path": relative,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "content_type": CONTENT_TYPES[PurePosixPath(relative).suffix.lower()],
        })
    identity = json.dumps(sorted((item["path"], item["sha256"]) for item in objects)).encode("utf-8")
    bundle = {
        "schema": SCHEMA,
        "document_id": document_id,
        "version": hashlib.sha256(identity).hexdigest()[:16],
        "title": payload["title"],
        "source_url": payload["sourceUrl"],
        "data_path": DATA_PATH,
        "objects": objects,
    }
    return bundle, files


def publish_bundle(s3, bucket: str, bundle: dict, files: dict[str, bytes | Path], *, queue_item_id: str | None = None) -> dict:
    """Upload missing objects, then the manifest, then point the catalog at this version."""
    from botocore.exceptions import ClientError

    prefix = f"documents/{bundle['document_id']}/{bundle['version']}/"
    uploaded = skipped = 0
    for item in bundle["objects"]:
        key = prefix + item["path"]
        try:
            if s3.head_object(Bucket=bucket, Key=key)["ContentLength"] == item["size"]:
                skipped += 1
                continue
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"404", "NoSuchKey", "NotFound"}:
                raise
        source = files[item["path"]]
        body = source if isinstance(source, bytes) else source.read_bytes()
        s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType=item["content_type"],
                      CacheControl="private, max-age=31536000, immutable")
        uploaded += 1
    s3.put_object(Bucket=bucket, Key=prefix + "bundle.json", Body=json.dumps(bundle, indent=2).encode("utf-8"),
                  ContentType="application/json", CacheControl="no-store")

    try:
        current = s3.get_object(Bucket=bucket, Key=CATALOG_KEY)
        catalog = json.loads(current["Body"].read())
        condition = {"IfMatch": current["ETag"]}
    except ClientError as error:
        if error.response["Error"]["Code"] not in {"NoSuchKey", "404"}:
            raise
        catalog, condition = {"schema": "dense-reader-catalog-spike-v1", "documents": []}, {"IfNoneMatch": "*"}
    entry = {
        "id": bundle["document_id"],
        "title": bundle["title"],
        "version": bundle["version"],
        "source_url": bundle["source_url"],
        "published_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if queue_item_id:
        entry["queue_item_id"] = queue_item_id
    else:
        # Republishing an existing queued paper by hand preserves its library membership.
        prior = next((doc for doc in catalog["documents"] if doc["id"] == entry["id"]), {})
        if prior.get("queue_item_id"):
            entry["queue_item_id"] = prior["queue_item_id"]
    catalog["documents"] = [item for item in catalog["documents"] if item["id"] != entry["id"]] + [entry]
    s3.put_object(Bucket=bucket, Key=CATALOG_KEY, Body=json.dumps(catalog, indent=2).encode("utf-8"),
                  ContentType="application/json", CacheControl="no-store", **condition)
    return {"uploaded": uploaded, "already_present": skipped, "version": bundle["version"]}
