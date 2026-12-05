"""Application entry point: windows, tray, session lifecycle and thread pool.

All network calls run in QRunnable tasks; the GUI thread only reacts to their
signals. The client does no I/O, storage is the only place that touches the
session file.
"""

from __future__ import annotations

import logging
import os
import sys
from functools import partial
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import config, storage
from .is74_client import (
    AuthError,
    Domofon,
    DomofonError,
    Is74Client,
    LoginResult,
    NetworkError,
    OpenResult,
    TokenExpired,
)
from .ui_login import LoginWindow
from .ui_main import MainWindow

_LOG = logging.getLogger("is74.ui")

SHUTDOWN_TIMEOUT_MS = 5000


class Task(QRunnable):
    """Runs a callable in the thread pool and reports back via signals."""

    class Signals(QObject):
        finished = Signal(object)
        failed = Signal(object)

    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.signals = Task.Signals()
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as err:  # forwarded to the GUI thread as a typed error
            self.signals.failed.emit(err)
        else:
            self.signals.finished.emit(result)


class Is74App:
    def __init__(self, app: QApplication, *, client: Is74Client | None = None) -> None:
        self._app = app
        self._client = client or Is74Client()
        self._pool = QThreadPool.globalInstance()
        self._tasks: set[Task] = set()
        self._tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._retry: Callable[[], None] | None = None
        self._active_relay: str | None = None
        self._username = ""
        self._remember = True
        self._storage_warning: str | None = None
        self._shutdown = False

        self.login_window = LoginWindow()
        self.main_window = MainWindow()
        icon = _make_icon()
        for window in (self.login_window, self.main_window):
            window.setWindowIcon(icon)
            window.set_close_handler(self._on_close)

        self._connect_windows()
        self._setup_tray()
        self._app.aboutToQuit.connect(self.shutdown)

    # --- public API --------------------------------------------------------

    @property
    def tray_available(self) -> bool:
        return self._tray is not None

    @property
    def client(self) -> Is74Client:
        return self._client

    def start(self) -> None:
        self._login_ready()
        self.login_window.show()
        session = storage.load_session()
        if not session:
            return
        self._username = str(session.get("username") or "")
        self.login_window.prefill(self._username)
        self._client.set_token(str(session.get("token")))
        self._check_session()

    def logout(self) -> None:
        self._drop_session("Вы вышли из аккаунта.")

    def toggle_windows(self) -> None:
        visible = [w for w in (self.main_window, self.login_window) if w.isVisible()]
        if visible:
            for window in visible:
                window.hide()
            return
        window = self.main_window if self.main_window.row_count() > 0 else self.login_window
        window.show()
        window.raise_()
        window.activateWindow()

    def run_task(
        self,
        fn: Callable[[], Any],
        on_ok: Callable[[Any], None] | None = None,
        on_err: Callable[[BaseException], None] | None = None,
    ) -> None:
        task = Task(fn)
        self._tasks.add(task)
        task.signals.finished.connect(partial(self._task_done, task, on_ok))
        task.signals.failed.connect(partial(self._task_failed, task, on_err))
        self._pool.start(task)

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        self._pool.waitForDone(SHUTDOWN_TIMEOUT_MS)
        if self._tray is not None:
            self._tray.hide()
        self._client.close()

    def quit(self) -> None:
        self.shutdown()
        self._app.quit()

    # --- setup -------------------------------------------------------------

    def _connect_windows(self) -> None:
        self.login_window.login_requested.connect(self._on_login_requested)
        self.login_window.retry_requested.connect(self._on_retry)
        self.login_window.minimize_to_tray_requested.connect(self._hide_windows)
        self.main_window.logout_requested.connect(self.logout)
        self.main_window.open_requested.connect(self._on_open_requested)
        self.main_window.retry_requested.connect(self._on_retry)
        self.main_window.minimize_to_tray_requested.connect(self._hide_windows)

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            _LOG.info("трей недоступен, режим обычного окна")
            self._app.setQuitOnLastWindowClosed(True)
            return

        self._app.setQuitOnLastWindowClosed(False)
        self._tray = QSystemTrayIcon(_make_icon(), self._app)
        self._tray.setToolTip(config.APP_NAME)
        self._tray_menu = QMenu()
        toggle = QAction("Показать/Скрыть", self._tray_menu)
        toggle.triggered.connect(self.toggle_windows)
        quit_action = QAction("Выход", self._tray_menu)
        quit_action.triggered.connect(self.quit)
        self._tray_menu.addAction(toggle)
        self._tray_menu.addSeparator()
        self._tray_menu.addAction(quit_action)
        self._tray.setContextMenu(self._tray_menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    def _login_ready(self) -> None:
        self.login_window.set_tray_available(self.tray_available)
        self.main_window.set_tray_available(self.tray_available)

    # --- window / tray callbacks -------------------------------------------

    def _on_close(self, window, event) -> bool:
        if self.tray_available:
            window.hide()
            event.ignore()
            return True
        return False

    def _hide_windows(self) -> None:
        for window in (self.main_window, self.login_window):
            window.hide()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.toggle_windows()

    # --- session -----------------------------------------------------------

    def _check_session(self) -> None:
        self.login_window.set_busy(True, "Проверяю сессию...")
        self._retry = None
        self.run_task(self._client.check_token, self._on_session_checked, self._on_session_error)

    def _on_session_checked(self, valid: bool) -> None:
        if valid:
            self._load_domofons()
            return
        self._drop_session("Сессия истекла, войдите заново.")

    def _on_session_error(self, err: BaseException) -> None:
        self.login_window.set_busy(False)
        if isinstance(err, NetworkError):
            self._retry = self._check_session
            self.login_window.show_error(f"Нет связи: {err}", retry=True)
            return
        self.login_window.show_error(f"Не удалось проверить сессию: {err}")

    def _drop_session(self, message: str) -> None:
        self._client.logout()
        try:
            storage.clear_session()
        except storage.StorageError as err:
            _LOG.warning("не удалось очистить сессию: %s", err)
        self._main_reset()
        self.login_window.set_busy(False)
        self.login_window.prefill(self._username)
        self.login_window.clear_password()
        self.login_window.show()
        self.login_window.raise_()
        self.login_window.show_info(message)
        self._retry = None

    def _main_reset(self) -> None:
        self.main_window.reset()
        self.main_window.hide()
        self._active_relay = None

    # --- login -------------------------------------------------------------

    def _on_login_requested(self, username: str, password: str, remember: bool) -> None:
        self._username = username
        self._remember = remember
        self.login_window.set_busy(True, "Вход...")
        self._retry = None
        self.run_task(
            partial(self._client.login, username, password),
            self._on_login_ok,
            self._on_login_error,
        )

    def _on_login_ok(self, result: LoginResult) -> None:
        self._storage_warning = None
        try:
            if self._remember:
                storage.save_session(
                    {
                        "token": result.token,
                        "access_end": result.access_end,
                        "username": self._username,
                    }
                )
            else:
                storage.clear_session()
        except storage.StorageError as err:
            _LOG.warning("не удалось сохранить сессию: %s", err)
            self._storage_warning = "Не удалось сохранить сессию на диск."
        self._load_domofons()

    def _on_login_error(self, err: BaseException) -> None:
        self.login_window.set_busy(False)
        self._retry = None
        if isinstance(err, AuthError):
            self.login_window.clear_password()
            self.login_window.show_error(str(err))
            return
        if isinstance(err, NetworkError):
            self._retry = self.login_window.submit
            self.login_window.show_error(f"Ошибка сети: {err}", retry=True)
            return
        self.login_window.show_error(f"Не удалось войти: {err}")

    # --- domofons ----------------------------------------------------------

    def _load_domofons(self) -> None:
        self.login_window.set_busy(True, "Загружаю домофоны...")
        self._retry = None
        self.run_task(self._client.get_domofons, self._on_domofons_ok, self._on_domofons_error)

    def _on_domofons_ok(self, domofons: list[Domofon]) -> None:
        self.login_window.set_busy(False)
        self.main_window.set_domofons(domofons)
        self.login_window.hide()
        self.main_window.show()
        self.main_window.raise_()
        self.main_window.activateWindow()
        if self._storage_warning:
            self.main_window.set_status(self._storage_warning, error=True)

    def _on_domofons_error(self, err: BaseException) -> None:
        if isinstance(err, TokenExpired):
            self._drop_session("Сессия истекла, войдите заново.")
            return
        self.login_window.set_busy(False)
        if isinstance(err, NetworkError):
            self._retry = self._load_domofons
            self.login_window.show_error(f"Ошибка сети: {err}", retry=True)
            return
        self.login_window.show_error(f"Не удалось загрузить домофоны: {err}")

    # --- open door ---------------------------------------------------------

    def _on_open_requested(self, relay_id: str) -> None:
        if self._active_relay is not None:
            return
        self._active_relay = relay_id
        self.main_window.set_busy(relay_id, True)
        self.main_window.show_retry(False)
        self.main_window.set_status("Открываю...", error=False)
        self.run_task(
            partial(self._client.open_domofon, relay_id),
            partial(self._on_open_ok, relay_id),
            partial(self._on_open_error, relay_id),
        )

    def _on_open_ok(self, relay_id: str, result: OpenResult) -> None:
        self._active_relay = None
        self.main_window.set_busy(relay_id, False)
        self.main_window.set_status("Дверь открыта.")

    def _on_open_error(self, relay_id: str, err: BaseException) -> None:
        self._active_relay = None
        self.main_window.set_busy(relay_id, False)
        if isinstance(err, TokenExpired):
            self._drop_session("Сессия истекла, войдите заново.")
            return
        if isinstance(err, DomofonError):
            self.main_window.set_status(
                f"Ошибка: сервер вернул код {err.status_code}.", error=True
            )
            return
        if isinstance(err, NetworkError):
            self._retry = partial(self._on_open_requested, relay_id)
            self.main_window.set_status(f"Ошибка сети: {err}", error=True)
            self.main_window.show_retry(True)
            return
        self.main_window.set_status(f"Ошибка: {err}", error=True)

    # --- retry -------------------------------------------------------------

    def _on_retry(self) -> None:
        action = self._retry
        self._retry = None
        if action is not None:
            action()

    # --- task bookkeeping --------------------------------------------------

    def _task_done(self, task: Task, callback, result: Any) -> None:
        self._tasks.discard(task)
        if callback is not None:
            callback(result)

    def _task_failed(self, task: Task, callback, error: BaseException) -> None:
        self._tasks.discard(task)
        if callback is not None:
            callback(error)


def _make_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2d6cdf"))
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    painter.setBrush(QColor("white"))
    painter.drawEllipse(25, 15, 14, 14)
    painter.drawRect(30, 27, 4, 21)
    painter.end()
    return QIcon(pixmap)


def _configure_logging() -> None:
    level = logging.DEBUG if os.environ.get("IS74_DEBUG") == "1" else logging.INFO
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")


def main(argv: list[str] | None = None) -> int:
    _configure_logging()
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(config.APP_NAME)
    app.setApplicationDisplayName(config.APP_NAME)
    app.setWindowIcon(_make_icon())
    controller = Is74App(app)
    controller.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
