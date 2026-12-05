"""Client tests: no network, httpx.MockTransport only."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from is74_widget.is74_client import (
    AuthError,
    DomofonError,
    Is74Client,
    NetworkError,
    TokenExpired,
)

BASE = "https://api.is74.ru"


def make_client(handler) -> Is74Client:
    return Is74Client(transport=httpx.MockTransport(handler))


def test_login_success_sets_token():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url == httpx.URL(f"{BASE}/auth/mobile")
        assert json.loads(request.content) == {
            "username": "79990000000",
            "password": "secret",
        }
        return httpx.Response(200, json={"TOKEN": "tok", "ACCESS_END": "2027-01-01 00:00:00"})

    with make_client(handler) as client:
        result = client.login("79990000000", "secret")
        assert result.token == "tok"
        assert result.access_end == "2027-01-01 00:00:00"


def test_login_422_raises_auth_error_and_keeps_client_logged_out():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422, json=[{"field": "password", "message": "Неверный логин и/или пароль."}]
        )

    with make_client(handler) as client:
        with pytest.raises(AuthError, match="Неверный логин"):
            client.login("79990000000", "wrong")
        with pytest.raises(AuthError):
            client.get_domofons()


def test_relays_401_raises_token_expired():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="<html>Unauthorized</html>")

    with make_client(handler) as client:
        client.set_token("expired")
        with pytest.raises(TokenExpired):
            client.get_domofons()


def test_relays_parsing_and_duplicates():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer tok"
        assert request.url.path == "/domofon/relays"
        return httpx.Response(
            200,
            json=[
                {
                    "RELAY_ID": 84571,
                    "RELAY_DESCR": "Подъезд 1",
                    "ADDRESS": "ул. Ленина, 1",
                    "ENTRANCE_UID": "uuid-1",
                    "PORCH_NUM": "1",
                    "STATUS_CODE": "0",
                    "MAC_ADDR": "AA:BB",
                },
                {"RELAY_ID": "84571", "ADDRESS": "дубликат"},
                {"ADDRESS": "без RELAY_ID"},
            ],
        )

    with make_client(handler) as client:
        client.set_token("tok")
        domofons = client.get_domofons()

    assert len(domofons) == 1
    domofon = domofons[0]
    assert domofon.relay_id == "84571"
    assert domofon.title == "Подъезд 1"
    assert domofon.address == "ул. Ленина, 1"
    assert domofon.porch == "1"
    assert domofon.status_code == "0"
    assert domofon.raw["MAC_ADDR"] == "AA:BB"


def test_relays_title_falls_back_to_relay_type():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"RELAY_ID": "1", "RELAY_TYPE": "Калитка"}])

    with make_client(handler) as client:
        client.set_token("tok")
        assert client.get_domofons()[0].title == "Калитка"


def test_open_success_returns_status_code():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/domofon/relays/84571/open"
        assert request.url.params["from"] == "app"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(200, json={"statusCode": 0, "message": "ok"})

    with make_client(handler) as client:
        client.set_token("tok")
        result = client.open_domofon("84571")

    assert result.status_code == 0
    assert result.raw["message"] == "ok"


def test_open_nonzero_status_raises_domofon_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"statusCode": 3, "message": "denied"})

    with make_client(handler) as client:
        client.set_token("tok")
        with pytest.raises(DomofonError) as excinfo:
            client.open_domofon("84571")

    assert excinfo.value.status_code == 3
    assert excinfo.value.raw["message"] == "denied"


def test_open_missing_status_code_raises_domofon_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": "ok"})

    with make_client(handler) as client:
        client.set_token("tok")
        with pytest.raises(DomofonError) as excinfo:
            client.open_domofon("84571")

    assert excinfo.value.status_code == -1


def test_open_5xx_is_network_error_not_domofon_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    with make_client(handler) as client:
        client.set_token("tok")
        with pytest.raises(NetworkError) as excinfo:
            client.open_domofon("84571")

    assert not isinstance(excinfo.value, DomofonError)


def test_timeout_is_network_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with make_client(handler) as client:
        client.set_token("tok")
        with pytest.raises(NetworkError):
            client.open_domofon("84571")


def test_connect_error_is_network_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with make_client(handler) as client:
        with pytest.raises(NetworkError):
            client.login("79990000000", "secret")


def test_open_without_token_does_not_hit_network():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("network must not be used")

    with make_client(handler) as client:
        with pytest.raises(AuthError):
            client.open_domofon("84571")


def test_logout_forgets_token():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"TOKEN": "tok"})

    with make_client(handler) as client:
        client.login("79990000000", "secret")
        client.logout()
        with pytest.raises(AuthError):
            client.get_domofons()


def test_password_is_never_logged(caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"TOKEN": "tok"})

    caplog.set_level(logging.DEBUG, logger="is74.client")
    with make_client(handler) as client:
        client.login("79990000000", "super-secret-password")

    assert "super-secret-password" not in caplog.text
    assert "tok" not in caplog.text


def test_check_token_true_and_sends_bearer():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/token/check"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(200, json={})

    with make_client(handler) as client:
        client.set_token("tok")
        assert client.check_token() is True


def test_check_token_401_returns_false_without_exception():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="<html>Unauthorized</html>")

    with make_client(handler) as client:
        client.set_token("expired")
        assert client.check_token() is False


def test_check_token_network_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with make_client(handler) as client:
        client.set_token("tok")
        with pytest.raises(NetworkError):
            client.check_token()


def test_check_token_timeout():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with make_client(handler) as client:
        client.set_token("tok")
        with pytest.raises(NetworkError):
            client.check_token()


def test_check_token_without_token_skips_network():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("network must not be used")

    with make_client(handler) as client:
        assert client.check_token() is False
