"""Ask a model on Amazon Bedrock for a structured answer, and pay for it from the spend ledger.

Used for the narration policies of queued documents (`policy_writer.py`). Decision
2026-12-08, “Move the processing queue into AWS, with GPT-6 Luna writing narration
policies”: OpenAI's GPT-6 Luna is called through Bedrock's Converse API with the
caller's IAM role, so no API key is stored.

A request's exact cost is known only from the token counts in its answer. The most
it could cost is therefore charged to the ledger first, and refused if that would
pass the allowance; the answer's cost is recorded and the rest is given back.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

from .policy_writer import PolicyError
from .spend_ledger import SpendLedger, usd

# The US cross-Region inference profile; a request may be served in us-east-1,
# us-east-2, or us-west-2.
LUNA_MODEL = "us.openai.gpt-6-luna"
LUNA_PROVIDER = "OpenAI on Amazon Bedrock"
# USD per million tokens on the US profile for prompts up to 272,000 tokens (model
# card, 2026-12-08). MAX_PROMPT_CHARACTERS keeps prompts well under that size.
INPUT_USD_PER_MILLION = 0.11
CACHE_WRITE_USD_PER_MILLION = 0.1375
OUTPUT_USD_PER_MILLION = 0.55
MAX_PROMPT_CHARACTERS = 400_000
MAX_OUTPUT_TOKENS = 32_000
# A schema's first use can take over a minute to prepare, before any reasoning.
READ_TIMEOUT_SECONDS = 300
BUSY_CODES = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException"}
BUSY_WAITS_SECONDS = (5, 20)


def bedrock_client(session):
    """A Bedrock client that never repeats a request by itself, since each one is paid for."""
    from botocore.config import Config

    return session.client("bedrock-runtime", config=Config(
        connect_timeout=10, read_timeout=READ_TIMEOUT_SECONDS, retries={"total_max_attempts": 1}))


def usage_cost_usd(usage: dict) -> float:
    """What an answer cost, counting tokens read from a cache at the full input price."""
    read = usage.get("inputTokens", 0) + usage.get("cacheReadInputTokens", 0)
    return (read * INPUT_USD_PER_MILLION + usage.get("cacheWriteInputTokens", 0) * CACHE_WRITE_USD_PER_MILLION
            + usage.get("outputTokens", 0) * OUTPUT_USD_PER_MILLION) / 1_000_000


def most_it_could_cost_usd(prompt: str, max_output_tokens: int = MAX_OUTPUT_TOKENS) -> float:
    """An upper bound: no token is shorter than one byte."""
    return (len(prompt.encode("utf-8")) * CACHE_WRITE_USD_PER_MILLION
            + max_output_tokens * OUTPUT_USD_PER_MILLION) / 1_000_000


def _never_reached_the_model(error: Exception) -> bool:
    from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError, NoCredentialsError

    # A ClientError is Bedrock refusing or failing the request; only answers are billed.
    return isinstance(error, (ClientError, ConnectTimeoutError, EndpointConnectionError, NoCredentialsError))


def _code(error: Exception) -> str:
    return ((getattr(error, "response", None) or {}).get("Error") or {}).get("Code", "")


def _structured_answer(response: dict) -> dict:
    """The answer's JSON object; a refusal or an unfinished answer is a failed request."""
    reason = response.get("stopReason")
    if reason != "end_turn":
        raise PolicyError(f"The model did not finish its answer ({reason})")
    content = response["output"]["message"]["content"]
    text = "".join(block["text"] for block in content if "text" in block)
    try:
        answer = json.loads(text)
    except ValueError as error:
        raise PolicyError("The model declined, or answered with something other than JSON") from error
    if not isinstance(answer, dict):
        raise PolicyError("The model's answer is not a JSON object")
    return answer


class BedrockAsk:
    """The ``ask`` function `policy_writer.write_policy` calls, paid for by one queue item or document."""

    def __init__(self, client, ledger: SpendLedger, *, document: str, queue_item_id: str | None = None,
                 max_output_tokens: int = MAX_OUTPUT_TOKENS, sleep=time.sleep) -> None:
        self.client = client
        self.ledger = ledger
        self.document = document
        self.queue_item_id = queue_item_id
        self.max_output_tokens = max_output_tokens
        self.sleep = sleep

    def __call__(self, prompt: str, schema: dict, *, model: str) -> tuple[dict, float]:
        if len(prompt) > MAX_PROMPT_CHARACTERS:
            raise PolicyError("The document's headings and expressions are too long for one request")
        held = float(usd(most_it_could_cost_usd(prompt, self.max_output_tokens)))
        self.ledger.charge(held)  # refused once the allowance is used up
        try:
            response = self._converse(prompt, schema, model)
        except Exception as error:
            if _never_reached_the_model(error):
                self.ledger.refund(held)
            else:  # it may have answered after this side stopped waiting, so keep the charge
                self._record(model, held, note="no answer received; the most it could cost")
            raise
        usage = response.get("usage") or {}
        cost = float(usd(usage_cost_usd(usage)))
        self._record(model, cost, request_id=(response.get("ResponseMetadata") or {}).get("RequestId"),
                     input_tokens=usage.get("inputTokens", 0), output_tokens=usage.get("outputTokens", 0))
        self.ledger.refund(held - cost)
        return _structured_answer(response), cost

    def _record(self, model: str, cost: float, *, request_id: str | None = None, **details) -> None:
        self.ledger.record({
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "service": "bedrock",
            "document": self.document,
            "queue_item_id": self.queue_item_id,
            "model": model,
            "estimated_usd": cost,
            **details,
        }, request_id=request_id)

    def _converse(self, prompt: str, schema: dict, model: str) -> dict:
        request = {
            "modelId": model,
            "messages": [{"role": "user", "content": [{"text": prompt}]}],
            "inferenceConfig": {"maxTokens": self.max_output_tokens},
            # Reasoning effort is left at the model's default, "medium": AWS does not document
            # which Converse field sets it for OpenAI's models (checked 2026-12-28).
            "outputConfig": {
                "textFormat": {"type": "json_schema", "structure": {"jsonSchema": {
                    "name": "narration_policy", "schema": json.dumps(schema, separators=(",", ":")),
                }}},
            },
            # The model card asks for this as well as the schema above.
            "additionalModelRequestFields": {"text": {"format": {"strict": True}}},
        }
        for wait in (*BUSY_WAITS_SECONDS, None):
            try:
                return self.client.converse(**request)
            except Exception as error:  # noqa: BLE001 - boto3 raises ClientError subclasses
                if wait is None or _code(error) not in BUSY_CODES:
                    raise
                self.sleep(wait)
        raise AssertionError("unreachable")
