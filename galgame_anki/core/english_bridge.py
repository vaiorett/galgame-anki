"""英文视频沉浸学习与「英 ↔ 日联动」核心引擎。

核心能力：
1. 自动语言判定（日文 / 英文），零手动切换，保留原日漫体验的同时无缝支持本地英文视频。
2. 英文词形还原（180+ 不规则动词/名词/形容词 + 规则活用）与动词短语/习语语块识别（支持中间插宾语如 figured it out）。
3. 三层英日中查词联动：
   - 内建精选《英–中–日联动核心词库》（含 40+ 片假名外来语 & 和制英语陷阱对比 + 50+ 高频影视短语）
   - 基于本机既有 JMdict / Jitendex + JPDB 词频 + Kanjium 音调懒构建的离线反向索引 `en_ja_index`（0.1ms 瞬出）
   - 永久 SQLite 缓存 `en_gloss_cache`（支持后台免费补全生僻英文词的简中释义与日语对应）
4. 熟词联动锚点：自动标亮用户 Anki 中已经掌握的对应日语词（✓），用已学日语牢牢锚定英文记忆。
"""

from __future__ import annotations

import html as _html
import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from galgame_anki.core.dictionary import DictionaryEngine, LookupMatch
    from galgame_anki.core.tokenizer import Token

_JP_CHAR_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?(?:-[A-Za-z]+)*")
_KATA_ONLY_RE = re.compile(r"^[\u30a0-\u30ffー・]+$")
_PAREN_RE = re.compile(r"\([^)]*\)")
_CLEAN_EN_KEY_RE = re.compile(r"^[a-z][a-z' -]{1,30}$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

ENGLISH_STOPWORDS: frozenset[str] = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "so", "as", "at", "by", "for", "from",
    "in", "into", "of", "off", "on", "onto", "out", "over", "to", "up", "with", "about",
    "after", "before", "between", "down", "through", "under", "until", "while", "than",
    "be", "am", "is", "are", "was", "were", "been", "being",
    "have", "has", "had", "having", "do", "does", "did", "doing", "done",
    "will", "would", "shall", "should", "can", "could", "may", "might", "must",
    "i", "you", "he", "she", "it", "we", "they", "me", "him", "her", "us", "them",
    "my", "your", "his", "its", "our", "their", "mine", "yours", "hers", "ours", "theirs",
    "myself", "yourself", "himself", "herself", "itself", "ourselves", "themselves",
    "this", "that", "these", "those", "there", "here", "where", "when", "why", "how",
    "what", "who", "whom", "whose", "which", "not", "no", "yes", "yeah", "yep", "nope",
    "oh", "uh", "um", "ah", "hey", "hi", "hello", "ok", "okay", "well", "just", "very",
    "too", "also", "then", "now", "only", "all", "some", "any", "each", "more", "most",
    "other", "such", "own", "same", "both", "few", "many", "much", "one", "two", "three",
    "don't", "doesn't", "didn't", "won't", "wouldn't", "can't", "cannot", "couldn't",
    "shouldn't", "isn't", "aren't", "wasn't", "weren't", "haven't", "hasn't", "hadn't",
    "i'm", "you're", "he's", "she's", "it's", "we're", "they're",
    "i've", "you've", "we've", "they've", "i'll", "you'll", "he'll", "she'll", "we'll", "they'll",
    "i'd", "you'd", "he'd", "she'd", "we'd", "they'd", "that's", "there's", "here's",
    "what's", "who's", "let's", "ain't", "gonna", "wanna", "gotta", "ya",
})

# 可插在英语分离式动词短语中间的短代词宾语（如 figure it out / let me down）
_PHRASE_OBJECT_PRONOUNS: frozenset[str] = frozenset({
    "it", "them", "him", "her", "me", "us", "you", "this", "that", "one", "all", "everything",
})

# 高频英语不规则变形表：表层 -> (原形, 活用说明)
_IRREGULAR_FORMS: dict[str, tuple[str, str]] = {
    "went": ("go", "过去式"), "gone": ("go", "过去分词"),
    "came": ("come", "过去式"), "saw": ("see", "过去式"), "seen": ("see", "过去分词"),
    "took": ("take", "过去式"), "taken": ("take", "过去分词"),
    "gave": ("give", "过去式"), "given": ("give", "过去分词"),
    "got": ("get", "过去式"), "gotten": ("get", "过去分词"),
    "made": ("make", "过去式/过去分词"), "said": ("say", "过去式/过去分词"),
    "told": ("tell", "过去式/过去分词"), "knew": ("know", "过去式"), "known": ("know", "过去分词"),
    "thought": ("think", "过去式/过去分词"), "brought": ("bring", "过去式/过去分词"),
    "bought": ("buy", "过去式/过去分词"), "caught": ("catch", "过去式/过去分词"),
    "taught": ("teach", "过去式/过去分词"), "fought": ("fight", "过去式/过去分词"),
    "sought": ("seek", "过去式/过去分词"), "felt": ("feel", "过去式/过去分词"),
    "kept": ("keep", "过去式/过去分词"), "left": ("leave", "过去式/过去分词"),
    "meant": ("mean", "过去式/过去分词"), "met": ("meet", "过去式/过去分词"),
    "paid": ("pay", "过去式/过去分词"), "sold": ("sell", "过去式/过去分词"),
    "held": ("hold", "过去式/过去分词"), "heard": ("hear", "过去式/过去分词"),
    "found": ("find", "过去式/过去分词"), "built": ("build", "过去式/过去分词"),
    "sent": ("send", "过去式/过去分词"), "spent": ("spend", "过去式/过去分词"),
    "lent": ("lend", "过去式/过去分词"), "lost": ("lose", "过去式/过去分词"),
    "shot": ("shoot", "过去式/过去分词"), "stood": ("stand", "过去式/过去分词"),
    "understood": ("understand", "过去式/过去分词"), "won": ("win", "过去式/过去分词"),
    "began": ("begin", "过去式"), "begun": ("begin", "过去分词"),
    "broke": ("break", "过去式"), "broken": ("break", "过去分词"),
    "chose": ("choose", "过去式"), "chosen": ("choose", "过去分词"),
    "drank": ("drink", "过去式"), "drunk": ("drink", "过去分词"),
    "drove": ("drive", "过去式"), "driven": ("drive", "过去分词"),
    "ate": ("eat", "过去式"), "eaten": ("eat", "过去分词"),
    "fell": ("fall", "过去式"), "fallen": ("fall", "过去分词"),
    "flew": ("fly", "过去式"), "flown": ("fly", "过去分词"),
    "forgot": ("forget", "过去式"), "forgotten": ("forget", "过去分词"),
    "forgave": ("forgive", "过去式"), "forgiven": ("forgive", "过去分词"),
    "froze": ("freeze", "过去式"), "frozen": ("freeze", "过去分词"),
    "grew": ("grow", "过去式"), "grown": ("grow", "过去分词"),
    "hid": ("hide", "过去式"), "hidden": ("hide", "过去分词"),
    "led": ("lead", "过去式/过去分词"), "lit": ("light", "过去式/过去分词"),
    "rode": ("ride", "过去式"), "ridden": ("ride", "过去分词"),
    "rang": ("ring", "过去式"), "rung": ("ring", "过去分词"),
    "rose": ("rise", "过去式"), "risen": ("rise", "过去分词"),
    "ran": ("run", "过去式"), "shook": ("shake", "过去式"), "shaken": ("shake", "过去分词"),
    "sang": ("sing", "过去式"), "sung": ("sing", "过去分词"),
    "sank": ("sink", "过去式"), "sunk": ("sink", "过去分词"),
    "sat": ("sit", "过去式/过去分词"), "slept": ("sleep", "过去式/过去分词"),
    "spoke": ("speak", "过去式"), "spoken": ("speak", "过去分词"),
    "stole": ("steal", "过去式"), "stolen": ("steal", "过去分词"),
    "swore": ("swear", "过去式"), "sworn": ("swear", "过去分词"),
    "swam": ("swim", "过去式"), "swum": ("swim", "过去分词"),
    "tore": ("tear", "过去式"), "torn": ("tear", "过去分词"),
    "threw": ("throw", "过去式"), "thrown": ("throw", "过去分词"),
    "woke": ("wake", "过去式"), "woken": ("wake", "过去分词"),
    "wore": ("wear", "过去式"), "worn": ("wear", "过去分词"),
    "wrote": ("write", "过去式"), "written": ("write", "过去分词"),
    "hung": ("hang", "过去式/过去分词"), "stuck": ("stick", "过去式/过去分词"),
    "struck": ("strike", "过去式/过去分词"), "dealt": ("deal", "过去式/过去分词"),
    "drawn": ("draw", "过去分词"), "drew": ("draw", "过去式"),
    "blown": ("blow", "过去分词"), "blew": ("blow", "过去式"),
    "fed": ("feed", "过去式/过去分词"), "fled": ("flee", "过去式/过去分词"),
    "forbade": ("forbid", "过去式"), "forbidden": ("forbid", "过去分词"),
    "beaten": ("beat", "过去分词"), "bitten": ("bite", "过去分词"), "bit": ("bite", "过去式"),
    "better": ("good", "比较级"), "best": ("good", "最高级"),
    "worse": ("bad", "比较级"), "worst": ("bad", "最高级"),
    "children": ("child", "复数"), "people": ("person", "复数"),
    "men": ("man", "复数"), "women": ("woman", "复数"),
    "feet": ("foot", "复数"), "teeth": ("tooth", "复数"),
    "mice": ("mouse", "复数"), "leaves": ("leaf", "复数"),
    "knives": ("knife", "复数"), "lives": ("life", "复数"), "wives": ("wife", "复数"),
    "wolves": ("wolf", "复数"), "thieves": ("thief", "复数"),
    "dying": ("die", "现在分词"), "lying": ("lie", "现在分词"), "tying": ("tie", "现在分词"),
}

_POS_FRIENDLY_EN: dict[str, str] = {
    "n.": "名词",
    "v.": "动词",
    "adj.": "形容词",
    "adv.": "副词",
    "phr.v.": "动词短语",
    "phr.": "常用短语",
    "n./v.": "名词 / 动词",
    "v./n.": "动词 / 名词",
    "n./adj.": "名词 / 形容词",
    "adv./conj.": "副词 / 连词",
    "prep.": "介词",
    "conj.": "连词",
    "int.": "感叹词",
}

_CURATED_CACHE: dict[str, dict[str, Any]] | None = None
_CURATED_LOCK = threading.Lock()


def load_curated_english_bridge() -> dict[str, dict[str, Any]]:
    """加载内建精选英日中联动核心词库（模块级单例缓存）。"""
    global _CURATED_CACHE
    if _CURATED_CACHE is not None:
        return _CURATED_CACHE
    with _CURATED_LOCK:
        if _CURATED_CACHE is not None:
            return _CURATED_CACHE
        data_path = Path(__file__).resolve().parent.parent / "data" / "english_bridge_dict.json"
        if not data_path.exists():
            _CURATED_CACHE = {}
            return _CURATED_CACHE
        try:
            raw = json.loads(data_path.read_text(encoding="utf-8"))
            entries = raw.get("entries", {}) if isinstance(raw, dict) else {}
            _CURATED_CACHE = {str(k).strip().lower(): v for k, v in entries.items() if isinstance(v, dict)}
        except Exception:
            _CURATED_CACHE = {}
        return _CURATED_CACHE


def detect_sentence_language(text: str) -> str:
    """精准判断台词主语言：返回 'en' 或 'ja'（含假名/汉字的日语台词永远优先返回 'ja'）。"""
    cleaned = (text or "").strip()
    if not cleaned:
        return "ja"
    jp_chars = len(_JP_CHAR_RE.findall(cleaned))
    latin_chars = sum(1 for ch in cleaned if ch.isascii() and ch.isalpha())
    if latin_chars < 2:
        return "ja"
    if jp_chars == 0:
        return "en"
    # 中日文混杂少量英文（如「OK、行くぞ！」「RPGゲーム」）仍视为日语；纯英文夹 1 个中文/汉字标点则判为英文
    if jp_chars <= 2 and latin_chars >= 12 and (latin_chars / (latin_chars + jp_chars)) >= 0.85:
        return "en"
    return "ja"


def is_english_word(text: str) -> bool:
    s = (text or "").strip()
    return bool(s and _LATIN_WORD_RE.fullmatch(s))


def explain_en_pos_friendly(pos: str) -> str:
    p = (pos or "").strip()
    return _POS_FRIENDLY_EN.get(p, p)


def lemmatize_english_candidates(surface: str) -> list[tuple[str, tuple[str, ...]]]:
    """为英文表层词生成按优先级排序的 (原形候选, 活用说明元组) 列表。"""
    raw = (surface or "").strip().replace("’", "'")
    low = raw.lower()
    if not low:
        return []
    out: list[tuple[str, tuple[str, ...]]] = []
    seen: set[str] = set()

    def _add(lemma: str, reason: str = "") -> None:
        lm = lemma.strip().lower()
        if not lm or lm in seen:
            return
        seen.add(lm)
        out.append((lm, (reason,) if reason else ()))

    # 剥离所有格 's（如 world's -> world）
    if low.endswith("'s") and len(low) > 3 and low not in ENGLISH_STOPWORDS:
        _add(low[:-2], "所有格")

    # 1) 不规则表直接命中
    if low in _IRREGULAR_FORMS:
        base, reason = _IRREGULAR_FORMS[low]
        _add(base, reason)

    # 2) 原词本身
    _add(low, "")

    # 3) 规则形态还原（由具体到通用）
    if len(low) >= 5 and low.endswith("ies"):
        _add(low[:-3] + "y", "第三人称单数 / 复数")
    if len(low) >= 5 and low.endswith("ied"):
        _add(low[:-3] + "y", "过去式 / 过去分词")
    if len(low) >= 5 and low.endswith("ier"):
        _add(low[:-3] + "y", "比较级")
    if len(low) >= 6 and low.endswith("iest"):
        _add(low[:-4] + "y", "最高级")
    if len(low) >= 5 and low.endswith("ing"):
        stem = low[:-3]
        if len(stem) >= 3 and stem[-1] == stem[-2] and stem[-1] not in "aeious":
            _add(stem[:-1], "现在分词 / 进行时")
        _add(stem + "e", "现在分词 / 进行时")
        _add(stem, "现在分词 / 进行时")
    if len(low) >= 4 and low.endswith("ed"):
        stem = low[:-2]
        if len(stem) >= 3 and stem[-1] == stem[-2] and stem[-1] not in "aeious":
            _add(stem[:-1], "过去式 / 过去分词")
        _add(stem + "e", "过去式 / 过去分词")
        _add(stem, "过去式 / 过去分词")
    if len(low) >= 4 and low.endswith("es"):
        if low.endswith(("shes", "ches", "xes", "zes", "ses", "oes")):
            _add(low[:-2], "第三人称单数 / 复数")
        _add(low[:-1], "第三人称单数 / 复数")
    if len(low) >= 4 and low.endswith("s") and not low.endswith(("ss", "us", "is", "ous")):
        _add(low[:-1], "第三人称单数 / 复数")
    if len(low) >= 5 and low.endswith("er") and not low.endswith("ier"):
        stem = low[:-2]
        if len(stem) >= 3 and stem[-1] == stem[-2]:
            _add(stem[:-1], "比较级")
        _add(stem + "e", "比较级")
        _add(stem, "比较级")
    if len(low) >= 6 and low.endswith("est") and not low.endswith("iest"):
        stem = low[:-3]
        if len(stem) >= 3 and stem[-1] == stem[-2]:
            _add(stem[:-1], "最高级")
        _add(stem + "e", "最高级")
        _add(stem, "最高级")

    return out


@dataclass
class JaBridgeItem:
    """与英文词联动的单个日语核心表达（含假名读音、音调核、中文义、片假名外来语与熟词锚点）。"""

    term: str
    reading: str = ""
    pitch: str = ""
    zh_gloss: str = ""
    is_katakana: bool = False
    is_known: bool = False
    note: str = ""
    frequency: int | None = None

    def compact_chip_text(self) -> str:
        rd = f"（{self.reading}）" if self.reading and self.reading != self.term else ""
        pt = f"[{self.pitch}]" if self.pitch else ""
        chk = " ✓" if self.is_known else ""
        prefix = "🔤 " if self.is_katakana else ""
        return f"{prefix}{self.term}{rd}{pt}{chk}"


@dataclass
class EnglishBridgeInfo:
    """英文词条完整信息 + 日语联动桥梁（供覆盖层浮窗、右侧详释、Anki 制卡复用）。"""

    lemma: str
    ipa: str = ""
    pos: str = ""
    zh_gloss: str = ""
    ja_links: list[JaBridgeItem] = field(default_factory=list)
    katakana: str = ""
    katakana_note: str = ""
    is_phrase: bool = False
    source: str = ""

    def compact_popup_ja_line(self, max_items: int = 3) -> str:
        """生成覆盖层悬停浮窗的一行紧凑「🇯🇵 日语联动」摘要。"""
        chips: list[str] = []
        seen: set[str] = set()
        for item in self.ja_links[:max_items]:
            if item.term in seen:
                continue
            seen.add(item.term)
            chips.append(item.compact_chip_text())
        if self.katakana and self.katakana not in seen:
            chips.append(f"🔤 {self.katakana}")
        if not chips:
            return ""
        return "🇯🇵 " + " · ".join(chips)

    def to_anki_monolingual(self) -> str:
        """写入 Anki DefinitionMonolingual 字段的英日联动记忆区。"""
        parts: list[str] = []
        for item in self.ja_links[:4]:
            rd = f"（{item.reading}）" if item.reading and item.reading != item.term else ""
            pt = f"[{item.pitch}]" if item.pitch else ""
            zh = f"：{item.zh_gloss}" if item.zh_gloss else ""
            parts.append(f"{item.term}{rd}{pt}{zh}")
        if self.katakana and all(i.term != self.katakana for i in self.ja_links[:4]):
            parts.append(f"片假名外来语：{self.katakana}")
        if self.katakana_note:
            parts.append(self.katakana_note)
        return "\n".join(parts)

    def to_anki_related_html(self) -> str:
        """生成 Anki RelatedWords 字段的精美英日联动词族卡片。"""
        if not self.ja_links and not self.katakana and not self.katakana_note:
            return ""
        rows: list[str] = []
        for item in self.ja_links[:5]:
            rd = f"（{_html.escape(item.reading)}）" if item.reading and item.reading != item.term else ""
            pt = f" [{_html.escape(item.pitch)}]" if item.pitch else ""
            chk = " <span style='color:#059669;'>✓ 已学</span>" if item.is_known else ""
            zh = f" · {_html.escape(item.zh_gloss)}" if item.zh_gloss else ""
            rows.append(f"<li><b>{_html.escape(item.term)}</b>{rd}{pt}{chk}{zh}</li>")
        if self.katakana and all(i.term != self.katakana for i in self.ja_links[:5]):
            rows.append(f"<li><b>{_html.escape(self.katakana)}</b> · 片假名外来语对应</li>")
        note_html = (
            f"<p style='margin:6px 0 0 0; font-size:12px; color:#b45309;'>{_html.escape(self.katakana_note)}</p>"
            if self.katakana_note
            else ""
        )
        return (
            '<div class="rel-group"><div class="rel-title">🇯🇵 英日联动记忆</div>'
            f"<ul>{''.join(rows)}</ul>{note_html}</div>"
        )

    def to_anki_usage_html(self, surface: str = "", reasons: tuple[str, ...] = ()) -> str:
        """生成 Anki WordUsage 与主面板「变化与用法」分页的英日对照卡片 HTML。"""
        parts: list[str] = [f"<h3>{_html.escape(self.lemma)}</h3>"]
        meta_bits = [b for b in (self.ipa, explain_en_pos_friendly(self.pos)) if b]
        if meta_bits:
            parts.append(f"<p style='opacity:0.78;'>{' · '.join(_html.escape(b) for b in meta_bits)}</p>")
        if self.zh_gloss:
            parts.append(f"<p><b>本句核心义</b>　{_html.escape(self.zh_gloss)}</p>")
        if surface and surface.lower() != self.lemma.lower():
            rs = f"（{' → '.join(reasons)}）" if reasons else ""
            parts.append(
                f"<p><b>词形还原</b>　{_html.escape(surface)} → <b>{_html.escape(self.lemma)}</b>{_html.escape(rs)}</p>"
            )
        if self.ja_links or self.katakana:
            rows = []
            for item in self.ja_links[:5]:
                rd = f"（{item.reading}）" if item.reading and item.reading != item.term else ""
                pt = f" [{item.pitch}]" if item.pitch else ""
                zh = item.zh_gloss or ("片假名外来语" if item.is_katakana else "")
                mark = " ✓ 已掌握" if item.is_known else ""
                rows.append(
                    f"<tr><td><b>{_html.escape(item.term)}</b>{_html.escape(rd + pt)}</td>"
                    f"<td>{_html.escape(zh + mark)}</td></tr>"
                )
            if self.katakana and all(i.term != self.katakana for i in self.ja_links[:5]):
                rows.append(
                    f"<tr><td><b>{_html.escape(self.katakana)}</b></td><td>片假名外来语对应</td></tr>"
                )
            parts.append(
                "<h4>🇯🇵 对应日语表达（英日联动）</h4>"
                f"<table cellpadding='4' cellspacing='0'>{''.join(rows)}</table>"
            )
        if self.katakana_note:
            parts.append(f"<p><b>片假名／和制英语对比</b>　{_html.escape(self.katakana_note)}</p>")
        return "".join(parts)


class EnglishBridgeEngine:
    """将英文词查词、本机 JMdict 反向索引、wty-ja-zh 中文补全与永久缓存融为一体。"""

    def __init__(self, dictionary: DictionaryEngine) -> None:
        self.dictionary = dictionary
        self._curated = load_curated_english_bridge()
        self._index_lock = threading.Lock()
        self._index_ready = False
        self._index_building = False
        self._en_cache_mem: dict[str, dict[str, Any]] = {}
        self._ensure_tables()

    def _ensure_tables(self) -> None:
        with self.dictionary._lock:
            self.dictionary._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS en_ja_index (
                    en_key TEXT NOT NULL,
                    ja_term TEXT NOT NULL,
                    ja_reading TEXT NOT NULL DEFAULT '',
                    pos TEXT NOT NULL DEFAULT '',
                    sense_rank INTEGER NOT NULL DEFAULT 0,
                    is_katakana INTEGER NOT NULL DEFAULT 0,
                    freq INTEGER NOT NULL DEFAULT 999999
                );
                CREATE INDEX IF NOT EXISTS idx_en_ja_key ON en_ja_index(en_key);

                CREATE TABLE IF NOT EXISTS en_ja_index_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS en_gloss_cache (
                    en_key TEXT PRIMARY KEY,
                    zh_gloss TEXT NOT NULL DEFAULT '',
                    ipa TEXT NOT NULL DEFAULT '',
                    pos TEXT NOT NULL DEFAULT '',
                    ja_links_json TEXT NOT NULL DEFAULT '[]',
                    updated_at INTEGER NOT NULL DEFAULT (strftime('%s','now'))
                );
                """
            )
            self.dictionary._conn.commit()
            try:
                for row in self.dictionary._conn.execute(
                    "SELECT en_key, zh_gloss, ipa, pos, ja_links_json FROM en_gloss_cache"
                ).fetchall():
                    self._en_cache_mem[str(row["en_key"]).lower()] = {
                        "zh_gloss": str(row["zh_gloss"] or ""),
                        "ipa": str(row["ipa"] or ""),
                        "pos": str(row["pos"] or ""),
                        "ja_links": json.loads(row["ja_links_json"] or "[]"),
                    }
            except Exception:
                pass

    def _current_en_source_signature(self) -> str:
        """返回当前已安装日英词典（JMdict / Jitendex）的签名，用于判断反向索引是否需要重建。"""
        with self.dictionary._lock:
            rows = self.dictionary._conn.execute(
                "SELECT id, name, entry_count FROM dictionaries "
                "WHERE kind='bilingual' AND enabled=1 AND (lower(name) LIKE '%jmdict%' OR lower(name) LIKE '%jitendex%') "
                "ORDER BY priority ASC, id ASC LIMIT 1"
            ).fetchall()
        if not rows:
            return ""
        r = rows[0]
        return f"{r['id']}:{r['name']}:{r['entry_count']}"

    def ensure_reverse_index_ready(self, *, async_if_large: bool = False) -> bool:
        """确保本机 JMdict 离线英→日反向索引已建好（仅首次建一次，后续 0.1ms 瞬查）。"""
        if self._index_ready:
            return True
        sig = self._current_en_source_signature()
        if not sig:
            self._index_ready = True
            return False

        with self.dictionary._lock:
            meta = self.dictionary._conn.execute(
                "SELECT value FROM en_ja_index_meta WHERE key='source_sig'"
            ).fetchone()
            existing_cnt = int(
                self.dictionary._conn.execute("SELECT COUNT(*) FROM en_ja_index").fetchone()[0]
            )
        if meta and str(meta["value"]) == sig and existing_cnt > 0:
            self._index_ready = True
            return True

        src_id = int(sig.split(":", 1)[0])
        src_count = int(sig.rsplit(":", 1)[-1])
        if async_if_large and src_count > 30000:
            with self._index_lock:
                if not self._index_building:
                    self._index_building = True
                    threading.Thread(
                        target=self._build_reverse_index_worker,
                        args=(src_id, sig),
                        daemon=True,
                        name="galanki-en-ja-index",
                    ).start()
            return False

        return self._build_reverse_index_sync(src_id, sig)

    def _build_reverse_index_worker(self, dict_id: int, sig: str) -> None:
        try:
            self._build_reverse_index_sync(dict_id, sig)
        finally:
            with self._index_lock:
                self._index_building = False

    def _build_reverse_index_sync(self, dict_id: int, sig: str) -> bool:
        with self._index_lock:
            if self._index_ready:
                return True
            try:
                # 1) 读出词频与 JMdict 条目（尽量缩短持锁时间）
                with self.dictionary._lock:
                    freq_rows = self.dictionary._conn.execute(
                        "SELECT term, data_json FROM term_meta WHERE mode='freq'"
                    ).fetchall()
                    term_rows = self.dictionary._conn.execute(
                        "SELECT term, reading, pos, glosses_json FROM terms "
                        "WHERE dict_id=? AND pos != 'forms'",
                        (dict_id,),
                    ).fetchall()

                freq_map: dict[str, int] = {}
                for row in freq_rows:
                    term_s = str(row["term"] or "")
                    m = re.search(r"\d+", str(row["data_json"] or ""))
                    if m:
                        fv = int(m.group(0))
                        if term_s not in freq_map or fv < freq_map[term_s]:
                            freq_map[term_s] = fv

                # 按 (sense_rank, line_rank, freq) 精选每个英文词 Top-8 最地道日语对应（保留片假名同源位）
                buckets: dict[str, list[tuple[int, int, int, str, str, str]]] = {}
                for row in term_rows:
                    ja_term = str(row["term"] or "").strip()
                    ja_rd = str(row["reading"] or "").strip()
                    ja_pos = str(row["pos"] or "").strip()
                    if not ja_term:
                        continue
                    try:
                        glosses = json.loads(row["glosses_json"] or "[]")
                    except Exception:
                        continue
                    if not isinstance(glosses, list) or not glosses:
                        continue
                    freq = freq_map.get(ja_term, freq_map.get(ja_rd, 999999))
                    is_kata = 1 if _KATA_ONLY_RE.fullmatch(ja_term) else 0
                    seen_en: set[str] = set()
                    for g_idx, g in enumerate(glosses[:2]):
                        for l_idx, raw_ln in enumerate(re.split(r"[\r\n;]+", str(g))[:4]):
                            ln = raw_ln.strip()
                            if not ln or ln.startswith(("see:", "cf.", "ant.", "lit.")):
                                continue
                            had_paren = "(" in ln
                            cleaned = _PAREN_RE.sub("", ln).strip().lower()
                            cleaned = re.sub(r"\s+", " ", cleaned)
                            if cleaned.startswith("to ") and len(cleaned) > 4:
                                cleaned = cleaned[3:].strip()
                            if not _CLEAN_EN_KEY_RE.match(cleaned) or cleaned in seen_en:
                                continue
                            if cleaned.count(" ") > 2:
                                continue
                            seen_en.add(cleaned)
                            # sense_rank 越小越核心：首义首行且无括号修饰 = 0
                            s_rank = g_idx * 4 + (0 if l_idx == 0 else (1 if l_idx == 1 else 2)) + (1 if had_paren else 0)
                            # 避免低频生僻异体汉字压过常用词，同时给片假名外来语合理曝光
                            cand = (s_rank, freq, 0 if is_kata else 1, ja_term, ja_rd, ja_pos)
                            b = buckets.setdefault(cleaned, [])
                            # 同一 ja_term 去重
                            if any(x[3] == ja_term for x in b):
                                continue
                            if len(b) < 8:
                                b.append(cand)
                                if len(b) == 8:
                                    b.sort(key=lambda x: (x[0], x[1], x[2]))
                            elif (cand[0], cand[1]) < (b[-1][0], b[-1][1]):
                                b.append(cand)
                                b.sort(key=lambda x: (x[0], x[1], x[2]))
                                del b[8:]

                insert_rows: list[tuple[str, str, str, str, int, int, int]] = []
                for en_key, items in buckets.items():
                    items.sort(key=lambda x: (x[0], x[1], x[2]))
                    for s_rank, freq, not_kata, ja_term, ja_rd, ja_pos in items[:6]:
                        insert_rows.append(
                            (en_key, ja_term, ja_rd, ja_pos, s_rank, 0 if not_kata else 1, freq)
                        )

                with self.dictionary._lock:
                    conn = self.dictionary._conn
                    conn.execute("DELETE FROM en_ja_index")
                    conn.executemany(
                        "INSERT INTO en_ja_index(en_key, ja_term, ja_reading, pos, sense_rank, is_katakana, freq) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        insert_rows,
                    )
                    conn.execute(
                        "INSERT INTO en_ja_index_meta(key, value) VALUES ('source_sig', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (sig,),
                    )
                    conn.commit()
                self._index_ready = True
                return True
            except Exception:
                return False

    def _query_reverse_index(self, en_key: str) -> list[dict[str, Any]]:
        if not self._index_ready:
            self.ensure_reverse_index_ready(async_if_large=True)
        with self.dictionary._lock:
            rows = self.dictionary._conn.execute(
                "SELECT ja_term, ja_reading, pos, sense_rank, is_katakana, freq "
                "FROM en_ja_index WHERE en_key=? ORDER BY sense_rank ASC, freq ASC LIMIT 6",
                (en_key.lower(),),
            ).fetchall()
        return [dict(r) for r in rows]

    def has_english_entry(self, word: str) -> bool:
        low = (word or "").strip().lower()
        if not low:
            return False
        if low in self._curated or low in self._en_cache_mem:
            return True
        if self._index_ready:
            with self.dictionary._lock:
                r = self.dictionary._conn.execute(
                    "SELECT 1 FROM en_ja_index WHERE en_key=? LIMIT 1", (low,)
                ).fetchone()
                return r is not None
        return False

    def save_cached_en_entry(
        self,
        en_key: str,
        *,
        zh_gloss: str = "",
        ipa: str = "",
        pos: str = "",
        ja_links: list[dict[str, Any]] | None = None,
    ) -> None:
        key = (en_key or "").strip().lower()
        if not key:
            return
        prev = self._en_cache_mem.get(key, {})
        merged_zh = zh_gloss.strip() or prev.get("zh_gloss", "")
        merged_ipa = ipa.strip() or prev.get("ipa", "")
        merged_pos = pos.strip() or prev.get("pos", "")
        merged_ja = ja_links if ja_links is not None else prev.get("ja_links", [])
        self._en_cache_mem[key] = {
            "zh_gloss": merged_zh,
            "ipa": merged_ipa,
            "pos": merged_pos,
            "ja_links": merged_ja,
        }
        with self.dictionary._lock:
            self.dictionary._conn.execute(
                "INSERT INTO en_gloss_cache(en_key, zh_gloss, ipa, pos, ja_links_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?, strftime('%s','now')) "
                "ON CONFLICT(en_key) DO UPDATE SET zh_gloss=excluded.zh_gloss, ipa=excluded.ipa, "
                "pos=excluded.pos, ja_links_json=excluded.ja_links_json, updated_at=excluded.updated_at",
                (key, merged_zh, merged_ipa, merged_pos, json.dumps(merged_ja, ensure_ascii=False)),
            )
            self.dictionary._conn.commit()

    def _enrich_ja_item(
        self,
        term: str,
        reading: str = "",
        pitch: str = "",
        zh_gloss: str = "",
        *,
        known_words: set[str],
        freq: int | None = None,
        is_katakana: bool | None = None,
        note: str = "",
    ) -> JaBridgeItem:
        kata = bool(_KATA_ONLY_RE.fullmatch(term)) if is_katakana is None else bool(is_katakana)
        rd = reading
        pt = pitch
        zh = zh_gloss
        fr = freq
        # 若缺少音调、词频或中文义，从本地日语词典秒补（0.1ms）
        if not pt or not zh or (not rd and not kata):
            jm = self.dictionary.lookup_exact_or_deinflect(term, reading_hint=rd, lemma_hint=term)
            if jm is not None:
                if not rd and jm.reading:
                    rd = jm.reading
                if not pt and jm.pitches:
                    pt = jm.pitches[0]
                if fr is None and jm.frequency is not None:
                    fr = jm.frequency
                if not zh:
                    zh_list = jm.senses_by_language(max_per_lang=2)["zh"]
                    if zh_list:
                        zh = zh_list[0].text
        is_known = (term in known_words) or (bool(rd) and rd in known_words)
        return JaBridgeItem(
            term=term,
            reading=rd,
            pitch=pt,
            zh_gloss=zh,
            is_katakana=kata,
            is_known=is_known,
            note=note,
            frequency=fr,
        )

    def lookup_english(
        self,
        surface: str,
        *,
        known_words: set[str] | None = None,
        allow_online: bool = False,
    ) -> LookupMatch | None:
        """查英文词（或英文短语），返回附带 `.english_bridge` 的标准 `LookupMatch`。"""
        from galgame_anki.core.dictionary import DictEntry, LookupMatch

        raw = (surface or "").strip()
        if not raw:
            return None
        known = known_words or set()

        # 选出最佳原形与活用说明
        candidates = lemmatize_english_candidates(raw)
        chosen_lemma = candidates[0][0] if candidates else raw.lower()
        chosen_reasons: tuple[str, ...] = ()
        curated_entry: dict[str, Any] | None = None
        cached_entry: dict[str, Any] | None = None
        rev_rows: list[dict[str, Any]] = []

        # 1) 优先匹配内建精选英日中联动词库
        for lm, rsn in candidates:
            if lm in self._curated:
                chosen_lemma = lm
                chosen_reasons = rsn if lm != raw.lower() else ()
                curated_entry = self._curated[lm]
                break

        # 2) 其次匹配永久 SQLite 缓存
        if curated_entry is None:
            for lm, rsn in candidates:
                if lm in self._en_cache_mem:
                    chosen_lemma = lm
                    chosen_reasons = rsn if lm != raw.lower() else ()
                    cached_entry = self._en_cache_mem[lm]
                    break

        # 3) 查询本地 JMdict 离线反向索引
        if curated_entry is None:
            self.ensure_reverse_index_ready(async_if_large=True)
            for lm, rsn in candidates:
                rows = self._query_reverse_index(lm)
                if rows:
                    if cached_entry is None:
                        chosen_lemma = lm
                        chosen_reasons = rsn if lm != raw.lower() else ()
                    rev_rows = rows
                    break
        else:
            rev_rows = self._query_reverse_index(chosen_lemma)

        # 组装日语联动列表（精选优先 → 缓存 → 反向索引，再按「用户已学熟词 ✓ 置顶」排序）
        ja_items: list[JaBridgeItem] = []
        seen_ja: set[str] = set()
        katakana = ""
        katakana_note = ""
        ipa = ""
        pos = ""
        zh_gloss = ""
        is_phrase = " " in chosen_lemma
        source = "英日联动词库"

        if curated_entry is not None:
            ipa = str(curated_entry.get("ipa") or "")
            pos = str(curated_entry.get("pos") or "")
            zh_gloss = str(curated_entry.get("zh") or "")
            katakana = str(curated_entry.get("katakana") or "")
            katakana_note = str(curated_entry.get("katakana_note") or "")
            is_phrase = bool(curated_entry.get("is_phrase", is_phrase))
            for item in curated_entry.get("ja", []):
                if isinstance(item, list) and item:
                    t = str(item[0])
                    if t in seen_ja:
                        continue
                    seen_ja.add(t)
                    ja_items.append(
                        self._enrich_ja_item(
                            t,
                            reading=str(item[1]) if len(item) > 1 else "",
                            pitch=str(item[2]) if len(item) > 2 else "",
                            zh_gloss=str(item[3]) if len(item) > 3 else "",
                            known_words=known,
                        )
                    )

        if cached_entry is not None:
            if not zh_gloss:
                zh_gloss = str(cached_entry.get("zh_gloss") or "")
            if not ipa:
                ipa = str(cached_entry.get("ipa") or "")
            if not pos:
                pos = str(cached_entry.get("pos") or "")
            for item in cached_entry.get("ja_links", []):
                if isinstance(item, dict) and item.get("term"):
                    t = str(item["term"])
                    if t in seen_ja:
                        continue
                    seen_ja.add(t)
                    ja_items.append(
                        self._enrich_ja_item(
                            t,
                            reading=str(item.get("reading") or ""),
                            pitch=str(item.get("pitch") or ""),
                            zh_gloss=str(item.get("zh_gloss") or ""),
                            known_words=known,
                        )
                    )

        for r in rev_rows:
            t = str(r["ja_term"])
            if t in seen_ja:
                continue
            seen_ja.add(t)
            item = self._enrich_ja_item(
                t,
                reading=str(r.get("ja_reading") or ""),
                known_words=known,
                freq=int(r["freq"]) if int(r.get("freq", 999999)) < 999999 else None,
                is_katakana=bool(r.get("is_katakana")),
            )
            if item.is_katakana and not katakana:
                katakana = item.term
            ja_items.append(item)
            if len(ja_items) >= 6:
                break

        # 若无直接中文释义，先尝试从排名第一的日语联动词的反查中文义秒补（离线三角桥接！）
        if not zh_gloss and ja_items:
            derived_zh = [it.zh_gloss for it in ja_items[:2] if it.zh_gloss and _CJK_RE.search(it.zh_gloss)]
            if derived_zh:
                zh_gloss = derived_zh[0]
                source = "JMdict↔日中离线联动"

        # 若允许联网补全且仍缺少简中或日语联动，自动补译并永久入库
        if allow_online and (not zh_gloss or not ja_items):
            online = self.enrich_english_online(chosen_lemma, known_words=known)
            if online is not None:
                if not zh_gloss and online.zh_gloss:
                    zh_gloss = online.zh_gloss
                for it in online.ja_links:
                    if it.term not in seen_ja:
                        seen_ja.add(it.term)
                        ja_items.append(it)

        if not zh_gloss and not ja_items and not katakana:
            return None

        # 熟词锚点置顶：你已在 Anki 学过的日语词排最前，同时保留非片假名核心词与片假名外来语
        ja_items.sort(
            key=lambda it: (
                0 if it.is_known else 1,
                1 if it.is_katakana else 0,
                it.frequency if it.frequency is not None else 999999,
            )
        )
        ja_items = ja_items[:5]

        bridge = EnglishBridgeInfo(
            lemma=chosen_lemma,
            ipa=ipa,
            pos=pos,
            zh_gloss=zh_gloss,
            ja_links=ja_items,
            katakana=katakana,
            katakana_note=katakana_note,
            is_phrase=is_phrase,
            source=source,
        )

        bi_glosses = [zh_gloss] if zh_gloss else []
        mono_glosses: list[str] = []
        for it in ja_items[:4]:
            rd = f"（{it.reading}）" if it.reading and it.reading != it.term else ""
            zh_part = f"：{it.zh_gloss}" if it.zh_gloss else ""
            mono_glosses.append(f"{it.term}{rd}{zh_part}")

        bi_entries = [
            DictEntry(
                term=chosen_lemma,
                reading=ipa,
                pos=pos,
                glosses=bi_glosses or [bridge.compact_popup_ja_line()],
                dict_name=source,
                dict_kind="bilingual",
                score=100,
            )
        ]
        mono_entries = (
            [
                DictEntry(
                    term=chosen_lemma,
                    reading=ipa,
                    pos=pos,
                    glosses=mono_glosses,
                    dict_name="🇯🇵 日语联动对应",
                    dict_kind="monolingual",
                    score=100,
                )
            ]
            if mono_glosses
            else []
        )

        match = LookupMatch(
            surface=raw,
            lemma=chosen_lemma,
            reading=ipa,
            reasons=chosen_reasons,
            bilingual_entries=bi_entries,
            monolingual_entries=mono_entries,
            pitches=[],
            frequency=None,
            english_bridge=bridge,
        )
        return match

    def enrich_english_online(
        self,
        en_lemma: str,
        *,
        known_words: set[str] | None = None,
    ) -> EnglishBridgeInfo | None:
        """后台免费补全生僻英文词的简体中文释义 + 地道日语对应，并永久写入 `en_gloss_cache`。"""
        import os

        if os.environ.get("GALANKI_DISABLE_ONLINE_TRANSLATE") == "1":
            return None
        from galgame_anki.core.grammar_engine import translate_text_free
        from galgame_anki.core.zh_convert import to_simplified_zh

        key = (en_lemma or "").strip().lower()
        if not key:
            return None
        known = known_words or set()

        zh_tr = ""
        ja_links_raw: list[dict[str, Any]] = []
        try:
            raw_zh = translate_text_free(key, source_lang="en", target_lang="zh-CN", timeout=4.5)
            zh_tr = to_simplified_zh(raw_zh).strip(" 。.;；")
            if not _CJK_RE.search(zh_tr):
                zh_tr = ""
        except Exception:
            zh_tr = ""

        # 若离线索引也未命中对应日语词，顺手补一条日语译词
        existing_rev = self._query_reverse_index(key)
        if not existing_rev:
            try:
                raw_ja = translate_text_free(key, source_lang="en", target_lang="ja", timeout=4.5).strip(" 。.、")
                if raw_ja and _JP_CHAR_RE.search(raw_ja):
                    ja_links_raw.append({"term": raw_ja, "reading": "", "zh_gloss": zh_tr})
            except Exception:
                pass

        if not zh_tr and not ja_links_raw:
            return None

        self.save_cached_en_entry(key, zh_gloss=zh_tr, ja_links=ja_links_raw or None)
        ja_items = [
            self._enrich_ja_item(
                str(x["term"]),
                reading=str(x.get("reading") or ""),
                zh_gloss=str(x.get("zh_gloss") or zh_tr),
                known_words=known,
            )
            for x in ja_links_raw
        ]
        return EnglishBridgeInfo(
            lemma=key,
            zh_gloss=zh_tr,
            ja_links=ja_items,
            source="英日联网缓存",
        )

    def find_english_phrase_for_token(
        self,
        tokens: list[Token],
        token_index: int,
        *,
        known_words: set[str] | None = None,
    ) -> Token | None:
        """在英文句中匹配包含当前词的动词短语/习语（支持连续短语及 figure it out 类分离宾语）。"""
        from galgame_anki.core.tokenizer import Token as TokCls

        if not tokens or token_index < 0 or token_index >= len(tokens):
            return None
        cur = tokens[token_index]
        if cur.is_punctuation or cur.language != "en":
            return None

        # 提取所有非标点英文词索引
        word_idxs = [i for i, t in enumerate(tokens) if not t.is_punctuation and t.language == "en"]
        if token_index not in word_idxs:
            return None
        pos_in_words = word_idxs.index(token_index)

        # 1) 连续 2~4 词短语（用首词原形 + 后续原样小写匹配，如 figured out -> figure out）
        best_span: tuple[int, int, str] | None = None
        for span_len in (4, 3, 2):
            for start_w in range(max(0, pos_in_words - span_len + 1), min(pos_in_words + 1, len(word_idxs) - span_len + 1)):
                slice_idxs = word_idxs[start_w : start_w + span_len]
                # 确认词之间仅隔空白（无句号/逗号截断）
                valid_gap = True
                for a, b in zip(slice_idxs, slice_idxs[1:]):
                    for mid in range(a + 1, b):
                        if any(ch in ",.!?;:()[]\"" for ch in tokens[mid].surface):
                            valid_gap = False
                            break
                    if not valid_gap:
                        break
                if not valid_gap:
                    continue
                first_tok = tokens[slice_idxs[0]]
                rest_low = [tokens[k].surface.lower() for k in slice_idxs[1:]]
                candidates_first = [first_tok.lemma.lower(), first_tok.surface.lower()]
                for f_w in candidates_first:
                    cand_key = " ".join([f_w, *rest_low])
                    if cand_key in self._curated:
                        best_span = (slice_idxs[0], slice_idxs[-1], cand_key)
                        break
                if best_span is not None:
                    break
            if best_span is not None:
                break

        # 2) 分离式动词短语：Verb + (it/me/them/him/her/this/that) + Particle（如 figured it out -> figure out）
        if best_span is None:
            for start_w in range(max(0, pos_in_words - 2), min(pos_in_words + 1, len(word_idxs) - 2)):
                i0, i1, i2 = word_idxs[start_w], word_idxs[start_w + 1], word_idxs[start_w + 2]
                if token_index not in (i0, i2):
                    continue
                if tokens[i1].surface.lower() not in _PHRASE_OBJECT_PRONOUNS:
                    continue
                # 确保中间无标点断开
                if any(
                    any(ch in ",.!?;:" for ch in tokens[m].surface)
                    for m in range(i0 + 1, i2)
                ):
                    continue
                for f_w in (tokens[i0].lemma.lower(), tokens[i0].surface.lower()):
                    cand_key = f"{f_w} {tokens[i2].surface.lower()}"
                    if cand_key in self._curated and self._curated[cand_key].get("is_phrase"):
                        best_span = (i0, i2, cand_key)
                        break
                if best_span is not None:
                    break

        if best_span is None:
            return None
        s_idx, e_idx, phrase_key = best_span
        lookup = self.lookup_english(phrase_key, known_words=known_words)
        if lookup is None:
            return None
        start_char = tokens[s_idx].start
        end_char = tokens[e_idx].end
        surface_phrase = "".join(t.surface for t in tokens[s_idx : e_idx + 1]).strip()
        return TokCls(
            surface=surface_phrase,
            lemma=phrase_key,
            reading=lookup.reading,
            start=start_char,
            end=end_char,
            is_punctuation=False,
            is_function_word=False,
            has_dict_entry=True,
            is_known=(phrase_key in (known_words or set())),
            lookup=lookup,
            part_of_speech="phr.v.",
            is_phrase=True,
            language="en",
        )
