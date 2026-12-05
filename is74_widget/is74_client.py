"""HTTP client for the is74 mobile API.

No UI and no persistence: the token is passed in, the caller decides when to
store it. Every failure is raised as a typed error so the UI can react without
parsing messages.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

import httpx

from . import config

_LOG = logging.getLogger("is74.client")
_LOG.addHandler(logging.NullHandler())
_LOG.setLevel(logging.DEBUG if os.environ.get("IS74_DEBUG") == "1" else logging.INFO)


class Is74Error(Exception):
    """Base error for the is74 client."""


class AuthError(Is74Error):
    """Wrong credentials or a missing token."""


class TokenExpired(Is74Error):
    """The API answered 401: the stored session must be dropped."""


class NetworkError(Is74Error):
    """Transport failure, timeout or a server-side 5xx."""


class DomofonError(Is74Error):
    """The door command was rejected or returned a non-zero status code."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        raw: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.raw = raw or {}


@dataclass(frozen=True)
class LoginResult:
    token: str
    access_end: str | None = None


@dataclass(frozen=True)
class Domofon:
    relay_id: str
    title: str
    address: str
    entrance: str | None
    porch: str | None
    status_code: str | None
    raw: dict[str, Any]


@dataclass(frozen=True)
class OpenResult:
    status_code: int
    raw: dict[str, Any]


class Is74Client:
    def __init__(
        self,
        *,
        base_url: str = config.API_BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._token: str | None = None
        self._client = httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(config.READ_TIMEOUT, connect=config.CONNECT_TIMEOUT),
            transport=(
                transport
                if transport is not None
                else httpx.HTTPTransport(retries=config.MAX_RETRIES)
            ),
            headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
        )

    def __enter__(self) -> Is74Client:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def set_token(self, token: str | None) -> None:
        self._token = token or None

    def logout(self) -> None:
        # No server-side revoke endpoint is confirmed, so logout is local only.
        self._token = None

    def login(self, username: str, password: str) -> LoginResult:
        response = self._request(
            "POST", config.AUTH_PATH, json={"username": username, "password": password}
        )
        if response.status_code in (401, 422):
            raise AuthError(_error_message(response) or "Неверный логин и/или пароль")
        if response.status_code >= 500:
            raise NetworkError(f"Сервер вернул HTTP {response.status_code}")
        if response.status_code != 200:
            raise Is74Error(f"Неожиданный ответ сервера: HTTP {response.status_code}")

        data = _json_object(response)
        token = data.get("TOKEN") or data.get("token")
        if not isinstance(token, str) or not token:
            raise AuthError("Сервер не вернул токен")
        self._token = token
        access_end = data.get("ACCESS_END")
        return LoginResult(token=token, access_end=access_end if isinstance(access_end, str) else None)

    def check_token(self) -> bool:
        """Probe the stored token. 401 means "show login", not an error."""
        if not self._token:
            return False
        response = self._request("POST", config.TOKEN_CHECK_PATH, json={}, auth=True)
        if response.status_code == 200:
            return True
        if response.status_code >= 500:
            raise NetworkError(f"Сервер вернул HTTP {response.status_code}")
        return False

    def get_domofons(self) -> list[Domofon]:
        response = self._request("GET", config.DOMOFONS_PATH, auth=True)
        self._ensure_ok(response)
        data = _json_value(response)
        items = data if isinstance(data, list) else data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise Is74Error("Неожиданный формат списка домофонов")

        result: list[Domofon] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            relay_id = item.get("RELAY_ID")
            if relay_id in (None, ""):
                continue
            relay_id = str(relay_id)
            if relay_id in seen:
                continue
            seen.add(relay_id)
            result.append(
                Domofon(
                    relay_id=relay_id,
                    title=str(item.get("RELAY_DESCR") or item.get("RELAY_TYPE") or "Домофон"),
                    address=str(item.get("ADDRESS") or ""),
                    entrance=_optional_str(item.get("ENTRANCE_UID")),
                    porch=_optional_str(item.get("PORCH_NUM")),
                    status_code=_optional_str(item.get("STATUS_CODE")),
                    raw=item,
                )
            )
        return result

    def open_domofon(self, relay_id: str) -> OpenResult:
        path = f"{config.DOMOFONS_PATH}/{relay_id}/open"
        response = self._request("POST", path, params={"from": "app"}, json={}, auth=True)
        if response.status_code == 401:
            raise TokenExpired("Сессия истекла, войдите заново")
        if response.status_code >= 500:
            raise NetworkError(f"Сервер вернул HTTP {response.status_code}")
        if response.status_code >= 400:
            raise DomofonError(
                f"Сервер отклонил команду: HTTP {response.status_code}",
                status_code=response.status_code,
            )

        data = _json_object(response)
        status = data.get("statusCode")
        if isinstance(status, str) and status.lstrip("-").isdigit():
            status = int(status)
        if not isinstance(status, int):
            raise DomofonError("В ответе нет statusCode", status_code=-1, raw=data)
        if status != 0:
            raise DomofonError(f"Домофон вернул код {status}", status_code=status, raw=data)
        return OpenResult(status_code=status, raw=data)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, str] | None = None,
        auth: bool = False,
    ) -> httpx.Response:
        headers: dict[str, str] = {}
        if auth:
            if not self._token:
                raise AuthError("Требуется вход")
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            response = self._client.request(
                method, path, json=json, params=params, headers=headers
            )
        except httpx.TimeoutException as err:
            _LOG.warning("%s %s -> timeout", method, path)
            raise NetworkError("Сервер не ответил вовремя") from err
        except httpx.HTTPError as err:
            _LOG.warning("%s %s -> %s", method, path, type(err).__name__)
            raise NetworkError("Ошибка сети") from err
        _LOG.info("%s %s -> %s", method, path, response.status_code)
        return response

    @staticmethod
    def _ensure_ok(response: httpx.Response) -> None:
        if response.status_code == 401:
            raise TokenExpired("Сессия истекла, войдите заново")
        if response.status_code >= 500:
            raise NetworkError(f"Сервер вернул HTTP {response.status_code}")
        if response.status_code != 200:
            raise Is74Error(f"Неожиданный ответ сервера: HTTP {response.status_code}")


def _json_value(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as err:
        raise Is74Error("Сервер вернул не-JSON ответ") from err


def _json_object(response: httpx.Response) -> dict[str, Any]:
    data = _json_value(response)
    if not isinstance(data, dict):
        raise Is74Error("Неожиданный формат ответа сервера")
    return data


def _error_message(response: httpx.Response) -> str:
    """Extract the human-readable reason from a 4xx body without logging it."""
    try:
        data = response.json()
    except ValueError:
        return ""
    if isinstance(data, list):
        parts = [
            str(item["message"])
            for item in data
            if isinstance(item, dict) and item.get("message")
        ]
        return "; ".join(parts)
    if isinstance(data, dict) and data.get("message"):
        return str(data["message"])
    return ""


def _optional_str(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)
