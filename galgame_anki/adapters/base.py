"""跨平台适配器抽象介面（方便未来无痛扩充 Windows 原生引擎）。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class DetectedGameProcess:
    pid: int
    name: str
    exe_path: str = ""
    runner: str = "native"  # wine | proton | native


@dataclass
class EnvironmentDiagnostics:
    platform_name: str
    session_type: str
    tools: dict[str, bool] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


class PlatformAdapter(ABC):
    """跨平台系统能力介面：游戏日区启动、进程检测、环境诊断与可选截图。"""

    @property
    @abstractmethod
    def platform_name(self) -> str:
        """返回平台识别名称。"""

    @abstractmethod
    def diagnose_environment(self) -> EnvironmentDiagnostics:
        """检查系统必备工具（Wine、Wayland 剪贴板、Anki、FFmpeg 等）。"""

    @abstractmethod
    def detect_running_games(self) -> list[DetectedGameProcess]:
        """检测目前执行中的 Galgame 进程。"""

    @abstractmethod
    def launch_game_jp_locale(
        self,
        exe_path: Path,
        launcher_cmd: str = "",
        locale: str = "ja_JP.UTF-8",
    ) -> int:
        """以日语区域环境一键启动生肉 Galgame，返回子进程 PID。"""

    @abstractmethod
    def capture_screenshot_webp(self) -> tuple[bytes, str] | None:
        """（可选）截取目前游戏画面并返回 (webp_bytes, filename)。不支援或失败时返回 None。"""
