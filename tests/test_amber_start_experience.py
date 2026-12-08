"""Amber.L（@amberjapanese）零摩擦「開始學習」首頁、六階 26 關路線、內聯句子骨架與微課通關測試。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from galgame_anki.adapters.mpv_bridge import MpvSubtitleBridge, MpvSubtitleEvent
from galgame_anki.config import AppConfig
from galgame_anki.core.grammar_engine import OfflineGrammarEngine
from galgame_anki.core.learning_progress import LearningProgressStore
from galgame_anki.core.study_map import (
    ALL_STAGE_CONCEPT_KEYS,
    AMBER_STAGES,
    CONCEPTS,
    get_amber_roadmap_summary,
    next_concept_after,
)
from galgame_anki.core.study_steps import AMBER_WARMUP_QUESTIONS, EXAMPLES, REQUIRES
from galgame_anki.ui.amber_home_widget import AmberStartHomeWidget
from galgame_anki.ui.blueprint_dialog import LearningBlueprintDialog
from galgame_anki.ui.main_window import MainWindow


class TestAmberStartExperience(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_six_stage_26_concept_roadmap_and_progress_persistence(self) -> None:
        self.assertEqual(len(AMBER_STAGES), 6)
        self.assertEqual(len(ALL_STAGE_CONCEPT_KEYS), 26)
        self.assertEqual(set(ALL_STAGE_CONCEPT_KEYS), set(CONCEPTS))
        self.assertEqual(set(EXAMPLES), set(CONCEPTS))
        for key, reqs in REQUIRES.items():
            self.assertIn(key, CONCEPTS)
            for parent, _reason in reqs:
                self.assertIn(parent, CONCEPTS)

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "progress.db"
            store = LearningProgressStore(db_path)
            self.assertEqual(store.get_completed_concepts(), set())

            s0 = get_amber_roadmap_summary(store.get_completed_concepts())
            self.assertEqual(s0["next_key"], "kana_rows")
            self.assertEqual(s0["done_total"], 0)
            self.assertEqual(s0["total"], 26)
            self.assertFalse(s0["stage0_done"])

            # 跳過 Stage 0（五十音與音調），下一步應自動定位到 Stage 1 主要部 vs 修飾部
            store.mark_stage_completed(AMBER_STAGES[0].concept_keys)
            s1 = get_amber_roadmap_summary(store.get_completed_concepts())
            self.assertTrue(s1["stage0_done"])
            self.assertEqual(s1["done_total"], 3)
            self.assertEqual(s1["next_key"], "skeleton_mod")

            # 標記 skeleton_mod 過關 → 自動推進到 roles
            store.mark_concept_completed("skeleton_mod", True)
            done = store.get_completed_concepts()
            self.assertEqual(next_concept_after("skeleton_mod", done), "roles")

            # 3 秒熱身答題記錄與重新開啟資料庫皆持久化無誤
            store.record_warmup_attempt("particle_wa_ga", True)
            store.close()

            reopened = LearningProgressStore(db_path)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_completed_concepts(), {"kana_rows", "kana_voicing", "pitch_accent", "skeleton_mod"})

    def test_amber_home_widget_warmup_and_stage_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LearningProgressStore(Path(tmp) / "progress.db")
            self.addCleanup(store.close)
            home = AmberStartHomeWidget(store, theme_name="sakura")
            self.addCleanup(home.close)

            self.assertEqual(len(home.stage_cards), 6)
            self.assertTrue(home.warmup_feedback_box.isHidden())
            self.assertGreaterEqual(len(AMBER_WARMUP_QUESTIONS), 10)

            # 點選 3 秒熱身正解 → 立即展開白話解析並切換題目
            q0 = home.current_warmup()
            home.warmup_buttons[q0.correct_index].click()
            self.assertFalse(home.warmup_feedback_box.isHidden())
            self.assertIn("答对了", home.warmup_feedback_label.text())

            home.warmup_next_btn.click()
            self.assertTrue(home.warmup_feedback_box.isHidden())
            self.assertNotEqual(home.current_warmup().prompt, q0.prompt)

            # 點選「開始這堂微課」發出正確下一關鍵名；切深色主題正常無錯
            opened: list[str] = []
            home.start_lesson_requested.connect(opened.append)
            home.start_micro_btn.click()
            self.assertEqual(opened, ["kana_rows"])
            home.set_theme_name("starlight")
            home.set_live_context(mpv_connected=True, recent_game_name="ATRI")
            self.assertIn("mpv 已连线", home.mpv_row.title_label.text())

    def test_main_window_dual_mode_inline_skeleton_and_micro_lesson_completion(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, XDG_CONFIG_HOME=tmp, XDG_DATA_HOME=tmp),
            patch.object(MpvSubtitleBridge, "start"),
        ):
            cfg = AppConfig(
                auto_launch_anki=False,
                ws_enabled=False,
                auto_sync_known_words=False,
                clipboard_watch=False,
                capture_screenshot_on_mine=False,
                capture_audio_on_mine=False,
            )
            win = MainWindow(config=cfg, load_demo=True)
            try:
                # 1) 啟動預設進入「開始學習」首頁
                self.assertEqual(win._workspace_mode, "home")
                self.assertEqual(win.main_stack.currentIndex(), 0)

                # 2) 首頁一鍵跳過 Stage 0 → 進度更新並跳至 Stage 1
                win.amber_home.stage0_shortcut_btn.click()
                self.assertEqual(win.amber_home._next_concept_key, "skeleton_mod")

                # 3) 收到真實 mpv 台詞時自動切至「實戰伴讀」，並呈現內聯句子骨架與 3 格 Amber 語感卡
                win._on_mpv_subtitle(
                    MpvSubtitleEvent("外の世界を知りたいという想いは、募る一方だ", "測試動畫", "/tmp/a.mkv", 1.0, 4.0, 1)
                )
                self.assertEqual(win._workspace_mode, "live")
                self.assertEqual(win.main_stack.currentIndex(), 2)
                self.assertFalse(win.inline_skeleton_frame.isHidden())
                self.assertIn("主要部", win.inline_skeleton_label.text())
                self.assertEqual(len(getattr(win.lookup_panel, "_last_intuition_items", ())), 3)

                # 4) 切回首頁再點擊進入今日微課：預設可見 3 秒測驗、單變因實驗、遮字跟讀，按「過關並下一關」自動前進
                win._set_workspace_mode("home")
                self.assertEqual(win.main_stack.currentIndex(), 0)
                win.open_learning_blueprint(concept_key="skeleton_mod")
                dlg = win._blueprint_dialog
                self.assertIsNotNone(dlg)
                assert dlg is not None
                wb = dlg.study_map
                self.assertEqual(wb.selected_key(), "skeleton_mod")
                self.assertFalse(wb.quiz_frame.isHidden())
                self.assertFalse(wb.complete_next_btn.isHidden())

                wb.shadow_mask_btn.click()
                self.assertIn("已遮住日文", wb.reader.toPlainText())
                wb.shadow_mask_btn.click()

                wb.complete_next_btn.click()
                self.assertEqual(wb.selected_key(), "roles")
                self.assertIn("skeleton_mod", win.progress_store.get_completed_concepts())
                self.assertEqual(win.amber_home._next_concept_key, "roles")
            finally:
                win._force_quit = True
                win.close()


if __name__ == "__main__":
    unittest.main()
