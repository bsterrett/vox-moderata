from __future__ import annotations

from io import BytesIO

import pytest

from dense_reader.polly import estimate_polly_cost, synthesize_polly_sample


class FakePolly:
    def __init__(self) -> None:
        self.synthesis_calls: list[dict] = []
        self.describe_calls = 0

    def describe_voices(self, **kwargs):
        self.describe_calls += 1
        return {"Voices": [{"Id": "Joanna"}]}

    def synthesize_speech(self, **kwargs):
        self.synthesis_calls.append(kwargs)
        payload = b'{"time":0,"type":"sentence"}\n' if kwargs["OutputFormat"] == "json" else b"mp3"
        return {
            "AudioStream": BytesIO(payload),
            "ResponseMetadata": {"RequestId": f"request-{len(self.synthesis_calls)}"},
        }


def _sample() -> dict:
    text = "A sample sentence."
    return {
        "item_count": 1,
        "billed_character_count_per_synthesis_pass": len(text),
        "items": [
            {
                "sample_id": "sample-01",
                "category": "prose",
                "document_slug": "example",
                "unit_id": "unit-00000",
                "kind": "sentence",
                "spoken_text": text,
                "character_count": len(text),
                "duration_seconds": 1.0,
                "local_audio_path": "../example/audio.wav",
                "source": {},
            }
        ],
    }


def test_polly_cost_counts_audio_and_marks_as_separate_passes() -> None:
    assert estimate_polly_cost(2_452, include_speech_marks=False) == pytest.approx(0.039232)
    assert estimate_polly_cost(2_452, include_speech_marks=True) == pytest.approx(0.078464)


def test_budget_failure_happens_before_provider_call(tmp_path) -> None:
    client = FakePolly()

    with pytest.raises(ValueError, match="above"):
        synthesize_polly_sample(
            _sample(),
            tmp_path,
            client=client,
            region="us-west-2",
            voice="Joanna",
            include_speech_marks=True,
            max_cost_usd=0.000001,
        )

    assert client.describe_calls == 0
    assert client.synthesis_calls == []


def test_polly_outputs_are_cached_by_synthesis_identity(tmp_path) -> None:
    client = FakePolly()
    kwargs = {
        "client": client,
        "region": "us-west-2",
        "voice": "Joanna",
        "include_speech_marks": True,
        "max_cost_usd": 1.0,
    }

    first = synthesize_polly_sample(_sample(), tmp_path, **kwargs)
    second = synthesize_polly_sample(_sample(), tmp_path, **kwargs)

    assert first["requested_passes_this_run"] == 2
    assert first["estimated_cost_this_run_usd"] > 0
    assert second["requested_passes_this_run"] == 0
    assert second["estimated_cost_this_run_usd"] == 0
    assert second["total_provider_requests"] == 2
    assert second["total_requested_characters"] == 2 * len("A sample sentence.")
    assert second["total_estimated_cost_usd"] == first["total_estimated_cost_usd"]
    assert len(client.synthesis_calls) == 2


def test_renumbered_sample_reuses_cached_outputs(tmp_path) -> None:
    client = FakePolly()
    kwargs = {
        "client": client,
        "region": "us-west-2",
        "voice": "Joanna",
        "include_speech_marks": True,
        "max_cost_usd": 1.0,
    }
    synthesize_polly_sample(_sample(), tmp_path, **kwargs)
    renumbered = _sample()
    renumbered["items"][0]["sample_id"] = "sample-07"

    second = synthesize_polly_sample(renumbered, tmp_path, **kwargs)

    assert second["requested_passes_this_run"] == 0
    assert len(client.synthesis_calls) == 2
    assert second["items"][0]["sample_id"] == "sample-07"
    assert (tmp_path / second["items"][0]["audio_path"]).is_file()


def test_cached_outputs_are_found_without_a_manifest(tmp_path) -> None:
    client = FakePolly()
    kwargs = {
        "client": client,
        "region": "us-west-2",
        "voice": "Joanna",
        "include_speech_marks": True,
        "max_cost_usd": 1.0,
    }
    synthesize_polly_sample(_sample(), tmp_path, **kwargs)
    (tmp_path / "manifest.json").unlink()
    renumbered = _sample()
    renumbered["items"][0]["sample_id"] = "sample-09"

    second = synthesize_polly_sample(renumbered, tmp_path, **kwargs)

    assert second["requested_passes_this_run"] == 0
    assert len(client.synthesis_calls) == 2
