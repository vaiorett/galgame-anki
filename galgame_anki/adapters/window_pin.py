"""跨平台覆盖层置顶与 Wayland KWin 6 智能目标窗口跟随／动态层级适配器。

在 Linux KDE Plasma Wayland 下，Qt 的 `WindowStaysOnTopHint` 与 `move(x, y)` 会被 Wayland
xdg-shell 协议忽略。本模组通过 KDE KWin 6 DBus Scripting + 双段精细 `kwinrulesrc` 实现：
1. **窗口模式真实 3D 层级**：常规标题不再锁死 `layer=overlay` 或 `aboverule=2`；目标（mpv / Galgame）
   处于最前时覆盖层稳居其上；当其他应用（浏览器、终端、聊天、Anki 或 GalAnki 主窗口）位于目标之上时，
   自动降级 `keepAbove = false` 并精确维持 `目标 < 覆盖层 < 其他应用` 层级，左右分屏零遮挡。
2. **全屏模式按需提升**：仅当目标进入全屏且未被其他应用遮挡时自动切入 `[全屏]` 标题进入 `OverlayLayer`，
   Alt+Tab 切出瞬间 0ms 退让不挡其他应用。
3. **状态与虚拟桌面同步**：目标最小化、切换虚拟桌面或活动（Activities）时，覆盖层与查词浮窗同步隐藏/跟随；
   恢复目标瞬间原地还原。
4. **纯事件驱动（0% 空闲 CPU）**：全部监听 KWin 6 原生窗口信号，零定时轮询、绝不拉高风扇噪音。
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
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

OVERLAY_WINDOW_TITLE = "GalAnki 覆盖层"
OVERLAY_FULLSCREEN_TITLE = "GalAnki 覆盖层 [全屏]"
POPUP_WINDOW_TITLE = "GalAnki 查词浮窗"
POPUP_FULLSCREEN_TITLE = "GalAnki 查词浮窗 [全屏]"
TOAST_WINDOW_TITLE = "GalAnki 收录通知"
SIZE_DIALOG_TITLE = "GalAnki 窗口大小调节"
SETTINGS_DIALOG_TITLE = "GalAnki 设置"
KWIN_PLUGIN_NAME = "galanki_overlay_pin"
KWIN_MINIMIZE_ANKI_PLUGIN = "galanki_minimize_anki_once"
KWIN_RULE_SECTION = "galanki-overlay-layer"
KWIN_FULLSCREEN_RULE_SECTION = "galanki-overlay-fullscreen-layer"
KWIN_TUNER_RULE_SECTION = "galanki-tuner-layer"
POSITION_PATH = "/GalAnki/Overlay"
POSITION_INTERFACE = "org.galanki.Overlay"


@dataclass(frozen=True)
class TargetWindowSpec:
    """覆盖层当前绑定的目标播放器或游戏窗口元数据。"""

    kind: str = ""  # "" (独立模式) | "mpv" | "galgame"
    pid: int = 0
    wm_classes: tuple[str, ...] = ()
    title_hint: str = ""
    follow_target: bool = True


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
    *,
    force_overlay_always: bool = False,
) -> bool:
    """在 KDE Plasma 6 `~/.config/kwinrulesrc` 幂等写入双段窗口规则：

    - `[galanki-overlay-layer]`：常规标题不强制 `above=true` 与 `layer=overlay`（除非用户关闭了跟随模式），
      让 KWin 6 JS 脚本能够自由降级优先级，形成真正的 `mpv/Galgame < 覆盖层 < 其他应用` 层级；
    - `[galanki-overlay-fullscreen-layer]`：仅在目标全屏且置顶时由 `[全屏]` 标题触发 `layer=overlay`；
    - `[galanki-tuner-layer]`：设置与窗口大小调节框始终可交互且不被全屏遮挡。
    """
    if kwinrules_path is None:
        if not is_kde_wayland_kwin_available():
            return False
        kwinrules_path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "kwinrulesrc"

    try:
        existing_text = kwinrules_path.read_text(encoding="utf-8", errors="replace") if kwinrules_path.exists() else ""
    except OSError:
        return False

    managed_sections = (KWIN_RULE_SECTION, KWIN_FULLSCREEN_RULE_SECTION, KWIN_TUNER_RULE_SECTION)

    # 逐段保留原始文字，绝不改动使用者既有的 mpv / obsidian 等其他窗口规则（含 \s 等跳脱）
    sections: list[tuple[str, list[str]]] = []
    cur_name: str | None = None
    cur_lines: list[str] = []
    preamble: list[str] = []
    for raw_ln in existing_text.replace("\r\n", "\n").split("\n"):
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
    sections = [(name, lines) for name, lines in sections if name not in managed_sections]

    # 更新 [General] Order=
    general_idx = next((i for i, (name, _) in enumerate(sections) if name == "General"), -1)
    if general_idx >= 0:
        g_name, g_lines = sections[general_idx]
        new_g_lines: list[str] = []
        saw_order = False
        for ln in g_lines:
            if ln.startswith("Order="):
                saw_order = True
                items = [x for x in ln[len("Order=") :].split(",") if x and x not in managed_sections]
                if enabled:
                    items.extend(managed_sections)
                new_g_lines.append("Order=" + ",".join(items))
            else:
                new_g_lines.append(ln)
        if not saw_order and enabled:
            new_g_lines.append("Order=" + ",".join(managed_sections))
        sections[general_idx] = (g_name, new_g_lines)
    elif enabled:
        sections.append(("General", ["Order=" + ",".join(managed_sections)]))

    if enabled:
        escaped_normal = "|".join(
            re.escape(t) for t in (OVERLAY_WINDOW_TITLE, POPUP_WINDOW_TITLE, TOAST_WINDOW_TITLE)
        )
        normal_rule_lines = [
            "Description=GalAnki 字幕覆盖层与查词浮窗（动态层级，不抢焦点）",
            "acceptfocus=false",
            "acceptfocusrule=2",
            "skippager=true",
            "skippagerrule=2",
            "skiptaskbar=true",
            "skiptaskbarrule=2",
            f"title=^(?:{escaped_normal})$",
            "titlematch=3",
        ]
        if force_overlay_always:
            normal_rule_lines.extend(["above=true", "aboverule=2", "layer=overlay", "layerrule=2"])
        sections.append((KWIN_RULE_SECTION, normal_rule_lines))

        escaped_fs = "|".join(
            re.escape(t) for t in (OVERLAY_FULLSCREEN_TITLE, POPUP_FULLSCREEN_TITLE)
        )
        fs_rule_lines = [
            "Description=GalAnki 字幕覆盖层全屏模式置顶于全屏视频与游戏之上",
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
            f"title=^(?:{escaped_fs})$",
            "titlematch=3",
        ]
        sections.append((KWIN_FULLSCREEN_RULE_SECTION, fs_rule_lines))

        tuner_titles = "|".join(re.escape(t) for t in (SIZE_DIALOG_TITLE, SETTINGS_DIALOG_TITLE))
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


@lru_cache(maxsize=1)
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
    target_spec: TargetWindowSpec | None = None,
    galanki_pid: int | None = None,
) -> str:
    """产生 KWin 6 JS 事件驱动脚本：记忆覆盖层位置、跟随目标窗口最小化/虚拟桌面，并在其他应用位于目标之上时动态让出层级优先级。"""
    spec = target_spec or TargetWindowSpec()
    ov_js = json.dumps(overlay_title, ensure_ascii=False)
    ov_fs_js = json.dumps(OVERLAY_FULLSCREEN_TITLE, ensure_ascii=False)
    pop_js = json.dumps(popup_title, ensure_ascii=False)
    pop_fs_js = json.dumps(POPUP_FULLSCREEN_TITLE, ensure_ascii=False)
    toast_js = json.dumps(toast_title, ensure_ascii=False)
    pin_js = "true" if pinned else "false"
    center_js = "true" if anchor_center else "false"
    follow_js = "true" if (spec.follow_target and bool(spec.kind)) else "false"
    target_kind_js = json.dumps(spec.kind, ensure_ascii=False)
    target_pid_js = str(int(spec.pid or 0))
    target_classes_js = json.dumps([c.lower() for c in spec.wm_classes if c], ensure_ascii=False)
    target_title_js = json.dumps((spec.title_hint or "").strip().lower(), ensure_ascii=False)
    self_pid_js = str(int(galanki_pid if galanki_pid is not None else os.getpid()))

    if initial_geometry is not None:
        ix, iy, iw, ih = initial_geometry
        init_geom_js = f"{{ x: {int(ix)}, y: {int(iy)}, width: {int(iw)}, height: {int(ih)} }}"
    else:
        init_geom_js = "null"

    return f"""
const OVERLAY_TITLE = {ov_js};
const OVERLAY_FS_TITLE = {ov_fs_js};
const POPUP_TITLE = {pop_js};
const POPUP_FS_TITLE = {pop_fs_js};
const TOAST_TITLE = {toast_js};
const SIZE_DIALOG_TITLE = {json.dumps(SIZE_DIALOG_TITLE, ensure_ascii=False)};
const SETTINGS_DIALOG_TITLE = {json.dumps(SETTINGS_DIALOG_TITLE, ensure_ascii=False)};
const PINNED = {pin_js};
const ANCHOR_CENTER = {center_js};
const FOLLOW_TARGET = {follow_js};
const TARGET_KIND = {target_kind_js};
const TARGET_PID = {target_pid_js};
const TARGET_CLASSES = {target_classes_js};
const TARGET_TITLE_HINT = {target_title_js};
const GALANKI_PID = {self_pid_js};
const positionService = {json.dumps(position_service)};

let savedOverlayGeom = {init_geom_js};
let anchorOverlayGeom = {init_geom_js};
let placingOverlay = false;
let placingToast = false;
let adjustingZ = false;
let lastSuppressed = null;
let lastFullscreenBoost = null;
let trackedTargets = [];

function isOverlayWindow(w) {{
    return Boolean(w && (w.caption === OVERLAY_TITLE || w.caption === OVERLAY_FS_TITLE));
}}

function isPopupWindow(w) {{
    return Boolean(w && (w.caption === POPUP_TITLE || w.caption === POPUP_FS_TITLE));
}}

function isToastWindow(w) {{
    return Boolean(w && w.caption === TOAST_TITLE);
}}

function isGalAnkiAuxiliary(w) {{
    if (!w) return false;
    if (w.caption === SIZE_DIALOG_TITLE || w.caption === SETTINGS_DIALOG_TITLE) return true;
    // 忽略 GalAnki 覆盖层弹出的右键菜单/工具提示，但刻意放行 GalAnki 主控制台窗口使其能正常盖在 mpv 之上
    if (GALANKI_PID > 0 && w.pid === GALANKI_PID) {{
        if (w.popupWindow || w.tooltip || w.transient || w.modal) return true;
    }}
    return false;
}}

function isSystemChrome(w) {{
    if (!w) return true;
    if (w.desktopWindow || w.dock || w.notification || w.onScreenDisplay || w.criticalNotification || w.tooltip || w.splash) {{
        return true;
    }}
    return false;
}}

function allWindows() {{
    try {{
        return workspace.windowList ? workspace.windowList() : [];
    }} catch (_e) {{
        return [];
    }}
}}

function findOverlayWindow() {{
    const list = allWindows();
    for (let i = 0; i < list.length; i++) {{
        if (isOverlayWindow(list[i])) return list[i];
    }}
    return null;
}}

function findPopupWindow() {{
    const list = allWindows();
    for (let i = 0; i < list.length; i++) {{
        if (isPopupWindow(list[i])) return list[i];
    }}
    return null;
}}

function scoreTargetWindow(w) {{
    if (!w || !TARGET_KIND) return 0;
    if (isOverlayWindow(w) || isPopupWindow(w) || isToastWindow(w) || isGalAnkiAuxiliary(w) || isSystemChrome(w)) return 0;
    if (GALANKI_PID > 0 && w.pid === GALANKI_PID) return 0;

    const rc = String(w.resourceClass || "").toLowerCase();
    const rn = String(w.resourceName || "").toLowerCase();
    const cap = String(w.caption || "").toLowerCase();
    let score = 0;

    if (TARGET_PID > 2 && w.pid === TARGET_PID) {{
        score += 1000;
    }}
    if (TARGET_KIND === "mpv") {{
        if (rc === "mpv" || rc === "io.mpv.mpv" || rn === "mpv" || rc.endsWith(".mpv")) {{
            score += 420;
        }} else if (cap.endsWith(" - mpv") || cap === "mpv") {{
            score += 260;
        }}
    }}
    for (let i = 0; i < TARGET_CLASSES.length; i++) {{
        const c = TARGET_CLASSES[i];
        if (!c) continue;
        if (rc === c || rn === c || (c.length >= 3 && (rc.indexOf(c) >= 0 || rn.indexOf(c) >= 0))) {{
            score += 360;
            break;
        }}
    }}
    if (TARGET_TITLE_HINT && TARGET_TITLE_HINT.length >= 2 && cap.indexOf(TARGET_TITLE_HINT) >= 0) {{
        score += 220;
    }}
    return score;
}}

function findTargetWindow() {{
    if (!FOLLOW_TARGET || !TARGET_KIND) return null;
    const list = allWindows();
    let best = null;
    let bestScore = 0;
    let bestOrder = -1;
    for (let i = 0; i < list.length; i++) {{
        const w = list[i];
        const sc = scoreTargetWindow(w);
        if (sc < 200) continue;
        const ord = typeof w.stackingOrder === "number" ? w.stackingOrder : i;
        const activeBonus = (workspace.activeWindow && w === workspace.activeWindow) ? 20 : 0;
        const total = sc + activeBonus;
        if (total > bestScore || (total === bestScore && ord > bestOrder)) {{
            best = w;
            bestScore = total;
            bestOrder = ord;
        }}
    }}
    return best;
}}

function currentDesktopFor(w) {{
    try {{
        if (workspace.currentDesktopForScreen && w && w.output) {{
            return workspace.currentDesktopForScreen(w.output);
        }}
        if (workspace.currentDesktop) {{
            return workspace.currentDesktop;
        }}
    }} catch (_e) {{}}
    return null;
}}

function sameDesktop(a, b) {{
    if (a === b) return true;
    return Boolean(a && b && a.id && b.id && a.id === b.id);
}}

function desktopListContains(list, targetDesk) {{
    if (!list || !targetDesk) return false;
    for (let i = 0; i < list.length; i++) {{
        if (sameDesktop(list[i], targetDesk)) return true;
    }}
    return false;
}}

function isOnCurrentDesktop(w) {{
    if (!w) return false;
    try {{
        if (w.activities && w.activities.length > 0 && workspace.currentActivity) {{
            if (w.activities.indexOf(workspace.currentActivity) < 0) return false;
        }}
    }} catch (_e) {{}}
    if (w.onAllDesktops) return true;
    const desks = w.desktops;
    if (!desks || desks.length === 0) return true;
    const cur = currentDesktopFor(w);
    if (!cur) return true;
    return desktopListContains(desks, cur);
}}

function sharesDesktop(a, b) {{
    if (!a || !b) return true;
    if (a.onAllDesktops || b.onAllDesktops) return true;
    const da = a.desktops;
    const db = b.desktops;
    if (!da || da.length === 0 || !db || db.length === 0) return true;
    for (let i = 0; i < da.length; i++) {{
        if (desktopListContains(db, da[i])) return true;
    }}
    return false;
}}

function rectsOverlap(a, b) {{
    if (!a || !b) return false;
    if (a.width <= 0 || a.height <= 0 || b.width <= 0 || b.height <= 0) return false;
    return !(a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y);
}}

function notifyTargetState(suppressed, fullscreenBoost) {{
    const s = Boolean(suppressed);
    const f = Boolean(fullscreenBoost);
    if (s === lastSuppressed && f === lastFullscreenBoost) return;
    lastSuppressed = s;
    lastFullscreenBoost = f;
    if (positionService) {{
        try {{
            callDBus(positionService, "{POSITION_PATH}", "{POSITION_INTERFACE}", "syncTargetState",
                     s ? "1" : "0", f ? "1" : "0");
        }} catch (_e) {{}}
    }}
}}

function syncDesktops(ov, target) {{
    if (!ov || !target) return;
    try {{
        const targetAll = Boolean(target.onAllDesktops) || !target.desktops || target.desktops.length === 0;
        if (ov.onAllDesktops !== targetAll) {{
            ov.onAllDesktops = targetAll;
        }}
        if (!targetAll && target.desktops && target.desktops.length > 0) {{
            const cur = ov.desktops || [];
            let same = cur.length === target.desktops.length;
            if (same) {{
                for (let i = 0; i < cur.length; i++) {{
                    if (!sameDesktop(cur[i], target.desktops[i])) {{ same = false; break; }}
                }}
            }}
            if (!same) {{
                ov.desktops = target.desktops;
            }}
        }}
    }} catch (_e) {{}}
}}

function windowsAboveTarget(target) {{
    const list = allWindows();
    const hasNumericOrder = typeof target.stackingOrder === "number";
    const tOrder = hasNumericOrder ? target.stackingOrder : -1;
    const activeW = workspace.activeWindow || null;
    const above = [];
    for (let i = 0; i < list.length; i++) {{
        const w = list[i];
        if (!w || w === target) continue;
        if (w.minimized) continue;
        if (isOverlayWindow(w) || isPopupWindow(w) || isToastWindow(w) || isGalAnkiAuxiliary(w) || isSystemChrome(w)) {{
            continue;
        }}
        if (!sharesDesktop(w, target)) continue;
        const isAbove = hasNumericOrder && typeof w.stackingOrder === "number"
            ? (w.stackingOrder > tOrder)
            : (activeW && w === activeW);
        if (isAbove) {{
            above.push(w);
        }}
    }}
    above.sort((a, b) => (a.stackingOrder || 0) - (b.stackingOrder || 0));
    return above;
}}

function syncTargetFollowing() {{
    if (adjustingZ) return;
    const ov = findOverlayWindow();
    if (!ov) return;
    const pop = findPopupWindow();

    if (!FOLLOW_TARGET || !TARGET_KIND) {{
        adjustingZ = true;
        try {{
            if (ov._galankiMinimized) {{
                ov.minimized = false;
                ov._galankiMinimized = false;
            }}
            if (ov.keepAbove !== PINNED) ov.keepAbove = PINNED;
            if (ov.onAllDesktops !== PINNED) ov.onAllDesktops = PINNED;
            if (pop) {{
                if (pop.minimized) pop.minimized = false;
                if (pop.keepAbove !== PINNED) pop.keepAbove = PINNED;
            }}
            if (lastSuppressed || lastFullscreenBoost) {{
                notifyTargetState(false, false);
            }}
        }} finally {{
            adjustingZ = false;
        }}
        return;
    }}

    const target = findTargetWindow();
    if (!target) {{
        // 播放器窗口尚未映射完成时保持现状，避免闪关
        return;
    }}

    adjustingZ = true;
    try {{
        syncDesktops(ov, target);

        const targetHidden = Boolean(target.minimized) || !isOnCurrentDesktop(target);
        if (targetHidden) {{
            if (ov.keepAbove) ov.keepAbove = false;
            if (!ov.minimized) ov.minimized = true;
            ov._galankiMinimized = true;
            if (pop) {{
                if (pop.keepAbove) pop.keepAbove = false;
                if (!pop.minimized) pop.minimized = true;
            }}
            notifyTargetState(true, false);
            return;
        }}

        const blocking = windowsAboveTarget(target);
        const targetFS = Boolean(target.fullScreen);

        if (blocking.length === 0) {{
            // 目标位于最前（或焦点在覆盖层/查词浮窗/调参窗自身）：恢复显示并高优先级置顶于目标之上
            if (ov._galankiMinimized || ov.minimized) {{
                ov.minimized = false;
                ov._galankiMinimized = false;
            }}
            if (ov.keepAbove !== PINNED) ov.keepAbove = PINNED;
            if (pop) {{
                if (pop.minimized) pop.minimized = false;
                if (pop.keepAbove !== PINNED) pop.keepAbove = PINNED;
            }}
            notifyTargetState(false, PINNED && targetFS);
            return;
        }}

        // 存在其他应用窗口位于目标之上：立即让出最顶层优先级！
        let overlapsOverlay = false;
        const ovGeom = ov.frameGeometry;
        for (let i = 0; i < blocking.length; i++) {{
            if (blocking[i].fullScreen || rectsOverlap(blocking[i].frameGeometry, ovGeom)) {{
                overlapsOverlay = true;
                break;
            }}
        }}

        if (ov.keepAbove) ov.keepAbove = false;
        if (pop && pop.keepAbove) pop.keepAbove = false;

        // 全屏目标被其他应用切走时，直接同步最小化覆盖层 0ms 彻底让位（零 1 帧闪烁），并通知退出 [全屏] 标题
        if ((targetFS || ov.caption === OVERLAY_FS_TITLE) && overlapsOverlay) {{
            if (!ov.minimized) ov.minimized = true;
            ov._galankiMinimized = true;
            if (pop && !pop.minimized) pop.minimized = true;
            notifyTargetState(true, false);
            return;
        }}

        // 窗口模式：恢复可见（支持左右分屏继续看字幕），并通过 raiseWindow 精确排成「目标 < 覆盖层 < 其他应用」
        if (ov._galankiMinimized) {{
            ov.minimized = false;
            ov._galankiMinimized = false;
        }}
        notifyTargetState(overlapsOverlay, false);

        if (workspace.raiseWindow) {{
            const lowestBlockingOrder = typeof blocking[0].stackingOrder === "number" ? blocking[0].stackingOrder : -1;
            const ovOrder = typeof ov.stackingOrder === "number" ? ov.stackingOrder : 999999;
            const tOrder = typeof target.stackingOrder === "number" ? target.stackingOrder : -1;
            if (ovOrder > lowestBlockingOrder || ovOrder < tOrder) {{
                try {{
                    workspace.raiseWindow(ov);
                    for (let i = 0; i < blocking.length; i++) {{
                        workspace.raiseWindow(blocking[i]);
                    }}
                }} catch (_e) {{}}
            }}
        }}
    }} finally {{
        adjustingZ = false;
    }}
}}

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
    if (isOverlayWindow(w)) {{
        w.skipTaskbar = true;
        w.skipPager = true;
        if (!FOLLOW_TARGET || !TARGET_KIND) {{
            w.keepAbove = PINNED;
            w.onAllDesktops = PINNED;
        }}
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
        syncTargetFollowing();
    }} else if (isPopupWindow(w)) {{
        w.skipTaskbar = true;
        w.skipPager = true;
        if (!FOLLOW_TARGET || !TARGET_KIND) {{
            w.keepAbove = PINNED;
            w.onAllDesktops = PINNED;
        }} else {{
            syncTargetFollowing();
        }}
    }} else if (isToastWindow(w)) {{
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

function bindTargetSignals(w) {{
    if (!w || trackedTargets.indexOf(w) >= 0) return;
    trackedTargets.push(w);
    const onState = () => syncTargetFollowing();
    if (w.minimizedChanged) w.minimizedChanged.connect(onState);
    if (w.fullScreenChanged) w.fullScreenChanged.connect(onState);
    if (w.desktopsChanged) w.desktopsChanged.connect(onState);
    if (w.activitiesChanged) w.activitiesChanged.connect(onState);
}}

function trackWindow(w) {{
    if (!w) return;
    applyToWindow(w);
    if (FOLLOW_TARGET && TARGET_KIND && scoreTargetWindow(w) >= 200) {{
        bindTargetSignals(w);
        syncTargetFollowing();
    }}
    if (w.interactiveMoveResizeFinished) {{
        w.interactiveMoveResizeFinished.connect(() => {{
            if (isOverlayWindow(w) && w.frameGeometry) {{
                const g = w.frameGeometry;
                savedOverlayGeom = {{ x: g.x, y: g.y, width: g.width, height: g.height }};
                anchorOverlayGeom = {{ x: g.x, y: g.y, width: g.width, height: g.height }};
                if (positionService) {{
                    callDBus(positionService, "{POSITION_PATH}", "{POSITION_INTERFACE}", "rememberPosition",
                             String(Math.round(g.x)), String(Math.round(g.y)));
                }}
            }}
            syncTargetFollowing();
        }});
    }}
    if (w.captionChanged) {{
        w.captionChanged.connect(() => {{
            applyToWindow(w);
            if (FOLLOW_TARGET && TARGET_KIND && scoreTargetWindow(w) >= 200) {{
                bindTargetSignals(w);
                syncTargetFollowing();
            }}
        }});
    }}
    if (w.frameGeometryChanged) {{
        w.frameGeometryChanged.connect(() => {{
            if (isOverlayWindow(w)) {{
                rememberOverlayPosition(w);
            }} else if (isToastWindow(w)) {{
                positionToastBottomRight(w);
            }}
        }});
    }}
}}

const existing = allWindows();
for (const w of existing) {{
    trackWindow(w);
}}
if (workspace.windowAdded) {{
    workspace.windowAdded.connect(trackWindow);
}}
if (workspace.windowRemoved) {{
    workspace.windowRemoved.connect((w) => {{
        const idx = trackedTargets.indexOf(w);
        if (idx >= 0) trackedTargets.splice(idx, 1);
        syncTargetFollowing();
    }});
}}
if (workspace.windowActivated) {{
    workspace.windowActivated.connect(() => syncTargetFollowing());
}}
if (workspace.stackingOrderChanged) {{
    workspace.stackingOrderChanged.connect(() => syncTargetFollowing());
}}
if (workspace.currentDesktopChanged) {{
    workspace.currentDesktopChanged.connect(() => syncTargetFollowing());
}}
if (workspace.currentActivityChanged) {{
    workspace.currentActivityChanged.connect(() => syncTargetFollowing());
}}
syncTargetFollowing();
""".strip() + "\n"


class KWinOverlayPinner(QObject):
    """背景非同步管理 KDE Plasma Wayland KWin 6 动态置顶与目标窗口跟随脚本的生命周期。"""

    position_changed = Signal(int, int)
    target_state_changed = Signal(bool, bool)  # (suppressed, fullscreen_boost)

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
        self._target_spec: TargetWindowSpec = TargetWindowSpec()
        self._active: bool = False
        self._closed: bool = False
        self._position_bus = None
        if self.is_supported:
            from PySide6.QtDBus import QDBusConnection

            bus = QDBusConnection.sessionBus()
            if bus.registerObject(
                POSITION_PATH,
                POSITION_INTERFACE,
                self,
                QDBusConnection.RegisterOption.ExportAllSlots,
            ):
                self._position_bus = bus

    @Slot(str, str)
    def rememberPosition(self, x: str, y: str) -> None:
        try:
            px, py = int(x), int(y)
        except ValueError:
            return
        if -(2**31) <= px < 2**31 and -(2**31) <= py < 2**31:
            self.position_changed.emit(px, py)

    @Slot(str, str)
    def syncTargetState(self, suppressed: str, fullscreen_boost: str) -> None:
        self.target_state_changed.emit(suppressed == "1", fullscreen_boost == "1")

    @property
    def reports_position(self) -> bool:
        return self._position_bus is not None

    @property
    def is_supported(self) -> bool:
        return is_kde_wayland_kwin_available()

    @property
    def target_spec(self) -> TargetWindowSpec:
        return self._target_spec

    def set_target_window(self, spec: TargetWindowSpec, *, initial_geometry: tuple[int, int, int, int] | None = None) -> None:
        """更新覆盖层绑定的目标 mpv / Galgame 窗口元数据，并在变化时异步重载 KWin 跟随脚本。"""
        if spec == self._target_spec:
            return
        self._target_spec = spec
        if not self.is_supported or self._closed:
            return
        threading.Thread(
            target=self._apply_sync,
            args=(initial_geometry, True),
            daemon=True,
        ).start()

    def set_follow_target(self, enabled: bool) -> None:
        """动态开关「跟随目标最小化与窗口层级」模式。"""
        want = bool(enabled)
        if self._target_spec.follow_target == want:
            return
        self._target_spec = TargetWindowSpec(
            kind=self._target_spec.kind,
            pid=self._target_spec.pid,
            wm_classes=self._target_spec.wm_classes,
            title_hint=self._target_spec.title_hint,
            follow_target=want,
        )
        if not self.is_supported or self._closed:
            return
        threading.Thread(
            target=self._apply_sync,
            args=(None, True),
            daemon=True,
        ).start()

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
            spec = self._target_spec
            # 仅当用户主动关闭「跟随播放器」时才回退为常规标题全局强制 OverlayLayer
            force_always = pinned and (not spec.follow_target)
            ensure_kwin_overlay_layer_rule(
                enabled=pinned,
                reconfigure=True,
                force_overlay_always=force_always,
            )
            self._unload_locked(qdbus, KWIN_PLUGIN_NAME)

            js = build_kwin_pin_script(
                overlay_title=self.overlay_title,
                popup_title=self.popup_title,
                pinned=pinned,
                initial_geometry=initial_geometry,
                position_service=self._position_bus.baseService() if self._position_bus else "",
                target_spec=spec,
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
        with self._lock:
            self._closed = True
            if self._position_bus is not None:
                self._position_bus.unregisterObject(POSITION_PATH)
                self._position_bus = None
            if self._active:
                qdbus = _find_qdbus()
                if qdbus:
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
