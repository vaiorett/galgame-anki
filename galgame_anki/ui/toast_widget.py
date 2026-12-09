"""轻量右下角浮动通知条（支援「一键收录 → ↩ 撤销」，永不抢占游戏／mpv 焦点）。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.adapters.window_pin import TOAST_WINDOW_TITLE
from galgame_anki.ui.theme import get_palette


class FloatingUndoToast(QWidget):
    """屏幕右下角置顶浮动提示条：显示「已收录『xxx』｜↩ 撤销」，6 秒后自动收起。"""

    undo_requested = Signal("qint64", str)  # Anki 的笔记 ID 为毫秒时间戳。

    def __init__(self, theme_name: str = "starlight", parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setWindowTitle(TOAST_WINDOW_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._theme_name = theme_name
        self._pending_note_id: int = 0
        self._pending_lemma: str = ""
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

        self._build_ui()
        self.apply_theme(theme_name)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)

        self.card = QFrame()
        self.card.setObjectName("UndoToastCard")
        row = QHBoxLayout(self.card)
        row.setContentsMargins(10, 4, 8, 4)
        row.setSpacing(7)

        self.msg_label = QLabel("")
        self.msg_label.setWordWrap(False)
        row.addWidget(self.msg_label)

        self.undo_btn = QPushButton("↩ 撤销")
        self.undo_btn.setObjectName("UndoToastBtn")
        self.undo_btn.setFixedHeight(20)
        self.undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undo_btn.clicked.connect(self._on_undo_clicked)
        row.addWidget(self.undo_btn)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("UndoToastClose")
        self.close_btn.setFixedSize(18, 18)
        self.close_btn.clicked.connect(self.hide)
        row.addWidget(self.close_btn)

        root.addWidget(self.card)

    def apply_theme(self, theme_name: str) -> None:
        self._theme_name = theme_name
        p = get_palette(theme_name)
        dark = theme_name == "starlight"
        bg = "rgba(26, 30, 36, 0.78)" if dark else "rgba(244, 240, 231, 0.88)"
        border = "rgba(125, 181, 155, 0.30)" if dark else "rgba(150, 142, 128, 0.42)"
        txt_fg = "#c9c4b8" if dark else "#565047"
        undo_fg = "#98a4b5" if dark else "#7d7468"
        self.card.setStyleSheet(
            f"""
            QFrame#UndoToastCard {{
                background-color: {bg};
                border: 1px solid {border};
                border-radius: 12px;
            }}
            QLabel {{
                color: {txt_fg};
                font-size: 11.5px;
                font-weight: 400;
                background: transparent;
            }}
            QPushButton#UndoToastBtn {{
                background: transparent;
                color: {undo_fg};
                border: none;
                border-radius: 6px;
                padding: 0px 5px;
                font-size: 11px;
                font-weight: 500;
            }}
            QPushButton#UndoToastBtn:hover {{
                color: {p.accent_pink};
                background-color: rgba(156, 90, 105, 0.12);
            }}
            QPushButton#UndoToastClose {{
                background: transparent;
                color: {p.text_muted};
                border: none;
                padding: 0px;
                min-width: 16px;
                font-size: 11px;
                font-weight: 400;
            }}
            QPushButton#UndoToastClose:hover {{
                color: {p.accent_pink};
            }}
            """
        )

    def show_mined(self, message: str, note_id: int = 0, lemma: str = "", duration_ms: int = 3000) -> None:
        """以低调细长轻语胶囊显示收录通知（duration_ms 后静默收起）。"""
        self._pending_note_id = int(note_id or 0)
        self._pending_lemma = lemma
        self.msg_label.setText(message)
        self.undo_btn.setVisible(self._pending_note_id > 0)
        self.undo_btn.setEnabled(True)
        self.adjustSize()
        self._position_bottom_right()
        self.show()
        self.raise_()
        self._hide_timer.start(duration_ms)

    def show_info(self, message: str, duration_ms: int = 2400) -> None:
        """显示简短低调状态讯息（不含撤销按钮）。"""
        self.show_mined(message, note_id=0, lemma="", duration_ms=duration_ms)

    def _position_bottom_right(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        w = max(self.sizeHint().width(), 160)
        h = max(self.sizeHint().height(), 28)
        self.resize(w, h)
        x = area.x() + area.width() - w - 16
        y = area.y() + area.height() - h - 18
        self.move(max(area.x() + 8, x), max(area.y() + 8, y))

    def _on_undo_clicked(self) -> None:
        if self._pending_note_id <= 0:
            self.hide()
            return
        nid = self._pending_note_id
        lemma = self._pending_lemma
        self._pending_note_id = 0
        self.undo_btn.setEnabled(False)
        self.undo_btn.hide()
        self.msg_label.setText(f"↩ 正在撤销「{lemma}」…")
        self.adjustSize()
        self._position_bottom_right()
        self.undo_requested.emit(nid, lemma)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self.isVisible():
            self._hide_timer.start(2200)
        super().leaveEvent(event)
