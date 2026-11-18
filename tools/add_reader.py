"""Invite a reader to the hosted reader, from an administrator's AWS CloudShell session.

The project roles cannot create Cognito logins, so the owner runs this once per
reader (decision “Let invited readers use the hosted reader, starting with one
friend”). It has two steps, because the reader's user ID must be on the API's
list of readers before they first sign in:

1. ``create``: creates the login without sending any email, and prints the user
   ID. The owner's computer adds that ID to `Readers` in the ignored
   `.aws/dense-reader-hosting.json` and deploys the API.
2. ``invite``: has Cognito email the reader a temporary password, valid for seven
   days. The email does not contain the reader's address; send that separately.

The email address is typed here only; nothing in the project stores it.
"""
from __future__ import annotations

import argparse
import re
import sys

REGION = "us-west-2"
POOL_ID = re.compile(r"us-west-2_[A-Za-z0-9]+")
EMAIL = re.compile(r"[^@\s\"]+@[^@\s\"]+\.[^@\s\"]+")


def find_user(cognito, pool_id: str, email: str) -> dict | None:
    users = cognito.list_users(UserPoolId=pool_id, Filter=f'email = "{email}"')["Users"]
    return users[0] if users else None


def user_sub(user: dict) -> str:
    return {item["Name"]: item["Value"] for item in user.get("Attributes", [])}["sub"]


def create(cognito, pool_id: str, email: str) -> str:
    """Create the login with no email sent; return its user ID."""
    user = find_user(cognito, pool_id, email)
    if user:
        print("This login already exists; nothing was changed.")
        return user_sub(user)
    user = cognito.admin_create_user(
        UserPoolId=pool_id,
        Username=email,
        UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
        MessageAction="SUPPRESS",
    )["User"]
    print("Login created; no email was sent.")
    return user_sub(user)


def invite(cognito, pool_id: str, email: str) -> None:
    """Send (or send again) the invitation with a new temporary password."""
    user = find_user(cognito, pool_id, email)
    if user is None:
        raise RuntimeError("No login has this email address; run the create step first")
    if user.get("UserStatus") != "FORCE_CHANGE_PASSWORD":
        print(f"This reader has already chosen a password ({user.get('UserStatus')}); nothing was sent.")
        return
    # The pool signs in by email, so Cognito wants the email here, not the internal user name.
    cognito.admin_create_user(UserPoolId=pool_id, Username=email, MessageAction="RESEND",
                              DesiredDeliveryMediums=["EMAIL"])
    print("Invitation sent: Cognito is emailing a temporary password, valid for seven days.")


def main(argv=None, *, cognito=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["create", "invite"])
    parser.add_argument("--user-pool-id", required=True, help="UserPoolId from the foundation outputs")
    parser.add_argument("--email", required=True, help="The reader's email address")
    args = parser.parse_args(argv)
    if not POOL_ID.fullmatch(args.user_pool_id):
        parser.error("--user-pool-id should look like us-west-2_AbCdEf123")
    if not EMAIL.fullmatch(args.email):
        parser.error("--email does not look like an email address")
    if cognito is None:
        import boto3

        cognito = boto3.client("cognito-idp", region_name=REGION)
    if args.step == "create":
        sub = create(cognito, args.user_pool_id, args.email)
        print(f"READER_SUB {sub}")
        print("Return that line to the agent; it is not a secret. Run the invite step after the API is deployed.")
    else:
        invite(cognito, args.user_pool_id, args.email)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"ADD_READER_STOPPED: {exc}", file=sys.stderr)
        raise SystemExit(1)
