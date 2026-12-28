"""悬停与主面板通用「原生 QPainter 互动联想记忆图形」组件（<1ms 矢量绘制，零定时动画、零风扇负载）。

支持三种视觉形态：
1. 英文实词联想微图谱：中心词 + IPA ── Bézier 曲线 ──▶ 🇯🇵 日语熟词锚点(✓) / 音读近义 / 词族 / 词根助记 / ⚠️ 和制英语警示
2. 英语核心介词空间意象简图（Image Schema）：20+ 核心空间介词（through/over/across/in/on/off/into/between/...）矢量空间示意图 + 英日联想
3. 日语词联想微图谱：中心日语词 ──▶ 🇬🇧 英文联动 / 易混自他动词 / ✓ 已学同字词族与复合词
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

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
    spatial_schema: str = ""        # 非空时左侧绘制矢量空间意象简图
    header_hint: str = ""

    @property
    def has_content(self) -> bool:
        return bool(self.center_title and (self.nodes or self.bottom_note_text or self.spatial_schema))


_SCHEMA_CAPTIONS: dict[str, tuple[str, str]] = {
    "in": ("in · 立体内部", "被空间完全包裹在里面"),
    "on": ("on · 紧贴表面", "紧贴并接触在表面之上"),
    "at": ("at · 聚焦一点", "精准落在某一点/时刻"),
    "into": ("into · 进入内部", "从外部动态进入里面"),
    "onto": ("onto · 落到表面", "动态移动并落到表面"),
    "out": ("out · 向外穿出", "从内部向外扩散/脱离"),
    "through": ("through · 内部贯穿", "从一端进入内部直达另一端"),
    "across": ("across · 平面横跨", "从平面表面一侧横跨到另一侧"),
    "over": ("over · 上方越过", "呈弧线从上方越过或覆盖"),
    "under": ("under · 正下方", "位于下方或受其支配"),
    "up": ("up · 向上/彻底", "向上升高，亦表「完全/彻底」"),
    "down": ("down · 向下/平息", "向下降低，亦表「低落/记下」"),
    "off": ("off · 分离断开", "从原本接触的状态脱离断开"),
    "around": ("around · 环绕周围", "围绕中心一圈或在四周"),
    "between": ("between · 两者之间", "夹在两个界标正中间"),
    "against": ("against · 逆向抵住", "逆向对抗或紧贴抵住"),
    "from": ("from · 起点出发", "从源头/起点向外离开"),
    "to": ("to · 朝向目标", "朝向终点或指向目标动作"),
    "behind": ("behind · 在其背后", "隐藏或落后在主体的后方"),
    "without": ("without · 排除在外", "不包含在内、缺乏/不做…"),
    "along": ("along · 沿着平行", "顺着线条方向平行前进"),
}


def build_english_memory_graph(bridge: Any) -> MemoryGraphData | None:
    """从 EnglishBridgeInfo 组装联想记忆微图谱数据。"""
    if bridge is None or not getattr(bridge, "lemma", ""):
        return None
    if getattr(bridge, "is_proper_noun", False):
        return None

    nodes: list[MemoryGraphNode] = []
    seen_labels: set[str] = set()

    # 1) 🇯🇵 日语联动节点（最多 2~3 个，熟词 ✓ 优先）
    for idx, item in enumerate(getattr(bridge, "ja_links", [])[:3]):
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

    # 2) 若有片假名对应但未出现在前 3 条日语中，补充片假名节点
    kata = getattr(bridge, "katakana", "")
    if kata and kata not in seen_labels and len(nodes) < 3:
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

    # 3) ECDICT 派生词族节点（仅在非空间意象模式下展示，保持画面清爽）
    schema = getattr(bridge, "spatial_schema", "") or ""
    if not schema:
        for w, p_tag, short_zh in getattr(bridge, "word_family", [])[:2]:
            if len(nodes) >= 4:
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

    data = MemoryGraphData(
        center_title=bridge.lemma,
        center_sub=getattr(bridge, "display_ipa", "") or getattr(bridge, "ipa", ""),
        nodes=nodes,
        bottom_note_title=bottom_title,
        bottom_note_text=bottom_text,
        bottom_note_kind=bottom_kind,
        spatial_schema=schema if schema in _SCHEMA_CAPTIONS else "",
        header_hint=(
            "🧭 核心空间意象简图 & 英日联想"
            if schema in _SCHEMA_CAPTIONS
            else "🕸 联想记忆微图谱（点击 🇯🇵 节点就地翻看音调）"
        ),
    )
    return data if data.has_content else None


def build_japanese_memory_graph(
    term: str,
    reading: str = "",
    *,
    en_hint: str = "",
    assoc_tree: Any = None,
) -> MemoryGraphData | None:
    """从日语词 + 反向英文联动 + WordAssociationTree 组装日语联想记忆微图谱。"""
    if not term:
        return None
    nodes: list[MemoryGraphNode] = []
    seen: set[str] = {term}

    if en_hint:
        nodes.append(
            MemoryGraphNode(
                label=f"EN · {en_hint}",
                sub_label="英日双向巩固",
                edge_tag="英语",
                kind="en",
                target_term="",
            )
        )

    if assoc_tree is not None:
        for n in getattr(assoc_tree, "confusables", [])[:2]:
            if n.term in seen or len(nodes) >= 4:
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
            if n.term in seen or len(nodes) >= 4:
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

    if not nodes:
        return None
    return MemoryGraphData(
        center_title=term,
        center_sub=reading if reading and reading != term else "",
        nodes=nodes,
        header_hint="🕸 联想记忆微图谱（点击日语节点跳查）",
    )


class WordMemoryGraphWidget(QWidget):
    """纯 QPainter 矢量联想记忆微图谱与空间意象简图（支持点击日语节点就地翻转/跳查）。"""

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
        if self._data.spatial_schema:
            return 146 if self._compact else 174
        n_nodes = max(1, len(self._data.nodes))
        row_h = 30 if self._compact else 36
        gap = 6 if self._compact else 8
        nodes_h = n_nodes * row_h + max(0, n_nodes - 1) * gap
        extra_note = (38 if self._compact else 44) if self._data.bottom_note_text else 0
        base = 28 + max(64, nodes_h) + (8 if extra_note else 6)
        # 底部注释可紧贴左侧中心节点下方，无需叠加全部节点高度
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
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, QColor(fill))
        pen = QPen(
            QColor(border),
            width,
            Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine,
        )
        painter.setPen(pen)
        painter.drawPath(path)

    def _draw_arrow(
        self,
        painter: QPainter,
        p1: QPointF,
        p2: QPointF,
        color: str,
        width: float = 2.2,
        dashed: bool = False,
    ) -> None:
        pen = QPen(
            QColor(color),
            width,
            Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
        )
        painter.setPen(pen)
        painter.drawLine(p1, p2)
        angle = math.atan2(p2.y() - p1.y(), p2.x() - p1.x())
        head = 6.5
        a1 = QPointF(p2.x() - head * math.cos(angle - 0.55), p2.y() - head * math.sin(angle - 0.55))
        a2 = QPointF(p2.x() - head * math.cos(angle + 0.55), p2.y() - head * math.sin(angle + 0.55))
        solid = QPen(QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(solid)
        painter.drawLine(p2, a1)
        painter.drawLine(p2, a2)

    def _draw_spatial_schema(self, painter: QPainter, box: QRectF, schema: str, c: dict[str, str]) -> None:
        """绘制 20+ 核心英语空间介词的原生矢量意象简图。"""
        self._draw_rounded(painter, box, 8.0, c["schema_bg"], c["canvas_bd"], 1.0)
        cap_title, cap_desc = _SCHEMA_CAPTIONS.get(schema, (schema, ""))

        tf = QFont("Noto Sans CJK SC")
        tf.setPixelSize(10 if self._compact else 11)
        tf.setWeight(QFont.Weight.Medium)
        painter.setFont(tf)
        painter.setPen(QColor(c["fam_fg"]))
        painter.drawText(
            QRectF(box.left() + 4, box.top() + 4, box.width() - 8, 15),
            Qt.AlignmentFlag.AlignCenter,
            cap_title,
        )

        cx = box.center().x()
        cy = box.top() + (box.height() - 16) * 0.52 + 6
        accent = c["accent"]
        stroke = c["schema_stroke"]
        shape_fill = c["schema_shape"]

        if schema == "through":
            cube = QRectF(cx - 22, cy - 18, 44, 36)
            self._draw_rounded(painter, cube, 6, shape_fill, stroke, 1.3)
            painter.setPen(QPen(QColor(accent), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(box.left() + 10, cy), QPointF(cube.left(), cy))
            painter.setPen(QPen(QColor(accent), 2.0, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cube.left() + 3, cy), QPointF(cube.right() - 3, cy))
            self._draw_arrow(painter, QPointF(cube.right(), cy), QPointF(box.right() - 10, cy), accent, 2.2)
        elif schema == "across":
            plane = QRectF(cx - 34, cy + 4, 68, 12)
            self._draw_rounded(painter, plane, 4, shape_fill, stroke, 1.2)
            self._draw_arrow(painter, QPointF(cx - 40, cy - 2), QPointF(cx + 40, cy - 2), accent, 2.2)
        elif schema == "over":
            hill = QRectF(cx - 18, cy - 4, 36, 22)
            self._draw_rounded(painter, hill, 10, shape_fill, stroke, 1.3)
            arc = QPainterPath(QPointF(cx - 38, cy + 12))
            arc.quadTo(QPointF(cx, cy - 30), QPointF(cx + 36, cy + 8))
            painter.setPen(QPen(QColor(accent), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(arc)
            self._draw_arrow(painter, QPointF(cx + 28, cy + 2), QPointF(cx + 38, cy + 10), accent, 2.2)
        elif schema == "under":
            bar = QRectF(cx - 34, cy - 16, 68, 10)
            self._draw_rounded(painter, bar, 4, shape_fill, stroke, 1.3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy + 10), 7, 7)
        elif schema == "in":
            box_in = QRectF(cx - 24, cy - 18, 48, 36)
            self._draw_rounded(painter, box_in, 7, shape_fill, stroke, 1.4)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy), 7, 7)
        elif schema == "on":
            surf = QRectF(cx - 34, cy + 6, 68, 10)
            self._draw_rounded(painter, surf, 4, shape_fill, stroke, 1.3)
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
            box_in = QRectF(cx - 6, cy - 18, 42, 36)
            self._draw_rounded(painter, box_in, 7, shape_fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 38, cy), QPointF(cx + 15, cy), accent, 2.2)
        elif schema == "onto":
            surf = QRectF(cx - 8, cy + 8, 44, 10)
            self._draw_rounded(painter, surf, 4, shape_fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 34, cy - 12), QPointF(cx + 12, cy + 4), accent, 2.2)
        elif schema == "out":
            box_in = QRectF(cx - 36, cy - 18, 40, 36)
            self._draw_rounded(painter, box_in, 7, shape_fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 16, cy), QPointF(cx + 38, cy), accent, 2.2)
        elif schema == "off":
            surf = QRectF(cx - 36, cy + 8, 44, 10)
            self._draw_rounded(painter, surf, 4, shape_fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 14, cy + 4), QPointF(cx + 28, cy - 14), accent, 2.2)
        elif schema == "up":
            self._draw_arrow(painter, QPointF(cx, cy + 18), QPointF(cx, cy - 18), accent, 2.4)
        elif schema == "down":
            self._draw_arrow(painter, QPointF(cx, cy - 18), QPointF(cx, cy + 18), accent, 2.4)
        elif schema == "around":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(stroke))
            painter.drawEllipse(QPointF(cx, cy), 8, 8)
            painter.setPen(QPen(QColor(accent), 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 20, 16)
        elif schema == "between":
            self._draw_rounded(painter, QRectF(cx - 32, cy - 16, 14, 32), 4, shape_fill, stroke, 1.2)
            self._draw_rounded(painter, QRectF(cx + 18, cy - 16, 14, 32), 4, shape_fill, stroke, 1.2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent))
            painter.drawEllipse(QPointF(cx, cy), 7, 7)
        elif schema == "against":
            self._draw_rounded(painter, QRectF(cx + 14, cy - 18, 12, 36), 4, shape_fill, stroke, 1.3)
            self._draw_arrow(painter, QPointF(cx - 32, cy), QPointF(cx + 12, cy), accent, 2.2)
        elif schema == "from":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(stroke))
            painter.drawEllipse(QPointF(cx - 26, cy), 6, 6)
            self._draw_arrow(painter, QPointF(cx - 18, cy), QPointF(cx + 32, cy), accent, 2.2)
        elif schema == "to":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(stroke))
            painter.drawEllipse(QPointF(cx + 28, cy), 6, 6)
            self._draw_arrow(painter, QPointF(cx - 32, cy), QPointF(cx + 19, cy), accent, 2.2)
        elif schema == "behind":
            painter.setPen(QPen(QColor(accent), 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx - 14, cy - 2), 9, 9)
            self._draw_rounded(painter, QRectF(cx - 4, cy - 14, 24, 28), 5, shape_fill, stroke, 1.4)
        elif schema == "without":
            painter.setPen(QPen(QColor(stroke), 1.4))
            painter.setBrush(QColor(shape_fill))
            painter.drawEllipse(QPointF(cx, cy), 14, 14)
            painter.setPen(QPen(QColor(accent), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx - 13, cy + 13), QPointF(cx + 13, cy - 13))
        else:  # along
            painter.setPen(QPen(QColor(stroke), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(cx - 34, cy + 8), QPointF(cx + 34, cy + 8))
            self._draw_arrow(painter, QPointF(cx - 32, cy - 4), QPointF(cx + 32, cy - 4), accent, 2.2)

        df = QFont("Noto Sans CJK SC")
        df.setPixelSize(9.5 if self._compact else 10.5)
        painter.setFont(df)
        painter.setPen(QColor(c["sub_fg"]))
        painter.drawText(
            QRectF(box.left() + 4, box.bottom() - 22, box.width() - 8, 19),
            Qt.AlignmentFlag.AlignCenter,
            cap_desc[:14],
        )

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

        # 左侧：空间意象简图 OR 中心词枢纽 (+ 底部词根/和制辨析卡)
        if self._data.spatial_schema:
            left_w = min(132.0 if self._compact else 166.0, w * 0.37)
            schema_rect = QRectF(left_x, top_y, left_w, inner_h)
            self._draw_spatial_schema(painter, schema_rect, self._data.spatial_schema, c)
            hub_anchor_x = schema_rect.right()
            hub_anchor_y = schema_rect.center().y()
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
                note_w = left_w + (26.0 if not self._data.nodes else 0.0)
                note_rect = QRectF(left_x, note_y, min(note_w, w - 20.0), note_h)
                n_bg = c["warn_bg"] if self._data.bottom_note_kind == "warn" else c["fam_bg"]
                n_bd = c["warn_bd"] if self._data.bottom_note_kind == "warn" else c["fam_bd"]
                n_fg = c["warn_fg"] if self._data.bottom_note_kind == "warn" else c["fam_fg"]
                # 虚线连接到中心词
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

            # 绘制中心词枢纽节点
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
        nodes = self._data.nodes
        if nodes:
            bridge_gap = 38.0 if self._compact else 52.0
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

                # Bézier 曲线连接
                p_start = QPointF(hub_anchor_x, hub_anchor_y + (idx - (n_cnt - 1) / 2.0) * 6.0)
                p_end = QPointF(nrect.left(), nrect.center().y())
                mx = (p_start.x() + p_end.x()) / 2.0
                edge_path = QPainterPath(p_start)
                edge_path.cubicTo(QPointF(mx, p_start.y()), QPointF(mx, p_end.y()), p_end)
                edge_pen = QPen(
                    QColor(c["accent"] if hovered else nbd),
                    1.8 if hovered else 1.2,
                    Qt.PenStyle.DashLine if node.dashed else Qt.PenStyle.SolidLine,
                )
                painter.setPen(edge_pen)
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

                # 节点框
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

                # 节点主文字与副说明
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
