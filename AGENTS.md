# AGENTS.md — GalAnki 项目交接与开发规范

本文件供接手此项目的任何 AI 编程助手（Antigravity / Claude Code / Codex / Cursor / Gemini CLI 等）快速掌握架构、用户偏好、硬性守卫约束与本机环境细节。

---

## 1. 项目定位与硬性守卫（务必遵守，切勿踩雷）

- **项目路径**：`/home/vaiorett/Projects/galgame-anki`（独立项目，切勿改动其他工作区目录）
- **核心定位**：边玩生肉 Galgame、看 `mpv` 本地日/英影视，边系统化学习日语与英语的一键 Anki 沉浸伴读工具（Refold 沉浸输入 × 登楼撤梯三阶段 × Amber.L 底层逻辑 × FSRS）。

### 不可违背的用户约束
1. **100% 简体中文**：全部界面文案、提示、文档与用户沟通统一使用**简体中文**（除日语/英语学习语料本身）。
2. **护眼美学与字重硬性上限**：
   - 双主题（`暖墨护眼` / `暖纸护眼`）均采用低眩光暖色调，字幕提供黑色描边与柔和阴影，避免刺眼纯白。
   - **全仓 `galgame_anki/ui/*.py` 严禁出现 `font-weight: bold` 或 `font-weight > 500`**（CI 与单元测试均强制拦截）。
3. **零空闲 CPU 轮询与低风扇噪音**：
   - 严禁在 UI/覆蓋层/联想图谱中使用常驻 `QTimer` 动画或高频轮询；KWin 6 目标跟随必须保持纯事件驱动（0% 空闲 CPU）。
   - 所有原生 QPainter 联想图形必须全静态抗锯齿绘制（单次 `paintEvent < 0.5ms`）。
4. **用户个人配置与词典数据绝对安全**：
   - **严禁覆盖** `~/.config/galgame-anki/config.json`（仅用户主动在 UI 修改时保存，内置 `config.json.bak` 自动容灾与 `AppConfig._source_path` 绑定，测试与 `offscreen` 模式自动隔离到临时沙箱）。
   - 刷新 `~/.config/kwinrulesrc` 时必须逐段原样保留用户的其他规则（如 Obsidian / mpv / FlClash 等），且仅按 `\n` 切行避免拆分特殊字符。
   - 离线 `dictionaries.db` 中的用户日语词典与 77 万+ ECDICT 词条不可误删。
5. **禁止付费 AI API 与浏览器字幕插件**：仅保留免费「复制 AI 提问词」贴给网页版 Gemini / ChatGPT，不接入付费 API Key，不添加浏览器扩展同步。
6. **Anki 卡片模板与双语牌组隔离**：
   - 模板严格继承 Anki 原生昼夜主题；依靠 `{{Tags}}` 中的 `lang-en` 自动切换英文卡片布局（零新增字段，对已有日语旧卡 100% 兼容）。
   - `AnkiUnifier` 整理/安全去重日语牌组时必须保护 `lang-en` 英文卡；去重优先保留复习记录更丰富的卡片。
7. **极简伴读与静默交互**：
   - 悬停查词收录采用零卡顿异步写入 + 轻盈微提示（可 6 秒撤回），按住 `Shift` 点击才打开精炼制卡窗；悬停查词不展示多余的「（日英备援）」字样。

---

## 2. 本机参考环境

- **OS / 桌面**：Fedora Linux、KDE Plasma 6 Wayland（`kwin_wayland 6.8.x`、HiDPI 1.5x）
- **Python / 依赖**：Python 3.11+（本机 3.15）、`PySide6`、`httpx`、`janome`
- **Anki**：Flatpak `net.ankiweb.Anki` + AnkiConnect (`2055492159`, `http://127.0.0.1:8765`)，启用 FSRS
- **mpv**：Flatpak `io.mpv.Mpv` 或原生 `mpv`（IPC `/tmp/galanki-mpv.sock`）
- **选配工具**：`ffmpeg`、`spectacle`、`tesseract`、`wine`、`qdbus`

---

## 3. 代码架构导览

```text
galgame_anki/
├── main.py                      # CLI 与 GUI 入口（--window / --diagnose / --init-anki / --demo）
├── config.py                    # AppConfig 持久化、源路径绑定、.bak 容灾与测试沙箱隔离
├── core/
│   ├── tokenizer.py             # 日英双语分词（Janome + 口语/活用合并 + 英文识别与 1T 检测）
│   ├── deinflector.py           # 日语规则活用还原
│   ├── dictionary.py            # SQLite 词典引擎（RLock 线程安全、Yomitan 导入、ECDICT 77 万+ 集成、语义去重）
│   ├── english_bridge.py        # 英日联动查词引擎（全量 IPA、语义三角交叉验证、和制英语提示、词族与内存缓存）
│   ├── english_grammar.py       # 离线英文 SVO 骨架拆解 + 30 组「英 ⇄ 日」语法桥接
│   ├── visual_motifs.py         # 六大认知家族 115+ 矢量视觉原型 + 82 词根×70 词缀积木 + 日语助词意象
│   ├── context_meaning.py       # 语境直觉释义与词性重排
│   ├── context_disambiguator.py # 句子语境与结构消歧
│   ├── word_associations.py     # 离线日语词汇联想记忆树
│   ├── grammar_engine.py        # 离线 N5→N1 173 条句型 + 24 助词 + 语序骨架 + 免费译文/AI 提问词
│   ├── study_map.py / study_steps.py / mind_map.py / japanese_reference.py
│   │                            # Amber.L 6 阶 26 关路线图、因果依赖思维导图与 37 份离线速查（LRU 缓存）
│   ├── anki_client.py / anki_templates.py / anki_unifier.py
│   │                            # AnkiConnect、原生双语模板（lang-en 自适应）、牌组统一与安全去重
│   ├── pitch_accent.py          # 东京式音调拆解与 SVG 曲线生成
│   ├── voice_pack.py / sentence_bank.py / sentence_store.py / learning_progress.py
├── adapters/
│   ├── window_pin.py            # KWin 6 双段 kwinrulesrc + 纯事件驱动目标跟随/最小化/虚拟桌面/动态 Z-Order
│   ├── mpv_bridge.py            # Flatpak/原生 mpv IPC（含 pid/media-title 追踪、ASS/SRT 清洗、原字幕显隐恢复）
│   ├── hook_engine.py           # TextractorCLI 注入与线程去重
│   ├── xp3_psb.py               # Kirikiri XP3（含 CxDec）+ M2 PSB 纯 Python 解析
│   ├── media_utils.py / linux_wayland.py / ocr_engine.py / text_sources.py / windows.py
├── ui/
│   ├── main_window.py           # 控制台核心、系统托盘伴读、三模式视图（Amber 首页 / 思维导图 / 实战伴读）
│   ├── overlay_window.py        # 透明/遮罩覆盖层（描边阴影、右键快捷调参、滑杆尺寸调节、目标跟随开关）
│   ├── lookup_popup.py          # 查词详情面板 & 悬停浮窗（含原地翻面查日语、本句语法胶囊）
│   ├── word_memory_graph.py     # 原生 QPainter 悬停联想微图谱与六大视觉原型画布
│   ├── amber_home_widget.py     # Amber.L 零摩擦开始页（每日热身 + 路线图）
│   ├── mind_map_widget.py       # 交互式日语底层逻辑思维导图画布
│   ├── settings_dialog.py       # 滑杆 + 即时 Apply 设置窗
│   ├── theme.py                 # 暖墨护眼 / 暖纸护眼双主题与全局 QSS
│   └── sentence_widget.py / toast_widget.py / card_forge_dialog.py / blueprint_dialog.py / extra_dialogs.py / ...
└── data/
    ├── galanki.png / galanki.svg  # 自然简约樱花应用图标
    ├── core_spoken_dict.json      # 高频口语优先词表
    ├── english_bridge_dict.json   # 417 条精选英日中核心联动词典
    ├── grammar_blueprint.json     # N5→N1 句型与助词数据
    ├── official_lessons.json      # 96 节官方课程映射
    ├── reference_topics.json      # 离线速查主题库
    └── starter_dict.json / game_difficulty_guide.json
```

---

## 4. 关键技术护城河（修改时务必保留）

1. **KWin 6 双段窗口规则 + 动态 Z-Order**（`adapters/window_pin.py`）：
   - `[galanki-overlay-layer]`（常规标题）**不写死** `above=true` / `layer=overlay`，仅靠 KWin JS 脚本动态控制 `keepAbove` 与 `raiseWindow`，形成真正的 `目标 < 覆盖层 < 其他应用` 层级。
   - `[galanki-overlay-fullscreen-layer]`（`[全屏]` 标题）仅当目标全屏且未被遮挡时由 D-Bus `syncTargetState` 激活；Alt+Tab 切出 0ms 退让。
   - 切勿强制回退 `QT_QPA_PLATFORM=xcb`（会破坏 Wayland 1.5x HiDPI 清晰度）。
2. **字幕描边渲染**：使用 FreeType 原生双通道描边，禁止回退到 `OddEvenFill` 路径（会在可变字体笔画交叉处产生镂空破损）。
3. **覆盖层换句防残影**：`InteractiveSentenceWidget.clear_tokens()` 必须先 `w.hide(); w.setParent(None)` 再 `w.deleteLater()`。
4. **冷启动与高频查询缓存**：
   - `japanese_reference.py`（`reference_topics` / `official_topics`）、`mind_map.py`（句型与速查主题索引）、`window_pin.py`（`_find_qdbus`）与 `english_bridge.py`（`_ja_meta_mem` / `_word_family_mem`）均已做线程安全缓存，改动数据源时需同步失效缓存。

---

## 5. 常用开发与验证命令

```bash
# 启动应用
/home/vaiorett/Projects/galgame-anki/run.sh

# 运行全量单元测试 + Offscreen GUI 测试（自动沙箱隔离，零污染用户配置）
GALANKI_DISABLE_ONLINE_TRANSLATE=1 QT_QPA_PLATFORM=offscreen \
python3 -m unittest discover -s /home/vaiorett/Projects/galgame-anki/tests -q
```
