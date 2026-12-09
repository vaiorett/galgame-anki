"""跨平台覆盖层置顶与 Wayland KWin 原生置顶／悬停查词定位适配器。

在 Linux KDE Plasma Wayland 下，Qt 的 `WindowStaysOnTopHint` 与 `move(x, y)` 会被 Wayland
xdg-shell 协议忽略，导致点击游戏或 mpv 后覆盖层立即掉到窗口后方。
本模组通过 KDE KWin 6 DBus Scripting（零修改 `~/.config/kwinrulesrc`、关闭即自动卸载）实现：
1. 0ms 即时将「GalAnki 覆盖层」与「GalAnki 查词浮窗」设为 KWin 原生 `keepAbove = true`（真实置顶）。
2. 自动避开工作列与窗口切换器（`skipTaskbar` / `skipPager`），并支援跨虚拟桌面跟随（`onAllDesktops`）。
3. 悬停查词浮窗弹出时自动对齐光标 X 座标并贴齐于覆盖层正上方，绝不跑偏或挡住台词。
4. 支援即时开关「📌 置顶」与程式关闭时自动卸载脚本。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

OVERLAY_WINDOW_TITLE = "GalAnki 覆盖层"
POPUP_WINDOW_TITLE = "GalAnki 查词浮窗"
TOAST_WINDOW_TITLE = "GalAnki 收录通知"
SIZE_DIALOG_TITLE = "GalAnki 窗口大小调节"
SETTINGS_DIALOG_TITLE = "GalAnki 设置"
KWIN_PLUGIN_NAME = "galanki_overlay_pin"
KWIN_MINIMIZE_ANKI_PLUGIN = "galanki_minimize_anki_once"
KWIN_RULE_SECTION = "galanki-overlay-layer"
KWIN_TUNER_RULE_SECTION = "galanki-tuner-layer"
POSITION_PATH = "/GalAnki/Overlay"
POSITION_INTERFACE = "org.galanki.Overlay"


def _kwin_runtime_dir() -> Path:
    """返回目前使用者专属（0700）的 KWin 暂存脚本目录，避免多使用者 `/tmp` 竞态与权限外泄。"""
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    uid = os.getuid() if hasattr(os, "getuid") else os.getpid()
    runtime = base / f"galanki-{uid}"
    runtime.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(runtime, 0o700)
    except OSError:
        pass
    return runtime


def ensure_kwin_overlay_layer_rule(
    enabled: bool = True,
    kwinrules_path: Path | None = None,
    reconfigure: bool = True,
) -> bool:
    """在 KDE Plasma 6 `~/.config/kwinrulesrc` 幂等写入或移除 `layer=overlay` 规则，使覆盖层在 mpv 全屏幕时亦稳居最上层。"""
    if kwinrules_path is None:
        if not is_kde_wayland_kwin_available():
            return False
        kwinrules_path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "kwinrulesrc"

    try:
        existing_text = kwinrules_path.read_text(encoding="utf-8", errors="replace") if kwinrules_path.exists() else ""
    except OSError:
        return False

    # 逐段保留原始文字，绝不改动使用者既有的 mpv / obsidian 等其他窗口规则（含 \s 等跳脱）
    sections: list[tuple[str, list[str]]] = []
    cur_name: str | None = None
    cur_lines: list[str] = []
    preamble: list[str] = []
    for raw_ln in existing_text.splitlines():
        s = raw_ln.strip()
        if s.startswith("[") and s.endswith("]") and len(s) >= 3:
            if cur_name is not None:
                sections.append((cur_name, cur_lines))
            cur_name = s[1:-1]
            cur_lines = []
        else:
            if cur_name is None:
                preamble.append(raw_ln)
            else:
                cur_lines.append(raw_ln)
    if cur_name is not None:
        sections.append((cur_name, cur_lines))

    # 移除旧的 GalAnki 规则段
    sections = [
        (name, lines)
        for name, lines in sections
        if name not in (KWIN_RULE_SECTION, KWIN_TUNER_RULE_SECTION)
    ]

    # 更新 [General] Order= 与 count=
    general_idx = next((i for i, (name, _) in enumerate(sections) if name == "General"), -1)
    if general_idx >= 0:
        g_name, g_lines = sections[general_idx]
        new_g_lines: list[str] = []
        saw_order = False
        for ln in g_lines:
            if ln.startswith("Order="):
                saw_order = True
                items = [
                    x
                    for x in ln[len("Order="):].split(",")
                    if x and x not in (KWIN_RULE_SECTION, KWIN_TUNER_RULE_SECTION)
                ]
                if enabled:
                    items.extend([KWIN_RULE_SECTION, KWIN_TUNER_RULE_SECTION])
                new_g_lines.append("Order=" + ",".join(items))
            else:
                new_g_lines.append(ln)
        if not saw_order and enabled:
            new_g_lines.append(f"Order={KWIN_RULE_SECTION},{KWIN_TUNER_RULE_SECTION}")
        sections[general_idx] = (g_name, new_g_lines)
    elif enabled:
        sections.append(("General", [f"Order={KWIN_RULE_SECTION},{KWIN_TUNER_RULE_SECTION}"]))

    if enabled:
        escaped_titles = "|".join(
            re.escape(t) for t in (OVERLAY_WINDOW_TITLE, POPUP_WINDOW_TITLE, TOAST_WINDOW_TITLE)
        )
        rule_lines = [
            "Description=GalAnki 字幕覆盖层与查词浮窗置顶于全屏幕之上",
            "acceptfocus=false",
            "acceptfocusrule=2",
            "above=true",
            "aboverule=2",
            "layer=overlay",
            "layerrule=2",
            "skippager=true",
            "skippagerrule=2",
            "skiptaskbar=true",
            "skiptaskbarrule=2",
            f"title=^(?:{escaped_titles})$",
            "titlematch=3",
        ]
        sections.append((KWIN_RULE_SECTION, rule_lines))

        tuner_titles = "|".join(
            re.escape(t) for t in (SIZE_DIALOG_TITLE, SETTINGS_DIALOG_TITLE)
        )
        tuner_rule_lines = [
            "Description=GalAnki 设置与尺寸调节窗口置顶于全屏幕之上且可交互",
            "above=true",
            "aboverule=2",
            "layer=overlay",
            "layerrule=2",
            f"title=^(?:{tuner_titles})$",
            "titlematch=3",
        ]
        sections.append((KWIN_TUNER_RULE_SECTION, tuner_rule_lines))

    out_chunks: list[str] = []
    if preamble and any(ln.strip() for ln in preamble):
        out_chunks.append("\n".join(preamble).strip())
    for name, lines in sections:
        body = "\n".join(ln for ln in lines if ln.strip() != "")
        out_chunks.append(f"[{name}]\n{body}" if body else f"[{name}]")

    new_text = "\n\n".join(out_chunks) + "\n"
    changed = new_text != existing_text
    if changed:
        try:
            kwinrules_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_rules = kwinrules_path.with_name(f".{kwinrules_path.name}.{os.getpid()}.tmp")
            tmp_rules.write_text(new_text, encoding="utf-8")
            os.replace(tmp_rules, kwinrules_path)
        except OSError:
            return False

    if reconfigure and changed:
        qdbus = _find_qdbus()
        if qdbus:
            try:
                subprocess.run(
                    [qdbus, "org.kde.KWin", "/KWin", "reconfigure"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
    return True


def _find_qdbus() -> str | None:
    return shutil.which("qdbus6") or shutil.which("qdbus-qt6") or shutil.which("qdbus")


def is_kde_wayland_kwin_available() -> bool:
    """检测目前是否执行于支援 KWin DBus Scripting 的 KDE Plasma Wayland 环境。"""
    if os.name == "nt":
        return False
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        return False
    if os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland":
        return False
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or "").lower()
    if desktop and not ("kde" in desktop or "plasma" in desktop):
        return False
    return _find_qdbus() is not None


def build_kwin_pin_script(
    overlay_title: str = OVERLAY_WINDOW_TITLE,
    popup_title: str = POPUP_WINDOW_TITLE,
    pinned: bool = True,
    initial_geometry: tuple[int, int, int, int] | None = None,
    toast_title: str = TOAST_WINDOW_TITLE,
    position_service: str = "",
    anchor_center: bool = False,
) -> str:
    """产生 KWin 6 JS 脚本：控制覆盖层、查词浮窗与右下角收录通知置顶、记忆拖拽位置并在字幕改变尺寸时维持锚点与屏幕边界。"""
    ov_js = json.dumps(overlay_title, ensure_ascii=False)
    pop_js = json.dumps(popup_title, ensure_ascii=False)
    toast_js = json.dumps(toast_title, ensure_ascii=False)
    pin_js = "true" if pinned else "false"
    center_js = "true" if anchor_center else "false"
    if initial_geometry is not None:
        ix, iy, iw, ih = initial_geometry
        init_geom_js = f"{{ x: {int(ix)}, y: {int(iy)}, width: {int(iw)}, height: {int(ih)} }}"
    else:
        init_geom_js = "null"

    return f"""
const OVERLAY_TITLE = {ov_js};
const POPUP_TITLE = {pop_js};
const TOAST_TITLE = {toast_js};
const SIZE_DIALOG_TITLE = {json.dumps(SIZE_DIALOG_TITLE, ensure_ascii=False)};
const SETTINGS_DIALOG_TITLE = {json.dumps(SETTINGS_DIALOG_TITLE, ensure_ascii=False)};
const PINNED = {pin_js};
const ANCHOR_CENTER = {center_js};
const positionService = {json.dumps(position_service)};
let savedOverlayGeom = {init_geom_js};
let anchorOverlayGeom = {init_geom_js};
let placingOverlay = false;
let placingToast = false;

function clampRect(w, x, y, width, height) {{
    let area = null;
    try {{
        area = workspace.clientArea(KWin.MaximizeArea, w);
    }} catch (_e) {{
        area = null;
    }}
    if (!area || area.width <= 0 || area.height <= 0) {{
        return {{ x: Math.round(x), y: Math.round(y), width, height }};
    }}
    const nx = Math.max(area.x + 6, Math.min(Math.round(x), area.x + area.width - width - 6));
    const ny = Math.max(area.y + 6, Math.min(Math.round(y), area.y + area.height - height - 6));
    return {{ x: nx, y: ny, width, height }};
}}

function rememberOverlayPosition(w) {{
    if (placingOverlay || !w.frameGeometry) return;
    const g = w.frameGeometry;
    if (w.move || w.resize || !savedOverlayGeom || (savedOverlayGeom.width === g.width && savedOverlayGeom.height === g.height)) {{
        savedOverlayGeom = {{ x: g.x, y: g.y, width: g.width, height: g.height }};
        anchorOverlayGeom = {{ x: g.x, y: g.y, width: g.width, height: g.height }};
        return;
    }}
    const base = anchorOverlayGeom || savedOverlayGeom;
    let desiredX = base.x;
    let desiredY = base.y;
    let area;
    try {{
        area = workspace.clientArea(KWin.MaximizeArea, w);
    }} catch (_e) {{
        area = null;
    }}
    if (area && area.width > 0 && area.height > 0) {{
        const areaRight = area.x + area.width;
        const areaBottom = area.y + area.height;
        const baseRight = base.x + base.width;
        const baseBottom = base.y + base.height;
        const baseCenterX = base.x + base.width / 2;
        const areaCenterX = area.x + area.width / 2;
        const baseCenterY = base.y + base.height / 2;
        const areaCenterY = area.y + area.height / 2;

        if (Math.abs(areaRight - baseRight) <= 24) {{
            desiredX = baseRight - g.width;
        }} else if (ANCHOR_CENTER || Math.abs(baseCenterX - areaCenterX) <= 80) {{
            desiredX = Math.round(baseCenterX - g.width / 2);
        }}
        if (Math.abs(areaBottom - baseBottom) <= 24 || baseCenterY >= areaCenterY) {{
            desiredY = baseBottom - g.height;
        }}
    }}
    const rect = clampRect(w, desiredX, desiredY, g.width, g.height);
    savedOverlayGeom = {{ x: rect.x, y: rect.y, width: rect.width, height: rect.height }};
    if (g.x === rect.x && g.y === rect.y) return;
    placingOverlay = true;
    try {{
        w.frameGeometry = {{ x: rect.x, y: rect.y, width: rect.width, height: rect.height }};
    }} finally {{
        placingOverlay = false;
    }}
}}

function positionToastBottomRight(toast) {{
    if (!toast || placingToast) return;
    const tg = toast.frameGeometry;
    if (!tg || tg.width <= 0 || tg.height <= 0) return;
    let area = null;
    try {{
        area = workspace.clientArea(KWin.MaximizeArea, toast);
    }} catch (_e) {{
        area = null;
    }}
    if (!area || area.width <= 0 || area.height <= 0) return;
    const nx = Math.round(area.x + area.width - tg.width - 18);
    const ny = Math.round(area.y + area.height - tg.height - 22);
    if (Math.abs(tg.x - nx) > 4 || Math.abs(tg.y - ny) > 4) {{
        placingToast = true;
        try {{
            toast.frameGeometry = {{ x: nx, y: ny, width: tg.width, height: tg.height }};
        }} finally {{
            placingToast = false;
        }}
    }}
}}

function applyToWindow(w) {{
    if (!w) return;
    if (w.caption === OVERLAY_TITLE) {{
        w.keepAbove = PINNED;
        w.onAllDesktops = PINNED;
        w.skipTaskbar = true;
        w.skipPager = true;
        if (!w.move && !w.resize && savedOverlayGeom && w.frameGeometry) {{
            const g = w.frameGeometry;
            const rect = clampRect(w, savedOverlayGeom.x, savedOverlayGeom.y, g.width, g.height);
            if (Math.abs(g.x - rect.x) > 4 || Math.abs(g.y - rect.y) > 4) {{
                placingOverlay = true;
                try {{
                    w.frameGeometry = rect;
                }} finally {{
                    placingOverlay = false;
                }}
            }}
        }}
        if (w.frameGeometry) {{
            const geometry = w.frameGeometry;
            savedOverlayGeom = {{ x: geometry.x, y: geometry.y, width: geometry.width, height: geometry.height }};
            if (!anchorOverlayGeom) {{
                anchorOverlayGeom = {{ x: geometry.x, y: geometry.y, width: geometry.width, height: geometry.height }};
            }}
        }}
    }} else if (w.caption === POPUP_TITLE) {{
        w.keepAbove = PINNED;
        w.onAllDesktops = PINNED;
        w.skipTaskbar = true;
        w.skipPager = true;
    }} else if (w.caption === TOAST_TITLE) {{
        w.keepAbove = true;
        w.onAllDesktops = true;
        w.skipTaskbar = true;
        w.skipPager = true;
        positionToastBottomRight(w);
    }} else if (w.caption === SIZE_DIALOG_TITLE || w.caption === SETTINGS_DIALOG_TITLE) {{
        w.keepAbove = true;
        w.onAllDesktops = true;
    }}
}}

function trackWindow(w) {{
    if (!w) return;
    applyToWindow(w);
    if (w.interactiveMoveResizeFinished) {{
        w.interactiveMoveResizeFinished.connect(() => {{
            if (w.caption !== OVERLAY_TITLE || !w.frameGeometry) return;
            const g = w.frameGeometry;
            savedOverlayGeom = {{ x: g.x, y: g.y, width: g.width, height: g.height }};
            anchorOverlayGeom = {{ x: g.x, y: g.y, width: g.width, height: g.height }};
            if (positionService) {{
                callDBus(positionService, "{POSITION_PATH}", "{POSITION_INTERFACE}", "rememberPosition",
                         String(Math.round(g.x)), String(Math.round(g.y)));
            }}
        }});
    }}
    if (w.captionChanged) {{
        w.captionChanged.connect(() => applyToWindow(w));
    }}
    if (w.frameGeometryChanged) {{
        w.frameGeometryChanged.connect(() => {{
            if (w.caption === OVERLAY_TITLE) {{
                rememberOverlayPosition(w);
            }} else if (w.caption === TOAST_TITLE) {{
                positionToastBottomRight(w);
            }}
        }});
    }}
}}

const existing = workspace.windowList ? workspace.windowList() : [];
for (const w of existing) {{
    trackWindow(w);
}}
if (workspace.windowAdded) {{
    workspace.windowAdded.connect(trackWindow);
}}
""".strip() + "\n"


class KWinOverlayPinner(QObject):
    """背景非同步管理 KDE Plasma Wayland KWin 6 置顶脚本的生命周期。"""

    position_changed = Signal(int, int)

    def __init__(
        self,
        overlay_title: str = OVERLAY_WINDOW_TITLE,
        popup_title: str = POPUP_WINDOW_TITLE,
    ) -> None:
        super().__init__()
        self.overlay_title = overlay_title
        self.popup_title = popup_title
        self._lock = threading.Lock()
        self._script_path: Path | None = None
        self._pinned: bool = True
        self._active: bool = False
        self._closed: bool = False
        self._position_bus = None
        if self.is_supported:
            from PySide6.QtDBus import QDBusConnection

            bus = QDBusConnection.sessionBus()
            if bus.registerObject(POSITION_PATH, POSITION_INTERFACE, self,
                                  QDBusConnection.RegisterOption.ExportAllSlots):
                self._position_bus = bus

    @Slot(str, str)
    def rememberPosition(self, x: str, y: str) -> None:
        try:
            px, py = int(x), int(y)
        except ValueError:
            return
        if -2**31 <= px < 2**31 and -2**31 <= py < 2**31:
            self.position_changed.emit(px, py)

    @property
    def reports_position(self) -> bool:
        return self._position_bus is not None

    @property
    def is_supported(self) -> bool:
        return is_kde_wayland_kwin_available()

    def apply_pin(
        self,
        pinned: bool,
        initial_geometry: tuple[int, int, int, int] | None = None,
        force_reload: bool = True,
    ) -> None:
        """非同步将 KWin 置顶状态套用至覆盖层与查词浮窗（永不阻塞 UI 线程）。"""
        self._pinned = bool(pinned)
        if not self.is_supported or self._closed:
            return
        threading.Thread(
            target=self._apply_sync,
            args=(initial_geometry, force_reload),
            daemon=True,
        ).start()

    def ensure_active(self, initial_geometry: tuple[int, int, int, int] | None = None) -> None:
        """若尚未加载 KWin 置顶脚本，背景自动启用（保留执行期间使用者拖拽过的位置）。"""
        self.apply_pin(self._pinned, initial_geometry=initial_geometry, force_reload=False)

    def _apply_sync(
        self,
        initial_geometry: tuple[int, int, int, int] | None,
        force_reload: bool,
    ) -> None:
        qdbus = _find_qdbus()
        if not qdbus:
            return
        with self._lock:
            if self._closed:
                return
            if self._active and not force_reload:
                return
            pinned = self._pinned
            ensure_kwin_overlay_layer_rule(enabled=pinned, reconfigure=True)
            self._unload_locked(qdbus, KWIN_PLUGIN_NAME)

            js = build_kwin_pin_script(
                overlay_title=self.overlay_title,
                popup_title=self.popup_title,
                pinned=pinned,
                initial_geometry=initial_geometry,
                position_service=self._position_bus.baseService() if self._position_bus else "",
            )
            old_path = self._script_path
            script_file = _kwin_runtime_dir() / f"kwin_pin_{os.getpid()}_{uuid.uuid4().hex[:8]}.js"
            try:
                script_file.write_text(js, encoding="utf-8")
                self._script_path = script_file
                if old_path is not None and old_path != script_file:
                    try:
                        old_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                res = subprocess.run(
                    [qdbus, "org.kde.KWin", "/Scripting", "loadScript", str(script_file), KWIN_PLUGIN_NAME],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                sid = res.stdout.strip()
                if res.returncode == 0 and sid.isdigit():
                    subprocess.run(
                        [qdbus, "org.kde.KWin", f"/Scripting/Script{sid}", "run"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                        check=False,
                    )
                    self._active = True
            except (OSError, subprocess.SubprocessError):
                pass

    def _unload_locked(self, qdbus: str, plugin_name: str) -> None:
        try:
            subprocess.run(
                [qdbus, "org.kde.KWin", "/Scripting", "unloadScript", plugin_name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def shutdown(self) -> None:
        """退出应用程式时卸载 KWin 脚本并清理暂存档。"""
        qdbus = _find_qdbus()
        with self._lock:
            self._closed = True
            if self._position_bus is not None:
                self._position_bus.unregisterObject(POSITION_PATH)
                self._position_bus = None
            if qdbus and self._active:
                self._unload_locked(qdbus, KWIN_PLUGIN_NAME)
                self._unload_locked(qdbus, KWIN_MINIMIZE_ANKI_PLUGIN)
                self._active = False
            if self._script_path is not None:
                try:
                    self._script_path.unlink(missing_ok=True)
                except OSError:
                    pass
                self._script_path = None


def build_kwin_minimize_anki_script(window_ms: int = 18000) -> str:
    """产生一次性 KWin 6 JS 脚本：自动将刚在背景启动的 Anki 主窗口最小化一次，绝不干扰 GalAnki 自身或之后手动点开 Anki。"""
    deadline_ms = max(3000, int(window_ms))
    return f"""
const DEADLINE = Date.now() + {deadline_ms};
let done = false;

function isAnkiWindow(w) {{
    if (!w) return false;
    const rc = String(w.resourceClass || "").toLowerCase();
    const rn = String(w.resourceName || "").toLowerCase();
    const cap = String(w.caption || "");
    if (rc.includes("galanki") || rn.includes("galanki") || rc.includes("galgame-anki") || rn.includes("galgame-anki") || cap.includes("GalAnki")) {{
        return false;
    }}
    if (rc.includes("anki") || rn.includes("anki")) {{
        return true;
    }}
    return false;
}}

function tryMinimize(w) {{
    if (done || Date.now() > DEADLINE) return;
    if (isAnkiWindow(w)) {{
        w.minimized = true;
        done = true;
    }}
}}

const list = workspace.windowList ? workspace.windowList() : [];
for (const w of list) {{
    tryMinimize(w);
}}
if (!done && workspace.windowAdded) {{
    workspace.windowAdded.connect(tryMinimize);
}}
""".strip() + "\n"


def minimize_anki_once_kwin(window_ms: int = 18000) -> None:
    """背景启动 Anki 后，在 KDE Plasma Wayland 自动将刚弹出的 Anki 窗口最小化一次并自动卸载脚本。"""
    if not is_kde_wayland_kwin_available():
        return
    qdbus = _find_qdbus()
    if not qdbus:
        return

    def _run() -> None:
        script_file = _kwin_runtime_dir() / f"min_anki_{os.getpid()}_{uuid.uuid4().hex[:8]}.js"
        try:
            subprocess.run(
                [qdbus, "org.kde.KWin", "/Scripting", "unloadScript", KWIN_MINIMIZE_ANKI_PLUGIN],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
            script_file.write_text(build_kwin_minimize_anki_script(window_ms), encoding="utf-8")
            res = subprocess.run(
                [qdbus, "org.kde.KWin", "/Scripting", "loadScript", str(script_file), KWIN_MINIMIZE_ANKI_PLUGIN],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            sid = res.stdout.strip()
            if res.returncode == 0 and sid.isdigit():
                subprocess.run(
                    [qdbus, "org.kde.KWin", f"/Scripting/Script{sid}", "run"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                )
        except (OSError, subprocess.SubprocessError):
            pass

        def _cleanup() -> None:
            try:
                subprocess.run(
                    [qdbus, "org.kde.KWin", "/Scripting", "unloadScript", KWIN_MINIMIZE_ANKI_PLUGIN],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            try:
                script_file.unlink(missing_ok=True)
            except OSError:
                pass

        timer = threading.Timer(max(4.0, window_ms / 1000.0 + 1.5), _cleanup)
        timer.daemon = True
        timer.start()

    threading.Thread(target=_run, daemon=True).start()
