"""应用程式设置管理模组（支持测试沙箱隔离、绑定保存路径、自动备份与损坏自恢复）。"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_TEST_SANDBOX_ROOT: Path | None = None


def _is_isolated_test_context() -> bool:
    """检测是否运行于单元测试或无头离屏渲染环境中，避免测试覆盖真实用户配置与资料库。"""
    if os.environ.get("GALANKI_ALLOW_REAL_CONFIG") == "1":
        return False
    if "unittest" in sys.modules or "pytest" in sys.modules:
        return True
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        return True
    return False


def _get_test_sandbox_root() -> Path:
    """为当前测试/离屏进程懒创建一个独立临时沙箱目录，进程退出时自动清理。"""
    global _TEST_SANDBOX_ROOT
    if _TEST_SANDBOX_ROOT is None or not _TEST_SANDBOX_ROOT.exists():
        root = Path(tempfile.mkdtemp(prefix="galanki-sandbox-"))
        _TEST_SANDBOX_ROOT = root
        atexit.register(lambda p=root: shutil.rmtree(p, ignore_errors=True))
    return _TEST_SANDBOX_ROOT


def get_config_dir() -> Path:
    """返回跨平台设置目录（测试与离屏环境未显式指定 XDG_CONFIG_HOME 时自动隔离至沙箱）。"""
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        base = Path(xdg_config)
    elif _is_isolated_test_context():
        base = _get_test_sandbox_root() / "config"
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path.home() / ".config"
    path = base / "galgame-anki"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_data_dir() -> Path:
    """返回跨平台资料目录（存放词典 SQLite 与暂存媒体；测试与离屏环境自动隔离至沙箱）。"""
    xdg_data = os.environ.get("XDG_DATA_HOME")
    if xdg_data:
        base = Path(xdg_data)
    elif _is_isolated_test_context():
        base = _get_test_sandbox_root() / "data"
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
    english_deck_name: str = "Galgame英语"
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
    ui_theme: str = "sakura"  # sakura (暖纸护眼) | starlight (暮夜护眼)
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
    overlay_backdrop: str = "vn_dark"      # transparent | vn_dark | vn_paper | cinema_black
    overlay_text_align: str = "left"       # left (左对齐) | center (居中对齐)
    overlay_mpv_auto_fit: bool = True      # mpv 播放时依每句字幕长度自动调整覆盖层宽高（不覆写 Galgame 固定尺寸）
    overlay_auto_hide_on_source_close: bool = True  # Galgame 或 mpv 关闭时自动隐藏覆盖层
    overlay_follow_target_window: bool = True       # 跟随 mpv / Galgame 最小化、虚拟桌面及窗口层级（其他应用在其上时让位）
    overlay_font_family: str = "Noto Sans CJK JP"   # 覆盖层字幕字体家族
    overlay_font_weight: int = 500                  # 覆盖层字重（400 Regular / 500 Medium）
    overlay_text_color: str = "#EAE5DA"             # 覆盖层护眼柔和字幕色（默认柔暖象牙白，取代刺眼纯白）
    overlay_stroke_enabled: bool = True             # 覆盖层字幕黑色外描边（确保暗景亮景皆清晰）
    overlay_stroke_width: float = 2.2               # 黑色描边宽度（px）
    overlay_shadow_enabled: bool = True             # 覆盖层字幕柔和阴影
    overlay_blind_listen: bool = False     # 选用「先听后看／盲听模式」：默认关闭；打开后隐藏台词直到鼠标悬停或按 ↺ 重听
    overlay_show_ja_parallel: bool = False  # 英文视频时是否在覆盖层字幕下方显示 🇯🇵 日语对照（英日双轨）
    overlay_show_memory_graph: bool = True  # 悬停查词浮窗是否显示互动联想记忆图形（图谱/空间意象简图）
    overlay_guide_dismissed: bool = False
    first_run_completed: bool = False

    # 内部运行态元数据（不写入 config.json）：记住来源路径与未知扩展字段，避免误写全局配置或丢失旧版自定义键
    _source_path: Path | None = field(default=None, repr=False, compare=False)
    _extra_fields: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def config_path(cls) -> Path:
        return get_config_dir() / "config.json"

    @staticmethod
    def _backup_path_for(target: Path) -> Path:
        return target.with_name(f"{target.name}.bak")

    @classmethod
    def _read_json_dict(cls, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            raw: Any = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return raw if isinstance(raw, dict) else None

    @classmethod
    def load(cls, path: Path | None = None) -> "AppConfig":
        target = Path(path) if path is not None else cls.config_path()
        raw = cls._read_json_dict(target)
        if raw is None:
            # 主配置文件缺失或意外损坏时，自动尝试从滚动备份 config.json.bak 无损恢复
            raw = cls._read_json_dict(cls._backup_path_for(target))
        if raw is None:
            cfg = cls()
            cfg._source_path = target
            return cfg
        valid_fields = {
            name for name in cls.__dataclass_fields__ if not name.startswith("_")
        }
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        extras = {k: v for k, v in raw.items() if k not in valid_fields and not str(k).startswith("_")}
        cfg = cls(**filtered)
        cfg._source_path = target
        cfg._extra_fields = extras
        return cfg

    def save(self, path: Path | None = None) -> Path:
        target = Path(path) if path is not None else (self._source_path or self.config_path())
        self._source_path = target
        target.parent.mkdir(parents=True, exist_ok=True)

        # 覆盖前为既有有效配置文件留存一份滚动备份（config.json.bak）
        if target.exists():
            existing = self._read_json_dict(target)
            if existing is not None:
                bak = self._backup_path_for(target)
                bak_tmp = bak.with_name(f".{bak.name}.{os.getpid()}.tmp")
                try:
                    bak_tmp.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
                    os.replace(bak_tmp, bak)
                except OSError:
                    try:
                        bak_tmp.unlink(missing_ok=True)
                    except OSError:
                        pass

        data = {k: v for k, v in asdict(self).items() if not k.startswith("_")}
        if self._extra_fields:
            merged = dict(self._extra_fields)
            merged.update(data)
            data = merged

        payload = json.dumps(data, ensure_ascii=False, indent=2)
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
