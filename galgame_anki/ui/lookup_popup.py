"""轻量查词详情面板（自适应长方形格子自动排版、外来语原词、结构化语法逻辑与精简关联词）与悬停浮动查词卡。"""

from __future__ import annotations

import ctypes
import html
import re
from functools import lru_cache

from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QRegion
from typing import Callable

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.core.study_map import CONCEPTS, focus_for
from galgame_anki.core.study_steps import build_amber_token_intuition
from galgame_anki.core.verb_lesson import FORMS, VerbLesson, lesson_for_token
from galgame_anki.core.context_meaning import (
    analyze_lookup_context,
    context_gloss_is_chinese,
    explain_lookup_in_sentence,
)
from galgame_anki.core.dictionary import (
    DictEntry,
    LookupMatch,
    SenseItem,
    _senses_semantically_overlap,
    extract_concise_senses,
    extract_loanword_origins,
    is_katakana_loanword,
)
from galgame_anki.core.english_bridge import (
    EnglishBridgeInfo,
    JaBridgeItem,
    explain_en_pos_friendly,
)
from galgame_anki.core.web_lookup import WEB_LOOKUP_SITES, build_web_lookup_url
from galgame_anki.core.grammar_engine import (
    ClauseChunk,
    GrammarHit,
    ParticleInfo,
    SentenceGrammarAnalysis,
    SyntaxRelation,
    explain_pos_friendly,
)
from galgame_anki.core.tokenizer import Token
from galgame_anki.core.word_usage import word_usage_html
from galgame_anki.core.word_associations import RelatedWordNode, WordAssociationTree
from galgame_anki.ui.pitch_widget import PitchGraphWidget
from galgame_anki.ui.sentence_widget import FlowLayout
from galgame_anki.ui.word_memory_graph import (
    WordMemoryGraphWidget,
    build_english_memory_graph,
    build_japanese_memory_graph,
)
from galgame_anki.ui.web_dictionary import show_web_dictionary
from galgame_anki.ui.theme import ThemePalette, get_palette, soften_rich_html


def _frequency_hint(freq: int | None) -> str:
    if freq is None:
        return ""
    if freq <= 5000:
        return f"#{freq} 高频"
    if freq <= 15000:
        return f"#{freq} 常用"
    return f"#{freq}"


def _format_particle_card_html(particle: ParticleInfo, theme_name: str) -> str:
    p = get_palette(theme_name)
    return (
        f'<div style="margin-bottom:8px; padding:8px 11px; background:{p.pill_ok_bg}; '
        f'border-left:3px solid {p.accent_pink}; border-radius:8px; color:{p.text_primary};">'
        f'<div style="font-size:12px; font-weight:500; color:{p.accent_pink}; margin-bottom:2px;">'
        f"助词 [{html.escape(particle.level)}] · {html.escape(particle.role)}</div>"
        f'<div style="font-size:12px; color:{p.text_muted}; margin-bottom:3px;">接续：{html.escape(particle.formula)}</div>'
        f'<div style="font-size:14px; line-height:1.55;">{html.escape(particle.meaning)}</div>'
        f"</div>"
    )


def _format_entries_html(
    entries: list[DictEntry],
    empty_hint: str,
    theme_name: str,
    particle: ParticleInfo | None = None,
    context_meaning: str = "",
    term: str = "",
) -> str:
    """产生去重后的精简释义 HTML（保留给纯 HTML 消费者与外来语原词输出）。"""
    p = get_palette(theme_name)
    blocks: list[str] = []
    if particle is not None:
        blocks.append(_format_particle_card_html(particle, theme_name))

    if not entries:
        if not blocks:
            return f'<p style="color:{p.text_muted}; margin:4px 0;">{html.escape(empty_hint)}</p>'
        return "".join(blocks)

    origins = extract_loanword_origins(entries, term, max_items=3) if term else []
    if origins:
        origin_str = " · ".join(html.escape(o) for o in origins)
        blocks.append(
            f'<div style="margin-bottom:6px; padding:5px 10px; background:{p.pill_info_bg}; '
            f'border:1px solid {p.accent_lilac}; border-radius:7px; color:{p.pill_info_fg}; font-size:12.5px;">'
            f'<span style="font-weight:500;">EN</span> · {origin_str}</div>'
        )

    focused = extract_concise_senses(entries, max_senses=5)
    primary = ""
    is_contextual_override = False
    if particle is None:
        if context_meaning:
            primary = context_meaning
            is_contextual_override = not focused or (
                context_meaning != focused[0] and not _senses_semantically_overlap(context_meaning, focused[0])
            )
        elif focused:
            primary = focused[0]

    other_senses = [
        s
        for s in focused
        if s and (not primary or (s != primary and not _senses_semantically_overlap(s, primary)))
    ]

    if primary:
        eyebrow = (
            f'<div style="font-size:11px; font-weight:500; color:{p.accent_pink}; margin-bottom:2px;">本句义</div>'
            if is_contextual_override
            else ""
        )
        blocks.append(
            f'<div style="margin-bottom:8px; padding:9px 12px; background:{p.pill_ok_bg}; '
            f'border-left:3px solid {p.accent_pink}; border-radius:8px; color:{p.text_primary};">'
            f"{eyebrow}"
            f'<div style="font-size:15px; font-weight:500; line-height:1.55;">{html.escape(primary)}</div>'
            f"</div>"
        )

    if other_senses:
        start_idx = 2 if primary else 1
        bullet_items = "".join(
            f'<div style="margin:2px 0; line-height:1.55;">'
            f'<span style="color:{p.text_muted}; font-weight:500;">{idx}.</span> {html.escape(s)}</div>'
            for idx, s in enumerate(other_senses, start=start_idx)
        )
        blocks.append(
            f'<div style="margin-bottom:8px; padding:8px 11px; background:{p.bg_input}; '
            f'border:1px solid {p.border}; border-radius:8px; font-size:13.5px; color:{p.text_primary};">'
            f"{bullet_items}</div>"
        )

    return "".join(blocks)


class _AdaptiveFlowLayout(FlowLayout):
    """自适应长方形格子流式排版：短格子依字长并排换行，长格子自动贴合容器宽度折行不溢出。"""

    def __init__(self, parent: QWidget | None = None, margin: int = 0, h_spacing: int = 7, v_spacing: int = 7) -> None:
        super().__init__(parent, margin=margin, h_spacing=h_spacing, v_spacing=v_spacing)

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        max_w = max(80, effective.width())
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            hint = item.sizeHint()
            item_w = min(hint.width(), max_w)
            if hint.width() > max_w and item.hasHeightForWidth():
                item_h = item.heightForWidth(item_w)
            else:
                item_h = hint.height()

            if x > effective.x() and x + item_w > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y += line_height + self._v_spacing
                line_height = 0

            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), QSize(item_w, item_h)))

            x += item_w + self._h_spacing
            line_height = max(line_height, item_h)

        return y + line_height - rect.y() + m.bottom()


class _FlowRowWidget(QWidget):
    """承载自适应长方形格子的流式列元件，精准回报 heightForWidth 让卷动区高度完全贴合。"""

    def __init__(self, h_spacing: int = 7, v_spacing: int = 7, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._flow = _AdaptiveFlowLayout(self, margin=0, h_spacing=h_spacing, v_spacing=v_spacing)
        self.setLayout(self._flow)
        self.setStyleSheet("background: transparent;")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def add_tile(self, widget: QWidget) -> None:
        self._flow.addWidget(widget)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._flow.heightForWidth(max(120, width))

    def sizeHint(self) -> QSize:  # noqa: N802
        w = self.width() if self.width() > 80 else 420
        return QSize(w, self.heightForWidth(w))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, max(24, self._flow.minimumSize().height()))


class _TileScrollView(QScrollArea):
    """清爽垂直卷动长方形格子容器，用于双语、单语、句型拆解与关联词四个分页。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.viewport().setStyleSheet("background: transparent; border: none;")
        self.setMinimumHeight(120)

        self._content = QWidget()
        self._content.setStyleSheet("background: transparent; border: none;")
        self._vbox = QVBoxLayout(self._content)
        self._vbox.setContentsMargins(8, 6, 8, 8)
        self._vbox.setSpacing(6)
        self._vbox.addStretch(1)
        self.setWidget(self._content)
        self._plain_parts: list[str] = []

    def clear(self) -> None:
        self._plain_parts.clear()
        while self._vbox.count():
            item = self._vbox.takeAt(0)
            if item is None:
                continue
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._vbox.addStretch(1)

    def _insert_widget(self, widget: QWidget) -> None:
        idx = max(0, self._vbox.count() - 1)
        self._vbox.insertWidget(idx, widget)

    def add_section_header(self, title: str, p: ThemePalette, subtitle: str = "") -> None:
        row = QWidget()
        row.setStyleSheet("background: transparent;")
        hl = QHBoxLayout(row)
        hl.setContentsMargins(2, 2, 2, 0)
        hl.setSpacing(6)
        lbl = QLabel(title)
        lbl.setStyleSheet(
            f"font-size: 11.5px; font-weight: 500; color: {p.accent_pink}; background: transparent;"
        )
        hl.addWidget(lbl)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setStyleSheet(f"font-size: 11px; color: {p.text_muted}; background: transparent;")
            hl.addWidget(sub)
        hl.addStretch()
        self._insert_widget(row)
        self._plain_parts.append(f"{title} {subtitle}".strip())

    def add_flow_tiles(self, widgets: list[QWidget], plain_texts: list[str] | None = None, h_spacing: int = 7, v_spacing: int = 7) -> None:
        if not widgets:
            return
        flow = _FlowRowWidget(h_spacing=h_spacing, v_spacing=v_spacing)
        for w in widgets:
            flow.add_tile(w)
        self._insert_widget(flow)
        if plain_texts:
            self._plain_parts.extend(plain_texts)

    def add_block(self, widget: QWidget, plain_text: str = "") -> None:
        self._insert_widget(widget)
        if plain_text:
            self._plain_parts.append(plain_text)

    def add_muted_hint(self, text: str, p: ThemePalette) -> None:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"font-size: 13px; color: {p.text_muted}; background: transparent; padding: 4px 2px;")
        self._insert_widget(lbl)
        self._plain_parts.append(text)

    def toPlainText(self) -> str:  # noqa: N802
        return "\n".join(t for t in self._plain_parts if t)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._content.updateGeometry()


def _make_origin_tile(origin: str, p: ThemePalette) -> QFrame:
    """片假名外来语的英文／原语长方形格子。"""
    is_other_lang = "(" in origin and origin.endswith(")")
    badge_txt = "原语" if is_other_lang else "EN"
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.pill_info_bg}; border: 1px solid {p.accent_lilac}; border-radius: 7px; }}"
    )
    hl = QHBoxLayout(box)
    hl.setContentsMargins(9, 5, 10, 5)
    hl.setSpacing(6)

    tag = QLabel(badge_txt)
    tag.setStyleSheet(
        f"font-size: 10.5px; font-weight: 500; color: {p.accent_lilac}; "
        f"background: transparent; border: none;"
    )
    hl.addWidget(tag)

    val = QLabel(origin)
    val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    val.setStyleSheet(
        f"font-size: 13.5px; font-weight: 500; color: {p.text_primary}; "
        f"background: transparent; border: none;"
    )
    hl.addWidget(val)
    return box


def _make_primary_sense_tile(text: str, p: ThemePalette, eyebrow: str = "") -> QFrame:
    """核心首选释义长方形主卡（左亮条强调，自动依字数撑开或换行）。"""
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.pill_ok_bg}; border: 1px solid {p.border}; "
        f"border-left: 3px solid {p.accent_pink}; border-radius: 7px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(11, 7, 11, 7)
    vl.setSpacing(2)

    if eyebrow:
        eb = QLabel(eyebrow)
        eb.setStyleSheet(
            f"font-size: 10.5px; font-weight: 500; color: {p.accent_pink}; "
            f"background: transparent; border: none;"
        )
        vl.addWidget(eb)

    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl.setStyleSheet(
        f"font-size: 14.5px; font-weight: 500; color: {p.text_primary}; "
        f"background: transparent; border: none;"
    )
    vl.addWidget(lbl)
    return box


def _make_sense_tile(text: str, p: ThemePalette) -> QFrame:
    """自适应文字长度的长方形释义格子。"""
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.bg_input}; border: 1px solid {p.border}; border-radius: 7px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(10, 6, 10, 6)
    vl.setSpacing(0)

    lbl = QLabel(text)
    lbl.setWordWrap(len(text) > 22)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl.setStyleSheet(
        f"font-size: 13px; color: {p.text_primary}; background: transparent; border: none;"
    )
    vl.addWidget(lbl)
    return box


def _make_ja_bridge_tile(
    item: JaBridgeItem,
    p: ThemePalette,
    on_click: Callable[[str], None] | None = None,
) -> QFrame:
    """英日联动可点击日语卡片：显示对应日语词、假名、音调核、熟词✓与点击查阅按钮。"""
    border_col = p.accent_mint if item.is_known else p.accent_lilac
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.bg_input}; border: 1px solid {border_col}; border-radius: 8px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(10, 6, 10, 6)
    vl.setSpacing(3)

    top = QHBoxLayout()
    top.setContentsMargins(0, 0, 0, 0)
    top.setSpacing(5)

    if item.is_known:
        chk = QLabel("✓ 已学")
        chk.setStyleSheet(
            f"font-size: 10.5px; font-weight: 500; color: {p.accent_mint}; background: transparent; border: none;"
        )
        top.addWidget(chk)

    if item.is_katakana:
        kt = QLabel("片假名")
        kt.setStyleSheet(
            f"font-size: 10px; font-weight: 500; color: {p.accent_lilac}; "
            f"background: {p.pill_info_bg}; border: none; border-radius: 4px; padding: 1px 5px;"
        )
        top.addWidget(kt)

    term_lbl = QLabel(item.term)
    term_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    term_lbl.setStyleSheet(
        f"font-size: 14px; font-weight: 500; color: {p.text_primary}; background: transparent; border: none;"
    )
    top.addWidget(term_lbl)

    if item.reading and item.reading != item.term:
        rd_lbl = QLabel(item.reading)
        rd_lbl.setStyleSheet(
            f"font-size: 11.5px; color: {p.text_muted}; background: transparent; border: none;"
        )
        top.addWidget(rd_lbl)

    if item.pitch:
        pt_lbl = QLabel(f"[{item.pitch}]")
        pt_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 500; color: {p.accent_lilac}; background: transparent; border: none;"
        )
        top.addWidget(pt_lbl)

    top.addStretch()

    if on_click is not None:
        jump_btn = QPushButton("查日语 →")
        jump_btn.setFixedHeight(21)
        jump_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        jump_btn.setStyleSheet(
            f"QPushButton {{ font-size: 11px; font-weight: 500; padding: 1px 8px; border-radius: 6px; "
            f"background: {p.pill_info_bg}; color: {p.pill_info_fg}; border: 1px solid {p.border}; }}"
            f"QPushButton:hover {{ border-color: {p.accent_pink}; color: {p.accent_pink}; }}"
        )
        jump_btn.clicked.connect(lambda _c=False, t=item.term: on_click(t))
        top.addWidget(jump_btn)

    vl.addLayout(top)

    detail_parts = [x for x in (item.zh_gloss, item.note) if x]
    if detail_parts:
        mg = QLabel(" · ".join(detail_parts))
        mg.setWordWrap(True)
        mg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        mg.setStyleSheet(
            f"font-size: 12px; color: {p.text_secondary}; background: transparent; border: none;"
        )
        vl.addWidget(mg)
    return box


def _make_katakana_trap_card(note: str, katakana: str, p: ThemePalette) -> QFrame:
    """片假名 / 和制英语语义差异提醒卡片（护眼柔暖警示色）。"""
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.pill_warn_bg}; border: 1px solid {p.border}; "
        f"border-left: 3px solid {p.accent_gold}; border-radius: 7px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(10, 7, 10, 7)
    vl.setSpacing(2)
    title = f"⚠️ 日语片假名 / 和制英语辨析（{katakana}）" if katakana else "⚠️ 日语片假名 / 和制英语辨析"
    head = QLabel(title)
    head.setStyleSheet(
        f"font-size: 11.5px; font-weight: 500; color: {p.accent_gold}; background: transparent; border: none;"
    )
    vl.addWidget(head)
    clean_note = note.lstrip("⚠️⚠ ").strip()
    body = QLabel(clean_note)
    body.setWordWrap(True)
    body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    body.setStyleSheet(
        f"font-size: 12.5px; color: {p.text_primary}; background: transparent; border: none;"
    )
    vl.addWidget(body)
    return box


def _make_particle_card(particle: ParticleInfo, p: ThemePalette) -> QFrame:
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.pill_ok_bg}; border: 1px solid {p.border}; "
        f"border-left: 3px solid {p.accent_pink}; border-radius: 7px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(11, 7, 11, 7)
    vl.setSpacing(3)

    head = QLabel(f"助词 [{particle.level}] · {particle.role}")
    head.setStyleSheet(
        f"font-size: 12px; font-weight: 500; color: {p.accent_pink}; background: transparent; border: none;"
    )
    vl.addWidget(head)

    formula = QLabel(f"接续：{particle.formula}")
    formula.setWordWrap(True)
    formula.setStyleSheet(
        f"font-size: 11.5px; color: {p.text_muted}; background: transparent; border: none;"
    )
    vl.addWidget(formula)

    meaning = QLabel(particle.meaning)
    meaning.setWordWrap(True)
    meaning.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    meaning.setStyleSheet(
        f"font-size: 13.5px; color: {p.text_primary}; background: transparent; border: none;"
    )
    vl.addWidget(meaning)
    return box


def _make_assoc_tile(node: RelatedWordNode, p: ThemePalette) -> QFrame:
    """精简聚焦的关联词长方形卡片：只留词＋核心重点＋熟词锚点（零 #词频／零重复标签）。"""
    border_col = p.accent_mint if node.is_known else p.border
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.bg_input}; border: 1px solid {border_col}; border-radius: 7px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(10, 6, 10, 6)
    vl.setSpacing(2)

    top = QHBoxLayout()
    top.setContentsMargins(0, 0, 0, 0)
    top.setSpacing(5)

    if node.is_known:
        chk = QLabel("✓")
        chk.setStyleSheet(
            f"font-size: 11.5px; font-weight: 500; color: {p.accent_mint}; background: transparent; border: none;"
        )
        top.addWidget(chk)

    term_lbl = QLabel(node.term)
    term_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    term_lbl.setStyleSheet(
        f"font-size: 13.5px; font-weight: 500; color: {p.text_primary}; background: transparent; border: none;"
    )
    top.addWidget(term_lbl)

    if node.reading and node.reading != node.term and node.relation != "homophone":
        rd_lbl = QLabel(node.reading)
        rd_lbl.setStyleSheet(
            f"font-size: 11px; color: {p.text_muted}; background: transparent; border: none;"
        )
        top.addWidget(rd_lbl)

    if node.relation == "homophone" and node.pitch:
        pt_lbl = QLabel(f"[{node.pitch}]")
        pt_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 500; color: {p.accent_lilac}; background: transparent; border: none;"
        )
        top.addWidget(pt_lbl)

    if node.tag:
        tg_lbl = QLabel(node.tag)
        tg_lbl.setStyleSheet(
            f"font-size: 10.5px; font-weight: 500; color: {p.accent_lilac}; background: transparent; border: none;"
        )
        top.addWidget(tg_lbl)

    top.addStretch()
    vl.addLayout(top)

    if node.meaning:
        mg = QLabel(node.meaning)
        mg.setWordWrap(len(node.meaning) > 16)
        mg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        mg.setStyleSheet(
            f"font-size: 12px; color: {p.text_secondary}; background: transparent; border: none;"
        )
        vl.addWidget(mg)

    return box


def _role_accent(role_key: str, p: ThemePalette) -> tuple[str, str]:
    """为不同语法角色分配直觉区隔的框线／标签色（不刺眼、双主题和谐）。"""
    if role_key == "predicate":
        return p.accent_pink, p.pill_info_bg
    if role_key in ("topic", "subject"):
        return p.accent_pink, p.bg_input
    if role_key == "object":
        return p.accent_mint, p.bg_input
    if role_key in ("concession", "condition", "reason"):
        return p.accent_gold, p.pill_warn_bg
    if role_key in ("content_link", "simile", "clause_mod", "modifier", "adverb"):
        return p.accent_lilac, p.bg_input
    if role_key in ("place", "target", "time_place"):
        return p.accent_gold, p.bg_input
    return p.border, p.bg_input


def _make_chunk_tile(chunk: ClauseChunk, p: ThemePalette) -> QFrame:
    """日语文节长方形结构方块：顶部角色标签 ＋ 中间日语块 ＋ 底部中文核心意。"""
    accent, bg = _role_accent(chunk.role_key, p)
    border_w = "1.5px" if chunk.role_key in ("predicate", "topic", "concession", "condition") else "1px"
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {bg}; border: {border_w} solid {accent}; border-radius: 7px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(9, 5, 9, 5)
    vl.setSpacing(1)

    role_lbl = QLabel(chunk.role_label)
    role_lbl.setStyleSheet(
        f"font-size: 10px; font-weight: 500; color: {accent}; background: transparent; border: none;"
    )
    vl.addWidget(role_lbl)

    txt_lbl = QLabel(chunk.text)
    txt_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    txt_lbl.setStyleSheet(
        f"font-size: 13.5px; font-weight: 500; color: {p.text_primary}; background: transparent; border: none;"
    )
    vl.addWidget(txt_lbl)

    if chunk.gloss:
        gl_lbl = QLabel(chunk.gloss)
        gl_lbl.setWordWrap(len(chunk.gloss) > 14)
        gl_lbl.setStyleSheet(
            f"font-size: 11px; color: {p.text_secondary}; background: transparent; border: none;"
        )
        vl.addWidget(gl_lbl)
    return box


def _make_relation_card(rel: SyntaxRelation, p: ThemePalette) -> QFrame:
    """修饰与逻辑关系箭头列：清楚呈现「谁修饰谁／前件如何导向结论」。"""
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.bg_input}; border: 1px solid {p.border}; border-radius: 7px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(10, 6, 10, 6)
    vl.setSpacing(2)

    arrow_html = soften_rich_html(
        f"<b>{html.escape(rel.source)}</b> "
        f'<span style="color:{p.accent_pink}; font-weight:500;">── {html.escape(rel.relation)} ──▶</span> '
        f"<b>{html.escape(rel.target)}</b>"
    )
    lbl = QLabel(arrow_html)
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.RichText)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl.setStyleSheet(f"font-size: 13px; color: {p.text_primary}; background: transparent; border: none;")
    vl.addWidget(lbl)

    if rel.explanation:
        exp = QLabel(rel.explanation)
        exp.setWordWrap(True)
        exp.setStyleSheet(f"font-size: 11.5px; color: {p.text_muted}; background: transparent; border: none;")
        vl.addWidget(exp)
    return box


def _make_pattern_card(
    hit: GrammarHit,
    p: ThemePalette,
    on_click: Callable[[str], None],
) -> QFrame:
    """可点击的命中句型卡片：点击直接跳转至语法技能树对应条目。"""
    box = QFrame()
    box.setStyleSheet(
        f"QFrame {{ background: {p.bg_input}; border: 1px solid {p.border}; "
        f"border-left: 3px solid {p.accent_pink}; border-radius: 7px; }}"
    )
    vl = QVBoxLayout(box)
    vl.setContentsMargins(10, 7, 10, 7)
    vl.setSpacing(3)

    top = QHBoxLayout()
    top.setContentsMargins(0, 0, 0, 0)
    top.setSpacing(6)

    title = QLabel(f"[{hit.level}] {hit.name}")
    title.setStyleSheet(
        f"font-size: 13px; font-weight: 500; color: {p.text_primary}; background: transparent; border: none;"
    )
    top.addWidget(title)

    meta = QLabel(f"{hit.category} · 「{hit.matched_text}」")
    meta.setStyleSheet(f"font-size: 11px; color: {p.text_muted}; background: transparent; border: none;")
    top.addWidget(meta)
    top.addStretch()

    jump_btn = QPushButton("技能树")
    jump_btn.setFixedHeight(22)
    jump_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    jump_btn.setStyleSheet(
        f"QPushButton {{ font-size: 11px; padding: 1px 8px; border-radius: 6px; "
        f"background: {p.pill_info_bg}; color: {p.pill_info_fg}; border: none; }}"
        f"QPushButton:hover {{ background: {p.accent_pink}; color: #ffffff; }}"
    )
    jump_btn.clicked.connect(lambda _c=False, pid=hit.pattern_id: on_click(pid))
    top.addWidget(jump_btn)
    vl.addLayout(top)

    formula = QLabel(f"接续：{hit.formula}")
    formula.setWordWrap(True)
    formula.setStyleSheet(f"font-size: 11.5px; color: {p.text_muted}; background: transparent; border: none;")
    vl.addWidget(formula)

    meaning = QLabel(hit.meaning)
    meaning.setWordWrap(True)
    meaning.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    meaning.setStyleSheet(f"font-size: 12.5px; color: {p.text_primary}; background: transparent; border: none;")
    vl.addWidget(meaning)
    return box


def _lesson_label(lesson: VerbLesson, link_color: str, preview: bool = False) -> str:
    heading = "试换一个词尾" if preview else FORMS[lesson.form][0]
    if lesson.expanded:
        heading = FORMS[lesson.form][2]
    return soften_rich_html(
        f"<b>{heading}</b>" + lesson.diagram("示范接法" if preview else "台词里") + html.escape(lesson.rule) +
        f'　<a href="compare" style="color:{link_color}">比较其他变法</a>'
    )


class StudyLink(QLabel):
    requested = Signal(object, str, str)

    def __init__(self):
        super().__init__()
        self.focus = None
        self.sentence = ""
        self.lemma = ""
        self.setWordWrap(True)
        self.setStyleSheet("background: transparent;")
        self.hide()
        self.linkActivated.connect(self._open)

    def bind(self, token, sentence, tokens, phrase, particle, translation, color):
        self.focus = focus_for(token, tokens=tokens, phrase=phrase, particle=particle, sentence=sentence, translation=translation)
        self.sentence, self.lemma = sentence, token.lemma
        concept = CONCEPTS[self.focus.key]
        collocation = self.focus.vocabulary
        prefix = f"{html.escape(collocation)}　·　" if collocation not in (token.surface, token.lemma) and len(collocation) <= 22 else ""
        self.setText(f'{prefix}<a style="color:{color}" href="map">逐步看懂「{concept.title}」</a>')
        self.setToolTip(self.focus.evidence)
        self.show()

    def _open(self, _url):
        if self.focus is not None:
            self.requested.emit(self.focus, self.sentence, self.lemma)


class LookupDetailPanel(QFrame):
    """嵌入主窗口下方的即时查词面板（自适应格子释义、外来语原词、简中/日日/日英分流、结构化语法逻辑与按需网页查证）。"""

    lesson_requested = Signal(object)
    mine_requested = Signal(object)             # Token (or phrase Token)
    copy_prompt_requested = Signal(object)      # Token | None
    audio_preview_requested = Signal()
    blueprint_requested = Signal(str)           # pattern_id (empty string = open overview/tree)
    web_lookup_requested = Signal(str, str, str)  # (site_id, query, url)
    jump_to_japanese_word_requested = Signal(str)  # 点击英日联动日语卡时跳转查阅该日语词

    def __init__(self, theme_name: str = "sakura", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CardPanel")
        self._theme_name = theme_name
        self._current_token: Token | None = None
        self._single_token: Token | None = None
        self._phrase_token: Token | None = None
        self._showing_phrase: bool = False
        self._current_analysis: SentenceGrammarAnalysis | None = None
        self._current_assoc: WordAssociationTree | None = None
        self._last_args: tuple | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)

        # 单行标题＋动作列
        top = QHBoxLayout()
        top.setSpacing(8)

        self.word_label = QLabel("点击上方台词中的单词或助词")
        self.word_label.setStyleSheet("font-size: 20px; font-weight: 500; background: transparent;")
        top.addWidget(self.word_label)

        self.reading_label = QLabel("")
        self.reading_label.setStyleSheet("font-size: 14px; background: transparent;")
        top.addWidget(self.reading_label)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("MutedLabel")
        top.addWidget(self.meta_label)
        top.addStretch()

        self.audio_btn = QPushButton("试听")
        self.audio_btn.setToolTip("试听这句台词的原声语音 (Ctrl+P)")
        self.audio_btn.clicked.connect(self.audio_preview_requested.emit)
        top.addWidget(self.audio_btn)

        self.more_btn = QPushButton("⋯")
        self.more_btn.setObjectName("GhostBtn")
        self.more_btn.setToolTip("网页词典与复制提问")
        self.more_btn.setEnabled(False)
        self.more_menu = QMenu(self.more_btn)
        web_menu = self.more_menu.addMenu("在 GalAnki 查网页词典")
        for site_id, site_label, _tpl in WEB_LOOKUP_SITES:
            act = web_menu.addAction(site_label)
            act.triggered.connect(lambda _checked=False, sid=site_id: self.open_web_lookup(sid))
        self.more_menu.addAction("复制 AI 提问", self._emit_copy_prompt)
        self.more_btn.setMenu(self.more_menu)
        top.addWidget(self.more_btn)

        self.mine_btn = QPushButton("一键收录")
        self.mine_btn.setObjectName("MineBtn")
        self.mine_btn.setToolTip(
            "左键直接写入 Anki（右下角可撤销）；按住 Shift 点击可先编辑 (Ctrl+Enter)"
        )
        self.mine_btn.setEnabled(False)
        self.mine_btn.clicked.connect(self._emit_mine)
        top.addWidget(self.mine_btn)

        layout.addLayout(top)

        self.trace_line = QHBoxLayout()
        self.trace_label = QLabel("")
        self.trace_label.setObjectName("MutedLabel")
        self.trace_label.setWordWrap(True)
        self.trace_label.hide()
        self.trace_line.addWidget(self.trace_label, 1)
        self.study_link = StudyLink()
        self.trace_line.addWidget(self.study_link)
        self.pitch_button = QPushButton("音调")
        self.pitch_button.setObjectName("GhostBtn")
        self.pitch_button.setCheckable(True)
        self.pitch_button.hide()
        self.trace_line.addWidget(self.pitch_button)
        layout.addLayout(self.trace_line)

        self.pitch_widget = PitchGraphWidget(compact=True, dark_mode=(self._theme_name == "starlight"))
        self.pitch_widget.hide()
        self.pitch_button.toggled.connect(self.pitch_widget.setVisible)
        layout.addWidget(self.pitch_widget)

        # 语块／独立词切换与多候选原形列
        self.alt_bar = QWidget()
        self.alt_bar.setStyleSheet("background: transparent;")
        self.alt_layout = _AdaptiveFlowLayout(self.alt_bar, margin=0, h_spacing=5, v_spacing=4)
        self.alt_layout.setContentsMargins(0, 0, 0, 0)
        self.alt_layout.setSpacing(5)
        self.alt_bar.hide()
        layout.addWidget(self.alt_bar)

        self.tabs = QTabWidget()

        self.bi_view = _TileScrollView()
        self.tabs.addTab(self.bi_view, "本句义")

        self.mono_view = _TileScrollView()
        self.tabs.addTab(self.mono_view, "日日")

        self.en_view = _TileScrollView()
        self.tabs.addTab(self.en_view, "日英")

        self.grammar_view = _TileScrollView()
        self.tabs.addTab(self.grammar_view, "句型拆解")

        self.assoc_view = _TileScrollView()
        self.tabs.addTab(self.assoc_view, "关联词")

        self.usage_view = QTextBrowser()
        self.tabs.addTab(self.usage_view, "变化与用法")
        layout.addWidget(self.tabs, 1)
        self._apply_palette_styles()

    def open_web_lookup(self, site_id: str = "kotobank") -> str:
        """仅在使用者手动点击时在程式内打开原形或语块的网页词典（不自动触发、不传整句）。"""
        tok = self._current_token
        if tok is None:
            return ""
        query = (tok.lookup.lemma if tok.lookup else tok.lemma) or tok.surface
        url = build_web_lookup_url(site_id, query)
        if not url:
            return ""
        self.web_lookup_requested.emit(site_id, query, url)
        show_web_dictionary(query, self, site_id)
        return url

    def _toggle_phrase_mode(self, use_phrase: bool) -> None:
        if self._last_args is None or self._single_token is None or self._phrase_token is None:
            return
        self._showing_phrase = bool(use_phrase)
        active = self._phrase_token if self._showing_phrase else self._single_token
        _, dict_pref, already_known, particle_info, sentence, translation = self._last_args
        self._render_active_token(
            active,
            dict_pref,
            already_known,
            particle_info if not self._showing_phrase else None,
            sentence,
            translation,
        )

    def set_theme_name(self, theme_name: str) -> None:
        self._theme_name = theme_name
        self._apply_palette_styles()
        if self._last_args is not None and self._current_token is not None:
            _, dict_pref, already_known, particle_info, sentence, translation = self._last_args
            self._render_active_token(
                self._current_token,
                dict_pref,
                already_known,
                None if self._showing_phrase else particle_info,
                sentence,
                translation,
            )
        if self._current_analysis is not None:
            self.set_sentence_analysis(self._current_analysis)
        if self._current_assoc is not None:
            self.set_word_associations(self._current_assoc)

    def _apply_palette_styles(self) -> None:
        p = get_palette(self._theme_name)
        self.word_label.setStyleSheet(
            f"font-size: 20px; font-weight: 500; color: {p.accent_pink}; background: transparent;"
        )
        self.reading_label.setStyleSheet(
            f'font-family: "DejaVu Sans", "Noto Sans", "Noto Sans CJK JP", sans-serif; '
            f"font-size: 14px; color: {p.accent_lilac}; font-weight: 500; background: transparent;"
        )
        self.pitch_widget.set_dark_mode(self._theme_name == "starlight")

    def _emit_mine(self) -> None:
        if self._current_token is not None:
            self.mine_requested.emit(self._current_token)

    def _emit_copy_prompt(self) -> None:
        self.copy_prompt_requested.emit(self._current_token)

    def _clear_alt_bar(self) -> None:
        while self.alt_layout.count():
            item = self.alt_layout.takeAt(0)
            if item and item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.alt_bar.hide()

    def _switch_to_alt_match(self, alt: LookupMatch) -> None:
        if self._current_token is None or self._last_args is None:
            return
        old = self._current_token.lookup
        new_alts = [a for a in (old.alt_matches if old else []) if a.lemma != alt.lemma]
        if old is not None and old.lemma != alt.lemma:
            old_copy = LookupMatch(
                surface=old.surface,
                lemma=old.lemma,
                reading=old.reading,
                reasons=old.reasons,
                bilingual_entries=old.bilingual_entries,
                monolingual_entries=old.monolingual_entries,
                pitches=old.pitches,
                frequency=old.frequency,
            )
            new_alts.insert(0, old_copy)
        alt.alt_matches = new_alts[:3]
        self._current_token.verb_type = ""
        self._current_token.part_of_speech = ""
        self._current_token.lookup = alt
        self._current_token.lemma = alt.lemma
        self._current_token.reading = alt.reading
        _, dict_pref, already_known, particle_info, sentence, translation = self._last_args
        self._render_active_token(
            self._current_token,
            dict_pref,
            already_known,
            None if self._showing_phrase else particle_info,
            sentence,
            translation,
        )

    def _populate_entries_view(
        self,
        view: _TileScrollView,
        entries: list[DictEntry],
        empty_hint: str,
        particle: ParticleInfo | None = None,
        context_meaning: str = "",
        term: str = "",
        references: tuple[tuple[str, str], ...] = (),
        lesson: VerbLesson | None = None,
        preview: bool = False,
        senses_items: list[SenseItem] | None = None,
        fallback_label: str = "",
        collapsible_more: bool = False,
    ) -> None:
        view.clear()
        p = get_palette(self._theme_name)

        if particle is not None:
            view.add_block(
                _make_particle_card(particle, p),
                f"助词 [{particle.level}] {particle.role} {particle.meaning}",
            )

        # 1) 片假名外来语：优先以清晰长方形格子显示英文／外文原词
        origins = extract_loanword_origins(entries, term, max_items=3) if (term and entries) else []
        if origins:
            origin_widgets = [_make_origin_tile(o, p) for o in origins]
            view.add_flow_tiles(origin_widgets, [f"EN: {o}" for o in origins])

        if senses_items is not None:
            focused = [s.text for s in senses_items if s.text]
            item_by_text = {s.text: s for s in senses_items if s.text}
        else:
            focused = extract_concise_senses(entries, max_senses=6)
            item_by_text = {}

        primary = ""
        is_contextual_override = False
        if particle is None:
            if context_meaning:
                primary = context_meaning
                is_contextual_override = not focused or (
                    context_meaning != focused[0] and not _senses_semantically_overlap(context_meaning, focused[0])
                )
            elif focused:
                primary = focused[0]

        other_senses = [
            s
            for s in focused
            if s and (not primary or (s != primary and not _senses_semantically_overlap(s, primary)))
        ]

        if primary:
            if fallback_label:
                eyebrow = fallback_label
            elif references:
                eyebrow = "本句义"
            elif is_contextual_override:
                eyebrow = "本句义"
            else:
                eyebrow = ""
            view.add_block(
                _make_primary_sense_tile(primary, p, eyebrow=eyebrow),
                f"{eyebrow} {primary}".strip(),
            )

        elif not entries and not senses_items and particle is None and empty_hint:
            view.add_muted_hint(empty_hint, p)

        if lesson:
            card = QLabel(_lesson_label(lesson, p.pill_info_fg, preview))
            card.setWordWrap(True)
            card.linkActivated.connect(lambda _url: self.lesson_requested.emit(lesson))
            view.add_block(card, f"{lesson.lemma} → {lesson.surface}　{lesson.rule}")
        for label, text in references:
            if text:
                if label:
                    view.add_section_header(label, p)
                view.add_muted_hint(text, p)

        # 来源与其他义项：双语详情页默认收折，展开才看次义、来源词典与繁简原文
        source_rows: list[str] = []
        seen_src: set[str] = set()
        for s_item in (senses_items or []):
            src_key = s_item.dict_name
            if src_key and src_key not in seen_src:
                seen_src.add(src_key)
                reg_note = f"（{s_item.register}）" if s_item.register else ""
                raw_note = f"｜原文：{s_item.raw_text}" if (s_item.raw_text and s_item.raw_text != s_item.text) else ""
                source_rows.append(f"{s_item.dict_name}{reg_note}{raw_note}")

        if collapsible_more and (other_senses or source_rows):
            extra_count = len(other_senses)
            btn_text = (
                f"展开其他义项与来源（+{extra_count}）"
                if extra_count
                else "展开词典来源"
            )
            toggle_btn = QPushButton(btn_text)
            toggle_btn.setObjectName("GhostBtn")
            toggle_btn.setCheckable(True)
            toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)

            drawer = QWidget()
            drawer.setStyleSheet("background: transparent;")
            dl = QVBoxLayout(drawer)
            dl.setContentsMargins(0, 2, 0, 0)
            dl.setSpacing(6)
            if other_senses:
                flow = _FlowRowWidget(h_spacing=7, v_spacing=7)
                for s in other_senses[:6]:
                    item = item_by_text.get(s)
                    label_txt = f"{s}（{item.register}）" if (item and item.register and any(t in item.register for t in ("arch", "obs", "hist"))) else s
                    flow.add_tile(_make_sense_tile(label_txt, p))
                dl.addWidget(flow)
            if source_rows:
                src_lbl = QLabel("来源：" + " ／ ".join(source_rows[:3]))
                src_lbl.setWordWrap(True)
                src_lbl.setStyleSheet(f"font-size: 11.5px; color: {p.text_muted}; background: transparent;")
                dl.addWidget(src_lbl)
            drawer.hide()

            def _toggle_drawer(checked: bool, b: QPushButton = toggle_btn, d: QWidget = drawer, base_txt: str = btn_text) -> None:
                d.setVisible(checked)
                b.setText("收合其他义项与来源" if checked else base_txt)

            toggle_btn.toggled.connect(_toggle_drawer)
            view.add_block(toggle_btn)
            view.add_block(drawer)
        elif other_senses:
            if primary:
                view.add_section_header("其他释义", p)
            tiles = [_make_sense_tile(s, p) for s in other_senses[:5]]
            view.add_flow_tiles(tiles, other_senses[:5])
            if source_rows:
                view.add_muted_hint("来源：" + " ／ ".join(source_rows[:2]), p)

    def set_sentence_analysis(self, analysis: SentenceGrammarAnalysis | None) -> None:
        """更新「句型拆解」分页：主干 → 结构分块格子 → 修饰逻辑链 → 命中句型 → 活用拆解。"""
        self._current_analysis = analysis
        self.grammar_view.clear()
        p = get_palette(self._theme_name)
        g_idx = self.tabs.indexOf(self.grammar_view)

        if analysis is None:
            if g_idx >= 0:
                self.tabs.setTabText(g_idx, "句型拆解")
            self.grammar_view.add_muted_hint("收到日语台词后会自动拆解句子主干、修饰逻辑与 N5→N1 句型。", p)
            return

        hit_cnt = len(analysis.grammar_hits)
        if g_idx >= 0:
            self.tabs.setTabText(g_idx, f"句型拆解 ({hit_cnt})" if hit_cnt else "句型拆解")

        # 1) 句子主干（1 秒看懂主语／前件 → 核心结论）
        if analysis.skeleton_predicate:
            spine = QFrame()
            spine.setStyleSheet(
                f"QFrame {{ background: {p.pill_ok_bg}; border: 1px solid {p.border}; "
                f"border-left: 3px solid {p.accent_pink}; border-radius: 7px; }}"
            )
            sv = QVBoxLayout(spine)
            sv.setContentsMargins(11, 8, 11, 8)
            sv.setSpacing(3)

            head = QLabel("句子主干")
            head.setStyleSheet(
                f"font-size: 11px; font-weight: 500; color: {p.accent_pink}; background: transparent; border: none;"
            )
            sv.addWidget(head)

            topic_s = html.escape(analysis.skeleton_topic or "（省略主语）")
            pred_s = html.escape(analysis.skeleton_predicate)
            main_lbl = QLabel(
                soften_rich_html(
                    f'<b>{topic_s}</b> <span style="color:{p.accent_pink}; font-weight:500;">──▶</span> <b>{pred_s}</b>'
                )
            )
            main_lbl.setWordWrap(True)
            main_lbl.setTextFormat(Qt.TextFormat.RichText)
            main_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            main_lbl.setStyleSheet(f"font-size: 14px; color: {p.text_primary}; background: transparent; border: none;")
            sv.addWidget(main_lbl)

            if analysis.reading_order_hint:
                hint_lbl = QLabel(analysis.reading_order_hint)
                hint_lbl.setWordWrap(True)
                hint_lbl.setStyleSheet(
                    f"font-size: 12px; color: {p.text_secondary}; background: transparent; border: none;"
                )
                sv.addWidget(hint_lbl)

            self.grammar_view.add_block(
                spine,
                f"主干: {analysis.skeleton_topic} -> {analysis.skeleton_predicate}\n{analysis.reading_order_hint}",
            )

        # 2) 结构分块（自适应长方形文节格子）
        if analysis.chunks:
            self.grammar_view.add_section_header("分段读这句话", p, subtitle="从左往右看，每一段在说什么")
            chunk_tiles = [_make_chunk_tile(ch, p) for ch in analysis.chunks]
            chunk_plain = [f"[{ch.role_label}] {ch.text} {ch.gloss}".strip() for ch in analysis.chunks]
            self.grammar_view.add_flow_tiles(chunk_tiles, chunk_plain, h_spacing=6, v_spacing=6)

        # 3) 修饰与逻辑链（明确指出谁修饰谁）
        if analysis.logic_relations:
            self.grammar_view.add_section_header("修饰与逻辑链", p, subtitle="谁修饰谁")
            for rel in analysis.logic_relations:
                self.grammar_view.add_block(
                    _make_relation_card(rel, p),
                    f"{rel.source} --{rel.relation}--> {rel.target} {rel.explanation}".strip(),
                )

        # 4) 命中句型（点击可跳转至语法技能树）
        if analysis.grammar_hits:
            self.grammar_view.add_section_header("这句用到的说法", p)
            for hit in analysis.grammar_hits:
                self.grammar_view.add_block(
                    _make_pattern_card(hit, p, self.blueprint_requested.emit),
                    f"[{hit.level}] {hit.name} {hit.formula} {hit.meaning}",
                )

        for lesson in analysis.verb_lessons:
            card = QLabel(_lesson_label(lesson, p.pill_info_fg))
            card.setWordWrap(True)
            card.linkActivated.connect(lambda _url, target=lesson: self.lesson_requested.emit(target))
            self.grammar_view.add_block(card, f"{lesson.lemma} → {lesson.surface}　{lesson.rule}")

        # 5) 活用拆解（长方形胶囊）
        if analysis.conjugation_notes:
            self.grammar_view.add_section_header("活用拆解", p)
            conj_tiles = [_make_sense_tile(note, p) for note in analysis.conjugation_notes]
            self.grammar_view.add_flow_tiles(conj_tiles, analysis.conjugation_notes)

        # 底部快速打开完整语法技能树按钮
        footer = QWidget()
        footer.setStyleSheet("background: transparent;")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(0, 2, 0, 0)
        fl.addStretch()
        tree_btn = QPushButton("打开语法技能树（173 条 N5→N1）")
        tree_btn.setObjectName("GhostBtn")
        tree_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        tree_btn.clicked.connect(lambda _c=False: self.blueprint_requested.emit(""))
        fl.addWidget(tree_btn)
        self.grammar_view.add_block(footer)

    def set_word_associations(self, tree: WordAssociationTree | None) -> None:
        """更新「关联词」分页：自适应长方形格子，只保留核心重点与熟词锚点。"""
        self._current_assoc = tree
        self.assoc_view.clear()
        p = get_palette(self._theme_name)
        a_idx = self.tabs.indexOf(self.assoc_view)

        if tree is None or tree.is_empty():
            if a_idx >= 0:
                self.tabs.setTabText(a_idx, "关联词")
            self.assoc_view.add_muted_hint("点击单词后显示易混辨析、常用复合词与同字熟词。", p)
            return

        cnt = tree.total_nodes()
        if a_idx >= 0:
            self.tabs.setTabText(a_idx, f"关联词 ({cnt})" if cnt else "关联词")

        # 顶部嵌入大尺寸原生互动联想图谱（点击任意日语节点直接跳查！）
        cur_tok = self._current_token
        if cur_tok is not None:
            if getattr(cur_tok, "language", "ja") == "en":
                g_data = build_english_memory_graph(getattr(cur_tok.lookup, "english_bridge", None))
            else:
                m_ja = cur_tok.lookup
                ja_zh = m_ja.best_concise_meaning("bilingual", strict=True) if m_ja else ""
                ja_pos = m_ja.all_entries[0].pos if (m_ja and m_ja.all_entries) else ""
                g_data = build_japanese_memory_graph(
                    cur_tok.lemma or cur_tok.surface,
                    cur_tok.reading,
                    assoc_tree=tree,
                    zh_gloss=ja_zh,
                    pos=ja_pos,
                )
            if g_data is not None:
                gw = WordMemoryGraphWidget(compact=False, theme_name=self._theme_name)
                gw.set_graph_data(g_data)
                gw.node_clicked.connect(
                    lambda kind, term: self.jump_to_japanese_word_requested.emit(term) if kind in ("ja", "confusable", "warn") else None
                )
                self.assoc_view.add_block(gw, "")

        def _add_group(title: str, nodes: list[RelatedWordNode], subtitle: str = "") -> None:
            if not nodes:
                return
            self.assoc_view.add_section_header(title, p, subtitle=subtitle)
            tiles = [_make_assoc_tile(n, p) for n in nodes]
            plain = [f"{'✓ ' if n.is_known else ''}{n.term} {n.tag} {n.meaning}".strip() for n in nodes]
            self.assoc_view.add_flow_tiles(tiles, plain)

        _add_group("易混辨析", tree.confusables, subtitle="自他动词／同音异字")
        _add_group("常用复合", tree.compounds)
        fam_sub = " / ".join(tree.kanji_roots[:2]) if tree.kanji_roots else ""
        _add_group("同字词族", tree.kanji_family, subtitle=fam_sub)

        if tree.game_recurrences:
            self.assoc_view.add_section_header("剧本例句", p)
            for gr in tree.game_recurrences:
                card = QFrame()
                card.setStyleSheet(
                    f"QFrame {{ background: {p.bg_input}; border: 1px solid {p.border}; border-radius: 7px; }}"
                )
                cv = QVBoxLayout(card)
                cv.setContentsMargins(10, 6, 10, 6)
                cv.setSpacing(2)
                spk = f"[{gr.speaker}] " if gr.speaker else ""
                line_lbl = QLabel(f"{spk}{gr.text}")
                line_lbl.setWordWrap(True)
                line_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                line_lbl.setStyleSheet(
                    f"font-size: 13px; color: {p.text_primary}; background: transparent; border: none;"
                )
                cv.addWidget(line_lbl)
                if gr.translation:
                    tr_lbl = QLabel(gr.translation)
                    tr_lbl.setWordWrap(True)
                    tr_lbl.setStyleSheet(
                        f"font-size: 11.5px; color: {p.text_muted}; background: transparent; border: none;"
                    )
                    cv.addWidget(tr_lbl)
                self.assoc_view.add_block(card, f"{spk}{gr.text} {gr.translation}".strip())

    def clear_token(self) -> None:
        """清空目前选取单词状态，避免新台词无自动选词时误收录上一句的残留词汇。"""
        self._current_token = None
        self._single_token = None
        self._phrase_token = None
        self._showing_phrase = False
        self._last_args = None
        self._sentence_tokens = ()
        self.word_label.setText("点击上方台词中的单词或助词")
        self.reading_label.setText("")
        self.meta_label.setText("")
        self.trace_label.setText("")
        self.trace_label.hide()
        self.study_link.focus = None
        self.study_link.hide()
        self.pitch_button.setChecked(False)
        self.pitch_button.hide()
        self.pitch_widget.hide()
        self._clear_alt_bar()
        self.mine_btn.setText("一键收录")
        self.mine_btn.setEnabled(False)
        self.more_btn.setEnabled(False)
        self.usage_view.clear()
        self.bi_view.clear()
        self.mono_view.clear()
        self.en_view.clear()

    def show_token(
        self,
        token: Token,
        dict_preference: str = "bilingual",
        already_known: bool = False,
        particle_info: ParticleInfo | None = None,
        sentence: str = "",
        translation: str = "",
        phrase_token: Token | None = None,
        tokens=(),
    ) -> None:
        self._sentence_tokens = tokens
        self._single_token = token
        self._phrase_token = phrase_token
        self._showing_phrase = phrase_token is not None
        self._last_args = (token, dict_preference, already_known, particle_info, sentence, translation)
        active_tok = phrase_token if phrase_token is not None else token
        self._render_active_token(
            active_tok,
            dict_preference,
            already_known,
            None if self._showing_phrase else particle_info,
            sentence,
            translation,
        )

    def _render_active_token(
        self,
        token: Token,
        dict_preference: str,
        already_known: bool,
        particle_info: ParticleInfo | None,
        sentence: str,
        translation: str,
    ) -> None:
        self._current_token = token
        is_en = getattr(token, "language", "ja") == "en"
        if is_en:
            self.study_link.focus = None
            self.study_link.hide()
        else:
            self.study_link.bind(
                token,
                sentence,
                self._sentence_tokens,
                self._showing_phrase,
                particle_info,
                translation,
                get_palette(self._theme_name).pill_info_fg,
            )
        self.mine_btn.setEnabled(True)
        self.more_btn.setEnabled(True)

        p = get_palette(self._theme_name)
        match: LookupMatch | None = token.lookup
        bridge: EnglishBridgeInfo | None = getattr(match, "english_bridge", None) if match else None
        lemma = match.lemma if match else token.lemma
        reading = match.reading if match else token.reading

        self.word_label.setText(lemma)
        if is_en:
            ipa_str = (bridge.display_ipa if bridge else "") or (reading if reading and reading != lemma else "")
            self.reading_label.setText(ipa_str)
        else:
            self.reading_label.setText(f"「{reading}」" if reading and reading != lemma else "")

        meta_parts: list[str] = []
        if is_en:
            meta_parts.append("EN ⇄ JA")
            if bridge and bridge.difficulty_tag:
                meta_parts.append(bridge.difficulty_tag)
            if self._showing_phrase or (bridge and bridge.is_phrase):
                meta_parts.append("短语")
        elif self._showing_phrase:
            meta_parts.append("语块")
        if not is_en and match and match.pitches:
            meta_parts.append("[" + "/".join(match.pitches[:3]) + "]")
        if not is_en and match and match.frequency is not None:
            meta_parts.append(_frequency_hint(match.frequency))
        if already_known:
            meta_parts.append("✓ 已知")
        elif token.is_1t_candidate:
            meta_parts.append("1T")
        self.meta_label.setText(" · ".join(meta_parts))
        if is_en:
            self.pitch_button.setChecked(False)
            self.pitch_button.hide()
            self.pitch_widget.hide()
        else:
            self.pitch_button.setVisible(bool(match and match.pitches))
            self.pitch_widget.set_pitch(
                reading=reading or lemma,
                pitches=(match.pitches if match else []),
                dark_mode=(self._theme_name == "starlight"),
            )
            self.pitch_button.setChecked(False)
            self.pitch_widget.hide()

        lesson = None if (is_en or particle_info) else lesson_for_token(token)
        trace_parts: list[str] = []
        if is_en:
            if bridge and bridge.pos:
                pos_cn = explain_en_pos_friendly(bridge.pos)
                if pos_cn:
                    trace_parts.append(pos_cn)
            if token.surface.lower() != lemma.lower():
                trace_parts.append(f"{token.surface} → {lemma}")
            if match and match.reasons:
                trace_parts.append(" → ".join(match.reasons))
        else:
            if particle_info:
                trace_parts.append("助词")
            elif match and match.all_entries:
                pos_friendly = explain_pos_friendly(match.all_entries[0].pos)
                if pos_friendly:
                    trace_parts.append(pos_friendly)
            if not lesson and token.surface != lemma:
                trace_parts.append(f"{token.surface} → {lemma}")
            if not lesson and match and match.reasons:
                trace_parts.append(" → ".join(match.reasons))

        if trace_parts:
            self.trace_label.setText(" ｜ ".join(trace_parts))
            self.trace_label.show()
        else:
            self.trace_label.hide()

        self._clear_alt_bar()
        has_alt_widgets = False
        if self._phrase_token is not None and self._single_token is not None:
            if self._showing_phrase:
                sw = QPushButton(f"改看独立词：{self._single_token.surface}")
                sw.setStyleSheet("padding: 3px 8px;")
                sw.clicked.connect(lambda _c=False: self._toggle_phrase_mode(False))
            else:
                phrase_lbl = "看完整短语" if is_en else "看完整语块"
                sw = QPushButton(f"{phrase_lbl}：{self._phrase_token.surface}")
                sw.setStyleSheet("padding: 3px 8px;")
                sw.clicked.connect(lambda _c=False: self._toggle_phrase_mode(True))
            self.alt_layout.addWidget(sw)
            has_alt_widgets = True

        if not is_en and match and match.alt_matches and particle_info is None:
            alternatives = QPushButton("其他原形")
            alternatives.setObjectName("GhostBtn")
            alternatives_menu = QMenu(alternatives)
            for alt in match.alt_matches[:3]:
                label = f"{alt.lemma}（{alt.reading}）" if alt.reading and alt.reading != alt.lemma else alt.lemma
                alternatives_menu.addAction(label, lambda _checked=False, a=alt: self._switch_to_alt_match(a))
            alternatives.setMenu(alternatives_menu)
            self.alt_layout.addWidget(alternatives)
            has_alt_widgets = True
        if has_alt_widgets:
            self.alt_bar.show()

        self.mine_btn.setText("追加例句" if already_known else "一键收录")

        if is_en:
            self._render_english_bridge_views(token, bridge, sentence, p)
            return

        ctx_meaning, ctx_basis, ctx_usage, ctx_contrast = analyze_lookup_context(
            token, sentence, translation, tokens=self._sentence_tokens
        )
        self.usage_view.setHtml(
            word_usage_html(
                token,
                ctx_meaning,
                particle_info,
                sentence=sentence,
                tokens=self._sentence_tokens,
            )
        )
        if match:
            by_lang = match.senses_by_language(max_per_lang=6)
            zh_items = by_lang["zh"]
            ja_items = by_lang["ja"]
            en_items = by_lang["en"]
            bi_display_items = zh_items
            if not zh_items and not context_gloss_is_chinese(ctx_meaning):
                if en_items:
                    bi_display_items = en_items
                elif ja_items:
                    bi_display_items = ja_items
                    if not ctx_meaning:
                        ctx_meaning = ja_items[0].text

            usage_line = ctx_usage.split("\n")[-1] if (lesson and ctx_usage) else ctx_usage
            ref_rows: list[tuple[str, str]] = []
            if ctx_basis:
                ref_rows.append(("语境依据", ctx_basis))
            if usage_line:
                ref_rows.append(("本句用法", usage_line))
            if ctx_contrast:
                ref_rows.append(("语境对照", ctx_contrast))
            references = tuple(ref_rows)
            self._populate_entries_view(
                self.bi_view,
                match.bilingual_entries,
                "双语词典未收录此词，可在「工具 → 词典管理」检查。",
                particle=particle_info,
                context_meaning=ctx_meaning,
                term=lemma,
                references=references,
                lesson=lesson,
                preview=token.surface == token.lemma,
                senses_items=bi_display_items,
                fallback_label="",
                collapsible_more=True,
            )
            self._populate_entries_view(
                self.mono_view,
                match.monolingual_entries,
                "单语词典未收录此词（可在「工具 → 词典管理」启用日日词典）。",
                particle=particle_info,
                term="",
                senses_items=ja_items,
            )
            self._populate_entries_view(
                self.en_view,
                match.bilingual_entries,
                "日英词典未收录此词（可在「工具 → 词典管理」设置 JMdict／Jitendex 备援）。",
                particle=None,
                term="",
                senses_items=en_items,
            )
        elif particle_info is not None:
            p_note = ctx_usage or ctx_contrast
            self._populate_entries_view(self.bi_view, [], "", particle=particle_info,
                                        references=(("", p_note),))
            self._populate_entries_view(self.mono_view, [], "", particle=particle_info)
            self.en_view.clear()
            self.en_view.add_muted_hint("助词请参考「本句义」分页的功能与接续说明。", p)
        else:
            ref_rows_nf = [
                (lbl, txt)
                for lbl, txt in (("语境依据", ctx_basis), ("本句用法", ctx_usage), ("语境对照", ctx_contrast))
                if txt
            ]
            hint = "" if (ctx_meaning or ref_rows_nf) else f"词典无「{token.surface}」词条，可从「⋯」打开网页词典。"
            self._populate_entries_view(self.bi_view, [], hint, lesson=lesson,
                                        preview=token.surface == token.lemma, context_meaning=ctx_meaning,
                                        references=tuple(ref_rows_nf))
            self.mono_view.clear()
            self.mono_view.add_muted_hint(f"词典无「{token.surface}」词条。", p)
            self.en_view.clear()
            self.en_view.add_muted_hint(f"日英词典无「{token.surface}」词条。", p)

        self._append_amber_intuition_card(token, sentence)

        if dict_preference == "monolingual" and match and match.monolingual_entries:
            self.tabs.setCurrentIndex(self.tabs.indexOf(self.mono_view))
        else:
            self.tabs.setCurrentIndex(self.tabs.indexOf(self.bi_view))

    def _render_english_bridge_views(
        self,
        token: Token,
        bridge: EnglishBridgeInfo | None,
        sentence: str,
        p: ThemePalette,
    ) -> None:
        """渲染英文词的「简中核心释义 + 🇯🇵 日语联动可点击卡 + 片假名/和制英语辨析」。"""
        self.bi_view.clear()
        self.mono_view.clear()
        self.en_view.clear()

        zh_gloss = bridge.zh_gloss if bridge else ""
        # 优先显示当前词在本句中的语法定位（来自 english_grammar.py）
        tok_idx = next((i for i, t in enumerate(self._sentence_tokens) if t is token), -1)
        if tok_idx >= 0 and self._current_analysis is not None:
            g_badge = self._current_analysis.token_grammar_badges.get(tok_idx, "")
            g_role = self._current_analysis.token_grammar_roles.get(tok_idx, "")
            if g_badge or g_role:
                g_card = QFrame()
                g_card.setStyleSheet(
                    f"QFrame {{ background: {p.pill_info_bg}; border: 1px solid {p.accent_lilac}; border-radius: 7px; }}"
                )
                gl = QVBoxLayout(g_card)
                gl.setContentsMargins(10, 6, 10, 6)
                gl.setSpacing(2)
                g_txt = g_badge if g_badge else f"📐 本句语法角色：{g_role}"
                g_lbl = QLabel(g_txt)
                g_lbl.setWordWrap(True)
                g_lbl.setStyleSheet(
                    f"font-size: 12.5px; font-weight: 500; color: {p.pill_info_fg}; background: transparent; border: none;"
                )
                gl.addWidget(g_lbl)
                self.bi_view.add_block(g_card, g_txt)

        if zh_gloss:
            eyebrow = (
                "专有名词"
                if (bridge and bridge.is_proper_noun)
                else ("英文短语释义" if (bridge and bridge.is_phrase) else "英文核心释义")
            )
            self.bi_view.add_block(
                _make_primary_sense_tile(zh_gloss, p, eyebrow=eyebrow),
                f"{eyebrow} {zh_gloss}",
            )
        else:
            self.bi_view.add_muted_hint(
                f"正在查询「{token.lemma}」释义，也可在「工具 → 词典管理」安装 ECDICT 权威离线大词典。",
                p,
            )

        # 互动联想记忆图形（含空间意象简图 / 词根 / 词族 / 可点击 🇯🇵 节点）
        g_data = build_english_memory_graph(bridge)
        if g_data is not None:
            gw = WordMemoryGraphWidget(compact=False, theme_name=self._theme_name)
            gw.set_graph_data(g_data)
            gw.node_clicked.connect(
                lambda kind, term: self.jump_to_japanese_word_requested.emit(term) if kind in ("ja", "warn") else None
            )
            self.bi_view.add_block(gw, "")

        if bridge and bridge.ja_links:
            self.bi_view.add_section_header(
                "🇯🇵 日语联动记忆",
                p,
                subtitle="点击卡片直接查阅该日语词的音调、用法与词族",
            )
            ja_tiles = [
                _make_ja_bridge_tile(item, p, on_click=self.jump_to_japanese_word_requested.emit)
                for item in bridge.ja_links[:6]
            ]
            ja_plain = [item.compact_chip_text() for item in bridge.ja_links[:6]]
            self.bi_view.add_flow_tiles(ja_tiles, ja_plain, h_spacing=7, v_spacing=7)

        if bridge and bridge.katakana_note:
            self.bi_view.add_block(
                _make_katakana_trap_card(bridge.katakana_note, bridge.katakana, p),
                bridge.katakana_note,
            )
        elif bridge and bridge.etymology_hint:
            self.bi_view.add_block(
                _make_origin_tile(f"构词助记：{bridge.etymology_hint}", p),
                f"构词助记：{bridge.etymology_hint}",
            )
        elif bridge and bridge.katakana and not any(it.term == bridge.katakana for it in bridge.ja_links):
            self.bi_view.add_block(
                _make_origin_tile(f"片假名借词：{bridge.katakana}", p),
                f"片假名借词：{bridge.katakana}",
            )

        if bridge and bridge.source:
            self.bi_view.add_muted_hint(f"来源：{bridge.source}", p)

        # 「日日」分页：列出对应日语表达详情
        if bridge and bridge.ja_links:
            self.mono_view.add_section_header("🇯🇵 对应日语表达", p, subtitle="按熟词锚点与高频优先排序")
            for item in bridge.ja_links[:6]:
                self.mono_view.add_block(
                    _make_ja_bridge_tile(item, p, on_click=self.jump_to_japanese_word_requested.emit),
                    item.compact_chip_text(),
                )
        else:
            self.mono_view.add_muted_hint("暂无对应日语词条，点击「生成日语对照」或直接收录。", p)

        # 「日英」分页：英文词形、音标与词性摘要
        en_summary_parts = [f"原形：{token.lemma}"]
        if bridge and bridge.ipa:
            en_summary_parts.append(f"音标：{bridge.ipa}")
        if bridge and bridge.pos:
            en_summary_parts.append(f"词性：{explain_en_pos_friendly(bridge.pos)}")
        if bridge and bridge.katakana:
            en_summary_parts.append(f"片假名：{bridge.katakana}")
        self.en_view.add_block(_make_sense_tile("  ·  ".join(en_summary_parts), p), " · ".join(en_summary_parts))
        if zh_gloss:
            self.en_view.add_block(_make_sense_tile(zh_gloss, p), zh_gloss)

        self.usage_view.setHtml(
            word_usage_html(
                token,
                zh_gloss,
                None,
                sentence=sentence,
                tokens=self._sentence_tokens,
            )
        )
        self.tabs.setCurrentIndex(self.tabs.indexOf(self.bi_view))

    def _append_amber_intuition_card(self, token: Token, sentence: str) -> None:
        """在「本句义」下方附上 3 格精简 Amber 语感卡片（消除空白并引导进入系统微课）。"""
        p = get_palette(self._theme_name)
        items = build_amber_token_intuition(token, sentence, self._current_analysis, self.study_link.focus)
        self._last_intuition_items = items
        if not items:
            return

        box = QFrame()
        box.setObjectName("AmberIntuitionBox")
        box.setStyleSheet(
            f"QFrame#AmberIntuitionBox {{ background:{p.bg_input}; border:1px solid {p.border}; border-radius:9px; }}"
        )
        vl = QVBoxLayout(box)
        vl.setContentsMargins(11, 8, 11, 9)
        vl.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(6)
        title_lbl = QLabel("💡 Amber 语感一句话 · 为什么这句这样说？")
        title_lbl.setStyleSheet(
            f"font-size:12px; font-weight:500; color:{p.accent_lilac}; background:transparent; border:none;"
        )
        head.addWidget(title_lbl)
        head.addStretch()
        if self.study_link.focus is not None:
            concept_title = CONCEPTS[self.study_link.focus.key].title if self.study_link.focus.key in CONCEPTS else "系统微课"
            short_ct = concept_title[:12] + ("…" if len(concept_title) > 12 else "")
            link_btn = QPushButton(f"打开「{short_ct}」微课 →")
            link_btn.setObjectName("GhostBtn")
            link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            link_btn.setStyleSheet("padding:2px 8px; font-size:11.5px;")
            link_btn.clicked.connect(lambda _c=False: self.study_link.open_focus())
            head.addWidget(link_btn)
        vl.addLayout(head)

        grid = QGridLayout()
        grid.setSpacing(7)
        for col, (k, v) in enumerate(items):
            cell = QFrame()
            cell.setStyleSheet(
                f"QFrame {{ background:{p.bg_surface}; border:1px solid {p.border}; border-radius:7px; }}"
            )
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(9, 7, 9, 7)
            cl.setSpacing(2)
            kl = QLabel(k)
            kl.setStyleSheet(
                f"font-size:11px; font-weight:500; color:{p.accent_pink}; background:transparent; border:none;"
            )
            vlbl = QLabel(v)
            vlbl.setWordWrap(True)
            vlbl.setStyleSheet(
                f"font-size:11.5px; color:{p.text_primary}; background:transparent; border:none;"
            )
            cl.addWidget(kl)
            cl.addWidget(vlbl)
            grid.addWidget(cell, 0, col)
        vl.addLayout(grid)
        # plain_text 留空以维持 bi_view.toPlainText() 纯净为词典与语境释义
        self.bi_view.add_block(box, "")


@lru_cache(maxsize=1)
def _kwin_blur_function():
    # Fedora 的 KF6 提供 C++ 介面；找不到相容符号时保留半透明底色。
    try:
        library = ctypes.CDLL("libKF6WindowSystem.so.6")
        blur = getattr(library, "_ZN14KWindowEffects16enableBlurBehindEP7QWindowbRK7QRegion")
    except (OSError, AttributeError):
        return None
    blur.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_void_p]
    blur.restype = None
    return blur


class OverlayLookupPopup(QFrame):
    """附属在透明复盖层上方的极简悬停查词卡（1 行活用摘要＋4 颗不抢焦点按钮，置顶于全屏幕 mpv 之上）。"""

    lesson_requested = Signal(object)
    mine_requested = Signal(object)
    copy_prompt_requested = Signal(object)
    audio_preview_requested = Signal()
    workbench_requested = Signal(object, str, str, object, object)  # (StudyFocus, sentence, lemma, token, tokens)
    queue_study_requested = Signal(str, str, str)                   # (sentence, surface, lemma)
    japanese_chip_clicked = Signal(str)                             # 点击悬停图谱/胶囊内任意 🇯🇵 日语词就地翻面查音调
    hover_entered = Signal()
    hover_left = Signal()

    def __init__(self, theme_name: str = "sakura", parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setObjectName("OverlayLookupPopup")
        self.setFixedWidth(408)
        self._theme_name = theme_name
        self._token: Token | None = None
        self._single_token: Token | None = None
        self._phrase_token: Token | None = None
        self._showing_phrase: bool = False
        self._last_popup_args: tuple | None = None
        self._sentence_tokens = ()
        self._current_analysis: SentenceGrammarAnalysis | None = None
        self._en_hint_for_ja: str = ""
        self._assoc_tree: Any = None
        self._show_memory_graph: bool = True
        self._peek_return_state: tuple | None = None
        self._study_focus = None
        self._current_sentence = ""
        self._current_lemma = ""
        self._max_lookup_size: QSize | None = None
        self._lesson: VerbLesson | None = None
        self._build_ui()
        self.set_theme_name(theme_name)

    def set_show_memory_graph(self, enabled: bool) -> None:
        self._show_memory_graph = bool(enabled)
        if not self._show_memory_graph and hasattr(self, "memory_graph"):
            self.memory_graph.hide()
        if self._last_popup_args is not None and self._token is not None:
            _, dict_pref, already_known, particle_info, sentence, translation = self._last_popup_args
            self._render_popup_token(
                self._token,
                dict_pref,
                already_known,
                None if self._showing_phrase else particle_info,
                sentence,
                translation,
                show=self.isVisible(),
            )
            self._reapply_size_bound()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(13, 10, 13, 10)
        layout.setSpacing(6)

        top = QHBoxLayout()
        self.title_label = QLabel("")
        top.addWidget(self.title_label)

        self.reading_label = QLabel("")
        top.addWidget(self.reading_label)
        top.addStretch()
        layout.addLayout(top)

        self.pitch_widget = PitchGraphWidget(
            compact=True,
            dark_mode=(self._theme_name == "starlight"),
        )
        layout.addWidget(self.pitch_widget)

        # 精简单行活用／词性摘要（不放多余跳转链接，保持沉浸）
        self.conj_label = QLabel("")
        self.conj_label.setWordWrap(True)
        self.conj_label.hide()
        layout.addWidget(self.conj_label)

        # 本句实时语法胶囊（英文时态/语态/句型 ⇄ 🇯🇵 对应日语语法）
        self.grammar_pill = QLabel("")
        self.grammar_pill.setWordWrap(True)
        self.grammar_pill.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.grammar_pill.hide()
        layout.addWidget(self.grammar_pill)

        # 片假名外来语 / 日→英双向联动小胶囊
        self.origin_label = QLabel("")
        self.origin_label.setWordWrap(True)
        self.origin_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.origin_label.hide()
        layout.addWidget(self.origin_label)

        # 英文词 → 🇯🇵 日语联动文字胶囊（图谱隐藏时作精简备援，或展示完整和制英语警示）
        self.ja_bridge_label = QLabel("")
        self.ja_bridge_label.setWordWrap(True)
        self.ja_bridge_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.ja_bridge_label.hide()
        layout.addWidget(self.ja_bridge_label)

        # 多候选 / 语块 / ← 返回英文词 1 点切换列
        self.alt_bar = QWidget()
        self.alt_bar.setStyleSheet("background: transparent;")
        self.alt_layout = _AdaptiveFlowLayout(self.alt_bar, margin=0, h_spacing=5, v_spacing=4)
        self.alt_layout.setContentsMargins(0, 0, 0, 0)
        self.alt_layout.setSpacing(4)
        self.alt_bar.hide()
        layout.addWidget(self.alt_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(130)
        self._definition_scroll = scroll
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setStyleSheet("background: transparent; border: none;")
        self.def_label = QLabel("")
        self.def_label.setWordWrap(True)
        self.def_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        scroll.setWidget(self.def_label)
        layout.addWidget(scroll)

        # 原生 QPainter 互动联想记忆图形（词网微图谱 / 介词空间意象简图）
        self.memory_graph = WordMemoryGraphWidget(compact=True, theme_name=self._theme_name)
        self.memory_graph.node_clicked.connect(self._on_memory_graph_node_clicked)
        layout.addWidget(self.memory_graph)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self.mine_btn = QPushButton("一键收录")
        self.mine_btn.setObjectName("MineBtn")
        self.mine_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mine_btn.setToolTip(
            "左键直接写入 Anki（原声＋截图，右下角可撤销）；Shift+点击可先编辑"
        )
        self.mine_btn.clicked.connect(self._on_mine)
        btn_row.addWidget(self.mine_btn, 1)

        self.audio_btn = QPushButton("试听")
        self.audio_btn.setFixedWidth(50)
        self.audio_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.audio_btn.setToolTip("试听本句声优原声")
        self.audio_btn.clicked.connect(self.audio_preview_requested.emit)
        btn_row.addWidget(self.audio_btn)

        self.workbench_btn = QPushButton("拆解")
        self.workbench_btn.setFixedWidth(50)
        self.workbench_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.workbench_btn.setToolTip(
            "左键打开逻辑拆解工作台；Shift+点击加入「待拆解」队列，稍后复盘不中断游玩"
        )
        self.workbench_btn.clicked.connect(self._on_workbench)
        btn_row.addWidget(self.workbench_btn)

        self.prompt_btn = QPushButton("提问")
        self.prompt_btn.setFixedWidth(50)
        self.prompt_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.prompt_btn.setToolTip("复制提问词给 Gemini / ChatGPT")
        self.prompt_btn.clicked.connect(self._on_copy_prompt)
        btn_row.addWidget(self.prompt_btn)

        layout.addLayout(btn_row)

    def reset_lookup_area(self) -> None:
        self._max_lookup_size = None
        self.setFixedWidth(408)
        self.setMaximumHeight(16777215)
        self._definition_scroll.setMinimumHeight(0)
        self._definition_scroll.setMaximumHeight(130)

    def fit_to_lookup_area(self, size: QSize) -> None:
        self._max_lookup_size = QSize(size)
        self.setFixedWidth(size.width())
        self.layout().activate()
        if self.height() > size.height() and self.memory_graph.isVisible():
            self.memory_graph.hide()
            self.layout().activate()
            self.adjustSize()
        if self.height() > size.height():
            available = size.height() - (self.height() - self._definition_scroll.height())
            self._definition_scroll.setMinimumHeight(0)
            self._definition_scroll.setMaximumHeight(max(24, available))
        self.setMaximumHeight(size.height())
        self.adjustSize()

    def _panel_path(self) -> QPainterPath:
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)
        return path

    def paintEvent(self, event) -> None:
        dark = self._theme_name == "starlight"
        fill = QColor(28, 32, 39, 236) if dark else QColor(245, 241, 233, 246)
        border = QColor("#4C566A") if dark else QColor("#C8BFAF")
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(border)
        painter.setBrush(fill)
        painter.drawPath(self._panel_path())
        painter.end()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_blur_region()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self._update_blur_region()

    def _update_blur_region(self) -> None:
        if QGuiApplication.platformName().startswith("wayland") and self.windowHandle():
            blur = _kwin_blur_function()
            if blur:
                from shiboken6 import getCppPointer
                region = QRegion(self._panel_path().toFillPolygon().toPolygon())
                blur(getCppPointer(self.windowHandle())[0], True, getCppPointer(region)[0])

    def enterEvent(self, event) -> None:  # noqa: N802
        self.hover_entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.hover_left.emit()
        super().leaveEvent(event)

    def set_theme_name(self, theme_name: str) -> None:
        self._theme_name = theme_name
        p = get_palette(theme_name)
        dark = theme_name == "starlight"
        # 自包含浮动卡样式：无论主窗口为浅色或深色主题，查词卡内所有按钮（「其他」候选、试听／拆解／提问、一键收录）皆维持护眼高可读对比！
        btn_bg = "#2b313d" if dark else "#eae4d8"
        btn_hover = "#363e4d" if dark else "#dfd7c7"
        btn_border = "#454e61" if dark else "#cfc6b5"
        chip_bg = "#282e3a" if dark else "#ebe5d8"
        chip_hover = "#353d4d" if dark else "#dfd7c6"
        chip_border = "#4c566a" if dark else "#c9c0ae"
        mine_bg = "#8f5967" if dark else "#9c5a69"
        mine_hover = "#a26776" if dark else "#864b59"
        mine_fg = "#f2eee6" if dark else "#f7f4ec"
        self.setStyleSheet(
            f"""
            QFrame#OverlayLookupPopup {{
                background: transparent;
                border: none;
            }}
            QFrame#OverlayLookupPopup QPushButton {{
                background-color: {btn_bg};
                color: {p.text_primary};
                border: 1px solid {btn_border};
                border-radius: 9px;
                padding: 5px 8px;
                font-size: 12.5px;
                font-weight: 500;
            }}
            QFrame#OverlayLookupPopup QPushButton:hover {{
                background-color: {btn_hover};
                border-color: {p.accent_pink};
                color: {p.text_primary};
            }}
            QFrame#OverlayLookupPopup QPushButton#AltChipBtn {{
                background-color: {chip_bg};
                color: {p.text_primary};
                border: 1px solid {chip_border};
                border-radius: 8px;
                padding: 3px 9px;
                font-size: 12px;
                font-weight: 400;
            }}
            QFrame#OverlayLookupPopup QPushButton#AltChipBtn:hover {{
                background-color: {chip_hover};
                border-color: {p.accent_pink};
                color: {p.accent_pink};
            }}
            QFrame#OverlayLookupPopup QPushButton#MineBtn {{
                background-color: {mine_bg};
                color: {mine_fg};
                border: 1px solid {mine_bg};
                border-radius: 10px;
                padding: 6px 12px;
                font-size: 13px;
                font-weight: 500;
            }}
            QFrame#OverlayLookupPopup QPushButton#MineBtn:hover {{
                background-color: {mine_hover};
                border-color: {mine_hover};
            }}
            QFrame#OverlayLookupPopup QScrollBar:vertical {{
                background: transparent;
                width: 6px;
            }}
            QFrame#OverlayLookupPopup QScrollBar::handle:vertical {{
                background: {btn_border};
                border-radius: 3px;
                min-height: 20px;
            }}
            """
        )
        self.update()
        self.title_label.setStyleSheet(
            f"font-size: 18px; font-weight: 500; color: {p.accent_pink}; background: transparent;"
        )
        self.reading_label.setStyleSheet(
            f'font-family: "DejaVu Sans", "Noto Sans", "Noto Sans CJK JP", sans-serif; '
            f"font-size: 13px; color: {p.accent_lilac}; background: transparent;"
        )
        self.conj_label.setStyleSheet(
            f"font-size: 11.5px; color: {p.text_secondary}; background: transparent;"
        )
        g_bg = "#23303a" if dark else "#e7eff4"
        g_bd = "#4b6a80" if dark else "#9ab4c7"
        g_fg = "#a3cde3" if dark else "#2b526b"
        self.grammar_pill.setStyleSheet(
            f"font-size: 11.5px; font-weight: 500; color: {g_fg}; "
            f"background: {g_bg}; border: 1px solid {g_bd}; "
            f"border-radius: 7px; padding: 4px 8px;"
        )
        self.origin_label.setStyleSheet(
            f"font-size: 12px; font-weight: 500; color: {p.pill_info_fg}; "
            f"background: {p.pill_info_bg}; border: 1px solid {p.accent_lilac}; "
            f"border-radius: 6px; padding: 3px 8px;"
        )
        self.ja_bridge_label.setStyleSheet(
            f"font-size: 11.5px; font-weight: 500; color: {p.pill_info_fg}; "
            f"background: {p.pill_info_bg}; border: 1px solid {p.accent_lilac}; "
            f"border-radius: 7px; padding: 4px 8px;"
        )
        self.def_label.setStyleSheet(
            f"font-size: 13px; color: {p.text_primary}; background: transparent; padding: 2px;"
        )
        self.pitch_widget.set_dark_mode(dark)
        self.memory_graph.set_theme_name(theme_name)

    def _on_memory_graph_node_clicked(self, kind: str, term: str) -> None:
        if term and kind in ("ja", "warn", "confusable"):
            self.japanese_chip_clicked.emit(term)

    def _restore_from_peek(self) -> None:
        if self._peek_return_state is None:
            return
        ret = self._peek_return_state
        self._peek_return_state = None
        (
            token,
            dict_pref,
            already_known,
            particle_info,
            sentence,
            translation,
            phrase_token,
            tokens,
            analysis,
            en_hint_for_ja,
            assoc_tree,
        ) = ret
        self.popup_for_token(
            token,
            dict_pref,
            already_known,
            particle_info,
            sentence,
            translation,
            show=self.isVisible(),
            phrase_token=phrase_token,
            tokens=tokens,
            analysis=analysis,
            en_hint_for_ja=en_hint_for_ja,
            assoc_tree=assoc_tree,
        )
        self._reapply_size_bound()

    def peek_japanese_token(
        self,
        ja_token: Token,
        dict_preference: str,
        already_known: bool,
        *,
        en_hint: str = "",
        assoc_tree: Any = None,
    ) -> None:
        """在当前浮窗内原地翻转查阅对应日语词（保留返回原英文词胶囊），支持一键收录至 Galgame日语。"""
        if self._peek_return_state is None and self._last_popup_args is not None and self._single_token is not None:
            tok, dpref, aknown, pinfo, sent, trans = self._last_popup_args
            self._peek_return_state = (
                tok,
                dpref,
                aknown,
                pinfo,
                sent,
                trans,
                self._phrase_token,
                self._sentence_tokens,
                self._current_analysis,
                self._en_hint_for_ja,
                self._assoc_tree,
            )
        self._single_token = ja_token
        self._phrase_token = None
        self._showing_phrase = False
        self._en_hint_for_ja = en_hint
        self._assoc_tree = assoc_tree
        self._last_popup_args = (ja_token, dict_preference, already_known, None, self._current_sentence, "")
        self._render_popup_token(
            ja_token,
            dict_preference,
            already_known,
            None,
            self._current_sentence,
            "",
            show=self.isVisible(),
        )
        self._reapply_size_bound()

    def _on_mine(self) -> None:
        if self._token is not None:
            self.mine_requested.emit(self._token)
            self.hide()

    def _on_workbench(self) -> None:
        if self._token is None:
            return
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.queue_study_requested.emit(
                self._current_sentence,
                self._token.surface,
                self._current_lemma,
            )
            self.hide()
            return
        if self._study_focus is not None or getattr(self._token, "language", "ja") == "en":
            self.workbench_requested.emit(
                self._study_focus,
                self._current_sentence,
                self._current_lemma,
                self._token,
                self._sentence_tokens,
            )
            self.hide()

    def _on_copy_prompt(self) -> None:
        self.copy_prompt_requested.emit(self._token)
        self.hide()

    def _clear_alts(self) -> None:
        while self.alt_layout.count():
            item = self.alt_layout.takeAt(0)
            if item and item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.alt_bar.hide()

    def _reapply_size_bound(self) -> None:
        if self._max_lookup_size is not None:
            self.fit_to_lookup_area(self._max_lookup_size)

    def _swap_alt(self, alt: LookupMatch) -> None:
        if self._token is None or self._last_popup_args is None:
            return
        old = self._token.lookup
        new_alts = [a for a in (old.alt_matches if old else []) if a.lemma != alt.lemma]
        if old is not None and old.lemma != alt.lemma:
            new_alts.insert(
                0,
                LookupMatch(
                    surface=old.surface,
                    lemma=old.lemma,
                    reading=old.reading,
                    reasons=old.reasons,
                    bilingual_entries=old.bilingual_entries,
                    monolingual_entries=old.monolingual_entries,
                    pitches=old.pitches,
                    frequency=old.frequency,
                ),
            )
        alt.alt_matches = new_alts[:3]
        self._token.verb_type = ""
        self._token.part_of_speech = ""
        self._token.lookup = alt
        self._token.lemma = alt.lemma
        self._token.reading = alt.reading
        _, dict_pref, already_known, particle_info, sentence, translation = self._last_popup_args
        self._render_popup_token(
            self._token,
            dict_pref,
            already_known,
            None if self._showing_phrase else particle_info,
            sentence,
            translation,
            show=self.isVisible(),
        )
        self._reapply_size_bound()

    def _toggle_phrase_mode(self, use_phrase: bool) -> None:
        if self._last_popup_args is None or self._single_token is None or self._phrase_token is None:
            return
        self._showing_phrase = bool(use_phrase)
        active = self._phrase_token if self._showing_phrase else self._single_token
        _, dict_pref, already_known, particle_info, sentence, translation = self._last_popup_args
        self._render_popup_token(
            active,
            dict_pref,
            already_known,
            None if self._showing_phrase else particle_info,
            sentence,
            translation,
            show=self.isVisible(),
        )
        self._reapply_size_bound()

    def popup_for_token(
        self,
        token: Token,
        dict_preference: str,
        already_known: bool,
        particle_info: ParticleInfo | None = None,
        sentence: str = "",
        translation: str = "",
        *,
        show: bool = True,
        phrase_token: Token | None = None,
        tokens=(),
        analysis: SentenceGrammarAnalysis | None = None,
        en_hint_for_ja: str = "",
        assoc_tree: Any = None,
    ) -> None:
        self._peek_return_state = None
        self._sentence_tokens = tuple(tokens) if tokens else ()
        self._current_analysis = analysis
        self._en_hint_for_ja = en_hint_for_ja
        self._assoc_tree = assoc_tree
        self._single_token = token
        self._phrase_token = phrase_token
        self._showing_phrase = phrase_token is not None
        self._last_popup_args = (token, dict_preference, already_known, particle_info, sentence, translation)
        active = phrase_token if phrase_token is not None else token
        self._render_popup_token(
            active,
            dict_preference,
            already_known,
            None if self._showing_phrase else particle_info,
            sentence,
            translation,
            show=show,
        )

    def _render_popup_token(
        self,
        token: Token,
        dict_preference: str,
        already_known: bool,
        particle_info: ParticleInfo | None,
        sentence: str,
        translation: str,
        *,
        show: bool = True,
    ) -> None:
        p = get_palette(self._theme_name)
        self._token = token
        is_en = getattr(token, "language", "ja") == "en"
        match = token.lookup
        bridge: EnglishBridgeInfo | None = getattr(match, "english_bridge", None) if match else None
        lemma = match.lemma if match else token.lemma
        reading = match.reading if match else token.reading
        self._current_sentence = sentence
        self._current_lemma = lemma
        self._study_focus = None if is_en else focus_for(
            token,
            tokens=self._sentence_tokens,
            phrase=self._showing_phrase,
            particle=particle_info,
            sentence=sentence,
            translation=translation,
        )

        self.title_label.setText(lemma)
        if is_en:
            phrase_tag = "短语 · " if (self._showing_phrase or (bridge and bridge.is_phrase)) else ""
            ipa_txt = (bridge.display_ipa if bridge else "") or (reading if reading and reading != lemma else "")
            diff_txt = f"  {bridge.difficulty_tag}" if (bridge and bridge.difficulty_tag) else ""
            self.reading_label.setText(f"{phrase_tag}{ipa_txt}{diff_txt}".strip())
            self.pitch_widget.hide()

            # 定位本词在句中的实时语法角色与句型胶囊
            tok_idx = next((i for i, t in enumerate(self._sentence_tokens) if t is token or t is self._single_token), -1)
            g_badge = (
                self._current_analysis.token_grammar_badges.get(tok_idx, "")
                if (tok_idx >= 0 and self._current_analysis is not None)
                else ""
            )
            g_role = (
                self._current_analysis.token_grammar_roles.get(tok_idx, "")
                if (tok_idx >= 0 and self._current_analysis is not None)
                else ""
            )

            self._lesson = None
            conj_parts: list[str] = []
            if bridge and bridge.pos:
                pos_cn = explain_en_pos_friendly(bridge.pos)
                if pos_cn:
                    conj_parts.append(pos_cn)
            if token.surface.lower() != lemma.lower():
                reason_str = f"（{' → '.join(match.reasons)}）" if (match and match.reasons) else ""
                conj_parts.append(f"{token.surface} → {lemma}{reason_str}")
            if g_role and g_role not in g_badge:
                conj_parts.append(g_role)
            if conj_parts:
                self.conj_label.setText(" · ".join(conj_parts))
                self.conj_label.show()
            else:
                self.conj_label.hide()

            if g_badge:
                self.grammar_pill.setText(g_badge)
                self.grammar_pill.show()
            else:
                self.grammar_pill.hide()

            self.origin_label.hide()

            g_data = build_english_memory_graph(bridge) if self._show_memory_graph else None
            if g_data is not None:
                self.memory_graph.set_graph_data(g_data)
                # 图谱已直观展示日语节点，但若存在长条和制英语警示则仍保留完整文字提醒
                if bridge and bridge.katakana_note:
                    clean_kn = bridge.katakana_note.lstrip("⚠️⚠ ").strip()
                    self.ja_bridge_label.setText(f"⚠️ {clean_kn}")
                    self.ja_bridge_label.show()
                else:
                    self.ja_bridge_label.hide()
            else:
                self.memory_graph.set_graph_data(None)
                ja_lines: list[str] = []
                if bridge is not None:
                    ja_compact = bridge.compact_popup_ja_line(max_items=3)
                    if ja_compact:
                        ja_lines.append(ja_compact)
                    if bridge.katakana_note:
                        clean_kn = bridge.katakana_note.lstrip("⚠️⚠ ").strip()
                        ja_lines.append(f"⚠️ {clean_kn}")
                if ja_lines:
                    self.ja_bridge_label.setText("\n".join(ja_lines))
                    self.ja_bridge_label.show()
                else:
                    self.ja_bridge_label.hide()

            self.workbench_btn.setText("联动")
            self.workbench_btn.setToolTip("在主窗口展开完整英日联动卡片、日语词查阅与整句语法拆解")

            self._clear_alts()
            if self._phrase_token is not None and self._single_token is not None:
                if self._showing_phrase:
                    sw = QPushButton(f"独立词：{self._single_token.surface}")
                    sw.setObjectName("AltChipBtn")
                    sw.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                    sw.clicked.connect(lambda _c=False: self._toggle_phrase_mode(False))
                else:
                    sw = QPushButton(f"短语：{self._phrase_token.surface}")
                    sw.setObjectName("AltChipBtn")
                    sw.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                    sw.clicked.connect(lambda _c=False: self._toggle_phrase_mode(True))
                self.alt_layout.addWidget(sw)
                self.alt_bar.show()

            if bridge and bridge.zh_gloss:
                def_text = bridge.zh_gloss
            else:
                def_text = "查询中…"
            self.def_label.setText(def_text)
            self.def_label.adjustSize()
            want_scroll_h = min(130, max(36, self.def_label.sizeHint().height() + 8))
            self._definition_scroll.setMinimumHeight(want_scroll_h)
            self.mine_btn.setText("追加例句" if already_known else "一键收录")
            self.adjustSize()
            if show:
                self.show()
            return

        self.grammar_pill.hide()
        self.ja_bridge_label.hide()
        self.workbench_btn.setText("拆解")
        self.workbench_btn.setToolTip(
            "左键打开逻辑拆解工作台；Shift+点击加入「待拆解」队列，稍后复盘不中断游玩"
        )
        clean_pitches = [str(x) for x in (match.pitches if match else []) if isinstance(x, (str, int))][:2]
        pitch_txt = f" [{'/'.join(clean_pitches)}]" if clean_pitches else ""
        freq_txt = f" {_frequency_hint(match.frequency)}" if (match and match.frequency) else ""
        phrase_tag = "语块 · " if self._showing_phrase else ""
        self.reading_label.setText(f"{phrase_tag}{reading}{pitch_txt}{freq_txt}")
        self.pitch_widget.set_pitch(
            reading=reading or lemma,
            pitches=(match.pitches if match else []),
            dark_mode=(self._theme_name == "starlight"),
        )

        # 1 行精简活用／词性摘要（无多余跳转链接）
        self._lesson = lesson_for_token(token, preview=False) if not particle_info else None
        conj_parts: list[str] = []
        if particle_info is not None:
            conj_parts.append(f"助词 [{particle_info.level}] {particle_info.role}（{particle_info.formula}）")
        elif self._lesson is not None:
            form_title = FORMS[self._lesson.form][2] if self._lesson.expanded else FORMS[self._lesson.form][0]
            if self._lesson.expanded:
                conj_parts.append(f"口语缩约：{self._lesson.expanded} → {self._lesson.surface}（{form_title}）")
            else:
                conj_parts.append(f"{form_title}：{self._lesson.lemma} → {self._lesson.surface}")
            if self._lesson.rule:
                conj_parts.append(self._lesson.rule)
        else:
            if match and match.all_entries:
                pos_friendly = explain_pos_friendly(match.all_entries[0].pos)
                if pos_friendly:
                    conj_parts.append(pos_friendly)
            if match and match.reasons and token.surface != lemma:
                conj_parts.append(f"{token.surface} → {lemma}（{' → '.join(match.reasons)}）")

        if conj_parts:
            self.conj_label.setText(" · ".join(conj_parts))
            self.conj_label.show()
        else:
            self.conj_label.hide()

        # 片假名外来语英文原词标记 或 普通日语词的反向精简 EN 联动提示
        origins = (
            extract_loanword_origins(match.bilingual_entries, lemma, max_items=2)
            if (match and particle_info is None and is_katakana_loanword(lemma))
            else []
        )
        if origins:
            self.origin_label.setText("EN · " + " · ".join(origins))
            self.origin_label.show()
        elif self._en_hint_for_ja and particle_info is None:
            self.origin_label.setText(f"EN · {self._en_hint_for_ja}")
            self.origin_label.show()
        else:
            self.origin_label.hide()

        # 日语助词（Amber 空间逻辑图式）与高频日语实词均支持轻量 <0.5ms 认知联想图形！
        ja_zh_short = match.best_concise_meaning("bilingual", strict=True) if match else ""
        ja_pos_raw = match.all_entries[0].pos if (match and match.all_entries) else ""
        ja_graph = (
            build_japanese_memory_graph(
                lemma,
                reading,
                en_hint=self._en_hint_for_ja if not origins else "",
                assoc_tree=self._assoc_tree,
                particle_info=particle_info,
                zh_gloss=ja_zh_short,
                pos=ja_pos_raw,
            )
            if self._show_memory_graph
            else None
        )
        self.memory_graph.set_graph_data(ja_graph)

        self._clear_alts()
        has_alt_widgets = False
        if self._peek_return_state is not None:
            orig_tok = self._peek_return_state[0]
            back_lbl = orig_tok.lemma if orig_tok else "英文词"
            back_btn = QPushButton(f"← 返回 {back_lbl}")
            back_btn.setObjectName("AltChipBtn")
            back_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            back_btn.clicked.connect(self._restore_from_peek)
            self.alt_layout.addWidget(back_btn)
            has_alt_widgets = True
        if self._phrase_token is not None and self._single_token is not None:
            if self._showing_phrase:
                sw = QPushButton(f"独立词：{self._single_token.surface}")
                sw.setObjectName("AltChipBtn")
                sw.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                sw.clicked.connect(lambda _c=False: self._toggle_phrase_mode(False))
            else:
                sw = QPushButton(f"语块：{self._phrase_token.surface}")
                sw.setObjectName("AltChipBtn")
                sw.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                sw.clicked.connect(lambda _c=False: self._toggle_phrase_mode(True))
            self.alt_layout.addWidget(sw)
            has_alt_widgets = True

        if match and match.alt_matches and particle_info is None:
            lbl = QLabel("其他：")
            lbl.setStyleSheet(f"font-size: 11.5px; color: {p.text_secondary}; background: transparent;")
            self.alt_layout.addWidget(lbl)
            for alt in match.alt_matches[:3]:
                b = QPushButton(alt.lemma)
                b.setObjectName("AltChipBtn")
                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                b.setToolTip(alt.lemma + "（" + alt.reading + "）")
                b.clicked.connect(lambda _c=False, a=alt: self._swap_alt(a))
                self.alt_layout.addWidget(b)
            has_alt_widgets = True
        if has_alt_widgets:
            self.alt_bar.show()

        parts: list[str] = []
        ctx_meaning, ctx_basis, ctx_usage, ctx_contrast = analyze_lookup_context(
            token, sentence, translation, tokens=self._sentence_tokens
        )
        if particle_info is not None:
            parts.append(ctx_usage or particle_info.meaning)
        elif match:
            kind = dict_preference
            by_lang = match.senses_by_language(max_per_lang=3)
            base = match.best_concise_meaning(kind, strict=True)
            if kind == "monolingual":
                if by_lang["ja"]:
                    parts.append(by_lang["ja"][0].text)
                elif base:
                    parts.append(base)
                else:
                    fb = ctx_meaning or (by_lang["zh"][0].text if by_lang["zh"] else (by_lang["en"][0].text if by_lang["en"] else ""))
                    if fb:
                        parts.append(fb)
            else:
                if ctx_basis:
                    parts.append(f"【{ctx_basis}】")
                has_zh_meaning = bool(by_lang["zh"]) or context_gloss_is_chinese(ctx_meaning)
                if has_zh_meaning:
                    parts.append(ctx_meaning or by_lang["zh"][0].text)
                elif by_lang["en"]:
                    parts.append(ctx_meaning or by_lang["en"][0].text)
                elif by_lang["ja"]:
                    parts.append(by_lang["ja"][0].text)
                elif base:
                    parts.append(base)
            if ctx_usage:
                parts.append(ctx_usage.split("\n")[-1] if self._lesson else ctx_usage)
            elif ctx_contrast:
                parts.append(ctx_contrast)
        else:
            if ctx_basis:
                parts.append(f"【{ctx_basis}】")
            parts.extend(text for text in (ctx_meaning, ctx_usage, ctx_contrast) if text)
        if not any(parts):
            parts.append("词典暂无此词条，可直接收录原句或复制提问。")

        self.def_label.setText("\n".join(parts))
        self.def_label.adjustSize()
        want_scroll_h = min(150, max(54, self.def_label.sizeHint().height() + 10))
        self._definition_scroll.setMinimumHeight(want_scroll_h)
        self.mine_btn.setText("追加例句" if already_known else "一键收录")
        self.adjustSize()
        if show:
            self.show()
