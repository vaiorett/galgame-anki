"""英文视频沉浸 + 英日联动学习全面回归测试。"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("GALANKI_DISABLE_ONLINE_TRANSLATE", "1")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QPushButton

from galgame_anki.adapters.mpv_bridge import MpvSubtitleEvent, _subtitle_snapshot
from galgame_anki.config import AppConfig
from galgame_anki.core.dictionary import DictionaryEngine
from galgame_anki.core.english_bridge import (
    detect_sentence_language,
    lemmatize_english_candidates,
)
from galgame_anki.core.grammar_engine import OfflineGrammarEngine, build_web_ai_prompt
from galgame_anki.core.tokenizer import JapaneseTokenizer
from galgame_anki.ui.lookup_popup import LookupDetailPanel, OverlayLookupPopup
from galgame_anki.ui.main_window import MainWindow
from galgame_anki.ui.settings_dialog import SettingsDialog

_APP = QApplication.instance() or QApplication([])


def _seed_sample_jmdict(db_path: Path) -> DictionaryEngine:
    """构造含 JMdict + wty-ja-zh + Kanjium Pitch + JPDB 词频的最小本地词典库。"""
    eng = DictionaryEngine(db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO dictionaries (name, kind, priority, enabled, entry_count) VALUES (?, ?, ?, 1, ?)",
            ("JMdict", "bilingual", 20, 4),
        )
        jmdict_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO dictionaries (name, kind, priority, enabled, entry_count) VALUES (?, ?, ?, 1, ?)",
            ("wty-ja-zh", "bilingual", 10, 3),
        )
        zh_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        conn.execute(
            "INSERT INTO dictionaries (name, kind, priority, enabled, entry_count) VALUES (?, ?, ?, 1, ?)",
            ("Kanjium Pitch", "meta", 40, 2),
        )
        pitch_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO dictionaries (name, kind, priority, enabled, entry_count) VALUES (?, ?, ?, 1, ?)",
            ("JPDB", "meta", 45, 3),
        )
        jpdb_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        conn.executemany(
            "INSERT INTO terms (dict_id, term, reading, pos, glosses_json, score) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (jmdict_id, "守る", "まもる", "v5r", '["to protect; to guard; to defend", "to keep (a promise)"]', 100),
                (jmdict_id, "世界", "せかい", "n", '["the world; society; the universe"]', 100),
                (jmdict_id, "冒険", "ぼうけん", "n", '["adventure; venture"]', 100),
                (jmdict_id, "サンクチュアリ", "サンクチュアリ", "n", '["sanctuary; sacred place"]', 80),
                (zh_id, "守る", "まもる", "v5r", '["保护；守护；遵守"]', 100),
                (zh_id, "世界", "せかい", "n", '["世界；社会"]', 100),
                (zh_id, "冒険", "ぼうけん", "n", '["冒险；探险"]', 100),
            ],
        )
        conn.executemany(
            "INSERT INTO term_meta (dict_id, term, reading, mode, data_json) VALUES (?, ?, ?, ?, ?)",
            [
                (pitch_id, "守る", "まもる", "pitch", '{"pitches": [{"position": 2}]}'),
                (pitch_id, "世界", "せかい", "pitch", '{"pitches": [{"position": 1}]}'),
                (jpdb_id, "守る", "まもる", "freq", '{"frequency": 820}'),
                (jpdb_id, "世界", "せかい", "freq", '{"frequency": 210}'),
                (jpdb_id, "冒険", "ぼうけん", "freq", '{"frequency": 2600}'),
            ],
        )
        conn.commit()
    finally:
        conn.close()
    return eng


class TestEnglishJapaneseBridgeCore(unittest.TestCase):
    def test_detect_sentence_language(self) -> None:
        self.assertEqual(detect_sentence_language("We have to protect this world."), "en")
        self.assertEqual(detect_sentence_language("Don't be so naive, figure it out!"), "en")
        self.assertEqual(detect_sentence_language("外の世界を知りたいという想いは、募る一方だ"), "ja")
        self.assertEqual(detect_sentence_language("OK、すぐ行くよ！RPGゲームみたいだね"), "ja")
        self.assertEqual(detect_sentence_language("12345"), "ja")

    def test_lemmatize_english_candidates(self) -> None:
        cands = dict(lemmatize_english_candidates("went"))
        self.assertIn("go", cands)
        cands_ing = dict(lemmatize_english_candidates("protecting"))
        self.assertIn("protect", cands_ing)
        cands_ied = dict(lemmatize_english_candidates("carried"))
        self.assertIn("carry", cands_ied)
        cands_poss = dict(lemmatize_english_candidates("world's"))
        self.assertIn("world", cands_poss)

    def test_tokenization_preserves_spaces_and_1t_case_insensitive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            tok_engine = JapaneseTokenizer(eng)
            raw = "We'll protect this fragile world!"
            sent = tok_engine.tokenize(raw, known_words={"world", "PROTECT"})
            self.assertEqual(sent.language, "en")
            self.assertEqual("".join(t.surface for t in sent.tokens), raw)

            by_surface = {t.surface: t for t in sent.tokens}
            self.assertTrue(by_surface["We'll"].is_function_word)
            self.assertTrue(by_surface["protect"].is_known)
            self.assertTrue(by_surface["world"].is_known)
            self.assertFalse(by_surface["fragile"].is_known)
            self.assertTrue(sent.is_1t_sentence)
            self.assertEqual(sent.unknown_count, 1)
            self.assertTrue(by_surface["fragile"].is_1t_candidate)
            eng.close()

    def test_curated_bridge_wasei_eigo_and_reverse_index_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            # 1) 精选词库 + 和制英语辨析提醒
            m_naive = eng.lookup_english("naive")
            self.assertIsNotNone(m_naive)
            br_naive = m_naive.english_bridge
            self.assertIsNotNone(br_naive)
            self.assertIn("天真", br_naive.zh_gloss)
            self.assertIn("ナイーブ", br_naive.katakana_note)
            self.assertTrue(any(it.term == "世間知らず" for it in br_naive.ja_links))

            # 2) 本地 JMdict 倒排索引 + 熟词 ✓ 置顶
            eng.english_bridge.ensure_reverse_index_ready(async_if_large=False)
            m_adv = eng.lookup_english("sanctuary", known_words={"サンクチュアリ"})
            self.assertIsNotNone(m_adv)
            self.assertIsNotNone(m_adv.english_bridge)
            self.assertEqual(m_adv.english_bridge.ja_links[0].term, "サンクチュアリ")
            self.assertTrue(m_adv.english_bridge.ja_links[0].is_known)

            # 3) 本地 en_gloss_cache 持久化复用
            eng.english_bridge.save_cached_en_entry(
                "serendipity",
                zh_gloss="意外发现珍宝的运气；机缘巧合",
                ja_links=[{"term": "偶然の幸運", "reading": "ぐうぜんのこううん", "zh_gloss": "意外的好运"}],
            )
            m_cache = eng.lookup_english("serendipity")
            self.assertIsNotNone(m_cache)
            self.assertIn("机缘巧合", m_cache.english_bridge.zh_gloss)
            self.assertTrue(any(it.term == "偶然の幸運" for it in m_cache.english_bridge.ja_links))
            eng.close()

    def test_english_phrasal_verb_contiguous_and_separated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            tok_engine = JapaneseTokenizer(eng)

            # 连续短语：gave up -> give up
            s1 = tok_engine.tokenize("Never give up on your dream.")
            idx_give = next(i for i, t in enumerate(s1.tokens) if t.surface == "give")
            p1 = eng.find_english_phrase_for_token(s1.tokens, idx_give)
            self.assertIsNotNone(p1)
            self.assertEqual(p1.lemma, "give up")
            self.assertIn("諦める", p1.lookup.english_bridge.compact_popup_ja_line())

            # 分离式动词短语：figured it out -> figure out
            s2 = tok_engine.tokenize("She finally figured it out.")
            idx_fig = next(i for i, t in enumerate(s2.tokens) if t.surface == "figured")
            p2 = eng.find_english_phrase_for_token(s2.tokens, idx_fig)
            self.assertIsNotNone(p2)
            self.assertEqual(p2.lemma, "figure out")
            self.assertEqual(p2.surface, "figured it out")
            eng.close()

    def test_mpv_bridge_captures_secondary_japanese_track(self) -> None:
        raw_ja = "\x1f".join(
            [
                "10.0",
                "13.5",
                "sample.mkv",
                "/tmp",
                "Sample Movie",
                "1",
                "",
                "jpn",
                "10.05",
                "13.45",
                "そんなに甘く見ないで。",
                "Don't be so naive.",
            ]
        )
        ev_ja = _subtitle_snapshot(raw_ja)
        self.assertIsNotNone(ev_ja)
        self.assertEqual(ev_ja.text, "Don't be so naive.")
        self.assertEqual(ev_ja.japanese_subtitle, "そんなに甘く見ないで。")
        self.assertEqual(ev_ja.chinese_subtitle, "")

        raw_zh = "\x1f".join(
            [
                "10.0",
                "13.5",
                "sample.mkv",
                "/tmp",
                "Sample Movie",
                "1",
                "",
                "zh-CN",
                "10.0",
                "13.5",
                "别太天真了。",
                "Don't be so naive.",
            ]
        )
        ev_zh = _subtitle_snapshot(raw_zh)
        self.assertIsNotNone(ev_zh)
        self.assertEqual(ev_zh.chinese_subtitle, "别太天真了。")
        self.assertEqual(ev_zh.japanese_subtitle, "")

    def test_english_grammar_analysis_and_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            tok_engine = JapaneseTokenizer(eng)
            sent = tok_engine.tokenize("We have to protect this world.")
            ana = OfflineGrammarEngine().analyze(sent)
            self.assertIn("英日联动", ana.reading_order_hint)
            prompt = build_web_ai_prompt("We have to protect this world.", target_word="protect")
            self.assertIn("英文视频", prompt)
            self.assertIn("地道日语", prompt)
            eng.close()


class TestEnglishJapaneseBridgeUI(unittest.TestCase):
    def test_overlay_popup_and_detail_panel_cross_jump(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            tok_engine = JapaneseTokenizer(eng)
            sent = tok_engine.tokenize("Don't be so naive.")
            naive_tok = next(t for t in sent.tokens if t.lemma == "naive")

            popup = OverlayLookupPopup(theme_name="starlight")
            popup.popup_for_token(
                naive_tok,
                dict_preference="bilingual",
                already_known=False,
                sentence=sent.raw,
                show=False,
                tokens=sent.tokens,
            )
            self.assertEqual(popup.title_label.text(), "naive")
            self.assertIn("天真", popup.def_label.text())
            self.assertFalse(popup.ja_bridge_label.isHidden())
            self.assertIn("🇯🇵", popup.ja_bridge_label.text())
            self.assertIn("ナイーブ", popup.ja_bridge_label.text())
            self.assertTrue(popup.pitch_widget.isHidden())
            popup.deleteLater()

            panel = LookupDetailPanel(theme_name="sakura")
            jumped: list[str] = []
            panel.jump_to_japanese_word_requested.connect(jumped.append)
            panel.show_token(
                naive_tok,
                dict_preference="bilingual",
                already_known=False,
                sentence=sent.raw,
                tokens=sent.tokens,
            )
            self.assertEqual(panel.word_label.text(), "naive")
            self.assertIn("EN ⇄ JA", panel.meta_label.text())
            self.assertTrue(panel.pitch_button.isHidden())
            self.assertIn("天真", panel.bi_view.toPlainText())
            self.assertIn("世間知らず", panel.bi_view.toPlainText())

            jump_btns = [b for b in panel.bi_view.findChildren(QPushButton) if b.text() == "查日语 →"]
            self.assertGreaterEqual(len(jump_btns), 1)
            jump_btns[0].click()
            self.assertEqual(len(jumped), 1)
            self.assertTrue(bool(jumped[0]))
            panel.deleteLater()
            eng.close()

    def test_main_window_english_parallel_and_dedicated_deck_mining(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = AppConfig(
                deck_name="Galgame日语",
                english_deck_name="Galgame英语",
                quick_forge_before_mine=False,
                capture_audio_on_mine=False,
                mpv_audio_on_mine=False,
                capture_screenshot_on_mine=False,
                auto_launch_anki=False,
                auto_sync_known_words=False,
                clipboard_watch=False,
                ws_enabled=False,
            )
            cfg._source_path = cfg_path
            cfg.save()

            with patch.object(MainWindow, "_background_sync_anki", lambda self, *a, **kw: None):
                win = MainWindow(cfg, load_demo=False)
            try:
                ev = MpvSubtitleEvent(
                    text="We have to protect this world.",
                    media_title="SciFi Movie",
                    japanese_subtitle="この世界を守らなければならない。",
                    chinese_subtitle="我们必须保护这个世界。",
                )
                rec = win._ingest_sentence(ev.text, source="mpv", media_title=ev.media_title, mpv_event=ev)
                self.assertEqual(rec.tokenized.language, "en")
                self.assertEqual(rec.japanese_parallel, "この世界を守らなければならない。")
                self.assertIn("EN ·", win.sentence_badge.text())
                self.assertEqual(win.inline_skeleton_tag.text(), "英日联动")
                self.assertIn("この世界を守らなければならない。", win.inline_skeleton_label.text())
                self.assertEqual(win.inline_mindmap_btn.text(), "用日语拆解这句 →")

                # 1) 测试点击英文词后，点击「查日语 →」联动跳转查阅日语词
                protect_tok = next(t for t in rec.tokenized.tokens if t.lemma == "protect")
                win._show_token_in_panel(protect_tok, immediate_assoc=False)
                self.assertEqual(win.lookup_panel.word_label.text(), "protect")
                win._jump_to_japanese_word_in_panel("守る")
                self.assertEqual(win.lookup_panel.word_label.text(), "守る")

                # 2) 测试「一键收录」英文词直写至独立英文牌组 Galgame英语（不污染 Galgame日语）
                captured: dict = {}

                def fake_ensure_deck(deck_name: str) -> None:
                    captured["ensured_deck"] = deck_name

                def fake_ensure_note_type(note_type: str) -> bool:
                    captured["note_type"] = note_type
                    return False

                def fake_add_card(deck_name: str, note_type: str, payload, allow_duplicate: bool = True) -> int:
                    captured["deck_name"] = deck_name
                    captured["payload"] = payload
                    return 987654321

                win.anki.ensure_deck = MagicMock(side_effect=fake_ensure_deck)
                win.anki.ensure_note_type = MagicMock(side_effect=fake_ensure_note_type)
                win.anki.add_card = MagicMock(side_effect=fake_add_card)

                win._mine_record_token(rec, protect_tok, force_forge=False)
                win.thread_pool.waitForDone(5000)
                _APP.processEvents()

                self.assertEqual(captured.get("deck_name"), "Galgame英语")
                payload = captured.get("payload")
                self.assertIsNotNone(payload)
                self.assertEqual(payload.target_word, "protect")
                self.assertIn("保护", payload.definition_bilingual)
                self.assertIn("守る", payload.definition_monolingual)
                self.assertIn("守る", payload.related_words_html)
                self.assertIn("🇯🇵 この世界を守らなければならない。", payload.sentence_translation)
                self.assertIn("lang-en", payload.tags)
                self.assertIn("en-ja-bridge", payload.tags)
                self.assertEqual(payload.sentence_furigana, "")

                # 3) 测试「用日语拆解这句 →」直接把日语对照送入日语分词与 Amber 骨架
                win._open_japanese_parallel_sentence()
                self.assertIsNotNone(win._current_record)
                self.assertEqual(win._current_record.tokenized.language, "ja")
                self.assertEqual(win._current_record.raw_text, "この世界を守らなければならない。")
                self.assertEqual(win.inline_skeleton_tag.text(), "句子骨架")

                # 4) 测试 SettingsDialog 英文视频牌组读写
                dlg = SettingsDialog(cfg, win.thread_pool, initial_tab=1)
                self.assertEqual(dlg.english_deck_edit.text(), "Galgame英语")
                dlg.english_deck_edit.setText("美剧英日联动")
                dlg._write_values_to_config()
                dlg.deleteLater()
                reloaded = AppConfig.load(cfg_path)
                self.assertEqual(reloaded.english_deck_name, "美剧英日联动")
                self.assertEqual(reloaded.deck_name, "Galgame日语")
            finally:
                win.close()
                win.deleteLater()


if __name__ == "__main__":
    unittest.main()
