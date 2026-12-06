"""mpv 影片播放器字幕與時間軸原聲即時橋接器（完整支援 Flatpak io.mpv.Mpv 與系統原生 mpv）。

功能：
1. 自動偵測系統原生 `mpv` 與 Flatpak `io.mpv.Mpv`（無需重複安裝系統套件）。
2. 自動將 `input-ipc-server=/tmp/galanki-mpv.sock` 寫入對應的 `mpv.conf`
   （Flatpak 為 `~/.var/app/io.mpv.Mpv/config/mpv/mpv.conf`，原生為 `~/.config/mpv/mpv.conf`）。
3. 即時監聽 `sub-text`、`sub-start`、`sub-end`、`path`、`media-title`，並支援透過 IPC 一鍵隱藏 mpv 原生字幕，
   讓 GalAnki 覆蓋層直接取代原字幕（絕不看兩份字幕）！
"""

from __future__ import annotations

import json
import os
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


# 同一個 mpv 指令讀取整組屬性，避免 sub-text 比 sub-start/sub-end 先抵達。
_SNAPSHOT_PROPERTIES = ("sub-start", "sub-end", "path", "working-directory", "media-title",
                        "current-tracks/audio/ff-index", "current-tracks/audio/external-filename",
                        "current-tracks/sub2/lang", "secondary-sub-start", "secondary-sub-end",
                        "secondary-sub-text", "sub-text")
_SNAPSHOT_FORMAT = "\x1f".join("${=" + name + ":}" for name in _SNAPSHOT_PROPERTIES)


def _subtitle_snapshot(value: str) -> MpvSubtitleEvent | None:
    fields = value.split("\x1f", len(_SNAPSHOT_PROPERTIES) - 1)
    if len(fields) != len(_SNAPSHOT_PROPERTIES):
        return None
    start, end, path, cwd, title, index, external, lang, sub2_start, sub2_end, translation, text = fields
    if not text.strip():
        return None
    if path and cwd and "://" not in path:
        path = str(Path(cwd) / path)
    def seconds(raw: str) -> float | None:
        try:
            return float(raw)
        except ValueError:
            return None
    event = MpvSubtitleEvent(text.strip(), title, path, seconds(start), seconds(end))
    event.audio_stream_index = int(index) if index.isdigit() else None
    if external:
        if "://" in external or Path(external).is_absolute():
            event.external_audio_path = external
        elif cwd:
            event.external_audio_path = str(Path(cwd) / external)
        else:
            event.external_audio_path = external
    if lang.lower().split("-")[0] in {"zh", "chi", "zho", "cmn", "chs", "cht"}:
        other_start, other_end = seconds(sub2_start), seconds(sub2_end)
        if None not in (event.sub_start, event.sub_end, other_start, other_end):
            if abs(other_start - event.sub_start) <= 0.35 and abs(other_end - event.sub_end) <= 0.35:
                event.chinese_subtitle = translation.strip()
    return event


def _is_flatpak_mpv_installed() -> bool:
    """快速無阻塞偵測系統或使用者目錄是否已安裝 Flatpak 版 io.mpv.Mpv（排除已卸載殘留設定目錄）。"""
    if shutil.which("flatpak") is None:
        return False
    # 1. 快速檔案系統檢查（僅查實際安裝路徑，不看卸載後仍殘留的 ~/.var/app）
    candidates = (
        Path("/var/lib/flatpak/app") / FLATPAK_MPV_APP_ID,
        Path.home() / ".local" / "share" / "flatpak" / "app" / FLATPAK_MPV_APP_ID,
    )
    if any(p.exists() for p in candidates):
        return True
    # 2. 備援：查詢 flatpak info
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
    """偵測本機可用的 mpv 執行環境（支援系統原生 mpv 與 Flatpak io.mpv.Mpv）。"""
    native_bin = shutil.which("mpv")
    has_flatpak = _is_flatpak_mpv_installed()

    if native_bin:
        cfg_paths = [Path.home() / ".config" / "mpv" / "mpv.conf"]
        if has_flatpak:
            cfg_paths.append(Path.home() / ".var" / "app" / FLATPAK_MPV_APP_ID / "config" / "mpv" / "mpv.conf")
        return {
            "installed": True,
            "mode": "native",
            "label": "系統原生 mpv" + ("（同時偵測到 Flatpak io.mpv.Mpv）" if has_flatpak else ""),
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
        "label": "尚未偵測到 mpv",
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
    """從原生與 Flatpak mpv.conf 自動讀取既有 input-ipc-server 路徑，搭配預設 Socket 清單（帶 mtime 快取）。"""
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
    # 僅在全域區段（第一個 [profile] 之前）視為全域生效
    first_section_idx = -1
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith("[") and s.endswith("]") and len(s) >= 3:
            first_section_idx = idx
            break

    global_end = first_section_idx if first_section_idx >= 0 else len(lines)
    global_raw = lines[:global_end]
    tail_raw = lines[global_end:]

    # 當 hide_native_sub=False（安全預設）時，主動清理全域區段殘留的 sub-visibility=no，
    # 避免單獨開啟 mpv（未開 GalAnki）時完全看不到字幕、切換字幕也沒反應。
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
        # 啟用安全 GPU 硬體解碼（VA-API / NVDEC），避免 4K HEVC-10bit 軟解拉滿 CPU 與風扇噪音；不支援時自動回退軟解
        additions.append("hwdec=auto-safe")
    if hide_native_sub and not has_sub_vis:
        additions.append("sub-visibility=no")

    if additions or removed_sub_vis:
        before = "\n".join(cleaned_global).rstrip()
        after = "\n".join(tail_raw)
        if additions:
            block = "# GalAnki 字幕自動連線與硬解省電設定\n" + "\n".join(additions)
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
    """一鍵為系統原生 mpv 與 Flatpak io.mpv.Mpv 寫入 input-ipc-server 與安全硬解（並清理殘留的 sub-visibility=no）。"""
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
    """以 IPC 模式一鍵透過原生 mpv 或 Flatpak io.mpv.Mpv 開啟影片檔（預設保留原字幕，改由覆蓋層開啟時動態隱藏）。"""
    info = detect_mpv_backend()
    if not info["installed"] or not info["cmd"]:
        raise FileNotFoundError(
            "系統尚未安裝 mpv（可安裝 Flatpak io.mpv.Mpv 或執行 sudo dnf install mpv）。"
        )
    if not video_path.exists():
        raise FileNotFoundError(f"找不到影片檔：{video_path}")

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
    """解析單筆 mpv JSON IPC 屬性變更事件；僅在字幕實質變化時回傳 MpvSubtitleEvent。"""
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
        text = str(data or "").strip()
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
    """背景自動探索並監聽原生／Flatpak mpv IPC Socket 的跨執行緒字幕與沉浸控制橋接器。"""

    navigation_failed = Signal(str)
    loop_changed = Signal(bool)
    subtitle_received = Signal(object)            # MpvSubtitleEvent
    media_title_changed = Signal(str)
    connection_changed = Signal(bool, str)        # (connected, status_msg)
    native_sub_visibility_changed = Signal(bool)  # live mpv sub-visibility
    subtitle_track_image_changed = Signal(bool)   # True when active track is PGS/VobSub bitmap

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

        # AJATT mpv 進階沉浸狀態（sub-transition 無字幕自動倍速 ＋ 句尾自動暫停 ＋ 單鍵重播）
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

    def send_ipc_command(self, command: list[Any], request_id: int = 0) -> bool:
        """透過 JSON IPC 向執行中的 mpv 傳送控制指令。"""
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
        """透過 IPC 即時切換 mpv 原生字幕顯示/隱藏（僅於覆蓋層開啟時隱藏，離開必恢復）。"""
        want = bool(visible)
        ok = self.send_ipc_command(["set_property", "sub-visibility", want])
        if ok:
            self._hid_native_sub = not want
            self._native_sub_visible = want
        return ok

    def restore_native_subtitle_if_hidden(self) -> bool:
        """若本橋接器曾隱藏 mpv 原字幕，立即透過 IPC 恢復顯示（防止單獨留著 mpv 時無字幕）。"""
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
        """單鍵跳回目前字幕開頭並恢復正常倍速重聽一次（類似 mpvacious 重播）。"""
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
        """即時更新無字幕倍速快進（sub-transition）與句尾自動暫停設定。"""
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
        self._connected = True
        try:
            self.connection_changed.emit(True, "mpv 已連線")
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
                    # 新播放器可重建同名 socket，舊連線仍然能持續收資料；切換前先恢復舊播放器原字幕。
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
                        if msg.get("event") == "property-change" and msg.get("name") == "media-title":
                            self.media_title_changed.emit(str(msg.get("data") or ""))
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
                                    # 圖片字幕（PGS/VobSub）無法以純文字覆蓋層顯示，立即恢復 mpv 原字幕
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
                                    self.navigation_failed.emit("mpv 在這個位置找不到可跳轉的字幕。")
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
                                active_text = str(msg.get("data") or "").strip()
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
                try:
                    self.connection_changed.emit(False, "mpv 未連線")
                except RuntimeError:
                    pass
