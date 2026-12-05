"""Login screen. It never touches the network: it only emits signals."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import config

WINDOW_WIDTH = 360
WINDOW_HEIGHT = 480


class LoginWindow(QWidget):
    login_requested = Signal(str, str, bool)
    retry_requested = Signal()
    minimize_to_tray_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._busy = False
        self._close_handler = None

        self.setWindowTitle(config.APP_NAME)
        self.setFixedSize(WINDOW_WIDTH, WINDOW_HEIGHT)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("Домофон Интерсвязи")
        title.setObjectName("title")
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        self.tray_button = QPushButton("В трей")
        self.tray_button.setFlat(True)
        self.tray_button.setFixedWidth(64)
        self.tray_button.clicked.connect(self.minimize_to_tray_requested)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.tray_button)
        layout.addLayout(header)

        subtitle = QLabel("Вход в аккаунт")
        subtitle.setStyleSheet("color: #666;")
        layout.addWidget(subtitle)

        self.login_edit = QLineEdit()
        self.login_edit.setPlaceholderText("Телефон или e-mail")
        self.login_edit.setClearButtonEnabled(True)
        layout.addWidget(self.login_edit)

        self.password_edit = QLineEdit()
        self.password_edit.setPlaceholderText("Пароль")
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.password_edit)

        self.remember_check = QCheckBox("Запомнить меня")
        self.remember_check.setChecked(True)
        layout.addWidget(self.remember_check)

        self.login_button = QPushButton("Войти")
        self.login_button.setDefault(True)
        layout.addWidget(self.login_button)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        layout.addWidget(self.status_label)

        self.retry_button = QPushButton("Повторить")
        self.retry_button.hide()
        layout.addWidget(self.retry_button)

        layout.addStretch(1)

        self.login_button.clicked.connect(self.submit)
        self.login_edit.returnPressed.connect(self.submit)
        self.password_edit.returnPressed.connect(self.submit)
        self.retry_button.clicked.connect(self._on_retry)

    def set_close_handler(self, handler) -> None:
        self._close_handler = handler

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._close_handler is not None and self._close_handler(self, event):
            return
        super().closeEvent(event)

    def set_tray_available(self, available: bool) -> None:
        self.tray_button.setVisible(available)

    def prefill(self, username: str) -> None:
        if username:
            self.login_edit.setText(username)

    def clear_password(self) -> None:
        self.password_edit.clear()

    def submit(self) -> None:
        if self._busy:
            return
        username = self.login_edit.text().strip()
        password = self.password_edit.text()
        if not username or not password:
            self.show_error("Введите логин и пароль.")
            return
        self.retry_button.hide()
        self.login_requested.emit(username, password, self.remember_check.isChecked())

    def set_busy(self, busy: bool, text: str = "Вход...") -> None:
        self._busy = busy
        for widget in (
            self.login_edit,
            self.password_edit,
            self.remember_check,
            self.login_button,
            self.tray_button,
        ):
            widget.setEnabled(not busy)
        self.progress.setVisible(busy)
        if busy:
            self.retry_button.hide()
            self.show_info(text)

    def show_info(self, text: str) -> None:
        self._set_status(text, error=False)
        self.retry_button.hide()

    def show_error(self, text: str, *, retry: bool = False) -> None:
        self._set_status(text, error=True)
        self.retry_button.setVisible(retry)

    def status_text(self) -> str:
        return self.status_label.text()

    def _set_status(self, text: str, *, error: bool) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: #b00020;" if error else "color: #444;")
        self.status_label.show()

    def _on_retry(self) -> None:
        self.retry_button.hide()
        self.retry_requested.emit()
