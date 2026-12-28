"""既有 Anki 卡片一键安全整理统一引擎（支持干跑预览 + 无损执行，100% 保留 FSRS 复习历史）。

核心能力：
1. 同步最新护眼简体中文卡片模板（GalImmersion-OneClick）
2. 无损归并旧繁体牌组（Galgame日語 → Galgame日语）并清理空旧牌组
3. 清除「（日英备援）」「（日英備援）」「（日日备援）」等冗余标签与旧 Wiktionary 杂讯
4. 自动为纯英文或空释义卡片补全简体中文（本地重定向词库 → 简中缓存 → 免费翻译）
5. 统一将中文字段转为简体中文（严格保护日语原句与词头中的正体日语汉字）
6. 补全缺失的 WordUsage 用法说明与 PitchGraph 音调曲线
7. 安全去重完全重复的 (TargetWord, Sentence) 卡片，优先保留复习次数与间隔最丰富的那张
"""

from __future__ import annotations

import html as _html
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from galgame_anki.core.anki_client import AnkiConnectClient
from galgame_anki.core.anki_templates import NOTE_TYPE_NAME
from galgame_anki.core.context_meaning import context_gloss_is_chinese
from galgame_anki.core.dictionary import DictionaryEngine
from galgame_anki.core.grammar_engine import OfflineGrammarEngine, translate_gloss_to_zh_cn
from galgame_anki.core.pitch_accent import render_pitch_graphs_html
from galgame_anki.core.tokenizer import Token
from galgame_anki.core.word_usage import word_usage_html
from galgame_anki.core.zh_convert import to_simplified_zh, to_simplified_zh_preserving_jp

_FALLBACK_TAG_RE = re.compile(
    r"(?:（\s*(?:日英|日日|双语|雙語|简中|繁中)?\s*[备備]援\s*）|"
    r"\(\s*(?:日英|日日|双语|雙語|简中|繁中)?\s*[备備]援\s*\)|"
    r"^\s*(?:日英|日日|双语|雙語|简中|繁中)[备備]援\s*[\n：: ]*)",
    re.MULTILINE,
)
_WTY_JUNK_RE = re.compile(
    r"redirected from|最早[见見][于於]|^\s*forms[\u3040-\u30ff\u4e00-\u9fff]|^\s*usu\.\s|"
    r"^\s*[（(](?:係助詞|副助詞|格助詞|接続助詞|終助詞|助詞|助動詞)[）)]\s*$",
    re.IGNORECASE,
)
_CONJ_SUFFIX_RE = re.compile(r"(（句中活用[：:][^）]*）)\s*$")
_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_HAS_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HTML_TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")

# 仅在中文语境中出现的繁体语法术语与常见简体微调（绝不触碰日语原句）
_GRAMMAR_CN_FIXES: tuple[tuple[str, str], ...] = (
    ("形容動詞", "形容动词"),
    ("形容詞", "形容词"),
    ("自動詞", "自动词"),
    ("他動詞", "他动词"),
    ("助動詞", "助动词"),
    ("動詞", "动词"),
    ("名詞", "名词"),
    ("代名詞", "代名词"),
    ("助詞", "助词"),
    ("副詞", "副词"),
    ("連體詞", "连体词"),
    ("接續詞", "接续词"),
    ("感嘆詞", "感叹词"),
    ("連用形", "连用形"),
    ("終止形", "终止形"),
    ("連體形", "连体形"),
    ("假定形", "假定形"),
    ("過去形", "过去形"),
    ("被動形", "被动形"),
    ("使役形", "使役形"),
    ("進行/狀態", "进行/状态"),
    ("進行／狀態", "进行／状态"),
    ("保持著", "保持着"),
)

# 常见简体化词汇微调（仅用于中文界面/释义文本，不碰日文）
_CN_POLISH: tuple[tuple[str, str], ...] = (
    ("滑鼠", "鼠标"),
    ("影片", "视频"),
    ("剪贴簿", "剪贴板"),
    ("预设", "默认"),
    ("视窗", "窗口"),
    ("档案", "文件"),
    ("记忆体", "内存"),
    ("资讯", "信息"),
    ("软体", "软件"),
    ("硬体", "硬件"),
    ("网路", "网络"),
    ("资料夹", "文件夹"),
    ("点选", "点击"),
    ("执行绪", "线程"),
    ("受词", "宾语"),
    ("主词", "主语"),
    ("繁体中文", "简体中文"),
    ("开著", "开着"),
    ("持续著", "持续着"),
    ("跟著", "跟着"),
    ("看著", "看着"),
    ("试著", "试着"),
    ("带著", "带着"),
    ("留著", "留着"),
    ("附著", "附着"),
    ("等著", "等着"),
    ("说著", "说着"),
    ("想著", "想着"),
    ("意味著", "意味着"),
    ("保持著", "保持着"),
)


def strip_fallback_tags(text: str) -> str:
    """清除所有「（日英备援）」「（日英備援）」「日日备援」等冗余标签。"""
    if not text:
        return ""
    cleaned = _FALLBACK_TAG_RE.sub("", text).strip()
    return cleaned


def convert_html_to_simplified_preserving_jp(raw_html: str) -> str:
    """将 HTML 中文解说节点转为简体，严密保留全部标签、日语词头、日语单语词典区块与含假名日语汉字。"""
    if not raw_html or not _HAS_CJK_RE.search(raw_html):
        return raw_html
    parts = _HTML_TAG_SPLIT_RE.split(raw_html)
    out: list[str] = []
    in_h3 = False
    in_h4 = False
    in_li = False
    in_td = False
    in_b = False
    in_mono_ul = False
    next_ul_is_mono = False
    in_rel_title = False
    for part in parts:
        if not part:
            continue
        if part.startswith("<"):
            tag_low = part.lower()
            if tag_low.startswith("<h3"):
                in_h3 = True
            elif tag_low.startswith("</h3"):
                in_h3 = False
            elif tag_low.startswith("<h4"):
                in_h4 = True
            elif tag_low.startswith("</h4"):
                in_h4 = False
            elif tag_low.startswith("<ul"):
                if next_ul_is_mono:
                    in_mono_ul = True
                    next_ul_is_mono = False
            elif tag_low.startswith("</ul"):
                in_mono_ul = False
            elif tag_low.startswith("<li"):
                in_li = True
            elif tag_low.startswith("</li"):
                in_li = False
            elif tag_low.startswith("<td"):
                in_td = True
            elif tag_low.startswith("</td"):
                in_td = False
            elif tag_low.startswith("<b") and (len(tag_low) == 3 or tag_low[2] in " >"):
                in_b = True
            elif tag_low.startswith("</b"):
                in_b = False
            elif 'class="rel-title"' in tag_low or "class='rel-title'" in tag_low:
                in_rel_title = True
            elif tag_low.startswith("</div") and in_rel_title:
                in_rel_title = False
            out.append(part)
            continue

        if in_h4 and ("日文词典" in part or "日文詞典" in part):
            next_ul_is_mono = True

        # 严格保护日语词头、日语单语解释、相关词日语头词与动词活用表格日语列
        if in_h3 or in_mono_ul or ((in_li or in_td) and in_b):
            out.append(part)
            continue

        # 保护「同字词族（目／線）」括号内的日语汉字
        if in_rel_title and "（" in part:
            prefix, rest = part.split("（", 1)
            out.append(to_simplified_zh_preserving_jp(prefix) + "（" + rest)
            continue

        clean_part = _FALLBACK_TAG_RE.sub("", part)
        if _HAS_KANA_RE.search(clean_part):
            converted = _convert_mixed_text_node(clean_part)
        else:
            converted = to_simplified_zh_preserving_jp(clean_part)
        for src, dst in _GRAMMAR_CN_FIXES:
            if src in converted:
                converted = converted.replace(src, dst)
        for src, dst in _CN_POLISH:
            if src in converted:
                converted = converted.replace(src, dst)
        out.append(converted)
    return "".join(out)


def _convert_mixed_text_node(text: str) -> str:
    """安全转换中日混排纯文本节点：保护引号内含假名片段与边界日文子句，仅简化中文解说。"""
    placeholders: dict[str, str] = {}

    def _freeze(m: re.Match[str]) -> str:
        seg = m.group(1)
        if seg[0] in ("「", "『") and not _HAS_KANA_RE.search(seg):
            return seg
        tok = f"\ue000JP{len(placeholders)}\ue001"
        placeholders[tok] = seg
        return tok

    jp_span = re.compile(
        r"([「『][^」』]{1,120}[」』]"
        r"|(?:^|(?<=[:：|｜、，,/／→↔（(［\[\s＋+＝=・]))[\u3040-\u309fー]*(?:[\u4e00-\u9fff々〆ヶ]{1,5}[\u3040-\u309fー]+)+[\u4e00-\u9fff々〆ヶ\u3040-\u309fー]*(?=$|[:：|｜、，,。！？!?/／→↔（()）］\]\s＋+＝=・]))"
    )
    masked = jp_span.sub(_freeze, text)
    conv = to_simplified_zh(masked)
    for tok, orig in placeholders.items():
        conv = conv.replace(tok, orig)
    for src, dst in _GRAMMAR_CN_FIXES:
        if src in conv:
            conv = conv.replace(src, dst)
    return conv


def _strip_sentence_marks(raw: str) -> str:
    txt = _html.unescape(re.sub(r"<[^>]+>", "", raw or ""))
    return txt.replace("【", "").replace("】", "").strip()


@dataclass
class DuplicateGroup:
    target_word: str
    sentence: str
    keep_note_id: int
    delete_note_ids: list[int]


@dataclass
class UnifyPlanReport:
    target_deck: str
    legacy_decks: list[str]
    total_notes: int = 0
    cards_to_move: int = 0
    fallback_tag_notes: int = 0
    en_only_or_empty_notes: int = 0
    trad_cn_notes: int = 0
    wty_junk_notes: int = 0
    missing_usage_notes: int = 0
    missing_pitch_graph_notes: int = 0
    duplicate_groups: list[DuplicateGroup] = field(default_factory=list)
    _raw_notes: list[dict[str, Any]] = field(default_factory=list, repr=False)
    _legacy_card_ids: list[int] = field(default_factory=list, repr=False)


@dataclass
class UnifyExecutionResult:
    target_deck: str
    moved_cards: int = 0
    removed_legacy_decks: list[str] = field(default_factory=list)
    deleted_duplicates: int = 0
    updated_notes: int = 0
    translated_en_notes: int = 0
    stripped_fallback_notes: int = 0
    backfilled_usage_notes: int = 0
    backfilled_pitch_notes: int = 0
    template_synced: bool = False
    remaining_en_only: int = 0


class AnkiUnifier:
    """扫描并安全统一 GalAnki 既有 Anki 牌组与卡片的标准化整理器。"""

    def __init__(
        self,
        anki: AnkiConnectClient,
        dictionary: DictionaryEngine,
        grammar: OfflineGrammarEngine,
        *,
        target_deck: str = "Galgame日语",
        note_type: str = NOTE_TYPE_NAME,
        legacy_deck_aliases: tuple[str, ...] = ("Galgame日語",),
    ) -> None:
        self.anki = anki
        self.dictionary = dictionary
        self.grammar = grammar
        self.target_deck = target_deck
        self.note_type = note_type
        self.legacy_deck_aliases = tuple(d for d in legacy_deck_aliases if d and d != target_deck)

    def scan(self) -> UnifyPlanReport:
        """只读扫描既有 Anki 牌组，产出精准的整理明细报告（绝不做任何写入）。"""
        existing_decks = set(self.anki.deck_names())
        legacy_present = [d for d in self.legacy_deck_aliases if d in existing_decks]
        decks_to_scan = [d for d in (self.target_deck, *legacy_present) if d in existing_decks]

        report = UnifyPlanReport(target_deck=self.target_deck, legacy_decks=legacy_present)
        if not decks_to_scan:
            return report

        note_ids_set: list[int] = []
        seen_nids: set[int] = set()
        legacy_nids: set[int] = set()
        for deck in decks_to_scan:
            escaped = deck.replace("\\", "\\\\").replace('"', '\\"')
            nids = self.anki.find_notes(f'deck:"{escaped}"')
            for nid in nids:
                if deck in legacy_present:
                    legacy_nids.add(nid)
                if nid not in seen_nids:
                    seen_nids.add(nid)
                    note_ids_set.append(nid)

        if not note_ids_set:
            return report

        notes_all = [n for n in self.anki.notes_info(note_ids_set) if n.get("modelName") == self.note_type]
        # 严密保护英文联想卡（带 lang-en 标签）：绝不混入日语整理流程、不覆盖其英日联动 WordUsage，也不归并进日语牌组
        notes = [
            n
            for n in notes_all
            if "lang-en" not in {str(t).strip().lower() for t in (n.get("tags") or ())}
        ]
        report._raw_notes = notes
        report.total_notes = len(notes)

        # 收集待迁移旧牌组的 card_ids 与潜在重复组的 card_ids
        dup_buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for inf in notes:
            nid = int(inf["noteId"])
            cards = [int(c) for c in inf.get("cards", [])]
            if nid in legacy_nids:
                report._legacy_card_ids.extend(cards)

            fields = {k: str(v.get("value", "")) for k, v in inf.get("fields", {}).items()}
            tw = fields.get("TargetWord", "").strip()
            sent_plain = _strip_sentence_marks(fields.get("Sentence", ""))
            if tw and sent_plain:
                dup_buckets.setdefault((tw, sent_plain), []).append(inf)

            bi = fields.get("DefinitionBilingual", "")
            bi_no_tag = strip_fallback_tags(bi)
            if bi != bi_no_tag:
                report.fallback_tag_notes += 1
            if _WTY_JUNK_RE.search(bi_no_tag):
                report.wty_junk_notes += 1
            if not bi_no_tag.strip() or not context_gloss_is_chinese(bi_no_tag):
                report.en_only_or_empty_notes += 1
            needs_sc = False
            if bi_no_tag:
                sim_bi = (
                    _convert_mixed_text_node(bi_no_tag)
                    if _HAS_KANA_RE.search(bi_no_tag)
                    else to_simplified_zh_preserving_jp(bi_no_tag)
                )
                for src, dst in _CN_POLISH:
                    if src in sim_bi:
                        sim_bi = sim_bi.replace(src, dst)
                if sim_bi != bi_no_tag:
                    needs_sc = True
            if not needs_sc:
                st = fields.get("SentenceTranslation", "")
                if st:
                    sim_st = _convert_mixed_text_node(st) if _HAS_KANA_RE.search(st) else to_simplified_zh_preserving_jp(st)
                    for src, dst in _CN_POLISH:
                        if src in sim_st:
                            sim_st = sim_st.replace(src, dst)
                    if sim_st != st:
                        needs_sc = True
            if not needs_sc:
                for hfld in ("WordUsage", "AIGrammarNotes", "RelatedWords"):
                    hv = fields.get(hfld, "")
                    if hv and convert_html_to_simplified_preserving_jp(hv) != hv:
                        needs_sc = True
                        break
            if not needs_sc and "頭高" in fields.get("PitchGraph", ""):
                needs_sc = True
            if needs_sc:
                report.trad_cn_notes += 1
            if tw and not fields.get("WordUsage", "").strip():
                report.missing_usage_notes += 1
            if fields.get("PitchAccent", "").strip() and not fields.get("PitchGraph", "").strip():
                report.missing_pitch_graph_notes += 1

        report.cards_to_move = len(report._legacy_card_ids)

        # 为重复组查询 cardsInfo，确保保留复习记录（reps/interval）更丰富的那张
        dup_card_ids: list[int] = []
        for grp in dup_buckets.values():
            if len(grp) > 1:
                for inf in grp:
                    dup_card_ids.extend(int(c) for c in inf.get("cards", []))
        card_stats: dict[int, tuple[int, int]] = {}
        if dup_card_ids:
            for ci in self.anki.cards_info(dup_card_ids):
                cid = int(ci.get("cardId", 0))
                card_stats[cid] = (int(ci.get("reps", 0)), int(ci.get("interval", 0)))

        for (tw, sent_plain), grp in dup_buckets.items():
            if len(grp) <= 1:
                continue

            def _richness_key(inf: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
                cids = [int(c) for c in inf.get("cards", [])]
                max_reps = max((card_stats.get(c, (0, 0))[0] for c in cids), default=0)
                max_ivl = max((card_stats.get(c, (0, 0))[1] for c in cids), default=0)
                f = {k: str(v.get("value", "")) for k, v in inf.get("fields", {}).items()}
                has_audio = 1 if f.get("SentenceAudio", "").strip() else 0
                has_shot = 1 if f.get("Screenshot", "").strip() else 0
                has_bi = 1 if context_gloss_is_chinese(strip_fallback_tags(f.get("DefinitionBilingual", ""))) else 0
                return (max_reps, max_ivl, has_audio, has_shot, has_bi, int(inf["noteId"]))

            ordered = sorted(grp, key=_richness_key, reverse=True)
            keep_id = int(ordered[0]["noteId"])
            del_ids = [int(x["noteId"]) for x in ordered[1:]]
            report.duplicate_groups.append(
                DuplicateGroup(
                    target_word=tw,
                    sentence=sent_plain,
                    keep_note_id=keep_id,
                    delete_note_ids=del_ids,
                )
            )

        return report

    def _resolve_clean_zh_bilingual(
        self,
        target_word: str,
        target_reading: str,
        raw_bi: str,
        *,
        allow_online_translate: bool = True,
    ) -> tuple[str, bool]:
        """将单张卡的 DefinitionBilingual 清洗为干净简体中文，返回 (新释义, 是否触发了英文补译)。"""
        clean_full = strip_fallback_tags(raw_bi)
        conj_suffix = ""
        m_suf = _CONJ_SUFFIX_RE.search(clean_full)
        if m_suf:
            conj_suffix = _convert_mixed_text_node(m_suf.group(1))
            clean = clean_full[: m_suf.start()].strip()
        else:
            clean = clean_full

        def _attach(val: str) -> str:
            v = val.strip()
            if conj_suffix and conj_suffix not in v:
                return f"{v}{conj_suffix}"
            return v

        has_junk = bool(_WTY_JUNK_RE.search(clean))
        # 1) 助词或垃圾词性占位（如 "(係助詞)"）
        if has_junk or not clean or not context_gloss_is_chinese(clean):
            particle = self.grammar.get_particle_info(target_word)
            if particle is not None and (has_junk or not clean or len(clean) < 12):
                return _attach(f"【助词·{particle.role}】{particle.meaning}"), True

            # 2) 本地已升级词典（含 wty-ja-zh 重定向追踪、扩充口语库、zh_gloss_cache）
            match = self.dictionary.lookup_exact_or_deinflect(
                target_word, reading_hint=target_reading, lemma_hint=target_word
            )
            if match is not None:
                by = match.senses_by_language(max_per_lang=3)
                if by["zh"]:
                    cand = by["zh"][0].text
                    if not _WTY_JUNK_RE.search(cand) and context_gloss_is_chinese(cand):
                        return _attach(cand), True

            # 3) 缓存或在线免费译成简体中文并永久入库
            cached = self.dictionary.get_cached_zh_gloss(target_word)
            if cached:
                return _attach(cached), True

            if allow_online_translate:
                en_seed = "" if has_junk else clean
                if match is not None and not en_seed:
                    en_list = match.senses_by_language(max_per_lang=2)["en"]
                    if en_list:
                        en_seed = en_list[0].text
                zh_tr = translate_gloss_to_zh_cn(target_word, en_seed)
                if zh_tr:
                    self.dictionary.save_cached_zh_gloss(
                        target_word, zh_tr, reading=target_reading, source_text=en_seed
                    )
                    return _attach(zh_tr), True

        # 4) 已有中文：仅安全转为简体中文（保护其中日语汉字）
        simplified = _convert_mixed_text_node(clean) if _HAS_KANA_RE.search(clean) else to_simplified_zh_preserving_jp(clean)
        for src, dst in _CN_POLISH:
            if src in simplified:
                simplified = simplified.replace(src, dst)
        return _attach(simplified), False

    def execute(
        self,
        report: UnifyPlanReport | None = None,
        *,
        deduplicate: bool = True,
        translate_en: bool = True,
        progress_cb: Callable[[int, int, str], None] | None = None,
    ) -> UnifyExecutionResult:
        """执行安全统一整理：更新模板 → 归并牌组 → 可选安全去重 → 标准化全部卡片字段。"""
        rep = report or self.scan()
        res = UnifyExecutionResult(target_deck=self.target_deck)

        # 1. 同步最新护眼简中卡片模板
        if progress_cb:
            progress_cb(0, max(1, rep.total_notes), "正在同步最新简体中文护眼卡片模板…")
        self.anki.ensure_deck(self.target_deck)
        self.anki.ensure_note_type(self.note_type)
        res.template_synced = True

        # 2. 无损迁移旧牌组卡片（100% 保留 FSRS 复习进度），仅在双重确认旧牌组彻底为空后才移除空壳
        if rep._legacy_card_ids:
            if progress_cb:
                progress_cb(0, max(1, rep.total_notes), f"正在无损归并 {len(rep._legacy_card_ids)} 张旧牌组卡片…")
            self.anki.change_deck(rep._legacy_card_ids, self.target_deck)
            res.moved_cards = len(rep._legacy_card_ids)
        for old_deck in rep.legacy_decks:
            escaped = old_deck.replace("\\", "\\\\").replace('"', '\\"')
            q = f'deck:"{escaped}"'
            remaining_notes = self.anki.find_notes(q)
            remaining_cards = self.anki.find_cards(q) if hasattr(self.anki, "find_cards") else []
            if not remaining_notes and not remaining_cards:
                # Anki 2.1.28+ 的 AnkiConnect 要求 deleteDecks 显式传入 cardsToo=True（此时旧牌组已确认 0 卡）
                self.anki.delete_decks([old_deck], cards_too=True)
                res.removed_legacy_decks.append(old_deck)

        # 3. 安全去重完全重复的 (TargetWord, Sentence) 卡片（保留复习进度最丰富的那张）
        deleted_ids: set[int] = set()
        if deduplicate and rep.duplicate_groups:
            to_del = [nid for grp in rep.duplicate_groups for nid in grp.delete_note_ids]
            if to_del:
                self.anki.delete_notes(to_del)
                deleted_ids.update(to_del)
                res.deleted_duplicates = len(to_del)

        # 4. 逐卡标准化字段（只对有实际变化的卡片调用 updateNoteFields）
        active_notes = [n for n in rep._raw_notes if int(n["noteId"]) not in deleted_ids]
        total = len(active_notes)
        for idx, inf in enumerate(active_notes, 1):
            nid = int(inf["noteId"])
            fields = {k: str(v.get("value", "")) for k, v in inf.get("fields", {}).items()}
            tw = fields.get("TargetWord", "").strip()
            reading = fields.get("TargetReading", "").strip()
            sent_plain = _strip_sentence_marks(fields.get("Sentence", ""))
            updates: dict[str, str] = {}

            if progress_cb and (idx == 1 or idx % 20 == 0 or idx == total):
                progress_cb(idx, total, f"正在整理卡片 ({idx}/{total})：{tw or nid}")

            # 4a. DefinitionBilingual（去备援标签 + 清杂讯 + 补简体中文 + 繁转简）
            orig_bi = fields.get("DefinitionBilingual", "")
            had_fb = orig_bi != strip_fallback_tags(orig_bi)
            new_bi, did_tr = self._resolve_clean_zh_bilingual(
                tw, reading, orig_bi, allow_online_translate=translate_en
            )
            if new_bi and new_bi != orig_bi:
                updates["DefinitionBilingual"] = new_bi
                if had_fb:
                    res.stripped_fallback_notes += 1
                if did_tr:
                    res.translated_en_notes += 1
            final_bi = updates.get("DefinitionBilingual", orig_bi)
            if final_bi and not context_gloss_is_chinese(final_bi):
                res.remaining_en_only += 1

            # 4b. SentenceTranslation（繁转简，护日语汉字）
            orig_st = fields.get("SentenceTranslation", "")
            if orig_st:
                new_st = _convert_mixed_text_node(orig_st) if _HAS_KANA_RE.search(orig_st) else to_simplified_zh_preserving_jp(orig_st)
                for src, dst in _CN_POLISH:
                    if src in new_st:
                        new_st = new_st.replace(src, dst)
                if new_st != orig_st:
                    updates["SentenceTranslation"] = new_st

            # 4c. HTML 解说字段（WordUsage / AIGrammarNotes / RelatedWords）繁转简，护标签与日语汉字
            for hfield in ("WordUsage", "AIGrammarNotes", "RelatedWords"):
                orig_h = fields.get(hfield, "")
                if orig_h:
                    new_h = convert_html_to_simplified_preserving_jp(orig_h)
                    if new_h != orig_h:
                        updates[hfield] = new_h

            # 4d. 补全缺失或需重建的 WordUsage（确保词头与日文单语解释 100% 保持原汁原味日语汉字，并与新简中释义同步）
            if tw and not tw.startswith("["):
                orig_wu = fields.get("WordUsage", "")
                need_rebuild_wu = (
                    not orig_wu.strip()
                    or did_tr
                    or (orig_wu.startswith("<h3>") and not orig_wu.startswith(f"<h3>{_html.escape(tw)}</h3>"))
                    or ("<h4>日文词典怎么解释</h4>" in orig_wu)
                )
                if need_rebuild_wu:
                    match = self.dictionary.lookup_exact_or_deinflect(tw, reading_hint=reading, lemma_hint=tw)
                    particle = self.grammar.get_particle_info(tw)
                    tok = Token(
                        surface=tw,
                        lemma=match.lemma if match else tw,
                        reading=match.reading if match else reading,
                        start=0,
                        end=len(tw),
                        lookup=match,
                    )
                    usage_val = word_usage_html(tok, final_bi, particle, sentence=sent_plain)
                    if usage_val and usage_val != orig_wu:
                        updates["WordUsage"] = usage_val
                        if not orig_wu.strip():
                            res.backfilled_usage_notes += 1

            # 4e. 补全缺失的 PitchGraph，并将既有 PitchGraph 中的「頭高」统一为「头高」
            pitch_val = fields.get("PitchAccent", "").strip()
            orig_pg = fields.get("PitchGraph", "")
            if pitch_val and reading and not orig_pg.strip():
                svg_html = render_pitch_graphs_html(reading=reading, pitches=pitch_val, use_css_colors=True)
                if svg_html:
                    updates["PitchGraph"] = svg_html
                    res.backfilled_pitch_notes += 1
            elif "頭高" in orig_pg:
                updates["PitchGraph"] = orig_pg.replace("頭高", "头高")

            if updates:
                self.anki.update_note_fields(nid, updates)
                res.updated_notes += 1

        return res
