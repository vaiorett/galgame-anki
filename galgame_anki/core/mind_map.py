"""日语底层逻辑思维导图核心引擎：将 6 阶 26 关、跨分支因果依赖、173 条 N5→N1 句型、
96 节日本官方课程、37 份离线速查主题与实时台词全部编织成统一的可交互知识图谱。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from galgame_anki.core.context_disambiguator import resolve_token_context
from galgame_anki.core.japanese_reference import reference_topics
from galgame_anki.core.study_map import (
    ALL_STAGE_CONCEPT_KEYS,
    AMBER_STAGES,
    COMPOUNDS,
    CONCEPTS,
    COURSE_FOR_CONCEPT,
    FORM_TOPICS,
    PAIRS,
    focus_for,
    next_recommended_concept,
    stage_for_concept,
)
from galgame_anki.core.study_steps import REQUIRES
from galgame_anki.core.tokenizer import TokenizedSentence
from galgame_anki.core.verb_lesson import lesson_for_token

if TYPE_CHECKING:
    from galgame_anki.core.grammar_engine import OfflineGrammarEngine
    from galgame_anki.core.learning_progress import LearningProgressStore
    from galgame_anki.core.sentence_store import SentenceRecord


_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# 简短、适合画在思维导图卡片里的节点标题（保留精确原意，不换行撑爆卡片）
SHORT_NODE_TITLES: dict[str, str] = {
    "kana_rows": "五十音行段规律",
    "kana_voicing": "清浊音・促音・长音",
    "pitch_accent": "高低音调直觉",
    "skeleton_mod": "主要部 vs 修饰部",
    "roles": "谁对什么做什么",
    "condition": "把前句当作条件",
    "trend": "变化往哪里发展",
    "particle_wa_ga": "は（主题）vs が（焦点）",
    "particle_space": "を・に・で 空间方向",
    "adj_modifier": "い／な形容词修饰",
    "form": "语干不变・系统换尾",
    "negative": "否定与过去叠层",
    "ability": "可能形：没做 vs 没能",
    "connect": "て形连接与补助动词",
    "completion": "彻底做完（てしまう）",
    "prepare": "事先准备（ておく）",
    "pair": "自动词 vs 他动词",
    "state": "ている：进行 vs 状态",
    "perspective_dir": "てくる／ていく 方向",
    "giving_receiving": "授受内外视点",
    "word": "词典原形与语境选义",
    "stance": "口语缩音与句尾态度",
    "register": "亲疏度与敬语层级",
    "compound": "复合词右核心拆解",
    "feelings": "愿望・推测与情感表达",
    "idiom": "固定搭配与惯用语块",
}

# 6 大阶段的语义分支配色键（由 UI 主题映射到护眼浅色/深色低饱和色板）
STAGE_COLOR_KEY: dict[str, str] = {
    "stage_0_kana": "stage0",
    "stage_1_skeleton": "stage1",
    "stage_2_particles": "stage2",
    "stage_3_verbs": "stage3",
    "stage_4_viewpoint": "stage4",
    "stage_5_immersion": "stage5",
}

# 跨分支 / 因果依赖连线的精简标签（直接绘制在激活的贝塞尔曲线中点徽章上）
CAUSAL_EDGE_LABELS: dict[tuple[str, str], str] = {
    ("kana_rows", "form"): "行段→五段活用",
    ("word", "skeleton_mod"): "词类→句子骨架",
    ("word", "form"): "原形→词尾变形",
    ("word", "pair"): "同根→自他成对",
    ("roles", "particle_wa_ga"): "主宾→主题/焦点",
    ("roles", "condition"): "双句→前提条件",
    ("roles", "pair"): "が/を→事件视角",
    ("roles", "stance"): "结论→句尾语气",
    ("skeleton_mod", "adj_modifier"): "修饰部前置",
    ("particle_space", "pair"): "空间施力→自他",
    ("form", "condition"): "た形＋ら",
    ("form", "trend"): "原形＋一方だ",
    ("connect", "state"): "て形＋いる",
    ("connect", "perspective_dir"): "て形＋くる/いく",
    ("pair", "state"): "瞬间词→结果状态",
    ("state", "stance"): "口语缩音 〜てる",
    ("giving_receiving", "register"): "内外视点→敬语",
}

# 思维导图空间布局（1620 × 1040 逻辑画布，中心辐射 + 右侧两级因果子树，零重叠）
ROOT_POS: tuple[float, float] = (770.0, 520.0)

STAGE_POS: dict[str, tuple[float, float]] = {
    "stage_0_kana": (475.0, 195.0),
    "stage_1_skeleton": (475.0, 520.0),
    "stage_2_particles": (475.0, 865.0),
    "stage_3_verbs": (1065.0, 195.0),
    "stage_4_viewpoint": (1065.0, 520.0),
    "stage_5_immersion": (1065.0, 855.0),
}

# 每个概念节点在画布上的 (x, y) 中心坐标与结构树父节点
CONCEPT_LAYOUT: dict[str, tuple[float, float, str]] = {
    # 左侧 Stage 0（从上到下）
    "kana_rows": (185.0, 105.0, "stage_0_kana"),
    "kana_voicing": (185.0, 195.0, "stage_0_kana"),
    "pitch_accent": (185.0, 285.0, "stage_0_kana"),
    # 左侧 Stage 1
    "skeleton_mod": (185.0, 395.0, "stage_1_skeleton"),
    "roles": (185.0, 478.0, "stage_1_skeleton"),
    "condition": (185.0, 562.0, "stage_1_skeleton"),
    "trend": (185.0, 645.0, "stage_1_skeleton"),
    # 左侧 Stage 2
    "particle_wa_ga": (185.0, 775.0, "stage_2_particles"),
    "particle_space": (185.0, 865.0, "stage_2_particles"),
    "adj_modifier": (185.0, 955.0, "stage_2_particles"),
    # 右侧 Stage 3（两级因果子树：form → negative/ability，connect → completion/prepare）
    "form": (1325.0, 130.0, "stage_3_verbs"),
    "negative": (1585.0, 88.0, "form"),
    "ability": (1585.0, 168.0, "form"),
    "connect": (1325.0, 270.0, "stage_3_verbs"),
    "completion": (1585.0, 248.0, "connect"),
    "prepare": (1585.0, 328.0, "connect"),
    # 右侧 Stage 4（两级因果子树：pair → state，perspective_dir → giving_receiving）
    "pair": (1325.0, 465.0, "stage_4_viewpoint"),
    "state": (1585.0, 465.0, "pair"),
    "perspective_dir": (1325.0, 580.0, "stage_4_viewpoint"),
    "giving_receiving": (1585.0, 580.0, "perspective_dir"),
    # 右侧 Stage 5（两级因果子树：word → register/compound/feelings/idiom，stance 独立主干）
    "word": (1325.0, 800.0, "stage_5_immersion"),
    "stance": (1325.0, 935.0, "stage_5_immersion"),
    "register": (1585.0, 725.0, "word"),
    "compound": (1585.0, 805.0, "word"),
    "feelings": (1585.0, 885.0, "word"),
    "idiom": (1585.0, 965.0, "word"),
}


@dataclass(frozen=True)
class OfficialLessonRef:
    lesson_id: str
    volume: str
    title: str
    jp: str
    translation: str
    explanation: str
    concept: str
    url: str


@dataclass(frozen=True)
class PatternRef:
    pattern_id: str
    level: str
    category: str
    name: str
    formula: str
    meaning: str
    example: str


@dataclass(frozen=True)
class MindMapNode:
    node_id: str
    kind: str  # "root" | "stage" | "concept"
    title: str
    full_title: str
    subtitle: str
    stage_id: str
    stage_order: int
    color_key: str
    x: float
    y: float
    status: str  # "root" | "done" | "current" | "started" | "todo"
    pattern_count: int = 0
    course_count: int = 0
    ref_count: int = 0
    example_count: int = 0
    side: str = "center"  # "center" | "left" | "right"


@dataclass(frozen=True)
class MindMapEdge:
    source: str
    target: str
    kind: str  # "tree" | "causal"
    label: str = ""
    reason: str = ""
    cross_branch: bool = False


@dataclass(frozen=True)
class SpotlightStep:
    order: int
    concept_key: str
    title: str
    surface_hit: str
    reason: str


@dataclass(frozen=True)
class SentenceSpotlight:
    sentence: str
    steps: tuple[SpotlightStep, ...]
    concept_order: dict[str, int]
    primary_concept: str


@dataclass(frozen=True)
class NodeLogicalProfile:
    concept_key: str
    stage_order: int
    stage_title: str
    title: str
    rule: str
    first: str
    first_zh: str
    second: str
    second_zh: str
    contrast: str
    completed: bool
    prerequisites: tuple[tuple[str, str, str], ...]  # (key, short_title, reason)
    unlocks: tuple[tuple[str, str, str], ...]  # (key, short_title, reason)
    patterns: tuple[PatternRef, ...]
    courses: tuple[OfficialLessonRef, ...]
    ref_topics: tuple[tuple[str, str, str], ...]  # (key, group, title)
    saved_examples: tuple[str, ...]


@dataclass(frozen=True)
class MindMapGraph:
    nodes: dict[str, MindMapNode]
    edges: tuple[MindMapEdge, ...]
    prereq_map: dict[str, tuple[tuple[str, str], ...]]
    unlock_map: dict[str, tuple[tuple[str, str], ...]]
    recommended_key: str
    done_count: int
    total_concepts: int
    total_patterns: int
    total_courses: int


# ---------------------------------------------------------------------------
# 1. 官方 96 课映射（official_lessons.json）
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _load_all_official_lessons() -> tuple[OfficialLessonRef, ...]:
    path = _DATA_DIR / "official_lessons.json"
    if not path.exists():
        return ()
    data = json.loads(path.read_text(encoding="utf-8"))
    out: list[OfficialLessonRef] = []
    for vol in data:
        vol_name = str(vol.get("volume", ""))
        for idx, item in enumerate(vol.get("lessons", []), 1):
            lesson_id = str(item.get("id") or f"{vol_name}-{idx:02d}")
            out.append(
                OfficialLessonRef(
                    lesson_id=lesson_id,
                    volume=vol_name,
                    title=str(item.get("title", "")),
                    jp=str(item.get("example") or item.get("jp") or ""),
                    translation=str(item.get("translation", "")),
                    explanation=str(item.get("explanation", "")),
                    concept=str(item.get("concept", "")),
                    url=str(item.get("url", "")),
                )
            )
    return tuple(out)


def official_lessons_for_concept(concept_key: str) -> tuple[OfficialLessonRef, ...]:
    """返回关联到指定概念节点的全部日本官方课程（保证 96 课全收录且 26 节点均有课程入口）。"""
    all_lessons = _load_all_official_lessons()
    by_id = {ls.lesson_id: ls for ls in all_lessons}
    direct = [ls for ls in all_lessons if ls.concept == concept_key]
    seen = {ls.lesson_id for ls in direct}

    # 为 11 个新增底层节点补充其官方对应入门课，避免出现“0 课”空抽屉
    fallback_id = COURSE_FOR_CONCEPT.get(concept_key, "")
    if fallback_id and fallback_id in by_id and fallback_id not in seen:
        direct.append(by_id[fallback_id])
        seen.add(fallback_id)
    return tuple(direct)


# ---------------------------------------------------------------------------
# 2. 173 条 N5→N1 句型蓝图映射（100% 全覆盖，每条句型必有主归属节点）
# ---------------------------------------------------------------------------

# 按语义精确匹配优先规则（顺序即优先级）
_PATTERN_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("giving_receiving", re.compile(r"てあげる|てくれる|てもらう|ていただく|てくださる|てやる|授受")),
    ("perspective_dir", re.compile(r"てくる|ていく|てきた|ていった")),
    ("completion", re.compile(r"てしまう|ちゃう|じゃう|てしまった|ちゃった|じゃった|きれる|きる|抜く|ぬく")),
    ("prepare", re.compile(r"ておく|とく|どく|てある")),
    ("state", re.compile(r"ている|てる|ていた|てた|たまま|つつある|っぱなし|かけ|ところだ|ばかりだ")),
    ("ability", re.compile(r"可能形|ことができる|得る|うる|える|かねる|にくい|やすい|ざるを得ない|わけにはいかない|ようがない")),
    ("register", re.compile(r"敬語|敬语|お〜になる|お〜する|させていただ|〜ます|でございます|いらっしゃる|おっしゃる|くださる")),
    ("roles", re.compile(r"受身|被动|使役|にとって|に対して|について|として|によって|をめぐって|をもとに|にかわって|を通じて|を通して|をはじめ")),
    ("trend", re.compile(r"一方だ|につれて|にしたがって|とともに|すぎる|がち|気味|っぽい|だらけ|ようになる|ことになる|次第|ばかり|にかけて|につけ|に伴って")),
    ("condition", re.compile(r"たら|だら|〜ば|なら|〜と（|ても|たとしても|ない限り|さえ|から|ので|のに|けど|けれど|ために|せいで|おかげで|ものの|わりに|くせに|にもかかわらず|ものの|たとえ|としたら|とすれば|ものなら|ばこそ|からには|以上は|上は|うえで|だけに|ばかりに|どころか|反面|一方で|ながら（")),
    ("connect", re.compile(r"てください|ないでください|てもいい|てはいけない|てから|てみる|てほしい|てばかり|てこそ|てはじめて|てたまらない|てしょうがない|てならない|てしかたがない|てすまない|て以来|てでも|てまで|ては|てからでないと")),
    ("negative", re.compile(r"〜ない|ずに|ないで|わけではない|わけがない|はずがない|ことはない|どころではない|しか〜ない|まい|〜ぬ|とは限らない|っこない|わけには|どころじゃない|までもない|ほかない|しかない|ずにはいられない|ないではいられない|ことなく|なしに")),
    ("stance", re.compile(r"のだ|んだ|のか|〜って|ってば|ったら|じゃないか|じゃん|っけ|もん|なんて|なんか|かな|かしら|ちゃダメ|じゃいけない|でしょう|だろう|かもしれない|かも|に違いない|みたいだ|らしい|そうだ|ようだ|はずだ|わけだ|に決まっている|にちがいない|というものだ|ものだ|ことだ|じゃない|わけ|っけ|ぞ|ぜ|わよ|さ（")),
    ("feelings", re.compile(r"たい|ほしい|つもり|ほうがいい|なければならない|なくては|べきだ|ようとする|ことにする|ことにしている|ようにする|てほしい|たがる|気がする|思い|感情|願望|愿望|义务|義務")),
    ("skeleton_mod", re.compile(r"こと / 〜の|名词化|名詞化|という|っていう|と思う|と言う|より.*ほうが|で一番|ほど|くらい|ぐらい|だけ|のみ|こそ|さえ|すら|しか|ばかり")),
    ("adj_modifier", re.compile(r"くなる|にする|になる|っぽい|らしい|みたい|さ（|み（")),
)

# 8 大领域兜底归属（保证 173/173 条零遗漏）
_DOMAIN_FALLBACK_CONCEPT: dict[str, str] = {
    "句型骨架与助词": "skeleton_mod",
    "时间・动作・状态": "form",
    "授受・语态・敬语": "roles",
    "因果・条件・逆接": "condition",
    "愿望・义务・许可・尝试": "feelings",
    "推测・传闻・判断・比喻": "stance",
    "程度・限定・趋势・立场": "trend",
    "口语缩略与语气": "stance",
}


def primary_concept_for_pattern(pat: dict[str, Any] | PatternRef) -> str:
    """将单条 N5→N1 句型映射到最核心的 Amber 逻辑概念节点。"""
    if isinstance(pat, PatternRef):
        blob = f"{pat.name} {pat.formula} {pat.meaning}"
        cat = pat.category
    else:
        blob = f"{pat.get('name', '')} {pat.get('formula', '')} {pat.get('meaning', '')}"
        cat = str(pat.get("category", ""))
    for concept_key, rx in _PATTERN_RULES:
        if rx.search(blob):
            return concept_key
    return _DOMAIN_FALLBACK_CONCEPT.get(cat, "form")


def _to_pattern_ref(pat: dict[str, Any]) -> PatternRef:
    return PatternRef(
        pattern_id=str(pat.get("id", "")),
        level=str(pat.get("level", "")),
        category=str(pat.get("category", "")),
        name=str(pat.get("name", "")),
        formula=str(pat.get("formula", "")),
        meaning=str(pat.get("meaning", "")),
        example=str(pat.get("example", "")),
    )


_PATTERN_INDEX_CACHE: WeakKeyDictionary[object, dict[str, tuple[PatternRef, ...]]] = WeakKeyDictionary()
_REF_TOPIC_INDEX_CACHE: WeakKeyDictionary[object, dict[str, tuple[tuple[str, str, str], ...]]] = WeakKeyDictionary()
_REF_TOPIC_INDEX_NONE: dict[str, tuple[tuple[str, str, str], ...]] | None = None


def build_pattern_concept_index(grammar: OfflineGrammarEngine | None) -> dict[str, tuple[PatternRef, ...]]:
    """一次性将语法蓝图中的全部 173 条句型索引到 26 个思维导图节点（按 grammar 实例缓存）。"""
    if grammar is None:
        return {k: () for k in CONCEPTS}
    cached = _PATTERN_INDEX_CACHE.get(grammar)
    if cached is not None:
        return cached
    buckets: dict[str, list[PatternRef]] = {k: [] for k in CONCEPTS}
    for pat in grammar.patterns:
        key = primary_concept_for_pattern(pat)
        if key not in buckets:
            key = "form"
        buckets[key].append(_to_pattern_ref(pat))
    result = {k: tuple(v) for k, v in buckets.items()}
    try:
        _PATTERN_INDEX_CACHE[grammar] = result
    except TypeError:
        pass
    return result


def patterns_for_concept(concept_key: str, grammar: OfflineGrammarEngine | None) -> tuple[PatternRef, ...]:
    """获取关联到某一思维导图概念节点的全部 N5→N1 句型。"""
    return build_pattern_concept_index(grammar).get(concept_key, ())


# ---------------------------------------------------------------------------
# 3. 37 份离线速查主题映射（reference_topics.json + 内置核心主题）
# ---------------------------------------------------------------------------

_REF_TOPIC_TO_CONCEPT: dict[str, str] = {
    "kana": "kana_rows",
    "first-godan": "kana_rows",
    "voicing": "kana_voicing",
    "kana-combinations": "kana_voicing",
    "mora": "pitch_accent",
    "clause": "skeleton_mod",
    "discourse": "skeleton_mod",
    "first-sentence": "roles",
    "nominal": "roles",
    "pointing": "roles",
    "conditions": "condition",
    "connectors": "condition",
    "comparison": "trend",
    "exist": "particle_space",
    "travel": "particle_space",
    "adj": "adj_modifier",
    "first-verb": "form",
    "first-ichidan": "form",
    "first-irregular": "form",
    "perspective": "giving_receiving",
    "social": "register",
    "writing": "register",
    "dialogue": "stance",
    "listening": "stance",
    "modality": "stance",
    "repair": "stance",
    "intent": "feelings",
    "body": "feelings",
    "kanji": "compound",
    "soundwords": "idiom",
    "family": "word",
    "school": "word",
    "food": "word",
    "home": "word",
    "nature": "word",
    "relative": "word",
    "seasons": "word",
    "measure": "word",
    "fractions": "word",
    "order": "word",
    "counter-more": "word",
    "galanki-quickstart": "skeleton_mod",
}


def _build_ref_topic_concept_index(grammar: OfflineGrammarEngine | None) -> dict[str, tuple[tuple[str, str, str], ...]]:
    global _REF_TOPIC_INDEX_NONE
    if grammar is None:
        if _REF_TOPIC_INDEX_NONE is not None:
            return _REF_TOPIC_INDEX_NONE
    else:
        cached = _REF_TOPIC_INDEX_CACHE.get(grammar)
        if cached is not None:
            return cached
    buckets: dict[str, list[tuple[str, str, str]]] = {}
    for t in reference_topics(grammar):
        item = (t.key, t.group, t.title)
        target = _REF_TOPIC_TO_CONCEPT.get(t.key)
        if target:
            buckets.setdefault(target, []).append(item)
        if t.key in ("first-sentence", "discourse") and target != "particle_wa_ga":
            buckets.setdefault("particle_wa_ga", []).append(item)
    result = {k: tuple(v) for k, v in buckets.items()}
    if grammar is None:
        _REF_TOPIC_INDEX_NONE = result
    else:
        try:
            _REF_TOPIC_INDEX_CACHE[grammar] = result
        except TypeError:
            pass
    return result


def ref_topics_for_concept(concept_key: str, grammar: OfflineGrammarEngine | None = None) -> tuple[tuple[str, str, str], ...]:
    """返回归属到指定概念节点的离线速查主题列表 (key, group, title)。"""
    return _build_ref_topic_concept_index(grammar).get(concept_key, ())


# ---------------------------------------------------------------------------
# 4. 因果图谱组装（前置依赖 + 后置解锁 + 全部统计计数）
# ---------------------------------------------------------------------------


def build_mind_map_graph(
    *,
    completed: set[str] | None = None,
    grammar: OfflineGrammarEngine | None = None,
    progress_store: LearningProgressStore | None = None,
) -> MindMapGraph:
    """构建完整的逻辑思维导图数据模型（含坐标、状态、结构树边、跨分支因果边与统计数）。"""
    done_set = {k for k in (completed or set()) if k in CONCEPTS}
    rec_key = next_recommended_concept(done_set)
    pat_index = build_pattern_concept_index(grammar)
    ref_index = _build_ref_topic_concept_index(grammar)
    all_lessons = _load_all_official_lessons()

    # 统计每个概念已积累的实战台词例句数（按 concept_key 近似关联）
    saved_by_concept: dict[str, int] = {}
    if progress_store is not None:
        try:
            recent = progress_store.recent_sentences(limit=80)
        except Exception:
            recent = []
        for s in recent:
            for ck in _quick_sentence_concepts(s):
                saved_by_concept[ck] = saved_by_concept.get(ck, 0) + 1

    # 1. 构建前置/后置依赖邻接表
    prereq_map: dict[str, tuple[tuple[str, str], ...]] = {}
    unlock_lists: dict[str, list[tuple[str, str]]] = {k: [] for k in CONCEPTS}
    for k in CONCEPTS:
        reqs = tuple((p, reason) for p, reason in REQUIRES.get(k, ()) if p in CONCEPTS)
        prereq_map[k] = reqs
        for p, reason in reqs:
            unlock_lists[p].append((k, reason))
    unlock_map = {k: tuple(v) for k, v in unlock_lists.items()}

    # 2. 构建全部节点
    nodes: dict[str, MindMapNode] = {}
    total_patterns = len(grammar.patterns) if grammar is not None else 0
    total_courses = len(all_lessons)

    nodes["root"] = MindMapNode(
        node_id="root",
        kind="root",
        title="日语底层逻辑总图",
        full_title="Amber.L 日语底层逻辑思维导图",
        subtitle=f"{len(done_set)}/{len(CONCEPTS)} 关 · {total_patterns} 句型 · {total_courses} 官方课",
        stage_id="",
        stage_order=-1,
        color_key="root",
        x=ROOT_POS[0],
        y=ROOT_POS[1],
        status="root",
        pattern_count=total_patterns,
        course_count=total_courses,
        side="center",
    )

    for st in AMBER_STAGES:
        sx, sy = STAGE_POS[st.stage_id]
        st_done = sum(1 for k in st.concept_keys if k in done_set)
        st_total = len(st.concept_keys)
        if st_done >= st_total:
            st_status = "done"
        elif rec_key in st.concept_keys:
            st_status = "current"
        elif st_done > 0:
            st_status = "started"
        else:
            st_status = "todo"
        side = "left" if st.order <= 2 else "right"
        st_pat_cnt = sum(len(pat_index.get(k, ())) for k in st.concept_keys)
        nodes[st.stage_id] = MindMapNode(
            node_id=st.stage_id,
            kind="stage",
            title=f"Stage {st.order} · {st.short_title}",
            full_title=st.full_title,
            subtitle=f"{st_done}/{st_total} 关 · {st_pat_cnt} 句型",
            stage_id=st.stage_id,
            stage_order=st.order,
            color_key=STAGE_COLOR_KEY[st.stage_id],
            x=sx,
            y=sy,
            status=st_status,
            pattern_count=st_pat_cnt,
            side=side,
        )

    for key in ALL_STAGE_CONCEPT_KEYS:
        item = CONCEPTS[key]
        st = stage_for_concept(key)
        assert st is not None
        cx, cy, _tree_parent = CONCEPT_LAYOUT[key]
        if key in done_set:
            c_status = "done"
        elif key == rec_key:
            c_status = "current"
        else:
            c_status = "todo"
        pats = pat_index.get(key, ())
        courses = official_lessons_for_concept(key)
        refs = ref_index.get(key, ())
        ex_cnt = saved_by_concept.get(key, 0)
        meta_parts = []
        if pats:
            meta_parts.append(f"{len(pats)} 句型")
        if courses:
            meta_parts.append(f"{len(courses)} 课")
        if not meta_parts and refs:
            meta_parts.append(f"{len(refs)} 速查")
        subtitle = " · ".join(meta_parts) if meta_parts else "底层核心"
        nodes[key] = MindMapNode(
            node_id=key,
            kind="concept",
            title=SHORT_NODE_TITLES.get(key, item.title),
            full_title=item.title,
            subtitle=subtitle,
            stage_id=st.stage_id,
            stage_order=st.order,
            color_key=STAGE_COLOR_KEY[st.stage_id],
            x=cx,
            y=cy,
            status=c_status,
            pattern_count=len(pats),
            course_count=len(courses),
            ref_count=len(refs),
            example_count=ex_cnt,
            side="left" if st.order <= 2 else "right",
        )

    # 3. 构建全部边（结构树边 + 因果依赖边）
    edges: list[MindMapEdge] = []
    tree_pairs: set[tuple[str, str]] = set()
    for st in AMBER_STAGES:
        edges.append(MindMapEdge(source="root", target=st.stage_id, kind="tree"))
        tree_pairs.add(("root", st.stage_id))
    for key in ALL_STAGE_CONCEPT_KEYS:
        _cx, _cy, tree_parent = CONCEPT_LAYOUT[key]
        edges.append(MindMapEdge(source=tree_parent, target=key, kind="tree"))
        tree_pairs.add((tree_parent, key))

    for target, reqs in prereq_map.items():
        t_stage = nodes[target].stage_id
        for prereq, reason in reqs:
            p_stage = nodes[prereq].stage_id
            cross = p_stage != t_stage
            label = CAUSAL_EDGE_LABELS.get((prereq, target), "")
            edges.append(
                MindMapEdge(
                    source=prereq,
                    target=target,
                    kind="causal",
                    label=label,
                    reason=reason,
                    cross_branch=cross,
                )
            )

    return MindMapGraph(
        nodes=nodes,
        edges=tuple(edges),
        prereq_map=prereq_map,
        unlock_map=unlock_map,
        recommended_key=rec_key,
        done_count=len(done_set),
        total_concepts=len(CONCEPTS),
        total_patterns=total_patterns,
        total_courses=total_courses,
    )


def lineage_sets(graph: MindMapGraph, concept_key: str) -> tuple[set[str], set[str]]:
    """返回指定概念节点的 (全部直接+间接前置依赖集合, 全部直接+间接后置解锁集合)。"""
    if concept_key not in CONCEPTS:
        return set(), set()

    upstream: set[str] = set()
    stack = [concept_key]
    while stack:
        cur = stack.pop()
        for p, _reason in graph.prereq_map.get(cur, ()):
            if p not in upstream:
                upstream.add(p)
                stack.append(p)

    downstream: set[str] = set()
    stack = [concept_key]
    while stack:
        cur = stack.pop()
        for u, _reason in graph.unlock_map.get(cur, ()):
            if u not in downstream:
                downstream.add(u)
                stack.append(u)

    return upstream, downstream


def build_node_profile(
    concept_key: str,
    *,
    completed: set[str] | None = None,
    grammar: OfflineGrammarEngine | None = None,
    progress_store: LearningProgressStore | None = None,
    graph: MindMapGraph | None = None,
) -> NodeLogicalProfile | None:
    """组装右侧逻辑关联详情抽屉所需的全部数据。"""
    item = CONCEPTS.get(concept_key)
    st = stage_for_concept(concept_key)
    if item is None or st is None:
        return None
    done_set = completed or set()
    g = graph or build_mind_map_graph(completed=done_set, grammar=grammar, progress_store=progress_store)

    prereqs = tuple(
        (p, SHORT_NODE_TITLES.get(p, CONCEPTS[p].title), reason)
        for p, reason in g.prereq_map.get(concept_key, ())
        if p in CONCEPTS
    )
    unlocks = tuple(
        (u, SHORT_NODE_TITLES.get(u, CONCEPTS[u].title), reason)
        for u, reason in g.unlock_map.get(concept_key, ())
        if u in CONCEPTS
    )
    pats = patterns_for_concept(concept_key, grammar)
    courses = official_lessons_for_concept(concept_key)
    refs = ref_topics_for_concept(concept_key, grammar)

    saved_examples: list[str] = []
    if progress_store is not None:
        try:
            for sent in progress_store.recent_sentences(limit=60):
                if concept_key in _quick_sentence_concepts(sent):
                    saved_examples.append(sent)
                    if len(saved_examples) >= 5:
                        break
        except Exception:
            pass

    return NodeLogicalProfile(
        concept_key=concept_key,
        stage_order=st.order,
        stage_title=st.full_title,
        title=item.title,
        rule=item.rule,
        first=item.first,
        first_zh=item.first_zh,
        second=item.second,
        second_zh=item.second_zh,
        contrast=item.contrast,
        completed=concept_key in done_set,
        prerequisites=prereqs,
        unlocks=unlocks,
        patterns=pats,
        courses=courses,
        ref_topics=refs,
        saved_examples=tuple(saved_examples),
    )


# ---------------------------------------------------------------------------
# 5. 当前实战台词 → 思维导图节点实时映射（✨ 高亮当前台词模式）
# ---------------------------------------------------------------------------


def _quick_sentence_concepts(sentence: str) -> set[str]:
    """轻量级纯文本匹配（用于把已保存的历史实战台词快速归类到思维导图节点）。"""
    hits: set[str] = set()
    s = (sentence or "").strip()
    if not s:
        return hits
    if len(s) >= 10:
        hits.add("skeleton_mod")
    if any(p in s for p in ("が", "を", "に", "で")):
        hits.add("roles")
    if "は" in s or "が" in s:
        hits.add("particle_wa_ga")
    if any(p in s for p in ("に", "で", "を")):
        hits.add("particle_space")
    if re.search(r"ている|てる|ていた|てた|でいる|でる", s):
        hits.add("state")
    if re.search(r"てくる|てきた|ていく|ていった|でくる|でいく", s):
        hits.add("perspective_dir")
    if re.search(r"てくれる|てくれた|てあげる|てもらう|てもらった", s):
        hits.add("giving_receiving")
    if re.search(r"てしまう|ちゃう|じゃう|ちゃった|じゃった", s):
        hits.add("completion")
    if re.search(r"ておく|とく|どく|といて|どいて", s):
        hits.add("prepare")
    if re.search(r"たら|だら|れば|なら|けど|ので|のに|から", s):
        hits.add("condition")
    if re.search(r"一方だ|すぎる|すぎた|ようになる", s):
        hits.add("trend")
    if re.search(r"ない|なかった|ません|ずに", s):
        hits.add("negative")
    if re.search(r"んだ|んだよ|だね|だよ|かな|じゃん|ってば|もん|よね|のよ", s):
        hits.add("stance")
    if re.search(r"ます|ました|です|でした|ください|お願い", s):
        hits.add("register")
    if re.search(r"たい|たかった|ほしい|気持ち|思う|思った", s):
        hits.add("feelings")
    if re.search(r"て|で", s):
        hits.add("connect")
    return hits


def concepts_for_sentence(
    record: SentenceRecord | None,
    grammar: OfflineGrammarEngine | None = None,
) -> SentenceSpotlight:
    """将一句真实动画/Galgame 台词按 Amber 拆句顺序映射到所有命中的思维导图逻辑节点。"""
    if record is None or not (record.raw_text or "").strip():
        return SentenceSpotlight(sentence="", steps=(), concept_order={}, primary_concept="")

    sentence = record.raw_text.strip()
    tokens = list(record.tokenized.tokens) if record.tokenized else []
    found: list[tuple[str, str, str]] = []  # (concept_key, surface_hit, reason)
    seen: set[str] = set()

    def _add(key: str, surface: str, reason: str) -> None:
        if key in CONCEPTS and key not in seen:
            seen.add(key)
            found.append((key, surface, reason))

    # ① 句子骨架（长句或含核心谓语时永远先锁句尾主要部，优先抓实义动词/形容词而非句尾助动词）
    content_tokens = [t for t in tokens if t.is_content_word]
    tail_verb = ""
    for t in reversed(tokens):
        pos = t.part_of_speech or ""
        if t.verb_type or any(k in pos for k in ("動詞", "动词", "形容")) and "助動" not in pos:
            tail_verb = t.surface
            break
    if not tail_verb:
        for t in reversed(tokens):
            if t.is_content_word:
                tail_verb = t.surface
                break
    if len(sentence) >= 8 or len(content_tokens) >= 3:
        _add(
            "skeleton_mod",
            tail_verb or sentence[-4:],
            f"先跳到句尾锁定主要部「{tail_verb or sentence[-4:]}」，再回看前方修饰部。",
        )

    # ② 助词骨架与空间方向
    surfaces = [t.surface for t in tokens]
    if "は" in surfaces or "が" in surfaces:
        p_hit = "／".join(p for p in ("は", "が") if p in surfaces)
        _add("particle_wa_ga", p_hit, f"通过「{p_hit}」区分大方向主题与聚光灯焦点。")
    if any(p in surfaces for p in ("を", "に", "で")):
        sp_hit = "／".join(p for p in ("を", "に", "で") if p in surfaces)
        _add("particle_space", sp_hit, f"用空间方向理解「{sp_hit}」：受力对象、静态落点或动态舞台。")
    if any(p in surfaces for p in ("が", "を", "に")):
        _add("roles", tail_verb or "格助词", "按格助词把名词与句尾动作连接成「谁对什么做什么」。")

    # ③ 形容词修饰
    for idx, t in enumerate(tokens[:-1]):
        nxt = tokens[idx + 1]
        pos_t = t.part_of_speech or ""
        pos_n = nxt.part_of_speech or ""
        if "形容" in pos_t and ("名詞" in pos_n or "名词" in pos_n or nxt.is_content_word):
            _add("adj_modifier", f"{t.surface}{nxt.surface}", f"「{t.surface}」从前方直接修饰名词「{nxt.surface}」。")
            break
        if t.surface == "な" and idx > 0 and ("名詞" in pos_n or "名词" in pos_n or nxt.is_content_word):
            _add("adj_modifier", f"{tokens[idx - 1].surface}な{nxt.surface}", "な形容词补上连接器「な」再修饰名词。")
            break

    # ④ 动词活用、可能、否定、て形补助、自他动词与时态视点
    for t in tokens:
        if t.lemma in PAIRS:
            partner, _p = PAIRS[t.lemma]
            _add("pair", t.surface, f"「{t.lemma}」与「{partner}」构成自他动词对，区分自然发生还是人为施力。")
        lesson = lesson_for_token(t)
        if lesson is not None:
            ck = FORM_TOPICS.get(lesson.form, "form")
            _add("form", lesson.surface, f"动词「{lesson.lemma}」保留语干，词尾活用为「{lesson.surface}」。")
            if ck != "form":
                _add(ck, lesson.surface, f"「{lesson.surface}」属于「{SHORT_NODE_TITLES.get(ck, ck)}」语法层次。")
        if t.lemma in COMPOUNDS or t.surface in COMPOUNDS:
            _add("compound", t.surface, f"复合词「{t.surface}」可由右侧核心字推回整体含义。")

    # ⑤ 语境搭配 / 惯用语块
    for t in tokens:
        if not t.is_punctuation and not t.is_function_word:
            ctx = resolve_token_context(t, sentence, tokens=tokens)
            if ctx is not None:
                _add("idiom", ctx.basis or t.surface, f"{ctx.basis}在本句整体译作「{ctx.meaning}」。")
                break

    # ⑥ 语法蓝图命中映射（精准捕捉条件、趋势、授受、视点、敬语、口语语气）
    analysis = record.grammar_analysis
    if analysis is None and grammar is not None:
        tok_sent = record.tokenized or TokenizedSentence(raw=sentence, tokens=tokens)
        analysis = grammar.analyze(tok_sent)
    if analysis is not None:
        for h in analysis.grammar_hits:
            pat_obj = grammar.get_pattern_by_id(h.pattern_id) if grammar is not None else None
            ck = primary_concept_for_pattern(pat_obj) if pat_obj is not None else _DOMAIN_FALLBACK_CONCEPT.get(h.category, "form")
            _add(ck, h.matched_text or h.name, f"命中 [{h.level}] {h.name}：{h.meaning[:28]}")

    # ⑦ 正则兜底捕捉口语方向/授受/语气/条件
    if re.search(r"てくる|てきた|ていく|ていった|でくる|でいく", sentence):
        _add("perspective_dir", "〜てくる／ていく", "以说话者（我／现在）为原点判断事件朝向或远离。")
    if re.search(r"てくれる|てくれた|てあげる|てもらう|てもらった", sentence):
        _add("giving_receiving", "〜てくれる／もらう", "判断恩惠从谁流向谁（内外视点）。")
    if re.search(r"ている|てる|ていた|てた|でいる|でる", sentence):
        _add("state", "〜ている／てる", "分辨动作正在进行，还是变化后的持续结果状态。")
    if re.search(r"たら|だら|れば|なら|けど|ので|のに", sentence):
        _add("condition", "条件／转折", "前方子句作为前提条件，核心结论在后半句。")
    if re.search(r"んだ|んだよ|だよ|だね|かな|じゃん|ってば|もん|よね", sentence):
        _add("stance", "句尾口语语气", "句尾叠加说话者的解释、确认或撒娇情绪。")

    # ⑧ 确保核心谓语焦点（focus_for）一定在聚光灯结果中
    focus_tok = next(
        (t for t in reversed(tokens) if t.verb_type or "動詞" in (t.part_of_speech or "") or "动词" in (t.part_of_speech or "")),
        None,
    )
    if focus_tok is None:
        focus_tok = next((t for t in reversed(tokens) if t.is_content_word), None)
    focus = focus_for(focus_tok, tokens=tokens, sentence=sentence) if focus_tok is not None else None
    if focus is not None and focus.key in CONCEPTS:
        _add(focus.key, focus.evidence or focus.vocabulary or sentence[:8], f"本句核心语法焦点：{SHORT_NODE_TITLES.get(focus.key, focus.key)}。")

    # 最多高亮 7 个最关键节点，按 Amber 读句先后顺序编号 ①②③...
    _READING_PRIORITY = {
        "skeleton_mod": 1,
        "roles": 2,
        "particle_wa_ga": 3,
        "particle_space": 4,
        "adj_modifier": 5,
        "form": 6,
        "negative": 7,
        "ability": 8,
        "connect": 9,
        "completion": 10,
        "prepare": 11,
        "pair": 12,
        "state": 13,
        "perspective_dir": 14,
        "giving_receiving": 15,
        "condition": 16,
        "trend": 17,
        "idiom": 18,
        "compound": 19,
        "feelings": 20,
        "register": 21,
        "stance": 22,
        "word": 23,
    }
    found.sort(key=lambda item: _READING_PRIORITY.get(item[0], 50))
    found = found[:7]

    steps = tuple(
        SpotlightStep(
            order=i,
            concept_key=ck,
            title=SHORT_NODE_TITLES.get(ck, CONCEPTS[ck].title),
            surface_hit=surf,
            reason=rsn,
        )
        for i, (ck, surf, rsn) in enumerate(found, 1)
    )
    order_map = {st.concept_key: st.order for st in steps}
    primary = focus.key if (focus is not None and focus.key in order_map) else (steps[0].concept_key if steps else "")
    return SentenceSpotlight(
        sentence=sentence,
        steps=steps,
        concept_order=order_map,
        primary_concept=primary,
    )
