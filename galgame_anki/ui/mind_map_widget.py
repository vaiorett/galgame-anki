"""交互式日语底层逻辑思维导图画布（纯离线 PySide6 QGraphicsView + 护眼浅/深双主题）。

将 Amber.L 六阶 26 关、跨分支因果前置/解锁依赖、173 条 N5→N1 句型、96 节日本官方课程、
37 份离线速查主题与当前动画/Galgame 实战台词全部关联到一张可缩放、可拖拽、可点选的逻辑总图。
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.core.mind_map import (
    MindMapEdge,
    MindMapGraph,
    MindMapNode,
    NodeLogicalProfile,
    SentenceSpotlight,
    build_mind_map_graph,
    build_node_profile,
    concepts_for_sentence,
    lineage_sets,
)
from galgame_anki.core.study_map import AMBER_STAGES, CONCEPTS, next_concept_after
from galgame_anki.ui.theme import get_palette

if TYPE_CHECKING:
    from galgame_anki.core.grammar_engine import OfflineGrammarEngine
    from galgame_anki.core.learning_progress import LearningProgressStore
    from galgame_anki.core.sentence_store import SentenceRecord


# 节点卡片尺寸（与 core/mind_map.py 中的坐标严格匹配，留足防碰撞间距）
_CARD_SIZES: dict[str, tuple[float, float]] = {
    "root": (196.0, 76.0),
    "stage": (176.0, 58.0),
    "concept": (196.0, 56.0),
}

_CIRCLED_NUMS = ("", "①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨")


def _branch_colors(theme_name: str) -> dict[str, tuple[str, str]]:
    """返回 (边框/强调色, 卡片填充底色) —— 遵循低眩光护眼暖纸/炭岩双色板。"""
    if theme_name == "starlight":
        return {
            "root": ("#c98b99", "#2f252b"),
            "stage0": ("#b697c0", "#2a2531"),
            "stage1": ("#c98b99", "#2f252b"),
            "stage2": ("#7db59b", "#22302b"),
            "stage3": ("#90a9cc", "#232a36"),
            "stage4": ("#d5b071", "#312b20"),
            "stage5": ("#ce937e", "#312622"),
        }
    return {
        "root": ("#9c5a69", "#f5eaed"),
        "stage0": ("#83658a", "#f2ecf4"),
        "stage1": ("#9c5a69", "#f6ebee"),
        "stage2": ("#3d7862", "#e8f2ed"),
        "stage3": ("#526c91", "#eaf0f7"),
        "stage4": ("#9a6e30", "#f6efe2"),
        "stage5": ("#9f614b", "#f6ebe6"),
    }


def _canvas_tokens(theme_name: str) -> dict[str, str]:
    if theme_name == "starlight":
        return {
            "canvas_bg": "#1b1e24",
            "grid_dot": "#292e38",
            "card_bg": "#252a33",
            "card_done_bg": "#22312b",
            "text_main": "#e6e2d8",
            "text_sub": "#a8a296",
            "text_muted": "#7d7970",
            "tree_edge": "#4c5466",
            "causal_idle": "#3a404f",
            "prereq_edge": "#75b8ad",
            "unlock_edge": "#dfb56e",
            "selected_ring": "#d89aa8",
            "spotlight_ring": "#e0b46c",
            "badge_bg": "#20242c",
            "done_accent": "#7db59b",
            "current_accent": "#d89aa8",
        }
    return {
        "canvas_bg": "#f3efe6",
        "grid_dot": "#dfd8ca",
        "card_bg": "#faf7f0",
        "card_done_bg": "#e9f2ec",
        "text_main": "#2d2a26",
        "text_sub": "#5b554c",
        "text_muted": "#827a6e",
        "tree_edge": "#bfb7a8",
        "causal_idle": "#d5cdbe",
        "prereq_edge": "#34786e",
        "unlock_edge": "#b2762a",
        "selected_ring": "#9c5a69",
        "spotlight_ring": "#9c5a69",
        "badge_bg": "#faf7f0",
        "done_accent": "#35735d",
        "current_accent": "#9c5a69",
    }


class _MindMapNodeItem(QGraphicsItem):
    """自定义护眼圆角思维导图节点卡片（事件驱动重绘，零定时器开销）。"""

    def __init__(
        self,
        node: MindMapNode,
        theme_name: str,
        on_click,
        on_double_click,
    ) -> None:
        super().__init__()
        self.node = node
        self._theme_name = theme_name
        self._on_click = on_click
        self._on_double_click = on_double_click
        self._w, self._h = _CARD_SIZES.get(node.kind, (194.0, 56.0))
        self._hovered = False
        self._role = "normal"  # "normal" | "selected" | "prereq" | "unlock" | "spotlight" | "dim"
        self._spotlight_order = 0

        self.setPos(node.x, node.y)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setZValue(15.0 if node.kind == "root" else (12.0 if node.kind == "stage" else 10.0))
        self.setToolTip(self._build_tooltip())

    def _build_tooltip(self) -> str:
        if self.node.kind == "root":
            return f"{self.node.full_title}\n点击重置为全景逻辑视图"
        if self.node.kind == "stage":
            st = next((s for s in AMBER_STAGES if s.stage_id == self.node.node_id), None)
            mindset = st.mindset if st else ""
            return f"{self.node.full_title}\n{mindset}\n点击聚焦此阶段节点"
        c = CONCEPTS.get(self.node.node_id)
        rule = c.rule if c else ""
        return f"{self.node.full_title}\n{rule}\n单击查看逻辑关联 · 双击进入 3 分钟微课"

    def set_visual_state(self, role: str, spotlight_order: int = 0) -> None:
        self._role = role
        self._spotlight_order = spotlight_order
        self.setOpacity(0.34 if role == "dim" else 1.0)
        base_z = 15.0 if self.node.kind == "root" else (12.0 if self.node.kind == "stage" else 10.0)
        if role in ("selected", "spotlight"):
            self.setZValue(base_z + 8.0)
        elif role in ("prereq", "unlock"):
            self.setZValue(base_z + 4.0)
        else:
            self.setZValue(base_z)
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-self._w / 2.0 - 10.0, -self._h / 2.0 - 12.0, self._w + 22.0, self._h + 22.0)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: ARG002
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ct = _canvas_tokens(self._theme_name)
        b_accent_hex, b_fill_hex = _branch_colors(self._theme_name).get(
            self.node.color_key, ("#9c5a69", ct["card_bg"])
        )
        accent = QColor(b_accent_hex)
        rect = QRectF(-self._w / 2.0, -self._h / 2.0, self._w, self._h)
        radius = 14.0 if self.node.kind == "root" else (11.0 if self.node.kind == "stage" else 9.0)

        # 1. 决定背景填充色与边框强调
        if self.node.kind in ("root", "stage"):
            fill_col = QColor(b_fill_hex)
        elif self.node.status == "done":
            fill_col = QColor(ct["card_done_bg"])
        else:
            fill_col = QColor(ct["card_bg"])

        if self._role == "selected":
            border_col = QColor(ct["selected_ring"])
            border_w = 2.6
        elif self._role == "spotlight":
            border_col = QColor(ct["spotlight_ring"])
            border_w = 2.4
        elif self._role == "prereq":
            border_col = QColor(ct["prereq_edge"])
            border_w = 2.0
        elif self._role == "unlock":
            border_col = QColor(ct["unlock_edge"])
            border_w = 2.0
        elif self._hovered:
            border_col = accent
            border_w = 1.9
        elif self.node.status == "current" and self.node.kind == "concept":
            border_col = QColor(ct["current_accent"])
            border_w = 1.8
        else:
            border_col = QColor(accent)
            border_col.setAlpha(135 if self.node.kind == "concept" else 185)
            border_w = 1.25

        # 柔和光晕（仅在选中 / 聚光灯 / 推荐下一步时绘制，保持清爽护眼）
        if self._role in ("selected", "spotlight"):
            glow = QColor(border_col)
            glow.setAlpha(42)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawRoundedRect(rect.adjusted(-4.0, -4.0, 4.0, 4.0), radius + 3.0, radius + 3.0)

        # 卡片主体
        painter.setBrush(QBrush(fill_col))
        painter.setPen(QPen(border_col, border_w))
        painter.drawRoundedRect(rect, radius, radius)

        # 左侧语义色条（概念卡片专用，一眼识别所属 Stage 分支）
        if self.node.kind == "concept":
            clip = QPainterPath()
            clip.addRoundedRect(rect, radius, radius)
            painter.save()
            painter.setClipPath(clip)
            bar_col = QColor(ct["done_accent"]) if self.node.status == "done" else accent
            painter.fillRect(QRectF(rect.left(), rect.top(), 4.5, rect.height()), bar_col)
            painter.restore()

        # 2. 绘制标题与副标题（全局严格保持字重 <= 500）
        if self.node.kind == "root":
            title_font = QFont("Noto Sans CJK SC", 12, QFont.Weight.Medium)
            sub_font = QFont("Noto Sans CJK SC", 8, QFont.Weight.Normal)
            painter.setFont(title_font)
            painter.setPen(QColor(ct["text_main"]))
            painter.drawText(
                QRectF(rect.left() + 8, rect.top() + 12, rect.width() - 16, 26),
                Qt.AlignmentFlag.AlignCenter,
                self.node.title,
            )
            painter.setFont(sub_font)
            painter.setPen(QColor(ct["text_sub"]))
            painter.drawText(
                QRectF(rect.left() + 8, rect.top() + 42, rect.width() - 16, 22),
                Qt.AlignmentFlag.AlignCenter,
                self.node.subtitle,
            )
        elif self.node.kind == "stage":
            title_font = QFont("Noto Sans CJK SC", 10, QFont.Weight.Medium)
            sub_font = QFont("Noto Sans CJK SC", 8, QFont.Weight.Normal)
            painter.setFont(title_font)
            painter.setPen(QColor(ct["text_main"]))
            painter.drawText(
                QRectF(rect.left() + 10, rect.top() + 9, rect.width() - 20, 22),
                Qt.AlignmentFlag.AlignCenter,
                self.node.title,
            )
            painter.setFont(sub_font)
            painter.setPen(QColor(ct["text_sub"]))
            painter.drawText(
                QRectF(rect.left() + 10, rect.top() + 33, rect.width() - 20, 18),
                Qt.AlignmentFlag.AlignCenter,
                self.node.subtitle,
            )
        else:
            # 概念卡片：状态符号 + 标题（上行）+ 句型/课程统计（下行）
            status_mark = "✓" if self.node.status == "done" else ("●" if self.node.status == "current" else "○")
            mark_col = (
                QColor(ct["done_accent"])
                if self.node.status == "done"
                else (QColor(ct["current_accent"]) if self.node.status == "current" else QColor(ct["text_muted"]))
            )
            title_font = QFont("Noto Sans CJK SC", 9, QFont.Weight.Medium)
            sub_font = QFont("Noto Sans CJK SC", 8, QFont.Weight.Normal)

            painter.setFont(title_font)
            painter.setPen(mark_col)
            painter.drawText(
                QRectF(rect.left() + 10, rect.top() + 8, 16, 20),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                status_mark,
            )
            painter.setPen(QColor(ct["text_main"]))
            painter.drawText(
                QRectF(rect.left() + 26, rect.top() + 8, rect.width() - 34, 20),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self.node.title,
            )

            painter.setFont(sub_font)
            painter.setPen(QColor(ct["text_sub"]))
            painter.drawText(
                QRectF(rect.left() + 26, rect.top() + 31, rect.width() - 34, 18),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self.node.subtitle,
            )

        # 3. 句型聚光灯顺序徽章（①②③...）或依赖方向角标（← 前置 / → 解锁）
        if self._spotlight_order > 0:
            badge_r = 11.0
            bx = rect.right() - 4.0
            by = rect.top() + 3.0
            painter.setPen(QPen(QColor(ct["canvas_bg"]), 1.6))
            painter.setBrush(QBrush(QColor(ct["spotlight_ring"])))
            painter.drawEllipse(QPointF(bx, by), badge_r, badge_r)
            painter.setFont(QFont("Noto Sans CJK SC", 8, QFont.Weight.Medium))
            painter.setPen(QColor("#fdfbf7" if self._theme_name != "starlight" else "#1b1e24"))
            num_txt = str(self._spotlight_order)
            painter.drawText(
                QRectF(bx - badge_r, by - badge_r, badge_r * 2.0, badge_r * 2.0),
                Qt.AlignmentFlag.AlignCenter,
                num_txt,
            )
        elif self._role in ("prereq", "unlock") and self.node.kind == "concept":
            tag_txt = "前置" if self._role == "prereq" else "解锁"
            tag_col = QColor(ct["prereq_edge"] if self._role == "prereq" else ct["unlock_edge"])
            tag_rect = QRectF(rect.right() - 38.0, rect.top() - 9.0, 34.0, 17.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(tag_col))
            painter.drawRoundedRect(tag_rect, 6.0, 6.0)
            painter.setFont(QFont("Noto Sans CJK SC", 7, QFont.Weight.Medium))
            painter.setPen(QColor("#fdfbf7" if self._theme_name != "starlight" else "#1b1e24"))
            painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag_txt)

    def hoverEnterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_click(self.node.node_id)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_double_click(self.node.node_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _MindMapGraphicsView(QGraphicsView):
    """支持拖拽平移、滚轮缩放与护眼微点网格背景的轻量级画布视图。"""

    zoom_changed = Signal(int)  # percentage

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self._theme_name = "sakura"
        self._zoom = 1.0
        self._user_zoomed = False
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def set_theme_name(self, theme_name: str) -> None:
        self._theme_name = theme_name
        ct = _canvas_tokens(theme_name)
        self.setBackgroundBrush(QBrush(QColor(ct["canvas_bg"])))
        self.viewport().update()

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:  # noqa: N802
        super().drawBackground(painter, rect)
        ct = _canvas_tokens(self._theme_name)
        step = 32
        left = int(math.floor(rect.left() / step) * step)
        top = int(math.floor(rect.top() / step) * step)
        right = int(math.ceil(rect.right()))
        bottom = int(math.ceil(rect.bottom()))
        painter.setPen(QPen(QColor(ct["grid_dot"]), 1.3))
        pts: list[QPointF] = []
        for x in range(left, right + 1, step):
            for y in range(top, bottom + 1, step):
                pts.append(QPointF(float(x), float(y)))
        if pts:
            painter.drawPoints(QPolygonF(pts))

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            super().wheelEvent(event)
            return
        factor = 1.12 if delta > 0 else 1.0 / 1.12
        self._apply_zoom_factor(factor)
        event.accept()

    def _apply_zoom_factor(self, factor: float) -> None:
        target = max(0.42, min(1.90, self._zoom * factor))
        actual = target / self._zoom
        self._zoom = target
        self._user_zoomed = True
        self.scale(actual, actual)
        self.zoom_changed.emit(int(round(self._zoom * 100)))

    def zoom_in(self) -> None:
        self._apply_zoom_factor(1.16)

    def zoom_out(self) -> None:
        self._apply_zoom_factor(1.0 / 1.16)

    def reset_zoom_100(self) -> None:
        self.resetTransform()
        self._zoom = 1.0
        self._user_zoomed = True
        self.zoom_changed.emit(100)

    def fit_entire_graph(self) -> None:
        bounds = self.scene().itemsBoundingRect()
        if bounds.isEmpty():
            return
        self.resetTransform()
        self.fitInView(bounds.adjusted(-36.0, -32.0, 36.0, 32.0), Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom = self.transform().m11()
        self._user_zoomed = False
        self.zoom_changed.emit(int(round(self._zoom * 100)))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._user_zoomed:
            self.fit_entire_graph()


class LogicalMindMapWidget(QWidget):
    """完整交互式逻辑思维导图主页面（顶部筛选栏 + 中心画布 + 右侧逻辑关联详情抽屉）。"""

    open_micro_lesson_requested = Signal(str)    # concept_key
    open_pattern_requested = Signal(str)         # pattern_id
    open_course_requested = Signal(str)          # lesson_id
    open_reference_requested = Signal(str)       # topic_key
    concept_progress_changed = Signal()

    def __init__(
        self,
        progress_store: LearningProgressStore,
        grammar: OfflineGrammarEngine,
        theme_name: str = "sakura",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.progress_store = progress_store
        self.grammar = grammar
        self.theme_name = theme_name

        self._filter_mode: str = "all"  # "all" | "sentence" | "recommended" | "todo"
        self._search_query: str = ""
        self._live_record: SentenceRecord | None = None
        self._spotlight: SentenceSpotlight = SentenceSpotlight("", (), {}, "")
        self._graph: MindMapGraph | None = None
        self._selected_id: str = ""

        self._node_items: dict[str, _MindMapNodeItem] = {}
        self._edge_items: list[tuple[MindMapEdge, QGraphicsPathItem]] = []
        self._overlay_items: list[QGraphicsItem] = []

        self._build_ui()
        self.refresh_graph(select_default=True)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # === 1. 顶部精简控制条 ===
        self.toolbar = QFrame()
        self.toolbar.setObjectName("MindMapToolbar")
        tb = QHBoxLayout(self.toolbar)
        tb.setContentsMargins(12, 7, 12, 7)
        tb.setSpacing(6)

        self.mode_buttons: dict[str, QPushButton] = {}
        for mode_id, label, tip in (
            ("all", "全景逻辑导图", "查看 6 阶 26 关完整逻辑结构；点击任意节点查看前后因果关联"),
            ("sentence", "✨ 高亮当前台词", "将当前动画/Galgame 台词实时投射到命中的思维导图节点上"),
            ("recommended", "从零推荐路径", "高亮从 Stage 0 → Stage 5 的系统通关顺序与下一步节点"),
            ("todo", "只看未过关", "柔化已过关节点，清晰聚焦待掌握的知识盲区"),
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, m=mode_id: self.set_filter_mode(m))
            self.mode_buttons[mode_id] = btn
            tb.addWidget(btn)

        tb.addSpacing(4)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索概念 / 助词 / 句型…")
        self.search_edit.setFixedWidth(185)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search_changed)
        tb.addWidget(self.search_edit)

        tb.addStretch()

        self.legend_label = QLabel("┄┄ 前置依赖   ─── 解锁衍生   ✓ 已过关")
        tb.addWidget(self.legend_label)

        tb.addSpacing(6)

        self.zoom_out_btn = QPushButton("−")
        self.zoom_out_btn.setFixedWidth(32)
        self.zoom_out_btn.setToolTip("缩小画布")
        self.zoom_out_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_out_btn.clicked.connect(lambda: self.view.zoom_out())
        tb.addWidget(self.zoom_out_btn)

        self.zoom_pct_btn = QPushButton("100%")
        self.zoom_pct_btn.setFixedWidth(54)
        self.zoom_pct_btn.setToolTip("重置为 100% 原始缩放")
        self.zoom_pct_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_pct_btn.clicked.connect(lambda: self.view.reset_zoom_100())
        tb.addWidget(self.zoom_pct_btn)

        self.zoom_in_btn = QPushButton("+")
        self.zoom_in_btn.setFixedWidth(32)
        self.zoom_in_btn.setToolTip("放大画布")
        self.zoom_in_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_in_btn.clicked.connect(lambda: self.view.zoom_in())
        tb.addWidget(self.zoom_in_btn)

        self.fit_btn = QPushButton("适应窗口")
        self.fit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fit_btn.setToolTip("自动缩放完整显示全部 6 阶导图")
        self.fit_btn.clicked.connect(lambda: self.view.fit_entire_graph())
        tb.addWidget(self.fit_btn)

        root.addWidget(self.toolbar)

        # === 1.5 当前台词聚光灯提示条（仅在「✨ 高亮当前台词」模式下出现） ===
        self.spotlight_banner = QFrame()
        self.spotlight_banner.setObjectName("MindMapSpotlightBanner")
        sb_lay = QHBoxLayout(self.spotlight_banner)
        sb_lay.setContentsMargins(14, 6, 14, 6)
        sb_lay.setSpacing(8)
        self.spotlight_tag = QLabel("当前台词映射")
        sb_lay.addWidget(self.spotlight_tag)
        self.spotlight_text = QLabel("")
        self.spotlight_text.setWordWrap(True)
        sb_lay.addWidget(self.spotlight_text, 1)
        self.spotlight_banner.hide()
        root.addWidget(self.spotlight_banner)

        # === 2. 中间主体：左画布 ＋ 右逻辑关联详情抽屉 ===
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.scene = QGraphicsScene(self)
        self.view = _MindMapGraphicsView(self.scene, self)
        self.view.zoom_changed.connect(lambda pct: self.zoom_pct_btn.setText(f"{pct}%"))
        body.addWidget(self.view, 1)

        # 右侧固定 342px 逻辑详情抽屉
        self.inspector = QFrame()
        self.inspector.setObjectName("MindMapInspector")
        self.inspector.setFixedWidth(342)
        ins_outer = QVBoxLayout(self.inspector)
        ins_outer.setContentsMargins(0, 0, 0, 0)
        ins_outer.setSpacing(0)

        self.ins_scroll = QScrollArea()
        self.ins_scroll.setWidgetResizable(True)
        self.ins_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.ins_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.ins_scroll.viewport().setObjectName("MindMapInspectorViewport")

        self.ins_content = QWidget()
        self.ins_content.setObjectName("MindMapInspectorContent")
        self.ins_layout = QVBoxLayout(self.ins_content)
        self.ins_layout.setContentsMargins(14, 12, 14, 12)
        self.ins_layout.setSpacing(10)
        self.ins_scroll.setWidget(self.ins_content)
        ins_outer.addWidget(self.ins_scroll, 1)

        # 底部常驻行动栏（永远一键可达，无需滚动寻找）
        self.ins_footer = QFrame()
        self.ins_footer.setObjectName("MindMapInspectorFooter")
        fl = QVBoxLayout(self.ins_footer)
        fl.setContentsMargins(12, 9, 12, 10)
        fl.setSpacing(6)

        self.start_lesson_btn = QPushButton("▶  开始 3 分钟微课（测验＋实验）")
        self.start_lesson_btn.setObjectName("PrimaryBtn")
        self.start_lesson_btn.setMinimumHeight(36)
        self.start_lesson_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_lesson_btn.clicked.connect(self._on_start_micro_lesson_clicked)
        fl.addWidget(self.start_lesson_btn)

        self.mark_done_btn = QPushButton("✓ 标记过关并前往下一关 →")
        self.mark_done_btn.setMinimumHeight(31)
        self.mark_done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mark_done_btn.clicked.connect(self._on_mark_done_clicked)
        fl.addWidget(self.mark_done_btn)

        ins_outer.addWidget(self.ins_footer)
        body.addWidget(self.inspector)
        root.addLayout(body, 1)

        self._apply_chrome_theme()

    # ------------------------------------------------------------------
    # 公共接口（供 MainWindow 同步主题、当前台词、学习进度与定向聚焦）
    # ------------------------------------------------------------------

    def set_theme_name(self, theme_name: str) -> None:
        if theme_name == self.theme_name and self._graph is not None:
            return
        self.theme_name = theme_name
        self._apply_chrome_theme()
        if self._graph is None:
            self.refresh_graph(select_default=False)
            return
        self._rebuild_scene()
        self._update_mode_buttons()
        self._update_spotlight_banner()
        self._apply_visual_highlights()
        self._populate_inspector()

    def set_live_record(self, record: SentenceRecord | None) -> None:
        self._live_record = record
        self._spotlight = concepts_for_sentence(record, self.grammar)
        self._update_spotlight_banner()
        if self._filter_mode == "sentence":
            if self._spotlight.primary_concept:
                self._selected_id = self._spotlight.primary_concept
            self._apply_visual_highlights()
            self._populate_inspector()

    def focus_concept(self, concept_key: str, *, mode: str | None = None) -> None:
        if mode is not None:
            self._filter_mode = mode
            self._update_mode_buttons()
            self._update_spotlight_banner()
        if concept_key in CONCEPTS:
            self._selected_id = concept_key
            self._apply_visual_highlights()
            self._populate_inspector()
            item = self._node_items.get(concept_key)
            if item is not None:
                self.view.ensureVisible(item, 60, 60)

    def set_filter_mode(self, mode: str) -> None:
        if mode not in self.mode_buttons:
            mode = "all"
        self._filter_mode = mode
        self._update_mode_buttons()
        self._update_spotlight_banner()
        if mode == "sentence" and self._spotlight.primary_concept:
            self._selected_id = self._spotlight.primary_concept
        elif mode == "recommended" and self._graph is not None:
            self._selected_id = self._graph.recommended_key
        self._apply_visual_highlights()
        self._populate_inspector()

    def refresh_graph(self, *, select_default: bool = False) -> None:
        completed = self.progress_store.get_completed_concepts()
        self._graph = build_mind_map_graph(
            completed=completed,
            grammar=self.grammar,
            progress_store=self.progress_store,
        )
        if select_default or not self._selected_id or self._selected_id not in self._graph.nodes:
            self._selected_id = self._graph.recommended_key

        self._rebuild_scene()
        self._update_mode_buttons()
        self._update_spotlight_banner()
        self._apply_visual_highlights()
        self._populate_inspector()
        self.view.fit_entire_graph()

    # ------------------------------------------------------------------
    # 场景构建与曲线绘制
    # ------------------------------------------------------------------

    def _rebuild_scene(self) -> None:
        self.scene.clear()
        self._node_items.clear()
        self._edge_items.clear()
        self._overlay_items.clear()
        if self._graph is None:
            return

        ct = _canvas_tokens(self.theme_name)
        b_colors = _branch_colors(self.theme_name)
        self.view.set_theme_name(self.theme_name)

        # 1. 先画所有结构树边（柔和贝塞尔曲线）与休闲状态的因果引导弧线
        for edge in self._graph.edges:
            src_node = self._graph.nodes.get(edge.source)
            dst_node = self._graph.nodes.get(edge.target)
            if src_node is None or dst_node is None:
                continue
            path = self._build_edge_path(src_node, dst_node, edge)
            item = QGraphicsPathItem(path)
            if edge.kind == "tree":
                accent_hex, _ = b_colors.get(dst_node.color_key, (ct["tree_edge"], ""))
                col = QColor(accent_hex)
                col.setAlpha(128 if src_node.kind == "root" else 108)
                pen = QPen(col, 2.1 if src_node.kind == "root" else 1.5)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                item.setPen(pen)
                item.setZValue(2.0)
            else:
                col = QColor(ct["causal_idle"])
                col.setAlpha(68 if edge.cross_branch else 42)
                pen = QPen(col, 1.0, Qt.PenStyle.DotLine)
                item.setPen(pen)
                item.setZValue(1.0)
            self.scene.addItem(item)
            self._edge_items.append((edge, item))

        # 2. 绘制全部 1 + 6 + 26 = 33 个可交互节点卡片
        for node_id, node in self._graph.nodes.items():
            card = _MindMapNodeItem(
                node=node,
                theme_name=self.theme_name,
                on_click=self._on_node_clicked,
                on_double_click=self._on_node_double_clicked,
            )
            self.scene.addItem(card)
            self._node_items[node_id] = card

        bounds = self.scene.itemsBoundingRect().adjusted(-64.0, -54.0, 64.0, 54.0)
        self.scene.setSceneRect(bounds)

    def _edge_anchor_points(
        self,
        src: MindMapNode,
        dst: MindMapNode,
        edge: MindMapEdge,
    ) -> tuple[QPointF, QPointF]:
        sw, sh = _CARD_SIZES.get(src.kind, (194.0, 56.0))
        dw, dh = _CARD_SIZES.get(dst.kind, (194.0, 56.0))
        if edge.kind == "tree":
            if dst.x < src.x:
                return QPointF(src.x - sw / 2.0, src.y), QPointF(dst.x + dw / 2.0, dst.y)
            return QPointF(src.x + sw / 2.0, src.y), QPointF(dst.x - dw / 2.0, dst.y)

        # 因果依赖边：依相对位置选最干净的出入锚点，避免穿过卡片文字
        dx = dst.x - src.x
        dy = dst.y - src.y
        if abs(dx) > 120.0:
            if dx > 0:
                return QPointF(src.x + sw / 2.0, src.y), QPointF(dst.x - dw / 2.0, dst.y)
            return QPointF(src.x - sw / 2.0, src.y), QPointF(dst.x + dw / 2.0, dst.y)
        if dy >= 0:
            return QPointF(src.x, src.y + sh / 2.0), QPointF(dst.x, dst.y - dh / 2.0)
        return QPointF(src.x, src.y - sh / 2.0), QPointF(dst.x, dst.y + dh / 2.0)

    def _build_edge_path(
        self,
        src: MindMapNode,
        dst: MindMapNode,
        edge: MindMapEdge,
    ) -> QPainterPath:
        p1, p2 = self._edge_anchor_points(src, dst, edge)
        path = QPainterPath(p1)
        if edge.kind == "tree":
            mid_x = (p1.x() + p2.x()) / 2.0
            path.cubicTo(QPointF(mid_x, p1.y()), QPointF(mid_x, p2.y()), p2)
            return path

        # 因果连线用优雅大弧度绕开中间 Stage Hub
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        if edge.cross_branch and abs(dx) > 400.0:
            # 跨越左右半区：上下轻度抛物弧，避开中心 Root 卡片
            mid_y = (p1.y() + p2.y()) / 2.0
            bend = -92.0 if mid_y < 520.0 else 92.0
            c1 = QPointF(p1.x() + dx * 0.30, p1.y() + bend)
            c2 = QPointF(p1.x() + dx * 0.70, p2.y() + bend)
            path.cubicTo(c1, c2, p2)
        elif abs(dy) < 40.0 and abs(dx) < 120.0:
            # 紧邻水平因果（如 pair → state）：向上轻拱，让中点原因徽章浮在卡片上方空白处
            arch = -52.0
            c1 = QPointF(p1.x() + dx * 0.20, p1.y() + arch)
            c2 = QPointF(p2.x() - dx * 0.20, p2.y() + arch)
            path.cubicTo(c1, c2, p2)
        elif abs(dx) < 80.0:
            # 同列上下因果：向外侧拱起，绝不压在相邻卡片上
            side_bend = -72.0 if src.side == "left" else 72.0
            c1 = QPointF(p1.x() + side_bend, p1.y() + dy * 0.25)
            c2 = QPointF(p2.x() + side_bend, p2.y() - dy * 0.25)
            path.cubicTo(c1, c2, p2)
        else:
            c1 = QPointF(p1.x() + dx * 0.45, p1.y())
            c2 = QPointF(p2.x() - dx * 0.45, p2.y())
            path.cubicTo(c1, c2, p2)
        return path

    def _clear_overlays(self) -> None:
        for item in self._overlay_items:
            if item.scene() is self.scene:
                self.scene.removeItem(item)
        self._overlay_items.clear()

    def _add_active_causal_overlay(
        self,
        edge: MindMapEdge,
        color_hex: str,
        *,
        dashed: bool,
    ) -> None:
        if self._graph is None:
            return
        src = self._graph.nodes.get(edge.source)
        dst = self._graph.nodes.get(edge.target)
        if src is None or dst is None:
            return
        path = self._build_edge_path(src, dst, edge)
        col = QColor(color_hex)

        # 1. 高亮贝塞尔曲线（置顶于背景边之上）
        line = QGraphicsPathItem(path)
        pen = QPen(col, 2.3, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine)
        if dashed:
            pen.setDashPattern([6.0, 4.0])
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        line.setPen(pen)
        line.setZValue(22.0)
        self.scene.addItem(line)
        self._overlay_items.append(line)

        # 2. 终点小箭头（清晰指明因果流向：前置 → 目标）
        tip = path.pointAtPercent(0.995)
        tail = path.pointAtPercent(0.94)
        angle = math.atan2(tip.y() - tail.y(), tip.x() - tail.x())
        a_len = 9.0
        p_left = QPointF(tip.x() - a_len * math.cos(angle - 0.42), tip.y() - a_len * math.sin(angle - 0.42))
        p_right = QPointF(tip.x() - a_len * math.cos(angle + 0.42), tip.y() - a_len * math.sin(angle + 0.42))
        arrow_path = QPainterPath(tip)
        arrow_path.lineTo(p_left)
        arrow_path.lineTo(p_right)
        arrow_path.closeSubpath()
        arrow_item = QGraphicsPathItem(arrow_path)
        arrow_item.setBrush(QBrush(col))
        arrow_item.setPen(Qt.PenStyle.NoPen)
        arrow_item.setZValue(24.0)
        self.scene.addItem(arrow_item)
        self._overlay_items.append(arrow_item)

        # 3. 中点原因徽章（若有短标签，带底色外框绝不与曲线混糊）
        if edge.label:
            ct = _canvas_tokens(self.theme_name)
            mid = path.pointAtPercent(0.5)
            txt = QGraphicsSimpleTextItem(edge.label)
            txt.setFont(QFont("Noto Sans CJK SC", 7, QFont.Weight.Medium))
            txt.setBrush(QBrush(col))
            br = txt.boundingRect()
            pad_x, pad_y = 6.0, 2.5
            pill_rect = QRectF(
                mid.x() - br.width() / 2.0 - pad_x,
                mid.y() - br.height() / 2.0 - pad_y,
                br.width() + pad_x * 2.0,
                br.height() + pad_y * 2.0,
            )
            pill = QGraphicsRectItem(pill_rect)
            pill.setBrush(QBrush(QColor(ct["badge_bg"])))
            pill.setPen(QPen(col, 1.0))
            pill.setZValue(29.0)
            self.scene.addItem(pill)
            self._overlay_items.append(pill)

            txt.setPos(mid.x() - br.width() / 2.0, mid.y() - br.height() / 2.0)
            txt.setZValue(30.0)
            self.scene.addItem(txt)
            self._overlay_items.append(txt)

    # ------------------------------------------------------------------
    # 交互高亮状态机（4 种视图模式 + 搜索过滤 + 节点因果链聚焦）
    # ------------------------------------------------------------------

    def _matching_search_ids(self) -> set[str]:
        q = self._search_query.strip().lower()
        if not q or self._graph is None:
            return set()
        hits: set[str] = set()
        for key, c in CONCEPTS.items():
            blob = f"{key} {c.title} {c.rule} {c.first} {c.second} {c.contrast}".lower()
            if q in blob:
                hits.add(key)
        for pat in self.grammar.patterns:
            pblob = f"{pat.get('name', '')} {pat.get('formula', '')} {pat.get('meaning', '')}".lower()
            if q in pblob:
                from galgame_anki.core.mind_map import primary_concept_for_pattern

                hits.add(primary_concept_for_pattern(pat))
        return hits

    def _apply_visual_highlights(self) -> None:
        if self._graph is None:
            return
        self._clear_overlays()
        ct = _canvas_tokens(self.theme_name)

        # 搜索优先
        if self._search_query.strip():
            matches = self._matching_search_ids()
            for nid, item in self._node_items.items():
                if nid == "root":
                    item.set_visual_state("normal")
                elif nid in matches:
                    item.set_visual_state("selected" if nid == self._selected_id else "spotlight")
                else:
                    item.set_visual_state("dim")
            return

        # 模式 1：✨ 高亮当前台词
        if self._filter_mode == "sentence":
            hit_map = self._spotlight.concept_order
            hit_stages = {self._graph.nodes[k].stage_id for k in hit_map if k in self._graph.nodes}
            for nid, item in self._node_items.items():
                if nid == "root":
                    item.set_visual_state("normal")
                elif nid in hit_map:
                    role = "selected" if nid == self._selected_id else "spotlight"
                    item.set_visual_state(role, spotlight_order=hit_map[nid])
                elif nid in hit_stages:
                    item.set_visual_state("normal")
                else:
                    item.set_visual_state("dim" if hit_map else "normal")
            # 把命中节点之间的直接因果边点亮，一眼看懂这句话的逻辑链
            for edge in self._graph.edges:
                if edge.kind == "causal" and edge.source in hit_map and edge.target in hit_map:
                    self._add_active_causal_overlay(edge, ct["unlock_edge"], dashed=False)
            return

        # 模式 2：从零推荐路径
        if self._filter_mode == "recommended":
            rec = self._graph.recommended_key
            rec_stage = self._graph.nodes[rec].stage_id if rec in self._graph.nodes else ""
            up, dn = lineage_sets(self._graph, rec)
            for nid, item in self._node_items.items():
                if nid == "root" or item.node.kind == "stage":
                    item.set_visual_state("normal")
                elif nid == rec:
                    item.set_visual_state("selected")
                elif nid in up:
                    item.set_visual_state("prereq")
                elif nid in dn:
                    item.set_visual_state("unlock")
                elif item.node.stage_id == rec_stage:
                    item.set_visual_state("normal")
                else:
                    item.set_visual_state("dim")
            for edge in self._graph.edges:
                if edge.kind == "causal" and edge.target == rec:
                    self._add_active_causal_overlay(edge, ct["prereq_edge"], dashed=True)
                elif edge.kind == "causal" and edge.source == rec:
                    self._add_active_causal_overlay(edge, ct["unlock_edge"], dashed=False)
            return

        # 模式 3：只看未过关
        if self._filter_mode == "todo":
            for nid, item in self._node_items.items():
                if nid == "root" or item.node.kind == "stage":
                    item.set_visual_state("dim" if item.node.status == "done" else "normal")
                elif item.node.status == "done":
                    item.set_visual_state("dim")
                else:
                    item.set_visual_state("selected" if nid == self._selected_id else "normal")
            return

        # 模式 4：全景逻辑导图（点击任意节点点亮其前后因果链）
        sel = self._selected_id
        if not sel or sel == "root":
            for item in self._node_items.values():
                item.set_visual_state("normal")
            return

        if sel in self._graph.nodes and self._graph.nodes[sel].kind == "stage":
            for nid, item in self._node_items.items():
                if nid == "root" or nid == sel or item.node.stage_id == sel:
                    item.set_visual_state("selected" if nid == sel else "normal")
                else:
                    item.set_visual_state("dim")
            return

        if sel in CONCEPTS:
            direct_prereqs = {p for p, _r in self._graph.prereq_map.get(sel, ())}
            direct_unlocks = {u for u, _r in self._graph.unlock_map.get(sel, ())}
            all_up, all_dn = lineage_sets(self._graph, sel)
            sel_stage = self._graph.nodes[sel].stage_id
            active_stages = {sel_stage} | {
                self._graph.nodes[k].stage_id for k in (direct_prereqs | direct_unlocks) if k in self._graph.nodes
            }

            for nid, item in self._node_items.items():
                if nid == sel:
                    item.set_visual_state("selected")
                elif nid in direct_prereqs:
                    item.set_visual_state("prereq")
                elif nid in direct_unlocks:
                    item.set_visual_state("unlock")
                elif nid in all_up or nid in all_dn:
                    item.set_visual_state("normal")
                elif nid == "root" or nid in active_stages:
                    item.set_visual_state("normal")
                else:
                    item.set_visual_state("dim")

            # 绘制当前选中节点的直接前置（青绿虚线）与直接解锁（暖琥珀实线）箭头＋原因标签
            for edge in self._graph.edges:
                if edge.kind != "causal":
                    continue
                if edge.target == sel:
                    self._add_active_causal_overlay(edge, ct["prereq_edge"], dashed=True)
                elif edge.source == sel:
                    self._add_active_causal_overlay(edge, ct["unlock_edge"], dashed=False)

    # ------------------------------------------------------------------
    # 右侧逻辑关联详情抽屉
    # ------------------------------------------------------------------

    def _clear_layout(self, layout) -> None:
        while layout.count():
            child = layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()
            elif child.layout() is not None:
                self._clear_layout(child.layout())

    def _active_concept_key(self) -> str:
        if self._selected_id in CONCEPTS:
            return self._selected_id
        if self._graph is not None and self._selected_id in self._graph.nodes:
            node = self._graph.nodes[self._selected_id]
            if node.kind == "stage":
                st = next((s for s in AMBER_STAGES if s.stage_id == node.node_id), None)
                if st and st.concept_keys:
                    done = self.progress_store.get_completed_concepts()
                    return next((k for k in st.concept_keys if k not in done), st.concept_keys[0])
            return self._graph.recommended_key
        return "skeleton_mod"

    def _populate_inspector(self) -> None:
        # 每次切换节点重建独立容器挂载至 QScrollArea，彻底杜绝旧控件延迟销毁导致的文字重影与高度压扁
        fresh = QWidget()
        fresh.setObjectName("MindMapInspectorContent")
        fresh.setStyleSheet("QWidget#MindMapInspectorContent { background: transparent; border: none; }")
        lay = QVBoxLayout(fresh)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(8)
        lay.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.ins_content = fresh
        self.ins_layout = lay

        p = get_palette(self.theme_name)
        completed = self.progress_store.get_completed_concepts()
        key = self._active_concept_key()
        prof: NodeLogicalProfile | None = build_node_profile(
            key,
            completed=completed,
            grammar=self.grammar,
            progress_store=self.progress_store,
            graph=self._graph,
        )
        if prof is None:
            self.ins_scroll.setWidget(fresh)
            return

        def _clip(text: str, limit: int = 28) -> str:
            return text if len(text) <= limit else text[: limit - 1] + "…"

        def _make_link_btn(text: str, *, color: str, hover_border: str, hover_bg: str = "", weight: int = 400) -> QPushButton:
            b = QPushButton(text)
            b.setMinimumHeight(30)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            bg_h = hover_bg or p.bg_input
            b.setStyleSheet(
                f"QPushButton {{ text-align:left; background:{p.bg_card}; color:{color}; "
                f"border:1px solid {p.border}; border-radius:7px; padding:5px 10px; "
                f"font-size:12px; font-weight:{weight}; }}"
                f"QPushButton:hover {{ border-color:{hover_border}; background:{bg_h}; }}"
            )
            return b

        # 1. 顶部阶段胶囊 + 掌握状态
        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        st_pill = QLabel(f"Stage {prof.stage_order}")
        st_pill.setStyleSheet(
            f"background:{p.pill_info_bg}; color:{p.pill_info_fg}; border-radius:8px; "
            "padding:2px 8px; font-size:11px; font-weight:500;"
        )
        badge_row.addWidget(st_pill)

        status_txt = "✓ 已过关" if prof.completed else (
            "● 推荐下一步" if (self._graph and key == self._graph.recommended_key) else "待学习"
        )
        status_bg = p.pill_ok_bg if prof.completed else p.pill_warn_bg
        status_fg = p.pill_ok_fg if prof.completed else p.pill_warn_fg
        status_pill = QLabel(status_txt)
        status_pill.setStyleSheet(
            f"background:{status_bg}; color:{status_fg}; border-radius:8px; "
            "padding:2px 8px; font-size:11px; font-weight:500;"
        )
        badge_row.addWidget(status_pill)
        badge_row.addStretch()
        lay.addLayout(badge_row)

        # 2. 节点标题
        title_lbl = QLabel(prof.title)
        title_lbl.setWordWrap(True)
        title_lbl.setStyleSheet(f"font-size:15.5px; font-weight:500; color:{p.text_primary}; background:transparent;")
        lay.addWidget(title_lbl)

        # 2.5 若当前台词命中此节点，优先显示本句映射步骤
        if self._spotlight.sentence and key in self._spotlight.concept_order:
            step = next((s for s in self._spotlight.steps if s.concept_key == key), None)
            if step is not None:
                spot_card = QFrame()
                spot_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
                spot_card.setStyleSheet(
                    f"QFrame {{ background:{p.pill_warn_bg}; border:1px solid {p.accent_gold}; border-radius:8px; }}"
                )
                sl = QVBoxLayout(spot_card)
                sl.setContentsMargins(10, 8, 10, 8)
                sl.setSpacing(4)
                num_icon = _CIRCLED_NUMS[step.order] if step.order < len(_CIRCLED_NUMS) else f"#{step.order}"
                sh = QLabel(f"✨ 本句第 {num_icon} 步命中：{step.surface_hit}")
                sh.setWordWrap(True)
                sh.setStyleSheet(f"font-size:12px; font-weight:500; color:{p.pill_warn_fg}; background:transparent; border:none;")
                sd = QLabel(step.reason)
                sd.setWordWrap(True)
                sd.setStyleSheet(f"font-size:11.5px; color:{p.text_primary}; background:transparent; border:none;")
                sl.addWidget(sh)
                sl.addWidget(sd)
                lay.addWidget(spot_card)

        # 3. 核心底层思维框 + 最小对比句
        rule_card = QFrame()
        rule_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        rule_card.setStyleSheet(
            f"QFrame {{ background:{p.bg_card}; border:1px solid {p.border}; border-radius:9px; }}"
        )
        rl = QVBoxLayout(rule_card)
        rl.setContentsMargins(10, 9, 10, 9)
        rl.setSpacing(6)
        r_head = QLabel("Amber 底层逻辑")
        r_head.setStyleSheet(f"font-size:11px; font-weight:500; color:{p.accent_pink}; background:transparent; border:none;")
        r_body = QLabel(prof.rule)
        r_body.setWordWrap(True)
        r_body.setStyleSheet(f"font-size:12.5px; color:{p.text_primary}; background:transparent; border:none;")
        rl.addWidget(r_head)
        rl.addWidget(r_body)

        pair_lbl = QLabel(f"① {prof.first}  →  {prof.first_zh}\n② {prof.second}  →  {prof.second_zh}")
        pair_lbl.setWordWrap(True)
        pair_lbl.setStyleSheet(
            f"font-size:11.5px; color:{p.text_secondary}; background:{p.bg_input}; "
            "border-radius:6px; padding:6px 8px; border:none;"
        )
        rl.addWidget(pair_lbl)
        lay.addWidget(rule_card)

        # 4. 前置逻辑依赖（可点击跳转聚焦）
        self._add_section_header(f"← 前置逻辑依赖（{len(prof.prerequisites)}）", p.accent_mint)
        if prof.prerequisites:
            for pk, ptitle, preason in prof.prerequisites:
                btn = _make_link_btn(
                    f"← {ptitle}",
                    color=p.accent_mint,
                    hover_border=p.accent_mint,
                    hover_bg=p.pill_ok_bg,
                    weight=500,
                )
                btn.setToolTip(preason)
                btn.clicked.connect(lambda _c=False, target=pk: self.focus_concept(target, mode="all"))
                lay.addWidget(btn)
                rlbl = QLabel(preason)
                rlbl.setWordWrap(True)
                rlbl.setStyleSheet(f"font-size:11px; color:{p.text_muted}; padding-left:4px; background:transparent;")
                lay.addWidget(rlbl)
        else:
            self._add_muted_note("零基础起点节点——无需前置依赖，直接开读！")

        # 5. 学会后解锁衍生（可点击跳转聚焦）
        self._add_section_header(f"→ 学会后解锁衍生（{len(prof.unlocks)}）", p.accent_gold)
        if prof.unlocks:
            for uk, utitle, ureason in prof.unlocks:
                btn = _make_link_btn(
                    f"→ {utitle}",
                    color=p.accent_gold,
                    hover_border=p.accent_gold,
                    hover_bg=p.pill_warn_bg,
                    weight=500,
                )
                btn.setToolTip(ureason)
                btn.clicked.connect(lambda _c=False, target=uk: self.focus_concept(target, mode="all"))
                lay.addWidget(btn)
        else:
            self._add_muted_note("已触达高阶实战分支末端，可直接进入实战伴读巩固！")

        # 6. 关联 N5→N1 句型蓝图（点击直达对应句型条目）
        self._add_section_header(f"📚 关联 N5→N1 句型（{len(prof.patterns)} 条）", p.accent_lilac)
        if prof.patterns:
            for pat in prof.patterns[:6]:
                btn = _make_link_btn(
                    _clip(f"[{pat.level}] {pat.name}", 27),
                    color=p.text_primary,
                    hover_border=p.accent_pink,
                    weight=400,
                )
                btn.setToolTip(f"{pat.name}\n{pat.formula}\n{pat.meaning}")
                btn.clicked.connect(lambda _c=False, pid=pat.pattern_id: self.open_pattern_requested.emit(pid))
                lay.addWidget(btn)
            if len(prof.patterns) > 6:
                more_btn = QPushButton(f"查看全部 {len(prof.patterns)} 条关联句型 →")
                more_btn.setMinimumHeight(24)
                more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                more_btn.setStyleSheet(
                    f"QPushButton {{ text-align:left; background:transparent; color:{p.accent_pink}; "
                    "border:none; padding:2px 4px; font-size:11.5px; font-weight:500; }"
                )
                more_btn.clicked.connect(
                    lambda _c=False, pid=prof.patterns[0].pattern_id: self.open_pattern_requested.emit(pid)
                )
                lay.addWidget(more_btn)
        else:
            self._add_muted_note("此节点属于底层语音/词汇思维基石，可点击下方官方课程与速查表深入。")

        # 7. 关联日本官方课程
        self._add_section_header(f"🎓 日本官方课程（{len(prof.courses)} 课）", p.accent_pink)
        for ls in prof.courses[:4]:
            btn = _make_link_btn(
                _clip(f"{ls.title} · {ls.jp}", 27),
                color=p.text_primary,
                hover_border=p.accent_pink,
                weight=400,
            )
            btn.setToolTip(f"{ls.title}\n{ls.jp}\n{ls.translation}\n{ls.explanation}")
            btn.clicked.connect(lambda _c=False, lid=ls.lesson_id: self.open_course_requested.emit(lid))
            lay.addWidget(btn)

        # 8. 离线速查主题（若有）
        if prof.ref_topics:
            self._add_section_header(f"📖 离线速查表（{len(prof.ref_topics)} 份）", p.text_secondary)
            for tkey, _grp, ttitle in prof.ref_topics[:3]:
                btn = _make_link_btn(
                    _clip(f"📖 {ttitle}", 27),
                    color=p.text_secondary,
                    hover_border=p.accent_lilac,
                    weight=400,
                )
                btn.clicked.connect(lambda _c=False, tk=tkey: self.open_reference_requested.emit(tk))
                lay.addWidget(btn)

        # 9. 我的实战例句（若有）
        if prof.saved_examples:
            self._add_section_header(f"🎬 我的实战例句（{len(prof.saved_examples)} 句）", p.text_secondary)
            for ex in prof.saved_examples[:3]:
                elbl = QLabel(f"· {ex}")
                elbl.setWordWrap(True)
                elbl.setStyleSheet(
                    f"font-size:11.5px; color:{p.text_secondary}; background:{p.bg_input}; "
                    "border-radius:6px; padding:6px 8px;"
                )
                lay.addWidget(elbl)

        lay.addStretch(1)
        self.ins_scroll.setWidget(fresh)

        # 更新底部按钮状态
        if prof.completed:
            self.mark_done_btn.setText("✓ 已过关 · 跳往下一个未过关节点 →")
        else:
            self.mark_done_btn.setText("✓ 标记此节点过关并前往下一关 →")

    def _add_section_header(self, text: str, color_hex: str) -> None:
        lbl = QLabel(text)
        lbl.setStyleSheet(
            f"font-size:11.5px; font-weight:500; color:{color_hex}; padding-top:4px; background:transparent;"
        )
        self.ins_layout.addWidget(lbl)

    def _add_muted_note(self, text: str) -> None:
        p = get_palette(self.theme_name)
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"font-size:11.5px; color:{p.text_muted}; background:transparent;")
        self.ins_layout.addWidget(lbl)

    # ------------------------------------------------------------------
    # 事件回调
    # ------------------------------------------------------------------

    def _on_node_clicked(self, node_id: str) -> None:
        self._selected_id = node_id
        self._apply_visual_highlights()
        self._populate_inspector()

    def _on_node_double_clicked(self, node_id: str) -> None:
        if node_id in CONCEPTS:
            self.open_micro_lesson_requested.emit(node_id)

    def _on_search_changed(self, text: str) -> None:
        self._search_query = text
        matches = self._matching_search_ids()
        if matches and self._selected_id not in matches:
            self._selected_id = sorted(matches)[0]
        self._apply_visual_highlights()
        self._populate_inspector()

    def _on_start_micro_lesson_clicked(self) -> None:
        key = self._active_concept_key()
        if key in CONCEPTS:
            self.open_micro_lesson_requested.emit(key)

    def _on_mark_done_clicked(self) -> None:
        key = self._active_concept_key()
        if key not in CONCEPTS:
            return
        completed = self.progress_store.get_completed_concepts()
        if key not in completed:
            self.progress_store.mark_concept_completed(key)
            completed.add(key)
            self.concept_progress_changed.emit()
        nxt = next_concept_after(key, completed)
        self._selected_id = nxt or key
        self.refresh_graph(select_default=False)

    # ------------------------------------------------------------------
    # 工具栏 / 横幅 / 主题样式同步
    # ------------------------------------------------------------------

    def _update_mode_buttons(self) -> None:
        p = get_palette(self.theme_name)
        active_css = (
            f"background:{p.accent_pink}; color:#FDFBF7; border:1px solid {p.accent_pink}; "
            "border-radius:7px; padding:4px 10px; font-size:12px; font-weight:500;"
        )
        idle_css = (
            f"background:{p.bg_card}; color:{p.text_secondary}; border:1px solid {p.border}; "
            "border-radius:7px; padding:4px 10px; font-size:12px; font-weight:400;"
        )
        for m, btn in self.mode_buttons.items():
            is_act = m == self._filter_mode
            btn.setChecked(is_act)
            btn.setStyleSheet(active_css if is_act else idle_css)

    def _update_spotlight_banner(self) -> None:
        if self._filter_mode != "sentence":
            self.spotlight_banner.hide()
            return
        self.spotlight_banner.show()
        if not self._spotlight.sentence:
            self.spotlight_text.setText(
                "尚未接获实战台词——请先到「实战伴读」贴上一句日语或连接 mpv / Galgame，这里就会把整句投射到思维导图上。"
            )
            return
        chain = "  →  ".join(
            f"{_CIRCLED_NUMS[s.order] if s.order < len(_CIRCLED_NUMS) else s.order} {s.title}"
            for s in self._spotlight.steps
        )
        self.spotlight_text.setText(f"「{self._spotlight.sentence}」   ｜   读句路径：{chain}")

    def _apply_chrome_theme(self) -> None:
        p = get_palette(self.theme_name)
        self.toolbar.setStyleSheet(
            f"QFrame#MindMapToolbar {{ background:{p.bg_surface}; border-bottom:1px solid {p.border}; }}"
        )
        self.legend_label.setStyleSheet(f"font-size:11px; color:{p.text_muted}; background:transparent;")
        self.spotlight_banner.setStyleSheet(
            f"QFrame#MindMapSpotlightBanner {{ background:{p.pill_warn_bg}; border-bottom:1px solid {p.border}; }}"
        )
        self.spotlight_tag.setStyleSheet(
            f"background:{p.accent_gold}; color:#FDFBF7; border-radius:6px; "
            "padding:2px 8px; font-size:11px; font-weight:500;"
        )
        self.spotlight_text.setStyleSheet(f"font-size:12px; color:{p.text_primary}; background:transparent;")
        self.inspector.setStyleSheet(
            f"QFrame#MindMapInspector {{ background:{p.bg_surface}; border-left:1px solid {p.border}; }}"
        )
        self.ins_scroll.viewport().setStyleSheet(
            "QWidget#MindMapInspectorViewport { background: transparent; border: none; }"
        )
        self.ins_content.setStyleSheet("QWidget#MindMapInspectorContent { background: transparent; border: none; }")
        self.ins_footer.setStyleSheet(
            f"QFrame#MindMapInspectorFooter {{ background:{p.bg_surface}; border-top:1px solid {p.border}; }}"
        )
        self.mark_done_btn.setStyleSheet(
            f"QPushButton {{ background:{p.bg_card}; color:{p.text_primary}; border:1px solid {p.border}; "
            "border-radius:8px; padding:5px 10px; font-size:12px; font-weight:500; }"
            f"QPushButton:hover {{ border-color:{p.accent_mint}; color:{p.accent_mint}; }}"
        )
        self.view.set_theme_name(self.theme_name)
        self._update_mode_buttons()
