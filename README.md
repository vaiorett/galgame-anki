<div align="center">
  <img src="galgame_anki/data/galanki.png" alt="GalAnki Logo" width="112" />
  <h1>GalAnki</h1>
  <p><strong>边玩生肉 Galgame、看 mpv 本地日/英影视，边系统化学习日英双语的一键 Anki 沉浸伴读工具</strong></p>

  <p>
    <a href="https://github.com/vaiorett/galgame-anki/actions/workflows/ci.yml">
      <img src="https://github.com/vaiorett/galgame-anki/actions/workflows/ci.yml/badge.svg" alt="CI" />
    </a>
    <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/GUI-PySide6%20(Qt6)-41CD52?logo=qt&logoColor=white" alt="PySide6" />
    <img src="https://img.shields.io/badge/Desktop-KDE%20Plasma%206%20Wayland-1D99F3?logo=kde&logoColor=white" alt="KDE Plasma 6 Wayland" />
  </p>
</div>

---

融合 **Refold 沉浸输入** × **三阶段登楼撤梯（Lv.1 → Lv.2 → Lv.3）** × **Amber.L 日语底层逻辑结构** × **FSRS 防爆仓**，专为 **Linux（Fedora / KDE Plasma 6 Wayland + Wine + PipeWire + Flatpak）** 深度打磨：**纯离线核心引擎、零付费 AI API、零空闲 CPU 轮询（静音护眼）**。

---

## 核心特性

| 模块 | 能力亮点 |
| :--- | :--- |
| **🎮 Galgame & mpv 日英双语字幕流** | 一键日区启动 Wine 游戏并注入 `TextractorCLI`；完整支持 **Flatpak `io.mpv.Mpv`** 与原生 `mpv` IPC（自动隐藏/恢复原字幕、ASS/SRT 标签清洗、**多句合并 `Ctrl+J`**、无字幕片段自动倍速、句尾自动暂停与重播、播放器关闭自动隐藏覆盖层）。 |
| **🪟 KWin 6 智能目标跟随与动态层级** | 双段精细 `kwinrulesrc` + 纯事件驱动 KWin 6 脚本（0% 空闲 CPU）：**目标最小化或切换虚拟桌面时同步隐藏/还原**；其他应用切至播放器上方时自动降级维持 **`目标 < 覆盖层 < 其他应用`**（支持左右分屏零遮挡），仅目标全屏且置顶时按需提升，Alt+Tab 0ms 让位。 |
| **🇬🇧⇄🇯🇵 英文影视沉浸 & 英日联动学习** | 自动识别英文字幕，内置 **77 万+ 离线 ECDICT 权威英汉词典（全量 IPA 国际音标 + 考纲星级 + 词族派生）**、417 条精选英日中核心库与和制英语陷阱提示、**离线英文 SVO 骨架拆解 + 30 组「英 ⇄ 日」语法桥接**、全屏**英日双轨字幕**，并支持原地翻面查日语并双牌组独立收录（`Galgame日语` / `英语影视`）。 |
| **🎨 六大认知家族悬停联想图形（115+ 矢量图）** | 原生 QPainter `<0.5ms` 静态抗锯齿直绘（零定时动画、深浅护眼双主题自适应）：涵盖 **36 种空间与方位意象（动词短语自动继承）**、**24 种动作力学简图**、**12 维程度/频率/情态光谱标尺**、**10 种情绪微表情**、**14 种时间轴与逻辑流图**、**20 种具象概念图标**与 **82 词根 × 70 词缀积木拼装**，同步支持 **日语 16+ 核心助词空间图式** 与实词联想图。 |
| **🧠 Amber.L 零摩擦首页 & 逻辑思维导图** | 6 阶 26 关渐进式日语底层逻辑路线图、每日热身微测、可缩放互动逻辑思维导图（将 26 关、173 条 N5→N1 句型、96 节官方课程、37 份离线速查主题与当前实战台词实时关联）。 |
| **🎙️ 游戏纯人声解包・1T 矿场・Anki 安全整理** | 免全盘解包直读 Kirikiri `.xp3`（含 CxDec）与 M2 `.scn` PSB，提取 **0% BGM 纯人声** 并按角色分轨导出浓缩听力 MP3+LRC；内置 **💎 1T 黄金句矿场**、**一秒一键收录（轻盈提示 + 6 秒撤销）** 及 **Anki 牌组安全整理与去重工具**（保留复习记录更丰富的卡片，自动保护英文卡）。 |

---

## 实机预览

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/overlay-english-graph.png" alt="全屏英日双轨字幕与悬停联想记忆图谱" />
      <p align="center"><sub>全屏透明英日双轨字幕：悬停秒出国际音标、本句语法胶囊与原生矢量联想记忆微图谱</sub></p>
    </td>
    <td width="50%">
      <img src="docs/images/hover-visual-motifs.png" alt="六大认知家族悬停联想图形" />
      <p align="center"><sub>六大认知视觉原型：动作力学简图（护盾 / 倾倒 / 声波）与动词短语空间意象继承</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/images/hover-ja-particles.png" alt="日语助词空间意象与实词音调联动" />
      <p align="center"><sub>日语助词空间逻辑（で / に / のに）+ 高低音调曲线 + 反向英文巩固联动</sub></p>
    </td>
    <td width="50%">
      <img src="docs/images/mindmap-home.png" alt="Amber.L 日语底层逻辑思维导图" />
      <p align="center"><sub>交互式日语底层逻辑思维导图：实时点亮当前台词涉及的核心语法与因果脉络</sub></p>
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/images/overlay-zorder-follow.png" alt="KWin 6 目标窗口跟随与动态层级策略" width="92%" />
  <br />
  <sub>KDE Plasma 6 Wayland 事件驱动目标窗口跟随：自动同步最小化、虚拟桌面与动态三维层级让位</sub>
</p>

---

## 快速安装与启动

### 1. 环境需求（Fedora / Arch / Ubuntu Linux）
- **Python 3.11+**、`PySide6`、`httpx`、`janome`
- **Anki**（含 [AnkiConnect](https://ankiweb.net/shared/info/2055492159) `2055492159`，建议在牌组选项启用 **FSRS**）
- **选配工具**：`wine`（Galgame）、`mpv` 或 Flatpak `io.mpv.Mpv`（本地影视）、`ffmpeg`（音频/抽帧）、`spectacle`（KDE 静默截图）、`tesseract`（OCR）

```bash
pip install --user PySide6 httpx janome
```

### 2. 下载并安装到系统应用菜单（免开终端）
```bash
git clone https://github.com/vaiorett/galgame-anki.git
cd galgame-anki
chmod +x run.sh install-desktop.sh
./install-desktop.sh
```
执行后，在 KDE 开始菜单 / 应用启动器搜索 **「GalAnki」** 即可点击樱花图标启动，也可右键固定到任务栏。

### 3. 命令行参数（可选）
```bash
./run.sh              # 启动 GalAnki
./run.sh --window     # 强制显示主控制台窗口
./run.sh --diagnose   # 诊断 Wayland / KWin / Wine / Anki / mpv / FFmpeg 环境
./run.sh --init-anki  # 一键同步 Anki 牌组与原生护眼三阶段卡片模板
./run.sh --demo       # 载入演示台词体验完整流程
```

---

## 常用快捷键

| 快捷键 | 功能 |
| :--- | :--- |
| `Ctrl + M` / `Ctrl + Enter` | 一键直写当前词条至 Anki（轻盈提示，支持 6 秒 `↩ 撤回`） |
| `Ctrl + Shift + Enter` / `Shift + 点击收录` | 打开 Refold 精炼制卡编辑窗手动挑选释义与语境 |
| `Ctrl + P` | 试听当前台词的原声语音 |
| `Ctrl + J` | 合并上一句与本句台词（连同 `mpv` 时间轴原声一并合并） |
| `Ctrl + Shift + M` | 打开 **💎 1T 黄金句矿场** 从已解包剧本高效挖矿 |
| `Ctrl + B` | 打开 N5→N1 语法技能树与 30 秒离线速查表 |
| `Ctrl + 1` / `2` / `3` | 切换登楼撤梯阶段（Lv.1 假名辅助 / Lv.2 1T 双语 / Lv.3 日日单语） |
| `Ctrl + Q` | 完全退出 GalAnki（平时点 `✕` 收进系统托盘） |

> 覆盖层支持右键快捷调参菜单（字幕描边/阴影/颜色/字号、滑杆微调窗口尺寸、英日双轨开关、联想图形开关、`跟随播放器最小化与层级` 开关），所有设置自动持久化并带 `.bak` 容灾备份。

---

## 项目架构

```text
galgame-anki/
├── galgame_anki/
│   ├── main.py                # CLI 与 GUI 入口
│   ├── config.py              # 持久化配置 (~/.config/galgame-anki/config.json + .bak 自动恢复)
│   ├── core/                  # 分词、活用还原、SQLite 词典/ECDICT、英日联动、视觉原型引擎、离线路线图与思维导图、纯人声索引、Anki 整理
│   ├── adapters/              # Textractor Hook、XP3+CxDec/PSB 解析、mpv IPC、KWin 6 目标跟随与动态层级、FFmpeg 媒体、OCR
│   ├── ui/                    # 主控制台、覆盖层、悬停查词与 QPainter 联想图谱、Amber 首页、交互思维导图、滑杆设置与制卡窗
│   └── data/                  # 高频口语词表、417 条英日桥接词典、N5→N1 语法蓝图、官方课程、樱花图标
├── tests/                     # 160+ 项单元与 PySide6 Offscreen 自动化测试（内置沙箱隔离，零污染用户配置）
├── docs/images/               # 实机功能与架构预览图
├── .github/workflows/ci.yml   # GitHub Actions 自动化无头测试与代码守卫
├── run.sh                     # 启动脚本
├── install-desktop.sh         # XDG 桌面快捷方式与樱花图标安装脚本
└── AGENTS.md                  # AI 协作交接与开发守卫规范
```

---

## 运行测试

测试套件内置沙箱隔离（`QT_QPA_PLATFORM=offscreen` 下自动隔离配置与数据目录，绝不触碰你的真实 `config.json` 或词典库）：

```bash
GALANKI_DISABLE_ONLINE_TRANSLATE=1 QT_QPA_PLATFORM=offscreen \
python3 -m unittest discover -s tests -q
```
