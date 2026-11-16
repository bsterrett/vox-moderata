import io
import json
import wave

import pytest

from dense_reader.models import Block, NarrationUnit, SourceRef, SpikeDocument
from dense_reader.polly_document import ledger_total_usd, synthesize_polly_document


class FakePolly:
    def __init__(self) -> None:
        self.requests: list[dict] = []

    def describe_voices(self, **_):
        return {"Voices": [{"Id": "Joanna"}]}

    def synthesize_speech(self, **request):
        self.requests.append(request)
        pcm = b"\x01\x00" * (400 * len(request["Text"]))  # 25 ms of audio per character
        return {"AudioStream": io.BytesIO(pcm), "ResponseMetadata": {"RequestId": f"req-{len(self.requests)}"}}


def _document(texts: list[str]) -> SpikeDocument:
    source = SourceRef(source_kind="html", source_url="https://example.test", locator="/p")
    blocks = [Block(id="block-0", order=0, kind="paragraph", text=" ".join(texts), source=source)]
    units = [
        NarrationUnit(id=f"unit-{i:05d}", order=i, kind="sentence", text=text, spoken_text=text, block_id="block-0", source=source)
        for i, text in enumerate(texts)
    ]
    return SpikeDocument(slug="example", source_url="https://example.test", resolved_url="https://example.test",
                         title="Example", blocks=blocks, narration_units=units)


def test_synthesis_records_spend_and_reuses_cached_audio(tmp_path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    document = _document(["First sentence here.", "Second one."])
    client = FakePolly()
    kwargs = dict(client=client, region="us-west-2", voice="Joanna", max_cost_usd=1, allowance_usd=5, ledger_path=ledger)

    manifest = synthesize_polly_document(document, tmp_path, **kwargs)

    assert [request["OutputFormat"] for request in client.requests] == ["pcm", "pcm"]
    assert manifest["requested_characters_this_run"] == len("First sentence here.") + len("Second one.")
    assert ledger_total_usd(ledger) == pytest.approx(31 * 16 / 1_000_000)
    with wave.open(str(tmp_path / manifest["units"][0]["audio_path"]), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (16000, 1, 2)
    assert (tmp_path / "player.html").exists()
    assert json.loads((tmp_path / "audio" / "sections.json").read_text(encoding="utf-8"))["sections"]

    again = synthesize_polly_document(document, tmp_path, **kwargs)
    assert len(client.requests) == 2  # nothing new was requested
    assert again["requested_characters_this_run"] == 0


def test_plans_beyond_the_allowance_or_run_cap_are_refused(tmp_path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({"estimated_usd": 4.9999}) + "\n", encoding="utf-8")
    client = FakePolly()
    document = _document(["x" * 100])
    with pytest.raises(ValueError, match="allowance"):
        synthesize_polly_document(document, tmp_path, client=client, region="us-west-2", voice="Joanna",
                                  max_cost_usd=1, allowance_usd=5, ledger_path=ledger)
    with pytest.raises(ValueError, match="cap"):
        synthesize_polly_document(document, tmp_path, client=client, region="us-west-2", voice="Joanna",
                                  max_cost_usd=0.000001, allowance_usd=50, ledger_path=tmp_path / "other.jsonl")
    assert client.requests == []
