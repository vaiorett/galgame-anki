"""💎 1T 黄金句矿场（Sentence Bank）扫描引擎（借鉴 ajatt.top one-target-sentences & subs2srs）。

对已索引的游戏剧本库（如 ATRI 12,172 句／4,753 句 0% BGM 纯人声）进行两阶段高速扫描：
1. 第一阶段（纯 Janome 形态素快速过滤，~1–3 秒扫完数千句并缓存于内存）：
   扣除使用者 Anki 已知词后，精准筛出恰好只缺 1 个生词（1T）或 1–2 个生词的候选句，并计算作品词汇覆盖率。
2. 第二阶段（对依 JPDB 词频排序的优质候选句执行完整词典与活用还原）：
   产出与主窗口完全一致的 `TokenizedSentence`、高低音调、词频排名与精炼释义，供一键试听与精炼制卡。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from galgame_anki.core.context_meaning import format_contextual_meaning
from galgame_anki.core.dictionary import DictionaryEngine
from galgame_anki.core.tokenizer import (
    COMMON_FUNCTION_WORDS,
    JapaneseTokenizer,
    Token,
    TokenizedSentence,
    highlight_target_in_sentence,
)
from galgame_anki.core.voice_pack import VoicePackManager

_JP_CONTENT_CHAR_RE = re.compile(r"[ぁ-んァ-ヶ一-龯々]")
_PUNCT_POS = frozenset({"记号", "补助记号", "空白"})
_FUNC_POS = frozenset({"助词", "助动词", "接続词", "フィラー", "感动词"})


@dataclass
class SentenceBankItem:
    pack_id: str
    pack_name: str
    seq_index: int
    scene_file: str
    speaker: str
    char_key: str
    clean_text: str
    highlighted_text: str
    translation: str
    voice_ids: list[str]
    target_token: Token
    target_surface: str
    target_lemma: str
    target_reading: str
    target_frequency: int | None
    target_pitches: list[str]
    target_meaning: str
    unknown_count: int
    tokenized: TokenizedSentence


@dataclass
class SentenceBankScanResult:
    items: list[SentenceBankItem] = field(default_factory=list)
    total_lines_scanned: int = 0
    zero_t_count: int = 0
    one_t_count: int = 0
    total_content_tokens: int = 0
    known_content_tokens: int = 0

    @property
    def coverage_pct(self) -> float:
        if self.total_content_tokens <= 0:
            return 0.0
        return (self.known_content_tokens / self.total_content_tokens) * 100.0


class SentenceBankScanner:
    """带形态素内存快取的高速 1T 句库扫描器。"""

    def __init__(self, tokenizer: JapaneseTokenizer, dictionary: DictionaryEngine) -> None:
        self._tokenizer = tokenizer
        self._dictionary = dictionary
        # 快取 (pack_id, pack_stamp, seq_index) -> list[(surface, lemma)] 的实词列表，重建索引包时自动失效！
        self._morph_cache: dict[tuple[str, float, int], list[tuple[str, str]]] = {}

    def clear_cache(self, pack_id: str | None = None) -> None:
        if pack_id is None:
            self._morph_cache.clear()
        else:
            for k in [key for key in self._morph_cache if key[0] == pack_id]:
                self._morph_cache.pop(k, None)

    def _fast_content_lemmas(
        self,
        pack_id: str,
        seq_index: int,
        text: str,
        pack_stamp: float = 0.0,
    ) -> list[tuple[str, str]]:
        key = (pack_id, pack_stamp, seq_index)
        cached = self._morph_cache.get(key)
        if cached is not None:
            return cached

        out: list[tuple[str, str]] = []
        sudachi = getattr(self._tokenizer, "_sudachi", None)
        sudachi_mode = getattr(self._tokenizer, "_sudachi_mode", None)
        janome = getattr(self._tokenizer, "_janome", None)
        if sudachi is not None:
            for m in sudachi.tokenize(text, sudachi_mode):
                surf = m.surface()
                if not surf or not _JP_CONTENT_CHAR_RE.search(surf):
                    continue
                pos = m.part_of_speech()
                pos0 = pos[0] if pos else ""
                pos1 = pos[1] if len(pos) > 1 else ""
                if pos0 in _PUNCT_POS or pos0 in _FUNC_POS:
                    continue
                if pos0 in ("名詞", "名词") and pos1 in ("非自立", "代名詞", "代名词", "数詞", "数词", "数", "接尾"):
                    continue
                if pos0 in ("動詞", "动词") and pos1 in ("非自立可能", "非自立", "接尾"):
                    continue
                base = m.dictionary_form() or surf
                if surf in COMMON_FUNCTION_WORDS or base in COMMON_FUNCTION_WORDS:
                    continue
                if len(surf) == 1 and re.match(r"^[ぁ-んァ-ヶー]$", surf):
                    continue
                out.append((surf, base))
        elif janome is not None:
            for m in janome.tokenize(text):
                surf = m.surface
                if not surf or not _JP_CONTENT_CHAR_RE.search(surf):
                    continue
                pos_parts = m.part_of_speech.split(",")
                pos0 = pos_parts[0] if pos_parts else ""
                pos1 = pos_parts[1] if len(pos_parts) > 1 else ""
                if pos0 in _PUNCT_POS or pos0 in _FUNC_POS:
                    continue
                if pos0 in ("名詞", "名词") and pos1 in ("非自立", "代名詞", "代名词", "数", "接尾"):
                    continue
                if pos0 in ("動詞", "动词") and pos1 in ("非自立", "接尾"):
                    continue
                base = m.base_form if (m.base_form and m.base_form != "*") else surf
                if surf in COMMON_FUNCTION_WORDS or base in COMMON_FUNCTION_WORDS:
                    continue
                if len(surf) == 1 and re.match(r"^[ぁ-んァ-ヶー]$", surf):
                    continue
                out.append((surf, base))
        else:
            # 无 Sudachi/Janome 时退回简易分词
            tok = self._tokenizer.tokenize(text, set())
            for t in tok.tokens:
                if t.is_content_word and not t.is_punctuation and not t.is_function_word:
                    out.append((t.surface, t.lemma or t.surface))

        self._morph_cache[key] = out
        return out

    def scan_candidates(
        self,
        voice_packs: VoicePackManager,
        pack_id: str,
        known_words: set[str],
        start_scene: str = "",
        end_scene: str = "",
        char_key: str = "",
        voiced_only: bool = True,
        max_unknown: int = 1,
        dedup_by_lemma: bool = True,
        keyword: str = "",
        dict_preference: str = "bilingual",
        limit: int = 180,
        progress_cb: Callable[[str], None] | None = None,
    ) -> SentenceBankScanResult:
        """从已索引游戏剧本库筛选高价值 1T（或 1T–2T）黄金句并按 JPDB 词频排序。"""
        packs = [p for p in voice_packs.list_packs() if p.pack_id == pack_id]
        pack_name = packs[0].game_name if packs else ""
        pack_stamp = packs[0].created_at if packs else 0.0

        if progress_cb:
            progress_cb("正在读取游戏剧本索引...")

        raw_lines = voice_packs.iter_pack_lines(
            pack_id=pack_id,
            start_scene=start_scene,
            end_scene=end_scene,
            voiced_only=voiced_only,
            char_key=char_key,
        )

        kw = keyword.strip().lower()
        if kw:
            raw_lines = [
                ln
                for ln in raw_lines
                if kw in ln["clean_text"].lower()
                or kw in ln["speaker"].lower()
                or kw in ln["translation"].lower()
            ]

        result = SentenceBankScanResult(total_lines_scanned=len(raw_lines))
        if not raw_lines:
            return result

        # === Pass 1: 高速 Janome 过滤 + 计算词汇覆盖率 ===
        prelim: list[tuple[dict[str, Any], list[str], int]] = []
        all_unknown_lemmas: set[str] = set()

        for idx, ln in enumerate(raw_lines, start=1):
            if progress_cb and (idx == 1 or idx % 400 == 0 or idx == len(raw_lines)):
                progress_cb(f"正在扫描剧本词汇 ({idx}/{len(raw_lines)})...")
            txt = ln["clean_text"]
            if len(txt) < 4 or len(txt) > 95:
                continue
            pairs = self._fast_content_lemmas(pack_id, ln["seq_index"], txt, pack_stamp=pack_stamp)
            if not pairs:
                continue

            unk_lemmas: list[str] = []
            seen_u: set[str] = set()
            for surf, lem in pairs:
                result.total_content_tokens += 1
                if lem in known_words or surf in known_words:
                    result.known_content_tokens += 1
                else:
                    if lem not in seen_u:
                        seen_u.add(lem)
                        unk_lemmas.append(lem)

            u_cnt = len(unk_lemmas)
            if u_cnt == 0:
                result.zero_t_count += 1
                continue
            if u_cnt == 1:
                result.one_t_count += 1
            if u_cnt <= max_unknown:
                prelim.append((ln, unk_lemmas, u_cnt))
                all_unknown_lemmas.update(unk_lemmas)

        if not prelim:
            return result

        # 单次 SQLite 批次查询所有候选生词的 JPDB 词频
        freq_map = self._dictionary.batch_lookup_frequencies(all_unknown_lemmas)

        def _prelim_score(entry: tuple[dict[str, Any], list[str], int]) -> tuple[int, int, int]:
            ln, u_lems, u_cnt = entry
            best_f = min((freq_map.get(u, 999999) for u in u_lems), default=999999)
            tlen = len(ln["clean_text"])
            # 偏好 8～36 字的精炼自然对白（不会太短缺语境、也不会太长难复习）
            len_pen = 0 if 8 <= tlen <= 36 else abs(tlen - 22)
            return (u_cnt, best_f, len_pen)

        prelim.sort(key=_prelim_score)

        # 去重预留：在 Pass 2 之前先过滤掉同一个目标生词过多重复候选，大幅加速精炼查词
        pass2_pool: list[dict[str, Any]] = []
        lemma_quota: dict[str, int] = {}
        max_pool = max(limit * 2, 260)
        for ln, u_lems, _u_cnt in prelim:
            primary_u = min(u_lems, key=lambda u: freq_map.get(u, 999999))
            if dedup_by_lemma and lemma_quota.get(primary_u, 0) >= 2:
                continue
            lemma_quota[primary_u] = lemma_quota.get(primary_u, 0) + 1
            pass2_pool.append(ln)
            if len(pass2_pool) >= max_pool:
                break

        # === Pass 2: 对胜出候选执行完整 GalAnki 词典分词与释义精炼 ===
        final_items: list[SentenceBankItem] = []
        seen_final_lemmas: set[str] = set()

        for idx, ln in enumerate(pass2_pool, start=1):
            if progress_cb and (idx == 1 or idx % 40 == 0 or idx == len(pass2_pool)):
                progress_cb(f"正在精炼 1T 黄金句与词频 ({idx}/{len(pass2_pool)})...")

            tokenized = self._tokenizer.tokenize(ln["clean_text"], known_words)
            if tokenized.unknown_count == 0 or tokenized.unknown_count > max_unknown:
                continue

            unknown_tokens = [
                t
                for t in tokenized.tokens
                if t.is_content_word and not t.is_known and not t.is_punctuation and not t.is_function_word
            ]
            if not unknown_tokens:
                continue

            # 选取词频最靠前的生词作为目标焦点词
            def _tok_freq(t: Token) -> int:
                if t.lookup and t.lookup.frequency is not None:
                    return t.lookup.frequency
                return freq_map.get(t.lemma or t.surface, 999999)

            target = min(unknown_tokens, key=_tok_freq)
            match = target.lookup
            lemma = match.lemma if match else (target.lemma or target.surface)
            reading = match.reading if match else target.reading
            if dedup_by_lemma and lemma in seen_final_lemmas:
                continue
            seen_final_lemmas.add(lemma)

            freq = match.frequency if (match and match.frequency is not None) else freq_map.get(lemma)
            pitches = list(match.pitches[:3]) if (match and match.pitches) else []

            meaning = ""
            if match:
                base = match.best_concise_meaning(dict_preference, strict=True)
                if not base:
                    alt_kind = "bilingual" if dict_preference == "monolingual" else "monolingual"
                    base = match.best_concise_meaning(alt_kind, strict=True)
                if base:
                    meaning = (
                        format_contextual_meaning(target.surface, lemma, base, match.reasons)
                        if dict_preference == "bilingual"
                        else base
                    )

            highlighted = highlight_target_in_sentence(ln["clean_text"], target.start, target.end)
            final_items.append(
                SentenceBankItem(
                    pack_id=pack_id,
                    pack_name=pack_name,
                    seq_index=ln["seq_index"],
                    scene_file=ln["scene_file"],
                    speaker=ln["speaker"],
                    char_key=ln["char_key"],
                    clean_text=ln["clean_text"],
                    highlighted_text=highlighted,
                    translation=ln["translation"],
                    voice_ids=list(ln["voice_ids"]),
                    target_token=target,
                    target_surface=target.surface,
                    target_lemma=lemma,
                    target_reading=reading,
                    target_frequency=freq,
                    target_pitches=pitches,
                    target_meaning=meaning,
                    unknown_count=tokenized.unknown_count,
                    tokenized=tokenized,
                )
            )
            if len(final_items) >= limit:
                break

        final_items.sort(
            key=lambda it: (
                it.unknown_count,
                it.target_frequency if it.target_frequency is not None else 999999,
                abs(len(it.clean_text) - 20),
            )
        )
        result.items = final_items
        return result
