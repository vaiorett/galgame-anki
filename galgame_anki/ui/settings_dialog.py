"""設定視窗（Anki、純淨人聲、二次元主題與 Hook / 影片 / Wine 啟動）。"""

from __future__ import annotations

from PySide6.QtCore import QThreadPool
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.config import AppConfig
from galgame_anki.ui.overlay_window import (
    OVERLAY_MAX_HEIGHT,
    OVERLAY_MAX_WIDTH,
    OVERLAY_MIN_HEIGHT,
    OVERLAY_MIN_WIDTH,
)
from galgame_anki.ui.sentence_widget import SUBTITLE_COLOR_PRESETS, discover_japanese_fonts


class SettingsDialog(QDialog):
    """集中管理 Anki、純淨人聲、Hook / 字幕監聽與 Wine 日區參數（零付費 API）。"""

    def __init__(
        self,
        config: AppConfig,
        thread_pool: QThreadPool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("⚙ GalAnki 設定")
        self.resize(560, 460)
        self.config = config
        self.thread_pool = thread_pool

        self._build_ui()
        self._load_values()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)

        tabs = QTabWidget()

        # --- Tab 1: Anki・語音與外觀 ---
        anki_tab = QWidget()
        af = QFormLayout(anki_tab)
        af.setSpacing(10)

        self.anki_url_edit = QLineEdit()
        af.addRow("AnkiConnect 位址：", self.anki_url_edit)

        self.deck_edit = QLineEdit()
        af.addRow("目標 Anki 牌組：", self.deck_edit)

        self.note_type_edit = QLineEdit()
        af.addRow("卡片模板名稱：", self.note_type_edit)

        self.daily_limit_spin = QSpinBox()
        self.daily_limit_spin.setRange(1, 200)
        af.addRow("每日製卡預算（防爆倉）：", self.daily_limit_spin)

        self.dict_mode_combo = QComboBox()
        self.dict_mode_combo.addItem("自動跟隨學習階段（Lv.1–2 雙語 / Lv.3 單語）", "auto")
        self.dict_mode_combo.addItem("強制雙語詞典優先", "bilingual")
        self.dict_mode_combo.addItem("強制日日單語詞典優先", "monolingual")
        af.addRow("詞典顯示策略：", self.dict_mode_combo)

        self.tray_mode_chk = QCheckBox("啟動時收進系統匣並自動開啟覆蓋層（取消＝直接開啟主頁，覆蓋層需手動開啟）")
        af.addRow(self.tray_mode_chk)

        self.auto_launch_anki_chk = QCheckBox("啟動時自動在背景啟動 Anki 並最小化（無須手動開 Anki）")
        af.addRow(self.auto_launch_anki_chk)

        self.auto_sync_chk = QCheckBox("啟動時自動同步 Anki 已有詞彙（啟用 1T 句子高亮與防重）")
        af.addRow(self.auto_sync_chk)

        self.audio_chk = QCheckBox("收錄遊戲台詞時附上角色原聲")
        af.addRow(self.audio_chk)
        self.mpv_audio_chk = QCheckBox("收錄 mpv 字幕時附上目前音軌的原聲")
        af.addRow(self.mpv_audio_chk)

        self.screenshot_chk = QCheckBox("一鍵製卡時自動附帶當下遊戲／動畫 CG 畫面截圖（音畫情景記憶）")
        af.addRow(self.screenshot_chk)

        self.forge_chk = QCheckBox("每次收錄都彈出編輯確認視窗（取消＝一鍵直寫＋右下角撤銷，按住 Shift 點擊仍可編輯）")
        af.addRow(self.forge_chk)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("🌸 櫻霧輕透（二次元清新淺色）", "sakura")
        self.theme_combo.addItem("🌙 星夜琉璃（二次元護眼深色）", "starlight")
        af.addRow("介面風格主題：", self.theme_combo)

        size_row = QHBoxLayout()
        size_row.setSpacing(6)
        self.overlay_width_spin = QSpinBox()
        self.overlay_width_spin.setRange(OVERLAY_MIN_WIDTH, OVERLAY_MAX_WIDTH)
        self.overlay_width_spin.setSingleStep(10)
        self.overlay_width_spin.setSuffix(" px")
        self.overlay_height_spin = QSpinBox()
        self.overlay_height_spin.setRange(OVERLAY_MIN_HEIGHT, OVERLAY_MAX_HEIGHT)
        self.overlay_height_spin.setSingleStep(4)
        self.overlay_height_spin.setSuffix(" px")
        size_row.addWidget(QLabel("寬"))
        size_row.addWidget(self.overlay_width_spin)
        size_row.addWidget(QLabel("× 高"))
        size_row.addWidget(self.overlay_height_spin)
        size_row.addStretch()
        af.addRow("覆蓋層視窗大小：", size_row)

        self.overlay_align_combo = QComboBox()
        self.overlay_align_combo.addItem("左對齊", "left")
        self.overlay_align_combo.addItem("居中對齊", "center")
        af.addRow("覆蓋層文字對齊：", self.overlay_align_combo)

        self.overlay_blind_listen_chk = QCheckBox("覆蓋層先聽後看（盲聽模式：移入滑鼠或重播後核對字幕）")
        af.addRow(self.overlay_blind_listen_chk)

        self.overlay_mpv_auto_fit_chk = QCheckBox("mpv 播放時依字幕長度自動調整覆蓋層大小（不影響 Galgame 固定尺寸）")
        af.addRow(self.overlay_mpv_auto_fit_chk)

        self.overlay_auto_hide_chk = QCheckBox("Galgame / mpv 關閉時自動隱藏覆蓋層")
        af.addRow(self.overlay_auto_hide_chk)

        # 字幕字體、護眼柔白配色與黑色描邊／陰影
        font_row = QHBoxLayout()
        font_row.setSpacing(6)
        self.overlay_font_combo = QComboBox()
        for fam, label in discover_japanese_fonts():
            self.overlay_font_combo.addItem(label, fam)
        self.overlay_weight_combo = QComboBox()
        self.overlay_weight_combo.addItem("細緻 400", 400)
        self.overlay_weight_combo.addItem("適中 500", 500)
        font_row.addWidget(self.overlay_font_combo, 1)
        font_row.addWidget(self.overlay_weight_combo)
        af.addRow("覆蓋層字幕字體：", font_row)

        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        self.overlay_color_combo = QComboBox()
        for cname, chex in SUBTITLE_COLOR_PRESETS:
            self.overlay_color_combo.addItem(f"{cname} ({chex})", chex)
        self.overlay_color_combo.addItem("自訂顏色…", "__custom__")
        self._custom_subtitle_color = "#EAE5DA"
        self.overlay_color_btn = QPushButton("選色")
        self.overlay_color_btn.setFixedWidth(64)
        self.overlay_color_btn.clicked.connect(self._pick_custom_color)
        color_row.addWidget(self.overlay_color_combo, 1)
        color_row.addWidget(self.overlay_color_btn)
        af.addRow("護眼字幕配色：", color_row)

        fx_row = QHBoxLayout()
        fx_row.setSpacing(8)
        self.overlay_stroke_chk = QCheckBox("黑色描邊")
        self.overlay_stroke_width_spin = QDoubleSpinBox()
        self.overlay_stroke_width_spin.setRange(0.0, 4.5)
        self.overlay_stroke_width_spin.setSingleStep(0.2)
        self.overlay_stroke_width_spin.setDecimals(1)
        self.overlay_stroke_width_spin.setSuffix(" px")
        self.overlay_shadow_chk = QCheckBox("柔和陰影")
        fx_row.addWidget(self.overlay_stroke_chk)
        fx_row.addWidget(self.overlay_stroke_width_spin)
        fx_row.addWidget(self.overlay_shadow_chk)
        fx_row.addStretch()
        af.addRow("字幕描邊與陰影：", fx_row)

        font_tip = QLabel("提示：Fedora 可安裝 mrsw-biz-udpgothic-fonts 或 mplus-1p-fonts 獲得更多護眼日文字體。")
        font_tip.setObjectName("MutedLabel")
        font_tip.setWordWrap(True)
        af.addRow(font_tip)

        anki_scroll = QScrollArea()
        anki_scroll.setWidgetResizable(True)
        anki_scroll.setWidget(anki_tab)
        tabs.addTab(anki_scroll, "Anki・語音與外觀")

        # --- Tab 2: 文本接收、Hook 與 Wine ---
        hook_tab = QWidget()
        hf = QFormLayout(hook_tab)
        hf.setSpacing(10)

        self.ws_enabled_chk = QCheckBox("啟用內建 WebSocket 接收器（對接 Textractor / LunaTranslator / Agent）")
        hf.addRow(self.ws_enabled_chk)

        self.ws_port_spin = QSpinBox()
        self.ws_port_spin.setRange(1024, 65535)
        hf.addRow("WebSocket 連接埠：", self.ws_port_spin)

        self.clip_watch_chk = QCheckBox("啟用背景剪貼簿自動監聽（KDE Wayland 使用 wl-paste --watch）")
        hf.addRow(self.clip_watch_chk)

        self.dedup_chk = QCheckBox("自動清理引擎重複字元（如「ああいい」→「あい」）")
        hf.addRow(self.dedup_chk)

        self.ignore_non_jp_chk = QCheckBox("自動忽略不含日文字元的剪貼簿與字幕內容")
        hf.addRow(self.ignore_non_jp_chk)

        self.wine_cmd_edit = QLineEdit()
        hf.addRow("Wine / 啟動指令：", self.wine_cmd_edit)

        self.wine_locale_edit = QLineEdit()
        hf.addRow("生肉日區 Locale：", self.wine_locale_edit)

        tabs.addTab(hook_tab, "Hook・字幕與 Wine")

        layout.addWidget(tabs, 1)

        # 底部儲存 / 取消
        btns = QHBoxLayout()
        btns.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        save_btn = QPushButton("儲存設定")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._save_and_accept)
        btns.addWidget(save_btn)
        layout.addLayout(btns)

    def _load_values(self) -> None:
        c = self.config
        self.anki_url_edit.setText(c.anki_url)
        self.deck_edit.setText(c.deck_name)
        self.note_type_edit.setText(c.note_type)
        self.daily_limit_spin.setValue(c.daily_card_limit)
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
        self.overlay_width_spin.setValue(max(OVERLAY_MIN_WIDTH, min(OVERLAY_MAX_WIDTH, int(c.overlay_width or 820))))
        self.overlay_height_spin.setValue(max(OVERLAY_MIN_HEIGHT, min(OVERLAY_MAX_HEIGHT, int(c.overlay_height or 128))))
        align_idx = self.overlay_align_combo.findData(c.overlay_text_align)
        if align_idx >= 0:
            self.overlay_align_combo.setCurrentIndex(align_idx)
        self.overlay_blind_listen_chk.setChecked(c.overlay_blind_listen)
        self.overlay_mpv_auto_fit_chk.setChecked(c.overlay_mpv_auto_fit)
        self.overlay_auto_hide_chk.setChecked(c.overlay_auto_hide_on_source_close)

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
                self.overlay_color_combo.setItemText(custom_idx, f"自訂 ({norm_col})")
                self.overlay_color_combo.setCurrentIndex(custom_idx)
        self._refresh_color_btn_swatch(norm_col)
        self.overlay_stroke_chk.setChecked(c.overlay_stroke_enabled)
        self.overlay_stroke_width_spin.setValue(max(0.0, min(4.5, float(c.overlay_stroke_width))))
        self.overlay_shadow_chk.setChecked(c.overlay_shadow_enabled)

        self.ws_enabled_chk.setChecked(c.ws_enabled)
        self.ws_port_spin.setValue(c.ws_port)
        self.clip_watch_chk.setChecked(c.clipboard_watch)
        self.dedup_chk.setChecked(c.dedup_repeated_chars)
        self.ignore_non_jp_chk.setChecked(c.ignore_non_japanese)
        self.wine_cmd_edit.setText(c.wine_command)
        self.wine_locale_edit.setText(c.wine_locale)

    def _refresh_color_btn_swatch(self, hex_color: str) -> None:
        self.overlay_color_btn.setStyleSheet(
            f"background-color: {hex_color}; color: #111827; border: 1px solid #64748b; border-radius: 6px;"
        )

    def _pick_custom_color(self) -> None:
        cur = str(self.overlay_color_combo.currentData() or self._custom_subtitle_color)
        if cur == "__custom__":
            cur = self._custom_subtitle_color
        chosen = QColorDialog.getColor(QColor(cur), self, "選擇覆蓋層字幕顏色")
        if not chosen.isValid():
            return
        hx = chosen.name().upper()
        self._custom_subtitle_color = hx
        self._refresh_color_btn_swatch(hx)
        preset_idx = self.overlay_color_combo.findData(hx)
        if preset_idx >= 0:
            self.overlay_color_combo.setCurrentIndex(preset_idx)
        else:
            custom_idx = self.overlay_color_combo.findData("__custom__")
            if custom_idx >= 0:
                self.overlay_color_combo.setItemText(custom_idx, f"自訂 ({hx})")
                self.overlay_color_combo.setCurrentIndex(custom_idx)

    def _save_and_accept(self) -> None:
        c = self.config
        c.anki_url = self.anki_url_edit.text().strip() or "http://127.0.0.1:8765"
        c.deck_name = self.deck_edit.text().strip() or "Galgame日語"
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
        c.overlay_width = self.overlay_width_spin.value()
        c.overlay_height = self.overlay_height_spin.value()
        c.overlay_text_align = str(self.overlay_align_combo.currentData() or "left")
        c.overlay_blind_listen = self.overlay_blind_listen_chk.isChecked()
        c.overlay_mpv_auto_fit = self.overlay_mpv_auto_fit_chk.isChecked()
        c.overlay_auto_hide_on_source_close = self.overlay_auto_hide_chk.isChecked()
        c.overlay_font_family = str(self.overlay_font_combo.currentData() or "Noto Sans CJK JP")
        c.overlay_font_weight = int(self.overlay_weight_combo.currentData() or 500)
        picked_col = str(self.overlay_color_combo.currentData() or "#EAE5DA")
        c.overlay_text_color = self._custom_subtitle_color if picked_col == "__custom__" else picked_col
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
        self.accept()
