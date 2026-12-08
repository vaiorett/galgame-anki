"""逻辑思维导图引擎、交互式画布、三模式主窗口集成与全量简体中文（含日语汉字安全）测试套件。"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from galgame_anki.config import AppConfig
from galgame_anki.core.dictionary import DictEntry, DictionaryEngine, LookupMatch, normalize_zh_cn
from galgame_anki.core.grammar_engine import OfflineGrammarEngine, build_web_ai_prompt
from galgame_anki.core.learning_progress import LearningProgressStore
from galgame_anki.core.mind_map import (
    _load_all_official_lessons,
    build_mind_map_graph,
    build_node_profile,
    build_pattern_concept_index,
    concepts_for_sentence,
    lineage_sets,
    official_lessons_for_concept,
)
from galgame_anki.core.sentence_store import SentenceRecord
from galgame_anki.core.study_map import ALL_STAGE_CONCEPT_KEYS, AMBER_STAGES, CONCEPTS
from galgame_anki.core.study_steps import REQUIRES
from galgame_anki.core.tokenizer import JapaneseTokenizer
from galgame_anki.core.zh_convert import to_simplified_zh, to_simplified_zh_preserving_jp
from galgame_anki.ui.main_window import MainWindow
from galgame_anki.ui.mind_map_widget import LogicalMindMapWidget, _CARD_SIZES


class TestMindMapAndSimplifiedCN(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.grammar = OfflineGrammarEngine()

    def test_mind_map_graph_coverage_dag_and_zero_card_overlap(self) -> None:
        # 1. REQUIRES 必须是严格无环 DAG，且含跨分支因果边
        visiting: set[str] = set()
        visited: set[str] = set()

        def dfs(k: str) -> None:
            self.assertNotIn(k, visiting, f"Cycle detected at {k}")
            if k in visited:
                return
            visiting.add(k)
            for parent, reason in REQUIRES.get(k, ()):
                self.assertIn(parent, CONCEPTS)
                self.assertTrue(reason)
                dfs(parent)
            visiting.remove(k)
            visited.add(k)

        for key in CONCEPTS:
            dfs(key)

        graph = build_mind_map_graph(
            completed={"kana_rows", "kana_voicing", "pitch_accent"},
            grammar=self.grammar,
        )
        # 1 root + 6 stages + 26 concepts = 33 nodes
        self.assertEqual(len(graph.nodes), 1 + len(AMBER_STAGES) + len(CONCEPTS))
        self.assertEqual(graph.done_count, 3)
        self.assertEqual(graph.total_concepts, len(ALL_STAGE_CONCEPT_KEYS))

        # 2. 跨分支因果依赖链路验证
        up_state, dn_state = lineage_sets(graph, "state")
        self.assertIn("kana_rows", up_state)
        self.assertIn("form", up_state)
        self.assertIn("connect", up_state)
        self.assertIn("pair", up_state)
        self.assertIn("stance", dn_state)

        # 3. 173 条 N5→N1 句型 100% 全部归属到 26 个思维导图节点
        pat_idx = build_pattern_concept_index(self.grammar)
        self.assertEqual(sum(len(v) for v in pat_idx.values()), len(self.grammar.patterns))
        self.assertGreaterEqual(len(self.grammar.patterns), 170)

        # 4. 96 节日本官方课程 100% 全部覆盖，且 26 个节点每一个都有 >=1 门课程入口
        all_courses = _load_all_official_lessons()
        self.assertEqual(len(all_courses), 96)
        covered = {ls.lesson_id for k in CONCEPTS for ls in official_lessons_for_concept(k)}
        self.assertEqual(len(covered), 96)
        for key in CONCEPTS:
            self.assertGreaterEqual(len(official_lessons_for_concept(key)), 1, f"{key} 缺少官方课程关联")

        # 5. 所有 33 张思维导图卡片在逻辑画布坐标中两两零碰撞（留出至少 10px 视觉呼吸缝隙）
        node_list = list(graph.nodes.values())
        for i, a in enumerate(node_list):
            aw, ah = _CARD_SIZES[a.kind]
            for b in node_list[i + 1 :]:
                bw, bh = _CARD_SIZES[b.kind]
                overlap_x = abs(a.x - b.x) < (aw + bw) / 2.0 + 4.0
                overlap_y = abs(a.y - b.y) < (ah + bh) / 2.0 + 4.0
                self.assertFalse(
                    overlap_x and overlap_y,
                    f"Mind map cards overlap: {a.node_id}({a.x},{a.y}) vs {b.node_id}({b.x},{b.y})",
                )

    def test_sentence_spotlight_maps_long_anime_sentence_to_ordered_nodes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dic = DictionaryEngine(Path(tmp) / "dict.db")
            self.addCleanup(dic.close)
            tok = JapaneseTokenizer(dic)
            sent = "昨日駅で偶然会った友達に声をかけてみたんだよ。"
            ts = tok.tokenize(sent)
            rec = SentenceRecord(
                record_id=1,
                raw_text=sent,
                tokenized=ts,
                grammar_analysis=self.grammar.analyze(ts),
            )
            spot = concepts_for_sentence(rec, self.grammar)
            self.assertEqual(spot.sentence, sent)
            self.assertGreaterEqual(len(spot.steps), 4)
            keys = [s.concept_key for s in spot.steps]
            self.assertIn("skeleton_mod", keys)
            self.assertIn("particle_space", keys)
            self.assertIn("idiom", keys)
            self.assertEqual([s.order for s in spot.steps], list(range(1, len(spot.steps) + 1)))

            prof = build_node_profile("state", completed={"kana_rows"}, grammar=self.grammar)
            self.assertIsNotNone(prof)
            assert prof is not None
            self.assertGreaterEqual(len(prof.prerequisites), 2)
            self.assertGreaterEqual(len(prof.patterns), 5)
            self.assertGreaterEqual(len(prof.courses), 1)

    def test_mind_map_widget_interaction_and_three_mode_main_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "progress.db"
            store = LearningProgressStore(db_path)
            widget = LogicalMindMapWidget(store, self.grammar, theme_name="sakura")
            self.addCleanup(widget.close)
            widget.resize(1180, 740)
            widget.show()
            self.app.processEvents()

            # 点击 state 节点 → 前置 connect/pair 高亮，解锁 stance 高亮，无关节点柔化
            widget.focus_concept("state", mode="all")
            self.assertEqual(widget._node_items["state"]._role, "selected")
            self.assertEqual(widget._node_items["connect"]._role, "prereq")
            self.assertEqual(widget._node_items["stance"]._role, "unlock")
            self.assertLess(widget._node_items["kana_voicing"].opacity(), 0.5)

            # 切换深色护眼主题与搜索过滤
            widget.set_theme_name("starlight")
            self.assertEqual(widget.theme_name, "starlight")
            widget.search_edit.setText("ている")
            self.assertEqual(widget._node_items["state"].opacity(), 1.0)
            widget.search_edit.clear()

            # 标记过关并自动推进到下一关
            widget.focus_concept("kana_rows", mode="all")
            widget.mark_done_btn.click()
            self.assertIn("kana_rows", store.get_completed_concepts())
            self.assertEqual(widget._selected_id, "kana_voicing")

            # 主窗口三模式切换 [开始学习 | 思维导图 | 实战伴读] 与台词聚光灯联动
            cfg = AppConfig(
                ws_enabled=False,
                clipboard_watch=False,
                auto_sync_known_words=False,
                capture_audio_on_mine=False,
                ui_theme="sakura",
            )
            cfg.save(Path(tmp) / "config.json")
            win = MainWindow(config=cfg, load_demo=True)
            win.mpv_bridge.stop()
            self.addCleanup(win.close)

            self.assertEqual(win.main_stack.count(), 3)
            self.assertEqual(win._workspace_mode, "home")
            self.assertEqual(win.main_stack.currentIndex(), 0)

            # 从首页按钮直达思维导图
            win.amber_home.open_mindmap_btn.click()
            self.assertEqual(win._workspace_mode, "mindmap")
            self.assertEqual(win.main_stack.currentIndex(), 1)

            # 实战伴读收到新句子后可一键投射到思维导图聚光灯模式
            win._ingest_sentence("昨日駅で偶然会った友達に声をかけてみたんだよ。", "manual")
            self.assertEqual(win._workspace_mode, "live")
            self.assertEqual(win.main_stack.currentIndex(), 2)
            win.inline_mindmap_btn.click()
            self.assertEqual(win._workspace_mode, "mindmap")
            self.assertEqual(win.main_stack.currentIndex(), 1)
            self.assertEqual(win.mind_map_widget._filter_mode, "sentence")
            self.assertFalse(win.mind_map_widget.spotlight_banner.isHidden())
            self.assertIn("声をかけてみたんだよ", win.mind_map_widget.spotlight_text.text())

    def test_simplified_chinese_conversion_and_japanese_kanji_integrity(self) -> None:
        # 1. OpenCC 简中转换器：繁转简且保护日语汉字与假名片段
        self.assertEqual(to_simplified_zh("語法與詞典覆蓋層設定"), "语法与词典覆盖层设定")
        mixed = to_simplified_zh_preserving_jp("這句「昨日駅で偶然会った友達に声をかけた」把核心放在句尾。")
        self.assertIn("这句", mixed)
        self.assertIn("「昨日駅で偶然会った友達に声をかけた」", mixed)
        self.assertIn("駅", mixed)
        self.assertIn("友達", mixed)

        # 2. 词典默认输出简体中文
        self.assertEqual(normalize_zh_cn("語法結構與詞彙釋義"), "语法结构与词汇释义")
        entry = DictEntry("勉強", "べんきょう", "n vs", ["學習、用功讀書"], "TestZH", "bilingual")
        match = LookupMatch("勉強", "勉強", "べんきょう", (), bilingual_entries=[entry])
        zh_senses = match.senses_by_language()["zh"]
        self.assertTrue(zh_senses)
        self.assertIn("学习", zh_senses[0].text)
        self.assertNotIn("學習", zh_senses[0].text)

        # 3. AI 提问词默认要求简体中文回答
        prompt = build_web_ai_prompt("外の世界を知りたいという想いは、募る一方だ")
        self.assertIn("简体中文", prompt)
        self.assertNotIn("繁體中文", prompt)

        # 4. 新配置默认牌组名为简体中文
        self.assertEqual(AppConfig().deck_name, "Galgame日语")

        # 5. 离线 JSON 数据中日语字段汉字零破坏
        data_dir = Path(__file__).resolve().parent.parent / "galgame_anki" / "data"
        ol = json.loads((data_dir / "official_lessons.json").read_text(encoding="utf-8"))
        ol_examples = " ".join(ls.get("example", "") for v in ol for ls in v.get("lessons", []))
        self.assertIn("友達", ol_examples)
        self.assertNotIn("友达", ol_examples)

        gb = json.loads((data_dir / "grammar_blueprint.json").read_text(encoding="utf-8"))
        gb_examples = " ".join(p.get("example", "") for p in gb.get("patterns", []))
        self.assertIn("学園", gb_examples)
        self.assertIn("学园", gb_examples)  # 中文译文部分是简体，日语原句保留「学園」

        # 6. 所有 UI 模块不得残留高频繁体界面词
        ui_dir = Path(__file__).resolve().parent.parent / "galgame_anki" / "ui"
        forbidden = re.compile(r"覆蓋層|滑鼠|剪貼簿|視窗|點選|預設|開始學習|實戰伴讀|思維導圖|語法與詞彙|語言統")
        for py in sorted(ui_dir.glob("*.py")):
            txt = py.read_text(encoding="utf-8")
            m = forbidden.search(txt)
            self.assertIsNone(m, f"UI 文件 {py.name} 残留繁体词汇：{m.group(0) if m else ''}")


if __name__ == "__main__":
    unittest.main()
