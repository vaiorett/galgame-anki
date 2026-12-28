#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_SVG_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
ICON_PNG_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"

mkdir -p "$APP_DIR" "$ICON_SVG_DIR" "$ICON_PNG_DIR"

# 1. 安装矢量图标与 256px 高清樱花 PNG 图标
cp "${SCRIPT_DIR}/galgame_anki/data/galanki.svg" "${ICON_SVG_DIR}/galanki.svg"
if [ -f "${SCRIPT_DIR}/galgame_anki/data/galanki.png" ]; then
    QT_QPA_PLATFORM=offscreen python3 - "${SCRIPT_DIR}/galgame_anki/data/galanki.png" "${ICON_PNG_DIR}/galanki.png" <<'PY' 2>/dev/null || cp "${SCRIPT_DIR}/galgame_anki/data/galanki.png" "${ICON_PNG_DIR}/galanki.png"
import sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

img = QImage(sys.argv[1])
if not img.isNull():
    img.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation).save(sys.argv[2], "PNG")
else:
    raise SystemExit(1)
PY
else
    QT_QPA_PLATFORM=offscreen python3 - "${SCRIPT_DIR}/galgame_anki/data/galanki.svg" "${ICON_PNG_DIR}/galanki.png" <<'PY' 2>/dev/null || true
import sys
from PySide6.QtCore import QSize
from PySide6.QtGui import QGuiApplication, QIcon

app = QGuiApplication([])
pm = QIcon(sys.argv[1]).pixmap(QSize(256, 256))
if not pm.isNull():
    pm.save(sys.argv[2], "PNG")
PY
fi

# 2. 创建标准 XDG .desktop 菜单快捷方式（无需打开终端）
cat > "${APP_DIR}/galanki.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=GalAnki
Name[zh_CN]=GalAnki 沉浸伴读
Name[zh_TW]=GalAnki 沉浸伴讀
GenericName=Japanese & English Immersion Anki Tool
GenericName[zh_CN]=Galgame・mpv 日英沉浸学习与 Anki 制卡
GenericName[zh_TW]=Galgame・mpv 日英沉浸學習與 Anki 製卡
Comment=边玩 Galgame、看 mpv 本地日英影视边系统化学习的一键 Anki 工具
Exec=${SCRIPT_DIR}/run.sh
Path=${SCRIPT_DIR}
Icon=galanki
Terminal=false
StartupNotify=true
StartupWMClass=galanki
Categories=Education;Languages;
Keywords=GalAnki;galgame;japanese;english;anki;mpv;ocr;日语;英语;学习;
EOF

chmod +x "${SCRIPT_DIR}/run.sh" "${APP_DIR}/galanki.desktop"

# 3. 刷新桌面应用程序菜单与图标缓存
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APP_DIR" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" 2>/dev/null || true
command -v kbuildsycoca6 >/dev/null 2>&1 && kbuildsycoca6 --noincremental 2>/dev/null || true

echo "✅ 已在系统应用程序菜单创建「GalAnki 沉浸伴读」快捷方式：${APP_DIR}/galanki.desktop"
