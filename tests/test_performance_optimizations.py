"""效能優化與防風扇過熱回歸測試：
1. mpv 觀看期間絕不每句啟動 4K FFmpeg 抽幀，僅於按下收錄時按需擷取。
2. mpv.conf 自動啟用安全 GPU 硬體解碼（hwdec=auto-safe）且尊重使用者自訂設定。
3. 電影字幕描邊與陰影層使用 HiDPI Pixmap 快取，懸停與重繪零重複建置。
4. LearningProgressStore 批次寫入 SQLite，讀取與關閉時即時一致。
5. WordAssociationEngine LRU 快取命中並動態更新熟詞狀態。
6. 覆蓋層運作且主視窗非焦點／隱藏時延後主視窗重繪，切回立即同步。
7. 覆蓋層滑鼠移動不重複觸發 Wayland setCursor/unsetCursor。
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from galgame_anki.adapters.mpv_bridge import (
    MpvSubtitleBridge,
    MpvSubtitleEvent,
    _patch_single_mpv_conf,
)
from galgame_anki.config import AppConfig
from galgame_anki.core.dictionary import DictionaryEngine
from galgame_anki.core.grammar_engine import GrammarHit
from galgame_anki.core.learning_progress import LearningProgressStore
from galgame_anki.core.tokenizer import Token, TokenizedSentence
from galgame_anki.core.word_associations import WordAssociationEngine
from galgame_anki.ui.main_window import MainWindow
from galgame_anki.ui.overlay_window import OverlayWindow
from galgame_anki.ui.sentence_widget import InteractiveSentenceWidget, _OutlinedTokenButton


class TestPerformanceOptimizations(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_mpv_passive_playback_skips_ffmpeg_until_mine(self) -> None:
        cfg = AppConfig(
            auto_launch_anki=False,
            ws_enabled=False,
            auto_sync_known_words=False,
            clipboard_watch=False,
            capture_screenshot_on_mine=True,
            capture_audio_on_mine=False,
            mpv_audio_on_mine=False,
            quick_forge_before_mine=False,
        )
        with patch.object(MpvSubtitleBridge, "start"):
            win = MainWindow(cfg, load_demo=False)
        self.addCleanup(win.close)

        added_payloads = []
        with (
            patch(
                "galgame_anki.ui.main_window.extract_video_frame_webp",
                return_value=(b"WEBP_FRAME", "gal_frame_test.webp"),
            ) as mock_frame,
            patch.object(win, "_start_worker", side_effect=lambda w: w.run()),
            patch.object(win.anki, "ensure_deck"),
            patch.object(win.anki, "ensure_note_type"),
            patch.object(
                win.anki,
                "add_card",
                side_effect=lambda _d, _m, payload, **_kw: (added_payloads.append(payload), 999)[1],
            ),
        ):
            for idx, line in enumerate(("外の世界を知りたい。", "本当にそう思う。", "手紙を書いた。")):
                win._on_mpv_subtitle(
                    MpvSubtitleEvent(line, "測試動畫", "/media/4k_anime.mkv", float(idx * 3 + 1), float(idx * 3 + 3), 1)
                )
            # 看片期間即使開啟截圖設定，也絕不每句啟動 4K FFmpeg！
            mock_frame.assert_not_called()

            rec = win._current_record
            self.assertIsNotNone(rec)
            tok = next(t for t in rec.tokenized.tokens if t.lemma == "書く")
            win._mine_record_token(rec, tok, force_forge=False)

            # 按下收錄時才按需抽取該句畫面並寫入記憶卡
            mock_frame.assert_called_once_with("/media/4k_anime.mkv", 7.0)
            self.assertEqual(len(added_payloads), 1)
            self.assertEqual(added_payloads[0].screenshot_bytes, b"WEBP_FRAME")
            self.assertEqual(added_payloads[0].screenshot_filename, "gal_frame_test.webp")

    def test_mpv_conf_enables_safe_hwdec_and_respects_user_setting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "mpv.conf"
            cfg.write_text("volume=85\n", encoding="utf-8")

            _patch_single_mpv_conf(cfg, "/tmp/galanki-mpv.sock", hide_native_sub=False)
            txt1 = cfg.read_text(encoding="utf-8")
            self.assertIn("input-ipc-server=/tmp/galanki-mpv.sock", txt1)
            self.assertIn("hwdec=auto-safe", txt1)

            # 再次呼叫應完全冪等
            _patch_single_mpv_conf(cfg, "/tmp/galanki-mpv.sock", hide_native_sub=False)
            self.assertEqual(cfg.read_text(encoding="utf-8"), txt1)

            # 若使用者已自行指定 hwdec，不得重複寫入或覆蓋
            cfg_custom = Path(tmp) / "mpv_custom.conf"
            cfg_custom.write_text("hwdec=vaapi\n", encoding="utf-8")
            _patch_single_mpv_conf(cfg_custom, "/tmp/galanki-mpv.sock", hide_native_sub=False)
            custom_txt = cfg_custom.read_text(encoding="utf-8")
            self.assertIn("hwdec=vaapi", custom_txt)
            self.assertNotIn("hwdec=auto-safe", custom_txt)

    def test_sentence_widget_outline_pixmap_cache_reused_on_hover(self) -> None:
        widget = InteractiveSentenceWidget(font_size=24, theme_name="starlight")
        self.addCleanup(widget.close)
        widget.set_display_options(
            24,
            False,
            theme_name="starlight",
            cinema_shadow=True,
            stroke_enabled=True,
            stroke_width=2.2,
            shadow_enabled=True,
        )
        toks = [
            Token("外", "外", "そと", 0, 1, has_dict_entry=True),
            Token("の", "の", "の", 1, 2, is_function_word=True),
            Token("世界", "世界", "せかい", 2, 4, has_dict_entry=True),
        ]
        sent = TokenizedSentence("外の世界", toks, 2, False, "外の世界")
        widget.resize(420, 72)
        widget.set_sentence(sent)
        widget.show()
        self.app.processEvents()

        # 首次繪製建立快取
        widget.grab()
        builds_after_first = widget._outline_cache_builds
        self.assertEqual(builds_after_first, 1)

        # 多次重繪與滑鼠懸停狀態切換均直接命中 Pixmap 快取，不重複跑描邊迴圈
        btn = next(b for b, _ in widget._buttons if isinstance(b, _OutlinedTokenButton))
        btn._hovered = True
        widget.grab()
        btn._hovered = False
        widget.grab()
        self.assertEqual(widget._outline_cache_builds, builds_after_first)

        # 字體大小改變後快取正確失效並重建
        widget.set_display_options(28, False)
        self.app.processEvents()
        widget.grab()
        self.assertEqual(widget._outline_cache_builds, builds_after_first + 1)

    def test_learning_progress_batches_writes_with_immediate_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "progress.db"
            store = LearningProgressStore(db_path=db_path)
            hit = GrammarHit(
                pattern_id="n5_teiru",
                level="N5",
                category="動作狀態",
                name="〜ている",
                formula="Vて + いる",
                meaning="正在進行或狀態持續",
                example="外の世界を知っている。",
                matched_text="知っている",
            )
            for i in range(5):
                store.record_sentence_seen([hit], f"例文{i}", "測試動畫")
            # 尚未達批次門檻（12 句），暫存於記憶體無磁碟 commit
            self.assertEqual(store._pending_sentences, 5)

            # 讀取方法自動沖刷並回傳即時精確結果
            self.assertEqual(store.get_sentences_read(), 5)
            self.assertEqual(store._pending_sentences, 0)
            prog = store.get_all_grammar_progress()
            self.assertEqual(prog["n5_teiru"]["seen_count"], 5)

            # 達批次門檻 12 句時自動批次寫入
            for i in range(12):
                store.record_sentence_seen([hit], f"續句{i}", "測試動畫")
            self.assertEqual(store._pending_sentences, 0)

            # 關閉前未滿批次也會安全落盤
            store.record_sentence_seen([hit], "尾句", "測試動畫")
            self.assertEqual(store._pending_sentences, 1)
            store.close()

            reopened = LearningProgressStore(db_path=db_path)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_sentences_read(), 18)
            self.assertEqual(reopened.get_all_grammar_progress()["n5_teiru"]["seen_count"], 18)

    def test_word_association_lru_cache_hits_and_updates_known(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dic = DictionaryEngine(db_path=Path(tmp) / "dict.db")
            self.addCleanup(dic.close)
            engine = WordAssociationEngine(dic)
            with patch.object(dic, "query_homophones", wraps=dic.query_homophones) as spy:
                t1 = engine.build_tree("世界", reading="せかい", known_words=set())
                first_calls = spy.call_count
                t2 = engine.build_tree("世界", reading="せかい", known_words={"世界"})
                self.assertEqual(spy.call_count, first_calls)
                self.assertEqual(t1.lemma, t2.lemma)

    def test_main_window_defers_render_when_overlay_visible_and_hidden(self) -> None:
        cfg = AppConfig(
            auto_launch_anki=False,
            ws_enabled=False,
            auto_sync_known_words=False,
            clipboard_watch=False,
            capture_screenshot_on_mine=False,
        )
        with patch.object(MpvSubtitleBridge, "start"):
            win = MainWindow(cfg, load_demo=False)
        self.addCleanup(win.close)

        win.overlay.show()
        self.app.processEvents()
        self.assertTrue(win.overlay.isVisible())
        self.assertFalse(win.isVisible())

        win._on_mpv_subtitle(MpvSubtitleEvent("手紙を書いた。", "測試動畫", "/media/a.mkv", 1.0, 3.0, 1))
        self.assertTrue(win._main_panel_dirty)
        self.assertIsNotNone(win.overlay._current_record)
        self.assertEqual(win.overlay._current_record.raw_text, "手紙を書いた。")
        # 主視窗尚未切回時不重繪 sentence_widget，保留原內容
        self.assertNotEqual(win.sentence_widget._sentence.raw, "手紙を書いた。")

        # 切回主視窗後立即補上完整畫面
        win._sync_deferred_main_panel()
        self.assertFalse(win._main_panel_dirty)
        self.assertEqual(win.sentence_widget._sentence.raw, "手紙を書いた。")

    def test_overlay_cursor_guard_deduplicates_wayland_cursor_updates(self) -> None:
        overlay = OverlayWindow()
        self.addCleanup(overlay.close)
        overlay.resize(620, 120)
        overlay.show()
        self.app.processEvents()

        with (
            patch.object(overlay, "setCursor", wraps=overlay.setCursor) as mock_set,
            patch.object(overlay, "unsetCursor", wraps=overlay.unsetCursor) as mock_unset,
        ):
            # 在中間區域連移 20 次不應重複呼叫 unsetCursor / setCursor
            for dx in range(20):
                overlay._update_hover_state(QPoint(200 + dx, 60))
            self.assertEqual(mock_set.call_count, 0)
            self.assertEqual(mock_unset.call_count, 0)

            # 移到右下縮放角連移 5 次只應呼叫 setCursor 一次
            for d in range(5):
                overlay._update_hover_state(QPoint(overlay.width() - 4 + (d % 2), overlay.height() - 4))
            self.assertEqual(mock_set.call_count, 1)


if __name__ == "__main__":
    unittest.main()
