# Invite a reader (one administrator session)

The project roles cannot create Cognito logins or rewrite the owner's reading
state, so inviting a reader needs one AWS CloudShell session with administrator
credentials, at the same time as an agent deploys from the computer. The decision
log entry “Let invited readers use the hosted reader, starting with one friend”
records why and what readers get.

The first visit also moves the owner's positions and notes to the per-reader
layout that the new API reads. Later invitations skip that step.

The reader's email address is typed only into CloudShell. Nothing in the project
stores it; the project knows the reader by their Cognito user ID and a short
label, such as `R1`.

## Steps

The owner works in CloudShell; the agent works on the computer. Do them in this
order. For the initial cutover, close the owner's reader on all devices before
step 4 and keep it closed until the new API is deployed in step 5.

1. **Owner:** sign in with an administrator identity, open
   [CloudShell in Oregon](https://us-west-2.console.aws.amazon.com/cloudshell/home?region=us-west-2),
   and use **Actions → Upload file** to upload
   [`tools/add_reader.py`](../tools/add_reader.py) and, for the first visit,
   [`tools/migrate_reading_state.py`](../tools/migrate_reading_state.py).
   The agent supplies the user pool ID and the owner's user ID from
   `.aws/dense-reader-hosting.json`; neither is a secret.
2. **Owner:** create the reader's login. No email is sent yet:

   ```bash
   python3 add_reader.py create --user-pool-id USER_POOL_ID --email READER_EMAIL
   ```

   Return the `READER_SUB …` line to the agent.
3. **Agent:** add the reader to the ignored settings file, as
   `"Readers": {"<reader sub>": "R1"}`.
4. **Owner, first visit only:** check, then copy, the owner's positions and
   notes. The script fills missing items and updates older copies. It preserves
   newer reading state and leaves the originals for rollback.

   ```bash
   python3 migrate_reading_state.py --owner-sub OWNER_SUB
   python3 migrate_reading_state.py --owner-sub OWNER_SUB --apply
   ```

   It ends with `MIGRATION_COMPLETE`.
5. **Agent:** run `hosting-deploy` and `publish-site`. (`hosting-deploy` refuses
   deployment if a legacy note or position lacks an equal or newer copy. It
   records a migration receipt for each verified document. Later deploys and
   migration reruns preserve notes the owner subsequently deleted.) **Owner:** open the
   reader and check that your library, your place in a document, and your notes
   are all there.
6. **Owner:** send the invitation. Cognito emails a temporary password, valid for
   seven days; the reader chooses their own at first sign-in:

   ```bash
   python3 add_reader.py invite --user-pool-id USER_POOL_ID --email READER_EMAIL
   ```

   Run it again to send a new password if the first one expires.
7. **Owner:** send the reader the site address, which the Cognito email does not
   contain, and tell them:
   - their library starts empty; links they add are prepared when the owner's
     computer next processes the queue, and a paper someone else already has
     appears at once;
   - the owner can see the links they queue and their notes; the owner, and AI
     agents working on the app, read their Feedback notes; their research notes
     are exported only if they agree;
   - their documents go to AWS, Amazon Polly, and Claude;
   - what phone and browser they use, since only Chrome on Android has been
     tested.

Before setting `CloudWorker` to `"all"`, or running `process-queue --policy-provider
bedrock` on an invited reader's sources, the owner tells each reader what changes: a
document's title, headings, the opening words under each heading, and its formulas go
to OpenAI's GPT-6 Luna, run by AWS, instead of to Claude. AWS says it does not share
them with OpenAI, and keeps them (for up to 30 days) only if an automated abuse check
flags them.

For an installation already using per-reader state, run the deployment check
before rerunning the copy. If it reports missing items, compare them with the
owner first. A deletion made before the first migration receipt looks the same
as an interrupted copy.

## Undoing it

- **Remove a reader:** delete their entry from `Readers` and run
  `hosting-deploy`; the API then refuses them. Their login can be deleted in the
  Cognito console, and their reading state stays in the table until removed.
- **Roll back the API:** deploy the previous commit's code with
  `hosting-deploy`. It reads the owner's original items, which the copy left in
  place; anything saved under the new layout in between is not shown by it.
