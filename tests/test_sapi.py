import pytest

from dense_reader import sapi
from dense_reader.sapi import _synthesis_hash


def test_synthesis_cache_identity_includes_voice_and_rate() -> None:
    base = _synthesis_hash("Read this.", "Voice A", 0)

    assert base != _synthesis_hash("Read this.", "Voice B", 0)
    assert base != _synthesis_hash("Read this.", "Voice A", 1)
    assert base == _synthesis_hash("Read this.", "Voice A", 0)


def test_powershell_prefers_pwsh_and_falls_back_to_windows_powershell(monkeypatch) -> None:
    installed = {"powershell.exe": r"C:\Windows\powershell.exe"}
    monkeypatch.setattr(sapi.shutil, "which", installed.get)
    assert sapi._powershell_executable() == r"C:\Windows\powershell.exe"

    installed["pwsh.exe"] = r"C:\PowerShell\pwsh.exe"
    assert sapi._powershell_executable() == r"C:\PowerShell\pwsh.exe"


def test_missing_powershell_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(sapi.shutil, "which", lambda name: None)

    with pytest.raises(RuntimeError, match="powershell.exe"):
        sapi._powershell_executable()
