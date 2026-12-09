import io
import json
import wave

import pytest

from dense_reader.models import Block, NarrationUnit, SourceRef, SpikeDocument
from dense_reader.polly_document import synthesize_polly_document
from dense_reader.spend_ledger import AllowanceExceeded, SpendLedger
from fakes import FakeTable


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


def _ledger(*, spent=0, allowance=5) -> SpendLedger:
    ledger = SpendLedger(FakeTable())
    ledger.create(spent_usd=spent, allowance_usd=allowance)
    return ledger


def _entries(ledger: SpendLedger) -> list[dict]:
    return [item for (_, sk), item in sorted(ledger.table.items.items()) if sk.startswith("LEDGER#DOC#")]


def test_synthesis_records_spend_and_reuses_cached_audio(tmp_path) -> None:
    ledger = _ledger()
    document = _document(["First sentence here.", "Second one."])
    client = FakePolly()
    kwargs = dict(client=client, region="us-west-2", voice="Joanna", max_cost_usd=1, ledger=ledger)

    manifest = synthesize_polly_document(document, tmp_path, **kwargs)

    assert [request["OutputFormat"] for request in client.requests] == ["pcm", "pcm"]
    assert manifest["requested_characters_this_run"] == len("First sentence here.") + len("Second one.")
    assert ledger.balance() == (pytest.approx(31 * 16 / 1_000_000), 5.0)
    assert manifest["ledger_total_usd"] == pytest.approx(31 * 16 / 1_000_000) and manifest["allowance_usd"] == 5.0
    entries = _entries(ledger)
    assert [entry["sk"] for entry in entries] == ["LEDGER#DOC#example#req-1", "LEDGER#DOC#example#req-2"]
    assert entries[0]["service"] == "polly" and entries[0]["unit_id"] == "unit-00000"
    assert entries[0]["characters"] == 20 and float(entries[0]["estimated_usd"]) == 20 * 16 / 1_000_000
    with wave.open(str(tmp_path / manifest["units"][0]["audio_path"]), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (16000, 1, 2)
    assert (tmp_path / "player.html").exists()
    assert json.loads((tmp_path / "audio" / "sections.json").read_text(encoding="utf-8"))["sections"]

    again = synthesize_polly_document(document, tmp_path, **kwargs)
    assert len(client.requests) == 2  # nothing new was requested
    assert again["requested_characters_this_run"] == 0
    assert len(_entries(ledger)) == 2


def test_plans_beyond_the_allowance_or_run_cap_are_refused(tmp_path) -> None:
    client = FakePolly()
    document = _document(["x" * 100])
    with pytest.raises(ValueError, match="allowance"):
        synthesize_polly_document(document, tmp_path, client=client, region="us-west-2", voice="Joanna",
                                  max_cost_usd=1, ledger=_ledger(spent=4.9999, allowance=5))
    with pytest.raises(ValueError, match="cap"):
        synthesize_polly_document(document, tmp_path, client=client, region="us-west-2", voice="Joanna",
                                  max_cost_usd=0.000001, ledger=_ledger(allowance=50))
    assert client.requests == []


def test_a_failed_request_gives_its_cost_back(tmp_path) -> None:
    class Failing(FakePolly):
        def synthesize_speech(self, **request):
            if self.requests:
                raise ConnectionError("Polly did not answer")
            return super().synthesize_speech(**request)

    ledger = _ledger()
    with pytest.raises(ConnectionError):
        synthesize_polly_document(_document(["One.", "Two."]), tmp_path, client=Failing(), region="us-west-2",
                                  voice="Joanna", max_cost_usd=1, ledger=ledger)
    assert ledger.balance()[0] == pytest.approx(4 * 16 / 1_000_000)  # only the request that returned
    assert len(_entries(ledger)) == 1


def test_another_run_using_the_allowance_stops_synthesis(tmp_path) -> None:
    ledger = _ledger(allowance=0.001)
    other_run = SpendLedger(ledger.table)  # a second worker sharing the table

    class Busy(FakePolly):
        def synthesize_speech(self, **request):
            other_run.charge(0.0008)  # spent elsewhere while this run is under way
            return super().synthesize_speech(**request)

    client = Busy()
    with pytest.raises(AllowanceExceeded):
        synthesize_polly_document(_document(["a" * 10, "b" * 10]), tmp_path, client=client, region="us-west-2",
                                  voice="Joanna", max_cost_usd=1, ledger=ledger)
    assert len(client.requests) == 1
    spent, allowance = ledger.balance()
    assert spent <= allowance and spent == pytest.approx(0.0008 + 10 * 16 / 1_000_000)
