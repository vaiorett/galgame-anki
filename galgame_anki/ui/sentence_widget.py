"""可互动点击分词台词渲染元件（支援二次元双主题与自然视觉小说行文节奏）。"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from galgame_anki.core.tokenizer import (
    Token,
    TokenizedSentence,
    build_conjugated_inline_furigana,
    contains_kanji,
)
from galgame_anki.ui.theme import get_palette

# 护眼柔和字幕配色默认（取代刺眼纯白 #FFFFFF）
SUBTITLE_COLOR_PRESETS: tuple[tuple[str, str], ...] = (
    ("柔暖象牙白（推荐）", "#EAE5DA"),
    ("护眼米白", "#EDE7D5"),
    ("柔雾灰白", "#E2E4EA"),
    ("浅雾青白", "#DCE6EC"),
)

# 精选常见日文字体优先排序与中文标注
_PREFERRED_JP_FONTS: tuple[tuple[str, str], ...] = (
    ("Noto Sans CJK JP", "现代黑体"),
    ("BIZ UDPGothic", "森泽护眼黑体"),
    ("BIZ UDGothic", "森泽黑体"),
    ("M+ 1p", "圆润现代黑体"),
    ("M+ 2p", "圆润黑体"),
    ("M+ 1c", "圆角黑体"),
    ("Source Han Sans JP", "思源黑体"),
    ("Noto Serif CJK JP", "日系明朝体"),
    ("BIZ UDPMincho", "森泽护眼明朝"),
    ("Source Han Serif JP", "思源宋体"),
    ("IPAexGothic", "IPA 标准黑体"),
    ("IPAexMincho", "IPA 标准明朝"),
    ("IPAGothic", "IPA 黑体"),
    ("IPAMincho", "IPA 明朝"),
    ("Noto Sans Mono CJK JP", "等宽黑体"),
    ("Droid Sans Japanese", "经典日文字体"),
    ("VL PGothic", "VL 比例黑体"),
)


def discover_japanese_fonts() -> list[tuple[str, str]]:
    """检测系统目前已安装的日文字体，返回 [(font_family, display_label), ...]。"""
    try:
        ja_families = set(QFontDatabase.families(QFontDatabase.WritingSystem.Japanese))
        all_families = set(QFontDatabase.families())
    except Exception:
        ja_families = set()
        all_families = set()

    results: list[tuple[str, str]] = []
    seen: set[str] = set()

    for fam, desc in _PREFERRED_JP_FONTS:
        if fam in ja_families or fam in all_families:
            results.append((fam, f"{fam}（{desc}）"))
            seen.add(fam)

    for fam in sorted(ja_families):
        if fam in seen:
            continue
        low = fam.lower()
        # 略过纯繁简或韩文变体以保持清单俐落
        if any(tag in low for tag in ("cjk tc", "cjk sc", "cjk hk", "cjk kr")):
            continue
        results.append((fam, fam))
        seen.add(fam)
        if len(results) >= 16:
            break

    if not results:
        results.append(("Noto Sans CJK JP", "Noto Sans CJK JP（现代黑体）"))
    return results


def _normalize_hex_color(color_str: str, fallback: str = "#EAE5DA") -> str:
    c = QColor((color_str or "").strip())
    return c.name().upper() if c.isValid() else fallback


_UNIT_RINGS: dict[int, tuple[tuple[float, float], ...]] = {
    steps: tuple(
        (math.cos(2.0 * math.pi * i / steps), math.sin(2.0 * math.pi * i / steps))
        for i in range(steps)
    )
    for steps in (8, 12, 16, 20)
}


def _paint_native_outlined_text(
    painter: QPainter,
    x: float,
    baseline_y: float,
    text: str,
    font: QFont,
    *,
    fill_color: QColor,
    stroke_enabled: bool,
    stroke_width: float,
    stroke_color: QColor,
    shadow_enabled: bool,
    draw_shadow_and_stroke: bool = True,
    draw_fill: bool = True,
) -> None:
    """使用 FreeType 原生 drawText 环形描边＋柔影绘制字幕，彻底避免可变字体 OddEvenFill 笔画交错破洞。"""
    if not text:
        return
    painter.setFont(font)
    r = max(0.0, min(4.5, float(stroke_width))) if stroke_enabled else 0.0

    if draw_shadow_and_stroke:
        if shadow_enabled:
            # 柔和向下投影（两层半透明柔晕，使用预计算查表零三角函数开销）
            for dy, spread, alpha, steps in (
                (2.2, r + 1.1, 52, 8),
                (1.4, r + 0.35, 118, 8),
            ):
                painter.setPen(QColor(0, 0, 0, alpha))
                if spread <= 0.2:
                    painter.drawText(QPointF(x, baseline_y + dy), text)
                else:
                    by = baseline_y + dy
                    for cx, cy in _UNIT_RINGS[steps]:
                        painter.drawText(QPointF(x + cx * spread, by + cy * spread), text)

        if stroke_enabled and r > 0.0:
            painter.setPen(stroke_color)
            rings: tuple[tuple[float, int], ...]
            if r > 2.4:
                rings = ((r, 20), (r * 0.65, 12), (r * 0.35, 8))
            elif r > 1.2:
                rings = ((r, 16), (r * 0.55, 8))
            else:
                rings = ((r, 12),)
            for rad, steps in rings:
                for cx, cy in _UNIT_RINGS[steps]:
                    painter.drawText(QPointF(x + cx * rad, baseline_y + cy * rad), text)

    if draw_fill:
        painter.setPen(fill_color)
        painter.drawText(QPointF(x, baseline_y), text)


class _OutlinedTokenButton(QPushButton):
    """电影级字幕词元按钮：搭配父层两阶段绘制实现零缝隙自然日文排字、锐利黑描边与柔和阴影。"""

    def __init__(self, raw_text: str, parent: QWidget | None = None) -> None:
        super().__init__(raw_text.replace("&", "&&"), parent)
        self._raw_text = raw_text
        self._font = QFont("Noto Sans CJK JP")
        self._font.setPixelSize(22)
        self._font.setWeight(QFont.Weight.Medium)
        self._fill_color = QColor("#EAE5DA")
        self._hover_fill = QColor("#F5F1E8")
        self._bg_color = QColor(0, 0, 0, 0)
        self._hover_bg = QColor(244, 114, 182, 72)
        self._underline_color = QColor(0, 0, 0, 0)
        self._underline_dotted = False
        self._underline_width = 1.6
        self._stroke_enabled = True
        self._stroke_width = 2.2
        self._stroke_color = QColor("#0B0D14")
        self._shadow_enabled = True
        self._is_punctuation = False
        self._hovered = False
        self._parent_painted = False
        self.setFlat(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0px; }")

    def configure_visuals(
        self,
        *,
        font: QFont,
        fill_color: QColor,
        hover_fill: QColor,
        bg_color: QColor,
        hover_bg: QColor,
        underline_color: QColor,
        underline_dotted: bool,
        underline_width: float = 1.6,
        stroke_enabled: bool,
        stroke_width: float,
        stroke_color: QColor,
        shadow_enabled: bool,
        is_punctuation: bool,
        parent_painted: bool = False,
    ) -> None:
        self._font = QFont(font)
        self._fill_color = QColor(fill_color)
        self._hover_fill = QColor(hover_fill)
        self._bg_color = QColor(bg_color)
        self._hover_bg = QColor(hover_bg)
        self._underline_color = QColor(underline_color)
        self._underline_dotted = bool(underline_dotted)
        self._underline_width = float(underline_width)
        self._stroke_enabled = bool(stroke_enabled)
        self._stroke_width = max(0.0, min(4.5, float(stroke_width)))
        self._stroke_color = QColor(stroke_color)
        self._shadow_enabled = bool(shadow_enabled)
        self._is_punctuation = bool(is_punctuation)
        self._parent_painted = bool(parent_painted)
        self.setFont(self._font)
        self.updateGeometry()
        self.update()
        if self._parent_painted and self.parentWidget() is not None:
            self.parentWidget().update()

    def _paddings(self) -> tuple[int, int, int, int]:
        sw = math.ceil(self._stroke_width) if self._stroke_enabled else 0
        extra_shadow = 2 if self._shadow_enabled else 0
        # 父层统一两阶段绘制时，横向零多余空白让日文字幕自然紧密（外の世界を知りたい）；独立绘制则保留描边留白
        pad_x = 0 if self._parent_painted else (sw + (0 if self._is_punctuation else 1))
        pad_top = sw + 1
        pad_bottom = sw + extra_shadow + 3
        return pad_x, pad_top, pad_x, pad_bottom

    def baseline_offset(self) -> tuple[float, float]:
        fm = QFontMetrics(self._font)
        pl, pt, _pr, _pb = self._paddings()
        return float(pl), float(pt + fm.ascent())

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self._font)
        pl, pt, pr, pb = self._paddings()
        if not self._raw_text.strip():
            min_space = max(5, round(self._font.pixelSize() * 0.30))
            text_w = max(min_space, fm.horizontalAdvance(self._raw_text))
        else:
            text_w = max(4, fm.horizontalAdvance(self._raw_text))
        text_h = max(12, fm.height())
        return QSize(text_w + pl + pr, text_h + pt + pb)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def enterEvent(self, event) -> None:  # noqa: N802
        if self.isEnabled():
            self._hovered = True
            if self._parent_painted and self.parentWidget() is not None:
                self.parentWidget().update(self.geometry().adjusted(-6, -4, 6, 4))
            else:
                self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hovered:
            self._hovered = False
            if self._parent_painted and self.parentWidget() is not None:
                self.parentWidget().update(self.geometry().adjusted(-6, -4, 6, 4))
            else:
                self.update()
        super().leaveEvent(event)

    def paint_decorations(self, painter: QPainter, origin: QPointF) -> None:
        rect = QRectF(origin.x(), origin.y(), float(self.width()), float(self.height()))
        bg = self._hover_bg if (self._hovered and self.isEnabled()) else self._bg_color
        if bg.alpha() > 0:
            bg_path = QPainterPath()
            bg_path.addRoundedRect(rect.adjusted(-1.0, 0.5, 1.0, -0.5), 5.0, 5.0)
            painter.fillPath(bg_path, bg)

        if self._underline_color.alpha() > 0:
            pen = QPen(
                self._underline_color,
                self._underline_width,
                Qt.PenStyle.DotLine if self._underline_dotted else Qt.PenStyle.SolidLine,
            )
            painter.setPen(pen)
            y_line = rect.bottom() - 1.5
            painter.drawLine(QPointF(rect.left() + 1.5, y_line), QPointF(rect.right() - 1.5, y_line))

    def paint_outline_pass(self, painter: QPainter, origin: QPointF) -> None:
        if not self._raw_text.strip():
            return
        dx, dy = self.baseline_offset()
        _paint_native_outlined_text(
            painter,
            origin.x() + dx,
            origin.y() + dy,
            self._raw_text,
            self._font,
            fill_color=self._fill_color,
            stroke_enabled=self._stroke_enabled,
            stroke_width=self._stroke_width,
            stroke_color=self._stroke_color,
            shadow_enabled=self._shadow_enabled,
            draw_shadow_and_stroke=True,
            draw_fill=False,
        )

    def paint_fill_pass(self, painter: QPainter, origin: QPointF) -> None:
        if not self._raw_text.strip():
            return
        dx, dy = self.baseline_offset()
        fill = self._hover_fill if (self._hovered and self.isEnabled()) else self._fill_color
        _paint_native_outlined_text(
            painter,
            origin.x() + dx,
            origin.y() + dy,
            self._raw_text,
            self._font,
            fill_color=fill,
            stroke_enabled=self._stroke_enabled,
            stroke_width=self._stroke_width,
            stroke_color=self._stroke_color,
            shadow_enabled=self._shadow_enabled,
            draw_shadow_and_stroke=False,
            draw_fill=True,
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        # 当由 InteractiveSentenceWidget 父层统一两阶段绘制时，不在子按钮重复绘制
        if self._parent_painted:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        origin = QPointF(0.0, 0.0)
        self.paint_decorations(painter, origin)
        self.paint_outline_pass(painter, origin)
        self.paint_fill_pass(painter, origin)
        painter.end()


class FlowLayout(QLayout):
    """Qt 标准自动换行流式布局，让日文台词自然横排换行且每个词都能独立点击，并支援逐行左对齐／居中对齐。"""

    def __init__(self, parent: QWidget | None = None, margin: int = 2, h_spacing: int = 1, v_spacing: int = 4) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self._horizontal_alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft
        self.setContentsMargins(margin, margin, margin, margin)

    def set_horizontal_alignment(self, alignment: Qt.AlignmentFlag) -> None:
        if self._horizontal_alignment != alignment:
            self._horizontal_alignment = alignment
            self.invalidate()
            self.activate()

    def horizontal_alignment(self) -> Qt.AlignmentFlag:
        return self._horizontal_alignment

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def single_line_width(self) -> int:
        """计算全部词元排在同一行所需的自然宽度（含左右内距与词间距）。"""
        m = self.contentsMargins()
        total = 0
        for idx, item in enumerate(self._items):
            if idx > 0:
                total += self._h_spacing
            total += item.sizeHint().width()
        return total + m.left() + m.right()

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        lines: list[tuple[list[tuple[QLayoutItem, QSize]], int, int]] = []
        current_line: list[tuple[QLayoutItem, QSize]] = []
        line_width = 0
        line_height = 0

        for item in self._items:
            hint = item.sizeHint()
            candidate_w = hint.width() if not current_line else line_width + self._h_spacing + hint.width()
            if current_line and candidate_w > effective.width():
                lines.append((current_line, line_width, line_height))
                current_line = [(item, hint)]
                line_width = hint.width()
                line_height = hint.height()
            else:
                current_line.append((item, hint))
                line_width = candidate_w
                line_height = max(line_height, hint.height())

        if current_line:
            lines.append((current_line, line_width, line_height))

        y = effective.y()
        center = bool(self._horizontal_alignment & Qt.AlignmentFlag.AlignHCenter)
        for idx, (line_items, lw, lh) in enumerate(lines):
            if idx > 0:
                y += self._v_spacing
            if not test_only:
                x = effective.x() + max(0, (effective.width() - lw) // 2) if center else effective.x()
                for item, hint in line_items:
                    item.setGeometry(QRect(QPoint(x, y), hint))
                    x += hint.width() + self._h_spacing
            y += lh

        return y - rect.y() + m.bottom()


class InteractiveSentenceWidget(QWidget):
    """将 TokenizedSentence 渲染为自然紧凑、支援【鼠标悬停即查（Yomitan 风格）＋点击选词】的日语台词区。"""

    token_clicked = Signal(object, QPoint)   # (Token, global_top_left_point)
    token_hovered = Signal(object, QPoint)   # (Token, global_top_left_point)
    token_hover_left = Signal()

    def __init__(self, font_size: int = 22, theme_name: str = "sakura", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._font_size = font_size
        self._show_furigana = False
        self._theme_name = theme_name
        self._cinema_shadow = False
        self._font_family = "Noto Sans CJK JP"
        self._font_weight = 500
        self._text_color = ""        # 空字串＝跟随主题；设值时套用护眼柔白或自订色
        self._stroke_enabled = False
        self._stroke_width = 2.2
        self._shadow_enabled = False
        self._text_align = "left"
        self._hover_enabled = False
        self._selected_index: int = -1
        self._buttons: list[tuple[QPushButton, Token]] = []
        self._btn_to_token: dict[QPushButton, Token] = {}
        self._sentence: TokenizedSentence | None = None
        self._pending_hover: tuple[Token, QPushButton] | None = None
        self._outline_cache_pixmap: QPixmap | None = None
        self._outline_cache_key: tuple | None = None
        self._outline_cache_builds: int = 0

        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(140)
        self._hover_timer.timeout.connect(self._fire_hover)

        self._flow = FlowLayout(self, margin=4, h_spacing=1, v_spacing=5)
        self.setLayout(self._flow)
        self.setStyleSheet("background: transparent;")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding)

    @property
    def text_align(self) -> str:
        return self._text_align

    def set_text_align(self, align: str) -> None:
        normalized = "center" if align == "center" else "left"
        self._text_align = normalized
        self._invalidate_outline_cache()
        self._flow.set_horizontal_alignment(
            Qt.AlignmentFlag.AlignHCenter if normalized == "center" else Qt.AlignmentFlag.AlignLeft
        )
        self.updateGeometry()
        self.update()

    def _invalidate_outline_cache(self) -> None:
        self._outline_cache_pixmap = None
        self._outline_cache_key = None

    def set_hover_lookup_enabled(self, enabled: bool) -> None:
        self._hover_enabled = enabled
        if not enabled:
            self._hover_timer.stop()

    def natural_single_line_width(self) -> int:
        """返回目前句子的单行自然宽度（已先套用样式表字体大小）。"""
        for btn, _tok in self._buttons:
            btn.ensurePolished()
        return self._flow.single_line_width()

    def content_height_for_width(self, width: int) -> int:
        """返回在指定宽度下自动换行所需的实际内容高度。"""
        for btn, _tok in self._buttons:
            btn.ensurePolished()
        return self._flow.heightForWidth(max(40, int(width)))

    def set_display_options(
        self,
        font_size: int,
        show_furigana: bool,
        theme_name: str | None = None,
        cinema_shadow: bool | None = None,
        *,
        font_family: str | None = None,
        font_weight: int | None = None,
        text_color: str | None = None,
        stroke_enabled: bool | None = None,
        stroke_width: float | None = None,
        shadow_enabled: bool | None = None,
    ) -> None:
        self._font_size = font_size
        self._show_furigana = show_furigana
        if theme_name:
            self._theme_name = theme_name
        if cinema_shadow is not None:
            self._cinema_shadow = bool(cinema_shadow)
        if font_family is not None:
            self._font_family = font_family.strip() or "Noto Sans CJK JP"
        if font_weight is not None:
            self._font_weight = 500 if int(font_weight) >= 450 else 400
        if text_color is not None:
            self._text_color = _normalize_hex_color(text_color) if text_color.strip() else ""
        if stroke_enabled is not None:
            self._stroke_enabled = bool(stroke_enabled)
        if stroke_width is not None:
            self._stroke_width = max(0.0, min(4.5, float(stroke_width)))
        if shadow_enabled is not None:
            self._shadow_enabled = bool(shadow_enabled)
        if self._sentence is not None:
            self.set_sentence(self._sentence)

    def _use_outlined_renderer(self) -> bool:
        return bool(self._cinema_shadow or self._stroke_enabled or self._shadow_enabled or self._text_color)

    def set_theme_name(self, theme_name: str) -> None:
        self._theme_name = theme_name
        self._invalidate_outline_cache()
        for i, (b, t) in enumerate(self._buttons):
            self._apply_button_visuals(b, t, selected=(i == self._selected_index))

    def clear_tokens(self) -> None:
        self._hover_timer.stop()
        self._pending_hover = None
        self._invalidate_outline_cache()
        while self._flow.count():
            item = self._flow.takeAt(0)
            if item and item.widget():
                w = item.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._buttons.clear()
        self._btn_to_token.clear()
        self._selected_index = -1

    def set_sentence(self, tokenized: TokenizedSentence) -> None:
        self.clear_tokens()
        self._sentence = tokenized
        use_outlined = self._use_outlined_renderer()
        # 电影字幕模式使用零词距＋外围描边留白，使相邻词元呈现自然连贯的日文字幕排版
        if use_outlined:
            sw_margin = math.ceil(self._stroke_width) + 3 if self._stroke_enabled else 4
            self._flow._h_spacing = 0
            self._flow._v_spacing = 2
            self._flow.setContentsMargins(sw_margin, 3, sw_margin, 4)
        else:
            self._flow._h_spacing = 0 if tokenized.language == "en" else 1
            self._flow._v_spacing = 5
            self._flow.setContentsMargins(4, 4, 4, 4)

        for idx, tok in enumerate(tokenized.tokens):
            label_text = tok.surface
            if (
                tok.language != "en"
                and self._show_furigana
                and tok.reading
                and tok.reading != tok.surface
                and contains_kanji(tok.surface)
            ):
                label_text = build_conjugated_inline_furigana(tok.surface, tok.lemma, tok.reading)

            if use_outlined:
                btn: QPushButton = _OutlinedTokenButton(label_text)
            else:
                btn = QPushButton(label_text.replace("&", "&&"))
                btn.setFlat(True)
            btn.setCursor(
                Qt.CursorShape.ArrowCursor
                if tok.is_punctuation
                else Qt.CursorShape.PointingHandCursor
            )
            btn.setEnabled(not tok.is_punctuation)
            self._apply_button_visuals(btn, tok, selected=False)
            if not tok.is_punctuation:
                btn.clicked.connect(lambda _checked=False, i=idx, t=tok, b=btn: self._on_click(i, t, b))
                btn.installEventFilter(self)
                self._btn_to_token[btn] = tok
            self._flow.addWidget(btn)
            btn.show()  # 让卷动区立即取得新词元的尺寸。
            self._buttons.append((btn, tok))

        self.updateGeometry()
        self.update()

    def update_known_word(self, lemma: str, is_known: bool = True) -> bool:
        """O(1) 原地刷新单个词的熟词/生词样式，不销毁按钮、不触发布局重排、不打断悬停浮窗。"""
        if not lemma or self._sentence is None or not self._buttons:
            return False
        lemma_low = lemma.lower()

        def _matches(tok: Token) -> bool:
            if tok.language == "en":
                return tok.lemma.lower() == lemma_low or tok.surface.lower() == lemma_low
            return tok.lemma == lemma or tok.surface == lemma

        changed = False
        for _btn, tok in self._buttons:
            if _matches(tok):
                if tok.is_known != is_known:
                    tok.is_known = is_known
                    changed = True
        if not changed:
            return False

        # 重新同步本句的 1T（i+1）高亮标记，完全无需重跑分词与词典查询
        unknown_content = [
            tok for _btn, tok in self._buttons
            if tok.is_content_word and not tok.is_known
        ]
        unknown_lemmas = {
            tok.lemma.lower() if tok.language == "en" else tok.lemma
            for tok in unknown_content
        }
        is_1t = len(unknown_lemmas) == 1
        self._sentence.unknown_count = len(unknown_lemmas)
        self._sentence.is_1t_sentence = is_1t
        for idx, (btn, tok) in enumerate(self._buttons):
            want_1t = is_1t and tok.is_content_word and not tok.is_known
            if tok.is_1t_candidate != want_1t or _matches(tok):
                tok.is_1t_candidate = want_1t
                self._apply_button_visuals(btn, tok, selected=(idx == self._selected_index))

        self._outline_cache_pixmap = None
        self.update()
        return True

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        outlined = [b for b, _t in self._buttons if isinstance(b, _OutlinedTokenButton) and b._parent_painted and b.isVisible()]
        if not outlined:
            return
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return

        dpr = max(1.0, float(self.devicePixelRatioF()))
        cache_key = (
            w,
            h,
            round(dpr, 2),
            id(self._sentence),
            self._font_family,
            self._font_size,
            self._font_weight,
            self._stroke_enabled,
            round(self._stroke_width, 2),
            self._shadow_enabled,
            self._cinema_shadow,
            self._theme_name,
            self._show_furigana,
            tuple((b.x(), b.y(), b.width(), b.height(), b._font.weight()) for b in outlined),
        )
        if self._outline_cache_pixmap is None or self._outline_cache_key != cache_key:
            pix = QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
            pix.setDevicePixelRatio(dpr)
            pix.fill(Qt.GlobalColor.transparent)
            cache_painter = QPainter(pix)
            cache_painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            cache_painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            for b in outlined:
                b.paint_outline_pass(cache_painter, QPointF(float(b.x()), float(b.y())))
            cache_painter.end()
            self._outline_cache_pixmap = pix
            self._outline_cache_key = cache_key
            self._outline_cache_builds += 1

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        # Pass 0: 悬停／选取／1T 底色与柔和底线
        for b in outlined:
            b.paint_decorations(painter, QPointF(float(b.x()), float(b.y())))
        # Pass 1: 直接 Blit 快取的高解析度柔和阴影与黑描边图层（悬停与重绘零重复运算！）
        painter.drawPixmap(0, 0, self._outline_cache_pixmap)
        # Pass 2: 全部词元的原生 FreeType 锐利主色前景文字（精准反应悬停／选取变色）
        for b in outlined:
            b.paint_fill_pass(painter, QPointF(float(b.x()), float(b.y())))
        painter.end()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if self._hover_enabled and isinstance(watched, QPushButton) and watched in self._btn_to_token:
            if event.type() == QEvent.Type.Enter:
                self._pending_hover = (self._btn_to_token[watched], watched)
                self._hover_timer.start()
            elif event.type() == QEvent.Type.Leave:
                self._hover_timer.stop()
                self.token_hover_left.emit()
        return super().eventFilter(watched, event)

    def _fire_hover(self) -> None:
        if not self._hover_enabled or not self._pending_hover:
            return
        tok, btn = self._pending_hover
        if btn in self._btn_to_token:
            anchor = btn.mapToGlobal(QPoint(0, 0))
            self.token_hovered.emit(tok, anchor)

    def _on_click(self, idx: int, token: Token, btn: QPushButton) -> None:
        self._hover_timer.stop()
        self._selected_index = idx
        for i, (b, t) in enumerate(self._buttons):
            self._apply_button_visuals(b, t, selected=(i == idx))
        anchor = btn.mapToGlobal(QPoint(0, 0))
        self.token_clicked.emit(token, anchor)

    def _apply_button_visuals(self, btn: QPushButton, tok: Token, *, selected: bool) -> None:
        if isinstance(btn, _OutlinedTokenButton):
            self._configure_outlined_button(btn, tok, selected=selected)
        else:
            btn.setStyleSheet(self._token_style(tok, selected=selected))

    def _configure_outlined_button(self, btn: _OutlinedTokenButton, tok: Token, *, selected: bool) -> None:
        p = get_palette(self._theme_name)
        is_dark_subtitle = self._cinema_shadow or self._theme_name == "starlight"
        base_hex = self._text_color or ("#EAE5DA" if is_dark_subtitle else p.text_primary)
        base_col = QColor(base_hex)
        if not base_col.isValid():
            base_col = QColor("#EAE5DA")

        font = QFont(self._font_family)
        font.setPixelSize(self._font_size)
        want_medium = self._font_weight >= 450 or selected or tok.is_1t_candidate
        font.setWeight(QFont.Weight.Medium if want_medium else QFont.Weight.Normal)

        bg = QColor(0, 0, 0, 0)
        hover_bg = QColor(244, 114, 182, 68) if is_dark_subtitle else QColor(236, 72, 153, 28)
        underline = QColor(0, 0, 0, 0)
        underline_dotted = False
        underline_width = 1.6
        fill = QColor(base_col)
        hover_fill = QColor(base_col).lighter(106) if is_dark_subtitle else QColor(p.text_primary)

        if tok.is_punctuation:
            fill = QColor(base_col)
            fill.setAlpha(224 if is_dark_subtitle else 195)
            hover_bg = QColor(0, 0, 0, 0)
        elif selected:
            bg = QColor(244, 114, 182, 62) if is_dark_subtitle else QColor(236, 72, 153, 42)
            underline = QColor(p.accent_pink)
            underline_width = 1.8
            fill = QColor("#FBCFE8") if is_dark_subtitle else QColor(p.token_selected_fg)
            hover_fill = fill
        elif tok.is_1t_candidate:
            bg = QColor(250, 204, 21, 46) if is_dark_subtitle else QColor(245, 158, 11, 36)
            underline = QColor("#F3DF8B" if is_dark_subtitle else p.token_1t_line)
            underline_width = 1.8
            fill = QColor("#F6E7A8" if is_dark_subtitle else p.token_1t_fg)
            hover_fill = QColor("#FDF4C4") if is_dark_subtitle else fill
        elif tok.is_function_word:
            fill = QColor(base_col)
            fill.setAlpha(232 if is_dark_subtitle else 185)
        elif not tok.is_known and tok.has_dict_entry:
            # 细致低调的生词提示线，看片不抢戏
            underline = QColor(244, 114, 182, 125) if is_dark_subtitle else QColor(p.border_accent)
            underline_dotted = True
            underline_width = 1.2
        elif tok.is_known:
            fill = QColor(base_col)
            fill.setAlpha(240 if is_dark_subtitle else 210)

        stroke_on = self._stroke_enabled and is_dark_subtitle
        shadow_on = (self._shadow_enabled or self._cinema_shadow) and is_dark_subtitle
        btn.configure_visuals(
            font=font,
            fill_color=fill,
            hover_fill=hover_fill,
            bg_color=bg,
            hover_bg=hover_bg,
            underline_color=underline,
            underline_dotted=underline_dotted,
            underline_width=underline_width,
            stroke_enabled=stroke_on,
            stroke_width=self._stroke_width,
            stroke_color=QColor("#0B0D14"),
            shadow_enabled=shadow_on,
            is_punctuation=tok.is_punctuation,
            parent_painted=True,
        )

    def _token_style(self, tok: Token, selected: bool) -> str:
        fs = self._font_size
        p = get_palette(self._theme_name)
        fam_css = f'font-family: "{self._font_family}", "Noto Sans CJK JP", sans-serif;'
        soft_fg = self._text_color or ("#EAE5DA" if self._cinema_shadow else p.text_primary)

        if tok.is_punctuation:
            if not tok.surface.strip():
                min_sp = max(4, round(fs * 0.24))
                return (
                    f"QPushButton {{ background: transparent; border: none; {fam_css} "
                    f"font-size: {fs}px; min-width: {min_sp}px; padding: 0px; }}"
                )
            punct_color = soft_fg if self._cinema_shadow else p.text_muted
            return (
                f"QPushButton {{ background: transparent; border: none; {fam_css} "
                f"color: {punct_color}; font-size: {fs}px; padding: 1px 0px; }}"
            )

        bg = "transparent"
        border_bottom = "2px solid transparent"
        color = soft_fg
        weight = str(self._font_weight) if self._cinema_shadow else "400"

        if selected:
            bg = p.token_selected_bg
            border_bottom = f"2px solid {p.accent_pink}"
            color = p.token_selected_fg
            weight = "500"
        elif tok.is_1t_candidate:
            bg = "rgba(250, 204, 21, 0.22)" if self._cinema_shadow else p.token_1t_bg
            border_bottom = f"2px solid {'#f3df8b' if self._cinema_shadow else p.token_1t_line}"
            color = "#f6e7a8" if self._cinema_shadow else p.token_1t_fg
            weight = "500"
        elif tok.is_function_word:
            color = soft_fg if self._cinema_shadow else p.text_muted
        elif not tok.is_known and tok.has_dict_entry:
            border_bottom = f"2px dotted {'rgba(244, 114, 182, 0.85)' if self._cinema_shadow else p.border_accent}"
            color = soft_fg
        elif tok.is_known:
            color = soft_fg if self._cinema_shadow else p.text_secondary

        hover_bg = "rgba(244, 114, 182, 0.30)" if self._cinema_shadow else p.token_hover_bg
        hover_fg = soft_fg if (self._cinema_shadow or self._theme_name == "starlight") else p.text_primary
        pad_x = "1px" if tok.language == "en" else "3px"
        return (
            f"QPushButton {{ background: {bg}; border: none; border-bottom: {border_bottom}; "
            f"border-radius: 6px; color: {color}; {fam_css} font-size: {fs}px; font-weight: {weight}; "
            f"padding: 1px {pad_x}; }}"
            f"QPushButton:hover {{ background: {hover_bg}; color: {hover_fg}; }}"
        )
