import importlib.util
import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


foundation = _load("provision_aws_foundation")
roles = _load("create_aws_builder_roles")
add_reader = _load("add_reader")
migrate = _load("migrate_reading_state")
ACCOUNT = "123456789012"
POOL = "us-west-2_AbCdEf123"
OWNER_SUB = "11111111-2222-3333-4444-555555555555"


class FakeCognito:
    def __init__(self) -> None:
        self.users: list[dict] = []
        self.calls: list[dict] = []

    def list_users(self, UserPoolId, Filter):  # noqa: N803 - boto3 names
        email = Filter.split('"')[1]
        return {"Users": [user for user in self.users if user["email"] == email]}

    def admin_create_user(self, **request):
        from botocore.exceptions import ClientError

        # Like the real pool, which signs in by email: every call names the user by email.
        if "@" not in request["Username"]:
            raise ClientError({"Error": {"Code": "InvalidParameterException",
                                         "Message": "Username should be an email."}}, "AdminCreateUser")
        self.calls.append(request)
        if request["MessageAction"] == "RESEND":
            return {"User": {}}
        user = {"Username": "internal-name", "email": request["Username"], "UserStatus": "FORCE_CHANGE_PASSWORD",
                "Attributes": [{"Name": "sub", "Value": "99999999-8888-7777-6666-555555555555"}]}
        self.users.append(user)
        return {"User": user}


def test_readers_are_created_silently_then_invited(capsys) -> None:
    cognito = FakeCognito()
    arguments = ["--user-pool-id", POOL, "--email", "reader@example.org"]
    assert add_reader.main(["create", *arguments], cognito=cognito) == 0
    assert "READER_SUB 99999999-8888-7777-6666-555555555555" in capsys.readouterr().out
    assert cognito.calls[0]["MessageAction"] == "SUPPRESS"  # no email until the API knows the reader
    add_reader.main(["create", *arguments], cognito=cognito)
    assert len(cognito.calls) == 1 and "already exists" in capsys.readouterr().out

    add_reader.main(["invite", *arguments], cognito=cognito)
    assert cognito.calls[-1] == {"UserPoolId": POOL, "Username": "reader@example.org", "MessageAction": "RESEND",
                                 "DesiredDeliveryMediums": ["EMAIL"]}
    cognito.users[0]["UserStatus"] = "CONFIRMED"
    add_reader.main(["invite", *arguments], cognito=cognito)
    assert len(cognito.calls) == 2 and "nothing was sent" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        add_reader.main(["create", "--user-pool-id", POOL, "--email", 'a"b@example.org'], cognito=cognito)


class FakeStateTable:
    def __init__(self, items) -> None:
        self.items = {(item["pk"], item["sk"]): item for item in items}

    def scan(self, FilterExpression, ExclusiveStartKey=None, ConsistentRead=False):  # noqa: N803 - boto3 names
        return {"Items": [dict(item) for (pk, _), item in sorted(self.items.items()) if pk.startswith("DOC#")]}

    def get_item(self, Key, ConsistentRead=False):
        return {"Item": self.items.get((Key["pk"], Key["sk"]))}

    def put_item(self, Item, ConditionExpression, ExpressionAttributeNames=None, ExpressionAttributeValues=None):  # noqa: N803
        from botocore.exceptions import ClientError

        key = (Item["pk"], Item["sk"])
        value = (ExpressionAttributeValues or {}).get(":old")
        field = (ExpressionAttributeNames or {}).get("#v")
        if key in self.items and (value is None or self.items[key].get(field, value) >= value):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.items[key] = Item


def test_reading_state_is_copied_once_and_the_originals_kept(capsys) -> None:
    pytest.importorskip("boto3")
    table = FakeStateTable([
        {"pk": "DOC#paper", "sk": "POSITION", "revision": 7},
        {"pk": "DOC#paper", "sk": "NOTE#01", "text": "Old note"},
        {"pk": "QUEUE", "sk": "ITEM#01", "status": "published"},
    ])
    assert migrate.main(["--owner-sub", OWNER_SUB], table=table) == 0
    assert "Would copy 1 positions and 1 notes" in capsys.readouterr().out and len(table.items) == 3

    # A position the new API already saved is newer and is not overwritten.
    table.items[(f"USER#{OWNER_SUB}#DOC#paper", "POSITION")] = {"pk": f"USER#{OWNER_SUB}#DOC#paper", "sk": "POSITION",
                                                                "revision": 8}
    migrate.main(["--owner-sub", OWNER_SUB, "--apply"], table=table)
    output = capsys.readouterr().out
    assert "Copied 0 positions and 1 notes; 1 were already copied" in output and "MIGRATION_COMPLETE" in output
    assert table.items[(f"USER#{OWNER_SUB}#DOC#paper", "POSITION")]["revision"] == 8
    assert table.items[(f"USER#{OWNER_SUB}#DOC#paper", "NOTE#01")]["text"] == "Old note"
    assert ("DOC#paper", "POSITION") in table.items and ("DOC#paper", "NOTE#01") in table.items
    # A completed cutover preserves a later deliberate deletion on admin reruns, too.
    receipt = {"pk": "QUEUE", "sk": f"MIGRATION#{OWNER_SUB}#DOC#paper", "digest": "verified"}
    table.items[receipt["pk"], receipt["sk"]] = receipt
    del table.items[f"USER#{OWNER_SUB}#DOC#paper", "NOTE#01"]
    migrate.main(["--owner-sub", OWNER_SUB, "--apply"], table=table)
    assert (f"USER#{OWNER_SUB}#DOC#paper", "NOTE#01") not in table.items
    with pytest.raises(SystemExit):
        migrate.main(["--owner-sub", "not-a-sub"], table=table)


def test_foundation_creates_only_generated_id_resources() -> None:
    resources = foundation.template()["Resources"]
    assert sorted(resource["Type"] for resource in resources.values()) == [
        "AWS::ApiGatewayV2::Api",
        "AWS::CloudFront::Distribution",
        "AWS::CloudFront::OriginAccessControl",
        "AWS::Cognito::UserPool",
    ]
    assert set(foundation.template()["Outputs"]) >= set(foundation.BINDING_KEYS)


def test_foundation_keeps_the_site_private_and_sign_up_closed() -> None:
    resources = foundation.template()["Resources"]
    config = resources["Distribution"]["Properties"]["DistributionConfig"]
    [origin] = config["Origins"]
    assert origin["DomainName"]["Fn::Sub"].startswith("dense-reader-dev-${AWS::AccountId}-site.s3.")
    assert origin["OriginAccessControlId"] == {"Fn::GetAtt": ["SiteOriginAccessControl", "Id"]}
    assert config["DefaultCacheBehavior"]["ViewerProtocolPolicy"] == "redirect-to-https"

    cors = resources["HttpApi"]["Properties"]["CorsConfiguration"]
    assert cors["AllowOrigins"] == [{"Fn::Sub": "https://${Distribution.DomainName}"}]

    pool = resources["OwnerPool"]
    assert pool["Properties"]["AdminCreateUserConfig"] == {"AllowAdminCreateUserOnly": True}
    assert pool["Properties"]["DeletionProtection"] == "ACTIVE"
    assert pool["DeletionPolicy"] == "Retain"


def test_review_mode_makes_no_aws_calls(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setitem(sys.modules, "boto3", None)  # importing boto3 would fail
    assert foundation.main(["--account-id", ACCOUNT, "--output-dir", str(tmp_path)]) == 0
    written = json.loads((tmp_path / "foundation-template.json").read_text(encoding="utf-8"))
    assert written == foundation.template()
    assert "No AWS calls made" in capsys.readouterr().out


def test_apply_requires_both_email_addresses(tmp_path) -> None:
    with pytest.raises(SystemExit):
        foundation.main(["--account-id", ACCOUNT, "--output-dir", str(tmp_path), "--apply"])
    with pytest.raises(SystemExit):
        foundation.main(["--account-id", ACCOUNT, "--owner-email", "not-an-address", "--output-dir", str(tmp_path)])


def test_role_policies_fit_iam_limits_with_every_binding() -> None:
    bindings = {
        "DistributionId": "E2EXAMPLE12345",
        "OriginAccessControlId": "E3EXAMPLE67890",
        "HttpApiId": "abc123defg",
        "UserPoolId": "us-west-2_AbCdEf123",
    }
    policies = roles.identity_policies(ACCOUNT, bindings)
    sids = {statement["Sid"] for document in policies.values() for statement in document["Statement"]}
    assert {"RefreshSite", "ManageExistingDistribution", "ManageApiChildren", "ManageOwnerAuthenticationConfiguration"} <= sids
