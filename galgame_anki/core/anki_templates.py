"""Refold 三阶段「登楼撤梯」习得型 Anki 卡片模板（严格沿用 Anki 原生默认日间/夜间主题）。

严格还原 galgame.dev/topic/639 方法论与 SuperMemo 最小信息原则：
- 音画情景优先（声优原声 + 当下游戏/动画 CG 截图直接唤醒剧情记忆）
- Lv.1 五十音与读音破冰：正面先自己念 → 背面超大平假名读音 + 极简 1 行核心意思 + 原声跟读
- Lv.2 精细沉浸 1T 句卡：正面纯粹原句【焦点词】→ 背面音画 + 精炼 1 条本句释义 + 本句语境理解 + 语序句型骨架
- Lv.3 登楼撤梯单语思维：背面以精炼日日单语释义为主，双语与整句理解自动收进安全网折叠区
"""

from __future__ import annotations

NOTE_TYPE_NAME = "GalImmersion-OneClick"

NOTE_FIELDS: list[str] = [
    "TargetWord",
    "TargetReading",
    "PitchAccent",
    "PitchGraph",
    "Sentence",
    "SentenceFurigana",
    "SentenceTranslation",
    "DefinitionBilingual",
    "DefinitionMonolingual",
    "SentenceAudio",
    "Screenshot",
    "AIGrammarNotes",
    "RelatedWords",
    "SourceGame",
    "StageMode",
    "WordUsage",
]

# 严格继承 Anki 原生默认底色与文字色（日间/夜间模式自动融合，绝不硬写突兀色块）
CARD_CSS = """
.card {
  font-family: "Noto Sans CJK JP", "Hiragino Sans", "Yu Gothic UI", "Meiryo", sans-serif;
  font-size: 18px;
  line-height: 1.75;
  text-align: left;
  padding: 16px 20px;
  max-width: 680px;
  margin: 0 auto;
}

.gal-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  opacity: 0.55;
  margin-bottom: 12px;
}

.sentence-box {
  font-size: 26px;
  line-height: 1.8;
  padding: 6px 2px 8px 2px;
  letter-spacing: 0.02em;
}

.sentence-box .focus-word {
  font-weight: 500;
  text-decoration: underline;
  text-underline-offset: 5px;
  text-decoration-thickness: 2px;
  padding: 0 3px;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.14);
}

.furigana-hint {
  font-size: 17px;
  opacity: 0.85;
  margin-top: 4px;
}

ruby rt {
  font-size: 0.56em;
  opacity: 0.78;
}

.scene-stage {
  margin: 12px 0;
  text-align: center;
}

.scene-stage img {
  max-width: 100%;
  max-height: 270px;
  border-radius: 10px;
  border: 1px solid rgba(127, 127, 127, 0.22);
}

.audio-row {
  margin: 8px 0 6px 0;
  display: flex;
  align-items: center;
  gap: 10px;
}

.divider {
  border: none;
  border-top: 1px solid rgba(127, 127, 127, 0.22);
  margin: 14px 0;
}

/* Lv.1 破冰超大读音焦点 */
.lv1-reading-hero {
  font-size: 32px;
  font-weight: 500;
  letter-spacing: 0.04em;
  margin: 4px 0 6px 0;
}

.word-header {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
}

.target-word {
  font-size: 27px;
  font-weight: 500;
}

.target-reading {
  font-size: 19px;
  opacity: 0.82;
}

.pitch-badge {
  font-size: 13px;
  padding: 1px 7px;
  border-radius: 6px;
  border: 1px solid rgba(127, 127, 127, 0.3);
  opacity: 0.78;
}

/* AJATT 风格高低音调视觉曲线与四型语义色（严格相容 Anki 原生日间／夜间主题） */
.pitch-graph-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin: 4px 0 12px 0;
}

.pitch-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 8px 2px 4px;
  border-radius: 8px;
  background: rgba(127, 127, 127, 0.06);
  border: 1px solid rgba(127, 127, 127, 0.16);
}

.pitch-svg {
  display: inline-block;
  vertical-align: middle;
}

.pitch-chip-tag {
  font-size: 11.5px;
  font-weight: 500;
  padding: 1px 6px;
  border-radius: 5px;
  border: 1px solid currentColor;
}

.pt-heiban .pt-line, .pt-heiban .pt-dash, .pt-heiban .pt-drop-ring, .pt-heiban .pt-particle { stroke: #2563eb; }
.pt-heiban .pt-dot { fill: #2563eb; }
.pt-tag-heiban { color: #2563eb; background: rgba(37, 99, 235, 0.10); }

.pt-atamadaka .pt-line, .pt-atamadaka .pt-dash, .pt-atamadaka .pt-drop-ring, .pt-atamadaka .pt-particle { stroke: #dc2626; }
.pt-atamadaka .pt-dot { fill: #dc2626; }
.pt-tag-atamadaka { color: #dc2626; background: rgba(220, 38, 38, 0.10); }

.pt-nakadaka .pt-line, .pt-nakadaka .pt-dash, .pt-nakadaka .pt-drop-ring, .pt-nakadaka .pt-particle { stroke: #d97706; }
.pt-nakadaka .pt-dot { fill: #d97706; }
.pt-tag-nakadaka { color: #d97706; background: rgba(217, 119, 6, 0.11); }

.pt-odaka .pt-line, .pt-odaka .pt-dash, .pt-odaka .pt-drop-ring, .pt-odaka .pt-particle { stroke: #059669; }
.pt-odaka .pt-dot { fill: #059669; }
.pt-tag-odaka { color: #059669; background: rgba(5, 150, 105, 0.10); }

.nightMode .pt-heiban .pt-line, .nightMode .pt-heiban .pt-dash, .nightMode .pt-heiban .pt-drop-ring, .nightMode .pt-heiban .pt-particle { stroke: #589cf5; }
.nightMode .pt-heiban .pt-dot { fill: #589cf5; }
.nightMode .pt-tag-heiban { color: #589cf5; background: rgba(88, 156, 245, 0.16); }

.nightMode .pt-atamadaka .pt-line, .nightMode .pt-atamadaka .pt-dash, .nightMode .pt-atamadaka .pt-drop-ring, .nightMode .pt-atamadaka .pt-particle { stroke: #f87171; }
.nightMode .pt-atamadaka .pt-dot { fill: #f87171; }
.nightMode .pt-tag-atamadaka { color: #f87171; background: rgba(248, 113, 113, 0.16); }

.nightMode .pt-nakadaka .pt-line, .nightMode .pt-nakadaka .pt-dash, .nightMode .pt-nakadaka .pt-drop-ring, .nightMode .pt-nakadaka .pt-particle { stroke: #fbbf24; }
.nightMode .pt-nakadaka .pt-dot { fill: #fbbf24; }
.nightMode .pt-tag-nakadaka { color: #fbbf24; background: rgba(251, 191, 36, 0.16); }

.nightMode .pt-odaka .pt-line, .nightMode .pt-odaka .pt-dash, .nightMode .pt-odaka .pt-drop-ring, .nightMode .pt-odaka .pt-particle { stroke: #34d399; }
.nightMode .pt-odaka .pt-dot { fill: #34d399; }
.nightMode .pt-tag-odaka { color: #34d399; background: rgba(52, 211, 153, 0.16); }

.core-meaning {
  padding: 11px 15px;
  border-radius: 9px;
  border-left: 3.5px solid rgba(127, 127, 127, 0.48);
  background: rgba(127, 127, 127, 0.07);
  margin-bottom: 10px;
  white-space: pre-wrap;
  font-size: 19px;
  line-height: 1.65;
}

.meaning-label {
  font-size: 12px;
  font-weight: 500;
  opacity: 0.6;
  margin-bottom: 3px;
}

.context-quote {
  padding: 8px 13px;
  border-radius: 8px;
  border: 1px solid rgba(127, 127, 127, 0.2);
  background: rgba(127, 127, 127, 0.04);
  margin-bottom: 10px;
  font-size: 16px;
  opacity: 0.9;
}

details.fold-box {
  border: 1px solid rgba(127, 127, 127, 0.2);
  background: rgba(127, 127, 127, 0.04);
  border-radius: 8px;
  padding: 8px 12px;
  margin-top: 10px;
  font-size: 15px;
}

details.fold-box summary {
  cursor: pointer;
  font-weight: 500;
  opacity: 0.78;
  outline: none;
}

.grammar-body {
  margin-top: 8px;
  line-height: 1.7;
  font-size: 14.5px;
}

.rel-group {
  margin-bottom: 8px;
}

.rel-title {
  font-size: 12.5px;
  font-weight: 500;
  opacity: 0.72;
  margin-bottom: 3px;
}

.rel-group ul {
  margin: 0;
  padding-left: 18px;
}

.rel-group li {
  margin: 2px 0;
}

/* 三阶段精准分层（登楼撤梯） */
.stage-lv1 .lv23-only { display: none; }
.stage-lv2 .lv1-only, .stage-lv3 .lv1-only { display: none; }
.stage-lv1 .primary-mono, .stage-lv2 .primary-mono { display: none; }
.stage-lv1 .secondary-bi, .stage-lv2 .secondary-bi { display: none; }
.stage-lv3 .primary-bi { display: none; }
.stage-lv3 .secondary-mono { display: none; }
.stage-lv3 .context-primary { display: none; }
.stage-lv1 .context-fold, .stage-lv2 .context-fold { display: none; }

/* 英文视频联想卡专属排版（依赖 Anki 原生 Tags 中的 lang-en，零新字段，对日语旧卡 100% 零影响） */
.is-en-card .ja-reading-bracket { display: none; }
.is-en-card .target-reading {
  font-family: "DejaVu Sans", "Noto Sans", "Segoe UI", sans-serif;
  font-size: 18px;
  letter-spacing: 0.01em;
}
.is-en-card .pitch-graph-row { display: none; }
.is-en-card.stage-lv3 .primary-bi { display: block; }
.is-en-card.stage-lv3 .secondary-bi { display: none; }
.is-en-card.stage-lv3 .primary-mono { display: none; }
.is-en-card.stage-lv3 .secondary-mono { display: block; }
.is-en-card.stage-lv3 .context-primary { display: block; }
.is-en-card.stage-lv3 .context-fold { display: none; }
.is-en-card details.en-ja-bridge-fold {
  border-left: 3px solid rgba(217, 70, 143, 0.55);
}
"""

FRONT_TEMPLATE = """
<div class="stage-{{StageMode}}" id="gal-card-root" data-tags="{{Tags}}">
  <div class="gal-meta">
    <span>{{#SourceGame}}{{SourceGame}}{{/SourceGame}}</span>
    <span>{{StageMode}}</span>
  </div>

  <div class="sentence-box" id="gal-sentence">{{Sentence}}</div>

  {{#SentenceFurigana}}
  <div class="lv1-only">
    <details class="fold-box">
      <summary>先自己念念看，卡住再展开假名提示（Lv.1）</summary>
      <div class="furigana-hint">{{SentenceFurigana}}</div>
    </details>
  </div>
  {{/SentenceFurigana}}
</div>

<script>
(function () {
  var root = document.getElementById("gal-card-root");
  if (root) {
    var tags = " " + (root.getAttribute("data-tags") || "") + " ";
    if (tags.indexOf(" lang-en ") >= 0) root.classList.add("is-en-card");
  }
  var el = document.getElementById("gal-sentence");
  if (!el) return;
  el.innerHTML = el.innerHTML.replace(/【([^】]+)】/g, '<span class="focus-word">【$1】</span>');
})();
</script>
"""

BACK_TEMPLATE = r"""
<div class="stage-{{StageMode}}" id="gal-card-root-back" data-tags="{{Tags}}">
  <div class="gal-meta">
    <span>{{#SourceGame}}{{SourceGame}}{{/SourceGame}}</span>
    <span>{{StageMode}}</span>
  </div>

  <!-- 原句与精准假名读音 -->
  <div class="sentence-box" id="gal-sentence-back">{{Sentence}}</div>
  {{#SentenceFurigana}}
  <div class="furigana-hint">{{SentenceFurigana}}</div>
  {{/SentenceFurigana}}

  <!-- 音画情景记忆核心（声优原声 + 当下游戏/动画画面 CG） -->
  {{#SentenceAudio}}
  <div class="audio-row">{{SentenceAudio}}</div>
  {{/SentenceAudio}}

  {{#Screenshot}}
  <div class="scene-stage">{{Screenshot}}</div>
  {{/Screenshot}}

  <hr class="divider">

  <!-- Lv.1 专属：超大平假名读音焦点（对应攻略阶段一） -->
  <div class="lv1-only">
    {{#TargetReading}}<div class="lv1-reading-hero">{{TargetReading}}</div>{{/TargetReading}}
    <div class="word-header">
      <span class="target-word" style="font-size:21px; opacity:0.85;">{{TargetWord}}</span>
      {{#PitchAccent}}<span class="pitch-badge">[{{PitchAccent}}]</span>{{/PitchAccent}}
    </div>
  </div>

  <!-- Lv.2 / Lv.3 词头 -->
  <div class="lv23-only word-header">
    <span class="target-word">{{TargetWord}}</span>
    {{#TargetReading}}<span class="target-reading"><span class="ja-reading-bracket">「</span>{{TargetReading}}<span class="ja-reading-bracket">」</span></span>{{/TargetReading}}
    {{#PitchAccent}}<span class="pitch-badge">[{{PitchAccent}}]</span>{{/PitchAccent}}
  </div>

  <!-- AJATT 风格高低音调视觉曲线（支持既有旧卡自动在浏览器实时渲染 SVG） -->
  <div class="pitch-graph-row" id="gal-pitch-graph" data-reading="{{TargetReading}}" data-pitch="{{PitchAccent}}">{{PitchGraph}}</div>

  {{#DefinitionBilingual}}
  <div class="core-meaning primary-bi">
    <div class="meaning-label">本句义</div>
    <div>{{DefinitionBilingual}}</div>
  </div>
  {{/DefinitionBilingual}}

  {{#DefinitionMonolingual}}
  <div class="core-meaning primary-mono">
    <div class="meaning-label">单语释义</div>
    <div>{{DefinitionMonolingual}}</div>
  </div>
  {{/DefinitionMonolingual}}

  {{#SentenceTranslation}}
  <div class="context-quote context-primary">
    <div class="meaning-label">整句译文</div>
    <div>{{SentenceTranslation}}</div>
  </div>
  <details class="fold-box context-fold">
    <summary>整句译文</summary>
    <div style="margin-top:6px;">{{SentenceTranslation}}</div>
  </details>
  {{/SentenceTranslation}}

  {{#DefinitionMonolingual}}
  <details class="fold-box secondary-mono" id="gal-fold-mono">
    <summary>单语释义</summary>
    <div style="margin-top:8px; white-space:pre-wrap;">{{DefinitionMonolingual}}</div>
  </details>
  {{/DefinitionMonolingual}}

  {{#DefinitionBilingual}}
  <details class="fold-box secondary-bi">
    <summary>双语释义</summary>
    <div style="margin-top:8px; white-space:pre-wrap;">{{DefinitionBilingual}}</div>
  </details>
  {{/DefinitionBilingual}}

  {{#WordUsage}}
  <details class="fold-box">
    <summary>这个词还能怎么用？</summary>
    <div class="grammar-body">{{WordUsage}}</div>
  </details>
  {{/WordUsage}}

  {{#AIGrammarNotes}}
  <details class="fold-box" id="gal-fold-grammar">
    <summary>句型拆解</summary>
    <div class="grammar-body">{{AIGrammarNotes}}</div>
  </details>
  {{/AIGrammarNotes}}

  {{#RelatedWords}}
  <details class="fold-box en-ja-bridge-fold" id="gal-fold-related">
    <summary>关联词</summary>
    <div class="grammar-body">{{RelatedWords}}</div>
  </details>
  {{/RelatedWords}}
</div>

<script>
(function () {
  var root = document.getElementById("gal-card-root-back");
  var isEn = false;
  if (root) {
    var tags = " " + (root.getAttribute("data-tags") || "") + " ";
    if (tags.indexOf(" lang-en ") >= 0) {
      isEn = true;
      root.classList.add("is-en-card");
      var rel = document.getElementById("gal-fold-related");
      if (rel) {
        rel.setAttribute("open", "open");
        var rs = rel.querySelector("summary");
        if (rs) rs.textContent = "🇯🇵 日语联动记忆";
      }
      var gram = document.getElementById("gal-fold-grammar");
      if (gram) {
        var gs = gram.querySelector("summary");
        if (gs) gs.textContent = "英语句型与英日语法桥接";
      }
      var mono = document.getElementById("gal-fold-mono");
      if (mono) {
        var ms = mono.querySelector("summary");
        if (ms) ms.textContent = "英语释义与用法";
      }
    }
  }
  var el = document.getElementById("gal-sentence-back");
  if (el) {
    el.innerHTML = el.innerHTML.replace(/【([^】]+)】/g, '<span class="focus-word">【$1】</span>');
  }
  if (isEn) return;
  // 旧卡自动补绘 SVG 高低音调曲线
  var pg = document.getElementById("gal-pitch-graph");
  if (!pg || pg.innerHTML.trim() !== "") return;
  var reading = (pg.getAttribute("data-reading") || "").replace(/[^ぁ-んァ-ヶー]/g, "");
  var rawPitch = pg.getAttribute("data-pitch") || "";
  var nums = rawPitch.match(/\d+/g);
  if (!reading || !nums || !nums.length) { pg.style.display = "none"; return; }
  var small = "ゃゅょぁぃぅぇぉゎャュョァィゥェォヮ";
  var moras = [];
  for (var i = 0; i < reading.length; i++) {
    var ch = reading[i];
    if (small.indexOf(ch) >= 0 && moras.length) moras[moras.length - 1] += ch;
    else moras.push(ch);
  }
  var n = moras.length;
  var labels = { heiban: "平板", atamadaka: "头高", nakadaka: "中高", odaka: "尾高" };
  var out = [];
  nums.slice(0, 2).forEach(function (ns) {
    var ds = Math.min(Math.max(parseInt(ns, 10) || 0, 0), n);
    var pt = ds === 0 ? "heiban" : (ds === 1 ? "atamadaka" : (ds >= n ? "odaka" : "nakadaka"));
    var lv = [];
    for (var j = 0; j < n + 1; j++) {
      if (ds === 0) lv.push(j > 0);
      else if (ds === 1) lv.push(j === 0);
      else lv.push(j > 0 && j < ds);
    }
    var sx = 28, px = 16, yh = 11, yl = 31, yt = 51, w = px * 2 + sx * n, h = 58;
    var pts = lv.map(function (hi, idx) { return [px + idx * sx, hi ? yh : yl]; });
    var poly = n >= 2 ? '<polyline class="pt-line" fill="none" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" points="' + pts.slice(0, n).map(function (p) { return p[0] + "," + p[1]; }).join(" ") + '" />' : "";
    var dash = '<line class="pt-dash" x1="' + pts[n - 1][0] + '" y1="' + pts[n - 1][1] + '" x2="' + pts[n][0] + '" y2="' + pts[n][1] + '" stroke-width="2.0" stroke-dasharray="3,2.5" opacity="0.72" />';
    var dots = moras.map(function (m, idx) {
      var ring = (ds > 0 && idx + 1 === ds) ? '<circle class="pt-drop-ring" cx="' + pts[idx][0] + '" cy="' + pts[idx][1] + '" r="7.1" fill="none" stroke-width="1.3" opacity="0.55" />' : "";
      var fs = m.length > 1 ? 12.2 : 14;
      return ring + '<circle class="pt-dot" cx="' + pts[idx][0] + '" cy="' + pts[idx][1] + '" r="4.5" /><text class="pt-kana" x="' + pts[idx][0] + '" y="' + yt + '" text-anchor="middle" fill="currentColor" font-size="' + fs + '">' + m + '</text>';
    }).join("");
    var part = '<circle class="pt-particle" cx="' + pts[n][0] + '" cy="' + pts[n][1] + '" r="4.0" fill="none" stroke-width="1.8" />';
    var svg = '<svg class="pitch-svg pt-' + pt + '" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + ' ' + h + '">' + poly + dash + dots + part + '</svg>';
    out.push('<span class="pitch-item pt-' + pt + '">' + svg + '<span class="pitch-chip-tag pt-tag-' + pt + '">' + labels[pt] + ' [' + ds + ']</span></span>');
  });
  pg.innerHTML = out.join("");
})();
</script>
"""


def build_model_payload(note_type: str = NOTE_TYPE_NAME) -> dict:
    """组装 AnkiConnect createModel 所需参数。"""
    return {
        "modelName": note_type,
        "inOrderFields": NOTE_FIELDS,
        "css": CARD_CSS,
        "isCloze": False,
        "cardTemplates": [
            {
                "Name": "Galgame 语境卡",
                "Front": FRONT_TEMPLATE,
                "Back": BACK_TEMPLATE,
            }
        ],
    }
