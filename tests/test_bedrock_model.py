"""The GPT-6 Luna adapter: requests Bedrock accepts, and every answer paid for from the ledger."""

import json

import boto3
import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.stub import ANY, Stubber

from dense_reader import bedrock_model, policy_writer
from dense_reader.bedrock_model import LUNA_MODEL, LUNA_PROVIDER, BedrockAsk
from dense_reader.policy_writer import PolicyError
from dense_reader.spend_ledger import AllowanceExceeded, SpendLedger
from fakes import FakeTable
from test_processing_queue import _document

ITEM = "0" * 31 + "1"
ANSWER = {"skip": [{"start": "References", "end": None, "announcement": "References, skipped."}],
          "readings": [{"original": "\\(x_{i}\\)", "reading": "x sub i"}]}


def _ledger(*, spent=0, allowance=10) -> SpendLedger:
    ledger = SpendLedger(FakeTable())
    ledger.create(spent_usd=spent, allowance_usd=allowance)
    return ledger


def _response(answer=ANSWER, *, stop="end_turn", request_id="req-1", output_tokens=2_000):
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": stop,
        "usage": {"inputTokens": 3_000, "outputTokens": output_tokens, "totalTokens": 3_000 + output_tokens},
        "metrics": {"latencyMs": 9_000},
        "ResponseMetadata": {"RequestId": request_id, "HTTPStatusCode": 200},
    }


class FakeBedrock:
    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.requests = []

    def converse(self, **request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _refused(code):
    return ClientError({"Error": {"Code": code, "Message": "no"}}, "Converse")


def _entries(ledger):
    return [item for (_, sk), item in sorted(ledger.table.items.items()) if sk.startswith("LEDGER#ITEM#")]


def _ask(client, ledger, **options):
    return BedrockAsk(client, ledger, document="paper", queue_item_id=ITEM, sleep=lambda seconds: None, **options)


def test_the_request_matches_bedrocks_api_and_its_cost_goes_to_the_queue_item() -> None:
    # The stubbed client checks the request and answer against the SDK's own definition of Converse.
    client = boto3.client("bedrock-runtime", region_name="us-west-2", aws_access_key_id="x", aws_secret_access_key="x")
    ledger = _ledger()
    with Stubber(client) as stub:
        stub.add_response("converse", _response(), {
            "modelId": "us.openai.gpt-6-luna",
            "messages": ANY,
            "inferenceConfig": {"maxTokens": 32_000},
            "outputConfig": ANY,
            "additionalModelRequestFields": {"text": {"format": {"strict": True}}},
        })
        policy, report = policy_writer.write_policy(_document(), model=LUNA_MODEL, provider=LUNA_PROVIDER,
                                                    ask=_ask(client, ledger))
    assert policy["readings"] == {"\\(x_{i}\\)": "x sub i"} and policy["skip"] == ANSWER["skip"]
    assert policy["reading_author"] == "OpenAI on Amazon Bedrock (us.openai.gpt-6-luna), via the processing queue"
    cost = (3_000 * 0.11 + 2_000 * 0.55) / 1_000_000
    assert report["reported_cost_usd"] == round(cost, 4)
    # Only what the answer cost stays charged, and it counts toward the item's own total.
    assert ledger.balance()[0] == pytest.approx(cost) == ledger.item_spent_usd(ITEM)
    entry, = _entries(ledger)
    assert entry["service"] == "bedrock" and entry["model"] == LUNA_MODEL and entry["document"] == "paper"
    assert (entry["input_tokens"], entry["output_tokens"]) == (3_000, 2_000)


def test_the_schemas_follow_strict_modes_rules() -> None:
    client = FakeBedrock(_response())
    policy_writer.write_policy(_document(), model=LUNA_MODEL, provider=LUNA_PROVIDER, ask=_ask(client, _ledger()))
    assert set(client.requests[0]["outputConfig"]) == {"textFormat"}  # effort has no documented field for this model
    form = client.requests[0]["outputConfig"]["textFormat"]
    schema = json.loads(form["structure"]["jsonSchema"]["schema"])  # Bedrock wants it as a string
    assert form["type"] == "json_schema" and schema["type"] == "object"

    def check(node):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False and set(node["required"]) == set(node["properties"])
            for child in node["properties"].values():
                check(child)
        elif node.get("type") == "array":
            check(node["items"])

    check(schema)


@pytest.mark.parametrize("response, message", [
    (_response(stop="max_tokens"), "did not finish"),
    (_response(stop="content_filtered"), "did not finish"),
    (_response("I can't help with that."), "declined"),
    (_response("[]"), "not a JSON object"),
])
def test_refusals_and_unfinished_answers_fail_but_are_still_paid_for(response, message) -> None:
    ledger = _ledger()
    with pytest.raises(PolicyError, match=message):
        _ask(FakeBedrock(response), ledger)("prompt", {"type": "object"}, model=LUNA_MODEL)
    assert ledger.balance()[0] == pytest.approx((3_000 * 0.11 + 2_000 * 0.55) / 1_000_000)
    assert len(_entries(ledger)) == 1


def test_a_busy_service_is_asked_again_and_a_refused_request_costs_nothing() -> None:
    ledger = _ledger()
    client = FakeBedrock(_refused("ThrottlingException"), _refused("ServiceUnavailableException"), _response())
    assert _ask(client, ledger)("prompt", {}, model=LUNA_MODEL)[0] == ANSWER
    spent = ledger.balance()[0]
    for client in (FakeBedrock(_refused("AccessDeniedException")), FakeBedrock(*[_refused("ThrottlingException")] * 3)):
        with pytest.raises(ClientError):
            _ask(client, ledger)("prompt", {}, model=LUNA_MODEL)
        assert not client.answers
    assert ledger.balance()[0] == spent and len(_entries(ledger)) == 1


def test_a_request_that_may_have_been_answered_keeps_its_charge() -> None:
    ledger = _ledger()
    client = FakeBedrock(ReadTimeoutError(endpoint_url="https://bedrock.test"))
    with pytest.raises(ReadTimeoutError):
        _ask(client, ledger)("prompt", {}, model=LUNA_MODEL)
    assert len(client.requests) == 1  # never repeated, since it may already be paid for
    most = bedrock_model.most_it_could_cost_usd("prompt")
    assert ledger.balance()[0] == pytest.approx(most, abs=1e-6) == ledger.item_spent_usd(ITEM)
    assert bedrock_model.bedrock_client(boto3.Session(region_name="us-west-2")).meta.config.retries[
        "total_max_attempts"] == 1


def test_no_request_is_made_once_the_allowance_is_used_up() -> None:
    client, ledger = FakeBedrock(), _ledger(spent=9.99, allowance=10)
    with pytest.raises(AllowanceExceeded):
        _ask(client, ledger)("prompt", {}, model=LUNA_MODEL)
    with pytest.raises(PolicyError, match="too long"):
        _ask(client, _ledger())("x" * 400_001, {}, model=LUNA_MODEL)
    assert client.requests == [] and ledger.balance()[0] == 9.99


def test_policies_are_compared_for_a_person_to_judge() -> None:
    saved = {"skip": [], "readings": {"a": "ay", "b": "bee", "c": "sea"}}
    trial = {"skip": [{"start": "R", "end": None, "announcement": "R."}], "readings": {"a": "ay", "b": "be"}}
    comparison = policy_writer.compare_policies(saved, trial)
    assert comparison["readings_missing_from_trial"] == ["c"]
    assert comparison["readings_that_differ"] == {"b": {"saved": "bee", "trial": "be"}}
    assert comparison["skips_trial"] == trial["skip"]
