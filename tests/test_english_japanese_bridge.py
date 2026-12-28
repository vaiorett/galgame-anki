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

from PySide6.QtCore import QPoint, QSize
from PySide6.QtWidgets import QApplication, QPushButton

from galgame_anki.adapters.mpv_bridge import (
    MpvSubtitleBridge,
    MpvSubtitleEvent,
    _clean_mpv_subtitle_text,
    _subtitle_snapshot,
)
from galgame_anki.config import AppConfig
from galgame_anki.core.anki_templates import BACK_TEMPLATE, CARD_CSS, FRONT_TEMPLATE, NOTE_TYPE_NAME
from galgame_anki.core.anki_unifier import AnkiUnifier
from galgame_anki.core.dictionary import DictionaryEngine
from galgame_anki.core.english_bridge import (
    detect_sentence_language,
    lemmatize_english_candidates,
    normalize_ipa,
)
from galgame_anki.core.english_grammar import _EN_GRAMMAR_BRIDGES
from galgame_anki.core.grammar_engine import OfflineGrammarEngine, build_web_ai_prompt
from galgame_anki.core.tokenizer import JapaneseTokenizer, Token
from galgame_anki.core.visual_motifs import (
    CONCEPT_MOTIF_SPECS,
    EMOTION_MOTIF_SPECS,
    FORCE_MOTIF_SPECS,
    SPATIAL_SCHEMA_SPECS,
    TIME_LOGIC_SPECS,
    VisualMotif,
    decompose_morphemes,
    resolve_english_visual_motif,
    resolve_japanese_visual_motif,
)
from galgame_anki.ui.lookup_popup import LookupDetailPanel, OverlayLookupPopup
from galgame_anki.ui.main_window import MainWindow
from galgame_anki.ui.settings_dialog import SettingsDialog
from galgame_anki.ui.word_memory_graph import (
    WordMemoryGraphWidget,
    build_english_memory_graph,
    build_japanese_memory_graph,
)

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
                (pitch_id, "守る", "まもる", "pitch", '{"pitches": ["2"]}'),
                (pitch_id, "世界", "せかい", "pitch", '{"pitches": ["1"]}'),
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
            self.assertIn("英语主干", ana.reading_order_hint)
            self.assertIn("日语相反", ana.reading_order_hint)
            self.assertEqual(ana.skeleton_topic, "We")
            self.assertIn("protect", ana.skeleton_predicate)
            self.assertTrue(any(h.pattern_id == "n4_nakereba" for h in ana.grammar_hits))
            prompt = build_web_ai_prompt("We have to protect this world.", target_word="protect")
            self.assertIn("英文视频", prompt)
            self.assertIn("地道日语", prompt)
            eng.close()

    def test_ecdict_import_ipa_proper_noun_and_semantic_triangulation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "dicts.db"
            eng = _seed_sample_jmdict(db_path)
            # 补充 JMdict / wty-ja-zh 测试「语义三角交叉验证」（awkward -> 気まずい 胜过 不味い）
            conn = sqlite3.connect(str(db_path))
            try:
                jmd_id = conn.execute("SELECT id FROM dictionaries WHERE name='JMdict'").fetchone()[0]
                zh_id = conn.execute("SELECT id FROM dictionaries WHERE name='wty-ja-zh'").fetchone()[0]
                jpdb_id = conn.execute("SELECT id FROM dictionaries WHERE name='JPDB'").fetchone()[0]
                conn.executemany(
                    "INSERT INTO terms (dict_id, term, reading, pos, glosses_json, score) VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (jmd_id, "不味い", "まずい", "adj-i", '["unappetizing; awkward; clumsy"]', 100),
                        (jmd_id, "気まずい", "きまずい", "adj-i", '["awkward; uncomfortable; embarrassed"]', 100),
                        (zh_id, "不味い", "まずい", "adj-i", '["不好吃的；难吃的"]', 100),
                        (zh_id, "気まずい", "きまずい", "adj-i", '["尴尬的；别扭的；难为情的"]', 100),
                    ],
                )
                conn.executemany(
                    "INSERT INTO term_meta (dict_id, term, reading, mode, data_json) VALUES (?, ?, ?, ?, ?)",
                    [
                        (jpdb_id, "不味い", "まずい", "freq", '{"frequency": 900}'),
                        (jpdb_id, "気まずい", "きまずい", "freq", '{"frequency": 2800}'),
                    ],
                )
                conn.commit()
            finally:
                conn.close()

            csv_path = Path(tmp) / "mini_ecdict.csv"
            csv_path.write_text(
                "word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio\n"
                "go,gәu,move from one place to another,v. 去；离开；进行,v:100,5,1,zk gk cet4,32,30,d:went/p:went/i:going/3:goes,,\n"
                "went,went,past tense of go,v. 去（go的过去式）,v:100,0,0,,200,180,0:go/1:p,,\n"
                "scream,skri:m,give a long loud cry,v. 尖叫；呼啸\\nn. 尖叫声,v:70/n:30,3,1,gk cet4,2600,2400,p:screamed/d:screamed/i:screaming/3:screams,,\n"
                "screaming,'skri:miŋ,making a loud piercing cry,adj. 尖叫的\\nv. 尖叫（scream的现在分词）,v:80,0,0,,5500,5200,0:scream/1:i,,\n"
                "wear,wɛә,have on one's body as clothing,n. 穿着；磨损\\nv. 穿；戴；磨损,v:70/n:30,4,1,zk gk cet4,850,800,p:wore/d:worn/i:wearing/3:wears,,\n"
                "record,'rekɔ:d,a thing constituting a piece of evidence,n. 记录；唱片\\nv. 录制；记载,n:60/v:40,5,1,zk gk cet4,320,310,p:recorded/d:recorded/i:recording/3:records,,\n"
                "awkward,'ɔ:kwәd,causing difficulty or embarrassment,adj. 尴尬的；笨拙的；别扭的,a:100,3,1,gk cet4 cet6,3200,3100,,,\n"
                "protect,prә'tekt,keep safe from harm,v. 保护；防护；保卫,v:100,4,1,zk gk cet4,900,880,p:protected/i:protecting,,\n"
                "protection,prә'tekʃәn,the action of protecting,n. 保护；防卫,n:100,4,1,cet4,1200,1100,,,\n"
                "protective,prә'tektiv,intended to protect,adj. 保护的；防护的,a:100,2,0,cet6,4200,4100,,,\n",
                encoding="utf-8",
            )
            info = eng.import_ecdict_csv(csv_path)
            self.assertEqual(info["entry_count"], 10)

            # 1) IPA 规范化（' -> ˈ, ә -> ə）与屈折表面形音标优先
            self.assertEqual(normalize_ipa("prә'tekt"), "/prəˈtekt/")
            m_went = eng.lookup_english("went")
            self.assertIsNotNone(m_went)
            self.assertEqual(m_went.english_bridge.display_ipa, "/went/")
            self.assertEqual(m_went.lemma, "go")

            m_scr = eng.lookup_english("screaming")
            self.assertIsNotNone(m_scr)
            self.assertEqual(m_scr.lemma, "scream")
            self.assertEqual(m_scr.english_bridge.display_ipa, "/ˈskriːmiŋ/")
            self.assertIn("尖叫", m_scr.english_bridge.zh_gloss)

            # 2) 语境词性重排（to record 优先动词释义，the record 优先名词释义）
            m_rec_v = eng.lookup_english("record", pos_hint="v")
            self.assertIsNotNone(m_rec_v)
            self.assertTrue(m_rec_v.english_bridge.zh_gloss.startswith("v."))
            m_rec_n = eng.lookup_english("record", pos_hint="n")
            self.assertIsNotNone(m_rec_n)
            self.assertTrue(m_rec_n.english_bridge.zh_gloss.startswith("n."))

            # 3) 词族联想 + 难度标签
            m_prot = eng.lookup_english("protect")
            self.assertIsNotNone(m_prot)
            self.assertIn("★", m_prot.english_bridge.difficulty_tag)
            fam_words = {item[0] for item in m_prot.english_bridge.word_family}
            self.assertTrue(bool(fam_words & {"protection", "protective"}))

            # 4) 句中大写专有名词防乱翻（Eurycleia 绝不误译为乱码词条）
            tok_eng = JapaneseTokenizer(eng)
            sent_prop = tok_eng.tokenize("Tell Eurycleia to stay quiet.")
            tok_eury = next(t for t in sent_prop.tokens if t.surface == "Eurycleia")
            self.assertIsNotNone(tok_eury.lookup)
            self.assertTrue(tok_eury.lookup.english_bridge.is_proper_noun)
            self.assertIn("专有名词", tok_eury.lookup.english_bridge.zh_gloss)

            # 5) 语义三角交叉验证：awkward 优先匹配「気まずい（尴尬的）」而非「不味い（不好吃的）」
            eng.english_bridge._index_ready = False
            eng.english_bridge.ensure_reverse_index_ready(async_if_large=False)
            m_awk = eng.lookup_english("awkward")
            self.assertIsNotNone(m_awk)
            self.assertTrue(m_awk.english_bridge.ja_links)
            self.assertEqual(m_awk.english_bridge.ja_links[0].term, "気まずい")
            eng.close()

    def test_function_words_and_spatial_prepositions_offline_zero_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            tok_eng = JapaneseTokenizer(eng)
            raw = "Although you yourselves would walk through that door, we should protect it."
            sent = tok_eng.tokenize(raw)
            by_low = {t.surface.lower(): t for t in sent.tokens if t.surface.strip()}
            for w in ("would", "through", "should"):
                tok = by_low[w]
                self.assertTrue(tok.is_function_word, f"{w} should remain function word for 1T")
                self.assertIsNotNone(tok.lookup, f"{w} must have offline lookup")
                br = tok.lookup.english_bridge
                self.assertIsNotNone(br)
                self.assertTrue(bool(br.zh_gloss), f"{w} missing zh_gloss")
                self.assertTrue(bool(br.display_ipa), f"{w} missing IPA")
            for w in ("although", "yourselves"):
                tok = by_low[w]
                self.assertIsNotNone(tok.lookup)
                self.assertTrue(bool(tok.lookup.english_bridge.zh_gloss))
                self.assertTrue(bool(tok.lookup.english_bridge.display_ipa))
            self.assertEqual(by_low["through"].lookup.english_bridge.spatial_schema, "through")
            eng.close()

    def test_english_grammar_30_bridges_verified_against_blueprint(self) -> None:
        grammar = OfflineGrammarEngine()
        valid_ids = {str(p.get("id")) for p in grammar.patterns}
        self.assertGreaterEqual(len(_EN_GRAMMAR_BRIDGES), 28)
        for rule in _EN_GRAMMAR_BRIDGES:
            pid = rule[1]
            self.assertIn(
                pid,
                valid_ids,
                f"English grammar bridge pattern_id {pid!r} not found in grammar_blueprint.json",
            )

        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            tok_eng = JapaneseTokenizer(eng)

            # 被动态 + 动作进行 + 条件反事实 + 建议
            cases = [
                ("The city was destroyed by fire.", "n4_passive"),
                ("She is screaming in the dark.", "n5_teiru"),
                ("You had better leave before sunset.", "n5_houga_ii"),
                ("Even though it rained, we kept walking.", "n4_noni"),
                ("Even if it rains, we will go.", "n4_temo"),
                ("He used to live near the sea.", "n5_koto_ga_aru"),
            ]
            for sentence, expected_pid in cases:
                s = tok_eng.tokenize(sentence)
                ana = grammar.analyze(s)
                self.assertTrue(
                    any(h.pattern_id == expected_pid for h in ana.grammar_hits),
                    f"Expected {expected_pid} for {sentence!r}, got {[h.pattern_id for h in ana.grammar_hits]}",
                )
                self.assertTrue(bool(ana.skeleton_predicate), f"Missing SVO skeleton for {sentence!r}")
                self.assertTrue(bool(ana.token_grammar_badges), f"Missing token_grammar_badges for {sentence!r}")
            eng.close()

    def test_mpv_ass_html_subtitle_sanitizer(self) -> None:
        dirty = r"{\an8}{\i1}<i>Don't</i> look back,\N<font color='#ffff00'><b>run!</b></font>{\i0}"
        cleaned = _clean_mpv_subtitle_text(dirty)
        self.assertEqual(cleaned, "Don't look back, run!")

    def test_anki_template_en_card_and_unifier_protects_lang_en(self) -> None:
        self.assertIn('data-tags="{{Tags}}"', FRONT_TEMPLATE)
        self.assertIn('data-tags="{{Tags}}"', BACK_TEMPLATE)
        self.assertIn(".is-en-card", CARD_CSS)
        self.assertIn("ja-reading-bracket", BACK_TEMPLATE)
        self.assertIn("🇯🇵 日语联动记忆", BACK_TEMPLATE)

        # 验证 AnkiUnifier 严格跳过带 lang-en 标签的英文卡（绝不覆盖或迁入日语牌组）
        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            fake_anki = MagicMock()
            fake_anki.deck_names.return_value = ["Galgame日语"]
            fake_anki.find_notes.return_value = [101, 102]
            fake_anki.notes_info.return_value = [
                {
                    "noteId": 101,
                    "modelName": NOTE_TYPE_NAME,
                    "tags": ["lang-en", "en-ja-bridge"],
                    "cards": [1001],
                    "fields": {
                        "TargetWord": {"value": "protect"},
                        "TargetReading": {"value": "/prəˈtekt/"},
                        "Sentence": {"value": "We have to 【protect】 this world."},
                        "DefinitionBilingual": {"value": "保护；守护"},
                        "SentenceTranslation": {"value": "我们必须保护这个世界。"},
                        "WordUsage": {"value": "<div>en usage</div>"},
                        "AIGrammarNotes": {"value": ""},
                        "RelatedWords": {"value": ""},
                        "PitchAccent": {"value": ""},
                        "PitchGraph": {"value": ""},
                    },
                },
                {
                    "noteId": 102,
                    "modelName": NOTE_TYPE_NAME,
                    "tags": ["galgame-anki"],
                    "cards": [1002],
                    "fields": {
                        "TargetWord": {"value": "守る"},
                        "TargetReading": {"value": "まもる"},
                        "Sentence": {"value": "この世界を【守る】。"},
                        "DefinitionBilingual": {"value": "保护；守护"},
                        "SentenceTranslation": {"value": "保护这个世界。"},
                        "WordUsage": {"value": "<h3>守る</h3>"},
                        "AIGrammarNotes": {"value": ""},
                        "RelatedWords": {"value": ""},
                        "PitchAccent": {"value": "2"},
                        "PitchGraph": {"value": "<svg></svg>"},
                    },
                },
            ]
            unifier = AnkiUnifier(fake_anki, eng, OfflineGrammarEngine(), target_deck="Galgame日语")
            rep = unifier.scan()
            self.assertEqual(rep.total_notes, 1)
            self.assertEqual([n["noteId"] for n in rep._raw_notes], [102])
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
            self.assertFalse(popup.memory_graph.isHidden())
            self.assertFalse(popup.ja_bridge_label.isHidden())
            self.assertIn("ナイーブ", popup.ja_bridge_label.text())
            self.assertTrue(popup.pitch_widget.isHidden())

            # 关闭联想图形后，降级回紧凑文字行仍完整呈现 🇯🇵 对应词
            popup.set_show_memory_graph(False)
            self.assertTrue(popup.memory_graph.isHidden())
            self.assertIn("🇯🇵", popup.ja_bridge_label.text())

            # 测试悬停浮窗原地翻转查阅对应日语词 + 返回原英文词
            popup.set_show_memory_graph(True)
            m_ja = eng.lookup_exact_or_deinflect("守る", lemma_hint="守る")
            ja_tok = Token(
                surface="守る",
                lemma="守る",
                reading="まもる",
                start=0,
                end=0,
                lookup=m_ja,
                language="ja",
            )
            popup.peek_japanese_token(ja_tok, "bilingual", False, en_hint="protect")
            self.assertEqual(popup.title_label.text(), "守る")
            self.assertIn("EN · protect", popup.origin_label.text())
            back_btns = [b for b in popup.alt_bar.findChildren(QPushButton) if b.text().startswith("← 返回")]
            self.assertEqual(len(back_btns), 1)
            back_btns[0].click()
            self.assertEqual(popup.title_label.text(), "naive")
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

            with (
                patch.object(MainWindow, "_background_sync_anki", lambda self, *a, **kw: None),
                patch.object(MpvSubtitleBridge, "start", lambda self: None),
            ):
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

                # 3) 测试英文视频中点击日语节点原地收录 → 写入 Galgame日语 且不误切英文原句
                ja_peek = Token(
                    surface="守ら",
                    lemma="守る",
                    reading="まもる",
                    start=0,
                    end=0,
                    lookup=win.dictionary.lookup_exact_or_deinflect("守る", lemma_hint="守る"),
                    language="ja",
                )
                captured.clear()
                win._mine_record_token(rec, ja_peek, force_forge=False)
                win.thread_pool.waitForDone(5000)
                _APP.processEvents()
                self.assertEqual(captured.get("deck_name"), "Galgame日语")
                ja_payload = captured.get("payload")
                self.assertIsNotNone(ja_payload)
                self.assertIn("【守ら】", ja_payload.sentence)
                self.assertNotIn("lang-en", ja_payload.tags)

                # 4) 测试「用日语拆解这句 →」直接把日语对照送入日语分词与 Amber 骨架
                win._open_japanese_parallel_sentence()
                self.assertIsNotNone(win._current_record)
                self.assertEqual(win._current_record.tokenized.language, "ja")
                self.assertEqual(win._current_record.raw_text, "この世界を守らなければならない。")
                self.assertEqual(win.inline_skeleton_tag.text(), "句子骨架")

                # 5) 测试 SettingsDialog 英文视频牌组读写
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

    def test_word_memory_graph_renders_mindmap_and_spatial_schemas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = _seed_sample_jmdict(Path(tmp) / "dicts.db")
            # 1) 英文核心词思维导图
            m_prot = eng.lookup_english("protect", known_words={"守る"})
            self.assertIsNotNone(m_prot)
            gd_prot = build_english_memory_graph(m_prot.english_bridge)
            self.assertIsNotNone(gd_prot)
            self.assertEqual(gd_prot.center_title, "protect")
            self.assertTrue(any(n.kind == "ja" for n in gd_prot.nodes))

            gw = WordMemoryGraphWidget(compact=True, theme_name="starlight")
            gw.set_graph_data(gd_prot)
            gw.resize(QSize(380, 128))
            pix1 = gw.grab()
            self.assertFalse(pix1.isNull())

            # 2) 空间介词意象图式（through / over / in / on / between）
            for prep in ("through", "over", "in", "on", "between"):
                m_prep = eng.lookup_english(prep)
                self.assertIsNotNone(m_prep)
                gd_prep = build_english_memory_graph(m_prep.english_bridge)
                self.assertIsNotNone(gd_prep)
                self.assertEqual(gd_prep.spatial_schema, prep)
                gw.set_graph_data(gd_prep)
                pix_p = gw.grab()
                self.assertFalse(pix_p.isNull())

            # 3) 日语微图谱
            gd_ja = build_japanese_memory_graph("守る", "まもる", en_hint="protect")
            self.assertIsNotNone(gd_ja)
            gw.set_graph_data(gd_ja)
            pix_ja = gw.grab()
            self.assertFalse(pix_ja.isNull())
            gw.deleteLater()
            eng.close()

    def test_universal_six_family_visual_motifs_and_japanese_particles(self) -> None:
        # 1) 词根词缀积木拆解 + 防假拆词守卫
        b_unpred = decompose_morphemes("unpredictable")
        self.assertEqual([x[0] for x in b_unpred], ["un-", "pre-", "dict", "-able"])
        b_uncomf = decompose_morphemes("uncomfortable")
        self.assertEqual([x[0] for x in b_uncomf], ["un-", "comfort", "-able"])
        b_trans = decompose_morphemes("transportation")
        self.assertEqual([x[0] for x in b_trans], ["trans-", "port", "-ation"])
        b_inter = decompose_morphemes("international")
        self.assertEqual([x[0] for x in b_inter], ["inter-", "nation", "-al"])
        for false_pos in ("uncle", "under", "water", "press", "single", "finger", "forest", "understand"):
            self.assertEqual(decompose_morphemes(false_pos), (), f"False split on {false_pos}")

        # 2) 动词短语小品词空间继承 + 专有名词不强行画图
        for phrase, exp_sid in (
            ("give up", "up"),
            ("figure out", "out"),
            ("break down", "down"),
            ("get over", "over"),
            ("fall apart", "apart"),
            ("hold back", "back"),
            ("put off", "off"),
            ("walk away", "away"),
        ):
            m = resolve_english_visual_motif(phrase)
            self.assertIsNotNone(m, f"Missing motif for phrase {phrase}")
            self.assertEqual(m.family, "spatial")
            self.assertEqual(m.motif_id, exp_sid)
        self.assertIsNone(resolve_english_visual_motif("Eurycleia", is_proper_noun=True))

        # 3) 覆盖六大家族典型词路由精度
        checks = [
            ("protect", "force", "shield"),
            ("destroy", "force", "shatter"),
            ("pour", "force", "pour"),
            ("scream", "force", "sound"),
            ("escape", "force", "escape"),
            ("often", "scale", "freq"),
            ("must", "scale", "modal"),
            ("freezing", "scale", "temp"),
            ("awkward", "emotion", "awkward"),
            ("misery", "emotion", "sad"),
            ("stink", "emotion", "disgust"),
            ("although", "time_logic", "logic_contrast"),
            ("since", "time_logic", "time_since"),
            ("until", "time_logic", "time_until"),
            ("fire", "concept", "fire"),
            ("ax", "concept", "blade"),
            ("world", "concept", "world"),
            ("unpredictable", "morpheme", "blocks"),
        ]
        for w, exp_fam, exp_id in checks:
            vm = resolve_english_visual_motif(w)
            self.assertIsNotNone(vm, f"No visual motif for {w}")
            self.assertEqual((vm.family, vm.motif_id), (exp_fam, exp_id), f"Mismatch for {w}")

        # 4) 日语 16+ 核心助词与实词图形联想
        grammar = OfflineGrammarEngine()
        for p_surf in ("に", "で", "を", "へ", "から", "まで", "より", "の", "は", "が", "と", "や", "のに", "けど", "ながら", "ばかり", "だけ", "しか"):
            vm_ja = resolve_japanese_visual_motif(p_surf, particle_surface=p_surf)
            self.assertIsNotNone(vm_ja, f"Missing Japanese particle motif for {p_surf}")
        p_de = grammar.get_particle_info("で")
        gd_de = build_japanese_memory_graph("で", "で", particle_info=p_de)
        self.assertIsNotNone(gd_de)
        self.assertEqual(gd_de.effective_motif.motif_id, "inside")

        # 5) 全量 115+ 矢量图形在深/浅双主题离屏渲染零报错
        all_motifs: list[VisualMotif] = []
        for sid, (t, cap) in SPATIAL_SCHEMA_SPECS.items():
            all_motifs.append(VisualMotif("spatial", sid, t, cap))
        for fid, (t, cap) in FORCE_MOTIF_SPECS.items():
            all_motifs.append(VisualMotif("force", fid, t, cap))
        for eid, (t, cap) in EMOTION_MOTIF_SPECS.items():
            all_motifs.append(VisualMotif("emotion", eid, t, cap))
        for tid, (t, cap) in TIME_LOGIC_SPECS.items():
            all_motifs.append(VisualMotif("time_logic", tid, t, cap))
        for cid, (t, cap) in CONCEPT_MOTIF_SPECS.items():
            all_motifs.append(VisualMotif("concept", cid, t, cap))
        all_motifs.append(
            VisualMotif("scale", "freq", "often · ~70%", "频率刻度", scale_value=0.72, scale_left="0%", scale_right="100%", scale_marker="often")
        )
        all_motifs.append(
            VisualMotif(
                "morpheme", "blocks", "unpredictable", "不+预先+说+可",
                morpheme_blocks=b_unpred, morpheme_summary="不 + 预先 + 说 + 可 = 无法预测的",
            )
        )
        self.assertGreaterEqual(len(all_motifs), 105)

        from galgame_anki.ui.word_memory_graph import MemoryGraphData, MemoryGraphNode

        for theme in ("starlight", "sakura"):
            gw = WordMemoryGraphWidget(compact=True, theme_name=theme)
            for vm in all_motifs:
                gd = MemoryGraphData(
                    center_title="test",
                    nodes=[MemoryGraphNode(label="🇯🇵 守る", sub_label="保护", edge_tag="核心", kind="ja", target_term="守る")],
                    visual_motif=vm,
                    header_hint=vm.header_hint or "测试图谱",
                )
                gw.set_graph_data(gd)
                gw.resize(QSize(384, gw.height()))
                pix = gw.grab()
                self.assertFalse(pix.isNull())
            gw.deleteLater()


if __name__ == "__main__":
    unittest.main()
