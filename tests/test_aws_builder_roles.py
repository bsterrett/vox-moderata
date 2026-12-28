"""Safety and authorization boundaries for the administrator handoff."""
from __future__ import annotations

import fnmatch
import importlib.util
import json
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

SPEC = importlib.util.spec_from_file_location("bootstrap", Path(__file__).parents[1] / "tools/create_aws_builder_roles.py")
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)
ACCOUNT = "111122223333"
IDS = {"DistributionId": "EXAMPLEDISTRIBUTION", "OriginAccessControlId": "EXAMPLEOAC",
       "HttpApiId": "exampleapi", "UserPoolId": "us-west-2_Example123"}


def values(value):
    return value if isinstance(value, list) else [value]


def locally_allowed(document, action, resource, context):
    """Small evaluator for this generator's Allow/StringEquals/StringLike subset, plus
    ForAllValues:StringEquals and Null as AWS defines them (ForAllValues is true for a
    missing key, which is why the generator pairs it with Null).

    This is a regression check, not a replacement for AWS's policy simulator.
    """
    for item in document["Statement"]:
        assert item["Effect"] == "Allow"
        if not any(fnmatch.fnmatchcase(action.lower(), x.lower()) for x in values(item["Action"])):
            continue
        if not any(fnmatch.fnmatchcase(resource, x) for x in values(item["Resource"])):
            continue
        matches = True
        for operator, conditions in item.get("Condition", {}).items():
            assert operator in ("StringEquals", "StringLike", "ForAllValues:StringEquals", "Null")
            for key, expected in conditions.items():
                actual = context.get(key)
                options = values(expected)
                if operator == "Null":
                    matches &= (actual is None) == (expected == "true")
                    continue
                if operator == "ForAllValues:StringEquals":
                    matches &= all(value in options for value in values(actual or []))
                    continue
                matches &= actual is not None and any(
                    actual == option if operator == "StringEquals" else fnmatch.fnmatchcase(actual, option)
                    for option in options
                )
        if matches:
            return True
    return False


@pytest.mark.parametrize("role,action,resource,context,allowed", bootstrap.simulation_cases(ACCOUNT, IDS))
def test_permission_boundaries(role, action, resource, context, allowed):
    assert locally_allowed(bootstrap.identity_policies(ACCOUNT, IDS)[role], action, resource, context) == allowed


def test_only_fixed_passroles_and_no_iam_administration():
    policies = bootstrap.identity_policies(ACCOUNT, IDS)
    allowed_iam = {bootstrap.BUILDER: {"iam:PassRole"}, bootstrap.DEPLOYER: {"iam:GetRole", "iam:PassRole"}, bootstrap.RUNTIME: set(),
                   bootstrap.WORKER: set()}
    for role, document in policies.items():
        actions = {a for s in document["Statement"] for a in values(s["Action"])}
        assert {a for a in actions if a.startswith("iam:")} == allowed_iam[role]
        # One documented exception: every API Gateway action on the bound API's
        # sub-resources (see ManageApiChildren); the API itself stays narrower.
        wildcards = [(s["Sid"], s["Resource"]) for s in document["Statement"]
                     if any("*" in action for action in values(s["Action"]))]
        expected = [("ManageApiChildren", f"arn:aws:apigateway:{bootstrap.REGION}::/apis/{IDS['HttpApiId']}/*")]
        assert wildcards == (expected if role == bootstrap.DEPLOYER else [])
        assert len(bootstrap.compact(document)) <= 10240
        for s in document["Statement"]:
            if "iam:PassRole" in values(s["Action"]):
                assert "*" not in s["Resource"]
                assert s["Condition"]["StringEquals"]["iam:PassedToService"] in ("lambda.amazonaws.com", "cloudformation.amazonaws.com")


def test_render_is_offline_and_contains_no_credentials(tmp_path, monkeypatch):
    import boto3
    monkeypatch.setattr(boto3, "Session", lambda **kw: pytest.fail("render must not create an AWS session"))
    assert bootstrap.main(["--account-id", ACCOUNT, "--output-dir", str(tmp_path)]) == 0
    assert json.loads((tmp_path / "DenseReaderBuilderRole.json").read_text())["Statement"]
    assert not (tmp_path / "foundation.json").exists()
    assert not (tmp_path / "access.json").exists()
    for path in tmp_path.iterdir():
        assert "aws_secret_access_key" not in path.read_text().lower()
        assert "aws_session_token" not in path.read_text().lower()


class FakeSession:
    def __init__(self, account=ACCOUNT, denied=False):
        self.account = account
        self.denied = denied
        self.requested = []

    def client(self, name, **kwargs):
        self.requested.append(name)
        return self

    def get_caller_identity(self):
        return {"Account": self.account}

    def get_user(self, **kwargs):
        if self.denied:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "No IAM access"}}, "GetUser")
        pytest.fail("unexpected get_user call")


def test_wrong_account_stops_before_any_iam_or_resource_operation(tmp_path):
    session = FakeSession(account="999988887777")
    with pytest.raises(RuntimeError, match="Wrong AWS account"):
        bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    assert session.requested == ["sts"]


def test_missing_iam_access_stops_before_resource_creation(tmp_path):
    session = FakeSession(denied=True)
    with pytest.raises(ClientError, match="AccessDenied"):
        bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    assert session.requested == ["sts", "iam"]


@pytest.mark.parametrize("role,action,resource,context,allowed", bootstrap.simulation_cases(ACCOUNT))
def test_initial_unbound_permission_boundaries(role, action, resource, context, allowed):
    assert locally_allowed(bootstrap.identity_policies(ACCOUNT)[role], action, resource, context) == allowed


def test_omits_unbound_services_instead_of_granting_account_wide_access():
    for document in bootstrap.identity_policies(ACCOUNT).values():
        assert "UNBOUND" not in json.dumps(document)
        actions = [a for s in document["Statement"] for a in values(s["Action"])]
        assert not any(a.startswith(("cloudfront:", "cognito-idp:", "apigateway:")) for a in actions)


@pytest.mark.parametrize("bindings", [{"DistributionId": "*"}, {"HttpApiId": "a/*"},
                                     {"UserPoolId": "eu-west-1_Other"}, {"Unknown": "id"}])
def test_bindings_reject_wildcards_and_wrong_regions(bindings):
    with pytest.raises(ValueError):
        bootstrap.identity_policies(ACCOUNT, bindings)


class FakeIAMSession:
    def __init__(self):
        self.roles = {}
        self.role_policies = {}
        self.source_policy = None
        self.clients = []
        self.writes = []

    def client(self, name, **kwargs):
        assert name in ("sts", "iam", "accessanalyzer"), "Hosting service client is forbidden in IAM-only setup"
        self.clients.append(name)
        return self

    def missing(self, operation):
        raise ClientError({"Error": {"Code": "NoSuchEntity", "Message": "absent"}}, operation)

    def get_caller_identity(self):
        return {"Account": ACCOUNT}

    def get_user(self, **kwargs):
        return {"User": {"Arn": f"arn:aws:iam::{ACCOUNT}:user/path/codex-bootstrap"}}

    def get_role(self, RoleName):
        if RoleName not in self.roles:
            self.missing("GetRole")
        return {"Role": self.roles[RoleName]}

    def get_role_policy(self, RoleName, PolicyName):
        return {"PolicyDocument": self.role_policies[RoleName]}

    def list_role_policies(self, RoleName):
        return {"PolicyNames": [RoleName + "Permissions"] if RoleName in self.role_policies else []}

    def list_attached_role_policies(self, **kwargs):
        return {"AttachedPolicies": []}

    def get_user_policy(self, **kwargs):
        if self.source_policy is None:
            self.missing("GetUserPolicy")
        return {"PolicyDocument": self.source_policy}

    def create_role(self, **kwargs):
        self.writes.append("create_role")
        value = dict(kwargs)
        value["AssumeRolePolicyDocument"] = json.loads(value["AssumeRolePolicyDocument"])
        self.roles[kwargs["RoleName"]] = value

    def put_role_policy(self, RoleName, PolicyName, PolicyDocument):
        self.writes.append("put_role_policy")
        self.role_policies[RoleName] = json.loads(PolicyDocument)

    def put_user_policy(self, UserName, PolicyName, PolicyDocument):
        assert UserName == "codex-bootstrap"
        assert PolicyName == "DenseReaderBuilderAssumeRole"
        self.writes.append("put_user_policy")
        self.source_policy = json.loads(PolicyDocument)

    def simulate_principal_policy(self, **kwargs):
        return {"EvaluationResults": [{"EvalDecision": "allowed"}]}


def skip_remote_policy_checks(monkeypatch):
    monkeypatch.setattr(bootstrap, "validate_policies", lambda *args: None)
    monkeypatch.setattr(bootstrap, "simulate_policies", lambda *args: None)


def test_apply_only_writes_iam_roles_and_one_existing_user_grant(tmp_path, monkeypatch):
    skip_remote_policy_checks(monkeypatch)
    session = FakeIAMSession()
    bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    assert session.writes.count("create_role") == 4
    assert session.writes.count("put_role_policy") == 4
    assert session.writes.count("put_user_policy") == 1
    assert session.clients == ["sts", "iam"]
    source = session.roles[bootstrap.BUILDER]["AssumeRolePolicyDocument"]["Statement"][0]["Principal"]
    assert source == {"AWS": f"arn:aws:iam::{ACCOUNT}:user/path/codex-bootstrap"}
    session.writes.clear()
    bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    assert session.writes == [], "An unchanged rerun must not rewrite policies"


def test_an_update_adds_the_worker_role_and_changes_only_what_differs(tmp_path, monkeypatch):
    skip_remote_policy_checks(monkeypatch)
    session = FakeIAMSession()
    bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    # As the account was before the queue worker: three roles, and an older builder policy.
    del session.roles[bootstrap.WORKER], session.role_policies[bootstrap.WORKER]
    session.role_policies[bootstrap.BUILDER] = {"Version": "2012-10-17", "Statement": []}
    session.writes.clear()
    with pytest.raises(RuntimeError, match="--update-existing"):
        bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    assert session.writes == []
    bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path, update_existing=True)
    assert session.writes == ["put_role_policy", "create_role", "put_role_policy"]
    trust = session.roles[bootstrap.WORKER]["AssumeRolePolicyDocument"]["Statement"][0]["Principal"]
    assert trust == {"Service": "lambda.amazonaws.com"}


def test_unrelated_role_collision_stops_before_any_write(tmp_path, monkeypatch):
    skip_remote_policy_checks(monkeypatch)
    session = FakeIAMSession()
    session.roles[bootstrap.DEPLOYER] = {"Tags": []}
    with pytest.raises(RuntimeError, match="refusing to adopt"):
        bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    assert session.writes == []


def test_existing_different_source_grant_is_not_overwritten(tmp_path, monkeypatch):
    skip_remote_policy_checks(monkeypatch)
    session = FakeIAMSession()
    session.source_policy = {"Version": "2012-10-17", "Statement": []}
    with pytest.raises(RuntimeError, match="refusing to overwrite"):
        bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    assert session.writes == []


def test_policy_validation_failure_prevents_role_creation(tmp_path, monkeypatch):
    session = FakeIAMSession()
    def fail(*args):
        raise RuntimeError("Policy validation blocked setup")
    monkeypatch.setattr(bootstrap, "validate_policies", fail)
    with pytest.raises(RuntimeError, match="Policy validation"):
        bootstrap.apply(session, ACCOUNT, "codex-bootstrap", tmp_path)
    assert session.writes == []
