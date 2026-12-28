"""Deploy the application stack and code with the builder role.

Settings come from the ignored `.aws/dense-reader-hosting.json`, which holds the
foundation stack's outputs (resource IDs, site address, and the owner's user
ID) and, under `Readers`, the invited readers' user IDs with the short labels
used in exports, such as {"<sub>": "R1"}. Email addresses are never stored here.
Nothing here creates IAM resources or stores credentials.

`CloudWorker` in the same file turns on the cloud queue worker: "owner" processes the
owner's sources, "all" also the invited readers', and "paused" stops its schedule.
Without it no worker is deployed.
"""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import time
import zipfile
from pathlib import Path

from .stack import REGION, STACK_NAME, TAGS, template

SETTINGS_PATH = Path(".aws/dense-reader-hosting.json")
DEPLOYMENT_ROLE = "DenseReaderDeploymentRole"
CLOUD_WORKER_CHOICES = ("owner", "all", "paused")
SETTINGS_KEYS = ("DistributionId", "DistributionDomainName", "HttpApiId", "HttpApiEndpoint", "UserPoolId", "OwnerSub")


def load_settings(path: Path = SETTINGS_PATH) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing; save the foundation outputs there first")
    settings = json.loads(path.read_text(encoding="utf-8"))
    missing = [key for key in SETTINGS_KEYS if not settings.get(key)]
    if missing:
        raise ValueError(f"{path} lacks {', '.join(missing)}")
    readers = settings.setdefault("Readers", {})
    if not isinstance(readers, dict) or settings["OwnerSub"] in readers:
        raise ValueError(f"{path}: Readers maps invited readers' user IDs to labels and excludes the owner")
    if settings.get("CloudWorker") not in (None, *CLOUD_WORKER_CHOICES):
        raise ValueError(f"{path}: CloudWorker must be one of {', '.join(CLOUD_WORKER_CHOICES)}, or left out")
    return settings


def reader_labels(settings: dict) -> dict[str, str]:
    """Every reader's user ID with the label exports and the queue listing show; the owner is "owner"."""
    return {settings["OwnerSub"]: "owner", **{sub: str(label) for sub, label in settings["Readers"].items()}}


def api_package() -> tuple[str, bytes]:
    """A reproducible zip of the API handler and its S3 key under releases/."""
    source = (Path(__file__).with_name("api.py")).read_bytes()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        info = zipfile.ZipInfo("api.py", date_time=(2026, 1, 1, 0, 0, 0))
        info.external_attr = 0o644 << 16
        archive.writestr(info, source)
    data = buffer.getvalue()
    return f"releases/api-{hashlib.sha256(data).hexdigest()[:16]}.zip", data


def stack_outputs(cloudformation) -> dict:
    stack = cloudformation.describe_stacks(StackName=STACK_NAME)["Stacks"][0]
    return {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])}


def worker_parameters(settings: dict, worker_key: str) -> dict[str, str]:
    """The stack's worker parameters for the `CloudWorker` setting."""
    choice = settings.get("CloudWorker")
    readers = ",".join(sorted(settings.get("Readers", {}))) if choice == "all" else ""
    return {"WorkerCodeKey": worker_key, "WorkerReaderSubs": readers,
            "WorkerState": "ENABLED" if choice in ("owner", "all") else "DISABLED"}


def deploy_stack(session, settings: dict, *, code_key: str = "", worker_key: str = "", log=print) -> dict:
    """Create or update the stack through a change set run by the deployment role."""
    from botocore.exceptions import ClientError, WaiterError

    cloudformation = session.client("cloudformation", region_name=REGION)
    account = session.client("sts").get_caller_identity()["Account"]
    try:
        status = cloudformation.describe_stacks(StackName=STACK_NAME)["Stacks"][0]["StackStatus"]
        change_type = "CREATE" if status == "REVIEW_IN_PROGRESS" else "UPDATE"
    except ClientError as error:
        if "does not exist" not in str(error):
            raise
        change_type = "CREATE"
    parameters = [{"ParameterKey": key, "ParameterValue": settings[key]}
                  for key in ("DistributionId", "DistributionDomainName", "HttpApiId", "UserPoolId", "OwnerSub")]
    parameters.append({"ParameterKey": "ReaderSubs", "ParameterValue": ",".join(sorted(settings.get("Readers", {})))})
    parameters.append({"ParameterKey": "CodeKey", "ParameterValue": code_key})
    parameters += [{"ParameterKey": key, "ParameterValue": value}
                   for key, value in worker_parameters(settings, worker_key).items()]
    name = f"deploy-{int(time.time())}"
    cloudformation.create_change_set(
        StackName=STACK_NAME,
        ChangeSetName=name,
        ChangeSetType=change_type,
        TemplateBody=json.dumps(template()),
        Parameters=parameters,
        RoleARN=f"arn:aws:iam::{account}:role/{DEPLOYMENT_ROLE}",
        Tags=TAGS,
        # The builder cannot delete stacks, so a failed first creation keeps what it
        # made and stays updatable instead of rolling back to an undeletable state.
        **({"OnStackFailure": "DO_NOTHING"} if change_type == "CREATE" else {}),
    )
    try:
        cloudformation.get_waiter("change_set_create_complete").wait(
            StackName=STACK_NAME, ChangeSetName=name, WaiterConfig={"Delay": 5, "MaxAttempts": 60}
        )
    except WaiterError:
        described = cloudformation.describe_change_set(StackName=STACK_NAME, ChangeSetName=name)
        reason = described.get("StatusReason", "")
        if "didn't contain changes" in reason or "No updates" in reason:
            cloudformation.delete_change_set(StackName=STACK_NAME, ChangeSetName=name)
            log("No infrastructure changes.")
            return stack_outputs(cloudformation)
        raise RuntimeError(f"Change set failed: {reason}") from None
    changes = cloudformation.describe_change_set(StackName=STACK_NAME, ChangeSetName=name)["Changes"]
    for change in changes:
        resource = change["ResourceChange"]
        log(f"  {resource['Action']:<7} {resource['LogicalResourceId']} ({resource['ResourceType']})"
            + (f" replacement={resource.get('Replacement')}" if resource["Action"] == "Modify" else ""))
    cloudformation.execute_change_set(StackName=STACK_NAME, ChangeSetName=name)
    waiter = "stack_create_complete" if change_type == "CREATE" else "stack_update_complete"
    try:
        cloudformation.get_waiter(waiter).wait(StackName=STACK_NAME, WaiterConfig={"Delay": 10, "MaxAttempts": 180})
    except WaiterError:
        events = cloudformation.describe_stack_events(StackName=STACK_NAME)["StackEvents"][:25]
        for event in events:
            if "FAILED" in event["ResourceStatus"]:
                log(f"  FAILED {event['LogicalResourceId']}: {event.get('ResourceStatusReason', '')}")
        raise RuntimeError("Stack deployment failed; see the events above") from None
    return stack_outputs(cloudformation)


def _legacy_state(table, pk):
    items = []
    start = None
    while True:
        page = table.query(KeyConditionExpression="pk = :pk", ExpressionAttributeValues={":pk": pk},
                           ConsistentRead=True, **({"ExclusiveStartKey": start} if start else {}))
        items.extend(page["Items"])
        start = page.get("LastEvaluatedKey")
        if not start:
            return items


def _copy_is_current(table, target_pk, item):
    key = {"pk": target_pk, "sk": item["sk"]}
    copy = table.get_item(Key=key, ConsistentRead=True).get("Item")
    if not copy:
        return False
    version = "revision" if item["sk"] == "POSITION" else "updated_at"
    return copy == {**item, **key} or (version in copy and version in item and copy[version] > item[version])


def unmigrated_documents(table, owner_sub: str, document_ids: list[str]) -> list[str]:
    """Verify each legacy item once. Keep a receipt for the verified legacy snapshot."""
    from .api import state_key

    waiting = []
    for document_id in document_ids:
        old_pk = f"DOC#{document_id}"
        old = _legacy_state(table, old_pk)
        snapshot = json.dumps(sorted(old, key=lambda item: item["sk"]), sort_keys=True, default=str).encode()
        digest = hashlib.sha256(snapshot).hexdigest()
        receipt = {"pk": "QUEUE", "sk": f"MIGRATION#{owner_sub}#{old_pk}"}
        verified = table.get_item(Key=receipt, ConsistentRead=True).get("Item")
        if verified:
            if verified["digest"] != digest:
                raise RuntimeError(f"Legacy state changed after verification for {document_id}; reconcile it before deployment")
            continue
        if not old:
            continue
        if all(_copy_is_current(table, state_key(owner_sub, document_id), item) for item in old):
            # Simultaneous checks can record the same snapshot, but never replace a different one.
            table.put_item(Item={**receipt, "digest": digest},
                           ConditionExpression="attribute_not_exists(pk) OR #digest = :digest",
                           ExpressionAttributeNames={"#digest": "digest"},
                           ExpressionAttributeValues={":digest": digest})
        else:
            waiting.append(document_id)
    return waiting


def check_reading_state_copied(session, settings: dict) -> None:
    """Refuse to deploy while the owner's reading state still needs the administrator's copy."""
    from botocore.exceptions import ClientError

    from .bundle import CATALOG_KEY
    from .notes_export import state_table

    outputs = stack_outputs(session.client("cloudformation", region_name=REGION))
    try:
        body = session.client("s3").get_object(Bucket=outputs["ContentBucket"], Key=CATALOG_KEY)["Body"].read()
    except ClientError as error:
        if error.response["Error"]["Code"] in {"NoSuchKey", "404"}:
            return
        raise
    document_ids = [entry["id"] for entry in json.loads(body).get("documents", [])]
    waiting = unmigrated_documents(state_table(session), settings["OwnerSub"], document_ids)
    if waiting:
        raise RuntimeError(
            f"The owner's positions or notes for {', '.join(waiting)} have not been copied to the per-reader "
            "layout; run tools/migrate_reading_state.py in CloudShell first (docs/invite-a-reader.md)"
        )


def upload_api_code(session, deploy_bucket: str) -> str:
    key, data = api_package()
    session.client("s3").put_object(Bucket=deploy_bucket, Key=key, Body=data, ContentType="application/zip")
    return key


def upload_worker_code(session, deploy_bucket: str) -> str:
    from .worker_package import worker_package

    with tempfile.TemporaryDirectory(prefix="dense-reader-worker-") as folder:
        key, data = worker_package(Path(folder))
    session.client("s3").put_object(Bucket=deploy_bucket, Key=key, Body=data, ContentType="application/zip")
    return key


def existing_outputs(cloudformation) -> dict:
    """The stack's outputs; none while it does not exist, or never finished creating its code bucket."""
    from botocore.exceptions import ClientError

    try:
        return stack_outputs(cloudformation)
    except ClientError as error:
        if "does not exist" not in str(error):
            raise
        return {}


def deploy(session, settings: dict, *, log=print) -> dict:
    """Deploy the stack and the API code without taking a working API down.

    A change set without `CodeKey` removes the API function and routes, so it is
    used only to create the stack, when the code package has nowhere to go yet.
    Once the code bucket exists, the package goes up first and one change set
    updates everything; an unchanged deploy changes nothing.
    """
    outputs = existing_outputs(session.client("cloudformation", region_name=REGION))
    if outputs.get("QueueWorker") and not settings.get("CloudWorker"):
        raise RuntimeError(f"The cloud queue worker is deployed but {SETTINGS_PATH} has no CloudWorker; "
                           'set it to "paused" to stop the worker, or to "owner" or "all" to keep it running')
    bucket = outputs.get("DeployBucket")
    if bucket is None:
        log("New stack, step 1: buckets, log group, and sign-in client")
        bucket = deploy_stack(session, settings, log=log)["DeployBucket"]
    code_key = upload_api_code(session, bucket)
    worker_key = ""
    if settings.get("CloudWorker"):
        log("Building the queue worker's package")
        worker_key = upload_worker_code(session, bucket)
    log(f"Stack, API function, and routes ({code_key})"
        + (f"; queue worker, {settings['CloudWorker']} ({worker_key})" if worker_key else ""))
    return deploy_stack(session, settings, code_key=code_key, worker_key=worker_key, log=log)
