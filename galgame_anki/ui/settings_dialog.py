"""设置窗口（覆盖层实时预览＋滑杆＋即时「应用」按钮、Anki、纯净人声与 Hook / Wine）。"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.adapters.window_pin import SETTINGS_DIALOG_TITLE
from galgame_anki.config import AppConfig
from galgame_anki.ui.overlay_window import (
    BACKDROP_ORDER,
    BACKDROP_PRESETS,
    OVERLAY_DEFAULT_HEIGHT,
    OVERLAY_DEFAULT_WIDTH,
    OVERLAY_MAX_HEIGHT,
    OVERLAY_MAX_WIDTH,
    OVERLAY_MIN_HEIGHT,
    OVERLAY_MIN_WIDTH,
    OVERLAY_SIZE_PRESETS,
)
from galgame_anki.ui.sentence_widget import SUBTITLE_COLOR_PRESETS, discover_japanese_fonts
from galgame_anki.ui.theme import get_palette


class _SubtitleLivePreview(QFrame):
    """覆盖层字幕实时预览条：拖动滑杆／切换字体颜色时 0ms 预览描边、阴影与底色。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(86)
        self.setMaximumHeight(96)
        self._font_family = "Noto Sans CJK JP"
        self._font_weight = 500
        self._font_size = 23
        self._text_color = "#EAE5DA"
        self._stroke_enabled = True
        self._stroke_width = 2.2
        self._shadow_enabled = True
        self._backdrop = "vn_dark"
        self._opacity = 0.92
        self._align = "left"
        self._width_px = OVERLAY_DEFAULT_WIDTH
        self._height_px = OVERLAY_DEFAULT_HEIGHT

    def update_preview(
        self,
        *,
        font_family: str,
        font_weight: int,
        font_size: int,
        text_color: str,
        stroke_enabled: bool,
        stroke_width: float,
        shadow_enabled: bool,
        backdrop: str,
        opacity: float,
        align: str,
        width_px: int,
        height_px: int,
    ) -> None:
        self._font_family = font_family
        self._font_weight = int(font_weight)
        self._font_size = int(font_size)
        self._text_color = text_color
        self._stroke_enabled = bool(stroke_enabled)
        self._stroke_width = float(stroke_width)
        self._shadow_enabled = bool(shadow_enabled)
        self._backdrop = backdrop
        self._opacity = max(0.45, min(1.0, float(opacity)))
        self._align = align
        self._width_px = int(width_px)
        self._height_px = int(height_px)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        # 棋盘/夜空微暗底纹，方便对比「全透明」与「不透明度」效果
        bg_outer = QColor("#181c24")
        painter.setPen(QPen(QColor("#3a404d"), 1.0))
        painter.setBrush(bg_outer)
        painter.drawRoundedRect(rect, 10, 10)

        # 绘制模拟覆盖层背景板
        inner = rect.adjusted(10, 10, -10, -22)
        if self._backdrop == "transparent":
            painter.setPen(QPen(QColor(196, 127, 146, 150), 1.0, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(inner, 8, 8)
            is_light_bg = False
        elif self._backdrop == "vn_paper":
            col = QColor("#F3EEE3")
            col.setAlphaF(self._opacity)
            painter.setPen(QPen(QColor("#D8D0C0"), 1.0))
            painter.setBrush(col)
            painter.drawRoundedRect(inner, 8, 8)
            is_light_bg = True
        elif self._backdrop == "cinema_black":
            col = QColor("#050608")
            col.setAlphaF(self._opacity)
            painter.setPen(QPen(QColor(120, 130, 148, 80), 1.0))
            painter.setBrush(col)
            painter.drawRoundedRect(inner, 8, 8)
            is_light_bg = False
        else:
            col = QColor("#1C1F26")
            col.setAlphaF(self._opacity)
            painter.setPen(QPen(QColor("#323846"), 1.0))
            painter.setBrush(col)
            painter.drawRoundedRect(inner, 8, 8)
            is_light_bg = False

        # 绘制预览日语台词（完整还原描边与阴影）
        sample = "外の世界を知りたい"
        font = QFont(self._font_family)
        font.setPixelSize(max(15, min(32, self._font_size)))
        font.setWeight(QFont.Weight.Medium if self._font_weight >= 450 else QFont.Weight.Normal)
        painter.setFont(font)

        fm = painter.fontMetrics()
        text_w = fm.horizontalAdvance(sample)
        baseline_y = inner.center().y() + (fm.ascent() - fm.descent()) * 0.45
        if self._align == "center":
            start_x = inner.center().x() - text_w / 2.0
        else:
            start_x = inner.left() + 14.0

        path = QPainterPath()
        path.addText(start_x, baseline_y, font, sample)

        if self._shadow_enabled and not is_light_bg:
            shadow_path = QPainterPath(path)
            shadow_path.translate(1.2, 2.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 145))
            painter.drawPath(shadow_path)

        if self._stroke_enabled and self._stroke_width > 0.05 and not is_light_bg:
            stroke_pen = QPen(
                QColor(12, 14, 18, 232),
                max(0.8, self._stroke_width * 2.0),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(stroke_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        fg_col = QColor("#2F2B26") if is_light_bg else QColor(self._text_color or "#EAE5DA")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg_col)
        painter.drawPath(path)

        # 右下角轻量化参数摘要
        meta_font = QFont()
        meta_font.setPixelSize(11)
        painter.setFont(meta_font)
        painter.setPen(QColor("#9ea5b4"))
        b_lbl = BACKDROP_PRESETS.get(self._backdrop, {}).get("label", self._backdrop)
        meta_txt = (
            f"实时预览  ·  {self._width_px} × {self._height_px} px  ·  "
            f"字号 {self._font_size}px  ·  透明度 {round(self._opacity * 100)}%  ·  {b_lbl}"
        )
        painter.drawText(
            QRectF(rect.left() + 12, rect.bottom() - 19, rect.width() - 24, 16),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            meta_txt,
        )
        painter.end()


class SettingsDialog(QDialog):
    """集中管理覆盖层滑杆定制、Anki、纯净人声、Hook / 字幕监听与 Wine 日区参数（支持即时应用）。"""

    settings_applied = Signal()

    def __init__(
        self,
        config: AppConfig,
        thread_pool: QThreadPool,
        parent: QWidget | None = None,
        *,
        initial_tab: int = 0,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(SETTINGS_DIALOG_TITLE)
        self.resize(680, 645)
        self.config = config
        self.thread_pool = thread_pool
        self._loading = False
        self._color_swatch_btns: dict[str, QPushButton] = {}

        self._build_ui()
        self._load_values()
        if 0 <= initial_tab < self.tabs.count():
            self.tabs.setCurrentIndex(initial_tab)

    @staticmethod
    def _make_slider_row(
        slider: QSlider,
        spin: QSpinBox | QDoubleSpinBox,
        *,
        spin_width: int = 94,
    ) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        spin.setFixedWidth(spin_width)
        row.addWidget(slider, 1)
        row.addWidget(spin)
        return row

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        self.tabs = QTabWidget()

        # ==========================================================
        # Tab 0: 覆盖层与字幕（实时预览 + 全滑杆 + 色块一键选色）
        # ==========================================================
        ov_tab = QWidget()
        ov_root = QVBoxLayout(ov_tab)
        ov_root.setContentsMargins(10, 10, 10, 10)
        ov_root.setSpacing(10)

        self.subtitle_preview = _SubtitleLivePreview()
        ov_root.addWidget(self.subtitle_preview)

        of = QFormLayout()
        of.setSpacing(9)
        of.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # 1) 字幕字号滑杆
        self.overlay_font_size_slider = QSlider(Qt.Orientation.Horizontal)
        self.overlay_font_size_slider.setRange(15, 38)
        self.overlay_font_size_slider.setSingleStep(1)
        self.overlay_font_size_spin = QSpinBox()
        self.overlay_font_size_spin.setRange(15, 38)
        self.overlay_font_size_spin.setSuffix(" px")
        self._bind_int_slider(self.overlay_font_size_slider, self.overlay_font_size_spin)
        of.addRow("字幕字号：", self._make_slider_row(self.overlay_font_size_slider, self.overlay_font_size_spin))

        # 2) 窗口宽度滑杆 + 快捷尺寸预设胶囊
        self.overlay_width_slider = QSlider(Qt.Orientation.Horizontal)
        self.overlay_width_slider.setRange(OVERLAY_MIN_WIDTH, OVERLAY_MAX_WIDTH)
        self.overlay_width_slider.setSingleStep(10)
        self.overlay_width_slider.setPageStep(40)
        self.overlay_width_spin = QSpinBox()
        self.overlay_width_spin.setRange(OVERLAY_MIN_WIDTH, OVERLAY_MAX_WIDTH)
        self.overlay_width_spin.setSingleStep(10)
        self.overlay_width_spin.setSuffix(" px")
        self._bind_int_slider(
            self.overlay_width_slider,
            self.overlay_width_spin,
            on_slider_drag=self._on_manual_size_interacted,
        )
        of.addRow("覆盖层宽度：", self._make_slider_row(self.overlay_width_slider, self.overlay_width_spin))

        # 3) 窗口高度滑杆
        self.overlay_height_slider = QSlider(Qt.Orientation.Horizontal)
        self.overlay_height_slider.setRange(OVERLAY_MIN_HEIGHT, OVERLAY_MAX_HEIGHT)
        self.overlay_height_slider.setSingleStep(4)
        self.overlay_height_slider.setPageStep(16)
        self.overlay_height_spin = QSpinBox()
        self.overlay_height_spin.setRange(OVERLAY_MIN_HEIGHT, OVERLAY_MAX_HEIGHT)
        self.overlay_height_spin.setSingleStep(4)
        self.overlay_height_spin.setSuffix(" px")
        self._bind_int_slider(
            self.overlay_height_slider,
            self.overlay_height_spin,
            on_slider_drag=self._on_manual_size_interacted,
        )
        of.addRow("覆盖层高度：", self._make_slider_row(self.overlay_height_slider, self.overlay_height_spin))

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        self.size_preset_btns: list[QPushButton] = []
        short_preset_names = {"精简单行": "精简", "标准": "标准", "宽幅字幕": "宽幅", "双行精读": "双行"}
        for lbl, pw, ph in OVERLAY_SIZE_PRESETS:
            b = QPushButton(f"{short_preset_names.get(lbl, lbl)} {pw}×{ph}")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet("padding: 3px 9px; font-size: 11.5px;")
            b.clicked.connect(lambda _c=False, w=pw, h=ph: self._apply_size_preset(w, h))
            preset_row.addWidget(b)
            self.size_preset_btns.append(b)
        preset_row.addStretch()
        of.addRow("常用尺寸：", preset_row)

        # 4) 背景底色 & 不透明度滑杆
        backdrop_row = QHBoxLayout()
        backdrop_row.setSpacing(8)
        self.overlay_backdrop_combo = QComboBox()
        for key in BACKDROP_ORDER:
            self.overlay_backdrop_combo.addItem(BACKDROP_PRESETS[key]["label"], key)
        self.overlay_backdrop_combo.currentIndexChanged.connect(self._refresh_preview)
        self.overlay_align_combo = QComboBox()
        self.overlay_align_combo.addItem("左对齐", "left")
        self.overlay_align_combo.addItem("居中对齐", "center")
        self.overlay_align_combo.currentIndexChanged.connect(self._refresh_preview)
        backdrop_row.addWidget(self.overlay_backdrop_combo, 1)
        backdrop_row.addWidget(QLabel("对齐："))
        backdrop_row.addWidget(self.overlay_align_combo)
        of.addRow("背景与对齐：", backdrop_row)

        self.overlay_opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.overlay_opacity_slider.setRange(45, 100)
        self.overlay_opacity_slider.setSingleStep(1)
        self.overlay_opacity_spin = QSpinBox()
        self.overlay_opacity_spin.setRange(45, 100)
        self.overlay_opacity_spin.setSuffix(" %")
        self._bind_int_slider(self.overlay_opacity_slider, self.overlay_opacity_spin)
        of.addRow("背景不透明度：", self._make_slider_row(self.overlay_opacity_slider, self.overlay_opacity_spin))

        # 5) 字幕字体 & 字重
        font_row = QHBoxLayout()
        font_row.setSpacing(6)
        self.overlay_font_combo = QComboBox()
        for fam, label in discover_japanese_fonts():
            self.overlay_font_combo.addItem(label, fam)
        self.overlay_font_combo.currentIndexChanged.connect(self._refresh_preview)
        self.overlay_weight_combo = QComboBox()
        self.overlay_weight_combo.addItem("细致 400", 400)
        self.overlay_weight_combo.addItem("适中 500", 500)
        self.overlay_weight_combo.currentIndexChanged.connect(self._refresh_preview)
        font_row.addWidget(self.overlay_font_combo, 1)
        font_row.addWidget(self.overlay_weight_combo)
        of.addRow("字幕字体：", font_row)

        # 6) 护眼字幕色（快捷圆点 + 下拉框 + 选色）
        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        self._custom_subtitle_color = "#EAE5DA"
        for cname, chex in SUBTITLE_COLOR_PRESETS:
            dot = QPushButton("")
            dot.setFixedSize(22, 22)
            dot.setToolTip(f"{cname} ({chex})")
            dot.setCursor(Qt.CursorShape.PointingHandCursor)
            dot.clicked.connect(lambda _c=False, c=chex: self._select_subtitle_color(c))
            color_row.addWidget(dot)
            self._color_swatch_btns[chex.upper()] = dot

        self.overlay_color_combo = QComboBox()
        for cname, chex in SUBTITLE_COLOR_PRESETS:
            self.overlay_color_combo.addItem(f"{cname} ({chex})", chex)
        self.overlay_color_combo.addItem("自订颜色…", "__custom__")
        self.overlay_color_combo.currentIndexChanged.connect(self._on_color_combo_changed)
        self.overlay_color_btn = QPushButton("选色")
        self.overlay_color_btn.setFixedWidth(58)
        self.overlay_color_btn.clicked.connect(self._pick_custom_color)
        color_row.addWidget(self.overlay_color_combo, 1)
        color_row.addWidget(self.overlay_color_btn)
        of.addRow("护眼字幕色：", color_row)

        # 7) 黑色描边粗细滑杆 + 柔和阴影
        stroke_row = QHBoxLayout()
        stroke_row.setSpacing(8)
        self.overlay_stroke_chk = QCheckBox("黑色描边")
        self.overlay_stroke_chk.toggled.connect(self._refresh_preview)
        self.overlay_stroke_slider = QSlider(Qt.Orientation.Horizontal)
        self.overlay_stroke_slider.setRange(0, 45)
        self.overlay_stroke_slider.setSingleStep(1)
        self.overlay_stroke_width_spin = QDoubleSpinBox()
        self.overlay_stroke_width_spin.setRange(0.0, 4.5)
        self.overlay_stroke_width_spin.setSingleStep(0.1)
        self.overlay_stroke_width_spin.setDecimals(1)
        self.overlay_stroke_width_spin.setSuffix(" px")
        self.overlay_stroke_width_spin.setFixedWidth(84)
        self.overlay_stroke_slider.valueChanged.connect(self._on_stroke_slider_changed)
        self.overlay_stroke_width_spin.valueChanged.connect(self._on_stroke_spin_changed)
        self.overlay_shadow_chk = QCheckBox("柔和阴影")
        self.overlay_shadow_chk.toggled.connect(self._refresh_preview)
        stroke_row.addWidget(self.overlay_stroke_chk)
        stroke_row.addWidget(self.overlay_stroke_slider, 1)
        stroke_row.addWidget(self.overlay_stroke_width_spin)
        stroke_row.addWidget(self.overlay_shadow_chk)
        of.addRow("描边与阴影：", stroke_row)

        # 8) 覆盖层行为开关
        self.overlay_mpv_auto_fit_chk = QCheckBox(
            "mpv 播放时随字幕长短自动缩放大小（取消勾选则严格保持你设定的宽高）"
        )
        of.addRow(self.overlay_mpv_auto_fit_chk)

        self.size_hint_label = QLabel("")
        self.size_hint_label.setObjectName("MutedLabel")
        self.size_hint_label.setWordWrap(True)
        self.size_hint_label.hide()
        of.addRow(self.size_hint_label)

        self.overlay_blind_listen_chk = QCheckBox("先听后看（盲听模式：移入鼠标或重播后再核对字幕）")
        of.addRow(self.overlay_blind_listen_chk)

        self.overlay_auto_hide_chk = QCheckBox("Galgame / mpv 关闭时自动隐藏覆盖层")
        of.addRow(self.overlay_auto_hide_chk)

        self.overlay_follow_target_chk = QCheckBox(
            "跟随 mpv / Galgame 最小化与窗口优先级（其他应用在其上时自动让位）"
        )
        of.addRow(self.overlay_follow_target_chk)

        ov_root.addLayout(of)
        ov_root.addStretch()

        ov_scroll = QScrollArea()
        ov_scroll.setWidgetResizable(True)
        ov_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        ov_scroll.setFrameShape(QFrame.Shape.NoFrame)
        ov_scroll.setWidget(ov_tab)
        self.tabs.addTab(ov_scroll, "覆盖层与字幕")

        # ==========================================================
        # Tab 1: Anki・学习与主题
        # ==========================================================
        anki_tab = QWidget()
        af = QFormLayout(anki_tab)
        af.setContentsMargins(12, 12, 12, 12)
        af.setSpacing(10)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("暖纸护眼（低眩光柔暖浅色）", "sakura")
        self.theme_combo.addItem("暮夜护眼（低蓝光柔雾深色）", "starlight")
        af.addRow("界面风格主题：", self.theme_combo)

        self.anki_url_edit = QLineEdit()
        af.addRow("AnkiConnect 位址：", self.anki_url_edit)

        self.deck_edit = QLineEdit()
        af.addRow("日语 Anki 牌组：", self.deck_edit)

        self.english_deck_edit = QLineEdit()
        self.english_deck_edit.setPlaceholderText("默认 Galgame英语（与日语牌组分开存放）")
        af.addRow("英文视频 Anki 牌组：", self.english_deck_edit)

        self.note_type_edit = QLineEdit()
        af.addRow("卡片模板名称：", self.note_type_edit)

        self.daily_limit_slider = QSlider(Qt.Orientation.Horizontal)
        self.daily_limit_slider.setRange(1, 200)
        self.daily_limit_slider.setSingleStep(5)
        self.daily_limit_spin = QSpinBox()
        self.daily_limit_spin.setRange(1, 200)
        self.daily_limit_spin.setSuffix(" 张")
        self._bind_int_slider(self.daily_limit_slider, self.daily_limit_spin)
        af.addRow("每日制卡预算：", self._make_slider_row(self.daily_limit_slider, self.daily_limit_spin))

        self.dict_mode_combo = QComboBox()
        self.dict_mode_combo.addItem("自动跟随学习阶段（Lv.1–2 双语 / Lv.3 单语）", "auto")
        self.dict_mode_combo.addItem("强制双语词典优先", "bilingual")
        self.dict_mode_combo.addItem("强制日日单语词典优先", "monolingual")
        af.addRow("词典显示策略：", self.dict_mode_combo)

        self.tray_mode_chk = QCheckBox("启动时收进系统托盘并自动打开覆盖层（取消＝直接打开主页）")
        af.addRow(self.tray_mode_chk)

        self.auto_launch_anki_chk = QCheckBox("启动时自动在后台启动 Anki 并最小化（无须手动开 Anki）")
        af.addRow(self.auto_launch_anki_chk)

        self.auto_sync_chk = QCheckBox("启动时自动同步 Anki 已有词汇（启用 1T 句子高亮与防重）")
        af.addRow(self.auto_sync_chk)

        self.audio_chk = QCheckBox("收录游戏台词时附上角色原声")
        af.addRow(self.audio_chk)
        self.mpv_audio_chk = QCheckBox("收录 mpv 字幕时附上当前音轨原声")
        af.addRow(self.mpv_audio_chk)

        self.screenshot_chk = QCheckBox("一键制卡时自动附带当下游戏／动画画面截图")
        af.addRow(self.screenshot_chk)

        self.forge_chk = QCheckBox("每次收录都弹出编辑确认窗口（取消＝一键直写＋轻语撤销）")
        af.addRow(self.forge_chk)

        anki_scroll = QScrollArea()
        anki_scroll.setWidgetResizable(True)
        anki_scroll.setFrameShape(QFrame.Shape.NoFrame)
        anki_scroll.setWidget(anki_tab)
        self.tabs.addTab(anki_scroll, "Anki 与学习")

        # ==========================================================
        # Tab 2: 文本接收、Hook 与 Wine
        # ==========================================================
        hook_tab = QWidget()
        hf = QFormLayout(hook_tab)
        hf.setContentsMargins(12, 12, 12, 12)
        hf.setSpacing(10)

        self.ws_enabled_chk = QCheckBox("启用内建 WebSocket 接收器（对接 Textractor / LunaTranslator / Agent）")
        hf.addRow(self.ws_enabled_chk)

        self.ws_port_spin = QSpinBox()
        self.ws_port_spin.setRange(1024, 65535)
        hf.addRow("WebSocket 端口：", self.ws_port_spin)

        self.clip_watch_chk = QCheckBox("启用后台剪贴板自动监听（KDE Wayland 使用 wl-paste --watch）")
        hf.addRow(self.clip_watch_chk)

        self.dedup_chk = QCheckBox("自动清理引擎重复字符（如「ああいい」→「あい」）")
        hf.addRow(self.dedup_chk)

        self.ignore_non_jp_chk = QCheckBox("自动忽略不含日文字符的剪贴板内容（mpv 英文视频字幕始终自动支持）")
        hf.addRow(self.ignore_non_jp_chk)

        self.wine_cmd_edit = QLineEdit()
        hf.addRow("Wine / 启动命令：", self.wine_cmd_edit)

        self.wine_locale_edit = QLineEdit()
        hf.addRow("生肉日区 Locale：", self.wine_locale_edit)

        self.tabs.addTab(hook_tab, "Hook・字幕与 Wine")

        layout.addWidget(self.tabs, 1)

        # 底部操作列：恢复默认 | 应用反馈 | 取消 | 应用 (Apply) | 保存并关闭
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.reset_appearance_btn = QPushButton("恢复护眼默认")
        self.reset_appearance_btn.setObjectName("GhostBtn")
        self.reset_appearance_btn.setToolTip("将覆盖层字号、尺寸、护眼配色与描边恢复为推荐默认值")
        self.reset_appearance_btn.clicked.connect(self._reset_overlay_defaults)
        btns.addWidget(self.reset_appearance_btn)

        self.apply_status_label = QLabel("")
        self.apply_status_label.setObjectName("MutedLabel")
        btns.addWidget(self.apply_status_label)
        btns.addStretch()

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        btns.addWidget(self.cancel_btn)

        self.apply_btn = QPushButton("应用")
        self.apply_btn.setToolTip("立即应用改动到当前界面与覆盖层，不关闭设置窗口")
        self.apply_btn.clicked.connect(self.apply_changes)
        btns.addWidget(self.apply_btn)

        self.save_btn = QPushButton("保存并关闭")
        self.save_btn.setObjectName("PrimaryBtn")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._save_and_accept)
        btns.addWidget(self.save_btn)
        layout.addLayout(btns)

    def _bind_int_slider(
        self,
        slider: QSlider,
        spin: QSpinBox,
        *,
        on_slider_drag=None,
    ) -> None:
        def _from_slider(val: int) -> None:
            spin.blockSignals(True)
            spin.setValue(val)
            spin.blockSignals(False)
            if on_slider_drag and not self._loading:
                on_slider_drag()
            self._refresh_preview()

        def _from_spin(val: int) -> None:
            slider.blockSignals(True)
            slider.setValue(val)
            slider.blockSignals(False)
            self._refresh_preview()

        slider.valueChanged.connect(_from_slider)
        spin.valueChanged.connect(_from_spin)

    def _on_stroke_slider_changed(self, raw_val: int) -> None:
        val = round(raw_val / 10.0, 1)
        self.overlay_stroke_width_spin.blockSignals(True)
        self.overlay_stroke_width_spin.setValue(val)
        self.overlay_stroke_width_spin.blockSignals(False)
        if val > 0.0 and not self.overlay_stroke_chk.isChecked():
            self.overlay_stroke_chk.setChecked(True)
        self._refresh_preview()

    def _on_stroke_spin_changed(self, val: float) -> None:
        self.overlay_stroke_slider.blockSignals(True)
        self.overlay_stroke_slider.setValue(int(round(val * 10)))
        self.overlay_stroke_slider.blockSignals(False)
        self._refresh_preview()

    def _on_manual_size_interacted(self) -> None:
        if self.overlay_mpv_auto_fit_chk.isChecked():
            self.overlay_mpv_auto_fit_chk.setChecked(False)
            self.size_hint_label.setText(
                "已为你自动关闭「mpv 自动缩放」，点「应用」后覆盖层将严格保持你设定的宽高。"
            )
            self.size_hint_label.show()

    def _apply_size_preset(self, w: int, h: int) -> None:
        self.overlay_width_slider.setValue(max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, w)))
        self.overlay_height_slider.setValue(max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, h)))
        self._on_manual_size_interacted()
        self._refresh_preview()

    def _reset_overlay_defaults(self) -> None:
        self._loading = True
        try:
            self.overlay_font_size_spin.setValue(23)
            self.overlay_width_spin.setValue(OVERLAY_DEFAULT_WIDTH)
            self.overlay_height_spin.setValue(OVERLAY_DEFAULT_HEIGHT)
            self.overlay_opacity_spin.setValue(92)
            self.overlay_stroke_chk.setChecked(True)
            self.overlay_stroke_width_spin.setValue(2.2)
            self.overlay_shadow_chk.setChecked(True)
            self._select_subtitle_color("#EAE5DA")
            w_idx = self.overlay_weight_combo.findData(500)
            if w_idx >= 0:
                self.overlay_weight_combo.setCurrentIndex(w_idx)
        finally:
            self._loading = False
        self._refresh_preview()
        self.apply_status_label.setText("已填入护眼默认参数（点「应用」生效）")

    def _select_subtitle_color(self, hex_color: str) -> None:
        hx = hex_color.strip().upper()
        self._custom_subtitle_color = hx
        preset_idx = self.overlay_color_combo.findData(hx)
        self.overlay_color_combo.blockSignals(True)
        if preset_idx >= 0:
            self.overlay_color_combo.setCurrentIndex(preset_idx)
        else:
            custom_idx = self.overlay_color_combo.findData("__custom__")
            if custom_idx >= 0:
                self.overlay_color_combo.setItemText(custom_idx, f"自订 ({hx})")
                self.overlay_color_combo.setCurrentIndex(custom_idx)
        self.overlay_color_combo.blockSignals(False)
        self._refresh_color_btn_swatch(hx)
        self._refresh_preview()

    def _on_color_combo_changed(self) -> None:
        data = str(self.overlay_color_combo.currentData() or "#EAE5DA")
        hx = self._custom_subtitle_color if data == "__custom__" else data.upper()
        self._refresh_color_btn_swatch(hx)
        self._refresh_preview()

    def _load_values(self) -> None:
        self._loading = True
        try:
            c = self.config
            self.anki_url_edit.setText(c.anki_url)
            self.deck_edit.setText(c.deck_name)
            self.english_deck_edit.setText(c.english_deck_name)
            self.note_type_edit.setText(c.note_type)
            self.daily_limit_spin.setValue(max(1, min(200, int(c.daily_card_limit or 20))))
            self.daily_limit_slider.setValue(self.daily_limit_spin.value())

            idx = self.dict_mode_combo.findData(c.dict_mode)
            if idx >= 0:
                self.dict_mode_combo.setCurrentIndex(idx)
            self.tray_mode_chk.setChecked(c.start_in_tray_overlay)
            self.auto_launch_anki_chk.setChecked(c.auto_launch_anki)
            self.auto_sync_chk.setChecked(c.auto_sync_known_words)
            self.audio_chk.setChecked(c.capture_audio_on_mine)
            self.mpv_audio_chk.setChecked(c.mpv_audio_on_mine)
            self.screenshot_chk.setChecked(c.capture_screenshot_on_mine)
            self.forge_chk.setChecked(c.quick_forge_before_mine)
            t_idx = self.theme_combo.findData(c.ui_theme)
            if t_idx >= 0:
                self.theme_combo.setCurrentIndex(t_idx)

            fs = max(15, min(38, int(c.overlay_font_size or 23)))
            self.overlay_font_size_spin.setValue(fs)
            self.overlay_font_size_slider.setValue(fs)

            ow = max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, int(c.overlay_width or OVERLAY_DEFAULT_WIDTH)))
            oh = max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, int(c.overlay_height or OVERLAY_DEFAULT_HEIGHT)))
            self.overlay_width_spin.setValue(ow)
            self.overlay_width_slider.setValue(ow)
            self.overlay_height_spin.setValue(oh)
            self.overlay_height_slider.setValue(oh)

            op_pct = max(45, min(100, int(round(float(c.overlay_opacity or 0.92) * 100))))
            self.overlay_opacity_spin.setValue(op_pct)
            self.overlay_opacity_slider.setValue(op_pct)

            b_idx = self.overlay_backdrop_combo.findData(c.overlay_backdrop)
            if b_idx >= 0:
                self.overlay_backdrop_combo.setCurrentIndex(b_idx)

            align_idx = self.overlay_align_combo.findData(c.overlay_text_align)
            if align_idx >= 0:
                self.overlay_align_combo.setCurrentIndex(align_idx)
            self.overlay_blind_listen_chk.setChecked(c.overlay_blind_listen)
            self.overlay_mpv_auto_fit_chk.setChecked(c.overlay_mpv_auto_fit)
            self.overlay_auto_hide_chk.setChecked(c.overlay_auto_hide_on_source_close)
            self.overlay_follow_target_chk.setChecked(c.overlay_follow_target_window)

            f_idx = self.overlay_font_combo.findData(c.overlay_font_family)
            if f_idx >= 0:
                self.overlay_font_combo.setCurrentIndex(f_idx)
            elif c.overlay_font_family:
                self.overlay_font_combo.addItem(c.overlay_font_family, c.overlay_font_family)
                self.overlay_font_combo.setCurrentIndex(self.overlay_font_combo.count() - 1)
            w_idx = self.overlay_weight_combo.findData(500 if int(c.overlay_font_weight or 500) >= 450 else 400)
            if w_idx >= 0:
                self.overlay_weight_combo.setCurrentIndex(w_idx)

            norm_col = (c.overlay_text_color or "#EAE5DA").strip().upper()
            self._custom_subtitle_color = norm_col
            c_idx = self.overlay_color_combo.findData(norm_col)
            if c_idx >= 0:
                self.overlay_color_combo.setCurrentIndex(c_idx)
            else:
                custom_idx = self.overlay_color_combo.findData("__custom__")
                if custom_idx >= 0:
                    self.overlay_color_combo.setItemText(custom_idx, f"自订 ({norm_col})")
                    self.overlay_color_combo.setCurrentIndex(custom_idx)
            self._refresh_color_btn_swatch(norm_col)

            self.overlay_stroke_chk.setChecked(c.overlay_stroke_enabled)
            sw = max(0.0, min(4.5, float(c.overlay_stroke_width)))
            self.overlay_stroke_width_spin.setValue(sw)
            self.overlay_stroke_slider.setValue(int(round(sw * 10)))
            self.overlay_shadow_chk.setChecked(c.overlay_shadow_enabled)

            self.ws_enabled_chk.setChecked(c.ws_enabled)
            self.ws_port_spin.setValue(c.ws_port)
            self.clip_watch_chk.setChecked(c.clipboard_watch)
            self.dedup_chk.setChecked(c.dedup_repeated_chars)
            self.ignore_non_jp_chk.setChecked(c.ignore_non_japanese)
            self.wine_cmd_edit.setText(c.wine_command)
            self.wine_locale_edit.setText(c.wine_locale)
        finally:
            self._loading = False
        self._refresh_preview()

    def _current_color_hex(self) -> str:
        picked = str(self.overlay_color_combo.currentData() or "#EAE5DA")
        return self._custom_subtitle_color if picked == "__custom__" else picked.upper()

    def _refresh_color_btn_swatch(self, hex_color: str) -> None:
        hx = hex_color.strip().upper()
        p = get_palette(self.config.ui_theme)
        self.overlay_color_btn.setStyleSheet(
            f"background-color: {hx}; color: #111827; border: 1px solid #64748b; border-radius: 6px;"
        )
        for chex, btn in self._color_swatch_btns.items():
            active = chex == hx
            bd = f"2px solid {p.accent_pink}" if active else "1px solid #64748b"
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {chex}; border: {bd}; border-radius: 11px; padding: 0px; }}"
                f"QPushButton:hover {{ border: 2px solid {p.accent_pink}; }}"
            )

    def _refresh_preview(self) -> None:
        if self._loading or not hasattr(self, "subtitle_preview"):
            return
        self.subtitle_preview.update_preview(
            font_family=str(self.overlay_font_combo.currentData() or "Noto Sans CJK JP"),
            font_weight=int(self.overlay_weight_combo.currentData() or 500),
            font_size=int(self.overlay_font_size_spin.value()),
            text_color=self._current_color_hex(),
            stroke_enabled=self.overlay_stroke_chk.isChecked(),
            stroke_width=float(self.overlay_stroke_width_spin.value()),
            shadow_enabled=self.overlay_shadow_chk.isChecked(),
            backdrop=str(self.overlay_backdrop_combo.currentData() or "vn_dark"),
            opacity=self.overlay_opacity_spin.value() / 100.0,
            align=str(self.overlay_align_combo.currentData() or "left"),
            width_px=int(self.overlay_width_spin.value()),
            height_px=int(self.overlay_height_spin.value()),
        )

    def _pick_custom_color(self) -> None:
        cur = self._current_color_hex()
        chosen = QColorDialog.getColor(QColor(cur), self, "选择覆盖层字幕颜色")
        if not chosen.isValid():
            return
        self._select_subtitle_color(chosen.name().upper())

    def _write_values_to_config(self) -> None:
        c = self.config
        c.anki_url = self.anki_url_edit.text().strip() or "http://127.0.0.1:8765"
        c.deck_name = self.deck_edit.text().strip() or "Galgame日语"
        c.english_deck_name = self.english_deck_edit.text().strip() or "Galgame英语"
        c.note_type = self.note_type_edit.text().strip() or "GalImmersion-OneClick"
        c.daily_card_limit = self.daily_limit_spin.value()
        c.dict_mode = str(self.dict_mode_combo.currentData() or "auto")
        c.start_in_tray_overlay = self.tray_mode_chk.isChecked()
        c.auto_launch_anki = self.auto_launch_anki_chk.isChecked()
        c.auto_sync_known_words = self.auto_sync_chk.isChecked()
        c.capture_audio_on_mine = self.audio_chk.isChecked()
        c.mpv_audio_on_mine = self.mpv_audio_chk.isChecked()
        c.capture_screenshot_on_mine = self.screenshot_chk.isChecked()
        c.quick_forge_before_mine = self.forge_chk.isChecked()
        c.ui_theme = str(self.theme_combo.currentData() or "sakura")
        c.overlay_font_size = int(self.overlay_font_size_spin.value())
        c.overlay_width = int(self.overlay_width_spin.value())
        c.overlay_height = int(self.overlay_height_spin.value())
        c.overlay_opacity = round(self.overlay_opacity_spin.value() / 100.0, 2)
        c.overlay_backdrop = str(self.overlay_backdrop_combo.currentData() or c.overlay_backdrop or "vn_dark")
        c.overlay_text_align = str(self.overlay_align_combo.currentData() or "left")
        c.overlay_blind_listen = self.overlay_blind_listen_chk.isChecked()
        c.overlay_mpv_auto_fit = self.overlay_mpv_auto_fit_chk.isChecked()
        c.overlay_auto_hide_on_source_close = self.overlay_auto_hide_chk.isChecked()
        c.overlay_follow_target_window = self.overlay_follow_target_chk.isChecked()
        c.overlay_font_family = str(self.overlay_font_combo.currentData() or "Noto Sans CJK JP")
        c.overlay_font_weight = int(self.overlay_weight_combo.currentData() or 500)
        c.overlay_text_color = self._current_color_hex()
        c.overlay_stroke_enabled = self.overlay_stroke_chk.isChecked()
        c.overlay_stroke_width = float(self.overlay_stroke_width_spin.value())
        c.overlay_shadow_enabled = self.overlay_shadow_chk.isChecked()

        c.ws_enabled = self.ws_enabled_chk.isChecked()
        c.ws_port = self.ws_port_spin.value()
        c.clipboard_watch = self.clip_watch_chk.isChecked()
        c.dedup_repeated_chars = self.dedup_chk.isChecked()
        c.ignore_non_japanese = self.ignore_non_jp_chk.isChecked()
        c.wine_command = self.wine_cmd_edit.text().strip() or "wine"
        c.wine_locale = self.wine_locale_edit.text().strip() or "ja_JP.UTF-8"
        c.save()

    def apply_changes(self) -> None:
        """即时应用当前所有设置并持久化，不关闭窗口，方便边看覆盖层边用滑杆微调。"""
        self._write_values_to_config()
        self.apply_status_label.setText("✓ 已即时应用（可继续拖动微调）")
        self.settings_applied.emit()

    def _save_and_accept(self) -> None:
        self._write_values_to_config()
        self.settings_applied.emit()
        self.accept()
