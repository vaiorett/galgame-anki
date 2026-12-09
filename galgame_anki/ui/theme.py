"""轻量化・二次元化双主题样式表（🌸 樱雾轻透 / 🌙 星夜琉璃）。"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Qt 富文本（QTextBrowser / QLabel HTML）默认会把 <b> / <strong> / <h1-3> 渲染为 700 (Bold)，
# 在 Noto Sans CJK TC 上偏粗；统一下调一档至原生俐落的 500 (Medium)。
RICHTEXT_WEIGHT_CSS = "b, strong, h1, h2, h3, h4, th { font-weight: 500; }"

_SOFT_BOLD_OPEN_RE = re.compile(r"<(?:b|strong)>")
_SOFT_BOLD_CLOSE_RE = re.compile(r"</(?:b|strong)>")


def apply_soft_bold_document(browser: object) -> None:
    """为 QTextBrowser 套用柔和字重样式表，让 <b> / <strong> / <h*> 降一档至 500。"""
    doc = getattr(browser, "document", lambda: None)()
    if doc is not None:
        doc.setDefaultStyleSheet(RICHTEXT_WEIGHT_CSS)


def soften_rich_html(html_text: str) -> str:
    """将 QLabel 富文本中的 <b> / <strong> 转为 font-weight:500（避免 Qt QLabel 默认 700 过粗）。"""
    if not html_text:
        return html_text
    out = _SOFT_BOLD_OPEN_RE.sub('<span style="font-weight:500;">', html_text)
    out = _SOFT_BOLD_CLOSE_RE.sub("</span>", out)
    return out


@dataclass(frozen=True)
class ThemePalette:
    name: str
    bg_window: str
    bg_surface: str
    bg_card: str
    bg_input: str
    border: str
    border_accent: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent_pink: str
    accent_pink_hover: str
    accent_lilac: str
    accent_mint: str
    accent_gold: str
    pill_ok_bg: str
    pill_ok_fg: str
    pill_warn_bg: str
    pill_warn_fg: str
    pill_info_bg: str
    pill_info_fg: str
    overlay_bg: str
    overlay_border: str
    popup_bg: str
    token_selected_bg: str
    token_selected_fg: str
    token_1t_bg: str
    token_1t_fg: str
    token_1t_line: str
    token_hover_bg: str


SAKURA_PALETTE = ThemePalette(
    name="sakura",
    # 温润暖纸护眼浅色（仿电子纸低眩光色温，完全去除纯白 #FFFFFF 与萤光粉刺眼感）
    bg_window="#f1ede4",
    bg_surface="#eae4d8",
    bg_card="#f7f4ec",
    bg_input="#e5dfd1",
    border="#d4ccbc",
    border_accent="#b8848e",
    text_primary="#2d2a26",
    text_secondary="#565047",
    text_muted="#787166",
    accent_pink="#9c5a69",
    accent_pink_hover="#864b59",
    accent_lilac="#5b6d8a",
    accent_mint="#3d7862",
    accent_gold="#9a6e30",
    pill_ok_bg="#dfe9e2",
    pill_ok_fg="#2e6350",
    pill_warn_bg="#eee4d2",
    pill_warn_fg="#855b22",
    pill_info_bg="#e8dfe1",
    pill_info_fg="#7e4754",
    overlay_bg="rgba(244, 240, 231, 238)",
    overlay_border="rgba(184, 132, 142, 150)",
    popup_bg="rgba(245, 241, 233, 246)",
    token_selected_bg="rgba(156, 90, 105, 0.16)",
    token_selected_fg="#7c3f4d",
    token_1t_bg="rgba(154, 110, 48, 0.15)",
    token_1t_fg="#80581f",
    token_1t_line="#b58942",
    token_hover_bg="rgba(156, 90, 105, 0.10)",
)

STARLIGHT_PALETTE = ThemePalette(
    name="starlight",
    # 暮夜柔雾护眼深色（中性炭岩暖灰底＋柔暖象牙字，去蓝光偏色与高饱和萤光刺眼感）
    bg_window="#1b1e24",
    bg_surface="#21252d",
    bg_card="#272c35",
    bg_input="#1e2229",
    border="#3b4252",
    border_accent="#9b727d",
    text_primary="#e6e2d8",
    text_secondary="#beb8ac",
    text_muted="#928d83",
    accent_pink="#c98b99",
    accent_pink_hover="#b57785",
    accent_lilac="#96aac8",
    accent_mint="#7db59b",
    accent_gold="#d8b679",
    pill_ok_bg="#233630",
    pill_ok_fg="#93c7af",
    pill_warn_bg="#382f22",
    pill_warn_fg="#dfbf84",
    pill_info_bg="#342830",
    pill_info_fg="#d9a5b1",
    overlay_bg="rgba(24, 28, 35, 230)",
    overlay_border="rgba(116, 128, 150, 140)",
    popup_bg="rgba(29, 33, 41, 240)",
    token_selected_bg="rgba(201, 139, 153, 0.22)",
    token_selected_fg="#f0cfd6",
    token_1t_bg="rgba(216, 182, 121, 0.16)",
    token_1t_fg="#ebd4a2",
    token_1t_line="#c9a565",
    token_hover_bg="rgba(201, 139, 153, 0.14)",
)

PALETTES: dict[str, ThemePalette] = {
    "sakura": SAKURA_PALETTE,
    "starlight": STARLIGHT_PALETTE,
}


def get_palette(theme_name: str) -> ThemePalette:
    return PALETTES.get(theme_name, SAKURA_PALETTE)


def build_stylesheet(theme_name: str = "sakura") -> str:
    p = get_palette(theme_name)
    btn_bg = "#eae4d8" if p.name == "sakura" else "#2e3440"
    btn_hover = "#e0d8c8" if p.name == "sakura" else "#38404f"
    primary_bg = "#9c5a69" if p.name == "sakura" else "#8f5967"
    primary_hover = "#864b59" if p.name == "sakura" else "#a26776"
    primary_fg = "#f7f4ec" if p.name == "sakura" else "#f2eee6"
    mine_text = "#f7f4ec" if p.name == "sakura" else "#1b1e24"

    return f"""
QWidget {{
    background-color: {p.bg_window};
    color: {p.text_primary};
    font-family: "Noto Sans CJK TC", "Noto Sans CJK JP", "Noto Sans", sans-serif;
    font-size: 13px;
}}

QMainWindow, QDialog {{
    background-color: {p.bg_window};
}}

QFrame#TopBar {{
    background-color: {p.bg_surface};
    border-bottom: 1px solid {p.border};
}}

QFrame#CardPanel {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 14px;
}}

QFrame#SentencePanel {{
    background-color: {p.bg_card};
    border: 1.5px solid {p.border_accent};
    border-radius: 16px;
}}

QPushButton {{
    background-color: {btn_bg};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: 10px;
    padding: 5px 11px;
    font-weight: 400;
}}

QPushButton:hover {{
    background-color: {btn_hover};
    border-color: {p.border_accent};
}}

QPushButton:pressed {{
    background-color: {p.bg_input};
}}

QPushButton:disabled {{
    background-color: {p.bg_input};
    color: {p.text_muted};
    border-color: {p.border};
}}

QPushButton#PrimaryBtn {{
    background-color: {primary_bg};
    color: {primary_fg};
    border: 1px solid {primary_bg};
    font-weight: 500;
    padding: 6px 14px;
}}

QPushButton#PrimaryBtn:hover {{
    background-color: {primary_hover};
}}

QPushButton#MineBtn {{
    background-color: {primary_bg};
    color: {primary_fg};
    border: 1px solid {primary_bg};
    border-radius: 12px;
    font-weight: 500;
    padding: 7px 16px;
    font-size: 13px;
}}

QPushButton#MineBtn:hover {{
    background-color: {primary_hover};
}}

QPushButton#AccentBtn {{
    background-color: {p.accent_lilac};
    color: {mine_text};
    border: 1px solid {p.accent_lilac};
    border-radius: 10px;
    font-weight: 500;
    padding: 6px 12px;
}}

QPushButton#AccentBtn:hover {{
    background-color: {primary_bg};
    border-color: {primary_bg};
    color: {primary_fg};
}}

QPushButton#StageBtn {{
    background-color: transparent;
    border: 1px solid {p.border};
    border-radius: 9px;
    padding: 3px 9px;
    color: {p.text_muted};
    font-size: 12px;
}}

QPushButton#StageBtn:checked {{
    background-color: {primary_bg};
    border-color: {primary_bg};
    color: {primary_fg};
    font-weight: 500;
}}

QPushButton#GhostBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 4px 8px;
    color: {p.text_secondary};
}}

QPushButton#GhostBtn:hover {{
    background-color: {btn_hover};
    border-color: {p.border};
}}

QMenu {{
    background-color: {p.bg_card};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: 10px;
    padding: 6px;
}}

QMenu::item {{
    padding: 6px 14px;
    border-radius: 6px;
}}

QMenu::item:selected {{
    background-color: {btn_hover};
    color: {p.accent_pink};
}}

QTabWidget::pane {{
    border: 1px solid {p.border};
    border-radius: 10px;
    background-color: {p.bg_card};
}}

QTabBar::tab {{
    background-color: {p.bg_input};
    color: {p.text_muted};
    padding: 5px 12px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    border: 1px solid {p.border};
    border-bottom: none;
    font-size: 12px;
}}

QTabBar::tab:selected {{
    background-color: {p.bg_card};
    color: {p.accent_pink};
    font-weight: 500;
}}

QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: 9px;
    padding: 5px 9px;
}}

QSlider::groove:horizontal {{
    border: none;
    height: 5px;
    background: {p.border};
    border-radius: 2.5px;
}}

QSlider::sub-page:horizontal {{
    background: {p.accent_pink};
    border-radius: 2.5px;
}}

QSlider::add-page:horizontal {{
    background: {p.border};
    border-radius: 2.5px;
}}

QSlider::handle:horizontal {{
    background: {p.bg_card};
    border: 2px solid {p.accent_pink};
    width: 13px;
    height: 13px;
    margin: -5px 0;
    border-radius: 7px;
}}

QSlider::handle:horizontal:hover {{
    background: {p.accent_pink};
}}

QLineEdit:focus, QTextEdit:focus, QComboBox:focus {{
    border-color: {p.border_accent};
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QPushButton#GhostBtn::menu-indicator {{
    image: none;
}}

QTextBrowser {{
    background-color: transparent;
    border: none;
    color: {p.text_primary};
}}

QListWidget, QTreeWidget {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border};
    border-radius: 12px;
    outline: none;
    padding: 4px;
}}

QListWidget::item, QTreeWidget::item {{
    padding: 6px 8px;
    border-radius: 8px;
    margin: 1px 0;
}}

QListWidget::item:hover, QTreeWidget::item:hover {{
    background-color: {btn_hover};
}}

QListWidget::item:selected, QTreeWidget::item:selected {{
    background-color: {p.pill_info_bg};
    color: {p.pill_info_fg};
    font-weight: 500;
}}

QTreeWidget {{
    show-decoration-selected: 0;
}}

QTreeWidget::branch, QTreeWidget::branch:selected, QTreeWidget::branch:hover {{
    background-color: {p.bg_surface};
    border-image: none;
    image: none;
}}

QProgressBar {{
    background-color: {p.bg_input};
    border: 1px solid {p.border};
    border-radius: 7px;
    text-align: center;
    height: 16px;
}}

QProgressBar::chunk {{
    background-color: {p.accent_pink};
    border-radius: 6px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 7px;
}}

QScrollBar::handle:vertical {{
    background: {p.border};
    border-radius: 3px;
    min-height: 24px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 7px;
}}

QScrollBar::handle:horizontal {{
    background: {p.border};
    border-radius: 3px;
    min-width: 24px;
}}

QScrollBar::add-line, QScrollBar::sub-line {{
    border: none;
    background: none;
    width: 0px;
    height: 0px;
}}

QLabel#MutedLabel {{
    color: {p.text_muted};
    font-size: 12px;
    background-color: transparent;
}}

QLabel#PillOk, QPushButton#PillOk {{
    background-color: {p.pill_ok_bg};
    color: {p.pill_ok_fg};
    border: none;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 12px;
    font-weight: 500;
}}

QLabel#PillWarn, QPushButton#PillWarn {{
    background-color: {p.pill_warn_bg};
    color: {p.pill_warn_fg};
    border: none;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 12px;
    font-weight: 500;
}}

QLabel#PillInfo {{
    background-color: {p.pill_info_bg};
    color: {p.pill_info_fg};
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 12px;
    font-weight: 500;
}}
"""


APP_STYLESHEET = build_stylesheet("sakura")
