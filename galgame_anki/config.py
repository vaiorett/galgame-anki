"""应用程式设置管理模组。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def get_config_dir() -> Path:
    """返回跨平台设置目录。"""
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        base = Path(xdg_config)
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path.home() / ".config"
    path = base / "galgame-anki"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_data_dir() -> Path:
    """返回跨平台资料目录（存放词典 SQLite 与暂存媒体）。"""
    xdg_data = os.environ.get("XDG_DATA_HOME")
    if xdg_data:
        base = Path(xdg_data)
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path.home() / ".local" / "share"
    path = base / "galgame-anki"
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class AppConfig:
    """持久化设置资料结构。"""

    # Anki 设置
    anki_url: str = "http://127.0.0.1:8765"
    deck_name: str = "Galgame日语"
    note_type: str = "GalImmersion-OneClick"
    stage_mode: str = "lv2"  # lv1 | lv2 | lv3
    daily_card_limit: int = 20
    auto_sync_known_words: bool = True
    auto_launch_anki: bool = True  # 启动 GalAnki 时自动在背景启动 Anki 并最小化

    # 词典显示模式: auto (跟随 stage_mode) | bilingual | monolingual
    dict_mode: str = "auto"

    # 文本接收来源
    ws_enabled: bool = True
    ws_host: str = "127.0.0.1"
    ws_port: int = 6677
    clipboard_watch: bool = True
    okular_companion_enabled: bool = False
    dedup_repeated_chars: bool = True
    ignore_non_japanese: bool = True

    # 游戏与启动器 (Linux Wine / Proton & Windows)
    current_game_name: str = ""
    wine_command: str = "wine"
    wine_locale: str = "ja_JP.UTF-8"
    recent_games: list[dict[str, str]] = field(default_factory=list)

    # 媒体截取与 Refold 精炼制卡（默认一键直写 Anki＋右下角可撤销；按住 Shift 点击可先编辑）
    mpv_audio_on_mine: bool = True
    capture_audio_on_mine: bool = True
    capture_screenshot_on_mine: bool = True
    quick_forge_before_mine: bool = False
    active_voice_pack_id: str = ""                # 可手动指定目前优先使用的人声索引包（空字串＝自动依游戏配对）
    # mpv 动画进阶沉浸（sub-transition 无字幕自动倍速 ＋ 精读句尾暂停 ＋ 覆盖层动态隐藏原字幕）
    mpv_auto_speedup: bool = False
    mpv_fast_speed: float = 2.0
    mpv_auto_pause_sub_end: bool = False
    mpv_hide_native_sub_with_overlay: bool = True

    # 启动默认直接显示主窗口，覆盖层仅在手动打开时显示（勾选后才启动即收进系统匣）
    start_in_tray_overlay: bool = False
    ui_theme: str = "sakura"  # sakura (樱雾轻透) | starlight (星夜琉璃)
    overlay_opacity: float = 0.90
    overlay_font_size: int = 23
    overlay_furigana_in_lv1: bool = True
    overlay_x: int = -1
    overlay_y: int = -1
    overlay_width: int = 820
    overlay_height: int = 128
    overlay_locked: bool = False
    overlay_hover_lookup: bool = True
    overlay_always_on_top: bool = True     # 默认真实置顶（于 KDE Wayland 通过 KWin 原生 keepAbove 确保永不掉到游戏／mpv 后方）
    overlay_replace_mode: bool = True      # 默认打开「遮盖替换模式」：不透明盖住游戏原对话文字，不看 2 份字幕！
    overlay_backdrop: str = "vn_dark"      # vn_dark (深黑对话框) | vn_paper (暖白对话框) | cinema_black (纯黑字幕条)
    overlay_text_align: str = "left"       # left (左对齐) | center (居中对齐)
    overlay_mpv_auto_fit: bool = True      # mpv 播放时依每句字幕长度自动调整覆盖层宽高（不覆写 Galgame 固定尺寸）
    overlay_auto_hide_on_source_close: bool = True  # Galgame 或 mpv 关闭时自动隐藏覆盖层
    overlay_font_family: str = "Noto Sans CJK JP"   # 覆盖层字幕字体家族
    overlay_font_weight: int = 500                  # 覆盖层字重（400 Regular / 500 Medium）
    overlay_text_color: str = "#EAE5DA"             # 覆盖层护眼柔和字幕色（默认柔暖象牙白，取代刺眼纯白）
    overlay_stroke_enabled: bool = True             # 覆盖层字幕黑色外描边（确保暗景亮景皆清晰）
    overlay_stroke_width: float = 2.2               # 黑色描边宽度（px）
    overlay_shadow_enabled: bool = True             # 覆盖层字幕柔和阴影
    overlay_blind_listen: bool = False     # 选用「先听后看／盲听模式」：默认关闭；打开后隐藏台词直到鼠标悬停或按 ↺ 重听
    overlay_guide_dismissed: bool = False
    first_run_completed: bool = False

    @classmethod
    def config_path(cls) -> Path:
        return get_config_dir() / "config.json"

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        target = path or cls.config_path()
        if not target.exists():
            return cls()
        try:
            raw: Any = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        return cls(**filtered)

    def save(self, path: Path | None = None) -> Path:
        target = path or self.config_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(self), ensure_ascii=False, indent=2)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)
        return target

    def effective_dict_preference(self) -> str:
        """依阶段模式决定默认优先显示双语或单语词典（登楼撤梯）。"""
        if self.dict_mode in ("bilingual", "monolingual"):
            return self.dict_mode
        return "monolingual" if self.stage_mode == "lv3" else "bilingual"

    def add_recent_game(self, name: str, exe_path: str) -> None:
        self.current_game_name = name
        self.recent_games = [
            g for g in self.recent_games if g.get("path") != exe_path
        ]
        self.recent_games.insert(0, {"name": name, "path": exe_path})
        self.recent_games = self.recent_games[:12]
