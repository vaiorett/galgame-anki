"""近期台词时光机伫列、每日防爆仓预算与原攻略选作难度指南加载器。"""

from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from galgame_anki.core.tokenizer import TokenizedSentence

if TYPE_CHECKING:
    from galgame_anki.core.grammar_engine import SentenceGrammarAnalysis


@dataclass
class SentenceRecord:
    record_id: int
    raw_text: str
    tokenized: TokenizedSentence
    timestamp: float = field(default_factory=time.time)
    end_timestamp: float | None = None
    source: str = "manual"  # hook | mpv | ws | clipboard | ocr | manual | demo
    media_title: str = ""
    video_path: str = ""
    sub_start: float | None = None
    sub_end: float | None = None
    mined_words: set[str] = field(default_factory=set)
    grammar_analysis: SentenceGrammarAnalysis | None = None
    sentence_translation: str = ""
    pack_translation: str = ""       # 来自解包剧本内建或 mpv 中文副字幕轨的官方译文
    japanese_parallel: str = ""      # 英文视频对应的日语对照句（来自 mpv 日语副字幕轨或按需英→日联动翻译）
    audio_clip: tuple[bytes, str] | None = None      # (mp3_bytes, filename)
    audio_source: str = ""           # voice_pack | mpv | recorder | manual | silent
    external_audio_path: str = ""
    audio_stream_index: int | None = None
    screenshot_clip: tuple[bytes, str] | None = None  # (webp_bytes, filename)


class SentenceStore:
    """保留最近 50 句历史台词，支援原地延长更新、精准语音时间戳与每日防爆仓守卫。"""

    def __init__(self, max_history: int = 50) -> None:
        self._records: deque[SentenceRecord] = deque(maxlen=max_history)
        self._next_id: int = 1
        self.known_words: set[str] = set()
        self._today_date: str = time.strftime("%Y-%m-%d")
        self._today_mined_count: int = 0

    @property
    def today_mined_count(self) -> int:
        cur_day = time.strftime("%Y-%m-%d")
        if cur_day != self._today_date:
            self._today_date = cur_day
            self._today_mined_count = 0
        return self._today_mined_count

    @today_mined_count.setter
    def today_mined_count(self, value: int) -> None:
        self._today_date = time.strftime("%Y-%m-%d")
        self._today_mined_count = max(0, int(value))

    def add(
        self,
        tokenized: TokenizedSentence,
        source: str = "manual",
        media_title: str = "",
        video_path: str = "",
        sub_start: float | None = None,
        sub_end: float | None = None,
        grammar_analysis: SentenceGrammarAnalysis | None = None,
        audio_stream_index: int | None = None,
        external_audio_path: str = "",
    ) -> SentenceRecord:
        now = time.time()
        # 避免与最新一句完全重复时刷屏
        if (self._records and self._records[0].raw_text == tokenized.raw
                and self._records[0].source == source
                and (source != "mpv" or (self._records[0].video_path, self._records[0].sub_start, self._records[0].sub_end,
                                         self._records[0].audio_stream_index, self._records[0].external_audio_path)
                     == (video_path, sub_start, sub_end, audio_stream_index, external_audio_path))):
            return self._records[0]

        # 标记上一句的结束时间，让语音切片能精准在下一句开口前截断
        if self._records and self._records[0].end_timestamp is None:
            self._records[0].end_timestamp = now

        rec = SentenceRecord(
            record_id=self._next_id,
            raw_text=tokenized.raw,
            tokenized=tokenized,
            timestamp=now,
            source=source,
            media_title=media_title,
            video_path=video_path,
            audio_stream_index=audio_stream_index,
            external_audio_path=external_audio_path,
            sub_start=sub_start,
            sub_end=sub_end,
            grammar_analysis=grammar_analysis,
        )
        self._next_id += 1
        self._records.appendleft(rec)
        # 仅在内存保留最近 12 句画面快照，兼顾时光机回溯与极低内存占用
        for old_idx, old_rec in enumerate(self._records):
            if old_idx >= 12 and old_rec.screenshot_clip is not None:
                old_rec.screenshot_clip = None
        return rec

    def extend_latest(
        self,
        tokenized: TokenizedSentence,
        grammar_analysis: SentenceGrammarAnalysis | None = None,
    ) -> SentenceRecord:
        """原地延长最新一句台词（保留最初开口的 timestamp，避免漏字也保留完整语音开头）。"""
        if not self._records:
            return self.add(tokenized, source="hook", grammar_analysis=grammar_analysis)
        latest = self._records[0]
        if latest.raw_text != tokenized.raw:
            latest.sentence_translation = ""
            latest.pack_translation = ""
        latest.raw_text = tokenized.raw
        latest.tokenized = tokenized
        latest.grammar_analysis = grammar_analysis
        latest.end_timestamp = None
        latest.audio_clip = None  # 内容变长，下次制卡/试听重新配对或切完整音讯
        latest.audio_source = ""
        return latest

    def peek_previous_record(self, record_id: int) -> SentenceRecord | None:
        """取得时间顺序上紧邻 `record_id` 之前的上一句台词（供 mpv / Galgame 多句合并使用）。"""
        for idx, rec in enumerate(self._records):
            if rec.record_id == record_id:
                if idx + 1 < len(self._records):
                    return self._records[idx + 1]
                return None
        return None

    def merge_previous_into_record(
        self,
        record_id: int,
        merged_tokenized: TokenizedSentence,
        grammar_analysis: SentenceGrammarAnalysis | None = None,
    ) -> SentenceRecord | None:
        """将上一句与指定句子合并为完整一句，同时自动扩展 mpv 时间轴 [sub_start, sub_end]。"""
        target_idx = -1
        for idx, rec in enumerate(self._records):
            if rec.record_id == record_id:
                target_idx = idx
                break
        if target_idx < 0 or target_idx + 1 >= len(self._records):
            return None

        cur = self._records[target_idx]
        prev = self._records[target_idx + 1]

        if "mpv" in (prev.source, cur.source):
            if (prev.source != cur.source or not cur.video_path or prev.video_path != cur.video_path
                    or prev.audio_stream_index != cur.audio_stream_index
                    or prev.external_audio_path != cur.external_audio_path
                    or (prev.sub_start is not None and cur.sub_start is not None and prev.sub_start > cur.sub_start)):
                return None

        cur.raw_text = merged_tokenized.raw
        cur.tokenized = merged_tokenized
        cur.grammar_analysis = grammar_analysis
        cur.timestamp = min(prev.timestamp, cur.timestamp)
        if prev.sub_start is not None and cur.sub_start is not None:
            cur.sub_start = min(prev.sub_start, cur.sub_start)
        elif prev.sub_start is not None:
            cur.sub_start = prev.sub_start
        if prev.sub_end is not None and cur.sub_end is not None:
            cur.sub_end = max(prev.sub_end, cur.sub_end)
        elif prev.sub_end is not None:
            cur.sub_end = prev.sub_end
        if not cur.video_path and prev.video_path:
            cur.video_path = prev.video_path
        if not cur.media_title and prev.media_title:
            cur.media_title = prev.media_title
        if not cur.external_audio_path and prev.external_audio_path:
            cur.external_audio_path = prev.external_audio_path
        if cur.audio_stream_index is None and prev.audio_stream_index is not None:
            cur.audio_stream_index = prev.audio_stream_index
        if cur.screenshot_clip is None and prev.screenshot_clip is not None:
            cur.screenshot_clip = prev.screenshot_clip
        cur.mined_words |= prev.mined_words
        cur.audio_clip = None
        cur.audio_source = ""
        cur.sentence_translation = ""
        cur.pack_translation = ""

        # 移除已被吸收的上一句
        del self._records[target_idx + 1]
        return cur

    def all_records(self) -> list[SentenceRecord]:
        return list(self._records)

    def get_by_id(self, record_id: int) -> SentenceRecord | None:
        for r in self._records:
            if r.record_id == record_id:
                return r
        return None

    def latest(self) -> SentenceRecord | None:
        return self._records[0] if self._records else None

    def mark_mined(self, record: SentenceRecord, lemma: str) -> None:
        record.mined_words.add(lemma)
        self.known_words.add(lemma)
        self.today_mined_count = self.today_mined_count + 1

    def unmark_mined(self, record: SentenceRecord, lemma: str) -> None:
        """撤销制卡时同步回退当句标记与今日计数。"""
        record.mined_words.discard(lemma)
        self.known_words.discard(lemma)
        if self.today_mined_count > 0:
            self.today_mined_count = self.today_mined_count - 1


def load_difficulty_guide() -> dict[str, Any]:
    """加载内建的 galgame.dev/topic/639 生肉难度分级与避雷表。"""
    path = Path(__file__).resolve().parent.parent / "data" / "game_difficulty_guide.json"
    if not path.exists():
        return {"tiers": [], "avoid_for_beginners": []}
    return json.loads(path.read_text(encoding="utf-8"))
