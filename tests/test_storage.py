"""Tests for the session storage: Fernet fallback on Linux, DPAPI branch mocked."""

from __future__ import annotations

import ctypes
import json
from pathlib import Path

import pytest

from is74_widget import storage

_KEEP_ALIVE: list[ctypes.Array] = []


class _FakeFunc:
    """Callable that tolerates argtypes/restype assignment like a ctypes function."""

    def __init__(self, impl):
        self._impl = impl

    def __call__(self, *args):
        return self._impl(*args)


class _FakeCrypt32:
    def __init__(self) -> None:
        self.protect_calls: list[tuple[bytes, bytes, int]] = []
        self.unprotect_calls: list[tuple[bytes, int]] = []
        self.CryptProtectData = _FakeFunc(self._protect)
        self.CryptUnprotectData = _FakeFunc(self._unprotect)

    def _protect(self, data_in, descr, entropy, reserved, prompt, flags, data_out):
        raw = ctypes.string_at(data_in.contents.pbData, data_in.contents.cbData)
        domain = ctypes.string_at(entropy.contents.pbData, entropy.contents.cbData)
        self.protect_calls.append((raw, domain, flags))
        return _write_blob(data_out, b"DPAPI1:" + raw)

    def _unprotect(self, data_in, descr, entropy, reserved, prompt, flags, data_out):
        raw = ctypes.string_at(data_in.contents.pbData, data_in.contents.cbData)
        self.unprotect_calls.append((raw, flags))
        if not raw.startswith(b"DPAPI1:"):
            return 0
        return _write_blob(data_out, raw[len(b"DPAPI1:"):])


class _FakeKernel32:
    def __init__(self) -> None:
        self.freed = 0
        self.LocalFree = _FakeFunc(self._free)

    def _free(self, pointer):
        self.freed += 1
        return 0


class _FakeWindll:
    def __init__(self) -> None:
        self.crypt32 = _FakeCrypt32()
        self.kernel32 = _FakeKernel32()


def _write_blob(data_out, payload: bytes) -> int:
    buffer = ctypes.create_string_buffer(payload, len(payload))
    data_out.contents.cbData = len(payload)
    data_out.contents.pbData = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))
    _KEEP_ALIVE.append(buffer)
    return 1


@pytest.fixture
def paths(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "Is74Widget" / "session.json", tmp_path / "Is74Widget" / "session.key"


@pytest.fixture
def windows(monkeypatch):
    fake = _FakeWindll()
    monkeypatch.setattr(storage, "_is_windows", lambda: True)
    monkeypatch.setattr(storage.ctypes, "windll", fake, raising=False)
    return fake


def _save(paths, **extra):
    session = {"token": "SECRET-TOKEN", "access_end": "2027-01-01 00:00:00", "username": "79990000000"}
    session.update(extra)
    storage.save_session(session, session_path=paths[0], key_path=paths[1])


# --- Fernet fallback (the code path used on Linux) -------------------------


def test_fernet_roundtrip(paths):
    _save(paths)

    document = json.loads(paths[0].read_text(encoding="utf-8"))
    assert document["v"] == storage.SCHEMA_FERNET
    assert "SECRET-TOKEN" not in paths[0].read_text(encoding="utf-8")
    assert paths[1].is_file()
    assert storage.load_session(session_path=paths[0], key_path=paths[1]) == {
        "token": "SECRET-TOKEN",
        "access_end": "2027-01-01 00:00:00",
        "username": "79990000000",
    }


def test_fernet_never_stores_password(paths):
    _save(paths, password="MUST-NOT-LEAK")
    raw = paths[0].read_text(encoding="utf-8")
    assert "MUST-NOT-LEAK" not in raw
    assert "password" not in storage.load_session(session_path=paths[0], key_path=paths[1])


def test_fernet_tampered_file_returns_none(paths):
    _save(paths)
    raw = paths[0].read_text(encoding="utf-8")
    paths[0].write_text(raw.replace(raw[25:35], "AAAAAAAAAA"), encoding="utf-8")
    assert storage.load_session(session_path=paths[0], key_path=paths[1]) is None


def test_fernet_missing_key_returns_none(paths):
    _save(paths)
    paths[1].unlink()
    assert storage.load_session(session_path=paths[0], key_path=paths[1]) is None


def test_unknown_schema_returns_none(paths):
    paths[0].parent.mkdir(parents=True)
    paths[0].write_text(json.dumps({"v": 99, "data": "whatever"}), encoding="utf-8")
    assert storage.load_session(session_path=paths[0], key_path=paths[1]) is None


def test_save_rejects_session_without_token(paths):
    with pytest.raises(storage.StorageError):
        storage.save_session({"access_end": "x"}, session_path=paths[0], key_path=paths[1])


# --- DPAPI branch (mocked, runs on any OS) ---------------------------------


def test_dpapi_roundtrip(paths, windows):
    _save(paths)

    document = json.loads(paths[0].read_text(encoding="utf-8"))
    assert document["v"] == storage.SCHEMA_DPAPI
    assert "SECRET-TOKEN" not in paths[0].read_text(encoding="utf-8")
    assert not paths[1].exists(), "DPAPI mode must not write key material"

    assert storage.load_session(session_path=paths[0], key_path=paths[1])["token"] == "SECRET-TOKEN"
    assert len(windows.crypt32.protect_calls) == 1
    assert len(windows.crypt32.unprotect_calls) == 1
    assert windows.kernel32.freed == 2


def test_dpapi_uses_user_scope_flags_and_entropy(paths, windows):
    _save(paths)
    raw, domain, flags = windows.crypt32.protect_calls[0]
    assert domain == storage.DPAPI_ENTROPY
    assert flags == storage.CRYPTPROTECT_UI_FORBIDDEN
    assert b"SECRET-TOKEN" in raw


def test_dpapi_file_is_unreadable_without_windows(paths, windows, monkeypatch):
    _save(paths)
    monkeypatch.setattr(storage, "_is_windows", lambda: False)
    assert storage.load_session(session_path=paths[0], key_path=paths[1]) is None


def test_dpapi_failure_raises_storage_error(paths, windows, monkeypatch):
    windows.crypt32.CryptProtectData = _FakeFunc(lambda *args: 0)
    with pytest.raises(storage.StorageError):
        _save(paths)


# --- clear_session ---------------------------------------------------------


def test_clear_session_removes_session_and_legacy_key(paths):
    _save(paths)
    storage.clear_session(session_path=paths[0], key_path=paths[1])
    assert not paths[0].exists()
    assert not paths[1].exists()


def test_clear_session_is_idempotent(paths):
    storage.clear_session(session_path=paths[0], key_path=paths[1])
    storage.clear_session(session_path=paths[0], key_path=paths[1])
