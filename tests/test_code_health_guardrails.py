"""全仓代码健康与性能守卫测试：拦截 QSS 语法错误、字典重复键、超标字重与打包遗漏。"""

from __future__ import annotations

import ast
import os
import re
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import qInstallMessageHandler
from PySide6.QtWidgets import QApplication

from galgame_anki.core.grammar_engine import OfflineGrammarEngine
from galgame_anki.core.japanese_reference import reference_topics
from galgame_anki.core.learning_progress import LearningProgressStore
from galgame_anki.core.mind_map import build_pattern_concept_index
from galgame_anki.core.visual_motifs import resolve_english_visual_motif
from galgame_anki.ui.amber_home_widget import AmberStartHomeWidget

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestCodeHealthGuardrails(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_no_duplicate_string_dict_keys_in_package(self) -> None:
        duplicates: list[tuple[str, int, list[str]]] = []
        for path in sorted((REPO_ROOT / "galgame_anki").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict):
                    keys = [
                        k.value
                        for k in node.keys
                        if isinstance(k, ast.Constant) and isinstance(k.value, str)
                    ]
                    if len(keys) != len(set(keys)):
                        dups = sorted({k for k in keys if keys.count(k) > 1})
                        duplicates.append((str(path.relative_to(REPO_ROOT)), node.lineno, dups))
        self.assertEqual(duplicates, [], f"发现字典重复键覆盖：{duplicates}")

    def test_no_heavy_font_weights_in_ui(self) -> None:
        heavy: list[tuple[str, str]] = []
        for path in sorted((REPO_ROOT / "galgame_anki" / "ui").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"font-weight\s*:\s*(\d+|bold)", text, re.IGNORECASE):
                raw = match.group(1).lower()
                if raw == "bold" or (raw.isdigit() and int(raw) > 500):
                    heavy.append((path.name, match.group(0)))
        self.assertEqual(heavy, [], f"UI 样式不允许 font-weight > 500 或 bold：{heavy}")

    def test_amber_warmup_feedback_emits_zero_qss_parse_warnings(self) -> None:
        qss_errors: list[str] = []

        def _handler(_mode, _ctx, msg: str) -> None:
            if "Could not parse stylesheet" in msg:
                qss_errors.append(msg)

        prev = qInstallMessageHandler(_handler)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = LearningProgressStore(Path(tmp) / "progress.db")
                self.addCleanup(store.close)
                home = AmberStartHomeWidget(store, theme_name="starlight")
                self.addCleanup(home.deleteLater)
                q0 = home.current_warmup()
                home.warmup_buttons[q0.correct_index].click()
                home.set_theme_name("sakura")
                home.warmup_buttons[(q0.correct_index + 1) % len(home.warmup_buttons)].click()
        finally:
            qInstallMessageHandler(prev)
        self.assertEqual(qss_errors, [], f"检测到 Qt QSS 解析错误：{qss_errors}")

    def test_visual_motif_deduplicated_meanings_and_packaging_assets(self) -> None:
        self.assertEqual(resolve_english_visual_motif("shelter").motif_id, "shield")
        self.assertEqual(resolve_english_visual_motif("explode").motif_id, "shatter")
        self.assertEqual(resolve_english_visual_motif("bloom").motif_id, "expand")

        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("data/*.json", pyproject)
        self.assertIn("data/*.png", pyproject)
        self.assertIn("data/*.svg", pyproject)

    def test_reference_topics_and_pattern_index_cache_consistency(self) -> None:
        grammar = OfflineGrammarEngine()
        t1 = reference_topics(grammar)
        t2 = reference_topics(grammar)
        self.assertEqual(t1, t2)
        self.assertIsNot(t1, t2)  # 返回独立列表，防止调用方误改缓存
        idx1 = build_pattern_concept_index(grammar)
        idx2 = build_pattern_concept_index(grammar)
        self.assertIs(idx1, idx2)
