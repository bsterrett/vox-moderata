# Create only the AWS builder roles

Use [create_aws_builder_roles.py](../tools/create_aws_builder_roles.py) in an
administrator AWS CloudShell session. It is standalone and creates **IAM roles
and policies only**. The owner explicitly narrowed the request on 2026-11-14 and
confirmed that the earlier foundation command had not been run.

Setup completed on 2026-11-14. The administrator's CloudShell run reported all
three roles configured, no IAM Access Analyzer findings, and 25 successful
identity-policy simulations. The local `dense-reader-builder` profile was then
configured and its role assumption verified. No hosting resources were created.
The source identity retains its narrow access; administrator IAM reads are not
required for routine local assumption.

## Verified local access

- Direct source-profile assumption and assumption through the saved
  `dense-reader-builder` profile both succeeded.
- Polly `DescribeVoices` in `us-west-2` and CloudFormation `ValidateTemplate`
  succeeded. Neither operation creates speech or infrastructure.
- IAM role listing, CloudFront distribution listing, Polly voice lookup in
  `us-east-1`, and direct assumption of the deployment role were denied as expected.
- The builder profile was appended to ignored `.aws/config`, preserving the
  Polly profile. No temporary credentials were stored or displayed.

Generated-ID service grants remain deferred. These checks establish usable local
access and sampled restrictions, not complete end-to-end deployment validation.
Local agents select profile `dense-reader-builder` with `AWS_CONFIG_FILE` pointing
to this repository's `.aws/config`, as shown in `.env.example`.

## Exact changes

- Create `DenseReaderBuilderRole`, trusting only the verified existing source
  IAM user, with a one-hour maximum session.
- Create `DenseReaderDeploymentRole`, trusting only CloudFormation.
- Create `DenseReaderApiRuntimeRole`, trusting only Lambda.
- Create `DenseReaderQueueWorkerRole`, trusting only Lambda (since 2026-12-28).
- Attach each role's scoped inline permissions.
- Add `DenseReaderBuilderAssumeRole` to the existing source user. It permits
  assumption of the builder role only and preserves existing policies, including
  the Polly role grant.

No CloudFormation stack, S3 bucket, CloudFront distribution, origin access control,
HTTP API, Cognito pool, Lambda function, DynamoDB table, user, access key, or
application is created. The script makes no speech calls and sends no email.
Its only AWS clients are STS, IAM, and IAM Access Analyzer.

## What the initial policies permit

The builder can request creation/update of `dense-reader-dev` through the fixed
deployment role, publish code and document objects to exact project bucket names,
call Polly in `us-west-2` within separately authorized spending allowances, and
read the project's logs. The deployment role can create the three specifically
named buckets, the one named API Lambda, and the one named state table, and
manage their configuration. The API runtime role can read published content,
save position, and write its own logs.

These grants do not create those resources. Neither the builder nor deployment
role can change IAM policies or trust, create users/access keys, or pass unrelated
roles. Account-level administration and unrelated project resources are excluded.

**CloudFront, API Gateway, and Cognito permissions are initially omitted.** Their
generated resource IDs do not exist yet, so exact-ID grants cannot be filled in.
This is a staged access setup, not a claim that the complete hosted stack can
already be provisioned unattended. When hosting is deliberately provisioned,
an administrator can supply the actual IDs and apply a reviewed policy update.
No account-wide creation/tagging grant is substituted for those missing IDs.

## CloudShell steps

1. Sign in to the intended AWS account with an administrator identity and open
   [CloudShell in Oregon](https://us-west-2.console.aws.amazon.com/cloudshell/home?region=us-west-2).
2. Select **Actions → Upload file** and upload the **new**
   `tools/create_aws_builder_roles.py`. Do not use the earlier
   `bootstrap_aws_builder.py` command; that draft has been removed from the project.
3. Verify the account ID and run the IAM-only script:

```bash
aws sts get-caller-identity --query Account --output text
python3 create_aws_builder_roles.py --account-id ACCOUNT_ID --source-user codex-bootstrap --apply
```

Replace `ACCOUNT_ID` with the intended 12-digit account. CloudShell includes
Python and boto3 ([AWS software inventory](https://docs.aws.amazon.com/cloudshell/latest/userguide/vm-specs.html));
there is no dependency install or repository clone.

The script verifies the account and source user, refuses unrelated same-name
roles/policies, validates policies using IAM Access Analyzer, and runs allowed
and denied identity-policy simulations **before any writes**. Errors and security
warnings stop setup. It reads back installed trust and grants, checks the source
identity's effective AssumeRole permission, and prints:

```text
SETUP_COMPLETE: arn:aws:iam::...:role/DenseReaderBuilderRole
```

Return that line to the local agent. If it reports `SETUP_STOPPED`, return the
error text. No credentials are printed or saved; do not copy environment
variables or tokens into chat. Reports and a local profile fragment go into
`aws-role-setup/`. A failed run never deletes resources or silently overwrites
unrelated policies. An unchanged rerun is safe; it also fills missing policies
on roles created by a partially completed run. IAM propagation can briefly delay
effective access, so a failed check may need a later rerun.

## Optional review before applying

Omit `--apply` to render JSON policies and the trust/profile information without
making any AWS calls. Locally, use an ignored output directory:

```powershell
.venv/Scripts/python.exe tools/create_aws_builder_roles.py `
  --account-id ACCOUNT_ID --output-dir tmp/aws-role-review
```

The builder, deployment, and runtime policy files contain only populated grants;
there are no fake resource IDs or broad fallback permissions. Keep rendered
account-specific output out of version control.

## Bind generated IDs later

After the corresponding resources exist, prepare a JSON object containing any
of `DistributionId`, `OriginAccessControlId`, `HttpApiId`, and `UserPoolId`.
Only actual IDs in this account/region are appropriate; wildcard and ARN strings
are rejected. Render and review the proposed policies first, then an administrator
may run:

```bash
python3 create_aws_builder_roles.py --account-id ACCOUNT_ID --bindings-json bindings.json --apply --update-existing
```

The default refuses to change an existing differing policy. `--update-existing`
is an explicit instruction to apply the reviewed policy changes; keep all intended
bindings in the file so existing grants are not accidentally removed. This updates
only roles owned by this script and never changes their trust or other policies.

## Role updates

- **2026-11-15, foundation binding.** The owner ran
  [provision_aws_foundation.py](../tools/provision_aws_foundation.py) (see
  [aws-foundation-setup.md](aws-foundation-setup.md)), which bound all four
  generated IDs. Policy validation reported no findings and 25 simulations passed.
- **2026-11-15, first application deployment.** CloudFormation tags API Gateway
  stages when it creates them, which the deployment role could not do. The owner
  asked that role limits blocking development be corrected rather than worked
  around. The roles now allow:
  - the deployment role to perform any API Gateway action on the bound HTTP
    API's sub-resources (stages, routes, integrations, authorizers). API Gateway
    checks an unpublished `apigateway:TagResource` action when CloudFormation
    tags a new stage, and IAM policy validation rejects that name, so this one
    statement uses a wildcard action limited to that API. The API itself stays
    limited to read and update;
  - the deployment role to use Lambda's runtime-management, recursion, and
    code-signing configuration actions on the one API function, which
    CloudFormation's Lambda handler uses;
  - the builder to read CloudFormation resource-type schemas
    (`cloudformation:DescribeType`, read-only, `us-west-2`), which list the
    exact permissions each resource handler needs.

- **2026-11-15, notes and resume.** The table is renamed to
  `dense-reader-dev-state` and holds the owner's position and notes. The API role
  may also query it and delete items (notes); the builder may read it (`GetItem`,
  `Query`) to export notes; the deployment role gains the three read-only table
  checks CloudFormation's DynamoDB handler makes (contributor insights, Kinesis
  streaming destination, resource policy). The foundation's API now accepts
  `POST`, `PATCH`, and `DELETE` from the reader. Both changes are applied by
  rerunning `provision_aws_foundation.py`, which also rebinds the roles.

  Apply a roles-only update like this in CloudShell after uploading the new script
  (remove the old copy first; CloudShell will not overwrite a file):

  ```bash
  python3 create_aws_builder_roles.py --account-id ACCOUNT_ID \
    --bindings-json dense-reader-foundation/bindings.json --apply --update-existing
  ```

- **2026-11-17, processing queue.** The builder may put items in the state table
  only when their partition key is `QUEUE` (the condition also requires the key
  to be present), so the queue worker on the owner's computer can record its
  progress. 34 simulations, including a refused write to a document's partition
  and a refused delete. No other role changes. Applied by the owner the same day;
  a live check showed a write to the `QUEUE` partition reaching DynamoDB's
  condition check and one to a document's partition refused, with nothing stored.

- **2026-12-28, cloud queue worker.** Adds a fourth role,
  `DenseReaderQueueWorkerRole`, for the cloud worker: the state table's `QUEUE`
  partition, published documents and `work/` files, Polly in `us-west-2`, GPT-6 Luna,
  and its own logs, with no deletion. The builder may call GPT-6 Luna, and may read
  `work/` and the worker's logs. The deployment role may pass the worker role to
  Lambda and manage the worker function and its five-minute schedule by exact name.
  The API role is unchanged. Applied by the owner the same day with the roles-only
  command above: policy validation reported no findings and 70 simulations passed. A
  live check showed the builder listing `work/` and refused an ungranted prefix, and,
  once the owner had accepted the model's licence, the builder called GPT-6 Luna. The
  deployment role then created the worker and its schedule, and the worker's first
  scheduled run read the queue. Its other grants are untested until it prepares a
  source ([Turning it on](queue-without-the-computer.md#turning-it-on)).

## Verification limits

Local tests cover the permission boundaries, absence of hosting calls, wrong-account
and collision handling, partial/unchanged reruns, and rejection of unsafe IDs.
IAM actions and condition/resource support are checked against AWS's public service
authorization metadata. The administrator reported successful AWS policy
validation/simulation and creation; local role assumption and the read-only
checks above were independently verified afterward.

End-to-end deployment remains a separate verification step when hosting is
provisioned. A policy simulation is not proof of all service dependencies,
resource policies, or organization-level restrictions.
