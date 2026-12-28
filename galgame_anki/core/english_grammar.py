"""离线英文句法拆解与「英 ⇄ 日」语法桥接分析引擎（零外部依赖、<1ms/句）。

核心能力：
1. 识别英语主干 SVO（主语 → 谓语时态/语态/情态 → 宾语/表语）与后置修饰/从句分块（ClauseChunk），
   并生成清晰的「英语主干在前 ⇄ 日语结论在尾」语序对比链（SyntaxRelation）。
2. 30+ 高频英文语法结构（情态义务、被动语态、进行时、完成时、虚拟语气、让步/条件/因果/目的/定语从句等）
   一一映射至 `grammar_blueprint.json` 中的真实 N5→N1 日语语法节点（可一键跳转技能树对比学习！）。
3. 逐词输出 `token_grammar_roles` 与 `token_grammar_badges`，供覆盖层悬停浮窗即时显示「📐 本句语法胶囊」，
   让学习者全屏看英文视频时不用切窗口也能同时掌握单词义与本句语法。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from galgame_anki.core.grammar_engine import (
        ClauseChunk,
        GrammarHit,
        SentenceGrammarAnalysis,
        SyntaxRelation,
    )
    from galgame_anki.core.tokenizer import Token, TokenizedSentence

# 常见英语不规则过去分词集合（用于精准识别被动语态与完成时）
_PAST_PARTICIPLES: frozenset[str] = frozenset({
    "been", "gone", "done", "seen", "taken", "given", "gotten", "got", "made", "said",
    "told", "known", "thought", "brought", "bought", "caught", "taught", "fought", "sought",
    "felt", "kept", "left", "meant", "met", "paid", "sold", "held", "heard", "found",
    "built", "sent", "spent", "lent", "lost", "shot", "stood", "understood", "won",
    "begun", "broken", "chosen", "drunk", "driven", "eaten", "fallen", "flown", "forgotten",
    "forgiven", "frozen", "grown", "hidden", "led", "lit", "ridden", "rung", "risen",
    "run", "shaken", "sung", "sunk", "sat", "slept", "spoken", "stolen", "sworn", "swum",
    "torn", "thrown", "woken", "worn", "written", "hung", "stuck", "struck", "dealt",
    "drawn", "blown", "fed", "fled", "forbidden", "beaten", "bitten", "born", "put",
    "cut", "set", "shut", "hurt", "hit", "let", "read", "spread", "split", "cast",
})

_BE_FORMS: frozenset[str] = frozenset({
    "am", "is", "are", "was", "were", "be", "been", "being",
    "i'm", "you're", "he's", "she's", "it's", "we're", "they're", "that's", "there's",
    "isn't", "aren't", "wasn't", "weren't",
})

_HAVE_FORMS: frozenset[str] = frozenset({
    "have", "has", "had", "i've", "you've", "we've", "they've", "haven't", "hasn't", "hadn't",
})

_MODAL_AUX: frozenset[str] = frozenset({
    "will", "would", "can", "could", "should", "must", "may", "might", "shall",
    "won't", "wouldn't", "can't", "cannot", "couldn't", "shouldn't",
    "i'll", "you'll", "he'll", "she'll", "we'll", "they'll",
    "i'd", "you'd", "he'd", "she'd", "we'd", "they'd",
    "do", "does", "did", "don't", "doesn't", "didn't",
    "gonna", "wanna", "gotta", "let's",
})

_CLAUSE_CONJUNCTIONS: dict[str, tuple[str, str, str]] = {
    "although": ("concession", "让步从句", "引导让步状语从句（⇄ 🇯🇵 〜のに / 〜けれども）"),
    "though": ("concession", "让步从句", "引导让步状语从句（⇄ 🇯🇵 〜けれども）"),
    "despite": ("concession", "让步短语", "介词表让步「尽管…」（⇄ 🇯🇵 〜にもかかわらず）"),
    "unless": ("condition", "否定条件", "引导否定条件「除非…」（⇄ 🇯🇵 〜ない限り）"),
    "if": ("condition", "条件从句", "引导条件状语从句「如果…」（⇄ 🇯🇵 もし〜なら / 〜たら）"),
    "whether": ("condition", "选择从句", "引导「是否 / 无论…」（⇄ 🇯🇵 〜かどうか）"),
    "because": ("reason", "原因从句", "引导原因状语从句「因为…」（⇄ 🇯🇵 〜から / 〜ので）"),
    "since": ("reason", "原因/起点", "引导「既然… / 自从…以来」（⇄ 🇯🇵 〜ので / 〜以来）"),
    "while": ("modifier", "伴随/对比", "引导「当…时 / 然而」（⇄ 🇯🇵 〜ながら / 〜一方で）"),
    "when": ("time_place", "时间从句", "引导时间状语从句「当…时候」（⇄ 🇯🇵 〜とき）"),
    "before": ("time_place", "时间从句", "表「在…之前」（⇄ 🇯🇵 〜前に）"),
    "after": ("time_place", "时间从句", "表「在…之后」（⇄ 🇯🇵 〜あとで）"),
    "until": ("time_place", "时间终点", "表「直到…为止」（⇄ 🇯🇵 〜まで）"),
    "who": ("clause_mod", "定语从句", "关系代词指人，后置修饰前词（日语相反：前置修饰！）"),
    "which": ("clause_mod", "定语从句", "关系代词指物，后置修饰前词（日语相反：前置修饰！）"),
    "whose": ("clause_mod", "定语从句", "关系代词表所属「…的」（日语前置修饰）"),
    "where": ("clause_mod", "定语/地点", "关系副词修饰地点（⇄ 🇯🇵 〜場所）"),
}

_PREPOSITIONS: frozenset[str] = frozenset({
    "in", "on", "at", "into", "onto", "through", "across", "over", "under", "between",
    "among", "against", "behind", "beneath", "beyond", "without", "with", "for", "from",
    "about", "during", "within", "throughout", "around", "along", "toward", "towards", "by",
})

# 30 组高频英语语法结构 -> 真实 grammar_blueprint.json 日语语法节点映射
# (regex, pattern_id, level, category, name, formula, meaning, short_badge)
_EN_GRAMMAR_BRIDGES: tuple[tuple[str, str, str, str, str, str, str, str], ...] = (
    (
        r"\b(?:don't|doesn't|didn't|do not|does not|did not)\s+have\s+to\b",
        "n4_nakutemo_ii",
        "N4",
        "英日语法联动",
        "don't have to ⇄ 〜なくてもいい（不必）",
        "don't/doesn't/didn't have to + V原形 ⇄ 动词ない形去い + くてもいい",
        "表示「不需要/不必做某事」（注意：不是「禁止」，禁止是 must not / 〜てはいけない）。",
        "📐 不必做：don't have to ⇄ 🇯🇵 〜なくてもいい",
    ),
    (
        r"\b(?:have|has|had|'ve)\s+to\s+[a-z]+|\bgotta\s+[a-z]+\b",
        "n4_nakereba",
        "N4",
        "英日语法联动",
        "have to / gotta ⇄ 〜なければならない（必须）",
        "have/has/had to + V原形 ⇄ 动词ない形去い + なければならない / なきゃ",
        "表达客观形势或义务要求的「必须、不得不」；口语常缩约为 gotta，对应日语口语 〜なきゃ。",
        "📐 情态义务：have to ⇄ 🇯🇵 〜なければならない",
    ),
    (
        r"\b(?:had|'d)\s+better\s+(?:not\s+)?[a-z]+\b",
        "n5_houga_ii",
        "N5",
        "英日语法联动",
        "had better ⇄ 〜たほうがいい（最好…）",
        "had/'d better + V原形 ⇄ 动词た形 + ほうがいい",
        "提出强烈建议或隐含警告的「最好还是…（否则会糟）」。",
        "📐 强烈建议：had better ⇄ 🇯🇵 〜たほうがいい",
    ),
    (
        r"\b(?:be|am|is|are|was|were|'m|'re|'s)\s+(?:not\s+)?supposed\s+to\b",
        "n3_hazu",
        "N3",
        "英日语法联动",
        "be supposed to ⇄ 〜はずだ / 〜ことになっている",
        "be supposed to + V原形 ⇄ 〜はずだ（按理应该）/ 〜ことになっている（规定）",
        "表示按规定、约定或常理「应该/本该如此」，常暗含「但实际未必如此」的语气。",
        "📐 预期/规定：be supposed to ⇄ 🇯🇵 〜はずだ",
    ),
    (
        r"\b(?:should|shouldn't|ought\s+to)\s+[a-z]+\b",
        "n3_bekida",
        "N3",
        "英日语法联动",
        "should / ought to ⇄ 〜べきだ（应该）",
        "should / ought to + V原形 ⇄ 动词辞书形 + べきだ",
        "表达道义、常识或情理上的「应该/不该做某事」。",
        "📐 应该/建议：should ⇄ 🇯🇵 〜べきだ",
    ),
    (
        r"\bmust\s+be\b",
        "n2_nikimatteiru",
        "N2",
        "英日语法联动",
        "must be ⇄ 〜に違いない / 〜に決まっている（肯定推测）",
        "must be + 表语/V-ing ⇄ 〜に違いない / 〜に決まっている",
        "表示极高把握的肯定推测「一定/肯定就是…」。",
        "📐 肯定推测：must be ⇄ 🇯🇵 〜に違いない",
    ),
    (
        r"\b(?:might|may)\s+(?:not\s+)?[a-z]+\b",
        "n4_kamoshirenai",
        "N4",
        "英日语法联动",
        "might / may ⇄ 〜かもしれない（也许）",
        "might / may + V原形 ⇄ 普通形 + かもしれない / かも",
        "表示拿不准的推测「也许/可能会…」，might 比 may 语气更委婉留有余地。",
        "📐 委婉推测：might/may ⇄ 🇯🇵 〜かもしれない",
    ),
    (
        r"\b(?:want|wants|wanted)\s+to\s+[a-z]+|\bwanna\s+[a-z]+\b|\bwould\s+like\s+to\b",
        "n5_tai",
        "N5",
        "英日语法联动",
        "want to / wanna ⇄ 〜たい（想要做…）",
        "want to / wanna + V原形 ⇄ 动词ます形去ます + たい",
        "表达说话人或主语主观意愿「想做某事」；口语缩约为 wanna。",
        "📐 意愿表达：want to ⇄ 🇯🇵 〜たい",
    ),
    (
        r"\b(?:be|am|is|are|was|were|'m|'re|'s)\s+(?:not\s+)?(?:going\s+to|gonna)\s+[a-z]+\b",
        "n5_tsumori",
        "N5",
        "英日语法联动",
        "be going to / gonna ⇄ 〜つもりだ（打算/将要）",
        "be going to / gonna + V原形 ⇄ 动词辞书形 + つもりだ",
        "表达已有计划的「打算做某事」或明显迹象下的「即将发生」。",
        "📐 打算/将要：going to ⇄ 🇯🇵 〜つもりだ",
    ),
    (
        r"\b(?:be|am|is|are|was|were|'m|'re|'s)\s+(?:just\s+)?about\s+to\s+[a-z]+\b",
        "n4_tokoroda",
        "N4",
        "英日语法联动",
        "be about to ⇄ 〜ところだ（正要/即将）",
        "be about to + V原形 ⇄ 动词辞书形 + ところだ",
        "强调动作马上就要发生的一瞬间「正准备要…、眼看就要…」。",
        "📐 正要发生：be about to ⇄ 🇯🇵 〜ところだ",
    ),
    (
        r"\b(?:have|has|'ve)\s+just\s+[a-z]+(?:ed|en|t|n|d)\b",
        "n4_bakari_ta",
        "N4",
        "英日语法联动",
        "have just + 过去分词 ⇄ 〜たばかり（刚刚做完）",
        "have/has just + V-ed ⇄ 动词た形 + ばかりだ",
        "强调动作刚刚完成没多久，与日语「〜たばかり」心理距离完全对应。",
        "📐 刚刚完成：have just + V-ed ⇄ 🇯🇵 〜たばかり",
    ),
    (
        r"\b(?:can't|cannot|couldn't)\s+help\s+[a-z]+ing\b",
        "n2_zuni",
        "N2",
        "英日语法联动",
        "can't help V-ing ⇄ 〜ずにはいられない（忍不住）",
        "can't help + 动名词 V-ing ⇄ 动词ない形 + ずにはいられない",
        "表示情不自禁、控制不住地做出某个反应「忍不住…」。",
        "📐 情不自禁：can't help V-ing ⇄ 🇯🇵 〜ずにはいられない",
    ),
    (
        r"\bwithout\s+[a-z]+ing\b",
        "n2_zuni",
        "N2",
        "英日语法联动",
        "without V-ing ⇄ 〜ずに / 〜ないで（不做…就）",
        "without + 动名词 V-ing ⇄ 动词ない形 + ずに / ないで",
        "表示「没有做某事的情况下就进行了后续动作」。",
        "📐 不做…就：without V-ing ⇄ 🇯🇵 〜ずに",
    ),
    (
        r"\b(?:end|ends|ended|ending)\s+up\s+[a-z]+(?:ing)?\b",
        "n4_teshimau",
        "N4",
        "英日语法联动",
        "end up (V-ing) ⇄ 結局〜てしまう（最终落得…）",
        "end up + V-ing / 介词短语 ⇄ 結局〜てしまう / 〜ことになる",
        "表示历经曲折后「结果竟然落得…、最终还是…」。",
        "📐 最终结果：end up ⇄ 🇯🇵 結局〜てしまう",
    ),
    (
        r"\b(?:even\s+though|although|despite)\b",
        "n4_noni",
        "N4",
        "英日语法联动",
        "even though / although ⇄ 〜のに（让步逆接）",
        "although / even though + 从句 ⇄ 普通形 + のに / けれども",
        "引导让步转折「明明/虽然…却…」，注意英语不可同时写 although 和 but。",
        "📐 让步逆接：although/even though ⇄ 🇯🇵 〜のに",
    ),
    (
        r"\bno\s+matter\s+(?:what|how|who|where|when)\b|\beven\s+if\b",
        "n4_temo",
        "N4",
        "英日语法联动",
        "no matter what / even if ⇄ どんなに〜ても（无论…也）",
        "no matter + 疑问词 / even if ⇄ どんなに〜ても / たとえ〜ても",
        "强调无论条件如何变化，主句结论都绝不动摇。",
        "📐 无论让步：no matter / even if ⇄ 🇯🇵 〜ても",
    ),
    (
        r"\bas\s+long\s+as\b|\bif\s+only\b",
        "n3_saeba",
        "N3",
        "英日语法联动",
        "as long as ⇄ 〜さえ〜ば / 〜限り（只要…就）",
        "as long as + 从句 ⇄ 〜さえ〜ば / 〜限り",
        "表达唯一充分条件「只要满足这一前提，其余都没问题」。",
        "📐 充分条件：as long as ⇄ 🇯🇵 〜さえ〜ば",
    ),
    (
        r"\b(?:as\s+if|as\s+though)\b",
        "n2_kanoyouni",
        "N2",
        "英日语法联动",
        "as if / as though ⇄ まるで〜かのように（仿佛）",
        "as if / as though + 从句 ⇄ まるで〜かのように",
        "生动比喻「就好像真的一样」，从句常用过去式/虚拟语气强调并非事实。",
        "📐 宛如比喻：as if ⇄ 🇯🇵 まるで〜かのように",
    ),
    (
        r"\b(?:thanks\s+to|because\s+of)\b",
        "n3_okagede_seide",
        "N3",
        "英日语法联动",
        "thanks to / because of ⇄ 〜おかげで / 〜せいで",
        "thanks to / because of + 名词 ⇄ 名词の + おかげで（多亏）/ せいで（都怪）",
        "引出造成结果的原因；thanks to 多带正面感激（おかげで），也可反讽。",
        "📐 因果归因：thanks to / because of ⇄ 🇯🇵 おかげで/せいで",
    ),
    (
        r"\binstead\s+of\b",
        "n3_kawari",
        "N3",
        "英日语法联动",
        "instead of ⇄ 〜かわりに（代替/而不是）",
        "instead of + 名词 / V-ing ⇄ 〜かわりに",
        "表示舍弃前者而改用/改做后者「而不是…、代替…」。",
        "📐 替代对比：instead of ⇄ 🇯🇵 〜かわりに",
    ),
    (
        r"\bnot\s+only\b.+\bbut\s+(?:also\s+)?\b",
        "n3_dake",
        "N3",
        "英日语法联动",
        "not only ... but also ⇄ 〜だけでなく〜も（不仅…而且）",
        "not only A but (also) B ⇄ AだけでなくBも",
        "递进强调「不仅有 A，而且还有 B」。",
        "📐 递进并列：not only…but also ⇄ 🇯🇵 〜だけでなく",
    ),
    (
        r"\b(?:not\s+necessarily|doesn't\s+mean|don't\s+mean)\b",
        "n3_wake",
        "N3",
        "英日语法联动",
        "not necessarily / doesn't mean ⇄ 〜わけではない（并非如此）",
        "not necessarily / doesn't mean ⇄ 普通形 + わけではない",
        "部分否定或澄清推论「并不意味着…、未必就是…」。",
        "📐 澄清否定：not necessarily ⇄ 🇯🇵 〜わけではない",
    ),
    (
        r"\b(?:keep|keeps|kept)\s+[a-z]+ing\b",
        "n3_bakari",
        "N3",
        "英日语法联动",
        "keep V-ing ⇄ 〜続ける / 〜てばかりいる（一直/老是）",
        "keep + V-ing ⇄ 动词て形 + ばかりいる / 动词连用形 + 続ける",
        "表示动作持续不断或反复发生「一直不停地…」。",
        "📐 持续反复：keep V-ing ⇄ 🇯🇵 〜続ける/てばかり",
    ),
    (
        r"\bwhile\s+[a-z]+ing\b",
        "n4_nagara",
        "N4",
        "英日语法联动",
        "while V-ing ⇄ 〜ながら（一边…一边）",
        "while + V-ing ⇄ 动词ます形去ます + ながら",
        "同一主语同时进行两个动作「一边做 A，一边做 B」。",
        "📐 同时进行：while V-ing ⇄ 🇯🇵 〜ながら",
    ),
    (
        r"\b(?:in\s+order\s+to|so\s+as\s+to|so\s+that)\b",
        "n3_youni",
        "N3",
        "英日语法联动",
        "in order to / so that ⇄ 〜ために / 〜ように（为了）",
        "in order to + V / so that + 从句 ⇄ 〜ために / 〜ように",
        "明确点出目的「为了能够…、以便…」。",
        "📐 目的表达：in order to / so that ⇄ 🇯🇵 〜ように",
    ),
    (
        r"\bused\s+to\s+[a-z]+\b",
        "n5_koto_ga_aru",
        "N5",
        "英日语法联动",
        "used to + V ⇄ 以前は〜していた（过去常常）",
        "used to + V原形 ⇄ 以前は〜ていた / 〜したものだ",
        "强调「过去曾一直如此，但现在已经不再那样了」的今昔对比。",
        "📐 过去习惯：used to ⇄ 🇯🇵 以前は〜ていた",
    ),
    (
        r"\b(?:kind\s+of|sort\s+of|kinda|sorta)\b",
        "col_mitaina",
        "口语",
        "英日语法联动",
        "kind of / sort of ⇄ 〜みたいな / ちょっと（口语缓冲）",
        "kind of / sort of + 形容词/动词 ⇄ ちょっと / 〜みたいな",
        "英美日常高频柔化语气词「有点儿…、算是…吧」，避免话说太满。",
        "📐 口语缓冲：kind of / sort of ⇄ 🇯🇵 ちょっと/みたいな",
    ),
    (
        r"\b(?:turn|turns|turned)\s+out\b|\b(?:decide|decides|decided)\s+to\b",
        "n3_koto_ni_suru",
        "N3",
        "英日语法联动",
        "decide to / turn out ⇄ 〜ことにする / 〜ことになる",
        "decide to + V（主观决定）⇄ 〜ことにする；turn out（客观结果）⇄ 〜ことになる",
        "完美对应日语经典区分：主观拍板用 ことにする，客观演变成某种结果用 ことになる。",
        "📐 决定/结果：decide to / turn out ⇄ 🇯🇵 ことにする/なる",
    ),
    (
        r"\bwould\s+have\s+[a-z]+(?:ed|en|t|n|d)\b",
        "n4_tara",
        "N4",
        "英日语法联动",
        "would have + 过去分词 ⇄ 〜ただろうに（虚拟语气）",
        "would have + 过去分词 ⇄ 〜ていたら〜ただろうに",
        "与过去事实相反的虚拟语气「当初本来会…（但实际上没发生）」。",
        "📐 过去虚拟：would have + V-ed ⇄ 🇯🇵 〜ただろうに",
    ),
    (
        r"\bbecause\s+[a-z]+\b",
        "n5_kara_reason",
        "N5",
        "英日语法联动",
        "because + 从句 ⇄ 〜から / 〜ので（原因理由）",
        "主句 + because + 原因从句 ⇄ 原因 + から/ので + 结论（语序相反！）",
        "英语常先抛结论再补 because 原因；日语则先铺陈原因「〜から」再在句尾给结论。",
        "📐 原因从句：because ⇄ 🇯🇵 〜から（英日因果语序相反）",
    ),
)

_COMPILED_EN_BRIDGES = tuple(
    (re.compile(rx, re.IGNORECASE), pid, lvl, cat, name, formula, meaning, badge)
    for (rx, pid, lvl, cat, name, formula, meaning, badge) in _EN_GRAMMAR_BRIDGES
)


def _looks_like_past_participle(tok: Token) -> bool:
    low = tok.surface.replace("’", "'").lower()
    if low in _PAST_PARTICIPLES:
        return True
    if tok.lookup and any("过去分词" in r for r in tok.lookup.reasons):
        return True
    if low.endswith("ed") and len(low) >= 4 and low not in ("bed", "red", "fed", "led", "wed"):
        return True
    return False


def _looks_like_ing(tok: Token) -> bool:
    low = tok.surface.replace("’", "'").lower()
    return low.endswith("ing") and len(low) >= 5 and low not in ("thing", "something", "nothing", "everything", "anything", "morning", "evening", "king", "ring", "wing", "string", "spring", "bring")


def _looks_like_verb_token(tok: Token) -> bool:
    low = tok.surface.replace("’", "'").lower()
    if low in _BE_FORMS or low in _HAVE_FORMS or low in _MODAL_AUX or low == "used":
        return True
    if low.endswith("ed") and len(low) >= 4 and low not in ("bed", "red", "fed", "led", "wed", "naked", "wicked", "sacred"):
        return True
    pos = (tok.part_of_speech or "").lower()
    if pos.startswith("v") or "/v" in pos:
        return True
    if tok.lookup and tok.lookup.english_bridge:
        bp = (tok.lookup.english_bridge.pos or "").lower()
        if bp.startswith("v") or "/v" in bp or bp == "phr.v.":
            return True
    if tok.lookup and any(k in "".join(tok.lookup.reasons) for k in ("过去式", "过去分词", "现在分词", "第三人称")):
        return True
    return False


def _short_en_gloss(tokens: list[Token]) -> str:
    """为英文结构块提取极简中文核心提示（最多 2 个关键词义）。"""
    parts: list[str] = []
    for t in tokens:
        if t.is_punctuation or t.is_function_word:
            continue
        br = getattr(t.lookup, "english_bridge", None) if t.lookup else None
        if br and br.zh_gloss:
            first = br.zh_gloss.splitlines()[0]
            first = re.sub(r"^[a-z]{1,4}\.\s*", "", first, flags=re.IGNORECASE)
            core = re.split(r"[；;，,。]", first)[0].strip()[:8]
            if core and core not in parts:
                parts.append(core)
        if len(parts) >= 2:
            break
    return " · ".join(parts)


def analyze_english_sentence(tokenized: TokenizedSentence) -> SentenceGrammarAnalysis:
    """对英文句进行完整语法分析：SVO 主干、时态/语态、从句、30+ 英日语法桥接与逐词语法角色。"""
    from galgame_anki.core.grammar_engine import (
        ClauseChunk,
        GrammarHit,
        SentenceGrammarAnalysis,
        SyntaxRelation,
    )

    sentence = tokenized.raw
    tokens = tokenized.tokens
    word_indices = [i for i, t in enumerate(tokens) if not t.is_punctuation]

    hits: list[GrammarHit] = []
    seen_pids: set[str] = set()
    token_roles: dict[int, str] = {}
    token_badges: dict[int, str] = {}

    def _tag_span(char_start: int, char_end: int, badge: str, role: str = "") -> None:
        for i, t in enumerate(tokens):
            if t.is_punctuation:
                continue
            if t.end > char_start and t.start < char_end:
                if badge and i not in token_badges:
                    token_badges[i] = badge
                if role and i not in token_roles:
                    token_roles[i] = role

    # 1) 匹配 30 组高频 EN ⇄ JA 句型并绑定对应词元语法胶囊
    for rx, pid, lvl, cat, name, formula, meaning, badge in _COMPILED_EN_BRIDGES:
        m = rx.search(sentence)
        if not m:
            continue
        _tag_span(m.start(), m.end(), badge)
        if pid not in seen_pids:
            seen_pids.add(pid)
            hits.append(
                GrammarHit(
                    pattern_id=pid,
                    level=lvl,
                    category=cat,
                    name=name,
                    formula=formula,
                    meaning=meaning,
                    example="",
                    matched_text=m.group(0),
                )
            )

    # 2) 检测核心时态与语态（被动语态 be + V-ed / 进行时 be + V-ing / 完成时 have + V-ed）
    detected_tense_label = ""
    for pos_in_w, ti in enumerate(word_indices):
        tok = tokens[ti]
        low = tok.surface.replace("’", "'").lower()
        nxt_idxs = word_indices[pos_in_w + 1 : pos_in_w + 4]
        if not nxt_idxs:
            continue

        # 2a) 被动语态：be + (副词?) + 过去分词
        if low in _BE_FORMS:
            for offset, ni in enumerate(nxt_idxs[:2]):
                nt = tokens[ni]
                nlow = nt.surface.replace("’", "'").lower()
                if offset == 0 and nlow in ("not", "never", "always", "already", "still", "being", "totally", "completely", "really", "so"):
                    continue
                if _looks_like_past_participle(nt) and nlow not in ("supposed", "used"):
                    span_txt = sentence[tok.start : nt.end]
                    badge = f"📐 被动语态：{span_txt} ⇄ 🇯🇵 〜られる / 〜られた"
                    _tag_span(tok.start, nt.end, badge, "被动语态谓语")
                    detected_tense_label = detected_tense_label or "被动语态"
                    if "n4_passive" not in seen_pids:
                        seen_pids.add("n4_passive")
                        hits.append(
                            GrammarHit(
                                pattern_id="n4_passive",
                                level="N4",
                                category="英日语法联动",
                                name="被动语态 (be + 过去分词) ⇄ 受身形 〜られる",
                                formula="be + 过去分词 (+ by 施动者) ⇄ 动词受身形 〜られる/れる",
                                meaning="强调动作的承受者而非发出者；日语用动词受身形「〜られる」表达同样视角。",
                                example="",
                                matched_text=span_txt,
                            )
                        )
                    break
                if _looks_like_ing(nt):
                    span_txt = sentence[tok.start : nt.end]
                    badge = f"📐 进行时：{span_txt} ⇄ 🇯🇵 〜ている"
                    _tag_span(tok.start, nt.end, badge, "进行时谓语")
                    detected_tense_label = detected_tense_label or "进行时"
                    if "n5_teiru" not in seen_pids:
                        seen_pids.add("n5_teiru")
                        hits.append(
                            GrammarHit(
                                pattern_id="n5_teiru",
                                level="N5",
                                category="英日语法联动",
                                name="进行时 (be + V-ing) ⇄ 〜ている",
                                formula="be + 现在分词 V-ing ⇄ 动词て形 + いる / てる",
                                meaning="表示此刻正在持续进行的动作，直接对应日语「〜ている」。",
                                example="",
                                matched_text=span_txt,
                            )
                        )
                    break

        # 2b) 完成时：have/has/had + (副词?) + 过去分词
        elif low in _HAVE_FORMS:
            for offset, ni in enumerate(nxt_idxs[:2]):
                nt = tokens[ni]
                nlow = nt.surface.replace("’", "'").lower()
                if offset == 0 and nlow in ("not", "never", "ever", "already", "just", "always", "never", "still"):
                    continue
                if nlow == "to":
                    break
                if _looks_like_past_participle(nt):
                    span_txt = sentence[tok.start : nt.end]
                    tense_cn = "过去完成时" if low in ("had", "hadn't") else "现在完成时"
                    badge = f"📐 {tense_cn}：{span_txt} ⇄ 🇯🇵 〜たことがある / 〜てしまった"
                    _tag_span(tok.start, nt.end, badge, f"{tense_cn}谓语")
                    detected_tense_label = detected_tense_label or tense_cn
                    if "n5_koto_ga_aru" not in seen_pids:
                        seen_pids.add("n5_koto_ga_aru")
                        hits.append(
                            GrammarHit(
                                pattern_id="n5_koto_ga_aru",
                                level="N5",
                                category="英日语法联动",
                                name=f"{tense_cn} (have + 过去分词) ⇄ 〜たことがある / 〜ている",
                                formula="have/has/had + 过去分词 ⇄ 经验「〜たことがある」或已完成持续「〜ている」",
                                meaning="连接过去动作与当前状态（已经做完、有过经历、或持续至今）。",
                                example="",
                                matched_text=span_txt,
                            )
                        )
                    break

    # 3) 标记从句引导词、不定式 to + V 与介词短语的逐词语法角色
    for pos_in_w, ti in enumerate(word_indices):
        tok = tokens[ti]
        low = tok.surface.replace("’", "'").lower()
        if low in _CLAUSE_CONJUNCTIONS:
            _rk, rlabel, desc = _CLAUSE_CONJUNCTIONS[low]
            token_roles.setdefault(ti, f"{rlabel}引导词")
            token_badges.setdefault(ti, f"📐 {rlabel}：{tok.surface} · {desc}")
        elif low == "to" and pos_in_w + 1 < len(word_indices):
            nt = tokens[word_indices[pos_in_w + 1]]
            if _looks_like_verb_token(nt):
                span = f"to {nt.surface}"
                token_roles.setdefault(ti, "不定式标记")
                token_roles.setdefault(word_indices[pos_in_w + 1], f"不定式动词（{span}）")
                token_badges.setdefault(word_indices[pos_in_w + 1], f"📐 动词不定式：{span}（去/为了…）⇄ 🇯🇵 〜ために / 〜こと")

    # 4) SVO 主干与分块切分（ClauseChunk + SyntaxRelation）
    chunks: list[ClauseChunk] = []
    logic_relations: list[SyntaxRelation] = []
    sk_topic = ""
    sk_pred = ""

    if word_indices:
        # 若句首为逗号分隔的从句（如 Even though ..., we have to ... / If ..., I would ...），先独立拆出前导从句，再用逗号后主句提取 SVO！
        main_word_indices = list(word_indices)
        lead_clause_chunk: ClauseChunk | None = None
        first_low = tokens[word_indices[0]].surface.replace("’", "'").lower()
        second_low = tokens[word_indices[1]].surface.replace("’", "'").lower() if len(word_indices) > 1 else ""
        lead_conj_key = (
            second_low
            if (first_low == "even" and second_low in ("though", "if"))
            else (first_low if first_low in _CLAUSE_CONJUNCTIONS else "")
        )
        if lead_conj_key:
            comma_tok_idx = next(
                (i for i, t in enumerate(tokens) if t.is_punctuation and "," in t.surface and i > word_indices[0]),
                -1,
            )
            if comma_tok_idx > 0:
                lead_w = [i for i in word_indices if i < comma_tok_idx]
                rest_w = [i for i in word_indices if i > comma_tok_idx]
                if len(lead_w) >= 2 and len(rest_w) >= 2:
                    rk, rl, _d = _CLAUSE_CONJUNCTIONS[lead_conj_key]
                    lead_txt = sentence[tokens[lead_w[0]].start : tokens[lead_w[-1]].end].strip(" ,")
                    lead_clause_chunk = ClauseChunk(
                        text=lead_txt,
                        role_key=rk,
                        role_label=rl,
                        gloss=_short_en_gloss([tokens[i] for i in lead_w]),
                    )
                    chunks.append(lead_clause_chunk)
                    for i in lead_w:
                        token_roles.setdefault(i, f"{rl}成分")
                    main_word_indices = rest_w

        # 寻找主句核心谓语起始位置（跳过句首引导词）
        pred_w_start = -1
        for pos_in_w, ti in enumerate(main_word_indices):
            low = tokens[ti].surface.replace("’", "'").lower()
            if pos_in_w == 0 and low in _CLAUSE_CONJUNCTIONS:
                continue
            if _looks_like_verb_token(tokens[ti]):
                pred_w_start = pos_in_w
                break

        if pred_w_start >= 0:
            # 扩展连续谓语动词群（如 don't + have + to + protect / have + been + waiting / will + never + give + up）
            pred_w_end = pred_w_start
            while pred_w_end + 1 < len(main_word_indices) and (pred_w_end - pred_w_start) < 4:
                nxt_tok = tokens[main_word_indices[pred_w_end + 1]]
                nlow = nxt_tok.surface.replace("’", "'").lower()
                if nlow in ("not", "never", "just", "always", "already", "still", "really", "totally", "to", "gonna", "wanna", "gotta", "supposed", "used", "about"):
                    pred_w_end += 1
                    continue
                if _looks_like_verb_token(nxt_tok) or _looks_like_past_participle(nxt_tok) or _looks_like_ing(nxt_tok):
                    pred_w_end += 1
                    continue
                break

            subj_w = main_word_indices[:pred_w_start]
            pred_w = main_word_indices[pred_w_start : pred_w_end + 1]
            tail_w = main_word_indices[pred_w_end + 1 :]

            if subj_w:
                s_txt = sentence[tokens[subj_w[0]].start : tokens[subj_w[-1]].end].strip()
                sk_topic = s_txt
                chunks.append(ClauseChunk(text=s_txt, role_key="subject", role_label="主语 (S)", gloss=_short_en_gloss([tokens[i] for i in subj_w])))
                for i in subj_w:
                    token_roles.setdefault(i, "主语成分 (Subject)")
            else:
                sk_topic = "（祈使 / 省略主语）"

            p_txt = sentence[tokens[pred_w[0]].start : tokens[pred_w[-1]].end].strip()
            # 仅当主句谓语本身包含对应时态/语态时才标注在主句谓语标签上（避免前导从句的被动语态贴到主句）
            main_has_tense = any(
                "被动" in token_roles.get(i, "") or "进行时" in token_roles.get(i, "") or "完成时" in token_roles.get(i, "")
                for i in pred_w
            )
            eff_tense = detected_tense_label if (main_has_tense or lead_clause_chunk is None) else ""
            pred_label = f"谓语 · {eff_tense}" if eff_tense else "谓语 (V)"
            sk_pred = f"{p_txt}（{eff_tense}）" if eff_tense else p_txt
            chunks.append(ClauseChunk(text=p_txt, role_key="predicate", role_label=pred_label, gloss=_short_en_gloss([tokens[i] for i in pred_w])))
            for i in pred_w:
                token_roles.setdefault(i, f"核心谓语 ({pred_label})")

            # 将宾语与后置修饰/从句拆分成清晰长方形分块
            if tail_w:
                seg_start = 0
                cur_role = ("object", "宾语 / 表语 (O/C)")
                for k, ti in enumerate(tail_w):
                    low = tokens[ti].surface.replace("’", "'").lower()
                    split_role: tuple[str, str] | None = None
                    if low in _CLAUSE_CONJUNCTIONS:
                        rk, rl, _d = _CLAUSE_CONJUNCTIONS[low]
                        split_role = (rk, rl)
                    elif low in _PREPOSITIONS:
                        split_role = ("modifier", "介词短语 (修饰)")
                    if split_role is not None:
                        if k > seg_start:
                            seg_idxs = tail_w[seg_start:k]
                            seg_txt = sentence[tokens[seg_idxs[0]].start : tokens[seg_idxs[-1]].end].strip(" ,;—–")
                            if seg_txt:
                                chunks.append(ClauseChunk(text=seg_txt, role_key=cur_role[0], role_label=cur_role[1], gloss=_short_en_gloss([tokens[i] for i in seg_idxs])))
                                for idx_i in seg_idxs:
                                    token_roles.setdefault(idx_i, cur_role[1])
                        seg_start = k
                        cur_role = split_role

                if seg_start < len(tail_w):
                    seg_idxs = tail_w[seg_start:]
                    seg_txt = sentence[tokens[seg_idxs[0]].start : tokens[seg_idxs[-1]].end].strip(" ,;.!?—–")
                    if seg_txt:
                        chunks.append(ClauseChunk(text=seg_txt, role_key=cur_role[0], role_label=cur_role[1], gloss=_short_en_gloss([tokens[i] for i in seg_idxs])))
                        for idx_i in seg_idxs:
                            token_roles.setdefault(idx_i, cur_role[1])

            # 生成清晰的修饰与英日逆序逻辑链
            if sk_topic and sk_topic != "（祈使 / 省略主语）" and p_txt:
                logic_relations.append(
                    SyntaxRelation(
                        source=sk_topic,
                        relation="主干动作 (S → V)",
                        target=p_txt,
                        explanation="英语先说「谁做了什么（主+谓）」，再在后面补宾语和修饰；日语则把结论动词放在最后。",
                    )
                )
            for ch in chunks:
                if ch is lead_clause_chunk:
                    logic_relations.append(
                        SyntaxRelation(
                            source=ch.text,
                            relation=f"前导{ch.role_label}",
                            target=p_txt,
                            explanation="前导从句交代条件/让步前提，随后进入逗号后的主句核心主干。",
                        )
                    )
                elif ch.role_key in ("clause_mod", "modifier", "concession", "condition", "reason", "time_place"):
                    logic_relations.append(
                        SyntaxRelation(
                            source=ch.text,
                            relation=f"{ch.role_label}（英后置 ⇄ 日前置）",
                            target=p_txt,
                            explanation="阅读技巧：英文把修饰/从句挂在后面，翻成日语或中文时常提到前面理解。",
                        )
                    )

    # 5) 词形变化拆解 + 逐词简释
    word_glosses: list[tuple[str, str, str]] = []
    conj_notes: list[str] = []
    seen_conj: set[str] = set()
    for tok in tokens:
        if tok.is_punctuation:
            continue
        br = getattr(tok.lookup, "english_bridge", None) if tok.lookup else None
        if br is not None and not tok.is_function_word:
            first_zh = (br.zh_gloss.splitlines()[0] if br.zh_gloss else "")[:20]
            ja_tip = br.ja_links[0].term if br.ja_links else ""
            word_glosses.append((tok.surface, ja_tip, first_zh))
        if tok.lookup and tok.lookup.reasons and tok.surface.lower() != tok.lookup.lemma.lower():
            key = f"{tok.surface.lower()}->{tok.lookup.lemma.lower()}"
            if key not in seen_conj:
                seen_conj.add(key)
                conj_notes.append(
                    f"「{tok.surface}」← 原形「{tok.lookup.lemma}」（{' → '.join(tok.lookup.reasons)}）"
                )

    order_hint = (
        f"英语主干在前：先抓「{sk_topic} → {sk_pred}」，再向后顺读宾语与从句（日语相反：结论在句尾）。"
        if sk_pred
        else "英文视频伴读 · 点击单词查精准音标与 🇯🇵 日语联动，点击「生成日语对照」可进行英日整句对比。"
    )

    return SentenceGrammarAnalysis(
        sentence=sentence,
        grammar_hits=hits[:6],
        conjugation_notes=conj_notes[:6],
        word_glosses=word_glosses,
        chunks=chunks,
        skeleton_topic=sk_topic,
        skeleton_predicate=sk_pred,
        logic_relations=logic_relations[:4],
        reading_order_hint=order_hint,
        token_grammar_roles=token_roles,
        token_grammar_badges=token_badges,
    )
