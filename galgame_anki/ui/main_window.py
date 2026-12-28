"""GalAnki 轻量二次元伴读主窗口：Galgame Hook + mpv 视频字幕 + 原声录制 + 系统化 N5→N1 学习蓝图 + 一键 Anki 制卡。"""

from __future__ import annotations

import html as _html
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPoint, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.adapters import create_platform_adapter
from galgame_anki.adapters.media_utils import (
    extract_video_audio_mp3,
    extract_video_frame_webp,
    play_mp3_bytes_async,
    stop_active_audio_preview,
)
from galgame_anki.adapters.hook_engine import (
    GameHookManager,
    HookTargetProcess,
    HookThreadInfo,
    detect_pe_arch,
    discover_wine_game_targets,
    ensure_textractor_installed,
    list_wine_tasklist,
)
from galgame_anki.adapters.mpv_bridge import MpvSubtitleBridge, MpvSubtitleEvent
from galgame_anki.adapters.okular_bridge import query_okular_context
from galgame_anki.adapters.text_sources import TextIngestionManager
from galgame_anki.config import AppConfig
from galgame_anki.core.anki_client import (
    AnkiCardPayload,
    AnkiConnectClient,
    launch_anki_background,
)
from galgame_anki.core.context_meaning import context_gloss_is_chinese, explain_lookup_in_sentence, format_contextual_meaning, rank_senses_by_context
from galgame_anki.core.dictionary import DictionaryEngine
from galgame_anki.core.english_bridge import EnglishBridgeInfo
from galgame_anki.core.study_map import AMBER_STAGES, focus_for
from galgame_anki.core.verb_lesson import VerbLesson
from galgame_anki.core.grammar_engine import (
    OfflineGrammarEngine,
    build_web_ai_prompt,
    split_modifier_and_head,
    translate_en_to_ja_free,
    translate_gloss_to_zh_cn,
    translate_sentence_free,
)
from galgame_anki.core.learning_progress import LearningProgressStore
from galgame_anki.core.phrase_matcher import build_phrase_token, find_phrase_for_token
from galgame_anki.core.sentence_bank import SentenceBankItem, SentenceBankScanner
from galgame_anki.core.sentence_store import SentenceRecord, SentenceStore
from galgame_anki.core.tokenizer import (
    JapaneseTokenizer,
    Token,
    highlight_target_in_sentence,
)
from galgame_anki.core.voice_pack import VoicePackManager
from galgame_anki.core.word_usage import word_usage_html
from galgame_anki.core.word_associations import WordAssociationEngine, WordAssociationTree
from galgame_anki.ui.amber_home_widget import AmberStartHomeWidget
from galgame_anki.ui.mind_map_widget import LogicalMindMapWidget
from galgame_anki.ui.blueprint_dialog import LearningBlueprintDialog
from galgame_anki.ui.card_forge_dialog import CardForgeDialog, ForgedCardData
from galgame_anki.ui.extra_dialogs import (
    AnkiUnifyDialog,
    DifficultyGuideDialog,
    DictionaryManagerDialog,
)
from galgame_anki.ui.hook_dialog import HookManagerDialog
from galgame_anki.ui.lookup_popup import LookupDetailPanel
from galgame_anki.ui.media_bridge_dialog import MediaBridgeDialog
from galgame_anki.ui.overlay_window import OverlayWindow
from galgame_anki.ui.sentence_bank_dialog import SentenceBankDialog
from galgame_anki.ui.sentence_widget import InteractiveSentenceWidget
from galgame_anki.ui.settings_dialog import SettingsDialog
from galgame_anki.ui.setup_wizard import SetupWizardDialog
from galgame_anki.ui.theme import build_stylesheet, get_palette
from galgame_anki.ui.toast_widget import FloatingUndoToast
from galgame_anki.ui.voice_pack_dialog import VoicePackDialog
from galgame_anki.ui.workers import FunctionWorker

# 来自 galgame.dev/topic/639 的经典示例句（随时可从菜单试玩）
DEMO_SENTENCES: list[tuple[str, str]] = [
    ("攻略 Lv.2・募る", "外の世界を知りたいという想いは、募る一方だ"),
    ("攻略 Lv.2・やがて", "答えを知るために歩いた場所が、やがて道となるのだ。"),
    ("攻略 Lv.2・握り飯", "米を炊いて握り飯を作る"),
    ("攻略 Lv.3・振舞う", "明日以降、学園で顔を合わせても、まるで今日のことがなかったかのように振舞います"),
    ("攻略 Lv.3・踏ん張る", "たいした力ではなかったが、あまりにも突然のことに踏ん張れなかった。"),
    ("攻略 Lv.3・かぶれる", "『誠、あなたは少しこちらの世界にかぶれすぎた。私自身もね』"),
    ("英日联动・naive", "Don't be so naive, we have to protect this world!"),
]


class MainWindow(QMainWindow):
    """轻量化二次元伴读控制台（Galgame + mpv 视频字幕・系统语法蓝图・原声 Anki 制卡）。"""

    preview_failed = Signal(str)

    def __init__(self, config: AppConfig | None = None, load_demo: bool = False) -> None:
        super().__init__()
        self.preview_failed.connect(self._report_preview_failure)
        self.setWindowTitle("GalAnki")
        app_icon = self._load_app_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.resize(960, 620)
        self.setMinimumSize(680, 440)

        self.config = config or AppConfig.load()
        self.adapter = create_platform_adapter()
        self.dictionary = DictionaryEngine()
        self.tokenizer = JapaneseTokenizer(self.dictionary)
        self.grammar_engine = OfflineGrammarEngine()
        self.progress_store = LearningProgressStore()
        self.anki = AnkiConnectClient(self.config.anki_url)
        self.store = SentenceStore(max_history=50)
        self.voice_packs = VoicePackManager()
        self.word_associations = WordAssociationEngine(self.dictionary, self.voice_packs)
        self.sentence_bank_scanner = SentenceBankScanner(self.tokenizer, self.dictionary)
        self.ingestion = TextIngestionManager(self)
        self.hook_manager = GameHookManager(self)
        self.mpv_bridge = MpvSubtitleBridge(parent=self)
        self._hook_console_log: list[str] = []
        self.thread_pool = QThreadPool.globalInstance()
        self._active_workers: list[object] = []

        self._current_record: SentenceRecord | None = None
        self._selected_token: Token | None = None
        self._anki_connected: bool = False
        self._anki_launch_attempted: bool = False
        self._last_mined_meta: dict[int, tuple[bool, int]] = {}
        self._blueprint_dialog: LearningBlueprintDialog | None = None
        self._tray_available: bool = False
        self.tray_icon: QSystemTrayIcon | None = None
        self._force_quit: bool = False
        self._closing: bool = False
        self._main_panel_dirty: bool = False
        self._snapshot_in_flight: bool = False
        self._pending_assoc_request: tuple[int, str, str, str, str] | None = None
        self._assoc_debounce_timer = QTimer(self)
        self._assoc_debounce_timer.setSingleShot(True)
        self._assoc_debounce_timer.setInterval(220)
        self._assoc_debounce_timer.timeout.connect(self._flush_word_associations_request)

        self.overlay = OverlayWindow(
            theme_name=self.config.ui_theme,
            grammar_engine=self.grammar_engine,
            dictionary=self.dictionary,
        )
        self.overlay.restore_saved_state(
            x=self.config.overlay_x,
            y=self.config.overlay_y,
            width=self.config.overlay_width,
            height=self.config.overlay_height,
            locked=self.config.overlay_locked,
            hover_lookup=self.config.overlay_hover_lookup,
            guide_dismissed=self.config.overlay_guide_dismissed,
            replace_mode=self.config.overlay_replace_mode,
            backdrop=self.config.overlay_backdrop,
            font_size=self.config.overlay_font_size,
            always_on_top=self.config.overlay_always_on_top,
            text_align=self.config.overlay_text_align,
            blind_listen=self.config.overlay_blind_listen,
            mpv_auto_fit=self.config.overlay_mpv_auto_fit,
            auto_hide_on_source_close=self.config.overlay_auto_hide_on_source_close,
            font_family=self.config.overlay_font_family,
            font_weight=self.config.overlay_font_weight,
            text_color=self.config.overlay_text_color,
            stroke_enabled=self.config.overlay_stroke_enabled,
            stroke_width=self.config.overlay_stroke_width,
            shadow_enabled=self.config.overlay_shadow_enabled,
            show_ja_parallel=self.config.overlay_show_ja_parallel,
            show_memory_graph=self.config.overlay_show_memory_graph,
            follow_target_window=self.config.overlay_follow_target_window,
        )
        self.overlay.mine_requested.connect(self._mine_record_token)
        self.overlay.copy_prompt_requested.connect(self._copy_web_ai_prompt_for_record)
        self.overlay.translate_requested.connect(self._translate_record_for_overlay)
        self.overlay.ja_parallel_requested.connect(self._fetch_ja_parallel_for_overlay)
        self.overlay.popup.japanese_chip_clicked.connect(self._on_overlay_popup_ja_chip_clicked)
        self.overlay.loop_requested.connect(self._loop_from_overlay)
        self.overlay.replay_requested.connect(lambda: self.mpv_bridge.step_subtitle(0))
        self.mpv_bridge.navigation_failed.connect(self.overlay.show_toast)
        self.mpv_bridge.loop_changed.connect(self.overlay.loop_action.setChecked)
        self.overlay.prev_requested.connect(self._step_history_prev)
        self.overlay.next_requested.connect(self._step_history_next)
        self.overlay.merge_prev_requested.connect(self._merge_previous_sentence)
        self.overlay.open_console_requested.connect(self.show_console_window)
        self.overlay.open_settings_requested.connect(lambda: self.open_settings(initial_tab=0))
        self.overlay.audio_preview_requested.connect(self._preview_current_audio)
        self.overlay.workbench_requested.connect(self._open_study_workbench)
        self.overlay.queue_study_requested.connect(self._enqueue_study_sentence)
        self.overlay.undo_mine_requested.connect(self._undo_mined_note)
        self.overlay.visibility_changed.connect(self._on_overlay_visibility_changed)
        self.overlay.freeflow_mode_changed.connect(self._on_overlay_freeflow_changed)
        self.overlay.replace_mode_changed.connect(self._on_overlay_replace_mode_changed)
        self.overlay.state_saved.connect(self._on_overlay_state_saved)
        self.overlay.english_enrich_requested.connect(self._enrich_english_token_async)
        self._en_enrich_inflight: set[str] = set()
        self._ja_parallel_cache: dict[str, str] = {}
        self._ja_parallel_inflight: set[str] = set()

        self.undo_toast = FloatingUndoToast(theme_name=self.config.ui_theme)
        self.undo_toast.undo_requested.connect(self._undo_mined_note)

        # Galgame / mpv 关闭时自动隐藏覆盖层（600ms 短防抖，避免 mpv 无缝换集时闪关）
        self._active_mpv_connected = False
        self._active_hook_connected = False
        self._pending_close_source = ""
        self._source_close_hide_timer = QTimer(self)
        self._source_close_hide_timer.setSingleShot(True)
        self._source_close_hide_timer.setInterval(600)
        self._source_close_hide_timer.timeout.connect(self._execute_auto_hide_overlay)

        self._build_ui()
        self._setup_system_tray()
        self._setup_shortcuts()
        self._connect_signals()
        self._apply_theme(self.config.ui_theme, save=False)
        self._apply_stage_ui()

        if load_demo or not self.store.latest():
            self._ingest_sentence(DEMO_SENTENCES[0][1], source="demo")

        # 启动后自动连接 Anki（若未启动且设置启用，自动背景启动并最小化，再同步熟词与原生模板）
        QTimer.singleShot(250, self._background_sync_anki)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # === 极简顶部控制列（单一笔记本电脑屏幕友善：只留 5 个核心入口，绝不堆叠重复按钮） ===
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        tl = QHBoxLayout(top_bar)
        tl.setContentsMargins(10, 7, 10, 7)
        tl.setSpacing(6)

        # 0. 三模式极简切换胶囊（开始学习 ｜ 思维导图 ｜ 实战伴读）
        self.mode_switcher_frame = QFrame()
        ms_lay = QHBoxLayout(self.mode_switcher_frame)
        ms_lay.setContentsMargins(3, 3, 3, 3)
        ms_lay.setSpacing(3)
        self.mode_home_btn = QPushButton("开始学习")
        self.mode_home_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_home_btn.setToolTip("Amber.L 六阶自学首页：今日微课、3 秒语感热身与一键沉浸")
        self.mode_home_btn.clicked.connect(lambda: self._set_workspace_mode("home"))
        self.mode_mindmap_btn = QPushButton("思维导图")
        self.mode_mindmap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_mindmap_btn.setToolTip("全景逻辑思维导图：6 阶 26 关因果依赖、173 句型、96 官方课与当前台词映射")
        self.mode_mindmap_btn.clicked.connect(lambda: self._set_workspace_mode("mindmap"))
        self.mode_live_btn = QPushButton("实战伴读")
        self.mode_live_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_live_btn.setToolTip("实时日语台词分词、Amber 句子骨架与一键收录 Anki")
        self.mode_live_btn.clicked.connect(lambda: self._set_workspace_mode("live"))
        ms_lay.addWidget(self.mode_home_btn)
        ms_lay.addWidget(self.mode_mindmap_btn)
        ms_lay.addWidget(self.mode_live_btn)
        tl.addWidget(self.mode_switcher_frame)

        # 1. 来源菜单（游戏 / mpv）
        self.game_btn = QPushButton("来源")
        self.game_menu = QMenu(self)
        self.game_btn.setMenu(self.game_menu)
        self._rebuild_game_menu()
        tl.addWidget(self.game_btn)

        # 2. 手动开关字幕覆盖层（不自动关闭或隐藏主窗口）
        self.overlay_btn = QPushButton("覆盖层")
        self.overlay_btn.setCheckable(True)
        self.overlay_btn.setToolTip("手动显示／隐藏字幕覆盖层（不会关闭主页）")
        self.overlay_btn.clicked.connect(self._on_overlay_btn_clicked)
        tl.addWidget(self.overlay_btn)

        tl.addSpacing(2)

        # 3. 阶段切换
        self.stage_selector = QComboBox()
        self.stage_selector.setAccessibleName("字幕阅读辅助")
        self.stage_selector.setToolTip("选择字幕的读音和词典提示（Ctrl+1／2／3）")
        for mode, label in (("lv1", "假名＋双语"), ("lv2", "生词＋双语"), ("lv3", "日日释义")):
            self.stage_selector.addItem(label, mode)
        self.stage_selector.activated.connect(lambda index: self._set_stage_mode(self.stage_selector.itemData(index)))
        tl.addWidget(self.stage_selector)
        self.map_btn = QPushButton("学习地图")
        self.map_btn.setToolTip("从目前选词查看语法、词汇和我的例句（Ctrl+B）")
        self.map_btn.clicked.connect(self._open_current_map)
        tl.addWidget(self.map_btn)

        tl.addStretch()

        self.budget_pill = QLabel(f"0/{self.config.daily_card_limit}")
        self.budget_pill.setObjectName("PillInfo")
        self.budget_pill.setToolTip("今日收录 / 每日上限")
        tl.addWidget(self.budget_pill)

        # 可点击的 Anki 状态胶囊
        self.anki_pill = QPushButton("Anki…")
        self.anki_pill.setObjectName("PillWarn")
        self.anki_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anki_pill.setToolTip("点击重新连线或在背景启动 Anki")
        self.anki_pill.clicked.connect(self._on_anki_pill_clicked)
        tl.addWidget(self.anki_pill)

        # 4. 精简工具菜单
        self.more_btn = QPushButton("工具")
        self.more_btn.setObjectName("GhostBtn")
        self.more_menu = QMenu(self)
        self._build_more_menu()
        self.more_btn.setMenu(self.more_menu)
        tl.addWidget(self.more_btn)

        root.addWidget(top_bar)

        # === 主内容区 ===
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(10, 8, 10, 4)
        body_layout.setSpacing(8)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        left_col = QWidget()
        left_layout = QVBoxLayout(left_col)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        # --- 台词卡片 ---
        sent_frame = QFrame()
        sent_frame.setObjectName("SentencePanel")
        sf = QVBoxLayout(sent_frame)
        sf.setContentsMargins(12, 8, 12, 8)
        sf.setSpacing(5)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(5)

        self.game_badge = QLabel(self.config.current_game_name or "等待来源")
        self.game_badge.setObjectName("PillInfo")
        meta_row.addWidget(self.game_badge)

        self.thread_combo = QComboBox()
        self.thread_combo.setMinimumWidth(120)
        self.thread_combo.setMaximumWidth(210)
        self.thread_combo.addItem("自动线程", "auto")
        self.thread_combo.setToolTip("切换游戏 Hook 线程")
        self.thread_combo.currentIndexChanged.connect(self._on_hook_thread_changed)
        self.thread_combo.hide()
        meta_row.addWidget(self.thread_combo)

        meta_row.addStretch()

        self.sentence_badge = QLabel("")
        self.sentence_badge.setObjectName("PillOk")
        meta_row.addWidget(self.sentence_badge)

        self.mpv_replay_btn = QPushButton("重播")
        self.mpv_replay_btn.setObjectName("GhostBtn")
        self.mpv_replay_btn.setToolTip("重播目前 mpv 字幕片段")
        self.mpv_replay_btn.clicked.connect(self._replay_mpv_current)
        self.mpv_replay_btn.hide()
        meta_row.addWidget(self.mpv_replay_btn)

        self.mpv_speed_btn = QPushButton("倍速")
        self.mpv_speed_btn.setObjectName("GhostBtn")
        self.mpv_speed_btn.setCheckable(True)
        self.mpv_speed_btn.setChecked(self.config.mpv_auto_speedup)
        self.mpv_speed_btn.setToolTip("无字幕自动倍速")
        self.mpv_speed_btn.clicked.connect(self._toggle_mpv_auto_speedup)
        self.mpv_speed_btn.hide()
        meta_row.addWidget(self.mpv_speed_btn)

        self.merge_prev_btn = QPushButton("合并")
        self.merge_prev_btn.setObjectName("GhostBtn")
        self.merge_prev_btn.setToolTip("合并上一句台词与原声 (Ctrl+J)")
        self.merge_prev_btn.clicked.connect(self._merge_previous_sentence)
        meta_row.addWidget(self.merge_prev_btn)

        self.translate_btn = QPushButton("句意")
        self.translate_btn.setObjectName("GhostBtn")
        self.translate_btn.setToolTip("优先查看字幕附带译文。缺少时使用 Google 机器翻译，结果仅供参考。")
        self.translate_btn.clicked.connect(self._check_current_sentence_translation)
        meta_row.addWidget(self.translate_btn)

        self.manual_toggle_btn = QPushButton("输入")
        self.manual_toggle_btn.setObjectName("GhostBtn")
        self.manual_toggle_btn.setCheckable(True)
        self.manual_toggle_btn.setToolTip("显示／隐藏手动输入列")
        self.manual_toggle_btn.clicked.connect(lambda c: self.manual_input.setVisible(c))
        meta_row.addWidget(self.manual_toggle_btn)

        self.history_toggle_btn = QPushButton("历史")
        self.history_toggle_btn.setObjectName("GhostBtn")
        self.history_toggle_btn.setCheckable(True)
        self.history_toggle_btn.setToolTip("展开／收合近期 50 句")
        self.history_toggle_btn.clicked.connect(self._toggle_history_drawer)
        meta_row.addWidget(self.history_toggle_btn)

        sf.addLayout(meta_row)

        self.sentence_widget = InteractiveSentenceWidget(font_size=21, theme_name=self.config.ui_theme)
        self.sentence_widget.token_clicked.connect(self._on_main_token_clicked)
        sf.addWidget(self.sentence_widget)

        # Amber.L 1 行内联「修饰部 ▶ ★ 主要部」句子骨架条（实战伴读即刻看懂语序）
        self.inline_skeleton_frame = QFrame()
        self.inline_skeleton_frame.setObjectName("InlineSkeletonBar")
        sk_row = QHBoxLayout(self.inline_skeleton_frame)
        sk_row.setContentsMargins(9, 5, 9, 5)
        sk_row.setSpacing(6)
        self.inline_skeleton_tag = QLabel("句子骨架")
        sk_row.addWidget(self.inline_skeleton_tag)
        self.inline_skeleton_label = QLabel("")
        self.inline_skeleton_label.setWordWrap(True)
        self.inline_skeleton_label.setTextFormat(Qt.TextFormat.RichText)
        sk_row.addWidget(self.inline_skeleton_label, 1)
        self.inline_mindmap_btn = QPushButton("在思维导图中看 →")
        self.inline_mindmap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inline_mindmap_btn.setToolTip("把当前台词实时投射到全景逻辑思维导图上")
        self.inline_mindmap_btn.clicked.connect(self._on_inline_mindmap_or_bridge_clicked)
        sk_row.addWidget(self.inline_mindmap_btn)
        self.inline_skeleton_btn = QPushButton("逐步拆解这句 →")
        self.inline_skeleton_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inline_skeleton_btn.clicked.connect(self._on_inline_skeleton_or_generate_clicked)
        sk_row.addWidget(self.inline_skeleton_btn)
        self.inline_skeleton_frame.hide()
        sf.addWidget(self.inline_skeleton_frame)

        self.translation_label = QLabel("")
        self.translation_label.setObjectName("MutedLabel")
        self.translation_label.setWordWrap(True)
        self.translation_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.translation_label.hide()
        sf.addWidget(self.translation_label)

        self.manual_input = QLineEdit()
        self.manual_input.setPlaceholderText("贴上日语或英语句测试分词、英日联动与收录（Enter 送出）…")
        self.manual_input.returnPressed.connect(self._submit_manual_input)
        self.manual_input.hide()
        sf.addWidget(self.manual_input)

        left_layout.addWidget(sent_frame)

        # --- 查词详情卡 ---
        self.lookup_panel = LookupDetailPanel(theme_name=self.config.ui_theme)
        self.lookup_panel.mine_requested.connect(self._on_panel_mine)
        self.lookup_panel.copy_prompt_requested.connect(self._on_panel_copy_prompt)
        self.lookup_panel.audio_preview_requested.connect(self._preview_current_audio)
        self.lookup_panel.blueprint_requested.connect(self._open_grammar_blueprint)
        self.lookup_panel.lesson_requested.connect(self._open_verb_lesson)
        self.lookup_panel.study_link.requested.connect(self._open_study_focus)
        self.lookup_panel.jump_to_japanese_word_requested.connect(self._jump_to_japanese_word_in_panel)
        left_layout.addWidget(self.lookup_panel, 1)

        self.splitter.addWidget(left_col)

        # --- 右侧近期历史抽屉 ---
        self.history_drawer = QFrame()
        self.history_drawer.setObjectName("CardPanel")
        hd = QVBoxLayout(self.history_drawer)
        hd.setContentsMargins(10, 10, 10, 10)
        hd.setSpacing(6)

        hd_title = QLabel("近期台词（50 句）")
        hd_title.setStyleSheet("font-weight: 500; background: transparent;")
        hd.addWidget(hd_title)

        self.history_list = QListWidget()
        self.history_list.currentRowChanged.connect(self._on_history_selected)
        hd.addWidget(self.history_list, 1)

        self.history_drawer.hide()
        self.splitter.addWidget(self.history_drawer)
        self.splitter.setSizes([660, 200])

        # === 三模式堆叠容器：Page 0 开始学习首页 ｜ Page 1 逻辑思维导图 ｜ Page 2 实战伴读 ===
        self.main_stack = QStackedWidget()
        self.amber_home = AmberStartHomeWidget(self.progress_store, self.config.ui_theme)
        self.amber_home.start_lesson_requested.connect(self._open_amber_concept)
        self.amber_home.open_mindmap_requested.connect(lambda: self._set_workspace_mode("mindmap"))
        self.amber_home.open_official_requested.connect(lambda: self.open_learning_blueprint(open_tab="official"))
        self.amber_home.open_kana_requested.connect(lambda: self._open_amber_concept("kana_rows"))
        self.amber_home.skip_stage0_requested.connect(self._skip_amber_stage0)
        self.amber_home.start_mpv_requested.connect(self._start_mpv_from_home)
        self.amber_home.start_galgame_requested.connect(self._start_galgame_from_home)
        self.amber_home.start_novel_paste_requested.connect(self._start_novel_paste_from_home)
        self.amber_home.open_queue_requested.connect(self._open_study_queue_from_home)
        if self.config.recent_games:
            self.amber_home.set_live_context(recent_game_name=self.config.recent_games[0].get("name", ""))
        self.main_stack.addWidget(self.amber_home)

        self.mind_map_widget = LogicalMindMapWidget(
            self.progress_store,
            self.grammar_engine,
            self.config.ui_theme,
        )
        self.mind_map_widget.open_micro_lesson_requested.connect(self._open_amber_concept)
        self.mind_map_widget.open_pattern_requested.connect(
            lambda pid: self.open_learning_blueprint(pattern_id=pid)
        )
        self.mind_map_widget.open_course_requested.connect(self._open_official_course_lesson)
        self.mind_map_widget.open_reference_requested.connect(self._open_reference_topic)
        self.mind_map_widget.concept_progress_changed.connect(self._on_concept_progress_synced)
        self.main_stack.addWidget(self.mind_map_widget)

        live_page = QWidget()
        live_lay = QVBoxLayout(live_page)
        live_lay.setContentsMargins(10, 8, 10, 4)
        live_lay.setSpacing(0)
        live_lay.addWidget(self.splitter, 1)
        self.main_stack.addWidget(live_page)

        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.addWidget(self.main_stack, 1)
        root.addWidget(body, 1)

        self._workspace_mode = "home"
        self._set_workspace_mode("home")

        status_bar = QStatusBar()
        self.setStatusBar(status_bar)
        self.statusBar().showMessage(
            "点「开始这堂微课」3 分钟上手，或直接点右侧启动动画 / Galgame / 小说实战伴读"
        )

    def _rebuild_game_menu(self) -> None:
        self.game_menu.clear()

        act_launch = QAction("启动游戏...", self)
        act_launch.triggered.connect(self._launch_game_dialog)
        self.game_menu.addAction(act_launch)

        act_attach = QAction("挂载进行中游戏", self)
        act_attach.triggered.connect(self._detect_and_attach_running_game)
        self.game_menu.addAction(act_attach)

        act_media = QAction("连接 mpv...", self)
        act_media.triggered.connect(self.open_media_bridge)
        self.game_menu.addAction(act_media)

        act_mgr = QAction("Hook 线程", self)
        act_mgr.triggered.connect(self.open_hook_manager)
        self.game_menu.addAction(act_mgr)

        self.game_menu.addSeparator()

        self.act_okular_mode = QAction("Okular 阅读伴读（剪贴板自动接句）", self)
        self.act_okular_mode.setCheckable(True)
        self.act_okular_mode.setChecked(self.config.okular_companion_enabled)
        self.act_okular_mode.triggered.connect(self._toggle_okular_companion)
        self.game_menu.addAction(self.act_okular_mode)

        if self.config.recent_games:
            self.game_menu.addSeparator()
            hdr = QAction("最近游玩", self)
            hdr.setEnabled(False)
            self.game_menu.addAction(hdr)
            for item in self.config.recent_games[:5]:
                name = item.get("name", "")
                path = item.get("path", "")
                if name and path:
                    act = QAction(name, self)
                    act.triggered.connect(
                        lambda _c=False, p=path, n=name: self._launch_specific_game(Path(p), n)
                    )
                    self.game_menu.addAction(act)

        if hasattr(self, "_tray_menu"):
            self._rebuild_tray_menu()

    def _build_more_menu(self) -> None:
        self.more_menu.clear()

        # 学习
        act_bp = QAction("语法与词汇地图\tCtrl+B", self)
        act_bp.triggered.connect(lambda _c=False: self._open_current_map())
        self.more_menu.addAction(act_bp)

        act_bank = QAction("1T 句库挖矿\tCtrl+Shift+M", self)
        act_bank.triggered.connect(self.open_sentence_bank)
        self.more_menu.addAction(act_bank)

        self.more_menu.addSeparator()

        # 音讯
        act_voice = QAction("纯人声解包", self)
        act_voice.triggered.connect(lambda: self.open_voice_pack_manager(initial_tab=0))
        self.more_menu.addAction(act_voice)

        act_cond = QAction("角色听力导出", self)
        act_cond.triggered.connect(lambda: self.open_voice_pack_manager(initial_tab=1))
        self.more_menu.addAction(act_cond)

        repair = self.more_menu.addAction("补齐这句的旧卡")
        repair.setToolTip("在 mpv 重播原句，再点击原先收录的词，补上缺少的原声和用法。")
        repair.triggered.connect(self._repair_current_note)

        act_unify = self.more_menu.addAction("整理Anki卡")
        act_unify.setToolTip("一键无损归并牌组、补全纯英文卡简体中文、清除备援标注并安全去重")
        act_unify.triggered.connect(self.open_anki_unifier)

        self.more_menu.addSeparator()

        # 系统
        act_dict = QAction("词典管理", self)
        act_dict.triggered.connect(self.open_dictionary_manager)
        self.more_menu.addAction(act_dict)

        act_wiz = QAction("快速设置", self)
        act_wiz.triggered.connect(self.open_setup_wizard)
        self.more_menu.addAction(act_wiz)

        self.act_theme_toggle = QAction(
            "切换深色主题" if self.config.ui_theme == "sakura" else "切换浅色主题",
            self,
        )
        self.act_theme_toggle.triggered.connect(self._toggle_theme)
        self.more_menu.addAction(self.act_theme_toggle)

        self.act_pause = QAction("暂停监听", self)
        self.act_pause.setCheckable(True)
        self.act_pause.triggered.connect(self._toggle_listening)
        self.more_menu.addAction(self.act_pause)

        act_cfg = QAction("设置", self)
        act_cfg.triggered.connect(self.open_settings)
        self.more_menu.addAction(act_cfg)

        self.more_menu.addSeparator()

        act_quit = QAction("退出\tCtrl+Q", self)
        act_quit.triggered.connect(self.quit_application)
        self.more_menu.addAction(act_quit)

    @staticmethod
    def _load_app_icon() -> QIcon:
        """优先加载高清 512px 暮樱夜色 PNG 图标，回退至同源 SVG。"""
        data_dir = Path(__file__).resolve().parent.parent / "data"
        for name in ("galanki.png", "galanki.svg"):
            cand = data_dir / name
            if cand.exists():
                icon = QIcon(str(cand))
                if not icon.isNull():
                    return icon
        return QIcon()

    def _setup_system_tray(self) -> None:
        """建立系统匣图示（单屏幕隐形伴读核心入口；无系统匣环境安全略过）。"""
        import os

        if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
            self._tray_available = False
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self._tray_available = False
            return

        icon = self._load_app_icon()
        if icon.isNull():
            icon = self.windowIcon()
        self.tray_icon = QSystemTrayIcon(icon, self)
        self.tray_icon.setToolTip("GalAnki（左键开关控制台，右键菜单）")
        self._tray_menu = QMenu(self)
        self._rebuild_tray_menu()
        self.tray_icon.setContextMenu(self._tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.show()
        self._tray_available = True

    def _rebuild_tray_menu(self) -> None:
        if not hasattr(self, "_tray_menu"):
            return
        menu = self._tray_menu
        menu.clear()

        self._tray_overlay_act = QAction("显示覆盖层", self)
        self._tray_overlay_act.setCheckable(True)
        self._tray_overlay_act.setChecked(self.overlay.isVisible())
        self._tray_overlay_act.triggered.connect(self._toggle_overlay)
        menu.addAction(self._tray_overlay_act)

        act_console = QAction("主控制台", self)
        act_console.triggered.connect(self._toggle_console_visibility)
        menu.addAction(act_console)

        menu.addSeparator()

        act_launch = QAction("启动游戏...", self)
        act_launch.triggered.connect(self._launch_game_dialog)
        menu.addAction(act_launch)

        act_attach = QAction("挂载游戏", self)
        act_attach.triggered.connect(self._detect_and_attach_running_game)
        menu.addAction(act_attach)

        act_mpv = QAction("连接 mpv...", self)
        act_mpv.triggered.connect(self.open_media_bridge)
        menu.addAction(act_mpv)

        act_okular_tray = QAction("Okular 阅读伴读（剪贴板）", self)
        act_okular_tray.setCheckable(True)
        act_okular_tray.setChecked(self.config.okular_companion_enabled)
        act_okular_tray.triggered.connect(self._toggle_okular_companion)
        menu.addAction(act_okular_tray)

        if self.config.recent_games:
            recent_sub = menu.addMenu("最近游玩")
            for item in self.config.recent_games[:5]:
                name = item.get("name", "")
                path = item.get("path", "")
                if name and path:
                    a = QAction(name, self)
                    a.triggered.connect(
                        lambda _c=False, p=path, n=name: self._launch_specific_game(Path(p), n)
                    )
                    recent_sub.addAction(a)

        menu.addSeparator()

        tools_sub = menu.addMenu("工具")
        for label, cb in [
            ("语法与词汇地图", self._open_current_map),
            ("1T 句库挖矿", self.open_sentence_bank),
            ("纯人声解包", lambda: self.open_voice_pack_manager(initial_tab=0)),
            ("角色听力导出", lambda: self.open_voice_pack_manager(initial_tab=1)),
            ("整理Anki卡", self.open_anki_unifier),
            ("词典管理", self.open_dictionary_manager),
            ("设置", self.open_settings),
        ]:
            act = QAction(label, self)
            act.triggered.connect(cb)
            tools_sub.addAction(act)

        stage_sub = menu.addMenu(f"阶段（{self.config.stage_mode.upper()}）")
        for mode_id, lbl in [
            ("lv1", "Lv.1 假名"),
            ("lv2", "Lv.2 双语"),
            ("lv3", "Lv.3 单语"),
        ]:
            a = QAction(lbl, self)
            a.setCheckable(True)
            a.setChecked(self.config.stage_mode == mode_id)
            a.triggered.connect(lambda _c=False, m=mode_id: self._set_stage_mode(m))
            stage_sub.addAction(a)

        anki_txt = "Anki 已连" if self._anki_connected else "启动 Anki"
        act_anki = QAction(anki_txt, self)
        act_anki.triggered.connect(self._on_anki_pill_clicked)
        menu.addAction(act_anki)

        menu.addSeparator()

        act_quit = QAction("退出", self)
        act_quit.triggered.connect(self.quit_application)
        menu.addAction(act_quit)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._toggle_console_visibility()

    def _toggle_console_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.show_console_window()

    def show_console_window(self) -> None:
        """从系统匣或覆盖层唤出主控制台。"""
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def show_overlay_only_mode(self) -> None:
        """单屏幕隐形伴读模式：显示字幕覆盖层并把主窗口收进系统匣。"""
        self._toggle_overlay(True)
        if self._tray_available:
            self.hide()

    def _on_overlay_btn_clicked(self, checked: bool) -> None:
        # 打开或关闭覆盖层时一律保留主窗口不自动关闭／隐藏
        self._toggle_overlay(bool(checked))

    def quit_application(self) -> None:
        """真正退出整个应用程式（清理 KWin 置顶、Hook、mpv 与资料库连线）。"""
        self._force_quit = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._shortcut_mine)
        QShortcut(QKeySequence("Ctrl+Shift+Return"), self, activated=self._shortcut_mine_forge)
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self._shortcut_mine)
        QShortcut(QKeySequence("Ctrl+P"), self, activated=self._preview_current_audio)
        QShortcut(QKeySequence("Ctrl+J"), self, activated=self._merge_previous_sentence)
        QShortcut(QKeySequence("Ctrl+Shift+M"), self, activated=self.open_sentence_bank)
        QShortcut(QKeySequence("Ctrl+B"), self, activated=self._open_current_map)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.quit_application)
        QShortcut(QKeySequence("Ctrl+1"), self, activated=lambda: self._set_stage_mode("lv1"))
        QShortcut(QKeySequence("Ctrl+2"), self, activated=lambda: self._set_stage_mode("lv2"))
        QShortcut(QKeySequence("Ctrl+3"), self, activated=lambda: self._set_stage_mode("lv3"))

    def _shortcut_mine(self) -> None:
        tok = self.lookup_panel._current_token or self._selected_token
        if self._current_record and tok:
            self._mine_record_token(self._current_record, tok)

    def _shortcut_mine_forge(self) -> None:
        tok = self.lookup_panel._current_token or self._selected_token
        if self._current_record and tok:
            self._mine_record_token(self._current_record, tok, force_forge=True)

    def _connect_signals(self) -> None:
        self.ingestion.dedup_repeated = self.config.dedup_repeated_chars
        self.ingestion.ignore_non_japanese = self.config.ignore_non_japanese
        self.ingestion.sentence_meta_received.connect(self._on_ingestion_sentence_meta)
        self.ingestion.status_changed.connect(lambda msg: self.statusBar().showMessage(msg, 4500))

        self.hook_manager.dedup_repeated = self.config.dedup_repeated_chars
        self.hook_manager.dialogue_received.connect(self._on_hook_dialogue)
        self.hook_manager.dialogue_extended.connect(self._on_hook_dialogue_extended)
        self.hook_manager.threads_updated.connect(self._on_hook_threads_updated)
        self.hook_manager.console_logged.connect(self._on_hook_console_log)
        self.hook_manager.hook_state_changed.connect(self._on_hook_state_changed)

        self.mpv_bridge.configure_immersion(
            auto_speedup=self.config.mpv_auto_speedup,
            fast_speed=self.config.mpv_fast_speed,
            auto_pause_sub_end=self.config.mpv_auto_pause_sub_end,
        )
        self.mpv_bridge.media_title_changed.connect(self._show_mpv_title)
        self.mpv_bridge.target_info_changed.connect(self._on_mpv_target_info_changed)
        self.mpv_bridge.subtitle_received.connect(self._on_mpv_subtitle)
        self.mpv_bridge.connection_changed.connect(self._on_mpv_state_changed)
        self.mpv_bridge.subtitle_track_image_changed.connect(lambda _is_img: self._sync_mpv_native_subtitle_visibility())
        self.mpv_bridge.start()

        if self.config.ws_enabled:
            self.ingestion.start_websocket(self.config.ws_host, self.config.ws_port)
        if self.config.clipboard_watch or self.config.okular_companion_enabled:
            self.ingestion.start_clipboard_watch()

    def _start_worker(self, worker: FunctionWorker) -> None:
        """统一管理背景线程生命周期，完成或失败后自动释放参照避免内存堆积。"""
        self._active_workers.append(worker)

        def _cleanup(_arg: object = None, w: FunctionWorker = worker) -> None:
            try:
                self._active_workers.remove(w)
            except ValueError:
                pass

        worker.signals.finished.connect(_cleanup)
        worker.signals.failed.connect(_cleanup)
        self.thread_pool.start(worker)

    # === 主题与阶段切换 ===
    def _apply_theme(self, theme_name: str, save: bool = True) -> None:
        self.config.ui_theme = theme_name
        if save:
            self.config.save()
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_stylesheet(theme_name))
        if hasattr(self, "act_theme_toggle"):
            self.act_theme_toggle.setText(
                "切换深色主题" if theme_name == "sakura" else "切换浅色主题"
            )
        self.sentence_widget.set_theme_name(theme_name)
        self.lookup_panel.set_theme_name(theme_name)
        self.overlay.apply_theme(theme_name)
        self.undo_toast.apply_theme(theme_name)
        if hasattr(self, "amber_home"):
            self.amber_home.set_theme_name(theme_name)
        if hasattr(self, "mind_map_widget"):
            self.mind_map_widget.set_theme_name(theme_name)
        self._refresh_mode_switcher_style()
        self._update_inline_skeleton(self._current_record)
        if self._blueprint_dialog is not None:
            self._blueprint_dialog.theme_name = theme_name
            self._blueprint_dialog.study_map.set_theme_name(theme_name)
            self._blueprint_dialog.refresh_progress()

    def _refresh_mode_switcher_style(self) -> None:
        if not hasattr(self, "mode_switcher_frame"):
            return
        p = get_palette(self.config.ui_theme)
        self.mode_switcher_frame.setStyleSheet(
            f"QFrame {{ background:{p.bg_input}; border:1px solid {p.border}; border-radius:9px; }}"
        )
        active_css = (
            f"background:{p.accent_pink}; color:#FDFBF7; border:none; border-radius:6px; "
            "padding:4px 11px; font-size:12px; font-weight:500;"
        )
        idle_css = (
            f"background:transparent; color:{p.text_secondary}; border:none; border-radius:6px; "
            "padding:4px 11px; font-size:12px; font-weight:500;"
        )
        mode = getattr(self, "_workspace_mode", "home")
        self.mode_home_btn.setStyleSheet(active_css if mode == "home" else idle_css)
        if hasattr(self, "mode_mindmap_btn"):
            self.mode_mindmap_btn.setStyleSheet(active_css if mode == "mindmap" else idle_css)
        self.mode_live_btn.setStyleSheet(active_css if mode == "live" else idle_css)

    def _set_workspace_mode(self, mode: str) -> None:
        if mode in ("home", "mindmap", "live"):
            normalized = mode
        else:
            normalized = "live"
        self._workspace_mode = normalized
        if hasattr(self, "main_stack"):
            idx = 0 if normalized == "home" else (1 if normalized == "mindmap" else 2)
            self.main_stack.setCurrentIndex(idx)
        if normalized == "home" and hasattr(self, "amber_home"):
            self.amber_home.refresh_state()
        elif normalized == "mindmap" and hasattr(self, "mind_map_widget"):
            if self._current_record is not None:
                self.mind_map_widget.set_live_record(self._current_record)
            self.mind_map_widget.refresh_graph(select_default=False)
        self._refresh_mode_switcher_style()

    def _on_concept_progress_synced(self) -> None:
        if hasattr(self, "amber_home"):
            self.amber_home.refresh_state()
        if hasattr(self, "mind_map_widget"):
            self.mind_map_widget.refresh_graph(select_default=False)
        if self._blueprint_dialog is not None:
            self._blueprint_dialog.refresh_progress()

    def _open_official_course_lesson(self, lesson_id: str) -> None:
        dlg = self._ensure_blueprint_dialog()
        dlg.open_official_lesson(lesson_id)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _open_reference_topic(self, topic_key: str) -> None:
        dlg = self._ensure_blueprint_dialog()
        dlg.open_reference_topic(topic_key)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _open_current_sentence_in_mindmap(self) -> None:
        if hasattr(self, "mind_map_widget"):
            if self._current_record is not None:
                self.mind_map_widget.set_live_record(self._current_record)
            self._set_workspace_mode("mindmap")
            self.mind_map_widget.set_filter_mode("sentence")

    def _open_amber_concept(self, concept_key: str) -> None:
        self.open_learning_blueprint(concept_key=concept_key)

    def _skip_amber_stage0(self) -> None:
        self.progress_store.mark_stage_completed(AMBER_STAGES[0].concept_keys)
        self._on_concept_progress_synced()
        self.statusBar().showMessage("已标记 Stage 0（五十音与音调）完成，直接从 Stage 1 句子骨架开始！", 4500)

    def _start_mpv_from_home(self) -> None:
        self._set_workspace_mode("live")
        if self.mpv_bridge.is_connected:
            self._toggle_overlay(True)
            self.statusBar().showMessage("已打开 mpv 透明电影字幕覆盖层！", 3500)
        else:
            self.open_media_bridge()

    def _start_galgame_from_home(self) -> None:
        self._set_workspace_mode("live")
        if self.config.recent_games:
            first = self.config.recent_games[0]
            p = Path(first.get("path", ""))
            if p.exists():
                self._launch_specific_game(p, first.get("name", p.stem))
                return
        self._detect_and_attach_running_game()

    def _start_novel_paste_from_home(self) -> None:
        self._set_workspace_mode("live")
        self.manual_toggle_btn.setChecked(True)
        self.manual_input.show()
        self.manual_input.setFocus()
        self.statusBar().showMessage("可直接贴上日语句按 Enter 拆出句子骨架，或在阅读器复制文字自动接句！", 5000)

    def _open_study_queue_from_home(self) -> None:
        self.open_learning_blueprint()

    def _update_inline_skeleton(self, rec: SentenceRecord | None) -> None:
        if not hasattr(self, "inline_skeleton_frame"):
            return
        if rec is None or not rec.raw_text.strip():
            self.inline_skeleton_frame.hide()
            return
        p = get_palette(self.config.ui_theme)
        self.inline_skeleton_frame.setStyleSheet(
            f"QFrame#InlineSkeletonBar {{ background:{p.bg_input}; border:1px solid {p.border}; border-radius:8px; }}"
        )
        self.inline_skeleton_tag.setStyleSheet(
            f"font-size:11px; font-weight:500; color:{p.accent_pink}; background:transparent; border:none;"
        )
        self.inline_skeleton_btn.setStyleSheet(
            f"background:{p.bg_surface}; color:{p.accent_pink}; border:1px solid {p.border_accent}; "
            "border-radius:7px; padding:2px 9px; font-size:11px; font-weight:500;"
        )
        if hasattr(self, "inline_mindmap_btn"):
            self.inline_mindmap_btn.setStyleSheet(
                f"background:{p.bg_surface}; color:{p.accent_lilac}; border:1px solid {p.border}; "
                "border-radius:7px; padding:2px 9px; font-size:11px; font-weight:500;"
            )

        if rec.tokenized.language == "en":
            self.inline_skeleton_tag.setText("英日联动")
            ga = rec.grammar_analysis
            sk_prefix = ""
            if ga and ga.skeleton_predicate:
                sk_parts: list[str] = []
                if ga.skeleton_topic:
                    sk_parts.append(f"主 {_html.escape(ga.skeleton_topic)}")
                sk_parts.append(f"谓 {_html.escape(ga.skeleton_predicate)}")
                sk_prefix = (
                    f'<span style="background:{p.pill_ok_bg}; color:{p.accent_pink}; '
                    f'padding:1px 6px; border-radius:4px; font-weight:500;">'
                    f'{" ▶ ".join(sk_parts)}</span>  '
                )
            if rec.japanese_parallel:
                self.inline_skeleton_label.setText(
                    f'{sk_prefix}🇯🇵 <span style="font-weight:500;">{_html.escape(rec.japanese_parallel)}</span>'
                )
                if hasattr(self, "inline_mindmap_btn"):
                    self.inline_mindmap_btn.setText("用日语拆解这句 →")
                    self.inline_mindmap_btn.setToolTip(
                        "把这句对应的地道日语直接送入 GalAnki 分词、Amber 句子骨架与逻辑思维导图"
                    )
                    self.inline_mindmap_btn.show()
                self.inline_skeleton_btn.hide()
            else:
                # 离线优先展示本句核心英文词对应的日语锚点 + SVO 主干
                word_chips: list[str] = []
                seen_en: set[str] = set()
                for tok in rec.tokenized.tokens:
                    if tok.is_punctuation or tok.is_function_word or tok.language != "en":
                        continue
                    key = tok.lemma.lower()
                    if key in seen_en:
                        continue
                    br = getattr(tok.lookup, "english_bridge", None) if tok.lookup else None
                    if br and br.ja_links:
                        seen_en.add(key)
                        top_ja = br.ja_links[0]
                        chk = " ✓" if top_ja.is_known else ""
                        word_chips.append(
                            f'<span style="background:{p.bg_surface}; color:{p.text_primary}; '
                            f'padding:1px 6px; border-radius:4px;">'
                            f'{_html.escape(tok.lemma)} <span style="color:{p.accent_pink};">→</span> '
                            f'{_html.escape(top_ja.term)}{chk}</span>'
                        )
                    if len(word_chips) >= 3:
                        break
                if word_chips or sk_prefix:
                    self.inline_skeleton_label.setText(f"{sk_prefix}{'  '.join(word_chips)}".strip())
                else:
                    self.inline_skeleton_label.setText(
                        f'<span style="color:{p.text_secondary};">英文视频伴读模式 · 点右侧按钮生成地道日语对照</span>'
                    )
                if hasattr(self, "inline_mindmap_btn"):
                    self.inline_mindmap_btn.hide()
                self.inline_skeleton_btn.setText("生成日语对照")
                self.inline_skeleton_btn.setEnabled(True)
                self.inline_skeleton_btn.show()
            self.inline_skeleton_label.setStyleSheet(
                f"font-size:12px; color:{p.text_primary}; background:transparent; border:none;"
            )
            self.inline_skeleton_frame.show()
            return

        self.inline_skeleton_tag.setText("句子骨架")
        if hasattr(self, "inline_mindmap_btn"):
            self.inline_mindmap_btn.setText("在思维导图中看 →")
            self.inline_mindmap_btn.setToolTip("把当前台词实时投射到全景逻辑思维导图上")
            self.inline_mindmap_btn.show()
        self.inline_skeleton_btn.setText("逐步拆解这句 →")
        self.inline_skeleton_btn.setEnabled(True)
        self.inline_skeleton_btn.show()

        split = split_modifier_and_head(rec.grammar_analysis, rec.raw_text)
        if split is None:
            self.inline_skeleton_frame.hide()
            return
        mod_bg = p.bg_surface
        mod_fg = p.text_secondary
        head_bg = p.pill_ok_bg
        head_fg = p.accent_pink
        chips: list[str] = []
        for lbl, txt in split.modifiers:
            chips.append(
                f'<span style="background:{mod_bg}; color:{mod_fg}; padding:1px 6px; border-radius:4px;">'
                f'{_html.escape(lbl)}：{_html.escape(txt)}</span>'
            )
        chips.append(
            f'<span style="background:{head_bg}; color:{head_fg}; padding:1px 7px; border-radius:4px; font-weight:500;">'
            f'★ 主要部：{_html.escape(split.head_text)}</span>'
        )
        arrow = f' <span style="color:{p.accent_pink};">▶</span> '
        self.inline_skeleton_label.setText(arrow.join(chips))
        self.inline_skeleton_label.setStyleSheet(
            f"font-size:12px; color:{p.text_primary}; background:transparent; border:none;"
        )
        self.inline_skeleton_frame.show()

    def _on_inline_mindmap_or_bridge_clicked(self) -> None:
        rec = self._current_record
        if rec is not None and rec.tokenized.language == "en" and rec.japanese_parallel:
            self._open_japanese_parallel_sentence()
            return
        self._open_current_sentence_in_mindmap()

    def _on_inline_skeleton_or_generate_clicked(self) -> None:
        rec = self._current_record
        if rec is not None and rec.tokenized.language == "en":
            self._generate_en_to_ja_parallel(rec)
            return
        self._open_current_map()

    def _open_japanese_parallel_sentence(self) -> None:
        rec = self._current_record
        if rec is None or not rec.japanese_parallel:
            return
        ja_text = rec.japanese_parallel
        orig_zh = rec.pack_translation or rec.sentence_translation
        ja_rec = self._ingest_sentence(
            ja_text,
            source="bridge_ja",
            media_title=rec.media_title or "英日联动对照",
        )
        if orig_zh and not ja_rec.sentence_translation:
            ja_rec.sentence_translation = orig_zh
            if self._current_record is ja_rec:
                self.translation_label.setText(f"译文：{orig_zh}")
                self.translation_label.show()
        self.statusBar().showMessage(
            "🇯🇵 已切换至对应日语整句拆解，可点「在思维导图中看 →」查看完整语序与语法逻辑！",
            5500,
        )

    def _generate_en_to_ja_parallel(self, rec: SentenceRecord) -> None:
        if rec is None or not rec.raw_text.strip():
            return
        self.inline_skeleton_btn.setEnabled(False)
        self.inline_skeleton_btn.setText("生成中…")
        raw = rec.raw_text
        need_zh = not bool(rec.pack_translation or rec.sentence_translation)

        def _fetch() -> tuple[str, str]:
            ja_txt = translate_en_to_ja_free(raw)
            zh_txt = translate_sentence_free(raw) if need_zh else ""
            return ja_txt, zh_txt

        def _on_ok(res: tuple[str, str]) -> None:
            if self._closing:
                return
            ja_txt, zh_txt = res
            if ja_txt:
                rec.japanese_parallel = ja_txt
            if zh_txt and not rec.sentence_translation:
                rec.sentence_translation = zh_txt
                if self._current_record is rec:
                    self.translation_label.setText(f"译文：{zh_txt}")
                    self.translation_label.show()
            if self._current_record is rec:
                self._update_inline_skeleton(rec)
                if not ja_txt:
                    self.statusBar().showMessage("暂时无法生成日语对照，请检查网络或稍后再试。", 4000)
                else:
                    self.statusBar().showMessage(
                        "🇯🇵 已生成地道日语对照！点「用日语拆解这句 →」可深入拆解日语语序与句型。",
                        5000,
                    )
            if self.overlay.isVisible() and ja_txt:
                self.overlay.set_japanese_parallel(rec, ja_txt)

        def _on_fail(_err: str) -> None:
            if self._closing:
                return
            if self._current_record is rec:
                self.inline_skeleton_btn.setEnabled(True)
                self.inline_skeleton_btn.setText("生成日语对照")
                self.statusBar().showMessage("生成日语对照失败，请稍后重试。", 4000)

        worker = FunctionWorker(_fetch)
        worker.signals.finished.connect(_on_ok)
        worker.signals.failed.connect(_on_fail)
        self._start_worker(worker)

    def _fetch_ja_parallel_for_overlay(self, rec: SentenceRecord) -> None:
        """覆盖层开启「英日双轨」时后台异步为英文台词生成地道日语对照（带 128 句 LRU 缓存）。"""
        if self._closing or rec is None or rec.tokenized.language != "en":
            return
        raw = rec.raw_text.strip()
        if not raw:
            return
        if rec.japanese_parallel:
            self.overlay.set_japanese_parallel(rec, rec.japanese_parallel)
            return
        cached = self._ja_parallel_cache.get(raw)
        if cached:
            rec.japanese_parallel = cached
            self.overlay.set_japanese_parallel(rec, cached)
            if self._current_record is rec:
                self._update_inline_skeleton(rec)
            return
        if raw in self._ja_parallel_inflight:
            return
        self._ja_parallel_inflight.add(raw)

        def _do_tr() -> str:
            try:
                return translate_en_to_ja_free(raw)
            finally:
                self._ja_parallel_inflight.discard(raw)

        def _on_done(ja_txt: str) -> None:
            if self._closing or not ja_txt:
                return
            self._ja_parallel_cache[raw] = ja_txt
            if len(self._ja_parallel_cache) > 128:
                oldest = next(iter(self._ja_parallel_cache))
                self._ja_parallel_cache.pop(oldest, None)
            rec.japanese_parallel = ja_txt
            if self.overlay.isVisible():
                self.overlay.set_japanese_parallel(rec, ja_txt)
            if self._current_record is rec:
                self._update_inline_skeleton(rec)

        worker = FunctionWorker(_do_tr)
        worker.signals.finished.connect(_on_done)
        worker.signals.failed.connect(lambda _e, r=raw: self._ja_parallel_inflight.discard(r))
        self._start_worker(worker)

    def _on_overlay_popup_ja_chip_clicked(self, ja_term: str) -> None:
        """在覆盖层英文联想图谱里点击任意日语节点：浮窗内原地翻面查日语音调与释义，可直接一键收录至 Galgame日语。"""
        term = (ja_term or "").strip()
        if not term:
            return
        match = self.dictionary.lookup_exact_or_deinflect(term, lemma_hint=term)
        lemma = match.lemma if match else term
        reading = match.reading if match else ""
        already_known = lemma in self.store.known_words or term in self.store.known_words
        ja_tok = Token(
            surface=term,
            lemma=lemma,
            reading=reading,
            start=0,
            end=0,
            is_punctuation=False,
            is_function_word=False,
            has_dict_entry=bool(match and match.all_entries),
            is_known=already_known,
            lookup=match,
            language="ja",
        )
        en_hint = self.dictionary.lookup_japanese_to_english_hint(lemma)
        self.overlay.popup.peek_japanese_token(
            ja_tok,
            self.config.effective_dict_preference(),
            already_known,
            en_hint=en_hint,
        )

    def _enrich_english_token_async(self, token: Token) -> None:
        """后台为未命中本地词库的生僻英文词补全音标、简体中文释义与日语对应，并无闪烁刷新浮窗/主面板。"""
        if self._closing or getattr(token, "language", "ja") != "en":
            return
        br0 = getattr(token.lookup, "english_bridge", None) if token.lookup else None
        if br0 is not None and br0.is_proper_noun:
            return
        lemma = (token.lookup.lemma if token.lookup else token.lemma).strip().lower()
        if not lemma or lemma in self._en_enrich_inflight:
            return
        self._en_enrich_inflight.add(lemma)
        known_snap = set(self.store.known_words)
        pos_hint = token.part_of_speech or ""

        def _do_enrich() -> Any:
            try:
                self.dictionary.enrich_english_online(lemma, known_words=known_snap)
                return self.dictionary.lookup_english(
                    token.surface, known_words=known_snap, pos_hint=pos_hint
                )
            finally:
                self._en_enrich_inflight.discard(lemma)

        def _on_done(new_match: Any) -> None:
            if self._closing or new_match is None:
                return
            token.lookup = new_match
            token.has_dict_entry = bool(new_match.all_entries or new_match.english_bridge)
            if self.overlay.isVisible():
                self.overlay.refresh_popup_if_showing(token)
            if self._selected_token is token and self.lookup_panel._current_token is token:
                self._show_token_in_panel(token, immediate_assoc=False)

        worker = FunctionWorker(_do_enrich)
        worker.signals.finished.connect(_on_done)
        worker.signals.failed.connect(lambda _e, lm=lemma: self._en_enrich_inflight.discard(lm))
        self._start_worker(worker)

    def _jump_to_japanese_word_in_panel(self, ja_term: str) -> None:
        """点击英日联动卡片里的任意日语词时，直接在右侧查词详情卡展开该日语词的音调、释义与词族。"""
        term = (ja_term or "").strip()
        if not term:
            return
        match = self.dictionary.lookup_exact_or_deinflect(term, lemma_hint=term)
        lemma = match.lemma if match else term
        reading = match.reading if match else ""
        already_known = lemma in self.store.known_words or term in self.store.known_words
        ja_tok = Token(
            surface=term,
            lemma=lemma,
            reading=reading,
            start=0,
            end=len(term),
            is_punctuation=False,
            is_function_word=False,
            has_dict_entry=bool(match and match.all_entries),
            is_known=already_known,
            lookup=match,
            language="ja",
        )
        rec = self._current_record
        self.lookup_panel.show_token(
            token=ja_tok,
            dict_preference=self.config.effective_dict_preference(),
            already_known=already_known,
            particle_info=self.grammar_engine.get_particle_info(term),
            sentence=rec.japanese_parallel if (rec and rec.japanese_parallel) else (rec.raw_text if rec else ""),
            translation=(rec.pack_translation or rec.sentence_translation) if rec else "",
            phrase_token=None,
            tokens=(),
        )
        req_id = getattr(self, "_assoc_req_id", 0) + 1
        self._assoc_req_id = req_id
        self._assoc_debounce_timer.stop()
        self._pending_assoc_request = (
            req_id,
            lemma,
            reading,
            rec.raw_text if rec else "",
            self._resolve_voice_pack_id(rec) or "",
        )
        self._flush_word_associations_request()
        self.statusBar().showMessage(
            f"🇯🇵 已联动查阅对应日语词「{lemma}」（点击上方任意英文词即可切回）",
            4500,
        )

    def _toggle_theme(self) -> None:
        next_theme = "starlight" if self.config.ui_theme == "sakura" else "sakura"
        self._apply_theme(next_theme, save=True)
        label = "暮夜护眼（深色）" if next_theme == "starlight" else "暖纸护眼（浅色）"
        self.statusBar().showMessage(f"已切换主题：{label}", 3000)

    def _apply_stage_ui(self) -> None:
        mode = self.config.stage_mode
        self.stage_selector.setCurrentIndex(self.stage_selector.findData(mode))

        show_furi = mode == "lv1" and self.config.overlay_furigana_in_lv1
        self.sentence_widget.set_display_options(22, show_furi, theme_name=self.config.ui_theme)
        self.overlay.set_context(
            dict_preference=self.config.effective_dict_preference(),
            known_words=self.store.known_words,
            font_size=self.config.overlay_font_size,
            show_furigana=show_furi,
            opacity=self.config.overlay_opacity,
            theme_name=self.config.ui_theme,
        )
        if self._current_record and self._selected_token:
            self._show_token_in_panel(self._selected_token)

    def _set_stage_mode(self, mode: str) -> None:
        self.config.stage_mode = mode
        self.config.save()
        self._apply_stage_ui()
        self._rebuild_tray_menu()
        names = {
            "lv1": "Lv.1 五十音破冰（精准假名提示 + 双语）",
            "lv2": "Lv.2 精细沉浸（1T 高亮 + 双语）",
            "lv3": "Lv.3 登楼撤梯（日日单语优先）",
        }
        self.statusBar().showMessage(f"已切换阶段：{names.get(mode, mode)}", 3500)

    def _toggle_history_drawer(self, checked: bool) -> None:
        self.history_drawer.setVisible(checked)
        if checked and getattr(self, "_history_dirty", False):
            self._history_dirty = False
            self._refresh_history_list(
                select_record_id=self._current_record.record_id if self._current_record else None
            )

    # === 游戏纯净人声抽取、mpv 无损切片与试听 ===
    def _current_game_exe_path(self) -> str:
        target = self.hook_manager.attached_target
        if target is not None and target.exe_path:
            return str(target.exe_path)
        if self.config.current_game_name and self.config.recent_games:
            for item in self.config.recent_games:
                if item.get("name") == self.config.current_game_name and item.get("path"):
                    return str(item["path"])
        return ""

    def _resolve_voice_pack_id(self, rec: SentenceRecord | None = None) -> str | None:
        if self.config.active_voice_pack_id:
            return self.config.active_voice_pack_id
        game_name = (rec.media_title if rec else "") or self.config.current_game_name
        matched = self.voice_packs.resolve_pack_for_game(
            game_name=game_name,
            exe_path=self._current_game_exe_path(),
        )
        return matched.pack_id if matched is not None else None

    def _prefetch_voice_pack_in_background(self, rec: SentenceRecord) -> None:
        if rec.source == "mpv":
            return
        pack_id = self._resolve_voice_pack_id(rec)
        if not pack_id:
            return
        snapshot_text = rec.raw_text

        def _match() -> None:
            res = self.voice_packs.match_and_extract_voice(
                text=snapshot_text,
                pack_id=pack_id,
                game_name=rec.media_title or self.config.current_game_name,
                exe_path=self._current_game_exe_path(),
            )
            if not res.matched_line or rec.raw_text != snapshot_text:
                return
            if res.translation and not rec.pack_translation:
                rec.pack_translation = res.translation
            if res.has_voice and res.audio_clip is not None:
                rec.audio_clip = res.audio_clip
                rec.audio_source = "voice_pack"
            elif rec.audio_source == "":
                rec.audio_source = "silent"

        worker = FunctionWorker(_match)
        self._start_worker(worker)

    def _extract_audio_for_record(self, rec: SentenceRecord) -> tuple[bytes, str] | None:
        # 1. 若为 mpv 本地视频且带有准确字幕时间轴，优先由 FFmpeg 无损直接裁切原声！
        if rec.video_path and rec.sub_start is not None and rec.sub_end is not None:
            if rec.audio_clip is not None:
                return rec.audio_clip
            mpv_clip = extract_video_audio_mp3(
                audio_stream_index=rec.audio_stream_index,
                video_path=rec.external_audio_path or rec.video_path,
                start_sec=rec.sub_start,
                end_sec=rec.sub_end,
            )
            if mpv_clip is not None:
                rec.audio_clip = mpv_clip
                rec.audio_source = "mpv"
                return mpv_clip

        # 2. 已取得纯净原包人声／mpv 原声时直接重用
        if rec.audio_clip is not None:
            return rec.audio_clip

        if rec.source == "mpv":
            return None

        # 3. 已索引游戏本体／解包「台词 ↔ 纯净声优人声」（0% BGM・0% 音效）
        if rec.audio_source == "silent":
            return None
        pack_id = self._resolve_voice_pack_id(rec)
        if pack_id:
            res = self.voice_packs.match_and_extract_voice(
                text=rec.raw_text,
                pack_id=pack_id,
                game_name=rec.media_title or self.config.current_game_name,
                exe_path=self._current_game_exe_path(),
            )
            if res.matched_line:
                if res.translation and not rec.pack_translation:
                    rec.pack_translation = res.translation
                if res.has_voice and res.audio_clip is not None:
                    rec.audio_clip = res.audio_clip
                    rec.audio_source = "voice_pack"
                    return res.audio_clip
                rec.audio_source = "silent"
                return None
        return None

    def _report_preview_failure(self, message: str) -> None:
        self.overlay.show_toast(message)
        self.statusBar().showMessage(message, 5000)

    def _preview_current_audio(self) -> None:
        if self._current_record is None:
            return
        rec = self._current_record
        self.statusBar().showMessage("🔊 正在截取本句原声语音...")

        def _do() -> tuple[bytes, str] | None:
            return self._extract_audio_for_record(rec)

        worker = FunctionWorker(_do)
        worker.signals.finished.connect(lambda clip: self._on_audio_preview_ready(clip, rec))
        worker.signals.failed.connect(
            lambda err: self.preview_failed.emit(f"语音试听失败：{err}")
        )
        self._start_worker(worker)

    def _on_audio_preview_ready(self, clip: tuple[bytes, str] | None, rec: SentenceRecord) -> None:
        if not clip and rec.source == "mpv":
            message = "试听失败：缺少字幕起讫时间" if None in (rec.sub_start, rec.sub_end) else "试听失败：FFmpeg 无法读取视频或所选音轨"
            self._report_preview_failure(message)
            return
        if not clip:
            if rec.audio_source == "silent":
                self.statusBar().showMessage("🔇 剧本确认本句为旁白／无配音角色。", 4500)
            else:
                self.statusBar().showMessage(
                    "找不到此句纯净人声（可至「🎮 游戏/视频 → 📦 解包游戏提取纯人声」建立游戏索引）。",
                    5000,
                )
            return
        mp3_bytes, name = clip
        play_mp3_bytes_async(mp3_bytes, self.preview_failed.emit)
        src_hint = "纯净原包人声" if rec.audio_source == "voice_pack" else "原声"
        self.statusBar().showMessage(f"🔊 正在试听{src_hint}（{len(mp3_bytes) / 1024:.1f} KB · {name}）", 3500)

    # === Anki 同步与制卡 ===
    def _update_budget_pill(self) -> None:
        count = self.store.today_mined_count
        limit = self.config.daily_card_limit
        self.budget_pill.setText(f"{count}/{limit}")
        self.budget_pill.setObjectName("PillWarn" if count >= limit else "PillInfo")
        self.budget_pill.style().unpolish(self.budget_pill)
        self.budget_pill.style().polish(self.budget_pill)

    def _on_anki_pill_clicked(self) -> None:
        if self._anki_connected:
            self.statusBar().showMessage(
                f"✓ Anki 已连线，已同步 {len(self.store.known_words)} 个已知词汇",
                3000,
            )
            return
        self._anki_launch_attempted = False
        self.anki_pill.setText("启动 Anki…")
        self.statusBar().showMessage("正在启动 Anki 并连线 AnkiConnect…", 6000)
        self._background_sync_anki(allow_auto_launch=True, force_launch=True)

    def _background_sync_anki(
        self,
        allow_auto_launch: bool = True,
        force_launch: bool = False,
    ) -> None:
        def _sync() -> dict:
            launched_msg = ""
            try:
                ver = self.anki.ping()
            except Exception:
                should_launch = force_launch or (
                    allow_auto_launch and self.config.auto_launch_anki and not self._anki_launch_attempted
                )
                if should_launch:
                    self._anki_launch_attempted = True
                    ok, msg = launch_anki_background(minimize_on_wayland=not force_launch)
                    if ok:
                        launched_msg = msg
                        ver = None
                        for _ in range(18):
                            if self._closing:
                                break
                            time.sleep(1.2)
                            try:
                                ver = self.anki.ping()
                                break
                            except Exception:
                                continue
                        if ver is None:
                            raise RuntimeError(
                                "已启动 Anki，但连线 AnkiConnect 逾时（请确认已安装插件 2055492159 或完成设置档选择）"
                            )
                    else:
                        raise RuntimeError(msg)
                else:
                    raise

            self.anki.ensure_deck(self.config.deck_name)
            self.anki.ensure_note_type(self.config.note_type)
            known: set[str] = set()
            if self.config.auto_sync_known_words:
                known.update(self.anki.fetch_known_words(self.config.deck_name))
            today_count = self.anki.get_today_mined_count(self.config.deck_name)

            # 若已存在独立英文视频牌组，一并同步英文熟词与今日计数（不提前建空牌组）
            en_deck = (self.config.english_deck_name or "").strip()
            if en_deck and en_deck != self.config.deck_name:
                try:
                    existing_decks = set(self.anki.invoke("deckNames") or [])
                    if en_deck in existing_decks:
                        if self.config.auto_sync_known_words:
                            en_known = self.anki.fetch_known_words(en_deck)
                            known.update(en_known)
                            known.update(w.lower() for w in en_known if w and w.isascii())
                        today_count += self.anki.get_today_mined_count(en_deck)
                except Exception:
                    pass

            return {
                "version": ver,
                "known": known,
                "today": today_count,
                "launched_msg": launched_msg,
            }

        worker = FunctionWorker(_sync)
        worker.signals.finished.connect(self._on_anki_sync_ok)
        worker.signals.failed.connect(
            lambda err, forced=force_launch: self._on_anki_sync_fail(err, show_status=forced)
        )
        self._start_worker(worker)

    def _on_anki_sync_ok(self, info: dict) -> None:
        if self._closing:
            return
        self._anki_connected = True
        self.store.known_words.update(info["known"])
        self.store.today_mined_count = int(info["today"])
        self._update_budget_pill()

        self.anki_pill.setText("Anki 已连")
        self.anki_pill.setToolTip(f"已连线 AnkiConnect，已同步 {len(self.store.known_words)} 个学习词汇")
        self.anki_pill.setObjectName("PillOk")
        self.anki_pill.style().unpolish(self.anki_pill)
        self.anki_pill.style().polish(self.anki_pill)
        self._rebuild_tray_menu()
        if info.get("launched_msg"):
            self.statusBar().showMessage(info["launched_msg"], 5000)

        if self._current_record is not None:
            self._retokenize_current()

    def _on_anki_sync_fail(self, err: str, show_status: bool = False) -> None:
        self._anki_connected = False
        self.anki_pill.setText("启动 Anki")
        self.anki_pill.setToolTip("点击启动 Anki 并连线 AnkiConnect")
        self.anki_pill.setObjectName("PillWarn")
        self.anki_pill.style().unpolish(self.anki_pill)
        self.anki_pill.style().polish(self.anki_pill)
        self._rebuild_tray_menu()
        if show_status and err:
            self.statusBar().showMessage(f"Anki 启动／连线失败：{err}", 7000)

    # === 多来源文本进流（Galgame Hook / mpv 视频 / Okular 伴读 / 剪贴板） ===
    def _on_ingestion_sentence_meta(self, text: str, source: str, media_title: str) -> None:
        rec = self._ingest_sentence(text, source=source, media_title=media_title)
        if source == "clipboard" and not media_title and self.config.okular_companion_enabled and rec is not None:
            self._enrich_record_with_okular_context(rec)

    def _enrich_record_with_okular_context(self, rec: SentenceRecord) -> None:
        """背景静默查询执行中 Okular 的书名与页码，补上 SourceGame 来源标签（不阻塞查词）。"""
        def _query():
            return query_okular_context(timeout=0.5)

        def _done(ctx: Any) -> None:
            if self._closing or ctx is None or not getattr(ctx, "label", ""):
                return
            rec.media_title = ctx.label
            if self._current_record is rec:
                short = ctx.label[:24] + ("…" if len(ctx.label) > 24 else "")
                self.game_badge.setText(short)
                self.game_badge.setObjectName("PillOk")
                self.game_badge.style().unpolish(self.game_badge)
                self.game_badge.style().polish(self.game_badge)

        worker = FunctionWorker(_query)
        worker.signals.finished.connect(_done)
        self._start_worker(worker)

    def _sync_mpv_native_subtitle_visibility(self) -> None:
        """单一真相来源：仅在覆盖层实际显示且为文字字幕时隐藏 mpv 原字幕，其余情况立即恢复。"""
        if not self.mpv_bridge.is_connected:
            return
        should_hide = (
            self.config.mpv_hide_native_sub_with_overlay
            and self.overlay.isVisible()
            and not self.overlay.is_freeflow_mode
            and (self.config.overlay_replace_mode or self.overlay._backdrop == "transparent")
            and not self.mpv_bridge.is_image_subtitle_track
        )
        if should_hide:
            self.mpv_bridge.set_native_subtitle_visible(False)
        elif self.mpv_bridge.hid_native_subtitle:
            self.mpv_bridge.set_native_subtitle_visible(True)

    def _schedule_auto_hide_overlay_for_source(self, source_kind: str) -> None:
        """当挂载的 Galgame 或 mpv 关闭时，经短防抖确认后自动隐藏覆盖层（不误关 Okular 伴读）。"""
        if self._closing or not self.config.overlay_auto_hide_on_source_close:
            return
        if not self.overlay.isVisible():
            return
        self._pending_close_source = source_kind
        self._source_close_hide_timer.start()

    def _execute_auto_hide_overlay(self) -> None:
        if self._closing or not self.config.overlay_auto_hide_on_source_close:
            return
        if not self.overlay.isVisible():
            return
        if (
            self._active_mpv_connected
            or self._active_hook_connected
            or self.mpv_bridge.is_connected
            or self.hook_manager.is_attached
        ):
            return
        # 若使用者正在用 Okular 剪贴板伴读／手动输入查词，不因背景 mpv 结束而误关覆盖层
        if (
            self._current_record is not None
            and self._current_record.source in ("clipboard", "manual")
            and self.config.okular_companion_enabled
        ):
            return
        self.overlay.popup.hide()
        self.overlay.hide()
        label = "mpv" if self._pending_close_source == "mpv" else "游戏"
        self.statusBar().showMessage(f"{label}已关闭，已自动隐藏覆盖层", 4500)

    def _sync_overlay_target_window(self) -> None:
        """将当前活跃的 mpv / Galgame 窗口元数据同步给覆盖层 KWin 智能跟随引擎。"""
        if self._closing:
            return
        if self._active_mpv_connected or self.mpv_bridge.is_connected:
            self.overlay.set_target_window(
                kind="mpv",
                pid=self.mpv_bridge.mpv_pid,
                wm_classes=("mpv", "io.mpv.mpv"),
                title_hint=self.mpv_bridge.media_title,
            )
            return
        tgt = self.hook_manager.attached_target
        if (self._active_hook_connected or self.hook_manager.is_attached) and tgt is not None:
            exe = (tgt.exe_name or "").strip()
            stem = Path(exe).stem if exe else ""
            classes = tuple(x for x in (exe, stem) if x)
            self.overlay.set_target_window(
                kind="galgame",
                pid=int(tgt.linux_pid or 0),
                wm_classes=classes,
                title_hint=tgt.name or stem,
            )
            return
        self.overlay.set_target_window(kind="")

    def _on_mpv_target_info_changed(self, _pid: int, _title: str) -> None:
        if not self._closing:
            self._sync_overlay_target_window()

    def _on_mpv_state_changed(self, connected: bool, msg: str) -> None:
        if self._closing:
            return
        was_connected = self._active_mpv_connected
        self._active_mpv_connected = bool(connected)
        self.overlay.set_mpv_connected(connected)
        self._sync_overlay_target_window()
        if hasattr(self, "amber_home"):
            self.amber_home.set_live_context(mpv_connected=connected)
        self.mpv_replay_btn.setVisible(connected)
        self.mpv_speed_btn.setVisible(connected)
        if connected:
            self._source_close_hide_timer.stop()
            self.game_badge.setText(msg)
            self.game_badge.setObjectName("PillOk")
            self.game_badge.style().unpolish(self.game_badge)
            self.game_badge.style().polish(self.game_badge)
            # mpv 连线时覆盖层自动切为全透明电影字幕；仅在覆盖层打开时隐藏 mpv 原字幕
            self.overlay.set_backdrop("transparent", save=False)
            self._sync_mpv_native_subtitle_visibility()
        else:
            if self.overlay._backdrop == "transparent" and self.config.overlay_backdrop != "transparent":
                self.overlay.set_backdrop(self.config.overlay_backdrop, save=False)
            if was_connected:
                self._schedule_auto_hide_overlay_for_source("mpv")
        self.statusBar().showMessage(msg, 4500)

    def _toggle_mpv_auto_speedup(self, checked: bool) -> None:
        self.config.mpv_auto_speedup = checked
        self.config.save()
        self.mpv_bridge.configure_immersion(
            auto_speedup=self.config.mpv_auto_speedup,
            fast_speed=self.config.mpv_fast_speed,
            auto_pause_sub_end=self.config.mpv_auto_pause_sub_end,
        )
        self.statusBar().showMessage(
            f"⚡ 已打开无字幕自动 {self.config.mpv_fast_speed:.1f}x 快进（sub-transition）"
            if checked
            else "已关闭无字幕自动倍速，恢复 1.0x 原速播放",
            4000,
        )

    def _replay_mpv_current(self) -> None:
        sub_start = self._current_record.sub_start if self._current_record else None
        if self.mpv_bridge.replay_current_subtitle(sub_start=sub_start):
            self.statusBar().showMessage("🔁 已跳回本句字幕开头重播", 2500)
        else:
            self.statusBar().showMessage("目前 mpv 尚未记录字幕时间轴。", 3000)

    def _merge_previous_sentence(self) -> None:
        cur = self._current_record or self.store.latest()
        if cur is None:
            return
        prev = self.store.peek_previous_record(cur.record_id)
        if prev is None:
            self.statusBar().showMessage("目前没有上一句可合并。", 3000)
            return

        sep = "　" if prev.raw_text.rstrip().endswith(("。", "！", "？", "!", "?", "」", "』")) else ""
        merged_text = prev.raw_text.rstrip() + sep + cur.raw_text.lstrip()
        tokenized = self.tokenizer.tokenize(merged_text, self.store.known_words)
        analysis = self.grammar_engine.analyze(tokenized)
        merged = self.store.merge_previous_into_record(cur.record_id, tokenized, grammar_analysis=analysis)
        if merged is None:
            msg = "只能依播放顺序合并同一部视频、同一音轨的字幕。"
            self.statusBar().showMessage(msg, 4000)
            if self.overlay.isVisible():
                self.overlay.show_toast(msg)
            return

        self._refresh_history_list(select_record_id=merged.record_id)
        self._display_record(merged)
        if self.overlay.isVisible():
            self.overlay.show_record(merged)
            self.overlay.show_toast("➕ 已合并上一句（时间轴原声同步合并）")
        self.statusBar().showMessage("➕ 已将上一句与本句合并为完整台词（制卡时将切出合并后完整原声）", 4500)

    def _show_mpv_title(self, title: str) -> None:
        if not self._closing and title:
            self.game_badge.setText(title[:24] + ("…" if len(title) > 24 else ""))
            self.game_badge.setToolTip(title)

    def _on_mpv_subtitle(self, ev: MpvSubtitleEvent) -> None:
        if self._closing or self.ingestion.paused:
            return
        self._show_mpv_title(ev.media_title)
        self._ingest_sentence(
            ev.text,
            source="mpv",
            media_title=ev.media_title,
            video_path=ev.video_path,
            sub_start=ev.sub_start,
            sub_end=ev.sub_end,
            mpv_event=ev,
        )

    def _ingest_sentence(
        self,
        text: str,
        source: str,
        media_title: str = "",
        video_path: str = "",
        sub_start: float | None = None,
        sub_end: float | None = None,
        mpv_event: MpvSubtitleEvent | None = None,
    ) -> SentenceRecord:
        prev_rec = self.store.latest()
        tokenized = self.tokenizer.tokenize(text, self.store.known_words)
        analysis = self.grammar_engine.analyze(tokenized)
        rec = self.store.add(
            tokenized,
            source=source,
            media_title=media_title,
            video_path=video_path,
            sub_start=sub_start,
            sub_end=sub_end,
            audio_stream_index=mpv_event.audio_stream_index if mpv_event else None,
            external_audio_path=mpv_event.external_audio_path if mpv_event else "",
            grammar_analysis=analysis,
        )
        if mpv_event is not None and mpv_event.chinese_subtitle:
            rec.pack_translation = mpv_event.chinese_subtitle
        if mpv_event is not None and mpv_event.japanese_subtitle:
            rec.japanese_parallel = mpv_event.japanese_subtitle
        if tokenized.language == "en":
            self.dictionary.english_bridge.ensure_reverse_index_ready(async_if_large=True)
        # 1. 若已索引游戏纯净人声包，新台词到达时即刻背景抽出 0% BGM 声优原声并推进剧情光标
        self._prefetch_voice_pack_in_background(rec)

        # 2. 仅针对无法事后回溯时间轴的即时游戏画面（source="hook"）静默捕获 CG；
        #    mpv 视频具备精准 video_path + sub_start，改为按下「一键收录」时按需裁切，彻底避免每句启动 4K FFmpeg 导致风扇狂转！
        if source == "hook" and (
            self.config.capture_screenshot_on_mine or self.config.quick_forge_before_mine
        ):
            self._snapshot_scene_in_background(rec)

        if source != "demo":
            src_label = media_title or self.config.current_game_name or source
            self.progress_store.record_sentence_seen(analysis.grammar_hits, text, src_label)
            if self._workspace_mode != "live":
                self._set_workspace_mode("live")

        self._prepend_history_record(rec)
        self._display_record(rec, force_ui=False)
        if self.overlay.isVisible():
            self.overlay.show_record(rec)
        return rec

    def _extract_screenshot_for_record(self, rec: SentenceRecord) -> tuple[bytes, str] | None:
        """按需截取记忆卡配图：mpv 视频直接依时间轴抽帧（零平时功耗），其余来源则即时截取画面。"""
        if rec.screenshot_clip is not None:
            return rec.screenshot_clip
        if rec.video_path and rec.sub_start is not None:
            frame = extract_video_frame_webp(rec.video_path, rec.sub_start)
            if frame is not None:
                rec.screenshot_clip = frame
                return frame
        shot = self.adapter.capture_screenshot_webp()
        if shot is not None:
            rec.screenshot_clip = shot
        return shot

    def _snapshot_scene_in_background(self, rec: SentenceRecord) -> None:
        # 节流守卫：快速连点剧本跳句时避免堆叠大量背景截图子进程
        if self._snapshot_in_flight:
            return
        self._snapshot_in_flight = True

        def _snap() -> None:
            try:
                self._extract_screenshot_for_record(rec)
            finally:
                self._snapshot_in_flight = False

        worker = FunctionWorker(_snap)
        self._start_worker(worker)

    def _check_current_sentence_translation(self) -> None:
        if self._current_record is None:
            return
        rec = self._current_record
        if rec.pack_translation:
            rec.sentence_translation = rec.pack_translation
        if rec.sentence_translation:
            self.translation_label.setText(f"🌐 语境理解：{rec.sentence_translation}")
            self.translation_label.setVisible(not self.translation_label.isVisible())
            return

        self.translate_btn.setEnabled(False)
        self.translate_btn.setText("核对中…")
        original = rec.raw_text
        worker = FunctionWorker(translate_sentence_free, original)
        worker.signals.finished.connect(lambda tr: self._on_sentence_trans_ok(rec, tr, original))
        worker.signals.failed.connect(self._on_sentence_trans_fail)
        self._start_worker(worker)

    def _on_overlay_state_saved(self, state: dict) -> None:
        self.config.overlay_x = int(state.get("x", -1))
        self.config.overlay_y = int(state.get("y", -1))
        self.config.overlay_width = int(state.get("width", 820))
        self.config.overlay_height = int(state.get("height", 128))
        self.config.overlay_locked = bool(state.get("locked", False))
        self.config.overlay_hover_lookup = bool(state.get("hover_lookup", True))
        self.config.overlay_blind_listen = bool(state.get("blind_listen", self.config.overlay_blind_listen))
        self.config.overlay_mpv_auto_fit = bool(state.get("mpv_auto_fit", self.config.overlay_mpv_auto_fit))
        self.config.overlay_auto_hide_on_source_close = bool(
            state.get("auto_hide_on_source_close", self.config.overlay_auto_hide_on_source_close)
        )
        if "follow_target_window" in state:
            self.config.overlay_follow_target_window = bool(state["follow_target_window"])
        self.config.overlay_always_on_top = bool(state.get("always_on_top", True))
        self.config.overlay_replace_mode = bool(state.get("replace_mode", True))
        self.config.overlay_backdrop = str(state.get("backdrop", "vn_dark"))
        self.config.overlay_font_size = int(state.get("font_size", self.config.overlay_font_size))
        self.config.overlay_font_family = str(state.get("font_family", self.config.overlay_font_family))
        self.config.overlay_font_weight = int(state.get("font_weight", self.config.overlay_font_weight))
        self.config.overlay_text_color = str(state.get("text_color", self.config.overlay_text_color))
        self.config.overlay_stroke_enabled = bool(state.get("stroke_enabled", self.config.overlay_stroke_enabled))
        self.config.overlay_stroke_width = float(state.get("stroke_width", self.config.overlay_stroke_width))
        self.config.overlay_shadow_enabled = bool(state.get("shadow_enabled", self.config.overlay_shadow_enabled))
        self.config.overlay_text_align = str(state.get("text_align", self.config.overlay_text_align))
        self.config.overlay_guide_dismissed = bool(state.get("guide_dismissed", False))
        if "show_ja_parallel" in state:
            self.config.overlay_show_ja_parallel = bool(state["show_ja_parallel"])
        if "show_memory_graph" in state:
            self.config.overlay_show_memory_graph = bool(state["show_memory_graph"])
        self.config.save()

    def _on_overlay_replace_mode_changed(self, replace_mode: bool) -> None:
        self.config.overlay_replace_mode = replace_mode
        self._sync_mpv_native_subtitle_visibility()

    def _on_overlay_freeflow_changed(self, _freeflow: bool) -> None:
        self._sync_mpv_native_subtitle_visibility()

    def _translate_record_for_overlay(self, rec: SentenceRecord) -> None:
        if rec.pack_translation:
            self._on_sentence_trans_ok(rec, rec.pack_translation)
            return
        original = rec.raw_text
        worker = FunctionWorker(translate_sentence_free, original)
        worker.signals.finished.connect(lambda tr: self._on_sentence_trans_ok(rec, tr, original))
        worker.signals.failed.connect(self._on_sentence_trans_fail)
        self._start_worker(worker)

    def _on_sentence_trans_ok(self, rec: SentenceRecord, trans: str, original: str | None = None) -> None:
        self.translate_btn.setEnabled(True)
        self.translate_btn.setText("句意")
        if original is not None and original != rec.raw_text:
            return
        trans = rec.pack_translation or trans
        if not trans:
            self.statusBar().showMessage("无法取得参考句意，可改点「📋 问 Gemini/GPT」。", 4000)
            return
        rec.sentence_translation = trans
        if self._current_record is rec:
            self.translation_label.setText(f"🌐 语境理解：{trans}")
            self.translation_label.show()
        self.overlay.set_inline_translation(rec, trans)

    def _on_sentence_trans_fail(self, _err: str) -> None:
        self.translate_btn.setEnabled(True)
        self.translate_btn.setText("句意")
        self.statusBar().showMessage("目前无法连线核对翻译，可看「🧭 理解本句与语法」离线语序骨架或复制给 Gemini/GPT。", 4500)

    def _on_hook_dialogue(self, sentence: str, _thread_key: str) -> None:
        if self.ingestion.paused:
            return
        self._ingest_sentence(sentence, source="hook", media_title=self.config.current_game_name)

    def _on_hook_dialogue_extended(self, sentence: str, _thread_key: str) -> None:
        """打字机停顿后补完后半句：原地更新目前这一句，保留原始语音起始时间戳且不漏字！"""
        if self.ingestion.paused:
            return
        prev_ids = (
            {h.pattern_id for h in self._current_record.grammar_analysis.grammar_hits}
            if (self._current_record and self._current_record.grammar_analysis)
            else set()
        )
        tokenized = self.tokenizer.tokenize(sentence, self.store.known_words)
        analysis = self.grammar_engine.analyze(tokenized)
        rec = self.store.extend_latest(tokenized, grammar_analysis=analysis)

        new_hits = [h for h in analysis.grammar_hits if h.pattern_id not in prev_ids]
        if new_hits:
            self.progress_store.record_sentence_seen(
                new_hits,
                sentence,
                rec.media_title or self.config.current_game_name or "hook",
            )

        self._prefetch_voice_pack_in_background(rec)
        self._prepend_history_record(rec)
        self._display_record(rec, force_ui=False)
        if self.overlay.isVisible():
            self.overlay.show_record(rec)

    def _should_defer_main_panel_render(self) -> bool:
        """覆盖层运作且主窗口隐藏／最小化／背景非焦点时，延后主面板重绘与联想查询以大幅降低 CPU 功耗。"""
        if not self.overlay.isVisible():
            return False
        return (not self.isVisible()) or self.isMinimized() or (not self.isActiveWindow())

    def _sync_deferred_main_panel(self) -> None:
        if self._closing or not self._main_panel_dirty:
            return
        self._main_panel_dirty = False
        if self._current_record is not None:
            self._display_record(self._current_record, force_ui=True)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_deferred_main_panel()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.ActivationChange, QEvent.Type.WindowStateChange):
            if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
                self._sync_deferred_main_panel()

    def _display_record(self, rec: SentenceRecord, *, force_ui: bool = True) -> None:
        self._current_record = rec
        self._selected_token = None
        if rec.grammar_analysis is None:
            rec.grammar_analysis = self.grammar_engine.analyze(rec.tokenized)

        if not force_ui and self._should_defer_main_panel_render():
            self._main_panel_dirty = True
            self._assoc_debounce_timer.stop()
            return
        self._main_panel_dirty = False

        self.sentence_widget.set_sentence(rec.tokenized)
        self._update_inline_skeleton(rec)
        if hasattr(self, "mind_map_widget"):
            self.mind_map_widget.set_live_record(rec)
        self.lookup_panel.set_sentence_analysis(rec.grammar_analysis)

        if rec.sentence_translation:
            self.translation_label.setText(f"译文：{rec.sentence_translation}")
            self.translation_label.show()
        else:
            self.translation_label.hide()

        hit_cnt = len(rec.grammar_analysis.grammar_hits)
        lang_prefix = "EN · " if rec.tokenized.language == "en" else ""
        grammar_suffix = f" · 句型 {hit_cnt}" if hit_cnt else ""
        if rec.tokenized.is_1t_sentence:
            self.sentence_badge.setText(f"{lang_prefix}1T{grammar_suffix}")
            target_obj_name = "PillOk"
        else:
            self.sentence_badge.setText(f"{lang_prefix}生词 {rec.tokenized.unknown_count}{grammar_suffix}")
            target_obj_name = "PillInfo"
        if self.sentence_badge.objectName() != target_obj_name:
            self.sentence_badge.setObjectName(target_obj_name)
            self.sentence_badge.style().unpolish(self.sentence_badge)
            self.sentence_badge.style().polish(self.sentence_badge)

        auto_tok = next((t for t in rec.tokenized.tokens if t.is_1t_candidate), None)
        if auto_tok is None:
            auto_tok = next(
                (t for t in rec.tokenized.tokens if t.is_content_word and not t.is_known),
                None,
            )
        if auto_tok is not None:
            self._selected_token = auto_tok
            self._show_token_in_panel(auto_tok, immediate_assoc=False)
        else:
            self._selected_token = None
            self._assoc_debounce_timer.stop()
            self.lookup_panel.clear_token()
            self.lookup_panel.set_word_associations(None)

    @staticmethod
    def _format_history_item_text(rec: SentenceRecord) -> str:
        prefix = "★ " if rec.tokenized.is_1t_sentence else ""
        mined_tag = f" ✓{len(rec.mined_words)}" if rec.mined_words else ""
        preview = rec.raw_text.replace("\n", " ")
        if len(preview) > 26:
            preview = preview[:26] + "…"
        return f"{prefix}{preview}{mined_tag}"

    def _prepend_history_record(self, rec: SentenceRecord) -> None:
        """O(1) 增量更新历史列表，避免每句字幕清空重建全部项目。"""
        label = self._format_history_item_text(rec)
        self.history_list.blockSignals(True)
        try:
            top = self.history_list.item(0) if self.history_list.count() > 0 else None
            if top is not None and top.data(Qt.ItemDataRole.UserRole) == rec.record_id:
                top.setText(label)
            else:
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, rec.record_id)
                self.history_list.insertItem(0, item)
                max_rows = len(self.store.all_records())
                while self.history_list.count() > max_rows:
                    removed = self.history_list.takeItem(self.history_list.count() - 1)
                    del removed
            self.history_list.setCurrentRow(0)
        finally:
            self.history_list.blockSignals(False)

    def _refresh_history_list(self, select_record_id: int | None = None) -> None:
        self.history_list.blockSignals(True)
        self.history_list.clear()
        target_row = 0
        for row, rec in enumerate(self.store.all_records()):
            item = QListWidgetItem(self._format_history_item_text(rec))
            item.setData(Qt.ItemDataRole.UserRole, rec.record_id)
            self.history_list.addItem(item)
            if select_record_id is not None and rec.record_id == select_record_id:
                target_row = row
        if self.history_list.count() > 0:
            self.history_list.setCurrentRow(target_row)
        self.history_list.blockSignals(False)

    def _on_history_selected(self, row: int) -> None:
        if row < 0:
            return
        item = self.history_list.item(row)
        if not item:
            return
        rec = self.store.get_by_id(item.data(Qt.ItemDataRole.UserRole))
        if rec:
            self._display_record(rec)
            if self.overlay.isVisible():
                self.overlay.show_record(rec)

    def _loop_from_overlay(self, enabled: bool) -> None:
        if not enabled:
            self.mpv_bridge.stop_sentence_loop()
            return
        rec = self._current_record
        if (not rec or rec.source != "mpv" or rec.sub_start is None or rec.sub_end is None
                or not self.mpv_bridge.loop_subtitle(rec.sub_start, rec.sub_end)):
            self.overlay.loop_action.setChecked(False)
            self.overlay.show_toast("请先播放一条有起讫时间的字幕。")

    def _overlay_uses_mpv(self) -> bool:
        return self.mpv_bridge.is_connected and (
            self._current_record is None or self._current_record.source in ("demo", "mpv"))

    def _step_history_prev(self) -> None:
        if self._overlay_uses_mpv():
            self.mpv_bridge.step_subtitle(-1)
            return
        row = self.history_list.currentRow()
        if row + 1 < self.history_list.count():
            self.history_list.setCurrentRow(row + 1)
        elif self.overlay.isVisible():
            self.overlay.show_toast("已经是最早一句历史", 1400)

    def _step_history_next(self) -> None:
        if self._overlay_uses_mpv():
            self.mpv_bridge.step_subtitle(1)
            return
        row = self.history_list.currentRow()
        if row > 0:
            self.history_list.setCurrentRow(row - 1)
        elif self.overlay.isVisible():
            self.overlay.show_toast("已经是最新一句", 1400)

    def _on_main_token_clicked(self, token: Token, _anchor: QPoint) -> None:
        self._selected_token = token
        self._show_token_in_panel(token)

    def _show_token_in_panel(self, token: Token, *, immediate_assoc: bool = True) -> None:
        self._selected_token = token
        record = self._current_record
        is_en = getattr(token, "language", "ja") == "en"
        phrase_tok: Token | None = None
        if record is not None:
            if is_en:
                tok_idx = next((i for i, t in enumerate(record.tokenized.tokens) if t is token), -1)
                if tok_idx >= 0:
                    phrase_tok = self.dictionary.find_english_phrase_for_token(
                        record.tokenized.tokens, tok_idx, known_words=self.store.known_words
                    )
            else:
                pm = find_phrase_for_token(record.raw_text, record.tokenized.tokens, token, self.dictionary)
                if pm is not None:
                    phrase_tok = build_phrase_token(pm)
        active_tok = phrase_tok if phrase_tok is not None else token
        if is_en:
            known_low = {w.lower() for w in self.store.known_words if w}
            already_known = (
                active_tok.lemma.lower() in known_low
                or active_tok.surface.lower() in known_low
            )
            particle_info = None
        else:
            already_known = active_tok.lemma in self.store.known_words or active_tok.surface in self.store.known_words
            particle_info = self.grammar_engine.get_particle_info(token.surface)
        self.lookup_panel.show_token(
            token=token,
            dict_preference=self.config.effective_dict_preference(),
            already_known=already_known,
            particle_info=particle_info,
            sentence=record.raw_text if record else "",
            translation=(record.pack_translation or record.sentence_translation) if record else "",
            phrase_token=phrase_tok,
            tokens=record.tokenized.tokens if record else (),
        )
        if is_en and not active_tok.is_function_word:
            br_cur = getattr(active_tok.lookup, "english_bridge", None) if active_tok.lookup else None
            if (br_cur is None or not br_cur.is_proper_noun) and (
                br_cur is None or not br_cur.zh_gloss or not br_cur.ja_links
            ):
                self._enrich_english_token_async(active_tok)

        # 离线即时展开「🌳 联想记忆树」（英文词自动联动首个对应日语词的汉字词族与复合词！）
        req_id = getattr(self, "_assoc_req_id", 0) + 1
        self._assoc_req_id = req_id
        self._assoc_debounce_timer.stop()
        self._pending_assoc_request = None
        self.lookup_panel.set_word_associations(None)
        match = active_tok.lookup
        if is_en:
            br_assoc: EnglishBridgeInfo | None = getattr(match, "english_bridge", None) if match else None
            if br_assoc and br_assoc.ja_links:
                lemma = br_assoc.ja_links[0].term
                reading = br_assoc.ja_links[0].reading
            else:
                return
        else:
            lemma = match.lemma if match else active_tok.lemma
            reading = match.reading if match else active_tok.reading
        if (particle_info is not None and phrase_tok is None) or not lemma:
            return
        cur_sent = self._current_record.raw_text if self._current_record else ""
        pack_id = self._resolve_voice_pack_id(self._current_record) or ""
        self._pending_assoc_request = (req_id, lemma, reading, cur_sent, pack_id)
        if immediate_assoc:
            self._flush_word_associations_request()
        else:
            self._assoc_debounce_timer.start()

    def _flush_word_associations_request(self) -> None:
        if self._closing or self._pending_assoc_request is None:
            return
        req_id, lemma, reading, cur_sent, pack_id = self._pending_assoc_request
        self._pending_assoc_request = None
        if getattr(self, "_assoc_req_id", 0) != req_id:
            return
        known_snap = set(self.store.known_words)

        def _build() -> WordAssociationTree:
            return self.word_associations.build_tree(
                lemma=lemma,
                reading=reading,
                known_words=known_snap,
                current_sentence=cur_sent,
                active_pack_id=pack_id,
            )

        worker = FunctionWorker(_build)
        worker.signals.finished.connect(
            lambda tree, rid=req_id: self.lookup_panel.set_word_associations(tree)
            if (not self._closing and getattr(self, "_assoc_req_id", 0) == rid)
            else None
        )
        self._start_worker(worker)

    # === 零付费 API：一键复制高品质提问词给 Google AI Pro / ChatGPT Plus ===
    def _on_panel_copy_prompt(self, token: Token | None) -> None:
        if self._current_record is not None:
            self._copy_web_ai_prompt_for_record(self._current_record, token)

    def _copy_web_ai_prompt_for_record(self, record: SentenceRecord, token: Token | None) -> None:
        target_word = ""
        target_reading = ""
        if token is not None:
            match = token.lookup
            target_word = match.lemma if match else token.lemma
            target_reading = match.reading if match else token.reading
        hits = record.grammar_analysis.grammar_hits if record.grammar_analysis else []
        prompt = build_web_ai_prompt(
            sentence=record.raw_text,
            target_word=target_word,
            target_reading=target_reading,
            grammar_hits=hits,
        )
        cb = QGuiApplication.clipboard()
        if cb is not None:
            self.ingestion.mark_self_copied(prompt)
            cb.setText(prompt)
        msg = "已复制日语拆解提问词！直接 Ctrl+V 贴到 Gemini / ChatGPT 即可。"
        self.statusBar().showMessage(msg, 5500)
        if self.overlay.isVisible():
            self.overlay.show_toast("已复制提问词，可贴给 Gemini / GPT")

    # === Refold 精炼制卡（精选核心释义 + 声优原声 + 画面 CG + 语境理解 + 离线语序句型） ===
    def _repair_current_note(self) -> None:
        record = self._current_record
        token = self.lookup_panel._current_token or self._selected_token
        if not record or record.source != "mpv" or not record.media_title or not token:
            self.statusBar().showMessage("先在 mpv 重播旧卡那句台词，再点击原先收录的词。", 6500)
            return
        target = token.lookup.lemma if token.lookup else token.lemma
        sentence = highlight_target_in_sentence(record.raw_text, token.start, token.end)
        deck, model, title = self.config.deck_name, self.config.note_type, record.media_title
        particle = self.grammar_engine.get_particle_info(token.surface)

        def repair() -> str:
            old = self.anki.find_sentence_note(deck, model, target, sentence, title)
            fields = old["fields"]
            updates = {}
            if not fields.get("WordUsage", {}).get("value", "").strip():
                meaning = fields.get("DefinitionBilingual", {}).get("value", "")
                updates["WordUsage"] = word_usage_html(
                    token,
                    meaning,
                    particle,
                    sentence=record.raw_text,
                    tokens=record.tokenized.tokens,
                )
            if not fields.get("SentenceAudio", {}).get("value", "").strip():
                clip = self._extract_audio_for_record(record)
                if not clip:
                    raise ValueError("这句的原声还没取得。请确认视频、音轨和字幕时间，再重播一次。")
                data, filename = clip
                stored = self.anki.store_media_bytes(filename, data)
                updates["SentenceAudio"] = f"[sound:{stored}]"
            if not updates:
                return f"「{target}」的旧卡已经有原声和用法。"
            if "WordUsage" not in fields:
                self.anki.ensure_note_type(model)
            self.anki.invoke("updateNoteFields", note={"id": old["noteId"], "fields": updates})
            return f"已补齐「{target}」的旧卡，复习进度已保留。"

        self.statusBar().showMessage(f"正在寻找「{target}」的旧卡…")
        worker = FunctionWorker(repair)
        worker.signals.finished.connect(lambda message: self.statusBar().showMessage(message, 6500))
        worker.signals.failed.connect(lambda message: self.statusBar().showMessage(message, 8500))
        self._start_worker(worker)

    def _on_panel_mine(self, token: Token) -> None:
        if self._current_record is not None:
            self._mine_record_token(self._current_record, token)

    def _mine_record_token(
        self,
        record: SentenceRecord,
        token: Token,
        force_forge: bool | None = None,
    ) -> None:
        """默认一键直写精炼记忆卡（自动挑最相关释义＋原声＋截图＋联想树，右下角可撤销）；按住 Shift 点击才弹出编辑窗。"""
        if self.store.today_mined_count >= self.config.daily_card_limit:
            self.statusBar().showMessage(
                f"💡 今日已达建议上限（{self.config.daily_card_limit} 张），适时切换无阻沉浸享受剧情防爆仓。",
                5000,
            )

        is_en = getattr(token, "language", "ja") == "en"
        target_deck = (self.config.english_deck_name or "Galgame英语").strip() if is_en else self.config.deck_name
        match = token.lookup
        bridge: EnglishBridgeInfo | None = getattr(match, "english_bridge", None) if match else None
        lemma = match.lemma if match else token.lemma
        reading = (bridge.ipa if (is_en and bridge and bridge.ipa) else (match.reading if match else token.reading))
        pitch = "" if is_en else ("/".join(match.pitches[:3]) if (match and match.pitches) else "")
        effective_trans = record.sentence_translation or record.pack_translation

        if is_en:
            default_bi = bridge.zh_gloss if bridge else ""
            default_mono = bridge.to_anki_monolingual() if bridge else ""
            bi_senses = [default_bi] if default_bi else []
            mono_senses = [default_mono] if default_mono else []
            alt_lemmas: list[tuple[str, str, str, str]] = []
            particle = None
        else:
            by_lang = match.senses_by_language(max_per_lang=5) if match else {"zh": [], "ja": [], "en": []}
            raw_bi_senses = (
                [s.text for s in by_lang["zh"]]
                or [s.text for s in by_lang["en"]]
                or (match.concise_senses("bilingual", max_senses=5, strict=True) if match else [])
            )
            mono_senses = [s.text for s in by_lang["ja"]] or (
                match.concise_senses("monolingual", max_senses=4, strict=True) if match else []
            )
            bi_senses = rank_senses_by_context(
                raw_bi_senses,
                sentence_translation=effective_trans,
                raw_sentence=record.raw_text,
                target_surface=token.surface,
            )
            base_bi = bi_senses[0] if bi_senses else (match.best_concise_meaning("bilingual", strict=True) if match else "")
            contextual_gloss, _ = explain_lookup_in_sentence(
                token, record.raw_text, effective_trans, tokens=record.tokenized.tokens
            )
            default_bi = contextual_gloss or (
                format_contextual_meaning(token.surface, lemma, base_bi, match.reasons)
                if (match and base_bi)
                else base_bi
            )
            # 去除冗余「（日英备援）／（日日备援）」标签；若只有英文或为空，后台线程会自动补译简中并写入本地缓存
            if not default_bi and by_lang["ja"]:
                default_bi = by_lang["ja"][0].text
            default_mono = mono_senses[0] if mono_senses else (match.best_concise_meaning("monolingual", strict=True) if match else "")

            if default_bi and default_bi not in bi_senses:
                bi_senses = [default_bi] + bi_senses

            alt_lemmas = []
            if match and match.alt_matches:
                for alt in match.alt_matches[:3]:
                    alt_base = alt.best_concise_meaning("bilingual", strict=True)
                    alt_ctx = format_contextual_meaning(token.surface, alt.lemma, alt_base, alt.reasons) if alt_base else ""
                    alt_mn = alt.best_concise_meaning("monolingual", strict=True)
                    alt_lemmas.append((alt.lemma, alt.reading, alt_ctx or alt_base, alt_mn))

            # 若点的是助词，直接使用白话助词骨架角色！
            particle = self.grammar_engine.get_particle_info(token.surface)
            if particle is not None:
                p_short = contextual_gloss if token.surface == "とか" and contextual_gloss else f"【助词·{particle.role}】{particle.meaning}"
                bi_senses = [p_short] + [s for s in bi_senses if s != p_short]
                default_bi = p_short
                alt_lemmas = []

        if (not is_en) and record.tokenized.language == "en":
            # 在英文视频联想图谱中点击日语节点原地收录至「Galgame日语」：绝不错切英文原句字符！
            if record.japanese_parallel:
                ja_sent = record.japanese_parallel
                idx_ja = ja_sent.find(token.surface) if token.surface else -1
                if idx_ja >= 0:
                    highlighted_sentence = highlight_target_in_sentence(ja_sent, idx_ja, idx_ja + len(token.surface))
                else:
                    highlighted_sentence = ja_sent
            else:
                highlighted_sentence = record.raw_text
        else:
            highlighted_sentence = highlight_target_in_sentence(record.raw_text, token.start, token.end)
        analysis = record.grammar_analysis or self.grammar_engine.analyze(record.tokenized)
        source_name = record.media_title or self.config.current_game_name or record.source

        shift_held = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        should_open_forge = (
            force_forge
            if force_forge is not None
            else (self.config.quick_forge_before_mine or shift_held)
        )

        need_assoc = (not is_en) and particle is None and bool(lemma)
        known_snap = set(self.store.known_words)
        pack_id_snap = self._resolve_voice_pack_id(record) or ""
        want_audio = self.config.mpv_audio_on_mine if record.source == "mpv" else self.config.capture_audio_on_mine
        want_shot = self.config.capture_screenshot_on_mine

        if should_open_forge:
            audio_clip = self._extract_audio_for_record(record)
            shot_clip = record.screenshot_clip
            if shot_clip is None and want_shot and record.video_path and record.sub_start is not None:
                shot_clip = self._extract_screenshot_for_record(record)
            include_audio_default = want_audio and (record.source == "mpv" or audio_clip is not None)

            assoc_html = ""
            assoc_preview = ""
            if is_en and bridge is not None:
                assoc_html = bridge.to_anki_related_html()
                assoc_preview = bridge.compact_popup_ja_line(max_items=4)
            elif need_assoc:
                assoc_tree = self.word_associations.build_tree(
                    lemma=lemma,
                    reading=reading,
                    known_words=known_snap,
                    current_sentence=record.raw_text,
                    active_pack_id=pack_id_snap,
                )
                if not assoc_tree.is_empty():
                    assoc_html = assoc_tree.to_anki_html()
                    assoc_preview = assoc_tree.to_compact_preview_text()

            dlg = CardForgeDialog(
                stage_mode=self.config.stage_mode,
                sentence_highlighted=highlighted_sentence,
                raw_sentence=record.raw_text,
                target_word=lemma,
                target_reading=reading,
                pitch_accent=pitch,
                bi_senses=bi_senses,
                mono_senses=mono_senses,
                default_bi=default_bi,
                default_mono=default_mono,
                sentence_translation=record.sentence_translation,
                audio_clip=audio_clip,
                screenshot_clip=shot_clip,
                include_audio_default=include_audio_default,
                include_screenshot_default=want_shot or (shot_clip is not None),
                thread_pool=self.thread_pool,
                capture_shot_fn=lambda r=record: self._extract_screenshot_for_record(r),
                alt_lemmas=alt_lemmas,
                audio_source=record.audio_source,
                pack_translation=record.pack_translation,
                related_words_html=assoc_html,
                related_words_preview=assoc_preview,
                theme_name=self.config.ui_theme,
                parent=self if self.isVisible() else None,
            )
            try:
                if not dlg.exec() or dlg.result_data is None:
                    return
                forged: ForgedCardData = dlg.result_data
            finally:
                dlg.deleteLater()
            if forged.sentence_translation:
                record.sentence_translation = forged.sentence_translation
            if forged.audio_clip:
                record.audio_clip = forged.audio_clip
            if forged.screenshot_clip:
                record.screenshot_clip = forged.screenshot_clip
        else:
            # 默认直写路径：将音讯截取与关联记忆树建构全部移入背景线程，绝不阻塞 UI！
            forged = ForgedCardData(
                stage_mode=self.config.stage_mode,
                sentence=highlighted_sentence,
                target_word=lemma,
                target_reading=reading,
                pitch_accent=pitch,
                definition_bilingual=default_bi,
                definition_monolingual=default_mono,
                sentence_translation=record.sentence_translation or record.pack_translation,
                include_audio=want_audio,
                audio_clip=record.audio_clip if want_audio else None,
                include_screenshot=want_shot,
                screenshot_clip=record.screenshot_clip if want_shot else None,
                related_words_html=bridge.to_anki_related_html() if (is_en and bridge is not None) else "",
            )

        target_final = forged.target_word or lemma
        if is_en:
            known_low = {w.lower() for w in self.store.known_words if w}
            was_known_before = target_final.lower() in known_low
        else:
            was_known_before = target_final in self.store.known_words
        particle_for_guide = None if is_en else (particle if target_final == lemma else None)

        def _do_mine() -> dict:
            def_bi_local = (forged.definition_bilingual or "").strip()
            def_mono_local = (forged.definition_monolingual or "").strip()
            related_html_local = forged.related_words_html
            guide_token = token

            if is_en:
                bridge_local = bridge
                if (
                    not context_gloss_is_chinese(def_bi_local)
                    or bridge_local is None
                    or not bridge_local.ja_links
                ):
                    self.dictionary.enrich_english_online(target_final, known_words=known_snap)
                    refreshed_en = self.dictionary.lookup_english(target_final, known_words=known_snap)
                    if refreshed_en is not None and refreshed_en.english_bridge is not None:
                        bridge_local = refreshed_en.english_bridge
                        guide_token = replace(token, lemma=target_final, lookup=refreshed_en)
                        if not context_gloss_is_chinese(def_bi_local) and bridge_local.zh_gloss:
                            def_bi_local = bridge_local.zh_gloss
                        if not def_mono_local:
                            def_mono_local = bridge_local.to_anki_monolingual()
                        if not related_html_local:
                            related_html_local = bridge_local.to_anki_related_html()
                if bridge_local is not None:
                    if not def_mono_local:
                        def_mono_local = bridge_local.to_anki_monolingual()
                    if not related_html_local:
                        related_html_local = bridge_local.to_anki_related_html()
            else:
                # 1) 后台线程补全简体中文释义：彻底杜绝收录卡「只有英文没有中文」
                if not context_gloss_is_chinese(def_bi_local):
                    cached_zh = self.dictionary.get_cached_zh_gloss(target_final)
                    if not cached_zh:
                        cached_zh = translate_gloss_to_zh_cn(target_final, def_bi_local)
                        if cached_zh:
                            self.dictionary.save_cached_zh_gloss(
                                target_final,
                                cached_zh,
                                reading=forged.target_reading,
                                source_text=def_bi_local,
                            )
                    if cached_zh:
                        def_bi_local = (
                            format_contextual_meaning(token.surface, target_final, cached_zh, match.reasons)
                            if (match and match.reasons and token.surface != target_final)
                            else cached_zh
                        )

            # 2) 将语法拆解与词形用法 HTML 移入后台线程构建，主线程点击收录耗时 < 1ms
            grammar_html_local = analysis.to_compact_html(
                accent_color="#d9468f", muted_color="#7a7a8c", focus_word=target_final
            )
            if not is_en and target_final != token.lemma:
                selected_match = next(
                    (m for m in ([match] + match.alt_matches if match else []) if m.lemma == target_final),
                    None,
                )
                if selected_match is None:
                    selected_match = self.dictionary.lookup_exact_or_deinflect(target_final, lemma_hint=target_final)
                    if selected_match and selected_match.lemma != target_final:
                        selected_match = None
                guide_token = replace(token, lemma=target_final, lookup=selected_match, verb_type="", part_of_speech="")
            usage_html_local = word_usage_html(
                guide_token,
                def_bi_local,
                particle_for_guide,
                sentence=record.raw_text,
                tokens=record.tokenized.tokens,
            )

            self.anki.ensure_deck(target_deck)
            self.anki.ensure_note_type(self.config.note_type)

            audio_clip_local = forged.audio_clip
            if forged.include_audio and audio_clip_local is None:
                audio_clip_local = self._extract_audio_for_record(record)
            if record.source == "mpv" and forged.include_audio and not audio_clip_local:
                reason = ("缺少字幕起讫时间" if None in (record.sub_start, record.sub_end)
                          else "FFmpeg 无法读取视频档或所选音轨")
                raise ValueError(f"这句没有写入 Anki：{reason}。可重播这句后再收录，"
                                 "或按住 Shift 收录并取消「附带原声」。")
            audio_bytes, audio_name = (audio_clip_local if audio_clip_local else (None, ""))

            screenshot_bytes, screenshot_name = (
                forged.screenshot_clip if forged.screenshot_clip else (None, "")
            )
            if forged.include_screenshot and screenshot_bytes is None:
                shot = self._extract_screenshot_for_record(record)
                if shot:
                    screenshot_bytes, screenshot_name = shot

            if not is_en and not should_open_forge and need_assoc and not related_html_local:
                try:
                    tree = self.word_associations.build_tree(
                        lemma=target_final,
                        reading=forged.target_reading,
                        known_words=known_snap,
                        current_sentence=record.raw_text,
                        active_pack_id=pack_id_snap,
                    )
                    if not tree.is_empty():
                        related_html_local = tree.to_anki_html()
                except Exception:
                    related_html_local = ""

            sent_trans_local = (forged.sentence_translation or "").strip()
            if is_en and record.japanese_parallel:
                ja_line = f"🇯🇵 {record.japanese_parallel}"
                if ja_line not in sent_trans_local:
                    sent_trans_local = f"{sent_trans_local}\n{ja_line}".strip() if sent_trans_local else ja_line
            elif (not is_en) and record.tokenized.language == "en":
                en_line = f"🇬🇧 {record.raw_text}"
                if en_line not in sent_trans_local:
                    sent_trans_local = f"{sent_trans_local}\n{en_line}".strip() if sent_trans_local else en_line

            sent_furi_local = ""
            if not is_en:
                if record.tokenized.language == "en":
                    sent_furi_local = (
                        self.tokenizer.tokenize(record.japanese_parallel, known_snap).furigana_html
                        if record.japanese_parallel
                        else ""
                    )
                else:
                    sent_furi_local = record.tokenized.furigana_html

            payload = AnkiCardPayload(
                target_word=target_final,
                target_reading=forged.target_reading,
                pitch_accent=forged.pitch_accent,
                sentence=forged.sentence,
                sentence_furigana=sent_furi_local,
                sentence_translation=sent_trans_local,
                definition_bilingual=def_bi_local,
                definition_monolingual=def_mono_local,
                source_game=source_name,
                stage_mode=forged.stage_mode,
                ai_grammar_notes=grammar_html_local,
                related_words_html=related_html_local,
                word_usage_html=usage_html_local,
                audio_bytes=audio_bytes,
                audio_filename=audio_name,
                screenshot_bytes=screenshot_bytes,
                screenshot_filename=screenshot_name,
                tags=["lang-en", "en-ja-bridge"] if is_en else [],
            )
            note_id = self.anki.add_card(
                target_deck,
                self.config.note_type,
                payload,
                allow_duplicate=True,
            )
            return {
                "note_id": note_id,
                "record": record,
                "lemma": target_final,
                "deck": target_deck,
                "was_known_before": was_known_before,
                "has_audio": bool(audio_bytes),
                "has_shot": bool(screenshot_bytes),
            }

        self.statusBar().showMessage(f"正在写入记忆卡「{target_final}」至 Anki（{target_deck}）...")
        worker = FunctionWorker(_do_mine)
        worker.signals.finished.connect(self._on_mine_success)
        worker.signals.failed.connect(self._on_mine_failed)
        self._start_worker(worker)

    def _update_known_word_inplace(self, lemma: str, *, is_known: bool) -> None:
        """O(1) 原地刷新已收录/撤销词样式，彻底避免全句重分词与强制关闭覆盖层悬停浮窗导致的卡顿。"""
        self.word_associations.invalidate_cache()
        if lemma and lemma.isascii():
            if is_known:
                self.store.known_words.add(lemma.lower())
            else:
                self.store.known_words.discard(lemma.lower())
        if self._current_record is not None:
            lemma_low = lemma.lower()
            for tok in self._current_record.tokenized.tokens:
                matched = (
                    (tok.lemma.lower() == lemma_low or tok.surface.lower() == lemma_low)
                    if tok.language == "en"
                    else (tok.lemma == lemma or tok.surface == lemma)
                )
                if matched:
                    tok.is_known = is_known
            if self.overlay.isVisible():
                self.overlay.update_known_word(lemma, is_known=is_known)
            if self._should_defer_main_panel_render():
                self._main_panel_dirty = True
            else:
                self.sentence_widget.update_known_word(lemma, is_known=is_known)

    def _on_mine_success(self, res: dict) -> None:
        if self._closing:
            return
        rec: SentenceRecord = res["record"]
        lemma: str = res["lemma"]
        note_id: int = int(res.get("note_id") or 0)
        if note_id > 0:
            self._last_mined_meta[note_id] = (bool(res.get("was_known_before", False)), rec.record_id)
            if len(self._last_mined_meta) > 30:
                oldest = next(iter(self._last_mined_meta))
                self._last_mined_meta.pop(oldest, None)

        self.store.mark_mined(rec, lemma)
        self._update_budget_pill()
        if self.history_drawer.isVisible():
            self._refresh_history_list(select_record_id=rec.record_id)
        else:
            self._history_dirty = True
        self._update_known_word_inplace(lemma, is_known=True)

        deck_used = str(res.get("deck") or self.config.deck_name)
        deck_note = f" → {deck_used}" if deck_used != self.config.deck_name else ""
        msg = f"✓ 已收「{lemma}」{deck_note} · {self.store.today_mined_count}/{self.config.daily_card_limit}"
        self.statusBar().showMessage(msg, 4000)
        if self.overlay.isVisible():
            # 覆盖层打开时使用内嵌轻语胶囊：零新 Wayland 窗、零 KWin 重排、绝不打断正在悬停的其他字幕！
            self.overlay.show_mine_whisper(lemma, note_id=note_id, duration_ms=2400)
        else:
            self.undo_toast.show_mined(msg, note_id=note_id, lemma=lemma, duration_ms=3000)

    def _undo_mined_note(self, note_id: int, lemma: str) -> None:
        """一键撤销刚刚直写入 Anki 的卡片并还原今日计数与熟词状态。"""
        def _do_undo() -> dict:
            self.anki.delete_notes([note_id])
            return {"note_id": note_id, "lemma": lemma}

        worker = FunctionWorker(_do_undo)
        worker.signals.finished.connect(self._on_undo_success)
        worker.signals.failed.connect(self._on_undo_failed)
        self._start_worker(worker)

    def _on_undo_success(self, res: dict) -> None:
        if self._closing:
            return
        note_id = int(res["note_id"])
        lemma = str(res["lemma"])
        was_known, rec_id = self._last_mined_meta.pop(note_id, (False, -1))
        rec = self.store.get_by_id(rec_id)
        if rec is not None:
            self.store.unmark_mined(rec, lemma)
            if was_known:
                self.store.known_words.add(lemma)
        else:
            if not was_known:
                self.store.known_words.discard(lemma)
            self.store.today_mined_count = max(0, self.store.today_mined_count - 1)
        self._update_budget_pill()
        if self.history_drawer.isVisible():
            self._refresh_history_list(
                select_record_id=self._current_record.record_id if self._current_record else None
            )
        else:
            self._history_dirty = True
        self._update_known_word_inplace(lemma, is_known=was_known)
        msg = f"已撤销「{lemma}」"
        self.statusBar().showMessage(msg, 3200)
        if self.overlay.isVisible():
            self.overlay.show_mine_whisper(lemma, note_id=0, duration_ms=1800, text=f"↩ {msg}")
        else:
            self.undo_toast.show_info(msg, duration_ms=2200)

    def _on_undo_failed(self, err: str) -> None:
        msg = f"⚠ 撤销失败：{err}"
        self.statusBar().showMessage(msg, 5000)
        self.undo_toast.show_info(msg, duration_ms=4000)

    def _mine_grammar_card(
        self, pattern: dict[str, Any], example_sentence: str, translation: str = "",
    ) -> None:
        """从「🗺️ 系统化学习蓝图」一键把 N5→N1 核心语法与真实例句收录至 Anki。"""
        tokenized = self.tokenizer.tokenize(example_sentence, self.store.known_words)
        analysis = self.grammar_engine.analyze(tokenized)
        grammar_html = analysis.to_compact_html(accent_color="#d9468f", muted_color="#7a7a8c")
        title = f"[{pattern['level']}] {pattern['name']}"
        bi_def = (
            f"【{pattern['category']}】{pattern['meaning']}\n"
            f"接续公式：{pattern['formula']}\n"
            f"标准例句：{pattern['example']}"
        )

        def _do_mine() -> dict:
            self.anki.ensure_deck(self.config.deck_name)
            self.anki.ensure_note_type(self.config.note_type)
            payload = AnkiCardPayload(
                target_word=title,
                target_reading="",
                pitch_accent="",
                sentence=example_sentence,
                sentence_furigana=tokenized.furigana_html,
                sentence_translation=translation,
                definition_bilingual=bi_def,
                definition_monolingual="",
                source_game=f"学习蓝图 · {pattern['level']}",
                stage_mode=self.config.stage_mode,
                ai_grammar_notes=grammar_html,
            )
            note_id = self.anki.add_card(
                self.config.deck_name,
                self.config.note_type,
                payload,
                allow_duplicate=True,
            )
            return {"note_id": note_id, "title": title}

        self.statusBar().showMessage(f"✨ 正在收录语法卡「{title}」至 Anki...")
        worker = FunctionWorker(_do_mine)
        worker.signals.finished.connect(self._on_grammar_mine_success)
        worker.signals.failed.connect(self._on_mine_failed)
        self._start_worker(worker)

    def _on_grammar_mine_success(self, res: dict) -> None:
        self.store.today_mined_count += 1
        self._update_budget_pill()
        self.statusBar().showMessage(f"✓ 已将语法卡「{res['title']}」收录至 Anki！", 5000)

    def _on_mine_failed(self, err: str) -> None:
        self.statusBar().showMessage(f"收录失败：{err}", 6000)
        if not self.isVisible():
            self.undo_toast.show_info(f"⚠ 收录失败：{err}", duration_ms=5000)
            return
        QMessageBox.warning(
            self,
            "收录 Anki 失败",
            f"{err}\n\n可点击右上角「↻ 启动 Anki」或从「☰ 工具 → 一键初始化精灵」检查连线。",
        )

    def _submit_manual_input(self) -> None:
        txt = self.manual_input.text().strip()
        if not txt:
            return
        self.ingestion.submit_manual_text(txt, source="manual")
        self.manual_input.clear()

    # === 游戏启动、Hook 挂载与线程切换 ===
    def _on_hook_console_log(self, msg: str) -> None:
        self._hook_console_log.append(msg)
        if len(self._hook_console_log) > 200:
            self._hook_console_log = self._hook_console_log[-200:]

    def _on_hook_state_changed(self, attached: bool, label: str) -> None:
        was_attached = self._active_hook_connected
        self._active_hook_connected = bool(attached)
        if attached:
            self._source_close_hide_timer.stop()
            self.game_badge.setText(label)
            self.game_badge.setObjectName("PillOk")
        else:
            self.game_badge.setText(self.config.current_game_name or "🌸 等待游戏 / mpv 字幕")
            self.game_badge.setObjectName("PillInfo")
            self.thread_combo.hide()
            if was_attached:
                self._schedule_auto_hide_overlay_for_source("hook")
        self.game_badge.style().unpolish(self.game_badge)
        self.game_badge.style().polish(self.game_badge)
        self._sync_overlay_target_window()
        self.statusBar().showMessage(label, 5000)

    def _on_hook_threads_updated(self, threads: list[HookThreadInfo], selected_key: str) -> None:
        self.thread_combo.blockSignals(True)
        self.thread_combo.clear()
        auto_suffix = f" ({threads[0].hook_name})" if threads else ""
        self.thread_combo.addItem(f"🧵 自动{auto_suffix}", "auto")
        target_idx = 0
        for idx, info in enumerate(threads[:15], start=1):
            self.thread_combo.addItem(info.display_label(), info.thread_key)
            if info.thread_key == selected_key:
                target_idx = idx
        self.thread_combo.setCurrentIndex(target_idx)
        self.thread_combo.blockSignals(False)
        self.thread_combo.setVisible(len(threads) >= 2)

    def _on_hook_thread_changed(self, idx: int) -> None:
        if idx < 0:
            return
        key = str(self.thread_combo.itemData(idx) or "auto")
        self.hook_manager.set_selected_thread(key)

    def open_hook_manager(self) -> None:
        dlg = HookManagerDialog(
            config=self.config,
            hook_manager=self.hook_manager,
            thread_pool=self.thread_pool,
            console_history=self._hook_console_log,
            parent=self,
        )
        dlg.target_attached.connect(self._on_hook_target_attached)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def _on_hook_target_attached(self, target: HookTargetProcess) -> None:
        self.config.current_game_name = target.name
        matched = self.voice_packs.resolve_pack_for_game(
            game_name=target.name,
            exe_path=target.exe_path,
        )
        if matched is not None:
            self.config.active_voice_pack_id = matched.pack_id
            self.statusBar().showMessage(
                f"已自动配对纯净人声包《{matched.game_name}》（{matched.voiced_line_count} 句 · 0% BGM）",
                6000,
            )
        self._sync_overlay_target_window()
        self.config.save()

    def _detect_and_attach_running_game(self) -> None:
        self.statusBar().showMessage("正在扫描执行中的 Wine 游戏进程并准备自动 Hook...")

        def _scan() -> list[HookTargetProcess]:
            ensure_textractor_installed()
            return discover_wine_game_targets(self.config.wine_command)

        worker = FunctionWorker(_scan)
        worker.signals.finished.connect(self._on_detect_and_attach_done)
        worker.signals.failed.connect(
            lambda err: self.statusBar().showMessage(f"检测挂载失败：{err}", 5000)
        )
        self._start_worker(worker)

    def _on_detect_and_attach_done(self, targets: list[HookTargetProcess]) -> None:
        if not targets:
            self.statusBar().showMessage(
                "未检测到执行中游戏，可从「来源」启动生肉或连接 mpv 视频。",
                5500,
            )
            return
        if len(targets) == 1:
            tgt = targets[0]
            try:
                self.hook_manager.attach_target(tgt)
                self._on_hook_target_attached(tgt)
            except Exception as exc:
                QMessageBox.warning(self, "挂载失败", str(exc))
            return
        self.open_hook_manager()

    def _launch_game_dialog(self) -> None:
        start_dir = str(Path.home())
        if self.config.recent_games:
            last_path = Path(self.config.recent_games[0].get("path", ""))
            if last_path.parent.exists():
                start_dir = str(last_path.parent)

        exe, _ = QFileDialog.getOpenFileName(
            self,
            "选择日文生肉 Galgame 执行档 (.exe)",
            start_dir,
            "Windows Executable (*.exe);;All Files (*)",
        )
        if not exe:
            return
        exe_path = Path(exe)
        game_name = exe_path.parent.name or exe_path.stem
        self._launch_specific_game(exe_path, game_name)

    def _launch_specific_game(self, exe_path: Path, game_name: str) -> None:
        try:
            pid = self.adapter.launch_game_jp_locale(
                exe_path,
                launcher_cmd=self.config.wine_command,
                locale=self.config.wine_locale,
            )
            self.config.add_recent_game(game_name, str(exe_path))
            matched = self.voice_packs.resolve_pack_for_game(
                game_name=game_name,
                exe_path=str(exe_path),
            )
            if matched is not None:
                self.config.active_voice_pack_id = matched.pack_id
            self.config.save()
            self._rebuild_game_menu()
            self.game_badge.setText(f"🎮 {game_name}")
            vp_hint = f" · ✨纯人声包《{matched.game_name}》已配对" if matched else ""
            self.statusBar().showMessage(
                f"🎮 已启动「{game_name}」(PID {pid}){vp_hint}，正在背景自动注入 Hook...",
                9000,
            )
            self._auto_attach_launched_game(exe_path, game_name)
        except Exception as exc:
            QMessageBox.warning(self, "启动失败", str(exc))

    def _auto_attach_launched_game(self, exe_path: Path, game_name: str) -> None:
        target_exe_name = exe_path.name
        arch = detect_pe_arch(exe_path)
        wine_cmd = self.config.wine_command

        def _wait() -> HookTargetProcess | None:
            ensure_textractor_installed()
            for _ in range(20):
                time.sleep(1.2)
                for exe_name, win_pid in list_wine_tasklist(wine_command=wine_cmd):
                    if exe_name.lower() == target_exe_name.lower():
                        return HookTargetProcess(
                            name=game_name,
                            exe_name=exe_name,
                            win_pid=win_pid,
                            arch=arch,
                            exe_path=str(exe_path),
                            wine_command=wine_cmd,
                        )
            return None

        worker = FunctionWorker(_wait)
        worker.signals.finished.connect(self._on_auto_attach_ready)
        worker.signals.failed.connect(
            lambda err: self.statusBar().showMessage(f"⚠ 自动 Hook 失败：{err}", 6000)
        )
        self._start_worker(worker)

    def _on_auto_attach_ready(self, target: HookTargetProcess | None) -> None:
        if target is None:
            self.statusBar().showMessage(
                "⚠ 等待游戏逾时；进入画面后请点「🎮 游戏/视频 → 检测并一键挂载」。",
                7000,
            )
            return
        try:
            self.hook_manager.attach_target(target)
            self._on_hook_target_attached(target)
        except Exception as exc:
            self.statusBar().showMessage(f"⚠ 自动挂载失败：{exc}", 7000)

    # === 覆盖层、学习蓝图、mpv 视频桥接与工具窗口 ===
    def _toggle_overlay(self, checked: bool) -> None:
        if checked:
            self._apply_stage_ui()
            if self._current_record is not None:
                self.overlay.show_record(self._current_record)
            self.overlay.show()
            self.overlay.raise_()
        else:
            self.overlay.hide()

    def _on_overlay_visibility_changed(self, visible: bool) -> None:
        if hasattr(self, "overlay_btn"):
            self.overlay_btn.blockSignals(True)
            self.overlay_btn.setChecked(visible)
            self.overlay_btn.blockSignals(False)
        if hasattr(self, "_tray_overlay_act"):
            self._tray_overlay_act.blockSignals(True)
            self._tray_overlay_act.setChecked(visible)
            self._tray_overlay_act.blockSignals(False)
        self._sync_mpv_native_subtitle_visibility()

    def _toggle_listening(self, paused: bool) -> None:
        self.ingestion.paused = paused
        self.statusBar().showMessage("已暂停监听（无阻沉浸）" if paused else "已恢复自动监听台词与字幕", 3500)

    def _open_verb_lesson(self, lesson: VerbLesson) -> None:
        self.overlay.popup.hide()
        self.open_learning_blueprint(lesson=lesson)

    def _open_grammar_blueprint(self, pattern_id: str = "") -> None:
        if pattern_id:
            self.open_learning_blueprint(pattern_id=pattern_id)
        else:
            self.open_learning_blueprint(open_tab="grammar")

    def _open_current_map(self) -> None:
        link = self.lookup_panel.study_link
        record = self._current_record
        if (
            getattr(self, "_workspace_mode", "live") == "live"
            and self._selected_token
            and record
            and link.focus is not None
            and link.sentence == record.raw_text
        ):
            self._open_study_focus(link.focus, link.sentence, link.lemma)
        else:
            self.open_learning_blueprint()

    def _open_study_focus(self, focus, sentence: str, lemma: str) -> None:
        self.overlay.popup.hide()
        self.open_learning_blueprint(study=(focus, sentence, lemma))

    def _open_study_workbench(self, focus, sentence: str, lemma: str, token, tokens) -> None:
        self.overlay.popup.hide()
        if focus is None:
            self.show_console_window()
            self._set_workspace_mode("live")
            if token is not None:
                self._show_token_in_panel(token)
            return
        self.open_learning_blueprint(study=(focus, sentence, lemma, token, tokens))

    def _enqueue_study_sentence(self, sentence: str, surface: str, lemma: str) -> None:
        if not sentence:
            return
        self.progress_store.enqueue_study_sentence(sentence, surface, lemma)
        if hasattr(self, "amber_home"):
            self.amber_home.refresh_state()
        if self._blueprint_dialog is not None:
            self._blueprint_dialog.study_map.refresh_queue()
        label = surface or lemma or sentence[:12]
        self.statusBar().showMessage(f"已加入待拆解难句队列：{label}", 4000)
        if self.overlay.isVisible():
            self.overlay.show_toast(f"已加入待拆解队列：{label}", 2400)

    def _ensure_blueprint_dialog(self) -> LearningBlueprintDialog:
        if self._blueprint_dialog is None:
            dlg = LearningBlueprintDialog(
                grammar=self.grammar_engine,
                progress_store=self.progress_store,
                known_words_count=len(self.store.known_words),
                stage_mode=self.config.stage_mode,
                theme_name=self.config.ui_theme,
                parent=None,
            )
            dlg.mine_grammar_requested.connect(self._mine_grammar_card)
            dlg.audio_preview_requested.connect(self._preview_audio_for_sentence)
            dlg.mine_sentence_requested.connect(self._mine_from_workbench)
            dlg.queue_sentence_selected.connect(self._open_queued_sentence_in_workbench)
            dlg.concept_progress_changed.connect(self._on_concept_progress_synced)
            dlg.destroyed.connect(lambda: setattr(self, "_blueprint_dialog", None))
            self._blueprint_dialog = dlg
        else:
            self._blueprint_dialog.theme_name = self.config.ui_theme
            self._blueprint_dialog.refresh_progress(
                known_words_count=len(self.store.known_words),
                stage_mode=self.config.stage_mode,
            )
        return self._blueprint_dialog

    def _preview_audio_for_sentence(self, sentence: str) -> None:
        if not sentence:
            return
        if self._current_record is not None and self._current_record.raw_text == sentence:
            self._preview_current_audio()
            return
        rec = next((r for r in self.store.all_records() if r.raw_text == sentence), None)
        if rec is not None:
            self.statusBar().showMessage("正在截取例句原声语音...")
            worker = FunctionWorker(self._extract_audio_for_record, rec)
            worker.signals.finished.connect(lambda clip, r=rec: self._on_audio_preview_ready(clip, r))
            worker.signals.failed.connect(lambda err: self.preview_failed.emit(f"语音试听失败：{err}"))
            self._start_worker(worker)
            return
        pack_id = self._resolve_voice_pack_id()
        if not pack_id:
            self.statusBar().showMessage("目前历史纪录中找不到此句原声。", 3500)
            return

        def _lookup_voice() -> tuple[bytes, str] | None:
            res = self.voice_packs.match_and_extract_voice(
                text=sentence,
                pack_id=pack_id,
                game_name=self.config.current_game_name,
                exe_path=self._current_game_exe_path(),
            )
            return res.audio_clip if res.has_voice else None

        worker = FunctionWorker(_lookup_voice)
        worker.signals.finished.connect(
            lambda clip: play_mp3_bytes_async(clip[0], self.preview_failed.emit)
            if clip
            else self.statusBar().showMessage("人声包中找不到此句配音。", 3500)
        )
        worker.signals.failed.connect(lambda err: self.preview_failed.emit(f"语音试听失败：{err}"))
        self._start_worker(worker)

    def _mine_from_workbench(self, sentence: str, lemma: str) -> None:
        if not sentence:
            return
        rec = next((r for r in self.store.all_records() if r.raw_text == sentence), None)
        if rec is None:
            tokenized = self.tokenizer.tokenize(sentence, self.store.known_words)
            analysis = self.grammar_engine.analyze(tokenized)
            rec = SentenceRecord(
                record_id=-1,
                raw_text=sentence,
                tokenized=tokenized,
                timestamp=time.time(),
                source="workbench",
                media_title=self.config.current_game_name or "逻辑拆解工作台",
                grammar_analysis=analysis,
            )
        tok = None
        if lemma:
            tok = next(
                (t for t in rec.tokenized.tokens if t.lemma == lemma or t.surface == lemma),
                None,
            )
        if tok is None:
            tok = next((t for t in rec.tokenized.tokens if t.is_content_word), None)
        if tok is None and rec.tokenized.tokens:
            tok = rec.tokenized.tokens[0]
        if tok is not None:
            self._mine_record_token(rec, tok)

    def _open_queued_sentence_in_workbench(self, sentence: str, focus_surface: str) -> None:
        if not sentence:
            return
        tokenized = self.tokenizer.tokenize(sentence, self.store.known_words)
        analysis = self.grammar_engine.analyze(tokenized)
        tok = None
        if focus_surface:
            tok = next(
                (t for t in tokenized.tokens if t.surface == focus_surface or t.lemma == focus_surface),
                None,
            )
        if tok is None:
            tok = next((t for t in tokenized.tokens if t.is_content_word and not t.is_known), None)
        if tok is None:
            tok = next((t for t in tokenized.tokens if t.is_content_word), None)
        if tok is None and tokenized.tokens:
            tok = tokenized.tokens[0]
        if tok is None:
            return
        phrase_tok = None
        pm = find_phrase_for_token(sentence, tokenized.tokens, tok, self.dictionary)
        if pm is not None:
            phrase_tok = build_phrase_token(pm)
        active_tok = phrase_tok if phrase_tok is not None else tok
        particle_info = None if phrase_tok is not None else self.grammar_engine.get_particle_info(tok.surface)
        focus = focus_for(
            active_tok,
            tokens=tokenized.tokens,
            phrase=(phrase_tok is not None),
            particle=particle_info,
            sentence=sentence,
        )
        dlg = self._ensure_blueprint_dialog()
        dlg.tabs.setCurrentWidget(dlg.study_map)
        dlg.study_map.show_focus(
            focus,
            sentence,
            active_tok.lemma,
            token=active_tok,
            tokens=tokenized.tokens,
            analysis=analysis,
        )

    def open_learning_blueprint(
        self,
        pattern_id: str = "",
        lesson: VerbLesson | None = None,
        study=None,
        *,
        open_tab: str = "",
        concept_key: str = "",
    ) -> None:
        dlg = self._ensure_blueprint_dialog()
        if concept_key:
            dlg.tabs.setCurrentWidget(dlg.study_map)
            dlg.study_map.open_guided_concept(concept_key)
        elif study:
            focus, sent, lemma = study[:3]
            tok = study[3] if len(study) > 3 else None
            toks = study[4] if len(study) > 4 else ()
            analysis = study[5] if len(study) > 5 else None
            if self._current_record is not None and self._current_record.raw_text == sent:
                if analysis is None:
                    analysis = self._current_record.grammar_analysis
                if not toks:
                    toks = self._current_record.tokenized.tokens
                if tok is None:
                    tok = self._selected_token
            dlg.tabs.setCurrentWidget(dlg.study_map)
            dlg.study_map.show_focus(focus, sent, lemma, token=tok, tokens=toks, analysis=analysis)
        elif lesson is not None:
            sent = self._current_record.raw_text if self._current_record else lesson.surface
            tok = (
                self._selected_token
                if (self._selected_token is not None and self._selected_token.lemma == lesson.lemma)
                else Token(lesson.surface, lesson.lemma, "", 0, len(lesson.surface), verb_type=lesson.group)
            )
            toks = self._current_record.tokenized.tokens if self._current_record else (tok,)
            analysis = self._current_record.grammar_analysis if self._current_record else None
            focus = focus_for(tok, tokens=toks, sentence=sent)
            dlg.tabs.setCurrentWidget(dlg.study_map)
            dlg.study_map.show_focus(focus, sent, lesson.lemma, token=tok, tokens=toks, analysis=analysis)
        elif isinstance(pattern_id, str) and pattern_id:
            dlg.select_pattern(pattern_id)
        elif open_tab == "grammar":
            dlg.tabs.setCurrentWidget(dlg.grammar_tab)
        elif open_tab == "official":
            dlg.tabs.setCurrentWidget(dlg.official)
        elif open_tab == "reference":
            dlg.tabs.setCurrentWidget(dlg.reference)
            dlg.reference.search.setFocus()
        else:
            dlg.tabs.setCurrentWidget(dlg.study_map)
            dlg.study_map.focus_next_recommended()
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    # === 外置 Okular 阅读伴读（纯剪贴板文字＋DBus 自动标记书名页码） ===
    def _sync_okular_watch_state(self) -> None:
        if self.config.clipboard_watch or self.config.okular_companion_enabled:
            self.ingestion.start_clipboard_watch()
        else:
            self.ingestion.stop_clipboard_watch()

        if hasattr(self, "act_okular_mode"):
            self.act_okular_mode.blockSignals(True)
            self.act_okular_mode.setChecked(self.config.okular_companion_enabled)
            self.act_okular_mode.blockSignals(False)
        self._rebuild_tray_menu()

    def _toggle_okular_companion(self, checked: bool) -> None:
        enabled = bool(checked)
        self.config.okular_companion_enabled = enabled
        if enabled:
            self.config.clipboard_watch = True
        self.config.save()
        self._sync_okular_watch_state()

        if enabled:
            ctx = query_okular_context(timeout=0.4)
            if ctx is not None and ctx.label:
                short = ctx.label[:24] + ("…" if len(ctx.label) > 24 else "")
                self.game_badge.setText(short)
                self.game_badge.setObjectName("PillOk")
                self.game_badge.style().unpolish(self.game_badge)
                self.game_badge.style().polish(self.game_badge)
                msg = f"已打开 Okular 伴读（《{ctx.title}》）：选取日文按 Ctrl+C 即可查词与制卡"
            else:
                msg = "已打开 Okular 伴读：在 Okular 选取日文按 Ctrl+C 即可自动查词与制卡"
            self.statusBar().showMessage(msg, 6000)
            if self.overlay.isVisible():
                self.overlay.show_toast("已打开 Okular 伴读（剪贴板）")
        else:
            self.statusBar().showMessage("已关闭 Okular 伴读", 4000)

    def open_media_bridge(self) -> None:
        dlg = MediaBridgeDialog(
            config=self.config,
            mpv_bridge=self.mpv_bridge,
            parent=self,
        )
        dlg.mpv_launched.connect(lambda: self._toggle_overlay(True) if not self.overlay.isVisible() else None)
        dlg.immersion_settings_changed.connect(self._sync_mpv_immersion_buttons)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def _sync_mpv_immersion_buttons(self) -> None:
        self.mpv_speed_btn.blockSignals(True)
        self.mpv_speed_btn.setChecked(self.config.mpv_auto_speedup)
        self.mpv_speed_btn.blockSignals(False)
        self._sync_mpv_native_subtitle_visibility()

    def open_voice_pack_manager(self, initial_tab: int = 0) -> None:
        dlg = VoicePackDialog(
            config=self.config,
            voice_packs=self.voice_packs,
            thread_pool=self.thread_pool,
            initial_tab=initial_tab,
            parent=self,
        )
        dlg.packs_changed.connect(self._on_voice_packs_changed)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def open_sentence_bank(self) -> None:
        dlg = SentenceBankDialog(
            config=self.config,
            voice_packs=self.voice_packs,
            scanner=self.sentence_bank_scanner,
            known_words=self.store.known_words,
            thread_pool=self.thread_pool,
            parent=self,
        )
        dlg.mine_item_requested.connect(self._mine_sentence_bank_item)
        dlg.mark_known_requested.connect(self._mark_bank_word_known)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def _mark_bank_word_known(self, lemma: str) -> None:
        if lemma:
            self.store.known_words.add(lemma)
            if self._current_record is not None:
                self._retokenize_current()
            self.statusBar().showMessage(f"✓ 已将「{lemma}」标记为已知词", 3000)

    def _mine_sentence_bank_item(self, item: SentenceBankItem) -> None:
        analysis = self.grammar_engine.analyze(item.tokenized)
        rec = SentenceRecord(
            record_id=-1,
            raw_text=item.clean_text,
            tokenized=item.tokenized,
            timestamp=time.time(),
            source="voice_pack",
            media_title=item.pack_name or self.config.current_game_name,
            grammar_analysis=analysis,
            pack_translation=item.translation,
        )
        if item.voice_ids:
            clip = self.voice_packs.extract_single_line_mp3(item.pack_id, item.voice_ids)
            if clip is not None:
                rec.audio_clip = clip
                rec.audio_source = "voice_pack"
            else:
                rec.audio_source = "silent"
        else:
            rec.audio_source = "silent"
        self._mine_record_token(rec, item.target_token)

    def _on_voice_packs_changed(self) -> None:
        if self.config.active_voice_pack_id:
            packs = [
                p
                for p in self.voice_packs.list_packs()
                if p.pack_id == self.config.active_voice_pack_id
            ]
            if packs:
                pk = packs[0]
                self.statusBar().showMessage(
                    f"已启用纯净人声索引《{pk.game_name}》（{pk.voiced_line_count} 句有声台词 · 0% BGM）",
                    5500,
                )

    def open_setup_wizard(self) -> None:
        dlg = SetupWizardDialog(
            config=self.config,
            adapter=self.adapter,
            dictionary=self.dictionary,
            anki=self.anki,
            thread_pool=self.thread_pool,
            parent=self,
        )
        dlg.anki_initialized.connect(lambda r: self._background_sync_anki() if r.connected else None)
        dlg.dictionary_updated.connect(self._retokenize_current)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()
        self.config.first_run_completed = True
        self.config.save()

    def open_dictionary_manager(self) -> None:
        dlg = DictionaryManagerDialog(self.dictionary, self.thread_pool, self)
        dlg.dictionary_updated.connect(self._retokenize_current)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def open_anki_unifier(self) -> None:
        dlg = AnkiUnifyDialog(
            anki=self.anki,
            dictionary=self.dictionary,
            grammar=self.grammar_engine,
            thread_pool=self.thread_pool,
            target_deck=self.config.deck_name,
            note_type=self.config.note_type,
            theme_name=self.config.ui_theme,
            parent=self,
        )
        dlg.unify_completed.connect(lambda _res: self._background_sync_anki())
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def open_difficulty_guide(self) -> None:
        dlg = DifficultyGuideDialog(theme_name=self.config.ui_theme, parent=self)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def open_settings(self, initial_tab: int = 0) -> None:
        state = {
            "theme": self.config.ui_theme,
            "anki_url": self.config.anki_url,
            "ws": (self.config.ws_enabled, self.config.ws_host, self.config.ws_port),
            "size": (self.config.overlay_width, self.config.overlay_height),
            "font_size": self.config.overlay_font_size,
            "opacity": self.config.overlay_opacity,
            "backdrop": self.config.overlay_backdrop,
            "align": self.config.overlay_text_align,
            "blind": self.config.overlay_blind_listen,
            "auto_fit": self.config.overlay_mpv_auto_fit,
            "auto_hide": self.config.overlay_auto_hide_on_source_close,
            "follow_target": self.config.overlay_follow_target_window,
            "typo": (
                self.config.overlay_font_family,
                self.config.overlay_font_weight,
                self.config.overlay_text_color,
                self.config.overlay_stroke_enabled,
                self.config.overlay_stroke_width,
                self.config.overlay_shadow_enabled,
            ),
        }

        def _apply_live() -> None:
            if self.config.anki_url != state["anki_url"]:
                self.anki.close()
                self.anki = AnkiConnectClient(self.config.anki_url)
                state["anki_url"] = self.config.anki_url
            self.ingestion.dedup_repeated = self.config.dedup_repeated_chars
            self.hook_manager.dedup_repeated = self.config.dedup_repeated_chars
            self.ingestion.ignore_non_japanese = self.config.ignore_non_japanese
            cur_ws = (self.config.ws_enabled, self.config.ws_host, self.config.ws_port)
            if cur_ws != state["ws"]:
                if self.config.ws_enabled:
                    self.ingestion.start_websocket(self.config.ws_host, self.config.ws_port)
                else:
                    self.ingestion.stop_websocket()
                state["ws"] = cur_ws
            self._sync_okular_watch_state()

            if self.config.ui_theme != state["theme"]:
                self._apply_theme(self.config.ui_theme, save=False)
                state["theme"] = self.config.ui_theme

            # 先同步 mpv 自动适应开关，再套用自订尺寸（避免被旧 auto-fit 状态覆盖）
            if self.config.overlay_mpv_auto_fit != state["auto_fit"]:
                self.overlay.set_mpv_auto_fit(self.config.overlay_mpv_auto_fit, save=False)
                state["auto_fit"] = self.config.overlay_mpv_auto_fit

            cur_size = (self.config.overlay_width, self.config.overlay_height)
            if cur_size != state["size"]:
                self.overlay.set_overlay_size(
                    self.config.overlay_width,
                    self.config.overlay_height,
                    save=False,
                    preview_flash=self.overlay.isVisible(),
                )
                state["size"] = cur_size

            if self.config.overlay_backdrop != state["backdrop"]:
                self.overlay.set_backdrop(self.config.overlay_backdrop, save=False)
                state["backdrop"] = self.config.overlay_backdrop

            if self.config.overlay_text_align != state["align"]:
                self.overlay.set_text_align(self.config.overlay_text_align, save=False)
                state["align"] = self.config.overlay_text_align

            if self.config.overlay_blind_listen != state["blind"]:
                self.overlay._toggle_blind_listen(self.config.overlay_blind_listen)
                state["blind"] = self.config.overlay_blind_listen

            if self.config.overlay_auto_hide_on_source_close != state["auto_hide"]:
                self.overlay.set_auto_hide_on_source_close(self.config.overlay_auto_hide_on_source_close, save=False)
                state["auto_hide"] = self.config.overlay_auto_hide_on_source_close

            if self.config.overlay_follow_target_window != state["follow_target"]:
                self.overlay.set_follow_target_window(self.config.overlay_follow_target_window, save=False)
                state["follow_target"] = self.config.overlay_follow_target_window

            cur_typo = (
                self.config.overlay_font_family,
                self.config.overlay_font_weight,
                self.config.overlay_text_color,
                self.config.overlay_stroke_enabled,
                self.config.overlay_stroke_width,
                self.config.overlay_shadow_enabled,
            )
            if cur_typo != state["typo"]:
                self.overlay.set_subtitle_font(self.config.overlay_font_family, self.config.overlay_font_weight, save=False)
                self.overlay.set_subtitle_color(self.config.overlay_text_color, save=False)
                self.overlay.set_subtitle_stroke(self.config.overlay_stroke_enabled, self.config.overlay_stroke_width, save=False)
                self.overlay.set_subtitle_shadow(self.config.overlay_shadow_enabled, save=False)
                state["typo"] = cur_typo

            if self.config.overlay_font_size != state["font_size"]:
                self.overlay.set_font_size(self.config.overlay_font_size, save=False, toast=False)
                state["font_size"] = self.config.overlay_font_size

            state["opacity"] = self.config.overlay_opacity
            self._apply_stage_ui()
            self._update_budget_pill()

        dlg_parent = self if (self.isVisible() and not self.isMinimized()) else None
        dlg = SettingsDialog(self.config, self.thread_pool, dlg_parent, initial_tab=initial_tab)
        if dlg_parent is None:
            dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        applied_any = False

        def _on_applied() -> None:
            nonlocal applied_any
            applied_any = True
            _apply_live()
            self.statusBar().showMessage("✓ 已实时应用设置", 3000)

        dlg.settings_applied.connect(_on_applied)
        try:
            accepted = bool(dlg.exec())
        finally:
            dlg.deleteLater()
        if accepted or applied_any:
            self._background_sync_anki()

    def _retokenize_current(self) -> None:
        self.word_associations.invalidate_cache()
        if self._closing or self._current_record is None:
            return
        self._current_record.tokenized = self.tokenizer.tokenize(
            self._current_record.raw_text, self.store.known_words
        )
        self._current_record.grammar_analysis = self.grammar_engine.analyze(
            self._current_record.tokenized
        )
        self._display_record(self._current_record)
        if self.overlay.isVisible():
            self.overlay.show_record(self._current_record)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._tray_available and self.config.start_in_tray_overlay and not self._force_quit:
            event.ignore()
            self.hide()
            return
        self._closing = True
        self._assoc_debounce_timer.stop()
        self._source_close_hide_timer.stop()
        if self._blueprint_dialog is not None:
            self._blueprint_dialog.close()
            self._blueprint_dialog.deleteLater()
            self._blueprint_dialog = None
        stop_active_audio_preview()
        self.hook_manager.detach()
        self.mpv_bridge.restore_native_subtitle_if_hidden()
        self.mpv_bridge.stop()
        self.undo_toast.close()
        self.overlay.shutdown_window_pin()
        self.overlay.close()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self.ingestion.shutdown()
        self.thread_pool.waitForDone(3000)
        self.anki.close()
        self.voice_packs.close()
        self.progress_store.close()
        self.dictionary.close()
        super().closeEvent(event)
