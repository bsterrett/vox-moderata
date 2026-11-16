"""Create the administrator-owned hosting foundation from an AWS CloudShell session.

The project roles cannot create resources whose IDs AWS generates. This script
creates exactly those, in one CloudFormation stack (`dense-reader-foundation`):

- a CloudFront distribution and origin access control for the private site bucket
  that the `dense-reader-dev` application stack will create later;
- an empty HTTP API whose CORS settings allow only that distribution's address;
- a Cognito user pool for one owner, with self-registration disabled.

With --apply it also creates the owner's login (Cognito emails a temporary
password, so no password passes through this script), creates two monthly cost
alerts, and rebinds the three project roles to the new IDs by running
create_aws_builder_roles.py from the same folder with --update-existing.

Default: write the template and planned bindings without any AWS calls.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REGION = "us-west-2"
STACK = "dense-reader-foundation"
TAGS = {"Project": "dense-reader", "Environment": "dev", "ManagedBy": "dense-reader-foundation-v1"}
# AWS managed CloudFront policies: CachingOptimized and SecurityHeadersPolicy.
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"
SECURITY_HEADERS = "67f7725c-6f97-4210-82d7-5512b31e9d03"
BUDGETS_USD = (10, 50)
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def tag_list():
    return [{"Key": key, "Value": value} for key, value in TAGS.items()]


def template():
    site_domain = {"Fn::Sub": "dense-reader-dev-${AWS::AccountId}-site.s3.${AWS::Region}.amazonaws.com"}
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Dense reader hosting foundation: resources with AWS-generated IDs. Administrator-owned.",
        "Resources": {
            "SiteOriginAccessControl": {
                "Type": "AWS::CloudFront::OriginAccessControl",
                "Properties": {"OriginAccessControlConfig": {
                    "Name": "dense-reader-dev-site",
                    "Description": "CloudFront reads the private dense-reader site bucket",
                    "OriginAccessControlOriginType": "s3",
                    "SigningBehavior": "always",
                    "SigningProtocol": "sigv4",
                }},
            },
            "Distribution": {
                "Type": "AWS::CloudFront::Distribution",
                "Properties": {
                    "DistributionConfig": {
                        "Comment": "dense-reader-dev application code",
                        "Enabled": True,
                        "HttpVersion": "http2and3",
                        "IPV6Enabled": True,
                        "PriceClass": "PriceClass_100",
                        "DefaultRootObject": "index.html",
                        "Origins": [{
                            "Id": "site",
                            "DomainName": site_domain,
                            "S3OriginConfig": {"OriginAccessIdentity": ""},
                            "OriginAccessControlId": {"Fn::GetAtt": ["SiteOriginAccessControl", "Id"]},
                        }],
                        "DefaultCacheBehavior": {
                            "TargetOriginId": "site",
                            "ViewerProtocolPolicy": "redirect-to-https",
                            "AllowedMethods": ["GET", "HEAD"],
                            "CachedMethods": ["GET", "HEAD"],
                            "Compress": True,
                            "CachePolicyId": CACHING_OPTIMIZED,
                            "ResponseHeadersPolicyId": SECURITY_HEADERS,
                        },
                    },
                    "Tags": tag_list(),
                },
            },
            "HttpApi": {
                "Type": "AWS::ApiGatewayV2::Api",
                "Properties": {
                    "Name": "dense-reader-dev-api",
                    "ProtocolType": "HTTP",
                    "Description": "Dense reader private API; routes are added by the dense-reader-dev stack",
                    "CorsConfiguration": {
                        "AllowOrigins": [{"Fn::Sub": "https://${Distribution.DomainName}"}],
                        "AllowMethods": ["GET", "PUT", "POST", "PATCH", "DELETE"],
                        "AllowHeaders": ["authorization", "content-type"],
                        "MaxAge": 600,
                    },
                    "Tags": TAGS,
                },
            },
            "OwnerPool": {
                "Type": "AWS::Cognito::UserPool",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "UserPoolName": "dense-reader-owner",
                    "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True},
                    "UsernameAttributes": ["email"],
                    "AutoVerifiedAttributes": ["email"],
                    "AccountRecoverySetting": {"RecoveryMechanisms": [{"Name": "verified_email", "Priority": 1}]},
                    "Policies": {"PasswordPolicy": {
                        "MinimumLength": 12,
                        "RequireLowercase": False,
                        "RequireUppercase": False,
                        "RequireNumbers": False,
                        "RequireSymbols": False,
                        "TemporaryPasswordValidityDays": 7,
                    }},
                    "MfaConfiguration": "OFF",
                    "DeletionProtection": "ACTIVE",
                    "UserPoolTags": TAGS,
                },
            },
        },
        "Outputs": {
            "DistributionId": {"Value": {"Ref": "Distribution"}},
            "DistributionDomainName": {"Value": {"Fn::GetAtt": ["Distribution", "DomainName"]}},
            "OriginAccessControlId": {"Value": {"Fn::GetAtt": ["SiteOriginAccessControl", "Id"]}},
            "HttpApiId": {"Value": {"Ref": "HttpApi"}},
            "HttpApiEndpoint": {"Value": {"Fn::GetAtt": ["HttpApi", "ApiEndpoint"]}},
            "UserPoolId": {"Value": {"Ref": "OwnerPool"}},
        },
    }


BINDING_KEYS = ("DistributionId", "OriginAccessControlId", "HttpApiId", "UserPoolId")


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def deploy_stack(session, body: str) -> dict:
    from botocore.exceptions import ClientError

    cloudformation = session.client("cloudformation", region_name=REGION)
    try:
        cloudformation.describe_stacks(StackName=STACK)
        exists = True
    except ClientError as exc:
        if "does not exist" not in str(exc):
            raise
        exists = False
    try:
        if exists:
            cloudformation.update_stack(StackName=STACK, TemplateBody=body, Tags=tag_list())
            waiter = "stack_update_complete"
        else:
            cloudformation.create_stack(StackName=STACK, TemplateBody=body, Tags=tag_list(),
                                        OnFailure="ROLLBACK", EnableTerminationProtection=True)
            waiter = "stack_create_complete"
        print(f"Waiting for {STACK} (CloudFront usually takes several minutes)...", flush=True)
        cloudformation.get_waiter(waiter).wait(StackName=STACK, WaiterConfig={"Delay": 20, "MaxAttempts": 120})
    except ClientError as exc:
        if "No updates are to be performed" not in str(exc):
            raise
    except Exception:
        events = cloudformation.describe_stack_events(StackName=STACK)["StackEvents"][:15]
        for event in events:
            if "FAILED" in event["ResourceStatus"]:
                print(f"  {event['LogicalResourceId']}: {event.get('ResourceStatusReason', '')}", file=sys.stderr)
        raise
    stack = cloudformation.describe_stacks(StackName=STACK)["Stacks"][0]
    return {output["OutputKey"]: output["OutputValue"] for output in stack.get("Outputs", [])}


def ensure_owner(session, pool_id: str, email: str) -> str:
    cognito = session.client("cognito-idp", region_name=REGION)
    users = cognito.list_users(UserPoolId=pool_id, Filter=f'email = "{email}"')["Users"]
    if users:
        print("Owner login already exists; no email sent.")
        user = users[0]
    else:
        user = cognito.admin_create_user(
            UserPoolId=pool_id,
            Username=email,
            UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
            DesiredDeliveryMediums=["EMAIL"],
        )["User"]
        print("Owner login created; Cognito is emailing a temporary password.")
    attributes = {item["Name"]: item["Value"] for item in user.get("Attributes", [])}
    return attributes["sub"]


def ensure_budgets(session, account: str, email: str) -> None:
    from botocore.exceptions import ClientError

    budgets = session.client("budgets", region_name="us-east-1")
    for amount in BUDGETS_USD:
        name = f"dense-reader-monthly-usd-{amount}"
        try:
            budgets.create_budget(
                AccountId=account,
                Budget={"BudgetName": name, "BudgetLimit": {"Amount": str(amount), "Unit": "USD"},
                        "TimeUnit": "MONTHLY", "BudgetType": "COST"},
                NotificationsWithSubscribers=[{
                    "Notification": {"NotificationType": kind, "ComparisonOperator": "GREATER_THAN",
                                     "Threshold": 100, "ThresholdType": "PERCENTAGE"},
                    "Subscribers": [{"SubscriptionType": "EMAIL", "Address": email}],
                } for kind in ("ACTUAL", "FORECASTED")],
            )
            print(f"Budget alert created: {name} (whole account, actual or forecast above USD {amount})")
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "DuplicateRecordException":
                raise
            print(f"Budget alert already exists: {name}")


def bind_roles(account: str, source_user: str, bindings_path: Path, output_dir: Path) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import create_aws_builder_roles
    except ImportError as exc:
        raise RuntimeError("Upload create_aws_builder_roles.py next to this script to rebind the roles") from exc
    result = create_aws_builder_roles.main([
        "--account-id", account, "--source-user", source_user, "--output-dir", str(output_dir / "roles"),
        "--bindings-json", str(bindings_path), "--apply", "--update-existing",
    ])
    if result != 0:
        raise RuntimeError("Role rebinding did not complete")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--owner-email", help="Email address for the single owner login")
    parser.add_argument("--alert-email", help="Email address for the two monthly budget alerts")
    parser.add_argument("--source-user", default="codex-bootstrap")
    parser.add_argument("--output-dir", type=Path, default=Path("dense-reader-foundation"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\d{12}", args.account_id):
        parser.error("--account-id must contain exactly 12 digits")
    for name in ("owner_email", "alert_email"):
        value = getattr(args, name)
        if args.apply and not value:
            parser.error(f"--{name.replace('_', '-')} is required with --apply")
        if value and not EMAIL.fullmatch(value):
            parser.error(f"--{name.replace('_', '-')} does not look like an email address")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    body = json.dumps(template(), indent=2)
    (args.output_dir / "foundation-template.json").write_text(body + "\n", encoding="utf-8")
    if not args.apply:
        print(f"Review package written to {args.output_dir}. No AWS calls made.")
        print(f"With --apply: stack {STACK} (CloudFront distribution and origin access control, HTTP API,")
        print("Cognito user pool), one owner login, budget alerts at USD 10 and USD 50 per month,")
        print("and role policies rebound to the new IDs.")
        return 0

    import boto3

    session = boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"] != args.account_id:
        raise RuntimeError("Wrong AWS account: sign in to the intended account first")
    outputs = deploy_stack(session, body)
    bindings = {key: outputs[key] for key in BINDING_KEYS}
    bindings_path = args.output_dir / "bindings.json"
    write_json(bindings_path, bindings)
    owner_sub = ensure_owner(session, outputs["UserPoolId"], args.owner_email)
    ensure_budgets(session, args.account_id, args.alert_email)
    bind_roles(args.account_id, args.source_user, bindings_path, args.output_dir)
    summary = {**outputs, "OwnerSub": owner_sub}
    write_json(args.output_dir / "foundation-outputs.json", summary)
    print("FOUNDATION_COMPLETE " + json.dumps(summary, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"FOUNDATION_STOPPED: {exc}", file=sys.stderr)
        raise SystemExit(1)
