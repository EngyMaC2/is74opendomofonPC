"""Headless UI smoke tests: offscreen Qt, fake client, real thread pool."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QSystemTrayIcon  # noqa: E402

from is74_widget import main as app_main  # noqa: E402
from is74_widget import storage  # noqa: E402
from is74_widget.is74_client import (  # noqa: E402
    AuthError,
    Domofon,
    DomofonError,
    LoginResult,
    NetworkError,
    OpenResult,
    TokenExpired,
)
from is74_widget.ui_login import LoginWindow  # noqa: E402
from is74_widget.ui_main import MainWindow  # noqa: E402

DOMOFONS = [
    Domofon("84571", "Подъезд 1", "ул. Ленина, 1", "uuid-1", "1", "0", {}),
    Domofon("84572", "Калитка", "ул. Ленина, 1", None, None, "1", {}),
]


class FakeClient:
    def __init__(
        self,
        *,
        login_error: BaseException | None = None,
        login_delay: float = 0.0,
        token_valid: bool = True,
        open_error: BaseException | None = None,
        open_delay: float = 0.0,
    ) -> None:
        self.login_error = login_error
        self.login_delay = login_delay
        self.token_valid = token_valid
        self.open_error = open_error
        self.open_delay = open_delay
        self.token: str | None = None
        self.opened: list[str] = []
        self.closed = False

    def set_token(self, token: str | None) -> None:
        self.token = token

    def logout(self) -> None:
        self.token = None

    def login(self, username: str, password: str) -> LoginResult:
        if self.login_delay:
            time.sleep(self.login_delay)
        if self.login_error is not None:
            raise self.login_error
        self.token = "tok"
        return LoginResult("tok", "2030-01-01 00:00:00")

    def check_token(self) -> bool:
        return self.token_valid

    def get_domofons(self) -> list[Domofon]:
        return list(DOMOFONS)

    def open_domofon(self, relay_id: str) -> OpenResult:
        if self.open_delay:
            time.sleep(self.open_delay)
        if self.open_error is not None:
            raise self.open_error
        self.opened.append(relay_id)
        return OpenResult(0, {"statusCode": 0})

    def close(self) -> None:
        self.closed = True


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def session_store(monkeypatch):
    state = {"saved": None, "cleared": 0}

    monkeypatch.setattr(storage, "load_session", lambda **kwargs: state["saved"])

    def save(data, **kwargs):
        state["saved"] = dict(data)

    def clear(**kwargs):
        state["saved"] = None
        state["cleared"] += 1

    monkeypatch.setattr(storage, "save_session", save)
    monkeypatch.setattr(storage, "clear_session", clear)
    return state


@pytest.fixture
def make_controller(qapp, monkeypatch, session_store):
    created = []

    def factory(client=None):
        monkeypatch.setattr(
            QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False)
        )
        controller = app_main.Is74App(qapp, client=client or FakeClient())
        controller.start()
        created.append(controller)
        return controller

    yield factory

    for controller in created:
        controller.shutdown()
        controller.login_window.close()
        controller.main_window.close()


def wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        QTest.qWait(5)
    QApplication.processEvents()
    return predicate()


def _fill_and_submit(controller) -> None:
    controller.login_window.login_edit.setText("79990000000")
    controller.login_window.password_edit.setText("pw")
    controller.login_window.login_button.click()


def test_widgets_construct(qapp):
    login = LoginWindow()
    main = MainWindow()
    main.set_domofons(DOMOFONS)

    assert (login.width(), login.height()) == (360, 480)
    assert login.minimumSize() == login.maximumSize()
    assert main.row_count() == 2


def test_successful_login_switches_to_main(make_controller, session_store):
    controller = make_controller()
    _fill_and_submit(controller)

    assert wait_until(lambda: controller.main_window.isVisible())
    assert controller.main_window.row_count() == 2
    assert not controller.login_window.isVisible()
    assert session_store["saved"]["token"] == "tok"
    assert session_store["saved"]["username"] == "79990000000"
    assert "password" not in session_store["saved"]


def test_auth_error_stays_on_login(make_controller, session_store):
    controller = make_controller(FakeClient(login_error=AuthError("Неверный логин и/или пароль.")))
    _fill_and_submit(controller)

    assert wait_until(lambda: "Неверный" in controller.login_window.status_text())
    assert controller.login_window.isVisible()
    assert not controller.main_window.isVisible()
    assert session_store["saved"] is None


def test_network_error_shows_retry_button(make_controller):
    controller = make_controller(FakeClient(login_error=NetworkError("нет сети")))
    _fill_and_submit(controller)

    assert wait_until(lambda: controller.login_window.retry_button.isVisible())
    assert "Ошибка сети" in controller.login_window.status_text()


def test_login_click_does_not_block_gui(make_controller):
    controller = make_controller(FakeClient(login_delay=0.4))

    started = time.monotonic()
    _fill_and_submit(controller)
    elapsed = time.monotonic() - started

    assert elapsed < 0.1, f"GUI thread blocked for {elapsed:.3f}s"
    assert wait_until(lambda: controller.main_window.isVisible())


def test_no_tray_falls_back_to_normal_window(qapp, monkeypatch, session_store):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    controller = app_main.Is74App(qapp, client=FakeClient())
    controller.start()

    assert controller.tray_available is False
    controller.login_window.close()
    assert not controller.login_window.isVisible()
    controller.shutdown()


def test_logout_clears_list_and_returns_to_login(make_controller, session_store):
    controller = make_controller()
    _fill_and_submit(controller)
    assert wait_until(lambda: controller.main_window.isVisible())

    controller.logout()

    assert controller.main_window.row_count() == 0
    assert not controller.main_window.isVisible()
    assert controller.login_window.isVisible()
    assert session_store["cleared"] >= 1


def test_open_door_status_and_double_click_guard(make_controller):
    client = FakeClient(open_delay=0.2)
    controller = make_controller(client)
    _fill_and_submit(controller)
    assert wait_until(lambda: controller.main_window.isVisible())

    controller.main_window.open_requested.emit("84571")
    controller.main_window.open_requested.emit("84571")

    assert wait_until(lambda: controller.main_window.status_text() == "Дверь открыта.")
    assert client.opened == ["84571"]


def test_open_nonzero_code_is_shown_as_is(make_controller):
    client = FakeClient(open_error=DomofonError("denied", status_code=3, raw={}))
    controller = make_controller(client)
    _fill_and_submit(controller)
    assert wait_until(lambda: controller.main_window.isVisible())

    controller.main_window.open_requested.emit("84571")

    assert wait_until(lambda: "код 3" in controller.main_window.status_text())


def test_expired_token_on_open_returns_to_login(make_controller, session_store):
    client = FakeClient(open_error=TokenExpired("expired"))
    controller = make_controller(client)
    _fill_and_submit(controller)
    assert wait_until(lambda: controller.main_window.isVisible())

    controller.main_window.open_requested.emit("84571")

    assert wait_until(lambda: controller.login_window.isVisible())
    assert controller.main_window.row_count() == 0
    assert session_store["cleared"] >= 1


def test_startup_with_valid_session_skips_login(qapp, monkeypatch, session_store):
    session_store["saved"] = {"token": "tok", "username": "79990000000"}
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    controller = app_main.Is74App(qapp, client=FakeClient(token_valid=True))
    controller.start()

    assert wait_until(lambda: controller.main_window.isVisible())
    assert controller.main_window.row_count() == 2
    assert controller.client.token == "tok"
    controller.shutdown()


def test_startup_with_expired_session_shows_login(qapp, monkeypatch, session_store):
    session_store["saved"] = {"token": "tok"}
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    controller = app_main.Is74App(qapp, client=FakeClient(token_valid=False))
    controller.start()

    assert wait_until(lambda: "Сессия истекла" in controller.login_window.status_text())
    assert controller.login_window.isVisible()
    assert session_store["cleared"] >= 1
    controller.shutdown()


def test_shutdown_waits_for_running_tasks(qapp, monkeypatch, session_store):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    controller = app_main.Is74App(qapp, client=FakeClient())

    done: list[bool] = []
    controller.run_task(lambda: (time.sleep(0.2), done.append(True)), None, None)

    started = time.monotonic()
    controller.shutdown()
    elapsed = time.monotonic() - started

    assert done == [True]
    assert elapsed >= 0.15, f"shutdown returned too early ({elapsed:.3f}s)"


class _FakeTray:
    def isVisible(self) -> bool:
        return True

    def hide(self) -> None:
        pass


class _FakeCloseEvent:
    def __init__(self) -> None:
        self.ignored = False

    def ignore(self) -> None:
        self.ignored = True

    def accept(self) -> None:
        pass


def test_close_hides_to_tray_when_available(make_controller):
    controller = make_controller()
    controller._tray = _FakeTray()

    event = _FakeCloseEvent()
    assert controller._on_close(controller.login_window, event) is True
    assert event.ignored
    assert not controller.login_window.isVisible()


def test_toggle_windows_shows_and_hides(make_controller):
    controller = make_controller()
    assert controller.login_window.isVisible()

    controller.toggle_windows()
    assert not controller.login_window.isVisible()

    controller.toggle_windows()
    assert controller.login_window.isVisible()
