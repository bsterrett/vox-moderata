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
ACCOUNT = "123456789012"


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
