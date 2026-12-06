"""Amber.L（@amberjapanese）零摩擦「開始學習」首頁：六階路線進度條、今日 3 分鐘微課、3 秒語感熱身與一鍵實戰沉浸。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.core.learning_progress import LearningProgressStore
from galgame_anki.core.study_map import AMBER_STAGES, CONCEPTS, get_amber_roadmap_summary
from galgame_anki.core.study_steps import AMBER_WARMUP_QUESTIONS, AmberWarmupQuestion
from galgame_anki.ui.theme import get_palette


class _ClickableStageCard(QFrame):
    """可點擊的單一階段卡片（Stage 0 → Stage 5）。"""

    clicked = Signal(str)  # first_pending concept_key

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._target_key = ""
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(9, 7, 9, 7)
        lay.setSpacing(2)

        top = QHBoxLayout()
        top.setSpacing(4)
        self.num_label = QLabel("")
        self.status_label = QLabel("")
        top.addWidget(self.num_label)
        top.addStretch()
        top.addWidget(self.status_label)
        lay.addLayout(top)

        self.name_label = QLabel("")
        lay.addWidget(self.name_label)

    def bind(
        self,
        *,
        order: int,
        short_title: str,
        done: int,
        total: int,
        state: str,
        target_key: str,
        mindset: str,
        theme_name: str,
    ) -> None:
        self._target_key = target_key
        p = get_palette(theme_name)
        self.setToolTip(f"Stage {order} · {short_title}\n{mindset}\n點擊立即進入此階段微課")

        if state == "current":
            self.setStyleSheet(
                f"QFrame {{ background:{p.pill_info_bg}; border:2px solid {p.accent_pink}; border-radius:10px; }}"
            )
            num_fg, st_fg = p.accent_pink, p.accent_pink
            st_txt = f"{done}/{total} ●"
        elif state == "done":
            self.setStyleSheet(
                f"QFrame {{ background:{p.pill_ok_bg}; border:1px solid {p.border}; border-radius:10px; }}"
            )
            num_fg, st_fg = p.pill_ok_fg, p.pill_ok_fg
            st_txt = f"{done}/{total} ✓"
        elif state == "started":
            self.setStyleSheet(
                f"QFrame {{ background:{p.bg_surface}; border:1px solid {p.border_accent}; border-radius:10px; }}"
            )
            num_fg, st_fg = p.accent_lilac, p.accent_lilac
            st_txt = f"{done}/{total}"
        else:
            self.setStyleSheet(
                f"QFrame {{ background:{p.bg_input}; border:1px solid {p.border}; border-radius:10px; }}"
            )
            num_fg, st_fg = p.text_muted, p.text_muted
            st_txt = f"{done}/{total}"

        self.num_label.setText(f"Stage {order}")
        self.num_label.setStyleSheet(
            f"font-size:10.5px; font-weight:500; color:{num_fg}; background:transparent; border:none;"
        )
        self.status_label.setText(st_txt)
        self.status_label.setStyleSheet(
            f"font-size:10.5px; font-weight:500; color:{st_fg}; background:transparent; border:none;"
        )
        self.name_label.setText(short_title)
        self.name_label.setStyleSheet(
            f"font-size:12.5px; font-weight:{'500' if state == 'current' else '400'}; "
            f"color:{p.text_primary}; background:transparent; border:none;"
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._target_key:
            self.clicked.emit(self._target_key)
        super().mousePressEvent(event)


class _ActionRowCard(QFrame):
    """一鍵實戰沉浸啟動列（看動畫 mpv / 玩 Galgame / 讀小說與貼句拆解）。"""

    clicked = Signal()

    def __init__(self, title: str, desc: str, action_text: str = "啟動 →", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        hl = QHBoxLayout(self)
        hl.setContentsMargins(11, 8, 11, 8)
        hl.setSpacing(8)

        col = QVBoxLayout()
        col.setSpacing(2)
        self.title_label = QLabel(title)
        self.desc_label = QLabel(desc)
        self.desc_label.setWordWrap(True)
        col.addWidget(self.title_label)
        col.addWidget(self.desc_label)
        hl.addLayout(col, 1)

        self.go_label = QLabel(action_text)
        hl.addWidget(self.go_label)

    def apply_style(self, theme_name: str, *, highlight: bool = False) -> None:
        p = get_palette(theme_name)
        bg = p.pill_ok_bg if highlight else p.bg_input
        bd = p.accent_pink if highlight else p.border
        self.setStyleSheet(f"QFrame {{ background:{bg}; border:1px solid {bd}; border-radius:9px; }}")
        self.title_label.setStyleSheet(
            f"font-size:13px; font-weight:500; color:{p.text_primary}; background:transparent; border:none;"
        )
        self.desc_label.setStyleSheet(
            f"font-size:11px; color:{p.text_secondary}; background:transparent; border:none;"
        )
        self.go_label.setStyleSheet(
            f"font-size:12px; font-weight:500; color:{p.accent_pink}; background:transparent; border:none;"
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class AmberStartHomeWidget(QWidget):
    """Amber.L 零摩擦「開始學習」主頁：3 秒熱身、今日 3 分鐘微課、6 階路線與一鍵實戰沉浸。"""

    start_lesson_requested = Signal(str)     # concept_key
    open_official_requested = Signal()
    open_kana_requested = Signal()
    skip_stage0_requested = Signal()
    start_mpv_requested = Signal()
    start_galgame_requested = Signal()
    start_novel_paste_requested = Signal()
    open_queue_requested = Signal()

    def __init__(
        self,
        progress_store: LearningProgressStore,
        theme_name: str = "sakura",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.progress_store = progress_store
        self._theme_name = theme_name
        self._next_concept_key = "kana_rows"
        self._stage0_done = False
        self._mpv_connected = False
        self._recent_game_name = ""
        self._warmup_idx = 0
        self._warmup_answered: int | None = None

        self._build_ui()
        self.refresh_state()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setObjectName("AmberHomeScroll")
        self.scroll.setStyleSheet("QScrollArea#AmberHomeScroll { background: transparent; border: none; }")
        self.scroll.viewport().setObjectName("AmberHomeViewport")
        self.scroll.viewport().setStyleSheet("QWidget#AmberHomeViewport { background: transparent; border: none; }")

        container = QWidget()
        container.setObjectName("AmberHomeContainer")
        container.setStyleSheet("QWidget#AmberHomeContainer { background: transparent; border: none; }")
        bl = QVBoxLayout(container)
        bl.setContentsMargins(14, 10, 14, 12)
        bl.setSpacing(10)

        # === 1. Amber.L 六階系統自學路線條 ===
        self.roadmap_card = QFrame()
        self.roadmap_card.setObjectName("CardPanel")
        rl = QVBoxLayout(self.roadmap_card)
        rl.setContentsMargins(14, 10, 14, 10)
        rl.setSpacing(8)

        r_top = QHBoxLayout()
        self.roadmap_title = QLabel("Amber.L 日語系統自學路線（零基礎 → 母語語感）")
        r_top.addWidget(self.roadmap_title)
        r_top.addStretch()
        self.roadmap_progress_label = QLabel("")
        r_top.addWidget(self.roadmap_progress_label)
        rl.addLayout(r_top)

        stages_row = QHBoxLayout()
        stages_row.setSpacing(7)
        self.stage_cards: list[_ClickableStageCard] = []
        for _ in AMBER_STAGES:
            card = _ClickableStageCard()
            card.clicked.connect(self.start_lesson_requested.emit)
            stages_row.addWidget(card, 1)
            self.stage_cards.append(card)
        rl.addLayout(stages_row)
        bl.addWidget(self.roadmap_card)

        # === 2. Hero Card：今日 3 分鐘下一步 ===
        self.hero_card = QFrame()
        self.hero_card.setObjectName("SentencePanel")
        hl = QHBoxLayout(self.hero_card)
        hl.setContentsMargins(16, 13, 16, 13)
        hl.setSpacing(14)

        hero_left = QVBoxLayout()
        hero_left.setSpacing(5)
        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        self.hero_next_badge = QLabel("今日下一步 · 約 3 分鐘")
        self.hero_stage_badge = QLabel("")
        badge_row.addWidget(self.hero_next_badge)
        badge_row.addWidget(self.hero_stage_badge)
        badge_row.addStretch()
        hero_left.addLayout(badge_row)

        self.hero_title = QLabel("")
        self.hero_title.setWordWrap(True)
        hero_left.addWidget(self.hero_title)

        self.hero_desc = QLabel("")
        self.hero_desc.setWordWrap(True)
        hero_left.addWidget(self.hero_desc)
        hl.addLayout(hero_left, 1)

        hero_right = QVBoxLayout()
        hero_right.setSpacing(6)
        hero_right.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.start_micro_btn = QPushButton("▶  開始這堂微課（3 分鐘）")
        self.start_micro_btn.setObjectName("PrimaryBtn")
        self.start_micro_btn.setMinimumHeight(38)
        self.start_micro_btn.setMinimumWidth(200)
        self.start_micro_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_micro_btn.clicked.connect(lambda: self.start_lesson_requested.emit(self._next_concept_key))
        hero_right.addWidget(self.start_micro_btn)

        sub_row = QHBoxLayout()
        sub_row.setSpacing(6)
        self.stage0_shortcut_btn = QPushButton("跳過五十音，直進句子骨架")
        self.stage0_shortcut_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stage0_shortcut_btn.clicked.connect(self._on_stage0_shortcut_clicked)
        self.official_course_btn = QPushButton("官方 96 課")
        self.official_course_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.official_course_btn.clicked.connect(self.open_official_requested.emit)
        sub_row.addWidget(self.stage0_shortcut_btn)
        sub_row.addWidget(self.official_course_btn)
        hero_right.addLayout(sub_row)
        hl.addLayout(hero_right)
        bl.addWidget(self.hero_card)

        # === 3. 下方左右雙欄：3 秒語感熱身 ＋ 10 分鐘實戰沉浸 ===
        cols = QHBoxLayout()
        cols.setSpacing(10)

        # 左欄：3 秒語感熱身卡
        self.quiz_card = QFrame()
        self.quiz_card.setObjectName("CardPanel")
        ql = QVBoxLayout(self.quiz_card)
        ql.setContentsMargins(14, 12, 14, 12)
        ql.setSpacing(8)

        qh = QHBoxLayout()
        self.quiz_header = QLabel("⚡ 3 秒語感熱身（點選項立即開始）")
        self.quiz_tag = QLabel("")
        qh.addWidget(self.quiz_header)
        qh.addStretch()
        qh.addWidget(self.quiz_tag)
        ql.addLayout(qh)

        self.quiz_prompt = QLabel("")
        self.quiz_prompt.setWordWrap(True)
        ql.addWidget(self.quiz_prompt)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(8)
        self.warmup_buttons: list[QPushButton] = []
        for idx in range(2):
            btn = QPushButton("")
            btn.setMinimumHeight(35)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self._answer_warmup(i))
            opts_row.addWidget(btn, 1)
            self.warmup_buttons.append(btn)
        ql.addLayout(opts_row)

        self.warmup_feedback_box = QFrame()
        fbl = QVBoxLayout(self.warmup_feedback_box)
        fbl.setContentsMargins(10, 8, 10, 8)
        fbl.setSpacing(3)
        self.warmup_feedback_label = QLabel("")
        self.warmup_feedback_label.setWordWrap(True)
        fbl.addWidget(self.warmup_feedback_label)
        self.warmup_feedback_box.hide()
        ql.addWidget(self.warmup_feedback_box)

        q_foot = QHBoxLayout()
        self.warmup_next_btn = QPushButton("換一題熱身 ↻")
        self.warmup_next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.warmup_next_btn.clicked.connect(self.next_warmup_question)
        self.warmup_deep_btn = QPushButton("深入這堂微課 →")
        self.warmup_deep_btn.setObjectName("GhostBtn")
        self.warmup_deep_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.warmup_deep_btn.clicked.connect(self._open_current_warmup_lesson)
        q_foot.addWidget(self.warmup_next_btn)
        q_foot.addWidget(self.warmup_deep_btn)
        q_foot.addStretch()
        ql.addLayout(q_foot)
        ql.addStretch()
        cols.addWidget(self.quiz_card, 11)

        # 右欄：10 分鐘實戰沉浸
        self.immersion_card = QFrame()
        self.immersion_card.setObjectName("CardPanel")
        il = QVBoxLayout(self.immersion_card)
        il.setContentsMargins(14, 12, 14, 12)
        il.setSpacing(7)

        self.immersion_header = QLabel("🎬 10 分鐘實戰沉浸（把學到的立刻聽懂）")
        il.addWidget(self.immersion_header)

        self.mpv_row = _ActionRowCard(
            "▶  看動畫 / 日劇（mpv）",
            "自動 GPU 硬解省電 · 透明電影字幕懸停查詞＋一鍵收錄原聲",
            "啟動 →",
        )
        self.mpv_row.clicked.connect(self.start_mpv_requested.emit)
        il.addWidget(self.mpv_row)

        self.gal_row = _ActionRowCard(
            "🎮  玩 Galgame 伴讀",
            "一鍵掛載進行中遊戲或續玩最近作品 · 零干擾浮窗",
            "啟動 →",
        )
        self.gal_row.clicked.connect(self.start_galgame_requested.emit)
        il.addWidget(self.gal_row)

        self.novel_row = _ActionRowCard(
            "📖  讀小說 / 貼一句拆解",
            "開啟剪貼簿伴讀，或直接貼上一句日文馬上畫出句子骨架",
            "開始 →",
        )
        self.novel_row.clicked.connect(self.start_novel_paste_requested.emit)
        il.addWidget(self.novel_row)

        self.queue_banner = _ActionRowCard(
            "📌  待拆解難句隊列",
            "看片或遊玩時存下的難句會集中在這裡，隨時點開系統拆解",
            "查看 →",
        )
        self.queue_banner.clicked.connect(self.open_queue_requested.emit)
        il.addWidget(self.queue_banner)
        il.addStretch()
        cols.addWidget(self.immersion_card, 10)

        bl.addLayout(cols, 1)
        self.scroll.setWidget(container)
        outer.addWidget(self.scroll, 1)

    def current_warmup(self) -> AmberWarmupQuestion:
        return AMBER_WARMUP_QUESTIONS[self._warmup_idx % len(AMBER_WARMUP_QUESTIONS)]

    def set_theme_name(self, theme_name: str) -> None:
        self._theme_name = theme_name
        self.refresh_state()

    def set_live_context(self, *, mpv_connected: bool | None = None, recent_game_name: str | None = None) -> None:
        if mpv_connected is not None:
            self._mpv_connected = bool(mpv_connected)
        if recent_game_name is not None:
            self._recent_game_name = recent_game_name.strip()
        self._refresh_immersion_cards()

    def refresh_state(self) -> None:
        p = get_palette(self._theme_name)
        completed = self.progress_store.get_completed_concepts()
        summary = get_amber_roadmap_summary(completed)
        next_key = str(summary["next_key"])
        next_concept = summary["next_concept"]
        next_stage = summary["next_stage"]
        self._next_concept_key = next_key
        self._stage0_done = bool(summary["stage0_done"])

        # 1. Roadmap strip
        self.roadmap_title.setStyleSheet(
            f"font-size:13.5px; font-weight:500; color:{p.text_primary}; background:transparent;"
        )
        self.roadmap_progress_label.setText(
            f"已完成 {summary['done_total']} / {summary['total']} 關 · 目前：Stage {next_stage.order} {next_stage.short_title}"
        )
        self.roadmap_progress_label.setStyleSheet(
            f"font-size:12px; color:{p.accent_pink}; font-weight:500; background:transparent;"
        )
        for card, row in zip(self.stage_cards, summary["stages"]):
            st = row["stage"]
            card.bind(
                order=st.order,
                short_title=st.short_title,
                done=row["done"],
                total=row["total"],
                state=row["state"],
                target_key=row["first_pending"],
                mindset=st.mindset,
                theme_name=self._theme_name,
            )

        # 2. Hero Card
        self.hero_next_badge.setStyleSheet(
            f"background:{p.pill_info_bg}; color:{p.accent_pink}; border:1px solid {p.border_accent}; "
            "border-radius:9px; padding:3px 9px; font-size:11.5px; font-weight:500;"
        )
        self.hero_stage_badge.setText(
            f"Stage {next_stage.order} · 第 {summary['step_in_stage']} / {summary['stage_total']} 關"
        )
        self.hero_stage_badge.setStyleSheet(
            f"background:{p.bg_input}; color:{p.text_secondary}; border:1px solid {p.border}; "
            "border-radius:9px; padding:3px 9px; font-size:11.5px; font-weight:500;"
        )
        self.hero_title.setText(next_concept.title)
        self.hero_title.setStyleSheet(
            f"font-size:17px; font-weight:500; color:{p.text_primary}; background:transparent;"
        )
        self.hero_desc.setText(f"Amber 心法：{next_concept.rule}")
        self.hero_desc.setStyleSheet(
            f"font-size:12.5px; color:{p.text_secondary}; background:transparent;"
        )
        if self._stage0_done:
            self.stage0_shortcut_btn.setText("重溫五十音")
            self.stage0_shortcut_btn.setToolTip("打開 Stage 0 五十音與音調表")
        else:
            self.stage0_shortcut_btn.setText("已會五十音，直接進 Stage 1")
            self.stage0_shortcut_btn.setToolTip("標記 Stage 0 完成，從 Stage 1 句子骨架開始")
        for b in (self.stage0_shortcut_btn, self.official_course_btn):
            b.setStyleSheet("padding:5px 10px; font-size:11.5px;")

        # 3. Warmup quiz & Immersion launchers
        self._render_warmup_card()
        self._refresh_immersion_cards()

    def _on_stage0_shortcut_clicked(self) -> None:
        if self._stage0_done:
            self.open_kana_requested.emit()
        else:
            self.skip_stage0_requested.emit()

    def _render_warmup_card(self) -> None:
        p = get_palette(self._theme_name)
        q = self.current_warmup()
        self.quiz_header.setStyleSheet(
            f"font-size:13.5px; font-weight:500; color:{p.text_primary}; background:transparent;"
        )
        self.quiz_tag.setText(q.tag)
        self.quiz_tag.setStyleSheet(
            f"background:{p.pill_info_bg}; color:{p.pill_info_fg}; border-radius:9px; "
            "padding:2px 9px; font-size:11px; font-weight:500;"
        )
        self.quiz_prompt.setText(q.prompt)
        self.quiz_prompt.setStyleSheet(
            f"font-size:12.5px; color:{p.text_primary}; background:transparent;"
        )

        chosen = self._warmup_answered
        for i, btn in enumerate(self.warmup_buttons):
            label = q.options[i]
            if chosen is None:
                btn.setText(label)
                btn.setStyleSheet("")
            elif i == q.correct_index:
                mark = "  ✓" if chosen == i else "  （正解）"
                btn.setText(label + mark)
                btn.setStyleSheet(
                    f"background:{p.pill_ok_bg}; color:{p.pill_ok_fg}; border:2px solid {p.pill_ok_fg}; "
                    "border-radius:8px; font-weight:500; padding:6px 10px;"
                )
            elif i == chosen:
                btn.setText(label)
                btn.setStyleSheet(
                    f"background:{p.pill_warn_bg}; color:{p.pill_warn_fg}; border:2px solid {p.pill_warn_fg}; "
                    "border-radius:8px; font-weight:500; padding:6px 10px;"
                )
            else:
                btn.setText(label)
                btn.setStyleSheet("")

        if chosen is not None:
            is_ok = chosen == q.correct_index
            prefix = "✓ 答對了！" if is_ok else "💡 正解解析："
            self.warmup_feedback_box.setStyleSheet(
                f"QFrame {{ background:{p.bg_input}; border-left:3px solid {p.pill_ok_fg if is_ok else p.accent_pink}; "
                "border-radius:7px; }}"
            )
            self.warmup_feedback_label.setText(f"{prefix}{q.explanation}")
            self.warmup_feedback_label.setStyleSheet(
                f"font-size:12px; color:{p.text_primary}; background:transparent; border:none;"
            )
            self.warmup_feedback_box.show()
        else:
            self.warmup_feedback_box.hide()

        concept = CONCEPTS.get(q.concept_key)
        short_c = concept.title[:10] + ("…" if concept and len(concept.title) > 10 else "") if concept else "微課"
        self.warmup_deep_btn.setText(f"深入「{short_c}」→")

    def _answer_warmup(self, option_idx: int) -> None:
        q = self.current_warmup()
        self._warmup_answered = option_idx
        self.progress_store.record_warmup_attempt(q.concept_key, option_idx == q.correct_index)
        self._render_warmup_card()

    def next_warmup_question(self) -> None:
        self._warmup_idx = (self._warmup_idx + 1) % len(AMBER_WARMUP_QUESTIONS)
        self._warmup_answered = None
        self._render_warmup_card()

    def _open_current_warmup_lesson(self) -> None:
        self.start_lesson_requested.emit(self.current_warmup().concept_key)

    def _refresh_immersion_cards(self) -> None:
        p = get_palette(self._theme_name)
        self.immersion_header.setStyleSheet(
            f"font-size:13.5px; font-weight:500; color:{p.text_primary}; background:transparent;"
        )
        if self._mpv_connected:
            self.mpv_row.title_label.setText("●  mpv 已連線 · 立即開啟字幕覆蓋層")
            self.mpv_row.desc_label.setText("偵測到影片播放中，點一下直接開啟透明電影字幕懸停查詞")
            self.mpv_row.go_label.setText("開啟覆蓋層 →")
            self.mpv_row.apply_style(self._theme_name, highlight=True)
        else:
            self.mpv_row.title_label.setText("▶  看動畫 / 日劇（mpv）")
            self.mpv_row.desc_label.setText("自動 GPU 硬解省電 · 透明電影字幕懸停查詞＋一鍵收錄原聲")
            self.mpv_row.go_label.setText("啟動 →")
            self.mpv_row.apply_style(self._theme_name, highlight=True)

        if self._recent_game_name:
            self.gal_row.title_label.setText(f"🎮  玩 Galgame 伴讀（最近：{self._recent_game_name[:14]}）")
        else:
            self.gal_row.title_label.setText("🎮  玩 Galgame 伴讀")
        self.gal_row.apply_style(self._theme_name, highlight=False)
        self.novel_row.apply_style(self._theme_name, highlight=False)

        pending = self.progress_store.list_study_queue(include_done=False, limit=40)
        cnt = len(pending)
        if cnt > 0:
            self.queue_banner.title_label.setText(f"📌  待拆解難句隊列：你有 {cnt} 句看片時存下的句子")
            self.queue_banner.desc_label.setText("點一下直接帶入微課工作台拆出骨架與語法")
            self.queue_banner.go_label.setText("立即拆解 →")
            self.queue_banner.apply_style(self._theme_name, highlight=False)
            self.queue_banner.show()
        else:
            self.queue_banner.hide()
