"""语境感知词义转换与义项排序引擎（看这句话的当下意思，不再硬搬孤立词典原形！）。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from galgame_anki.core.context_disambiguator import (
    infer_syntactic_pos_preference,
    is_instantaneous_verb,
    resolve_token_context,
)

if TYPE_CHECKING:
    from galgame_anki.core.tokenizer import Token


def _extract_primary_gloss_head(base_meaning: str) -> str:
    """从基础中文释义抽出最核心的 1 个简短词组（例如「明白、懂、理解」→「明白」）。"""
    text = base_meaning.strip()
    if not text:
        return ""
    # 去掉前缀标号与括号补充
    text = re.sub(r"^[①②③④⑤1-9][.、．\s]+", "", text)
    text = re.sub(r"[（\(][^）\)]*[）\)]", "", text).strip()
    parts = re.split(r"[、，,；;。/]", text)
    head = next((p.strip() for p in parts if p.strip()), text)
    return head[:16]


def context_gloss_is_chinese(meaning: str) -> bool:
    # 英文义项也能附上中文活用标签。判断语言时应看释义本身。
    return bool(re.search(r"[\u4e00-\u9fff]", meaning.partition("（句中活用：")[0]))


def format_contextual_meaning(
    surface: str,
    lemma: str,
    base_meaning: str,
    reasons: tuple[str, ...] | list[str] = (),
) -> str:
    """将「原形词义 + 句中活用步骤」组装成一眼就能看懂的【本句当下语境意思】。"""
    clean_base = base_meaning.strip()
    if not clean_base:
        return ""
    if not reasons or surface == lemma:
        return clean_base

    from galgame_anki.core.zh_convert import to_simplified_zh

    joined = to_simplified_zh(" ".join(reasons))
    head = _extract_primary_gloss_head(clean_base)
    if not head:
        return clean_base

    # 若原词义是纯英文（无中文），不硬嵌进中文语法壳里，改用清楚的括号标注活用
    if not re.search(r"[\u4e00-\u9fff]", head):
        return f"{clean_base}（句中活用：{' → '.join(reasons)}）"

    is_past = "过去" in joined
    is_neg = "否定" in joined
    is_forbid = "禁止" in joined or "ちゃだめ" in joined or "てはだめ" in joined
    is_must = "必须" in joined or "なければ" in joined or "なくては" in joined or "なきゃ" in joined
    is_cmd = "命令" in joined
    is_vol = "意志" in joined or "提议" in joined
    is_explain = "解释" in joined or "追问" in joined or "のだ" in joined
    is_pot = "可能" in joined
    is_pass = "被动" in joined and not is_pot
    is_caus = "使役" in joined
    is_want = "愿望" in joined or "たい" in joined
    is_prog = "进行" in joined or "ている" in joined or "てる" in joined
    is_too = "过于" in joined or "すぎる" in joined or "過ぎる" in joined
    is_done = "完了" in joined or "てしまう" in joined or "ちゃう" in joined or "じゃう" in joined
    is_cond = "假定" in joined or "たら" in joined or "ば" in joined
    is_try = "尝试" in joined or "てみる" in joined
    is_prep = "预先" in joined or "ておく" in joined or "とく" in joined
    is_te = "て形" in joined and not (is_prog or is_done or is_try or is_prep or is_forbid or is_must)

    # 依语气与活用层次正交组装自然中文语境表达（确保禁止／必须／否定／过去不互相吞没）
    phrase = head
    if is_caus:
        phrase = f"让／使人{phrase}"
    elif is_pass:
        phrase = f"被{phrase}"

    if is_forbid:
        phrase = f"不可以{phrase}／别{phrase}"
    elif is_must:
        phrase = f"必须{phrase}／非{phrase}不可"
    elif is_pot:
        if is_neg and is_past:
            phrase = f"没能{phrase}／做不到{phrase}"
        elif is_neg:
            phrase = f"无法{phrase}／不会{phrase}"
        elif is_past:
            phrase = f"成功{phrase}了／能够{phrase}了"
        else:
            phrase = f"能够{phrase}／会{phrase}"
    elif is_want:
        if is_neg and is_past:
            phrase = f"当时不想{phrase}"
        elif is_neg:
            phrase = f"不想{phrase}"
        elif is_past:
            phrase = f"当时想{phrase}"
        else:
            phrase = f"想{phrase}"
    elif is_too:
        if is_neg and is_past:
            phrase = f"当时没有太过{phrase}"
        elif is_neg:
            phrase = f"没有太过{phrase}"
        else:
            phrase = f"太过{phrase}{'了' if is_past else ''}"
    elif is_done:
        if is_neg and is_past:
            phrase = f"当时没有{phrase}掉"
        elif is_neg:
            phrase = f"不会{phrase}掉"
        elif is_past:
            phrase = f"不小心{phrase}掉了／彻底{phrase}完了"
        else:
            phrase = f"不小心{phrase}掉／彻底{phrase}完"
    elif is_try:
        if is_neg and is_past:
            phrase = f"当时没试着{phrase}"
        elif is_neg:
            phrase = f"不试着{phrase}"
        else:
            phrase = f"试着{phrase}{'看看' if not is_past else '了一下'}"
    elif is_prep:
        if is_neg and is_past:
            phrase = f"当时没先{phrase}好"
        elif is_neg:
            phrase = f"不先{phrase}好"
        elif is_past:
            phrase = f"已经先{phrase}好了"
        else:
            phrase = f"先预先{phrase}好"
    elif is_prog:
        if is_instantaneous_verb(lemma):
            if is_cmd:
                phrase = f"保持{phrase}的状态"
            elif is_neg and is_past:
                phrase = f"当时还没{phrase}（未进入该状态）"
            elif is_neg:
                phrase = f"还没{phrase}（未处于该状态）"
            elif is_past:
                phrase = f"当时已经{phrase}（结果状态）"
            else:
                phrase = f"已经{phrase}（变化后的结果状态）"
        elif is_cmd:
            phrase = f"继续{phrase}著／保持{phrase}"
        elif is_neg and is_past:
            phrase = f"当时没有在{phrase}／那时还没{phrase}"
        elif is_neg:
            phrase = f"没有在{phrase}／还没{phrase}"
        elif is_past:
            phrase = f"当时正在{phrase}／{phrase}著"
        else:
            phrase = f"正在{phrase}／{phrase}著"
    elif is_cond:
        if is_neg:
            phrase = f"要是不{phrase}的话"
        else:
            phrase = f"要是{phrase}了的话"
    elif is_cmd:
        phrase = f"快{phrase}／命令去{phrase}"
    elif is_vol:
        phrase = f"来{phrase}吧／打算{phrase}"
    elif is_neg and is_past:
        phrase = f"没有{phrase}／不{phrase}了"
    elif is_neg:
        phrase = f"不{phrase}／没{phrase}"
    elif is_past:
        phrase = f"{phrase}了"
    elif is_te:
        phrase = f"{phrase}（并且／然后…）"
    else:
        return f"{clean_base}（句中活用：{' → '.join(reasons)}）"

    if is_explain and "解释" not in phrase:
        phrase = f"{phrase}（解释／强调语气）"

    # 若原形词义比单一 head 更丰富，附带精简原形对照（如「明白了（原形：明白、懂、理解）」）
    short_base = clean_base[:32] + ("…" if len(clean_base) > 32 else "")
    if phrase == head:
        return clean_base
    return f"{phrase}（原形「{lemma}」：{short_base}）"


_TRANSITIVE_CLUE_RE = re.compile(r"を[^。、！？]{0,12}$")
_GRADUAL_CLUE_RE = re.compile(r"(?:一方だ|ばかりだ|てくる|てきた|ていく|ていった|ますます|だんだん|次第に)")
_GREETING_CLUE_RE = re.compile(r"(?:お願い|よろしく|宜しく|はじめまして|初めまして)")
_BOW_CLUE_RE = re.compile(r"(?:深々|ふかぶか|丁寧|礼|お辞儀|挨拶|頭を下げ)")
_SPEECH_CLUE_RE = re.compile(r"(?:話|会話|発言|議論|説明|スピーチ)")
_PERSON_NI_RE = re.compile(r"([\u4e00-\u9fffァ-ヶー]{1,6})に$")

_S2T_CTX = str.maketrans(
    "这来为让给说听见现关开门间时书觉爱恋变强弱剧烈募集招募请指教照顾关照拜托明白懂理解知道国统领贵断弯",
    "这来为让给说听见现关开门间时书觉爱恋变强弱剧烈募集招募请指教照顾关照拜托明白懂理解知道国统领贵断弯",
)


def rank_senses_by_context(
    senses: list[str],
    sentence_translation: str = "",
    raw_sentence: str = "",
    target_surface: str = "",
    token_start: int = -1,
    sense_pos_map: dict[str, str] | None = None,
) -> list[str]:
    """结合「整句译文重叠度 ＋ 日语句法／自他动词／搭配线索」，将最贴合本句语境的重点释义排到第 1 位！"""
    if len(senses) <= 1:
        return list(senses)

    from galgame_anki.core.dictionary import normalize_zh_tw

    tr_norm = normalize_zh_tw(sentence_translation or "").translate(_S2T_CTX).strip()
    tr_chars = set(re.findall(r"[\u4e00-\u9fff]", tr_norm))

    # 分析日语原句中目标词前后的语境线索（即使完全没开翻译也能准确选义项！）
    has_wo_before = False
    pos_pref = ""
    has_gradual = bool(_GRADUAL_CLUE_RE.search(raw_sentence or ""))
    has_greeting = bool(_GREETING_CLUE_RE.search(raw_sentence or ""))
    has_bow_clue = bool(_BOW_CLUE_RE.search(raw_sentence or ""))
    has_speech_clue = bool(_SPEECH_CLUE_RE.search(raw_sentence or ""))
    is_kimi_dialogue = False
    if raw_sentence and target_surface:
        pos = token_start if (0 <= token_start < len(raw_sentence)) else raw_sentence.find(target_surface)
        if pos > 0:
            before = raw_sentence[max(0, pos - 14) : pos]
            after_ctx = raw_sentence[pos + len(target_surface) : pos + len(target_surface) + 12]
            has_wo_before = bool(_TRANSITIVE_CLUE_RE.search(before))
            pos_pref = infer_syntactic_pos_preference(before, after_ctx)
        if target_surface == "君" and pos >= 0:
            after = raw_sentence[pos + 1 : pos + 3]
            if after and after[0] in ("は", "が", "の", "を", "に", "も", "っ", "た", "、", "？", "！", "?"):
                is_kimi_dialogue = True

    def _score(idx_sense: tuple[int, str]) -> tuple[int, int]:
        idx, sense = idx_sense
        score = 0
        s_norm = normalize_zh_tw(sense).translate(_S2T_CTX)
        s_low = sense.lower()

        # 1. 与整句中文理解的字词／双字词重叠（权重最高）
        if tr_chars:
            s_chars = set(re.findall(r"[\u4e00-\u9fff]", s_norm))
            overlap = len(tr_chars & s_chars)
            bigram_hits = 0
            zh_only = "".join(re.findall(r"[\u4e00-\u9fff]", s_norm))
            for i in range(len(zh_only) - 1):
                if zh_only[i : i + 2] in tr_norm:
                    bigram_hits += 1
            score += bigram_hits * 8 + overlap * 2

        # 2. 具体上下文与惯用搭配线索（仅限定在目标词自身，不污染同句其他单词）
        if is_kimi_dialogue:
            if s_norm in ("你", "妳") or "you" in s_low or "二人称" in s_norm:
                score += 12
            elif any(k in s_norm for k in ("统治者", "天皇", "君主", "领主", "卵黄", "卵黄", "妓女")):
                score -= 10
        if target_surface == "君主":
            if s_norm == "君主" or any(k in s_norm for k in ("统治者", "monarch", "ruler", "sovereign")):
                score += 10
            elif "君主国" in s_norm or "monarchy" in s_low:
                score -= 10
        if "さすがに" in (target_surface or "") or target_surface == "さすが":
            if any(k in s_norm for k in ("毕竟", "的确", "果然", "不愧", "还是")) or any(
                k in s_low for k in ("expect", "naturally", "indeed", "after all")
            ):
                score += 9
            elif "即使" in s_norm and "毕竟" not in s_norm:
                score -= 4
        if "腰を折" in (target_surface or "") or (
            target_surface and ("折" in target_surface or target_surface == "腰") and "腰を折" in (raw_sentence or "")
        ):
            if has_bow_clue:
                if any(k in s_low for k in ("bend", "waist", "弯腰", "鞠躬")):
                    score += 12
                elif any(k in s_low for k in ("interrupt", "interfere", "打断")):
                    score -= 8
            elif has_speech_clue:
                if any(k in s_low for k in ("interrupt", "interfere", "butt in", "打断")):
                    score += 12
                elif any(k in s_low for k in ("bend", "waist", "弯腰")):
                    score -= 8
        if has_gradual and any(k in s_norm for k in ("强烈", "加剧", "越发", "变得", "越来越", "剧烈", "加深", "增强")):
            score += 7
        if has_wo_before and any(k in s_norm for k in ("募集", "招募", "征集", "使", "让", "把")):
            score += 5
        elif not has_wo_before and raw_sentence and any(k in s_norm for k in ("募集", "招募", "征集")):
            score -= 3
        if has_greeting and any(k in s_norm for k in ("关照", "指教", "拜托", "照顾", "请多")):
            score += 8

        # 2B. 依格助词（を→他动 / が→自动）对词典结构化 POS 标签加权排序
        if sense_pos_map and pos_pref:
            raw_pos = (sense_pos_map.get(sense) or "").lower()
            if raw_pos:
                is_vt = "vt" in raw_pos or "他" in raw_pos
                is_vi = "vi" in raw_pos or "自" in raw_pos
                if pos_pref == "vt":
                    if is_vt and not is_vi:
                        score += 6
                    elif is_vi and not is_vt:
                        score -= 3
                elif pos_pref == "vi":
                    if is_vi and not is_vt:
                        score += 6
                    elif is_vt and not is_vi:
                        score -= 3

        # 3. 保护 1 字核心词（如「你」「狗」），只略微偏好 1~24 字精简核心义项
        if 1 <= len(sense) <= 24:
            score += 1

        return (-score, idx)

    ranked = sorted(enumerate(senses), key=_score)
    return [s for _, s in ranked]


def is_otherwise_clause(sentence: str, start: int) -> bool:
    """只把有独立分句线索的「じゃないと」解成转折，保留否定句与引用的原本分析。"""
    phrase = "じゃないと"
    if not sentence.startswith(phrase, start):
        return False
    before = sentence[:start].rstrip()
    after = sentence[start + len(phrase):].lstrip()
    if before and not before.endswith(("てろ", "でろ", "しろ", "なさい", "。", "！", "!", "」")):
        return False
    return bool(re.match(r"[^。、！？!?」』\s]", after) and
                not re.match(r"(?:思|言|感じ|考え|いう|い[うっ]|いけな|ならな)", after))


def analyze_lookup_context(
    token: "Token",
    sentence: str,
    translation: str = "",
    tokens: tuple["Token", ...] | list["Token"] = (),
) -> tuple[str, str, str, str]:
    """完整语境查词分析：返回 (本句义, 语境依据徽章, 本句用法解说, 同词异境／体貌对照)。"""
    from galgame_anki.core.dictionary import normalize_zh_tw

    match = token.lookup
    by_lang = match.senses_by_language(max_per_lang=6, convert_sc=True) if match else {"zh": [], "ja": [], "en": []}
    zh_items = by_lang["zh"]
    en_items = by_lang["en"]
    active_items = zh_items if zh_items else en_items
    zh_senses = [s.text for s in zh_items]
    senses = [s.text for s in active_items]
    pos_map = {s.text: s.pos for s in active_items if s.pos}
    ranked = rank_senses_by_context(
        senses,
        translation,
        sentence,
        token.surface,
        token_start=token.start,
        sense_pos_map=pos_map,
    )
    meaning = ranked[0] if ranked else ""
    reasons = match.reasons if match else ()
    lemma = token.lemma
    before = sentence[:token.start].rstrip()
    after = sentence[token.end:].lstrip()

    if lemma == "壊れる":
        subject = re.search(
            r"(?<![一-龯])(地球|世界|惑星|機械|装置|テレビ|スマホ|パソコン|冷蔵庫|計画|予定|交渉|関係|コップ|グラス|皿|花瓶)\s*[がは]$",
            before,
        )
        if subject:
            noun = subject[1]
            if noun in ("地球", "世界", "惑星"):
                if token.surface.endswith("たら") and "なかっ" not in token.surface:
                    return (
                        f"如果{('行星' if noun == '惑星' else noun)}毁了……",
                        f"主语搭配「{noun}が＋壊れる」＋假設たら",
                        "「〜たら」先提出假设，后半句才会交代结果。",
                        "同词异境：機械が壊れる（故障）｜計画が壊れる（告吹）｜グラスが壊れる（破碎）",
                    )
                meaning = "毁坏、毁灭"
            elif noun in ("机械", "装置", "テレビ", "スマホ", "パソコン", "冷蔵库"):
                meaning = "故障"
            elif noun in ("计画", "予定", "交渉", "関系"):
                meaning = "破裂" if noun in ("交渉", "関系") else "告吹"
            else:
                meaning = "破碎"
        elif not meaning:
            meaning = "损坏"
    if token.surface == "さすがに" and re.match(r"(?:それは|これは|もう)?\s*(?:無理|むり|難し|厳し)", after):
        return (
            "实在",
            "副词搭配「さすがに＋無理／難しい」",
            "这里是说情况已超过能应付的程度。例句可理解成「这实在办不到」。",
            "同词异境：さすがプロだ（不愧是专业的）vs さすがに无理（这实在办不到）",
        )
    if token.surface == "じゃないと" and is_otherwise_clause(sentence, token.start):
        return (
            "要不然……",
            "分句条件接续「じゃないと」",
            "前面交代一件事 → じゃないと → 后面说明不照做的后果。",
            "",
        )
    if token.surface == "とか" and token.is_function_word:
        left = re.search(r"([ァ-ヶー]+)$", before)
        if left:
            return (
                f"像「{left[1]}」之类的",
                f"举例助词「{left[1]}＋とか」",
                f"{left[1]} ＋ とか → 把「{left[1]}」当作其中一个例子。",
                "",
            )
    if lemma in ("気を遣う", "気を使う"):
        pm = _PERSON_NI_RE.search(before)
        if pm:
            person = pm.group(1)
            base_idiom = f"顾虑{person}／留意{person}的感受"
            note = f"{person}に ＋ {lemma} → 在意「{person}」的想法、处处留意对方感受。"
        else:
            base_idiom = "顾虑、留意对方的感受、费心"
            note = f"惯用语「{lemma}」→ 把心思放在对方身上、顾虑对方感受。"
        if reasons and token.surface != lemma:
            return f"{base_idiom}（{' → '.join(reasons)}）", f"惯用搭配「{lemma}」", note, ""
        return base_idiom, f"惯用搭配「{lemma}」", note, ""
    if lemma in ("話の腰を折る", "腰を折る"):
        if lemma == "腰を折る" and _BOW_CLUE_RE.search(sentence):
            return (
                format_contextual_meaning(token.surface, lemma, "弯腰（鞠躬致意）", reasons),
                "搭配「深々／礼」实义鞠躬",
                "搭配「深々／礼」等词时指实际弯下腰鞠躬，而非打断说话。",
                "同词异境：話の腰を折る（打断话头）vs 深々と腰を折る（深深鞠躬）",
            )
        if lemma == "話の腰を折る" or _SPEECH_CLUE_RE.search(sentence):
            return (
                format_contextual_meaning(token.surface, lemma, "打断话头、插话打断", reasons),
                "惯用搭配「（話の）腰を折る」",
                "惯用语「（話の）腰を折る」→ 中途打断对方正在说的话或兴致。",
                "同词异境：話の腰を折る（打断话头）vs 深々と腰を折る（深深鞠躬）",
            )
    if token.surface.endswith(("てろ", "でろ")) and token.surface != lemma and token.verb_type:
        return (
            meaning,
            "口语省音「〜ていろ → 〜てろ」",
            "「いろ」是「いる」的命令形，口语中省掉「い」。说话者强硬地要求对方继续这个动作或保持这个状态。",
            "",
        )
    if lemma in ("息を殺す", "声を殺す", "足音を殺す"):
        gloss_map = {"息を殺す": "屏住呼吸", "声を殺す": "压低声音", "足音を殺す": "放轻脚步"}
        return (
            f"{lemma}（{gloss_map[lemma]}）",
            f"惯用搭配「{lemma}」",
            f"惯用表达「{lemma}」指{gloss_map[lemma]}，并非字面的『杀害』。",
            "",
        )

    # 四层离线语境消歧引擎（搭配词 → 复合／补助动词 → 瞬间动词＋ている → 形式名词）
    ctx_res = resolve_token_context(token, sentence, tokens=tokens, base_meaning=meaning)
    if ctx_res is not None:
        resolved_meaning = ctx_res.meaning
        if ctx_res.apply_inflection and reasons and token.surface != lemma:
            resolved_meaning = format_contextual_meaning(token.surface, lemma, resolved_meaning, reasons)
        elif lemma == "殺す" and before.endswith(("息を", "声を", "足音を")):
            obj = before[-2] if before.endswith(("息を", "声を")) else "足音"
            resolved_meaning = f"{obj}を殺す（{ctx_res.meaning}）"
        return normalize_zh_tw(resolved_meaning), ctx_res.basis, ctx_res.usage_note, ctx_res.contrast

    if token.is_te_form or (token.surface.endswith(("て", "で")) and "て形" in reasons):
        if after.startswith(("ください", "下さい", "ちょうだい")) or re.match(r"くれ(?:[よね]?[。！？!?…」』]|$)", after):
            role = "后接请求表达，说话者请对方做这个动作。"
            basis = "て形＋请求表达"
        elif after.startswith(("ほしい", "欲しい")):
            role = "接「ほしい」，表示希望别人做这个动作。"
            basis = "て形＋ほしい（希望对方做）"
        elif after.startswith("も"):
            role = "接「も」，表示即使做了这件事，后面的情况仍然成立。"
            basis = "て形＋も（让步条件）"
        elif after.startswith(("くれた", "くれる")):
            role = "接「くれる」，说话者把动作看成别人为自己或己方做的事。"
            basis = "て形＋くれる（授受内外视点）"
        elif after.startswith("から"):
            role = "接「から」，表示先完成这个动作，再进行后面的事。"
            basis = "て形＋から（先后顺序）"
        elif after.startswith(("いる", "いた", "います")):
            role = "接「いる」，可表示动作持续或结果状态。"
            basis = "て形＋いる（持续／状态）"
        elif not after.strip("。！？!?…」』 \t") or re.fullmatch(r"[よね]+[。！？!?…」』]*", after):
            role = "停在句尾的て形，可能是在请求对方，也可能是话还没说完。"
            basis = "句尾て形（请求或省略后半）"
        else:
            role = "连到后面的叙述；可表示先后动作，或说明后一动作如何进行。"
            basis = "て形连接后续动作"
        rule = "五段动词，す → して" if lemma.endswith("す") and token.surface == lemma[:-1] + "して" else "て形"
        return meaning, basis, f"{lemma} → {token.surface}（{rule}）\n{role}", ""

    basis_hint = ""
    if pos_map and ranked and ranked[0] != (senses[0] if senses else ""):
        pref = infer_syntactic_pos_preference(before[-14:], after[:12])
        if pref == "vt":
            basis_hint = "格助词「を」→ 优先他动词义项"
        elif pref == "vi":
            basis_hint = "格助词「が」→ 优先自动词义项"
        elif translation:
            basis_hint = "对齐本句语境重排义项"

    meaning = format_contextual_meaning(token.surface, lemma, meaning, reasons)
    if meaning and zh_senses:
        meaning = normalize_zh_tw(meaning)
    return meaning, basis_hint, "", ""


def explain_lookup_in_sentence(
    token: "Token",
    sentence: str,
    translation: str = "",
    tokens: tuple["Token", ...] | list["Token"] = (),
) -> tuple[str, str]:
    """将所选词或语块的义项与可从原句判断的用法分开，优先台湾正体并保留句尾省略的歧义。"""
    meaning, _basis, usage_note, contrast = analyze_lookup_context(
        token, sentence, translation, tokens=tokens
    )
    if usage_note and contrast:
        return meaning, f"{usage_note}\n{contrast}"
    return meaning, usage_note or contrast
