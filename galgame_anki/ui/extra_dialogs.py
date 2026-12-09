"""轻量化弹出窗口：Yomitan 词典管理窗口 & 原攻略 Galgame 生肉难度与避雷指南。"""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.core.anki_client import AnkiConnectClient
from galgame_anki.core.anki_templates import NOTE_TYPE_NAME
from galgame_anki.core.anki_unifier import AnkiUnifier, UnifyExecutionResult, UnifyPlanReport
from galgame_anki.core.dictionary import FREE_DICTIONARY_CATALOG, DictionaryEngine
from galgame_anki.core.grammar_engine import OfflineGrammarEngine
from galgame_anki.core.sentence_store import load_difficulty_guide
from galgame_anki.ui.theme import apply_soft_bold_document, get_palette, soften_rich_html
from galgame_anki.ui.workers import (
    DictBundleDownloadWorker,
    DictDownloadWorker,
    DictImportWorker,
    FunctionWorker,
)


class DictionaryManagerDialog(QDialog):
    """独立轻量词典管理窗口（每部词典独立开关、优先序调整、一键阶段默认与明确的已安装状态）。"""

    dictionary_updated = Signal()

    def __init__(
        self,
        dictionary: DictionaryEngine,
        thread_pool: QThreadPool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("词典管理（独立开关・优先序・相容 Yomitan .zip）")
        self.resize(720, 620)
        self.dictionary = dictionary
        self.thread_pool = thread_pool
        self._workers: list[object] = []
        self._catalog_rows: dict[str, tuple[QLabel, QPushButton, dict]] = {}

        self._build_ui()
        self._refresh_list()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel("已安装本地词典（勾选即可单独打开／停用，不需全部打开！）")
        title.setWordWrap(True)
        title.setStyleSheet("font-weight: 500;")
        top.addWidget(title, 1)

        up_btn = QPushButton("⬆ 上移")
        up_btn.setToolTip("提高选取词典的查询与释义优先顺序")
        up_btn.clicked.connect(lambda: self._move_selected(-1))
        top.addWidget(up_btn)

        down_btn = QPushButton("⬇ 下移")
        down_btn.setToolTip("降低选取词典的查询与释义优先顺序")
        down_btn.clicked.connect(lambda: self._move_selected(1))
        top.addWidget(down_btn)

        import_btn = QPushButton("📂 导入 .zip")
        import_btn.clicked.connect(self._import_local)
        top.addWidget(import_btn)

        del_btn = QPushButton("🗑 移除")
        del_btn.clicked.connect(self._delete_selected)
        top.addWidget(del_btn)
        layout.addLayout(top)

        self.dict_list = QListWidget()
        self.dict_list.setMinimumHeight(145)
        self.dict_list.setMaximumHeight(185)
        self.dict_list.itemChanged.connect(self._on_item_toggled)
        layout.addWidget(self.dict_list)

        # 分离「查询可用性」与「显示优先序」：保留日日与单一日英备援供语块查词，不因切中文而查不到惯用语
        preset_row = QHBoxLayout()
        preset_lbl = QLabel("排序默认：")
        preset_lbl.setObjectName("MutedLabel")
        preset_row.addWidget(preset_lbl)

        zh_btn = QPushButton("简中优先（保留备援）")
        zh_btn.setToolTip("简中主力优先显示，同时保留日日与单一日英备援以确保惯用语语块完整可查")
        zh_btn.clicked.connect(lambda: self._apply_preset("zh_focus", "已套用「简中优先」：中文优先显示，并保留日日与单一日英备援！"))
        preset_row.addWidget(zh_btn)

        mono_btn = QPushButton("日日优先（Lv.3）")
        mono_btn.setToolTip("日日单语优先显示，并保留简中与单一日英备援")
        mono_btn.clicked.connect(lambda: self._apply_preset("mono_focus", "已套用「日日优先」排序组合！"))
        preset_row.addWidget(mono_btn)

        all_btn = QPushButton("全部启用")
        all_btn.clicked.connect(lambda: self._apply_preset("all", "已启用全部已安装词典。"))
        preset_row.addWidget(all_btn)

        en_lbl = QLabel("日英备援：")
        en_lbl.setObjectName("MutedLabel")
        preset_row.addWidget(en_lbl)

        self.en_fallback_combo = QComboBox()
        self.en_fallback_combo.addItem("JMdict（推荐）", "jmdict")
        self.en_fallback_combo.addItem("Jitendex", "jitendex")
        self.en_fallback_combo.addItem("两套并用", "both")
        self.en_fallback_combo.addItem("停用日英", "none")
        self.en_fallback_combo.setToolTip("选择单一日英备援来源，便于在 JMdict 与 Jitendex 间实测与回退")
        self.en_fallback_combo.currentIndexChanged.connect(self._on_en_fallback_changed)
        preset_row.addWidget(self.en_fallback_combo)
        preset_row.addStretch()
        layout.addLayout(preset_row)

        # --- 开源词典下载与安装状态面板 ---
        panel = QFrame()
        panel.setObjectName("CardPanel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(7)

        self.bundle_btn = QPushButton("🌟 一键安装最佳黄金搭配（日中 + 日日 + Jitendex + Kanjium音调 + JPDB词频）")
        self.bundle_btn.setObjectName("MineBtn")
        self.bundle_btn.clicked.connect(self._download_bundle)
        pl.addWidget(self.bundle_btn)

        sub = QLabel("开源词典安装状态（已安装的词典会显示 ✅，无需重复下载；请在上方勾选启用或停用）：")
        sub.setObjectName("MutedLabel")
        pl.addWidget(sub)

        self.dl_btns: list[QPushButton] = [self.bundle_btn]
        for spec in FREE_DICTIONARY_CATALOG:
            row = QHBoxLayout()
            lbl = QLabel("")
            lbl.setWordWrap(True)
            row.addWidget(lbl, 1)

            btn = QPushButton("⬇ 安装")
            btn.clicked.connect(lambda _c=False, cid=spec["id"]: self._download(cid))
            self.dl_btns.append(btn)
            row.addWidget(btn)
            self._catalog_rows[spec["id"]] = (lbl, btn, spec)
            pl.addLayout(row)

        self.status_lbl = QLabel("就绪")
        self.status_lbl.setObjectName("MutedLabel")
        pl.addWidget(self.status_lbl)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        pl.addWidget(self.progress)

        layout.addWidget(panel)

        bottom = QHBoxLayout()
        bottom.addStretch()
        close_btn = QPushButton("完成")
        close_btn.setObjectName("PrimaryBtn")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        layout.addLayout(bottom)

    def _refresh_list(self) -> None:
        self.dict_list.blockSignals(True)
        self.dict_list.clear()
        kind_map = {"bilingual": "双语", "monolingual": "日日单语", "meta": "音调/词频"}
        for rank, d in enumerate(self.dictionary.list_dictionaries(), start=1):
            kind_label = kind_map.get(d["kind"], d["kind"])
            rev_txt = f" · {d['revision']}" if d.get("revision") else ""
            state_txt = f"已启用 · #{rank}" if d["enabled"] else "已停用"
            item = QListWidgetItem(
                f"[{kind_label}] {d['name']}{rev_txt}  —  {d['entry_count']:,} 笔（{state_txt}）"
            )
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if d["enabled"] else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, d["id"])
            self.dict_list.addItem(item)
        self.dict_list.blockSignals(False)

        en_mode = self.dictionary.get_en_fallback_source()
        self.en_fallback_combo.blockSignals(True)
        en_idx = self.en_fallback_combo.findData(en_mode)
        if en_idx >= 0:
            self.en_fallback_combo.setCurrentIndex(en_idx)
        self.en_fallback_combo.blockSignals(False)

        # 同步更新下方每一部开源词典的「✅ 已安装」状态！
        bundle_all_installed = True
        for cid, (lbl, btn, spec) in self._catalog_rows.items():
            installed = self.dictionary.find_installed_for_catalog(cid)
            if installed is not None:
                en_badge = "已启用" if installed["enabled"] else "已停用（可在上方勾选打开）"
                lbl.setText(
                    soften_rich_html(
                        f"<b>{spec['name']}</b> "
                        f"<span style='color:#059669; font-weight:500;'>✅ 已安装（{installed['entry_count']:,} 笔 · {en_badge}）</span>"
                        f"<br><span style='font-size:12px; opacity:0.78;'>{spec['description']}</span>"
                    )
                )
                btn.setText("↻ 重装")
            else:
                if spec.get("recommended_bundle"):
                    bundle_all_installed = False
                lbl.setText(
                    soften_rich_html(
                        f"<b>{spec['name']}</b> "
                        f"<span style='opacity:0.65;'>⬜ 未安装</span>"
                        f"<br><span style='font-size:12px; opacity:0.78;'>{spec['description']}</span>"
                    )
                )
                btn.setText("⬇ 安装")

        if bundle_all_installed:
            self.bundle_btn.setText("✅ 最佳黄金 5 合 1 词典已全部安装（点击可重新更新，上方可单独勾选开关）")
            self.bundle_btn.setObjectName("")
        else:
            self.bundle_btn.setText("🌟 一键安装最佳黄金搭配（日中双语 + 日日单语 + Jitendex + Kanjium音调 + JPDB词频）")
            self.bundle_btn.setObjectName("MineBtn")
        self.bundle_btn.style().unpolish(self.bundle_btn)
        self.bundle_btn.style().polish(self.bundle_btn)

    def _on_item_toggled(self, item: QListWidgetItem) -> None:
        dict_id = item.data(Qt.ItemDataRole.UserRole)
        if dict_id is None:
            return
        enabled = item.checkState() == Qt.CheckState.Checked
        self.dictionary.set_dictionary_enabled(int(dict_id), enabled)
        self._refresh_list()
        self.dictionary_updated.emit()
        self.status_lbl.setText("✓ 已更新词典启用状态（立即套用于查词与分词）。")

    def _move_selected(self, direction: int) -> None:
        row = self.dict_list.currentRow()
        item = self.dict_list.currentItem()
        if not item:
            return
        dict_id = int(item.data(Qt.ItemDataRole.UserRole))
        self.dictionary.move_dictionary_priority(dict_id, direction)
        self._refresh_list()
        new_row = max(0, min(self.dict_list.count() - 1, row + direction))
        self.dict_list.setCurrentRow(new_row)
        self.dictionary_updated.emit()
        self.status_lbl.setText("✓ 已调整词典优先顺序。")

    def _apply_preset(self, preset: str, msg: str) -> None:
        self.dictionary.apply_dictionary_preset(preset)
        self._refresh_list()
        self.dictionary_updated.emit()
        self.status_lbl.setText(f"✓ {msg}")

    def _on_en_fallback_changed(self) -> None:
        mode = str(self.en_fallback_combo.currentData() or "jmdict")
        self.dictionary.set_en_fallback_source(mode)
        self._refresh_list()
        self.dictionary_updated.emit()
        self.status_lbl.setText(f"✓ 已切换日英备援来源：{self.en_fallback_combo.currentText()}")

    def _set_busy(self, busy: bool) -> None:
        for b in self.dl_btns:
            b.setEnabled(not busy)

    def _download_bundle(self) -> None:
        self._set_busy(True)
        self.progress.setValue(2)
        self.status_lbl.setText("开始一键安装最佳 5 套开源词典（总计约 64 MB，请稍候）...")
        worker = DictBundleDownloadWorker(self.dictionary)
        worker.signals.progress.connect(
            lambda msg, pct: (self.status_lbl.setText(msg), self.progress.setValue(pct))
        )
        worker.signals.finished.connect(self._on_bundle_done)
        worker.signals.failed.connect(self._on_fail)
        self._workers.append(worker)
        self.thread_pool.start(worker)

    def _on_bundle_done(self, results: list[dict]) -> None:
        self._set_busy(False)
        self.progress.setValue(100)
        total_entries = sum(int(r.get("entry_count", 0)) for r in results)
        self.status_lbl.setText(f"✓ 黄金搭配全部安装完成（共 {len(results)} 套，{total_entries:,} 笔词条/资料）！")
        self._refresh_list()
        self.dictionary_updated.emit()

    def _download(self, catalog_id: str) -> None:
        self._set_busy(True)
        self.progress.setValue(5)
        self.status_lbl.setText("正在下载并导入词典...")
        worker = DictDownloadWorker(self.dictionary, catalog_id)
        worker.signals.progress.connect(
            lambda msg, pct: (self.status_lbl.setText(msg), self.progress.setValue(pct))
        )
        worker.signals.finished.connect(self._on_done)
        worker.signals.failed.connect(self._on_fail)
        self._workers.append(worker)
        self.thread_pool.start(worker)

    def _import_local(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "导入 Yomitan 词典 (.zip)",
            str(Path.home()),
            "Yomitan Dictionary (*.zip)",
        )
        if not file_path:
            return
        self._set_busy(True)
        self.progress.setValue(5)
        self.status_lbl.setText(f"正在导入 {Path(file_path).name}...")
        worker = DictImportWorker(self.dictionary, Path(file_path))
        worker.signals.progress.connect(
            lambda msg, pct: (self.status_lbl.setText(msg), self.progress.setValue(pct))
        )
        worker.signals.finished.connect(self._on_done)
        worker.signals.failed.connect(self._on_fail)
        self._workers.append(worker)
        self.thread_pool.start(worker)

    def _on_done(self, info: dict) -> None:
        self._set_busy(False)
        self.progress.setValue(100)
        self.status_lbl.setText(f"✓ 已导入：{info['name']}（{info['entry_count']:,} 笔词条）")
        self._refresh_list()
        self.dictionary_updated.emit()

    def _on_fail(self, err: str) -> None:
        self._set_busy(False)
        self.status_lbl.setText(f"失败：{err}")
        QMessageBox.warning(self, "词典处理失败", err)

    def _delete_selected(self) -> None:
        item = self.dict_list.currentItem()
        if not item:
            return
        dict_id = item.data(Qt.ItemDataRole.UserRole)
        self.dictionary.delete_dictionary(int(dict_id))
        self._refresh_list()
        self.dictionary_updated.emit()
        self.status_lbl.setText("已移除选取的词典。")


class DifficultyGuideDialog(QDialog):
    """原攻略（galgame.dev/topic/639）生肉 Galgame 难度分级与避雷作参考指南。"""

    def __init__(self, theme_name: str = "sakura", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("🗺️ 生肉 Galgame 难度分级与避雷指南")
        self.resize(680, 560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)

        p = get_palette(theme_name)
        browser = QTextBrowser()
        apply_soft_bold_document(browser)
        browser.setOpenExternalLinks(True)
        guide = load_difficulty_guide()

        parts = [
            f'<h2 style="color:{p.accent_pink};">🌸 生肉 Galgame 由易到难进阶路线</h2>',
            f'<p style="color:{p.text_secondary};">整理自 galgame.dev/topic/639：<b>兴趣优先 → 理解意思 → 由易到难 → 登楼撤梯 → 每日打开 FSRS 刷 Anki</b>。</p>',
        ]

        for tier in guide.get("tiers", []):
            parts.append(
                f'<div style="background:{p.bg_input}; border-left:4px solid {p.accent_pink}; padding:10px 14px; border-radius:10px; margin:9px 0;">'
                f'<h3 style="margin:0 0 4px 0; color:{p.text_primary};">{html.escape(tier["level"])} '
                f'<span style="font-size:12px; color:{p.accent_lilac};">（建议阶段：{html.escape(tier["recommended_stage"])}）</span></h3>'
                f'<p style="margin:3px 0 6px 0; color:{p.text_secondary};">{html.escape(tier["summary"])}</p>'
            )
            for entry in tier.get("entries", []):
                titles = " / ".join(html.escape(t) for t in entry.get("titles", []))
                parts.append(
                    f'<p style="margin:5px 0;"><b>{html.escape(entry["creator"])}</b>：{titles}<br>'
                    f'<span style="color:{p.text_muted};">{html.escape(entry["notes"])}</span></p>'
                )
            parts.append("</div>")

        parts.append('<h2 style="color:#ef4444; margin-top:16px;">⚠ 新手避雷作（坐牢三幻神）</h2>')
        for trap in guide.get("avoid_for_beginners", []):
            titles = " / ".join(html.escape(t) for t in trap.get("titles", []))
            parts.append(
                f'<div style="background:{p.pill_warn_bg}; border-left:4px solid #ef4444; padding:10px 14px; border-radius:10px; margin:8px 0;">'
                f'<b>{html.escape(trap["creator"])}</b>（{titles}）<br>'
                f'<span style="color:{p.text_secondary};">{html.escape(trap["reason"])}</span></div>'
            )

        browser.setHtml("".join(parts))
        layout.addWidget(browser, 1)

        row = QHBoxLayout()
        row.addStretch()
        btn = QPushButton("关闭")
        btn.clicked.connect(self.accept)
        row.addWidget(btn)
        layout.addLayout(row)


class AnkiUnifyDialog(QDialog):
    """既有 Anki 卡片一键安全整理统一窗口（干跑扫描 → 无损归并 → 补简体中文 → 安全去重）。"""

    unify_completed = Signal(object)  # UnifyExecutionResult
    _progress_signal = Signal(int, int, str)

    def __init__(
        self,
        anki: AnkiConnectClient,
        dictionary: DictionaryEngine,
        grammar: OfflineGrammarEngine,
        thread_pool: QThreadPool,
        *,
        target_deck: str = "Galgame日语",
        note_type: str = NOTE_TYPE_NAME,
        legacy_deck_aliases: tuple[str, ...] = ("Galgame日語",),
        theme_name: str = "sakura",
        auto_scan: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("整理统一 Anki 卡片（100% 保留 FSRS 复习历史）")
        self.resize(650, 560)
        self.anki = anki
        self.dictionary = dictionary
        self.grammar = grammar
        self.thread_pool = thread_pool
        self.theme_name = theme_name
        self.unifier = AnkiUnifier(
            anki,
            dictionary,
            grammar,
            target_deck=target_deck,
            note_type=note_type,
            legacy_deck_aliases=legacy_deck_aliases,
        )
        self._workers: list[object] = []
        self._last_report: UnifyPlanReport | None = None
        self._progress_signal.connect(self._on_progress)

        self._build_ui()
        if auto_scan:
            self.start_scan()

    def _build_ui(self) -> None:
        p = get_palette(self.theme_name)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        header = QLabel("既有 Anki 卡片一键整理统一")
        header.setStyleSheet(f"font-size:16px; font-weight:500; color:{p.text_primary};")
        layout.addWidget(header)

        subtitle = QLabel(
            "全程仅更新牌组归属与中文释义／解说字段，绝不改动日语原句、原声、截图与 FSRS 复习进度。"
        )
        subtitle.setObjectName("MutedLabel")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        # 2×3 扫描统计卡片区
        grid_wrap = QFrame()
        grid_wrap.setObjectName("CardPanel")
        grid = QGridLayout(grid_wrap)
        grid.setContentsMargins(12, 12, 12, 12)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)

        self._metric_values: dict[str, QLabel] = {}
        self._metric_subs: dict[str, QLabel] = {}
        cards_spec = [
            ("merge", "牌组无损归并", "旧牌组 → 主牌组"),
            ("en_only", "纯英 / 空释义补中文", "自动补全简体中文并缓存"),
            ("fallback", "清除冗余备援标注", "移除「（日英备援）」等"),
            ("trad", "中文字段统一简中", "严格保护日语原句汉字"),
            ("backfill", "补齐用法与音调图", "WordUsage / PitchGraph"),
            ("dups", "完全重复卡片组", "优先保留复习最丰富那张"),
        ]
        for idx, (key, title_txt, sub_txt) in enumerate(cards_spec):
            box = QFrame()
            box.setStyleSheet(
                f"QFrame {{ background:{p.bg_input}; border:1px solid {p.border}; border-radius:9px; }}"
            )
            bl = QVBoxLayout(box)
            bl.setContentsMargins(11, 9, 11, 9)
            bl.setSpacing(2)
            t_lbl = QLabel(title_txt)
            t_lbl.setStyleSheet(f"font-size:11.5px; color:{p.text_secondary}; background:transparent; border:none;")
            v_lbl = QLabel("—")
            v_lbl.setStyleSheet(f"font-size:18px; font-weight:500; color:{p.text_primary}; background:transparent; border:none;")
            s_lbl = QLabel(sub_txt)
            s_lbl.setStyleSheet(f"font-size:10.5px; color:{p.text_muted}; background:transparent; border:none;")
            bl.addWidget(t_lbl)
            bl.addWidget(v_lbl)
            bl.addWidget(s_lbl)
            self._metric_values[key] = v_lbl
            self._metric_subs[key] = s_lbl
            grid.addWidget(box, idx // 3, idx % 3)

        layout.addWidget(grid_wrap)

        # 详细扫描摘要与安全选项
        opt_panel = QFrame()
        opt_panel.setObjectName("CardPanel")
        ol = QVBoxLayout(opt_panel)
        ol.setContentsMargins(12, 10, 12, 10)
        ol.setSpacing(7)

        self.summary_label = QLabel("正在只读扫描 Anki 牌组，请稍候…")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(f"font-size:12.5px; color:{p.text_primary};")
        ol.addWidget(self.summary_label)

        self.translate_checkbox = QCheckBox("自动为纯英文或空释义卡片补全简体中文（译文永久写入本地词库缓存）")
        self.translate_checkbox.setChecked(True)
        ol.addWidget(self.translate_checkbox)

        self.dedup_checkbox = QCheckBox("安全去重完全重复的卡片（同一词＋同一句，保留复习记录更丰富的那张）")
        self.dedup_checkbox.setChecked(True)
        ol.addWidget(self.dedup_checkbox)

        self.dup_preview = QLabel("")
        self.dup_preview.setWordWrap(True)
        self.dup_preview.setStyleSheet(f"font-size:11.5px; color:{p.text_muted};")
        self.dup_preview.hide()
        ol.addWidget(self.dup_preview)

        layout.addWidget(opt_panel)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress)

        self.status_label = QLabel("就绪")
        self.status_label.setObjectName("MutedLabel")
        layout.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        self.rescan_btn = QPushButton("重新扫描")
        self.rescan_btn.clicked.connect(self.start_scan)
        btn_row.addWidget(self.rescan_btn)
        btn_row.addStretch()

        self.run_btn = QPushButton("一键安全整理")
        self.run_btn.setObjectName("PrimaryBtn")
        self.run_btn.setEnabled(False)
        self.run_btn.clicked.connect(self.start_unify)
        btn_row.addWidget(self.run_btn)

        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.close_btn)
        layout.addLayout(btn_row)

    def _set_busy(self, busy: bool) -> None:
        self.rescan_btn.setEnabled(not busy)
        self.run_btn.setEnabled((not busy) and (self._last_report is not None) and (self._last_report.total_notes > 0))
        self.dedup_checkbox.setEnabled(not busy)
        self.translate_checkbox.setEnabled(not busy)

    def start_scan(self) -> None:
        self._set_busy(True)
        self.progress.setRange(0, 0)
        self.status_label.setText("正在只读扫描 Anki 牌组…")
        worker = FunctionWorker(self.unifier.scan)
        worker.signals.finished.connect(self._on_scan_done)
        worker.signals.failed.connect(self._on_worker_failed)
        self._workers.append(worker)
        self.thread_pool.start(worker)

    def apply_report(self, report: UnifyPlanReport) -> None:
        """将扫描报告渲染到 6 格卡片与摘要区（亦可用于单元测试与界面预览）。"""
        self._last_report = report
        p = get_palette(self.theme_name)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)

        self._metric_values["merge"].setText(f"{report.cards_to_move} 张")
        if report.legacy_decks:
            self._metric_subs["merge"].setText(f"{' / '.join(report.legacy_decks)} → {report.target_deck}")
        else:
            self._metric_subs["merge"].setText(f"已全部归并至 {report.target_deck}")

        self._metric_values["en_only"].setText(f"{report.en_only_or_empty_notes} 张")
        self._metric_values["fallback"].setText(f"{report.fallback_tag_notes} 张")
        self._metric_values["trad"].setText(f"{report.trad_cn_notes} 张")
        backfill_total = report.missing_usage_notes + report.missing_pitch_graph_notes
        self._metric_values["backfill"].setText(f"{backfill_total} 项")
        self._metric_subs["backfill"].setText(
            f"缺用法 {report.missing_usage_notes} · 缺音调图 {report.missing_pitch_graph_notes}"
        )
        dup_del_cnt = sum(len(g.delete_note_ids) for g in report.duplicate_groups)
        self._metric_values["dups"].setText(f"{len(report.duplicate_groups)} 组")
        self._metric_subs["dups"].setText(
            f"可安全清理 {dup_del_cnt} 张重复卡" if dup_del_cnt else "无完全重复卡片"
        )

        # 对需处理的数字用主题柔粉高亮，已清零用护眼绿
        for key, count in (
            ("merge", report.cards_to_move),
            ("en_only", report.en_only_or_empty_notes),
            ("fallback", report.fallback_tag_notes),
            ("trad", report.trad_cn_notes),
            ("backfill", backfill_total),
            ("dups", len(report.duplicate_groups)),
        ):
            fg = p.accent_pink if count > 0 else p.pill_ok_fg
            self._metric_values[key].setStyleSheet(
                f"font-size:18px; font-weight:500; color:{fg}; background:transparent; border:none;"
            )

        need_work = any(
            (
                report.cards_to_move,
                report.en_only_or_empty_notes,
                report.fallback_tag_notes,
                report.trad_cn_notes,
                backfill_total,
                len(report.duplicate_groups),
                report.wty_junk_notes,
            )
        )
        if report.total_notes == 0:
            self.summary_label.setText(f"未在「{report.target_deck}」找到可整理的卡片，请确认 Anki 已打开。")
        elif need_work:
            self.summary_label.setText(
                f"共扫描 {report.total_notes} 张卡片，检测到可一键规范化的项目。"
                "点击右下角「一键安全整理」即可无损同步最新护眼简中模板并完成整理。"
            )
        else:
            self.summary_label.setText(
                f"太棒了！{report.total_notes} 张卡片已全部处于统一简体中文、无冗余标注与零重复的健康状态。"
            )

        if report.duplicate_groups:
            sample = "、".join(g.target_word for g in report.duplicate_groups[:8])
            more = f" 等 {len(report.duplicate_groups)} 组" if len(report.duplicate_groups) > 8 else ""
            self.dup_preview.setText(f"检测到的重复词条：{sample}{more}")
            self.dup_preview.show()
        else:
            self.dup_preview.hide()

        self._set_busy(False)
        self.status_label.setText(f"扫描完成：共 {report.total_notes} 张卡片")

    def _on_scan_done(self, report: UnifyPlanReport) -> None:
        self.apply_report(report)

    def start_unify(self) -> None:
        if self._last_report is None:
            return
        self._set_busy(True)
        self.progress.setRange(0, max(1, self._last_report.total_notes))
        self.progress.setValue(0)
        self.status_label.setText("正在执行安全整理，请勿关闭 Anki…")

        report = self._last_report
        dedup = self.dedup_checkbox.isChecked()
        translate_en = self.translate_checkbox.isChecked()

        def _run() -> UnifyExecutionResult:
            return self.unifier.execute(
                report,
                deduplicate=dedup,
                translate_en=translate_en,
                progress_cb=lambda cur, tot, msg: self._progress_signal.emit(cur, tot, msg),
            )

        worker = FunctionWorker(_run)
        worker.signals.finished.connect(self._on_unify_done)
        worker.signals.failed.connect(self._on_worker_failed)
        self._workers.append(worker)
        self.thread_pool.start(worker)

    def _on_progress(self, current: int, total: int, message: str) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(current)
        self.status_label.setText(message)

    def _on_unify_done(self, result: UnifyExecutionResult) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        parts = [f"更新 {result.updated_notes} 张卡"]
        if result.moved_cards:
            parts.append(f"归并 {result.moved_cards} 张旧牌组卡")
        if result.translated_en_notes:
            parts.append(f"补译中文 {result.translated_en_notes} 张")
        if result.stripped_fallback_notes:
            parts.append(f"去除备援标注 {result.stripped_fallback_notes} 张")
        if result.backfilled_usage_notes or result.backfilled_pitch_notes:
            parts.append(f"补齐用法 {result.backfilled_usage_notes} / 音调图 {result.backfilled_pitch_notes}")
        if result.deleted_duplicates:
            parts.append(f"安全去重 {result.deleted_duplicates} 张")
        self.status_label.setText("✓ 整理完成：" + "，".join(parts))
        self.unify_completed.emit(result)
        self.start_scan()

    def _on_worker_failed(self, err: str) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self._set_busy(False)
        self.status_label.setText(f"无法连接 Anki 或整理失败：{err}")
        self.summary_label.setText("请先确认桌面版 Anki 已启动且 AnkiConnect 插件正常在线，再点击「重新扫描」。")
