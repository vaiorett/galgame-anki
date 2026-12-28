"""本地离线词典引擎（SQLite + 完整相容 Yomitan .zip 词典格式）。

特性：
1. 内建开箱即用的精选双语+单语+音调词库（含原攻略实战例句词汇）。
2. 直接导入任何社群 Yomitan `.zip` 词典（term_bank_*.json + term_meta_bank_*.json）。
3. 支援一键从 GitHub Releases 下载免费开源 Yomitan 词典（日中、日日、JMdict）。
4. 支援双语与单语词典分组返回，无缝实现原攻略「登楼撤梯」三阶段学习。
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
import tempfile
import threading
import uuid
import zipfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import httpx

from galgame_anki.config import get_data_dir
from galgame_anki.core.deinflector import RULE_NONE, deinflect, pos_matches_rule
from galgame_anki.core.zh_convert import to_simplified_zh_preserving_jp

ProgressCallback = Callable[[str, int], None]

# 100% 实测可用的最佳免费开源 Yomitan 词典直连清单（免受 GitHub API 403 限流）
FREE_DICTIONARY_CATALOG: list[dict[str, Any]] = [
    {
        "id": "wty-ja-zh",
        "name": "⭐ Wiktionary 日中双语词典（Lv.1–2 中文主力・约 6.6 MB）",
        "kind": "bilingual",
        "priority": 5,
        "match_keywords": ["wty-ja-zh"],
        "direct_url": "https://huggingface.co/datasets/daxida/wty-release/resolve/main/latest/dict/ja/zh/wty-ja-zh.zip",
        "description": "免费开源日中双语释义，查词与收录 Anki 时会优先显示中文解释。",
        "recommended_bundle": True,
    },
    {
        "id": "wty-ja-ja",
        "name": "⭐ Wiktionary 日日单语词典（Lv.3 登楼撤梯・约 13.3 MB）",
        "kind": "monolingual",
        "priority": 15,
        "match_keywords": ["wty-ja-ja"],
        "direct_url": "https://huggingface.co/datasets/daxida/wty-release/resolve/main/latest/dict/ja/ja/wty-ja-ja.zip",
        "description": "免费开源日日单语释义，切至 Lv.3 时自动切换为日语解释。",
        "recommended_bundle": True,
    },
    {
        "id": "jitendex",
        "name": "⭐ Jitendex 顶级日英词典（20 万+词条超强断词・约 37 MB）",
        "kind": "bilingual",
        "priority": 25,
        "match_keywords": ["jitendex"],
        "direct_url": "https://github.com/stephenmk/stephenmk.github.io/releases/latest/download/jitendex-yomitan.zip",
        "description": "覆盖率极高的开源词典（英文释义）；若不习惯英文可在上方勾选关闭，只保留中文词典。",
        "recommended_bundle": True,
    },
    {
        "id": "kanjium-pitch",
        "name": "⭐ Kanjium 日语声调词典（高低音调核・约 3 MB）",
        "kind": "meta",
        "priority": 40,
        "match_keywords": ["kanjium"],
        "direct_url": "https://github.com/toasted-nutbread/yomichan-pitch-accent-dictionary/releases/download/1.0.0/kanjium_pitch_accents.zip",
        "description": "自动标注每个词的标准日语高低音调 [0]/[1]/[2] 并写入 Anki 卡片。",
        "recommended_bundle": True,
    },
    {
        "id": "jpdb-freq",
        "name": "⭐ JPDB v2.2 词频表（ACG / Galgame 常用度・约 4 MB）",
        "kind": "meta",
        "priority": 45,
        "match_keywords": ["jpdb"],
        "direct_url": "https://github.com/Kuuuube/yomitan-dictionaries/releases/download/yomitan-permalink/JPDB_v2.2_Frequency_Kana.zip",
        "description": "标示单词在动漫・小说・Galgame 中的出现频率 #排名，帮你优先挑高频词收录。",
        "recommended_bundle": True,
    },
    {
        "id": "jmdict-en",
        "name": "JMdict 日英轻量标准版（约 14.6 MB・可选）",
        "kind": "bilingual",
        "priority": 30,
        "match_keywords": ["jmdict"],
        "direct_url": "https://github.com/yomidevs/jmdict-yomitan/releases/latest/download/JMdict_english_without_proper_names.zip",
        "description": "经典轻量版开源日英词典；已装日中词典时可视个人习惯于上方打开或停用。",
        "recommended_bundle": False,
    },
    {
        "id": "ecdict-en-zh",
        "name": "⭐ ECDICT 权威英汉离线词典（77万词条・简中+国际音标+星级・约 18 MB）",
        "kind": "en_bilingual",
        "format": "ecdict_csv",
        "priority": 6,
        "match_keywords": ["ecdict"],
        "direct_url": "https://raw.githubusercontent.com/skywind3000/ECDICT/master/ecdict.csv",
        "description": "MIT 开源权威英汉离线大词典，含 77 万词条、全量国际音标 IPA、柯林斯星级与词形还原表，看英文视频 0.05ms 秒查。",
        "recommended_bundle": False,
        "license": "MIT",
    },
]


@dataclass(frozen=True)
class SenseItem:
    """保留义项层级的语言、来源、词性、语体与顺序（原文与简中显示并存）。"""

    text: str
    raw_text: str
    lang: str               # "zh" | "ja" | "en"
    dict_name: str
    dict_kind: str          # "bilingual" | "monolingual"
    pos: str = ""
    register: str = ""      # e.g. "arch" | "obs" | "hist" | "col" | "sl" | "fam" | "suf" | "derog"
    order: int = 0
    score: int = 0


@dataclass
class DictEntry:
    term: str
    reading: str
    pos: str
    glosses: list[str]
    dict_name: str
    dict_kind: str  # bilingual | monolingual
    score: int = 0
    pitches: list[str] = field(default_factory=list)
    frequency: int | None = None


@dataclass
class LookupMatch:
    surface: str
    lemma: str
    reading: str
    reasons: tuple[str, ...]
    bilingual_entries: list[DictEntry] = field(default_factory=list)
    monolingual_entries: list[DictEntry] = field(default_factory=list)
    pitches: list[str] = field(default_factory=list)
    frequency: int | None = None
    alt_matches: list["LookupMatch"] = field(default_factory=list)
    english_bridge: Any = None

    @property
    def all_entries(self) -> list[DictEntry]:
        return self.bilingual_entries + self.monolingual_entries

    def structured_senses(
        self,
        lang: str | None = None,
        max_senses: int = 6,
        convert_tw: bool = False,
        convert_sc: bool = True,
    ) -> list[SenseItem]:
        """提取含语言、来源、词性、语体标记的结构化义项清单。"""
        items = extract_structured_senses(
            self.all_entries,
            max_per_lang=max_senses,
            convert_tw=convert_tw,
            convert_sc=convert_sc,
        )
        if lang is None:
            return items
        return [s for s in items if s.lang == lang][:max_senses]

    def senses_by_language(
        self,
        max_per_lang: int = 6,
        convert_tw: bool = False,
        convert_sc: bool = True,
    ) -> dict[str, list[SenseItem]]:
        """依明确语言标记将义项分流为简中（zh）、日日（ja）、日英（en）。"""
        grouped: dict[str, list[SenseItem]] = {"zh": [], "ja": [], "en": []}
        for item in extract_structured_senses(
            self.all_entries,
            max_per_lang=max_per_lang,
            convert_tw=convert_tw,
            convert_sc=convert_sc,
        ):
            if item.lang in grouped and len(grouped[item.lang]) < max_per_lang:
                grouped[item.lang].append(item)
        return grouped

    def best_sense_with_fallback(
        self,
        preference: str = "bilingual",
        strict: bool = False,
        convert_tw: bool = False,
        convert_sc: bool = True,
    ) -> tuple[str, str, str]:
        """依偏好返回 (主释义, 实际语言, 备援标签)；备援标签保持留白，界面干净不冗余。"""
        by_lang = self.senses_by_language(max_per_lang=4, convert_tw=convert_tw, convert_sc=convert_sc)
        if preference == "monolingual":
            if by_lang["ja"]:
                return by_lang["ja"][0].text, "ja", ""
            if not strict:
                if by_lang["zh"]:
                    return by_lang["zh"][0].text, "zh", ""
                if by_lang["en"]:
                    return by_lang["en"][0].text, "en", ""
            return "", "", ""
        if by_lang["zh"]:
            return by_lang["zh"][0].text, "zh", ""
        if by_lang["en"]:
            return by_lang["en"][0].text, "en", ""
        if not strict and by_lang["ja"]:
            return by_lang["ja"][0].text, "ja", ""
        return "", "", ""

    def concise_senses(
        self,
        preference: str = "bilingual",
        max_senses: int = 6,
        strict: bool = False,
    ) -> list[str]:
        """提炼干净的独立单行核心义项（遵循 SuperMemo 最小信息原则，绝不把整本词典硬搬进卡片）。"""
        target = self.monolingual_entries if preference == "monolingual" else self.bilingual_entries
        if not target and not strict:
            target = self.bilingual_entries or self.monolingual_entries
        if not target:
            return []
        return extract_concise_senses(target, max_senses=max_senses)

    def best_concise_meaning(self, preference: str = "bilingual", strict: bool = False) -> str:
        """返回最适合放进 Anki 卡片的 1 行重点核心释义（严格去重，绝不把多本词典重复义项拼接在一起）。"""
        senses = self.concise_senses(preference, max_senses=4, strict=strict)
        if senses:
            if preference == "bilingual":
                zh_senses = [s for s in senses if _is_chinese_gloss(s)]
                if zh_senses:
                    senses = zh_senses
            first = senses[0]
            # 仅当首义项极短（<= 3 字且不含多义分隔）且第二义项非地名/衍生长词且完全不重叠时才补充 1 条近义
            if (
                len(first) <= 3
                and not re.search(r"[、，,；;。！？]", first)
                and len(senses) > 1
                and len(senses[1]) <= 10
                and not (len(first) >= 2 and senses[1].startswith(first))
                and not _senses_semantically_overlap(first, senses[1])
            ):
                return f"{first}、{senses[1]}"
            return first
        if strict:
            return ""
        return self.primary_definition(preference)

    def primary_definition(self, preference: str = "bilingual") -> str:
        """依目前阶段偏好组装干净简洁的释义文字（自动去杂讯与重定向存根）。"""
        senses = self.concise_senses(preference, max_senses=4)
        if senses:
            return "\n".join(senses)
        target = self.monolingual_entries if preference == "monolingual" else self.bilingual_entries
        if not target:
            target = self.bilingual_entries or self.monolingual_entries
        lines: list[str] = []
        for entry in target[:2]:
            for g in entry.glosses[:3]:
                cleaned = _clean_gloss_noise(g)
                if cleaned and cleaned not in lines:
                    lines.append(cleaned)
        return "\n".join(lines[:4])


_INFLECTION_STUB_RE = re.compile(
    r"(?:^[\u3040-\u9fff々ー]*\s*(?:continuative|stem|attributive|imperative|hypothetical|"
    r"past tense|conjunctive|negative|passive|causative|potential|inflection of|form of|verb form|adverbial form)|"
    r"redirected from|alternative kanji|alternative spelling|alternative form of|obsolete spelling|"
    r"alt-of$|alternative$|transliteration\b|^⟶|「[^」]+」を参照)",
    re.IGNORECASE,
)

_SKIP_SENSE_LINE_RE = re.compile(
    r"^(?:例：|　例：|see:|see also|cf\.|compare|\d{4}[，,年]|Wiktionary|JMdict\b|Tatoeba|forms(?:\b|[\u3040-\u9fff])|Note$|"
    r"redirected from|.*redirected from|最早[见見][于於]|最早引文|可考[于於]|原[为為]\s*[\u3040-\u9fff]|"
    r".*alternative kanji|.*alternative spelling|.*alt-of$|.*alternative$|.*transliteration\b|"
    r"⟶.*|（[^）]+）「[^」]+」を参照|「[^」]+」を参照|同上[。.]?$|略$|解剖[学學]$|"
    r"平假名音[节節]|片假名音[节節]|音[节節][ぁ-んァ-ン]|"
    r"(?:男性|女性)?人名$|姓氏$|地名$|名字$|大阿[尔爾]克那|須弥山|ૐ|和文通話表|"
    r"〈[^〉]+〉|.*（[★🅁①-⑨]）$|as\s+[\u3040-\u9fff]|from\s+[\u3040-\u9fff]|abbr\.\s+of\s+|usu\.\s+as\s+|"
    r"(?:(?:inf|col|arch|obs|hist|sl|vulg|derog|pol|hum|hon|abbr|uk|fam|id|chn|exp|noun|verb|"
    r"adverb|adjective|pronoun|particle|interjection|kana|slang|colloquial|childish|"
    r"na-adj|no-adj|i-adj|5-dan|1-dan|ichidan|godan|suru|transitive|intransitive|go-on|kan-on)[\s,.]*)+$|"
    r"(?:非形式的|形式的|口語|文語|俗語|雅語|古語|廃語|方言|卑語|敬語|謙譲語|丁寧語|尊敬語|"
    r"自五|他五|自他五|自一|他一|自他一|自サ|他サ|自動|他動|自動詞|他動詞|自他動|"
    r"名詞|動詞|形容詞|形容動詞|副詞|感動詞|接続詞|連体詞|代名詞|接尾辞|接頭辞|"
    r"形|形動|名|副|感|連|接|代|接尾|接頭)$)",
    re.IGNORECASE,
)
_PURE_KANA_LINE_RE = re.compile(r"^[ぁ-んァ-ンー\s・]+$")

# Jitendex 旧版导入时黏连在英文义项前的标签（刻意排除单独 exp 误伤 expect/explain，exp 须后接其他标签或 "to "）
_JITENDEX_TAG_TOKEN = (
    r"(?:expression|noun|verb|adverb|adjective|pronoun|particle|conjunction|interjection|"
    r"counter|auxiliary|prefix|suffix|abbr\.|colloquial|slang|childish|archaic|dated|obsolete|"
    r"vulgar|derogatory|honorific|humble|polite|familiar|formal|literary|poetic|rare|sensitive|"
    r"idiomatic|idiom|proverb|onomatopoeia|wasei|historical|jocular|euphemistic|"
    r"physics|biology|anatomy|chemistry|medicine|mathematics|law|finance|business|military|"
    r"linguistics|grammar|computing|internet|sports|baseball|music|food|mahjong|shogi|sumo|"
    r"Buddhism|Shinto|Christianity|no-adj|na-adj|i-adj|taru-adj|ku-adj|suru|transitive|"
    r"intransitive|kana|[15]-dan|ichidan|godan|kuru|irregular|n-pref|n-suf)"
)
_JITENDEX_GLUED_POS_RE = re.compile(
    rf"^(?:exp(?={_JITENDEX_TAG_TOKEN}|to\s)|{_JITENDEX_TAG_TOKEN})+",
)
_KATAKANA_LOANWORD_RE = re.compile(r"^[ァ-ヶー・ヴ]{2,}$")
_HIRAGANA_ONLY_RE = re.compile(r"^[ぁ-んー]+$")
_FOREIGN_LANG_NOTE_RE = re.compile(
    r"^(German|French|Dutch|Portuguese|Italian|Spanish|Russian|Latin|Greek):\s*(.+)$",
    re.IGNORECASE,
)
_LANG_ZH_MAP = {
    "german": "德",
    "french": "法",
    "dutch": "荷",
    "portuguese": "葡",
    "italian": "义",
    "spanish": "西",
    "russian": "俄",
    "latin": "拉",
    "greek": "希",
}
_REGISTER_TOKENS = ("arch", "obs", "hist", "derog", "vulg", "col", "sl", "fam", "hon", "hum", "pol", "suf", "chn")


def is_katakana_loanword(term: str) -> bool:
    """判断词头是否为纯片假名外来语（至少 2 字元，如 ロボット、システム、エネルギー）。"""
    return bool(_KATAKANA_LOANWORD_RE.match((term or "").strip()))


def _strip_jitendex_pos_prefix(text: str) -> str:
    """清理 Jitendex 结构化词条黏连在英文义项前的词性前缀（相容已导入旧库）。"""
    m = _JITENDEX_GLUED_POS_RE.match(text)
    if not m:
        return text
    rest = text[m.end():].strip()
    rest = re.sub(r"^\(spec\.\)\s*(?:intransitive|transitive)\s*", "", rest)
    if rest and re.match(r"^[A-Za-z(]", rest):
        return rest
    return text


def classify_entry_language(entry: DictEntry) -> str:
    """依來源詞典與實際文字明確區分義項語言：zh（繁中）/ ja（日日）/ en（日英），不單靠漢字誤判。"""
    if entry.dict_kind == "monolingual":
        return "ja"
    low = (entry.dict_name or "").lower()
    if any(k in low for k in ("ja-zh", "zh", "中", "雙語", "双语", "漢", "汉", "繁", "簡")):
        return "zh"
    if any(k in low for k in ("jmdict", "jitendex", "en-")) or re.search(
        r"(?:^|[^a-z])(?:en|eng|english)(?:$|[^a-z])", low
    ):
        return "en"
    sample = " ".join(entry.glosses[:2])
    return "zh" if _is_chinese_gloss(sample) else "en"


def _extract_register_tag(pos: str) -> str:
    low = f" {(pos or '').lower()} "
    found = [tok for tok in _REGISTER_TOKENS if re.search(rf"(?<![a-z]){tok}(?![a-z])", low)]
    return " ".join(found)


@lru_cache(maxsize=1)
def _get_opencc_s2twp() -> Any:
    try:
        import opencc  # type: ignore[import-not-found]

        return opencc.OpenCC("s2twp.json")
    except Exception:
        return None


_S2TW_PHRASES: tuple[tuple[str, str], ...] = (
    ("国家统治者", "国家统治者"),
    ("君主国", "君主国"),
    ("称谓后缀", "称谓后缀"),
    ("后接于", "后接于"),
    ("总之", "总之"),
    ("暂且", "暂且"),
    ("机会", "机会"),
    ("或许", "或许"),
    ("确实", "确实"),
    ("认真", "认真"),
    ("实打实", "实打实"),
    ("办不到", "办不到"),
    ("车站", "车站"),
    ("领主", "领主"),
    ("贵族", "贵族"),
    ("应招", "应招"),
    ("应征", "应征"),
    ("意图", "意图"),
    ("分别", "分别"),
    ("分离", "分离"),
    ("系统", "系统"),
    ("体系", "体系"),
    ("变得", "变得"),
    ("严重", "严重"),
    ("厉害", "厉害"),
    ("合并", "合并"),
    ("合计", "合计"),
    ("没有", "没有"),
    ("无", "无"),
)


def normalize_zh_cn(text: str) -> str:
    """将已确认为中文的释义规范化为简体中文显示（优先本机 libopencc t2s，并保护日语引文）。"""
    if not text or not _is_chinese_gloss(text):
        return text
    return to_simplified_zh_preserving_jp(text)


def normalize_zh_tw(text: str) -> str:
    """將已確認為中文的釋義轉為台灣正體顯示（優先使用 OpenCC s2twp，無套件時使用內建映射）。"""
    if not text or not _is_chinese_gloss(text):
        return text
    cc = _get_opencc_s2twp()
    if cc is not None:
        try:
            return str(cc.convert(text))
        except Exception:
            pass
    out = text
    for src, dst in _S2TW_PHRASES:
        if src in out:
            out = out.replace(src, dst)
    return out.translate(_S2T_NORM)


def extract_loanword_origins(
    entries: list[DictEntry],
    term: str,
    max_items: int = 3,
) -> list[str]:
    """针对片假名外来语，从双语词典（JMdict／Jitendex）精准提取对应英文／外文原词。"""
    if not is_katakana_loanword(term) or not entries:
        return []
    origins: list[str] = []
    seen: set[str] = set()
    for entry in entries[:6]:
        if entry.dict_kind != "bilingual":
            continue
        entry_added = 0
        for g in entry.glosses[:4]:
            cleaned = _clean_gloss_noise(g)
            if not cleaned:
                continue
            for raw_ln in cleaned.splitlines():
                ln = raw_ln.strip()
                if not ln:
                    continue
                if _SKIP_SENSE_LINE_RE.match(ln) or _INLINE_FURIGANA_RE.search(ln):
                    continue
                if re.search(r"[\u3040-\u9fff]", ln):
                    continue
                ln = _strip_jitendex_pos_prefix(ln).strip(" ;,.")
                if not ln or _SKIP_SENSE_LINE_RE.match(ln):
                    continue
                fm = _FOREIGN_LANG_NOTE_RE.match(ln)
                if fm:
                    lang_zh = _LANG_ZH_MAP.get(fm.group(1).lower(), fm.group(1))
                    ln = f"{fm.group(2).strip()} ({lang_zh})"
                if ";" in ln or ln.startswith(('"', "'")) or len(ln.split()) > 3 or len(ln) > 28:
                    continue
                if not re.search(r"[A-Za-z]{2,}", ln):
                    continue
                key = ln.lower()
                if key in seen or any(key in s or s in key for s in seen if len(s) >= 4):
                    continue
                seen.add(key)
                origins.append(ln)
                entry_added += 1
                if len(origins) >= max_items:
                    return origins
                if entry_added >= 2:
                    break
            if entry_added >= 2:
                break
    return origins


_CITATION_LINE_RE = re.compile(
    r"(?:→ISBN|ISBN\b|虛構作品|虚构作品|頁：|ページ：|^\d{4}年\s*\d+月|收錄於|收录于|"
    r"^[（\(][^）\)]{1,32}『[^』]+』[^）\)]*[）\)]$)"
)
_INLINE_CIRCLED_SPLIT_RE = re.compile(r"\s*(?=[①-⑨])")
_ASCII_DOMAIN_TAG_RE = re.compile(r"^[A-Za-z][A-Za-z\s/-]{0,20}$")

_INLINE_FURIGANA_RE = re.compile(r"[\u4e00-\u9fff々]\([ぁ-んァ-ヶー]{1,6}\)")
_LEADING_POS_NOISE_RE = re.compile(
    r"^(?:(?:[1-9][\.\、\s]+|[①-⑨]\s*)|(?:(?:名|動|自|他|形|形動|副|サ|五|一|感|連|接)[・?？/\s]+)+)+"
)
_S2T_SRC = (
    "学语词义觉听说见现关开门间时书车东飞机气电话读写买卖进过还这个们实际边点头脸声响乐欢爱恋梦变动运经验结构组织认识记忆决定选择应该帮助给让离别对错难简单复杂强弱轻长远广满静温热凉干湿脏净坏伤惊担忧烦恼愿望兴够准备计划练习试战胜负护救杀醒飞游击碎断烧扫画唱弹照录播传送借换赔赚费贵贱穷约规则律权责任务业职馆院厂场港桥路镇城国陆岛湾雾雷风云阳阴树叶种麦鸟鸡鸭鹅猪猫马龙龟虫兽严厉征应体烫发内众"
    "统称谓缀暂认确办站领贵习图无总虽举几类叙毕"
)
_S2T_DST = (
    "学语词义觉听说见现关开门间时书车东飞机气电话读写买卖进过还这个们实际边点头脸声响乐欢爱恋梦变动运经验结构组织认识记忆决定选择应该帮助给让离别对错难简单复杂强弱轻长远广满静温热凉干湿脏净坏伤惊担忧烦恼愿望兴够准备计划练习试战胜负护救杀醒飞游击碎断烧扫画唱弹照录播传送借换赔赚费贵贱穷约规则律权责任务业职馆院厂场港桥路镇城国陆岛湾雾雷风云阳阴树叶种麦鸟鸡鸭鹅猪猫马龙龟虫兽严厉征应体烫发内众"
    "统称谓缀暂认确办站领贵习图无总虽举几类叙毕"
)
_S2T_NORM = str.maketrans(_S2T_SRC, _S2T_DST)
_ATOM_SPLIT_RE = re.compile(r"[、，,；;／/\s。！？!?·・]+")
_PAREN_STRIP_RE = re.compile(r"[（\(][^）\)]*[）\)]")


def _is_chinese_gloss(text: str) -> bool:
    """判断释义是否为真正的中文释义（排除英文用法如 'as 下から, 下より, etc.' 与纯日文短句）。"""
    if not text:
        return False
    hanzi = len(re.findall(r"[\u4e00-\u9fff]", text))
    if hanzi == 0:
        return False
    ascii_letters = len(re.findall(r"[A-Za-z]", text))
    if ascii_letters >= hanzi * 2 and ascii_letters >= 4:
        return False
    kana = len(re.findall(r"[ぁ-んァ-ヶ]", text))
    if kana > hanzi and kana >= 2:
        return False
    return True


def _sense_atoms(text: str) -> set[str]:
    """将一条释义拆成标准化语意原子集合（简繁归一、去括号补充），供跨词典去重使用。"""
    no_paren = _PAREN_STRIP_RE.sub("", text).translate(_S2T_NORM).lower()
    atoms: set[str] = set()
    for part in _ATOM_SPLIT_RE.split(no_paren):
        p = part.strip("「」『』\"'.,:-_~〜")
        if p:
            atoms.add(p)
    return atoms


def _senses_semantically_overlap(a: str, b: str) -> bool:
    """判断两条释义是否实质重复或互为子集（例如「外面、外部、户外」与「外面」）。"""
    aa = _sense_atoms(a)
    bb = _sense_atoms(b)
    if not aa or not bb:
        return False
    if bb <= aa or aa <= bb:
        return True
    inter = len(aa & bb)
    if inter == 0:
        return False
    return (inter / min(len(aa), len(bb))) >= 0.6


def _extract_senses_dedup(entries: list[DictEntry], max_senses: int = 6) -> list[str]:
    return extract_concise_senses(entries, max_senses=max_senses)


_ETYMOLOGY_HEAD_RE = re.compile(r"^(?:词源|詞源|語源|语源|Etymology\b)")
_ETYMOLOGY_CONT_RE = re.compile(
    r"(?:词源|詞源|語源|语源|派生自|源自|原意|上古|中古|中世|室町|平安|江戸|江户|古旧|同源|"
    r"原始日語|原始日语|縮略|缩略|變換自|变换自|截斷形式|截断形式|和製英語|和制英语|"
    r"詞彙.*由以下|词汇.*由以下|字面意思|熟字訓|熟字训|沒有末尾|没有末尾|首次出現|首次出现|"
    r"最早出現|最早出现|最早引文|變自|变自|轉變自|转变自|可能是|讀法|读法|根據.*所說|根据.*所说|"
    r"フリー百科事典|ウィキペディア|\[Alt:|日本祖語|古典日本語|連濁|连浊|の転|の略|の縮約)"
)
_ETYMOLOGY_RUBY_COMP_RE = re.compile(r"^[\u4e00-\u9fffぁ-んァ-ヶ々]+(?:\([ぁ-んァ-ヶa-zA-Z]+\))?\s*\([a-zA-Zāīūēō]+[,，]")
_NUMBERED_ZH_SENSE_RE = re.compile(r"^\d{1,2}\s*[.．、]\s*([（(\u3400-\u9fff].*)$")
_ETYMOLOGY_BRIDGE_LINES = {"發展", "发展", "演變", "演变"}
_WTY_EX_COUNT_RE = re.compile(r"(\d+)\s*例")
_HAS_KANJI_RE = re.compile(r"[\u4e00-\u9fff々]")
_HAS_JP_KANA_RE = re.compile(r"[ぁ-んァ-ン]")


def _clean_gloss_noise(text: str) -> str:
    """移除 Wiktionary 杂讯页尾、重定向标记、冗长词源开场白并美化例句换行。"""
    raw_lines = [
        ln.strip()
        for ln in text.splitlines()
        if ln.strip()
        and "Wiktionary | Kaikki" not in ln
        and "redirected from" not in ln.lower()
    ]
    if not raw_lines:
        return ""

    lines = list(raw_lines)
    if _ETYMOLOGY_HEAD_RE.match(lines[0]):
        idx = 1
        while idx < len(lines) and (
            _ETYMOLOGY_CONT_RE.search(lines[idx])
            or _ETYMOLOGY_RUBY_COMP_RE.match(lines[idx])
            or lines[idx] == "]"
            or (lines[idx].rstrip("：:") in _ETYMOLOGY_BRIDGE_LINES and idx + 1 < len(lines)
                and _ETYMOLOGY_CONT_RE.search(lines[idx + 1]))
        ):
            idx += 1
        if idx < len(lines):
            lines = lines[idx:]
        else:
            lines = []

    formatted: list[str] = []
    for ln in lines:
        # 保留例句数标记供 extract_concise_senses 精准略过后续 N 组例句＋译文
        pretty = _WTY_EX_COUNT_RE.sub(r"\n　例[\1]：", ln)
        formatted.append(pretty)
    return "\n".join(formatted).strip()


_EX_COUNT_MARKER_RE = re.compile(r"^[　\s]*例\[(\d+)\]：")


def _iter_entry_clean_senses(entry: DictEntry, is_mono: bool) -> list[str]:
    """从单一 DictEntry 抽取出干净独立义项文字（去例句、词源、转址、词性黏连杂讯）。"""
    out: list[str] = []
    entry_lang = classify_entry_language(entry)
    head_term = (entry.term or "").strip()

    for g in entry.glosses[:5]:
        cleaned = _clean_gloss_noise(g)
        if not cleaned:
            continue
        lines = cleaned.splitlines()
        if entry_lang == "zh" and "wty" in entry.dict_name.lower():
            numbered = [m[1] for line in lines if (m := _NUMBERED_ZH_SENSE_RE.match(line))]
            if numbered:
                lines = numbered
        skip_remaining = 0
        for raw_ln in lines:
            ln = raw_ln.strip()
            if not ln:
                continue
            if _CITATION_LINE_RE.search(ln):
                continue
            em = _EX_COUNT_MARKER_RE.match(ln)
            if em:
                n_ex = int(em.group(1))
                skip_remaining = max(0, min(8, n_ex - 1)) if is_mono else max(1, min(12, n_ex * 2 - 1))
                continue
            if ln.startswith("例：") or ln.startswith("　例："):
                skip_remaining = max(skip_remaining, 0 if is_mono else 1)
                continue
            if skip_remaining > 0:
                skip_remaining -= 1
                continue
            if _SKIP_SENSE_LINE_RE.match(ln):
                continue
            if not is_mono and _PURE_KANA_LINE_RE.match(ln):
                continue
            if is_mono and _ASCII_DOMAIN_TAG_RE.match(ln):
                continue
            if _INFLECTION_STUB_RE.search(ln):
                continue
            if not is_mono and _INLINE_FURIGANA_RE.search(ln):
                skip_remaining = max(skip_remaining, 1)
                continue
            if not is_mono:
                if len(ln) >= 12 and len(re.findall(r"[！？!?]+", ln)) >= 2:
                    continue
                kana_cnt = len(re.findall(r"[ぁ-んァ-ン]", ln))
                if kana_cnt >= 3 and ln.endswith(("。", "！", "？", "‼", "!", "?")):
                    skip_remaining = max(skip_remaining, 1)
                    continue
                if kana_cnt >= 1 and len(ln) <= 6 and not re.search(r"[，,、。；;]", ln):
                    continue

            if re.match(r"^[\u3040-\u9fff々ー]+【[ぁ-んァ-ンー]+】$", ln):
                continue

            sub_parts = (
                [p.strip() for p in _INLINE_CIRCLED_SPLIT_RE.split(ln) if p.strip()]
                if ("①" in ln and "②" in ln)
                else [ln]
            )
            for part in sub_parts:
                cur = _strip_jitendex_pos_prefix(part).strip()
                if not is_mono:
                    cur = _LEADING_POS_NOISE_RE.sub("", cur).strip()
                else:
                    cur = re.sub(r"^[①-⑨]\s*", "", cur).strip()
                cur = cur.strip("。；;")
                if not cur or _SKIP_SENSE_LINE_RE.match(cur):
                    continue
                # 中日同形词（如 君主 -> 君主）在中文双语词典中是有效核心释义，不得误删导致次义「君主国」抢占首义；
                # 仅在单语词典或非中文条目中过滤与词头完全相同的回显。
                if cur == head_term and (is_mono or entry_lang != "zh" or not _is_chinese_gloss(cur) or len(cur) < 2):
                    continue
                compact = cur[:72] + ("…" if len(cur) > 72 else "")
                out.append(compact)
    return out


def extract_structured_senses(
    entries: list[DictEntry],
    max_per_lang: int = 6,
    *,
    convert_tw: bool = False,
    convert_sc: bool = True,
) -> list[SenseItem]:
    """保留义项层级的语言、来源、词性、语体与顺序，按语言分别去重（简中／日日／日英互不污染）。"""
    results: list[SenseItem] = []
    seen_norm_by_lang: dict[str, set[str]] = {"zh": set(), "ja": set(), "en": set()}
    seen_atoms_by_lang: dict[str, set[str]] = {"zh": set(), "ja": set(), "en": set()}
    texts_by_lang: dict[str, list[str]] = {"zh": [], "ja": [], "en": []}

    order_counter = 0
    for entry in entries[:14]:
        is_mono = entry.dict_kind == "monolingual"
        entry_lang = classify_entry_language(entry)
        reg = _extract_register_tag(entry.pos)
        for raw_sense in _iter_entry_clean_senses(entry, is_mono=is_mono):
            lang = entry_lang
            if lang == "zh" and not _is_chinese_gloss(raw_sense):
                # 双语中文词典偶含纯英文备注，不误归为中文
                if re.search(r"[A-Za-z]{2,}", raw_sense) and not _HAS_JP_KANA_RE.search(raw_sense):
                    lang = "en"
                else:
                    continue
            if len(texts_by_lang[lang]) >= max_per_lang:
                continue
            norm = re.sub(r"[\s，,、。；;・]+", "", raw_sense.translate(_S2T_NORM).lower())
            if not norm or norm in seen_norm_by_lang[lang]:
                continue
            atoms = _sense_atoms(raw_sense)
            if atoms:
                if atoms <= seen_atoms_by_lang[lang]:
                    continue
                if any(_senses_semantically_overlap(raw_sense, prev) for prev in texts_by_lang[lang]):
                    continue
            seen_norm_by_lang[lang].add(norm)
            seen_atoms_by_lang[lang].update(atoms)
            texts_by_lang[lang].append(raw_sense)
            if lang == "zh":
                if convert_tw:
                    display_txt = normalize_zh_tw(raw_sense)
                elif convert_sc:
                    display_txt = normalize_zh_cn(raw_sense)
                else:
                    display_txt = raw_sense
            else:
                display_txt = raw_sense
            results.append(
                SenseItem(
                    text=display_txt,
                    raw_text=raw_sense,
                    lang=lang,
                    dict_name=entry.dict_name,
                    dict_kind=entry.dict_kind,
                    pos=entry.pos,
                    register=reg,
                    order=order_counter,
                    score=entry.score,
                )
            )
            order_counter += 1
    return results


def extract_concise_senses(entries: list[DictEntry], max_senses: int = 6, *, prefer_chinese: bool = True) -> list[str]:
    """从多本词典中提炼出干净、不重复、去例句杂讯且聚焦重点的独立核心义项。"""
    senses: list[str] = []
    seen_norm: set[str] = set()
    seen_atoms: set[str] = set()
    is_mono_only = bool(entries) and all(e.dict_kind == "monolingual" for e in entries)

    for entry in entries[:8]:
        for compact in _iter_entry_clean_senses(entry, is_mono=is_mono_only):
            norm = re.sub(r"[\s，,、。；;・]+", "", compact.translate(_S2T_NORM).lower())
            if not norm or norm in seen_norm:
                continue

            atoms = _sense_atoms(compact)
            if atoms:
                if atoms <= seen_atoms:
                    continue
                if any(_senses_semantically_overlap(compact, prev) for prev in senses):
                    continue

            seen_norm.add(norm)
            seen_atoms.update(atoms)
            senses.append(compact)
            if len(senses) >= max_senses * 3:
                break
        if len(senses) >= max_senses * 3:
            break

    # 双语模式：只要已有真正中文核心释义，就直接隐藏多余英文词典重复义项，让 Anki 卡片与胶囊聚焦中文重点！
    if prefer_chinese and not is_mono_only:
        zh_senses = [s for s in senses if _is_chinese_gloss(s)]
        if zh_senses:
            return zh_senses[:max_senses]
    return senses[:max_senses]


def _is_inflection_stub_entries(entries: list[DictEntry]) -> bool:
    """判断查到的词条是否全都是屈折存根、重定向或方言干扰（保留真实现代口语 col / 缩略 abbr 词条如 ガチ、とりま）。"""
    if not entries:
        return False
    if all(
        any(tag in e.pos.lower() for tag in ("dialect", "non-lemma", "char", "forms"))
        for e in entries[:2]
    ):
        return True
    for entry in entries:
        is_mono = entry.dict_kind == "monolingual"
        if _iter_entry_clean_senses(entry, is_mono=is_mono):
            return False
    return True


_JITENDEX_BLOCK_DATA_TYPES = frozenset(
    {
        "part-of-speech-info",
        "misc-info",
        "field-info",
        "dialect-info",
        "info-gloss",
        "glossary",
        "sense-group",
        "example-sentence",
        "example-sentence-a",
        "example-sentence-b",
        "xref",
        "antonym",
        "notes",
        "forms",
        "attribution",
    }
)


def _extract_yomitan_text(node: Any) -> str:
    """递回解析 Yomitan structured-content（尊重 Jitendex 节点边界避免标签黏连）与纯字串释义。"""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        parts = [_extract_yomitan_text(item) for item in node]
        return "".join(p for p in parts if p)
    if isinstance(node, dict):
        node_type = node.get("type")
        if node_type == "structured-content":
            return _extract_yomitan_text(node.get("content"))
        if node_type == "text":
            return str(node.get("text", ""))
        tag = node.get("tag", "")
        data = node.get("data")
        data_content = str(data.get("content", "")) if isinstance(data, dict) else ""
        content = _extract_yomitan_text(node.get("content"))
        if tag == "rt":
            return f"({content})" if content else ""
        if tag in ("li", "div", "p", "br", "tr", "dt", "dd") or data_content in _JITENDEX_BLOCK_DATA_TYPES:
            return f"{content}\n" if content else "\n"
        return content
    return str(node)


_DICT_EN_WORD_RE = re.compile(r"(?:^|[^a-z])(?:en|eng|english|ja-en|jp-en)(?:$|[^a-z])")
_MAX_ZIP_JSON_BYTES = 100 * 1024 * 1024  # 单一 Yomitan bank JSON 解压上限 100 MB（防 zip bomb）


def _read_zip_json_safe(zf: zipfile.ZipFile, name: str, max_bytes: int = _MAX_ZIP_JSON_BYTES) -> Any:
    info = zf.getinfo(name)
    if info.file_size > max_bytes:
        raise ValueError(f"词典文件 {name} 解压后大小超过安全上限（{max_bytes // (1024 * 1024)} MB）。")
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as fh:
        while True:
            buf = fh.read(1024 * 1024)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError(f"词典文件 {name} 实际解压大小超过安全上限（{max_bytes // (1024 * 1024)} MB）。")
            chunks.append(buf)
    return json.loads(b"".join(chunks).decode("utf-8"))


def _guess_dict_kind(title: str, sample_gloss: str = "") -> str:
    """自动推断导入词典是双语还是日日单语。"""
    lower = title.lower()
    if any(
        k in lower
        for k in (
            "ja-ja", "wty-ja-ja", "大辞林", "大辞泉", "明镜", "新明解", "広辞苑",
            "三省堂", "国语", "旺文社", "岩波", "monolingual",
            "daijisen", "daijirin", "kojien", "koujien", "meikyo", "shinmeikai",
            "sanseido", "kokugo", "obunsha", "iwanami", "pixiv",
        )
    ):
        return "monolingual"
    if any(k in lower for k in ("ja-zh", "zh", "中", "jmdict", "jitendex", "雙語", "双语", "漢", "汉")) or _DICT_EN_WORD_RE.search(lower):
        return "bilingual"
    # 若释义含大量假名且几乎无中文常见简繁助字/英文单字，视为单语
    kana_count = len(re.findall(r"[ぁ-んァ-ン]", sample_gloss))
    if kana_count >= max(6, len(sample_gloss) * 0.25):
        return "monolingual"
    return "bilingual"


class DictionaryEngine:
    """本地 SQLite 词典检索与管理引擎。"""

    def __init__(self, db_path: Path | None = None, load_starter: bool = True) -> None:
        self.db_path = db_path or (get_data_dir() / "dictionaries.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._english_bridge: Any = None
        self._init_schema()
        if load_starter:
            self.ensure_starter_loaded()

    @property
    def english_bridge(self) -> Any:
        """懒加载英日联动查词引擎（共享同一 SQLite 连接与锁）。"""
        if self._english_bridge is None:
            from galgame_anki.core.english_bridge import EnglishBridgeEngine

            self._english_bridge = EnglishBridgeEngine(self)
        return self._english_bridge

    def lookup_english(
        self,
        surface: str,
        *,
        known_words: set[str] | None = None,
        allow_online: bool = False,
        pos_hint: str = "",
        is_mid_sentence_capitalized: bool = False,
    ) -> LookupMatch | None:
        return self.english_bridge.lookup_english(
            surface,
            known_words=known_words,
            allow_online=allow_online,
            pos_hint=pos_hint,
            is_mid_sentence_capitalized=is_mid_sentence_capitalized,
        )

    def lookup_japanese_to_english_hint(
        self,
        ja_term: str,
        match: LookupMatch | None = None,
    ) -> str:
        return self.english_bridge.lookup_japanese_to_english_hint(ja_term, match)

    def find_english_phrase_for_token(
        self,
        tokens: list[Any],
        token_index: int,
        *,
        known_words: set[str] | None = None,
    ) -> Any:
        return self.english_bridge.find_english_phrase_for_token(
            tokens, token_index, known_words=known_words
        )

    def enrich_english_online(
        self,
        en_lemma: str,
        *,
        known_words: set[str] | None = None,
    ) -> Any:
        return self.english_bridge.enrich_english_online(
            en_lemma, known_words=known_words
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=NORMAL;
            PRAGMA busy_timeout=5000;

            CREATE TABLE IF NOT EXISTS dictionaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                kind TEXT NOT NULL DEFAULT 'bilingual',
                revision TEXT DEFAULT '',
                entry_count INTEGER NOT NULL DEFAULT 0,
                priority INTEGER NOT NULL DEFAULT 100,
                enabled INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS terms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dict_id INTEGER NOT NULL,
                term TEXT NOT NULL,
                reading TEXT NOT NULL,
                pos TEXT NOT NULL DEFAULT '',
                score INTEGER NOT NULL DEFAULT 0,
                glosses_json TEXT NOT NULL,
                FOREIGN KEY (dict_id) REFERENCES dictionaries(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS term_meta (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dict_id INTEGER NOT NULL,
                term TEXT NOT NULL,
                reading TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL,
                data_json TEXT NOT NULL,
                FOREIGN KEY (dict_id) REFERENCES dictionaries(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS zh_gloss_cache (
                term TEXT PRIMARY KEY,
                reading TEXT NOT NULL DEFAULT '',
                zh_gloss TEXT NOT NULL,
                source_text TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS en_dict (
                word_lower TEXT PRIMARY KEY,
                word TEXT NOT NULL,
                phonetic TEXT NOT NULL DEFAULT '',
                translation TEXT NOT NULL DEFAULT '',
                pos TEXT NOT NULL DEFAULT '',
                collins INTEGER NOT NULL DEFAULT 0,
                oxford INTEGER NOT NULL DEFAULT 0,
                tag TEXT NOT NULL DEFAULT '',
                bnc INTEGER NOT NULL DEFAULT 0,
                frq INTEGER NOT NULL DEFAULT 0,
                exchange TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_terms_term ON terms(term);
            CREATE INDEX IF NOT EXISTS idx_terms_reading ON terms(reading);
            CREATE INDEX IF NOT EXISTS idx_terms_dict ON terms(dict_id);
            CREATE INDEX IF NOT EXISTS idx_meta_term ON term_meta(term);
            CREATE INDEX IF NOT EXISTS idx_meta_dict ON term_meta(dict_id);
            CREATE INDEX IF NOT EXISTS idx_meta_mode_term ON term_meta(mode, term);
            """
        )
        # 安全迁移既有资料库：补上可选栏位（旧库完全相容，不遗失任何已安装词典）
        cols = {row["name"] for row in cur.execute("PRAGMA table_info(dictionaries)").fetchall()}
        if "enabled" not in cols:
            cur.execute("ALTER TABLE dictionaries ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
            cols.add("enabled")
        if "source_id" not in cols:
            cur.execute("ALTER TABLE dictionaries ADD COLUMN source_id TEXT NOT NULL DEFAULT ''")
            cols.add("source_id")
        if "license" not in cols:
            cur.execute("ALTER TABLE dictionaries ADD COLUMN license TEXT NOT NULL DEFAULT ''")
            cols.add("license")
        self._has_source_col = "source_id" in cols
        self._has_lic_col = "license" in cols
        self._zh_cache_mem: dict[str, str] = {}
        try:
            for r in cur.execute("SELECT term, zh_gloss FROM zh_gloss_cache").fetchall():
                if r["term"] and r["zh_gloss"]:
                    self._zh_cache_mem[r["term"]] = r["zh_gloss"]
        except Exception:
            pass
        self._conn.commit()

    def get_cached_zh_gloss(self, term: str) -> str:
        """从内存/SQLite 永久简中缓存瞬取译文（0ms）。"""
        t = (term or "").strip()
        if not t:
            return ""
        return self._zh_cache_mem.get(t, "")

    def save_cached_zh_gloss(
        self,
        term: str,
        zh_gloss: str,
        *,
        reading: str = "",
        source_text: str = "",
    ) -> None:
        """将补译得到的简体中文释义永久写入本地 SQLite，后续悬停与收录 0ms 瞬出。"""
        t = (term or "").strip()
        zh = normalize_zh_cn((zh_gloss or "").strip())
        if not t or not zh or not _HAS_KANJI_RE.search(zh):
            return
        self._zh_cache_mem[t] = zh
        with self._lock:
            self._conn.execute(
                "INSERT INTO zh_gloss_cache(term, reading, zh_gloss, source_text, updated_at) "
                "VALUES (?, ?, ?, ?, strftime('%s','now')) "
                "ON CONFLICT(term) DO UPDATE SET reading=excluded.reading, zh_gloss=excluded.zh_gloss, "
                "source_text=excluded.source_text, updated_at=excluded.updated_at",
                (t, reading, zh, source_text[:200]),
            )
            self._conn.commit()

    def list_dictionaries(self) -> list[dict[str, Any]]:
        extra_sel = ""
        if getattr(self, "_has_source_col", True):
            extra_sel += ", source_id"
        if getattr(self, "_has_lic_col", True):
            extra_sel += ", license"
        with self._lock:
            rows = self._conn.execute(
                f"SELECT id, name, kind, revision, entry_count, priority, enabled{extra_sel} "
                "FROM dictionaries ORDER BY priority ASC, id ASC"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["enabled"] = bool(d.get("enabled", 1))
            d.setdefault("source_id", "")
            d.setdefault("license", "")
            out.append(d)
        return out

    def set_dictionary_enabled(self, dict_id: int, enabled: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE dictionaries SET enabled = ? WHERE id = ?",
                (1 if enabled else 0, dict_id),
            )
            self._conn.commit()

    def move_dictionary_priority(self, dict_id: int, direction: int) -> None:
        """上移 (-1) 或下移 (+1) 词典优先顺序。"""
        with self._lock:
            dicts = self.list_dictionaries()
            idx = next((i for i, d in enumerate(dicts) if d["id"] == dict_id), -1)
            if idx < 0:
                return
            target_idx = idx + (-1 if direction < 0 else 1)
            if not (0 <= target_idx < len(dicts)):
                return
            dicts[idx], dicts[target_idx] = dicts[target_idx], dicts[idx]
            for pos, d in enumerate(dicts):
                self._conn.execute(
                    "UPDATE dictionaries SET priority = ? WHERE id = ?",
                    ((pos + 1) * 10, d["id"]),
                )
            self._conn.commit()

    def get_en_fallback_source(self) -> str:
        """返回目前启用的日英备援模式：jmdict / jitendex / both / none。"""
        dicts = self.list_dictionaries()
        has_jm = any("jmdict" in d["name"].lower() and d["enabled"] for d in dicts)
        has_jt = any("jitendex" in d["name"].lower() and d["enabled"] for d in dicts)
        if has_jm and has_jt:
            return "both"
        if has_jm:
            return "jmdict"
        if has_jt:
            return "jitendex"
        return "none"

    def set_en_fallback_source(self, mode: str) -> None:
        """独立设置日英备援来源（jmdict / jitendex / both / none），不影响中文、日日与音调词频库。"""
        mode_low = (mode or "jmdict").lower()
        with self._lock:
            for d in self.list_dictionaries():
                low = d["name"].lower()
                is_jm = "jmdict" in low
                is_jt = "jitendex" in low
                if not (is_jm or is_jt):
                    continue
                if mode_low == "jmdict":
                    en = is_jm
                    prio = 10 if is_jm else 25
                elif mode_low == "jitendex":
                    en = is_jt
                    prio = 10 if is_jt else 25
                elif mode_low == "both":
                    en = True
                    prio = 10 if is_jm else 25
                else:
                    en = False
                    prio = d["priority"]
                self._conn.execute(
                    "UPDATE dictionaries SET enabled = ?, priority = ? WHERE id = ?",
                    (1 if en else 0, prio, d["id"]),
                )
            self._conn.commit()

    def apply_dictionary_preset(self, preset: str) -> None:
        """将「可被查询」与「优先显示顺序」分离：默认保留日日与单一日英备援供语块查词，不再一刀切断惯用语覆盖。"""
        with self._lock:
            dicts = self.list_dictionaries()
            has_jmdict = any("jmdict" in d["name"].lower() for d in dicts)
            for d in dicts:
                name_low = d["name"].lower()
                kind = d["kind"]
                is_jm = "jmdict" in name_low
                is_jt = "jitendex" in name_low
                is_builtin_spoken = "口语核心词库" in d["name"]
                is_starter = "内建精选" in d["name"]
                is_zh_dict = (kind == "bilingual") and not (is_jm or is_jt)

                if preset == "all":
                    enabled = True
                    prio = d["priority"]
                elif preset == "zh_focus":
                    # 简中优先：保留中文主力 + 日日 + 单一日英备援（优先较干净的 JMdict）+ 音调词频供语块与查词使用
                    enabled = not (is_jt and has_jmdict)
                    if is_builtin_spoken:
                        prio = 1 if kind == "bilingual" else 2
                    elif is_zh_dict and not is_starter:
                        prio = 5
                    elif is_jm:
                        prio = 10
                    elif kind == "monolingual" and not is_starter:
                        prio = 15
                    elif is_jt:
                        prio = 25
                    elif kind == "meta":
                        prio = d["priority"] if d["priority"] >= 40 else 40
                    else:
                        prio = d["priority"]
                elif preset == "mono_focus":
                    # Lv.3 日日优先：保留日日主力 + 简中安全网 + 单一日英备援 + 音调词频
                    enabled = not (is_jt and has_jmdict)
                    if is_builtin_spoken:
                        prio = 1 if kind == "monolingual" else 2
                    elif kind == "monolingual" and not is_starter:
                        prio = 5
                    elif is_zh_dict and not is_starter:
                        prio = 10
                    elif is_jm:
                        prio = 15
                    elif is_jt:
                        prio = 25
                    elif kind == "meta":
                        prio = d["priority"] if d["priority"] >= 40 else 40
                    else:
                        prio = d["priority"]
                else:
                    enabled = True
                    prio = d["priority"]

                self._conn.execute(
                    "UPDATE dictionaries SET enabled = ?, priority = ? WHERE id = ?",
                    (1 if enabled else 0, prio, d["id"]),
                )
            self._conn.commit()

    def find_installed_for_catalog(self, catalog_id: str) -> dict[str, Any] | None:
        """检查目录中的开源词典是否已经安装于本机，若已安装返回其信息。"""
        spec = next((c for c in FREE_DICTIONARY_CATALOG if c["id"] == catalog_id), None)
        if not spec:
            return None
        keywords = [k.lower() for k in spec.get("match_keywords", [catalog_id])]
        for d in self.list_dictionaries():
            low = d["name"].lower()
            if any(kw in low for kw in keywords):
                return d
        return None

    def delete_dictionary(self, dict_id: int) -> None:
        with self._lock:
            row = self._conn.execute(
                "SELECT name, kind FROM dictionaries WHERE id = ?", (dict_id,)
            ).fetchone()
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("DELETE FROM terms WHERE dict_id = ?", (dict_id,))
            self._conn.execute("DELETE FROM term_meta WHERE dict_id = ?", (dict_id,))
            self._conn.execute("DELETE FROM dictionaries WHERE id = ?", (dict_id,))
            if row is not None and (
                str(row["kind"] or "") == "en_bilingual" or "ecdict" in str(row["name"] or "").lower()
            ):
                self._conn.execute("DELETE FROM en_dict")
            self._conn.commit()
        if self._english_bridge is not None:
            self._english_bridge.invalidate_ecdict_cache()

    def ensure_starter_loaded(self) -> None:
        """确保内建口语核心词库（优先序 #1）与攻略精选词库已加载，并清理旧繁体重复内置词库。"""
        legacy_builtin_names = (
            "內建口語核心詞庫（雙語）",
            "內建口語核心詞庫（單語）",
            "內建精選雙語詞庫",
            "內建精選單語詞庫",
            "内建精菜单语词库",
        )
        with self._lock:
            for old_name in legacy_builtin_names:
                row = self._conn.execute(
                    "SELECT id FROM dictionaries WHERE name = ?", (old_name,)
                ).fetchone()
                if row:
                    did = row["id"]
                    self._conn.execute("DELETE FROM terms WHERE dict_id = ?", (did,))
                    self._conn.execute("DELETE FROM term_meta WHERE dict_id = ?", (did,))
                    self._conn.execute("DELETE FROM dictionaries WHERE id = ?", (did,))
            self._conn.commit()

        self._load_builtin_json_dict(
            json_name="core_spoken_dict.json",
            bi_name="内建口语核心词库（双语）",
            mono_name="内建口语核心词库（单语）",
            revision="core-spoken-2",
            bi_priority=1,
            mono_priority=2,
        )
        self._load_builtin_json_dict(
            json_name="starter_dict.json",
            bi_name="内建精选双语词库",
            mono_name="内建精选单语词库",
            revision="starter-1",
            bi_priority=900,
            mono_priority=901,
        )

    def _load_builtin_json_dict(
        self,
        json_name: str,
        bi_name: str,
        mono_name: str,
        revision: str,
        bi_priority: int,
        mono_priority: int,
    ) -> None:
        existing = self._conn.execute(
            "SELECT id, revision FROM dictionaries WHERE name = ?", (bi_name,)
        ).fetchone()
        existing_mono = self._conn.execute(
            "SELECT id FROM dictionaries WHERE name = ?", (mono_name,)
        ).fetchone()
        if existing and existing_mono and existing["revision"] == revision:
            return
        with self._lock:
            for nm in (bi_name, mono_name):
                r = self._conn.execute("SELECT id FROM dictionaries WHERE name = ?", (nm,)).fetchone()
                if r:
                    did = r["id"]
                    self._conn.execute("DELETE FROM terms WHERE dict_id = ?", (did,))
                    self._conn.execute("DELETE FROM term_meta WHERE dict_id = ?", (did,))
                    self._conn.execute("DELETE FROM dictionaries WHERE id = ?", (did,))
            self._conn.commit()

        data_path = Path(__file__).resolve().parent.parent / "data" / json_name
        if not data_path.exists():
            return
        items = json.loads(data_path.read_text(encoding="utf-8"))

        cur = self._conn.cursor()
        cur.execute(
            "INSERT INTO dictionaries (name, kind, revision, entry_count, priority, enabled) VALUES (?, ?, ?, ?, ?, 1)",
            (bi_name, "bilingual", revision, len(items), bi_priority),
        )
        bi_id = cur.lastrowid

        cur.execute(
            "INSERT INTO dictionaries (name, kind, revision, entry_count, priority, enabled) VALUES (?, ?, ?, ?, ?, 1)",
            (mono_name, "monolingual", revision, len(items), mono_priority),
        )
        mono_id = cur.lastrowid

        bi_rows = []
        mono_rows = []
        meta_rows = []
        for item in items:
            term = item["term"]
            reading = item["reading"]
            pos = item.get("pos", "")
            zh = item.get("zh", "")
            ja = item.get("ja", "")
            if zh:
                bi_rows.append((bi_id, term, reading, pos, 50, json.dumps([zh], ensure_ascii=False)))
            if ja:
                mono_rows.append((mono_id, term, reading, pos, 50, json.dumps([ja], ensure_ascii=False)))
            pitch = item.get("pitch")
            if pitch is not None:
                meta_rows.append((bi_id, term, reading, "pitch", json.dumps({"pitches": [str(pitch)]})))
            freq = item.get("freq")
            if freq is not None:
                meta_rows.append((bi_id, term, reading, "freq", json.dumps({"frequency": int(freq)})))

        cur.executemany(
            "INSERT INTO terms (dict_id, term, reading, pos, score, glosses_json) VALUES (?, ?, ?, ?, ?, ?)",
            bi_rows + mono_rows,
        )
        cur.executemany(
            "INSERT INTO term_meta (dict_id, term, reading, mode, data_json) VALUES (?, ?, ?, ?, ?)",
            meta_rows,
        )
        self._conn.commit()

    def import_yomitan_zip(
        self,
        zip_path: Path,
        kind_override: str | None = None,
        progress: ProgressCallback | None = None,
        priority_override: int | None = None,
        source_id: str | None = None,
        license_text: str | None = None,
    ) -> dict[str, Any]:
        """原子化导入 Yomitan .zip 词典：锁外解压与解析 JSON（防锁死查词线程），锁内批量写入并原子切换。"""
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = zf.namelist()
            if "index.json" not in names:
                raise ValueError("此压缩档不含 index.json，非标准 Yomitan 词典格式。")

            index_data = _read_zip_json_safe(zf, "index.json", max_bytes=4 * 1024 * 1024)
            if not isinstance(index_data, dict):
                raise ValueError("index.json 格式错误。")
            title = str(index_data.get("title") or zip_path.stem)
            revision = str(index_data.get("revision") or "")
            final_license = str(
                license_text
                or index_data.get("attribution")
                or index_data.get("license")
                or ""
            )[:400]
            stable_source = (source_id or "").strip()

            term_banks = sorted(n for n in names if re.match(r"^(?:.*/)?term_bank_\d+\.json$", n))
            meta_banks = sorted(n for n in names if re.match(r"^(?:.*/)?term_meta_bank_\d+\.json$", n))
            if not term_banks and not meta_banks:
                raise ValueError("此词典压缩档不含 term_bank 或 term_meta_bank 资料。")

            total_files = max(1, len(term_banks) + len(meta_banks))
            processed = 0
            sample_gloss = ""
            parsed_terms: list[tuple[str, str, str, int, str]] = []
            parsed_meta: list[tuple[str, str, str, str]] = []

            # 锁外完成全部 ZIP 解压与 JSON 解析，避免导入大词典时卡住悬停查词
            for bank_idx, bank_name in enumerate(term_banks):
                entries = _read_zip_json_safe(zf, bank_name)
                if not isinstance(entries, list):
                    raise ValueError(f"{bank_name} 格式错误（非阵列）。")
                if bank_idx == 0:
                    for row in entries[:10]:
                        if isinstance(row, list) and len(row) >= 6:
                            txt = _extract_yomitan_text(row[5]).strip()
                            if txt:
                                sample_gloss += txt + " "
                for row in entries:
                    if not isinstance(row, list) or len(row) < 6:
                        continue
                    term = str(row[0] or "").strip()
                    reading = str(row[1] or "").strip() or term
                    tags = str(row[2] or "")
                    rules = str(row[3] or "")
                    pos = ",".join(p for p in (rules, tags) if p)
                    score = int(row[4] or 0) if isinstance(row[4], (int, float)) else 0
                    raw_glosses = row[5]
                    gloss_list: list[str] = []
                    if isinstance(raw_glosses, list):
                        for g in raw_glosses:
                            txt = re.sub(r"\n{2,}", "\n", _extract_yomitan_text(g)).strip()
                            if txt:
                                gloss_list.append(txt)
                    else:
                        txt = _extract_yomitan_text(raw_glosses).strip()
                        if txt:
                            gloss_list.append(txt)

                    if not term or not gloss_list:
                        continue
                    if reading == term and gloss_list:
                        rm = re.search(r"【([ぁ-んァ-ンー]+)】", gloss_list[0].splitlines()[0])
                        if rm:
                            reading = rm.group(1)
                    parsed_terms.append(
                        (term, reading, pos, score, json.dumps(gloss_list, ensure_ascii=False))
                    )

                processed += 1
                if progress:
                    progress(f"解析词条 {title} ({processed}/{total_files})", int(processed * 75 / total_files))

            for bank_name in meta_banks:
                entries = _read_zip_json_safe(zf, bank_name)
                if not isinstance(entries, list):
                    raise ValueError(f"{bank_name} 格式错误（非阵列）。")
                for row in entries:
                    if not isinstance(row, list) or len(row) < 3:
                        continue
                    term = str(row[0] or "").strip()
                    mode = str(row[1] or "").strip()
                    data = row[2]
                    reading = ""
                    if isinstance(data, dict):
                        reading = str(data.get("reading") or "")
                    if mode == "pitch" and isinstance(data, dict):
                        positions = [
                            str(p.get("position"))
                            for p in data.get("pitches", [])
                            if isinstance(p, dict) and p.get("position") is not None
                        ]
                        if positions:
                            parsed_meta.append(
                                (term, reading, "pitch", json.dumps({"pitches": positions}))
                            )
                    elif mode == "freq":
                        freq_val = None
                        if isinstance(data, int):
                            freq_val = data
                        elif isinstance(data, dict):
                            fv = data.get("frequency", data.get("value"))
                            if isinstance(fv, dict):
                                fv = fv.get("value")
                            if isinstance(fv, int):
                                freq_val = fv
                        if freq_val is not None:
                            parsed_meta.append(
                                (term, reading, "freq", json.dumps({"frequency": freq_val}))
                            )

                processed += 1
                if progress:
                    progress(f"解析音调/词频 {title} ({processed}/{total_files})", int(processed * 75 / total_files))

        if kind_override:
            kind = kind_override
        elif not term_banks and meta_banks:
            kind = "meta"
        else:
            kind = _guess_dict_kind(title, sample_gloss)

        final_count = len(parsed_terms) if parsed_terms else len(parsed_meta)
        if final_count == 0:
            raise ValueError("此词典压缩档解析后没有任何可用词条，已取消切换并保留原版本。")

        with self._lock:
            has_source_col = getattr(self, "_has_source_col", True)
            has_lic_col = getattr(self, "_has_lic_col", True)

            existing = None
            if stable_source and has_source_col:
                existing = self._conn.execute(
                    "SELECT id, enabled, priority FROM dictionaries WHERE source_id = ?",
                    (stable_source,),
                ).fetchone()
            if existing is None:
                existing = self._conn.execute(
                    "SELECT id, enabled, priority FROM dictionaries WHERE name = ?",
                    (title,),
                ).fetchone()

            if existing is not None:
                old_id = int(existing["id"])
                keep_enabled = int(existing["enabled"])
                priority = int(existing["priority"])
            else:
                old_id = None
                keep_enabled = 1
                if priority_override is not None:
                    priority = priority_override
                elif kind == "bilingual":
                    priority = 5 if any(k in title.lower() for k in ("zh", "中", "汉", "汉")) else 20
                elif kind == "monolingual":
                    priority = 15
                else:
                    priority = 40

            cur = self._conn.cursor()
            staging_name = f"{title}::__staging_{uuid.uuid4().hex[:8]}"
            cur.execute("SAVEPOINT galanki_dict_import")
            try:
                if has_source_col and has_lic_col:
                    cur.execute(
                        "INSERT INTO dictionaries (name, kind, revision, entry_count, priority, enabled, source_id, license) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (staging_name, kind, revision, 0, priority, keep_enabled, stable_source, final_license),
                    )
                else:
                    cur.execute(
                        "INSERT INTO dictionaries (name, kind, revision, entry_count, priority, enabled) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (staging_name, kind, revision, 0, priority, keep_enabled),
                    )
                dict_id = cur.lastrowid

                for idx in range(0, len(parsed_terms), 5000):
                    chunk = [(dict_id, *row) for row in parsed_terms[idx : idx + 5000]]
                    cur.executemany(
                        "INSERT INTO terms (dict_id, term, reading, pos, score, glosses_json) VALUES (?, ?, ?, ?, ?, ?)",
                        chunk,
                    )

                for idx in range(0, len(parsed_meta), 5000):
                    chunk = [(dict_id, *row) for row in parsed_meta[idx : idx + 5000]]
                    cur.executemany(
                        "INSERT INTO term_meta (dict_id, term, reading, mode, data_json) VALUES (?, ?, ?, ?, ?)",
                        chunk,
                    )

                if progress:
                    progress(f"写入资料库 {title}...", 92)

                # 新版本导入验证成功后，才移除旧版本并原子切换为正式名称
                if old_id is not None:
                    cur.execute("DELETE FROM terms WHERE dict_id = ?", (old_id,))
                    cur.execute("DELETE FROM term_meta WHERE dict_id = ?", (old_id,))
                    cur.execute("DELETE FROM dictionaries WHERE id = ?", (old_id,))
                dup = cur.execute(
                    "SELECT id FROM dictionaries WHERE name = ? AND id != ?",
                    (title, dict_id),
                ).fetchone()
                if dup is not None:
                    cur.execute("DELETE FROM terms WHERE dict_id = ?", (dup["id"],))
                    cur.execute("DELETE FROM term_meta WHERE dict_id = ?", (dup["id"],))
                    cur.execute("DELETE FROM dictionaries WHERE id = ?", (dup["id"],))

                cur.execute(
                    "UPDATE dictionaries SET name = ?, entry_count = ? WHERE id = ?",
                    (title, final_count, dict_id),
                )
                cur.execute("RELEASE SAVEPOINT galanki_dict_import")
                self._conn.commit()
            except Exception:
                try:
                    cur.execute("ROLLBACK TO SAVEPOINT galanki_dict_import")
                    cur.execute("RELEASE SAVEPOINT galanki_dict_import")
                    self._conn.commit()
                except sqlite3.Error:
                    try:
                        self._conn.rollback()
                    except sqlite3.Error:
                        pass
                raise

            if progress:
                progress(f"完成导入 {title}", 100)

            return {
                "id": dict_id,
                "name": title,
                "kind": kind,
                "revision": revision,
                "source_id": stable_source,
                "entry_count": final_count,
            }

    def download_and_import_free_dictionary(
        self,
        catalog_id: str,
        progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """从验证过的官方直连位址一键下载并导入开源 Yomitan 词典。"""
        spec = next((c for c in FREE_DICTIONARY_CATALOG if c["id"] == catalog_id), None)
        if not spec:
            raise ValueError(f"未知的词典编号：{catalog_id}")

        dl_url = str(spec.get("direct_url") or "")
        if not dl_url:
            raise RuntimeError(f"词典 {catalog_id} 缺少下载位址。")
        asset_name = dl_url.rstrip("/").split("/")[-1]
        if progress:
            progress(f"开始下载 {asset_name}...", 5)

        with httpx.Client(timeout=120.0, follow_redirects=True) as client:
            with tempfile.TemporaryDirectory(prefix="galanki_dict_") as tmpdir:
                zip_path = Path(tmpdir) / asset_name
                downloaded = 0
                with client.stream("GET", dl_url, headers={"User-Agent": "GalAnki/0.1"}) as stream:
                    stream.raise_for_status()
                    total_size = int(stream.headers.get("Content-Length") or 0)
                    with zip_path.open("wb") as fh:
                        for chunk in stream.iter_bytes(chunk_size=131072):
                            fh.write(chunk)
                            downloaded += len(chunk)
                            if progress:
                                mb = downloaded / (1024 * 1024)
                                if total_size > 0:
                                    pct = 5 + int(downloaded * 50 / total_size)
                                    total_mb = total_size / (1024 * 1024)
                                    progress(f"下载 {asset_name} ({mb:.1f}/{total_mb:.1f} MB)...", min(55, pct))
                                else:
                                    progress(f"下载 {asset_name} ({mb:.1f} MB)...", 30)

                def import_cb(msg: str, pct: int) -> None:
                    if progress:
                        progress(msg, 55 + int(pct * 45 / 100))

                if spec.get("format") == "ecdict_csv":
                    return self.import_ecdict_csv(
                        zip_path,
                        progress=import_cb,
                        source_id=spec["id"],
                        license_text=spec.get("license") or "MIT",
                    )

                return self.import_yomitan_zip(
                    zip_path,
                    kind_override=spec["kind"],
                    progress=import_cb,
                    priority_override=spec.get("priority"),
                    source_id=spec["id"],
                    license_text=spec.get("license"),
                )

    def import_ecdict_csv(
        self,
        csv_path: Path,
        *,
        progress: ProgressCallback | None = None,
        source_id: str = "ecdict-en-zh",
        license_text: str = "MIT",
    ) -> dict[str, Any]:
        """流式导入 MIT 开源 ECDICT CSV 至本地 SQLite `en_dict` 表（77 万+词条，含 IPA 与词形表）。"""
        if not csv_path.exists():
            raise FileNotFoundError(f"找不到 ECDICT 文件：{csv_path}")

        if progress:
            progress("正在解析并导入 ECDICT 英汉权威词典...", 5)

        def _safe_int(val: Any) -> int:
            s = str(val or "").strip()
            if not s:
                return 0
            try:
                return int(float(s))
            except ValueError:
                return 0

        title = "ECDICT 英汉权威词典"
        batch: list[tuple[str, str, str, str, str, int, int, str, int, int, str]] = []
        total_inserted = 0
        seen_best: dict[str, tuple[int, tuple[str, str, str, str, str, int, int, str, int, int, str]]] = {}

        # 若 CSV 较小直接全内存去重；若超大（>20MB）流式批量 upsert 保持低内存占用
        with csv_path.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
            reader = csv.DictReader(fh)
            with self._lock:
                cur = self._conn.cursor()
                cur.execute("SAVEPOINT galanki_ecdict_import")
                try:
                    cur.execute("DELETE FROM en_dict")
                    sql = (
                        "INSERT INTO en_dict("
                        "word_lower, word, phonetic, translation, pos, collins, oxford, tag, bnc, frq, exchange"
                        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(word_lower) DO UPDATE SET "
                        "word=CASE WHEN length(excluded.translation)>length(en_dict.translation) OR excluded.collins>en_dict.collins THEN excluded.word ELSE en_dict.word END, "
                        "phonetic=CASE WHEN excluded.phonetic!='' AND (en_dict.phonetic='' OR excluded.collins>en_dict.collins) THEN excluded.phonetic ELSE en_dict.phonetic END, "
                        "translation=CASE WHEN length(excluded.translation)>length(en_dict.translation) THEN excluded.translation ELSE en_dict.translation END, "
                        "pos=CASE WHEN excluded.pos!='' AND en_dict.pos='' THEN excluded.pos ELSE en_dict.pos END, "
                        "collins=MAX(en_dict.collins, excluded.collins), "
                        "oxford=MAX(en_dict.oxford, excluded.oxford), "
                        "tag=CASE WHEN length(excluded.tag)>length(en_dict.tag) THEN excluded.tag ELSE en_dict.tag END, "
                        "bnc=CASE WHEN excluded.bnc>0 AND (en_dict.bnc=0 OR excluded.bnc<en_dict.bnc) THEN excluded.bnc ELSE en_dict.bnc END, "
                        "frq=CASE WHEN excluded.frq>0 AND (en_dict.frq=0 OR excluded.frq<en_dict.frq) THEN excluded.frq ELSE en_dict.frq END, "
                        "exchange=CASE WHEN length(excluded.exchange)>length(en_dict.exchange) THEN excluded.exchange ELSE en_dict.exchange END"
                    )
                    for row in reader:
                        word = (row.get("word") or "").strip()
                        if not word or len(word) > 60:
                            continue
                        w_low = word.lower()
                        phonetic = (row.get("phonetic") or "").strip()
                        translation = (row.get("translation") or "").strip()
                        exchange = (row.get("exchange") or "").strip()
                        if not translation and not phonetic and not exchange:
                            continue
                        pos = (row.get("pos") or "").strip()
                        collins = _safe_int(row.get("collins"))
                        oxford = _safe_int(row.get("oxford"))
                        tag = (row.get("tag") or "").strip()
                        bnc = _safe_int(row.get("bnc"))
                        frq = _safe_int(row.get("frq"))
                        batch.append((w_low, word, phonetic, translation, pos, collins, oxford, tag, bnc, frq, exchange))
                        if len(batch) >= 20000:
                            cur.executemany(sql, batch)
                            total_inserted += len(batch)
                            batch.clear()
                            if progress:
                                pct = min(92, 10 + int(total_inserted / 800000 * 80))
                                progress(f"正在导入 ECDICT（已处理 {total_inserted:,} 条）...", pct)
                    if batch:
                        cur.executemany(sql, batch)
                        total_inserted += len(batch)
                        batch.clear()

                    final_count = int(cur.execute("SELECT COUNT(*) FROM en_dict").fetchone()[0])
                    existing = cur.execute(
                        "SELECT id FROM dictionaries WHERE name = ? OR (kind = 'en_bilingual' AND lower(name) LIKE '%ecdict%')",
                        (title,),
                    ).fetchone()
                    if existing is not None:
                        dict_id = int(existing["id"])
                        cur.execute(
                            "UPDATE dictionaries SET name = ?, kind = 'en_bilingual', revision = 'ecdict-1', entry_count = ?, priority = 6, enabled = 1 WHERE id = ?",
                            (title, final_count, dict_id),
                        )
                    else:
                        cur.execute(
                            "INSERT INTO dictionaries (name, kind, revision, entry_count, priority, enabled) VALUES (?, 'en_bilingual', 'ecdict-1', ?, 6, 1)",
                            (title, final_count),
                        )
                        dict_id = int(cur.lastrowid)
                    if self._has_source_col:
                        cur.execute("UPDATE dictionaries SET source_id = ? WHERE id = ?", (source_id, dict_id))
                    if self._has_lic_col:
                        cur.execute("UPDATE dictionaries SET license = ? WHERE id = ?", (license_text, dict_id))
                    cur.execute("RELEASE SAVEPOINT galanki_ecdict_import")
                    self._conn.commit()
                except Exception:
                    try:
                        cur.execute("ROLLBACK TO SAVEPOINT galanki_ecdict_import")
                        cur.execute("RELEASE SAVEPOINT galanki_ecdict_import")
                        self._conn.commit()
                    except sqlite3.Error:
                        pass
                    raise

        if self._english_bridge is not None:
            self._english_bridge.invalidate_ecdict_cache()
        if progress:
            progress(f"✓ ECDICT 导入完成（共 {final_count:,} 条英汉词条）", 100)
        return {
            "id": dict_id,
            "name": title,
            "kind": "en_bilingual",
            "revision": "ecdict-1",
            "source_id": source_id,
            "entry_count": final_count,
        }

    def download_recommended_bundle(
        self,
        progress: ProgressCallback | None = None,
    ) -> list[dict[str, Any]]:
        """一键下载并安装「最佳黄金搭配」全套 5 部词典（日中 + 日日 + Jitendex + Kanjium音调 + JPDB词频）。"""
        bundle = [c for c in FREE_DICTIONARY_CATALOG if c.get("recommended_bundle")]
        results: list[dict[str, Any]] = []
        total = max(1, len(bundle))
        for idx, spec in enumerate(bundle):
            base_pct = int(idx * 100 / total)
            span = int(100 / total)

            def _sub_cb(msg: str, pct: int, b: int = base_pct, s: int = span, i: int = idx) -> None:
                if progress:
                    overall = min(99, b + int(pct * s / 100))
                    progress(f"[{i + 1}/{total}] {msg}", overall)

            res = self.download_and_import_free_dictionary(spec["id"], progress=_sub_cb)
            results.append(res)

        if progress:
            progress(f"✓ 最佳黄金搭配 {len(results)} 套词典全部安装完成！", 100)
        return results

    def _query_exact(self, word: str) -> list[DictEntry]:
        _base_sql = """
                SELECT t.term, t.reading, t.pos, t.score, t.glosses_json,
                       d.name AS dict_name, d.kind AS dict_kind, d.priority
                FROM terms t
                JOIN dictionaries d ON d.id = t.dict_id
                WHERE d.enabled = 1 AND {kind_cond} AND (t.term = ? OR t.reading = ?)
                ORDER BY
                    (CASE WHEN t.term = ? THEN 0 ELSE 1 END),
                    (CASE
                        WHEN t.pos IN ('char', 'non-lemma')
                             OR LOWER(t.pos) LIKE '%dialect%'
                             OR t.reading = ''
                        THEN 1 ELSE 0
                    END),
                    d.priority ASC,
                    t.score DESC
                LIMIT {limit}
        """
        with self._lock:
            bi_rows = self._conn.execute(
                _base_sql.format(kind_cond="d.kind != 'monolingual'", limit=32),
                (word, word, word),
            ).fetchall()
            mono_rows = self._conn.execute(
                _base_sql.format(kind_cond="d.kind = 'monolingual'", limit=18),
                (word, word, word),
            ).fetchall()
        # 依原本词典优先序合并双语与单语结果，确保单语条目永不被大量双语条目挤出 LIMIT
        rows = sorted(
            list(bi_rows) + list(mono_rows),
            key=lambda r: (0 if r["term"] == word else 1, r["priority"], -r["score"]),
        )

        entries: list[DictEntry] = []
        for r in rows:
            raw_json = r["glosses_json"]
            if not raw_json:
                continue
            raw_glosses = json.loads(raw_json)
            cleaned_glosses = [c for g in raw_glosses if (c := _clean_gloss_noise(str(g)))]
            if not cleaned_glosses:
                continue
            entries.append(
                DictEntry(
                    term=r["term"],
                    reading=r["reading"],
                    pos=r["pos"],
                    glosses=cleaned_glosses,
                    dict_name=r["dict_name"],
                    dict_kind=r["dict_kind"],
                    score=r["score"],
                )
            )

        # 将「汉字词条却没有平假名读音 (reading 含汉字)」或纯存根条目往后排，确保 事 -> こと 而非 事
        def _rank_entry(e: DictEntry) -> tuple[int, int]:
            bad_reading = 1 if (not e.reading or (_HAS_KANJI_RE.search(e.term) and _HAS_KANJI_RE.search(e.reading))) else 0
            bad_pos = 1 if (e.pos.lower() in ("char", "non-lemma") or "dialect" in e.pos.lower()) else 0
            return (bad_pos, bad_reading)

        entries.sort(key=_rank_entry)
        return entries

    def get_top_freq_terms(self, max_freq: int = 35000, limit: int = 35000) -> list[tuple[str, int]]:
        """线程安全地返回高频词清单 (term, freq)；若无词频表则回退至双语词典词头。"""
        try:
            with self._lock:
                rows = self._conn.execute(
                    """
                    SELECT m.term, MIN(CAST(json_extract(m.data_json, '$.frequency') AS INT)) AS freq
                    FROM term_meta m
                    JOIN dictionaries d ON d.id = m.dict_id
                    WHERE d.enabled = 1 AND m.mode = 'freq'
                    GROUP BY m.term
                    HAVING freq IS NOT NULL AND freq <= ?
                    ORDER BY freq ASC
                    LIMIT ?
                    """,
                    (max_freq, limit),
                ).fetchall()
            if rows:
                return [(str(r["term"] or "").strip(), int(r["freq"])) for r in rows if r["term"]]
            with self._lock:
                t_rows = self._conn.execute(
                    """
                    SELECT DISTINCT t.term FROM terms t
                    JOIN dictionaries d ON d.id = t.dict_id
                    WHERE d.enabled = 1 AND d.kind = 'bilingual'
                    LIMIT 12000
                    """
                ).fetchall()
            return [(str(r["term"] or "").strip(), idx) for idx, r in enumerate(t_rows, start=1) if r["term"]]
        except Exception:
            return []

    def query_homophones(self, reading: str, exclude_term: str = "", limit: int = 28) -> list[str]:
        """线程安全地查询同读音、不同写法的候选词头（供联想记忆树使用）。"""
        if not reading:
            return []
        try:
            with self._lock:
                rows = self._conn.execute(
                    """
                    SELECT DISTINCT t.term FROM terms t
                    JOIN dictionaries d ON d.id = t.dict_id
                    WHERE d.enabled = 1 AND d.kind = 'bilingual'
                      AND t.reading = ? AND t.term != ?
                    LIMIT ?
                    """,
                    (reading, exclude_term, limit),
                ).fetchall()
            return [str(r["term"]) for r in rows if r["term"]]
        except Exception:
            return []

    def _query_meta(self, term: str, reading: str) -> tuple[list[str], int | None]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT m.mode, m.reading, m.data_json
                FROM term_meta m
                JOIN dictionaries d ON d.id = m.dict_id
                WHERE d.enabled = 1 AND m.term = ?
                """,
                (term,),
            ).fetchall()

        exact_pitches: list[str] = []
        fallback_pitches: list[str] = []
        exact_freq: int | None = None
        fallback_freq: int | None = None
        has_other_reading_freq = False
        has_other_reading_pitch = False

        for r in rows:
            m_rd = str(r["reading"] or "")
            raw_data = r["data_json"]
            if not raw_data:
                continue
            data = json.loads(raw_data)
            if r["mode"] == "pitch":
                if reading and m_rd:
                    if m_rd != reading:
                        has_other_reading_pitch = True
                        continue
                    for p in data.get("pitches", []):
                        if p not in exact_pitches:
                            exact_pitches.append(p)
                else:
                    for p in data.get("pitches", []):
                        if p not in fallback_pitches:
                            fallback_pitches.append(p)
            elif r["mode"] == "freq":
                val = data.get("frequency")
                if not isinstance(val, int):
                    continue
                if reading and m_rd:
                    if m_rd != reading:
                        has_other_reading_freq = True
                        continue
                    if exact_freq is None or val < exact_freq:
                        exact_freq = val
                else:
                    if fallback_freq is None or val < fallback_freq:
                        fallback_freq = val

        pitches = exact_pitches if exact_pitches else ([] if has_other_reading_pitch else fallback_pitches)
        best_freq = exact_freq if exact_freq is not None else (None if has_other_reading_freq else fallback_freq)
        return pitches, best_freq

    def batch_has_terms(self, candidates: list[str] | set[str]) -> set[str]:
        """单次 SQLite 查询确认一批候选语块是否存在于启用词典中（供语块匹配高速预筛）。"""
        unique = [c for c in set(candidates) if c]
        if not unique:
            return set()
        found: set[str] = set()
        chunk_size = 200
        for i in range(0, len(unique), chunk_size):
            chunk = unique[i : i + chunk_size]
            ph = ",".join("?" for _ in chunk)
            with self._lock:
                rows = self._conn.execute(
                    f"""
                    SELECT DISTINCT t.term AS hit
                    FROM terms t
                    JOIN dictionaries d ON d.id = t.dict_id
                    WHERE d.enabled = 1 AND t.term IN ({ph})
                    UNION
                    SELECT DISTINCT t.reading AS hit
                    FROM terms t
                    JOIN dictionaries d ON d.id = t.dict_id
                    WHERE d.enabled = 1 AND t.reading IN ({ph})
                    """,
                    chunk + chunk,
                ).fetchall()
            for r in rows:
                if r["hit"]:
                    found.add(str(r["hit"]))
        return found

    def batch_lookup_frequencies(self, terms: list[str] | set[str]) -> dict[str, int]:
        """批次查询多个词条的最高优先（数值最小）词频排名，供 1T 黄金句矿场高速排序。"""
        unique = [t for t in set(terms) if t]
        if not unique:
            return {}
        out: dict[str, int] = {}
        chunk_size = 400
        for i in range(0, len(unique), chunk_size):
            chunk = unique[i : i + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            with self._lock:
                rows = self._conn.execute(
                    f"""
                    SELECT m.term, m.data_json
                    FROM term_meta m
                    JOIN dictionaries d ON d.id = m.dict_id
                    WHERE d.enabled = 1 AND m.mode = 'freq' AND m.term IN ({placeholders})
                    """,
                    chunk,
                ).fetchall()
            for r in rows:
                try:
                    val = json.loads(r["data_json"]).get("frequency")
                except (ValueError, TypeError):
                    continue
                if isinstance(val, int):
                    term = str(r["term"])
                    if term not in out or val < out[term]:
                        out[term] = val
        return out

    def _pos_hint_matches(self, entry_pos: str, pos_hint: str) -> bool:
        if not pos_hint or not entry_pos:
            return False
        ep = entry_pos.lower()
        if pos_hint in ("代名詞", "代名词"):
            return any(k in ep for k in ("pron", "pn", "代"))
        if pos_hint == "接尾":
            return any(k in ep for k in ("suf", "接尾"))
        if pos_hint in ("動詞", "动词"):
            return any(k in ep for k in ("v1", "v5", "vs", "vk", "verb", "動詞", "动词", "一段", "五段", "サ変", "カ変")) or ep == "v"
        if pos_hint in ("形容詞", "形容词"):
            return any(k in ep for k in ("adj-i", "形容詞", "形容词", "i-adj"))
        if pos_hint in ("名詞", "名词"):
            return any(k in ep for k in ("n", "名", "pron", "pn"))
        if pos_hint in ("副詞", "副词"):
            return any(k in ep for k in ("adv", "副"))
        if pos_hint in ("感動詞", "感动词"):
            return any(k in ep for k in ("intj", "感", "exp"))
        if pos_hint in ("連体詞", "连体词"):
            return any(k in ep for k in ("adj-pn", "adj_noun", "連体", "连体"))
        return False

    def _entry_pos_family(self, entry_pos: str) -> str:
        ep = (entry_pos or "").lower()
        if re.search(r"(?:^|[\s,])(?:pron|pn)(?:$|[\s,])", ep) or "代" in ep:
            return "pron"
        if re.search(r"(?:^|[\s,])(?:suf|n-suf)(?:$|[\s,])", ep) or "接尾" in ep:
            return "suf"
        if re.search(r"(?:^|[\s,])(?:adv)(?:$|[\s,])", ep) or "副" in ep:
            return "adv"
        if any(k in ep for k in ("v1", "v5", "vs", "vk", "verb", "动")):
            return "verb"
        if any(k in ep for k in ("adj", "形")):
            return "adj"
        if re.search(r"(?:^|[\s,])n(?:$|[\s,])", ep) or "名" in ep:
            return "noun"
        return ""

    def _order_group_entries(self, grp_entries: list[DictEntry], pos_hint: str = "") -> list[DictEntry]:
        """在同一 (原形, 读音) 内保留现代常用词性与非古语义项在前，参考 JMdict 义项主序调校 Wiktionary 同分条目。"""
        if len(grp_entries) <= 1:
            return grp_entries

        # 检测同组 JMdict 最高分首义的词性家族（例如 君(きみ) 首义是 1 pn fam 代名词，而非 2 n 君王）
        jmdict_top = sorted(
            (e for e in grp_entries if "jmdict" in e.dict_name.lower() and "forms" not in e.pos.lower()),
            key=lambda e: e.score,
            reverse=True,
        )
        consensus_family = self._entry_pos_family(jmdict_top[0].pos) if jmdict_top else ""

        def _sort_key(idx_e: tuple[int, DictEntry]) -> tuple[int, int, int, int, int, int]:
            idx, e = idx_e
            is_spoken = 0 if "口语核心词库" in e.dict_name else 1
            is_stub = 1 if _is_inflection_stub_entries([e]) else 0
            reg = _extract_register_tag(e.pos)
            is_archaic = 1 if any(t in reg for t in ("arch", "obs", "hist")) else 0
            pos_match = 0 if (pos_hint and self._pos_hint_matches(e.pos, pos_hint)) else 1
            # 仅当未明确指定特定子词性、或 JMdict 主语性与之相容时，以 JMdict 首义词性为现代语序先验
            fam = self._entry_pos_family(e.pos)
            fam_match = 0 if (consensus_family and fam == consensus_family) else 1
            return (is_spoken, is_stub, is_archaic, pos_match, fam_match, idx)

        return [e for _, e in sorted(enumerate(grp_entries), key=_sort_key)]

    def _extract_alt_redirect_targets(self, entries: list[DictEntry]) -> list[str]:
        """从 Wiktionary 转址占位条目（如 いきalternative kanji / ではないinformal alternative / さすがalt-of）抽出目标词头。"""
        targets: list[str] = []
        for e in entries:
            low_name = (e.dict_name or "").lower()
            is_wty_or_nonlemma = ("non-lemma" in e.pos.lower()) or ("wty" in low_name) or ("wiktionary" in low_name)
            if not is_wty_or_nonlemma:
                continue
            for g in e.glosses[:2]:
                for ln in g.splitlines():
                    m = re.match(
                        r"^([\u3040-\u9fff々ー]{1,10})\s*(?:(?:rare|informal|archaic|dated|obsolete|common)\s+)?(?:alt-of|alternative)\b",
                        ln.strip(),
                        re.IGNORECASE,
                    )
                    if m and m.group(1) not in targets:
                        targets.append(m.group(1))
        return targets

    def _freq_bonus(self, freq: int | None) -> int:
        if freq is None:
            return 0
        if freq <= 250:
            return 5200
        if freq <= 1000:
            return 3800
        if freq <= 3000:
            return 2500
        if freq <= 8000:
            return 1400
        if freq <= 20000:
            return 600
        return 100

    def lookup_exact_or_deinflect(
        self,
        surface: str,
        pos_hint: str = "",
        reading_hint: str = "",
        lemma_hint: str = "",
    ) -> LookupMatch | None:
        """多候选词频＋词性＋读音联合消歧查询（含假名/通常假名表记融合、纯片假名保护与现代词性排序）。"""
        if not surface:
            return None

        candidates = list(deinflect(surface))
        if lemma_hint and not any(c.term == lemma_hint for c in candidates):
            from galgame_anki.core.deinflector import DeinflectCandidate

            candidates.insert(0, DeinflectCandidate(term=lemma_hint, rules=RULE_NONE, reasons=()))

        is_pure_kata = is_katakana_loanword(surface)
        is_pure_hira = bool(_HIRAGANA_ONLY_RE.match(surface))
        scored_matches: list[tuple[int, LookupMatch]] = []
        seen_keys: set[tuple[str, str]] = set()

        for cand in candidates:
            raw_entries = self._query_exact(cand.term)
            if not raw_entries:
                continue

            matched_entries = [
                e for e in raw_entries
                if cand.rules == RULE_NONE or pos_matches_rule(e.pos, cand.rules)
            ]
            if not matched_entries:
                continue

            if reading_hint or pos_hint:
                matched_entries.sort(
                    key=lambda e: (
                        0 if "口语核心词库" in e.dict_name else 1,
                        0 if (reading_hint and e.reading == reading_hint) else 1,
                        0 if (pos_hint and self._pos_hint_matches(e.pos, pos_hint)) else 1,
                    )
                )

            # 先为同词头但缺假名读音的条目（如 wty-ja-ja 気を遣う reading=気を遣う）补对齐标准假名读音
            canon_kana_rd: dict[str, str] = {}
            for e in matched_entries:
                if e.reading and not _HAS_KANJI_RE.search(e.reading) and e.term not in canon_kana_rd:
                    canon_kana_rd[e.term] = e.reading

            grouped: dict[tuple[str, str], list[DictEntry]] = {}
            for e in matched_entries:
                rd = e.reading
                if _HAS_KANJI_RE.search(e.term) and (not rd or _HAS_KANJI_RE.search(rd)):
                    rd = reading_hint or canon_kana_rd.get(e.term) or rd
                key = (e.term, rd)
                grouped.setdefault(key, []).append(e)

            for (lemma, reading), grp_entries in list(grouped.items())[:6]:
                if (lemma, reading) in seen_keys:
                    continue
                seen_keys.add((lemma, reading))

                ordered_entries = self._order_group_entries(grp_entries, pos_hint=pos_hint)
                pitches, freq = self._query_meta(lemma, reading)
                if freq is None and reading and reading != lemma:
                    p2, f2 = self._query_meta(reading, reading)
                    if not pitches:
                        pitches = p2
                    freq = f2

                bi = [e for e in ordered_entries if e.dict_kind == "bilingual"]
                mono = [e for e in ordered_entries if e.dict_kind == "monolingual"]

                for e in ordered_entries:
                    e.pitches = pitches
                    e.frequency = freq

                match_obj = LookupMatch(
                    surface=surface,
                    lemma=lemma,
                    reading=reading,
                    reasons=cand.reasons,
                    bilingual_entries=bi,
                    monolingual_entries=mono,
                    pitches=pitches,
                    frequency=freq,
                )

                score = self._freq_bonus(freq)
                is_stub = cand.rules == RULE_NONE and _is_inflection_stub_entries(ordered_entries)
                if is_stub:
                    score -= 5500
                elif cand.rules == RULE_NONE and lemma == surface:
                    score += 1200

                # 纯片假名词（如 ガチ / ワンチャン）优先原词本身，避免被罕见片假名音读汉字（如 月=ガチ）抢占
                if is_pure_kata and cand.rules == RULE_NONE:
                    if lemma == surface and not is_stub:
                        score += 3600
                    elif _HAS_KANJI_RE.search(lemma):
                        score -= 4800

                if lemma_hint and (lemma == lemma_hint or reading == lemma_hint):
                    score += 8000
                if reading_hint and reading == reading_hint:
                    score += 3200
                if pos_hint and any(self._pos_hint_matches(e.pos, pos_hint) for e in ordered_entries):
                    score += 2400
                if any("口语核心词库" in e.dict_name for e in ordered_entries):
                    score += 1800
                has_real_bi = bool(bi) and not _is_inflection_stub_entries(bi)
                if has_real_bi:
                    score += 700
                    if any(classify_entry_language(e) == "zh" and not _is_inflection_stub_entries([e]) for e in bi):
                        score += 500
                score -= len(cand.reasons) * 180

                scored_matches.append((score, match_obj))

        if not scored_matches:
            return None

        scored_matches.sort(key=lambda pair: pair[0], reverse=True)
        best = scored_matches[0][1]

        # 假名／通常假名表记补强（如 さすが -> 融合 流石(さすが)，さすがに -> 融合 流石に(さすがに) 与 alt-of 目标）
        if is_pure_hira:
            best_by_lang = best.senses_by_language(max_per_lang=2, convert_tw=False)
            if not best_by_lang["zh"] or not best_by_lang["en"]:
                existing_bi_keys = {(e.dict_name, e.term, e.reading, e.pos) for e in best.bilingual_entries}
                existing_mn_keys = {(e.dict_name, e.term, e.reading, e.pos) for e in best.monolingual_entries}
                for _, cand_m in scored_matches[1:]:
                    if cand_m.reading != best.reading:
                        continue
                    for e in cand_m.bilingual_entries:
                        if _is_inflection_stub_entries([e]):
                            continue
                        ek = (e.dict_name, e.term, e.reading, e.pos)
                        if ek not in existing_bi_keys:
                            best.bilingual_entries.append(e)
                            existing_bi_keys.add(ek)
                    if not best.monolingual_entries:
                        for e in cand_m.monolingual_entries:
                            if _is_inflection_stub_entries([e]):
                                continue
                            ek = (e.dict_name, e.term, e.reading, e.pos)
                            if ek not in existing_mn_keys:
                                best.monolingual_entries.append(e)
                                existing_mn_keys.add(ek)
                best.bilingual_entries = self._order_group_entries(best.bilingual_entries, pos_hint=pos_hint)

        # 对所有缺失本地中文义项的词条：追踪 wty-ja-zh 显式转址占位条（如 息→いき / さすがに→流石）
        if not best.senses_by_language(max_per_lang=1, convert_tw=False)["zh"]:
            probe_entries = list(best.bilingual_entries)
            for raw_e in self._query_exact(best.lemma):
                if raw_e.dict_kind == "bilingual" and "wty" in (raw_e.dict_name or "").lower():
                    probe_entries.append(raw_e)
            targets = self._extract_alt_redirect_targets(probe_entries)
            existing_bi_ids = {(e.dict_name, e.term, e.reading, e.pos) for e in best.bilingual_entries}
            added_redir = False
            for tgt in targets[:3]:
                for re_entry in self._query_exact(tgt):
                    if re_entry.dict_kind != "bilingual" or classify_entry_language(re_entry) != "zh":
                        continue
                    if _is_inflection_stub_entries([re_entry]):
                        continue
                    if re_entry.reading and best.reading and not (
                        re_entry.reading == best.reading
                        or best.reading.startswith(re_entry.reading)
                        or re_entry.reading.startswith(best.reading)
                    ):
                        continue
                    ek = (re_entry.dict_name, re_entry.term, re_entry.reading, re_entry.pos)
                    if ek not in existing_bi_ids:
                        best.bilingual_entries.append(re_entry)
                        existing_bi_ids.add(ek)
                        added_redir = True
            if added_redir:
                best.bilingual_entries = self._order_group_entries(best.bilingual_entries, pos_hint=pos_hint)

        # 若仍无本地中文义项，检查永久简中翻译缓存（zh_gloss_cache）实现 0ms 瞬出
        if not best.senses_by_language(max_per_lang=1, convert_tw=False)["zh"]:
            cached_zh = self.get_cached_zh_gloss(best.lemma) or (
                self.get_cached_zh_gloss(surface) if surface != best.lemma else ""
            )
            if cached_zh:
                best.bilingual_entries.insert(
                    0,
                    DictEntry(
                        term=best.lemma,
                        reading=best.reading,
                        pos=best.bilingual_entries[0].pos if best.bilingual_entries else "",
                        glosses=[cached_zh],
                        dict_name="简中释义缓存",
                        dict_kind="bilingual",
                        score=100,
                        pitches=best.pitches,
                        frequency=best.frequency,
                    ),
                )

        # 保留最多 3 个不同原形且非空存根的备选词
        alts: list[LookupMatch] = []
        seen_alt_lemmas = {best.lemma}
        for _, cand_match in scored_matches[1:]:
            if cand_match.lemma in seen_alt_lemmas or not cand_match.all_entries:
                continue
            if _is_inflection_stub_entries(cand_match.all_entries):
                continue
            # 若刚把同读音 uk 汉字（如 流石）并入假名主结果，就不必再当成无关备选重复列出
            if is_pure_hira and cand_match.reading == best.reading and cand_match.bilingual_entries:
                if any(e in best.bilingual_entries for e in cand_match.bilingual_entries):
                    continue
            seen_alt_lemmas.add(cand_match.lemma)
            alts.append(cand_match)
            if len(alts) >= 3:
                break
        best.alt_matches = alts
        return best

    def lookup_at_offset(self, text: str, offset: int, max_len: int = 16) -> list[LookupMatch]:
        """从文本指定字元位置向后做最长匹配扫描（类似 Yomitan 鼠标悬停逻辑）。"""
        if not text or offset < 0 or offset >= len(text):
            return []

        matches: list[LookupMatch] = []
        seen_lemmas: set[str] = set()
        end_limit = min(len(text), offset + max_len)

        for length in range(end_limit - offset, 0, -1):
            sub = text[offset : offset + length]
            # 跳过开头/结尾为标点符号的子串
            if re.search(r"[。、！？「」『』（）\(\)\s…・]", sub):
                continue
            found = self.lookup_exact_or_deinflect(sub)
            if found and found.lemma not in seen_lemmas:
                seen_lemmas.add(found.lemma)
                matches.append(found)
        return matches
