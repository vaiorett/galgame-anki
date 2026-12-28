"""mpv 视频播放器字幕与时间轴原声即时桥接器（完整支援 Flatpak io.mpv.Mpv 与系统原生 mpv）。

功能：
1. 自动检测系统原生 `mpv` 与 Flatpak `io.mpv.Mpv`（无需重复安装系统套件）。
2. 自动将 `input-ipc-server=/tmp/galanki-mpv.sock` 写入对应的 `mpv.conf`
   （Flatpak 为 `~/.var/app/io.mpv.Mpv/config/mpv/mpv.conf`，原生为 `~/.config/mpv/mpv.conf`）。
3. 即时监听 `sub-text`、`sub-start`、`sub-end`、`path`、`media-title`，并支援通过 IPC 一键隐藏 mpv 原生字幕，
   让 GalAnki 覆盖层直接取代原字幕（绝不看两份字幕）！
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import stat
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

FLATPAK_MPV_APP_ID = "io.mpv.Mpv"
DEFAULT_MPV_SOCKET = "/tmp/galanki-mpv.sock"
DEFAULT_MPV_SOCKETS = (DEFAULT_MPV_SOCKET, "/tmp/mpvsocket")


@dataclass(frozen=True)
class _SocketEndpoint:
    path: str
    device: int
    inode: int
    modified_ns: int


@dataclass
class MpvSubtitleEvent:
    text: str
    media_title: str = ""
    video_path: str = ""
    sub_start: float | None = None
    sub_end: float | None = None
    audio_stream_index: int | None = None
    external_audio_path: str = ""
    chinese_subtitle: str = ""
    japanese_subtitle: str = ""


# 同一个 mpv 指令读取整组属性，避免 sub-text 比 sub-start/sub-end 先抵达。
_SNAPSHOT_PROPERTIES = ("sub-start", "sub-end", "path", "working-directory", "media-title",
                        "current-tracks/audio/ff-index", "current-tracks/audio/external-filename",
                        "current-tracks/sub2/lang", "secondary-sub-start", "secondary-sub-end",
                        "secondary-sub-text", "sub-text")
_SNAPSHOT_FORMAT = "\x1f".join("${=" + name + ":}" for name in _SNAPSHOT_PROPERTIES)


_ASS_TAG_RE = re.compile(r"\{\\[^}]*\}")
_HTML_SUB_TAG_RE = re.compile(r"</?(?:i|b|u|s|font|ruby|rt|span|div|br)\b[^>]*>", re.IGNORECASE)
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def _clean_mpv_subtitle_text(raw: str) -> str:
    """净化 mpv ASS/SRT/HTML 字幕标记（如 <i>...</i>、{\\an8}、\\N），保留干净台词。"""
    if not raw:
        return ""
    s = _ASS_TAG_RE.sub("", raw)
    s = _HTML_SUB_TAG_RE.sub(" ", s)
    s = s.replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")
    # 合并每行多余空格并压缩多行为干净单/双行
    lines = [_MULTI_SPACE_RE.sub(" ", ln).strip() for ln in s.splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines:
        return ""
    # 英文双行字幕以空格拼接避免单词黏连；日语多行保留自然衔接
    joined = " ".join(lines) if all(ch.isascii() or ch in "’‘“”—–…" for ch in "".join(lines)) else "\n".join(lines)
    return _MULTI_SPACE_RE.sub(" ", joined).strip()


def _subtitle_snapshot(value: str) -> MpvSubtitleEvent | None:
    fields = value.split("\x1f", len(_SNAPSHOT_PROPERTIES) - 1)
    if len(fields) != len(_SNAPSHOT_PROPERTIES):
        return None
    start, end, path, cwd, title, index, external, lang, sub2_start, sub2_end, translation, text = fields
    clean_text = _clean_mpv_subtitle_text(text)
    if not clean_text:
        return None
    if path and cwd and "://" not in path:
        path = str(Path(cwd) / path)
    def seconds(raw: str) -> float | None:
        try:
            return float(raw)
        except ValueError:
            return None
    event = MpvSubtitleEvent(clean_text, title, path, seconds(start), seconds(end))
    event.audio_stream_index = int(index) if index.isdigit() else None
    if external:
        if "://" in external or Path(external).is_absolute():
            event.external_audio_path = external
        elif cwd:
            event.external_audio_path = str(Path(cwd) / external)
        else:
            event.external_audio_path = external
    sub2_code = lang.lower().split("-")[0]
    if sub2_code in {"zh", "chi", "zho", "cmn", "chs", "cht", "ja", "jpn", "jp"}:
        other_start, other_end = seconds(sub2_start), seconds(sub2_end)
        if None not in (event.sub_start, event.sub_end, other_start, other_end):
            if abs(other_start - event.sub_start) <= 0.35 and abs(other_end - event.sub_end) <= 0.35:
                clean_sub2 = _clean_mpv_subtitle_text(translation)
                if sub2_code in {"ja", "jpn", "jp"}:
                    event.japanese_subtitle = clean_sub2
                else:
                    event.chinese_subtitle = clean_sub2
    return event


def _is_flatpak_mpv_installed() -> bool:
    """快速无阻塞检测系统或使用者目录是否已安装 Flatpak 版 io.mpv.Mpv（排除已卸载残留设置目录）。"""
    if shutil.which("flatpak") is None:
        return False
    # 1. 快速文件系统检查（仅查实际安装路径，不看卸载后仍残留的 ~/.var/app）
    candidates = (
        Path("/var/lib/flatpak/app") / FLATPAK_MPV_APP_ID,
        Path.home() / ".local" / "share" / "flatpak" / "app" / FLATPAK_MPV_APP_ID,
    )
    if any(p.exists() for p in candidates):
        return True
    # 2. 备援：查询 flatpak info
    try:
        res = subprocess.run(
            ["flatpak", "info", FLATPAK_MPV_APP_ID],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detect_mpv_backend() -> dict[str, Any]:
    """检测本机可用的 mpv 执行环境（支援系统原生 mpv 与 Flatpak io.mpv.Mpv）。"""
    native_bin = shutil.which("mpv")
    has_flatpak = _is_flatpak_mpv_installed()

    if native_bin:
        cfg_paths = [Path.home() / ".config" / "mpv" / "mpv.conf"]
        if has_flatpak:
            cfg_paths.append(Path.home() / ".var" / "app" / FLATPAK_MPV_APP_ID / "config" / "mpv" / "mpv.conf")
        return {
            "installed": True,
            "mode": "native",
            "label": "系统原生 mpv" + ("（同时检测到 Flatpak io.mpv.Mpv）" if has_flatpak else ""),
            "cmd": [native_bin],
            "config_paths": cfg_paths,
        }

    if has_flatpak:
        return {
            "installed": True,
            "mode": "flatpak",
            "label": f"Flatpak mpv ({FLATPAK_MPV_APP_ID})",
            "cmd": ["flatpak", "run", FLATPAK_MPV_APP_ID],
            "config_paths": [
                Path.home() / ".var" / "app" / FLATPAK_MPV_APP_ID / "config" / "mpv" / "mpv.conf",
                Path.home() / ".config" / "mpv" / "mpv.conf",
            ],
        }

    return {
        "installed": False,
        "mode": "none",
        "label": "尚未检测到 mpv",
        "cmd": [],
        "config_paths": [Path.home() / ".config" / "mpv" / "mpv.conf"],
    }


def is_mpv_installed() -> bool:
    return bool(detect_mpv_backend()["installed"])


_SOCKET_DISCOVERY_CACHE: tuple[tuple[tuple[str, int], ...], list[str]] | None = None


def _conf_has_hwdec(cfg_file: Path) -> bool:
    if not cfg_file.exists():
        return False
    try:
        for ln in cfg_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = ln.strip()
            if s.startswith("[") and s.endswith("]") and len(s) >= 3:
                break
            if s.startswith("hwdec=") or s == "no-hwdec":
                return True
    except OSError:
        return False
    return False


def discover_configured_mpv_sockets() -> list[str]:
    """从原生与 Flatpak mpv.conf 自动读取既有 input-ipc-server 路径，搭配默认 Socket 清单（带 mtime 快取）。"""
    global _SOCKET_DISCOVERY_CACHE
    conf_files = (
        Path.home() / ".var" / "app" / FLATPAK_MPV_APP_ID / "config" / "mpv" / "mpv.conf",
        Path.home() / ".config" / "mpv" / "mpv.conf",
    )
    sig_items: list[tuple[str, int]] = []
    for cf in conf_files:
        try:
            sig_items.append((str(cf), cf.stat().st_mtime_ns))
        except OSError:
            sig_items.append((str(cf), -1))
    sig = tuple(sig_items)
    cached = _SOCKET_DISCOVERY_CACHE
    if cached is not None and cached[0] == sig:
        return list(cached[1])

    sockets: list[str] = list(DEFAULT_MPV_SOCKETS)
    for cf, mtime in sig:
        if mtime < 0:
            continue
        try:
            for ln in Path(cf).read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = ln.strip()
                if stripped.startswith("input-ipc-server="):
                    val = stripped.split("=", 1)[1].strip().strip("\"'")
                    if val and val not in sockets:
                        sockets.insert(0, val)
        except OSError:
            pass
    _SOCKET_DISCOVERY_CACHE = (sig, list(sockets))
    return sockets


def _patch_single_mpv_conf(
    cfg_file: Path,
    socket_path: str,
    hide_native_sub: bool = False,
    enable_hwdec: bool = True,
) -> Path:
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    existing = cfg_file.read_text(encoding="utf-8", errors="ignore") if cfg_file.exists() else ""
    lines = existing.splitlines()
    # 仅在全域区段（第一个 [profile] 之前）视为全域生效
    first_section_idx = -1
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("[") and s.endswith("]") and len(s) >= 3:
            first_section_idx = idx
            break

    global_end = first_section_idx if first_section_idx >= 0 else len(lines)
    global_raw = lines[:global_end]
    tail_raw = lines[global_end:]

    # 当 hide_native_sub=False（安全默认）时，主动清理全域区段残留的 sub-visibility=no，
    # 避免单独打开 mpv（未开 GalAnki）时完全看不到字幕、切换字幕也没反应。
    cleaned_global: list[str] = []
    removed_sub_vis = False
    for ln in global_raw:
        s = ln.strip()
        if not hide_native_sub and s.replace(" ", "") in ("sub-visibility=no", "sub-visibility=false", "no-sub-visibility"):
            removed_sub_vis = True
            continue
        cleaned_global.append(ln)

    global_stripped = [ln.strip() for ln in cleaned_global]
    has_ipc = any(s.startswith("input-ipc-server=") for s in global_stripped)
    has_sub_vis = any(s.startswith("sub-visibility=") for s in global_stripped)
    has_hwdec = any(s.startswith("hwdec=") or s == "no-hwdec" for s in global_stripped)

    additions: list[str] = []
    if not has_ipc:
        additions.append(f"input-ipc-server={socket_path}")
    if enable_hwdec and not has_hwdec:
        # 启用安全 GPU 硬件解码（VA-API / NVDEC），避免 4K HEVC-10bit 软解拉满 CPU 与风扇噪音；不支援时自动回退软解
        additions.append("hwdec=auto-safe")
    if hide_native_sub and not has_sub_vis:
        additions.append("sub-visibility=no")

    if additions or removed_sub_vis:
        before = "\n".join(cleaned_global).rstrip()
        after = "\n".join(tail_raw)
        if additions:
            block = "# GalAnki 字幕自动连线与硬解省电设置\n" + "\n".join(additions)
            if first_section_idx >= 0:
                new_text = (f"{before}\n\n{block}\n\n{after}\n" if before else f"{block}\n\n{after}\n")
            else:
                new_text = (f"{before}\n{block}\n" if before else f"{block}\n")
        else:
            if first_section_idx >= 0:
                new_text = (f"{before}\n\n{after}\n" if before else f"{after}\n")
            else:
                new_text = f"{before}\n" if before else ""
        cfg_file.write_text(new_text, encoding="utf-8")
    return cfg_file


def install_mpv_ipc_config(
    socket_path: str = DEFAULT_MPV_SOCKET,
    hide_native_sub: bool = False,
    enable_hwdec: bool = True,
) -> list[Path]:
    """一键为系统原生 mpv 与 Flatpak io.mpv.Mpv 写入 input-ipc-server 与安全硬解（并清理残留的 sub-visibility=no）。"""
    global _SOCKET_DISCOVERY_CACHE
    info = detect_mpv_backend()
    written: list[Path] = []
    for cfg_file in info["config_paths"]:
        written.append(
            _patch_single_mpv_conf(
                cfg_file,
                socket_path,
                hide_native_sub=hide_native_sub,
                enable_hwdec=enable_hwdec,
            )
        )
    _SOCKET_DISCOVERY_CACHE = None
    return written


def launch_mpv_video(
    video_path: Path,
    socket_path: str = DEFAULT_MPV_SOCKET,
    hide_native_sub: bool = False,
) -> int:
    """以 IPC 模式一键通过原生 mpv 或 Flatpak io.mpv.Mpv 打开视频档（默认保留原字幕，改由覆盖层打开时动态隐藏）。"""
    info = detect_mpv_backend()
    if not info["installed"] or not info["cmd"]:
        raise FileNotFoundError(
            "系统尚未安装 mpv（可安装 Flatpak io.mpv.Mpv 或执行 sudo dnf install mpv）。"
        )
    if not video_path.exists():
        raise FileNotFoundError(f"找不到视频档：{video_path}")

    cmd = list(info["cmd"]) + [f"--input-ipc-server={socket_path}"]
    if not any(_conf_has_hwdec(p) for p in info.get("config_paths", [])):
        cmd.append("--hwdec=auto-safe")
    if hide_native_sub:
        cmd.append("--sub-visibility=no")
    cmd.append(str(video_path))

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return proc.pid


def parse_mpv_ipc_message(
    msg: dict,
    state: dict[str, object],
) -> MpvSubtitleEvent | None:
    """解析单笔 mpv JSON IPC 属性变更事件；仅在字幕实质变化时返回 MpvSubtitleEvent。"""
    if msg.get("event") != "property-change":
        return None
    name = msg.get("name")
    data = msg.get("data")

    if name == "media-title":
        state["media_title"] = str(data or "")
        return None
    if name == "path":
        state["video_path"] = str(data or "")
        return None
    if name == "sub-start":
        state["sub_start"] = float(data) if isinstance(data, (int, float)) else None
        return None
    if name == "sub-end":
        state["sub_end"] = float(data) if isinstance(data, (int, float)) else None
        return None
    if name == "pause":
        state["paused"] = bool(data)
        return None
    if name == "speed":
        if isinstance(data, (int, float)):
            state["speed"] = float(data)
        return None
    if name == "sub-text":
        text = _clean_mpv_subtitle_text(str(data or ""))
        if not text:
            if state.get("sub_active"):
                state["sub_active"] = False
                state["sub_just_cleared"] = True
            return None
        state["sub_active"] = True
        state["sub_just_cleared"] = False
        if text == state.get("last_sub"):
            return None
        state["last_sub"] = text
        return MpvSubtitleEvent(
            text=text,
            media_title=str(state.get("media_title") or ""),
            video_path=str(state.get("video_path") or ""),
            sub_start=state.get("sub_start") if isinstance(state.get("sub_start"), float) else None,
            sub_end=state.get("sub_end") if isinstance(state.get("sub_end"), float) else None,
        )
    return None


class MpvSubtitleBridge(QObject):
    """背景自动探索并监听原生／Flatpak mpv IPC Socket 的跨线程字幕与沉浸控制桥接器。"""

    navigation_failed = Signal(str)
    loop_changed = Signal(bool)
    subtitle_received = Signal(object)            # MpvSubtitleEvent
    media_title_changed = Signal(str)
    connection_changed = Signal(bool, str)        # (connected, status_msg)
    native_sub_visibility_changed = Signal(bool)  # live mpv sub-visibility
    subtitle_track_image_changed = Signal(bool)   # True when active track is PGS/VobSub bitmap
    target_info_changed = Signal(int, str)        # (mpv_pid, media_title) for KWin target tracking

    def __init__(
        self,
        socket_paths: tuple[str, ...] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._explicit_sockets = socket_paths
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._connected = False
        self._active_sock: socket.socket | None = None
        self._sock_lock = threading.Lock()
        self._hid_native_sub: bool = False
        self._native_sub_visible: bool | None = None
        self._sub_is_image: bool = False
        self._mpv_pid: int = 0
        self._media_title: str = ""

        # AJATT mpv 进阶沉浸状态（sub-transition 无字幕自动倍速 ＋ 句尾自动暂停 ＋ 单键重播）
        self._auto_speedup: bool = False
        self._fast_speed: float = 2.0
        self._normal_speed: float = 1.0
        self._auto_pause_sub_end: bool = False
        self._sped_up: bool = False
        self._speed_timer: threading.Timer | None = None
        self._last_sub_start: float | None = None
        self._last_sub_end: float | None = None
        self._paused: bool = False
        self._sentence_loop = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def hid_native_subtitle(self) -> bool:
        return self._hid_native_sub

    @property
    def native_subtitle_visible(self) -> bool | None:
        return self._native_sub_visible

    @property
    def is_image_subtitle_track(self) -> bool:
        return self._sub_is_image

    @property
    def mpv_pid(self) -> int:
        return self._mpv_pid

    @property
    def media_title(self) -> str:
        return self._media_title

    def send_ipc_command(self, command: list[Any], request_id: int = 0) -> bool:
        """通过 JSON IPC 向执行中的 mpv 传送控制指令。"""
        raw = (json.dumps({"command": command, "request_id": request_id}) + "\n").encode("utf-8")
        with self._sock_lock:
            sock = self._active_sock
            if sock is None:
                return False
            try:
                sock.sendall(raw)
                return True
            except OSError:
                return False

    def set_native_subtitle_visible(self, visible: bool) -> bool:
        """通过 IPC 即时切换 mpv 原生字幕显示/隐藏（仅在覆盖层打开时隐藏，离开必恢复）。"""
        want = bool(visible)
        ok = self.send_ipc_command(["set_property", "sub-visibility", want])
        if ok:
            self._hid_native_sub = not want
            self._native_sub_visible = want
        return ok

    def restore_native_subtitle_if_hidden(self) -> bool:
        """若本桥接器曾隐藏 mpv 原字幕，立即通过 IPC 恢复显示（防止单独留着 mpv 时无字幕）。"""
        if not self._hid_native_sub:
            return False
        ok = self.send_ipc_command(["set_property", "sub-visibility", True])
        self._hid_native_sub = False
        if ok:
            self._native_sub_visible = True
        return ok

    def set_speed(self, speed: float) -> bool:
        clamped = max(0.5, min(4.0, float(speed)))
        return self.send_ipc_command(["set_property", "speed", clamped])

    def set_pause(self, paused: bool) -> bool:
        return self.send_ipc_command(["set_property", "pause", bool(paused)])

    def toggle_pause(self) -> bool:
        return self.send_ipc_command(["cycle", "pause"])

    def step_subtitle(self, offset: int) -> bool:
        self.stop_sentence_loop()
        self._cancel_speed_timer()
        if self._sped_up:
            self.set_speed(self._normal_speed)
            self._sped_up = False
        return self.send_ipc_command(["sub-seek", offset], request_id=91)

    def stop_sentence_loop(self) -> None:
        if self._sentence_loop:
            self.send_ipc_command(["set_property", "ab-loop-b", "no"])
            self.send_ipc_command(["set_property", "ab-loop-a", "no"])
            self._sentence_loop = False
            try:
                self.loop_changed.emit(False)
            except RuntimeError:
                pass

    def loop_subtitle(self, start: float, end: float) -> bool:
        if start < 0 or end <= start or not self._connected:
            return False
        self._cancel_speed_timer()
        self._sentence_loop = True
        if (self.send_ipc_command(["set_property", "ab-loop-a", start])
                and self.send_ipc_command(["set_property", "ab-loop-b", end])
                and self.replay_current_subtitle(start)):
            self.loop_changed.emit(True)
            return True
        self.stop_sentence_loop()
        return False

    def seek_to(self, sec: float) -> bool:
        return self.send_ipc_command(["seek", max(0.0, float(sec)), "absolute", "exact"])

    def replay_current_subtitle(self, sub_start: float | None = None) -> bool:
        """单键跳回目前字幕开头并恢复正常倍速重听一次（类似 mpvacious 重播）。"""
        target = sub_start if sub_start is not None else self._last_sub_start
        if target is None:
            return False
        self._cancel_speed_timer()
        if self._sped_up:
            self.set_speed(self._normal_speed)
            self._sped_up = False
        ok = self.seek_to(max(0.0, target - 0.05))
        if ok:
            self.set_pause(False)
        return ok

    def configure_immersion(
        self,
        auto_speedup: bool,
        fast_speed: float = 2.0,
        auto_pause_sub_end: bool = False,
    ) -> None:
        """即时更新无字幕倍速快进（sub-transition）与句尾自动暂停设置。"""
        self._auto_speedup = bool(auto_speedup)
        self._fast_speed = max(1.2, min(4.0, float(fast_speed)))
        self._auto_pause_sub_end = bool(auto_pause_sub_end)
        if not self._auto_speedup:
            self._cancel_speed_timer()
            if self._sped_up:
                self.set_speed(self._normal_speed)
                self._sped_up = False

    def _cancel_speed_timer(self) -> None:
        t = self._speed_timer
        self._speed_timer = None
        if t is not None:
            t.cancel()

    def _on_sub_active(self, sub_start: float | None, sub_end: float | None) -> None:
        self._cancel_speed_timer()
        if sub_start is not None:
            self._last_sub_start = sub_start
        if sub_end is not None:
            self._last_sub_end = sub_end
        if self._sped_up:
            self.set_speed(self._normal_speed)
            self._sped_up = False

    def _on_sub_cleared(self) -> None:
        if self._sentence_loop:
            return
        if self._auto_pause_sub_end and not self._paused:
            self._cancel_speed_timer()
            self.set_pause(True)
            return
        if self._auto_speedup and not self._paused:
            self._cancel_speed_timer()

            def _engage_fast() -> None:
                if self._auto_speedup and self._connected and not self._paused:
                    if self.set_speed(self._fast_speed):
                        self._sped_up = True

            t = threading.Timer(0.35, _engage_fast)
            t.daemon = True
            self._speed_timer = t
            t.start()

    def start(self) -> None:
        if os.name == "nt":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.stop_sentence_loop()
        self._cancel_speed_timer()
        if self._sped_up and self._connected:
            self.set_speed(self._normal_speed)
            self._sped_up = False
        self.restore_native_subtitle_if_hidden()
        self._stop_event.set()
        with self._sock_lock:
            sock = self._active_sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _loop(self) -> None:
        session = None
        while not self._stop_event.is_set():
            if session is None:
                session = self._connect_newest()
            if session is None:
                self._stop_event.wait(1.5)
            else:
                session = self._run_session(*session)
        if session is not None:
            session[0].close()

    def _connect_newest(self, current: _SocketEndpoint | None = None) -> tuple[socket.socket, _SocketEndpoint] | None:
        paths = self._explicit_sockets if self._explicit_sockets is not None else discover_configured_mpv_sockets()
        candidates = []
        for path in paths:
            try:
                info = Path(path).stat()
            except OSError:
                continue
            if stat.S_ISSOCK(info.st_mode):
                candidates.append(_SocketEndpoint(path, info.st_dev, info.st_ino, info.st_mtime_ns))
        for endpoint in sorted(candidates, key=lambda e: e.modified_ns, reverse=True):
            if current and (endpoint == current or endpoint.modified_ns < current.modified_ns):
                break
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            except OSError:
                continue
            try:
                sock.settimeout(2.0)
                sock.connect(endpoint.path)
            except OSError:
                sock.close()
                continue
            return sock, endpoint
        return None

    def _run_session(self, sock: socket.socket, endpoint: _SocketEndpoint) -> tuple[socket.socket, _SocketEndpoint] | None:
        with self._sock_lock:
            self._active_sock = sock
        self._last_sub_start = self._last_sub_end = None
        self._paused = False
        self._hid_native_sub = False
        self._native_sub_visible = None
        self._sub_is_image = False
        self._mpv_pid = 0
        self._media_title = ""
        self._connected = True
        try:
            self.connection_changed.emit(True, "mpv 已连线")
        except RuntimeError:
            pass

        observe_cmds = [
            {"command": ["observe_property", 1, "sub-text"]},
            {"command": ["observe_property", 2, "media-title"]},
            {"command": ["observe_property", 3, "path"]},
            {"command": ["observe_property", 4, "sub-start"]},
            {"command": ["observe_property", 5, "sub-end"]},
            {"command": ["observe_property", 6, "pause"]},
            {"command": ["observe_property", 7, "speed"]},
            {"command": ["observe_property", 8, "aid"]},
            {"command": ["observe_property", 9, "sid"]},
            {"command": ["observe_property", 10, "current-tracks/sub/image"]},
            {"command": ["observe_property", 11, "sub-visibility"]},
            {"command": ["get_property", "pid"], "request_id": 12},
        ]
        state: dict[str, object] = {}
        active_text = pending_text = ""
        last_event = None
        snapshot_id = 100
        buf = b""
        next_check = time.monotonic() + 1.0
        switching_to_replacement = False
        try:
            for cmd in observe_cmds:
                sock.sendall((json.dumps(cmd) + "\n").encode("utf-8"))

            while not self._stop_event.is_set():
                if time.monotonic() >= next_check:
                    # 新播放器可重建同名 socket，旧连线仍然能持续收资料；切换前先恢复旧播放器原字幕。
                    replacement = self._connect_newest(endpoint)
                    if replacement is not None:
                        self.stop_sentence_loop()
                        if self._sped_up:
                            self.set_speed(self._normal_speed)
                        self.restore_native_subtitle_if_hidden()
                        switching_to_replacement = True
                        return replacement
                    next_check = time.monotonic() + 2.5
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw_line, buf = buf.split(b"\n", 1)
                    if not raw_line.strip():
                        continue
                    try:
                        msg = json.loads(raw_line.decode("utf-8", errors="ignore"))
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict):
                        if msg.get("request_id") == 12:
                            raw_pid = msg.get("data")
                            if isinstance(raw_pid, int) and raw_pid > 2:
                                self._mpv_pid = raw_pid
                                try:
                                    self.target_info_changed.emit(self._mpv_pid, self._media_title)
                                except RuntimeError:
                                    break
                            continue
                        if msg.get("event") == "property-change" and msg.get("name") == "media-title":
                            self._media_title = str(msg.get("data") or "")
                            self.media_title_changed.emit(self._media_title)
                            try:
                                self.target_info_changed.emit(self._mpv_pid, self._media_title)
                            except RuntimeError:
                                break
                        if msg.get("event") == "property-change" and msg.get("name") == "sub-visibility":
                            vis = msg.get("data")
                            if isinstance(vis, bool):
                                self._native_sub_visible = vis
                                if vis:
                                    self._hid_native_sub = False
                                try:
                                    self.native_sub_visibility_changed.emit(vis)
                                except RuntimeError:
                                    break
                            continue
                        if msg.get("event") == "property-change" and msg.get("name") == "current-tracks/sub/image":
                            is_img = bool(msg.get("data"))
                            if is_img != self._sub_is_image:
                                self._sub_is_image = is_img
                                if is_img:
                                    # 图片字幕（PGS/VobSub）无法以纯文字覆盖层显示，立即恢复 mpv 原字幕
                                    self.restore_native_subtitle_if_hidden()
                                try:
                                    self.subtitle_track_image_changed.emit(is_img)
                                except RuntimeError:
                                    break
                            continue
                        if msg.get("event") == "property-change" and msg.get("name") == "sid":
                            state.pop("last_sub", None)
                            last_event = None
                            continue
                        if msg.get("request_id") == 91:
                            if msg.get("error") == "success":
                                self.set_pause(False)
                            else:
                                try:
                                    self.navigation_failed.emit("mpv 在这个位置找不到可跳转的字幕。")
                                except RuntimeError:
                                    break
                            continue
                        if msg.get("event") in ("start-file", "end-file"):
                            self.stop_sentence_loop()
                            self._last_sub_start = self._last_sub_end = None
                            self._sub_is_image = False
                            active_text = pending_text = ""
                            last_event = None
                            state.pop("last_sub", None)
                            state.pop("last_sub_start", None)
                            state.pop("sub_start", None)
                            state.pop("sub_end", None)
                            state["sub_active"] = False
                            continue
                        if msg.get("event") == "property-change" and msg.get("name") in ("sub-text", "aid", "sub-start"):
                            if msg["name"] == "sub-text":
                                active_text = _clean_mpv_subtitle_text(str(msg.get("data") or ""))
                            elif msg["name"] == "sub-start":
                                raw_start = msg.get("data")
                                new_start = float(raw_start) if isinstance(raw_start, (int, float)) else None
                                state["sub_start"] = new_start
                                if (
                                    (pending_text and pending_text == active_text)
                                    or (
                                        last_event is not None
                                        and last_event.text == active_text
                                        and new_start == last_event.sub_start
                                    )
                                ):
                                    continue
                            pending_text = active_text
                            if pending_text:
                                snapshot_id += 1
                                request = {"command": ["expand-text", _SNAPSHOT_FORMAT], "request_id": snapshot_id}
                                try:
                                    with self._sock_lock:
                                        sock.sendall((json.dumps(request) + "\n").encode())
                                except OSError:
                                    return
                                state["sub_active"] = True
                                continue
                        if msg.get("request_id") == snapshot_id and pending_text:
                            ev = _subtitle_snapshot(str(msg.get("data") or ""))
                            if ev is None:
                                ev = MpvSubtitleEvent(pending_text, str(state.get("media_title") or ""),
                                                      str(state.get("video_path") or ""))
                            if ev.text != pending_text:
                                continue
                            pending_text = ""
                            if ev == last_event:
                                continue
                            state["last_sub"] = ev.text
                            last_event = ev
                        else:
                            ev = parse_mpv_ipc_message(msg, state)
                        self._paused = bool(state.get("paused", False))
                        if not self._sped_up and isinstance(state.get("speed"), float):
                            spd = float(state["speed"])
                            if 0.5 <= spd <= 4.0:
                                self._normal_speed = spd
                        if ev is not None:
                            self._on_sub_active(ev.sub_start, ev.sub_end)
                            try:
                                self.subtitle_received.emit(ev)
                            except RuntimeError:
                                break
                        elif state.pop("sub_just_cleared", False):
                            self._on_sub_cleared()
        except OSError:
            pass
        finally:
            self._cancel_speed_timer()
            self._sped_up = False
            self._sentence_loop = False
            self._hid_native_sub = False
            self._native_sub_visible = None
            self._sub_is_image = False
            try:
                self.loop_changed.emit(False)
            except RuntimeError:
                pass
            with self._sock_lock:
                self._active_sock = None
            try:
                sock.close()
            except OSError:
                pass
            if not switching_to_replacement:
                self._connected = False
                self._mpv_pid = 0
                self._media_title = ""
                try:
                    self.connection_changed.emit(False, "mpv 未连线")
                except RuntimeError:
                    pass
