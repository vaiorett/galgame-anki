"""验收：覆盖层零卡顿悬停收录、轻语胶囊、去备援标注、中文释义补全、Anki 一键统一整理与暮樱夜色 Logo。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QThreadPool
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication

from galgame_anki.config import AppConfig
from galgame_anki.core.anki_templates import NOTE_TYPE_NAME
from galgame_anki.core.anki_unifier import (
    AnkiUnifier,
    convert_html_to_simplified_preserving_jp,
    strip_fallback_tags,
)
from galgame_anki.core.dictionary import DictEntry, DictionaryEngine, LookupMatch
from galgame_anki.core.grammar_engine import OfflineGrammarEngine
from galgame_anki.core.sentence_store import SentenceRecord
from galgame_anki.core.tokenizer import JapaneseTokenizer, Token
from galgame_anki.ui.amber_home_widget import AmberStartHomeWidget
from galgame_anki.ui.extra_dialogs import AnkiUnifyDialog
from galgame_anki.ui.lookup_popup import LookupDetailPanel, OverlayLookupPopup
from galgame_anki.ui.main_window import MainWindow
from galgame_anki.ui.overlay_window import OverlayWindow


class _FakeAnkiClient:
    """内存模拟 AnkiConnect：完整验证牌组归并、空旧牌组清理、FSRS 择优去重与字段更新。"""

    def __init__(self) -> None:
        self.decks: set[str] = {"Galgame日語", "Galgame日语"}
        self.template_synced = False
        self.notes: dict[int, dict] = {}
        self.cards: dict[int, dict] = {}

    def add_fake_note(
        self,
        note_id: int,
        card_id: int,
        deck_name: str,
        fields: dict[str, str],
        *,
        reps: int = 0,
        interval: int = 0,
    ) -> None:
        self.decks.add(deck_name)
        self.notes[note_id] = {
            "noteId": note_id,
            "modelName": NOTE_TYPE_NAME,
            "cards": [card_id],
            "fields": {k: {"value": v} for k, v in fields.items()},
        }
        self.cards[card_id] = {
            "cardId": card_id,
            "note": note_id,
            "deckName": deck_name,
            "reps": reps,
            "interval": interval,
        }

    def deck_names(self) -> list[str]:
        return sorted(self.decks)

    def ensure_deck(self, deck_name: str) -> None:
        self.decks.add(deck_name)

    def ensure_note_type(self, note_type: str = NOTE_TYPE_NAME) -> bool:
        self.template_synced = True
        return True

    def _deck_from_query(self, query: str) -> str:
        if 'deck:"' in query:
            return query.split('deck:"', 1)[1].rsplit('"', 1)[0]
        return ""

    def find_notes(self, query: str) -> list[int]:
        dk = self._deck_from_query(query)
        out: list[int] = []
        for nid, inf in self.notes.items():
            if any(self.cards[cid]["deckName"] == dk for cid in inf["cards"] if cid in self.cards):
                out.append(nid)
        return out

    def find_cards(self, query: str) -> list[int]:
        dk = self._deck_from_query(query)
        return [cid for cid, c in self.cards.items() if c["deckName"] == dk]

    def notes_info(self, note_ids: list[int]) -> list[dict]:
        return [self.notes[nid] for nid in note_ids if nid in self.notes]

    def cards_info(self, card_ids: list[int]) -> list[dict]:
        return [self.cards[cid] for cid in card_ids if cid in self.cards]

    def change_deck(self, card_ids: list[int], deck_name: str) -> None:
        self.decks.add(deck_name)
        for cid in card_ids:
            if cid in self.cards:
                self.cards[cid]["deckName"] = deck_name

    def delete_decks(self, decks: list[str], *, cards_too: bool = False) -> None:
        assert cards_too is True, "Anki 2.1.28+ requires cardsToo=True"
        for dk in decks:
            self.decks.discard(dk)

    def delete_notes(self, note_ids: list[int]) -> None:
        for nid in note_ids:
            inf = self.notes.pop(nid, None)
            if inf:
                for cid in inf.get("cards", []):
                    self.cards.pop(cid, None)

    def update_note_fields(self, note_id: int, fields: dict[str, str]) -> None:
        if note_id in self.notes:
            for k, v in fields.items():
                self.notes[note_id]["fields"][k] = {"value": v}


class TestSmoothMiningAndAnkiUnifier(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_overlay_inplace_known_update_keeps_popup_and_whisper_smooth(self) -> None:
        """点击收录后悬停另一个词：不重建词按钮、不隐藏查词浮窗、只显示内嵌轻语胶囊且支持撤销。"""
        with tempfile.TemporaryDirectory() as tmp:
            eng = DictionaryEngine(Path(tmp) / "dict.db")
            eng.ensure_starter_loaded()
            tokz = JapaneseTokenizer(eng)
            grammar = OfflineGrammarEngine()
            tokenized = tokz.tokenize("外の世界を知りたい", known_words=set())
            rec = SentenceRecord(
                record_id=1,
                raw_text="外の世界を知りたい",
                tokenized=tokenized,
                timestamp=1.0,
                source="demo",
                grammar_analysis=grammar.analyze(tokenized),
            )

            overlay = OverlayWindow(theme_name="starlight", grammar_engine=grammar, dictionary=eng)
            self.addCleanup(overlay.close)
            self.addCleanup(eng.close)
            overlay.show()
            overlay.show_record(rec)

            word_tokens = [t for t in tokenized.tokens if not t.is_punctuation and t.has_dict_entry]
            self.assertGreaterEqual(len(word_tokens), 2)
            tok_a, tok_b = word_tokens[0], word_tokens[1]

            btns_before = list(overlay.sentence_widget._buttons)
            self.assertTrue(btns_before)

            # 用户已把鼠标移到词 B 上，浮窗正显示词 B
            overlay.popup.popup_for_token(tok_b, "bilingual", False, sentence=rec.raw_text)
            self.assertTrue(overlay.popup.isVisible())

            # 词 A 在后台完成收录：原地刷新已知态，绝不重建按钮、绝不关掉词 B 的浮窗
            overlay.update_known_word(tok_a.lemma, is_known=True)
            self.assertEqual(overlay.sentence_widget._buttons, btns_before)
            self.assertTrue(overlay.popup.isVisible())
            self.assertEqual(overlay.popup._token.lemma, tok_b.lemma)
            self.assertTrue(tok_a.is_known)

            # 若浮窗恰好正停在词 A，原地把按钮切为「追加例句」而不隐藏浮窗
            overlay.popup.popup_for_token(tok_a, "bilingual", False, sentence=rec.raw_text)
            overlay.update_known_word(tok_a.lemma, is_known=True)
            self.assertTrue(overlay.popup.isVisible())
            self.assertEqual(overlay.popup.mine_btn.text(), "追加例句")

            # 低调轻语胶囊显示并可触发撤销信号
            undo_events: list[tuple[int, str]] = []
            overlay.undo_mine_requested.connect(lambda nid, lm: undo_events.append((int(nid), lm)))
            overlay.show_mine_whisper(tok_a.lemma, note_id=1796000000001)
            self.assertTrue(overlay.mine_whisper.isVisible())
            self.assertIn(tok_a.lemma, overlay.whisper_label.text())
            overlay.whisper_undo_btn.click()
            self.assertEqual(undo_events, [(1796000000001, tok_a.lemma)])
            self.assertFalse(overlay.whisper_undo_btn.isVisible())
            self.assertIn("撤销", overlay.whisper_label.text())
            overlay._clear_mine_whisper()
            self.assertFalse(overlay.mine_whisper.isVisible())

    def test_main_window_mine_success_uses_overlay_whisper_not_floating_toast(self) -> None:
        """覆盖层开启时收录成功，只亮内嵌轻语胶囊，绝不弹独立 Wayland FloatingUndoToast 抢帧。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                ws_enabled=False,
                clipboard_watch=False,
                auto_sync_known_words=False,
                capture_audio_on_mine=False,
                ui_theme="starlight",
            )
            cfg.save(Path(tmp) / "config.json")
            win = MainWindow(config=cfg, load_demo=True)
            self.addCleanup(win.close)
            win.overlay.show()
            assert win._current_record is not None
            win.overlay.show_record(win._current_record)

            word_tokens = [t for t in win._current_record.tokenized.tokens if not t.is_punctuation and t.has_dict_entry]
            self.assertTrue(word_tokens)
            target_tok = word_tokens[0]
            btns_before = list(win.overlay.sentence_widget._buttons)

            win._on_mine_success(
                {
                    "note_id": 1796000000099,
                    "lemma": target_tok.lemma,
                    "record": win._current_record,
                    "was_known_before": False,
                }
            )
            self.assertEqual(win.overlay.sentence_widget._buttons, btns_before)
            self.assertTrue(win.overlay.mine_whisper.isVisible())
            self.assertFalse(win.undo_toast.isVisible())

    def test_no_fallback_labels_in_dictionary_or_popups(self) -> None:
        """全链路不再出现「（日英备援）」「日英备援」「日日备援」「双语备援」等冗余标签。"""
        en_only = LookupMatch(
            "テスト",
            "テスト",
            "テスト",
            (),
            bilingual_entries=[DictEntry("テスト", "テスト", "n", ["test; exam"], "JMdict", "bilingual")],
        )
        txt, lang, fb = en_only.best_sense_with_fallback("bilingual", strict=False)
        self.assertEqual((lang, fb), ("en", ""))
        self.assertIn("test", txt)

        tok = Token("テスト", "テスト", "テスト", 0, 3, has_dict_entry=True, lookup=en_only)
        popup = OverlayLookupPopup()
        self.addCleanup(popup.close)
        popup.popup_for_token(tok, "bilingual", False)
        for banned in ("日英备援", "日日备援", "双语备援", "備援"):
            self.assertNotIn(banned, popup.def_label.text())

        from PySide6.QtWidgets import QLabel

        panel = LookupDetailPanel()
        self.addCleanup(panel.close)
        panel.show_token(tok, "bilingual", False)
        panel_texts = "\n".join(lbl.text() for lbl in panel.bi_view.findChildren(QLabel))
        for banned in ("日英备援", "日日备援", "双语备援", "備援"):
            self.assertNotIn(banned, panel_texts)

    def test_wty_redirect_spoken_expansion_and_zh_gloss_cache(self) -> None:
        """验证 wty-ja-zh alternative kanji 重定向追踪、口语库扩充与永久简中缓存 0ms 命中。"""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "dict.db"
            eng = DictionaryEngine(db_path)
            eng.ensure_starter_loaded()
            # 1) 扩充口语库命中新词
            for word in ("好きになる", "どれ位", "服", "姿", "行き止まり", "目線", "覗き込む"):
                m = eng.lookup_exact_or_deinflect(word)
                self.assertIsNotNone(m, word)
                assert m is not None
                self.assertTrue(m.senses_by_language()["zh"], f"missing zh for {word}")

            # 2) wty-ja-zh 汉字→假名重定向（如 息 → いき）
            with eng._lock:
                cur = eng._conn.execute(
                    "INSERT INTO dictionaries(name, kind, revision, entry_count, priority, enabled) "
                    "VALUES ('wty-ja-zh', 'bilingual', 'test', 2, 10, 1)"
                )
                wty_id = int(cur.lastrowid)
                eng._conn.execute(
                    "INSERT INTO terms(dict_id, term, reading, pos, glosses_json, score) VALUES (?, ?, ?, ?, ?, ?)",
                    (wty_id, "息", "息", "non-lemma", '["いきalternative kanji"]', 0),
                )
                eng._conn.execute(
                    "INSERT INTO terms(dict_id, term, reading, pos, glosses_json, score) VALUES (?, ?, ?, ?, ?, ?)",
                    (wty_id, "いき", "いき", "noun", '["气息；呼吸"]', 0),
                )
                cur2 = eng._conn.execute(
                    "INSERT INTO dictionaries(name, kind, revision, entry_count, priority, enabled) "
                    "VALUES ('JMdict', 'bilingual', 'test', 2, 40, 1)"
                )
                jm_id = int(cur2.lastrowid)
                eng._conn.execute(
                    "INSERT INTO terms(dict_id, term, reading, pos, glosses_json, score) VALUES (?, ?, ?, ?, ?, ?)",
                    (jm_id, "息", "いき", "n", '["breath"]', 0),
                )
                eng._conn.execute(
                    "INSERT INTO terms(dict_id, term, reading, pos, glosses_json, score) VALUES (?, ?, ?, ?, ?, ?)",
                    (jm_id, "遮蔽物", "しゃへいぶつ", "n", '["shelter; cover"]', 0),
                )
                eng._conn.commit()

            m_iki = eng.lookup_exact_or_deinflect("息", reading_hint="いき")
            self.assertIsNotNone(m_iki)
            assert m_iki is not None
            zh_iki = [s.text for s in m_iki.senses_by_language()["zh"]]
            self.assertTrue(any("气息" in x for x in zh_iki), zh_iki)

            # 3) zh_gloss_cache 写入、持久化与重启后 0ms 瞬出
            eng.save_cached_zh_gloss("遮蔽物", "掩体；遮蔽物", reading="しゃへいぶつ", source_text="shelter")
            eng.close()

            eng2 = DictionaryEngine(db_path)
            self.addCleanup(eng2.close)
            self.assertEqual(eng2.get_cached_zh_gloss("遮蔽物"), "掩体；遮蔽物")
            m_sh = eng2.lookup_exact_or_deinflect("遮蔽物")
            self.assertIsNotNone(m_sh)
            assert m_sh is not None
            self.assertIn("掩体；遮蔽物", [s.text for s in m_sh.senses_by_language()["zh"]])

    def test_anki_unifier_end_to_end_and_dialog(self) -> None:
        """AnkiUnifier 完整干跑→执行→复审闭环：归并、择优去重、补中、护日文汉字、全部清零。"""
        with tempfile.TemporaryDirectory() as tmp:
            eng = DictionaryEngine(Path(tmp) / "dict.db")
            self.addCleanup(eng.close)
            eng.ensure_starter_loaded()
            grammar = OfflineGrammarEngine()
            fake = _FakeAnkiClient()

            # 1) 旧繁体牌组中的卡片：含重复组（reps=5 应保留，reps=0 应清理）、备援标签、纯英文+活用后缀、缺 WordUsage/PitchGraph
            fake.add_fake_note(
                1001,
                2001,
                "Galgame日語",
                {
                    "TargetWord": "目線",
                    "TargetReading": "めせん",
                    "PitchAccent": "0",
                    "PitchGraph": "",
                    "Sentence": "どういう【目線】で見てるの？",
                    "SentenceTranslation": "你是用什麼樣的視線看著的？",
                    "DefinitionBilingual": "（日英備援）gaze（句中活用：連用形）",
                    "DefinitionMonolingual": "目の向かう先。視線。",
                    "SentenceAudio": "[sound:line1.mp3]",
                    "Screenshot": '<img src="shot1.webp">',
                    "AIGrammarNotes": "<div>動詞連用形＋て形</div>",
                    "RelatedWords": '<div class="rel-title">同字詞族（目／線）</div><ul><li><b>目線</b>（めせん）· 視線</li></ul>',
                    "WordUsage": "",
                },
                reps=5,
                interval=14,
            )
            # 完全重复但复习记录为 0 的旧卡（必须被安全去重）
            fake.add_fake_note(
                1002,
                2002,
                "Galgame日语",
                {
                    "TargetWord": "目線",
                    "TargetReading": "めせん",
                    "PitchAccent": "0",
                    "PitchGraph": '<span class="pitch-chip-tag">頭高 [1]</span>',
                    "Sentence": "どういう【目線】で見てるの？",
                    "SentenceTranslation": "你是用什麼樣的視線看著的？",
                    "DefinitionBilingual": "（日英備援）gaze",
                    "DefinitionMonolingual": "目の向かう先。視線。",
                    "SentenceAudio": "",
                    "Screenshot": "",
                    "AIGrammarNotes": "",
                    "RelatedWords": "",
                    "WordUsage": "",
                },
                reps=0,
                interval=0,
            )

            unifier = AnkiUnifier(fake, eng, grammar, target_deck="Galgame日语", legacy_deck_aliases=("Galgame日語",))
            rep = unifier.scan()
            self.assertEqual(rep.total_notes, 2)
            self.assertEqual(rep.cards_to_move, 1)
            self.assertEqual(rep.fallback_tag_notes, 2)
            self.assertEqual(rep.en_only_or_empty_notes, 2)
            self.assertEqual(rep.missing_usage_notes, 2)
            self.assertEqual(rep.missing_pitch_graph_notes, 1)
            self.assertEqual(len(rep.duplicate_groups), 1)
            self.assertEqual(rep.duplicate_groups[0].keep_note_id, 1001)
            self.assertEqual(rep.duplicate_groups[0].delete_note_ids, [1002])

            # 同步验证对话框能干净渲染扫描报告
            dlg = AnkiUnifyDialog(
                fake, eng, grammar, QThreadPool.globalInstance(), theme_name="sakura", auto_scan=False
            )
            self.addCleanup(dlg.close)
            dlg.apply_report(rep)
            self.assertEqual(dlg._metric_values["merge"].text(), "1 张")
            self.assertEqual(dlg._metric_values["dups"].text(), "1 组")
            self.assertTrue(dlg.run_btn.isEnabled())

            # 执行统一整理（离线模式也能通过扩充口语库将「目線」补成简体中文）
            res = unifier.execute(rep, deduplicate=True, translate_en=False)
            self.assertTrue(res.template_synced)
            self.assertEqual(res.moved_cards, 1)
            self.assertEqual(res.removed_legacy_decks, ["Galgame日語"])
            self.assertEqual(res.deleted_duplicates, 1)
            self.assertEqual(res.remaining_en_only, 0)
            self.assertIn(1001, fake.notes)
            self.assertNotIn(1002, fake.notes)
            self.assertNotIn("Galgame日語", fake.decks)

            kept = {k: v["value"] for k, v in fake.notes[1001]["fields"].items()}
            # 1) 保留原始日语、原声、截图、日日单语
            self.assertEqual(kept["TargetWord"], "目線")
            self.assertEqual(kept["Sentence"], "どういう【目線】で見てるの？")
            self.assertEqual(kept["SentenceAudio"], "[sound:line1.mp3]")
            self.assertEqual(kept["DefinitionMonolingual"], "目の向かう先。視線。")
            # 2) 中文字段统一为简体，无备援标签，且保留「（句中活用：连用形）」
            self.assertNotIn("备援", kept["DefinitionBilingual"])
            self.assertNotIn("備援", kept["DefinitionBilingual"])
            self.assertIn("视线", kept["DefinitionBilingual"])
            self.assertIn("（句中活用：连用形）", kept["DefinitionBilingual"])
            self.assertIn("什么样", kept["SentenceTranslation"])
            self.assertIn("动词连用形", kept["AIGrammarNotes"])
            # 3) WordUsage 词头与 RelatedWords 日语词头均 100% 保护原味日语汉字「目線」
            self.assertTrue(kept["WordUsage"].startswith("<h3>目線</h3>"), kept["WordUsage"][:40])
            self.assertIn("<b>目線</b>", kept["RelatedWords"])
            self.assertIn("同字词族（目／線）", kept["RelatedWords"])
            # 4) PitchGraph 已补齐且使用「平板」
            self.assertIn("<svg", kept["PitchGraph"])

            # 5) 复审全部清零
            post = unifier.scan()
            self.assertEqual(post.total_notes, 1)
            self.assertEqual(post.cards_to_move, 0)
            self.assertEqual(post.fallback_tag_notes, 0)
            self.assertEqual(post.en_only_or_empty_notes, 0)
            self.assertEqual(post.trad_cn_notes, 0)
            self.assertEqual(post.missing_usage_notes, 0)
            self.assertEqual(post.missing_pitch_graph_notes, 0)
            self.assertEqual(len(post.duplicate_groups), 0)

            # 6) 独立函数单测：保护日文词典区块不被简繁转换
            self.assertEqual(strip_fallback_tags("（日英备援）hello"), "hello")
            self.assertEqual(strip_fallback_tags("（日英備援）hello"), "hello")
            sample_wu = "<h3>目線</h3><p>視線</p><h4>日文词典怎么解释</h4><ul><li>目の向かう先。視線。物の見方</li></ul>"
            conv_wu = convert_html_to_simplified_preserving_jp(sample_wu)
            self.assertIn("<h3>目線</h3>", conv_wu)
            self.assertIn("<p>视线</p>", conv_wu)
            self.assertIn("<li>目の向かう先。視線。物の見方</li>", conv_wu)

    def test_twilight_sakura_logo_assets_load_cleanly(self) -> None:
        """新「暮樱夜色」PNG/SVG 图标完整存在且能被 Qt 正常加载。"""
        data_dir = Path(__file__).resolve().parent.parent / "galgame_anki" / "data"
        png_path = data_dir / "galanki.png"
        svg_path = data_dir / "galanki.svg"
        self.assertTrue(png_path.exists())
        self.assertTrue(svg_path.exists())
        pix = QPixmap(str(png_path))
        self.assertFalse(pix.isNull())
        self.assertEqual((pix.width(), pix.height()), (512, 512))
        icon = MainWindow._load_app_icon()
        self.assertFalse(icon.isNull())
        self.assertIsInstance(icon, QIcon)

    def test_settings_dialog_sliders_swatches_and_live_apply_button(self) -> None:
        """GalAnki 设置窗口：全滑杆双向同步、色块一键切换、即时「应用」不关窗且立即持久化。"""
        from galgame_anki.ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                overlay_font_size=22,
                overlay_width=820,
                overlay_height=128,
                overlay_opacity=0.90,
                overlay_stroke_width=2.0,
                overlay_mpv_auto_fit=True,
                daily_card_limit=20,
            )
            with patch.object(AppConfig, "config_path", return_value=Path(tmp) / "config.json"):
                dlg = SettingsDialog(cfg, QThreadPool.globalInstance())
                self.addCleanup(dlg.close)
                dlg.show()

                applied_count = 0

                def _on_apply() -> None:
                    nonlocal applied_count
                    applied_count += 1

                dlg.settings_applied.connect(_on_apply)

                # 拖动滑杆自动同步数值框并自动关闭 mpv 自动适应，保证自定义宽高生效
                from galgame_anki.ui.sentence_widget import SUBTITLE_COLOR_PRESETS

                picked_hex = SUBTITLE_COLOR_PRESETS[-1][1].upper()
                dlg.overlay_font_size_slider.setValue(27)
                dlg.overlay_width_slider.setValue(980)
                dlg.overlay_height_slider.setValue(164)
                dlg.overlay_opacity_slider.setValue(84)
                dlg.overlay_stroke_slider.setValue(28)
                dlg.daily_limit_slider.setValue(35)
                dlg._color_swatch_btns[picked_hex].click()

                self.assertEqual(dlg.overlay_font_size_spin.value(), 27)
                self.assertEqual(dlg.overlay_width_spin.value(), 980)
                self.assertEqual(dlg.overlay_height_spin.value(), 164)
                self.assertEqual(dlg.overlay_opacity_spin.value(), 84)
                self.assertAlmostEqual(dlg.overlay_stroke_width_spin.value(), 2.8, places=1)
                self.assertEqual(dlg.daily_limit_spin.value(), 35)
                self.assertFalse(dlg.overlay_mpv_auto_fit_chk.isChecked())

                # 点「应用」：写入配置、发出 settings_applied，且窗口继续保持打开
                dlg.apply_btn.click()
                self.assertEqual(applied_count, 1)
                self.assertTrue(dlg.isVisible())
                self.assertEqual(cfg.overlay_font_size, 27)
                self.assertEqual((cfg.overlay_width, cfg.overlay_height), (980, 164))
                self.assertAlmostEqual(cfg.overlay_opacity, 0.84, places=2)
                self.assertAlmostEqual(cfg.overlay_stroke_width, 2.8, places=1)
                self.assertEqual(cfg.overlay_text_color, picked_hex)
                self.assertFalse(cfg.overlay_mpv_auto_fit)
                self.assertEqual(cfg.daily_card_limit, 35)

    def test_overlay_rightclick_quick_tuner_and_custom_size_sticks_over_mpv(self) -> None:
        """覆盖层右键内嵌滑杆与自订窗口大小：mpv 连线时手动调尺寸自动暂停自适应且下一句不被冲掉。"""
        from PySide6.QtCore import QSize
        from PySide6.QtWidgets import QDialog

        from galgame_anki.core.tokenizer import TokenizedSentence
        from galgame_anki.ui.overlay_window import OverlaySizeDialog

        overlay = OverlayWindow(theme_name="starlight")
        self.addCleanup(overlay.close)
        overlay.restore_saved_state(
            100, 300, 820, 128, False, True, True, mpv_auto_fit=True, font_size=23
        )
        overlay.set_backdrop("transparent", save=False)
        overlay.set_mpv_connected(True)
        overlay.show()

        # 1) 右键内嵌快捷面板：调字号、调宽高、切底色与护眼色
        overlay._sync_quick_tuner_ui()
        overlay._qt_font_slider.setValue(28)
        self.assertEqual(overlay._font_size, 28)

        overlay._qt_width_slider.setValue(720)
        overlay._qt_height_slider.setValue(168)
        self.assertEqual(overlay.size(), QSize(720, 168))
        self.assertFalse(overlay._mpv_auto_fit)
        self.assertFalse(overlay.act_mpv_auto_fit.isChecked())

        # 来了一条短 mpv 字幕，刚才设定的固定尺寸 720×168 必须稳稳保留、绝不被缩回去！
        tok = Token("はい", "はい", "はい", 0, 2)
        rec = SentenceRecord(
            record_id=9,
            raw_text="はい",
            source="mpv",
            tokenized=TokenizedSentence("はい", [tok], 0, False, "はい"),
        )
        overlay.show_record(rec)
        self.assertEqual(overlay.size(), QSize(720, 168))

        overlay._qt_backdrop_btns["vn_dark"].click()
        self.assertEqual(overlay._backdrop, "vn_dark")
        overlay._qt_color_btns["#EDE7D5"].click()
        self.assertEqual(overlay._text_color, "#EDE7D5")

        # 2) OverlaySizeDialog 「应用」按钮立即生效且保留，之后点取消不回滚已应用尺寸
        overlay.set_mpv_auto_fit(True, save=False)
        self.assertTrue(overlay._mpv_auto_fit)

        def _apply_then_cancel(self_dlg):
            self_dlg._set_values(760, 152, emit=True)
            self_dlg.apply_now_btn.click()
            # 再拖一下但点取消，应回到刚才「应用」的 760×152
            self_dlg._set_values(600, 100, emit=True)
            return QDialog.DialogCode.Rejected

        with patch.object(OverlaySizeDialog, "exec", _apply_then_cancel):
            overlay.open_size_dialog()
        self.assertEqual(overlay.size(), QSize(760, 152))
        self.assertFalse(overlay._mpv_auto_fit)

    def test_kwin_tuner_rule_and_script_keep_size_and_settings_dialogs_above(self) -> None:
        """KWin Wayland 规则与脚本将「窗口大小调节」和「GalAnki 设置」置顶于全屏 mpv 之上且允许交互焦点。"""
        import configparser
        import re

        from galgame_anki.adapters.window_pin import (
            KWIN_TUNER_RULE_SECTION,
            SETTINGS_DIALOG_TITLE,
            SIZE_DIALOG_TITLE,
            build_kwin_pin_script,
            ensure_kwin_overlay_layer_rule,
        )

        js = build_kwin_pin_script()
        self.assertIn(SIZE_DIALOG_TITLE, js)
        self.assertIn(SETTINGS_DIALOG_TITLE, js)

        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "kwinrulesrc"
            ensure_kwin_overlay_layer_rule(kwinrules_path=rules, reconfigure=False)
            parser = configparser.ConfigParser()
            parser.read_string(rules.read_text(encoding="utf-8"))
            self.assertIn(KWIN_TUNER_RULE_SECTION, parser)
            tuner = parser[KWIN_TUNER_RULE_SECTION]
            self.assertEqual(tuner["layer"], "overlay")
            self.assertNotIn("acceptfocus", tuner)
            self.assertRegex(SIZE_DIALOG_TITLE, re.compile(tuner["title"]))
            self.assertRegex(SETTINGS_DIALOG_TITLE, re.compile(tuner["title"]))

    def test_config_sandbox_isolation_bound_path_and_backup_recovery(self) -> None:
        """测试沙箱隔离、AppConfig 绑定路径防误写、未知键保留及 config.json.bak 损坏自恢复。"""
        from galgame_anki.config import get_config_dir, get_data_dir

        real_home_cfg = Path.home() / ".config" / "galgame-anki"
        real_home_data = Path.home() / ".local" / "share" / "galgame-anki"
        self.assertNotEqual(get_config_dir().resolve(), real_home_cfg.resolve())
        self.assertNotEqual(get_data_dir().resolve(), real_home_data.resolve())

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "custom_config.json"
            cfg = AppConfig(
                overlay_font_size=34,
                overlay_width=920,
                overlay_height=184,
                overlay_font_family="Droid Sans Japanese",
            )
            cfg.save(p)
            # 无参再次 save() 必须写回已绑定的 custom_config.json，绝不写到默认全局路径
            cfg.overlay_font_size = 36
            out = cfg.save()
            self.assertEqual(out.resolve(), p.resolve())

            # 自动生成 config.json.bak；即使主文件损坏，load() 也能从备份 100% 恢复
            bak = p.with_name("custom_config.json.bak")
            self.assertTrue(bak.exists())
            # 再写一次让 bak 同步为 36，并测试未知字段保留
            raw_json = p.read_text(encoding="utf-8")
            p.write_text(raw_json[:-1] + ',\n  "future_user_pref": "keep_me"\n}', encoding="utf-8")
            reloaded = AppConfig.load(p)
            self.assertEqual(reloaded.overlay_font_size, 36)
            reloaded.save()
            self.assertIn("future_user_pref", p.read_text(encoding="utf-8"))

            # 破坏主文件，验证 load() 自动从 .bak 恢复而非重置默认
            p.write_text("{broken json!!!", encoding="utf-8")
            recovered = AppConfig.load(p)
            self.assertEqual(recovered.overlay_font_size, 36)
            self.assertEqual(recovered.overlay_width, 920)
            self.assertEqual(recovered.overlay_font_family, "Droid Sans Japanese")


if __name__ == "__main__":
    unittest.main()
