# Cloud speech test authentication

The separate [builder-role design](aws-builder-role.md) and
[CloudShell setup](aws-builder-setup.md) cover provisioning the first hosted
application and publishing locally prepared documents. The builder role has been
created and local assumption verified, and the hosted reader has been
provisioned with it ([foundation setup](aws-foundation-setup.md)). It does not
rename or broaden the Polly test role below. Whole-document synthesis for the
hosted reader uses the builder profile and a spend ledger against the USD 5
allowance recorded on 2026-11-15.

## Current state

- A local source AWS profile authenticates successfully.
- Its IAM principal can assume the dedicated role
  `DenseReaderPollyTestRole`; it does not need direct Polly permissions.
- The role's inline policy, `DenseReaderPollyListeningTest`, permits only
  `polly:DescribeVoices` and `polly:SynthesizeSpeech`.
- Google Cloud has no CLI, Application Default Credentials, or local account
  configuration on this workstation.
- The authorized Polly sample has been generated and cached. Its worst-case
  list-price estimate was USD 0.078464, below the USD 1.00 cap.

## AWS role configuration

The role is configured locally in `.aws/config` at the project root, which is
ignored by version control and kept apart from the disposable `runs/` output. A
safe template is committed at
[`config/aws-role-profile.example`](../config/aws-role-profile.example):

```ini
[profile dense-reader-polly]
role_arn = arn:aws:iam::ACCOUNT_ID:role/DenseReaderPollyTestRole
source_profile = dense-reader-source
region = us-west-2
role_session_name = dense-reader-polly-test
duration_seconds = 3600
```

The role trust policy allows only the intended bootstrap IAM principal to call
`sts:AssumeRole`. The role permission policy is the contents of
[`config/aws-polly-test-policy.json`](../config/aws-polly-test-policy.json) and
permits only:

- `polly:DescribeVoices`
- `polly:SynthesizeSpeech`

Both use `Resource: "*"` because these Polly API operations do not support
resource-level IAM restrictions. The local adapter separately enforces a caller-
supplied cost cap before contacting Polly.

`synthesize-polly-sample` uses the `dense-reader-polly` profile by default. The
completed execution can be reproduced with:

```powershell
$env:AWS_CONFIG_FILE = Join-Path (Get-Location) '.aws\config'
uv run dense-reader synthesize-polly-sample `
  --profile dense-reader-polly `
  --region us-west-2 `
  --voice Joanna `
  --include-speech-marks `
  --max-cost-usd 1 `
  --execute
```

The first run made 40 provider requests: audio and Speech Marks for each of 20
items. It submitted 4,904 characters across the two passes, for an estimated
list-price cost of USD 0.078464. Outputs are cached by provider, engine, region,
voice, settings, and spoken text. The verified rerun made zero synthesis
requests and added USD 0.00 to the estimate.

A later narration-preparation comparison submitted only four changed stress
cases. Its eight audio/Speech-Marks requests contained 1,136 characters across
both passes, for an additional USD 0.018176 estimate. Total estimated Polly usage
for the project is therefore USD 0.096640 before any free tier or credits.

The role and its inline policy can be deleted after the experiment if no further
Polly tests are wanted. Removing the role is preferable to granting equivalent
permissions directly to the long-lived IAM user.

## Google Cloud: optional later setup

Google Cloud is not required to complete the first AWS comparison. Adding the
Chirp 3 HD comparator would require user-owned setup:

1. Create or select a Google Cloud project.
2. Attach a billing account and enable the Cloud Text-to-Speech API.
3. Install the Google Cloud CLI.
4. Run `gcloud auth application-default login` in an interactive browser flow.
5. Grant the authenticated principal permission to use Cloud Text-to-Speech.

Because no personal Google Cloud configuration currently exists here, doing this
before hearing the Polly result adds account and billing work without yet showing
that a second engine is necessary.
