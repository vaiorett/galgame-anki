"""Linux (KDE Wayland + Wine/Proton + PipeWire) 平台适配器实作。"""

from __future__ import annotations

import io
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from galgame_anki.adapters.base import (
    DetectedGameProcess,
    EnvironmentDiagnostics,
    PlatformAdapter,
)
from galgame_anki.adapters.hook_engine import is_textractor_installed
from galgame_anki.core.anki_client import is_ankiconnect_installed_locally

# 过滤掉 Wine 内建背景服务进程，只保留实际游戏执行档
_WINE_SYSTEM_EXES = {
    "services.exe",
    "winedevice.exe",
    "plugplay.exe",
    "svchost.exe",
    "rpcss.exe",
    "explorer.exe",
    "tabtip.exe",
    "conhost.exe",
    "start.exe",
    "wineboot.exe",
    "winemenubuilder.exe",
    "rundll32.exe",
    "msiexec.exe",
    "cmd.exe",
}


class LinuxWaylandAdapter(PlatformAdapter):
    """专为 Linux KDE Wayland + Wine/Proton 最佳化的系统适配器。"""

    @property
    def platform_name(self) -> str:
        return "Linux (Wayland / Wine)"

    def diagnose_environment(self) -> EnvironmentDiagnostics:
        session = os.environ.get("XDG_SESSION_TYPE", "unknown")
        anki_installed = (
            shutil.which("anki") is not None
            or (Path("/var/lib/flatpak/app/net.ankiweb.Anki")).exists()
            or (Path.home() / ".local" / "share" / "flatpak" / "app" / "net.ankiweb.Anki").exists()
        )
        tools = {
            "anki": anki_installed,
            "ankiconnect_addon": is_ankiconnect_installed_locally(),
            "wine": shutil.which("wine") is not None,
            "textractor_hook": is_textractor_installed(),
            "wl-paste": shutil.which("wl-paste") is not None,
            "spectacle": shutil.which("spectacle") is not None,
            "ffmpeg": shutil.which("ffmpeg") is not None,
        }
        notes: list[str] = []
        if tools["textractor_hook"]:
            notes.append("✓ 内建 TextractorCLI (x86/x64) 自动 Hook 引擎已就绪，启动游戏将自动注入截取台词。")
        else:
            notes.append("尚未下载内建 TextractorCLI，首次启动游戏或打开「连线与 Hook 管理」时会自动下载。")
        if session == "wayland" and tools["wl-paste"]:
            notes.append("✓ 已检测到 Wayland + wl-paste，支援背景自动监听 Wine 游戏剪贴板文本。")
        elif session == "wayland":
            notes.append("Wayland 环境建议安装 wl-clipboard (wl-paste)，才能在游戏全屏幕/失焦时监听剪贴板。")
        if tools["wine"]:
            notes.append("✓ 已检测到 Wine，可直接从本工具以日区环境（ja_JP.UTF-8）一键启动生肉 Galgame。")
        if tools["ffmpeg"]:
            notes.append("✓ 已检测到 FFmpeg，支援游戏解包纯人声转码 MP3 与 mpv 原声／截图截取。")
        if not tools["ankiconnect_addon"]:
            notes.append("尚未在本机 Anki 插件目录检测到 AnkiConnect (2055492159)，请在 Anki 中安装并重启。")

        return EnvironmentDiagnostics(
            platform_name=self.platform_name,
            session_type=session,
            tools=tools,
            notes=notes,
        )

    def detect_running_games(self) -> list[DetectedGameProcess]:
        detected: list[DetectedGameProcess] = []
        try:
            import psutil

            for proc in psutil.process_iter(["pid", "name", "cmdline"]):
                info = proc.info
                cmdline = info.get("cmdline") or []
                joined = " ".join(cmdline)
                name = str(info.get("name") or "")

                exe_token = ""
                if name.lower().endswith(".exe"):
                    exe_token = name
                else:
                    for arg in cmdline:
                        if arg.lower().endswith(".exe"):
                            exe_token = arg
                            break

                if not exe_token:
                    continue
                base_exe = Path(exe_token.replace("\\", "/")).name
                if base_exe.lower() in _WINE_SYSTEM_EXES:
                    continue

                runner = "proton" if "proton" in joined.lower() else "wine"
                detected.append(
                    DetectedGameProcess(
                        pid=int(info["pid"]),
                        name=Path(base_exe).stem,
                        exe_path=exe_token,
                        runner=runner,
                    )
                )
        except Exception:
            pass
        return detected

    def launch_game_jp_locale(
        self,
        exe_path: Path,
        launcher_cmd: str = "",
        locale: str = "ja_JP.UTF-8",
    ) -> int:
        if not exe_path.exists():
            raise FileNotFoundError(f"找不到游戏执行档：{exe_path}")

        raw_launcher = launcher_cmd.strip()
        if raw_launcher:
            try:
                launcher_parts = shlex.split(raw_launcher) or [raw_launcher]
            except ValueError:
                launcher_parts = [raw_launcher]
        else:
            launcher_parts = [shutil.which("wine") or "wine"]
        env = os.environ.copy()
        env["LANG"] = locale
        env["LC_ALL"] = locale
        env["LC_CTYPE"] = locale
        env["TZ"] = "Asia/Tokyo"

        proc = subprocess.Popen(
            [*launcher_parts, str(exe_path)],
            cwd=str(exe_path.parent),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return proc.pid

    def capture_screenshot_webp(self) -> tuple[bytes, str] | None:
        """通过 KDE Spectacle 截取当前活动窗口，并转为轻量 WebP（若可用）。"""
        if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
            return None
        spectacle = shutil.which("spectacle")
        if not spectacle:
            return None

        ts = int(time.time() * 1000)
        with tempfile.TemporaryDirectory(prefix="galanki_shot_") as tmpdir:
            png_path = Path(tmpdir) / f"gal_{ts}.png"
            try:
                res = subprocess.run(
                    [spectacle, "-b", "-a", "-n", "-o", str(png_path)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                return None

            if res.returncode != 0 or not png_path.exists():
                return None

            raw_png = png_path.read_bytes()
            try:
                from PIL import Image

                with Image.open(io.BytesIO(raw_png)) as img:
                    img.thumbnail((960, 540))
                    buf = io.BytesIO()
                    img.save(buf, format="WEBP", quality=78)
                    return buf.getvalue(), f"gal_{ts}.webp"
            except Exception:
                return raw_png, f"gal_{ts}.png"
