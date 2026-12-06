"""系統化學習藍圖進度持久化（自動紀錄在遊戲/影片中遇見與掌握的 N5→N1 語法與閱讀量）。"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from galgame_anki.config import get_data_dir
from galgame_anki.core.grammar_engine import GrammarHit


class LearningProgressStore:
    """本地 SQLite 追蹤個人 N5→N1 語法藍圖點亮進度、待拆解難句隊列與累計閱讀句數。"""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (get_data_dir() / "learning_progress.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._closed = False
        self._pending_sentences: int = 0
        self._pending_grammar: dict[str, tuple[str, int, str, str, float]] = {}
        self._last_flush_ts: float = time.monotonic()
        self._flush_batch_size: int = 12
        self._flush_interval_sec: float = 10.0
        self._init_schema()

    def flush(self) -> None:
        """將記憶體中暫存的批次閱讀統計與語法紀錄一次性寫入 SQLite。"""
        with self._lock:
            self._flush_locked()

    def _flush_locked(self) -> None:
        if self._closed:
            return
        if self._pending_sentences == 0 and not self._pending_grammar:
            return
        cur = self._conn.cursor()
        if self._pending_sentences > 0:
            cur.execute(
                """
                INSERT INTO study_stats (key, value) VALUES ('sentences_read', ?)
                ON CONFLICT(key) DO UPDATE SET value = value + excluded.value
                """,
                (self._pending_sentences,),
            )
        for pattern_id, (level, delta_seen, last_example, last_source, updated_at) in self._pending_grammar.items():
            cur.execute(
                """
                INSERT INTO grammar_progress
                (pattern_id, level, seen_count, status, last_example, last_source, updated_at)
                VALUES (?, ?, ?, 'seen', ?, ?, ?)
                ON CONFLICT(pattern_id) DO UPDATE SET
                    seen_count = seen_count + excluded.seen_count,
                    last_example = excluded.last_example,
                    last_source = CASE WHEN excluded.last_source != '' THEN excluded.last_source ELSE last_source END,
                    updated_at = excluded.updated_at
                """,
                (pattern_id, level, delta_seen, last_example, last_source, updated_at),
            )
        self._conn.commit()
        self._pending_sentences = 0
        self._pending_grammar.clear()
        self._last_flush_ts = time.monotonic()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            try:
                self._flush_locked()
            finally:
                self._closed = True
                self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=NORMAL;
                PRAGMA busy_timeout=5000;

                CREATE TABLE IF NOT EXISTS grammar_progress (
                    pattern_id TEXT PRIMARY KEY,
                    level TEXT NOT NULL,
                    seen_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'new', -- new | seen | learning | mastered
                    last_example TEXT NOT NULL DEFAULT '',
                    last_source TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS study_examples (
                    topic TEXT NOT NULL, lemma TEXT NOT NULL, sentence TEXT NOT NULL,
                    excerpt TEXT NOT NULL, saved_at REAL NOT NULL,
                    PRIMARY KEY(topic, lemma, sentence)
                );
                CREATE TABLE IF NOT EXISTS study_stats (
                    key TEXT PRIMARY KEY,
                    value INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS study_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sentence TEXT NOT NULL,
                    focus_surface TEXT NOT NULL DEFAULT '',
                    focus_lemma TEXT NOT NULL DEFAULT '',
                    source_name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending', -- pending | done
                    created_at REAL NOT NULL DEFAULT 0,
                    UNIQUE(sentence, focus_surface)
                );
                CREATE TABLE IF NOT EXISTS concept_progress (
                    concept_key TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'completed',
                    quiz_attempts INTEGER NOT NULL DEFAULT 0,
                    quiz_correct INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0
                );
                """
            )
            self._conn.commit()

    def keep_study_example(self, topic: str, lemma: str, sentence: str, excerpt: str) -> None:
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO study_examples VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(topic, lemma, sentence) DO UPDATE SET "
                    "excerpt=excluded.excerpt, saved_at=excluded.saved_at",
                    (topic, lemma, sentence, excerpt, time.time()),
                )

    def study_examples(self, topic: str):
        with self._lock:
            return self._conn.execute(
                "SELECT lemma, sentence, excerpt FROM study_examples WHERE topic=? "
                "ORDER BY saved_at DESC",
                (topic,),
            ).fetchall()

    def enqueue_study_sentence(
        self,
        sentence: str,
        focus_surface: str = "",
        focus_lemma: str = "",
        source_name: str = "",
    ) -> int:
        """把遊玩或看番時遇到的難句／想研究變形的句子暫存到「待拆解隊列」，玩完再系統拆解。"""
        clean_sent = (sentence or "").strip()
        if not clean_sent:
            return 0
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO study_queue (sentence, focus_surface, focus_lemma, source_name, status, created_at)
                VALUES (?, ?, ?, ?, 'pending', ?)
                ON CONFLICT(sentence, focus_surface) DO UPDATE SET
                    focus_lemma = CASE WHEN excluded.focus_lemma != '' THEN excluded.focus_lemma ELSE focus_lemma END,
                    source_name = CASE WHEN excluded.source_name != '' THEN excluded.source_name ELSE source_name END,
                    status = 'pending',
                    created_at = excluded.created_at
                """,
                (clean_sent, (focus_surface or "").strip(), (focus_lemma or "").strip(), (source_name or "").strip(), now),
            )
            self._conn.commit()
            row = cur.execute(
                "SELECT id FROM study_queue WHERE sentence = ? AND focus_surface = ?",
                (clean_sent, (focus_surface or "").strip()),
            ).fetchone()
            return int(row["id"]) if row else 0

    def list_study_queue(self, include_done: bool = False, limit: int = 60) -> list[dict[str, Any]]:
        """列出待拆解難句隊列（最新加入優先）。"""
        with self._lock:
            if include_done:
                rows = self._conn.execute(
                    "SELECT id, sentence, focus_surface, focus_lemma, source_name, status, created_at "
                    "FROM study_queue ORDER BY CASE WHEN status='pending' THEN 0 ELSE 1 END, created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, sentence, focus_surface, focus_lemma, source_name, status, created_at "
                    "FROM study_queue WHERE status = 'pending' ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def mark_study_queue_done(self, item_id: int, done: bool = True) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE study_queue SET status = ? WHERE id = ?",
                ("done" if done else "pending", int(item_id)),
            )
            self._conn.commit()

    def remove_study_queue_item(self, item_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM study_queue WHERE id = ?", (int(item_id),))
            self._conn.commit()

    def record_sentence_seen(self, hits: list[GrammarHit], sentence: str, source_name: str = "") -> None:
        """每讀到一句台詞（Galgame / mpv），批次累積對應語法節點並留存真實例句，減少每句磁碟 commit 開銷。"""
        now = time.time()
        with self._lock:
            if self._closed:
                return
            self._pending_sentences += 1
            for h in hits:
                prev = self._pending_grammar.get(h.pattern_id)
                if prev is None:
                    self._pending_grammar[h.pattern_id] = (h.level, 1, sentence, source_name, now)
                else:
                    prev_lvl, prev_cnt, _prev_ex, prev_src, _prev_ts = prev
                    self._pending_grammar[h.pattern_id] = (
                        prev_lvl or h.level,
                        prev_cnt + 1,
                        sentence,
                        source_name or prev_src,
                        now,
                    )
            if (
                self._pending_sentences >= self._flush_batch_size
                or (time.monotonic() - self._last_flush_ts) >= self._flush_interval_sec
            ):
                self._flush_locked()

    def set_grammar_status(self, pattern_id: str, level: str, status: str) -> None:
        now = time.time()
        with self._lock:
            self._flush_locked()
            self._conn.execute(
                """
                INSERT INTO grammar_progress (pattern_id, level, seen_count, status, updated_at)
                VALUES (?, ?, 0, ?, ?)
                ON CONFLICT(pattern_id) DO UPDATE SET status = ?, updated_at = ?
                """,
                (pattern_id, level, status, now, status, now),
            )
            self._conn.commit()

    def get_all_grammar_progress(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            self._flush_locked()
            rows = self._conn.execute("SELECT * FROM grammar_progress").fetchall()
            return {r["pattern_id"]: dict(r) for r in rows}

    def get_sentences_read(self) -> int:
        with self._lock:
            self._flush_locked()
            row = self._conn.execute(
                "SELECT value FROM study_stats WHERE key = 'sentences_read'"
            ).fetchone()
            return int(row["value"]) if row else 0

    def mark_concept_completed(self, concept_key: str, completed: bool = True) -> None:
        """記錄 Amber 六階系統微課的過關狀態（支援通關打勾與取消）。"""
        key = (concept_key or "").strip()
        if not key:
            return
        now = time.time()
        with self._lock:
            if self._closed:
                return
            status = "completed" if completed else "in_progress"
            self._conn.execute(
                """
                INSERT INTO concept_progress (concept_key, status, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(concept_key) DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at
                """,
                (key, status, now),
            )
            self._conn.commit()

    def mark_stage_completed(self, concept_keys: list[str] | tuple[str, ...]) -> None:
        """批次標記整個階段已完成（例如已有五十音基礎者一鍵跳過 Stage 0）。"""
        now = time.time()
        with self._lock:
            if self._closed:
                return
            for raw_k in concept_keys:
                key = (raw_k or "").strip()
                if not key:
                    continue
                self._conn.execute(
                    """
                    INSERT INTO concept_progress (concept_key, status, updated_at)
                    VALUES (?, 'completed', ?)
                    ON CONFLICT(concept_key) DO UPDATE SET status = 'completed', updated_at = excluded.updated_at
                    """,
                    (key, now),
                )
            self._conn.commit()

    def get_completed_concepts(self) -> set[str]:
        with self._lock:
            if self._closed:
                return set()
            rows = self._conn.execute(
                "SELECT concept_key FROM concept_progress WHERE status = 'completed'"
            ).fetchall()
            return {str(r["concept_key"]) for r in rows}

    def record_warmup_attempt(self, concept_key: str, correct: bool) -> None:
        """記錄首頁 3 秒語感熱身的答題次數與答對次數。"""
        key = (concept_key or "").strip()
        if not key:
            return
        now = time.time()
        inc_ok = 1 if correct else 0
        with self._lock:
            if self._closed:
                return
            self._conn.execute(
                """
                INSERT INTO concept_progress (concept_key, status, quiz_attempts, quiz_correct, updated_at)
                VALUES (?, 'in_progress', 1, ?, ?)
                ON CONFLICT(concept_key) DO UPDATE SET
                    quiz_attempts = quiz_attempts + 1,
                    quiz_correct = quiz_correct + ?,
                    updated_at = excluded.updated_at
                """,
                (key, inc_ok, now, inc_ok),
            )
            self._conn.commit()

