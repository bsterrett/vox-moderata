"""CloudFormation template for the `dense-reader-dev` application stack.

The builder role changes this stack through `DenseReaderDeploymentRole`. It
contains no IAM resources. Resources with AWS-generated IDs (the CloudFront
distribution, HTTP API, and Cognito user pool) come from the administrator's
foundation stack and are passed in as parameters; this stack adds the private
buckets, the API function and routes, the owner's web sign-in client, and the cloud
queue worker with its schedule.

Without `CodeKey` the stack has no API function or routes. A new stack is
therefore created in two steps: first without `CodeKey` (buckets and log group
only, so the code package has somewhere to go), then with it. Updates to an
existing stack always pass `CodeKey`, so the API stays up (`deploy.deploy`).
Without `WorkerCodeKey` there is no queue worker; once deployed it is paused by
disabling its schedule, not by removing it, since its log group is kept.
"""

from __future__ import annotations

STACK_NAME = "dense-reader-dev"
REGION = "us-west-2"
FUNCTION_NAME = "dense-reader-dev-api"
LOG_GROUP = f"/aws/lambda/{FUNCTION_NAME}"
STATE_TABLE = "dense-reader-dev-state"
WORKER_NAME = "dense-reader-dev-queue-worker"
WORKER_LOG_GROUP = f"/aws/lambda/{WORKER_NAME}"
WORKER_SCHEDULE = "dense-reader-dev-queue-schedule"
API_ROUTES = {
    "LibraryRoute": "GET /library",
    "DocumentRoute": "GET /documents/{documentId}",
    "PositionGetRoute": "GET /documents/{documentId}/position",
    "PositionPutRoute": "PUT /documents/{documentId}/position",
    "NotesGetRoute": "GET /documents/{documentId}/notes",
    "NotesPostRoute": "POST /documents/{documentId}/notes",
    "NotePatchRoute": "PATCH /documents/{documentId}/notes/{noteId}",
    "NoteDeleteRoute": "DELETE /documents/{documentId}/notes/{noteId}",
    "QueueGetRoute": "GET /queue",
    "QueuePostRoute": "POST /queue",
    "QueuePatchRoute": "PATCH /queue/{itemId}",
    "QueueDeleteRoute": "DELETE /queue/{itemId}",
}
RUNTIME_ROLE = "DenseReaderApiRuntimeRole"
WORKER_ROLE = "DenseReaderQueueWorkerRole"
SCOPE = "dense-reader/read"
TAGS = [{"Key": "Project", "Value": "dense-reader"}, {"Key": "Environment", "Value": "dev"}]


def bucket_name(kind: str) -> dict:
    return {"Fn::Sub": f"dense-reader-dev-${{AWS::AccountId}}-{kind}"}


def _private_bucket(kind: str, extra: dict | None = None) -> dict:
    return {
        "Type": "AWS::S3::Bucket",
        "DeletionPolicy": "Retain",
        "UpdateReplacePolicy": "Retain",
        "Properties": {
            "BucketName": bucket_name(kind),
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "BlockPublicPolicy": True,
                "IgnorePublicAcls": True,
                "RestrictPublicBuckets": True,
            },
            "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
            "BucketEncryption": {"ServerSideEncryptionConfiguration": [
                {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
            ]},
            "Tags": TAGS,
            **(extra or {}),
        },
    }


def _deny_insecure_transport(bucket_logical_id: str) -> dict:
    return {
        "Sid": "HttpsOnly",
        "Effect": "Deny",
        "Principal": "*",
        "Action": "s3:*",
        "Resource": [
            {"Fn::GetAtt": [bucket_logical_id, "Arn"]},
            {"Fn::Sub": f"${{{bucket_logical_id}.Arn}}/*"},
        ],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}},
    }


def _worker(condition: str) -> dict:
    """The cloud queue worker: one pass every five minutes, never two at once."""
    return {
        "WorkerLogGroup": {
            "Type": "AWS::Logs::LogGroup",
            "Condition": condition,
            "DeletionPolicy": "Retain",
            "UpdateReplacePolicy": "Retain",
            "Properties": {"LogGroupName": WORKER_LOG_GROUP, "RetentionInDays": 14},
        },
        "WorkerFunction": {
            "Type": "AWS::Lambda::Function",
            "Condition": condition,
            "DependsOn": "WorkerLogGroup",
            "Properties": {
                "FunctionName": WORKER_NAME,
                "Runtime": "python3.12",
                "Architectures": ["arm64"],
                "Handler": "dense_reader.hosting.queue_worker.handler",
                "MemorySize": 3008,
                "Timeout": 900,
                "EphemeralStorage": {"Size": 4096},
                "ReservedConcurrentExecutions": 1,
                "Role": {"Fn::Sub": f"arn:aws:iam::${{AWS::AccountId}}:role/{WORKER_ROLE}"},
                "Code": {"S3Bucket": {"Ref": "DeployBucket"}, "S3Key": {"Ref": "WorkerCodeKey"}},
                "Environment": {"Variables": {
                    "CONTENT_BUCKET": {"Ref": "ContentBucket"},
                    "STATE_TABLE": {"Ref": "StateTable"},
                    "OWNER_SUB": {"Ref": "OwnerSub"},
                    "READER_SUBS": {"Ref": "WorkerReaderSubs"},
                }},
                "Tags": TAGS,
            },
        },
        # A start that finds a pass still running waits for it, but is dropped before the
        # next one is due; a failed pass is not repeated, since the next one comes soon.
        "WorkerStarts": {
            "Type": "AWS::Lambda::EventInvokeConfig",
            "Condition": condition,
            "Properties": {
                "FunctionName": {"Ref": "WorkerFunction"},
                "Qualifier": "$LATEST",
                "MaximumEventAgeInSeconds": 240,
                "MaximumRetryAttempts": 0,
            },
        },
        "WorkerSchedule": {
            "Type": "AWS::Events::Rule",
            "Condition": condition,
            "DependsOn": "WorkerStarts",
            "Properties": {
                "Name": WORKER_SCHEDULE,
                "Description": "Starts a pass of the dense reader queue worker",
                "ScheduleExpression": "rate(5 minutes)",
                "State": {"Ref": "WorkerState"},
                "Targets": [{"Id": "queue-worker", "Arn": {"Fn::GetAtt": ["WorkerFunction", "Arn"]}}],
            },
        },
        "WorkerInvokePermission": {
            "Type": "AWS::Lambda::Permission",
            "Condition": condition,
            "Properties": {
                "FunctionName": {"Ref": "WorkerFunction"},
                "Action": "lambda:InvokeFunction",
                "Principal": "events.amazonaws.com",
                "SourceArn": {"Fn::GetAtt": ["WorkerSchedule", "Arn"]},
            },
        },
    }


def template() -> dict:
    app_origin = {"Fn::Sub": "https://${DistributionDomainName}"}
    has_code = "HasCode"
    has_worker = "HasWorker"
    route = lambda key: {  # noqa: E731 - small local factory
        "Type": "AWS::ApiGatewayV2::Route",
        "Condition": has_code,
        "Properties": {
            "ApiId": {"Ref": "HttpApiId"},
            "RouteKey": key,
            "AuthorizationType": "JWT",
            "AuthorizerId": {"Ref": "OwnerAuthorizer"},
            "AuthorizationScopes": [SCOPE],
            "Target": {"Fn::Sub": "integrations/${ApiIntegration}"},
        },
    }
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Dense reader private hosted reader (application stack, no IAM resources)",
        "Parameters": {
            "DistributionId": {"Type": "String", "AllowedPattern": "[A-Z0-9]+"},
            "DistributionDomainName": {"Type": "String", "AllowedPattern": "[a-z0-9]+\\.cloudfront\\.net"},
            "HttpApiId": {"Type": "String", "AllowedPattern": "[a-z0-9]+"},
            "UserPoolId": {"Type": "String", "AllowedPattern": "us-west-2_[A-Za-z0-9]+"},
            "OwnerSub": {"Type": "String", "AllowedPattern": "[0-9a-f-]{36}"},
            # Invited readers' Cognito user IDs, comma-separated (decision 2026-11-18).
            "ReaderSubs": {"Type": "String", "Default": "", "AllowedPattern": "([0-9a-f-]{36}(,[0-9a-f-]{36})*)?"},
            "CodeKey": {"Type": "String", "Default": "", "AllowedPattern": "(releases/[A-Za-z0-9._-]+\\.zip)?"},
            "WorkerCodeKey": {"Type": "String", "Default": "", "AllowedPattern": "(releases/[A-Za-z0-9._-]+\\.zip)?"},
            "WorkerState": {"Type": "String", "Default": "DISABLED", "AllowedValues": ["ENABLED", "DISABLED"]},
            # Invited readers whose sources the cloud worker may process, once the owner has
            # checked the AI provider's terms and told them (decision 2026-12-08).
            "WorkerReaderSubs": {"Type": "String", "Default": "",
                                 "AllowedPattern": "([0-9a-f-]{36}(,[0-9a-f-]{36})*)?"},
        },
        "Conditions": {
            has_code: {"Fn::Not": [{"Fn::Equals": [{"Ref": "CodeKey"}, ""]}]},
            has_worker: {"Fn::Not": [{"Fn::Equals": [{"Ref": "WorkerCodeKey"}, ""]}]},
        },
        "Resources": {
            "SiteBucket": _private_bucket("site"),
            "SiteBucketPolicy": {
                "Type": "AWS::S3::BucketPolicy",
                "Properties": {
                    "Bucket": {"Ref": "SiteBucket"},
                    "PolicyDocument": {"Version": "2012-10-17", "Statement": [
                        {
                            "Sid": "CloudFrontReadsApplicationCode",
                            "Effect": "Allow",
                            "Principal": {"Service": "cloudfront.amazonaws.com"},
                            "Action": "s3:GetObject",
                            "Resource": {"Fn::Sub": "${SiteBucket.Arn}/*"},
                            "Condition": {"StringEquals": {"AWS:SourceArn": {
                                "Fn::Sub": "arn:aws:cloudfront::${AWS::AccountId}:distribution/${DistributionId}"
                            }}},
                        },
                        _deny_insecure_transport("SiteBucket"),
                    ]},
                },
            },
            "ContentBucket": _private_bucket("content", {
                "VersioningConfiguration": {"Status": "Enabled"},
                "LifecycleConfiguration": {"Rules": [{
                    "Id": "ExpireReplacedVersions",
                    "Status": "Enabled",
                    "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
                    "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
                }, {
                    # The cloud queue worker's captures, policies, and unpublished audio.
                    "Id": "ExpireWorkingFiles",
                    "Status": "Enabled",
                    "Prefix": "work/",
                    "ExpirationInDays": 180,
                }]},
                "CorsConfiguration": {"CorsRules": [{
                    "AllowedOrigins": [app_origin],
                    "AllowedMethods": ["GET", "HEAD"],
                    "AllowedHeaders": ["range"],
                    "ExposedHeaders": ["content-length", "content-range", "etag"],
                    "MaxAge": 3000,
                }]},
            }),
            "ContentBucketPolicy": {
                "Type": "AWS::S3::BucketPolicy",
                "Properties": {
                    "Bucket": {"Ref": "ContentBucket"},
                    "PolicyDocument": {"Version": "2012-10-17", "Statement": [_deny_insecure_transport("ContentBucket")]},
                },
            },
            "DeployBucket": _private_bucket("deploy", {
                "VersioningConfiguration": {"Status": "Enabled"},
                "LifecycleConfiguration": {"Rules": [{
                    "Id": "ExpireReplacedVersions",
                    "Status": "Enabled",
                    "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
                }]},
            }),
            "DeployBucketPolicy": {
                "Type": "AWS::S3::BucketPolicy",
                "Properties": {
                    "Bucket": {"Ref": "DeployBucket"},
                    "PolicyDocument": {"Version": "2012-10-17", "Statement": [_deny_insecure_transport("DeployBucket")]},
                },
            },
            "StateTable": {
                "Type": "AWS::DynamoDB::Table",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "TableName": STATE_TABLE,
                    "BillingMode": "PAY_PER_REQUEST",
                    "AttributeDefinitions": [
                        {"AttributeName": "pk", "AttributeType": "S"},
                        {"AttributeName": "sk", "AttributeType": "S"},
                    ],
                    "KeySchema": [
                        {"AttributeName": "pk", "KeyType": "HASH"},
                        {"AttributeName": "sk", "KeyType": "RANGE"},
                    ],
                    "PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": True},
                    "DeletionProtectionEnabled": True,
                    "Tags": TAGS,
                },
            },
            "ApiLogGroup": {
                "Type": "AWS::Logs::LogGroup",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {"LogGroupName": LOG_GROUP, "RetentionInDays": 14},
            },
            "ResourceServer": {
                "Type": "AWS::Cognito::UserPoolResourceServer",
                "Properties": {
                    "UserPoolId": {"Ref": "UserPoolId"},
                    "Identifier": SCOPE.split("/")[0],
                    "Name": "Dense reader API",
                    "Scopes": [{"ScopeName": SCOPE.split("/")[1], "ScopeDescription": "Read and annotate the owner's library"}],                },
            },
            "WebClient": {
                "Type": "AWS::Cognito::UserPoolClient",
                "DependsOn": "ResourceServer",
                "Properties": {
                    "UserPoolId": {"Ref": "UserPoolId"},
                    "ClientName": "dense-reader-web",
                    "GenerateSecret": False,
                    "AllowedOAuthFlowsUserPoolClient": True,
                    "AllowedOAuthFlows": ["code"],
                    "AllowedOAuthScopes": ["openid", SCOPE],
                    "CallbackURLs": [{"Fn::Sub": "https://${DistributionDomainName}/"}],
                    "LogoutURLs": [{"Fn::Sub": "https://${DistributionDomainName}/"}],
                    "SupportedIdentityProviders": ["COGNITO"],
                    "ExplicitAuthFlows": ["ALLOW_REFRESH_TOKEN_AUTH"],
                    "PreventUserExistenceErrors": "ENABLED",
                    "EnableTokenRevocation": True,
                    "AccessTokenValidity": 60,
                    "IdTokenValidity": 60,
                    "RefreshTokenValidity": 90,
                    "TokenValidityUnits": {"AccessToken": "minutes", "IdToken": "minutes", "RefreshToken": "days"},
                },
            },
            "SignInDomain": {
                "Type": "AWS::Cognito::UserPoolDomain",
                "Properties": {
                    "UserPoolId": {"Ref": "UserPoolId"},
                    "Domain": {"Fn::Sub": "dense-reader-${AWS::AccountId}"},
                    "ManagedLoginVersion": 1,
                },
            },
            "ApiFunction": {
                "Type": "AWS::Lambda::Function",
                "Condition": has_code,
                "DependsOn": "ApiLogGroup",
                "Properties": {
                    "FunctionName": FUNCTION_NAME,
                    "Runtime": "python3.12",
                    "Architectures": ["arm64"],
                    "Handler": "api.handler",
                    "MemorySize": 256,
                    "Timeout": 10,
                    "Role": {"Fn::Sub": f"arn:aws:iam::${{AWS::AccountId}}:role/{RUNTIME_ROLE}"},
                    "Code": {"S3Bucket": {"Ref": "DeployBucket"}, "S3Key": {"Ref": "CodeKey"}},
                    "Environment": {"Variables": {
                        "CONTENT_BUCKET": {"Ref": "ContentBucket"},
                        "STATE_TABLE": {"Ref": "StateTable"},
                        "OWNER_SUB": {"Ref": "OwnerSub"},
                        "READER_SUBS": {"Ref": "ReaderSubs"},
                        "READER_QUEUE_LIMIT": "3",
                        "URL_TTL_SECONDS": "3600",
                    }},
                    "Tags": TAGS,
                },
            },
            "ApiInvokePermission": {
                "Type": "AWS::Lambda::Permission",
                "Condition": has_code,
                "Properties": {
                    "FunctionName": {"Ref": "ApiFunction"},
                    "Action": "lambda:InvokeFunction",
                    "Principal": "apigateway.amazonaws.com",
                    "SourceArn": {"Fn::Sub": "arn:aws:execute-api:${AWS::Region}:${AWS::AccountId}:${HttpApiId}/*/*/*"},
                },
            },
            "OwnerAuthorizer": {
                "Type": "AWS::ApiGatewayV2::Authorizer",
                "Condition": has_code,
                "Properties": {
                    "ApiId": {"Ref": "HttpApiId"},
                    "Name": "owner-jwt",
                    "AuthorizerType": "JWT",
                    "IdentitySource": ["$request.header.Authorization"],
                    "JwtConfiguration": {
                        "Audience": [{"Ref": "WebClient"}],
                        "Issuer": {"Fn::Sub": "https://cognito-idp.${AWS::Region}.amazonaws.com/${UserPoolId}"},
                    },
                },
            },
            "ApiIntegration": {
                "Type": "AWS::ApiGatewayV2::Integration",
                "Condition": has_code,
                "Properties": {
                    "ApiId": {"Ref": "HttpApiId"},
                    "IntegrationType": "AWS_PROXY",
                    "IntegrationUri": {"Fn::GetAtt": ["ApiFunction", "Arn"]},
                    "PayloadFormatVersion": "2.0",
                },
            },
            **{name: route(key) for name, key in API_ROUTES.items()},
            **_worker(has_worker),
            "DefaultStage": {
                "Type": "AWS::ApiGatewayV2::Stage",
                "Condition": has_code,
                "Properties": {
                    "ApiId": {"Ref": "HttpApiId"},
                    "StageName": "$default",
                    "AutoDeploy": True,
                    "DefaultRouteSettings": {"ThrottlingBurstLimit": 20, "ThrottlingRateLimit": 10},
                },
            },
        },
        "Outputs": {
            "SiteBucket": {"Value": {"Ref": "SiteBucket"}},
            "ContentBucket": {"Value": {"Ref": "ContentBucket"}},
            "DeployBucket": {"Value": {"Ref": "DeployBucket"}},
            "WebClientId": {"Value": {"Ref": "WebClient"}},
            "StateTable": {"Value": {"Ref": "StateTable"}},
            "QueueWorker": {"Condition": has_worker, "Value": {"Ref": "WorkerFunction"}},
            "SignInDomain": {"Value": {"Fn::Sub": "https://dense-reader-${AWS::AccountId}.auth.${AWS::Region}.amazoncognito.com"}},
        },
    }
