"""原生 QPainter 悬停互动联想记忆图形组件（六大认知图形家族 + 互动词网微图谱）。

设计铁律：
- 全静态抗锯齿矢量绘制（单次 paintEvent < 0.5ms，零 QTimer 动画，不拉高 CPU/风扇噪声）；
- 支持「暖纸护眼（sakura）」与「暮夜护眼（starlight）」双主题，字重严格 <= 500；
- 六大认知视觉家族：
  1. 🧭 空间与方位意象图式（36 种几何图，含动词短语小品词继承 & 日语助词空间图）
  2. ⚡ 动作与力学简图（24 种动力学矢量图：护盾/击碎/倾倒/握紧/声波/逃离/推拉等）
  3. 🌡️ 参数化程度/频率/情态光谱标尺（12 个维度，0~100% 动态高亮圆点）
  4. 🙂 情绪与感官微表情（10 种极简表情图标）
  5. ⏱️ 时间轴与逻辑流程图（14 种时间定位与因果/逆接/条件/选择流图）
  6. 🧩 词根词缀积木拼装（横向多色圆角积木块 + 汇总推导胶囊）
  7. 🏷️ 具象核心概念矢量图标（20 种极简几何简笔画）
- 点击任意 🇯🇵 日语节点发射 `node_clicked(kind, term)`，在覆盖层浮窗原地翻面查音调或在主窗口跳查！
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from galgame_anki.core.visual_motifs import (
    SPATIAL_SCHEMA_SPECS,
    VisualMotif,
    resolve_japanese_visual_motif,
)
from galgame_anki.ui.theme import get_palette


@dataclass
class MemoryGraphNode:
    """联想微图谱中的单个辐射节点。"""

    label: str
    sub_label: str = ""
    edge_tag: str = ""
    kind: str = "ja"          # "ja" | "en" | "family" | "warn" | "etym" | "confusable"
    target_term: str = ""     # 点击后跳转/翻转的目标词（空则不可点击）
    is_known: bool = False
    dashed: bool = False


@dataclass
class MemoryGraphData:
    """传给 WordMemoryGraphWidget 的纯数据描述（与具体词典结构解耦）。"""

    center_title: str
    center_sub: str = ""
    nodes: list[MemoryGraphNode] = field(default_factory=list)
    bottom_note_title: str = ""
    bottom_note_text: str = ""
    bottom_note_kind: str = "etym"  # "etym" | "warn"
    spatial_schema: str = ""        # 兼容旧调用方（优先使用 visual_motif）
    visual_motif: VisualMotif | None = None
    header_hint: str = ""

    @property
    def effective_motif(self) -> VisualMotif | None:
        if self.visual_motif is not None:
            return self.visual_motif
        if self.spatial_schema and self.spatial_schema in SPATIAL_SCHEMA_SPECS:
            t, cap = SPATIAL_SCHEMA_SPECS[self.spatial_schema]
            return VisualMotif("spatial", self.spatial_schema, t, cap, header_hint="🧭 核心空间意象简图 & 英日联想")
        return None

    @property
    def has_content(self) -> bool:
        return bool(self.center_title and (self.nodes or self.bottom_note_text or self.effective_motif is not None))


# 兼容旧测试与调用方导入名
_SCHEMA_CAPTIONS = SPATIAL_SCHEMA_SPECS


def build_english_memory_graph(bridge: Any) -> MemoryGraphData | None:
    """从 EnglishBridgeInfo 组装全词类联想记忆图形数据（六大认知图形 + 🇯🇵 联动词网）。"""
    if bridge is None or not getattr(bridge, "lemma", ""):
        return None
    if getattr(bridge, "is_proper_noun", False):
        return None

    motif: VisualMotif | None = getattr(bridge, "visual_motif", None)
    schema = getattr(bridge, "spatial_schema", "") or ""
    if motif is None and schema in SPATIAL_SCHEMA_SPECS:
        t, cap = SPATIAL_SCHEMA_SPECS[schema]
        motif = VisualMotif("spatial", schema, t, cap, header_hint="🧭 核心空间意象简图 & 英日联想")

    nodes: list[MemoryGraphNode] = []
    seen_labels: set[str] = set()

    # 1) 🇯🇵 日语联动节点（最多 3 个，熟词 ✓ 优先）
    max_ja = 2 if (motif is not None and motif.family == "morpheme") else 3
    for idx, item in enumerate(getattr(bridge, "ja_links", [])[:max_ja]):
        rd = f" {item.reading}" if item.reading and item.reading != item.term else ""
        pt = f" [{item.pitch}]" if item.pitch else ""
        prefix = "✓ " if item.is_known else ("🔤 " if item.is_katakana else "🇯🇵 ")
        lbl = f"{prefix}{item.term}{rd}{pt}"
        if item.term in seen_labels:
            continue
        seen_labels.add(item.term)
        edge_tag = "核心" if idx == 0 else ("外来" if item.is_katakana else "近义")
        sub = (item.zh_gloss or ("片假名借词" if item.is_katakana else "点击查音调 →"))[:16]
        nodes.append(
            MemoryGraphNode(
                label=lbl,
                sub_label=sub,
                edge_tag=edge_tag,
                kind="ja",
                target_term=item.term,
                is_known=bool(item.is_known),
            )
        )

    # 2) 若有片假名对应但未出现在前几条日语中，补充片假名节点
    kata = getattr(bridge, "katakana", "")
    if kata and kata not in seen_labels and len(nodes) < max_ja:
        seen_labels.add(kata)
        nodes.append(
            MemoryGraphNode(
                label=f"🔤 {kata}",
                sub_label="片假名对应 · 点击查",
                edge_tag="片假名",
                kind="warn" if getattr(bridge, "katakana_note", "") else "ja",
                target_term=kata,
                dashed=bool(getattr(bridge, "katakana_note", "")),
            )
        )

    # 3) ECDICT 派生词族节点（非空间/非积木模式下补充 1 个词族，保持画面舒展）
    if motif is None or motif.family not in ("spatial", "morpheme"):
        max_total = 3 if motif is not None else 4
        for w, p_tag, short_zh in getattr(bridge, "word_family", [])[:2]:
            if len(nodes) >= max_total:
                break
            nodes.append(
                MemoryGraphNode(
                    label=f"{w} ({p_tag})",
                    sub_label=short_zh,
                    edge_tag="词族",
                    kind="family",
                    target_term="",
                )
            )

    bottom_title = ""
    bottom_text = ""
    bottom_kind = "etym"
    if getattr(bridge, "katakana_note", ""):
        bottom_title = f"和制辨析（{kata or '片假名'}）"
        bottom_text = bridge.katakana_note.lstrip("⚠️⚠ ").strip()
        bottom_kind = "warn"
    elif getattr(bridge, "etymology_hint", ""):
        bottom_title = "构词联想"
        bottom_text = bridge.etymology_hint.strip()
        bottom_kind = "etym"
    elif getattr(bridge, "contrast_note", ""):
        bottom_title = "核心辨析"
        bottom_text = bridge.contrast_note.strip()
        bottom_kind = "etym"

    hdr = (
        motif.header_hint
        if (motif is not None and motif.header_hint)
        else "🕸 联想记忆微图谱（点击 🇯🇵 节点就地翻看音调）"
    )
    if motif is not None and nodes and "点击" not in hdr and motif.family != "morpheme":
        hdr = f"{hdr}（点击 🇯🇵 翻查音调）"

    data = MemoryGraphData(
        center_title=bridge.lemma,
        center_sub=getattr(bridge, "display_ipa", "") or getattr(bridge, "ipa", ""),
        nodes=nodes,
        bottom_note_title=bottom_title,
        bottom_note_text=bottom_text,
        bottom_note_kind=bottom_kind,
        spatial_schema=motif.motif_id if (motif is not None and motif.family == "spatial") else (schema if schema in SPATIAL_SCHEMA_SPECS else ""),
        visual_motif=motif,
        header_hint=hdr,
    )
    return data if data.has_content else None


def build_japanese_memory_graph(
    term: str,
    reading: str = "",
    *,
    en_hint: str = "",
    assoc_tree: Any = None,
    particle_info: Any = None,
    zh_gloss: str = "",
    pos: str = "",
) -> MemoryGraphData | None:
    """从日语词/助词 + 反向英文联动 + WordAssociationTree 组装日语认知联想图形。"""
    if not term:
        return None

    p_surf = getattr(particle_info, "surface", "") if particle_info is not None else ""
    motif = resolve_japanese_visual_motif(
        term,
        reading=reading,
        pos=pos,
        zh_gloss=zh_gloss,
        particle_surface=p_surf,
        en_hint=en_hint,
    )

    nodes: list[MemoryGraphNode] = []
    seen: set[str] = {term}

    if en_hint and particle_info is None:
        nodes.append(
            MemoryGraphNode(
                label=f"EN · {en_hint}",
                sub_label="英日双向巩固",
                edge_tag="英语",
                kind="en",
                target_term="",
            )
        )

    if particle_info is not None:
        role = getattr(particle_info, "role", "")
        formula = getattr(particle_info, "formula", "")
        if role:
            nodes.append(
                MemoryGraphNode(
                    label=f"骨架角色 · {role}",
                    sub_label=(formula or "Amber 助词逻辑")[:18],
                    edge_tag="角色",
                    kind="family",
                    target_term="",
                )
            )
    elif assoc_tree is not None:
        max_n = 3 if motif is not None else 4
        for n in getattr(assoc_tree, "confusables", [])[:2]:
            if n.term in seen or len(nodes) >= max_n:
                continue
            seen.add(n.term)
            prefix = "✓ " if n.is_known else ""
            tag_s = f" [{n.tag}]" if n.tag else ""
            nodes.append(
                MemoryGraphNode(
                    label=f"{prefix}{n.term}{tag_s}",
                    sub_label=(n.meaning or n.reading)[:15],
                    edge_tag="辨析",
                    kind="confusable",
                    target_term=n.term,
                    is_known=bool(n.is_known),
                    dashed=True,
                )
            )
        for n in list(getattr(assoc_tree, "compounds", [])[:2]) + list(getattr(assoc_tree, "kanji_family", [])[:2]):
            if n.term in seen or len(nodes) >= max_n:
                continue
            seen.add(n.term)
            prefix = "✓ " if n.is_known else ""
            nodes.append(
                MemoryGraphNode(
                    label=f"{prefix}{n.term}",
                    sub_label=(n.meaning or n.reading)[:15],
                    edge_tag="同族",
                    kind="ja",
                    target_term=n.term,
                    is_known=bool(n.is_known),
                )
            )

    if not nodes and motif is None:
        return None

    hdr = (
        motif.header_hint
        if (motif is not None and motif.header_hint)
        else "🕸 联想记忆微图谱（点击日语节点跳查）"
    )
    return MemoryGraphData(
        center_title=term,
        center_sub=reading if reading and reading != term else "",
        nodes=nodes,
        visual_motif=motif,
        spatial_schema=motif.motif_id if (motif is not None and motif.family == "spatial") else "",
        header_hint=hdr,
    )


class WordMemoryGraphWidget(QWidget):
    """纯 QPainter 六大认知图形家族 + 互动联想微图谱组件（点击日语节点可就地翻转/跳查）。"""

    node_clicked = Signal(str, str)  # (kind, target_term)

    def __init__(
        self,
        compact: bool = True,
        theme_name: str = "starlight",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._compact = bool(compact)
        self._theme_name = theme_name
        self._data: MemoryGraphData | None = None
        self._hit_rects: list[tuple[QRectF, MemoryGraphNode]] = []
        self._hover_idx: int = -1
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("background: transparent;")
        self.hide()

    def set_theme_name(self, theme_name: str) -> None:
        if self._theme_name != theme_name:
            self._theme_name = theme_name
            self.update()

    def set_graph_data(self, data: MemoryGraphData | None) -> None:
        self._data = data if (data is not None and data.has_content) else None
        self._hit_rects.clear()
        self._hover_idx = -1
        if self._data is None:
            self.hide()
            return
        self.setFixedHeight(self._compute_height())
        self.updateGeometry()
        self.show()
        self.update()

    def _compute_height(self) -> int:
        if self._data is None:
            return 0
        motif = self._data.effective_motif
        if motif is not None:
            if motif.family == "morpheme":
                base = 114 if self._compact else 132
                if self._data.nodes:
                    base += 38 if self._compact else 44
                return base
            return 146 if self._compact else 174
        n_nodes = max(1, len(self._data.nodes))
        row_h = 30 if self._compact else 36
        gap = 6 if self._compact else 8
        nodes_h = n_nodes * row_h + max(0, n_nodes - 1) * gap
        extra_note = (38 if self._compact else 44) if self._data.bottom_note_text else 0
        base = 28 + max(64, nodes_h) + (8 if extra_note else 6)
        if extra_note and n_nodes <= 2:
            base = max(base, 28 + 52 + 12 + extra_note + 8)
        elif extra_note:
            base = max(base, 28 + nodes_h + 6, 28 + 50 + 10 + extra_note + 8)
        return min(186 if self._compact else 220, max(108 if self._compact else 132, base))

    def sizeHint(self) -> QSize:  # noqa: N802
        if self._data is None:
            return QSize(0, 0)
        return QSize(356 if self._compact else 520, self._compute_height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def _palette_tokens(self) -> dict[str, str]:
        dark = self._theme_name == "starlight"
        p = get_palette(self._theme_name)
        if dark:
            return {
                "canvas_bg": "#1a1f29",
                "canvas_bd": "#384154",
                "hdr": "#95a0b2",
                "hub_bg": "#382832",
                "hub_bd": "#cf8097",
                "hub_fg": "#f3ecee",
                "hub_sub": "#d6b0bc",
                "known_bg": "#1f322a",
                "known_bd": "#63ab8b",
                "known_fg": "#d7efe4",
                "ja_bg": "#272536",
                "ja_bd": "#9180b8",
                "ja_fg": "#dfd8ef",
                "fam_bg": "#212b38",
                "fam_bd": "#6286aa",
                "fam_fg": "#c8ddf0",
                "warn_bg": "#2f291e",
                "warn_bd": "#c29b50",
                "warn_fg": "#ebd39c",
                "sub_fg": "#9aa4b5",
                "edge_lbl_bg": "#212734",
                "schema_bg": "#202735",
                "schema_shape": "#2f3b52",
                "schema_stroke": "#7d98bd",
                "accent": "#df8aa2",
                "mint": "#7ec4a2",
                "gold": "#e3b66f",
                "sky": "#7db3e8",
                "lilac": "#b69ae0",
            }
        return {
            "canvas_bg": "#f3eee3",
            "canvas_bd": "#d6ccb9",
            "hdr": "#7a7266",
            "hub_bg": "#f6e7ec",
            "hub_bd": p.accent_pink,
            "hub_fg": "#3a2d31",
            "hub_sub": "#8c5767",
            "known_bg": "#e4f0ea",
            "known_bd": "#559478",
            "known_fg": "#244738",
            "ja_bg": "#ece8f5",
            "ja_bd": "#8877b3",
            "ja_fg": "#38304d",
            "fam_bg": "#e6eef6",
            "fam_bd": "#5c80a6",
            "fam_fg": "#283e54",
            "warn_bg": "#f5ecd9",
            "warn_bd": "#b88d3d",
            "warn_fg": "#5c4317",
            "sub_fg": "#6f695f",
            "edge_lbl_bg": "#f5f1e8",
            "schema_bg": "#ebe5d7",
            "schema_shape": "#dcd4c3",
            "schema_stroke": "#6e86a6",
            "accent": p.accent_pink,
            "mint": "#488c6e",
            "gold": "#b3832c",
            "sky": "#4d7fb3",
            "lilac": "#7a66a6",
        }

    def _node_colors(self, node: MemoryGraphNode, c: dict[str, str]) -> tuple[str, str, str]:
        if node.is_known:
            return c["known_bg"], c["known_bd"], c["known_fg"]
        if node.kind in ("warn", "confusable"):
            return c["warn_bg"], c["warn_bd"], c["warn_fg"]
        if node.kind in ("family", "en"):
            return c["fam_bg"], c["fam_bd"], c["fam_fg"]
        return c["ja_bg"], c["ja_bd"], c["ja_fg"]

    def _draw_rounded(
        self,
        painter: QPainter,
        rect: QRectF,
        radius: float,
        fill: str,
        border: str,
        width: float = 1.1,
        dashed: bool = False,
    ) -> None:
        painter.save()
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, QColor(fill))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                QColor(border),
                width,
                Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine,
            )
        )
        painter.drawPath(path)
        painter.restore()

    def _draw_arrow(
        self,
        painter: QPainter,
        p1: QPointF,
        p2: QPointF,
        color: str,
        width: float = 2.1,
        dashed: bool = False,
        head: float = 6.2,
    ) -> None:
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                QColor(color),
                width,
                Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawLine(p1, p2)
        angle = math.atan2(p2.y() - p1.y(), p2.x() - p1.x())
        a1 = QPointF(p2.x() - head * math.cos(angle - 0.55), p2.y() - head * math.sin(angle - 0.55))
        a2 = QPointF(p2.x() - head * math.cos(angle + 0.55), p2.y() - head * math.sin(angle + 0.55))
        painter.setPen(QPen(QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(p2, a1)
        painter.drawLine(p2, a2)
        painter.restore()

    def _draw_motif_frame(self, painter: QPainter, box: QRectF, title: str, caption: str, c: dict[str, str]) -> tuple[float, float]:
        """绘出统一的圆角画框 + 顶部标题 + 底部说明，返回中央绘图坐标 (cx, cy)。"""
        self._draw_rounded(painter, box, 8.0, c["schema_bg"], c["canvas_bd"], 1.0)
        painter.save()
        tf = QFont("Noto Sans CJK SC")
        tf.setPixelSize(10 if self._compact else 11)
        tf.setWeight(QFont.Weight.Medium)
        painter.setFont(tf)
        painter.setPen(QColor(c["fam_fg"]))
        painter.drawText(
            QRectF(box.left() + 4, box.top() + 4, box.width() - 8, 16),
            Qt.AlignmentFlag.AlignCenter,
            title[:18],
        )
        if caption:
            df = QFont("Noto Sans CJK SC")
            df.setPixelSize(9.5 if self._compact else 10.5)
            painter.setFont(df)
            painter.setPen(QColor(c["sub_fg"]))
            painter.drawText(
                QRectF(box.left() + 4, box.bottom() - 21, box.width() - 8, 18),
                Qt.AlignmentFlag.AlignCenter,
                caption[:15],
            )
        painter.restore()
        return box.center().x(), box.top() + (box.height() - 16) * 0.52 + 6

    # ------------------------------------------------------------------
    # 家族 1：🧭 36 种空间与方位意象图式
    # ------------------------------------------------------------------
    def _draw_spatial_motif(self, painter: QPainter, box: QRectF, motif: VisualMotif, c: dict[str, str]) -> None:
        cx, cy = self._draw_motif_frame(painter, box, motif.title, motif.caption, c)
        schema = motif.motif_id
        accent, stroke, fill = c["accent"], c["schema_stroke"], c["schema_shape"]
        mint, sky = c["mint"], c["sky"]

        painter.save()
        if schema == "through":
            cube = QRectF(cx - 22, cy - 17, 44, 34)
            self._draw_rounded(painter, cube, 6, fill, stroke, 1.3)
            painter.setPen(QPen(QColor(accent), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(box.left() + 10, cy), QPointF(cube.left(), cy))
            painter.setPen(QPen(QColor(accent), 2.0, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cube.left() + 3, cy), QPointF(cube.right() - 3, cy))
            self._draw_arrow(painter, QPointF(cube.right(), cy), QPointF(box.right() - 10, cy), accent, 2.2)
        elif schema == "across":
            self._draw_rounded(painter, QRectF(cx - 34, cy + 4, 68, 11), 4, fill, stroke, 1.2)
            self._draw_arrow(painter, QPointF(cx - 38, cy - 2), QPointF(cx + 38, cy - 2), accent, 2.2)
        elif schema == "over":
            self._draw_rounded(painter, QRectF(cx - 18, cy - 3, 36, 20), 9, fill, stroke, 1.3)
            arc = QPainterPath(QPointF(cx - 36, cy + 12))
            arc.quadTo(QPointF(cx, cy - 29), QPointF(cx + 34, cy + 8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(accent), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(arc)
            self._draw_arrow(painter, QPointF(cx + 26, cy + 2), QPointF(cx + 36, cy + 10), accent, 2.2)
        elif schema in ("under", "below"):
            self._draw_rounded(painter, QRectF(cx - 34, cy - 15, 68, 9), 4, fill, stroke, 1.3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy + (12 if schema == "below" else 9)), 6.5, 6.5)
        elif schema == "above":
            self._draw_rounded(painter, QRectF(cx - 34, cy + 9, 68, 9), 4, fill, stroke, 1.3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy - 11), 6.5, 6.5)
        elif schema in ("in", "inside", "within"):
            box_in = QRectF(cx - 24, cy - 17, 48, 34)
            if schema == "within":
                painter.setPen(QPen(QColor(stroke), 1.5, Qt.PenStyle.DashLine))
                painter.setBrush(QColor(fill))
                painter.drawEllipse(QPointF(cx, cy), 22, 18)
            else:
                self._draw_rounded(painter, box_in, 7, fill, stroke, 1.6 if schema == "inside" else 1.3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent if schema != "inside" else sky))
            painter.drawEllipse(QPointF(cx, cy), 7, 7)
        elif schema == "outside":
            self._draw_rounded(painter, QRectF(cx - 32, cy - 16, 36, 32), 6, fill, stroke, 1.3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx + 24, cy), 7, 7)
        elif schema == "on":
            self._draw_rounded(painter, QRectF(cx - 34, cy + 6, 68, 10), 4, fill, stroke, 1.3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy - 1), 7, 7)
        elif schema == "at":
            painter.setPen(QPen(QColor(stroke), 1.3, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 17, 17)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy), 5.5, 5.5)
        elif schema == "into":
            self._draw_rounded(painter, QRectF(cx - 6, cy - 17, 40, 34), 7, fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 36, cy), QPointF(cx + 14, cy), accent, 2.2)
        elif schema == "onto":
            self._draw_rounded(painter, QRectF(cx - 8, cy + 8, 42, 10), 4, fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 32, cy - 12), QPointF(cx + 12, cy + 4), accent, 2.2)
        elif schema == "out":
            self._draw_rounded(painter, QRectF(cx - 34, cy - 17, 38, 34), 7, fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 15, cy), QPointF(cx + 36, cy), accent, 2.2)
        elif schema == "off":
            self._draw_rounded(painter, QRectF(cx - 34, cy + 8, 42, 10), 4, fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 14, cy + 4), QPointF(cx + 28, cy - 14), accent, 2.2)
        elif schema == "up":
            self._draw_arrow(painter, QPointF(cx, cy + 18), QPointF(cx, cy - 17), accent, 2.4)
            painter.setPen(QPen(QColor(accent), 1.2, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(cx - 22, cy - 20), QPointF(cx + 22, cy - 20))
        elif schema == "down":
            self._draw_arrow(painter, QPointF(cx, cy - 18), QPointF(cx, cy + 17), accent, 2.4)
            painter.setPen(QPen(QColor(accent), 1.2, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(cx - 22, cy + 20), QPointF(cx + 22, cy + 20))
        elif schema == "around":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(stroke))
            painter.drawEllipse(QPointF(cx, cy), 8, 8)
            painter.setPen(QPen(QColor(accent), 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 20, 16)
        elif schema == "between":
            self._draw_rounded(painter, QRectF(cx - 32, cy - 15, 14, 30), 4, fill, stroke, 1.2)
            self._draw_rounded(painter, QRectF(cx + 18, cy - 15, 14, 30), 4, fill, stroke, 1.2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy), 7, 7)
        elif schema == "among":
            for dx, dy in ((-22, -10), (22, -10), (-18, 12), (20, 11), (0, -15)):
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(stroke))
                painter.drawEllipse(QPointF(cx + dx, cy + dy), 5, 5)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy + 2), 6.5, 6.5)
        elif schema == "against":
            self._draw_rounded(painter, QRectF(cx + 14, cy - 17, 12, 34), 4, fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 30, cy), QPointF(cx + 12, cy), accent, 2.2)
        elif schema == "from":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(stroke))
            painter.drawEllipse(QPointF(cx - 25, cy), 6, 6)
            self._draw_arrow(painter, QPointF(cx - 17, cy), QPointF(cx + 30, cy), accent, 2.2)
        elif schema in ("to", "toward"):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(mint if schema == "to" else stroke))
            painter.drawEllipse(QPointF(cx + 26, cy), 6, 6)
            self._draw_arrow(painter, QPointF(cx - 30, cy), QPointF(cx + (17 if schema == "to" else 11), cy), accent, 2.2, dashed=(schema == "toward"))
        elif schema == "behind":
            painter.setPen(QPen(QColor(accent), 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx - 14, cy - 2), 8.5, 8.5)
            self._draw_rounded(painter, QRectF(cx - 4, cy - 14, 24, 28), 5, fill, stroke, 1.4)
        elif schema == "in_front":
            self._draw_rounded(painter, QRectF(cx - 22, cy - 14, 24, 28), 5, fill, stroke, 1.3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx + 16, cy), 8, 8)
        elif schema == "past":
            self._draw_rounded(painter, QRectF(cx - 11, cy + 2, 22, 16), 5, fill, stroke, 1.2)
            self._draw_arrow(painter, QPointF(cx - 34, cy - 8), QPointF(cx + 34, cy - 8), accent, 2.1)
        elif schema == "away":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(stroke))
            painter.drawEllipse(QPointF(cx - 26, cy + 4), 7, 7)
            self._draw_arrow(painter, QPointF(cx - 16, cy + 2), QPointF(cx + 30, cy - 12), accent, 2.1, dashed=True)
        elif schema == "back":
            arc = QPainterPath(QPointF(cx + 24, cy - 10))
            arc.cubicTo(QPointF(cx + 24, cy + 16), QPointF(cx - 16, cy + 16), QPointF(cx - 22, cy - 4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(accent), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(arc)
            self._draw_arrow(painter, QPointF(cx - 18, cy + 2), QPointF(cx - 24, cy - 8), accent, 2.1)
        elif schema == "apart":
            self._draw_arrow(painter, QPointF(cx - 4, cy), QPointF(cx - 34, cy), accent, 2.1)
            self._draw_arrow(painter, QPointF(cx + 4, cy), QPointF(cx + 34, cy), accent, 2.1)
        elif schema == "together":
            self._draw_arrow(painter, QPointF(cx - 34, cy), QPointF(cx - 6, cy), mint, 2.1)
            self._draw_arrow(painter, QPointF(cx + 34, cy), QPointF(cx + 6, cy), mint, 2.1)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy), 4.5, 4.5)
        elif schema == "beyond":
            painter.setPen(QPen(QColor(stroke), 1.8, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(cx - 4, cy - 18), QPointF(cx - 4, cy + 18))
            self._draw_arrow(painter, QPointF(cx - 32, cy), QPointF(cx + 32, cy), accent, 2.1)
        elif schema == "beside":
            self._draw_rounded(painter, QRectF(cx - 24, cy - 13, 22, 26), 5, fill, stroke, 1.3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx + 14, cy), 7.5, 7.5)
        elif schema == "without":
            painter.setPen(QPen(QColor(stroke), 1.4))
            painter.setBrush(QColor(fill))
            painter.drawEllipse(QPointF(cx, cy), 14, 14)
            painter.setPen(QPen(QColor(accent), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx - 13, cy + 13), QPointF(cx + 13, cy - 13))
        else:  # along
            painter.setPen(QPen(QColor(stroke), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx - 32, cy + 8), QPointF(cx + 32, cy + 8))
            self._draw_arrow(painter, QPointF(cx - 30, cy - 4), QPointF(cx + 30, cy - 4), accent, 2.1)
        painter.restore()

    # ------------------------------------------------------------------
    # 家族 2：⚡ 24 种动作与力学简图
    # ------------------------------------------------------------------
    def _draw_force_motif(self, painter: QPainter, box: QRectF, motif: VisualMotif, c: dict[str, str]) -> None:
        cx, cy = self._draw_motif_frame(painter, box, motif.title, motif.caption, c)
        mid = motif.motif_id
        accent, stroke, fill = c["accent"], c["schema_stroke"], c["schema_shape"]
        mint, gold, sky = c["mint"], c["gold"], c["sky"]

        painter.save()
        if mid == "shield":
            sh = QPainterPath()
            sh.moveTo(cx + 4, cy - 20); sh.lineTo(cx + 22, cy - 13); sh.lineTo(cx + 20, cy + 5)
            sh.quadTo(cx + 4, cy + 21, cx + 4, cy + 21); sh.quadTo(cx - 12, cy + 5, cx - 12, cy + 5)
            sh.lineTo(cx - 14, cy - 13); sh.closeSubpath()
            painter.fillPath(sh, QColor(c["known_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(mint), 1.8)); painter.drawPath(sh)
            self._draw_arrow(painter, QPointF(cx - 38, cy), QPointF(cx - 17, cy), accent, 2.0)
            painter.setBrush(QColor(mint)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx + 4, cy - 1), 5, 5)
        elif mid == "shatter":
            self._draw_rounded(painter, QRectF(cx - 24, cy - 14, 18, 28), 3, fill, stroke, 1.2)
            self._draw_rounded(painter, QRectF(cx + 6, cy - 14, 18, 28), 3, fill, stroke, 1.2)
            zig = QPainterPath(QPointF(cx, cy - 18))
            zig.lineTo(cx - 4, cy - 4); zig.lineTo(cx + 4, cy + 4); zig.lineTo(cx - 2, cy + 18)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(accent), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(zig)
        elif mid == "pour":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(stroke), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx - 26, cy - 6), QPointF(cx - 8, cy - 16))
            painter.drawLine(QPointF(cx - 8, cy - 16), QPointF(cx + 2, cy - 2))
            painter.drawLine(QPointF(cx - 26, cy - 6), QPointF(cx - 16, cy + 8))
            stream = QPainterPath(QPointF(cx + 1, cy - 2))
            stream.quadTo(QPointF(cx + 15, cy + 4), QPointF(cx + 14, cy + 20))
            painter.setPen(QPen(QColor(sky), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(stream)
            painter.setBrush(QColor(sky)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx + 14, cy + 20), 3.5, 2.5)
        elif mid == "grasp":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(mint), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(QRectF(cx - 22, cy - 17, 26, 34), 110 * 16, 140 * 16)
            painter.drawArc(QRectF(cx - 4, cy - 17, 26, 34), -70 * 16, 140 * 16)
            painter.setBrush(QColor(accent)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx, cy), 7, 7)
        elif mid == "push":
            self._draw_rounded(painter, QRectF(cx + 8, cy - 14, 24, 28), 5, fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 32, cy), QPointF(cx + 4, cy), accent, 2.3)
        elif mid == "pull":
            self._draw_rounded(painter, QRectF(cx + 10, cy - 14, 22, 28), 5, fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx + 6, cy), QPointF(cx - 32, cy), sky, 2.3)
        elif mid == "rise":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(mint), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            path = QPainterPath(QPointF(cx - 28, cy + 16))
            path.lineTo(cx - 8, cy + 6); path.lineTo(cx + 6, cy + 10); path.lineTo(cx + 26, cy - 14)
            painter.drawPath(path)
            self._draw_arrow(painter, QPointF(cx + 18, cy - 5), QPointF(cx + 28, cy - 16), mint, 2.2)
        elif mid == "fall":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(accent), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            path = QPainterPath(QPointF(cx - 28, cy - 14))
            path.lineTo(cx - 6, cy - 4); path.lineTo(cx + 8, cy - 8); path.lineTo(cx + 26, cy + 14)
            painter.drawPath(path)
            self._draw_arrow(painter, QPointF(cx + 18, cy + 5), QPointF(cx + 28, cy + 16), accent, 2.2)
        elif mid == "expand":
            painter.setBrush(QColor(accent)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx, cy), 4.5, 4.5)
            for dx, dy in ((-22, -13), (22, -13), (-22, 13), (22, 13)):
                self._draw_arrow(painter, QPointF(cx + dx * 0.3, cy + dy * 0.3), QPointF(cx + dx, cy + dy), sky, 1.8, head=4.8)
        elif mid == "shrink":
            painter.setBrush(QColor(accent)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx, cy), 4.5, 4.5)
            for dx, dy in ((-24, -14), (24, -14), (-24, 14), (24, 14)):
                self._draw_arrow(painter, QPointF(cx + dx, cy + dy), QPointF(cx + dx * 0.35, cy + dy * 0.35), gold, 1.8, head=4.8)
        elif mid == "connect":
            painter.setBrush(QColor(fill)); painter.setPen(QPen(QColor(mint), 1.8))
            painter.drawEllipse(QPointF(cx - 22, cy), 9, 9)
            painter.drawEllipse(QPointF(cx + 22, cy), 9, 9)
            painter.setPen(QPen(QColor(accent), 2.4))
            painter.drawLine(QPointF(cx - 12, cy), QPointF(cx + 12, cy))
        elif mid == "cut":
            self._draw_rounded(painter, QRectF(cx - 30, cy - 11, 22, 22), 4, fill, stroke, 1.2)
            self._draw_rounded(painter, QRectF(cx + 8, cy - 11, 22, 22), 4, fill, stroke, 1.2)
            painter.setPen(QPen(QColor(accent), 2.0, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(cx, cy - 19), QPointF(cx, cy + 19))
        elif mid == "hide":
            painter.setPen(QPen(QColor(accent), 1.7, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx - 10, cy - 2), 9, 9)
            self._draw_rounded(painter, QRectF(cx - 2, cy - 15, 24, 30), 5, fill, stroke, 1.5)
        elif mid == "reveal":
            painter.setBrush(QColor(gold)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx, cy), 7, 7)
            painter.setPen(QPen(QColor(gold), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for deg in range(0, 360, 45):
                rad = math.radians(deg)
                painter.drawLine(
                    QPointF(cx + 11 * math.cos(rad), cy + 11 * math.sin(rad)),
                    QPointF(cx + 18 * math.cos(rad), cy + 18 * math.sin(rad)),
                )
        elif mid == "give":
            painter.setBrush(QColor(fill)); painter.setPen(QPen(QColor(stroke), 1.4))
            painter.drawEllipse(QPointF(cx - 24, cy), 8, 8)
            self._draw_arrow(painter, QPointF(cx - 13, cy), QPointF(cx + 28, cy), mint, 2.2)
        elif mid == "take":
            painter.setBrush(QColor(fill)); painter.setPen(QPen(QColor(stroke), 1.4))
            painter.drawEllipse(QPointF(cx - 24, cy), 8, 8)
            self._draw_arrow(painter, QPointF(cx + 28, cy), QPointF(cx - 13, cy), accent, 2.2)
        elif mid == "exchange":
            self._draw_arrow(painter, QPointF(cx - 28, cy - 7), QPointF(cx + 28, cy - 7), mint, 2.0)
            self._draw_arrow(painter, QPointF(cx + 28, cy + 7), QPointF(cx - 28, cy + 7), sky, 2.0)
        elif mid == "sound":
            painter.setBrush(QColor(gold)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx - 18, cy), 5, 5)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(gold), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for rad in (12, 20, 28):
                painter.drawArc(QRectF(cx - 18 - rad, cy - rad, rad * 2, rad * 2), -45 * 16, 90 * 16)
        elif mid == "escape":
            # Open-right enclosure + breakout arrow
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(stroke), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            enc = QPainterPath(QPointF(cx + 2, cy - 16))
            enc.lineTo(cx - 28, cy - 16); enc.lineTo(cx - 28, cy + 16); enc.lineTo(cx + 2, cy + 16)
            painter.drawPath(enc)
            self._draw_arrow(painter, QPointF(cx - 14, cy), QPointF(cx + 32, cy), accent, 2.3)
        elif mid == "chase":
            painter.setBrush(QColor(stroke)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx + 24, cy), 6, 6)
            self._draw_arrow(painter, QPointF(cx - 30, cy), QPointF(cx + 12, cy), sky, 2.2, dashed=True)
        elif mid == "build":
            self._draw_rounded(painter, QRectF(cx - 26, cy + 3, 24, 13), 3, fill, stroke, 1.2)
            self._draw_rounded(painter, QRectF(cx + 2, cy + 3, 24, 13), 3, fill, stroke, 1.2)
            self._draw_rounded(painter, QRectF(cx - 13, cy - 13, 26, 13), 3, c["known_bg"], mint, 1.4)
        elif mid == "cycle":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(sky), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(QRectF(cx - 16, cy - 16, 32, 32), 20 * 16, 140 * 16)
            painter.setPen(QPen(QColor(accent), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(QRectF(cx - 16, cy - 16, 32, 32), 200 * 16, 140 * 16)
        elif mid == "observe":
            painter.setBrush(QColor(fill)); painter.setPen(QPen(QColor(sky), 1.8))
            painter.drawEllipse(QPointF(cx - 6, cy - 3), 13, 13)
            painter.setPen(QPen(QColor(sky), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx + 4, cy + 7), QPointF(cx + 16, cy + 17))
            painter.setBrush(QColor(accent)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx - 6, cy - 3), 4, 4)
        else:  # balance
            painter.setPen(QPen(QColor(stroke), 1.8))
            painter.drawLine(QPointF(cx, cy - 14), QPointF(cx, cy + 16))
            painter.drawLine(QPointF(cx - 14, cy + 16), QPointF(cx + 14, cy + 16))
            painter.setPen(QPen(QColor(gold), 2.0))
            painter.drawLine(QPointF(cx - 26, cy - 10), QPointF(cx + 26, cy - 10))
            painter.setBrush(QColor(fill)); painter.setPen(QPen(QColor(gold), 1.3))
            painter.drawEllipse(QPointF(cx - 24, cy + 1), 7, 4)
            painter.drawEllipse(QPointF(cx + 24, cy + 1), 7, 4)
        painter.restore()

    # ------------------------------------------------------------------
    # 家族 3A：🌡️ 参数化 0~100% 程度光谱标尺
    # ------------------------------------------------------------------
    def _draw_scale_motif(self, painter: QPainter, box: QRectF, motif: VisualMotif, c: dict[str, str]) -> None:
        cx, cy = self._draw_motif_frame(painter, box, motif.title, motif.caption, c)
        val = max(0.03, min(0.97, float(motif.scale_value)))
        bar = QRectF(box.left() + 14, cy - 4, box.width() - 28, 9)
        self._draw_rounded(painter, bar, 4.5, c["schema_shape"], c["canvas_bd"], 1.0)
        fill_w = max(8.0, bar.width() * val)
        self._draw_rounded(painter, QRectF(bar.left(), bar.top(), fill_w, bar.height()), 4.5, c["hub_bg"], c["accent"], 1.0)

        painter.save()
        mx = bar.left() + bar.width() * val
        painter.setBrush(QColor(c["hub_fg"]))
        painter.setPen(QPen(QColor(c["accent"]), 2.0))
        painter.drawEllipse(QPointF(mx, bar.center().y()), 6.0, 6.0)

        lf = QFont("Noto Sans CJK SC")
        lf.setPixelSize(8.5 if self._compact else 9.5)
        painter.setFont(lf)
        painter.setPen(QColor(c["sub_fg"]))
        painter.drawText(QRectF(bar.left(), bar.top() - 16, bar.width() * 0.5, 14), Qt.AlignmentFlag.AlignLeft, motif.scale_left[:8])
        painter.drawText(QRectF(bar.left() + bar.width() * 0.5, bar.top() - 16, bar.width() * 0.5, 14), Qt.AlignmentFlag.AlignRight, motif.scale_right[:8])

        if motif.scale_marker:
            painter.setPen(QColor(c["accent"]))
            painter.drawText(QRectF(box.left() + 6, bar.bottom() + 4, box.width() - 12, 14), Qt.AlignmentFlag.AlignCenter, f"▲ {motif.scale_marker[:14]}")
        painter.restore()

    # ------------------------------------------------------------------
    # 家族 3B：🙂 10 种情绪微表情矢量图
    # ------------------------------------------------------------------
    def _draw_emotion_motif(self, painter: QPainter, box: QRectF, motif: VisualMotif, c: dict[str, str]) -> None:
        cx, cy = self._draw_motif_frame(painter, box, motif.title, motif.caption, c)
        mid = motif.motif_id
        col_map = {
            "joy": c["mint"], "sad": c["sky"], "angry": c["accent"], "fear": c["lilac"],
            "awkward": c["gold"], "naive": c["sky"], "calm": c["mint"], "disgust": c["gold"],
            "surprise": c["gold"], "love": c["accent"],
        }
        col = col_map.get(mid, c["accent"])

        painter.save()
        if mid == "love":
            # Minimalist vector heart
            ht = QPainterPath(QPointF(cx, cy + 16))
            ht.cubicTo(QPointF(cx - 24, cy + 2), QPointF(cx - 20, cy - 18), QPointF(cx, cy - 6))
            ht.cubicTo(QPointF(cx + 20, cy - 18), QPointF(cx + 24, cy + 2), QPointF(cx, cy + 16))
            painter.fillPath(ht, QColor(c["hub_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(col), 2.0))
            painter.drawPath(ht)
        elif mid == "disgust":
            # Wavy odor lines + X face/nose repulsion
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(col), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for dx in (-12, 0, 12):
                wp = QPainterPath(QPointF(cx + dx, cy + 14))
                wp.quadTo(QPointF(cx + dx - 5, cy + 4), QPointF(cx + dx, cy - 4))
                wp.quadTo(QPointF(cx + dx + 5, cy - 12), QPointF(cx + dx, cy - 18))
                painter.drawPath(wp)
        else:
            r = 19.0
            painter.setBrush(QColor(c["schema_shape"]))
            painter.setPen(QPen(QColor(col), 1.8))
            painter.drawEllipse(QPointF(cx, cy), r, r)

            if mid == "joy":
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawArc(QRectF(cx - 10, cy - 8, 7, 7), 10 * 16, 160 * 16)
                painter.drawArc(QRectF(cx + 3, cy - 8, 7, 7), 10 * 16, 160 * 16)
                painter.drawArc(QRectF(cx - 9, cy - 2, 18, 13), 200 * 16, 140 * 16)
            elif mid == "sad":
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawLine(QPointF(cx - 10, cy - 5), QPointF(cx - 4, cy - 3))
                painter.drawLine(QPointF(cx + 4, cy - 3), QPointF(cx + 10, cy - 5))
                painter.drawArc(QRectF(cx - 8, cy + 4, 16, 12), 20 * 16, 140 * 16)
                painter.setBrush(QColor(c["sky"])); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(cx - 7, cy + 2), 2.0, 3.2)
            elif mid == "angry":
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawLine(QPointF(cx - 11, cy - 8), QPointF(cx - 3, cy - 3))
                painter.drawLine(QPointF(cx + 11, cy - 8), QPointF(cx + 3, cy - 3))
                painter.drawArc(QRectF(cx - 8, cy + 5, 16, 10), 20 * 16, 140 * 16)
            elif mid == "fear":
                painter.setBrush(QColor(col)); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(cx - 7, cy - 5), 2.5, 2.5)
                painter.drawEllipse(QPointF(cx + 7, cy - 5), 2.5, 2.5)
                painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(col), 1.8))
                painter.drawEllipse(QPointF(cx, cy + 7), 4.5, 5.5)
            elif mid == "awkward":
                painter.setBrush(QColor(col)); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(cx - 7, cy - 4), 2.2, 2.2)
                painter.drawEllipse(QPointF(cx + 7, cy - 4), 2.2, 2.2)
                painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(col), 1.7))
                wp = QPainterPath(QPointF(cx - 8, cy + 7))
                wp.quadTo(QPointF(cx - 3, cy + 3), QPointF(cx, cy + 7))
                wp.quadTo(QPointF(cx + 4, cy + 11), QPointF(cx + 8, cy + 6))
                painter.drawPath(wp)
                dp = QPainterPath(QPointF(cx + 15, cy - 16))
                dp.quadTo(QPointF(cx + 20, cy - 8), QPointF(cx + 15, cy - 5))
                dp.quadTo(QPointF(cx + 10, cy - 8), QPointF(cx + 15, cy - 16))
                painter.fillPath(dp, QColor(c["sky"]))
            elif mid == "naive":
                painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(col), 1.7))
                painter.drawEllipse(QPointF(cx - 7, cy - 4), 3.6, 3.6)
                painter.drawEllipse(QPointF(cx + 7, cy - 4), 3.6, 3.6)
                painter.drawArc(QRectF(cx - 6, cy + 3, 12, 8), 200 * 16, 140 * 16)
            elif mid == "surprise":
                painter.setBrush(QColor(col)); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(cx - 7, cy - 5), 2.6, 2.6)
                painter.drawEllipse(QPointF(cx + 7, cy - 5), 2.6, 2.6)
                painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(col), 1.8))
                painter.drawEllipse(QPointF(cx, cy + 7), 4.2, 4.2)
            else:  # calm
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawArc(QRectF(cx - 10, cy - 6, 7, 5), 200 * 16, 140 * 16)
                painter.drawArc(QRectF(cx + 3, cy - 6, 7, 5), 200 * 16, 140 * 16)
                painter.drawLine(QPointF(cx - 6, cy + 7), QPointF(cx + 6, cy + 7))
        painter.restore()

    # ------------------------------------------------------------------
    # 家族 4：⏱️ 14 种时间轴与逻辑流程图
    # ------------------------------------------------------------------
    def _draw_time_logic_motif(self, painter: QPainter, box: QRectF, motif: VisualMotif, c: dict[str, str]) -> None:
        cx, cy = self._draw_motif_frame(painter, box, motif.title, motif.caption, c)
        mid = motif.motif_id
        accent, stroke, mint, gold, sky = c["accent"], c["schema_stroke"], c["mint"], c["gold"], c["sky"]

        painter.save()
        if mid.startswith("time_"):
            lx, rx = box.left() + 14, box.right() - 14
            painter.setPen(QPen(QColor(stroke), 1.7))
            painter.drawLine(QPointF(lx, cy), QPointF(rx, cy))
            # Reference anchor (NOW or event tick)
            ax = cx + (12 if mid in ("time_since", "time_already", "time_yet", "time_ago") else 0)
            painter.setPen(QPen(QColor(accent), 1.9))
            painter.drawLine(QPointF(ax, cy - 11), QPointF(ax, cy + 11))

            if mid == "time_before":
                painter.setBrush(QColor(sky)); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(ax - 22, cy), 6, 6)
            elif mid == "time_after":
                painter.setBrush(QColor(mint)); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(ax + 22, cy), 6, 6)
            elif mid == "time_during":
                self._draw_rounded(painter, QRectF(cx - 24, cy - 7, 48, 14), 5, c["known_bg"], mint, 1.4)
            elif mid == "time_until":
                self._draw_arrow(painter, QPointF(lx + 4, cy), QPointF(ax - 3, cy), mint, 2.6, head=5.5)
                painter.setPen(QPen(QColor(accent), 2.4))
                painter.drawLine(QPointF(ax, cy - 13), QPointF(ax, cy + 13))
            elif mid == "time_since":
                painter.setBrush(QColor(mint)); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(lx + 10, cy), 4.5, 4.5)
                self._draw_arrow(painter, QPointF(lx + 14, cy), QPointF(ax - 4, cy), mint, 2.6, head=5.5)
            elif mid == "time_already":
                painter.setBrush(QColor(mint)); painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(ax - 24, cy), 6, 6)
                painter.setPen(QPen(QColor(mint), 1.6, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(ax - 17, cy), QPointF(ax - 2, cy))
            elif mid == "time_still":
                self._draw_arrow(painter, QPointF(lx + 8, cy), QPointF(rx - 6, cy), sky, 2.6, head=5.5)
            elif mid == "time_yet":
                painter.setPen(QPen(QColor(gold), 2.2, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(lx + 8, cy), QPointF(ax - 5, cy))
                painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(gold), 1.8))
                painter.drawEllipse(QPointF(ax + 12, cy), 5.5, 5.5)
            elif mid == "time_soon":
                self._draw_arrow(painter, QPointF(ax + 3, cy), QPointF(ax + 20, cy), mint, 2.4, head=5.5)
            else:  # time_ago
                self._draw_arrow(painter, QPointF(ax - 3, cy), QPointF(lx + 10, cy), gold, 2.4, head=5.5)
        elif mid == "logic_cause":
            self._draw_rounded(painter, QRectF(cx - 42, cy - 12, 28, 24), 5, c["schema_shape"], stroke, 1.1)
            self._draw_rounded(painter, QRectF(cx + 14, cy - 12, 28, 24), 5, c["known_bg"], mint, 1.3)
            self._draw_arrow(painter, QPointF(cx - 12, cy), QPointF(cx + 12, cy), mint, 2.2, head=5.5)
            f = QFont("DejaVu Sans"); f.setPixelSize(10); painter.setFont(f)
            painter.setPen(QColor(c["fam_fg"])); painter.drawText(QRectF(cx - 42, cy - 12, 28, 24), Qt.AlignmentFlag.AlignCenter, "A")
            painter.setPen(QColor(c["known_fg"])); painter.drawText(QRectF(cx + 14, cy - 12, 28, 24), Qt.AlignmentFlag.AlignCenter, "B")
        elif mid == "logic_contrast":
            self._draw_rounded(painter, QRectF(cx - 44, cy - 12, 26, 24), 5, c["schema_shape"], stroke, 1.1)
            self._draw_rounded(painter, QRectF(cx + 18, cy - 12, 26, 24), 5, c["hub_bg"], accent, 1.3)
            arc = QPainterPath(QPointF(cx - 16, cy))
            arc.cubicTo(QPointF(cx - 4, cy - 18), QPointF(cx + 4, cy + 18), QPointF(cx + 16, cy))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(gold), 2.0))
            painter.drawPath(arc)
            f = QFont("DejaVu Sans"); f.setPixelSize(10); painter.setFont(f)
            painter.setPen(QColor(c["fam_fg"])); painter.drawText(QRectF(cx - 44, cy - 12, 26, 24), Qt.AlignmentFlag.AlignCenter, "A")
            painter.setPen(QColor(c["hub_fg"])); painter.drawText(QRectF(cx + 18, cy - 12, 26, 24), Qt.AlignmentFlag.AlignCenter, "B")
        elif mid == "logic_condition":
            # Diamond condition node -> branch
            dm = QPainterPath(QPointF(cx - 14, cy - 14))
            dm.lineTo(cx, cy); dm.lineTo(cx - 14, cy + 14); dm.lineTo(cx - 28, cy); dm.closeSubpath()
            painter.fillPath(dm, QColor(c["warn_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(gold), 1.6)); painter.drawPath(dm)
            self._draw_arrow(painter, QPointF(cx + 2, cy - 2), QPointF(cx + 30, cy - 11), mint, 1.9, head=5.0)
            self._draw_arrow(painter, QPointF(cx + 2, cy + 2), QPointF(cx + 30, cy + 11), stroke, 1.6, dashed=True, head=5.0)
        else:  # logic_choice
            painter.setBrush(QColor(stroke)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx - 26, cy), 4.5, 4.5)
            self._draw_arrow(painter, QPointF(cx - 21, cy), QPointF(cx + 26, cy - 11), sky, 2.0, head=5.0)
            self._draw_arrow(painter, QPointF(cx - 21, cy), QPointF(cx + 26, cy + 11), accent, 2.0, head=5.0)
        painter.restore()

    # ------------------------------------------------------------------
    # 家族 5：🧩 词根词缀积木拼装（宽幅独立渲染，绝不挤压文字！）
    # ------------------------------------------------------------------
    def _draw_morpheme_band(self, painter: QPainter, band: QRectF, motif: VisualMotif, c: dict[str, str]) -> None:
        self._draw_rounded(painter, band, 8.0, c["schema_bg"], c["canvas_bd"], 1.0)
        blocks = motif.morpheme_blocks
        if not blocks:
            return
        n = len(blocks)
        gap = 8.0
        pad_x = 10.0
        bw = min(92.0, (band.width() - pad_x * 2 - gap * (n - 1)) / max(1, n))
        total_w = n * bw + (n - 1) * gap
        bx0 = band.left() + (band.width() - total_w) / 2.0
        by = band.top() + 8.0
        bh = 38.0 if self._compact else 44.0

        role_style = {
            "prefix": (c["hub_bg"], c["accent"]),
            "root": (c["known_bg"], c["mint"]),
            "suffix": (c["warn_bg"], c["gold"]),
        }
        painter.save()
        for i, (piece, gl, role) in enumerate(blocks):
            br = QRectF(bx0 + i * (bw + gap), by, bw, bh)
            bg, bd = role_style.get(role, (c["fam_bg"], c["sky"]))
            self._draw_rounded(painter, br, 6.5, bg, bd, 1.2)
            fp = QFont("DejaVu Sans")
            fp.setPixelSize(11 if self._compact else 12)
            fp.setWeight(QFont.Weight.Medium)
            painter.setFont(fp)
            painter.setPen(QColor(c["hub_fg"]))
            painter.drawText(QRectF(br.left() + 2, br.top() + 3, br.width() - 4, bh * 0.50), Qt.AlignmentFlag.AlignCenter, piece[:10])
            fg = QFont("Noto Sans CJK SC")
            fg.setPixelSize(9 if self._compact else 10)
            painter.setFont(fg)
            painter.setPen(QColor(bd))
            painter.drawText(QRectF(br.left() + 2, br.top() + bh * 0.48, br.width() - 4, bh * 0.46), Qt.AlignmentFlag.AlignCenter, gl[:6])
            if i < n - 1:
                painter.setPen(QColor(c["sub_fg"]))
                painter.drawText(QRectF(br.right(), by, gap, bh), Qt.AlignmentFlag.AlignCenter, "+")

        # 汇总箭头与结论胶囊
        if motif.morpheme_summary:
            sum_r = QRectF(band.left() + 14, by + bh + 9.0, band.width() - 28, 22.0 if self._compact else 25.0)
            self._draw_rounded(painter, sum_r, 6.0, c["ja_bg"], c["lilac"], 1.0)
            fs = QFont("Noto Sans CJK SC")
            fs.setPixelSize(10 if self._compact else 11)
            fs.setWeight(QFont.Weight.Medium)
            painter.setFont(fs)
            painter.setPen(QColor(c["ja_fg"]))
            painter.drawText(sum_r.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignCenter, motif.morpheme_summary[:32])
        painter.restore()

    # ------------------------------------------------------------------
    # 家族 6：🏷️ 20 种高频具象概念极简矢量图标
    # ------------------------------------------------------------------
    def _draw_concept_motif(self, painter: QPainter, box: QRectF, motif: VisualMotif, c: dict[str, str]) -> None:
        cx, cy = self._draw_motif_frame(painter, box, motif.title, motif.caption, c)
        mid = motif.motif_id
        accent, stroke, fill = c["accent"], c["schema_stroke"], c["schema_shape"]
        mint, gold, sky = c["mint"], c["gold"], c["sky"]

        painter.save()
        if mid == "fire":
            fl = QPainterPath(QPointF(cx, cy - 20))
            fl.cubicTo(QPointF(cx + 16, cy - 4), QPointF(cx + 18, cy + 16), QPointF(cx, cy + 18))
            fl.cubicTo(QPointF(cx - 18, cy + 16), QPointF(cx - 16, cy - 4), QPointF(cx, cy - 20))
            painter.fillPath(fl, QColor(c["hub_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(accent), 1.9)); painter.drawPath(fl)
            inner = QPainterPath(QPointF(cx, cy - 4))
            inner.cubicTo(QPointF(cx + 7, cy + 4), QPointF(cx + 6, cy + 14), QPointF(cx, cy + 15))
            inner.cubicTo(QPointF(cx - 6, cy + 14), QPointF(cx - 7, cy + 4), QPointF(cx, cy - 4))
            painter.fillPath(inner, QColor(gold))
        elif mid == "water":
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(sky), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for dy in (-7, 5):
                wp = QPainterPath(QPointF(cx - 28, cy + dy))
                wp.quadTo(QPointF(cx - 14, cy + dy - 8), QPointF(cx, cy + dy))
                wp.quadTo(QPointF(cx + 14, cy + dy + 8), QPointF(cx + 28, cy + dy))
                painter.drawPath(wp)
        elif mid == "eye":
            ep = QPainterPath(QPointF(cx - 26, cy))
            ep.quadTo(QPointF(cx, cy - 20), QPointF(cx + 26, cy))
            ep.quadTo(QPointF(cx, cy + 20), QPointF(cx - 26, cy))
            painter.fillPath(ep, QColor(fill))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(sky), 1.8)); painter.drawPath(ep)
            painter.setBrush(QColor(accent)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx, cy), 6.5, 6.5)
        elif mid == "heart":
            ht = QPainterPath(QPointF(cx, cy + 16))
            ht.cubicTo(QPointF(cx - 24, cy + 2), QPointF(cx - 20, cy - 18), QPointF(cx, cy - 6))
            ht.cubicTo(QPointF(cx + 20, cy - 18), QPointF(cx + 24, cy + 2), QPointF(cx, cy + 16))
            painter.fillPath(ht, QColor(c["hub_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(accent), 1.9)); painter.drawPath(ht)
        elif mid == "gate":
            arch = QPainterPath(QPointF(cx - 18, cy + 17))
            arch.lineTo(cx - 18, cy - 2); arch.arcTo(QRectF(cx - 18, cy - 18, 36, 32), 180, -180); arch.lineTo(cx + 18, cy + 17)
            painter.fillPath(arch, QColor(fill))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(stroke), 1.8)); painter.drawPath(arch)
            painter.setPen(QPen(QColor(accent), 1.5))
            painter.drawLine(QPointF(cx, cy - 16), QPointF(cx, cy + 17))
        elif mid == "house":
            self._draw_rounded(painter, QRectF(cx - 18, cy - 2, 36, 20), 3, fill, stroke, 1.4)
            roof = QPainterPath(QPointF(cx - 24, cy)); roof.lineTo(cx, cy - 18); roof.lineTo(cx + 24, cy); roof.closeSubpath()
            painter.fillPath(roof, QColor(c["hub_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(accent), 1.7)); painter.drawPath(roof)
        elif mid == "road":
            painter.setPen(QPen(QColor(stroke), 1.8))
            painter.drawLine(QPointF(cx - 24, cy + 16), QPointF(cx - 7, cy - 16))
            painter.drawLine(QPointF(cx + 24, cy + 16), QPointF(cx + 7, cy - 16))
            painter.setPen(QPen(QColor(gold), 1.8, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(cx, cy + 15), QPointF(cx, cy - 15))
        elif mid == "blade":
            painter.setPen(QPen(QColor(stroke), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx - 18, cy + 16), QPointF(cx + 18, cy - 16))
            painter.setPen(QPen(QColor(accent), 2.0))
            painter.drawLine(QPointF(cx - 12, cy + 2), QPointF(cx - 2, cy + 12))
            painter.setBrush(QColor(fill)); painter.setPen(QPen(QColor(sky), 1.5))
            head = QPainterPath(QPointF(cx + 4, cy - 4)); head.lineTo(cx + 22, cy - 18); head.lineTo(cx + 12, cy + 6); head.closeSubpath()
            painter.drawPath(head)
        elif mid == "book":
            self._draw_rounded(painter, QRectF(cx - 24, cy - 14, 24, 28), 3, fill, stroke, 1.3)
            self._draw_rounded(painter, QRectF(cx, cy - 14, 24, 28), 3, fill, sky, 1.3)
            painter.setPen(QPen(QColor(accent), 1.3))
            painter.drawLine(QPointF(cx + 5, cy - 5), QPointF(cx + 18, cy - 5))
            painter.drawLine(QPointF(cx + 5, cy + 2), QPointF(cx + 16, cy + 2))
        elif mid == "clock":
            painter.setBrush(QColor(fill)); painter.setPen(QPen(QColor(sky), 1.8))
            painter.drawEllipse(QPointF(cx, cy), 17, 17)
            painter.setPen(QPen(QColor(accent), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx, cy), QPointF(cx, cy - 10))
            painter.drawLine(QPointF(cx, cy), QPointF(cx + 8, cy + 4))
        elif mid == "star":
            st = QPainterPath()
            for i in range(10):
                ang = math.radians(-90 + i * 36)
                rr = 17.0 if i % 2 == 0 else 7.2
                pt = QPointF(cx + rr * math.cos(ang), cy + rr * math.sin(ang))
                if i == 0:
                    st.moveTo(pt)
                else:
                    st.lineTo(pt)
            st.closeSubpath()
            painter.fillPath(st, QColor(c["warn_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(gold), 1.7)); painter.drawPath(st)
        elif mid == "moon":
            painter.setBrush(QColor(gold)); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx - 2, cy), 15, 15)
            painter.setBrush(QColor(c["schema_bg"]))
            painter.drawEllipse(QPointF(cx + 6, cy - 3), 13, 13)
        elif mid == "mountain":
            m1 = QPainterPath(QPointF(cx - 28, cy + 16)); m1.lineTo(cx - 4, cy - 16); m1.lineTo(cx + 16, cy + 16); m1.closeSubpath()
            m2 = QPainterPath(QPointF(cx - 2, cy + 16)); m2.lineTo(cx + 14, cy - 8); m2.lineTo(cx + 30, cy + 16); m2.closeSubpath()
            painter.fillPath(m2, QColor(fill)); painter.fillPath(m1, QColor(c["known_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(mint), 1.6)); painter.drawPath(m1); painter.drawPath(m2)
        elif mid == "tree":
            painter.setPen(QPen(QColor(gold), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx, cy + 16), QPointF(cx, cy + 2))
            painter.setBrush(QColor(c["known_bg"])); painter.setPen(QPen(QColor(mint), 1.8))
            painter.drawEllipse(QPointF(cx, cy - 6), 15, 13)
        elif mid == "crown":
            cr = QPainterPath(QPointF(cx - 20, cy + 12))
            cr.lineTo(cx - 22, cy - 8); cr.lineTo(cx - 8, cy + 1); cr.lineTo(cx, cy - 13)
            cr.lineTo(cx + 8, cy + 1); cr.lineTo(cx + 22, cy - 8); cr.lineTo(cx + 20, cy + 12); cr.closeSubpath()
            painter.fillPath(cr, QColor(c["warn_bg"]))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(gold), 1.7)); painter.drawPath(cr)
        elif mid == "coin":
            painter.setBrush(QColor(c["warn_bg"])); painter.setPen(QPen(QColor(gold), 1.9))
            painter.drawEllipse(QPointF(cx, cy), 16, 16)
            painter.drawEllipse(QPointF(cx, cy), 11, 11)
        elif mid == "world":
            painter.setBrush(QColor(fill)); painter.setPen(QPen(QColor(sky), 1.7))
            painter.drawEllipse(QPointF(cx, cy), 17, 17)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 8, 17)
            painter.drawLine(QPointF(cx - 17, cy), QPointF(cx + 17, cy))
        elif mid == "key":
            painter.setBrush(QColor(c["warn_bg"])); painter.setPen(QPen(QColor(gold), 1.9))
            painter.drawEllipse(QPointF(cx - 14, cy), 9, 9)
            painter.drawLine(QPointF(cx - 5, cy), QPointF(cx + 22, cy))
            painter.drawLine(QPointF(cx + 14, cy), QPointF(cx + 14, cy + 8))
            painter.drawLine(QPointF(cx + 20, cy), QPointF(cx + 20, cy + 6))
        elif mid == "hand":
            self._draw_rounded(painter, QRectF(cx - 11, cy - 2, 22, 17), 6, fill, mint, 1.5)
            painter.setPen(QPen(QColor(mint), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for dx in (-8, -3, 3, 8):
                painter.drawLine(QPointF(cx + dx, cy - 2), QPointF(cx + dx, cy - 13))
        else:  # voice
            self._draw_rounded(painter, QRectF(cx - 22, cy - 14, 44, 24), 8, fill, sky, 1.6)
            painter.setPen(QPen(QColor(accent), 1.5))
            painter.drawLine(QPointF(cx - 12, cy - 4), QPointF(cx + 12, cy - 4))
            painter.drawLine(QPointF(cx - 12, cy + 3), QPointF(cx + 4, cy + 3))
        painter.restore()

    def _draw_motif_visual(self, painter: QPainter, box: QRectF, motif: VisualMotif, c: dict[str, str]) -> None:
        fam = motif.family
        if fam == "spatial":
            self._draw_spatial_motif(painter, box, motif, c)
        elif fam == "force":
            self._draw_force_motif(painter, box, motif, c)
        elif fam == "scale":
            self._draw_scale_motif(painter, box, motif, c)
        elif fam == "emotion":
            self._draw_emotion_motif(painter, box, motif, c)
        elif fam == "time_logic":
            self._draw_time_logic_motif(painter, box, motif, c)
        else:
            self._draw_concept_motif(painter, box, motif, c)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self._data is None:
            return
        c = self._palette_tokens()
        w, h = float(self.width()), float(self.height())
        if w < 120 or h < 60:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        outer = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        self._draw_rounded(painter, outer, 9.0, c["canvas_bg"], c["canvas_bd"], 1.0)

        # 顶部轻提示标题
        hdr_font = QFont("Noto Sans CJK SC")
        hdr_font.setPixelSize(10 if self._compact else 11)
        hdr_font.setWeight(QFont.Weight.Medium)
        painter.setFont(hdr_font)
        painter.setPen(QColor(c["hdr"]))
        painter.drawText(
            QRectF(10, 5, w - 20, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._data.header_hint or "🕸 联想记忆微图谱",
        )

        self._hit_rects.clear()
        top_y = 24.0
        inner_h = h - top_y - 8.0
        left_x = 10.0
        motif = self._data.effective_motif
        nodes = self._data.nodes

        # 布局分支 A：🧩 词根积木（顶部全宽积木带 + 下方并排可点击 🇯🇵 节点）
        if motif is not None and motif.family == "morpheme":
            band_h = 80.0 if self._compact else 92.0
            band_rect = QRectF(left_x, top_y, w - 20.0, min(band_h, inner_h))
            self._draw_morpheme_band(painter, band_rect, motif, c)
            if nodes:
                row_y = band_rect.bottom() + 7.0
                row_h = max(26.0, h - row_y - 7.0)
                gap_x = 7.0
                cols = min(2, len(nodes))
                cw = (w - 20.0 - gap_x * (cols - 1)) / cols
                for idx, node in enumerate(nodes[:cols]):
                    nrect = QRectF(left_x + idx * (cw + gap_x), row_y, cw, row_h)
                    nbg, nbd, nfg = self._node_colors(node, c)
                    hovered = idx == self._hover_idx and bool(node.target_term)
                    self._draw_rounded(
                        painter, nrect, 7.0, nbg, c["accent"] if hovered else nbd, 1.5 if hovered else 1.0, dashed=node.dashed
                    )
                    if node.target_term:
                        self._hit_rects.append((nrect, node))
                    lf = QFont("Noto Sans CJK JP")
                    lf.setPixelSize(10.5 if self._compact else 11.5)
                    lf.setWeight(QFont.Weight.Medium)
                    painter.setFont(lf)
                    painter.setPen(QColor(nfg))
                    painter.drawText(nrect.adjusted(7, 0, -7, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, node.label)
            painter.end()
            return

        # 布局分支 B：左侧认知图形框（若无右侧节点则居中全宽） OR 传统中心词枢纽
        if motif is not None:
            left_w = (w - 20.0) if not nodes else min(138.0 if self._compact else 178.0, w * 0.39)
            motif_rect = QRectF(left_x, top_y, left_w, inner_h)
            self._draw_motif_visual(painter, motif_rect, motif, c)
            hub_anchor_x = motif_rect.right()
            hub_anchor_y = motif_rect.center().y()
        else:
            left_w = min(116.0 if self._compact else 156.0, w * 0.34)
            has_note = bool(self._data.bottom_note_text)
            hub_h = 44.0 if self._compact else 50.0
            hub_y = top_y + (6.0 if has_note else max(4.0, (inner_h - hub_h) / 2.0))
            hub_rect = QRectF(left_x, hub_y, left_w, hub_h)
            hub_anchor_x = hub_rect.right()
            hub_anchor_y = hub_rect.center().y()

            if has_note:
                note_y = hub_rect.bottom() + 10.0
                note_h = max(32.0, h - note_y - 7.0)
                note_w = left_w + (26.0 if not nodes else 0.0)
                note_rect = QRectF(left_x, note_y, min(note_w, w - 20.0), note_h)
                n_bg = c["warn_bg"] if self._data.bottom_note_kind == "warn" else c["fam_bg"]
                n_bd = c["warn_bd"] if self._data.bottom_note_kind == "warn" else c["fam_bd"]
                n_fg = c["warn_fg"] if self._data.bottom_note_kind == "warn" else c["fam_fg"]
                painter.setPen(QPen(QColor(n_bd), 1.2, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(hub_rect.center().x(), hub_rect.bottom()), QPointF(hub_rect.center().x(), note_rect.top()))
                self._draw_rounded(painter, note_rect, 7.0, n_bg, n_bd, 1.0, dashed=True)
                nf = QFont("Noto Sans CJK SC")
                nf.setPixelSize(9.5 if self._compact else 10.5)
                nf.setWeight(QFont.Weight.Medium)
                painter.setFont(nf)
                painter.setPen(QColor(n_fg))
                painter.drawText(
                    note_rect.adjusted(6, 3, -6, -3),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap,
                    self._data.bottom_note_text[:34] + ("…" if len(self._data.bottom_note_text) > 34 else ""),
                )

            self._draw_rounded(painter, hub_rect, 10.0, c["hub_bg"], c["hub_bd"], 1.4)
            cf = QFont("Noto Sans", -1)
            cf.setPixelSize(13 if self._compact else 15)
            cf.setWeight(QFont.Weight.Medium)
            painter.setFont(cf)
            painter.setPen(QColor(c["hub_fg"]))
            if self._data.center_sub:
                painter.drawText(
                    QRectF(hub_rect.left() + 5, hub_rect.top() + 4, hub_rect.width() - 10, 19),
                    Qt.AlignmentFlag.AlignCenter,
                    self._data.center_title[:14],
                )
                sf = QFont("DejaVu Sans")
                sf.setPixelSize(10 if self._compact else 11)
                painter.setFont(sf)
                painter.setPen(QColor(c["hub_sub"]))
                painter.drawText(
                    QRectF(hub_rect.left() + 4, hub_rect.top() + 23, hub_rect.width() - 8, 17),
                    Qt.AlignmentFlag.AlignCenter,
                    self._data.center_sub[:16],
                )
            else:
                painter.drawText(
                    hub_rect.adjusted(5, 2, -5, -2),
                    Qt.AlignmentFlag.AlignCenter,
                    self._data.center_title[:14],
                )

        # 右侧：Bézier 曲线 + 辐射联想节点（点击日语节点可就地翻面查音调！）
        if nodes:
            bridge_gap = 36.0 if self._compact else 50.0
            right_x = left_x + left_w + bridge_gap
            right_w = max(80.0, w - right_x - 10.0)
            n_cnt = len(nodes)
            gap_y = 5.0 if self._compact else 7.0
            node_h = min(32.0 if self._compact else 38.0, (inner_h - gap_y * max(0, n_cnt - 1)) / n_cnt)
            total_h = n_cnt * node_h + max(0, n_cnt - 1) * gap_y
            start_y = top_y + max(0.0, (inner_h - total_h) / 2.0)

            for idx, node in enumerate(nodes):
                ny = start_y + idx * (node_h + gap_y)
                nrect = QRectF(right_x, ny, right_w, node_h)
                nbg, nbd, nfg = self._node_colors(node, c)
                hovered = idx == self._hover_idx and bool(node.target_term)

                p_start = QPointF(hub_anchor_x, hub_anchor_y + (idx - (n_cnt - 1) / 2.0) * 6.0)
                p_end = QPointF(nrect.left(), nrect.center().y())
                mx = (p_start.x() + p_end.x()) / 2.0
                edge_path = QPainterPath(p_start)
                edge_path.cubicTo(QPointF(mx, p_start.y()), QPointF(mx, p_end.y()), p_end)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(
                    QPen(
                        QColor(c["accent"] if hovered else nbd),
                        1.8 if hovered else 1.2,
                        Qt.PenStyle.DashLine if node.dashed else Qt.PenStyle.SolidLine,
                    )
                )
                painter.drawPath(edge_path)

                if node.edge_tag and bridge_gap >= 34.0:
                    tag_rect = QRectF(mx - 15.0, (p_start.y() + p_end.y()) / 2.0 - 7.5, 30.0, 15.0)
                    self._draw_rounded(painter, tag_rect, 4.5, c["edge_lbl_bg"], nbd, 0.7)
                    ef = QFont("Noto Sans CJK SC")
                    ef.setPixelSize(8.5 if self._compact else 9.5)
                    ef.setWeight(QFont.Weight.Medium)
                    painter.setFont(ef)
                    painter.setPen(QColor(nbd))
                    painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, node.edge_tag[:3])

                self._draw_rounded(
                    painter,
                    nrect,
                    7.5,
                    nbg,
                    c["accent"] if hovered else nbd,
                    1.6 if hovered else 1.1,
                    dashed=node.dashed,
                )
                if node.target_term:
                    self._hit_rects.append((nrect, node))

                lf = QFont("Noto Sans CJK JP")
                lf.setPixelSize(11 if self._compact else 12)
                lf.setWeight(QFont.Weight.Medium)
                painter.setFont(lf)
                painter.setPen(QColor(nfg))
                if node.sub_label and node_h >= 29.0:
                    painter.drawText(
                        QRectF(nrect.left() + 8, nrect.top() + 2, nrect.width() - 14, node_h * 0.54),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        node.label,
                    )
                    sf2 = QFont("Noto Sans CJK SC")
                    sf2.setPixelSize(9.5 if self._compact else 10.5)
                    painter.setFont(sf2)
                    painter.setPen(QColor(c["sub_fg"]))
                    painter.drawText(
                        QRectF(nrect.left() + 8, nrect.top() + node_h * 0.50, nrect.width() - 14, node_h * 0.46),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        node.sub_label,
                    )
                else:
                    painter.drawText(
                        nrect.adjusted(8, 1, -8, -1),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        node.label,
                    )

        painter.end()

    def _hit_index_at(self, pos: QPointF) -> int:
        for i, (rect, _node) in enumerate(self._hit_rects):
            if rect.contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        hit = self._hit_index_at(event.position())
        if hit != self._hover_idx:
            self._hover_idx = hit
            if hit >= 0:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_index_at(event.position())
            if hit >= 0:
                _rect, node = self._hit_rects[hit]
                if node.target_term:
                    self.node_clicked.emit(node.kind, node.target_term)
                    event.accept()
                    return
        super().mousePressEvent(event)
