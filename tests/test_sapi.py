from dense_reader.sapi import _synthesis_hash


def test_synthesis_cache_identity_includes_voice_and_rate() -> None:
    base = _synthesis_hash("Read this.", "Voice A", 0)

    assert base != _synthesis_hash("Read this.", "Voice B", 0)
    assert base != _synthesis_hash("Read this.", "Voice A", 1)
    assert base == _synthesis_hash("Read this.", "Voice A", 0)
