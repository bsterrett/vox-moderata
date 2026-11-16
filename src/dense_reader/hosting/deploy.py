"""Deploy the application stack and code with the builder role.

Settings come from the ignored `.aws/dense-reader-hosting.json`, which holds the
foundation stack's outputs (resource IDs, site address, and the owner's user
ID). Nothing here creates IAM resources or stores credentials.
"""

from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

from .stack import REGION, STACK_NAME, TAGS, template

SETTINGS_PATH = Path(".aws/dense-reader-hosting.json")
DEPLOYMENT_ROLE = "DenseReaderDeploymentRole"
SETTINGS_KEYS = ("DistributionId", "DistributionDomainName", "HttpApiId", "HttpApiEndpoint", "UserPoolId", "OwnerSub")


def load_settings(path: Path = SETTINGS_PATH) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing; save the foundation outputs there first")
    settings = json.loads(path.read_text(encoding="utf-8"))
    missing = [key for key in SETTINGS_KEYS if not settings.get(key)]
    if missing:
        raise ValueError(f"{path} lacks {', '.join(missing)}")
    return settings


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


def deploy_stack(session, settings: dict, *, code_key: str = "", log=print) -> dict:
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
    parameters.append({"ParameterKey": "CodeKey", "ParameterValue": code_key})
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


def upload_api_code(session, deploy_bucket: str) -> str:
    key, data = api_package()
    session.client("s3").put_object(Bucket=deploy_bucket, Key=key, Body=data, ContentType="application/zip")
    return key
