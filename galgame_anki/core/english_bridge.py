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

from galgame_anki.core.visual_motifs import (
    decompose_morphemes,
    format_morpheme_hint_text,
    resolve_english_visual_motif,
)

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
    "vt.": "及物动词",
    "vi.": "不及物动词",
    "adj.": "形容词",
    "a.": "形容词",
    "adv.": "副词",
    "ad.": "副词",
    "phr.v.": "动词短语",
    "phr.": "常用短语",
    "n./v.": "名词 / 动词",
    "v./n.": "动词 / 名词",
    "n./adj.": "名词 / 形容词",
    "adj./n.": "形容词 / 名词",
    "adj./v.": "形容词 / 动词",
    "adv./conj.": "副词 / 连词",
    "prep./adv.": "介词 / 副词",
    "prep./conj.": "介词 / 连词",
    "conj./prep.": "连词 / 介词",
    "conj./adv.": "连词 / 副词",
    "adv./adj.": "副词 / 形容词",
    "pron./det.": "代词 / 限定词",
    "det./pron.": "限定词 / 代词",
    "pron./conj.": "代词 / 连词",
    "v./aux.": "动词 / 助动词",
    "aux./n.": "助动词 / 名词",
    "prep.": "介词",
    "conj.": "连词",
    "pron.": "代词",
    "det.": "限定词",
    "art.": "冠词",
    "aux.": "助动词",
    "int.": "感叹词",
    "num.": "数词",
    "prop.n.": "专有名词",
}

_EXCHANGE_LABELS: dict[str, str] = {
    "p": "过去式",
    "d": "过去分词",
    "i": "现在分词 / 进行时",
    "3": "第三人称单数",
    "s": "复数",
    "r": "比较级",
    "t": "最高级",
}

_EXAM_TAG_LABELS: tuple[tuple[str, str], ...] = (
    ("zk", "中考"),
    ("gk", "高考"),
    ("cet4", "四级"),
    ("cet6", "六级"),
    ("ky", "考研"),
    ("toefl", "托福"),
    ("ielts", "雅思"),
    ("gre", "GRE"),
)

_POS_LINE_RE = re.compile(r"^\s*([a-z]{1,5}\.)\s*(.*)$", re.IGNORECASE)
_NOISE_TRANS_RE = re.compile(r"^\s*(?:\[网络\]|n\.\s*\([A-Z][a-z]+\)人名|（[英美德法俄日]）|\([A-Z][a-z]+\)人名)")

_VERB_PREV_WORDS: frozenset[str] = frozenset({
    "to", "will", "would", "can", "could", "should", "must", "may", "might", "shall",
    "do", "does", "did", "don't", "doesn't", "didn't", "won't", "wouldn't", "can't",
    "cannot", "couldn't", "shouldn't", "gonna", "wanna", "gotta", "let's", "please",
    "i", "you", "we", "they", "he", "she",
})
_NOUN_PREV_WORDS: frozenset[str] = frozenset({
    "a", "an", "the", "my", "your", "his", "her", "its", "our", "their",
    "this", "that", "these", "those", "every", "each", "some", "any", "no",
    "many", "much", "few", "several", "another",
})
_ADJ_PREV_WORDS: frozenset[str] = frozenset({
    "am", "is", "are", "was", "were", "be", "been", "being", "feel", "feels", "felt",
    "seem", "seems", "seemed", "look", "looks", "looked", "become", "became", "get",
    "so", "very", "too", "quite", "really", "pretty", "rather", "extremely", "totally",
    "completely", "how",
})

_COMMON_PREFIX_HINTS: tuple[tuple[str, str], ...] = (
    ("un", "否定/相反"),
    ("in", "不/向内"),
    ("im", "不/向内"),
    ("dis", "否定/分开"),
    ("re", "再/回"),
    ("pre", "预先/在前"),
    ("mis", "错误"),
    ("over", "过度/超过"),
    ("under", "在下方/不足"),
    ("inter", "在…之间"),
    ("trans", "跨越/转变"),
    ("sub", "在下/次级"),
    ("super", "超级/在上"),
    ("out", "超出/向外"),
    ("anti", "反对"),
    ("auto", "自动/自身"),
    ("co", "共同"),
)
_COMMON_SUFFIX_HINTS: tuple[tuple[str, str], ...] = (
    ("less", "无/缺乏"),
    ("ful", "充满…的"),
    ("able", "能够/可…的"),
    ("ible", "能够/可…的"),
    ("ment", "名词(行为/结果)"),
    ("ness", "名词(状态/性质)"),
    ("tion", "名词(动作/状态)"),
    ("sion", "名词(动作/状态)"),
    ("ity", "名词(性质)"),
    ("ive", "形容词(具有…性质)"),
    ("ous", "形容词(充满…的)"),
    ("ly", "副词(…地)"),
)


def normalize_ipa(raw: str) -> str:
    """将 ECDICT / 词典音标规范化为统一清晰的国际音标 /.../ 格式。"""
    s = (raw or "").strip()
    if not s:
        return ""
    s = s.strip("/[] ")
    if not s:
        return ""
    # 修正 ECDICT 中偶见的 ASCII 撇号/西里尔 schwa
    s = s.replace("'", "ˈ").replace("ә", "ə").replace("ɡ", "ɡ")
    s = re.sub(r"(^|[\s;])[,，]", r"\1ˌ", s)
    s = re.sub(r"([aeiouəɪʊɔɒæɑɜʌ]):", r"\1ː", s)
    s = s.split(";")[0].split(",")[0].strip()
    if not s:
        return ""
    return f"/{s}/"


def parse_ecdict_exchange(exchange: str) -> dict[str, str]:
    """解析 ECDICT 的 exchange 栏位（如 p:wore/d:worn/i:wearing/0:wear/1:p）。"""
    out: dict[str, str] = {}
    if not exchange:
        return out
    for part in exchange.split("/"):
        if ":" in part:
            k, v = part.split(":", 1)
            k = k.strip()
            v = v.strip()
            if k and v:
                out[k] = v
    return out


def format_ecdict_difficulty(collins: int = 0, oxford: int = 0, tag: str = "") -> str:
    """生成精炼护眼的难度/频次徽标（如 ★★★★ · 四级 · 托福）。"""
    bits: list[str] = []
    if collins and 1 <= collins <= 5:
        bits.append("★" * collins)
    elif oxford:
        bits.append("Oxford 3000")
    tag_set = set((tag or "").lower().split())
    exam_hits = [lbl for key, lbl in _EXAM_TAG_LABELS if key in tag_set]
    if exam_hits:
        # 取最具代表性的前 2 个考纲标签
        picked = [x for x in exam_hits if x in ("四级", "六级", "考研", "托福", "雅思", "GRE")][:2] or exam_hits[:1]
        bits.extend(picked)
    return " · ".join(bits)


def _norm_pos_tag(raw_pos: str) -> str:
    low = (raw_pos or "").strip().lower()
    if low in ("a.", "adj."):
        return "adj."
    if low in ("ad.", "adv."):
        return "adv."
    if low in ("vt.", "vi.", "v."):
        return "v."
    if low in ("n.", "prep.", "conj.", "pron.", "int.", "aux.", "art.", "num.", "det."):
        return low
    return low


def clean_ecdict_translation(raw: str, pos_hint: str = "") -> tuple[str, str]:
    """清洗 ECDICT 多行中文释义并按本句语境词性将最贴合的义项置顶，返回 (简中释义, 首要词性)。"""
    if not raw:
        return "", ""
    # ECDICT CSV 使用字面 \n 分隔词性行
    text = raw.replace("\\r\\n", "\n").replace("\\n", "\n")
    raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not raw_lines:
        return "", ""

    clean_lines = [ln for ln in raw_lines if not _NOISE_TRANS_RE.match(ln)]
    if not clean_lines:
        clean_lines = raw_lines[:1]

    parsed: list[tuple[str, str]] = []
    for ln in clean_lines:
        m = _POS_LINE_RE.match(ln)
        if m:
            p_raw = m.group(1)
            body = m.group(2).strip()
            p_norm = _norm_pos_tag(p_raw)
            disp_prefix = "adj." if p_raw.lower() == "a." else ("adv." if p_raw.lower() == "ad." else p_raw.lower())
            parsed.append((p_norm, f"{disp_prefix} {body}" if body else ln))
        else:
            parsed.append(("", ln))

    hint = (pos_hint or "").strip().lower()
    if hint:
        hint_target = {"v": "v.", "n": "n.", "adj": "adj.", "adv": "adv.", "prep": "prep."}.get(hint, hint)
        matching = [item for item in parsed if item[0] == hint_target]
        others = [item for item in parsed if item[0] != hint_target]
        if matching:
            parsed = matching + others

    primary_pos = parsed[0][0] if parsed else ""
    out_lines = [txt for _p, txt in parsed[:3]]
    return "\n".join(out_lines), primary_pos


def infer_context_pos_hint(word_surfaces: list[str], idx: int) -> str:
    """基于英语相邻词上下文轻量推断目标词词性（v / n / adj / adv），零开销提升多义词准度。"""
    if idx < 0 or idx >= len(word_surfaces):
        return ""
    cur = word_surfaces[idx].replace("’", "'").lower()
    prev = word_surfaces[idx - 1].replace("’", "'").lower() if idx > 0 else ""
    nxt = word_surfaces[idx + 1].replace("’", "'").lower() if idx + 1 < len(word_surfaces) else ""

    if cur.endswith("ly") and len(cur) >= 5 and cur not in ("only", "early", "family", "reply", "supply", "apply"):
        return "adv"
    if prev in _VERB_PREV_WORDS:
        return "v"
    if prev in _ADJ_PREV_WORDS:
        if cur.endswith("ing") or cur.endswith("ed"):
            return "v"
        return "adj"
    if prev in _NOUN_PREV_WORDS:
        # 若后面紧跟介词/动词/助动词/句尾，当前词大概率是名词（如 a right to... / the wear of...）
        if not nxt or nxt in ("of", "to", "in", "on", "at", "for", "with", "is", "are", "was", "were", "and", "or", "but", "that", "which"):
            return "n"
    return ""


def _zh_char_tokens(text: str) -> set[str]:
    """提取简中释义中的实义汉字双字词/单字集合，用于 ECDICT ∩ wty-ja-zh 语义三角校验。"""
    cleaned = re.sub(r"[a-zA-Z0-9\s\[\]()（）【】.,;；，。、:：/·…\-—!?！？]+", " ", text or "")
    stops = {"的", "地", "得", "了", "着", "过", "一", "个", "人", "事", "物", "某", "使", "让", "把", "被", "与", "和", "或", "在", "对", "为", "之", "于"}
    out: set[str] = set()
    for seg in cleaned.split():
        chars = [c for c in seg if _CJK_RE.match(c) and c not in stops]
        out.update(chars)
        for i in range(len(chars) - 1):
            out.add(chars[i] + chars[i + 1])
    return out


def _semantic_overlap_score(en_zh: str, ja_zh: str) -> int:
    """衡量英文真实中文义与候选日语词中文义的重合度（双字词命中权重更高）。"""
    if not en_zh or not ja_zh:
        return 0
    a = _zh_char_tokens(en_zh)
    b = _zh_char_tokens(ja_zh)
    inter = a & b
    if not inter:
        return 0
    return sum(3 if len(x) >= 2 else 1 for x in inter)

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
    # 4) 副词后缀还原（-ily -> -y, -ally -> -ic/-al, -ly -> stem/stem+e）
    if len(low) >= 5 and low.endswith("ily"):
        _add(low[:-3] + "y", "副词派生 (-ly)")
    elif len(low) >= 6 and low.endswith("ally"):
        _add(low[:-4], "副词派生 (-ally)")
        _add(low[:-2], "副词派生 (-ly)")
    elif len(low) >= 5 and low.endswith("ly") and not low.endswith(("lly", "ely")):
        _add(low[:-2], "副词派生 (-ly)")
        _add(low[:-2] + "e", "副词派生 (-ly)")
    elif len(low) >= 5 and low.endswith("ly"):
        _add(low[:-2], "副词派生 (-ly)")
        _add(low[:-1] + "e", "副词派生 (-ly)")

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
    """英文词条完整信息 + 日语联动桥梁（供覆盖层浮窗、互动联想图形、右侧详释、Anki 制卡复用）。"""

    lemma: str
    ipa: str = ""
    pos: str = ""
    zh_gloss: str = ""
    ja_links: list[JaBridgeItem] = field(default_factory=list)
    katakana: str = ""
    katakana_note: str = ""
    is_phrase: bool = False
    source: str = ""
    surface_ipa: str = ""
    difficulty_tag: str = ""
    word_family: list[tuple[str, str, str]] = field(default_factory=list)
    etymology_hint: str = ""
    spatial_schema: str = ""
    contrast_note: str = ""
    is_proper_noun: bool = False
    visual_motif: Any = None

    @property
    def display_ipa(self) -> str:
        return self.surface_ipa or self.ipa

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
        self._ja_to_en_curated: dict[str, list[str]] = {}
        for en_k, item in self._curated.items():
            if item.get("is_phrase") or " " in en_k or en_k in ENGLISH_STOPWORDS:
                continue
            for ja_row in item.get("ja", []):
                if isinstance(ja_row, list) and ja_row:
                    jt = str(ja_row[0]).strip()
                    if jt and not jt.startswith("〜"):
                        lst = self._ja_to_en_curated.setdefault(jt, [])
                        if en_k not in lst and len(lst) < 3:
                            lst.append(en_k)
        self._index_lock = threading.Lock()
        self._index_ready = False
        self._index_building = False
        self._ecdict_ready: bool | None = None
        self._ecdict_mem: dict[str, dict[str, Any] | None] = {}
        self._en_cache_mem: dict[str, dict[str, Any]] = {}
        self._ja_meta_mem: dict[tuple[str, str], tuple[str, str, str, int | None]] = {}
        self._word_family_mem: dict[str, list[tuple[str, str, str]]] = {}
        self._ensure_tables()

    def invalidate_ecdict_cache(self) -> None:
        self._ecdict_ready = None
        self._ecdict_mem.clear()
        self._ja_meta_mem.clear()
        self._word_family_mem.clear()

    def has_ecdict(self) -> bool:
        if self._ecdict_ready is not None:
            return self._ecdict_ready
        try:
            with self.dictionary._lock:
                r = self.dictionary._conn.execute("SELECT 1 FROM en_dict LIMIT 1").fetchone()
            self._ecdict_ready = r is not None
        except Exception:
            self._ecdict_ready = False
        return self._ecdict_ready

    def _query_ecdict_row(self, word: str) -> dict[str, Any] | None:
        key = (word or "").strip().lower()
        if not key or not self.has_ecdict():
            return None
        if key in self._ecdict_mem:
            return self._ecdict_mem[key]
        try:
            with self.dictionary._lock:
                row = self.dictionary._conn.execute(
                    "SELECT word, phonetic, translation, pos, collins, oxford, tag, bnc, frq, exchange "
                    "FROM en_dict WHERE word_lower = ?",
                    (key,),
                ).fetchone()
            res = dict(row) if row is not None else None
        except Exception:
            res = None
        if len(self._ecdict_mem) > 4096:
            self._ecdict_mem.clear()
        self._ecdict_mem[key] = res
        return res

    def _query_word_family(self, lemma: str) -> list[tuple[str, str, str]]:
        """从本地 ECDICT 0.1ms 抽取同词干派生词族（供悬停联想图谱展示）。"""
        base = (lemma or "").strip().lower()
        if not base or " " in base or len(base) < 3 or not self.has_ecdict():
            return []
        cached_fam = self._word_family_mem.get(base)
        if cached_fam is not None:
            return list(cached_fam)
        stems = [base]
        if base.endswith("e") and len(base) >= 4:
            stems.append(base[:-1])
        elif base.endswith("y") and len(base) >= 4:
            stems.append(base[:-1] + "i")
        cands: list[str] = []
        for st in stems:
            for suf in ("ion", "tion", "ation", "ment", "ness", "ity", "ive", "al", "ful", "less", "able", "ous", "er", "or", "ist", "ly"):
                w = st + suf
                if w != base and w not in cands:
                    cands.append(w)
        # 若本身是派生词，也反查其词根基础词
        for suf in ("tion", "ation", "ion", "ment", "ness", "ity", "ive", "ful", "less", "able", "ly"):
            if base.endswith(suf) and len(base) - len(suf) >= 3:
                root = base[: -len(suf)]
                for r_cand in (root, root + "e", root + "t", root[:-1] + "y" if root.endswith("i") else ""):
                    if r_cand and r_cand != base and r_cand not in cands:
                        cands.append(r_cand)
        if not cands:
            return []
        placeholders = ",".join("?" for _ in cands)
        try:
            with self.dictionary._lock:
                rows = self.dictionary._conn.execute(
                    f"SELECT word, translation, collins, frq FROM en_dict "
                    f"WHERE word_lower IN ({placeholders}) AND translation != '' "
                    f"AND (collins > 0 OR oxford > 0 OR bnc > 0 OR frq > 0 OR tag != '') "
                    f"ORDER BY collins DESC, (CASE WHEN frq > 0 THEN frq ELSE 999999 END) ASC LIMIT 4",
                    tuple(cands),
                ).fetchall()
        except Exception:
            return []
        out: list[tuple[str, str, str]] = []
        for r in rows:
            w = str(r["word"] or "").strip()
            if not w or w.lower() == base:
                continue
            zh_clean, p_tag = clean_ecdict_translation(str(r["translation"] or ""))
            first_line = zh_clean.splitlines()[0] if zh_clean else ""
            if p_tag and first_line.lower().startswith(p_tag):
                first_line = first_line[len(p_tag):].strip()
            short_zh = re.split(r"[；;，,。]", first_line)[0].strip()[:10]
            short_zh = re.sub(r"[（(][^）)]*$", "", short_zh).strip()
            out.append((w, p_tag or "词族", short_zh))
            if len(out) >= 3:
                break
        if len(self._word_family_mem) >= 2048:
            self._word_family_mem.clear()
        self._word_family_mem[base] = list(out)
        return out

    def _infer_etymology_hint(self, lemma: str) -> str:
        """基于 82 词根 × 70 词缀 + ECDICT 实词校验，自动生成清晰易懂的构词助记。"""
        base = (lemma or "").strip().lower()
        if not base or " " in base or len(base) < 6:
            return ""
        blocks = decompose_morphemes(base, ecdict_lookup_fn=self._query_ecdict_row if self.has_ecdict() else None)
        return format_morpheme_hint_text(blocks)

    def lookup_japanese_to_english_hint(
        self,
        ja_term: str,
        match: LookupMatch | None = None,
    ) -> str:
        """为日语词 0.1ms 提取精炼反向英文联想（供看日漫/Galgame 时双向巩固英语）。"""
        term = (ja_term or "").strip()
        if not term or _KATA_ONLY_RE.fullmatch(term):
            return ""
        picks: list[str] = []
        if term in self._ja_to_en_curated:
            picks.extend(self._ja_to_en_curated[term][:2])
        if len(picks) < 2 and match is not None:
            try:
                en_items = match.senses_by_language(max_per_lang=3).get("en", [])
                for si in en_items:
                    for seg in re.split(r"[;；,，/]", si.text):
                        cand = _PAREN_RE.sub("", seg).strip()
                        if cand.lower().startswith("to ") and len(cand) > 4:
                            cand = cand[3:].strip()
                        if cand and re.fullmatch(r"[A-Za-z][A-Za-z' -]{1,22}", cand) and cand.count(" ") <= 2:
                            if cand.lower() not in {x.lower() for x in picks}:
                                picks.append(cand)
                                if len(picks) >= 2:
                                    break
                    if len(picks) >= 2:
                        break
            except Exception:
                pass
        return " · ".join(picks[:2])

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
        return f"v2:{r['id']}:{r['name']}:{r['entry_count']}"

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

        sig_parts = sig.split(":")
        src_id = int(sig_parts[1]) if sig_parts[0].startswith("v") and len(sig_parts) >= 3 else int(sig_parts[0])
        src_count = int(sig_parts[-1])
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
                    exact_freq = freq_map.get(ja_term)
                    if exact_freq is not None:
                        freq = exact_freq
                    else:
                        rd_freq = freq_map.get(ja_rd)
                        # 若汉字写法不在词频表中（如 有る/在る/不味い），不可直接盗用纯假名超高词频！
                        if rd_freq is not None:
                            freq = rd_freq + (18000 if _CJK_RE.search(ja_term) else 0)
                        else:
                            freq = 999999
                    if any(tag in ja_pos.lower() for tag in ("arch", "obs", "obsc", "dated")):
                        freq += 50000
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
        # 若缺少音调、词频或中文义，从本地日语词典秒补（带内存缓存，避免影片字幕反复查库）
        if not pt or not zh or (not rd and not kata):
            cache_key = (term, rd)
            cached = self._ja_meta_mem.get(cache_key)
            if cached is None:
                c_rd, c_pt, c_zh, c_fr = rd, "", "", None
                jm = self.dictionary.lookup_exact_or_deinflect(term, reading_hint=rd, lemma_hint=term)
                if jm is not None:
                    if not c_rd and jm.reading:
                        c_rd = jm.reading
                    if jm.pitches:
                        c_pt = jm.pitches[0]
                    if jm.frequency is not None:
                        c_fr = jm.frequency
                    zh_list = jm.senses_by_language(max_per_lang=2)["zh"]
                    if zh_list:
                        c_zh = zh_list[0].text
                if not c_zh and c_rd and c_rd != term and _CJK_RE.search(term):
                    jm_rd = self.dictionary.lookup_exact_or_deinflect(c_rd, lemma_hint=c_rd)
                    if jm_rd is not None:
                        zh_list = jm_rd.senses_by_language(max_per_lang=1)["zh"]
                        if zh_list:
                            c_zh = zh_list[0].text
                cached = (c_rd, c_pt, c_zh, c_fr)
                if len(self._ja_meta_mem) >= 4096:
                    self._ja_meta_mem.clear()
                self._ja_meta_mem[cache_key] = cached
            c_rd, c_pt, c_zh, c_fr = cached
            if not rd and c_rd:
                rd = c_rd
            if not pt and c_pt:
                pt = c_pt
            if not zh and c_zh:
                zh = c_zh
            if fr is None and c_fr is not None:
                fr = c_fr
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
        pos_hint: str = "",
        is_mid_sentence_capitalized: bool = False,
    ) -> LookupMatch | None:
        """查英文词（或英文短语），优先 ECDICT 权威简中与全量 IPA + 语义三角校验日语联动。"""
        from galgame_anki.core.dictionary import DictEntry, LookupMatch

        raw = (surface or "").strip()
        if not raw:
            return None
        known = known_words or set()
        raw_low = raw.replace("’", "'").lower()

        # 0) 优先查表层词自身在 ECDICT 中的真实 IPA 与精确 exchange 原形（如 went /went/ -> go, screaming /ˈskriːmɪŋ/ -> scream）
        surface_ec = self._query_ecdict_row(raw_low)
        surface_ipa = normalize_ipa(str(surface_ec["phonetic"])) if (surface_ec and surface_ec.get("phonetic")) else ""
        ex_map = parse_ecdict_exchange(str(surface_ec["exchange"])) if (surface_ec and surface_ec.get("exchange")) else {}
        ec_base_lemma = ex_map.get("0", "").lower()
        ec_form_code = ex_map.get("1", "")
        ec_form_reasons: tuple[str, ...] = tuple(
            _EXCHANGE_LABELS[ch] for ch in ec_form_code if ch in _EXCHANGE_LABELS
        )

        # 生成按优先级排序的原形候选列表
        candidates = lemmatize_english_candidates(raw)
        if ec_base_lemma and ec_base_lemma != raw_low:
            # 将 ECDICT 精确原形插到最前
            candidates = [(ec_base_lemma, ec_form_reasons)] + [c for c in candidates if c[0] != ec_base_lemma]

        chosen_lemma = candidates[0][0] if candidates else raw_low
        chosen_reasons: tuple[str, ...] = ()
        curated_entry: dict[str, Any] | None = None
        ecdict_entry: dict[str, Any] | None = None
        cached_entry: dict[str, Any] | None = None
        rev_rows: list[dict[str, Any]] = []

        # 1) 精选英日中联动核心库（覆盖语法功能词、短语、和制英语陷阱、空间介词）
        _NON_INFLECTABLE_POS = ("pron.", "art.", "conj.", "prep.", "aux.", "det.", "int.")
        surface_is_independent_ec = bool(
            surface_ec
            and surface_ec.get("translation")
            and not ec_base_lemma
            and not (
                re.search(r"的(?:过去式|过去分词|现在分词|复数|第三人称单数|比较级|最高级)", str(surface_ec.get("translation") or ""))
                and len(str(surface_ec.get("translation") or "")) < 36
            )
            and (int(surface_ec.get("collins") or 0) >= 1 or int(surface_ec.get("oxford") or 0) >= 1)
        )
        if raw_low in self._curated:
            chosen_lemma = raw_low
            chosen_reasons = ()
            curated_entry = self._curated[raw_low]
        elif ec_base_lemma and ec_base_lemma in self._curated:
            chosen_lemma = ec_base_lemma
            chosen_reasons = ec_form_reasons
            curated_entry = self._curated[ec_base_lemma]
        elif not surface_is_independent_ec:
            for lm, rsn in candidates:
                if lm in self._curated:
                    c_ent = self._curated[lm]
                    c_pos = str(c_ent.get("pos") or "").lower()
                    # 代词/冠词/连词/介词/助动词绝不作为 -ed/-er/-s 词形还原的目标（如防 used -> us）
                    if lm != raw_low and any(c_pos.startswith(p) for p in _NON_INFLECTABLE_POS):
                        continue
                    chosen_lemma = lm
                    chosen_reasons = rsn if lm != raw_low else ()
                    curated_entry = c_ent
                    break

        # 2) 本地 ECDICT 权威英汉大词典（77 万+词条，0.05ms 离线瞬查！）
        if curated_entry is not None:
            ecdict_entry = self._query_ecdict_row(chosen_lemma) or surface_ec
        else:
            # 若表层词有指向原形的 exchange（如 screaming -> scream），优先取原形完整释义，同时保留表层 IPA
            if ec_base_lemma and ec_base_lemma != raw_low:
                base_ec = self._query_ecdict_row(ec_base_lemma)
                if base_ec and base_ec.get("translation"):
                    ecdict_entry = base_ec
                    chosen_lemma = ec_base_lemma
                    chosen_reasons = ec_form_reasons
            if ecdict_entry is None and surface_ec and surface_ec.get("translation"):
                # 若表层释义仅为 "xxx的过去式/复数" 存根，优先用词形还原后的原形完整释义
                tr_s = str(surface_ec["translation"] or "")
                is_stub = bool(re.search(r"的(?:过去式|过去分词|现在分词|复数|第三人称单数|比较级|最高级)", tr_s)) and len(tr_s) < 36
                if is_stub:
                    for lm, rsn in candidates:
                        if lm != raw_low:
                            cand_ec = self._query_ecdict_row(lm)
                            if cand_ec and cand_ec.get("translation"):
                                ecdict_entry = cand_ec
                                chosen_lemma = lm
                                chosen_reasons = rsn
                                break
                if ecdict_entry is None:
                    ecdict_entry = surface_ec
                    chosen_lemma = raw_low
                    chosen_reasons = ()
            if ecdict_entry is None:
                for lm, rsn in candidates:
                    cand_ec = self._query_ecdict_row(lm)
                    if cand_ec and (cand_ec.get("translation") or cand_ec.get("phonetic")):
                        ecdict_entry = cand_ec
                        chosen_lemma = lm
                        chosen_reasons = rsn if lm != raw_low else ()
                        break

        # 3) 永久 SQLite 联网缓存（仅当精选库与 ECDICT 均未命中时才使用，绝不让旧缓存覆盖权威词典！）
        if curated_entry is None and ecdict_entry is None:
            for lm, rsn in candidates:
                if lm in self._en_cache_mem:
                    chosen_lemma = lm
                    chosen_reasons = rsn if lm != raw_low else ()
                    cached_entry = self._en_cache_mem[lm]
                    break

        # 4) 专有名词智能识别：句中首字母大写且精选库 & ECDICT 均未收录（如 Eurycleia / Odysseus），绝不乱机翻！
        is_proper = False
        if (
            curated_entry is None
            and ecdict_entry is None
            and is_mid_sentence_capitalized
            and raw[0].isupper()
            and raw_low not in ENGLISH_STOPWORDS
        ):
            is_proper = True
            cached_entry = None
            chosen_lemma = raw
            chosen_reasons = ()

        # 5) 查询本地 JMdict 离线反向索引获取 🇯🇵 日语对应候选（专有名词跳过）
        if not is_proper:
            self.ensure_reverse_index_ready(async_if_large=True)
            if curated_entry is not None or ecdict_entry is not None:
                rev_rows = self._query_reverse_index(chosen_lemma)
                if not rev_rows and raw_low != chosen_lemma:
                    rev_rows = self._query_reverse_index(raw_low)
            else:
                for lm, rsn in candidates:
                    rows = self._query_reverse_index(lm)
                    if rows:
                        if cached_entry is None:
                            chosen_lemma = lm
                            chosen_reasons = rsn if lm != raw_low else ()
                        rev_rows = rows
                        break

        ja_items: list[JaBridgeItem] = []
        seen_ja: set[str] = set()
        katakana = ""
        katakana_note = ""
        ipa = ""
        pos = ""
        zh_gloss = ""
        difficulty_tag = ""
        etymology_hint = ""
        spatial_schema = ""
        explicit_visual = ""
        contrast_note = ""
        is_phrase = " " in chosen_lemma
        source = "英日联动词库"

        if is_proper:
            pos = "prop.n."
            zh_gloss = "专有名词（人名 / 地名 / 作品专称）"
            source = "语境专有名词识别"
        else:
            if curated_entry is not None:
                ipa = normalize_ipa(str(curated_entry.get("ipa") or ""))
                pos = str(curated_entry.get("pos") or "")
                zh_gloss = str(curated_entry.get("zh") or "")
                katakana = str(curated_entry.get("katakana") or "")
                katakana_note = str(curated_entry.get("katakana_note") or "")
                etymology_hint = str(curated_entry.get("etymology") or "")
                spatial_schema = str(curated_entry.get("schema") or "")
                explicit_visual = str(curated_entry.get("visual") or "")
                contrast_note = str(curated_entry.get("contrast") or "")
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

            if ecdict_entry is not None:
                ec_ipa = normalize_ipa(str(ecdict_entry.get("phonetic") or ""))
                if not ipa and ec_ipa:
                    ipa = ec_ipa
                ec_zh, ec_pos = clean_ecdict_translation(str(ecdict_entry.get("translation") or ""), pos_hint=pos_hint)
                if not zh_gloss and ec_zh:
                    zh_gloss = ec_zh
                    source = "ECDICT 权威英汉词典"
                elif curated_entry is not None and ec_zh and not pos:
                    pos = ec_pos
                if not pos and ec_pos:
                    pos = ec_pos
                difficulty_tag = format_ecdict_difficulty(
                    int(ecdict_entry.get("collins") or 0),
                    int(ecdict_entry.get("oxford") or 0),
                    str(ecdict_entry.get("tag") or ""),
                )

            if cached_entry is not None:
                if not zh_gloss:
                    zh_gloss = str(cached_entry.get("zh_gloss") or "")
                    if zh_gloss:
                        source = "英日联网缓存"
                if not ipa:
                    ipa = normalize_ipa(str(cached_entry.get("ipa") or ""))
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

            # 从 JMdict 反向索引补充日语联动候选，并用「ECDICT 简中 ∩ 日中词典」语义三角校验精准排序！
            rev_candidates: list[tuple[int, int, int, int, JaBridgeItem]] = []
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
                sem_score = _semantic_overlap_score(zh_gloss, item.zh_gloss) if zh_gloss else 0
                ja_pos_raw = str(r.get("pos") or "").lower()
                pos_bonus = 0
                if pos_hint == "v" and ("v" in ja_pos_raw):
                    pos_bonus = 2
                elif pos_hint == "n" and ("n" in ja_pos_raw):
                    pos_bonus = 1
                elif pos_hint == "adj" and ("adj" in ja_pos_raw):
                    pos_bonus = 2
                rev_candidates.append(
                    (
                        0 if item.is_known else 1,
                        -(sem_score + pos_bonus),
                        1 if item.is_katakana else 0,
                        item.frequency if item.frequency is not None else 999999,
                        item,
                    )
                )
            rev_candidates.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
            for _k, _s, _kt, _fr, it in rev_candidates:
                ja_items.append(it)
                if len(ja_items) >= 6:
                    break

            # 仅当用户尚未安装 ECDICT 时才允许极保守兜底；安装 ECDICT 后彻底杜绝二次跳板误译！
            if not zh_gloss and not self.has_ecdict() and ja_items:
                for it in ja_items:
                    if it.zh_gloss and _CJK_RE.search(it.zh_gloss):
                        zh_gloss = it.zh_gloss
                        source = "JMdict↔日中离线联动"
                        break

            # 若允许联网补全且仍缺少简中或 IPA，自动补齐并永久入库
            if allow_online and (not zh_gloss or not ipa):
                online = self.enrich_english_online(chosen_lemma, known_words=known)
                if online is not None:
                    if not zh_gloss and online.zh_gloss:
                        zh_gloss = online.zh_gloss
                    if not ipa and online.ipa:
                        ipa = online.ipa
                    for it in online.ja_links:
                        if it.term not in seen_ja:
                            seen_ja.add(it.term)
                            ja_items.append(it)

        if not zh_gloss and not ja_items and not katakana and not is_proper:
            return None

        # 精选日语词置顶保护 + 熟词锚点置顶；反向索引词已按语义三角校验排序
        curated_ja_count = len(curated_entry.get("ja", [])) if curated_entry else 0
        if curated_ja_count > 0:
            head_ja = ja_items[:curated_ja_count]
            tail_ja = ja_items[curated_ja_count:]
            head_ja.sort(key=lambda it: (0 if it.is_known else 1))
            ja_items = (head_ja + tail_ja)[:5]
        else:
            ja_items = ja_items[:5]

        word_family = self._query_word_family(chosen_lemma) if not is_proper else []
        if not etymology_hint and not is_proper:
            etymology_hint = self._infer_etymology_hint(chosen_lemma)

        visual_motif = (
            resolve_english_visual_motif(
                chosen_lemma,
                pos=pos,
                zh_gloss=zh_gloss,
                spatial_schema=spatial_schema,
                explicit_visual=explicit_visual,
                is_proper_noun=is_proper,
                ecdict_lookup_fn=self._query_ecdict_row if self.has_ecdict() else None,
            )
            if not is_proper
            else None
        )

        effective_ipa = surface_ipa if (surface_ipa and raw_low != chosen_lemma) else (ipa or surface_ipa)
        bridge = EnglishBridgeInfo(
            lemma=chosen_lemma,
            ipa=ipa or surface_ipa,
            pos=pos,
            zh_gloss=zh_gloss,
            ja_links=ja_items,
            katakana=katakana,
            katakana_note=katakana_note,
            is_phrase=is_phrase,
            source=source,
            surface_ipa=effective_ipa,
            difficulty_tag=difficulty_tag,
            word_family=word_family,
            etymology_hint=etymology_hint,
            spatial_schema=spatial_schema,
            contrast_note=contrast_note,
            is_proper_noun=is_proper,
            visual_motif=visual_motif,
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
                reading=bridge.display_ipa,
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
                    reading=bridge.display_ipa,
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

        return LookupMatch(
            surface=raw,
            lemma=chosen_lemma,
            reading=bridge.display_ipa,
            reasons=chosen_reasons,
            bilingual_entries=bi_entries,
            monolingual_entries=mono_entries,
            pitches=[],
            frequency=None,
            english_bridge=bridge,
        )

    def enrich_english_online(
        self,
        en_lemma: str,
        *,
        known_words: set[str] | None = None,
    ) -> EnglishBridgeInfo | None:
        """后台免费补全极少数未收录英文词的简体中文、真实 IPA 音标与日语对应，并永久写入缓存。"""
        import os

        if os.environ.get("GALANKI_DISABLE_ONLINE_TRANSLATE") == "1":
            return None
        import httpx
        from galgame_anki.core.grammar_engine import translate_text_free
        from galgame_anki.core.zh_convert import to_simplified_zh

        key = (en_lemma or "").strip().lower()
        if not key or len(key) < 2:
            return None
        known = known_words or set()

        zh_tr = ""
        ipa_online = ""
        ja_links_raw: list[dict[str, Any]] = []
        try:
            raw_zh = translate_text_free(key, source_lang="en", target_lang="zh-CN", timeout=4.5)
            zh_tr = to_simplified_zh(raw_zh).strip(" 。.;；")
            if not _CJK_RE.search(zh_tr):
                zh_tr = ""
        except Exception:
            zh_tr = ""

        # 同步向免费开源 dictionaryapi.dev 补全真实 IPA 音标
        if " " not in key:
            try:
                resp = httpx.get(
                    f"https://api.dictionaryapi.dev/api/v2/entries/en/{key}",
                    timeout=3.5,
                    headers={"User-Agent": "GalAnki/1.0"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    if isinstance(payload, list) and payload:
                        entry0 = payload[0]
                        raw_ph = str(entry0.get("phonetic") or "")
                        if not raw_ph:
                            for ph in entry0.get("phonetics", []):
                                if isinstance(ph, dict) and ph.get("text"):
                                    raw_ph = str(ph["text"])
                                    break
                        ipa_online = normalize_ipa(raw_ph)
            except Exception:
                ipa_online = ""

        # 若离线索引也未命中对应日语词，顺手补一条日语译词
        existing_rev = self._query_reverse_index(key)
        if not existing_rev:
            try:
                raw_ja = translate_text_free(key, source_lang="en", target_lang="ja", timeout=4.5).strip(" 。.、")
                if raw_ja and _JP_CHAR_RE.search(raw_ja):
                    ja_links_raw.append({"term": raw_ja, "reading": "", "zh_gloss": zh_tr})
            except Exception:
                pass

        if not zh_tr and not ipa_online and not ja_links_raw:
            return None

        self.save_cached_en_entry(key, zh_gloss=zh_tr, ipa=ipa_online, ja_links=ja_links_raw or None)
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
            ipa=ipa_online,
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
