"""每一步以上一步的输出为起点：包含 4 步主动逻辑推导、3 秒轻互动测验、单变因实验室与口语回应训练。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from galgame_anki.core.context_disambiguator import is_instantaneous_verb
from galgame_anki.core.verb_lesson import FORMS, SPOKEN_ENDINGS, build_lesson, lesson_for_token, verb_group
from galgame_anki.core.word_associations import TRANSITIVITY_PAIRS

if TYPE_CHECKING:
    from galgame_anki.core.grammar_engine import SentenceGrammarAnalysis
    from galgame_anki.core.study_map import Focus
    from galgame_anki.core.tokenizer import Token


@dataclass(frozen=True)
class Walk:
    start: str
    # (这一步要做什么、为什么、得到的形式或判断)
    steps: tuple[tuple[str, str, str], ...]

    def before(self, index: int) -> str:
        return self.start if index == 0 else self.steps[index - 1][2]


@dataclass(frozen=True)
class QuizOption:
    """3 秒轻互动选择项（先预测，再核对，强化主动语法推导）。"""

    label: str
    is_correct: bool
    feedback: str


@dataclass(frozen=True)
class LogicStep:
    """4 步主动逻辑推导中的单一步骤。"""

    step_no: int
    title: str
    input_text: str
    question: str
    options: tuple[QuizOption, ...]
    conclusion: str
    explanation: str


@dataclass(frozen=True)
class MutationVariant:
    """单变因实验室：只改动 1 个语法／词尾／自他变因，直观比较句意位移。"""

    key: str
    label: str
    before_form: str
    after_form: str
    before_sentence: str
    after_sentence: str
    diff_note: str


@dataclass(frozen=True)
class SpokenDrill:
    """听懂到会说的口语过渡提示（跟读重点＋角色情境回应句）。"""

    shadow_tip: str
    context_prompt: str
    sample_replies: tuple[tuple[str, str], ...]  # (日语自然回应, 中文语意与语气)


@dataclass(frozen=True)
class LogicPipeline:
    """单句完整的 4 步逻辑拆解＋单变因实验＋口语回应练习资料。"""

    sentence: str
    focus_surface: str
    focus_lemma: str
    steps: tuple[LogicStep, ...]
    mutations: tuple[MutationVariant, ...]
    spoken_drill: SpokenDrill


_PAIR_MAP: dict[str, tuple[str, str]] = {}
for _vi, _vt in (("開く", "開ける"), ("閉まる", "閉める"), ("壊れる", "壊す"), ("落ちる", "落とす"), *TRANSITIVITY_PAIRS):
    _PAIR_MAP.setdefault(_vi, (_vt, "が"))
    _PAIR_MAP.setdefault(_vt, (_vi, "を"))


def conjugation_walk(lesson):
    lemma, surface = lesson.lemma, lesson.surface
    if lesson.form == "tara":
        ta = build_lesson(lemma, lesson.group, "ta")
        return Walk(lemma, (
            ("先造出能接「ら」的形态", f"「たら」需要た形。在这个词中，把「{ta.old}」换成「{ta.new}」。", ta.surface),
            ("把事件设成条件", "在刚得到的た形后加「ら」。整组表示『如果……／等到……』，解读要看后半句。", surface),
        ))
    if lesson.expanded:
        base = build_lesson(lemma, lesson.group, "nai" if lesson.form in ("nakya", "nakucha") else "te")
        steps = [("准备接续形", base.rule, base.surface)]
        expanded = lesson.expanded
        # 把「持续 → 过去 → 说明」拆开，使每一步只引入一个意思。
        if lesson.form in ("teta", "tetanda", "tenda", "terunda", "tenai", "tenakatta"):
            steps.append(("建立持续状态", "接「いる」，表示正在进行或状态持续。", base.surface + "いる"))
        if lesson.form in ("tetanda", "tenakatta"):
            mid_form = "いた" if lesson.form == "tetanda" else "いなかった"
            mid_desc = "いる 换成 いた，所说的是先前的状态。" if lesson.form == "tetanda" else "いない 换成 いなかった，表示当时没有持续。"
            steps.append(("把时间移到之前", mid_desc, base.surface + mid_form))
        purpose = FORMS[lesson.form][2]
        steps.append(("给动作加上这层意思", purpose, expanded))
        steps.append(("换成对白里的说法", lesson.rule, surface))
        return Walk(lemma, tuple(steps))
    return Walk(lemma, (("依接法换词尾", lesson.rule, surface),
                        ("读出这个形式的作用", FORMS[lesson.form][2], FORMS[lesson.form][0])))


EXAMPLES = {
    "kana_rows": Walk("書く（かく）", (
        ("定位词尾在五十音的『行与段』", "「く」位于か行（k）的 u 段（第三段）。", "か・き・【く】・け・こ"),
        ("上下移动段位就能活用", "往上移到 a 段（か）接ない＝書かない；移到 i 段（き）接ます＝書きます。", "書かない（a段） ／ 書きます（i段）"))),
    "kana_voicing": Walk("きて vs きって", (
        ("逐拍数清楚假名节拍", "「き・て」只有 2 拍；促音「っ」必须完整停顿 1 拍。", "き・て（2拍） ↔ き・っ・て（3拍）"),
        ("对照长音与浊音差异", "长音拉长 1 拍（おばさん→おばあさん）、加两点变浊音（か→が），都会直接改变意思。", "拍数准确＝听懂关键"))),
    "pitch_accent": Walk("あめ（雨 vs 糖果）", (
        ("先分辨第 1 拍与第 2 拍的高低", "日语靠高低落差区分词义，[1] 代表第 1 拍高、之后下降；[0] 代表低起高平。", "あ↘め [1]（雨） ↔ あ↗め [0]（糖果）"),
        ("跟读时一起记住高低线", "不用背抽象规则，听台词时把高低起伏连同节奏一起模仿。", "开口跟着高低线念两遍"))),
    "adj_modifier": Walk("静かな部屋", (
        ("先辨认形容词类型", "「広い」是い形容词直接接名词；「静か／きれい」是な形容词，接名词必补「な」。", "静か ＋ な ＋ 部屋"),
        ("放回『修饰部 ▶ 名词』骨架", "日语修饰词永远放在被修饰名词之前。", "［静かな］▶ 部屋（安静的房间）"))),
    "skeleton_mod": Walk("昨日駅で偶然会った友達に声をかけた。", (
        ("先跳到句尾锁定「主要部」", "别从头硬翻！核心动作结论一定在最后面。", "声をかけた（搭话了）"),
        ("再往前剥出「修饰部」", "「昨日駅で偶然会った」整个修饰「友達」，再用「に」接到动作。", "［昨日駅で偶然会った友達に］▶ 声をかけた"))),
    "particle_wa_ga": Walk("私が行きます。", (
        ("区分主题与焦点", "「は」拉出大方向主题；「が」把聚光灯锁定在前面名词。", "私が（强调『是我』）"),
        ("与「私は」比较语气位移", "换成「私は行きます」时，焦点就转移到后面的『要去』。", "私が行きます ↔ 私は行きます"))),
    "particle_space": Walk("部屋で勉強する。", (
        ("先看句尾动词是静态还是动态", "「いる／ある」表静态存在；「勉強する」是在空间内执行动作。", "勉強する（动态动作）"),
        ("配对空间助词", "静态存在落点用「に」（部屋にいる）；动态动作场所用「で」（部屋で勉強する）。", "部屋にいる ↔ 部屋で勉強する"))),
    "perspective_dir": Walk("寒くなってきた。", (
        ("先确立说话者原点（现在／我）", "变化是一路逼近到『现在』，还是从现在往未来远去？", "寒くなる → 寒くなって"),
        ("加上视点方向补助动词", "演变至今朝向原点用「てきた」；今后持续远去用「ていく」。", "寒くなってきた（变冷了）"))),
    "giving_receiving": Walk("友達が本を貸してくれた。", (
        ("判断恩惠流向（内外视点）", "朋友（外）把书借给我（内），动作朝向说话者自己。", "貸して ＋ くれる"),
        ("换主语对照「もらう」", "改以『我』为主语时，助词换「友達に」，动词换「もらった」。", "友達に本を貸してもらった"))),
    "roles": Walk("猫が魚を食べる。", (
        ("找句尾", "先问『发生什么动作』，找到「食べる」。", "食べる（吃）"),
        ("找谁吃什么", "回到同一句，が标出猫，を标出鱼。", "猫が ＋ 魚を ＋ 食べる → 猫吃鱼"))),
    "form": Walk("帰る", (("换成已发生的形态", "帰る 是五段动词，这里的「る」换成「った」。", "帰った"),
                       ("放入时间", "和昨日一起读，动作就落在昨天。", "昨日、帰った。"))),
    "negative": Walk("言う", (("先否定", "五段「う」接ない时换成「わ」。", "言わない"),
                           ("再放到过去", "将否定词尾「ない」换成「なかった」。", "言わなかった（当时没说）"))),
    "ability": Walk("言う", (("先表示能不能", "把「う」换成「える」，得到能说。", "言える"),
                          ("否定这份能力", "去掉可能动词末尾的る，接ない。", "言えない"),
                          ("回顾当时", "ない換成なかった，否定的是当时说出口的能力或条件。", "言えなかった"))),
    "connect": Walk("待つ", (("先接成て形", "五段动词「つ」在这里换成「って」。", "待って"),
                         ("决定如何接下去", "接ください，把等待这个动作交给对方做。", "待ってください"))),
    "state": Walk("開く（あく）", (("准备接补助动词", "在這裡把く換成いて。", "開いて"),
                              ("描述状态", "接いる。配上窓が，表示打开后的状态仍在。", "窓が開いている"))),
    "completion": Walk("読む", (("连接下一部分", "む在て形中變成んで。", "読んで"),
                            ("看完成结果", "在で後接しまった，把读完这件事当作已发生的结果。", "読んでしまった"),
                            ("听懂缩约", "でしまった在口语中缩成じゃった。", "読んじゃった"))),
    "prepare": Walk("読む", (("接成て形", "む的て形詞尾是んで。", "読んで"),
                         ("说明提前准备", "接おく，表示先读好以备后用。", "読んでおく"),
                         ("换成口语", "把でおく縮成どく。", "読んどく"))),
    "condition": Walk("開く", (("先造た形", "這裡把く換成いた，得到能接ら的形態。", "開いた"),
                            ("提出条件", "在た形後加ら。", "開いたら"),
                            ("接后续动作", "前半句交代什么时候才能做后面的事。", "ドアが開いたら、入って。"))),
    "stance": Walk("待っていた", (("说明事情的背景", "接のだ，让先前一直在等成为说明。", "待っていたのだ"),
                             ("换成对白", "ていた縮成てた，のだ縮成んだ，再用よ告訴對方。", "待ってたんだよ"))),
    "word": Walk("書く（写）", (("找写的内容", "选「手紙」，用を把它接到書く。", "手紙を書く"),
                            ("测试搭配", "保留を和書く，替换被写的内容。", "日記を書く"))),
    "pair": Walk("窓が開く", (("找变化的主体", "这里只描述窗户本身的变化，窓用が標出。", "窓が ＋ 開く"),
                            ("改从动作者看", "同一扇窗成了受作用的对象，が換成を，動詞換成開ける。", "窓を開ける"))),
    "compound": Walk("入学式", (("找右侧核心", "末尾的式决定这是一种典礼。", "式（典礼）"),
                            ("再加限制", "用卒业限定典礼的场合，重新组成一个词。", "卒业式（毕业典礼）"))),
    "register": Walk("遅れてごめん。", (("看双方关系", "ごめん适合亲近的对象。假设这次是向不熟的人致歉。", "需要较客气的道歉"),
                                ("换词，保留原因", "保留遅れて，将道歉表达换成すみません。", "遅れてすみません。"))),
    "feelings": Walk("想说出平常藏着的想法", (("先选名词", "本音突出未说出口的真实想法。", "本音"),
                                  ("再接动作", "真心话是说出的内容，用を接到言う。", "本音を言う"))),
    "trend": Walk("不安が募る", (("找变化方向", "募る在這裡表示不安逐漸加深，使用原形。", "募る"),
                             ("加上持续的方向", "原形接一方だ，指出变化一直沿这个方向发展。", "不安は募る一方だ。"))),
    "idiom": Walk("息を殺す", (("先整组取义", "息を殺す合起來是屏住呼吸。", "息を殺す（屏住呼吸）"),
                           ("把语块接到下一个动作", "只变结尾的「殺す」，换成「殺して」，便可接「待つ」。", "息を殺して待つ"))),
}

# 每条边的文字解释为什么下一个概念要用到上一个，反查同一份资料即可得到后续用途。
REQUIRES = {
    "kana_rows": (),
    "kana_voicing": (("kana_rows", "先看懂五十音 5 段 × 10 行坐标，再加入浊音、促音与长音拍数。"),),
    "pitch_accent": (("kana_voicing", "先能精准分辨长短拍与浊音，再叠加高低音调核。"),),
    "skeleton_mod": (("word", "先认出名词与动词，才能分辨前方修饰部与句尾主要部。"),),
    "roles": (("skeleton_mod", "先锁定句尾主要部，再看前面名词通过助词扮演什么角色。"),),
    "particle_wa_ga": (("roles", "先看懂主语与核心动词，再区分主题「は」与焦点「が」。"),),
    "particle_space": (("particle_wa_ga", "掌握基本助词思维后，再用静态落点与动态舞台区分「に／で／を」。"),),
    "adj_modifier": (
        ("particle_space", "分清名词与助词位置后，再练习用「い／な」形容词从前方修饰名词。"),
        ("skeleton_mod", "形容词修饰本质上是『修饰部 ▶ 名词』的前置骨架结构。"),
    ),
    "form": (
        ("kana_rows", "五十音 a/i/u/e/o 五个段位直接决定五段动词词尾变化。"),
        ("word", "先认出词典原形，才能比较台词里换掉了哪个词尾。"),
    ),
    "negative": (("form", "「ない」须接在动词相应的未然形（a段）变形后。"),),
    "ability": (("form", "要先把『做』变成『能做』（e段可能形）。"), ("negative", "还要能否定『能做』，才能读出『没能做』。")),
    "connect": (("form", "要选对「て／で」的音便接法，才接得上后面的动作。"),),
    "state": (
        ("connect", "「いる」要接在前一个动作的「て形」后面。"),
        ("pair", "结合自动／他动与瞬间动词概念，才不会把结果状态误当进行中。"),
    ),
    "perspective_dir": (("connect", "「てくる／ていく」需要先把前一个动词换成「て形」。"),),
    "giving_receiving": (("perspective_dir", "先建立说话者原点方向感，再区分内外恩惠流向。"),),
    "completion": (("connect", "还原「ちゃった／じゃった」时，会用到「て／で」和「しまった」的连接。"),),
    "prepare": (("connect", "要先接出「て／で」，才能理解后面的「おく」准备语感。"),),
    "condition": (
        ("form", "先能造出「た形」，才有可接「ら」的起点。"),
        ("roles", "还要分清前后两件事，才能判断哪件是条件。"),
    ),
    "stance": (
        ("roles", "先读出发生什么，再听句尾多传达了哪种态度。"),
        ("state", "口语常把「〜ている／ていた」缩音为「〜てる／てた」再叠加「んだ／よ」。"),
    ),
    "pair": (
        ("word", "先知道两个动词描述同一类事件。"),
        ("roles", "再看名词标的是变化主体（が）还是动作对象（を）。"),
        ("particle_space", "搭配「が／を」的空间施力视角，瞬间分清自动词与他动词。"),
    ),
    "compound": (("word", "先辨认构词成分，才能从右侧核心推回整个词。"),),
    "register": (
        ("word", "先找到意思相近的说法，再用双方关系挑词。"),
        ("giving_receiving", "敬语与亲疏度延续内外视点：抬高对方、放低自己。"),
    ),
    "feelings": (("word", "先比较名词和动词的搭配，再判断要表达哪种感受。"),),
    "trend": (("form", "「一方だ」用原形承接表示变化的动词。"),),
    "idiom": (("word", "先看哪些字固定一起用，才能决定要整组查哪个意思。"),),
}


def _replace_once(sentence: str, old: str, new: str) -> str:
    if not sentence or not old or old == new or old not in sentence:
        return new
    return sentence.replace(old, new, 1)


def _infer_verb_group(lemma: str, token: Token | None = None) -> str:
    if token is not None:
        g = verb_group(lemma, token.verb_type)
        if g:
            return g
        if token.lookup:
            for e in token.lookup.all_entries:
                g = verb_group(lemma, e.pos)
                if g:
                    return g
    g = verb_group(lemma, "")
    if g:
        return g
    if lemma in ("食べる", "開ける", "閉める", "壊れる", "見る", "決める", "見つける", "始める", "終える", "落ちる", "忘れる", "教える", "覚える"):
        return "v1"
    if lemma and lemma[-1] in "うつるむぶぬくぐす":
        return "v5"
    return ""


def build_mutations(
    sentence: str,
    lemma: str,
    surface: str,
    group: str = "",
) -> tuple[MutationVariant, ...]:
    """只改动单一变因（肯定/否定、现在/过去、可能形、自他动词、口语/书面、条件/让步），产生精确对照实验。"""
    muts: list[MutationVariant] = []
    if not lemma:
        return ()
    grp = group or _infer_verb_group(lemma)
    base_surf = surface or lemma
    base_sent = sentence or base_surf

    def _add(key: str, label: str, after_form: str, diff_note: str, after_sent: str | None = None) -> None:
        if not after_form or after_form == base_surf:
            return
        if any(m.key == key for m in muts):
            return
        s_after = after_sent if after_sent is not None else _replace_once(base_sent, base_surf, after_form)
        muts.append(
            MutationVariant(
                key=key,
                label=label,
                before_form=base_surf,
                after_form=after_form,
                before_sentence=base_sent,
                after_sentence=s_after,
                diff_note=diff_note,
            )
        )

    if grp:
        is_neg = any(k in base_surf for k in ("ない", "なかっ", "ません", "じゃだめ", "ちゃだめ"))
        is_past = any(base_surf.endswith(k) for k in ("た", "だ", "ました", "かった", "たんだ", "だんだ"))

        # 1) 肯定 ↔ 否定
        if is_neg:
            aff_form = build_lesson(lemma, grp, "ta" if is_past else "masu")
            target_f = aff_form.surface if (aff_form and is_past) else lemma
            _add("affirm_neg", "否定 → 肯定", target_f, "抽掉否定层，动作从「没做／不做」翻转为「做了／做」。")
        else:
            neg_l = build_lesson(lemma, grp, "nakatta" if is_past else "nai")
            if neg_l:
                _add("affirm_neg", "肯定 → 否定", neg_l.surface, "只加上否定词尾，其余主语与宾语完全不变，整句翻成否定。")

        # 2) 现在 ↔ 过去
        if is_past:
            pres_l = build_lesson(lemma, grp, "nai") if is_neg else None
            target_p = pres_l.surface if pres_l else lemma
            _add("present_past", "过去 → 非过去", target_p, "抽掉过去标记「た／かった」，时间从回顾移回现在或将来。")
        else:
            past_l = build_lesson(lemma, grp, "nakatta" if is_neg else "ta")
            if past_l:
                _add("present_past", "非过去 → 过去", past_l.surface, "只把时态换成过去形，动作落定为「已经发生过的事」。")

        # 3) 可能形（能不能做到）
        pot_l = build_lesson(lemma, grp, "potential")
        if pot_l:
            _add("potential", "能力／可能形", pot_l.surface, "把「做不做」推进成「能不能做到」（常搭配助词「が」标示对象）。")

        # 4) 自动词 ↔ 他动词（切换视角并同步翻转 が ↔ を）
        if lemma in _PAIR_MAP:
            partner, expected_p = _PAIR_MAP[lemma]
            partner_grp = _infer_verb_group(partner)
            new_p = "を" if expected_p == "が" else "が"
            # 若原句是特定词形（例如 壊れたら），尽量将对应自他动词也变成同一词形！
            partner_form = partner
            if partner_grp and base_surf != lemma:
                for fkey in ("tara", "ta", "te", "nai", "teiru", "teru", "teta", "masu"):
                    orig_l = build_lesson(lemma, grp, fkey)
                    if orig_l and orig_l.surface == base_surf:
                        p_l = build_lesson(partner, partner_grp, fkey)
                        if p_l:
                            partner_form = p_l.surface
                        break
            swapped_sent = _replace_once(base_sent, base_surf, partner_form)
            if f"{expected_p}{partner_form}" in swapped_sent:
                swapped_sent = swapped_sent.replace(f"{expected_p}{partner_form}", f"{new_p}{partner_form}", 1)
            elif expected_p in swapped_sent:
                swapped_sent = swapped_sent.replace(expected_p, new_p, 1)
            perspective_note = (
                f"从自动词「{lemma}（事物自己变化，配「が」）」改为他动词「{partner}（某人动手操作，配「を」）」。"
                if expected_p == "が"
                else f"从他动词「{lemma}（有人施力操作，配「を」）」改为自动词「{partner}（只描述事物本身变化，配「が」）」。"
            )
            _add("transitivity", "自动 ↔ 他动", partner_form, perspective_note, after_sent=swapped_sent)

        # 5) 口语 ↔ 书面／敬体
        matched_spoken = None
        for skey in SPOKEN_ENDINGS:
            sl = build_lesson(lemma, grp, skey)
            if sl and sl.surface == base_surf:
                matched_spoken = sl
                break
        if matched_spoken and matched_spoken.expanded:
            _add("spoken_written", "口语 → 书面完整形", matched_spoken.expanded,
                 f"还原口语省音：「{base_surf}」完整写法为「{matched_spoken.expanded}」，语意相同但更正式清晰。")
        else:
            masu_l = build_lesson(lemma, grp, "masu_past" if is_past else "masu")
            if masu_l:
                _add("spoken_written", "普通体 → 礼貌体", masu_l.surface,
                     "只将句尾改为ます系敬体，事实完全相同，但语气从亲近口语转为对外礼貌。")

        # 6) 体貌（〜ている：区分持续进行 vs 瞬间结果状态）
        te_l = build_lesson(lemma, grp, "te")
        if te_l and not any(k in base_surf for k in ("ている", "でいる", "てる", "でる")):
            aspect_form = te_l.surface + "いる"
            if is_instantaneous_verb(lemma):
                aspect_note = f"「{lemma}」属瞬间变化动词，加上「ている」不是正在进行，而是变化后的结果状态（已经…了）。"
                aspect_lbl = "体貌：结果状态（ている）"
            else:
                aspect_note = f"「{lemma}」属持续动词，加上「ている」表示动作正在进行中或习惯持续。"
                aspect_lbl = "体貌：正在进行（ている）"
            _add("aspect_teiru", aspect_lbl, aspect_form, aspect_note)

        # 7) 视点方向（〜てくる 朝向说话者）
        if te_l and lemma not in ("いる", "ある", "くる", "来る", "いく", "行く"):
            _add(
                "perspective_kuru",
                "视点：朝己（〜てくる）",
                te_l.surface + "くる",
                "加上补助动词「くる」，把动作视点转为『朝向说话者靠近』或『从过去演变至今』。",
            )

        # 8) 条件（〜たら） ↔ 让步（〜ても）
        tara_l = build_lesson(lemma, grp, "tara")
        if base_surf.endswith(("たら", "だら")) and te_l:
            _add("cond_concess", "条件 → 让步", te_l.surface + "も",
                 "把「〜たら（如果發生，就…）」改成「〜ても（就算發生，依然…）」，前后逻辑从条件反转成让步。")
        elif tara_l:
            _add("cond_concess", "陈述 → 假设条件", tara_l.surface,
                 "只加上「〜たら」，把这件事变成前提条件「如果…的话」，后句接着交代结果。")

    return tuple(muts[:6])


def _build_spoken_drill(sentence: str, focus_surface: str, focus_lemma: str) -> SpokenDrill:
    """从这句实际台词产出 10 秒「跟读提示＋口语即时回应」练习，把听懂转成能开口。"""
    s = (sentence or "").strip()
    is_question = s.endswith(("？", "?", "か", "か。", "の", "の？", "かな"))
    has_spoken_drop = any(k in s for k in ("てる", "てた", "てない", "ちゃう", "ちゃった", "じゃった", "とく", "といて", "なきゃ", "ちゃだめ"))
    is_command = any(k in s for k in ("てろ", "でろ", "ください", "くれ", "なさい", "ちゃだめ", "じゃだめ"))
    is_cond = any(k in s for k in ("たら", "だら", "れば", "なら"))

    if has_spoken_drop:
        shadow_tip = "听原声时特别留意口语省音节奏（如 てる／ちゃった／なきゃ 连读不停顿），试着不看字幕跟着念 2 遍。"
    elif is_question:
        shadow_tip = "疑问句尾音上扬（の？／か？）；听完立刻按暂停，在 2 秒内用简短日语口头回一句。"
    else:
        shadow_tip = "先盲听原声 1 遍抓动词与句尾语气，再边跟读边把焦点词替换成你自己的生活情境。"

    if is_question:
        return SpokenDrill(
            shadow_tip=shadow_tip,
            context_prompt="对方正在向你提问——练习先用口语简答，再用礼貌体完整回答：",
            sample_replies=(
                ("うん、そうだよ。／ううん、違うよ。", "对朋友自然口语（是喔／不是喔）"),
                ("はい、そうです。／いいえ、まだ分かりません。", "对不熟的人礼貌回应（是的／还不清楚）"),
            ),
        )
    if is_command:
        return SpokenDrill(
            shadow_tip=shadow_tip,
            context_prompt="对方正在要求或制止你——练习口头回应（接受或婉拒）：",
            sample_replies=(
                ("分かった、今やるよ。", "口语爽快答应（知道了，我现在就做）"),
                ("すみません、少し待ってください。", "礼貌缓冲请求（不好意思，请稍等一下）"),
            ),
        )
    if is_cond:
        return SpokenDrill(
            shadow_tip=shadow_tip,
            context_prompt="这句提出了假设条件——练习顺着这个条件，用日语接出你的结论：",
            sample_replies=(
                ("その時は、すぐ連絡するよ。", "接条件的口语回应（到时候我马上联络你）"),
                ("もしそうなったら、どうしましょうか。", "礼貌反问对策（万一真的那样，我们该怎么办呢？）"),
            ),
        )
    return SpokenDrill(
        shadow_tip=shadow_tip,
        context_prompt=f"听完这句话后，假设你在现场对话中——用「{focus_lemma or focus_surface or '这句'}」自然接话：",
        sample_replies=(
            ("本当に？それは大変だね。", "自然附和与共鸣（真的吗？那真不容易呢）"),
            ("なるほど、そういうことですか。", "礼貌确认理解（原来如此，是这么一回事啊）"),
        ),
    )


def build_logic_pipeline(
    sentence: str,
    token: Token | None = None,
    tokens: tuple[Token, ...] | list[Token] = (),
    focus: Focus | None = None,
    analysis: SentenceGrammarAnalysis | None = None,
    concept_key: str = "",
    lemma: str = "",
) -> LogicPipeline:
    """组装「4 步主动逻辑推导（每步附 3 秒轻互动选择）＋ 单变因实验室 ＋ 口语听说提示」。"""
    sent = (sentence or "").strip()
    surf = token.surface if token is not None else ""
    eff_lemma = (token.lemma if token is not None else "") or lemma
    if not eff_lemma and focus is not None and getattr(focus, "walk", None) is not None:
        eff_lemma = focus.walk.start
    if not surf and focus is not None and getattr(focus, "walk", None) is not None:
        for _why, _change, step_result in reversed(focus.walk.steps):
            if step_result and step_result in sent:
                surf = step_result
                break
    if not surf:
        surf = eff_lemma
    lemma = eff_lemma or surf
    grp = _infer_verb_group(lemma, token)
    if token is not None:
        lesson = lesson_for_token(token)
    elif surf and lemma and grp:
        from galgame_anki.core.tokenizer import Token as _Token

        syn_tok = _Token(surf, lemma, "", 0, len(surf), verb_type=grp)
        lesson = lesson_for_token(syn_tok)
    else:
        lesson = None

    # === Step 1: 定主干（找核心结论／述语） ===
    pred_text = ""
    topic_text = ""
    if analysis is not None:
        pred_text = analysis.skeleton_predicate or ""
        topic_text = analysis.skeleton_topic or ""
    if not pred_text:
        if surf and grp:
            pred_text = surf
        elif tokens:
            non_punct = [t for t in tokens if not t.is_punctuation]
            pred_text = non_punct[-1].surface if non_punct else sent
        else:
            pred_text = sent

    pred_clean = pred_text.split("（", 1)[0].strip() or pred_text
    s1_q = "日语逻辑『结论在句尾』——这句话真正决定核心动作或结论的是哪一段？"
    other_toks = [t.surface for t in tokens if not t.is_punctuation and t.surface != pred_clean and len(t.surface) >= 2]
    d1_a = other_toks[0] if other_toks else "句首的主题或时间词"
    d1_b = "最前面的助词（は／が）"
    s1_opts = (
        QuizOption(pred_clean, True, f"答对！先锁定句尾核心「{pred_clean}」，整句的动作方向与时态就定下来了。"),
        QuizOption(d1_a, False, f"「{d1_a}」是前面补充对象或背景，真正的结论要看句尾「{pred_clean}」。"),
        QuizOption(d1_b, False, "助词只负责标示角色关系，动作或判断本身要找句尾述语。"),
    )
    step1 = LogicStep(
        step_no=1,
        title="1. 定主干",
        input_text=sent or (surf or "示范句"),
        question=s1_q,
        options=s1_opts,
        conclusion=f"{topic_text or '（省略主语）'} ──▶ {pred_text}",
        explanation="读日语长句与听力抓重点的第一步：跳过中间修饰，直接锁定句尾核心述语。",
    )

    # === Step 2: 剥词尾（原形 → 活用／缩约层次） ===
    if lesson is not None:
        role_ans = FORMS[lesson.form][0]
        form_name = FORMS[lesson.form][1]
        walk_chain = f"{lesson.lemma} → " + (f"{lesson.expanded} → " if lesson.expanded else "") + lesson.surface
        distractor_pool = [
            ("否定（不做）", "这层词尾不是否定形。"),
            ("假设条件（如果…）", "这层词尾不是条件假设。"),
            ("持续进行（正在…）", "这层词尾不是持续进行。"),
            ("过去已完成", "这层词尾不是单纯过去式。"),
            ("禁止（不可以…）", "这层词尾不是禁止语气。"),
        ]
        picked_d = [
            QuizOption(lbl, False, f"再看一次词尾：「{lesson.surface}」属于 {form_name}（{FORMS[lesson.form][2]}）。")
            for lbl, _ in distractor_pool
            if lbl[:2] not in role_ans and lbl[:2] not in form_name
        ][:2]
        s2_opts = (
            QuizOption(f"{form_name}（{role_ans}）", True, f"没错！{lesson.rule} {FORMS[lesson.form][2]}"),
            *picked_d,
        )
        step2 = LogicStep(
            step_no=2,
            title="2. 找出词尾怎么变",
            input_text=lesson.surface,
            question=f"把「{lesson.surface}」还原回原形「{lesson.lemma}」，这个词尾加上了哪一层逻辑？",
            options=s2_opts,
            conclusion=f"{walk_chain}（{form_name}）",
            explanation=f"{lesson.rule} {FORMS[lesson.form][2]}",
        )
    elif token is not None and token.lookup and token.lookup.reasons and surf != lemma:
        reasons_txt = " → ".join(token.lookup.reasons)
        s2_opts = (
            QuizOption(reasons_txt, True, f"正确！「{surf}」由原形「{lemma}」逐层叠上：{reasons_txt}。"),
            QuizOption("单纯名词原形（无活用）", False, f"这不是原形，而是由「{lemma}」变化而来。"),
            QuizOption("纯语气终助词", False, "词尾承载了实质语法层次，不只是语气词。"),
        )
        step2 = LogicStep(
            step_no=2,
            title="2. 找出词尾怎么变",
            input_text=surf,
            question=f"「{surf}」是从原形「{lemma}」变来的，它的结尾多说了什么？",
            options=s2_opts,
            conclusion=f"{lemma} → {surf}（{reasons_txt}）",
            explanation="从最后几个字往回看。例如「食べられなかった」先看出「なかった」是当时没有，再看「食べられる」可以是吃得下。",
        )
    else:
        target_label = surf or lemma or pred_clean
        s2_opts = (
            QuizOption("已为辞书原形／基本单位", True, f"「{target_label}」本身已是基本形式，直接核对词典语境与前后搭配。"),
            QuizOption("口语省略了「い」的进行形", False, "此处没有「てる／てた」缩约结构。"),
            QuizOption("五段可能形＋过去否定", False, "此处没有叠加可能与过去否定词尾。"),
        )
        step2 = LogicStep(
            step_no=2,
            title="2. 找出词尾怎么变",
            input_text=target_label,
            question=f"观察焦点词「{target_label}」，它目前处于什么形态？",
            options=s2_opts,
            conclusion=f"{lemma or target_label}（基本单位）",
            explanation="先确认目标词是原形还是活用形，才不会查错词头或漏掉否定／条件层。",
        )

    # === Step 3: 辨助词与视角 ===
    particle_found = ""
    for p_cand in ("を", "が", "に", "で", "は", "と", "から", "のに", "けど"):
        if p_cand in sent:
            particle_found = p_cand
            break
    if lemma in _PAIR_MAP:
        partner, exp_p = _PAIR_MAP[lemma]
        is_vi = exp_p == "が"
        correct_lbl = f"自动词视角（配「が」描述事物自身变化）" if is_vi else f"他动词视角（配「を」描述有人对对象施力）"
        wrong_lbl = f"他动词视角（有人刻意去{partner}）" if is_vi else f"自动词视角（事物自然自己{partner}）"
        s3_opts = (
            QuizOption(correct_lbl, True, f"准确！「{lemma}」与「{partner}」是一组自他动词，助词与视角会同步连动。"),
            QuizOption(wrong_lbl, False, f"刚好相反！那是对应词「{partner}」的视角。"),
            QuizOption("场所手段标记（与自他无关）", False, "此处核心差异在于事件是否带有明确施动者（自他视角）。"),
        )
        step3 = LogicStep(
            step_no=3,
            title="3. 辨助词与视角",
            input_text=step2.conclusion,
            question=f"这句选用「{lemma}」而不是「{partner}」，说话者采取了哪一种视角？",
            options=s3_opts,
            conclusion=f"{lemma}（{'自・が' if is_vi else '他・を'}） ↔ {partner}（{'他・を' if is_vi else '自・が'}）",
            explanation="日语非常重视「自然發生（自動詞＋が）」vs「人為操作（他動詞＋を）」的视角区分。",
        )
    elif particle_found:
        p_desc_map = {
            "を": ("标示他动词作用的对象（宾语）", "标示动作发生的地点", "标示比较基准"),
            "が": ("标示动作主体或变化焦点（主语）", "标示动作使用的工具", "标示时间起点"),
            "に": ("标示时间点、落点或动作对象", "标示直接宾语", "标示并列举例"),
            "で": ("标示动作场所、工具或手段", "标示存在位置（ある／いる）", "标示主题对比"),
            "は": ("标示全句讨论主题或前后对比", "标示直接宾语", "标示工具手段"),
            "と": ("标示引用内容、共同对象或必然条件", "标示移动终点", "标示让步逆接"),
            "から": ("标示起点或主观原因理由", "标示动作宾语", "标示礼貌敬语"),
            "のに": ("标示事与愿违的意外逆接（明明…却…）", "标示动作时间点", "标示并列举例"),
            "けど": ("标示转折或委婉铺陈（虽然…但是…）", "标示强制命令", "标示工具手段"),
        }
        good_p, bad_p1, bad_p2 = p_desc_map[particle_found]
        s3_opts = (
            QuizOption(good_p, True, f"答对！助词「{particle_found}」的用法可以和前面的词一起记。"),
            QuizOption(bad_p1, False, f"这不是「{particle_found}」在这句的任务；它实际上{good_p}。"),
            QuizOption(bad_p2, False, f"记住「{particle_found}」的核心职责：{good_p}。"),
        )
        step3 = LogicStep(
            step_no=3,
            title="3. 辨助词与视角",
            input_text=step2.conclusion,
            question=f"看句中的助词「{particle_found}」——它告诉你前面的词跟后面有什么关系？",
            options=s3_opts,
            conclusion=f"助词「{particle_found}」：{good_p}",
            explanation="先把助词跟它前面的词一起读，例如「駅で」是在车站，「駅まで」是到车站为止。",
        )
    else:
        s3_opts = (
            QuizOption("日语口语常省略已知的「你／我」主语", True, "没错！对话中主语常由语境与敬语／授受方向暗示，不必每次说出口。"),
            QuizOption("这句话缺少了必要的动词", False, "句中核心述语仍在，只是省略了说话双方已知的主语。"),
            QuizOption("所有名词都自动变成宾语", False, "宾语必须靠语境或「を」判断，不会自动转换。"),
        )
        step3 = LogicStep(
            step_no=3,
            title="3. 辨助词与视角",
            input_text=step2.conclusion,
            question="这句没有明写主语与多余格助词，对话听力中应如何补回视角？",
            options=s3_opts,
            conclusion="结合场景与句尾语气，自动补回省略的「我／你」",
            explanation="真实日语对话大量省略「私は／君は」，要靠动词视角与句尾态度即时锁定主语。",
        )

    # === Step 4: 单变因实验与口语听说转换 ===
    mutations = build_mutations(sent, lemma or "食べる", surf or (lemma or "食べる"), grp)
    if mutations:
        m0 = mutations[0]
        s4_opts = (
            QuizOption(f"换成「{m0.after_form}」：{m0.label}", True, m0.diff_note),
            QuizOption("整句意思完全不变，只是写法不同", False, f"这不只是写法差异！{m0.diff_note}"),
            QuizOption("句子会失去原本的动作含义", False, f"词干动作「{lemma}」不变，只改变了单一语法变因：{m0.label}。"),
        )
        step4 = LogicStep(
            step_no=4,
            title="4. 换个说法",
            input_text=step3.conclusion,
            question=f"把「{m0.before_form}」换成「{m0.after_form}」，意思有什么不同？",
            options=s4_opts,
            conclusion=f"{m0.before_sentence}  ⇒  {m0.after_sentence}",
            explanation=m0.diff_note + " 点下面的按钮，试试其他说法。",
        )
    else:
        step4 = LogicStep(
            step_no=4,
            title="4. 换个说法",
            input_text=step3.conclusion,
            question="把这句内化成听说能力时，下一步最有效的是哪个动作？",
            options=(
                QuizOption("盲听原声 1 遍 → 替换 1 个名词造出自己的口语回应", True, "正确！固定句型骨架、只替换 1 个实词，能最快把『看懂』变成『听懂并答出』。"),
                QuizOption("把整句死背成中文逐字翻译", False, "死背中文翻译会拖慢听力反应速度；记住日语骨架与语感迁移才有效。"),
                QuizOption("略过声优原声只看文字", False, "听懂日本人说话必须靠声音把语调、缩约与句尾态度连在一起。"),
            ),
            conclusion="固定骨架，替换 1 个实词并开口跟读回应",
            explanation="结合上方「听原声」与下方口语回应提示，把单句读懂转化成真实对话反射。",
        )

    drill = _build_spoken_drill(sent, surf, lemma)
    return LogicPipeline(
        sentence=sent,
        focus_surface=surf or lemma,
        focus_lemma=lemma or surf,
        steps=(step1, step2, step3, step4),
        mutations=mutations,
        spoken_drill=drill,
    )


@dataclass(frozen=True)
class AmberWarmupQuestion:
    """首页「3 秒语感热身」题目：点一下选项就能立刻开始学，并直通对应系统微课。"""

    concept_key: str
    tag: str
    prompt: str
    options: tuple[str, str]
    correct_index: int
    explanation: str


AMBER_WARMUP_QUESTIONS: tuple[AmberWarmupQuestion, ...] = (
    AmberWarmupQuestion(
        concept_key="particle_wa_ga",
        tag="助词思维",
        prompt="别人问「誰が作ったの？（誰做的？）」，想回答「是我做的」更自然的是：",
        options=("A. 私は作りました", "B. 私が作りました"),
        correct_index=1,
        explanation="「が」把聚光灯打在前面的名词（回答疑问词的新信息）。若用「私は」语气会变成『至于我嘛…我有做（隐含对比别人）』。",
    ),
    AmberWarmupQuestion(
        concept_key="particle_space",
        tag="空间助词",
        prompt="想说「在车站等朋友」，「待つ（等）」是动态动作，车站后面应该接：",
        options=("A. 駅に友達を待つ", "B. 駅で友達を待つ"),
        correct_index=1,
        explanation="静态存在（いる／ある）用落点「に」；在某个空间里执行动作（等、读书、吃饭）要用动态舞台「で」！",
    ),
    AmberWarmupQuestion(
        concept_key="skeleton_mod",
        tag="句子骨架",
        prompt="长句「昨日駅で偶然会った友達に声をかけた」的核心结论（主要部）是：",
        options=("A. 昨日駅で偶然会った（昨天偶遇）", "B. 友達に声をかけた（向朋友搭话了）"),
        correct_index=1,
        explanation="Amber 核心心法：日语的结论永远在句尾「主要部」！前面整个「昨日駅で偶然会った」都是在修饰「友達」。",
    ),
    AmberWarmupQuestion(
        concept_key="state",
        tag="时态真相",
        prompt="动漫台词「彼はもう死んでいる」的正确语意是：",
        options=("A. 他正在死去", "B. 他已经死了（结果状态）"),
        correct_index=1,
        explanation="「ている」绝不等于英文 -ing！像「死ぬ／知る／開く」这类瞬间变化动词接「ている」，表示『已经完成且维持至今的结果状态』。",
    ),
    AmberWarmupQuestion(
        concept_key="adj_modifier",
        tag="形容词修饰",
        prompt="「きれい（美麗）」是な形容词，想说「美丽的花」正确说法是：",
        options=("A. きれいな花", "B. きれいの花"),
        correct_index=0,
        explanation="な形容词修饰名词一定要补链接器「な」！注意「きれい／有名」虽然长得以「い」结尾，卻是な形容詞。",
    ),
    AmberWarmupQuestion(
        concept_key="pair",
        tag="自他动词",
        prompt="想描述「窗户自己打开了（没有强调谁推开）」，应该选哪一句？",
        options=("A. 窓が開いた", "B. 窓を開けた"),
        correct_index=0,
        explanation="自动词「開く」配「が」描述事物自己发生变化；他动词「開ける」配「を」强调有人施力把窗打开。",
    ),
    AmberWarmupQuestion(
        concept_key="giving_receiving",
        tag="内外视点",
        prompt="朋友主动借书给我，想以朋友为主语表达感谢对方的好意，应该用：",
        options=("A. 友達が本を貸してくれた", "B. 友達が本を貸してあげた"),
        correct_index=0,
        explanation="外人朝向我（己方）施惠永远用「くれる」；「あげる」是我给外人，绝对不能说别人「てあげた」给我！",
    ),
    AmberWarmupQuestion(
        concept_key="perspective_dir",
        tag="方向视点",
        prompt="想说「天气从之前到现在越来越冷了」，变化一路逼近『现在』，应该用：",
        options=("A. 寒くなってきた", "B. 寒くなっていった"),
        correct_index=0,
        explanation="以说话者的『现在／这里』为原点：从过去演变至今朝向自己用「〜てきた」；往未来持续远去才用「〜ていく」。",
    ),
    AmberWarmupQuestion(
        concept_key="ability",
        tag="动词活用",
        prompt="知道答案却太紧张说不出口，想表达「当时没能说出口」应该是：",
        options=("A. 言わなかった", "B. 言えなかった"),
        correct_index=1,
        explanation="「言わなかった」只是单纯没说（意志）；「言えなかった」是由可能形「言える（能說）」叠加否定＋过去，代表『当时没能说出口』。",
    ),
    AmberWarmupQuestion(
        concept_key="kana_voicing",
        tag="五十音节拍",
        prompt="「おばさん（4 拍）」多拉长一拍变成「おばあさん（5 拍）」，称呼会从阿姨变成：",
        options=("A. 姊姊", "B. 奶奶／老奶奶"),
        correct_index=1,
        explanation="日语严格计算每一拍（モーラ），长音与促音都会直接改变词义，听读时务必把拍数念足！",
    ),
    AmberWarmupQuestion(
        concept_key="kana_rows",
        tag="行段规律",
        prompt="五段动词「書く（かく）」想改成否定「書かない」，词尾「く」在五十音要移到哪一段？",
        options=("A. a 段（か）→ 書かない", "B. i 段（き）→ 書きない"),
        correct_index=0,
        explanation="五段动词接「ない」固定移到同行的 a 段（か・さ・た・な…）；移到 i 段（き）则用来接礼貌形「書きます」。",
    ),
    AmberWarmupQuestion(
        concept_key="stance",
        tag="自然口语",
        prompt="和朋友聊天想自然解释「我刚才一直在等啊」，最像日本人日常说法的是：",
        options=("A. 待っていたのです", "B. 待ってたんだよ"),
        correct_index=1,
        explanation="真实对话常把「ていた」缩成「てた」、「のだ」缩成「んだ」，再补句尾「よ」带出解释语气，听起来自然不僵硬。",
    ),
)


def build_amber_token_intuition(
    token: Token,
    sentence: str,
    analysis: SentenceGrammarAnalysis | None,
    focus: Focus | None = None,
) -> tuple[tuple[str, str], ...]:
    """为「实战伴读」查词面板产生 3 格精简 Amber 语感卡片（所在位置・搭配活用・跟读语调）。"""
    from galgame_anki.core.grammar_engine import split_modifier_and_head

    surf = token.surface or token.lemma
    lemma = token.lookup.lemma if token.lookup else token.lemma
    reading = (token.lookup.reading if token.lookup else "") or token.reading or surf

    # ① 所在骨架位置
    pos_tip = "位于句子主体中，可先看句尾主要部再回头对照它的角色。"
    split = split_modifier_and_head(analysis, sentence) if sentence else None
    if split is not None:
        if surf and surf in split.head_text:
            pos_tip = f"位于句尾【★ 主要部】「{split.head_text}」，是整句话最核心的结论动作。"
        else:
            hit_mod = next((f"{lbl}「{txt}」" for lbl, txt in split.modifiers if surf and surf in txt), "")
            if hit_mod:
                pos_tip = f"位于前方【修饰部】{hit_mod}，用来铺陈或限定句尾主要部「{split.head_text}」。"
            else:
                pos_tip = f"先抓住句尾主要部「{split.head_text}」，再回头看「{surf}」如何修饰它。"

    # ② 搭配与活用逻辑
    lesson = lesson_for_token(token)
    if lesson is not None:
        logic_tip = f"由原形「{lesson.lemma}」变化成「{lesson.surface}」（{FORMS[lesson.form][0]}）：{lesson.rule}"
    elif focus is not None and focus.evidence:
        from galgame_anki.core.study_map import CONCEPTS

        if len(focus.evidence) <= 14 and focus.key in CONCEPTS:
            logic_tip = f"「{focus.evidence}」：{CONCEPTS[focus.key].rule}"
        else:
            logic_tip = focus.evidence
    elif lemma and surf != lemma:
        logic_tip = f"在台词里活用成「{surf}」，原形是「{lemma}」；记住语干不变、词尾决定时态与语气。"
    else:
        logic_tip = f"以「{surf}」为中心，连同相邻的助词或动词当作一整组语块来记，语感最牢。"

    # ③ 跟读语调与节奏
    pitches = token.lookup.pitches if (token.lookup and token.lookup.pitches) else []
    if pitches:
        p0 = str(pitches[0])
        if p0 == "0":
            tone_desc = "平板型 [0]（低起高平不降）"
        elif p0 == "1":
            tone_desc = "头高型 [1]（第 1 拍高，之后下降）"
        else:
            tone_desc = f"第 {p0} 拍后下降 [{p0}]"
        shadow_tip = f"读音「{reading}」· {tone_desc}。开口连着前后词一起跟读两遍，把声音节奏刻进耳朵。"
    else:
        shadow_tip = f"读音「{reading}」。别逐字拆念，试着配合句尾语气一整串跟读两遍。"

    return (
        ("① 句子骨架位置", pos_tip),
        ("② 活用与搭配逻辑", logic_tip),
        ("③ 跟读语调提示", shadow_tip),
    )
