"""Tests for the CLI check script (no real network, no real credentials)."""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from is74_widget import test_api
from is74_widget.is74_client import Domofon, DomofonError, LoginResult, OpenResult

PASSWORD = "super-secret-password"


class FakeClient:
    opened: list[str] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self) -> FakeClient:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def close(self) -> None:
        pass

    def login(self, username: str, password: str) -> LoginResult:
        assert password == PASSWORD
        return LoginResult("tok", "2030-01-01 00:00:00")

    def get_domofons(self) -> list[Domofon]:
        return [
            Domofon("84571", "Подъезд 1", "ул. Ленина, 1", "uuid-1", "1", "0", {}),
            Domofon("84572", "Калитка", "ул. Ленина, 1", None, None, "0", {}),
        ]

    def open_domofon(self, relay_id: str) -> OpenResult:
        FakeClient.opened.append(relay_id)
        return OpenResult(0, {"statusCode": 0})


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IS74_LOGIN", "79990000000")
    monkeypatch.setenv("IS74_PASSWORD", PASSWORD)
    monkeypatch.delenv("IS74_DEBUG", raising=False)
    FakeClient.opened = []
    monkeypatch.setattr(test_api, "Is74Client", FakeClient)
    return FakeClient


def test_missing_credentials_exit_without_network(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("IS74_LOGIN", raising=False)
    monkeypatch.delenv("IS74_PASSWORD", raising=False)

    def boom(*args, **kwargs):
        raise AssertionError("network transport must not be created")

    monkeypatch.setattr(httpx, "HTTPTransport", boom)

    assert test_api.main([]) == 2
    captured = capsys.readouterr()
    assert "IS74_LOGIN" in captured.err
    assert "Сетевые запросы не выполнялись" in captured.err


def test_missing_password_exit_without_network(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IS74_LOGIN", "79990000000")
    monkeypatch.delenv("IS74_PASSWORD", raising=False)

    def boom(*args, **kwargs):
        raise AssertionError("network transport must not be created")

    monkeypatch.setattr(httpx, "HTTPTransport", boom)

    assert test_api.main([]) == 2
    assert "IS74_LOGIN" in capsys.readouterr().err


def test_lists_domofons_without_opening(env, capsys):
    assert test_api.main([]) == 0
    captured = capsys.readouterr()
    assert "84571" in captured.out
    assert "Подъезд 1" in captured.out
    assert "STATUS_CODE=0" in captured.out
    assert "Дверь не открывалась" in captured.out
    assert env.opened == []


def test_open_requires_explicit_known_relay_id(env, capsys):
    assert test_api.main(["--open", "999"]) == 1
    captured = capsys.readouterr()
    assert "не найден" in captured.err
    assert "84571" in captured.err
    assert env.opened == []


def test_open_explicit_relay_id(env, capsys):
    assert test_api.main(["--open", "84572"]) == 0
    captured = capsys.readouterr()
    assert env.opened == ["84572"]
    assert "Дверь открыта" in captured.out


def test_open_reports_raw_status_code(env, monkeypatch, capsys):
    class Failing(FakeClient):
        def open_domofon(self, relay_id: str) -> OpenResult:
            raise DomofonError("denied", status_code=3, raw={"statusCode": 3})

    monkeypatch.setattr(test_api, "Is74Client", Failing)

    assert test_api.main(["--open", "84571"]) == 1
    assert "код 3" in capsys.readouterr().err


def test_password_is_not_printed(env, capsys):
    test_api.main([])
    captured = capsys.readouterr()
    assert PASSWORD not in captured.out + captured.err


def test_dotenv_credentials_are_used(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("IS74_LOGIN", raising=False)
    monkeypatch.delenv("IS74_PASSWORD", raising=False)
    (tmp_path / ".env").write_text(
        f"IS74_LOGIN=79990000000\nIS74_PASSWORD={PASSWORD}\n", encoding="utf-8"
    )
    monkeypatch.setattr(test_api, "Is74Client", FakeClient)
    FakeClient.opened = []

    assert test_api.main([]) == 0


def test_describe_access_end():
    now = datetime(2026, 1, 1, 12, 0, 0)
    assert "осталось 30 мин" in test_api.describe_access_end("2026-01-01 12:30:00", now=now)
    assert "осталось 10 ч" in test_api.describe_access_end("2026-01-01 22:00:00", now=now)
    assert "осталось 2 дн" in test_api.describe_access_end("2026-01-03 12:00:00", now=now)
    assert "истёк" in test_api.describe_access_end("2025-12-31 12:00:00", now=now)
    assert "неизвестен" in test_api.describe_access_end(None)
    assert "до завтра" in test_api.describe_access_end("завтра")
