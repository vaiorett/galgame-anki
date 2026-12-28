"""查词、学习地图与 Anki 共用的离线用法说明。"""
from __future__ import annotations

import re
from html import escape

from galgame_anki.core.context_meaning import analyze_lookup_context
from galgame_anki.core.grammar_engine import ParticleInfo
from galgame_anki.core.study_map import token_group
from galgame_anki.core.tokenizer import Token
from galgame_anki.core.verb_lesson import FORMS, GROUP_GUIDES, SPOKEN_ENDINGS, build_lesson

# 依读者想说的意思排列。同形的可能、被动分开解释。
_VERB_SECTIONS = (
    ("平常怎么说、已经做了没", ("ta", "nai", "masu", "nakatta", "masu_past", "masu_neg")),
    ("两件事怎么接、事情到了哪一步", ("te", "teiru", "teita", "tara", "ba")),
    ("想做、做得到、叫谁去做", ("tai", "volitional", "potential", "passive", "causative", "imperative", "tero")),
    ("对话里常听到的短说法", tuple(SPOKEN_ENDINGS)),
)

_EXAMPLES = {
    "見る": (("映画を見る。", "看电影。"), ("ちょっと見てみる。", "我先看一眼。第二个「みる」表示试试看。")),
    "食べる": (("もう食べた。", "我已经吃了。"), ("まだ食べていない。", "我还没吃。"), ("ここで食べてもいい？", "可以在这里吃吗？")),
    "読む": (("本を読む。", "读书。"), ("空気を読む。", "看气氛，留意别人的反应。")),
    "書く": (("名前を書く。", "写名字。"), ("忘れないように書いておく。", "先写下来，免得忘记。")),
    "行く": (("学校に行く。", "去学校。"), ("これからも続けていく。", "以后还会继续下去。这里的「いく」说的是接下来的发展。")),
    "分かる": (("意味が分かった。", "我懂这是什么意思了。"), ("もう分かっているよ。", "我已经知道了。这里说的是现在懂。")),
    "取る": (("塩を取って。", "帮我拿一下盐。"), ("休みを取る。", "请假休息。")),
    "かける": (("電話をかける。", "打电话。"), ("眼鏡をかける。", "戴眼镜。")),
    "に": (("七時に出る。", "七点出门。「に」指出时间。"), ("駅に着く。", "到车站。「に」指出到达的地方。"), ("友達に渡す。", "交给朋友。「に」指出谁收到。")),
    "で": (("駅で待つ。", "在车站等。说的是在哪里等。"), ("電車で行く。", "搭电车去。说的是怎么去。")),
    "を": (("水を飲む。", "喝水。水是喝下去的东西。"), ("橋を渡る。", "过桥。桥是经过的地方。")),
    "が": (("誰が来た？", "谁来了？在问是谁。"), ("行きたいが、時間がない。", "想去，但没时间。这里的「が」连起两句话。")),
    "は": (("私は学生です。", "说到我，我是学生。"), ("今日は行ける。", "今天能去。重读「今日」时，常暗示其他日子有不同情况。")),
    "と": (("友達と話す。", "跟朋友说话。"), ("「行く」と言った。", "说了「要去」。引号里是说话的内容。")),
    "も": (("私も行く。", "我也去。"), ("三時間も待った。", "竟然等了三个小时。")),
    "の": (("私の本。", "我的书。"), ("読むのが好き。", "喜欢阅读。「の」把读书这件事拿出来说。")),
}


def _table(title, rows):
    if not rows:
        return ""
    cells = "".join(f"<tr><td><b>{escape(word)}</b></td><td>{escape(note)}</td></tr>" for word, note in rows)
    return f"<h4>{escape(title)}</h4><table cellpadding='4' cellspacing='0'>{cells}</table>"


def _verb_guide(lemma, group, surface):
    sections = []
    matched = []
    for heading, forms in _VERB_SECTIONS:
        rows = []
        for form in forms:
            lesson = build_lesson(lemma, group, form)
            if not lesson:
                continue
            if lesson.surface == surface:
                matched.append(lesson)
            note = FORMS[form][2]
            if lesson.expanded:
                note = f"完整说法是「{lesson.expanded}」。{note}"
            rows.append((lesson.surface, note))
        sections.append(_table(heading, rows))
    if matched:
        first = matched[0]
        intro = first.diagram() + f"<p>{escape(first.rule)}</p>"
        if len(matched) > 1:
            intro += "<p>这个写法有几种意思。看句子是在说谁有能力做，还是谁受到了别人的动作影响。说到长辈时，「られる」也可能是在表示尊敬。</p>"
        intro += "<p>" + "<br>".join(escape(FORMS[v.form][2]) for v in matched) + "</p>"
    elif surface == lemma:
        intro = f"<p>句中的「{escape(lemma)}」就是查字典时的写法。可以用来说平常做的事，也可以说接下来要做的事。</p>"
    else:
        intro = f"<p>字典里写作「{escape(lemma)}」。下面用这个原形比较不同的说法。</p>"
    # 以同一套词尾规则组合，不用把整个字典抄进卡片。
    te = build_lesson(lemma, group, "te")
    nai = build_lesson(lemma, group, "nai")
    polite = build_lesson(lemma, group, "masu_neg")
    if te and nai and polite:
        more = [(polite.surface + "でした", "客气地说当时没做。"),
                (nai.surface + "でください", "请对方不要做。"),
                (te.surface + "ください", "请对方做。"),
                (te.surface + "もいい", "可以做。句尾上扬时可以用来问可不可以。"),
                (te.surface + "はいけない", "规定或提醒对方不可以做。"),
                (te.surface + "みる", "试着做一次，看看结果。"),
                (te.surface + "おく", "先做好准备，或让结果保持着。")]
        if lemma in ("ある", "有る", "在る"):
            more = more[:1]
        cause = build_lesson(lemma, group, "causative")
        if cause:
            more.append((cause.surface[:-1] + "られる", "被别人要求去做，往往带有不情愿的感觉。"))
        sections.append(_table("再多接一个词尾", more))
        layers = []
        for form, intent in (("potential", "能做到"), ("passive", "受到别人的动作影响"), ("causative", "叫人做或允许人做")):
            root = build_lesson(lemma, group, form)
            if root is None:
                continue
            stem = root.surface[:-1]
            variants = [(stem + "ない", "否定"), (stem + "た", "过去"), (stem + "なかった", "过去的否定")]
            for word, ending in variants:
                note = f"先看「{root.surface}」（{intent}），再看结尾表示{ending}。"
                layers.append((word, note))
                if word == surface:
                    intro += f"<p><b>{escape(lemma)} → {escape(root.surface)} → {escape(word)}</b><br>{escape(note)}</p>"
        sections.append(_table("能不能、被怎么了、当时有没有", layers))
    return intro + f"<h4>这一类动词怎么变？</h4><p>{escape(GROUP_GUIDES[group])}</p>" + "".join(sections)


def word_usage_html(
    token: Token,
    meaning: str = "",
    particle: ParticleInfo | None = None,
    *,
    sentence: str = "",
    tokens: tuple[Token, ...] | list[Token] = (),
) -> str:
    lemma = token.lemma
    if not lemma or token.is_punctuation:
        return ""
    if getattr(token, "language", "ja") == "en":
        bridge = getattr(token.lookup, "english_bridge", None) if token.lookup else None
        if bridge is not None:
            return bridge.to_anki_usage_html(
                surface=token.surface,
                reasons=token.lookup.reasons if token.lookup else (),
            )
        base_m = f"<p><b>这句的意思</b>　{escape(meaning)}</p>" if meaning else ""
        return f"<h3>{escape(token.surface)}</h3>{base_m}<p>可点击「一键收录」或「提问」进一步拆解此英文表达与日语对应说法。</p>"
    sections = [f"<h3>{escape(token.surface)}</h3>"]
    basis = ""
    ctx_usage = ""
    ctx_contrast = ""
    if sentence:
        ctx_m, basis, ctx_usage, ctx_contrast = analyze_lookup_context(token, sentence, "", tokens=tokens)
        if not meaning and ctx_m:
            meaning = ctx_m
    if meaning:
        badge_html = f"　<span style='color:#d9468f;'>[{escape(basis)}]</span>" if basis else ""
        sections.append(f"<p><b>这句的意思</b>　{escape(meaning)}{badge_html}</p>")
    if ctx_usage:
        sections.append(f"<p><b>本句用法</b>　{escape(ctx_usage)}</p>")
    if ctx_contrast:
        sections.append(f"<p style='color:#7c6f9b;'>{escape(ctx_contrast)}</p>")
    entries = token.lookup.all_entries if token.lookup else []
    tags = " ".join([token.part_of_speech, *(entry.pos for entry in entries)])
    group = token_group(token)
    na_adjective = any(tag in tags for tag in ("adj-na", "形容動詞", "形容动词", "形状詞", "形状词"))
    if token.is_phrase:
        sections.append("<p>这几个字合起来表达一个意思，先把它们当作一整组来读。</p>")
    if particle:
        sections.append(f"<p>{escape(particle.meaning)}</p><p>接法：{escape(particle.formula)}</p>")
    elif group:
        base = lemma + "する" if group == "vs" and not lemma.endswith("する") else lemma
        sections.append(_verb_guide(base, group, token.surface))
    elif not na_adjective and ("adj-i" in tags or "形容詞" in tags or "形容词" in tags) and lemma.endswith("い"):
        good_adjectives = ("いい", "かっこいい", "格好いい", "気持ちいい", "ちょうどいい")
        stem = lemma[:-2] + "よ" if lemma in good_adjectives else lemma[:-1]
        sections.append("<p>这个词用来形容人或事物。换个结尾，就能说现在怎样、以前怎样。</p>")
        if lemma in good_adjectives:
            sections.append("<p>这个「いい」换结尾时用「よ」，例如「いい → よかった」（好 → 之前很好）。</p>")
        sections.append(_table("同一个特点，换个说法", [
            (lemma, "直接描述，也能放在名词前。"),
            (stem + "くない", "说某个特点不成立，如「高くない」是不高或不贵。"),
            (stem + "かった", "以前是这样。"),
            (stem + "くなかった", "以前没有这样。"),
            (stem + "くて", "接着说另一个特点或原因。"),
            (stem + "ければ", "如果是这样。"),
            (stem + "くなる", "变成这样。"),
        ]))
    elif na_adjective or re.search(r"\bn\b|名詞|名词|\bpron\b|\bpn\b", tags):
        rows = [
            (lemma + "だ", "直接说明。"),
            (lemma + "です", "说得客气一点。"),
            (lemma + "じゃない", "否定这个说法。"),
            (lemma + "だった", "说的是以前。"),
            (lemma + "じゃなかった", "以前并非如此。"),
            (lemma + "なら", "如果是这样，或接着这个话题说下去。"),
        ]
        if na_adjective:
            rows.append((lemma + "な＋名词", "形容后面的东西，如「静かな部屋」是安静的房间。"))
        else:
            rows.append((lemma + "の＋名词", "接另一个名词，如「猫の名前」是猫的名字。"))
        sections.append(_table("词本身保留，换后面接的字", rows))
    elif "adv" in tags or "副詞" in tags or "副词" in tags:
        sections.append("<p>这是副词。读到这个词，往后找它描述的动作或状态，看它说的是程度、时间，还是做事的方式。</p>")
    if examples := _EXAMPLES.get(lemma):
        sections.append(_table("换个场合怎么用", examples))
    if token.lookup:
        senses = token.lookup.senses_by_language(max_per_lang=8)
        for language, label in (("zh", "词典里还有哪些意思"), ("ja", "日文词典怎么解释"), ("en", "英文词典怎么解释")):
            others = [s.text for s in senses[language] if s.text and s.text != meaning]
            if others:
                sections.append(f"<h4>{label}</h4><ul>" + "".join(f"<li>{escape(t)}</li>" for t in others) + "</ul>")
                break
    if len(sections) == 1:
        sections.append("<p>本机词典还没有足够资料说明这个词的用法。</p>")
    return "".join(sections)
