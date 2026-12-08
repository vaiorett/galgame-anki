"""✨ Refold 精炼制卡确认窗口（遵循 galgame.dev/topic/639 与 SuperMemo 最小信息原则）。

拒绝把整页大字典硬搬进 Anki！
1 秒内让你确认：
1. 这句话里真正对应的「1 条精炼核心意思」（提供一键切换义项胶囊，也可直接用自己的话改写）
2. 「先理解整句」：可一键核对自然中文句意或直接带入游戏解包双语台词，确保不记忆看不懂的东西
3. 「音画情景记忆」：自动附带游戏解包纯净声优原声／mpv 视频原声与当下画面 CG 截图缩图
4. 严格还原攻略三阶段（Lv.1 读音破冰 / Lv.2 1T 音画语境 / Lv.3 日日单语）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.adapters.media_utils import play_mp3_bytes_async
from galgame_anki.core.context_meaning import rank_senses_by_context
from galgame_anki.core.grammar_engine import translate_sentence_free
from galgame_anki.ui.pitch_widget import PitchGraphWidget
from galgame_anki.ui.workers import FunctionWorker


@dataclass
class ForgedCardData:
    stage_mode: str
    sentence: str
    target_word: str
    target_reading: str
    pitch_accent: str
    definition_bilingual: str
    definition_monolingual: str
    sentence_translation: str
    include_audio: bool
    audio_clip: tuple[bytes, str] | None
    include_screenshot: bool
    screenshot_clip: tuple[bytes, str] | None
    related_words_html: str = ""


class CardForgeDialog(QDialog):
    """轻量 1 秒精炼制卡窗口：把「硬搬词典」升级为「理解意思＋音画记忆＋联想树＋原子知识卡」。"""

    def __init__(
        self,
        stage_mode: str,
        sentence_highlighted: str,
        raw_sentence: str,
        target_word: str,
        target_reading: str,
        pitch_accent: str,
        bi_senses: list[str],
        mono_senses: list[str],
        default_bi: str,
        default_mono: str,
        sentence_translation: str,
        audio_clip: tuple[bytes, str] | None,
        screenshot_clip: tuple[bytes, str] | None,
        include_audio_default: bool,
        include_screenshot_default: bool,
        thread_pool: QThreadPool,
        capture_shot_fn: Callable[[], tuple[bytes, str] | None] | None = None,
        alt_lemmas: list[tuple[str, str, str, str]] | None = None,
        audio_source: str = "",
        pack_translation: str = "",
        related_words_html: str = "",
        related_words_preview: str = "",
        theme_name: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑 Anki 卡片")
        self.resize(610, 540)

        self._theme_name = theme_name or getattr(getattr(parent, "config", None), "ui_theme", "sakura")
        self._raw_sentence = raw_sentence
        self._pitch_accent = pitch_accent
        self._pack_translation = pack_translation
        effective_trans = sentence_translation or pack_translation
        self._bi_senses = rank_senses_by_context(
            list(bi_senses),
            sentence_translation=effective_trans,
            raw_sentence=raw_sentence,
            target_surface=target_word,
        )
        # 若有语境线索或剧本译文，优先自动预选语境相关度最高的重点释义
        resolved_default_bi = self._bi_senses[0] if (self._bi_senses and effective_trans) else default_bi
        self._mono_senses = list(mono_senses)
        self._alt_lemmas = alt_lemmas or []
        self._audio_clip = audio_clip
        self._audio_source = audio_source
        self._related_words_html = related_words_html
        self._related_words_preview = related_words_preview
        self._screenshot_clip = screenshot_clip
        self._thread_pool = thread_pool
        self._capture_shot_fn = capture_shot_fn
        self._workers: list[object] = []
        self.result_data: ForgedCardData | None = None

        self._build_ui(
            stage_mode=stage_mode,
            sentence_highlighted=sentence_highlighted,
            target_word=target_word,
            target_reading=target_reading,
            default_bi=resolved_default_bi,
            default_mono=default_mono,
            sentence_translation=sentence_translation,
            include_audio_default=include_audio_default,
            include_screenshot_default=include_screenshot_default,
        )
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._confirm)

    def _build_ui(
        self,
        stage_mode: str,
        sentence_highlighted: str,
        target_word: str,
        target_reading: str,
        default_bi: str,
        default_mono: str,
        sentence_translation: str,
        include_audio_default: bool,
        include_screenshot_default: bool,
    ) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # --- 顶部：阶段选择 ---
        top = QHBoxLayout()
        tip = QLabel("卡片模式")
        tip.setObjectName("MutedLabel")
        top.addWidget(tip)

        self.stage_combo = QComboBox()
        self.stage_combo.addItem("Lv.1 假名辅助", "lv1")
        self.stage_combo.addItem("Lv.2 双语句卡", "lv2")
        self.stage_combo.addItem("Lv.3 日日单语", "lv3")
        idx = self.stage_combo.findData(stage_mode)
        if idx >= 0:
            self.stage_combo.setCurrentIndex(idx)
        top.addWidget(self.stage_combo)
        top.addStretch()
        root.addLayout(top)

        # --- 1. 语境原句 & 焦点词 ---
        sent_card = QFrame()
        sent_card.setObjectName("CardPanel")
        sl = QVBoxLayout(sent_card)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(6)

        row_word = QHBoxLayout()
        row_word.addWidget(QLabel("目标词："))
        self.word_edit = QLineEdit(target_word)
        self.word_edit.setMaximumWidth(170)
        row_word.addWidget(self.word_edit)

        row_word.addWidget(QLabel("读音："))
        self.reading_edit = QLineEdit(target_reading)
        self.reading_edit.setMaximumWidth(170)
        self.reading_edit.textChanged.connect(self._refresh_pitch_graph)
        row_word.addWidget(self.reading_edit)

        self._dark_mode = self._theme_name == "starlight"
        self.pitch_widget = PitchGraphWidget(compact=True, dark_mode=self._dark_mode)
        row_word.addWidget(self.pitch_widget)
        row_word.addStretch()
        sl.addLayout(row_word)
        self._refresh_pitch_graph()

        if self._alt_lemmas:
            alt_row = QHBoxLayout()
            alt_lbl = QLabel("其他原形：")
            alt_lbl.setObjectName("MutedLabel")
            alt_row.addWidget(alt_lbl)
            for alt_lemma, alt_rd, alt_bi, alt_mono in self._alt_lemmas[:3]:
                ab = QPushButton(f"{alt_lemma}" + (f"({alt_rd})" if alt_rd and alt_rd != alt_lemma else ""))
                ab.setFixedHeight(23)
                ab.clicked.connect(
                    lambda _c=False, lm=alt_lemma, rd=alt_rd, bi=alt_bi, mn=alt_mono: self._apply_alt_lemma(
                        lm, rd, bi, mn
                    )
                )
                alt_row.addWidget(ab)
            alt_row.addStretch()
            sl.addLayout(alt_row)

        sent_row = QHBoxLayout()
        sent_row.addWidget(QLabel("原句："))
        self.sentence_edit = QLineEdit(sentence_highlighted)
        sent_row.addWidget(self.sentence_edit, 1)
        sl.addLayout(sent_row)

        tr_row = QHBoxLayout()
        tr_row.addWidget(QLabel("句意："))
        self.trans_edit = QLineEdit(sentence_translation)
        self.trans_edit.setPlaceholderText("输入本句中文理解，或点右侧取得参考译文…")
        tr_row.addWidget(self.trans_edit, 1)

        self.trans_btn = QPushButton("核对句意")
        self.trans_btn.clicked.connect(self._fetch_translation)
        tr_row.addWidget(self.trans_btn)
        sl.addLayout(tr_row)

        root.addWidget(sent_card)

        # --- 2. 核心释义 ---
        def_card = QFrame()
        def_card.setObjectName("CardPanel")
        dl = QVBoxLayout(def_card)
        dl.setContentsMargins(12, 10, 12, 10)
        dl.setSpacing(6)

        dl_head = QLabel("本句核心释义")
        dl_head.setStyleSheet("font-weight: 500; background: transparent;")
        dl.addWidget(dl_head)

        if self._bi_senses:
            chip_row = QHBoxLayout()
            chip_row.setSpacing(5)
            for idx, sense in enumerate(self._bi_senses[:4]):
                prefix = "★ " if idx == 0 else ""
                short = prefix + sense[:20] + ("…" if len(sense) > 20 else "")
                btn = QPushButton(short)
                btn.setToolTip(
                    f"最相关 · 点击填入：{sense}" if idx == 0 else f"点击填入：{sense}"
                )
                btn.clicked.connect(lambda _c=False, s=sense: self.bi_edit.setPlainText(s))
                chip_row.addWidget(btn)
            chip_row.addStretch()
            dl.addLayout(chip_row)

        self.bi_edit = QTextEdit()
        self.bi_edit.setMaximumHeight(52)
        self.bi_edit.setPlaceholderText("填写本句核心中文意思…")
        self.bi_edit.setPlainText(default_bi)
        dl.addWidget(self.bi_edit)

        mono_lbl = QLabel("单语释义（Lv.3 主显示 / Lv.1–2 折叠）")
        mono_lbl.setObjectName("MutedLabel")
        dl.addWidget(mono_lbl)

        self.mono_edit = QTextEdit()
        self.mono_edit.setMaximumHeight(42)
        self.mono_edit.setPlaceholderText("日日单语释义（选填）…")
        self.mono_edit.setPlainText(default_mono)
        dl.addWidget(self.mono_edit)

        self.include_related_chk = QCheckBox("附带关联词（易混辨析・同字词族・复合词，背面折叠）")
        self.include_related_chk.setChecked(bool(self._related_words_html))
        self.include_related_chk.setEnabled(bool(self._related_words_html))
        dl.addWidget(self.include_related_chk)
        if self._related_words_preview:
            rel_preview_lbl = QLabel(self._related_words_preview)
            rel_preview_lbl.setObjectName("MutedLabel")
            rel_preview_lbl.setWordWrap(True)
            dl.addWidget(rel_preview_lbl)

        root.addWidget(def_card)

        # --- 3. 语音与画面 ---
        media_card = QFrame()
        media_card.setObjectName("CardPanel")
        ml = QHBoxLayout(media_card)
        ml.setContentsMargins(12, 10, 12, 10)
        ml.setSpacing(12)

        aud_col = QVBoxLayout()
        aud_col.setSpacing(6)
        self.include_audio_chk = QCheckBox("附带原声语音 (.mp3)")
        self.include_audio_chk.setChecked(include_audio_default)
        aud_col.addWidget(self.include_audio_chk)

        self.audio_status_lbl = QLabel("")
        self.audio_status_lbl.setObjectName("MutedLabel")
        self.audio_status_lbl.setWordWrap(True)
        aud_col.addWidget(self.audio_status_lbl)

        aud_btns = QHBoxLayout()
        self.play_btn = QPushButton("试听")
        self.play_btn.clicked.connect(self._play_audio)
        aud_btns.addWidget(self.play_btn)
        aud_btns.addStretch()
        aud_col.addLayout(aud_btns)
        ml.addLayout(aud_col, 1)

        shot_col = QVBoxLayout()
        shot_col.setSpacing(5)
        self.include_shot_chk = QCheckBox("附带当下画面")
        self.include_shot_chk.setChecked(include_screenshot_default)
        shot_col.addWidget(self.include_shot_chk)

        self.shot_preview = QLabel("无画面")
        self.shot_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shot_preview.setFixedSize(160, 90)
        self.shot_preview.setStyleSheet(
            "border: 1px dashed rgba(140,120,150,0.45); border-radius: 8px; font-size: 11px;"
        )
        shot_col.addWidget(self.shot_preview)

        self.reshot_btn = QPushButton("重拍画面")
        self.reshot_btn.setEnabled(self._capture_shot_fn is not None)
        self.reshot_btn.clicked.connect(self._recapture_shot)
        shot_col.addWidget(self.reshot_btn)
        ml.addLayout(shot_col)

        root.addWidget(media_card)

        bottom = QHBoxLayout()
        hint_k = QLabel("Ctrl+Enter 写入")
        hint_k.setObjectName("MutedLabel")
        bottom.addWidget(hint_k)
        bottom.addStretch()

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        bottom.addWidget(cancel_btn)

        self.confirm_btn = QPushButton("写入 Anki")
        self.confirm_btn.setObjectName("MineBtn")
        self.confirm_btn.clicked.connect(self._confirm)
        bottom.addWidget(self.confirm_btn)
        root.addLayout(bottom)

        self._refresh_audio_ui()
        self._refresh_shot_ui()

    def _refresh_audio_ui(self) -> None:
        if self._audio_clip:
            mp3_bytes, _ = self._audio_clip
            if self._audio_source == "voice_pack":
                self.audio_status_lbl.setText(
                    f"✨ 原包纯净人声已就绪（零 BGM／零音效 · {len(mp3_bytes) / 1024:.1f} KB · 可试听）"
                )
            elif self._audio_source == "mpv":
                self.audio_status_lbl.setText(
                    f"🎬 mpv 原声切片已就绪（{len(mp3_bytes) / 1024:.1f} KB · 可试听）"
                )
            else:
                self.audio_status_lbl.setText(f"✅ 原声已就绪（{len(mp3_bytes) / 1024:.1f} KB · 可先试听）")
            self.play_btn.setEnabled(True)
        elif self._audio_source == "silent":
            self.audio_status_lbl.setText("🔇 剧本确认本句为旁白／无配音角色")
            self.play_btn.setEnabled(False)
        else:
            self.audio_status_lbl.setText("⚠ 未找到此句纯净人声（可至「📦 游戏解包纯净人声」建立游戏索引，或本句无语音）")
            self.play_btn.setEnabled(False)

    def _refresh_shot_ui(self) -> None:
        if self._screenshot_clip:
            img_bytes, _ = self._screenshot_clip
            pix = QPixmap()
            if pix.loadFromData(img_bytes):
                scaled = pix.scaled(
                    self.shot_preview.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.shot_preview.setPixmap(scaled)
                return
        self.shot_preview.setPixmap(QPixmap())
        self.shot_preview.setText("无画面快照\n（可点下方重拍）")

    def _play_audio(self) -> None:
        if self._audio_clip:
            play_mp3_bytes_async(self._audio_clip[0])

    def _recapture_shot(self) -> None:
        if not self._capture_shot_fn:
            return
        self.reshot_btn.setEnabled(False)
        worker = FunctionWorker(self._capture_shot_fn)
        worker.signals.finished.connect(self._on_reshot_done)
        worker.signals.failed.connect(lambda _e: self.reshot_btn.setEnabled(True))
        self._workers.append(worker)
        self._thread_pool.start(worker)

    def _on_reshot_done(self, shot: tuple[bytes, str] | None) -> None:
        self.reshot_btn.setEnabled(True)
        if shot:
            self._screenshot_clip = shot
            self.include_shot_chk.setChecked(True)
        self._refresh_shot_ui()

    def _fetch_translation(self) -> None:
        if self._pack_translation:
            self._on_trans_ok(self._pack_translation)
            return
        self.trans_btn.setEnabled(False)
        self.trans_btn.setText("翻译中…")
        worker = FunctionWorker(translate_sentence_free, self._raw_sentence)
        worker.signals.finished.connect(self._on_trans_ok)
        worker.signals.failed.connect(self._on_trans_fail)
        self._workers.append(worker)
        self._thread_pool.start(worker)

    def _refresh_pitch_graph(self) -> None:
        reading = self.reading_edit.text().strip() or self.word_edit.text().strip()
        self.pitch_widget.set_pitch(reading, self._pitch_accent, dark_mode=self._dark_mode)

    def _apply_alt_lemma(self, lemma: str, reading: str, bi: str, mono: str) -> None:
        self.word_edit.setText(lemma)
        self.reading_edit.setText(reading)
        self._refresh_pitch_graph()
        if bi:
            self.bi_edit.setPlainText(bi)
        self.mono_edit.setPlainText(mono)

    def _on_trans_ok(self, text: str) -> None:
        self.trans_btn.setEnabled(True)
        self.trans_btn.setText("核对句意")
        if text:
            self.trans_edit.setText(text)
            # 取得本句自然译文后，若原先有多个义项，自动按语境重叠度将最符合这句话的义项排第 1
            if self._bi_senses:
                reranked = rank_senses_by_context(
                    self._bi_senses,
                    sentence_translation=text,
                    raw_sentence=self._raw_sentence,
                    target_surface=self.word_edit.text().strip(),
                )
                if reranked and reranked[0] != self._bi_senses[0]:
                    self._bi_senses = reranked
                    self.bi_edit.setPlainText(reranked[0])

    def _on_trans_fail(self, _err: str) -> None:
        self.trans_btn.setEnabled(True)
        self.trans_btn.setText("核对句意")
        self.trans_edit.setPlaceholderText("离线无法连线，可直接输入你自己的理解或贴上 Gemini/GPT 译文")

    def _confirm(self) -> None:
        self.result_data = ForgedCardData(
            stage_mode=str(self.stage_combo.currentData() or "lv2"),
            sentence=self.sentence_edit.text().strip() or self._raw_sentence,
            target_word=self.word_edit.text().strip(),
            target_reading=self.reading_edit.text().strip(),
            pitch_accent=self._pitch_accent,
            definition_bilingual=self.bi_edit.toPlainText().strip(),
            definition_monolingual=self.mono_edit.toPlainText().strip(),
            sentence_translation=self.trans_edit.text().strip(),
            include_audio=self.include_audio_chk.isChecked(),
            audio_clip=self._audio_clip if self.include_audio_chk.isChecked() else None,
            include_screenshot=self.include_shot_chk.isChecked(),
            screenshot_clip=self._screenshot_clip if self.include_shot_chk.isChecked() else None,
            related_words_html=self._related_words_html if self.include_related_chk.isChecked() else "",
        )
        self.accept()
