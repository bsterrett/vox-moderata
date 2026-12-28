# Local agent builder role design

Use a separate `DenseReaderBuilderRole` for local agents. The owner explicitly
selected permission to **provision and change this project's infrastructure**,
as well as publish code and locally prepared documents. Keep
`DenseReaderPollyTestRole` for the listening experiment. Use profile
`dense-reader-builder` and one-hour sessions.

Status: IAM-only setup completed on 2026-11-14. The administrator created all three
roles; local role assumption and sampled allowed/denied operations passed. The
[setup guide](aws-builder-setup.md) records the results and reproducible CloudShell
steps. The [standalone script](../tools/create_aws_builder_roles.py) creates only
roles and IAM policies. Grants needing generated hosting-resource IDs remain
deferred; no hosting resources were created.

## Existing access

The local `codex-bootstrap` source profile authenticated successfully with STS.
AWS denied IAM role inspection and `GetUser` for the source identity, so the owner
ran setup in an administrator CloudShell session. The source identity can now
assume the builder role through the saved `dense-reader-builder` profile without
receiving administrator privileges. The existing Polly profile is preserved.

Use an authenticated administrator session for initial access setup; do not give
agents administrator credentials. Keep rendered policies and real account/resource
IDs in ignored `.aws/` files. Preserve the source identity's existing Polly
AssumeRole grant when adding the new grant.

## Recommended authority model

```mermaid
flowchart LR
    Local[Local source identity] -->|AssumeRole| Builder[DenseReaderBuilderRole]
    Builder -->|Project stack changes| CF[CloudFormation]
    CF -->|Assumes| Deploy[DenseReaderDeploymentRole]
    Deploy --> Infra[Project hosting infrastructure]
    Infra --> API[DenseReaderApiRuntimeRole]
    Builder --> Upload[Publish code and private bundles]
    Builder --> Polly[Bounded local Polly synthesis]
```

A fourth role, `DenseReaderQueueWorkerRole`, is for the cloud queue worker (written
2026-12-28, not applied yet); see “Queue worker permission specification”.

The administrator setup creates only these roles and a narrow source-user
AssumeRole grant. Hosting resources are provisioned separately. Initial policies
cover explicitly named project resources; grants for CloudFront, HTTP API, and
Cognito are omitted until their IDs can be supplied. An administrator must bind
those IDs before the role supports the complete hosted application. The future
application stack contains no IAM resources.

The builder trusts exactly the local source principal verified by STS. It can
pass only `DenseReaderDeploymentRole` to `cloudformation.amazonaws.com`.
The deployment role trusts CloudFormation and can pass only
`DenseReaderApiRuntimeRole` and `DenseReaderQueueWorkerRole` to
`lambda.amazonaws.com`. Those two roles trust Lambda. Neither builder nor deployment
role can create users/keys/roles, change trust, attach policies, modify its own
grants, or directly assume another role.

CloudFormation stack operators can use an attached service role's power even
without a fresh PassRole check. Therefore the deployment role itself must be
constrained; a stack-name prefix is not a resource boundary. See
[AWS service-role behavior](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/using-iam-servicerole.html)
and [least-privilege guidance](https://docs.aws.amazon.com/prescriptive-guidance/latest/least-privilege-cloudformation/best-practices-identity-based-policies.html).

Agents are trusted with this application's code and private documents. Replacing
API code also gives effective access to its runtime permissions. This boundary
protects unrelated account resources and IAM administration; it cannot guarantee
that deployed code preserves application data or that local code obeys a budget.

## Builder permission specification

| Capability | Operations | Restriction |
| --- | --- | --- |
| Provision and change hosting | CloudFormation create/update, change-set create/describe/execute/delete, stack/template/resource reads, cancellation and rollback | Only `dense-reader-dev` in `us-west-2`; require the deployment role with `cloudformation:RoleArn` where supported |
| Validate templates | Required validation/template-summary APIs | Only the unscoped validation actions AWS requires |
| Look up handler permissions | `cloudformation:DescribeType` | Read-only resource-type schemas in `us-west-2` |
| Delegate provisioning | `iam:PassRole` | Exact deployment role; passed only to CloudFormation |
| Publish code | S3 list/location/get/put and required multipart operations | Exact site bucket and deployment `releases/` prefix |
| Publish/unpublish library | S3 list/get/put/delete for manifests, catalog, and bundle objects | Exact private content bucket and defined prefixes; no other buckets |
| Local speech | `polly:SynthesizeSpeech`, `polly:DescribeVoices` | `Resource: "*"`, requested region `us-west-2`; caller-enforced estimates and spending allowances |
| Export notes and read the queue | DynamoDB `GetItem`, `Query` | Exact state table |
| Process the queue and keep the spend ledger | DynamoDB `PutItem` | Exact state table, only items whose partition key is `QUEUE` (`dynamodb:LeadingKeys`, which must be present) |
| Write narration policies | `bedrock:InvokeModel` | GPT-6 Luna only, through its US inference profile (not applied yet) |
| Diagnose the cloud worker | S3 list/get under `work/` | Exact private content bucket; read-only (not applied yet) |
| Refresh web assets | CloudFront invalidations/status reads | Deferred until an actual distribution ID is bound |
| Diagnose failures | CloudWatch log stream/event reads and relevant alarm reads | Project log groups and supported alarm scopes |

S3 object deletion is for explicit unpublishing and cleanup, not a broad recursive
sync with `--delete`. Keep object-version purge and whole-bucket deletion out of
the normal builder grant; a recovery lifecycle expires old versions. Publishing
uses a validated manifest, never a recursive upload of the repository or `runs/`.

Routine updates do not require `DeleteStack`; omit it from the initial builder
grant. The deployment role still needs selected service-level delete operations
for disposable resource replacement and rollback. Review change sets before
execution without adding a routine approval gate to already-authorized work.

Polly permission is useful because preparation remains local. It does not expand
the authorized speech budget. The old Polly role can remain available to existing
commands, and new publisher/synthesis commands select the builder profile
explicitly. Browser users never receive either role's credentials.

## Deployment role permission specification

Use account-qualified project names such as `dense-reader-dev-ACCOUNT_ID-site`,
`dense-reader-dev-ACCOUNT_ID-content`, and `dense-reader-dev-ACCOUNT_ID-deploy`.
Pin the API function to `dense-reader-dev-api` and the state table to
`dense-reader-dev-state` (reading position and notes; renamed from the planned
`dense-reader-dev-progress` on 2026-11-15). Regional resources belong in `us-west-2`; CloudFront
and IAM are global, so a blanket regional deny would be inappropriate.

| Service | Infrastructure it may manage | Boundary |
| --- | --- | --- |
| S3 | Create named site/content/deployment buckets and manage encryption, public-access block, ownership, CORS, lifecycle, versioning and policies; read deployment packages | Exact bucket names; creation in `us-west-2`; code reads only under deployment `releases/` |
| CloudFront | Configure existing application distribution and origin access control | Deferred until exact distribution/OAC IDs are bound |
| Cognito | Configure existing owner pool, public app client, hosted domain and scopes | Deferred until the pool ID is bound; no identity pool or SMS role |
| API Gateway | Configure existing HTTP API, authorizer, integrations, routes and stages, and tag them | Deferred until the API ID is bound; no account-wide settings |
| Lambda | API function, versions, alias, concurrency and invocation policy | One named function and API Gateway service principal; the application template must set the actual invocation source API |
| DynamoDB | Progress table, recovery settings and tags | Exact table and supported backup resources; no item access for provisioning |
| CloudWatch | Log group/retention and alarms | Exact project log-group/alarm names |
| Queue worker (not applied yet) | Worker function, its asynchronous-start limits and log group; EventBridge rule | One named function, which only EventBridge may be allowed to invoke; one named rule |
| IAM | Read/pass the API and worker roles | Exact role ARNs; pass only to Lambda; no IAM mutation |

Use `DeletionPolicy` and `UpdateReplacePolicy` retention for persistent resources.
The IAM-only setup creates no bootstrap stack. Keep the roles and any later
administrator-owned stack outside the builder's mutation permissions.
Do not store credentials in CloudFormation parameters, outputs, or templates.
Resource-policy checks must enforce private S3 access and scoped Lambda invocation;
the ability to change the application's policies is trusted infrastructure power.

### Resources with generated IDs

CloudFront, Cognito, and API Gateway IDs cannot be constrained by a friendly name
prefix. Following the owner's roles-only instruction, setup omits those grants
until actual IDs exist. Supply a reviewed `--bindings-json` file when they are
provisioned; an administrator can apply it with `--update-existing`. Tags label
the roles but are not the resource authorization boundary. Replacing a bound
resource requires an administrator to review and rebind the scope; ordinary
configuration updates do not. This intentionally defers full unattended hosting
provisioning rather than granting account-wide access to those services.

List unavoidable `Resource: "*"` operations individually with the reason and
supported conditions. An AccessDenied error does not justify adding service-wide
wildcards. The final policy must be checked against actual resource-provider API
calls for creation, updates, and rollback. References:
[CloudFormation](https://docs.aws.amazon.com/service-authorization/latest/reference/list_cloudformation.html),
[HTTP API management](https://docs.aws.amazon.com/service-authorization/latest/reference/list_apigatewayv2.html),
[CloudFront](https://docs.aws.amazon.com/service-authorization/latest/reference/list_cloudfront.html),
[Lambda](https://docs.aws.amazon.com/service-authorization/latest/reference/list_lambda.html),
and [Cognito](https://docs.aws.amazon.com/service-authorization/latest/reference/list_cognito-idp.html).

## API runtime permission specification

The API needs S3 `GetObject` for the library catalog, published manifests, and
bundle assets so it can return authorized data and sign GET URLs. It does not
need content writes, deletion, or bucket listing if catalog/manifest resolution
is explicit. It needs DynamoDB get and conditional put/update operations for the
state table, plus Query and DeleteItem for notes, and log-stream creation and log-event writes in its own
precreated log group. Add Query only if the chosen access pattern actually needs
it. Cognito JWT authorization does not require user-pool administration by the API.

It receives no Polly, IAM, CloudFormation, or secret-management permissions.

## Queue worker permission specification

The cloud queue worker ([queue-without-the-computer.md](queue-without-the-computer.md))
reads and writes only items whose partition key is `QUEUE` in the state table (queued
sources and the spend ledger), so it cannot reach readers' positions or notes. It
reads and writes the library catalog, document bundles, and `work/` files in the
content bucket, calls Polly in `us-west-2` and GPT-6 Luna, and writes its own logs. It
deletes nothing and has no IAM, CloudFormation, site, or code access.

LLM invocation by the API, or of any model other than GPT-6 Luna, ECS/Fargate,
EC2/VPC, SQS, ECR, CodeBuild, Route 53/domain purchase, and custom KMS keys are
outside every role's scope.

## Concrete handoff and validation

Included templates:

- [Builder trust](../config/aws-builder-trust.example.json): exactly the verified
  source principal, not the whole AWS account.
- [Source permission](../config/aws-builder-source-policy.example.json): only
  `sts:AssumeRole` on the new builder role; preserve existing unrelated grants.
- [Local profile](../config/aws-builder-profile.example): append to ignored
  `.aws/config`, preserving the Polly profile.

The executable handoff is [aws-builder-setup.md](aws-builder-setup.md). It renders
IAM policies, runs IAM Access Analyzer and allow/deny simulations, and checks
installed trust, grants, session duration, and the source identity's effective
AssumeRole permission. Simulation alone does
not prove resource-policy behavior or every deployment-provider dependency.

Using the builder role after setup, prove a synthetic application change can be
applied and rolled back; code and a synthetic private bundle can be published;
and logs can be read. Prove IAM mutation, passing unrelated roles, changing
unrelated services, and direct private-data access by unsigned readers fail.
Use a policy simulator for speech permissions unless a paid smoke test is within
an explicitly authorized allowance. Record the actual results before claiming
the role is ready for unattended agents.

The administrator run reported no policy-validation findings and 25 passing
identity-policy simulations before creating the roles and grant. Local assumption,
free voice lookup, template validation, and four expected denial cases then
passed. No synthesis or hosting deployment was performed; provisioning tests
remain deferred. See [the verification record](aws-builder-setup.md#verified-local-access).

## Cost and recovery implications

Provisioning authority can create billable resources and alter resource limits.
IAM cannot enforce a general monthly dollar ceiling. The owner's initial
USD 50/month target is for planning and alerts. Budget alerts, finite
resource limits, cached local synthesis, explicit cost allowances, and agent
instructions work together; they do not create an absolute AWS bill cap.

Release manifests record the source commit, Lambda version, static asset version,
and published bundle revisions. Rollback restores code and catalog pointers
without deleting the library or state table. Application artifact versions
must remain readable across the rollback window. Teardown and permanent data
purge are separate operations from a normal release.
