"""Create only four project-scoped IAM roles from an administrator session.

Standalone for AWS CloudShell. Default: render policies without AWS calls.
--apply creates four IAM roles with inline policies and adds one AssumeRole
policy to the existing source IAM user. It does not create CloudFormation stacks,
buckets, distributions, APIs, user pools, tables, functions, or access keys.
Permissions needing generated resource IDs are omitted unless --bindings-json
supplies reviewed identifiers of existing resources.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

REGION = "us-west-2"
APP_STACK = "dense-reader-dev"
ACCESS_STACK = "dense-reader-access"
BUILDER = "DenseReaderBuilderRole"
DEPLOYER = "DenseReaderDeploymentRole"
RUNTIME = "DenseReaderApiRuntimeRole"
WORKER = "DenseReaderQueueWorkerRole"
WORKER_FUNCTION = "dense-reader-dev-queue-worker"
WORKER_SCHEDULE = "dense-reader-dev-queue-schedule"
# GPT-6 Luna writes narration policies (decision 2026-12-08). Requests go through the US
# cross-Region inference profile, which may serve them from any of these Regions.
MODEL = "openai.gpt-6-luna"
MODEL_REGIONS = ("us-east-1", "us-east-2", "us-west-2")
MARKER = "dense-reader-roles-v1"
TAGS = {"Project": "dense-reader", "Environment": "dev", "ManagedBy": MARKER}


def compact(value):
    return json.dumps(value, separators=(",", ":"))


def statement(sid, actions, resources, condition=None):
    result = {"Sid": sid, "Effect": "Allow", "Action": actions, "Resource": resources}
    if condition:
        result["Condition"] = condition
    return result


def policy(*statements):
    return {"Version": "2012-10-17", "Statement": list(statements)}


def role_trust(principal):
    return {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": principal, "Action": "sts:AssumeRole"}
    ]}


def names(account):
    return {kind: f"dense-reader-dev-{account}-{kind}" for kind in ("site", "content", "deploy")}


def model_statements(account):
    """Calls to the one model, only through its US inference profile."""
    profile = f"arn:aws:bedrock:{REGION}:{account}:inference-profile/us.{MODEL}"
    return [
        statement("WriteNarrationPolicies", "bedrock:InvokeModel",
                  [profile, f"arn:aws:bedrock:{REGION}:{account}:project/default"]),
        statement("ReachTheModelThroughItsProfile", "bedrock:InvokeModel",
                  [f"arn:aws:bedrock:{region}::foundation-model/{MODEL}" for region in MODEL_REGIONS],
                  {"StringEquals": {"bedrock:InferenceProfileArn": profile}}),
    ]


def identity_policies(account, ids=None):
    ids = validate_bindings(ids or {})
    buckets = names(account)
    role = lambda name: f"arn:aws:iam::{account}:role/{name}"
    stack = f"arn:aws:cloudformation:{REGION}:{account}:stack/{APP_STACK}/*"
    distribution = f"arn:aws:cloudfront::{account}:distribution/{ids.get('DistributionId', 'UNBOUND')}"
    oac = f"arn:aws:cloudfront::{account}:origin-access-control/{ids.get('OriginAccessControlId', 'UNBOUND')}"
    api = f"arn:aws:apigateway:{REGION}::/apis/{ids.get('HttpApiId', 'UNBOUND')}"
    pool = f"arn:aws:cognito-idp:{REGION}:{account}:userpool/{ids.get('UserPoolId', 'UNBOUND')}"
    function = f"arn:aws:lambda:{REGION}:{account}:function:dense-reader-dev-api"
    # Reading state: the owner's position and notes for each document.
    table = f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state"
    log = f"arn:aws:logs:{REGION}:{account}:log-group:/aws/lambda/dense-reader-dev-api"
    worker = f"arn:aws:lambda:{REGION}:{account}:function:{WORKER_FUNCTION}"
    worker_log = f"arn:aws:logs:{REGION}:{account}:log-group:/aws/lambda/{WORKER_FUNCTION}"
    schedule = f"arn:aws:events:{REGION}:{account}:rule/{WORKER_SCHEDULE}"
    # Only the queue's partition: queued sources and the spend ledger.
    queue_only = {"ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["QUEUE"]},
                  "Null": {"dynamodb:LeadingKeys": "false"}}
    alarm = f"arn:aws:cloudwatch:{REGION}:{account}:alarm:dense-reader-dev-*"
    bucket_arns = [f"arn:aws:s3:::{name}" for name in buckets.values()]
    site, content, deploy = (f"arn:aws:s3:::{buckets[k]}" for k in ("site", "content", "deploy"))
    region = {"StringEquals": {"aws:RequestedRegion": REGION}}
    builder = policy(
        statement("SubmitProjectChangesWithFixedRole", [
            "cloudformation:CreateStack", "cloudformation:CreateChangeSet", "cloudformation:UpdateStack", "cloudformation:ContinueUpdateRollback",
        ], stack, {"StringEquals": {"cloudformation:RoleArn": role(DEPLOYER)}}),
        statement("OperateOnlyProjectStack", [
            "cloudformation:ExecuteChangeSet", "cloudformation:DescribeChangeSet", "cloudformation:DeleteChangeSet",
            "cloudformation:ListChangeSets", "cloudformation:DescribeStacks", "cloudformation:DescribeStackEvents",
            "cloudformation:DescribeStackResource", "cloudformation:DescribeStackResources",
            "cloudformation:ListStackResources", "cloudformation:GetTemplate", "cloudformation:GetStackPolicy",
            "cloudformation:CancelUpdateStack", "cloudformation:TagResource", "cloudformation:UntagResource",
        ], stack),
        statement("ValidateTemplates", ["cloudformation:ValidateTemplate", "cloudformation:GetTemplateSummary"], "*", region),
        # Read-only resource-type schemas list the exact permissions each CloudFormation
        # handler needs, so missing grants can be identified instead of guessed.
        statement("ReadResourceTypeSchemas", "cloudformation:DescribeType", "*", region),
        statement("PassOnlyDeploymentRole", "iam:PassRole", role(DEPLOYER),
                  {"StringEquals": {"iam:PassedToService": "cloudformation.amazonaws.com"}}),
        statement("FindExactBucketRegions", "s3:GetBucketLocation", bucket_arns),
        statement("ListSiteAssets", "s3:ListBucket", site),
        statement("ListOnlyPublishedPrefixes", "s3:ListBucket", content,
                  {"StringLike": {"s3:prefix": ["library/*", "documents/*", "work/*"]}}),
        # The cloud queue worker's saved files, to diagnose a source or continue it here.
        statement("ReadWorkerFiles", "s3:GetObject", content + "/work/*"),
        statement("ListOnlyCodeReleases", "s3:ListBucket", deploy,
                  {"StringLike": {"s3:prefix": ["releases/*"]}}),
        statement("PublishArtifacts", ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
                  [site + "/*", content + "/library/*", content + "/documents/*", deploy + "/releases/*"]),
        statement("UnpublishDocuments", "s3:DeleteObject", [content + "/library/*", content + "/documents/*"]),
        statement("LocalSpeechInOregon", ["polly:DescribeVoices", "polly:SynthesizeSpeech"], "*", region),
        statement("RefreshSite", ["cloudfront:GetDistribution", "cloudfront:GetDistributionConfig", "cloudfront:CreateInvalidation", "cloudfront:GetInvalidation"], distribution),
        *model_statements(account),
        statement("ReadProjectLogEvents", ["logs:DescribeLogStreams", "logs:FilterLogEvents"],
                  [log + ":*", worker_log + ":*"]),
        statement("ReadProjectLogStreams", "logs:GetLogEvents",
                  [log + ":log-stream:*", worker_log + ":log-stream:*"]),
        statement("ReadProjectAlarms", "cloudwatch:DescribeAlarms", alarm),
        # Read-only, so local tools can export the owner's notes (for example, app feedback).
        statement("ExportReadingState", ["dynamodb:GetItem", "dynamodb:Query"], table),
        # The local queue worker records progress on sources queued from the reader,
        # and can write nothing else in the table.
        statement("ProcessQueuedSources", "dynamodb:PutItem", table, queue_only),
    )
    deployment = policy(
        statement("CreateOnlyNamedProjectBuckets", "s3:CreateBucket", bucket_arns,
                  {"StringEquals": {"s3:LocationConstraint": REGION}}),
        statement("ManageExistingProjectBuckets", [
            "s3:GetBucketLocation", "s3:ListBucket", "s3:GetBucketPolicy", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy",
            "s3:GetBucketPolicyStatus", "s3:GetBucketPublicAccessBlock", "s3:PutBucketPublicAccessBlock",
            "s3:GetBucketOwnershipControls", "s3:PutBucketOwnershipControls", "s3:GetEncryptionConfiguration",
            "s3:PutEncryptionConfiguration", "s3:GetBucketVersioning", "s3:PutBucketVersioning",
            "s3:GetLifecycleConfiguration", "s3:PutLifecycleConfiguration", "s3:GetBucketCORS", "s3:PutBucketCORS",
            "s3:GetBucketTagging", "s3:PutBucketTagging", "s3:GetBucketAcl", "s3:GetBucketLogging",
            "s3:GetBucketWebsite", "s3:GetBucketNotification", "s3:GetReplicationConfiguration",
            "s3:GetAccelerateConfiguration", "s3:GetBucketObjectLockConfiguration", "s3:GetBucketRequestPayment",
            "s3:GetAnalyticsConfiguration", "s3:GetMetricsConfiguration", "s3:GetInventoryConfiguration",
            "s3:GetIntelligentTieringConfiguration",
        ], bucket_arns),
        statement("ReadCodeOnly", ["s3:GetObject", "s3:GetObjectVersion"], deploy + "/releases/*"),
        statement("ManageExistingDistribution", ["cloudfront:GetDistribution", "cloudfront:GetDistributionConfig",
            "cloudfront:UpdateDistribution", "cloudfront:ListTagsForResource", "cloudfront:TagResource", "cloudfront:UntagResource"], distribution),
        statement("ManageExistingOriginAccessControl", ["cloudfront:GetOriginAccessControl", "cloudfront:UpdateOriginAccessControl"], oac),
        statement("ManageExistingHttpApi", ["apigateway:GET", "apigateway:PATCH", "apigateway:PUT"], api),
        # Stages, routes, integrations, and authorizers of the one bound API. API Gateway
        # also checks an unpublished apigateway:TagResource action when CloudFormation
        # tags a new stage; IAM policy validation rejects that name, so this one
        # statement uses a wildcard action, limited to the bound API's sub-resources.
        statement("ManageApiChildren", "apigateway:*", api + "/*"),
        statement("ManageApiTags", ["apigateway:GET", "apigateway:PUT", "apigateway:DELETE"],
                  [f"arn:aws:apigateway:{REGION}::/tags/{quote(api, safe='')}",
                   f"arn:aws:apigateway:{REGION}::/tags/{quote(api, safe='')}%2F*"]),
        statement("ManageOwnerAuthenticationConfiguration", [
            "cognito-idp:DescribeUserPool", "cognito-idp:UpdateUserPool", "cognito-idp:ListTagsForResource",
            "cognito-idp:TagResource", "cognito-idp:UntagResource", "cognito-idp:CreateUserPoolClient",
            "cognito-idp:DescribeUserPoolClient", "cognito-idp:UpdateUserPoolClient", "cognito-idp:DeleteUserPoolClient",
            "cognito-idp:ListUserPoolClients", "cognito-idp:CreateUserPoolDomain", "cognito-idp:UpdateUserPoolDomain",
            "cognito-idp:DeleteUserPoolDomain", "cognito-idp:CreateResourceServer", "cognito-idp:DescribeResourceServer",
            "cognito-idp:UpdateResourceServer", "cognito-idp:DeleteResourceServer", "cognito-idp:ListResourceServers",
            "cognito-idp:CreateManagedLoginBranding", "cognito-idp:DescribeManagedLoginBranding",
            "cognito-idp:DescribeManagedLoginBrandingByClient", "cognito-idp:UpdateManagedLoginBranding",
            "cognito-idp:DeleteManagedLoginBranding",
        ], pool),
        statement("ReadCognitoDomainMetadata", "cognito-idp:DescribeUserPoolDomain", "*", region),
        statement("ManageOnlyProjectFunctions", [
            "lambda:CreateFunction", "lambda:GetFunction", "lambda:GetFunctionConfiguration",
            "lambda:UpdateFunctionCode", "lambda:UpdateFunctionConfiguration", "lambda:DeleteFunction",
            "lambda:PublishVersion", "lambda:ListVersionsByFunction", "lambda:CreateAlias", "lambda:GetAlias",
            "lambda:UpdateAlias", "lambda:DeleteAlias", "lambda:ListAliases", "lambda:TagResource", "lambda:UntagResource",
            "lambda:ListTags", "lambda:GetPolicy", "lambda:RemovePermission", "lambda:GetFunctionConcurrency",
            "lambda:PutFunctionConcurrency", "lambda:DeleteFunctionConcurrency",
            "lambda:GetRuntimeManagementConfig", "lambda:PutRuntimeManagementConfig",
            "lambda:GetFunctionCodeSigningConfig", "lambda:GetFunctionRecursionConfig",
            "lambda:PutFunctionRecursionConfig", "lambda:GetFunctionScalingConfig",
        ], [function, function + ":*", worker, worker + ":*"]),
        statement("LimitWorkerStarts", [
            "lambda:PutFunctionEventInvokeConfig", "lambda:GetFunctionEventInvokeConfig",
            "lambda:UpdateFunctionEventInvokeConfig", "lambda:DeleteFunctionEventInvokeConfig",
        ], [worker, worker + ":*"]),
        statement("OnlyEventBridgeMayInvokeWorker", "lambda:AddPermission", [worker, worker + ":*"],
                  {"StringEquals": {"lambda:Principal": "events.amazonaws.com"}}),
        statement("ManageWorkerSchedule", [
            "events:PutRule", "events:DescribeRule", "events:DeleteRule", "events:PutTargets", "events:RemoveTargets",
            "events:ListTargetsByRule", "events:ListTagsForResource", "events:TagResource", "events:UntagResource",
        ], schedule),
        statement("OnlyApiGatewayMayInvoke", "lambda:AddPermission", [function, function + ":*"],
                  {"StringEquals": {"lambda:Principal": "apigateway.amazonaws.com"}}),
        statement("ReadFunctionRoles", "iam:GetRole", [role(RUNTIME), role(WORKER)]),
        statement("PassOnlyFunctionRoles", "iam:PassRole", [role(RUNTIME), role(WORKER)],
                  {"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}}),
        # Actions CloudFormation's AWS::DynamoDB::Table handler uses for a plain on-demand
        # table (no streams, replicas, imports, or customer-managed keys).
        statement("ManageStateTable", [
            "dynamodb:CreateTable", "dynamodb:DescribeTable", "dynamodb:UpdateTable",
            "dynamodb:DescribeContinuousBackups", "dynamodb:UpdateContinuousBackups", "dynamodb:DescribeTimeToLive",
            "dynamodb:UpdateTimeToLive", "dynamodb:ListTagsOfResource", "dynamodb:TagResource", "dynamodb:UntagResource",
            "dynamodb:DescribeContributorInsights", "dynamodb:DescribeKinesisStreamingDestination",
            "dynamodb:GetResourcePolicy",
        ], table),
        statement("ManageFunctionLogGroups", ["logs:CreateLogGroup", "logs:PutRetentionPolicy", "logs:DeleteRetentionPolicy",
            "logs:ListTagsLogGroup", "logs:TagLogGroup", "logs:UntagLogGroup"], [log + ":*", worker_log + ":*"]),
        statement("TagFunctionLogGroups", ["logs:TagResource", "logs:UntagResource", "logs:ListTagsForResource"],
                  [log, worker_log]),
        statement("FindLogGroupMetadata", "logs:DescribeLogGroups", "*", region),
        statement("ManageProjectAlarms", ["cloudwatch:PutMetricAlarm", "cloudwatch:DescribeAlarms", "cloudwatch:DeleteAlarms",
            "cloudwatch:ListTagsForResource", "cloudwatch:TagResource", "cloudwatch:UntagResource"], alarm),
    )
    runtime = policy(
        statement("ReadPublishedLibrary", "s3:GetObject", [content + "/library/*", content + "/documents/*"]),
        statement("SaveReadingStateAndNotes", ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
                                               "dynamodb:DeleteItem", "dynamodb:Query"], table),
        statement("WriteOnlyApiLogs", ["logs:CreateLogStream", "logs:PutLogEvents"], log + ":log-stream:*"),
    )
    # The queue worker prepares, voices, and publishes queued sources. It cannot delete
    # anything, touch readers' positions and notes, or reach the site or code buckets.
    queue_worker = policy(
        statement("ProcessQueueAndLedger", ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query"], table, queue_only),
        statement("ListOnlyPublishedAndWorkPrefixes", "s3:ListBucket", content,
                  {"StringLike": {"s3:prefix": ["library/*", "documents/*", "work/*"]}}),
        statement("PublishDocumentsAndSaveWork", ["s3:GetObject", "s3:PutObject"],
                  [content + "/library/*", content + "/documents/*", content + "/work/*"]),
        statement("SpeechInOregon", ["polly:DescribeVoices", "polly:SynthesizeSpeech"], "*", region),
        *model_statements(account),
        statement("WriteOnlyWorkerLogs", ["logs:CreateLogStream", "logs:PutLogEvents"], worker_log + ":log-stream:*"),
    )
    conditional_statements = {
        "DistributionId": {"RefreshSite", "ManageExistingDistribution"},
        "OriginAccessControlId": {"ManageExistingOriginAccessControl"},
        "HttpApiId": {"ManageExistingHttpApi", "ManageApiChildren", "ManageApiTags"},
        "UserPoolId": {"ManageOwnerAuthenticationConfiguration", "ReadCognitoDomainMetadata"},
    }
    omitted = set().union(*(sids for key, sids in conditional_statements.items() if key not in ids))
    for doc in (builder, deployment):
        doc["Statement"] = [s for s in doc["Statement"] if s["Sid"] not in omitted]
    policies = {BUILDER: builder, DEPLOYER: deployment, RUNTIME: runtime, WORKER: queue_worker}
    for name, doc in policies.items():
        if len(compact(doc)) > 10240:
            raise ValueError(f"Inline policy for {name} exceeds IAM's aggregate 10,240-character limit")
    return policies


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def render(directory, account, source_arn, source_user, ids=None):
    directory.mkdir(parents=True, exist_ok=True)
    policies = identity_policies(account, ids)
    for name, doc in policies.items():
        write_json(directory / (name + ".json"), doc)
    write_json(directory / "builder-trust.json", role_trust({"AWS": source_arn}))
    write_json(directory / "source-assume-role.json", policy(statement("AssumeOnlyProjectBuilder", "sts:AssumeRole",
                                                                    f"arn:aws:iam::{account}:role/{BUILDER}")))
    write_json(directory / "scope.json", {"account": account, "region": REGION, "source_principal": source_arn,
                                        "resource_bindings": ids or {}, "creates": [BUILDER, DEPLOYER, RUNTIME, WORKER]})
    (directory / "builder-profile.txt").write_text(
        f"[profile dense-reader-builder]\nrole_arn = arn:aws:iam::{account}:role/{BUILDER}\n"
        f"source_profile = codex-bootstrap\nregion = {REGION}\n"
        "role_session_name = dense-reader-local-builder\nduration_seconds = 3600\n", encoding="utf-8")
    return policies


def validate_policies(session, policies, directory):
    analyzer = session.client("accessanalyzer", region_name=REGION)
    all_findings = {}
    for name, doc in policies.items():
        findings, token = [], None
        while True:
            args = {"policyDocument": compact(doc), "policyType": "IDENTITY_POLICY"}
            if token:
                args["nextToken"] = token
            result = analyzer.validate_policy(**args)
            findings.extend(result["findings"])
            token = result.get("nextToken")
            if not token:
                break
        all_findings[name] = findings
    write_json(directory / "policy-validation.json", all_findings)
    blocking = [(name, finding["issueCode"]) for name, findings in all_findings.items()
                for finding in findings if finding["findingType"] in ("ERROR", "SECURITY_WARNING")]
    for name, findings in all_findings.items():
        print(f"Policy validation {name}: " + (", ".join(f['issueCode'] for f in findings) or "no findings"))
    if blocking:
        raise RuntimeError(f"Policy validation blocked setup: {blocking}. Review policy-validation.json; no broadening is automatic.")


def simulation_cases(account, ids=None):
    ids = ids or {}
    role = lambda name: f"arn:aws:iam::{account}:role/{name}"
    own = names(account)
    region = {"aws:RequestedRegion": REGION}
    cfn = {"cloudformation:RoleArn": role(DEPLOYER)}
    stack = f"arn:aws:cloudformation:{REGION}:{account}:stack/{APP_STACK}/example"
    api = f"arn:aws:apigateway:{REGION}::/apis/{ids.get('HttpApiId', 'UNBOUND')}"
    content = f"arn:aws:s3:::{own['content']}/documents/test/v1/audio.mp3"
    work = f"arn:aws:s3:::{own['content']}/work/example/policy.json"
    table = f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state"
    api_function = f"arn:aws:lambda:{REGION}:{account}:function:dense-reader-dev-api"
    worker = f"arn:aws:lambda:{REGION}:{account}:function:{WORKER_FUNCTION}"
    schedule = f"arn:aws:events:{REGION}:{account}:rule/{WORKER_SCHEDULE}"
    profile = f"arn:aws:bedrock:{REGION}:{account}:inference-profile/us.{MODEL}"
    model = f"arn:aws:bedrock:us-east-1::foundation-model/{MODEL}"
    other_model = "arn:aws:bedrock:us-east-1::foundation-model/openai.gpt-6-sol"
    queue, reader = {"dynamodb:LeadingKeys": ["QUEUE"]}, {"dynamodb:LeadingKeys": ["USER#someone#DOC#paper"]}
    return [
        (BUILDER, "cloudformation:CreateChangeSet", stack, cfn, True),
        (BUILDER, "cloudformation:CreateChangeSet", stack, {}, False),
        (BUILDER, "cloudformation:CreateChangeSet", stack, {"cloudformation:RoleArn": role("OtherRole")}, False),
        (BUILDER, "cloudformation:UpdateStack", stack.replace(APP_STACK, ACCESS_STACK), cfn, False),
        (BUILDER, "cloudformation:DeleteStack", stack, {}, False),
        (BUILDER, "iam:CreateRole", role("OtherRole"), {}, False),
        (BUILDER, "iam:PassRole", role(DEPLOYER), {"iam:PassedToService": "cloudformation.amazonaws.com"}, True),
        (BUILDER, "iam:PassRole", role(RUNTIME), {"iam:PassedToService": "lambda.amazonaws.com"}, False),
        (BUILDER, "s3:PutObject", content, {}, True),
        (BUILDER, "s3:PutObject", "arn:aws:s3:::unrelated-private-bucket/example", {}, False),
        (BUILDER, "s3:DeleteObjectVersion", content, {}, False),
        (BUILDER, "polly:SynthesizeSpeech", "*", region, True),
        (BUILDER, "polly:SynthesizeSpeech", "*", {"aws:RequestedRegion": "eu-west-1"}, False),
        (DEPLOYER, "iam:PassRole", role(RUNTIME), {"iam:PassedToService": "lambda.amazonaws.com"}, True),
        (DEPLOYER, "iam:PassRole", role(RUNTIME), {"iam:PassedToService": "ec2.amazonaws.com"}, False),
        (DEPLOYER, "iam:PutRolePolicy", role(BUILDER), {}, False),
        (DEPLOYER, "apigateway:POST", api + "/routes", {}, "HttpApiId" in ids),
        (DEPLOYER, "apigateway:POST", f"arn:aws:apigateway:{REGION}::/apis/unrelated/routes", {}, False),
        (DEPLOYER, "apigateway:DELETE", api, {}, False),
        (BUILDER, "cloudformation:DescribeType", "*", region, True),
        (DEPLOYER, "cloudfront:UpdateDistribution", f"arn:aws:cloudfront::{account}:distribution/{ids.get('DistributionId', 'UNBOUND')}", {}, "DistributionId" in ids),
        (DEPLOYER, "cloudfront:UpdateDistribution", f"arn:aws:cloudfront::{account}:distribution/UNRELATED", {}, False),
        (DEPLOYER, "s3:GetObject", content, {}, False),
        (RUNTIME, "s3:GetObject", content, {}, True),
        (RUNTIME, "s3:PutObject", content, {}, False),
        (RUNTIME, "polly:SynthesizeSpeech", "*", region, False),
        (RUNTIME, "dynamodb:Query", f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state", {}, True),
        (RUNTIME, "dynamodb:Scan", f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state", {}, False),
        (BUILDER, "dynamodb:Query", f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state", {}, True),
        (BUILDER, "dynamodb:PutItem", f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state", {}, False),
        (BUILDER, "dynamodb:PutItem", f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state",
         {"dynamodb:LeadingKeys": ["QUEUE"]}, True),
        (BUILDER, "dynamodb:PutItem", f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state",
         {"dynamodb:LeadingKeys": ["DOC#hidden-messages"]}, False),
        (BUILDER, "dynamodb:DeleteItem", f"arn:aws:dynamodb:{REGION}:{account}:table/dense-reader-dev-state",
         {"dynamodb:LeadingKeys": ["QUEUE"]}, False),
        (RUNTIME, "sts:AssumeRole", role(BUILDER), {}, False),
        *[case for name in (BUILDER, WORKER) for case in (
            (name, "bedrock:InvokeModel", profile, {}, True),
            (name, "bedrock:InvokeModel", model, {"bedrock:InferenceProfileArn": profile}, True),
            (name, "bedrock:InvokeModel", model, {}, False),
            (name, "bedrock:InvokeModel", other_model, {"bedrock:InferenceProfileArn": profile}, False),
        )],
        (RUNTIME, "bedrock:InvokeModel", profile, {}, False),
        (BUILDER, "s3:GetObject", work, {}, True),
        (BUILDER, "s3:PutObject", work, {}, False),
        (RUNTIME, "s3:GetObject", work, {}, False),
        (WORKER, "s3:PutObject", work, {}, True),
        (WORKER, "s3:PutObject", content, {}, True),
        (WORKER, "s3:DeleteObject", content, {}, False),
        (WORKER, "s3:PutObject", f"arn:aws:s3:::{own['site']}/index.html", {}, False),
        (WORKER, "s3:PutObject", f"arn:aws:s3:::{own['deploy']}/releases/worker.zip", {}, False),
        (WORKER, "dynamodb:PutItem", table, queue, True),
        (WORKER, "dynamodb:Query", table, queue, True),
        (WORKER, "dynamodb:Query", table, reader, False),
        (WORKER, "dynamodb:PutItem", table, reader, False),
        (WORKER, "dynamodb:PutItem", table, {}, False),
        (WORKER, "dynamodb:DeleteItem", table, queue, False),
        (WORKER, "polly:DescribeVoices", "*", region, True),
        (WORKER, "polly:SynthesizeSpeech", "*", region, True),
        (WORKER, "sts:AssumeRole", role(BUILDER), {}, False),
        (BUILDER, "iam:PassRole", role(WORKER), {"iam:PassedToService": "lambda.amazonaws.com"}, False),
        (DEPLOYER, "iam:PassRole", role(WORKER), {"iam:PassedToService": "lambda.amazonaws.com"}, True),
        (DEPLOYER, "iam:PassRole", role(WORKER), {"iam:PassedToService": "events.amazonaws.com"}, False),
        (DEPLOYER, "lambda:CreateFunction", worker, {}, True),
        (DEPLOYER, "lambda:AddPermission", worker, {"lambda:Principal": "events.amazonaws.com"}, True),
        (DEPLOYER, "lambda:AddPermission", worker, {"lambda:Principal": "apigateway.amazonaws.com"}, False),
        (DEPLOYER, "lambda:AddPermission", api_function, {"lambda:Principal": "events.amazonaws.com"}, False),
        (DEPLOYER, "lambda:InvokeFunction", worker, {}, False),
        (DEPLOYER, "events:PutRule", schedule, {}, True),
        (DEPLOYER, "events:PutRule", schedule.replace(WORKER_SCHEDULE, "unrelated"), {}, False),
    ]


def simulate_policies(session, account, ids, policies, directory):
    iam = session.client("iam")
    report = []
    for name, action, resource, context, expected in simulation_cases(account, ids):
        result = iam.simulate_custom_policy(
            PolicyInputList=[compact(policies[name])], ActionNames=[action], ResourceArns=[resource],
            ContextEntries=[{"ContextKeyName": k, "ContextKeyValues": v if isinstance(v, list) else [v],
                             "ContextKeyType": "stringList" if isinstance(v, list) else "string"}
                            for k, v in context.items()],
        )["EvaluationResults"][0]
        allowed = result["EvalDecision"] == "allowed"
        report.append({"role": name, "action": action, "resource": resource,
                       "expected_allowed": expected, "decision": result["EvalDecision"],
                       "missing_context": result.get("MissingContextValues", [])})
        if allowed != expected:
            write_json(directory / "policy-simulation.json", report)
            raise RuntimeError(f"Unexpected simulation decision for {name} {action}: {result['EvalDecision']}")
    write_json(directory / "policy-simulation.json", report)
    print(f"Identity-policy simulations passed: {len(report)} (not an end-to-end deployment test)")


def validate_bindings(ids):
    patterns = {
        "DistributionId": r"[A-Z0-9]{1,32}",
        "OriginAccessControlId": r"[A-Z0-9]{1,32}",
        "HttpApiId": r"[a-z0-9]{1,32}",
        "UserPoolId": r"us-west-2_[A-Za-z0-9]{1,64}",
    }
    if not isinstance(ids, dict) or not ids.keys() <= patterns.keys():
        raise ValueError("Bindings must contain only DistributionId, OriginAccessControlId, HttpApiId, or UserPoolId")
    for key, value in ids.items():
        if not isinstance(value, str) or not re.fullmatch(patterns[key], value):
            raise ValueError(f"Invalid {key}; wildcard or ARN values are not allowed")
    return ids


def apply(session, account, source_user, directory, ids=None, update_existing=False):
    """IAM-only: no service clients other than STS, IAM, and Access Analyzer."""
    from botocore.exceptions import ClientError
    ids = validate_bindings(ids or {})
    identity = session.client("sts").get_caller_identity()
    if identity["Account"] != account:
        raise RuntimeError("Wrong AWS account: sign in to the intended account before running setup")
    iam = session.client("iam")
    source_arn = iam.get_user(UserName=source_user)["User"]["Arn"]
    if not source_arn.startswith(f"arn:aws:iam::{account}:user/"):
        raise RuntimeError("Source principal is not an IAM user in the expected account")
    policies = render(directory, account, source_arn, source_user, ids)
    principals = {BUILDER: {"AWS": source_arn}, DEPLOYER: {"Service": "cloudformation.amazonaws.com"},
                  RUNTIME: {"Service": "lambda.amazonaws.com"}, WORKER: {"Service": "lambda.amazonaws.com"}}
    expected_source = policy(statement("AssumeOnlyProjectBuilder", "sts:AssumeRole",
                                       f"arn:aws:iam::{account}:role/{BUILDER}"))
    existing = {}
    # Inspect every existing role/grant before writing any of them. Never adopt an unrelated role.
    for name, expected in policies.items():
        try:
            current = iam.get_role(RoleName=name)["Role"]
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "NoSuchEntity":
                raise
            existing[name] = None
            continue
        tags = {tag["Key"]: tag["Value"] for tag in current.get("Tags", [])}
        if tags.get("ManagedBy") != MARKER:
            raise RuntimeError(f"Role {name} already exists outside this setup; refusing to adopt it")
        if current["AssumeRolePolicyDocument"] != role_trust(principals[name]):
            raise RuntimeError(f"Existing trust differs for {name}; refusing to replace it")
        if current.get("PermissionsBoundary") or current["MaxSessionDuration"] != 3600:
            raise RuntimeError(f"Unexpected boundary or session duration for {name}; inspect IAM")
        inline = iam.list_role_policies(RoleName=name)["PolicyNames"]
        if iam.list_attached_role_policies(RoleName=name)["AttachedPolicies"] or set(inline) - {name + "Permissions"}:
            raise RuntimeError(f"Unexpected additional policies on {name}; inspect effective access")
        installed = iam.get_role_policy(RoleName=name, PolicyName=name + "Permissions")["PolicyDocument"] if inline else None
        if installed is not None and installed != expected and not update_existing:
            raise RuntimeError(f"Policy for {name} differs. Review the rendered policy; use --update-existing only for an intended change")
        existing[name] = installed
    try:
        source_policy = iam.get_user_policy(UserName=source_user, PolicyName="DenseReaderBuilderAssumeRole")["PolicyDocument"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchEntity":
            raise
        source_policy = None
    if source_policy is not None and source_policy != expected_source:
        raise RuntimeError("The source user's same-name policy differs; refusing to overwrite it")
    validate_policies(session, policies, directory)
    simulate_policies(session, account, ids, policies, directory)
    for name, expected in policies.items():
        # A missing policy on an existing owned role is a resumable partial setup.
        try:
            current = iam.get_role(RoleName=name)["Role"]
            tags = {tag["Key"]: tag["Value"] for tag in current.get("Tags", [])}
            if tags.get("ManagedBy") != MARKER or current["AssumeRolePolicyDocument"] != role_trust(principals[name]):
                raise RuntimeError(f"Role {name} changed after preflight; refusing to modify it")
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "NoSuchEntity":
                raise
            iam.create_role(RoleName=name, MaxSessionDuration=3600,
                            Description="Dense reader scoped local-agent access; hosting is provisioned separately",
                            AssumeRolePolicyDocument=compact(role_trust(principals[name])),
                            Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])
        if existing[name] != expected:
            iam.put_role_policy(RoleName=name, PolicyName=name + "Permissions", PolicyDocument=compact(expected))
        print(f"Configured IAM role: {name}", flush=True)
    if source_policy is None:
        iam.put_user_policy(UserName=source_user, PolicyName="DenseReaderBuilderAssumeRole", PolicyDocument=compact(expected_source))
    for name, expected in policies.items():
        current = iam.get_role(RoleName=name)["Role"]
        if current["AssumeRolePolicyDocument"] != role_trust(principals[name]):
            raise RuntimeError(f"Installed trust differs for {name}; stop and inspect IAM")
        if iam.get_role_policy(RoleName=name, PolicyName=name + "Permissions")["PolicyDocument"] != expected:
            raise RuntimeError(f"Installed policy differs for {name}; stop and inspect IAM")
        if iam.list_attached_role_policies(RoleName=name)["AttachedPolicies"] or set(iam.list_role_policies(RoleName=name)["PolicyNames"]) != {name + "Permissions"}:
            raise RuntimeError(f"Unexpected additional policies on {name}; inspect effective access")
    if iam.get_user_policy(UserName=source_user, PolicyName="DenseReaderBuilderAssumeRole")["PolicyDocument"] != expected_source:
        raise RuntimeError("The source AssumeRole grant differs from the intended policy")
    source_result = iam.simulate_principal_policy(
        PolicySourceArn=source_arn, ActionNames=["sts:AssumeRole"],
        ResourceArns=[f"arn:aws:iam::{account}:role/{BUILDER}"],
    )["EvaluationResults"][0]
    if source_result["EvalDecision"] != "allowed":
        raise RuntimeError("The source identity's effective policies do not allow AssumeRole; review its boundary and grants")
    write_json(directory / "roles-created.json", {name: f"arn:aws:iam::{account}:role/{name}" for name in policies})
    print(f"SETUP_COMPLETE: arn:aws:iam::{account}:role/{BUILDER}", flush=True)
    print("IAM roles and one source-user grant only. No hosting resources were created.")
    if len(ids) < 4:
        print("Generated-ID service grants remain deferred until their actual IDs are supplied and reviewed.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--source-user", default="codex-bootstrap")
    parser.add_argument("--profile", help="Optional local administrator profile; omit in CloudShell")
    parser.add_argument("--output-dir", type=Path, default=Path("aws-role-setup"))
    parser.add_argument("--bindings-json", type=Path, help="Optional actual IDs of already-provisioned project resources")
    parser.add_argument("--update-existing", action="store_true", help="Apply reviewed changes to policies on roles owned by this script")
    parser.add_argument("--apply", action="store_true", help="Create only the four IAM roles, inline policies, and one source-user AssumeRole grant")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\d{12}", args.account_id):
        parser.error("--account-id must contain exactly 12 digits")
    if not re.fullmatch(r"[\w+=,.@-]{1,64}", args.source_user, flags=re.ASCII):
        parser.error("--source-user must be an IAM user name, not an ARN or shell expression")
    ids = validate_bindings(json.loads(args.bindings_json.read_text(encoding="utf-8")) if args.bindings_json else {})
    if args.apply:
        import boto3
        from botocore.config import Config
        # Boto3 uses the active CloudShell session; nothing creates or persists access keys.
        session = boto3.Session(profile_name=args.profile, region_name=REGION)
        # Set bounded HTTP retries through the standard SDK configuration.
        session._session.set_default_client_config(Config(connect_timeout=10, read_timeout=30,
                                                         retries={"max_attempts": 3, "mode": "standard"}))
        apply(session, args.account_id, args.source_user, args.output_dir, ids, args.update_existing)
    else:
        render(args.output_dir, args.account_id, f"arn:aws:iam::{args.account_id}:user/{args.source_user}", args.source_user, ids)
        print(f"IAM-only review package written to {args.output_dir}. No AWS calls made.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"SETUP_STOPPED: {exc}", file=sys.stderr)
        raise SystemExit(1)
