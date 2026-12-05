"""Encrypted session persistence.

Only the API token and non-secret metadata are written; the password never is.

On Windows the payload is protected with DPAPI (user scope), so no key material
is stored on disk at all. On other platforms a Fernet key is kept next to the
session file. See README "Модель угроз" for what each mode does and does not
protect against.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from . import config

ALLOWED_SESSION_KEYS = frozenset({"token", "access_end", "username"})

SCHEMA_FERNET = 1
SCHEMA_DPAPI = 2

DPAPI_ENTROPY = b"Is74Widget/v1"
CRYPTPROTECT_UI_FORBIDDEN = 0x1


class StorageError(Exception):
    """Session file could not be written or decrypted."""


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def save_session(
    session: dict[str, Any],
    *,
    session_path: Path | None = None,
    key_path: Path | None = None,
) -> None:
    token = session.get("token")
    if not isinstance(token, str) or not token:
        raise StorageError("session has no token")

    payload = {
        key: value
        for key, value in session.items()
        if key in ALLOWED_SESSION_KEYS and value not in (None, "")
    }
    blob = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    if _is_windows():
        document = {
            "v": SCHEMA_DPAPI,
            "data": base64.b64encode(_dpapi_protect(blob)).decode("ascii"),
        }
    else:
        document = {
            "v": SCHEMA_FERNET,
            "data": _fernet(key_path).encrypt(blob).decode("ascii"),
        }

    target = session_path or config.SESSION_FILE
    _ensure_private_dir(target.parent)
    _atomic_write(target, json.dumps(document).encode("utf-8"))


def load_session(
    *,
    session_path: Path | None = None,
    key_path: Path | None = None,
) -> dict[str, Any] | None:
    target = session_path or config.SESSION_FILE
    if not target.is_file():
        return None

    try:
        document = json.loads(target.read_text(encoding="utf-8"))
        version = document["v"]
        encoded = document["data"]
        if not isinstance(encoded, str):
            return None
        if version == SCHEMA_FERNET:
            blob = _fernet(key_path, create=False).decrypt(encoded.encode("ascii"))
        elif version == SCHEMA_DPAPI and _is_windows():
            blob = _dpapi_unprotect(base64.b64decode(encoded, validate=True))
        else:
            return None
        payload = json.loads(blob.decode("utf-8"))
    except (OSError, ValueError, KeyError, TypeError, InvalidToken, StorageError):
        return None

    if not isinstance(payload, dict):
        return None
    token = payload.get("token")
    if not isinstance(token, str) or not token:
        return None
    return {key: payload[key] for key in ALLOWED_SESSION_KEYS if key in payload}


def clear_session(
    *,
    session_path: Path | None = None,
    key_path: Path | None = None,
) -> None:
    # The key file is removed too: it may be a leftover from the Fernet schema.
    for path in (session_path or config.SESSION_FILE, key_path or config.KEY_FILE):
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as err:
            raise StorageError(f"cannot remove {path}: {err}") from err


def _is_windows() -> bool:
    return sys.platform == "win32"


def _dpapi_protect(data: bytes) -> bytes:
    return _dpapi_call(data, protect=True)


def _dpapi_unprotect(data: bytes) -> bytes:
    return _dpapi_call(data, protect=False)


def _dpapi_call(data: bytes, *, protect: bool) -> bytes:
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
    except AttributeError as err:
        raise StorageError("DPAPI is not available") from err

    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ]
    function.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    input_blob, input_buffer = _blob(data)
    entropy_blob, entropy_buffer = _blob(DPAPI_ENTROPY)
    output_blob = _DataBlob()

    ok = function(
        ctypes.pointer(input_blob),
        None,
        ctypes.pointer(entropy_blob),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.pointer(output_blob),
    )
    del input_buffer, entropy_buffer  # buffers stay alive until the call returns
    if not ok:
        raise StorageError("DPAPI call failed")
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree(output_blob.pbData)


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _fernet(key_path: Path | None, *, create: bool = True) -> Fernet:
    path = key_path or config.KEY_FILE
    if path.is_file():
        try:
            key = path.read_bytes().strip()
        except OSError as err:
            raise StorageError(f"cannot read {path}: {err}") from err
    elif create:
        _ensure_private_dir(path.parent)
        key = Fernet.generate_key()
        _atomic_write(path, key + b"\n")
    else:
        raise StorageError("session key is missing")
    try:
        return Fernet(key)
    except ValueError as err:
        raise StorageError("session key is corrupted") from err


def _ensure_private_dir(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as err:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise StorageError(f"cannot write {path}: {err}") from err
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
