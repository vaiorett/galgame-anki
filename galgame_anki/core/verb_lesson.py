"""从原形与词典类别推导常见词形。只有表面形完整吻合时才解释实际台词。"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from html import escape
import re

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from galgame_anki.core.tokenizer import Token


# 原形、词典类别、中文动作（用于蓝图的可切换例句）
EXAMPLES = (
    ("食べる", "v1", "吃"), ("帰る", "v5", "回家"), ("見る", "v1", "看"),
    ("話す", "v5", "说话"), ("殺す", "v5", "杀死"), ("書く", "v5", "写"),
    ("泳ぐ", "v5", "游泳"), ("読む", "v5", "读"), ("待つ", "v5", "等"),
    ("買う", "v5", "买"), ("遊ぶ", "v5", "玩"), ("死ぬ", "v5", "死"),
    ("行く", "v5", "去"), ("する", "vs", "做"), ("来る", "vk", "来"),
)
GROUPS = {"v1": "一段", "v5": "五段", "vs": "サ变", "vk": "カ变"}
# 同一段说明会出现在查词、Anki 卡背和入门速查。
GROUP_GUIDES = {
    "v5": "五段动词的最后一个音会随意思改变。「書く」（かく，写）的结尾可以读成 か、き、く、け、こ。它们分别带有 a、i、u、e、o 五种母音，所以叫五段。",
    "v1": "一段动词换说法时，前面那段通常保留。例如「食べる」（たべる，吃），保留「食べ」，接「ない」就是不吃，接「た」就是吃了。",
    "vs": "「する」（做）有自己的一套变法。「しない」是不做，「した」是做了。「勉強する」（读书）也照样换后面的「する」。词典常叫它「サ变」。",
    "vk": "「来る」（くる，来）有自己的一套变法。同一个「来」也会换读音。「来ない」（こない）是不来，「来た」（きた）是来了。词典常叫它「カ变」。",
}
GODAN_EXAMPLES = (
    ("書かない", "かかない", "不写。接「ない」前用 か（ka）。"),
    ("書きます", "かきます", "写。跟人客气地说时用 き（ki）接「ます」。"),
    ("書く", "かく", "写。字典收的是这个写法，最后是 く（ku）。"),
    ("書ける", "かける", "能写。这里用 け（ke）接「る」。"),
    ("書こう", "かこう", "来写吧。这里用 こ（ko）接「う」。"),
)
FORMS = {
    "te": ("接下一段", "て形", "把动作接下去。接「ください」可提出请求，接另一个动作可说明先后或方式。"),
    "nai": ("说「不做」", "ない形", "「ない」否定前面的动作。"),
    "nakatta": ("说「当时没做」", "なかった形", "「なかった」表示过去的否定（当时没有做）。"),
    "tara": ("提出假设", "〜たら", "先换成た形，再加「ら」，提出「如果……」的条件。"),
    "ba": ("条件假定", "〜ば（假定形）", "把事情当作条件来说，例如「時間があれば」就是「如果有时间」。"),
    "ta": ("说「做了」", "た形", "把动作当成已发生或已完成的事来说。"),
    "masu": ("礼貌地说", "ます形", "「ます」让说法较礼貌；是习惯还是将来，要看时间和上下文。"),
    "masu_past": ("礼貌地说「做了」", "ました形", "「ました」是礼貌体的过去式。"),
    "masu_neg": ("礼貌地说「不做」", "ません形", "「ません」是礼貌体的否定式。"),
    "tai": ("说「想做」", "たい形", "「たい」表示想做前面的动作。"),
    "potential": ("说「能够做」", "可能形", "表示有能力或条件做到该动作（例如「食べられる」可以是「吃得下」，也可能是「被吃掉」，要看谁做了什么）。"),
    "passive": ("说「被做」", "被动形", "从受影响的人来说这件事。「先生に褒められた」就是「被老师夸了」。"),
    "causative": ("说「让／叫人做」", "使役形", "表示让、允许或强迫对方做该动作。"),
    "volitional": ("说「来做吧／打算」", "意志形", "可以自己下决心，也可以邀别人一起做。"),
    "imperative": ("直接命令", "命令形", "语气最强硬的直接命令，常在紧急时或很不客气时听到。"),
    "tero": ("要求对方继续", "てろ／でろ", "「〜ていろ」口语常省掉「い」。说话者命令对方继续做某事，或维持目前的状态，语气强硬。"),
    "teiru": ("说动作或状态持续", "ている", "先接成て形，再接「いる」。可描述正在做的事，也可描述动作留下的状态。"),
    "teita": ("说当时持续着", "ていた", "表示过去某时点正在进行，或当时维持着某种状态。"),
}
# 完整词尾、以「て／で」接续后的两种缩写、句中作用。なきゃ／なくちゃ 以否定形为基础。
SPOKEN_ENDINGS = {
    "teru": ("ている", "てる", "でる", "动作正在进行，或先前动作造成的状态仍在持续。"),
    "teta": ("ていた", "てた", "でた", "把时间拉回先前：当时正在做，或当时仍是那个状态。"),
    "tenai": ("ていない", "てない", "でない", "当前没有在做，或到目前为止还没做。"),
    "tenakatta": ("ていなかった", "てなかった", "でなかった", "当时没有在做，或那时为止还没做。"),
    "tenda": ("ているのだ", "てんだ", "でんだ", "把持续中的动作当作解释；搭配疑问词时，常带有追问的语气。"),
    "terunda": ("ているんだ", "てるんだ", "でるんだ", "口语用正在进行／持续中的状态向对方说明原因或现况。"),
    "tetanda": ("ていたのだ", "てたんだ", "でたんだ", "用先前正在做的事解释眼前情况。"),
    "chau": ("てしまう", "ちゃう", "じゃう", "表示把动作做完，也可能带有『不小心、偏偏』的心情。"),
    "chatta": ("てしまった", "ちゃった", "じゃった", "事情已经做完或发生了；是否有懊恼，要看上下文。"),
    "toku": ("ておく", "とく", "どく", "先做某事，让之后用得上，或让结果保持下去。"),
    "toite": ("ておいて", "といて", "どいて", "先做好或让状态保持下去；用在句末时常是在请对方这么做。"),
    "toita": ("ておいた", "といた", "どいた", "已经事先做好了准备，或已经把状态留着。"),
    "chadame": ("てはだめ", "ちゃだめ", "じゃだめ", "禁止前面的动作，意思是『不能这么做』。"),
    "nakya": ("なければ", "なきゃ", "なきゃ", "意思是『如果不……』。句末省略后半句时，常暗示『得去做』。"),
    "nakucha": ("なくては", "なくちゃ", "なくちゃ", "意思是『如果不……不行』，口语常省略后半句表示『必须去做』。"),
}
FORMS.update({key: (short + " 的用法", full + " → " + short, meaning)
              for key, (full, short, _voiced, meaning) in SPOKEN_ENDINGS.items()})

# 每种词形对应的精准中文活用步骤标签（供语境释义与卡片显示，杜绝否定／禁止／必须极性反转）
FORM_REASONS: dict[str, tuple[str, ...]] = {
    "te": ("て形",),
    "nai": ("否定形",),
    "nakatta": ("否定形", "过去形"),
    "tara": ("假定条件（〜たら）",),
    "ba": ("假定条件（〜ば）",),
    "ta": ("过去形",),
    "masu": ("礼貌形（〜ます）",),
    "masu_past": ("礼貌形（〜ます）", "过去形"),
    "masu_neg": ("礼貌形（〜ます）", "否定形"),
    "tai": ("愿望（〜たい）",),
    "potential": ("可能形",),
    "passive": ("被动形",),
    "causative": ("使役形",),
    "volitional": ("意志／提议形",),
    "imperative": ("命令形",),
    "tero": ("进行／状态（〜ている）", "命令形"),
    "teiru": ("进行／状态（〜ている）",),
    "teita": ("进行／状态（〜ている）", "过去形"),
}
SPOKEN_REASONS: dict[str, tuple[str, ...]] = {
    "teru": ("进行／状态（〜ている）",),
    "teta": ("进行／状态（〜ている）", "过去形"),
    "tenai": ("进行／状态（〜ている）", "否定形"),
    "tenakatta": ("进行／状态（〜ている）", "否定形", "过去形"),
    "tenda": ("进行／状态（〜ている）", "解释／追问（〜のだ）"),
    "terunda": ("进行／状态（〜ている）", "解释（〜のだ）"),
    "tetanda": ("进行／状态（〜ている）", "过去形", "解释（〜のだ）"),
    "chau": ("完了／遗憾（〜てしまう）",),
    "chatta": ("完了／遗憾（〜てしまう）", "过去形"),
    "toku": ("预先（〜ておく）",),
    "toite": ("预先（〜ておく）", "て形"),
    "toita": ("预先（〜ておく）", "过去形"),
    "chadame": ("禁止（〜てはだめ）",),
    "nakya": ("必须（〜なければ）",),
    "nakucha": ("必须（〜なくては）",),
}
FORM_REASONS.update(SPOKEN_REASONS)

# 五段动词的 あ段、い段與て形接尾（濁音時為で）
ROWS = {
    "う": ("わ", "い", "って"), "つ": ("た", "ち", "って"), "る": ("ら", "り", "って"),
    "む": ("ま", "み", "んで"), "ぶ": ("ば", "び", "んで"), "ぬ": ("な", "に", "んで"),
    "く": ("か", "き", "いて"), "ぐ": ("が", "ぎ", "いで"), "す": ("さ", "し", "して"),
}
# 五段动词的 え段（可能／假定／命令）与 お段（意志）
ROWS_EO = {
    "う": ("え", "お"), "つ": ("て", "と"), "る": ("れ", "ろ"),
    "む": ("め", "も"), "ぶ": ("べ", "ぼ"), "ぬ": ("ね", "の"),
    "く": ("け", "こ"), "ぐ": ("げ", "ご"), "す": ("せ", "そ"),
}

_GODAN_SURU_VERBS = frozenset({
    "こする", "擦る", "ゆする", "揺する", "すする", "啜る",
    "かする", "掠る", "なする", "いぶする",
})
_ARU_LEMMAS = frozenset({"ある", "有る", "在る"})
_IRU_LEMMAS = frozenset({"いる", "居る"})
_ARU_BLOCKED_FORMS = frozenset({
    "teiru", "teita", "tero", "teru", "teta", "tenai", "tenakatta",
    "tenda", "terunda", "tetanda", "imperative", "volitional",
    "potential", "passive", "causative",
})
_IRU_BLOCKED_FORMS = frozenset({
    "teiru", "teita", "tero", "teru", "teta", "tenai", "tenakatta",
    "tenda", "terunda", "tetanda",
})


@dataclass(frozen=True)
class VerbLesson:
    lemma: str
    group: str
    form: str
    fixed: str
    old: str
    new: str
    rule: str
    expanded: str = ""

    @property
    def surface(self) -> str:
        return self.fixed + self.new

    @property
    def reasons(self) -> tuple[str, ...]:
        return FORM_REASONS.get(self.form, ())

    def diagram(self, result_label: str = "台词里") -> str:
        # 使用底线及粗体标记改动；Qt 与 Anki 直接继承各自主题的文字色。
        fixed, old, new = map(escape, (self.fixed, self.old, self.new))
        columns = [("词典里", f"{fixed}<u>{old}</u>")]
        if self.expanded:
            columns.append(("省略前", escape(self.expanded)))
        elif self.form in ("teiru", "teita", "tero", "tara"):
            suffix = {"teiru": "いる", "teita": "いた", "tero": "ろ", "tara": "ら"}[self.form]
            step = "先變成た形" if self.form == "tara" else "先接动作"
            columns.append((step, f"{fixed}<u>{escape(self.new.removesuffix(suffix))}</u>"))
        columns.append((result_label, f"{fixed}<b><u>{new}</u></b>"))
        headings = "<td></td>".join(f"<td>{escape(title)}</td>" for title, _ in columns)
        words = "<td> → </td>".join(f'<td><big>{word}</big></td>' for _, word in columns)
        return f'<table cellpadding="3" cellspacing="0"><tr>{headings}</tr><tr>{words}</tr></table>'

    def html(self) -> str:
        return self.diagram() + f'<div>{escape(self.rule)}</div><div>{escape(FORMS[self.form][2])}</div>'


def build_lesson(lemma: str, group: str, form: str) -> VerbLesson | None:
    if not lemma or form not in FORMS:
        return None
    if lemma in _ARU_LEMMAS and form in _ARU_BLOCKED_FORMS:
        return None
    if lemma in _IRU_LEMMAS and form in _IRU_BLOCKED_FORMS:
        return None
    if form in SPOKEN_ENDINGS:
        negative = form in ("nakya", "nakucha")
        base = build_lesson(lemma, group, "nai" if negative else "te")
        if base is None:
            return None
        full, short, voiced, _ = SPOKEN_ENDINGS[form]
        if negative:
            stem = base.new.removesuffix("ない")
        else:
            stem = base.new[:-1]
            if base.new.endswith("で"):
                full, short = "で" + full[1:], voiced
        expanded = base.fixed + stem + full
        rule = f"口语把「{full}」说成「{short}」。"
        return VerbLesson(lemma, group, form, base.fixed, base.old, stem + short, rule, expanded)
    old, fixed = lemma[-1], lemma[:-1]
    if group in ("vs", "vk"):
        if group == "vs" and lemma.endswith("する") and lemma not in _GODAN_SURU_VERBS:
            old, fixed = "する", lemma[:-2]
            mapping = {
                "te": "して", "nai": "しない", "nakatta": "しなかった",
                "ta": "した", "tara": "したら", "ba": "すれば",
                "masu": "します", "masu_past": "しました", "masu_neg": "しません",
                "tai": "したい", "potential": "できる", "passive": "される",
                "causative": "させる", "volitional": "しよう", "imperative": "しろ",
                "teiru": "している", "teita": "していた", "tero": "してろ",
            }
            rule = "する 这一组要整组认。先找出「する」，再换上右边的写法。"
        elif group == "vk" and lemma.endswith(("来る", "くる")):
            is_kanji = lemma.endswith("来る")
            old, fixed = lemma[-2:], lemma[:-2]
            if is_kanji:
                mapping = {
                    "te": "来て", "nai": "来ない", "nakatta": "来なかった",
                    "ta": "来た", "tara": "来たら", "ba": "来れば",
                    "masu": "来ます", "masu_past": "来ました", "masu_neg": "来ません",
                    "tai": "来たい", "potential": "来られる", "passive": "来られる",
                    "causative": "来させる", "volitional": "来よう", "imperative": "来い",
                    "teiru": "来ている", "teita": "来ていた", "tero": "来てろ",
                }
            else:
                mapping = {
                    "te": "きて", "nai": "こない", "nakatta": "こなかった",
                    "ta": "きた", "tara": "きたら", "ba": "くれば",
                    "masu": "きます", "masu_past": "きました", "masu_neg": "きません",
                    "tai": "きたい", "potential": "こられる", "passive": "こられる",
                    "causative": "こさせる", "volitional": "こよう", "imperative": "こい",
                    "teiru": "きている", "teita": "きていた", "tero": "きてろ",
                }
            rule = "来る（くる）会换读音。否定／可能／被动／使役／意志／命令读「こ」，ます／て／た读「き」，ば读「く」。"
        else:
            return None
        return VerbLesson(lemma, group, form, fixed, old, mapping[form], rule)
    elif group == "v1" and old == "る":
        mapping = {
            "te": "て", "nai": "ない", "nakatta": "なかった",
            "ta": "た", "tara": "たら", "ba": "れば",
            "masu": "ます", "masu_past": "ました", "masu_neg": "ません",
            "tai": "たい", "potential": "られる", "passive": "られる",
            "causative": "させる", "volitional": "よう", "imperative": "ろ",
            "teiru": "ている", "teita": "ていた", "tero": "てろ",
        }
        rule = f"保留「{fixed}」，去掉「る」，再接需要的词尾。这是「一段」的变法。"
        if form in ("potential", "passive"):
            rule += " 一段动词的「〜られる」兼作可能形与被动形（口语可能形常省略为「〜れる」），需配合助词判断。"
        return VerbLesson(lemma, group, form, fixed, old, mapping[form], rule)
    elif group == "v5" and old in ROWS:
        a, i, te = ROWS[old]
        e, o = ROWS_EO[old]
        if lemma in ("行く", "いく", "ゆく") or lemma.endswith("行く"):
            te = "って"
        elif lemma in ("問う", "請う", "乞う", "こう", "とう"):
            te = "うて"
        ta = te[:-1] + ("だ" if te.endswith("で") else "た")
        if form in ("nai", "nakatta") and lemma in _ARU_LEMMAS:
            new_aru = "ない" if form == "nai" else "なかった"
            return VerbLesson(lemma, group, form, "", lemma, new_aru, f"表示存在的「ある」否定时整个换成「{new_aru}」。")
        if form in ("masu", "masu_past", "masu_neg") and lemma in (
            "くださる", "下さる", "なさる", "いらっしゃる", "おっしゃる", "仰る", "ござる", "御座る"
        ):
            hon_suffix = {"masu": "います", "masu_past": "いました", "masu_neg": "いません"}[form]
            return VerbLesson(lemma, group, form, fixed, old, hon_suffix, "这个敬语动词接「ます」时，把「る」换成「い」，再接敬体词尾。")
        mapping = {
            "te": te, "ta": ta, "tara": ta + "ら", "ba": e + "ば",
            "nai": a + "ない", "nakatta": a + "なかった",
            "masu": i + "ます", "masu_past": i + "ました", "masu_neg": i + "ません",
            "tai": i + "たい", "potential": e + "る", "passive": a + "れる",
            "causative": a + "せる", "volitional": o + "う", "imperative": e,
            "teiru": te + "いる", "teita": te + "いた", "tero": te + "ろ",
        }
        if form in ("te", "teiru", "teita", "tero", "ta", "tara"):
            ending = ta if form in ("ta", "tara") else te
            rule = f"保留前面的字，把词尾「{old}」换成「{ending}」。"
            if lemma in ("行く", "いく", "ゆく") or lemma.endswith("行く"):
                rule += "行く 是例外，和「書く → 書いて」的接法不同。"
        elif form in ("potential", "ba", "imperative"):
            suffix_map = {"potential": "る", "ba": "ば", "imperative": ""}
            suf = suffix_map[form]
            rule = (
                f"词尾先从「{old}」换成 え段「{e}」" + (f"，再接「{suf}」。" if suf else "即可构成命令形。")
            )
        elif form == "volitional":
            rule = f"词尾先从「{old}」换成 お段「{o}」，再接「う」。"
        else:
            step = a if form in ("nai", "nakatta", "passive", "causative") else i
            suffix = {
                "nai": "ない", "nakatta": "なかった",
                "passive": "れる", "causative": "せる",
                "masu": "ます", "masu_past": "ました", "masu_neg": "ません", "tai": "たい",
            }[form]
            rule = f"词尾先从「{old}」换成「{step}」，再接「{suffix}」。"
        rule += " 同一个词尾会随接法换音，这是「五段」的特征。"
        if form == "tara":
            rule += " 加上「ら」后，整个形式表示条件。"
        return VerbLesson(lemma, group, form, fixed, old, mapping[form], rule)
    else:
        return None


@lru_cache(maxsize=2048)
def spoken_surfaces(lemma: str, group: str) -> frozenset[str]:
    return frozenset(lesson.surface for form in SPOKEN_ENDINGS
                     if (lesson := build_lesson(lemma, group, form)))


@lru_cache(maxsize=2048)
def spoken_reasons_for_surface(lemma: str, group: str, surface: str) -> tuple[str, ...]:
    """返回口语缩写表层形对应的精准活用步骤（如 食べちゃだめ → ('禁止（〜てはだめ）',)）。"""
    for form in SPOKEN_ENDINGS:
        lesson = build_lesson(lemma, group, form)
        if lesson and lesson.surface == surface:
            return SPOKEN_REASONS.get(form, ())
    return ()


@lru_cache(maxsize=2048)
def form_reasons_for_surface(lemma: str, group: str, surface: str) -> tuple[str, ...]:
    """返回任意已定义词形表层对应的精准活用步骤。"""
    for form in FORMS:
        lesson = build_lesson(lemma, group, form)
        if lesson and lesson.surface == surface:
            return FORM_REASONS.get(form, ())
    return ()


def verb_group(lemma: str, pos: str) -> str:
    if "一段" in pos or re.search(r"\bv1\b", pos):
        return "v1"
    if "五段" in pos or re.search(r"\bv5", pos) or lemma in _GODAN_SURU_VERBS:
        return "v5"
    if "サ変" in pos or re.search(r"\bvs\b", pos) or lemma.endswith("する"):
        return "vs"
    if "カ変" in pos or re.search(r"\bvk\b", pos) or lemma in ("来る", "くる") or lemma.endswith(("て来る", "で来る", "てくる", "でくる")):
        return "vk"
    return ""


def lesson_for_token(token: Token, *, preview: bool = False) -> VerbLesson | None:
    if token.surface == token.lemma and not preview:
        return None
    parts_of_speech = [entry.pos for entry in token.lookup.all_entries] if token.lookup else []
    for pos in [token.verb_type, *parts_of_speech]:
        group = verb_group(token.lemma, pos)
        if not group:
            continue
        for form in FORMS:
            lesson = build_lesson(token.lemma, group, form)
            if lesson and (lesson.surface == token.surface or (preview and token.surface == token.lemma)):
                return lesson
    return None
