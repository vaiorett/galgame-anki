"""查詞、學習地圖與 Anki 共用的離線用法說明。"""
from __future__ import annotations

import re
from html import escape

from galgame_anki.core.context_meaning import analyze_lookup_context
from galgame_anki.core.grammar_engine import ParticleInfo
from galgame_anki.core.study_map import token_group
from galgame_anki.core.tokenizer import Token
from galgame_anki.core.verb_lesson import FORMS, GROUP_GUIDES, SPOKEN_ENDINGS, build_lesson

# 依讀者想說的意思排列。同形的可能、被動分開解釋。
_VERB_SECTIONS = (
    ("平常怎麼說、已經做了沒", ("ta", "nai", "masu", "nakatta", "masu_past", "masu_neg")),
    ("兩件事怎麼接、事情到了哪一步", ("te", "teiru", "teita", "tara", "ba")),
    ("想做、做得到、叫誰去做", ("tai", "volitional", "potential", "passive", "causative", "imperative", "tero")),
    ("對話裡常聽到的短說法", tuple(SPOKEN_ENDINGS)),
)

_EXAMPLES = {
    "見る": (("映画を見る。", "看電影。"), ("ちょっと見てみる。", "我先看一眼。第二個「みる」表示試試看。")),
    "食べる": (("もう食べた。", "我已經吃了。"), ("まだ食べていない。", "我還沒吃。"), ("ここで食べてもいい？", "可以在這裡吃嗎？")),
    "読む": (("本を読む。", "讀書。"), ("空気を読む。", "看氣氛，留意別人的反應。")),
    "書く": (("名前を書く。", "寫名字。"), ("忘れないように書いておく。", "先寫下來，免得忘記。")),
    "行く": (("学校に行く。", "去學校。"), ("これからも続けていく。", "以後還會繼續下去。這裡的「いく」說的是接下來的發展。")),
    "分かる": (("意味が分かった。", "我懂這是什麼意思了。"), ("もう分かっているよ。", "我已經知道了。這裡說的是現在懂。")),
    "取る": (("塩を取って。", "幫我拿一下鹽。"), ("休みを取る。", "請假休息。")),
    "かける": (("電話をかける。", "打電話。"), ("眼鏡をかける。", "戴眼鏡。")),
    "に": (("七時に出る。", "七點出門。「に」指出時間。"), ("駅に着く。", "到車站。「に」指出到達的地方。"), ("友達に渡す。", "交給朋友。「に」指出誰收到。")),
    "で": (("駅で待つ。", "在車站等。說的是在哪裡等。"), ("電車で行く。", "搭電車去。說的是怎麼去。")),
    "を": (("水を飲む。", "喝水。水是喝下去的東西。"), ("橋を渡る。", "過橋。橋是經過的地方。")),
    "が": (("誰が来た？", "誰來了？在問是誰。"), ("行きたいが、時間がない。", "想去，但沒時間。這裡的「が」連起兩句話。")),
    "は": (("私は学生です。", "說到我，我是學生。"), ("今日は行ける。", "今天能去。重讀「今日」時，常暗示其他日子有不同情況。")),
    "と": (("友達と話す。", "跟朋友說話。"), ("「行く」と言った。", "說了「要去」。引號裡是說話的內容。")),
    "も": (("私も行く。", "我也去。"), ("三時間も待った。", "竟然等了三個小時。")),
    "の": (("私の本。", "我的書。"), ("読むのが好き。", "喜歡閱讀。「の」把讀書這件事拿出來說。")),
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
                note = f"完整說法是「{lesson.expanded}」。{note}"
            rows.append((lesson.surface, note))
        sections.append(_table(heading, rows))
    if matched:
        first = matched[0]
        intro = first.diagram() + f"<p>{escape(first.rule)}</p>"
        if len(matched) > 1:
            intro += "<p>這個寫法有幾種意思。看句子是在說誰有能力做，還是誰受到了別人的動作影響。說到長輩時，「られる」也可能是在表示尊敬。</p>"
        intro += "<p>" + "<br>".join(escape(FORMS[v.form][2]) for v in matched) + "</p>"
    elif surface == lemma:
        intro = f"<p>句中的「{escape(lemma)}」就是查字典時的寫法。可以用來說平常做的事，也可以說接下來要做的事。</p>"
    else:
        intro = f"<p>字典裡寫作「{escape(lemma)}」。下面用這個原形比較不同的說法。</p>"
    # 以同一套詞尾規則組合，不用把整個字典抄進卡片。
    te = build_lesson(lemma, group, "te")
    nai = build_lesson(lemma, group, "nai")
    polite = build_lesson(lemma, group, "masu_neg")
    if te and nai and polite:
        more = [(polite.surface + "でした", "客氣地說當時沒做。"),
                (nai.surface + "でください", "請對方不要做。"),
                (te.surface + "ください", "請對方做。"),
                (te.surface + "もいい", "可以做。句尾上揚時可以用來問可不可以。"),
                (te.surface + "はいけない", "規定或提醒對方不可以做。"),
                (te.surface + "みる", "試著做一次，看看結果。"),
                (te.surface + "おく", "先做好準備，或讓結果保持著。")]
        if lemma in ("ある", "有る", "在る"):
            more = more[:1]
        cause = build_lesson(lemma, group, "causative")
        if cause:
            more.append((cause.surface[:-1] + "られる", "被別人要求去做，往往帶有不情願的感覺。"))
        sections.append(_table("再多接一個詞尾", more))
        layers = []
        for form, intent in (("potential", "能做到"), ("passive", "受到別人的動作影響"), ("causative", "叫人做或允許人做")):
            root = build_lesson(lemma, group, form)
            if root is None:
                continue
            stem = root.surface[:-1]
            variants = [(stem + "ない", "否定"), (stem + "た", "過去"), (stem + "なかった", "過去的否定")]
            for word, ending in variants:
                note = f"先看「{root.surface}」（{intent}），再看結尾表示{ending}。"
                layers.append((word, note))
                if word == surface:
                    intro += f"<p><b>{escape(lemma)} → {escape(root.surface)} → {escape(word)}</b><br>{escape(note)}</p>"
        sections.append(_table("能不能、被怎麼了、當時有沒有", layers))
    return intro + f"<h4>這一類動詞怎麼變？</h4><p>{escape(GROUP_GUIDES[group])}</p>" + "".join(sections)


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
        sections.append(f"<p><b>這句的意思</b>　{escape(meaning)}{badge_html}</p>")
    if ctx_usage:
        sections.append(f"<p><b>本句用法</b>　{escape(ctx_usage)}</p>")
    if ctx_contrast:
        sections.append(f"<p style='color:#7c6f9b;'>{escape(ctx_contrast)}</p>")
    entries = token.lookup.all_entries if token.lookup else []
    tags = " ".join([token.part_of_speech, *(entry.pos for entry in entries)])
    group = token_group(token)
    na_adjective = any(tag in tags for tag in ("adj-na", "形容動詞", "形状詞"))
    if token.is_phrase:
        sections.append("<p>這幾個字合起來表達一個意思，先把它們當作一整組來讀。</p>")
    if particle:
        sections.append(f"<p>{escape(particle.meaning)}</p><p>接法：{escape(particle.formula)}</p>")
    elif group:
        base = lemma + "する" if group == "vs" and not lemma.endswith("する") else lemma
        sections.append(_verb_guide(base, group, token.surface))
    elif not na_adjective and ("adj-i" in tags or "形容詞" in tags) and lemma.endswith("い"):
        good_adjectives = ("いい", "かっこいい", "格好いい", "気持ちいい", "ちょうどいい")
        stem = lemma[:-2] + "よ" if lemma in good_adjectives else lemma[:-1]
        sections.append("<p>這個詞用來形容人或事物。換個結尾，就能說現在怎樣、以前怎樣。</p>")
        if lemma in good_adjectives:
            sections.append("<p>這個「いい」換結尾時用「よ」，例如「いい → よかった」（好 → 之前很好）。</p>")
        sections.append(_table("同一個特點，換個說法", [
            (lemma, "直接描述，也能放在名詞前。"),
            (stem + "くない", "說某個特點不成立，如「高くない」是不高或不貴。"),
            (stem + "かった", "以前是這樣。"),
            (stem + "くなかった", "以前沒有這樣。"),
            (stem + "くて", "接著說另一個特點或原因。"),
            (stem + "ければ", "如果是這樣。"),
            (stem + "くなる", "變成這樣。"),
        ]))
    elif na_adjective or re.search(r"\bn\b|名詞|\bpron\b|\bpn\b", tags):
        rows = [
            (lemma + "だ", "直接說明。"),
            (lemma + "です", "說得客氣一點。"),
            (lemma + "じゃない", "否定這個說法。"),
            (lemma + "だった", "說的是以前。"),
            (lemma + "じゃなかった", "以前並非如此。"),
            (lemma + "なら", "如果是這樣，或接著這個話題說下去。"),
        ]
        if na_adjective:
            rows.append((lemma + "な＋名詞", "形容後面的東西，如「静かな部屋」是安靜的房間。"))
        else:
            rows.append((lemma + "の＋名詞", "接另一個名詞，如「猫の名前」是貓的名字。"))
        sections.append(_table("詞本身保留，換後面接的字", rows))
    elif "adv" in tags or "副詞" in tags:
        sections.append("<p>這是副詞。讀到這個詞，往後找它描述的動作或狀態，看它說的是程度、時間，還是做事的方式。</p>")
    if examples := _EXAMPLES.get(lemma):
        sections.append(_table("換個場合怎麼用", examples))
    if token.lookup:
        senses = token.lookup.senses_by_language(max_per_lang=8, convert_tw=True)
        for language, label in (("zh", "詞典裡還有哪些意思"), ("ja", "日文詞典怎麼解釋"), ("en", "英文詞典怎麼解釋")):
            others = [s.text for s in senses[language] if s.text and s.text != meaning]
            if others:
                sections.append(f"<h4>{label}</h4><ul>" + "".join(f"<li>{escape(t)}</li>" for t in others) + "</ul>")
                break
    if len(sections) == 1:
        sections.append("<p>本機詞典還沒有足夠資料說明這個詞的用法。</p>")
    return "".join(sections)
