# Local agent builder role design

Use a separate `DenseReaderBuilderRole` for local agents. The owner explicitly
selected permission to **provision and change this project's infrastructure**,
as well as publish code and locally prepared documents. Keep
`DenseReaderPollyTestRole` for the listening experiment. Use profile
`dense-reader-builder` and one-hour sessions.

Status: first-pass design, 2026-11-14. No role has been created. The
[hosted-version design](first-hosted-version.md) supplies the service inventory.
The trust, source-permission, and profile templates are included; complete
builder, deployment, and runtime policies must be compiled against the actual
infrastructure template. The matrix below is a permission specification, not an
attachable policy.

## Existing access

The local `codex-bootstrap` source profile authenticated successfully with STS.
AWS denied `GetRole`, `ListRolePolicies`, and `ListAttachedRolePolicies` on the
Polly role. That establishes that inspection is not permitted, not whether
`CreateRole` is permitted. The Polly role's operations are documented locally,
not newly verified from IAM.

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

An administrator bootstrap creates these three roles and the deployment-artifact
bucket required before the application stack exists. The application stack
creates the site, private library, authentication, API, and state resources using
the existing runtime role; it contains no IAM resources. Agents can then apply
routine infrastructure changes without administrator intervention.

The builder trusts exactly the local source principal verified by STS. It can
pass only `DenseReaderDeploymentRole` to `cloudformation.amazonaws.com`.
The deployment role trusts CloudFormation and can pass only
`DenseReaderApiRuntimeRole` to `lambda.amazonaws.com`. The runtime role trusts
Lambda. Neither builder nor deployment role can create users/keys/roles, change
trust, attach policies, modify its own grants, or directly assume another role.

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
| Provision and change hosting | CloudFormation create/update, change-set create/describe/execute/delete, stack/template/resource reads, cancellation and rollback | Exact application stack names in `us-west-2`; require the deployment role with `cloudformation:RoleARN` where supported |
| Validate templates | Required validation/template-summary APIs | Only the unscoped validation actions AWS requires |
| Delegate provisioning | `iam:PassRole` | Exact deployment role; passed only to CloudFormation |
| Publish code | S3 list/location/get/put and required multipart operations | Exact site bucket and deployment `releases/` prefix |
| Publish/unpublish library | S3 list/get/put/delete for manifests, catalog, and bundle objects | Exact private content bucket and defined prefixes; no other buckets |
| Local speech | `polly:SynthesizeSpeech`, `polly:DescribeVoices` | `Resource: "*"`, requested region `us-west-2`; caller-enforced estimates and spending allowances |
| Refresh web assets | CloudFront invalidations/status reads | Project distribution only |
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
`dense-reader-dev-progress`. Regional resources belong in `us-west-2`; CloudFront
and IAM are global, so a blanket regional deny would be inappropriate.

| Service | Infrastructure it may manage | Boundary |
| --- | --- | --- |
| S3 | Site/content buckets, encryption, public-access block, ownership, CORS, lifecycle, versioning, required policies | Exact project bucket names; no account-level controls |
| CloudFront | Application distribution, origin access control, HTTPS/cache configuration | Project distribution and exact OAC ID; AWS hostname and managed cache policies |
| Cognito | Owner user pool, public app client, hosted domain, scopes | Project pool only; no identity pool or SMS role |
| API Gateway | HTTP API, JWT authorizer, integrations, routes, stages | Project API and descendants; no account-wide API settings |
| Lambda | API function, versions, alias, concurrency and invocation policy | One named function; API Gateway invocation restricted to the actual source API |
| DynamoDB | Progress table, recovery settings and tags | Exact table and supported backup resources; no item access for provisioning |
| CloudWatch | Log group/retention and alarms | Exact project log-group/alarm names |
| IAM | Read/pass runtime role | Exact runtime-role ARN; pass only to Lambda; no IAM mutation |

Use `DeletionPolicy` and `UpdateReplacePolicy` retention for persistent resources.
Keep the bootstrap stack and roles outside the builder's stack permissions.
Do not store credentials in CloudFormation parameters, outputs, or templates.
Resource-policy checks must enforce private S3 access and scoped Lambda invocation;
the ability to change the application's policies is trusted infrastructure power.

### Resources with generated IDs

CloudFront, Cognito, and API Gateway IDs cannot be constrained by a friendly name
prefix. For operations with supported create-time tags, require
`Project=dense-reader` and `Environment=dev`, then constrain updates to those
resource tags. Do not permit unrestricted tagging that can claim unrelated
resources. Verify dependent tagging permissions as well as the create action.

Where tag-based isolation is unavailable, allocate the resource in the initial
administrator bootstrap, pin its actual ARN, and delegate ongoing changes to that
resource. CloudFront origin access control needs this treatment. Verify HTTP API
descendant authorization rather than assuming REST API tag inheritance applies;
pin the actual API ID if needed. If an identifier is allocated outside the app
stack, import it into the app stack before subsequent stack-managed updates so
two stacks do not compete to own it.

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
progress table, plus log-stream creation and log-event writes in its own
precreated log group. Add Query only if the chosen access pattern actually needs
it. Cognito JWT authorization does not require user-pool administration by the API.

It receives no Polly, IAM, CloudFormation, or secret-management permissions.
LLM invocation, ECS/Fargate, EC2/VPC, SQS, ECR, CodeBuild, Route 53/domain purchase,
and custom KMS keys are outside every role's initial scope.

## Concrete handoff and validation

Included templates:

- [Builder trust](../config/aws-builder-trust.example.json): exactly the verified
  source principal, not the whole AWS account.
- [Source permission](../config/aws-builder-source-policy.example.json): only
  `sts:AssumeRole` on the new builder role; preserve existing unrelated grants.
- [Local profile](../config/aws-builder-profile.example): append to ignored
  `.aws/config`, preserving the Polly profile.

Before creating the role, prepare the bootstrap and application templates, compile
the three identity policies, and fill every placeholder with verified IDs. Run
IAM Access Analyzer policy validation and inspect effective grants. Simulate both
allowed and denied operations; simulation alone does not prove resource-policy
behavior. Set builder sessions to 3,600 seconds and recognizable per-agent names.

Using the builder role, prove a synthetic application stack can be created,
updated, and rolled back; code and a synthetic private bundle can be published;
and logs can be read. Prove IAM mutation, passing unrelated roles, changing
unrelated services, and direct private-data access by unsigned readers fail.
Use a policy simulator for speech permissions unless a paid smoke test is within
an explicitly authorized allowance. Record the actual results before claiming
the role is ready for unattended agents.

No new IAM role, grant, policy simulation, paid synthesis, or hosting deployment
was performed during this design pass. The successful AWS action was a read-only
STS identity check; IAM inspection returned AccessDenied.

## Cost and recovery implications

Provisioning authority can create billable resources and alter resource limits.
IAM cannot enforce a general monthly dollar ceiling. The owner's initial
USD 50/month target is for planning and alerts. Budget alerts, finite
resource limits, cached local synthesis, explicit cost allowances, and agent
instructions work together; they do not create an absolute AWS bill cap.

Release manifests record the source commit, Lambda version, static asset version,
and published bundle revisions. Rollback restores code and catalog pointers
without deleting the library or progress table. Application artifact versions
must remain readable across the rollback window. Teardown and permanent data
purge are separate operations from a normal release.
