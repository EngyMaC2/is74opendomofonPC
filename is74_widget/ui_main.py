"""Main screen: domofon list and open buttons. No network here."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import config
from .is74_client import Domofon

WINDOW_WIDTH = 360
WINDOW_HEIGHT = 480


class DomofonRow(QFrame):
    open_requested = Signal(str)

    def __init__(self, domofon: Domofon, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._domofon = domofon
        self.setObjectName("domofonRow")
        self.setStyleSheet(
            "QFrame#domofonRow { border: 1px solid #ddd; border-radius: 6px; }"
        )

        details = domofon.address
        if domofon.porch:
            details = f"{details}, подъезд {domofon.porch}" if details else f"Подъезд {domofon.porch}"

        tooltip = [f"RELAY_ID: {domofon.relay_id}"]
        if domofon.status_code is not None:
            tooltip.append(f"STATUS_CODE: {domofon.status_code}")
        self.setToolTip("\n".join(tooltip))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(2)
        title = QLabel(domofon.title)
        title.setStyleSheet("font-weight: 600;")
        title.setWordWrap(True)
        subtitle = QLabel(details)
        subtitle.setStyleSheet("color: #666; font-size: 11px;")
        subtitle.setWordWrap(True)
        text_layout.addWidget(title)
        if details:
            text_layout.addWidget(subtitle)

        self.open_button = QPushButton("Открыть")
        self.open_button.setFixedWidth(96)
        self.open_button.clicked.connect(lambda: self.open_requested.emit(domofon.relay_id))

        layout.addLayout(text_layout, 1)
        layout.addWidget(self.open_button)

    def set_busy(self, busy: bool) -> None:
        self.open_button.setEnabled(not busy)
        self.open_button.setText("Открываю..." if busy else "Открыть")


class MainWindow(QWidget):
    logout_requested = Signal()
    open_requested = Signal(str)
    retry_requested = Signal()
    minimize_to_tray_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: dict[str, DomofonRow] = {}
        self._close_handler = None

        self.setWindowTitle(config.APP_NAME)
        self.setFixedSize(WINDOW_WIDTH, WINDOW_HEIGHT)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("Мои домофоны")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.tray_button = QPushButton("В трей")
        self.tray_button.setFlat(True)
        self.tray_button.setFixedWidth(64)
        self.tray_button.clicked.connect(self.minimize_to_tray_requested)
        self.logout_button = QPushButton("Выйти")
        self.logout_button.setFixedWidth(64)
        self.logout_button.clicked.connect(self.logout_requested)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.tray_button)
        header.addWidget(self.logout_button)
        layout.addLayout(header)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        self._rows_layout = QVBoxLayout(container)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(8)
        self._rows_layout.addStretch(1)
        self._scroll.setWidget(container)
        layout.addWidget(self._scroll, 1)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        layout.addWidget(self.status_label)

        self.retry_button = QPushButton("Повторить")
        self.retry_button.hide()
        self.retry_button.clicked.connect(self._on_retry)
        layout.addWidget(self.retry_button)

    def set_close_handler(self, handler) -> None:
        self._close_handler = handler

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._close_handler is not None and self._close_handler(self, event):
            return
        super().closeEvent(event)

    def set_tray_available(self, available: bool) -> None:
        self.tray_button.setVisible(available)

    def set_domofons(self, domofons: list[Domofon]) -> None:
        self._clear_rows()
        for domofon in domofons:
            row = DomofonRow(domofon)
            row.open_requested.connect(self.open_requested)
            self._rows_layout.insertWidget(self._rows_layout.count() - 1, row)
            self._rows[domofon.relay_id] = row
        if not domofons:
            self.set_status("Домофоны не найдены.", error=False)

    def row_count(self) -> int:
        return len(self._rows)

    def set_busy(self, relay_id: str, busy: bool) -> None:
        row = self._rows.get(relay_id)
        if row is not None:
            row.set_busy(busy)

    def set_status(self, text: str, *, error: bool = False) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: #b00020;" if error else "color: #444;")
        self.status_label.show()
        if not error:
            self.retry_button.hide()

    def status_text(self) -> str:
        return self.status_label.text()

    def show_retry(self, visible: bool) -> None:
        self.retry_button.setVisible(visible)

    def reset(self) -> None:
        self._clear_rows()
        self.status_label.clear()
        self.status_label.hide()
        self.retry_button.hide()

    def _clear_rows(self) -> None:
        for row in self._rows.values():
            self._rows_layout.removeWidget(row)
            row.deleteLater()
        self._rows.clear()

    def _on_retry(self) -> None:
        self.retry_button.hide()
        self.retry_requested.emit()
