# Create the hosting foundation (one administrator session)

The project roles cannot create resources whose IDs AWS generates. Run
[provision_aws_foundation.py](../tools/provision_aws_foundation.py) once in an
administrator AWS CloudShell session. The decision log entry “Start the hosted
version with the phone test” records why. After this, local agents build
everything else through the `dense-reader-dev` stack and the builder role.

## What it does

With `--apply`, it:

1. Creates the CloudFormation stack `dense-reader-foundation`, with termination
   protection, containing:
   - a CloudFront distribution and origin access control for the private site
     bucket that the application stack creates later;
   - an empty HTTP API that accepts browser calls only from that distribution's
     address;
   - a Cognito user pool for the owner, with self-registration disabled and
     deletion protection on. Readers the owner invites are added later with
     [`add_reader.py`](../tools/add_reader.py); see
     [invite-a-reader.md](invite-a-reader.md).
2. Creates your login in that pool. Cognito emails you a temporary password; it
   never passes through the script, the terminal, or the agent.
3. Creates two monthly AWS Budgets alerts, at USD 10 and USD 50, emailed when
   actual or forecast spending passes them. They cover the whole account, not
   just this project, and they warn rather than stop spending. AWS charges a few
   cents a day per budget beyond the first two in an account.
4. Rebinds the three project roles to the new IDs by running
   `create_aws_builder_roles.py --bindings-json … --apply --update-existing`.
   That script's policy validation and simulations run again before any change.

Without `--apply`, it writes the template for review and makes no AWS calls.

## Steps

1. Sign in with an administrator identity and open
   [CloudShell in Oregon](https://us-west-2.console.aws.amazon.com/cloudshell/home?region=us-west-2).
2. Select **Actions → Upload file** and upload both
   `tools/provision_aws_foundation.py` and `tools/create_aws_builder_roles.py`
   from this repository. The second is unchanged; upload it again in case the
   earlier copy is gone.
3. Run, replacing the placeholders:

   ```bash
   python3 provision_aws_foundation.py --account-id ACCOUNT_ID \
     --owner-email YOUR_EMAIL --alert-email YOUR_EMAIL --apply
   ```

   CloudFront takes several minutes. The script ends with a line starting
   `FOUNDATION_COMPLETE`, followed by resource IDs, the site address, and your
   login's user ID. None of these are secrets; return that line to the agent.
   If it prints `FOUNDATION_STOPPED`, return the error instead.
4. Keep the Cognito email. You use the temporary password at your first sign-in
   to the reader, where you choose your own.

A rerun is also how later changes to the foundation template or the role
policies are applied (upload both scripts again first). A rerun is safe: it updates the stack only if the template changed, does not
create a second login or send another email, and leaves existing budgets alone.
Outputs are written to `dense-reader-foundation/` in your CloudShell home.
