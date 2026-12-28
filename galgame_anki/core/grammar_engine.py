"""离线日语语法拆解、助词角色解说、词性白话翻译与 Web AI 提问词产生器（零付费 API 依赖）。"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from galgame_anki.core.context_meaning import format_contextual_meaning
from galgame_anki.core.verb_lesson import VerbLesson, lesson_for_token
from galgame_anki.core.tokenizer import Token, TokenizedSentence


@dataclass(frozen=True)
class GrammarHit:
    pattern_id: str
    level: str
    category: str
    name: str
    formula: str
    meaning: str
    example: str
    matched_text: str


@dataclass(frozen=True)
class ParticleInfo:
    surface: str
    level: str
    role: str
    formula: str
    meaning: str


@dataclass(frozen=True)
class ClauseChunk:
    """依助词与句型接续切出的日语文节，标明在整句中的逻辑角色。"""

    text: str
    role_key: str
    role_label: str
    gloss: str = ""
    particle: str = ""
    clause_index: int = 0


@dataclass(frozen=True)
class SyntaxRelation:
    """明确呈现「谁修饰谁／前件如何导向结论」的句法箭头。"""

    source: str
    relation: str
    target: str
    explanation: str = ""


@dataclass(frozen=True)
class SentenceSkeletonSplit:
    """Amber.L 语言学拆解：把日语长短句切为「修饰部（前方细节）──▶ ★ 主要部（句尾核心结论）」。"""

    modifiers: tuple[tuple[str, str], ...]   # ((角色标签, 文节原文), ...)
    head_label: str                          # ★ 主要部（句尾核心结论）
    head_text: str                           # 句尾核心述语文节
    reading_tip: str                         # 由句尾锁定主要部再往前剥修饰的读句提示


def split_modifier_and_head(
    analysis: "SentenceGrammarAnalysis | None",
    sentence: str = "",
) -> SentenceSkeletonSplit | None:
    """依文节与句尾核心述语切分「修饰部（前方细节）」与「主要部（句尾结论）」。"""
    sent = (analysis.sentence if analysis is not None else sentence).strip()
    if not sent:
        return None

    chunks = list(analysis.chunks) if (analysis is not None and analysis.chunks) else []
    if len(chunks) >= 2:
        # 最后一个实质述语／主要文节作为句尾「主要部」，前方皆为修饰或条件铺陈「修饰部」
        head_idx = len(chunks) - 1
        for i in range(len(chunks) - 1, -1, -1):
            if chunks[i].role_key in ("predicate", "conclusion"):
                head_idx = i
                break
        # 若句尾区块只是纯助动词／语气收尾（如 んだ／のだ／よ／ね／だろう／はずだ／わけだ），
        # 自动向前并入紧邻的述语区块，确保「主要部」呈现完整的核心动词结论（如 かけてみたんだ）！
        _MODAL_TAIL_RE = re.compile(
            r"^(?:んだ|のだ|んだよ|んです|のです|よ|ね|か|かな|ぞ|ぜ|わ|さ|だろう|でしょう|はずだ|わけだ|みたいだ|そうだ|らしい|かも|かもしれない|ている|てる|てた|てみる|てみた|てきた|ていった|てくれた|てしまった|ちゃった|じゃった)[。！？!?…」』]*$"
        )
        while head_idx > 0:
            cur_head = "".join(c.text for c in chunks[head_idx:]).strip()
            prev_chunk = chunks[head_idx - 1]
            if _MODAL_TAIL_RE.match(cur_head) or (
                len(cur_head.strip("。！？!?")) <= 2
                and re.fullmatch(r"[ぁ-んー。！？!?]+", cur_head)
                and "述语" in prev_chunk.role_label
            ):
                head_idx -= 1
            else:
                break
        head_text = "".join(c.text for c in chunks[head_idx:]).strip()
        raw_mods = chunks[:head_idx]
        # 若修饰文节过多（>3），将相邻细项合并成最多 3 个清晰区块避免视觉拥挤
        mods: list[tuple[str, str]] = []
        if len(raw_mods) <= 3:
            for idx, c in enumerate(raw_mods, start=1):
                mods.append((f"修饰部 {idx} · {c.role_label}", c.text))
        else:
            head_group = "".join(c.text for c in raw_mods[:-2])
            mods.append((f"修饰部 1 · 背景／条件", head_group))
            mods.append((f"修饰部 2 · {raw_mods[-2].role_label}", raw_mods[-2].text))
            mods.append((f"修饰部 3 · {raw_mods[-1].role_label}", raw_mods[-1].text))
        tip = f"先直接跳到句尾读主要部「{head_text}」掌握核心结论，再回头看前方修饰部交代对象、时间或前提。"
        return SentenceSkeletonSplit(
            modifiers=tuple(mods),
            head_label="★ 主要部（句尾核心结论）",
            head_text=head_text,
            reading_tip=tip,
        )

    pred = (analysis.skeleton_predicate if analysis is not None else "").split("（", 1)[0].strip()
    if pred and pred in sent and pred != sent:
        idx = sent.rfind(pred)
        left = sent[:idx].strip("、，, ")
        right = sent[idx:].strip()
        if left and right:
            return SentenceSkeletonSplit(
                modifiers=(("修饰部 · 主题／对象／条件", left),),
                head_label="★ 主要部（句尾核心结论）",
                head_text=right,
                reading_tip=f"先锁定句尾主要部「{right}」，再往前补回「{left}」的细节修饰。",
            )

    return SentenceSkeletonSplit(
        modifiers=(),
        head_label="★ 主要部（核心短句）",
        head_text=sent,
        reading_tip="此句本身即为核心主要部，直接观察句尾动词词尾与说话语气即可。",
    )


@dataclass
class SentenceGrammarAnalysis:
    sentence: str
    grammar_hits: list[GrammarHit] = field(default_factory=list)
    particle_roles: list[ParticleInfo] = field(default_factory=list)
    conjugation_notes: list[str] = field(default_factory=list)
    word_glosses: list[tuple[str, str, str]] = field(default_factory=list)  # (surface, tag, concise_meaning)
    chunks: list[ClauseChunk] = field(default_factory=list)
    skeleton_topic: str = ""
    skeleton_predicate: str = ""
    logic_relations: list[SyntaxRelation] = field(default_factory=list)
    reading_order_hint: str = ""
    verb_lessons: list[VerbLesson] = field(default_factory=list)

    def to_compact_html(self, accent_color: str = "#ec4899", muted_color: str = "#8e7a9c", focus_word: str = "") -> str:
        """输出清晰的结构化逻辑 HTML：主干 → 分块结构 → 修饰箭头 → 命中句型 → 活用拆解。"""
        blocks: list[str] = []

        if self.skeleton_predicate:
            topic_txt = html.escape(self.skeleton_topic or "（省略主语）")
            pred_txt = html.escape(self.skeleton_predicate)
            hint_html = (
                f'<div style="font-size:12px; color:{muted_color}; margin-top:4px; line-height:1.5;">'
                f"{html.escape(self.reading_order_hint)}</div>"
                if self.reading_order_hint
                else ""
            )
            blocks.append(
                f'<div style="margin-bottom:9px; padding:8px 11px; border-left:3px solid {accent_color}; '
                f'background:rgba(127,127,127,0.08); border-radius:6px;">'
                f'<div style="font-size:11px; font-weight:500; color:{accent_color}; margin-bottom:3px;">句子主干</div>'
                f'<div style="font-size:14px; font-weight:500;">{topic_txt} '
                f'<span style="color:{accent_color};">──▶</span> {pred_txt}</div>'
                f"{hint_html}</div>"
            )

        for lesson in self.verb_lessons:
            if not focus_word or focus_word in (lesson.lemma, lesson.surface):
                blocks.append(lesson.html())

        if self.chunks:
            blocks.append(f'<div style="font-weight:500; color:{accent_color}; margin-bottom:4px;">分段读这句话</div>')
            chunk_rows: list[str] = []
            for ch in self.chunks:
                gl = f" — {html.escape(ch.gloss)}" if ch.gloss else ""
                chunk_rows.append(
                    f'<div style="margin:2px 0; font-size:13px; line-height:1.55;">'
                    f'<span style="color:{muted_color}; font-size:11px;">[{html.escape(ch.role_label)}]</span> '
                    f"<b>{html.escape(ch.text)}</b>{gl}</div>"
                )
            blocks.append(f'<div style="margin-bottom:9px;">{"".join(chunk_rows)}</div>')

        if self.logic_relations:
            blocks.append(f'<div style="font-weight:500; color:{accent_color}; margin-bottom:4px;">修饰与逻辑链</div>')
            for rel in self.logic_relations:
                note = f' <span style="font-size:11.5px; color:{muted_color};">（{html.escape(rel.explanation)}）</span>' if rel.explanation else ""
                blocks.append(
                    f'<div style="margin:3px 0; font-size:13px; line-height:1.55;">'
                    f"<b>{html.escape(rel.source)}</b> "
                    f'<span style="color:{accent_color};">── {html.escape(rel.relation)} ──▶</span> '
                    f"<b>{html.escape(rel.target)}</b>{note}</div>"
                )

        if self.grammar_hits:
            blocks.append(f'<div style="font-weight:500; color:{accent_color}; margin:9px 0 6px 0;">这句用到的说法</div>')
            for hit in self.grammar_hits:
                blocks.append(
                    f'<div style="margin-bottom:7px; padding:7px 10px; border-left:3px solid {accent_color}; '
                    f'background:rgba(127,127,127,0.07); border-radius:6px;">'
                    f'<div><b>[{html.escape(hit.level)}] {html.escape(hit.name)}</b> '
                    f'<span style="font-size:11px; color:{muted_color};">{html.escape(hit.category)} · 「{html.escape(hit.matched_text)}」</span></div>'
                    f'<div style="font-size:12px; color:{muted_color}; margin:2px 0;">接续：{html.escape(hit.formula)}</div>'
                    f'<div style="font-size:13px; line-height:1.55;">{html.escape(hit.meaning)}</div>'
                    f"</div>"
                )

        if self.conjugation_notes:
            blocks.append(f'<div style="font-weight:500; color:{accent_color}; margin:8px 0 4px 0;">活用拆解</div>')
            for note in self.conjugation_notes:
                blocks.append(f'<div style="font-size:13px; margin:2px 0;">• {html.escape(note)}</div>')

        if not blocks:
            return (
                f'<p style="color:{muted_color};">本句为基础词组，点上方单词或助词即可查看词义与用法。</p>'
            )
        return "".join(blocks)


def translate_text_free(
    text: str,
    *,
    source_lang: str = "en",
    target_lang: str = "zh-CN",
    timeout: float = 5.0,
) -> str:
    """按需调用免费免密钥翻译端点，将英文释义或日文词头转为自然简体中文（零付费 API）。"""
    clean = (text or "").strip()
    if not clean:
        return ""
    resp = httpx.get(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": source_lang, "tl": target_lang, "dt": "t", "q": clean},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list) and data and isinstance(data[0], list):
        parts = [str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]]
        return "".join(parts).strip()
    return ""


def translate_gloss_to_zh_cn(term: str, fallback_gloss: str = "", *, timeout: float = 4.5) -> str:
    """将仅有英文（或仅日文）的词典短释义转为干净自然的简体中文；失败返回空串不阻断主流程。"""
    import os

    if os.environ.get("GALANKI_DISABLE_ONLINE_TRANSLATE") == "1":
        return ""
    from galgame_anki.core.zh_convert import to_simplified_zh

    raw_gloss = re.sub(r"（[^）]*[备備]援[^）]*）|[日双雙][英日语語][备備]援", "", fallback_gloss or "").strip()
    # 剥离尾端「（句中活用：…）」以免混入英文翻译
    raw_gloss = re.sub(r"（句中活用[：:][^）]*）\s*$", "", raw_gloss).strip()
    is_meta_en = bool(re.match(r"^(?:usu\.|forms|esp\.|arch\.|abbr\.|oft\.|lit\.)", raw_gloss, re.IGNORECASE))
    # 剔除英文义项里容易直译失真的词典元括号，保留主干意思
    has_ascii = bool(re.search(r"[A-Za-z]{2,}", raw_gloss))
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", raw_gloss))
    zh = ""
    try:
        if raw_gloss and has_ascii and not has_cjk and not is_meta_en:
            # 若英文过长，仅取前两条短义项避免翻译冗余
            concise_en = raw_gloss.splitlines()[0].strip()
            zh = translate_text_free(concise_en, source_lang="en", target_lang="zh-CN", timeout=timeout)
        if (not zh or not re.search(r"[\u4e00-\u9fff]", zh)) and term:
            zh = translate_text_free(term.strip(), source_lang="ja", target_lang="zh-CN", timeout=timeout)
    except Exception:
        return ""
    zh = to_simplified_zh(zh).strip(" 。.;；")
    if zh and re.search(r"[\u4e00-\u9fff]", zh):
        return zh
    if term and ("１００％" in term or "100%" in term):
        return "百分之百；完全（100%）"
    return ""


def translate_sentence_free(sentence: str, target_lang: str = "zh-CN") -> str:
    """按需呼叫免费免金钥翻译端点核对整句自然意思（自动识别日语／英语，仅在使用者主动点击时触发）。"""
    from galgame_anki.core.english_bridge import detect_sentence_language

    text = sentence.strip()
    if not text:
        return ""
    src_lang = "en" if detect_sentence_language(text) == "en" else "ja"
    # 日语字幕行首的人名属于旁注，分开保留可避免机翻将说话者当作宾语。
    speaker = (
        re.match(r"^[（(]([一-龯ぁ-んァ-ヶー]{1,10})[）)]\s*(?=\S)", text)
        if src_lang == "ja"
        else None
    )
    if speaker:
        text = text[speaker.end():]
    resp = httpx.get(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": src_lang, "tl": target_lang, "dt": "t", "q": text},
        timeout=8.0,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list) and data and isinstance(data[0], list):
        parts = [str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]]
        translated = "".join(parts).strip()
        if translated and speaker:
            return f"（{speaker[1]}）{translated}"
        return translated
    return ""


def translate_en_to_ja_free(sentence: str, *, timeout: float = 6.0) -> str:
    """按需将英文视频台词译为自然地道日语对照句，实现看英文视频联动学日语。"""
    import os

    if os.environ.get("GALANKI_DISABLE_ONLINE_TRANSLATE") == "1":
        return ""
    text = (sentence or "").strip()
    if not text:
        return ""
    return translate_text_free(text, source_lang="en", target_lang="ja", timeout=timeout)


def explain_pos_friendly(pos_raw: str) -> str:
    """把词典里艰涩的词性缩写（如 他下一 / v5r / adj-i）翻成白话中文标签。"""
    if not pos_raw:
        return ""
    p = pos_raw.lower()
    tags: list[str] = []

    if "v1" in p or "一段" in p or "下一" in p or "上一" in p:
        tags.append("一段动词（如食べる去掉る，加た变成食べた）")
    elif "v5" in p or "五段" in p:
        tags.append("五段动词（换词尾时会换音，如書く → 書かない）")
    elif "vs" in p or "サ変" in p or "サ变" in p:
        tags.append("する这一类（做 → 做了是する → した）")
    elif "vk" in p or "カ変" in p or "カ变" in p:
        tags.append("来る这一类（来 → 来了读作 くる → きた）")
    elif p == "v" or p == "verb" or (("動詞" in p or "动词" in p) and "形容動詞" not in p and "形容动词" not in p):
        tags.append("动词")

    if "vt" in p or "他" in pos_raw:
        tags.append("他动词（如「开门」，说谁对什么做了动作）")
    elif "vi" in p or "自" in pos_raw:
        tags.append("自动词（如「门开了」，说发生了什么）")

    if "adj-i" in p or "形容詞" in pos_raw or "形容词" in pos_raw:
        tags.append("い形容词")
    elif "adj-na" in p or "形容動詞" in pos_raw or "形容动词" in pos_raw or "形状詞" in pos_raw or "形状词" in pos_raw:
        tags.append("な形容词")
    elif "adv" in p or "副" in pos_raw:
        tags.append("副词")
    elif "conj" in p or "接" in pos_raw:
        tags.append("接续词")
    elif "exp" in p or "慣用" in pos_raw or "惯用" in pos_raw:
        tags.append("惯用语")
    elif re.search(r"\bn\b", p) or "名" in pos_raw:
        tags.append("名词")

    # 去重保持顺序
    out: list[str] = []
    for t in tags:
        if t not in out:
            out.append(t)
    return " · ".join(out[:3])


def build_web_ai_prompt(
    sentence: str,
    target_word: str = "",
    target_reading: str = "",
    grammar_hits: list[GrammarHit] | None = None,
) -> str:
    """为使用者的 Gemini / ChatGPT 网页版产出 1 键可贴上的高品质学习提问词（自动适配日语精读与英日联动）。"""
    from galgame_anki.core.english_bridge import detect_sentence_language

    if detect_sentence_language(sentence) == "en":
        lines = [
            "我正在通过看英文视频学习英语，同时希望和日语进行联动记忆，请帮我精简有条理地拆解这句英语：",
            f"【英文原句】{sentence}",
        ]
        if target_word:
            rd = f"（{target_reading}）" if target_reading and target_reading != target_word else ""
            lines.append(f"【特别关注词】{target_word}{rd}")
        lines.extend(
            [
                "",
                "请用简体中文清晰回答：",
                "1. 自然中文翻译（保留语气）",
                "2. 地道日语对照翻译（标出核心汉字读音），并说明英、日表达语气的异同",
                "3. 关注词与句中地道短语/搭配的实战用法（如有日语片假名外来语或和制英语陷阱请特别指出）",
                "4. 给出 1 组「英文＋对应日语」日常双语例句",
            ]
        )
        return "\n".join(lines)

    lines = [
        "我正在通过 Galgame / 动画啃生肉系统性学习日语，请帮我用清晰的逻辑拆解这句日语：",
        f"【日语原句】{sentence}",
    ]
    if target_word:
        rd = f"（{target_reading}）" if target_reading and target_reading != target_word else ""
        lines.append(f"【特别关注词】{target_word}{rd}")
    if grammar_hits:
        names = "、".join(f"[{h.level}] {h.name}" for h in grammar_hits[:4])
        lines.append(f"【句中出现的句型】{names}")
    lines.extend(
        [
            "",
            "请用简体中文精简、有条理地回答：",
            "1. 自然中文翻译（保留语气）",
            "2. 句子骨架拆解：谁是主语/主题、对象是谁、每个助词的作用",
            "3. 关键动词/形容词的「原型 → 变形步骤 → 句中意思」",
            "4. 关注词与句型的实战用法＋1 个简单生活造句",
        ]
    )
    return "\n".join(lines)


_SENTENCE_SPLIT_CHARS = set("。！？!?")
_COMMA_CHARS = set("、,")
_FINAL_MODAL_SURFACES = frozenset(
    {"よ", "ね", "ねぇ", "ねえ", "わ", "ぞ", "ぜ", "さ", "かな", "か", "の", "のか", "だ", "です", "ます", "な", "なあ", "なぁ"}
)
_CASE_PARTICLE_ROLES: dict[str, tuple[str, str]] = {
    "は": ("topic", "主题"),
    "が": ("subject", "主语"),
    "を": ("object", "宾语"),
    "で": ("place", "场所/手段"),
    "に": ("target", "对象/方向"),
    "へ": ("target", "方向"),
    "と": ("quote", "对象/并列"),
    "から": ("time_place", "起点/原因"),
    "まで": ("time_place", "终点"),
    "より": ("modifier", "比较基准"),
    "も": ("topic", "并列主题"),
    "の": ("modifier", "修饰"),
}
_CLAUSE_CONJ_ROLES: dict[str, tuple[str, str]] = {
    "ても": ("concession", "让步前件"),
    "でも": ("concession", "让步前件"),
    "のに": ("concession", "逆接前件"),
    "けど": ("concession", "转折前件"),
    "けれど": ("concession", "转折前件"),
    "けれども": ("concession", "转折前件"),
    "が": ("concession", "转折前件"),
    "ので": ("reason", "原因前件"),
    "から": ("reason", "原因前件"),
    "ば": ("condition", "条件前件"),
    "たら": ("condition", "条件前件"),
    "なら": ("condition", "条件前件"),
    "と": ("condition", "条件前件"),
    "ながら": ("modifier", "伴随前件"),
}
_COMMON_ADVERBS = frozenset(
    {
        "まるで", "やけに", "少し", "もっと", "とても", "ずっと", "たぶん", "きっと",
        "もう", "まだ", "ただ", "すぐ", "ちょっと", "本当に", "やはり", "やっぱり",
        "なぜか", "すでに", "すでに", "まったく", "全く", "かなり", "ずいぶん", "きっと",
    }
)
_DEMONSTRATIVES = frozenset({"この", "その", "あの", "どの", "こんな", "そんな", "あんな", "どんな"})
_PREFIX_SURFACES = frozenset({"再", "不", "无", "非", "未", "お", "ご", "大", "小", "新", "元"})
_TIME_WORDS = frozenset(
    {"明日", "今日", "昨日", "今", "毎日", "朝", "昼", "夜", "今年", "来年", "去年", "先ほど", "さっき", "以降", "以前", "以后"}
)
_SURU_LEMMAS = frozenset({"する", "為る", "できる", "出来る"})
_AUX_FOLLOW_LEMMAS = frozenset(
    {"ない", "無い", "なる", "成る", "いる", "居る", "しまう", "仕舞う", "くる", "来る", "いく", "行く", "みる", "見る", "おく", "置く"}
)


def _first_short_gloss(tok: Token, max_len: int = 12) -> str:
    """从 Token 截取极精短的语块核心中文义（去杂讯、不含长括号说明）。"""
    if tok.lookup is None:
        return ""
    base = tok.lookup.best_concise_meaning("bilingual", strict=True)
    if not base:
        return ""
    ctx = format_contextual_meaning(tok.surface, tok.lemma, base, tok.lookup.reasons)
    short = ctx.split("（原形")[0].strip() if "（原形" in ctx else ctx
    # 去掉 Wiktionary 词头重复（如「無い：没有，无」->「没有，无」）
    if "：" in short and len(short.split("：", 1)[0]) <= 5:
        short = short.split("：", 1)[1].strip()
    # 去掉括号补充后取前 1~2 个最核心词
    short = re.sub(r"[（\(][^）\)]{1,14}[）\)]", "", short).strip(" 、，,;；。")
    parts = [s.strip() for s in re.split(r"[、，,;；/／]", short) if s.strip()]
    out = "、".join(parts[:2]) if parts else short
    if len(out) > max_len:
        out = out[: max_len - 1].rstrip(" 、，,") + "…"
    return out


def _tok_pos(tok: Token) -> str:
    if tok.lookup and tok.lookup.all_entries:
        return (tok.lookup.all_entries[0].pos or "").lower()
    return ""


def _is_verb_or_adj(tok: Token, particles: dict[str, ParticleInfo]) -> bool:
    if tok.is_punctuation:
        return False
    if tok.surface in particles and tok.surface not in ("ない", "なかった", "だ", "です"):
        return False
    if tok.verb_type:
        return True
    pos = _tok_pos(tok)
    if any(k in pos for k in ("v1", "v5", "vs", "vk", "godan", "ichidan", "verb", "adj-i", "adj-na", "adj", "动", "形")):
        if "adj-pn" not in pos:
            return True
    if tok.lookup and tok.lookup.reasons:
        return True
    if tok.lemma in ("ない", "無い", "ある", "有る", "する", "なる", "いる", "だ", "です"):
        return True
    return False


def _is_adverb(tok: Token) -> bool:
    if tok.surface in _COMMON_ADVERBS:
        return True
    pos = _tok_pos(tok)
    return "adv" in pos or "副" in pos


def _is_noun_like(tok: Token, particles: dict[str, ParticleInfo]) -> bool:
    if tok.is_punctuation or tok.surface in particles:
        return False
    if _is_adverb(tok) or _is_verb_or_adj(tok, particles):
        return False
    if tok.surface in _FINAL_MODAL_SURFACES or tok.surface in ("という", "っていう", "といった", "て", "で"):
        return False
    return True


def _split_token_sentences(tokens: list[Token]) -> list[list[Token]]:
    """依句末标点（。！？）切分子句，过滤开头结尾引号，保留逗号供语块边界判断。"""
    clauses: list[list[Token]] = []
    cur: list[Token] = []
    for tok in tokens:
        if tok.is_punctuation:
            if any(ch in _SENTENCE_SPLIT_CHARS for ch in tok.surface):
                if cur:
                    clauses.append(cur)
                    cur = []
            elif any(ch in _COMMA_CHARS for ch in tok.surface):
                if cur:
                    cur.append(tok)
            continue
        cur.append(tok)
    if cur:
        clauses.append(cur)
    return clauses


def _chunk_single_clause(
    tokens: list[Token],
    clause_idx: int,
    particles: dict[str, ParticleInfo],
) -> list[ClauseChunk]:
    """把单一子句的 Token 序列聚合成清晰的日语文节（ClauseChunk）。"""
    chunks: list[ClauseChunk] = []
    n = len(tokens)
    i = 0

    while i < n:
        tok = tokens[i]
        if tok.is_punctuation:
            i += 1
            continue

        # 1) 固定多词修饰连接：か + の + よう + に/な/だ
        if (
            i + 3 < n
            and tokens[i].surface == "か"
            and tokens[i + 1].surface == "の"
            and tokens[i + 2].surface == "よう"
            and tokens[i + 3].surface in ("に", "な", "だ")
        ):
            txt = "".join(tokens[k].surface for k in range(i, i + 4))
            chunks.append(ClauseChunk(txt, "simile", "比喻接续", "仿佛…一样", particle=txt, clause_index=clause_idx))
            i += 4
            continue

        # の + よう + に/な/だ
        if (
            i + 2 < n
            and tokens[i].surface == "の"
            and tokens[i + 1].surface == "よう"
            and tokens[i + 2].surface in ("に", "な", "だ")
        ):
            txt = "".join(tokens[k].surface for k in range(i, i + 3))
            chunks.append(ClauseChunk(txt, "simile", "比喻接续", "像…一样", particle=txt, clause_index=clause_idx))
            i += 3
            continue

        # という / っていう / といった
        if tok.surface in ("という", "っていう", "といった"):
            chunks.append(ClauseChunk(tok.surface, "content_link", "内容修饰", "…这样的", particle=tok.surface, clause_index=clause_idx))
            i += 1
            continue

        # 2) 副词（如 まるで、やけに、少し）
        if _is_adverb(tok):
            role_lbl = "比喻副词" if tok.surface == "まるで" else "程度修饰"
            chunks.append(
                ClauseChunk(tok.surface, "adverb", role_lbl, _first_short_gloss(tok), clause_index=clause_idx)
            )
            i += 1
            continue

        # 3) 述语（动词／形容词，或 前缀+名词+する サ变动词）
        is_suru_compound = False
        suru_end = i
        if _is_noun_like(tok, particles) or tok.surface in _PREFIX_SURFACES:
            j = i
            while j < n and not tokens[j].is_punctuation and (
                tokens[j].surface in _PREFIX_SURFACES or _is_noun_like(tokens[j], particles)
            ):
                j += 1
            if j > i and j < n and not tokens[j].is_punctuation and tokens[j].lemma in _SURU_LEMMAS:
                is_suru_compound = True
                suru_end = j  # tokens[j] is する/しない/した

        if is_suru_compound or _is_verb_or_adj(tok, particles):
            start = i
            if is_suru_compound:
                head_tokens = tokens[i : suru_end + 1]
                j = suru_end + 1
            else:
                head_tokens = [tok]
                j = i + 1

            # 合并连用副词形（〜く）+ (は/も)? + 补助述语（ない/なる/なってしまう）
            last_t = head_tokens[-1]
            if last_t.lookup and any("副词化" in r or "连用形" in r for r in last_t.lookup.reasons):
                k = j
                if k < n and tokens[k].surface in ("は", "も"):
                    k += 1
                if k < n and not tokens[k].is_punctuation and tokens[k].lemma in _AUX_FOLLOW_LEMMAS:
                    head_tokens.extend(tokens[j : k + 1])
                    j = k + 1

            # 合并 连用形动词 + て/で（+ 补助动词，或留給ても讓步判斷）
            trailing_conj = ""
            if j < n and tokens[j].surface in ("て", "で"):
                if j + 1 < n and tokens[j + 1].surface == "も":
                    head_tokens.extend(tokens[j : j + 2])
                    trailing_conj = "ても"
                    j += 2
                elif j + 1 < n and not tokens[j + 1].is_punctuation and tokens[j + 1].lemma in _AUX_FOLLOW_LEMMAS:
                    head_tokens.extend(tokens[j : j + 2])
                    j += 2
                else:
                    head_tokens.append(tokens[j])
                    j += 1

            # 合并 动词 + 一方 + (だ/です)
            if j < n and tokens[j].surface == "一方":
                head_tokens.append(tokens[j])
                j += 1
                if j < n and tokens[j].surface in ("だ", "です"):
                    head_tokens.append(tokens[j])
                    j += 1

            # 检查述语后是否接续子句连接词（ても/のに/けど/ので/から/ば/たら/なら/と/ながら）
            if not trailing_conj and j < n and not tokens[j].is_punctuation:
                nxt = tokens[j].surface
                if nxt in _CLAUSE_CONJ_ROLES:
                    # 只有当后面还有其他内容（不是句末单纯结尾）才视为前件连接词
                    has_more = any(not t.is_punctuation for t in tokens[j + 1 :])
                    if has_more or nxt in ("ても", "でも", "のに", "ので", "ながら"):
                        head_tokens.append(tokens[j])
                        trailing_conj = nxt
                        j += 1

            # 吸收句尾语气／断定助词（のか / わねぇ / だ / です / よ / ね）
            if not trailing_conj:
                while j < n and not tokens[j].is_punctuation and tokens[j].surface in _FINAL_MODAL_SURFACES:
                    # 保留后面接「よう」的「の」或「か」（留给 かのように）
                    if tokens[j].surface == "か" and j + 2 < n and tokens[j + 1].surface == "の" and tokens[j + 2].surface == "よう":
                        break
                    if tokens[j].surface == "の" and j + 1 < n and tokens[j + 1].surface == "よう":
                        break
                    # 如果后面还有实词（不是逗号/结尾/另一个语气词），停止吸收「の」「か」
                    if tokens[j].surface in ("の", "か") and j + 1 < n and not tokens[j + 1].is_punctuation:
                        if tokens[j + 1].surface not in _FINAL_MODAL_SURFACES:
                            break
                    head_tokens.append(tokens[j])
                    j += 1

            text = "".join(t.surface for t in head_tokens)
            # 组合精炼中文意思（复合述语取最精简首义，避免重复堆叠同义词）
            content_glosses = [
                _first_short_gloss(t, max_len=10).split("、")[0]
                for t in head_tokens
                if t.surface not in _FINAL_MODAL_SURFACES
                and t.surface not in ("て", "で", "も", "は", "と", "一方")
                and t.lemma not in _SURU_LEMMAS
            ]
            content_glosses = [g for g in content_glosses if g]
            if not content_glosses:
                content_glosses = [_first_short_gloss(head_tokens[0], max_len=12).split("、")[0]]
            gloss = content_glosses[0] if content_glosses else ""
            if is_suru_compound and len(content_glosses) >= 2:
                stem_gl = "".join(content_glosses[:2]) if len(content_glosses[0]) <= 3 else content_glosses[1]
                if "再" in head_tokens[0].surface:
                    stem_gl = "重新" + (content_glosses[1] if len(content_glosses) > 1 else "")
                gloss = stem_gl
                if any(t.lookup and any("否定" in r for r in t.lookup.reasons) for t in head_tokens):
                    gloss = f"不{gloss}"
            elif any(t.lemma in ("ない", "無い") for t in head_tokens[1:]) and gloss and not gloss.startswith("不"):
                gloss = f"不{gloss}"
            if any(t.surface == "一方" for t in head_tokens) and gloss:
                gloss = f"越来越{gloss.lstrip('变得变得')}" if "越" not in gloss else gloss
            if any(t.lemma == "なる" and t.lookup and any("てしまう" in r for r in t.lookup.reasons) for t in head_tokens):
                if gloss:
                    gloss = f"变成{gloss}了"
            if any(t.surface in ("か", "のか") for t in head_tokens[-2:]) and gloss and not gloss.endswith("吗"):
                gloss = f"{gloss}吗"

            # 判断角色：前件 / 修饰述语（后面紧接 という、かのように、或名词） / 述语
            if trailing_conj:
                role_key, role_label = _CLAUSE_CONJ_ROLES[trailing_conj]
                if trailing_conj in ("ても", "でも") and gloss and not gloss.startswith("即使"):
                    gloss = f"即使{gloss}"
                elif trailing_conj == "と" and any(
                    t.lookup and any("否定" in r for r in t.lookup.reasons) for t in head_tokens
                ):
                    gloss = f"如果{gloss}"
                    trailing_conj = "ないと"
            else:
                # 检查后面是否紧接 という / かのように / 名词（表示此述语是修饰子句）
                nxt_real = next((tokens[k] for k in range(j, n) if not tokens[k].is_punctuation), None)
                is_followed_by_comma = j < n and tokens[j].is_punctuation
                if (
                    not is_followed_by_comma
                    and nxt_real is not None
                    and (
                        nxt_real.surface in ("という", "っていう", "といった")
                        or (
                            nxt_real.surface == "か"
                            and j + 2 < n
                            and tokens[j + 1].surface == "の"
                            and tokens[j + 2].surface == "よう"
                        )
                        or _is_noun_like(nxt_real, particles)
                    )
                ):
                    role_key, role_label = "clause_mod", "修饰述语"
                else:
                    role_key, role_label = "predicate", "核心结论"

            chunks.append(
                ClauseChunk(
                    text=text,
                    role_key=role_key,
                    role_label=role_label,
                    gloss=gloss[:18] + "…" if len(gloss) > 18 else gloss,
                    particle=trailing_conj,
                    clause_index=clause_idx,
                )
            )
            i = j
            continue

        # 4) 名词语块（含指示词 / 复合名词 / N1 の N2 + 格助词）
        start = i
        j = i
        no_count = 0
        noun_tokens: list[Token] = []
        while j < n and not tokens[j].is_punctuation:
            cur_t = tokens[j]
            if cur_t.surface in _DEMONSTRATIVES or cur_t.surface in _PREFIX_SURFACES or _is_noun_like(cur_t, particles):
                noun_tokens.append(cur_t)
                j += 1
                continue
            # 允许 N1 の N2 合并成单一清晰名词组（最多串接 2 个「の」）
            if (
                cur_t.surface == "の"
                and noun_tokens
                and no_count < 2
                and j + 1 < n
                and not tokens[j + 1].is_punctuation
                and tokens[j + 1].surface != "よう"
                and (tokens[j + 1].surface in _DEMONSTRATIVES or _is_noun_like(tokens[j + 1], particles))
            ):
                noun_tokens.append(cur_t)
                no_count += 1
                j += 1
                continue
            break

        if noun_tokens:
            particle_surf = ""
            # 吸收后随格助词／提示助词
            if j < n and not tokens[j].is_punctuation and tokens[j].surface in _CASE_PARTICLE_ROLES:
                particle_surf = tokens[j].surface
                noun_tokens.append(tokens[j])
                j += 1
                # 若紧接句尾语气词（如 私自身もね）也一并收入
                while j < n and not tokens[j].is_punctuation and tokens[j].surface in ("ね", "ねぇ", "よ", "わ", "さ"):
                    noun_tokens.append(tokens[j])
                    j += 1
            elif j < n and not tokens[j].is_punctuation and tokens[j].surface in ("だ", "です"):
                # 名词述语（如 ここは学校だ）
                noun_tokens.append(tokens[j])
                j += 1
                while j < n and not tokens[j].is_punctuation and tokens[j].surface in _FINAL_MODAL_SURFACES:
                    noun_tokens.append(tokens[j])
                    j += 1
                text = "".join(t.surface for t in noun_tokens)
                gl = _first_short_gloss(noun_tokens[0], max_len=14)
                chunks.append(ClauseChunk(text, "predicate", "核心结论", f"是{gl}" if gl else "", clause_index=clause_idx))
                i = j
                continue

            text = "".join(t.surface for t in noun_tokens)
            # 组合名词组精简释义（如 外の世界 -> 外面的世界）
            content_toks = [
                t for t in noun_tokens
                if t.surface not in _CASE_PARTICLE_ROLES and t.surface not in _FINAL_MODAL_SURFACES
            ]
            if no_count >= 1 and len(content_toks) >= 2:
                g_left = _first_short_gloss(content_toks[0], max_len=6).split("、")[0]
                g_right = "".join(
                    _first_short_gloss(t, max_len=6).split("、")[0] for t in content_toks[1:3]
                )
                gloss = f"{g_left}的{g_right}" if (g_left and g_right) else (g_right or g_left)
            elif len(content_toks) >= 2:
                parts_g = [_first_short_gloss(t, max_len=6).split("、")[0] for t in content_toks[:2]]
                parts_g = [g for g in parts_g if g]
                gloss = "".join(parts_g) if len("".join(parts_g)) <= 12 else (parts_g[-1] if parts_g else "")
            else:
                gloss = _first_short_gloss(content_toks[0], max_len=14) if content_toks else ""

            if particle_surf:
                role_key, role_label = _CASE_PARTICLE_ROLES[particle_surf]
                if particle_surf == "に" and any(t.surface in _TIME_WORDS for t in content_toks):
                    role_key, role_label = "time_place", "时间"
            else:
                if any(t.surface in _TIME_WORDS for t in content_toks):
                    role_key, role_label = "time_place", "时间"
                elif j < n and tokens[j].is_punctuation and any(c in _COMMA_CHARS for c in tokens[j].surface):
                    role_key, role_label = "bare_topic", "主题/称呼"
                else:
                    role_key, role_label = "noun", "名词"

            chunks.append(
                ClauseChunk(
                    text=text,
                    role_key=role_key,
                    role_label=role_label,
                    gloss=gloss[:18] + "…" if len(gloss) > 18 else gloss,
                    particle=particle_surf,
                    clause_index=clause_idx,
                )
            )
            i = j
            continue

        # 5) 其余孤立助词／接续词兜底
        p_info = particles.get(tok.surface)
        chunks.append(
            ClauseChunk(
                text=tok.surface,
                role_key="other",
                role_label=p_info.role if p_info else "语气/成分",
                gloss=_first_short_gloss(tok, max_len=12),
                particle=tok.surface if p_info else "",
                clause_index=clause_idx,
            )
        )
        i += 1

    # 细化「主题/称呼」：若同子句内已有明确「主題（は）」，逗号前单名词属称呼；否则属省略「は」的口语主题
    has_explicit_topic = any(c.role_key == "topic" for c in chunks)
    refined: list[ClauseChunk] = []
    for idx, ch in enumerate(chunks):
        if ch.role_key == "bare_topic":
            if has_explicit_topic:
                refined.append(ClauseChunk(ch.text, "vocative", "称呼", ch.gloss, ch.particle, ch.clause_index))
            else:
                refined.append(ClauseChunk(ch.text, "topic", "主题（省は）", ch.gloss, ch.particle, ch.clause_index))
        else:
            refined.append(ch)

    # 若子句有多个 predicate，只把最后一个标为「核心结论」，其余标为「分句述语」
    pred_indices = [idx for idx, c in enumerate(refined) if c.role_key == "predicate"]
    if len(pred_indices) > 1:
        last_p = pred_indices[-1]
        for idx in pred_indices[:-1]:
            c = refined[idx]
            refined[idx] = ClauseChunk(c.text, "clause_mod", "分句述语", c.gloss, c.particle, c.clause_index)
        c_last = refined[last_p]
        refined[last_p] = ClauseChunk(c_last.text, "predicate", "核心结论", c_last.gloss, c_last.particle, c_last.clause_index)

    return refined


def _analyze_sentence_logic(
    tokenized: TokenizedSentence,
    particles: dict[str, ParticleInfo],
) -> tuple[list[ClauseChunk], str, str, list[SyntaxRelation], str]:
    """离线解析整句主干、分块结构与「谁修饰谁」的逻辑箭头链。"""
    token_clauses = _split_token_sentences(tokenized.tokens)
    if not token_clauses:
        return [], "", "", [], ""

    # 选出实词最多的子句作为主句分析主干；其余极短子句标示为补充
    primary_idx = max(range(len(token_clauses)), key=lambda idx: len([t for t in token_clauses[idx] if not t.is_punctuation]))
    all_chunks: list[ClauseChunk] = []
    primary_chunks: list[ClauseChunk] = []

    for c_idx, c_toks in enumerate(token_clauses):
        c_chunks = _chunk_single_clause(c_toks, c_idx, particles)
        if c_idx == primary_idx:
            primary_chunks = c_chunks
            all_chunks.extend(c_chunks)
        else:
            # 短补充子句合并为 1 块清楚标注
            txt = "".join(t.surface for t in c_toks if not t.is_punctuation)
            if txt:
                gl = " ".join(ch.gloss for ch in c_chunks if ch.gloss)[:16]
                all_chunks.append(ClauseChunk(txt, "supplement", "补充句", gl, clause_index=c_idx))

    if not primary_chunks:
        return all_chunks, "", "", [], ""

    # 寻找主句核心结论（最后一个 predicate；若无则取最后一块）
    main_pred_idx = next(
        (idx for idx in range(len(primary_chunks) - 1, -1, -1) if primary_chunks[idx].role_key == "predicate"),
        len(primary_chunks) - 1,
    )
    main_pred = primary_chunks[main_pred_idx]

    # 识别修饰语与内嵌子句边界，建构「谁修饰谁」逻辑箭头（保留来源位置以便自然由左到右排序）
    indexed_relations: list[tuple[int, SyntaxRelation]] = []
    embedded_indices: set[int] = set()

    # A) 处理 `という`（内容修饰：左边子句 ──内容修饰(という)──▶ 右边名词）
    for idx, ch in enumerate(primary_chunks):
        if ch.role_key == "content_link" and idx > 0 and idx + 1 < len(primary_chunks):
            left_start = idx - 1
            while left_start > 0 and primary_chunks[left_start - 1].role_key not in (
                "topic", "concession", "condition", "reason", "vocative"
            ):
                left_start -= 1
            mod_span = "".join(c.text for c in primary_chunks[left_start:idx])
            target_chunk = primary_chunks[idx + 1]
            inner_pred = next(
                (primary_chunks[k] for k in range(idx - 1, left_start - 1, -1) if primary_chunks[k].role_key in ("clause_mod", "predicate")),
                None,
            )
            if inner_pred is not None:
                for k in range(left_start, idx):
                    ck = primary_chunks[k]
                    if ck is not inner_pred and ck.role_key in ("object", "place", "target", "adverb"):
                        rel_name = {
                            "object": "动作宾语（を）",
                            "place": "场所/手段（で）",
                            "target": "动作对象（に）",
                            "adverb": "程度修饰",
                        }[ck.role_key]
                        indexed_relations.append((k, SyntaxRelation(ck.text, rel_name, inner_pred.text)))
            indexed_relations.append(
                (
                    idx,
                    SyntaxRelation(
                        mod_span,
                        f"内容修饰（{ch.text}）",
                        target_chunk.text,
                        f"具体说明「{target_chunk.text.rstrip('はがをにで')}」的内容",
                    ),
                )
            )
            embedded_indices.update(range(left_start, idx + 1))

    # B) 处理 `かのように` / `のように`（比喻修饰：左边比喻子句 ──比喻方式──▶ 后续述语）
    for idx, ch in enumerate(primary_chunks):
        if ch.role_key == "simile" and idx > 0:
            left_start = idx - 1
            while left_start > 0 and primary_chunks[left_start - 1].role_key not in (
                "concession", "condition", "reason", "topic", "vocative"
            ):
                left_start -= 1
            simile_span = "".join(c.text for c in primary_chunks[left_start:idx])
            next_pred = next(
                (primary_chunks[k] for k in range(idx + 1, len(primary_chunks)) if primary_chunks[k].role_key in ("predicate", "clause_mod", "concession", "condition")),
                main_pred,
            )
            indexed_relations.append(
                (
                    idx,
                    SyntaxRelation(
                        simile_span,
                        f"比喻方式（{ch.text}）",
                        next_pred.text,
                        "形容后面动作的样子／状态",
                    ),
                )
            )
            embedded_indices.update(range(left_start, idx + 1))

    # C) 处理各个一般修饰语／宾语／地点／前件 -> 指向最近的下一个述语（或核心结论）
    for idx, ch in enumerate(primary_chunks):
        if idx in embedded_indices or idx == main_pred_idx:
            continue
        if ch.role_key in ("object", "place", "target", "adverb", "time_place"):
            nxt_verb = next(
                (
                    primary_chunks[k]
                    for k in range(idx + 1, len(primary_chunks))
                    if primary_chunks[k].role_key in ("predicate", "clause_mod", "concession", "condition", "reason")
                ),
                main_pred,
            )
            if nxt_verb is not ch:
                rel_map = {
                    "object": "动作宾语（を）",
                    "place": "场所/手段（で）",
                    "target": f"对象/方向（{ch.particle or 'に'}）",
                    "adverb": "程度修饰",
                    "time_place": "时间/范围",
                }
                indexed_relations.append((idx, SyntaxRelation(ch.text, rel_map[ch.role_key], nxt_verb.text)))
        elif ch.role_key in ("concession", "condition", "reason"):
            rel_label_map = {
                "concession": f"让步／转折（〜{ch.particle}）" if ch.particle else "让步／转折",
                "condition": f"条件前件（〜{ch.particle}）" if ch.particle else "条件前件",
                "reason": f"原因前件（〜{ch.particle}）" if ch.particle else "原因前件",
            }
            cond_exp = (
                "不满足此条件就会触发后面结果"
                if ch.particle == "ないと"
                else "若满足此条件，就会触发后面结果"
            )
            exp_map = {
                "concession": "即使前件成立，后面结论依然如此",
                "condition": cond_exp,
                "reason": "前半为原因，导出后半结果",
            }
            indexed_relations.append(
                (idx, SyntaxRelation(ch.text, rel_label_map[ch.role_key], main_pred.text, exp_map[ch.role_key]))
            )

    # D) 寻找主句顶层「主题 / 主语 / 条件让步前提」构成「句子主干」
    top_topic = next(
        (c for idx, c in enumerate(primary_chunks) if idx not in embedded_indices and c.role_key == "topic"),
        None,
    )
    top_subject = next(
        (c for idx, c in enumerate(primary_chunks) if idx not in embedded_indices and c.role_key == "subject"),
        None,
    )
    top_premise = next(
        (c for idx, c in enumerate(primary_chunks) if idx not in embedded_indices and c.role_key in ("concession", "condition", "reason")),
        None,
    )

    if top_topic is not None and top_topic is not main_pred:
        skeleton_topic = f"{top_topic.text}（{top_topic.gloss}）" if top_topic.gloss else top_topic.text
        indexed_relations.append(
            (len(primary_chunks) + 1, SyntaxRelation(top_topic.text, f"全句主题（{top_topic.particle or '省は'}）", main_pred.text))
        )
    elif top_subject is not None and top_subject is not main_pred:
        skeleton_topic = f"{top_subject.text}（{top_subject.gloss}）" if top_subject.gloss else top_subject.text
        indexed_relations.append(
            (len(primary_chunks) + 1, SyntaxRelation(top_subject.text, "全句主语（が）", main_pred.text))
        )
    elif top_premise is not None and top_premise is not main_pred:
        skeleton_topic = f"{top_premise.text}（{top_premise.gloss}）" if top_premise.gloss else top_premise.text
    else:
        skeleton_topic = "（省略主语）"

    skeleton_predicate = (
        f"{main_pred.text}（{main_pred.gloss}）" if main_pred.gloss else main_pred.text
    )

    # 生成 1 句精准的阅读语序提示
    if top_premise is not None and top_topic is None:
        if top_premise.role_key == "concession":
            hint = f"先读「{top_premise.text}」，再看「{main_pred.text}」。后半说的是事情最后怎样，往往和前半让人期待的情况不同。"
        elif top_premise.role_key == "condition":
            hint = f"条件结构：前半「{top_premise.text}」是条件，句尾「{main_pred.text}」是随之发生的结果。"
        else:
            hint = f"因果结构：前半「{top_premise.text}」交代原因，句尾「{main_pred.text}」是结论。"
    elif top_topic is not None and embedded_indices:
        hint = f"先连起来读「{top_topic.text} → {main_pred.text}」，看这句在说谁、说了什么，再回头看中间补充的细节。"
    elif skeleton_topic == "（省略主语）":
        hint = f"这句没有明说是谁。先看句尾「{main_pred.text}」说了什么，再看前后对话，判断说的是谁。"
    elif len(primary_chunks) <= 2:
        t_head = top_topic.text if top_topic else (top_subject.text if top_subject else "")
        hint = f"这句在说「{t_head}」。读到句尾「{main_pred.text}」，就知道说话的人想告诉你什么。"
    else:
        t_head = top_topic.text if top_topic else (top_subject.text if top_subject else "")
        hint = f"日语结论在句尾：先抓主干「{t_head} → {main_pred.text}」，中间都是动作的对象与修饰。"

    # 依语序由左至右排序，主干结论置于最后，去重并保留最多 5 条
    indexed_relations.sort(key=lambda pair: pair[0])
    dedup_rels: list[SyntaxRelation] = []
    seen_rel_keys: set[tuple[str, str, str]] = set()
    for _, r in indexed_relations:
        k = (r.source, r.relation, r.target)
        if k not in seen_rel_keys and r.source != r.target:
            seen_rel_keys.add(k)
            dedup_rels.append(r)

    return all_chunks, skeleton_topic, skeleton_predicate, dedup_rels[:5], hint


class OfflineGrammarEngine:
    """离线 N5→N1 句型匹配与助词解说引擎。"""

    def __init__(self) -> None:
        data_path = Path(__file__).resolve().parent.parent / "data" / "grammar_blueprint.json"
        raw: dict[str, Any] = json.loads(data_path.read_text(encoding="utf-8"))

        self.domains: list[str] = list(raw.get("domains", []))
        self.particles: dict[str, ParticleInfo] = {}
        for item in raw.get("particles", []):
            p = ParticleInfo(
                surface=item["surface"],
                level=item["level"],
                role=item["role"],
                formula=item["formula"],
                meaning=item["meaning"],
            )
            self.particles[p.surface] = p

        self.patterns: list[dict[str, Any]] = []
        self._compiled: list[tuple[re.Pattern[str], dict[str, Any]]] = []
        for pat in raw.get("patterns", []):
            self.patterns.append(pat)
            self._compiled.append((re.compile(pat["regex"]), pat))
        if not self.domains:
            self.domains = list(dict.fromkeys(p.get("category", "") for p in self.patterns if p.get("category")))

    def get_particle_info(self, surface: str) -> ParticleInfo | None:
        return self.particles.get(surface)

    def get_pattern_by_id(self, pattern_id: str) -> dict[str, Any] | None:
        for pat in self.patterns:
            if pat["id"] == pattern_id:
                return pat
        return None

    def analyze(self, tokenized: TokenizedSentence) -> SentenceGrammarAnalysis:
        sentence = tokenized.raw
        if getattr(tokenized, "language", "ja") == "en":
            word_glosses: list[tuple[str, str, str]] = []
            conj_notes: list[str] = []
            for tok in tokenized.tokens:
                if tok.is_punctuation or tok.is_function_word:
                    continue
                bridge = getattr(tok.lookup, "english_bridge", None) if tok.lookup else None
                if bridge is not None:
                    ja_hint = bridge.ja_links[0].term if bridge.ja_links else bridge.katakana
                    short_zh = (bridge.zh_gloss.split("；")[0] if bridge.zh_gloss else "")[:16]
                    tag = f"🇯🇵 {ja_hint}" if ja_hint else (bridge.pos or "")
                    word_glosses.append((tok.surface, tag, short_zh))
                    if tok.surface.lower() != tok.lemma.lower() and tok.lookup and tok.lookup.reasons:
                        conj_notes.append(
                            f"「{tok.surface}」← 原形「{tok.lemma}」（{' → '.join(tok.lookup.reasons)}）"
                        )
            return SentenceGrammarAnalysis(
                sentence=sentence,
                grammar_hits=[],
                particle_roles=[],
                conjugation_notes=conj_notes,
                verb_lessons=[],
                word_glosses=word_glosses,
                chunks=[],
                skeleton_topic="",
                skeleton_predicate="",
                logic_relations=[],
                reading_order_hint="英文视频英日联动模式：悬停任意实词即可同时看简体中文义、对应日语词（含片假名外来语对比）与已学熟词锚点。",
            )
        hits: list[GrammarHit] = []
        seen_ids: set[str] = set()

        token_lessons = [lesson_for_token(tok) for tok in tokenized.tokens]
        # 「本を読んだ／飲んだ／遊んだ」的「んだ」属于动词过去式；「読んだんだ」才在后面加了解释语气。
        past_endings: set[int] = set()
        for tok, lesson in zip(tokenized.tokens, token_lessons):
            if not tok.surface.endswith("んだ"):
                continue
            if lesson is not None and lesson.form in ("tenda", "tetanda", "terunda"):
                continue
            if tok.lookup and any("解释" in r or "追问" in r or "のだ" in r for r in tok.lookup.reasons):
                continue
            is_ta_past = (
                (lesson is not None and lesson.form == "ta")
                or (
                    tok.lemma.endswith(("む", "ぶ", "ぬ"))
                    and tok.surface != tok.lemma
                    and not tok.surface.endswith("んだんだ")
                )
            )
            if is_ta_past:
                past_endings.add(tok.end - 2)

        def _token_at(pos: int) -> Token | None:
            for tk in tokenized.tokens:
                if tk.start <= pos < tk.end:
                    return tk
            return None

        for regex, pat in self._compiled:
            pid = pat["id"]
            if pid in seen_ids:
                continue
            matched_text: str | None = None

            if pid == "n4_potential":
                # 必须由动词活用分析或可能形词尾确认，绝不把一般一段动词（食べる／見せる／忘れる）误判成可能形
                for tok, lesson in zip(tokenized.tokens, token_lessons):
                    if lesson is not None and lesson.form == "potential":
                        matched_text = tok.surface
                        break
                    if tok.lookup and any("可能" in r for r in tok.lookup.reasons):
                        matched_text = tok.surface
                        break
                    if (
                        tok.surface.endswith(("られる", "られた", "られない", "られなかった", "られます"))
                        and tok.surface != tok.lemma
                        and (tok.verb_type or (tok.lookup and any(
                            any(k in e.pos.lower() for k in ("v1", "v5", "vk", "一段", "五段"))
                            for e in tok.lookup.all_entries
                        )))
                    ):
                        matched_text = tok.surface
                        break
            elif pid == "n4_ba":
                # 排除「言葉／やばい／すばらしい／たとえば」等普通词汇，只匹配真实假定形 〜ば／〜ければ
                if "ければ" in sentence:
                    m_ba = regex.search(sentence)
                    if m_ba:
                        matched_text = m_ba.group(0)
                if matched_text is None:
                    for tok, lesson in zip(tokenized.tokens, token_lessons):
                        if lesson is not None and lesson.form == "ba":
                            matched_text = tok.surface
                            break
                        if tok.lookup and any("仮定" in r or "假定" in r or "〜ば" in r for r in tok.lookup.reasons):
                            matched_text = tok.surface
                            break
                        if tok.surface == "ば" and tok.is_function_word:
                            matched_text = "ば"
                            break
            elif pid == "n5_noda":
                m = next(
                    (hit for hit in regex.finditer(sentence) if hit.start() not in past_endings),
                    None,
                )
                if m:
                    matched_text = m.group(0)
            elif pid == "n4_nara":
                for hit in regex.finditer(sentence):
                    tk = _token_at(hit.start())
                    if tk is not None and tk.lemma in ("なる", "成る", "並ぶ", "必ず", "さよなら", "さようなら", "習う"):
                        continue
                    before_nara = sentence[: hit.start()]
                    if before_nara.endswith(("ければ", "ては", "では", "なきゃ")):
                        continue
                    matched_text = hit.group(0)
                    break
            elif pid == "n4_temo":
                for hit in regex.finditer(sentence):
                    tk = _token_at(hit.start())
                    if tk is not None and tk.surface in ("とても", "いつでも", "何でも", "なんでも", "誰でも", "だれでも", "どこでも"):
                        continue
                    if hit.group(0).startswith("でも"):
                        before_t = sentence[: hit.start()].rstrip()
                        if not before_t or before_t[-1] in "。、！？!?「『（(":
                            continue
                    matched_text = hit.group(0)
                    break
            elif pid == "n4_teoku":
                m = regex.search(sentence)
                if m:
                    seg = m.group(0)
                    if seg.startswith(("てお", "でお")):
                        matched_text = seg
                    else:
                        # 缩约形「とく／どく／といて」须与动词活用吻合，避免误判「届く／解く／説く」
                        for tok, lesson in zip(tokenized.tokens, token_lessons):
                            if lesson is not None and lesson.form in ("toku", "toite", "toita"):
                                matched_text = tok.surface
                                break
                            if tok.lookup and any("ておく" in r or "预先" in r for r in tok.lookup.reasons):
                                matched_text = tok.surface
                                break
            else:
                m = regex.search(sentence)
                if m:
                    matched_text = m.group(0)

            if matched_text:
                seen_ids.add(pid)
                hits.append(
                    GrammarHit(
                        pattern_id=pid,
                        level=pat["level"],
                        category=pat["category"],
                        name=pat["name"],
                        formula=pat["formula"],
                        meaning=pat["meaning"],
                        example=pat["example"],
                        matched_text=matched_text,
                    )
                )

        # 依难度由浅到深排列（N5 -> N1 -> 口语），若已命中 n5_teiru 则不重复显示同片语 col_teru_teta
        if "n5_teiru" in seen_ids and "col_teru_teta" in seen_ids:
            hits = [h for h in hits if h.pattern_id != "col_teru_teta"]
        level_rank = {"N5": 1, "N4": 2, "N3": 3, "N2": 4, "N1": 5, "口语": 6}
        hits.sort(key=lambda h: level_rank.get(h.level, 9))

        # 截取句中出现的核心助词（不重复）
        particle_roles: list[ParticleInfo] = []
        seen_p: set[str] = set()
        for tok in tokenized.tokens:
            p = self.particles.get(tok.surface)
            if p and p.surface not in seen_p:
                seen_p.add(p.surface)
                particle_roles.append(p)

        # 截取句中有实际活用变形的词（让学习者看懂怎么从原型变过来的）
        conj_notes: list[str] = []
        seen_c: set[str] = set()
        lessons: list[VerbLesson] = []
        for tok, lesson in zip(tokenized.tokens, token_lessons):
            if lesson:
                if lesson not in lessons:
                    lessons.append(lesson)
                continue
            if tok.lookup and tok.lookup.reasons and tok.surface != tok.lookup.lemma:
                key = f"{tok.surface}->{tok.lookup.lemma}"
                if key in seen_c:
                    continue
                seen_c.add(key)
                steps = " → ".join(tok.lookup.reasons)
                pos_txt = ""
                if tok.lookup.all_entries:
                    pos_txt = explain_pos_friendly(tok.lookup.all_entries[0].pos)
                pos_part = f"〔{pos_txt}〕" if pos_txt else ""
                conj_notes.append(f"「{tok.surface}」← 原形「{tok.lookup.lemma}」{pos_part}（{steps}）")

        # 组装逐词日语语序直译骨架（优先套用语境活用意涵，离线秒开！）
        word_glosses: list[tuple[str, str, str]] = []
        for tok in tokenized.tokens:
            if tok.is_punctuation:
                continue
            p_info = self.particles.get(tok.surface)
            if p_info is not None:
                word_glosses.append((tok.surface, p_info.role, ""))
            elif tok.lookup is not None:
                base_m = tok.lookup.best_concise_meaning("bilingual")
                ctx_m = format_contextual_meaning(tok.surface, tok.lemma, base_m, tok.lookup.reasons)
                # 语序骨架条保持精短（取括号前的语境核心意）
                short_m = ctx_m.split("（原形")[0].strip() if "（原形" in ctx_m else ctx_m
                if len(short_m) > 18:
                    short_m = short_m[:18] + "…"
                tag = "→".join(tok.lookup.reasons[:2]) if tok.lookup.reasons else ""
                word_glosses.append((tok.surface, tag, short_m))
            elif len(tok.surface) >= 2:
                word_glosses.append((tok.surface, "", ""))

        chunks, sk_topic, sk_pred, logic_rels, order_hint = _analyze_sentence_logic(
            tokenized, self.particles
        )

        return SentenceGrammarAnalysis(
            sentence=sentence,
            grammar_hits=hits,
            particle_roles=particle_roles,
            conjugation_notes=conj_notes,
            verb_lessons=lessons,
            word_glosses=word_glosses,
            chunks=chunks,
            skeleton_topic=sk_topic,
            skeleton_predicate=sk_pred,
            logic_relations=logic_rels,
            reading_order_hint=order_hint,
        )
