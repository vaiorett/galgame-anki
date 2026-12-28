"""原生级「覆盖替换」沉浸式对话框覆盖层（直接盖住游戏原对话文字不看两份字幕、固定字幕区、右下角快捷切换与自订窗口大小、Yomitan 悬停查词）。"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QGuiApplication, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from galgame_anki.adapters.window_pin import (
    OVERLAY_FULLSCREEN_TITLE,
    OVERLAY_WINDOW_TITLE,
    POPUP_FULLSCREEN_TITLE,
    POPUP_WINDOW_TITLE,
    SIZE_DIALOG_TITLE,
    KWinOverlayPinner,
    TargetWindowSpec,
)
from galgame_anki.core.dictionary import DictionaryEngine
from galgame_anki.core.grammar_engine import OfflineGrammarEngine
from galgame_anki.core.phrase_matcher import build_phrase_token, find_phrase_for_token
from galgame_anki.core.sentence_store import SentenceRecord
from galgame_anki.core.tokenizer import Token
from galgame_anki.ui.lookup_popup import OverlayLookupPopup
from galgame_anki.ui.sentence_widget import (
    SUBTITLE_COLOR_PRESETS,
    InteractiveSentenceWidget,
    discover_japanese_fonts,
)
from galgame_anki.ui.theme import build_stylesheet, get_palette

OVERLAY_MIN_WIDTH = 220
OVERLAY_MAX_WIDTH = 2560
OVERLAY_MIN_HEIGHT = 60
OVERLAY_MAX_HEIGHT = 600
OVERLAY_DEFAULT_WIDTH = 820
OVERLAY_DEFAULT_HEIGHT = 128

OVERLAY_SIZE_PRESETS: tuple[tuple[str, int, int], ...] = (
    ("精简单行", 520, 88),
    ("标准", 820, 128),
    ("宽幅字幕", 1080, 136),
    ("双行精读", 920, 184),
)

# 三套精调视觉小说／动画底色默认（100% 遮盖原对话文字，不产生双字重影）
BACKDROP_PRESETS: dict[str, dict[str, str]] = {
    "transparent": {
        "label": "透明字幕",
        "opaque_bg": "rgba(0, 0, 0, 0.0)",
        "translucent_bg": "rgba(0, 0, 0, 0.0)",
        "idle_border": "transparent",
        "active_border": "transparent",
        "token_theme": "starlight",
    },
    "vn_dark": {
        "label": "深黑",
        "opaque_bg": "rgba(13, 17, 29, 0.985)",
        "translucent_bg": "rgba(13, 17, 29, 0.64)",
        "idle_border": "rgba(148, 163, 184, 0.14)",
        "active_border": "rgba(244, 114, 182, 0.72)",
        "token_theme": "starlight",
    },
    "vn_paper": {
        "label": "暖纸",
        "opaque_bg": "rgba(243, 239, 230, 0.985)",
        "translucent_bg": "rgba(243, 239, 230, 0.78)",
        "idle_border": "rgba(184, 132, 142, 0.22)",
        "active_border": "rgba(156, 90, 105, 0.65)",
        "token_theme": "sakura",
    },
    "cinema_black": {
        "label": "纯黑",
        "opaque_bg": "rgba(0, 0, 0, 0.98)",
        "translucent_bg": "rgba(0, 0, 0, 0.62)",
        "idle_border": "rgba(255, 255, 255, 0.08)",
        "active_border": "rgba(244, 114, 182, 0.68)",
        "token_theme": "starlight",
    },
}
BACKDROP_ORDER = ("transparent", "vn_dark", "vn_paper", "cinema_black")


def _lookup_popup_geometry(area: QRect, subtitles: QRect, size: QSize, anchor_x: int) -> QRect:
    """优先用字幕上方，再试下方与左右。每种位置都从可用区扣掉字幕。"""
    area = area.adjusted(8, 8, -8, -8)
    if area.isEmpty():
        return QRect()
    blocks = (
        QRect(area.left(), area.top(), area.width(), min(area.bottom() + 1, subtitles.top() - 6) - area.top()),
        QRect(area.left(), max(area.top(), subtitles.bottom() + 7), area.width(), area.bottom() + 1 - max(area.top(), subtitles.bottom() + 7)),
        QRect(area.left(), area.top(), min(area.right() + 1, subtitles.left() - 6) - area.left(), area.height()),
        QRect(max(area.left(), subtitles.right() + 7), area.top(), area.right() + 1 - max(area.left(), subtitles.right() + 7), area.height()),
    )
    candidates = [b for b in blocks if b.width() >= min(size.width(), 300) and b.height() >= min(size.height(), 132)]
    if not candidates:
        return QRect()
    block = next((b for b in candidates if b.width() >= size.width() and b.height() >= size.height()),
                 max(candidates, key=lambda b: min(b.width(), size.width()) * min(b.height(), size.height())))
    index = blocks.index(block)
    width, height = min(block.width(), size.width()), min(block.height(), size.height())
    x = min(max(anchor_x, block.left()), block.right() + 1 - width)
    y = min(max(subtitles.top(), block.top()), block.bottom() + 1 - height)
    if index == 0:
        y = block.bottom() + 1 - height
    elif index == 1:
        y = block.top()
    elif index == 2:
        x = block.right() + 1 - width
    elif index == 3:
        x = block.left()
    return QRect(x, y, width, height)


def _wayland_lookup_anchor(subtitles: QSize, cursor_x: int) -> QRect:
    return QRect(max(0, min(cursor_x, subtitles.width() - 1)), 0, 1, subtitles.height())


class _CornerMark(QWidget):
    """右下角缩放圆弧提示（平时极细低调，鼠标移至右下角缩放区时亮起）。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(7, 7)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._highlighted = False
        self._highlight_color = QColor("#F472B6")

    def set_highlight_color(self, color: str) -> None:
        self._highlight_color = QColor(color)
        if self._highlighted:
            self.update()

    def set_highlighted(self, highlighted: bool) -> None:
        flag = bool(highlighted)
        if self._highlighted != flag:
            self._highlighted = flag
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._highlighted:
            pen = QPen(self._highlight_color, 1.8)
        else:
            pen = QPen(self.palette().windowText().color(), 1.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(QRectF(-3, -3, 9, 9), 0, -90 * 16)


class OverlaySizeDialog(QDialog):
    """自订覆盖层窗口大小对话框（即时预览、默认尺寸、宽高滑杆、即时「应用」与数值微调）。"""

    size_changed = Signal(int, int)
    apply_requested = Signal(int, int)

    def __init__(
        self,
        current_width: int,
        current_height: int,
        *,
        theme_name: str = "sakura",
        max_width: int = OVERLAY_MAX_WIDTH,
        max_height: int = OVERLAY_MAX_HEIGHT,
        mpv_auto_fit_active: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setWindowTitle(SIZE_DIALOG_TITLE)
        self.setMinimumWidth(440)
        self._theme_name = theme_name
        self._mpv_auto_fit_active = bool(mpv_auto_fit_active)
        self._max_width = max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, int(max_width)))
        self._max_height = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, int(max_height)))
        self._orig_width = max(OVERLAY_MIN_WIDTH, min(self._max_width, int(current_width)))
        self._orig_height = max(OVERLAY_MIN_HEIGHT, min(self._max_height, int(current_height)))

        self.setStyleSheet(build_stylesheet(theme_name))
        self._build_ui()
        self._set_values(self._orig_width, self._orig_height, emit=False)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(11)

        hint_txt = "拖动滑杆时覆盖层会实时显示虚线预览框；点「应用」可立即生效并继续微调。"
        if self._mpv_auto_fit_active:
            hint_txt += "\n注：点击「应用」或「确定」后将自动暂停 mpv 自动缩放，确保你的自定义尺寸持久生效。"
        hint = QLabel(hint_txt)
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        root.addWidget(hint)

        # 常用默认尺寸
        p = get_palette(self._theme_name)
        preset_style = (
            f"QPushButton {{ background-color: {p.bg_card}; color: {p.text_primary}; "
            f"border: 1px solid {p.border}; border-radius: 8px; padding: 5px 8px; "
            f"font-size: 12px; font-weight: 500; }}"
            f"QPushButton:hover {{ border-color: {p.accent_pink}; color: {p.accent_pink}; }}"
            f"QPushButton:pressed {{ background-color: {p.pill_info_bg}; }}"
        )
        preset_wrap = QHBoxLayout()
        preset_wrap.setSpacing(6)
        self.preset_buttons: list[QPushButton] = []
        for label, pw, ph in OVERLAY_SIZE_PRESETS:
            clamped_w = min(pw, self._max_width)
            clamped_h = min(ph, self._max_height)
            btn = QPushButton(f"{label}\n{clamped_w}×{clamped_h}")
            btn.setMinimumHeight(44)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(preset_style)
            btn.clicked.connect(lambda _c=False, w=clamped_w, h=clamped_h: self._set_values(w, h, emit=True))
            preset_wrap.addWidget(btn, 1)
            self.preset_buttons.append(btn)
        root.addLayout(preset_wrap)

        # 精准宽高滑杆 + 数值输入
        form = QFormLayout()
        form.setSpacing(10)

        w_row = QHBoxLayout()
        w_row.setSpacing(8)
        self.width_slider = QSlider(Qt.Orientation.Horizontal)
        self.width_slider.setRange(OVERLAY_MIN_WIDTH, self._max_width)
        self.width_slider.setSingleStep(10)
        self.width_slider.setPageStep(40)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(OVERLAY_MIN_WIDTH, self._max_width)
        self.width_spin.setSingleStep(10)
        self.width_spin.setSuffix(" px")
        self.width_spin.setFixedWidth(104)
        self.width_slider.valueChanged.connect(self._on_width_slider)
        self.width_spin.valueChanged.connect(self._on_width_spin)
        w_row.addWidget(self.width_slider, 1)
        w_row.addWidget(self.width_spin)
        form.addRow("宽度：", w_row)

        h_row = QHBoxLayout()
        h_row.setSpacing(8)
        self.height_slider = QSlider(Qt.Orientation.Horizontal)
        self.height_slider.setRange(OVERLAY_MIN_HEIGHT, self._max_height)
        self.height_slider.setSingleStep(4)
        self.height_slider.setPageStep(16)
        self.height_spin = QSpinBox()
        self.height_spin.setRange(OVERLAY_MIN_HEIGHT, self._max_height)
        self.height_spin.setSingleStep(4)
        self.height_spin.setSuffix(" px")
        self.height_spin.setFixedWidth(104)
        self.height_slider.valueChanged.connect(self._on_height_slider)
        self.height_spin.valueChanged.connect(self._on_height_spin)
        h_row.addWidget(self.height_slider, 1)
        h_row.addWidget(self.height_spin)
        form.addRow("高度：", h_row)

        root.addLayout(form)

        self.status_label = QLabel("")
        self.status_label.setObjectName("MutedLabel")
        self.status_label.hide()
        root.addWidget(self.status_label)

        # 底部操作列
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.reset_btn = QPushButton("恢复默认")
        self.reset_btn.setObjectName("GhostBtn")
        self.reset_btn.clicked.connect(
            lambda: self._set_values(
                min(OVERLAY_DEFAULT_WIDTH, self._max_width),
                min(OVERLAY_DEFAULT_HEIGHT, self._max_height),
                emit=True,
            )
        )
        footer.addWidget(self.reset_btn)
        footer.addStretch()

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.cancel_btn)

        self.apply_now_btn = QPushButton("应用")
        self.apply_now_btn.setToolTip("立即应用新尺寸并保存，不关闭窗口")
        self.apply_now_btn.clicked.connect(self._on_apply_now)
        footer.addWidget(self.apply_now_btn)

        self.apply_btn = QPushButton("确定")
        self.apply_btn.setObjectName("PrimaryBtn")
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self.accept)
        footer.addWidget(self.apply_btn)
        root.addLayout(footer)

    def _on_apply_now(self) -> None:
        w, h = self.selected_size()
        self._orig_width, self._orig_height = w, h
        self.apply_requested.emit(w, h)
        self.status_label.setText(f"✓ 已应用并固定尺寸：{w} × {h} px")
        self.status_label.show()

    def _set_values(self, width: int, height: int, *, emit: bool = True) -> None:
        w = max(OVERLAY_MIN_WIDTH, min(self._max_width, int(width)))
        h = max(OVERLAY_MIN_HEIGHT, min(self._max_height, int(height)))
        for widget, val in (
            (self.width_slider, w),
            (self.width_spin, w),
            (self.height_slider, h),
            (self.height_spin, h),
        ):
            widget.blockSignals(True)
            widget.setValue(val)
            widget.blockSignals(False)
        if emit:
            self.size_changed.emit(w, h)

    def _on_width_slider(self, value: int) -> None:
        self.width_spin.blockSignals(True)
        self.width_spin.setValue(value)
        self.width_spin.blockSignals(False)
        self.size_changed.emit(value, self.height_spin.value())

    def _on_width_spin(self, value: int) -> None:
        self.width_slider.blockSignals(True)
        self.width_slider.setValue(value)
        self.width_slider.blockSignals(False)
        self.size_changed.emit(value, self.height_spin.value())

    def _on_height_slider(self, value: int) -> None:
        self.height_spin.blockSignals(True)
        self.height_spin.setValue(value)
        self.height_spin.blockSignals(False)
        self.size_changed.emit(self.width_spin.value(), value)

    def _on_height_spin(self, value: int) -> None:
        self.height_slider.blockSignals(True)
        self.height_slider.setValue(value)
        self.height_slider.blockSignals(False)
        self.size_changed.emit(self.width_spin.value(), value)

    def selected_size(self) -> tuple[int, int]:
        return self.width_spin.value(), self.height_spin.value()


class OverlayWindow(QWidget):
    """直接覆盖替换游戏对话框／mpv 字幕的沉浸式覆盖层：右下角支援上／下一句快捷切换、可拖拽或自订窗口大小、悬停查词不抢焦点。"""

    mine_requested = Signal(object, object)          # (SentenceRecord, Token)
    copy_prompt_requested = Signal(object, object)   # (SentenceRecord, Token | None)
    translate_requested = Signal(object)             # SentenceRecord
    replay_requested = Signal()
    loop_requested = Signal(bool)
    prev_requested = Signal()
    next_requested = Signal()
    merge_prev_requested = Signal()
    open_console_requested = Signal()
    open_settings_requested = Signal()
    audio_preview_requested = Signal()
    workbench_requested = Signal(object, str, str, object, object)
    queue_study_requested = Signal(str, str, str)
    undo_mine_requested = Signal("qint64", str)      # (note_id, lemma)
    visibility_changed = Signal(bool)
    freeflow_mode_changed = Signal(bool)
    replace_mode_changed = Signal(bool)
    always_on_top_changed = Signal(bool)
    state_saved = Signal(dict)
    english_enrich_requested = Signal(object)  # Token (rare English word needing online CN/IPA/JA enrichment)
    ja_parallel_requested = Signal(object)     # SentenceRecord (overlay English→Japanese dual-track request)

    def __init__(
        self,
        theme_name: str = "sakura",
        grammar_engine: OfflineGrammarEngine | None = None,
        parent: QWidget | None = None,
        dictionary: DictionaryEngine | None = None,
    ) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setWindowTitle(OVERLAY_WINDOW_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("OverlayWindow { background: transparent; }")
        self._suppress_resize_save = True
        self.setMinimumSize(OVERLAY_MIN_WIDTH, OVERLAY_MIN_HEIGHT)
        self.resize(OVERLAY_DEFAULT_WIDTH, OVERLAY_DEFAULT_HEIGHT)

        self._theme_name = theme_name
        self._grammar_engine = grammar_engine
        self._dictionary = dictionary
        self._drag_offset: QPoint | None = None
        self._resize_edges: Qt.Edge = Qt.Edge(0)
        self._resize_origin_global: QPoint = QPoint()
        self._resize_origin_geom: QRect = QRect()
        self._resizing_active = False
        self._size_preview_active = False
        self._overlay_hovered = False
        self._dock_hovered = False
        self._freeflow_mode = False
        self._saved_normal_size = (OVERLAY_DEFAULT_WIDTH, OVERLAY_DEFAULT_HEIGHT)
        self._initial_saved_geom: tuple[int, int, int, int] | None = None
        self._last_valid_pos: tuple[int, int] = (-1, -1)
        self._mpv_connected = False
        self._mpv_auto_fit = True
        self._auto_hide_on_source_close = True
        self._follow_target_window = True
        self._fullscreen_boost_active = False
        self._target_suppressed = False
        self._target_spec = TargetWindowSpec(follow_target=True)
        self._auto_fitting = False
        self._mpv_max_width_override: int | None = None
        self._auto_fit_anchor_rect: QRect | None = None
        self._locked = False
        self._hover_lookup = True
        self._blind_listen = False
        self._blind_revealed = False
        self._always_on_top = True
        self._replace_mode = True
        self._backdrop = "vn_dark"
        self._text_align = "left"
        self._font_size = 23
        self._font_family = "Noto Sans CJK JP"
        self._font_weight = 500
        self._text_color = "#EAE5DA"
        self._stroke_enabled = True
        self._stroke_width = 2.2
        self._shadow_enabled = True
        self._show_furigana = False
        self._translucent_opacity = 0.90
        self._guide_dismissed = False
        self._mouse_inside_popup = False
        self._cursor_shape: Qt.CursorShape | None = None
        self._show_inline_trans = False
        self._show_ja_parallel = False
        self._show_memory_graph = True
        self._dict_preference = "bilingual"
        self._known_words: set[str] = set()
        self._current_record: SentenceRecord | None = None
        self._pinner = KWinOverlayPinner(OVERLAY_WINDOW_TITLE, POPUP_WINDOW_TITLE)
        self._pinner.position_changed.connect(self._remember_kwin_position)
        self._pinner.target_state_changed.connect(self._on_kwin_target_state_changed)

        self.popup = OverlayLookupPopup(theme_name=self._effective_token_theme(), parent=self)
        self.popup.setWindowTitle(POPUP_WINDOW_TITLE)
        self.popup.mine_requested.connect(self._on_popup_mine)
        self.popup.copy_prompt_requested.connect(self._on_popup_copy_prompt)
        self.popup.audio_preview_requested.connect(self.audio_preview_requested.emit)
        self.popup.workbench_requested.connect(self.workbench_requested.emit)
        self.popup.queue_study_requested.connect(self.queue_study_requested.emit)
        self.popup.hover_entered.connect(self._on_popup_hover_enter)
        self.popup.hover_left.connect(self._on_popup_hover_leave)

        self._popup_hide_timer = QTimer(self)
        self._popup_hide_timer.setSingleShot(True)
        self._popup_hide_timer.setInterval(260)
        self._popup_hide_timer.timeout.connect(self._maybe_hide_popup)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._clear_toast)

        self._resize_save_timer = QTimer(self)
        self._resize_save_timer.setSingleShot(True)
        self._resize_save_timer.setInterval(380)
        self._resize_save_timer.timeout.connect(self._finish_interactive_resize)

        self._size_preview_flash_timer = QTimer(self)
        self._size_preview_flash_timer.setSingleShot(True)
        self._size_preview_flash_timer.setInterval(950)
        self._size_preview_flash_timer.timeout.connect(self._clear_size_preview_flash)
        self._quick_tuner_dirty = False

        self._build_ui()
        self.apply_theme(theme_name)
        self._update_layout_margins()
        self._position_corner_and_toast()
        self._suppress_resize_save = False

    def _effective_token_theme(self) -> str:
        preset = BACKDROP_PRESETS.get(self._backdrop, BACKDROP_PRESETS["vn_dark"])
        return preset["token_theme"]

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)

        self.container = QFrame()
        self.container.setObjectName("OverlayContainer")
        box = QVBoxLayout(self.container)
        box.setContentsMargins(16, 10, 16, 32)
        box.setSpacing(4)
        self._container_layout = box

        # === 主台词区占满整个对话框（像原生游戏文字框一样自然，底部保留给右下角精简控制列） ===
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("OverlayScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet(
            "QScrollArea#OverlayScroll { background: transparent; border: none; }"
            "QScrollArea#OverlayScroll > QWidget > QWidget { background: transparent; border: none; }"
        )
        self.scroll_area.viewport().setStyleSheet("background: transparent; border: none;")

        self.sentence_widget = InteractiveSentenceWidget(
            font_size=self._font_size,
            theme_name=self._effective_token_theme(),
        )
        self.sentence_widget.set_hover_lookup_enabled(True)
        self.sentence_widget.token_clicked.connect(self._on_token_clicked)
        self.sentence_widget.token_hovered.connect(self._on_token_hovered)
        self.sentence_widget.token_hover_left.connect(self._on_token_hover_left)
        content = QWidget()
        # 让卷动范围依目前宽度计算换行高度，避免用最窄单词的宽度估算整句。
        content.setMinimumHeight(1)
        self.sentence_widget.setMinimumHeight(1)
        subtitles = QVBoxLayout(content)
        subtitles.setContentsMargins(0, 0, 0, 0)
        subtitles.setSpacing(4)
        subtitles.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.blind_hint_label = QLabel("盲听中 · 移入鼠标或按 ↺ 核对字幕")
        self.blind_hint_label.setWordWrap(True)
        self.blind_hint_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.blind_hint_label.hide()
        subtitles.addWidget(self.blind_hint_label)
        subtitles.addWidget(self.sentence_widget)
        box.addWidget(self.scroll_area, 1)

        # === 按需行内语境译文列（开关后出现，平时隐藏不剧透） ===
        self.inline_trans_label = QLabel("")
        self.inline_trans_label.setWordWrap(True)
        self.inline_trans_label.hide()
        subtitles.addWidget(self.inline_trans_label)
        self.scroll_area.setWidget(content)

        # === 迷你无阻胶囊列（仅在无阻收合模式显示） ===
        self.capsule_bar = QWidget()
        self.capsule_bar.setObjectName("OverlayToolbar")
        self.capsule_bar.setStyleSheet("background: transparent; border: none;")
        cl = QHBoxLayout(self.capsule_bar)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)
        self.capsule_label = QLabel("无阻模式")
        cl.addWidget(self.capsule_label)
        cl.addStretch()
        expand_btn = QPushButton("展开字幕")
        expand_btn.setFixedHeight(22)
        expand_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        expand_btn.clicked.connect(self.toggle_freeflow_mode)
        cl.addWidget(expand_btn)
        cap_close = QPushButton("✕")
        cap_close.setFixedSize(22, 22)
        cap_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        cap_close.clicked.connect(self.hide)
        cl.addWidget(cap_close)
        self.capsule_bar.hide()
        box.addWidget(self.capsule_bar)

        root.addWidget(self.container)

        # === 右下角快捷控制列（上一句 / 重播或原声 / 下一句 / 设置） ===
        self.corner_controls = QFrame(self.container)
        self.corner_controls.setObjectName("OverlayCornerDock")
        self.corner_controls.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dock_layout = QHBoxLayout(self.corner_controls)
        dock_layout.setContentsMargins(4, 2, 4, 2)
        dock_layout.setSpacing(2)

        def _make_dock_btn(text: str, name: str, tooltip: str, object_name: str) -> QPushButton:
            btn = QPushButton(text, self.corner_controls)
            btn.setObjectName(object_name)
            btn.setAccessibleName(name)
            btn.setToolTip(tooltip)
            btn.setFixedSize(24, 24)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.installEventFilter(self)
            return btn

        self.prev_button = _make_dock_btn("‹", "上一句", "上一句", "OverlayStepBtn")
        self.prev_button.clicked.connect(self._on_prev_clicked)
        dock_layout.addWidget(self.prev_button)

        self.replay_button = _make_dock_btn("↺", "重播本句", "试听本句声优原声", "OverlayReplayBtn")
        self.replay_button.clicked.connect(self._on_replay_clicked)
        dock_layout.addWidget(self.replay_button)

        self.next_button = _make_dock_btn("›", "下一句", "下一句", "OverlayStepBtn")
        self.next_button.clicked.connect(self._on_next_clicked)
        dock_layout.addWidget(self.next_button)

        self._dock_divider = QFrame(self.corner_controls)
        self._dock_divider.setObjectName("OverlayDockDivider")
        self._dock_divider.setFixedSize(1, 14)
        dock_layout.addWidget(self._dock_divider)

        self.settings_button = _make_dock_btn("⚙", "覆盖层设置", "覆盖层设置与窗口大小（可右键打开）", "OverlaySettingsBtn")
        self.settings_button.clicked.connect(self._open_settings)
        dock_layout.addWidget(self.settings_button)

        self.corner_controls.adjustSize()
        self.corner_controls.installEventFilter(self)
        self.corner_controls.hide()

        self.corner_mark = _CornerMark(self.container)
        self.toast_label = QLabel("", self.container)
        self.toast_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.toast_label.hide()

        # 极简低调内嵌「收录轻语胶囊」：复用覆盖层自身窗口，不弹独立 Wayland 窗、不打断悬停浮窗
        self._whisper_note_id: int = 0
        self._whisper_lemma: str = ""
        self._whisper_timer = QTimer(self)
        self._whisper_timer.setSingleShot(True)
        self._whisper_timer.timeout.connect(self._clear_mine_whisper)

        self.mine_whisper = QFrame(self.container)
        self.mine_whisper.setObjectName("OverlayMineWhisper")
        self.mine_whisper.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        wl = QHBoxLayout(self.mine_whisper)
        wl.setContentsMargins(7, 2, 5, 2)
        wl.setSpacing(4)
        self.whisper_label = QLabel("", self.mine_whisper)
        self.whisper_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        wl.addWidget(self.whisper_label)
        self.whisper_undo_btn = QPushButton("↩", self.mine_whisper)
        self.whisper_undo_btn.setObjectName("WhisperUndoBtn")
        self.whisper_undo_btn.setToolTip("撤销刚收录的这张卡")
        self.whisper_undo_btn.setFixedSize(18, 18)
        self.whisper_undo_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.whisper_undo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.whisper_undo_btn.clicked.connect(self._on_whisper_undo_clicked)
        wl.addWidget(self.whisper_undo_btn)
        self.mine_whisper.hide()

        self.corner_controls.raise_()
        self.corner_mark.raise_()
        self.toast_label.raise_()
        self.mine_whisper.raise_()

        self._options_menu = self._build_options_menu()
        self._options_menu.aboutToHide.connect(self._on_options_menu_hidden)

    def _build_quick_tuner_widget(self) -> QFrame:
        """构建嵌入右键菜单顶部的实时快捷滑杆调节板（不关闭菜单即可边看字幕边调字号、宽高、底色与配色）。"""
        panel = QFrame()
        panel.setObjectName("OverlayQuickTuner")
        panel.setFixedWidth(286)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self._qt_title = QLabel("快捷调节（拖动即时生效）")
        self._qt_title.setObjectName("QuickTunerTitle")
        hdr.addWidget(self._qt_title)
        hdr.addStretch()
        lay.addLayout(hdr)

        def _slider_line(
            label_text: str,
            min_v: int,
            max_v: int,
            step: int,
            page: int,
            on_change,
        ) -> tuple[QSlider, QLabel]:
            row = QHBoxLayout()
            row.setSpacing(6)
            lbl = QLabel(label_text)
            lbl.setObjectName("QuickTunerLbl")
            lbl.setFixedWidth(28)
            sld = QSlider(Qt.Orientation.Horizontal)
            sld.setRange(min_v, max_v)
            sld.setSingleStep(step)
            sld.setPageStep(page)
            sld.valueChanged.connect(on_change)
            val = QLabel("")
            val.setObjectName("QuickTunerVal")
            val.setFixedWidth(44)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(lbl)
            row.addWidget(sld, 1)
            row.addWidget(val)
            lay.addLayout(row)
            return sld, val

        self._qt_font_slider, self._qt_font_val = _slider_line(
            "字号", 15, 38, 1, 2, self._on_qt_font_slider
        )
        self._qt_width_slider, self._qt_width_val = _slider_line(
            "宽度", OVERLAY_MIN_WIDTH, 1600, 10, 40, self._on_qt_width_slider
        )
        self._qt_height_slider, self._qt_height_val = _slider_line(
            "高度", OVERLAY_MIN_HEIGHT, 480, 4, 16, self._on_qt_height_slider
        )

        # 底色 4 胶囊直选
        bd_row = QHBoxLayout()
        bd_row.setSpacing(4)
        self._qt_backdrop_btns: dict[str, QPushButton] = {}
        short_labels = {
            "transparent": "透明",
            "vn_dark": "深黑",
            "vn_paper": "暖纸",
            "cinema_black": "纯黑",
        }
        for key in BACKDROP_ORDER:
            btn = QPushButton(short_labels.get(key, BACKDROP_PRESETS[key]["label"]))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(23)
            btn.clicked.connect(lambda _c=False, k=key: self._on_qt_backdrop_clicked(k))
            bd_row.addWidget(btn, 1)
            self._qt_backdrop_btns[key] = btn
        lay.addLayout(bd_row)

        # 护眼字幕色圆点 + 快捷开关（描边 / 居中 / 自动缩放）
        fx_row = QHBoxLayout()
        fx_row.setSpacing(5)
        self._qt_color_btns: dict[str, QPushButton] = {}
        for cname, chex in SUBTITLE_COLOR_PRESETS:
            dot = QPushButton("")
            dot.setFixedSize(18, 18)
            dot.setToolTip(f"{cname} ({chex})")
            dot.setCursor(Qt.CursorShape.PointingHandCursor)
            dot.clicked.connect(lambda _c=False, c=chex: self._on_qt_color_clicked(c))
            fx_row.addWidget(dot)
            self._qt_color_btns[chex.upper()] = dot

        fx_row.addSpacing(4)

        self._qt_stroke_btn = QPushButton("描边")
        self._qt_stroke_btn.setCheckable(True)
        self._qt_stroke_btn.setFixedHeight(22)
        self._qt_stroke_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._qt_stroke_btn.clicked.connect(self._on_qt_stroke_toggled)
        fx_row.addWidget(self._qt_stroke_btn, 1)

        self._qt_center_btn = QPushButton("居中")
        self._qt_center_btn.setCheckable(True)
        self._qt_center_btn.setFixedHeight(22)
        self._qt_center_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._qt_center_btn.clicked.connect(self._on_qt_center_toggled)
        fx_row.addWidget(self._qt_center_btn, 1)

        self._qt_autofit_btn = QPushButton("自适应")
        self._qt_autofit_btn.setCheckable(True)
        self._qt_autofit_btn.setToolTip("mpv 播放时是否随每句字幕自动调整窗口宽高")
        self._qt_autofit_btn.setFixedHeight(22)
        self._qt_autofit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._qt_autofit_btn.clicked.connect(self._on_qt_autofit_toggled)
        fx_row.addWidget(self._qt_autofit_btn, 1)

        lay.addLayout(fx_row)
        return panel

    def _sync_quick_tuner_ui(self) -> None:
        if not hasattr(self, "_quick_tuner_panel"):
            return
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        max_w = max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, avail.width()))
        max_h = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, max(480, avail.height() // 2)))
        cur_w, cur_h = self._saved_normal_size if self._freeflow_mode else (self.width(), self.height())

        for sld, lo, hi, val in (
            (self._qt_font_slider, 15, 38, self._font_size),
            (self._qt_width_slider, OVERLAY_MIN_WIDTH, max_w, max(OVERLAY_MIN_WIDTH, min(max_w, cur_w))),
            (self._qt_height_slider, OVERLAY_MIN_HEIGHT, max_h, max(OVERLAY_MIN_HEIGHT, min(max_h, cur_h))),
        ):
            sld.blockSignals(True)
            sld.setRange(lo, hi)
            sld.setValue(val)
            sld.blockSignals(False)

        self._qt_font_val.setText(f"{self._font_size}px")
        self._qt_width_val.setText(f"{cur_w}px")
        self._qt_height_val.setText(f"{cur_h}px")

        for btn, checked in (
            (self._qt_stroke_btn, self._stroke_enabled),
            (self._qt_center_btn, self._text_align == "center"),
            (self._qt_autofit_btn, self._mpv_auto_fit),
        ):
            btn.blockSignals(True)
            btn.setChecked(checked)
            btn.blockSignals(False)

        self._style_quick_tuner_ui()

    def _style_quick_tuner_ui(self) -> None:
        if not hasattr(self, "_quick_tuner_panel"):
            return
        p = get_palette(self._theme_name)
        self._quick_tuner_panel.setStyleSheet(
            f"QFrame#OverlayQuickTuner {{ background: transparent; border: none; }}"
            f"QLabel#QuickTunerTitle {{ font-size: 11px; font-weight: 500; color: {p.text_muted}; background: transparent; }}"
            f"QLabel#QuickTunerLbl {{ font-size: 11.5px; color: {p.text_secondary}; background: transparent; }}"
            f"QLabel#QuickTunerVal {{ font-size: 11px; color: {p.text_primary}; background: transparent; }}"
        )
        active_bg = "#8C5261" if self._theme_name == "starlight" else p.accent_pink
        pill_active = (
            f"QPushButton {{ background: {active_bg}; color: #FDFBF7; border: 1px solid {p.accent_pink}; "
            "border-radius: 6px; padding: 0px 4px; font-size: 11px; font-weight: 500; }"
        )
        pill_idle = (
            f"QPushButton {{ background: {p.bg_input}; color: {p.text_secondary}; border: 1px solid {p.border}; "
            "border-radius: 6px; padding: 0px 4px; font-size: 11px; font-weight: 400; }"
            f"QPushButton:hover {{ border-color: {p.accent_pink}; color: {p.text_primary}; }}"
        )
        for key, btn in self._qt_backdrop_btns.items():
            btn.setStyleSheet(pill_active if key == self._backdrop else pill_idle)
        for btn in (self._qt_stroke_btn, self._qt_center_btn, self._qt_autofit_btn):
            btn.setStyleSheet(pill_active if btn.isChecked() else pill_idle)

        cur_hex = (self._text_color or "#EAE5DA").strip().upper()
        for chex, dot in self._qt_color_btns.items():
            bd = f"2px solid {p.accent_pink}" if chex == cur_hex else f"1px solid {p.border}"
            dot.setStyleSheet(
                f"QPushButton {{ background-color: {chex}; border: {bd}; border-radius: 9px; padding: 0px; }}"
                f"QPushButton:hover {{ border: 2px solid {p.accent_pink}; }}"
            )

    def _on_qt_font_slider(self, value: int) -> None:
        self._quick_tuner_dirty = True
        self._qt_font_val.setText(f"{value}px")
        self.set_font_size(value, save=False, toast=False)

    def _on_qt_width_slider(self, value: int) -> None:
        self._quick_tuner_dirty = True
        self._size_preview_active = True
        self._size_preview_flash_timer.stop()
        self._update_container_style()
        self._qt_width_val.setText(f"{value}px")
        self.set_overlay_size(
            value,
            self._qt_height_slider.value(),
            save=False,
            toast=False,
            disable_auto_fit=True,
        )
        self._sync_autofit_pill()

    def _on_qt_height_slider(self, value: int) -> None:
        self._quick_tuner_dirty = True
        self._size_preview_active = True
        self._size_preview_flash_timer.stop()
        self._update_container_style()
        self._qt_height_val.setText(f"{value}px")
        self.set_overlay_size(
            self._qt_width_slider.value(),
            value,
            save=False,
            toast=False,
            disable_auto_fit=True,
        )
        self._sync_autofit_pill()

    def _sync_autofit_pill(self) -> None:
        if hasattr(self, "_qt_autofit_btn"):
            self._qt_autofit_btn.blockSignals(True)
            self._qt_autofit_btn.setChecked(self._mpv_auto_fit)
            self._qt_autofit_btn.blockSignals(False)
            self._style_quick_tuner_ui()

    def _on_qt_backdrop_clicked(self, key: str) -> None:
        self.set_backdrop(key, save=True)
        self._style_quick_tuner_ui()

    def _on_qt_color_clicked(self, chex: str) -> None:
        self.set_subtitle_color(chex, save=True, toast=False)
        self._style_quick_tuner_ui()

    def _on_qt_stroke_toggled(self, checked: bool) -> None:
        self.set_subtitle_stroke(checked, save=True, toast=False)
        self._style_quick_tuner_ui()

    def _on_qt_center_toggled(self, checked: bool) -> None:
        self.set_text_align("center" if checked else "left", save=True, toast=False)
        self._style_quick_tuner_ui()

    def _on_qt_autofit_toggled(self, checked: bool) -> None:
        self.set_mpv_auto_fit(checked, save=True, toast=True)
        self._sync_quick_tuner_ui()

    def _clear_size_preview_flash(self) -> None:
        self._size_preview_active = False
        self._update_container_style()

    def _build_options_menu(self) -> QMenu:
        menu = QMenu(self)

        # 顶部内嵌实时滑杆快捷调节面板（拖动滑杆／选底色／选护眼色即刻生效且不关菜单）
        self._quick_tuner_panel = self._build_quick_tuner_widget()
        tuner_act = QWidgetAction(menu)
        tuner_act.setDefaultWidget(self._quick_tuner_panel)
        menu.addAction(tuner_act)

        menu.addSeparator()

        self.act_resize = QAction(f"自订窗口大小（{self.width()} × {self.height()}）…", self)
        self.act_resize.triggered.connect(self.open_size_dialog)
        menu.addAction(self.act_resize)

        self.act_open_full_settings = QAction("完整覆盖层与字体设置…", self)
        self.act_open_full_settings.triggered.connect(self.open_settings_requested.emit)
        menu.addAction(self.act_open_full_settings)

        menu.addSeparator()

        playback = menu.addMenu("播放与字幕")
        playback.addAction("试听声优原声", self.audio_preview_requested.emit)
        playback.addAction("上一句", self.prev_requested.emit)
        playback.addAction("下一句", self.next_requested.emit)
        self.replay_action = playback.addAction("重播本句", self.replay_requested.emit)
        self.replay_action.setVisible(False)
        self.loop_action = playback.addAction("循环播放本句")
        self.loop_action.setCheckable(True)
        self.loop_action.setVisible(False)
        self.loop_action.triggered.connect(self.loop_requested.emit)
        self.translation_action = playback.addAction("显示中文译文")
        self.translation_action.setCheckable(True)
        self.translation_action.triggered.connect(self._toggle_inline_trans)
        self.ja_parallel_action = playback.addAction("显示日语对照（英日双轨）")
        self.ja_parallel_action.setCheckable(True)
        self.ja_parallel_action.triggered.connect(self._toggle_ja_parallel)
        act_merge = QAction("合并上一句", self)
        act_merge.triggered.connect(self.merge_prev_requested.emit)
        playback.addAction(act_merge)

        # 字体、护眼柔白配色与黑色描边／阴影细节子菜单
        style_menu = menu.addMenu("字体与配色细节")
        font_menu = style_menu.addMenu("字幕字体")
        self._font_action_group = QActionGroup(self)
        self._font_action_group.setExclusive(True)
        self._font_actions: dict[str, QAction] = {}
        for fam, label in discover_japanese_fonts():
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(fam == self._font_family)
            act.triggered.connect(lambda _c=False, f=fam: self.set_subtitle_font(f, save=True, toast=True))
            self._font_action_group.addAction(act)
            font_menu.addAction(act)
            self._font_actions[fam] = act

        weight_menu = style_menu.addMenu("字幕字重")
        self._weight_group = QActionGroup(self)
        self._weight_group.setExclusive(True)
        self._weight_actions: dict[int, QAction] = {}
        for wval, wlbl in ((400, "细致（Regular 400）"), (500, "适中（Medium 500）")):
            act = QAction(wlbl, self)
            act.setCheckable(True)
            act.setChecked(wval == self._font_weight)
            act.triggered.connect(lambda _c=False, w=wval: self.set_subtitle_font(self._font_family, w, save=True, toast=True))
            self._weight_group.addAction(act)
            weight_menu.addAction(act)
            self._weight_actions[wval] = act

        style_menu.addSeparator()

        color_menu = style_menu.addMenu("护眼字幕色")
        self._color_group = QActionGroup(self)
        self._color_group.setExclusive(True)
        self._color_actions: dict[str, QAction] = {}
        for cname, chex in SUBTITLE_COLOR_PRESETS:
            act = QAction(f"{cname}  {chex}", self)
            act.setCheckable(True)
            act.setChecked(chex.upper() == self._text_color.upper())
            act.triggered.connect(lambda _c=False, c=chex: self.set_subtitle_color(c, save=True, toast=True))
            self._color_group.addAction(act)
            color_menu.addAction(act)
            self._color_actions[chex.upper()] = act
        color_menu.addSeparator()
        act_custom_color = QAction("自订颜色…", self)
        act_custom_color.triggered.connect(self._pick_custom_subtitle_color)
        color_menu.addAction(act_custom_color)

        style_menu.addSeparator()

        self.act_stroke = QAction("黑色描边", self)
        self.act_stroke.setCheckable(True)
        self.act_stroke.setChecked(self._stroke_enabled)
        self.act_stroke.triggered.connect(lambda c: self.set_subtitle_stroke(c, save=True, toast=True))
        style_menu.addAction(self.act_stroke)

        stroke_w_menu = style_menu.addMenu("描边粗细")
        self._stroke_w_group = QActionGroup(self)
        self._stroke_w_group.setExclusive(True)
        self._stroke_w_actions: dict[float, QAction] = {}
        for sw, slbl in ((1.6, "细（1.6px）"), (2.2, "标准（2.2px）"), (3.0, "粗（3.0px）")):
            act = QAction(slbl, self)
            act.setCheckable(True)
            act.setChecked(abs(self._stroke_width - sw) < 0.25)
            act.triggered.connect(lambda _c=False, w=sw: self.set_subtitle_stroke(True, w, save=True, toast=True))
            self._stroke_w_group.addAction(act)
            stroke_w_menu.addAction(act)
            self._stroke_w_actions[sw] = act

        self.act_shadow = QAction("柔和阴影", self)
        self.act_shadow.setCheckable(True)
        self.act_shadow.setChecked(self._shadow_enabled)
        self.act_shadow.triggered.connect(lambda c: self.set_subtitle_shadow(c, save=True, toast=True))
        style_menu.addAction(self.act_shadow)

        style_menu.addSeparator()

        self.act_backdrop = QAction(f"切换底色（{BACKDROP_PRESETS[self._backdrop]['label']}）", self)
        self.act_backdrop.triggered.connect(self._cycle_backdrop)
        style_menu.addAction(self.act_backdrop)

        self.act_replace = QAction("实色遮盖原字", self)
        self.act_replace.setCheckable(True)
        self.act_replace.setChecked(True)
        self.act_replace.triggered.connect(self._toggle_replace_mode)
        style_menu.addAction(self.act_replace)

        self.act_center_text = QAction("文字居中对齐", self)
        self.act_center_text.setCheckable(True)
        self.act_center_text.setChecked(self._text_align == "center")
        self.act_center_text.triggered.connect(self._toggle_center_text)
        style_menu.addAction(self.act_center_text)

        menu.addSeparator()

        self.act_hover = QAction("悬停自动查词", self)
        self.act_hover.setCheckable(True)
        self.act_hover.setChecked(True)
        self.act_hover.triggered.connect(self._toggle_hover_lookup)
        menu.addAction(self.act_hover)

        self.act_memory_graph = QAction("浮窗显示联想图形", self)
        self.act_memory_graph.setCheckable(True)
        self.act_memory_graph.setChecked(True)
        self.act_memory_graph.triggered.connect(self._toggle_memory_graph)
        menu.addAction(self.act_memory_graph)

        self.act_blind_listen = QAction("先听后看（盲听模式）", self)
        self.act_blind_listen.setCheckable(True)
        self.act_blind_listen.setChecked(False)
        self.act_blind_listen.triggered.connect(self._toggle_blind_listen)
        menu.addAction(self.act_blind_listen)

        self.act_mpv_auto_fit = QAction("mpv 自动适应字幕大小", self)
        self.act_mpv_auto_fit.setCheckable(True)
        self.act_mpv_auto_fit.setChecked(self._mpv_auto_fit)
        self.act_mpv_auto_fit.triggered.connect(self._toggle_mpv_auto_fit)
        menu.addAction(self.act_mpv_auto_fit)

        self.lock_action = menu.addAction("锁定覆盖层位置与大小")
        self.lock_action.setCheckable(True)
        self.lock_action.triggered.connect(self._toggle_lock)

        self.act_pin = QAction("永远置顶", self)
        self.act_pin.setCheckable(True)
        self.act_pin.setChecked(True)
        self.act_pin.triggered.connect(self._toggle_always_on_top)
        menu.addAction(self.act_pin)

        self.act_auto_hide_source = QAction("游戏/mpv 关闭时自动隐藏", self)
        self.act_auto_hide_source.setCheckable(True)
        self.act_auto_hide_source.setChecked(self._auto_hide_on_source_close)
        self.act_auto_hide_source.triggered.connect(
            lambda c: self.set_auto_hide_on_source_close(c, save=True, toast=True)
        )
        menu.addAction(self.act_auto_hide_source)

        self.act_follow_target = QAction("跟随播放器最小化与层级", self)
        self.act_follow_target.setCheckable(True)
        self.act_follow_target.setChecked(self._follow_target_window)
        self.act_follow_target.triggered.connect(
            lambda c: self.set_follow_target_window(c, save=True, toast=True)
        )
        menu.addAction(self.act_follow_target)

        menu.addSeparator()

        act_console = QAction("打开主控制台", self)
        act_console.triggered.connect(self.open_console_requested.emit)
        menu.addAction(act_console)

        act_freeflow = QAction("缩成无阻胶囊", self)
        act_freeflow.triggered.connect(self.toggle_freeflow_mode)
        menu.addAction(act_freeflow)

        menu.addAction("隐藏覆盖层", self.hide)

        return menu

    def _on_prev_clicked(self) -> None:
        self._popup_hide_timer.stop()
        self.popup.hide()
        self.prev_requested.emit()

    def _on_next_clicked(self) -> None:
        self._popup_hide_timer.stop()
        self.popup.hide()
        self.next_requested.emit()

    def _on_replay_clicked(self) -> None:
        self._popup_hide_timer.stop()
        self.popup.hide()
        self.reveal_blind_subtitle()
        if self._uses_mpv_transport():
            self.replay_requested.emit()
        else:
            self.audio_preview_requested.emit()

    def _uses_mpv_transport(self) -> bool:
        return self._mpv_connected and (
            self._current_record is None or self._current_record.source in ("mpv", "demo")
        )

    def _open_settings(self) -> None:
        self._show_options(self.settings_button.mapToGlobal(self.settings_button.rect().bottomLeft()))

    def _show_options(self, pos: QPoint) -> None:
        self._popup_hide_timer.stop()
        self.popup.hide()
        self._quick_tuner_dirty = False
        self._update_size_action_label()
        self._sync_quick_tuner_ui()
        self._options_menu.popup(pos)
        self._sync_corner_controls_visibility()
        self._refresh_dock_style()

    def _on_options_menu_hidden(self) -> None:
        if self._quick_tuner_dirty:
            self._quick_tuner_dirty = False
            self._size_preview_active = False
            self._update_container_style()
            self._emit_state()
        inside = self.underMouse()
        if not inside:
            self._overlay_hovered = False
            self._dock_hovered = False
        else:
            self._dock_hovered = self.corner_controls.underMouse()
        self._sync_corner_controls_visibility()
        self._refresh_dock_style()

    def set_text_align(
        self,
        align: str,
        *,
        save: bool = True,
        toast: bool = False,
    ) -> None:
        """设置覆盖层字幕与行内译文的水平对齐方式（left / center）。"""
        normalized = "center" if align == "center" else "left"
        self._text_align = normalized
        if hasattr(self, "act_center_text"):
            self.act_center_text.blockSignals(True)
            self.act_center_text.setChecked(normalized == "center")
            self.act_center_text.blockSignals(False)
        self.sentence_widget.set_text_align(normalized)
        align_flags = (
            Qt.AlignmentFlag.AlignHCenter if normalized == "center" else Qt.AlignmentFlag.AlignLeft
        ) | Qt.AlignmentFlag.AlignVCenter
        self.inline_trans_label.setAlignment(align_flags)
        self.blind_hint_label.setAlignment(align_flags)
        self._update_layout_margins()
        if toast:
            self.show_toast("文字对齐：居中" if normalized == "center" else "文字对齐：左对齐", 1600)
        if save:
            self._emit_state()

    def _toggle_center_text(self, checked: bool) -> None:
        self.set_text_align("center" if checked else "left", save=True, toast=True)

    def _update_size_action_label(self) -> None:
        w, h = self._saved_normal_size if self._freeflow_mode else (self.width(), self.height())
        if hasattr(self, "act_resize"):
            self.act_resize.setText(f"自订窗口大小（{w} × {h}）…")

    def set_overlay_size(
        self,
        width: int,
        height: int,
        *,
        save: bool = True,
        toast: bool = False,
        disable_auto_fit: bool = False,
        preview_flash: bool = False,
    ) -> None:
        """以像素精准设置覆盖层窗口尺寸，并同步更新持久化设置。"""
        w = max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, int(width)))
        h = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, int(height)))
        self._saved_normal_size = (w, h)
        turned_off_autofit = False
        if disable_auto_fit and self._mpv_auto_fit:
            self._mpv_auto_fit = False
            self._mpv_max_width_override = None
            turned_off_autofit = True
            if hasattr(self, "act_mpv_auto_fit"):
                self.act_mpv_auto_fit.blockSignals(True)
                self.act_mpv_auto_fit.setChecked(False)
                self.act_mpv_auto_fit.blockSignals(False)
            self._sync_autofit_pill()
        elif save and self._mpv_connected and self._mpv_auto_fit:
            self._mpv_max_width_override = w
        if not self._freeflow_mode:
            prev_suppress = self._suppress_resize_save
            self._suppress_resize_save = True
            try:
                self.resize(w, h)
            finally:
                self._suppress_resize_save = prev_suppress
            self._auto_fit_anchor_rect = self.geometry()
        self._update_size_action_label()
        if preview_flash and not self._size_preview_active:
            self._size_preview_active = True
            self._update_container_style()
            self._size_preview_flash_timer.start(950)
        if toast:
            if turned_off_autofit and self._mpv_connected:
                self.show_toast(f"固定窗口大小：{w} × {h}（已暂停 mpv 自动缩放）", 2400)
            else:
                self.show_toast(f"窗口大小：{w} × {h}", 1800)
        if save:
            self._emit_state()

    def _should_auto_fit(self) -> bool:
        return (
            self._mpv_connected
            and self._mpv_auto_fit
            and not self._freeflow_mode
            and not self._size_preview_active
            and not self._resizing_active
        )

    def _restore_normal_size_without_save(self) -> None:
        if self._freeflow_mode:
            return
        w, h = self._saved_normal_size
        if (self.width(), self.height()) == (w, h):
            return
        prev_suppress = self._suppress_resize_save
        self._auto_fitting = True
        self._suppress_resize_save = True
        try:
            self.resize(w, h)
        finally:
            self._auto_fitting = False
            self._suppress_resize_save = prev_suppress

    def set_mpv_auto_fit(
        self,
        enabled: bool,
        *,
        save: bool = True,
        toast: bool = False,
    ) -> None:
        """切换 mpv 播放时是否自动依每句字幕长度调整覆盖层宽高。"""
        self._mpv_auto_fit = bool(enabled)
        if hasattr(self, "act_mpv_auto_fit"):
            self.act_mpv_auto_fit.blockSignals(True)
            self.act_mpv_auto_fit.setChecked(self._mpv_auto_fit)
            self.act_mpv_auto_fit.blockSignals(False)
        if self._mpv_connected:
            if self._mpv_auto_fit:
                self._mpv_max_width_override = None
                self._auto_fit_anchor_rect = self.geometry()
                self._auto_fit_to_content()
            else:
                self._mpv_max_width_override = None
                self._restore_normal_size_without_save()
                self._auto_fit_anchor_rect = None
        if toast:
            self.show_toast(
                "mpv 字幕自动适应大小：已打开" if self._mpv_auto_fit else "mpv 字幕自动适应大小：已关闭",
                1800,
            )
        if save:
            self._emit_state()

    def _toggle_mpv_auto_fit(self, checked: bool) -> None:
        self.set_mpv_auto_fit(checked, save=True, toast=True)

    def _compute_auto_fit_size(self) -> tuple[int, int]:
        """计算目前字幕（含振假名与按需中文译文）的最佳覆盖层宽高，避免长句裁切与短句空大。"""
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)

        dock_w = self.corner_controls.sizeHint().width() if hasattr(self, "corner_controls") else 118
        min_w = max(OVERLAY_MIN_WIDTH, dock_w + 100)
        screen_max_w = max(min_w, min(OVERLAY_MAX_WIDTH, int(avail.width() * 0.86)))

        user_w = self._saved_normal_size[0]
        if self._mpv_max_width_override is not None:
            max_w = max(min_w, min(screen_max_w, self._mpv_max_width_override))
        else:
            comfort_w = min(1080, int(avail.width() * 0.82))
            max_w = max(min_w, min(screen_max_w, max(user_w, comfort_w)))

        # 水平边距对应 _update_layout_margins（h >= 82 时左右皆为 16px，加上根布局左右 4px）
        horiz_chrome = 36
        blind_hidden = self._blind_listen and not self._blind_revealed and self._current_record is not None

        if blind_hidden:
            natural_w = self.blind_hint_label.sizeHint().width() + horiz_chrome + 12
        else:
            natural_w = self.sentence_widget.natural_single_line_width() + horiz_chrome + 12
            if self.inline_trans_label.isVisible() and self.inline_trans_label.text():
                trans_w = (
                    self.inline_trans_label.fontMetrics().horizontalAdvance(self.inline_trans_label.text())
                    + horiz_chrome
                    + 20
                )
                natural_w = max(natural_w, trans_w)

        target_w = max(min_w, min(max_w, int(natural_w)))
        inner_w = max(80, target_w - horiz_chrome)

        if blind_hidden:
            content_h = self.blind_hint_label.heightForWidth(inner_w)
            if content_h <= 0:
                content_h = self.blind_hint_label.sizeHint().height()
        else:
            content_h = self.sentence_widget.content_height_for_width(inner_w)
            if self.inline_trans_label.isVisible() and self.inline_trans_label.text():
                th = self.inline_trans_label.heightForWidth(inner_w)
                if th <= 0:
                    th = self.inline_trans_label.sizeHint().height()
                content_h += 4 + th

        # 与 _update_layout_margins 保持一致：h >= 92 用 (top=10, bottom=36)；82 <= h < 92 用 (top=6, bottom=32)
        compact_h = content_h + 6 + 32 + 4 + 4
        raw_h = (content_h + 10 + 36 + 4 + 4) if compact_h >= 92 else max(84, compact_h)
        max_h = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, int(avail.height() * 0.48)))
        target_h = max(84, min(max_h, int(raw_h)))
        return target_w, target_h

    def _auto_fit_to_content(self) -> None:
        """在 mpv 模式下依目前字幕内容自动调整覆盖层尺寸并维持锚点不乱跳，绝不覆写使用者自订尺寸。"""
        if not self._should_auto_fit() or self._current_record is None:
            return
        target_w, target_h = self._compute_auto_fit_size()
        if (target_w, target_h) == (self.width(), self.height()):
            return

        if self._auto_fit_anchor_rect is None:
            self._auto_fit_anchor_rect = self.geometry()

        is_wayland = QGuiApplication.platformName().startswith("wayland")
        prev_suppress = self._suppress_resize_save
        self._auto_fitting = True
        self._suppress_resize_save = True
        try:
            if not is_wayland:
                screen = self.screen() or QGuiApplication.primaryScreen()
                avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
                base = self._auto_fit_anchor_rect
                nx = base.left()
                ny = base.top()
                if abs(avail.right() - base.right()) <= 24:
                    nx = base.right() + 1 - target_w
                elif self._text_align == "center" or abs(base.center().x() - avail.center().x()) <= 80:
                    nx = round(base.center().x() - target_w / 2.0)
                if abs(avail.bottom() - base.bottom()) <= 24 or base.center().y() >= avail.center().y():
                    ny = base.bottom() + 1 - target_h
                max_x = max(avail.left(), avail.right() + 1 - target_w - 6)
                max_y = max(avail.top(), avail.bottom() + 1 - target_h - 6)
                nx = max(avail.left() + 6, min(nx, max_x)) if avail.width() >= target_w + 12 else avail.left()
                ny = max(avail.top() + 6, min(ny, max_y)) if avail.height() >= target_h + 12 else avail.top()
                self.setGeometry(nx, ny, target_w, target_h)
            else:
                self.resize(target_w, target_h)
        finally:
            self._auto_fitting = False
            self._suppress_resize_save = prev_suppress
        self.scroll_area.verticalScrollBar().setValue(0)

    def open_size_dialog(self) -> None:
        """打开自订覆盖层窗口大小对话框（即时预览，取消可还原）。"""
        self._popup_hide_timer.stop()
        self.popup.hide()
        if self._freeflow_mode:
            self.toggle_freeflow_mode()

        orig_w, orig_h = self.width(), self.height()
        committed = [orig_w, orig_h]
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        max_w = max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, avail.width()))
        max_h = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, max(520, avail.height() // 2)))

        dlg = OverlaySizeDialog(
            orig_w,
            orig_h,
            theme_name=self._theme_name,
            max_width=max_w,
            max_height=max_h,
            mpv_auto_fit_active=(self._mpv_connected and self._mpv_auto_fit),
            parent=None,
        )
        dlg.size_changed.connect(
            lambda w, h: self.set_overlay_size(w, h, save=False, toast=False)
        )

        def _on_apply(w: int, h: int) -> None:
            committed[0], committed[1] = w, h
            self.set_overlay_size(w, h, save=True, toast=True, disable_auto_fit=True)

        dlg.apply_requested.connect(_on_apply)

        # 将调整窗口放在覆盖层上方（空间不足则放下方），避免挡住即时预览
        dlg.adjustSize()
        ov_rect = QRect(self.mapToGlobal(QPoint()), self.size())
        dx = max(avail.left() + 12, min(ov_rect.center().x() - dlg.width() // 2, avail.right() - dlg.width() - 12))
        if ov_rect.top() - dlg.height() - 14 >= avail.top():
            dy = ov_rect.top() - dlg.height() - 14
        else:
            dy = min(avail.bottom() - dlg.height() - 12, ov_rect.bottom() + 14)
        dlg.move(dx, dy)

        self._size_preview_active = True
        self._size_preview_flash_timer.stop()
        self._update_container_style()
        try:
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            if dlg.exec() == QDialog.DialogCode.Accepted:
                final_w, final_h = dlg.selected_size()
                self.set_overlay_size(final_w, final_h, save=True, toast=True, disable_auto_fit=True)
            else:
                self.set_overlay_size(committed[0], committed[1], save=False, toast=False)
        finally:
            self._size_preview_active = False
            self._update_container_style()
            dlg.deleteLater()

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self._show_options(event.globalPos())
        event.accept()

    def set_mpv_connected(self, connected: bool) -> None:
        was_connected = self._mpv_connected
        self._mpv_connected = bool(connected)
        self._update_transport_visibility()
        if self._mpv_connected:
            if not was_connected:
                self._mpv_max_width_override = None
                self._auto_fit_anchor_rect = self.geometry()
            self._auto_fit_to_content()
        elif was_connected:
            self._mpv_max_width_override = None
            self._auto_fit_anchor_rect = None
            self._restore_normal_size_without_save()

    def _update_transport_visibility(self) -> None:
        enabled = self._uses_mpv_transport()
        self.replay_action.setVisible(enabled)
        self.loop_action.setVisible(enabled)
        if hasattr(self, "replay_button"):
            self.replay_button.setToolTip("重播本句" if enabled else "试听本句声优原声")
            self.prev_button.setToolTip("上一条字幕" if enabled else "上一句台词")
            self.next_button.setToolTip("下一条字幕" if enabled else "下一句台词")

    def _update_layout_margins(self) -> None:
        if not hasattr(self, "_container_layout"):
            return
        if self._freeflow_mode:
            self._container_layout.setContentsMargins(12, 6, 12, 6)
            return
        h = self.height()
        if h >= 92:
            self._container_layout.setContentsMargins(16, 10, 16, 36)
        elif h >= 82:
            self._container_layout.setContentsMargins(16, 6, 16, 32)
        elif self._text_align == "center":
            self._container_layout.setContentsMargins(14, 6, 14, 6)
        else:
            dock_w = self.corner_controls.sizeHint().width() if hasattr(self, "corner_controls") else 118
            right_pad = min(dock_w + 20, max(44, self.width() // 2))
            self._container_layout.setContentsMargins(14, 6, right_pad, 6)

    def _position_corner_and_toast(self) -> None:
        dock_size = self.corner_controls.sizeHint()
        self.corner_controls.resize(dock_size)
        dock_w = dock_size.width()
        dock_h = dock_size.height()
        self.corner_controls.move(
            max(4, self.container.width() - dock_w - 12),
            max(2, self.container.height() - dock_h - 4),
        )
        self.corner_mark.move(
            self.container.width() - self.corner_mark.width() - 1,
            self.container.height() - self.corner_mark.height() - 1,
        )
        self.toast_label.adjustSize()
        self.toast_label.move(12, max(4, self.container.height() - self.toast_label.height() - 6))
        if hasattr(self, "mine_whisper"):
            self.mine_whisper.adjustSize()
            self.mine_whisper.move(12, max(4, self.container.height() - self.mine_whisper.height() - 5))
            self.mine_whisper.raise_()
        self.corner_controls.raise_()
        self.corner_mark.raise_()
        self.toast_label.raise_()

    def _sync_corner_controls_visibility(self) -> None:
        if not hasattr(self, "corner_controls"):
            return
        should_show = (not self._freeflow_mode) and (
            self._overlay_hovered or self._dock_hovered or self._options_menu.isVisible()
        )
        if self.corner_controls.isVisible() != should_show:
            self.corner_controls.setVisible(should_show)
            if should_show:
                self._position_corner_and_toast()

    def _refresh_dock_style(self) -> None:
        if not hasattr(self, "corner_controls"):
            return
        self._sync_corner_controls_visibility()
        eff_theme = self._effective_token_theme()
        p = get_palette(eff_theme)
        is_dark = eff_theme == "starlight"
        dock_active = self._dock_hovered or self._options_menu.isVisible()

        if dock_active:
            dock_bg = "rgba(28, 32, 39, 0.92)" if is_dark else "rgba(244, 240, 231, 0.96)"
            dock_border = "rgba(180, 134, 146, 0.45)" if is_dark else "rgba(156, 90, 105, 0.40)"
            btn_fg = p.text_primary
            div_bg = "rgba(148, 163, 184, 0.28)" if is_dark else "rgba(120, 113, 102, 0.30)"
        else:
            dock_bg = "rgba(28, 32, 39, 0.68)" if is_dark else "rgba(244, 240, 231, 0.85)"
            dock_border = "rgba(148, 163, 184, 0.24)" if is_dark else "rgba(180, 165, 145, 0.35)"
            btn_fg = "rgba(230, 226, 216, 0.86)" if is_dark else "rgba(45, 42, 38, 0.84)"
            div_bg = "rgba(148, 163, 184, 0.22)" if is_dark else "rgba(120, 113, 102, 0.24)"

        hover_bg = "rgba(201, 139, 153, 0.20)" if is_dark else "rgba(156, 90, 105, 0.14)"
        pressed_bg = "rgba(201, 139, 153, 0.32)" if is_dark else "rgba(156, 90, 105, 0.24)"

        self.corner_controls.setStyleSheet(
            f"""
            QFrame#OverlayCornerDock {{
                background-color: {dock_bg};
                border: 1px solid {dock_border};
                border-radius: 10px;
            }}
            QFrame#OverlayDockDivider {{
                background-color: {div_bg};
                border: none;
            }}
            QFrame#OverlayCornerDock QPushButton {{
                background: transparent;
                color: {btn_fg};
                border: none;
                border-radius: 6px;
                padding: 0px;
                font-weight: 500;
            }}
            QFrame#OverlayCornerDock QPushButton#OverlayStepBtn {{
                font-size: 20px;
                padding-bottom: 2px;
            }}
            QFrame#OverlayCornerDock QPushButton#OverlayReplayBtn {{
                font-size: 14px;
            }}
            QFrame#OverlayCornerDock QPushButton#OverlaySettingsBtn {{
                font-size: 14px;
            }}
            QFrame#OverlayCornerDock QPushButton:hover {{
                background-color: {hover_bg};
                color: {p.accent_pink};
            }}
            QFrame#OverlayCornerDock QPushButton:pressed {{
                background-color: {pressed_bg};
                color: {p.text_primary};
            }}
            """
        )

    def set_subtitle_font(
        self,
        family: str,
        weight: int | None = None,
        *,
        save: bool = True,
        toast: bool = False,
    ) -> None:
        self._font_family = (family or "").strip() or "Noto Sans CJK JP"
        if weight is not None:
            self._font_weight = 500 if int(weight) >= 450 else 400
        if hasattr(self, "_font_actions"):
            for fam, act in self._font_actions.items():
                act.blockSignals(True)
                act.setChecked(fam == self._font_family)
                act.blockSignals(False)
        if hasattr(self, "_weight_actions"):
            for wv, act in self._weight_actions.items():
                act.blockSignals(True)
                act.setChecked(wv == self._font_weight)
                act.blockSignals(False)
        self.apply_theme(self._theme_name)
        self._auto_fit_to_content()
        if toast:
            self.show_toast(f"字体：{self._font_family} ({self._font_weight})", 1800)
        if save:
            self._emit_state()

    def set_subtitle_color(
        self,
        color_hex: str,
        *,
        save: bool = True,
        toast: bool = False,
    ) -> None:
        c = QColor((color_hex or "").strip())
        if not c.isValid():
            return
        self._text_color = c.name().upper()
        if hasattr(self, "_color_actions"):
            for hx, act in self._color_actions.items():
                act.blockSignals(True)
                act.setChecked(hx == self._text_color)
                act.blockSignals(False)
        self.apply_theme(self._theme_name)
        if toast:
            preset_name = next((n for n, h in SUBTITLE_COLOR_PRESETS if h.upper() == self._text_color), self._text_color)
            self.show_toast(f"字幕色：{preset_name}", 1800)
        if save:
            self._emit_state()

    def _pick_custom_subtitle_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._text_color), None, "选择覆盖层字幕颜色")
        if chosen.isValid():
            self.set_subtitle_color(chosen.name().upper(), save=True, toast=True)

    def set_subtitle_stroke(
        self,
        enabled: bool,
        width: float | None = None,
        *,
        save: bool = True,
        toast: bool = False,
    ) -> None:
        self._stroke_enabled = bool(enabled)
        if width is not None:
            self._stroke_width = max(0.0, min(4.5, float(width)))
        if hasattr(self, "act_stroke"):
            self.act_stroke.blockSignals(True)
            self.act_stroke.setChecked(self._stroke_enabled)
            self.act_stroke.blockSignals(False)
        if hasattr(self, "_stroke_w_actions"):
            for sw, act in self._stroke_w_actions.items():
                act.blockSignals(True)
                act.setChecked(abs(self._stroke_width - sw) < 0.25)
                act.blockSignals(False)
        self.apply_theme(self._theme_name)
        self._auto_fit_to_content()
        if toast:
            self.show_toast(
                f"黑色描边：{self._stroke_width:.1f}px" if self._stroke_enabled else "黑色描边：已关闭",
                1800,
            )
        if save:
            self._emit_state()

    def set_subtitle_shadow(
        self,
        enabled: bool,
        *,
        save: bool = True,
        toast: bool = False,
    ) -> None:
        self._shadow_enabled = bool(enabled)
        if hasattr(self, "act_shadow"):
            self.act_shadow.blockSignals(True)
            self.act_shadow.setChecked(self._shadow_enabled)
            self.act_shadow.blockSignals(False)
        self.apply_theme(self._theme_name)
        self._auto_fit_to_content()
        if toast:
            self.show_toast("柔和阴影：已打开" if self._shadow_enabled else "柔和阴影：已关闭", 1800)
        if save:
            self._emit_state()

    def set_auto_hide_on_source_close(
        self,
        enabled: bool,
        *,
        save: bool = True,
        toast: bool = False,
    ) -> None:
        self._auto_hide_on_source_close = bool(enabled)
        if hasattr(self, "act_auto_hide_source"):
            self.act_auto_hide_source.blockSignals(True)
            self.act_auto_hide_source.setChecked(self._auto_hide_on_source_close)
            self.act_auto_hide_source.blockSignals(False)
        if toast:
            self.show_toast(
                "软件关闭时自动隐藏：已打开" if self._auto_hide_on_source_close else "软件关闭时自动隐藏：已关闭",
                1800,
            )
        if save:
            self._emit_state()

    def set_follow_target_window(
        self,
        enabled: bool,
        *,
        save: bool = True,
        toast: bool = False,
    ) -> None:
        self._follow_target_window = bool(enabled)
        if hasattr(self, "act_follow_target"):
            self.act_follow_target.blockSignals(True)
            self.act_follow_target.setChecked(self._follow_target_window)
            self.act_follow_target.blockSignals(False)
        self._target_spec = TargetWindowSpec(
            kind=self._target_spec.kind,
            pid=self._target_spec.pid,
            wm_classes=self._target_spec.wm_classes,
            title_hint=self._target_spec.title_hint,
            follow_target=self._follow_target_window,
        )
        if not self._follow_target_window:
            self._apply_fullscreen_boost_title(False)
        self._pinner.set_follow_target(self._follow_target_window)
        if toast:
            self.show_toast(
                "已开启跟随播放器最小化与层级让位"
                if self._follow_target_window
                else "已切回全局强制置顶（不随播放器让位）",
                2000,
            )
        if save:
            self._emit_state()

    def set_target_window(
        self,
        kind: str = "",
        *,
        pid: int = 0,
        wm_classes: tuple[str, ...] = (),
        title_hint: str = "",
    ) -> None:
        """绑定当前活跃的 mpv / Galgame 窗口，让 KWin 6 实时同步其最小化、虚拟桌面与窗口层级。"""
        clean_classes = tuple(c.strip() for c in wm_classes if c and c.strip())
        spec = TargetWindowSpec(
            kind=(kind or "").strip().lower(),
            pid=int(pid or 0),
            wm_classes=clean_classes,
            title_hint=(title_hint or "").strip(),
            follow_target=self._follow_target_window,
        )
        if spec == self._target_spec:
            return
        self._target_spec = spec
        if not spec.kind:
            self._apply_fullscreen_boost_title(False)
        self._pinner.set_target_window(spec, initial_geometry=self._initial_saved_geom)

    def _apply_fullscreen_boost_title(self, boost: bool) -> None:
        want = bool(boost)
        if want == self._fullscreen_boost_active:
            return
        self._fullscreen_boost_active = want
        self.setWindowTitle(OVERLAY_FULLSCREEN_TITLE if want else OVERLAY_WINDOW_TITLE)
        self.popup.setWindowTitle(POPUP_FULLSCREEN_TITLE if want else POPUP_WINDOW_TITLE)

    def _on_kwin_target_state_changed(self, suppressed: bool, fullscreen_boost: bool) -> None:
        self._target_suppressed = bool(suppressed)
        if suppressed:
            self._popup_hide_timer.stop()
            self.popup.hide()
        self._apply_fullscreen_boost_title(fullscreen_boost and not suppressed)

    def apply_theme(self, theme_name: str) -> None:
        self._theme_name = theme_name
        eff_theme = self._effective_token_theme()
        p = get_palette(eff_theme)
        self._update_container_style()
        self._refresh_dock_style()
        self._style_quick_tuner_ui()
        self.corner_mark.set_highlight_color(p.accent_pink)
        self.corner_mark.setStyleSheet(
            f"color: {p.text_muted}; background: transparent; border: none;"
        )
        self.capsule_label.setStyleSheet(
            f"font-size: 12px; color: {p.accent_pink}; font-weight: 500; border: none; background: transparent;"
        )
        toast_bg = "rgba(22, 26, 33, 0.56)" if eff_theme == "starlight" else "rgba(244, 240, 231, 0.76)"
        toast_fg = "#9ac5b0" if eff_theme == "starlight" else "#487460"
        self.toast_label.setStyleSheet(
            f"font-size: 10.5px; color: {toast_fg}; font-weight: 400; "
            f"background: {toast_bg}; border-radius: 9px; padding: 2px 8px; border: none;"
        )
        if hasattr(self, "mine_whisper"):
            w_bg = "rgba(24, 30, 32, 0.58)" if eff_theme == "starlight" else "rgba(244, 240, 231, 0.78)"
            w_bd = "rgba(125, 181, 155, 0.28)" if eff_theme == "starlight" else "rgba(96, 138, 118, 0.30)"
            w_fg = "#9ec4b2" if eff_theme == "starlight" else "#456e5c"
            u_fg = "#8b93a0" if eff_theme == "starlight" else "#837b70"
            self.mine_whisper.setStyleSheet(
                f"QFrame#OverlayMineWhisper {{ background: {w_bg}; border: 1px solid {w_bd}; border-radius: 10px; }}"
                f"QLabel {{ font-size: 10.5px; color: {w_fg}; font-weight: 400; background: transparent; border: none; }}"
                f"QPushButton#WhisperUndoBtn {{ background: transparent; color: {u_fg}; border: none; "
                f"border-radius: 6px; padding: 0px; font-size: 11px; font-weight: 400; }}"
                f"QPushButton#WhisperUndoBtn:hover {{ color: {p.accent_pink}; background: rgba(156, 90, 105, 0.14); }}"
            )
        self.inline_trans_label.setStyleSheet(
            f"font-size: 13.5px; color: {p.text_secondary}; background: transparent; padding: 2px 4px;"
        )
        hint_fg = self._text_color if eff_theme == "starlight" else p.text_muted
        self.blind_hint_label.setStyleSheet(
            f"font-size: 14px; font-weight: 500; color: {hint_fg}; background: transparent; padding: 10px 6px;"
        )
        is_transparent = self._backdrop == "transparent"
        is_dark_backdrop = eff_theme == "starlight"
        self.sentence_widget.set_display_options(
            self._font_size,
            self._show_furigana,
            theme_name=eff_theme,
            cinema_shadow=is_transparent,
            font_family=self._font_family,
            font_weight=self._font_weight,
            text_color=self._text_color if is_dark_backdrop else "",
            stroke_enabled=self._stroke_enabled and is_dark_backdrop,
            stroke_width=self._stroke_width,
            shadow_enabled=self._shadow_enabled and is_dark_backdrop,
        )
        self.popup.set_theme_name(eff_theme)

    def _update_container_style(self) -> None:
        preset = BACKDROP_PRESETS.get(self._backdrop, BACKDROP_PRESETS["vn_dark"])
        eff_theme = preset["token_theme"]
        p = get_palette(eff_theme)

        if self._backdrop == "transparent":
            self.setWindowOpacity(1.0)
            bg = "transparent"
            radius = 10
        elif self._replace_mode and not self._freeflow_mode:
            # 遮盖替换模式：100% 实色遮住游戏原字，绝不双字幕重影！
            self.setWindowOpacity(1.0)
            bg = preset["opaque_bg"]
            radius = 10
        else:
            self.setWindowOpacity(max(0.45, min(1.0, self._translucent_opacity)))
            bg = preset["opaque_bg"] if self._freeflow_mode else preset["translucent_bg"]
            radius = 18 if self._freeflow_mode else 12

        btn_bg = "rgba(255, 255, 255, 0.09)" if eff_theme == "starlight" else "rgba(255, 255, 255, 0.90)"

        if self._resizing_active or self._size_preview_active:
            border_rule = f"1px dashed {p.accent_pink}"
        elif self._freeflow_mode:
            border_rule = f"1px solid {preset['active_border']}"
        else:
            border_rule = "1px solid transparent"

        self.container.setStyleSheet(
            f"""
            QFrame#OverlayContainer {{
                background-color: {bg};
                border: {border_rule};
                border-radius: {radius}px;
            }}
            QWidget#OverlayToolbar QPushButton {{
                background-color: {btn_bg};
                color: {p.text_primary};
                border: 1px solid {p.border};
                border-radius: 8px;
                padding: 0px 5px;
                font-size: 11px;
                font-weight: 500;
            }}
            QWidget#OverlayToolbar QPushButton:hover {{
                border-color: {p.accent_pink};
                color: {p.accent_pink};
            }}
            """
        )

    def restore_saved_state(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        locked: bool,
        hover_lookup: bool,
        guide_dismissed: bool,
        replace_mode: bool = True,
        backdrop: str = "vn_dark",
        font_size: int = 23,
        always_on_top: bool = True,
        text_align: str = "left",
        blind_listen: bool = False,
        mpv_auto_fit: bool = True,
        auto_hide_on_source_close: bool = True,
        font_family: str = "Noto Sans CJK JP",
        font_weight: int = 500,
        text_color: str = "#EAE5DA",
        stroke_enabled: bool = True,
        stroke_width: float = 2.2,
        shadow_enabled: bool = True,
        show_ja_parallel: bool = False,
        show_memory_graph: bool = True,
        follow_target_window: bool = True,
    ) -> None:
        w = max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, int(width or OVERLAY_DEFAULT_WIDTH)))
        h = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, int(height or OVERLAY_DEFAULT_HEIGHT)))
        screen = QGuiApplication.screenAt(QPoint(x, y)) if (x, y) != (-1, -1) else None
        if screen is None:
            screen = self.screen() or QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                w = max(OVERLAY_MIN_WIDTH, min(w, area.width()))
                h = max(OVERLAY_MIN_HEIGHT, min(h, area.height()))
                x = area.left() + (area.width() - w) // 2
                y = max(area.top(), area.bottom() + 1 - h - 24)
        self._saved_normal_size = (w, h)
        prev_suppress = self._suppress_resize_save
        self._suppress_resize_save = True
        try:
            self.resize(w, h)
        finally:
            self._suppress_resize_save = prev_suppress
        self._update_size_action_label()
        if screen is not None:
            self._last_valid_pos = (int(x), int(y))
            self._initial_saved_geom = (int(x), int(y), w, h)
            self.move(x, y)

        self._locked = bool(locked)
        self.lock_action.setChecked(self._locked)

        self._hover_lookup = bool(hover_lookup)
        self.act_hover.blockSignals(True)
        self.act_hover.setChecked(self._hover_lookup)
        self.act_hover.blockSignals(False)
        self.sentence_widget.set_hover_lookup_enabled(self._hover_lookup)

        self._mpv_auto_fit = bool(mpv_auto_fit)
        if hasattr(self, "act_mpv_auto_fit"):
            self.act_mpv_auto_fit.blockSignals(True)
            self.act_mpv_auto_fit.setChecked(self._mpv_auto_fit)
            self.act_mpv_auto_fit.blockSignals(False)

        self._blind_listen = bool(blind_listen)
        self._blind_revealed = False
        self.act_blind_listen.blockSignals(True)
        self.act_blind_listen.setChecked(self._blind_listen)
        self.act_blind_listen.blockSignals(False)
        self._apply_blind_visibility()

        self._always_on_top = bool(always_on_top)
        self.act_pin.blockSignals(True)
        self.act_pin.setChecked(self._always_on_top)
        self.act_pin.blockSignals(False)
        self._follow_target_window = bool(follow_target_window)
        if hasattr(self, "act_follow_target"):
            self.act_follow_target.blockSignals(True)
            self.act_follow_target.setChecked(self._follow_target_window)
            self.act_follow_target.blockSignals(False)
        self._target_spec = TargetWindowSpec(
            kind=self._target_spec.kind,
            pid=self._target_spec.pid,
            wm_classes=self._target_spec.wm_classes,
            title_hint=self._target_spec.title_hint,
            follow_target=self._follow_target_window,
        )
        self._pinner.set_follow_target(self._follow_target_window)
        self._apply_qt_stay_on_top_flag(self._always_on_top, reshow=False)
        self._pinner.apply_pin(self._always_on_top, initial_geometry=self._initial_saved_geom)

        self._replace_mode = bool(replace_mode)
        self.act_replace.blockSignals(True)
        self.act_replace.setChecked(self._replace_mode)
        self.act_replace.blockSignals(False)

        self._backdrop = backdrop if backdrop in BACKDROP_PRESETS else "vn_dark"
        self.act_backdrop.setText(f"切换底色（{BACKDROP_PRESETS[self._backdrop]['label']}）")

        self.set_text_align(text_align, save=False, toast=False)

        self._font_size = max(15, min(38, int(font_size or 23)))
        self._font_family = (font_family or "").strip() or "Noto Sans CJK JP"
        self._font_weight = 500 if int(font_weight or 500) >= 450 else 400
        col = QColor((text_color or "").strip())
        self._text_color = col.name().upper() if col.isValid() else "#EAE5DA"
        self._stroke_enabled = bool(stroke_enabled)
        self._stroke_width = max(0.0, min(4.5, float(stroke_width if stroke_width is not None else 2.2)))
        self._shadow_enabled = bool(shadow_enabled)
        self._auto_hide_on_source_close = bool(auto_hide_on_source_close)
        if hasattr(self, "act_auto_hide_source"):
            self.act_auto_hide_source.blockSignals(True)
            self.act_auto_hide_source.setChecked(self._auto_hide_on_source_close)
            self.act_auto_hide_source.blockSignals(False)
        if hasattr(self, "act_stroke"):
            self.act_stroke.blockSignals(True)
            self.act_stroke.setChecked(self._stroke_enabled)
            self.act_stroke.blockSignals(False)
        if hasattr(self, "act_shadow"):
            self.act_shadow.blockSignals(True)
            self.act_shadow.setChecked(self._shadow_enabled)
            self.act_shadow.blockSignals(False)
        if hasattr(self, "_font_actions"):
            for fam, act in self._font_actions.items():
                act.blockSignals(True)
                act.setChecked(fam == self._font_family)
                act.blockSignals(False)
        if hasattr(self, "_weight_actions"):
            for wv, act in self._weight_actions.items():
                act.blockSignals(True)
                act.setChecked(wv == self._font_weight)
                act.blockSignals(False)
        if hasattr(self, "_color_actions"):
            for hx, act in self._color_actions.items():
                act.blockSignals(True)
                act.setChecked(hx == self._text_color)
                act.blockSignals(False)
        if hasattr(self, "_stroke_w_actions"):
            for sw, act in self._stroke_w_actions.items():
                act.blockSignals(True)
                act.setChecked(abs(self._stroke_width - sw) < 0.25)
                act.blockSignals(False)
        self._guide_dismissed = bool(guide_dismissed)
        self._show_ja_parallel = bool(show_ja_parallel)
        if hasattr(self, "ja_parallel_action"):
            self.ja_parallel_action.blockSignals(True)
            self.ja_parallel_action.setChecked(self._show_ja_parallel)
            self.ja_parallel_action.blockSignals(False)
        self._show_memory_graph = bool(show_memory_graph)
        self.popup.set_show_memory_graph(self._show_memory_graph)
        if hasattr(self, "act_memory_graph"):
            self.act_memory_graph.blockSignals(True)
            self.act_memory_graph.setChecked(self._show_memory_graph)
            self.act_memory_graph.blockSignals(False)
        self.apply_theme(self._theme_name)

    def _remember_kwin_position(self, x: int, y: int) -> None:
        self._last_valid_pos = (x, y)
        self._emit_state()

    def _emit_state(self) -> None:
        w, h = self._saved_normal_size if (self._freeflow_mode or self._should_auto_fit()) else (self.width(), self.height())
        pos_x, pos_y = self.x(), self.y()
        if QGuiApplication.platformName().startswith("wayland") and (
            self._pinner.reports_position or (pos_x, pos_y) == (0, 0)
        ):
            pos_x, pos_y = self._last_valid_pos
        elif (pos_x, pos_y) != (0, 0):
            self._last_valid_pos = (pos_x, pos_y)
        self.state_saved.emit(
            {
                "x": pos_x,
                "y": pos_y,
                "width": w,
                "height": h,
                "locked": self._locked,
                "hover_lookup": self._hover_lookup,
                "blind_listen": self._blind_listen,
                "mpv_auto_fit": self._mpv_auto_fit,
                "auto_hide_on_source_close": self._auto_hide_on_source_close,
                "follow_target_window": self._follow_target_window,
                "always_on_top": self._always_on_top,
                "replace_mode": self._replace_mode,
                "backdrop": self._backdrop,
                "text_align": self._text_align,
                "font_size": self._font_size,
                "font_family": self._font_family,
                "font_weight": self._font_weight,
                "text_color": self._text_color,
                "stroke_enabled": self._stroke_enabled,
                "stroke_width": self._stroke_width,
                "shadow_enabled": self._shadow_enabled,
                "show_ja_parallel": self._show_ja_parallel,
                "show_memory_graph": self._show_memory_graph,
                "guide_dismissed": self._guide_dismissed,
            }
        )

    def set_context(
        self,
        dict_preference: str,
        known_words: set[str],
        font_size: int,
        show_furigana: bool,
        opacity: float,
        theme_name: str = "sakura",
    ) -> None:
        self._dict_preference = dict_preference
        self._known_words = known_words
        self._font_size = max(15, min(38, int(font_size or self._font_size)))
        self._show_furigana = show_furigana
        self._translucent_opacity = opacity
        self.apply_theme(theme_name)
        self._auto_fit_to_content()

    def show_record(self, record: SentenceRecord) -> None:
        """在目前的窗口范围内更新字幕（mpv 模式下自动适应每句长度与换行高度）。"""
        self._current_record = record
        self._blind_revealed = False
        self._update_transport_visibility()
        self.sentence_widget.set_sentence(record.tokenized)
        self.scroll_area.verticalScrollBar().setValue(0)
        self.popup.hide()
        self._apply_blind_visibility()

    def _apply_blind_visibility(self) -> None:
        record = self._current_record
        if self._blind_listen and not self._blind_revealed and record is not None:
            self.sentence_widget.hide()
            self.inline_trans_label.hide()
            self.blind_hint_label.show()
            self._auto_fit_to_content()
            return
        self.blind_hint_label.hide()
        self.sentence_widget.show()
        self._refresh_inline_subtitle_bar(record)
        self._auto_fit_to_content()

    def _refresh_inline_subtitle_bar(self, record: SentenceRecord | None) -> None:
        if record is None:
            self.inline_trans_label.hide()
            return
        parts: list[str] = []
        is_en = record.tokenized.language == "en"
        if is_en and self._show_ja_parallel:
            if record.japanese_parallel:
                parts.append(f"🇯🇵 {record.japanese_parallel}")
            else:
                parts.append("🇯🇵 日语对照生成中…")
                self.ja_parallel_requested.emit(record)
        if self._show_inline_trans:
            tr = record.pack_translation or record.sentence_translation
            if is_en and not self._show_ja_parallel and record.japanese_parallel:
                parts.append(f"🇯🇵 {record.japanese_parallel}")
            if tr:
                parts.append(tr)
        if parts:
            self.inline_trans_label.setText("  ｜  ".join(parts))
            self.inline_trans_label.show()
        else:
            self.inline_trans_label.hide()

    def set_japanese_parallel(self, record: SentenceRecord, ja_text: str) -> None:
        if self._current_record is record and ja_text:
            record.japanese_parallel = ja_text
            self._refresh_inline_subtitle_bar(record)
            self._auto_fit_to_content()

    def _toggle_ja_parallel(self, checked: bool) -> None:
        self._show_ja_parallel = bool(checked)
        if hasattr(self, "ja_parallel_action"):
            self.ja_parallel_action.blockSignals(True)
            self.ja_parallel_action.setChecked(self._show_ja_parallel)
            self.ja_parallel_action.blockSignals(False)
        self._refresh_inline_subtitle_bar(self._current_record)
        self._auto_fit_to_content()
        self.show_toast("英日双轨对照：已打开" if checked else "英日双轨对照：已关闭", 1600)
        self._emit_state()

    def _toggle_memory_graph(self, checked: bool) -> None:
        self._show_memory_graph = bool(checked)
        self.popup.set_show_memory_graph(self._show_memory_graph)
        if hasattr(self, "act_memory_graph"):
            self.act_memory_graph.blockSignals(True)
            self.act_memory_graph.setChecked(self._show_memory_graph)
            self.act_memory_graph.blockSignals(False)
        self.show_toast("浮窗联想图形：已打开" if checked else "浮窗联想图形：已关闭", 1600)
        self._emit_state()

    def reveal_blind_subtitle(self) -> None:
        if self._blind_listen and not self._blind_revealed:
            self._blind_revealed = True
            self._apply_blind_visibility()

    def _toggle_blind_listen(self, checked: bool) -> None:
        self._blind_listen = bool(checked)
        self._blind_revealed = False
        self.act_blind_listen.blockSignals(True)
        self.act_blind_listen.setChecked(self._blind_listen)
        self.act_blind_listen.blockSignals(False)
        self._apply_blind_visibility()
        self.show_toast("盲听模式：移入鼠标核对字幕" if checked else "已关闭盲听模式")
        self._emit_state()

    def set_inline_translation(self, record: SentenceRecord, text: str) -> None:
        if self._current_record is record and self._show_inline_trans:
            parts: list[str] = []
            if record.tokenized.language == "en" and record.japanese_parallel:
                parts.append(f"🇯🇵 {record.japanese_parallel}")
            if text:
                parts.append(text)
            if parts:
                self.inline_trans_label.setText("  ｜  ".join(parts))
                self.inline_trans_label.show()
                self._auto_fit_to_content()

    def _apply_qt_stay_on_top_flag(self, pinned: bool, reshow: bool = True) -> None:
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(pinned))
        self.popup.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(pinned))
        if was_visible and reshow:
            self.show()
            self.raise_()

    def _toggle_always_on_top(self, checked: bool) -> None:
        self._always_on_top = bool(checked)
        self.act_pin.blockSignals(True)
        self.act_pin.setChecked(self._always_on_top)
        self.act_pin.blockSignals(False)
        if self._pinner.is_supported:
            # KDE Plasma Wayland：直接通过 KWin DBus 即时切换 keepAbove（零闪烁、不重建窗口！）
            self._pinner.apply_pin(checked, force_reload=True)
        else:
            # X11 / Windows / macOS：通过 Qt 原生 WindowStaysOnTopHint 切换
            self._apply_qt_stay_on_top_flag(checked, reshow=True)
        self.show_toast("已置顶" if checked else "已取消置顶")
        self.always_on_top_changed.emit(checked)
        self._emit_state()

    def shutdown_window_pin(self) -> None:
        """退出主程式时卸载 KWin 置顶脚本。"""
        self._pinner.shutdown()

    def _toggle_replace_mode(self, checked: bool) -> None:
        self._replace_mode = bool(checked)
        self.act_replace.blockSignals(True)
        self.act_replace.setChecked(self._replace_mode)
        self.act_replace.blockSignals(False)
        self._update_container_style()
        self.show_toast("遮盖模式" if checked else "轻透模式")
        self.replace_mode_changed.emit(checked)
        self._emit_state()

    def set_backdrop(self, backdrop: str, save: bool = True) -> None:
        if backdrop not in BACKDROP_PRESETS:
            return
        self._backdrop = backdrop
        self.act_backdrop.setText(f"切换底色（{BACKDROP_PRESETS[self._backdrop]['label']}）")
        self.apply_theme(self._theme_name)
        if save:
            self._emit_state()

    def _cycle_backdrop(self) -> None:
        idx = BACKDROP_ORDER.index(self._backdrop) if self._backdrop in BACKDROP_ORDER else 0
        self.set_backdrop(BACKDROP_ORDER[(idx + 1) % len(BACKDROP_ORDER)], save=True)
        self.show_toast(f"底色：{BACKDROP_PRESETS[self._backdrop]['label']}")

    def set_font_size(self, size: int, *, save: bool = True, toast: bool = False) -> None:
        """精准设定覆盖层字幕字号（15–38px），不破坏当前字体／配色／描边。"""
        self._font_size = max(15, min(38, int(size)))
        self.apply_theme(self._theme_name)
        self._auto_fit_to_content()
        if toast:
            self.show_toast(f"字体 {self._font_size}px")
        if save:
            self._emit_state()

    def _adjust_font_size(self, delta: int) -> None:
        self.set_font_size(self._font_size + delta, save=True, toast=True)

    def _toggle_lock(self, checked: bool) -> None:
        self._locked = bool(checked)
        self.lock_action.setChecked(self._locked)
        if self._locked:
            self._resize_edges = Qt.Edge(0)
            self._resizing_active = False
            self.unsetCursor()
            self.corner_mark.set_highlighted(False)
            self._update_container_style()
        if checked and not self._guide_dismissed:
            self._guide_dismissed = True
        self.show_toast("已锁定位置与大小" if checked else "已解锁，可拖拽移动或缩放")
        self._emit_state()

    def _toggle_hover_lookup(self, checked: bool) -> None:
        self._hover_lookup = bool(checked)
        self.act_hover.blockSignals(True)
        self.act_hover.setChecked(self._hover_lookup)
        self.act_hover.blockSignals(False)
        self.sentence_widget.set_hover_lookup_enabled(self._hover_lookup)
        self.show_toast("悬停查词" if checked else "点击查词")
        self._emit_state()

    def _toggle_inline_trans(self, checked: bool) -> None:
        self._show_inline_trans = checked
        self.translation_action.setChecked(checked)
        if not checked:
            self.inline_trans_label.hide()
            self._auto_fit_to_content()
            return
        if self._current_record is None:
            return
        if self._current_record.pack_translation or self._current_record.sentence_translation:
            self.inline_trans_label.setText(self._current_record.pack_translation or self._current_record.sentence_translation)
            self.inline_trans_label.show()
            self._auto_fit_to_content()
        else:
            self.inline_trans_label.setText("取得译文中…")
            self.inline_trans_label.show()
            self._auto_fit_to_content()
            self.translate_requested.emit(self._current_record)

    def toggle_freeflow_mode(self) -> None:
        """无阻沉浸：缩成迷你角落胶囊；展开：恢复原字幕框大小。"""
        prev_suppress = self._suppress_resize_save
        self._suppress_resize_save = True
        try:
            if not self._freeflow_mode:
                self._saved_normal_size = (self.width(), self.height())
                self._freeflow_mode = True
                self._resize_edges = Qt.Edge(0)
                self._resizing_active = False
                self._apply_cursor_shape(None)
                self.corner_mark.set_highlighted(False)
                self.corner_controls.hide()
                self.corner_mark.hide()
                self.scroll_area.hide()
                self.inline_trans_label.hide()
                self.popup.hide()
                self.capsule_bar.show()
                self.setMinimumSize(210, 38)
                self.resize(230, 42)
            else:
                target_w, target_h = self._saved_normal_size
                self.capsule_bar.hide()
                self.setMinimumSize(OVERLAY_MIN_WIDTH, OVERLAY_MIN_HEIGHT)
                self.scroll_area.show()
                self.resize(target_w, target_h)
                self._freeflow_mode = False
                self._sync_corner_controls_visibility()
                self.corner_mark.show()
                if self._current_record is not None:
                    self.show_record(self._current_record)
        finally:
            self._suppress_resize_save = prev_suppress
        self._update_layout_margins()
        self._update_container_style()
        self._position_corner_and_toast()
        if not self._freeflow_mode:
            self._auto_fit_to_content()
        self.freeflow_mode_changed.emit(self._freeflow_mode)

    @property
    def is_freeflow_mode(self) -> bool:
        return self._freeflow_mode

    def show_toast(self, message: str, ms: int = 2400) -> None:
        if hasattr(self, "mine_whisper"):
            self.mine_whisper.hide()
        self.toast_label.setText(message)
        if not self._freeflow_mode:
            self.toast_label.show()
            self._position_corner_and_toast()
        self._toast_timer.start(ms)

    def _clear_toast(self) -> None:
        self.toast_label.hide()
        self.toast_label.clear()

    def show_mine_whisper(self, lemma: str, note_id: int = 0, duration_ms: int = 2400, *, text: str = "") -> None:
        """在覆盖层角落以微透明小胶囊静默提示已收录，绝不弹新窗口或打断当前悬停查词。"""
        self._whisper_note_id = int(note_id or 0)
        self._whisper_lemma = lemma
        self.toast_label.hide()
        short_lemma = lemma if len(lemma) <= 10 else lemma[:9] + "…"
        self.whisper_label.setText(text or f"✓ 已收「{short_lemma}」")
        self.whisper_undo_btn.setVisible(self._whisper_note_id > 0)
        self.whisper_undo_btn.setEnabled(True)
        if not self._freeflow_mode:
            self.mine_whisper.adjustSize()
            self.mine_whisper.move(12, max(4, self.container.height() - self.mine_whisper.height() - 5))
            self.mine_whisper.show()
            self.mine_whisper.raise_()
        self._whisper_timer.start(duration_ms)

    def _clear_mine_whisper(self) -> None:
        self.mine_whisper.hide()
        self.whisper_label.clear()

    def _on_whisper_undo_clicked(self) -> None:
        if self._whisper_note_id <= 0:
            self._clear_mine_whisper()
            return
        nid = self._whisper_note_id
        lemma = self._whisper_lemma
        self._whisper_note_id = 0
        self.whisper_undo_btn.hide()
        self.whisper_label.setText(f"↩ 撤销「{lemma}」…")
        self.mine_whisper.adjustSize()
        self.undo_mine_requested.emit(nid, lemma)

    def update_known_word(self, lemma: str, is_known: bool = True) -> None:
        """就地更新已收录词样式，绝不重建按钮、绝不关闭当前正在查看其他词的悬停浮窗。"""
        if is_known:
            self._known_words.add(lemma)
            if lemma.isascii():
                self._known_words.add(lemma.lower())
        else:
            self._known_words.discard(lemma)
            if lemma.isascii():
                self._known_words.discard(lemma.lower())
        self.sentence_widget.update_known_word(lemma, is_known=is_known)
        # 仅当浮窗当前恰好停在刚收录/撤销的同一个词上时，静默刷新按钮文字
        if self.popup.isVisible() and self.popup._token is not None:
            cur_tok = self.popup._token
            cur_lemma = cur_tok.lookup.lemma if cur_tok.lookup else cur_tok.lemma
            matched = (
                (cur_lemma.lower() == lemma.lower() or cur_tok.surface.lower() == lemma.lower())
                if cur_tok.language == "en"
                else (cur_lemma == lemma or cur_tok.surface == lemma)
            )
            if matched:
                self.popup.mine_btn.setText("追加例句" if is_known else "一键收录")

    def refresh_popup_if_showing(self, token: Token) -> None:
        """后台联网补全英文释义/日语联动后，若浮窗仍停在该词上则无闪烁原地刷新。"""
        if not self.popup.isVisible() or self.popup._token is not token or self.popup._last_popup_args is None:
            return
        _, dict_pref, already_known, particle_info, sentence, translation = self.popup._last_popup_args
        self.popup._render_popup_token(
            token,
            dict_pref,
            already_known,
            None if self.popup._showing_phrase else particle_info,
            sentence,
            translation,
            show=True,
        )
        self.popup._reapply_size_bound()

    def _position_and_show_popup(self, token: Token, anchor_top: QPoint) -> None:
        record = self._current_record
        is_en = getattr(token, "language", "ja") == "en"
        phrase_tok: Token | None = None
        if record is not None and self._dictionary is not None:
            if is_en:
                tok_idx = next((i for i, t in enumerate(record.tokenized.tokens) if t is token), -1)
                if tok_idx >= 0:
                    phrase_tok = self._dictionary.find_english_phrase_for_token(
                        record.tokenized.tokens, tok_idx, known_words=self._known_words
                    )
            else:
                pm = find_phrase_for_token(record.raw_text, record.tokenized.tokens, token, self._dictionary)
                if pm is not None:
                    phrase_tok = build_phrase_token(pm)
        active_for_known = phrase_tok if phrase_tok is not None else token
        if is_en:
            known_low = {w.lower() for w in self._known_words if w}
            already_known = (
                active_for_known.lemma.lower() in known_low
                or active_for_known.surface.lower() in known_low
            )
            particle_info = None
        else:
            already_known = active_for_known.lemma in self._known_words or active_for_known.surface in self._known_words
            particle_info = (
                self._grammar_engine.get_particle_info(token.surface)
                if self._grammar_engine is not None
                else None
            )
        if self._options_menu.isVisible():
            return
        self.popup.hide()
        self._mouse_inside_popup = False
        self.popup.reset_lookup_area()
        en_hint_for_ja = ""
        if not is_en and self._dictionary is not None and particle_info is None:
            ja_lm = token.lookup.lemma if token.lookup else token.lemma
            en_hint_for_ja = self._dictionary.lookup_japanese_to_english_hint(ja_lm, token.lookup)

        self.popup.popup_for_token(
            token,
            self._dict_preference,
            already_known,
            particle_info,
            record.raw_text if record else "",
            (record.pack_translation or record.sentence_translation) if record else "",
            show=False,
            phrase_token=phrase_tok,
            tokens=record.tokenized.tokens if record else (),
            analysis=record.grammar_analysis if record else None,
            en_hint_for_ja=en_hint_for_ja,
        )
        if is_en and not active_for_known.is_function_word:
            br = getattr(active_for_known.lookup, "english_bridge", None) if active_for_known.lookup else None
            is_proper = bool(br and br.is_proper_noun)
            if not is_proper and (br is None or not br.zh_gloss or not br.display_ipa):
                self.english_enrich_requested.emit(active_for_known)
        if QGuiApplication.platformName().startswith("wayland"):
            self._show_wayland_lookup(anchor_top)
            return

        screen = QGuiApplication.screenAt(anchor_top) or self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            self.popup.hide()
            return
        subtitles = QRect(self.mapToGlobal(QPoint()), self.size())
        rect = _lookup_popup_geometry(screen.availableGeometry(), subtitles, self.popup.size(), anchor_top.x())
        if not rect.isValid():
            self.popup.hide()
            return
        self.popup.fit_to_lookup_area(rect.size())
        rect = _lookup_popup_geometry(screen.availableGeometry(), subtitles, self.popup.size(), anchor_top.x())
        if not rect.isValid() or rect.size() != self.popup.size():
            self.popup.hide()
            return
        self.popup.move(rect.topLeft())
        self.popup.show()

    def _show_wayland_lookup(self, anchor_top: QPoint) -> None:
        # Wayland 顶层窗口的全域座标可能是合成值。用 xdg_popup 锚定父窗口的整块字幕。
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        free_h = area.height() - self.height() - 16
        max_height = max(140, min(420, int(free_h * 0.65)))
        if free_h < 132 or area.width() <= 16:
            return
        self.popup.fit_to_lookup_area(QSize(min(self.popup.width(), area.width() - 16),
                                            min(self.popup.height(), max_height)))
        relative_x = self.mapFromGlobal(anchor_top).x()
        window = self.popup.windowHandle()
        if window is None:
            # winId() 会连带替字幕容器建立原生子窗口；浮窗只需要自己的 QWindow。
            self.popup.create()
            window = self.popup.windowHandle()
        if window is None:
            return
        window.setTransientParent(self.windowHandle())
        window.setProperty("_q_waylandPopupAnchorRect", _wayland_lookup_anchor(self.size(), relative_x))
        window.setProperty("_q_waylandPopupGravity", (Qt.Edge.TopEdge | Qt.Edge.RightEdge).value)
        # xdg_positioner slide_x + flip_y：允许左右平移，垂直方向只准整块翻到字幕下方。
        window.setProperty("_q_waylandPopupConstraintAdjustment", 1 | 8)
        self.popup.show()

    def _on_token_clicked(self, token: Token, anchor_top: QPoint) -> None:
        self._popup_hide_timer.stop()
        self._position_and_show_popup(token, anchor_top)

    def _on_token_hovered(self, token: Token, anchor_top: QPoint) -> None:
        if QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            return
        if self._dock_hovered or self._resizing_active:
            return
        self._popup_hide_timer.stop()
        self._position_and_show_popup(token, anchor_top)

    def _on_token_hover_left(self) -> None:
        if self._hover_lookup:
            self._popup_hide_timer.start()

    def _on_popup_hover_enter(self) -> None:
        self._mouse_inside_popup = True
        self._popup_hide_timer.stop()

    def _on_popup_hover_leave(self) -> None:
        self._mouse_inside_popup = False
        self._popup_hide_timer.start()

    def _maybe_hide_popup(self) -> None:
        if not self._mouse_inside_popup:
            self.popup.hide()

    def _on_popup_mine(self, token: Token) -> None:
        if self._current_record is not None:
            self.mine_requested.emit(self._current_record, token)

    def _on_popup_copy_prompt(self, token: Token | None) -> None:
        if self._current_record is not None:
            self.copy_prompt_requested.emit(self._current_record, token)

    def _set_hover_flags(
        self,
        *,
        overlay_hovered: bool | None = None,
        dock_hovered: bool | None = None,
    ) -> None:
        changed = False
        if overlay_hovered is not None and self._overlay_hovered != overlay_hovered:
            self._overlay_hovered = overlay_hovered
            changed = True
        if dock_hovered is not None and self._dock_hovered != dock_hovered:
            self._dock_hovered = dock_hovered
            changed = True
        if changed:
            self._refresh_dock_style()

    def _resize_edges_at(self, pos: QPoint) -> Qt.Edge:
        """检测光标是否位于覆盖层可拖拽缩放的四边或右下角缩放热区。"""
        if self._locked or self._freeflow_mode:
            return Qt.Edge(0)
        if self.corner_controls.isVisible():
            dock_rect = QRect(
                self.corner_controls.mapTo(self, QPoint()),
                self.corner_controls.size(),
            )
            if dock_rect.contains(pos):
                return Qt.Edge(0)

        w, h = self.width(), self.height()
        corner_m = 14
        if pos.x() >= w - corner_m and pos.y() >= h - corner_m:
            return Qt.Edge.RightEdge | Qt.Edge.BottomEdge

        edge_m = 6
        edges = Qt.Edge(0)
        if pos.x() < edge_m:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= w - edge_m:
            edges |= Qt.Edge.RightEdge
        if pos.y() < edge_m:
            edges |= Qt.Edge.TopEdge
        elif pos.y() >= h - edge_m:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for_edges(edges: Qt.Edge) -> Qt.CursorShape | None:
        if edges in (
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
        ):
            return Qt.CursorShape.SizeFDiagCursor
        if edges in (
            Qt.Edge.RightEdge | Qt.Edge.TopEdge,
            Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
        ):
            return Qt.CursorShape.SizeBDiagCursor
        if edges in (Qt.Edge.LeftEdge, Qt.Edge.RightEdge):
            return Qt.CursorShape.SizeHorCursor
        if edges in (Qt.Edge.TopEdge, Qt.Edge.BottomEdge):
            return Qt.CursorShape.SizeVerCursor
        return None

    def _apply_cursor_shape(self, shape: Qt.CursorShape | None) -> None:
        """仅在光标样式确实变更时呼叫 setCursor/unsetCursor，避免 Wayland 每移动 1px 就提交表面重绘。"""
        if shape == self._cursor_shape:
            return
        self._cursor_shape = shape
        if shape is not None:
            self.setCursor(shape)
        else:
            self.unsetCursor()

    def _update_hover_state(self, pos: QPoint) -> None:
        if self._blind_listen and not self._blind_revealed:
            self.reveal_blind_subtitle()
        dock_hit = False
        if not self._freeflow_mode:
            dock_rect = QRect(
                self.corner_controls.mapTo(self, QPoint()),
                self.corner_controls.size(),
            )
            dock_hit = dock_rect.contains(pos)
        self._set_hover_flags(overlay_hovered=True, dock_hovered=dock_hit)

        if self._resize_edges != Qt.Edge(0):
            return
        edges = self._resize_edges_at(pos)
        self._apply_cursor_shape(self._cursor_for_edges(edges))
        self.corner_mark.set_highlighted(edges == (Qt.Edge.RightEdge | Qt.Edge.BottomEdge))

    def _clear_hover_state(self) -> None:
        self._set_hover_flags(overlay_hovered=False, dock_hovered=False)
        if self._resize_edges == Qt.Edge(0):
            self._apply_cursor_shape(None)
            if not self._resizing_active:
                self.corner_mark.set_highlighted(False)

    def _apply_manual_resize(self, global_pos: QPoint) -> None:
        dx = global_pos.x() - self._resize_origin_global.x()
        dy = global_pos.y() - self._resize_origin_global.y()
        orig = self._resize_origin_geom
        left, top, right, bottom = orig.left(), orig.top(), orig.right(), orig.bottom()

        if self._resize_edges & Qt.Edge.LeftEdge:
            new_w = max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, orig.width() - dx))
            left = right - new_w + 1
        elif self._resize_edges & Qt.Edge.RightEdge:
            new_w = max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, orig.width() + dx))
            right = left + new_w - 1

        if self._resize_edges & Qt.Edge.TopEdge:
            new_h = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, orig.height() - dy))
            top = bottom - new_h + 1
        elif self._resize_edges & Qt.Edge.BottomEdge:
            new_h = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, orig.height() + dy))
            bottom = top + new_h - 1

        self.setGeometry(QRect(QPoint(left, top), QPoint(right, bottom)))

    def _finish_interactive_resize(self) -> None:
        self._resize_save_timer.stop()
        was_resizing = self._resizing_active
        self._resizing_active = False
        if was_resizing:
            self.corner_mark.set_highlighted(False)
            self._update_container_style()
        if not self._freeflow_mode and not self._auto_fitting:
            self._auto_fit_anchor_rect = self.geometry()
            if self._mpv_connected and self._mpv_auto_fit:
                self._mpv_max_width_override = self.width()
                if was_resizing:
                    self.show_toast(f"mpv 自动适应最大宽度：{self.width()} px", 1800)
            else:
                self._saved_normal_size = (self.width(), self.height())
            self._update_size_action_label()
            self._emit_state()

    def eventFilter(self, watched, ev: QEvent) -> bool:  # noqa: N802
        if hasattr(self, "corner_controls") and (
            watched is self.corner_controls or watched.parent() is self.corner_controls
        ):
            etype = ev.type()
            if etype in (QEvent.Type.Enter, QEvent.Type.HoverEnter):
                self._popup_hide_timer.stop()
                self.popup.hide()
                self._apply_cursor_shape(None)
                self.corner_mark.set_highlighted(False)
                self._set_hover_flags(overlay_hovered=True, dock_hovered=True)
            elif etype in (QEvent.Type.Leave, QEvent.Type.HoverLeave) and watched is self.corner_controls:
                self._set_hover_flags(dock_hovered=False)
        return super().eventFilter(watched, ev)

    def event(self, ev: QEvent) -> bool:  # noqa: N802
        etype = ev.type()
        if etype in (QEvent.Type.HoverEnter, QEvent.Type.HoverMove):
            self._update_hover_state(ev.position().toPoint())
        elif etype == QEvent.Type.HoverLeave:
            self._clear_hover_state()
        return super().event(ev)

    def enterEvent(self, event) -> None:  # noqa: N802
        self.reveal_blind_subtitle()
        self._set_hover_flags(overlay_hovered=True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._clear_hover_state()
        self._popup_hide_timer.start()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        # 透明像素需要覆写上一帧；子元件稍后才绘制本帧的字幕与圆角。
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(event.rect(), Qt.GlobalColor.transparent)
        painter.end()

    def moveEvent(self, event) -> None:  # noqa: N802
        # 拖拽时旧锚点已失效。下一次悬停依新位置重新计算。
        if hasattr(self, "popup"):
            self.popup.hide()
            self._mouse_inside_popup = False
        if (self.isVisible() and not QGuiApplication.platformName().startswith("wayland")
                and not self._freeflow_mode and not self._size_preview_active):
            self._resize_save_timer.start()
        super().moveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._locked:
            self.popup.hide()
            edges = self._resize_edges_at(event.position().toPoint())
            if edges != Qt.Edge(0):
                self._resizing_active = True
                self.corner_mark.set_highlighted(edges == (Qt.Edge.RightEdge | Qt.Edge.BottomEdge))
                self._update_container_style()
                self.show_toast(f"{self.width()} × {self.height()}", 1500)
                win = self.windowHandle()
                if win is not None and win.startSystemResize(edges):
                    self._resize_save_timer.start()
                    event.accept()
                    return
                self._resize_edges = edges
                self._resize_origin_global = event.globalPosition().toPoint()
                self._resize_origin_geom = self.geometry()
                event.accept()
                return

            win = self.windowHandle()
            if win is not None and win.startSystemMove():
                event.accept()
                return
            if not QGuiApplication.platformName().startswith("wayland"):
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._resize_edges != Qt.Edge(0) and not self._locked:
            self._apply_manual_resize(event.globalPosition().toPoint())
            event.accept()
            return
        if self._drag_offset is not None and not self._locked:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._resize_edges != Qt.Edge(0) and event.button() == Qt.MouseButton.LeftButton:
            self._resize_edges = Qt.Edge(0)
            self._finish_interactive_resize()
            event.accept()
            return
        if self._drag_offset is not None and event.button() == Qt.MouseButton.LeftButton:
            offset, self._drag_offset = self._drag_offset, None
            if not self._locked:
                self.move(event.globalPosition().toPoint() - offset)
                self._auto_fit_anchor_rect = self.geometry()
            self._emit_state()
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._freeflow_mode:
            if not self._auto_fitting and not (self._mpv_connected and self._mpv_auto_fit):
                self._saved_normal_size = (self.width(), self.height())
            self._update_layout_margins()
            self._position_corner_and_toast()
            self._update_size_action_label()
            if self._resizing_active:
                self.show_toast(f"{self.width()} × {self.height()}", 1500)
                if self._resize_edges == Qt.Edge(0):
                    self._resize_save_timer.start()
            elif (
                not self._suppress_resize_save
                and not self._size_preview_active
                and not self._auto_fitting
                and self.isVisible()
            ):
                self._resize_save_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._resize_save_timer.stop()
        self._drag_offset = None
        self._resize_edges = Qt.Edge(0)
        self._resizing_active = False
        self._overlay_hovered = False
        self._dock_hovered = False
        self.corner_controls.hide()
        self.popup.hide()
        self._emit_state()
        self.visibility_changed.emit(False)
        super().hideEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._should_auto_fit():
            self._auto_fit_to_content()
        self._update_layout_margins()
        self._position_corner_and_toast()
        self._overlay_hovered = self.underMouse()
        self._dock_hovered = False
        self._sync_corner_controls_visibility()
        self._refresh_dock_style()
        self._pinner.ensure_active(initial_geometry=self._initial_saved_geom)
        self._initial_saved_geom = None
        self.visibility_changed.emit(True)
