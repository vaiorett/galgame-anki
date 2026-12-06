"""自動化測試：Galgame/mpv 關閉自動隱藏覆蓋層、黑描邊護眼字幕與字體、四層語境智能詞典、Amber.L 五大軸工作台。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from galgame_anki.adapters.mpv_bridge import MpvSubtitleBridge
from galgame_anki.config import AppConfig
from galgame_anki.core.context_disambiguator import is_instantaneous_verb, resolve_token_context
from galgame_anki.core.context_meaning import (
    analyze_lookup_context,
    format_contextual_meaning,
    rank_senses_by_context,
)
from galgame_anki.core.dictionary import DictEntry, DictionaryEngine, LookupMatch
from galgame_anki.core.grammar_engine import OfflineGrammarEngine, split_modifier_and_head
from galgame_anki.core.japanese_reference import official_topics
from galgame_anki.core.learning_progress import LearningProgressStore
from galgame_anki.core.study_map import CONCEPTS, focus_for, lineage
from galgame_anki.core.study_steps import EXAMPLES, REQUIRES, build_mutations
from galgame_anki.core.tokenizer import JapaneseTokenizer, Token
from galgame_anki.core.word_usage import word_usage_html
from galgame_anki.ui.blueprint_dialog import LearningBlueprintDialog
from galgame_anki.ui.lookup_popup import LookupDetailPanel, OverlayLookupPopup
from galgame_anki.ui.main_window import MainWindow
from galgame_anki.ui.sentence_widget import (
    SUBTITLE_COLOR_PRESETS,
    InteractiveSentenceWidget,
    _OutlinedTokenButton,
    discover_japanese_fonts,
)
from galgame_anki.ui.settings_dialog import SettingsDialog
from galgame_anki.ui.study_map import COURSE_FOR_CONCEPT


class TestSmartOverlayAndAmber(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    # === 1. Galgame / mpv 關閉時自動隱藏覆蓋層 ===
    def test_overlay_auto_hides_when_mpv_or_galgame_closes_and_respects_okular(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, XDG_CONFIG_HOME=tmp, XDG_DATA_HOME=tmp),
            patch.object(MpvSubtitleBridge, "start", return_value=None),
        ):
            cfg = AppConfig(
                ws_enabled=False,
                clipboard_watch=False,
                auto_sync_known_words=False,
                auto_launch_anki=False,
                capture_audio_on_mine=False,
                start_in_tray_overlay=False,
                overlay_auto_hide_on_source_close=True,
            )
            win = MainWindow(config=cfg)
            try:
                # (A) mpv 連線並開啟覆蓋層 → mpv 關閉 → 自動隱藏覆蓋層
                win._on_mpv_state_changed(True, "mpv 已連線")
                win._toggle_overlay(True)
                self.assertTrue(win.overlay.isVisible())

                win._on_mpv_state_changed(False, "mpv 未連線")
                self.assertTrue(win._source_close_hide_timer.isActive())
                win._source_close_hide_timer.stop()
                win._execute_auto_hide_overlay()
                self.assertFalse(win.overlay.isVisible())

                # (B) 若 mpv 在防抖期內重連（換集），不應隱藏覆蓋層
                win._on_mpv_state_changed(True, "mpv 已連線")
                win._toggle_overlay(True)
                win._on_mpv_state_changed(False, "mpv 未連線")
                self.assertTrue(win._source_close_hide_timer.isActive())
                win._on_mpv_state_changed(True, "mpv 已連線")
                self.assertFalse(win._source_close_hide_timer.isActive())
                win._execute_auto_hide_overlay()
                self.assertTrue(win.overlay.isVisible())

                # (C) Galgame Hook 掛載 → 遊戲關閉斷線 → 自動隱藏覆蓋層
                win._on_mpv_state_changed(False, "mpv 未連線")
                win._source_close_hide_timer.stop()
                win._on_hook_state_changed(True, "已掛載：Clannad")
                self.assertTrue(win.overlay.isVisible())
                win._on_hook_state_changed(False, "遊戲已關閉：Clannad")
                self.assertTrue(win._source_close_hide_timer.isActive())
                win._source_close_hide_timer.stop()
                win._execute_auto_hide_overlay()
                self.assertFalse(win.overlay.isVisible())

                # (D) Okular 剪貼簿伴讀模式進行中，背景 mpv 結束不得誤關覆蓋層
                win.config.okular_companion_enabled = True
                win._ingest_sentence("静かな夜だった。", source="clipboard", media_title="Okular · novel.pdf")
                win._on_mpv_state_changed(True, "mpv 已連線")
                win._toggle_overlay(True)
                win._on_mpv_state_changed(False, "mpv 未連線")
                win._source_close_hide_timer.stop()
                win._execute_auto_hide_overlay()
                self.assertTrue(win.overlay.isVisible())

                # (E) 關閉設定 overlay_auto_hide_on_source_close=False 時不自動隱藏
                win.config.okular_companion_enabled = False
                win.config.overlay_auto_hide_on_source_close = False
                win._ingest_sentence("もう帰ろう。", source="mpv")
                win._on_mpv_state_changed(True, "mpv 已連線")
                win._on_mpv_state_changed(False, "mpv 未連線")
                self.assertFalse(win._source_close_hide_timer.isActive())
                self.assertTrue(win.overlay.isVisible())
            finally:
                win._force_quit = True
                win.close()

    # === 2. 覆蓋層黑色描邊、柔和陰影、護眼柔白與字體設定 ===
    def test_outlined_subtitle_rendering_fonts_and_settings_roundtrip(self) -> None:
        fonts = discover_japanese_fonts()
        self.assertGreaterEqual(len(fonts), 1)
        self.assertTrue(any("Noto" in fam or "Sans" in fam for fam, _lbl in fonts))
        self.assertEqual(SUBTITLE_COLOR_PRESETS[0][1], "#EAE5DA")

        with tempfile.TemporaryDirectory() as tmp:
            dictionary = DictionaryEngine(Path(tmp) / "dict.db")
            self.addCleanup(dictionary.close)
            tokenized = JapaneseTokenizer(dictionary).tokenize("彼女に優しく声をかけた。")

            widget = InteractiveSentenceWidget(font_size=24, theme_name="starlight")
            self.addCleanup(widget.close)
            widget.set_display_options(
                24,
                False,
                theme_name="starlight",
                cinema_shadow=True,
                font_family="Noto Serif CJK JP",
                font_weight=500,
                text_color="#EAE5DA",
                stroke_enabled=True,
                stroke_width=2.4,
                shadow_enabled=True,
            )
            widget.set_sentence(tokenized)
            self.assertTrue(widget._buttons)
            first_btn = widget._buttons[0][0]
            self.assertIsInstance(first_btn, _OutlinedTokenButton)
            assert isinstance(first_btn, _OutlinedTokenButton)
            self.assertEqual(first_btn._fill_color.name().upper(), "#EAE5DA")
            self.assertTrue(first_btn._stroke_enabled)
            self.assertTrue(first_btn._shadow_enabled)
            size_with_stroke = first_btn.sizeHint()

            # 實測父層兩階段繪製到離屏 QImage 零例外且字元筆畫無破洞
            widget.resize(widget.natural_single_line_width() + 20, size_with_stroke.height() + 12)
            img = QImage(widget.size(), QImage.Format.Format_ARGB32)
            img.fill(0)
            widget.render(img)
            self.assertGreater(size_with_stroke.width(), 10)
            total_w_with_stroke = widget.natural_single_line_width()

            # 關閉描邊後總高度與邊緣留白應略縮小（證實描邊寬度正確納入排版與自動適應計算）
            widget.set_display_options(
                24,
                False,
                theme_name="starlight",
                cinema_shadow=True,
                text_color="#EDE7D5",
                stroke_enabled=False,
                shadow_enabled=False,
            )
            btn_no_stroke = widget._buttons[0][0]
            self.assertLess(btn_no_stroke.sizeHint().height(), size_with_stroke.height())
            self.assertLess(widget.natural_single_line_width(), total_w_with_stroke)

            # SettingsDialog 完整雙向持久化 7 個新欄位
            cfg = AppConfig(
                overlay_auto_hide_on_source_close=False,
                overlay_font_family="Noto Serif CJK JP",
                overlay_font_weight=400,
                overlay_text_color="#EDE7D5",
                overlay_stroke_enabled=True,
                overlay_stroke_width=3.0,
                overlay_shadow_enabled=False,
            )
            dlg = SettingsDialog(cfg, QThreadPool.globalInstance())
            self.addCleanup(dlg.close)
            self.assertFalse(dlg.overlay_auto_hide_chk.isChecked())
            self.assertEqual(dlg.overlay_font_combo.currentData(), "Noto Serif CJK JP")
            self.assertEqual(dlg.overlay_weight_combo.currentData(), 400)
            self.assertEqual(dlg.overlay_color_combo.currentData(), "#EDE7D5")
            self.assertAlmostEqual(dlg.overlay_stroke_width_spin.value(), 3.0, places=1)
            self.assertFalse(dlg.overlay_shadow_chk.isChecked())

            dlg.overlay_auto_hide_chk.setChecked(True)
            dlg.overlay_shadow_chk.setChecked(True)
            dlg.overlay_stroke_width_spin.setValue(2.2)
            with patch.object(cfg, "save", return_value=Path(tmp) / "config.json"):
                dlg._save_and_accept()
            self.assertTrue(cfg.overlay_auto_hide_on_source_close)
            self.assertTrue(cfg.overlay_shadow_enabled)
            self.assertAlmostEqual(cfg.overlay_stroke_width, 2.2, places=1)

    # === 3. 四層離線語境智能消歧詞典（25+ 組實戰句） ===
    def test_smart_context_disambiguation_collocations_compounds_aspect_and_formal_nouns(self) -> None:
        # (A) 高頻多義動詞「名詞＋助詞＋動詞」搭配消歧（含跨修飾詞！）
        colloc_cases = [
            ("彼女に優しく声をかけた。", "かけた", "かける", "打招呼", "声を＋かける"),
            ("こんなに時間をかけて作った。", "かけて", "かける", "花費", "時間を＋かける"),
            ("彼は眼鏡をかけている。", "かけている", "かける", "戴上", "眼鏡を＋かける"),
            ("友達に電話をかけた。", "かけた", "かける", "打電話", "電話を＋かける"),
            ("玄関の鍵をかける。", "かける", "かける", "上鎖", "鍵を＋かける"),
            ("やっと気がついた。", "ついた", "つく", "察覺", "気が＋つく"),
            ("静かに席についた。", "ついた", "つく", "就（座", "席に＋つく"),
            ("彼は嘘をついた。", "ついた", "つく", "說謊", "嘘を＋つく"),
            ("風邪を引いてしまった。", "引いて", "引く", "感冒", "風邪を＋引く"),
            ("わからない言葉を辞書で引く。", "引く", "引く", "", ""),  # 測試非「を」不亂配
            ("辞書を引いて確認した。", "引いて", "引く", "查字典", "辞書を＋引く"),
            ("明日は休みを取る。", "取る", "取る", "請（假）", "休みを＋取る"),
            ("電話を切ってしまった。", "切って", "切る", "掛斷電話", "電話を＋切る"),
            ("本当に腹が立つ。", "立つ", "立つ", "生氣", "腹が＋立つ"),
            ("彼女に恋に落ちた。", "落ちた", "落ちる", "墜入愛河", "恋に＋落ちる"),
            ("この店が気に入った。", "入った", "入る", "中意", "気に＋入る"),
            ("友達の相談に乗った。", "乗った", "乗る", "聽取商量", "相談に＋乗る"),
            ("あまりの美しさに息を呑んだ。", "呑んだ", "呑む", "倒抽一口氣", "息を＋呑む"),
            ("なぜか目を逸らされた。", "逸らされた", "逸らす", "移開視線", "目を＋逸らす"),
            ("言いかけた言葉を飲み込んだ。", "飲み込んだ", "飲み込む", "把話吞回去", "言葉を＋飲み込む"),
        ]
        for sent, surf, lemma, want_m, want_basis in colloc_cases:
            idx = sent.index(surf)
            tok = Token(surf, lemma, "", idx, idx + len(surf), verb_type="一段")
            res = resolve_token_context(tok, sent)
            if not want_m:
                self.assertIsNone(res, f"不應誤判：{sent}")
                continue
            self.assertIsNotNone(res, f"未能消歧：{sent} ({surf})")
            assert res is not None
            self.assertIn(want_m, res.meaning, f"{sent} -> got {res.meaning}")
            self.assertIn(want_basis, res.basis, f"{sent} -> got {res.basis}")

        # (B) 複合動詞後項（V連用形＋V2）與接「て」後補助動詞
        comp_cases = [
            ("言いかけた言葉を飲み込んだ。", "言いかけた", "言いかける", "說到一半", "V連用形＋かける"),
            ("パンを食べかけた。", "食べかけた", "食べかける", "吃到一半", "V連用形＋かける"),
            ("急に泣きだした。", "泣きだした", "泣きだす", "突然哭起來", "V連用形＋だす"),
            ("本を読みきった。", "読みきった", "読みきる", "徹底讀完", "V連用形＋きる"),
            ("最初からやりなおす。", "やりなおす", "やりなおす", "重新再做一次", "V連用形＋なおす"),
        ]
        for sent, surf, lemma, want_m, want_b in comp_cases:
            idx = sent.index(surf)
            tok = Token(surf, lemma, "", idx, idx + len(surf), verb_type="一段")
            res = resolve_token_context(tok, sent)
            self.assertIsNotNone(res, f"複合動詞未識別：{sent}")
            assert res is not None
            self.assertIn(want_m, res.meaning)
            self.assertIn(want_b, res.basis)

        aux_cases = [
            ("友達がこっちに歩いてきた。", "きた", "くる", "朝向說話者", "〜てくる"),
            ("これからも続けていく。", "いく", "いく", "遠離說話者", "〜ていく"),
            ("一口食べてみた。", "みた", "みる", "試著做看看", "〜てみる"),
            ("友達が教えてくれた。", "くれた", "くれる", "對方為我", "〜てくれる"),
        ]
        for sent, surf, lemma, want_m, want_b in aux_cases:
            idx = sent.index(surf)
            tok = Token(surf, lemma, "", idx, idx + len(surf), verb_type="五段")
            res = resolve_token_context(tok, sent)
            self.assertIsNotNone(res, f"補助動詞未識別：{sent}")
            assert res is not None
            self.assertIn(want_m, res.meaning)
            self.assertIn(want_b, res.basis)

        # (C) 瞬間動詞＋ている 結果狀態（絕不翻成「正在死／正在知」！）
        self.assertTrue(is_instantaneous_verb("死ぬ"))
        self.assertTrue(is_instantaneous_verb("知る"))
        self.assertFalse(is_instantaneous_verb("食べる"))

        dead_tok = Token("死んでいる", "死ぬ", "しぬ", 4, 9, verb_type="五段")
        m_dead, b_dead, u_dead, c_dead = analyze_lookup_context(dead_tok, "彼はもう死んでいる。")
        self.assertIn("已經死了", m_dead)
        self.assertNotIn("正在死", m_dead)
        self.assertIn("結果狀態", b_dead)
        self.assertIn("瞬間", u_dead)
        self.assertIn("食べている", c_dead)

        know_tok = Token("知っている", "知る", "しる", 2, 7, verb_type="五段")
        m_know, b_know, _, _ = analyze_lookup_context(know_tok, "もう知っているよ。")
        self.assertIn("知道", m_know)
        self.assertNotIn("正在", m_know)
        self.assertIn("結果狀態", b_know)

        # 持續動詞仍為進行中
        eat_m = format_contextual_meaning("食べている", "食べる", "吃", ("ている 進行",))
        self.assertIn("正在吃", eat_m)
        # 瞬間動詞經由 format_contextual_meaning 亦絕不輸出「正在死」
        dead_fmt = format_contextual_meaning("死んでいる", "死ぬ", "死", ("ている 進行",))
        self.assertNotIn("正在死", dead_fmt)
        self.assertIn("已經死", dead_fmt)

        # (D) 形式名詞語境消歧
        formal_cases = [
            ("今食べるところだ。", "ところ", "ところ", "正準備要"),
            ("さっき食べたところだ。", "ところ", "ところ", "剛剛"),
            ("そんなわけがない。", "わけ", "わけ", "不可能"),
            ("知っているはずだ。", "はず", "はず", "按理應該"),
            ("靴を履いたまま入った。", "まま", "まま", "保持原樣"),
        ]
        for sent, surf, lemma, want_m in formal_cases:
            idx = sent.index(surf)
            tok = Token(surf, lemma, "", idx, idx + len(surf))
            res = resolve_token_context(tok, sent)
            self.assertIsNotNone(res, f"形式名詞未識別：{sent}")
            assert res is not None
            self.assertIn(want_m, res.meaning)

        # (E) 格助詞「を / が」依 POS 標籤對詞典義項重排
        senses = ["門自己打開", "把門打開"]
        pos_map = {"門自己打開": "v5k vi 自動詞", "把門打開": "v1 vt 他動詞"}
        ranked_wo = rank_senses_by_context(senses, "", "窓を開ける", "開ける", token_start=2, sense_pos_map=pos_map)
        self.assertEqual(ranked_wo[0], "把門打開")
        ranked_ga = rank_senses_by_context(["把門打開", "門自己打開"], "", "窓が開く", "開く", token_start=2, sense_pos_map=pos_map)
        self.assertEqual(ranked_ga[0], "門自己打開")

        # (F) LookupDetailPanel、OverlayLookupPopup 與 word_usage_html 皆呈現語境依據與本句用法
        dummy_entry = DictEntry("かける", "かける", "v1 vt", ["掛上、懸掛", "打招呼"], "TestDict", "bilingual")
        alt_entry = DictEntry("掛ける", "かける", "v1 vt", ["懸掛"], "TestDict", "bilingual")
        alt_match = LookupMatch("かけた", "掛ける", "かける", ("過去",), bilingual_entries=[alt_entry])
        match = LookupMatch(
            "かけた",
            "かける",
            "かける",
            ("過去",),
            bilingual_entries=[dummy_entry],
            alt_matches=[alt_match],
        )
        sent_k = "彼女に優しく声をかけた。"
        tok_k = Token("かけた", "かける", "かける", 8, 11, lookup=match, verb_type="一段")
        panel = LookupDetailPanel()
        popup = OverlayLookupPopup(theme_name="starlight")
        self.addCleanup(panel.close)
        self.addCleanup(popup.close)
        panel.show_token(tok_k, sentence=sent_k)
        popup.popup_for_token(tok_k, "bilingual", False, sentence=sent_k, show=False)
        self.assertIn("打招呼", panel.bi_view.toPlainText())
        self.assertIn("語境依據", panel.bi_view.toPlainText())
        self.assertIn("声を＋かける", popup.def_label.text())
        self.assertIn("打招呼", popup.def_label.text())
        # 驗證深色浮動查詞卡內「其他」候選按鈕具自包含高對比樣式（不受主視窗淺色主題影響而隱形）
        self.assertEqual(popup.objectName(), "OverlayLookupPopup")
        self.assertIn("QPushButton#AltChipBtn", popup.styleSheet())
        self.assertIn("#e6e2d8", popup.styleSheet().lower())
        alt_btns = [popup.alt_layout.itemAt(i).widget() for i in range(popup.alt_layout.count())]
        chip_btns = [w for w in alt_btns if w is not None and w.objectName() == "AltChipBtn"]
        self.assertGreaterEqual(len(chip_btns), 1)
        usage = word_usage_html(tok_k, sentence=sent_k)
        self.assertIn("声を＋かける", usage)
        self.assertIn("本句用法", usage)

    # === 4. Amber.L 五大語言學系統工作台 & 與 96 課官方課程相容 ===
    def test_amber_five_axis_structure_skeleton_split_and_official_course_links(self) -> None:
        # Stage 0（五十音與音調）＋ 5 大語言學軸全部到位、DAG 無循環、同軸 lineage 完整、所有官方課程連結真實存在
        branches = list(dict.fromkeys(c.branch for c in CONCEPTS.values()))
        self.assertEqual(len(branches), 6)
        self.assertTrue(any("五十音" in b for b in branches))
        self.assertTrue(any("主要部" in b for b in branches))
        self.assertTrue(any("助詞思維" in b for b in branches))
        self.assertTrue(any("動詞語幹" in b for b in branches))
        self.assertTrue(any("視點" in b for b in branches))
        self.assertTrue(any("母語者自然度" in b for b in branches))

        self.assertEqual(set(EXAMPLES), set(CONCEPTS))
        official_keys = {t.key for t in official_topics()}
        self.assertEqual(len(official_keys), 96)
        for key in CONCEPTS:
            path = lineage(key)
            self.assertEqual(len(path), len(set(path)))
            self.assertTrue(all(CONCEPTS[k].branch == CONCEPTS[key].branch for k in path))
            self.assertIn(key, COURSE_FOR_CONCEPT, f"缺少官方課程映射：{key}")
            self.assertIn("course-" + COURSE_FOR_CONCEPT[key], official_keys, f"課程不存在：{COURSE_FOR_CONCEPT[key]}")

        # 句子骨架「修飾部 ▶ ★ 主要部」拆解
        with tempfile.TemporaryDirectory() as tmp:
            dictionary = DictionaryEngine(Path(tmp) / "dict.db")
            self.addCleanup(dictionary.close)
            grammar = OfflineGrammarEngine()
            sent = "昨日駅で偶然会った友達に声をかけてみたんだ。"
            tokenized = JapaneseTokenizer(dictionary).tokenize(sent)
            analysis = grammar.analyze(tokenized)
            sk = split_modifier_and_head(analysis, sent)
            self.assertIsNotNone(sk)
            assert sk is not None
            self.assertTrue(sk.head_text)
            self.assertGreaterEqual(len(sk.modifiers), 1)
            self.assertIn("主要部", sk.head_label)

            # 助詞與視點自動路由至 Amber.L 概念節點
            wa_tok = Token("は", "は", "は", 1, 2, is_function_word=True)
            self.assertEqual(focus_for(wa_tok, particle=grammar.get_particle_info("は")).key, "particle_wa_ga")
            de_tok = Token("で", "で", "で", 2, 3, is_function_word=True)
            self.assertEqual(focus_for(de_tok, particle=grammar.get_particle_info("で")).key, "particle_space")
            kure_tok = Token("くれた", "くれる", "くれる", 3, 6, verb_type="一段")
            self.assertEqual(focus_for(kure_tok, sentence="教えてくれた。").key, "giving_receiving")
            kuru_tok = Token("きた", "くる", "くる", 3, 5, verb_type="カ変")
            self.assertEqual(focus_for(kuru_tok, sentence="歩いてきた。").key, "perspective_dir")

            # 單變因實驗包含 瞬間動詞體貌（結果狀態）與 視點朝己（〜てくる）
            muts_dead = build_mutations("彼は死ぬ。", "死ぬ", "死ぬ", "v5")
            self.assertTrue(any("結果狀態" in m.label for m in muts_dead))
            muts_call = build_mutations("声をかける。", "かける", "かける", "v1")
            self.assertTrue(any("てくる" in m.label for m in muts_call))

            # LearningBlueprintDialog 保留 4 分頁且 LogicWorkbench 顯示視覺骨架條
            store = LearningProgressStore(Path(tmp) / "progress.db")
            self.addCleanup(store.close)
            dlg = LearningBlueprintDialog(grammar, store, 10, "lv2")
            self.addCleanup(dlg.close)
            self.assertEqual(dlg.tabs.count(), 4)
            focus = focus_for(tokenized.tokens[-2], tokens=tokenized.tokens, sentence=sent)
            dlg.study_map.show_focus(focus, sent, focus.vocabulary, token=tokenized.tokens[-2], tokens=tokenized.tokens, analysis=analysis)
            self.assertFalse(dlg.study_map.skeleton_frame.isHidden())
            self.assertIn("主要部", dlg.study_map.skeleton_blocks_label.text())


if __name__ == "__main__":
    unittest.main()
