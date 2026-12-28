"""AnkiConnect HTTP JSON-RPC 客户端与一键环境初始化引擎。"""

from __future__ import annotations

import base64
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from galgame_anki.core.anki_templates import (
    BACK_TEMPLATE,
    CARD_CSS,
    FRONT_TEMPLATE,
    NOTE_FIELDS,
    NOTE_TYPE_NAME,
    build_model_payload,
)
from galgame_anki.core.pitch_accent import render_pitch_graphs_html

ANKICONNECT_ADDON_CODE = "2055492159"


class AnkiConnectError(RuntimeError):
    """AnkiConnect 呼叫失败或未启动时抛出的明确错误。"""


@dataclass
class AnkiCardPayload:
    target_word: str
    target_reading: str
    pitch_accent: str
    sentence: str
    sentence_furigana: str
    definition_bilingual: str
    definition_monolingual: str
    pitch_graph: str = ""
    sentence_translation: str = ""
    source_game: str = ""
    stage_mode: str = "lv2"
    ai_grammar_notes: str = ""
    related_words_html: str = ""
    audio_bytes: bytes | None = None
    audio_filename: str = ""
    screenshot_bytes: bytes | None = None
    screenshot_filename: str = ""
    tags: list[str] = field(default_factory=list)
    word_usage_html: str = ""


@dataclass
class AnkiInitReport:
    connected: bool
    api_version: int | None = None
    deck_ready: bool = False
    model_ready: bool = False
    model_created: bool = False
    fsrs_enabled: bool | None = None
    known_words_count: int = 0
    messages: list[str] = field(default_factory=list)


class AnkiConnectClient:
    """封装 AnkiConnect v6 常用操作的轻量客户端（共用持久连线池，低延迟、不浪费 socket）。"""

    def __init__(self, url: str = "http://127.0.0.1:8765", timeout: float = 8.0) -> None:
        self.url = url
        self.timeout = timeout
        self._client_lock = threading.Lock()
        self._client: httpx.Client | None = None

    def _get_client(self) -> httpx.Client:
        with self._client_lock:
            if self._client is None or self._client.is_closed:
                local = urlsplit(self.url).hostname in {"localhost", "127.0.0.1", "::1"}
                self._client = httpx.Client(timeout=self.timeout, trust_env=not local)
            return self._client

    def close(self) -> None:
        with self._client_lock:
            if self._client is not None and not self._client.is_closed:
                try:
                    self._client.close()
                except Exception:
                    pass
            self._client = None

    def invoke(self, action: str, **params: Any) -> Any:
        payload = {"action": action, "version": 6, "params": params}
        try:
            client = self._get_client()
            resp = client.post(self.url, json=payload)
            resp.raise_for_status()
            body = resp.json()
        except httpx.HTTPError as exc:
            raise AnkiConnectError(
                f"无法连线至 AnkiConnect ({self.url})。请确认 Anki 已启动且已安装插件 {ANKICONNECT_ADDON_CODE}。"
            ) from exc
        except ValueError as exc:
            raise AnkiConnectError("AnkiConnect 返回非 JSON 资料。") from exc

        if not isinstance(body, dict) or "error" not in body or "result" not in body:
            raise AnkiConnectError("AnkiConnect 返回格式异常。")
        if body["error"] is not None:
            raise AnkiConnectError(str(body["error"]))
        return body["result"]

    def ping(self) -> int:
        """返回 AnkiConnect 版本号，若无法连线则抛出 AnkiConnectError。"""
        return int(self.invoke("version"))

    def ensure_deck(self, deck_name: str) -> None:
        decks = self.invoke("deckNames")
        if deck_name not in decks:
            self.invoke("createDeck", deck=deck_name)

    def ensure_note_type(self, note_type: str = NOTE_TYPE_NAME) -> bool:
        """确保三阶段卡片模板存在；若已存在则自动补齐缺失栏位与最新样式。返回是否新建。"""
        models = self.invoke("modelNames")
        if note_type not in models:
            self.invoke("createModel", **build_model_payload(note_type))
            return True

        # 已存在时，确保所需栏位完整并更新样式与模板
        existing_fields = self.invoke("modelFieldNames", modelName=note_type)
        for field_name in NOTE_FIELDS:
            if field_name not in existing_fields:
                self.invoke("modelFieldAdd", modelName=note_type, fieldName=field_name)

        self.invoke("updateModelStyling", model={"name": note_type, "css": CARD_CSS})
        self.invoke(
            "updateModelTemplates",
            model={
                "name": note_type,
                "templates": {
                    "Galgame 语境卡": {
                        "Front": FRONT_TEMPLATE,
                        "Back": BACK_TEMPLATE,
                    }
                },
            },
        )
        return False

    def _read_local_collection_fsrs(self) -> bool | None:
        """通过 getMediaDirPath 定位本机 collection.anki2，以无锁唯读模式读取真实的 FSRS 开关。"""
        try:
            media_dir = self.invoke("getMediaDirPath")
        except AnkiConnectError:
            return None
        if not media_dir:
            return None

        db_path = Path(str(media_dir)).parent / "collection.anki2"
        if not db_path.exists():
            return None

        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
            # Anki 23.10–26.x (schema 18+)：全域 FSRS 开关存在 config 资料表的 key='fsrs'
            try:
                row = conn.execute("SELECT val FROM config WHERE key = 'fsrs'").fetchone()
                if row is not None and row[0] is not None:
                    raw_val = row[0]
                    if isinstance(raw_val, (bytes, bytearray)):
                        text_val = raw_val.decode("utf-8", errors="ignore").strip().lower()
                    else:
                        text_val = str(raw_val).strip().lower()
                    if text_val == "true":
                        return True
                    if text_val == "false":
                        return False
            except sqlite3.Error:
                pass

            # 旧版相容：检查 col.conf JSON
            try:
                row2 = conn.execute("SELECT conf FROM col").fetchone()
                if row2 and row2[0]:
                    conf = json.loads(row2[0])
                    if isinstance(conf, dict) and "fsrs" in conf:
                        return bool(conf["fsrs"])
            except (sqlite3.Error, ValueError):
                pass
        except sqlite3.Error:
            return None
        finally:
            if conn is not None:
                conn.close()
        return None

    def check_fsrs_status(self, deck_name: str) -> bool | None:
        """检查 Anki 是否已打开 FSRS（相容 Anki 23.10–26.x 全域设置与默认权重）。"""
        # 1. 优先读取本机 Anki collection.anki2 的真实全域 FSRS 设置
        local_fsrs = self._read_local_collection_fsrs()
        if local_fsrs is not None:
            return local_fsrs

        # 2. 若无法读取本机资料库（例如远端 AnkiConnect），再检查 getDeckConfig
        try:
            cfg = self.invoke("getDeckConfig", deck=deck_name)
        except AnkiConnectError:
            return None
        if not isinstance(cfg, dict):
            return None
        if "fsrs" in cfg:
            return bool(cfg["fsrs"])
        # 注意：Anki 默认 FSRS 权重在 getDeckConfig 中会显示为空阵列 []，
        # 因此只在有非空自订权重时确定为 True，空阵列时返回 None 避免误报未启用。
        for key in ("fsrsParams6", "fsrsParams5", "fsrsWeights"):
            if cfg.get(key):
                return True
        return None

    def one_click_initialize(
        self,
        deck_name: str,
        note_type: str = NOTE_TYPE_NAME,
    ) -> AnkiInitReport:
        """一键完成 Anki 环境检查、牌组建立、三阶段模板建立、FSRS 检查与已知词同步。"""
        report = AnkiInitReport(connected=False)
        try:
            ver = self.ping()
        except AnkiConnectError as exc:
            report.messages.append(str(exc))
            return report

        report.connected = True
        report.api_version = ver
        report.messages.append(f"✓ 已连线 AnkiConnect (v{ver})")

        self.ensure_deck(deck_name)
        report.deck_ready = True
        report.messages.append(f"✓ 牌组「{deck_name}」已就绪")

        created = self.ensure_note_type(note_type)
        report.model_ready = True
        report.model_created = created
        if created:
            report.messages.append(f"✓ 已建立三阶段卡片模板「{note_type}」")
        else:
            report.messages.append(f"✓ 已验证并同步卡片模板「{note_type}」")

        fsrs = self.check_fsrs_status(deck_name)
        report.fsrs_enabled = fsrs
        if fsrs is True:
            report.messages.append("✓ FSRS 记忆演算法已启用")
        elif fsrs is False:
            report.messages.append("⚠ 检测到 FSRS 尚未启用：强烈建议在 Anki 牌组选项中打开 FSRS（对应攻略重点）")
        else:
            report.messages.append("ℹ 请确认 Anki 牌组选项中的「FSRS」已打开（原攻略极力推荐防爆仓）")

        known = self.fetch_known_words(deck_name)
        report.known_words_count = len(known)
        report.messages.append(f"✓ 已同步 {len(known)} 个既有学习词汇（用于 1T 句子高亮与防重）")
        return report

    @staticmethod
    def _escape_anki_query(value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"')

    def fetch_known_words(self, deck_name: str | None = None, limit: int = 8000) -> set[str]:
        """从 Anki 牌组同步已建卡的单词，用于 1T (i+1) 未知词判定。"""
        query = f'deck:"{self._escape_anki_query(deck_name)}"' if deck_name else "deck:*"
        try:
            note_ids = self.invoke("findNotes", query=query)
        except AnkiConnectError:
            return set()
        if not note_ids:
            return set()

        note_ids = note_ids[:limit]
        known: set[str] = set()
        # 分批查询避免单次请求过大
        for start in range(0, len(note_ids), 500):
            batch = note_ids[start : start + 500]
            infos = self.invoke("notesInfo", notes=batch)
            for info in infos:
                fields = info.get("fields", {})
                # 支援我们自家模板以及常见 Yomitan / 基础模板栏位名
                for candidate_key in ("TargetWord", "Word", "Expression", "Vocab", "正面", "Front"):
                    val_obj = fields.get(candidate_key)
                    if val_obj and val_obj.get("value"):
                        clean = _strip_html(str(val_obj["value"])).strip()
                        # 收录单词及短语（含英文动词短语如 figure out），排除整句
                        if (
                            clean
                            and len(clean) <= 28
                            and clean.count(" ") <= 3
                            and not any(p in clean for p in ".?!。！？")
                        ):
                            known.add(clean)
                            break
        return known

    def get_today_mined_count(self, deck_name: str) -> int:
        """取得今日在指定牌组已建立的卡片数。"""
        try:
            ids = self.invoke("findNotes", query=f'deck:"{self._escape_anki_query(deck_name)}" added:1')
            return len(ids) if isinstance(ids, list) else 0
        except AnkiConnectError:
            return 0

    def find_duplicates(self, deck_name: str, target_word: str) -> list[int]:
        """检查牌组中是否已存在相同目标词。"""
        escaped_deck = self._escape_anki_query(deck_name)
        escaped = self._escape_anki_query(target_word)
        query = f'deck:"{escaped_deck}" "TargetWord:{escaped}"'
        try:
            ids = self.invoke("findNotes", query=query)
            return list(ids) if isinstance(ids, list) else []
        except AnkiConnectError:
            return []

    def find_sentence_note(self, deck: str, model: str, target: str, sentence: str, source: str) -> dict:
        """旧版只存片名、台词和所点词的位置。三者皆吻合且只有一笔时才允许补卡。"""
        terms = {"deck": deck, "note": model, "TargetWord": target}
        query = " ".join(f'"{field}:{self._escape_anki_query(value)}"' for field, value in terms.items())
        ids = self.invoke("findNotes", query=query)
        matches = []
        for offset in range(0, len(ids), 100):
            for info in self.invoke("notesInfo", notes=ids[offset:offset + 100]):
                fields = {name: field["value"] for name, field in info.get("fields", {}).items()}
                if (info.get("modelName") == model and fields.get("TargetWord") == target
                        and fields.get("SourceGame") == source and fields.get("Sentence") == sentence):
                    matches.append(info)
        if not matches:
            raise AnkiConnectError("找不到片名、台词和所选词都吻合的旧卡。请确认牌组和选取的词。")
        if len(matches) > 1:
            raise AnkiConnectError("有多张卡的片名、台词和词都相同。请在 Anki 浏览器确认要补的是哪张。")
        return matches[0]

    def store_media_bytes(self, filename: str, data: bytes) -> str:
        encoded = base64.b64encode(data).decode("ascii")
        stored = self.invoke("storeMediaFile", filename=filename, data=encoded)
        if not isinstance(stored, str) or not stored.strip():
            raise AnkiConnectError(f"Anki 没有确认收到媒体档 {filename}。")
        return stored

    def add_card(
        self,
        deck_name: str,
        note_type: str,
        card: AnkiCardPayload,
        allow_duplicate: bool = True,
    ) -> int:
        """一键将卡片（含可选语音与截图）写入 Anki，返回 note_id。"""
        audio_field = ""
        if card.audio_bytes and card.audio_filename:
            stored = self.store_media_bytes(card.audio_filename, card.audio_bytes)
            audio_field = f"[sound:{stored}]"

        screenshot_field = ""
        if card.screenshot_bytes and card.screenshot_filename:
            stored = self.store_media_bytes(card.screenshot_filename, card.screenshot_bytes)
            screenshot_field = f'<img src="{stored}">'

        tags = ["galgame-anki", f"stage-{card.stage_mode}"]
        if card.source_game:
            safe_game = re.sub(r"\s+", "_", card.source_game.strip())
            if safe_game:
                tags.append(f"game::{safe_game}")
        for t in card.tags:
            if t and t not in tags:
                tags.append(t)

        pitch_graph_html = card.pitch_graph or render_pitch_graphs_html(
            reading=card.target_reading,
            pitches=card.pitch_accent,
            use_css_colors=True,
        )

        note = {
            "deckName": deck_name,
            "modelName": note_type,
            "fields": {
                "TargetWord": card.target_word,
                "TargetReading": card.target_reading,
                "PitchAccent": card.pitch_accent,
                "PitchGraph": pitch_graph_html,
                "Sentence": card.sentence,
                "SentenceFurigana": card.sentence_furigana,
                "SentenceTranslation": card.sentence_translation,
                "DefinitionBilingual": card.definition_bilingual,
                "DefinitionMonolingual": card.definition_monolingual,
                "SentenceAudio": audio_field,
                "Screenshot": screenshot_field,
                "AIGrammarNotes": card.ai_grammar_notes,
                "RelatedWords": card.related_words_html,
                "SourceGame": card.source_game,
                "StageMode": card.stage_mode,
                "WordUsage": card.word_usage_html,
            },
            "options": {
                "allowDuplicate": allow_duplicate,
                "duplicateScope": "deck",
            },
            "tags": tags,
        }
        note_id = self.invoke("addNote", note=note)
        return int(note_id)

    def update_ai_grammar_notes(self, note_id: int, ai_html: str) -> None:
        """非同步背景完成 AI 拆解后，自动回填至既有的 Anki 卡片。"""
        self.invoke(
            "updateNoteFields",
            note={
                "id": note_id,
                "fields": {"AIGrammarNotes": ai_html},
            },
        )

    def update_note_fields(self, note_id: int, fields: dict[str, str]) -> None:
        """批量更新单张 Anki 卡片的指定字段（完全保留既有 FSRS 复习进度与到期时间）。"""
        if not fields:
            return
        self.invoke("updateNoteFields", note={"id": int(note_id), "fields": fields})

    def deck_names(self) -> list[str]:
        res = self.invoke("deckNames")
        return list(res) if isinstance(res, list) else []

    def find_notes(self, query: str) -> list[int]:
        res = self.invoke("findNotes", query=query)
        return [int(x) for x in res] if isinstance(res, list) else []

    def find_cards(self, query: str) -> list[int]:
        res = self.invoke("findCards", query=query)
        return [int(x) for x in res] if isinstance(res, list) else []

    def notes_info(self, note_ids: list[int]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for start in range(0, len(note_ids), 200):
            batch = [int(x) for x in note_ids[start : start + 200]]
            if not batch:
                continue
            res = self.invoke("notesInfo", notes=batch)
            if isinstance(res, list):
                out.extend(res)
        return out

    def cards_info(self, card_ids: list[int]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for start in range(0, len(card_ids), 200):
            batch = [int(x) for x in card_ids[start : start + 200]]
            if not batch:
                continue
            res = self.invoke("cardsInfo", cards=batch)
            if isinstance(res, list):
                out.extend(res)
        return out

    def change_deck(self, card_ids: list[int], deck_name: str) -> None:
        """无损移动卡片到目标牌组（100% 保留复习记录与 FSRS 间隔）。"""
        ids = [int(c) for c in card_ids if int(c) > 0]
        if not ids:
            return
        self.ensure_deck(deck_name)
        for start in range(0, len(ids), 200):
            self.invoke("changeDeck", cards=ids[start : start + 200], deck=deck_name)

    def delete_decks(self, decks: list[str], *, cards_too: bool = False) -> None:
        clean = [d for d in decks if d]
        if clean:
            self.invoke("deleteDecks", decks=clean, cardsToo=cards_too)

    def delete_notes(self, note_ids: list[int]) -> None:
        """删除刚写入的 Anki 卡片（供「一键直写 → ↩ 撤销」功能使用）。"""
        ids = [int(nid) for nid in note_ids if int(nid) > 0]
        if ids:
            self.invoke("deleteNotes", notes=ids)


def _strip_html(raw: str) -> str:
    txt = html.unescape(re.sub(r"<[^>]+>", "", raw))
    # 清除 Anki 常见振假名格式（如 食べる[たべる] -> 食べる）
    return re.sub(r"\[[^\]]*\]", "", txt)


def _anki_addons_candidates() -> list[Path]:
    return [
        Path.home() / ".local" / "share" / "Anki2" / "addons21",
        Path.home() / ".var" / "app" / "net.ankiweb.Anki" / "data" / "Anki2" / "addons21",
        Path.home() / "AppData" / "Roaming" / "Anki2" / "addons21",
    ]


def detect_local_anki_addons_dir() -> Path | None:
    """检测 Linux / Flatpak / Windows 本机 Anki2 addons21 文件夹路径。"""
    for path in _anki_addons_candidates():
        if (path / ANKICONNECT_ADDON_CODE).exists():
            return path
    for path in _anki_addons_candidates():
        if path.exists():
            return path
    return None


def is_ankiconnect_installed_locally() -> bool:
    return any((p / ANKICONNECT_ADDON_CODE).exists() for p in _anki_addons_candidates())


def detect_anki_launch_command() -> list[str] | None:
    """检测本机 Anki 启动指令（Linux 优先支援 Flatpak net.ankiweb.Anki 与原生 anki）。"""
    if os.name == "nt":
        exe = shutil.which("anki") or shutil.which("anki.exe")
        if exe:
            return [exe]
        local_app = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Anki" / "anki.exe"
        if local_app.exists():
            return [str(local_app)]
        return None

    # Linux: 优先检查实际安装的 Flatpak net.ankiweb.Anki（不看卸载后仍可能残留的 ~/.var/app）
    flatpak = shutil.which("flatpak")
    if flatpak:
        if (
            (Path("/var/lib/flatpak/app/net.ankiweb.Anki")).exists()
            or (Path.home() / ".local" / "share" / "flatpak" / "app" / "net.ankiweb.Anki").exists()
        ):
            return [flatpak, "run", "net.ankiweb.Anki"]
        try:
            res = subprocess.run(
                [flatpak, "info", "net.ankiweb.Anki"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
            if res.returncode == 0:
                return [flatpak, "run", "net.ankiweb.Anki"]
        except (OSError, subprocess.SubprocessError):
            pass

    native = shutil.which("anki")
    if native:
        return [native]
    return None


def launch_anki_background(minimize_on_wayland: bool = True) -> tuple[bool, str]:
    """启动本机 Anki（可选于 KDE Plasma Wayland 背景自动最小化一次，并检测立即失败原因）。"""
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        return False, "测试模式略过自动启动 Anki"

    cmd = detect_anki_launch_command()
    if not cmd:
        return False, "本机未检测到 Anki（请确认已安装 Flatpak 或原生 Anki）"

    if minimize_on_wayland:
        try:
            from galgame_anki.adapters.window_pin import minimize_anki_once_kwin

            minimize_anki_once_kwin(window_ms=18000)
        except Exception:
            pass

    import tempfile

    err_path = Path(tempfile.gettempdir()) / f"galanki_anki_launch_{os.getpid()}.err"
    try:
        with err_path.open("wb") as err_fh:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=err_fh,
                start_new_session=True,
            )
        try:
            rc = proc.wait(timeout=0.35)
        except subprocess.TimeoutExpired:
            rc = None
        if rc is not None and rc != 0:
            err_txt = ""
            try:
                err_txt = err_path.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-1]
            except Exception:
                err_txt = f"exit={rc}"
            return False, f"启动 Anki 失败：{err_txt or f'exit={rc}'}"
        if minimize_on_wayland:
            return True, f"已于背景启动 Anki（{' '.join(cmd)}）并自动最小化"
        return True, f"已启动 Anki（{' '.join(cmd)}）"
    except OSError as exc:
        return False, f"启动 Anki 失败：{exc}"
