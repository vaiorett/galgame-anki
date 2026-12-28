"""全词类离线认知视觉原型引擎（零外部依赖、<0.2ms/词，驱动悬停联想图形绘制）。

将英文 77 万+ 词典词条、动词短语、词根词缀派生词与日语助词/核心实词统一映射至六大认知图形家族：
1. spatial    (36 种)：空间方位意象图式（含动词短语小品词继承 & 空间前缀继承）
2. force      (24 种)：动作与力学矢量简图（护盾/击碎/倾倒/握紧/声波/逃离/推拉等）
3. scale      (12 类)：参数化 0~100% 程度/频率/情态/温度/尺寸光谱标尺
4. emotion    (10 种)：极简情绪与感官微表情图标（尴尬/悲痛/喜悦/愤怒/恐惧/天真/厌恶等）
5. time_logic (14 种)：时间轴定位与因果/逆接/条件/选择逻辑流程图
6. morpheme   (动态)：词根词缀积木拼装（80+ 拉丁希腊词根 × 70 词缀 + ECDICT 实词校验，自动覆盖 10 万+ 派生词）
7. concept    (20 种)：高频具象概念简笔画矢量图标（火/水/心/眼/门/城/刀/书/时/星/世等）
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

# ---------------------------------------------------------------------------
# 核心数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VisualMotif:
    """传给 WordMemoryGraphWidget 的纯语义图形描述（与 Qt 绘制解耦）。"""

    family: str  # "spatial" | "force" | "scale" | "emotion" | "time_logic" | "morpheme" | "concept"
    motif_id: str
    title: str
    caption: str = ""
    scale_value: float = 0.5
    scale_left: str = ""
    scale_right: str = ""
    scale_marker: str = ""
    morpheme_blocks: tuple[tuple[str, str, str], ...] = ()  # ((piece, zh_gloss, role), ...)
    morpheme_summary: str = ""
    header_hint: str = ""


# ---------------------------------------------------------------------------
# 家族 1：🧭 空间与方位意象图式（36 种独立矢量图）
# ---------------------------------------------------------------------------

SPATIAL_SCHEMA_SPECS: dict[str, tuple[str, str]] = {
    "in": ("in · 立体内部", "被空间完全包裹在里面"),
    "on": ("on · 紧贴表面", "紧贴并接触在表面之上"),
    "at": ("at · 聚焦一点", "精准落在某一点/时刻"),
    "into": ("into · 进入内部", "从外部动态进入里面"),
    "onto": ("onto · 落到表面", "动态移动并落到表面"),
    "out": ("out · 向外穿出", "从内部向外扩散/脱离"),
    "through": ("through · 内部贯穿", "从一端进入内部直达另一端"),
    "across": ("across · 平面横跨", "从平面表面一侧横跨到另一侧"),
    "over": ("over · 上方越过", "呈弧线从上方越过或覆盖"),
    "under": ("under · 正下方", "位于下方或受其支配"),
    "up": ("up · 向上/彻底", "向上升高，亦表「完全/彻底」"),
    "down": ("down · 向下/平息", "向下降低，亦表「低落/记下」"),
    "off": ("off · 分离断开", "从原本接触的状态脱离断开"),
    "around": ("around · 环绕周围", "围绕中心一圈或在四周"),
    "between": ("between · 两者之间", "夹在两个界标正中间"),
    "against": ("against · 逆向抵住", "逆向对抗或紧贴抵住"),
    "from": ("from · 起点出发", "从源头/起点向外离开"),
    "to": ("to · 朝向目标", "朝向终点或指向目标动作"),
    "behind": ("behind · 在其背后", "隐藏或落后在主体的后方"),
    "without": ("without · 排除在外", "不包含在内、缺乏/不做…"),
    "along": ("along · 沿着平行", "顺着线条方向平行前进"),
    # 新增 15 种精细方位图式
    "above": ("above · 悬空上方", "高于某基准面但不接触"),
    "below": ("below · 低于基准", "位于基准线或平面之下"),
    "inside": ("inside · 封闭内侧", "严格处于封闭边界之内"),
    "outside": ("outside · 边界之外", "处于封闭区域的外部"),
    "in_front": ("in front · 正前方", "面向并处在主体之前"),
    "past": ("past · 擦肩经过", "从目标一侧经过并继续前行"),
    "away": ("away · 远离抽离", "从原位向远处逐渐离开"),
    "back": ("back · 折返回位", "掉头回到原本的位置/状态"),
    "apart": ("apart · 拆散分离", "整体向两侧分开/瓦解"),
    "together": ("together · 汇合聚拢", "多方相向靠拢汇为一体"),
    "beyond": ("beyond · 超越界限", "跨越原有边界到达更远处"),
    "within": ("within · 范围之内", "严格限定在圆圈范围之内"),
    "beside": ("beside · 并肩在旁", "紧挨在主体的侧边位置"),
    "among": ("among · 置身群体", "身处三者及以上的群体之中"),
    "toward": ("toward · 趋近方向", "面向目标持续移动靠近"),
}

_EN_SPATIAL_ALIASES: dict[str, str] = {
    "in": "in", "on": "on", "at": "at", "into": "into", "onto": "onto",
    "out": "out", "through": "through", "throughout": "through", "across": "across",
    "over": "over", "under": "under", "underneath": "under", "beneath": "below",
    "up": "up", "upward": "up", "upwards": "up", "down": "down", "downward": "down",
    "off": "off", "around": "around", "round": "around", "between": "between",
    "among": "among", "amongst": "among", "against": "against", "from": "from",
    "to": "to", "behind": "behind", "without": "without", "along": "along",
    "above": "above", "below": "below", "inside": "inside", "outside": "outside",
    "ahead": "in_front", "forward": "in_front", "front": "in_front",
    "past": "past", "away": "away", "back": "back", "backward": "back",
    "apart": "apart", "together": "together", "beyond": "beyond", "within": "within",
    "beside": "beside", "next": "beside", "nearby": "beside", "by": "beside",
    "toward": "toward", "towards": "toward", "for": "to",
    "upon": "onto", "enter": "into", "exit": "out", "go": "to", "come": "toward",
    "cross": "across", "surround": "around", "approach": "toward", "return": "back",
    "depart": "away", "leave": "away", "arrive": "to", "reach": "to",
}

_PHRASAL_PARTICLE_NUANCES: dict[str, tuple[str, str]] = {
    "up": ("彻底 / 向上", "「up」常表动作做到彻底、浮现或放弃举手"),
    "down": ("向下 / 瓦解", "「down」常表降落、减少、写下或崩溃"),
    "out": ("抽出 / 耗尽", "「out」常表从内部弄清、显露或用尽"),
    "in": ("进入 / 融入", "「in」常表向内投入、递交或让步"),
    "into": ("深入 / 变成", "「into」常表探究内部或转化为新状态"),
    "off": ("脱离 / 中断", "「off」常表离开表面、关闭、推迟或取消"),
    "on": ("紧贴 / 继续", "「on」常表接触不放、穿戴或持续推进"),
    "over": ("越过 / 翻转", "「over」常表跨过障碍、审视或彻底结束"),
    "through": ("贯穿 / 熬过", "「through」常表从头到尾穿过困难或审阅"),
    "across": ("横跨 / 偶遇", "「across」常表跨越界限、传达或偶然碰见"),
    "away": ("远离 / 消逝", "「away」常表离开原位、带走或逐渐消失"),
    "back": ("退回 / 抑制", "「back」常表回到原处、回应或克制忍住"),
    "apart": ("散架 / 拆开", "「apart」常表彻底分离、瓦解或区分"),
    "around": ("围绕 / 转向", "「around」常表在周围徘徊或调转方向"),
    "along": ("顺着 / 相处", "「along」常表并肩前进、顺随或融洽相处"),
    "together": ("聚拢 / 拼合", "「together」常表整合、齐心或拼装成型"),
    "behind": ("落在后方", "「behind」常表遗留、落后或暗中支持"),
    "after": ("紧随其后", "「after」常表追随、照料或效仿"),
    "forward": ("面向前方", "「forward」常表朝未来推进或热切期待"),
}

# ---------------------------------------------------------------------------
# 家族 2：⚡ 动作与力学简图（24 种矢量图式）
# ---------------------------------------------------------------------------

FORCE_MOTIF_SPECS: dict[str, tuple[str, str]] = {
    "shield": ("护盾阻挡", "挡住外力威胁，守住核心"),
    "shatter": ("击碎分裂", "外力冲击使完整结构破裂"),
    "pour": ("倾倒流动", "流体从容器倾泻或持续流动"),
    "grasp": ("握紧保持", "双侧环抱牢牢抓紧不松手"),
    "push": ("向前施压", "由己方发力向前推动抵压"),
    "pull": ("向己拉引", "施加拉力将目标朝自己牵引"),
    "rise": ("上升增长", "位置、数量或程度持续攀升"),
    "fall": ("坠落下降", "失去支撑向下跌落或衰减"),
    "expand": ("四向扩张", "从中心向四周发散膨胀蔓延"),
    "shrink": ("向内收缩", "体积、规模或强度逐渐收敛"),
    "connect": ("连结聚合", "两个独立节点接通连成整体"),
    "cut": ("切断分离", "锋利介入将整体一分为二"),
    "hide": ("遮蔽隐藏", "置于屏障之后避免被察觉"),
    "reveal": ("掀开显现", "移除遮挡让真相暴露在明处"),
    "give": ("向外给予", "将事物从己方传递至对方"),
    "take": ("收入囊中", "将外部事物抓取/吸收归己"),
    "exchange": ("双向交换", "双方互换位置、信息或物品"),
    "sound": ("声波扩散", "声音震动由声源向外波纹传开"),
    "escape": ("破围逃离", "冲出封闭围栏向自由处逃脱"),
    "chase": ("后方追逐", "紧盯前方目标持续追赶跟随"),
    "build": ("堆叠构建", "将部件有序垒起形成新结构"),
    "cycle": ("旋转变化", "方向翻转、循环往复或形态转变"),
    "observe": ("聚焦洞察", "视线集中扫描并锁定细节"),
    "balance": ("天平权衡", "在支点两侧反复比较衡量"),
}

_EN_FORCE_WORDS: dict[str, str] = {
    # shield
    "protect": "shield", "defend": "shield", "guard": "shield", "shield": "shield",
    "shelter": "shield", "save": "shield", "rescue": "shield", "preserve": "shield",
    "safeguard": "shield", "resist": "shield", "block": "shield", "prevent": "shield",
    "survive": "shield", "endure": "shield", "bear": "shield",
    # shatter
    "break": "shatter", "destroy": "shatter", "shatter": "shatter", "crush": "shatter",
    "smash": "shatter", "ruin": "shatter", "wreck": "shatter", "crack": "shatter",
    "tear": "shatter", "rip": "shatter", "collapse": "shatter", "explode": "shatter",
    "damage": "shatter", "harm": "shatter", "hurt": "shatter", "strike": "shatter",
    "hit": "shatter", "beat": "shatter", "kill": "shatter", "slay": "shatter",
    # pour
    "pour": "pour", "spill": "pour", "flow": "pour", "stream": "pour", "flood": "pour",
    "leak": "pour", "drip": "pour", "drain": "pour", "melt": "pour", "splash": "pour",
    "wash": "pour", "drink": "pour", "swim": "pour", "dive": "pour", "sink": "pour",
    "float": "pour", "sail": "pour", "bleed": "pour",
    # grasp
    "hold": "grasp", "grab": "grasp", "grip": "grasp", "grasp": "grasp", "keep": "grasp",
    "retain": "grasp", "cling": "grasp", "embrace": "grasp", "hug": "grasp", "catch": "grasp",
    "seize": "grasp", "capture": "grasp", "trap": "grasp", "lock": "grasp", "carry": "grasp",
    "wear": "grasp", "own": "grasp", "possess": "grasp", "contain": "grasp",
    # push
    "push": "push", "press": "push", "shove": "push", "thrust": "push", "force": "push",
    "drive": "push", "urge": "push", "launch": "push", "kick": "push", "throw": "push",
    "toss": "push", "shoot": "push", "attack": "push", "fight": "push",
    # pull
    "pull": "pull", "drag": "pull", "draw": "pull", "attract": "pull", "tug": "pull",
    "absorb": "pull", "suck": "pull", "invite": "pull", "tempt": "pull", "summon": "pull",
    # rise
    "rise": "rise", "climb": "rise", "soar": "rise", "lift": "rise", "raise": "rise",
    "grow": "rise", "increase": "rise", "boost": "rise", "ascend": "rise", "jump": "rise",
    "leap": "rise", "fly": "rise", "bloom": "rise", "improve": "rise", "win": "rise",
    "succeed": "rise", "achieve": "rise", "stand": "rise", "wake": "rise",
    # fall
    "fall": "fall", "drop": "fall", "decline": "fall", "plunge": "fall", "descend": "fall",
    "slip": "fall", "tumble": "fall", "decrease": "fall", "fail": "fall", "lose": "fall",
    "fade": "fall", "die": "fall", "drown": "fall", "kneel": "fall", "bow": "fall",
    # expand
    "expand": "expand", "spread": "expand", "swell": "expand", "stretch": "expand",
    "scatter": "expand", "extend": "expand", "broaden": "expand", "bloom": "expand",
    "radiate": "expand", "explode": "expand", "open": "expand",
    # shrink
    "shrink": "shrink", "squeeze": "shrink", "compress": "shrink", "narrow": "shrink",
    "reduce": "shrink", "minimize": "shrink", "vanish": "shrink", "disappear": "shrink",
    "close": "shrink", "shut": "shrink", "fold": "shrink",
    # connect
    "connect": "connect", "join": "connect", "link": "connect", "unite": "connect",
    "combine": "connect", "bind": "connect", "attach": "connect", "tie": "connect",
    "merge": "connect", "gather": "connect", "collect": "connect", "meet": "connect",
    "marry": "connect", "belong": "connect", "mix": "connect", "blend": "connect",
    # cut
    "cut": "cut", "slice": "cut", "chop": "cut", "carve": "cut", "split": "cut",
    "divide": "cut", "separate": "cut", "sever": "cut", "detach": "cut", "isolate": "cut",
    "remove": "cut", "strip": "cut", "cancel": "cut", "quit": "cut", "stop": "cut",
    # hide
    "hide": "hide", "conceal": "hide", "bury": "hide", "cover": "hide", "mask": "hide",
    "disguise": "hide", "secret": "hide", "shadow": "hide", "shelter": "hide", "wrap": "hide",
    "pretend": "hide", "lie": "hide", "deceive": "hide", "cheat": "hide",
    # reveal
    "reveal": "reveal", "expose": "reveal", "uncover": "reveal", "discover": "reveal",
    "show": "reveal", "display": "reveal", "prove": "reveal", "explain": "reveal",
    "confess": "reveal", "admit": "reveal", "appear": "reveal", "emerge": "reveal",
    "shine": "reveal", "glow": "reveal", "clarify": "reveal",
    # give
    "give": "give", "offer": "give", "hand": "give", "deliver": "give", "send": "give",
    "provide": "give", "supply": "give", "grant": "give", "donate": "give", "lend": "give",
    "pay": "give", "serve": "give", "feed": "give", "help": "give", "support": "give",
    "teach": "give", "pass": "give", "reward": "give", "bless": "give",
    # take
    "take": "take", "receive": "take", "accept": "take", "get": "take", "obtain": "take",
    "gain": "take", "earn": "take", "buy": "take", "borrow": "take", "steal": "take",
    "rob": "take", "claim": "take", "pick": "take", "choose": "take", "select": "take",
    "eat": "take", "learn": "take",
    # exchange
    "exchange": "exchange", "trade": "exchange", "swap": "exchange", "share": "exchange",
    "communicate": "exchange", "interact": "exchange", "negotiate": "exchange",
    "replace": "exchange", "switch": "exchange", "deal": "exchange", "bargain": "exchange",
    # sound
    "scream": "sound", "shout": "sound", "yell": "sound", "roar": "sound", "whisper": "sound",
    "cry": "sound", "weep": "sound", "laugh": "sound", "speak": "sound", "talk": "sound",
    "say": "sound", "tell": "sound", "call": "sound", "ask": "sound", "answer": "sound",
    "reply": "sound", "sing": "sound", "echo": "sound", "ring": "sound", "warn": "sound",
    "promise": "sound", "swear": "sound", "pray": "sound", "curse": "sound", "beg": "sound",
    "announce": "sound", "declare": "sound", "murmur": "sound", "bark": "sound", "noise": "sound",
    # escape
    "escape": "escape", "flee": "escape", "evade": "escape", "avoid": "escape",
    "dodge": "escape", "run": "escape", "rush": "escape", "dash": "escape",
    "abandon": "escape", "desert": "escape", "free": "escape", "release": "escape",
    # chase
    "chase": "chase", "pursue": "chase", "follow": "chase", "hunt": "chase",
    "track": "chase", "seek": "chase", "search": "chase", "aim": "chase", "lead": "chase",
    "guide": "chase", "walk": "chase", "move": "chase", "travel": "chase", "wander": "chase",
    # build
    "build": "build", "create": "build", "make": "build", "form": "build", "construct": "build",
    "design": "build", "invent": "build", "establish": "build", "found": "build", "forge": "build",
    "craft": "build", "produce": "build", "prepare": "build", "plan": "build", "arrange": "build",
    "fix": "build", "repair": "build", "heal": "build", "mend": "build", "cook": "build",
    # cycle
    "turn": "cycle", "spin": "cycle", "rotate": "cycle", "twist": "cycle", "roll": "cycle",
    "change": "cycle", "transform": "cycle", "shift": "cycle", "reverse": "cycle",
    "repeat": "cycle", "alter": "cycle", "adapt": "cycle", "evolve": "cycle", "become": "cycle",
    "convert": "cycle", "flip": "cycle", "swing": "cycle", "shake": "cycle",
    # observe
    "watch": "observe", "look": "observe", "see": "observe", "notice": "observe",
    "observe": "observe", "stare": "observe", "gaze": "observe", "glance": "observe",
    "inspect": "observe", "examine": "observe", "check": "observe", "recognize": "observe",
    "find": "observe", "spot": "observe", "focus": "observe", "study": "observe", "read": "observe",
    # balance
    "balance": "balance", "compare": "balance", "weigh": "balance", "judge": "balance",
    "measure": "balance", "match": "balance", "equal": "balance", "contrast": "balance",
    "decide": "balance", "consider": "balance", "evaluate": "balance", "estimate": "balance",
    "fair": "balance", "justice": "balance", "equal": "balance", "worth": "balance",
}

# ---------------------------------------------------------------------------
# 家族 3A：🌡️ 参数化程度 / 频率 / 情态光谱标尺（12 个维度）
# (dim_id, left_label, right_label, caption)
# ---------------------------------------------------------------------------

_SCALE_DIMENSIONS: dict[str, tuple[str, str, str]] = {
    "freq": ("0% 从不", "100% 总是", "频率高低刻度"),
    "modal": ("可能/弱", "必须/强", "语气强制与确定度"),
    "temp": ("冰冷", "灼热", "冷热温度光谱"),
    "size": ("极小", "巨大", "体积尺寸标尺"),
    "speed": ("静止/慢", "极速/快", "速度节奏标尺"),
    "weight": ("轻盈", "沉重", "重量与负荷"),
    "light": ("幽暗", "耀眼", "明暗亮度光谱"),
    "distance": ("近在咫尺", "遥远", "空间距离标尺"),
    "fullness": ("空/匮乏", "满/充盈", "数量与充盈度"),
    "difficulty": ("轻松", "极难", "难易阻力标尺"),
    "strength": ("脆弱/微弱", "强悍/猛烈", "强度与硬度"),
    "moisture": ("干燥", "湿透", "干湿程度标尺"),
}

# word -> (dim_id, value 0.0..1.0, marker_hint)
_EN_SCALE_WORDS: dict[str, tuple[str, float, str]] = {
    # Frequency
    "never": ("freq", 0.02, "0%"),
    "hardly": ("freq", 0.10, "~10%"),
    "barely": ("freq", 0.10, "~10%"),
    "scarcely": ("freq", 0.10, "~10%"),
    "rarely": ("freq", 0.15, "~15%"),
    "seldom": ("freq", 0.18, "~18%"),
    "occasionally": ("freq", 0.30, "~30%"),
    "sometimes": ("freq", 0.45, "~45%"),
    "often": ("freq", 0.72, "~70%"),
    "frequently": ("freq", 0.78, "~78%"),
    "normally": ("freq", 0.82, "~82%"),
    "usually": ("freq", 0.86, "~85%"),
    "constantly": ("freq", 0.93, "~93%"),
    "always": ("freq", 0.98, "100%"),
    "forever": ("freq", 0.98, "永恒"),
    # Modality & certainty
    "impossible": ("modal", 0.04, "不可能"),
    "unlikely": ("modal", 0.20, "不太可能"),
    "might": ("modal", 0.28, "~30% 或许"),
    "maybe": ("modal", 0.35, "~35% 也许"),
    "perhaps": ("modal", 0.38, "~38% 也许"),
    "may": ("modal", 0.44, "~45% 可能"),
    "could": ("modal", 0.50, "~50% 可以"),
    "can": ("modal", 0.60, "能够"),
    "would": ("modal", 0.62, "会/委婉"),
    "probably": ("modal", 0.74, "~75% 很可能"),
    "should": ("modal", 0.76, "应当/建议"),
    "ought": ("modal", 0.78, "理应"),
    "will": ("modal", 0.84, "将会/意愿"),
    "certainly": ("modal", 0.92, "肯定"),
    "definitely": ("modal", 0.95, "绝对"),
    "must": ("modal", 0.96, "必须/必然"),
    "need": ("modal", 0.85, "需要"),
    "necessary": ("modal", 0.90, "必要"),
    # Temperature
    "freezing": ("temp", 0.05, "冰冻"),
    "icy": ("temp", 0.10, "冰冷"),
    "cold": ("temp", 0.22, "寒冷"),
    "chilly": ("temp", 0.28, "微冷"),
    "cool": ("temp", 0.38, "凉爽"),
    "warm": ("temp", 0.68, "温暖"),
    "hot": ("temp", 0.84, "炎热"),
    "burning": ("temp", 0.93, "灼烧"),
    "boiling": ("temp", 0.97, "沸腾"),
    # Size
    "tiny": ("size", 0.10, "微小"),
    "little": ("size", 0.24, "小"),
    "small": ("size", 0.26, "小"),
    "short": ("size", 0.28, "短/矮"),
    "narrow": ("size", 0.24, "狭窄"),
    "thin": ("size", 0.24, "薄/瘦"),
    "medium": ("size", 0.50, "中等"),
    "tall": ("size", 0.74, "高大"),
    "long": ("size", 0.76, "漫长"),
    "wide": ("size", 0.76, "宽广"),
    "broad": ("size", 0.78, "宽阔"),
    "deep": ("size", 0.82, "深邃"),
    "shallow": ("size", 0.22, "浅"),
    "big": ("size", 0.75, "大"),
    "large": ("size", 0.80, "较大"),
    "great": ("size", 0.84, "宏大"),
    "huge": ("size", 0.91, "巨大"),
    "vast": ("size", 0.93, "辽阔"),
    "massive": ("size", 0.94, "庞大"),
    "enormous": ("size", 0.96, "极其庞大"),
    "giant": ("size", 0.95, "巨型"),
    # Speed
    "still": ("speed", 0.05, "静止"),
    "slow": ("speed", 0.20, "缓慢"),
    "gradual": ("speed", 0.30, "渐进"),
    "steady": ("speed", 0.50, "平稳"),
    "quick": ("speed", 0.76, "迅速"),
    "fast": ("speed", 0.82, "快速"),
    "swift": ("speed", 0.86, "敏捷"),
    "rapid": ("speed", 0.88, "急剧"),
    "sudden": ("speed", 0.92, "突然"),
    "instant": ("speed", 0.97, "瞬间"),
    "immediately": ("speed", 0.96, "立刻"),
    # Weight
    "light": ("weight", 0.18, "轻"),
    "heavy": ("weight", 0.86, "沉重"),
    "burden": ("weight", 0.88, "重担"),
    # Light
    "dark": ("light", 0.12, "黑暗"),
    "dim": ("light", 0.28, "昏暗"),
    "gloomy": ("light", 0.22, "阴沉"),
    "pale": ("light", 0.42, "苍白"),
    "clear": ("light", 0.72, "清晰"),
    "bright": ("light", 0.84, "明亮"),
    "brilliant": ("light", 0.95, "灿烂"),
    # Distance
    "close": ("distance", 0.16, "贴近"),
    "near": ("distance", 0.20, "附近"),
    "far": ("distance", 0.84, "遥远"),
    "distant": ("distance", 0.86, "远方"),
    "remote": ("distance", 0.93, "偏远"),
    # Fullness / quantity
    "empty": ("fullness", 0.04, "空无"),
    "nothing": ("fullness", 0.02, "零/无"),
    "none": ("fullness", 0.02, "没有"),
    "few": ("fullness", 0.20, "极少"),
    "scarce": ("fullness", 0.16, "稀缺"),
    "lack": ("fullness", 0.14, "缺乏"),
    "some": ("fullness", 0.42, "一些"),
    "half": ("fullness", 0.50, "一半"),
    "enough": ("fullness", 0.68, "足够"),
    "several": ("fullness", 0.58, "若干"),
    "many": ("fullness", 0.80, "许多"),
    "much": ("fullness", 0.80, "大量"),
    "plenty": ("fullness", 0.84, "充裕"),
    "abundant": ("fullness", 0.92, "丰富"),
    "full": ("fullness", 0.96, "满"),
    "all": ("fullness", 0.98, "全部"),
    "every": ("fullness", 0.97, "每一个"),
    "whole": ("fullness", 0.96, "整个"),
    "entire": ("fullness", 0.96, "全部"),
    # Difficulty
    "easy": ("difficulty", 0.16, "简单"),
    "simple": ("difficulty", 0.20, "朴素简单"),
    "tricky": ("difficulty", 0.66, "棘手"),
    "tough": ("difficulty", 0.78, "艰苦"),
    "hard": ("difficulty", 0.80, "困难/坚硬"),
    "difficult": ("difficulty", 0.84, "困难"),
    "complex": ("difficulty", 0.82, "复杂"),
    "complicated": ("difficulty", 0.86, "错综复杂"),
    # Strength
    "fragile": ("strength", 0.12, "易碎脆弱"),
    "weak": ("strength", 0.18, "虚弱"),
    "soft": ("strength", 0.26, "柔和"),
    "gentle": ("strength", 0.30, "温和"),
    "mild": ("strength", 0.36, "温和"),
    "firm": ("strength", 0.72, "坚定稳固"),
    "solid": ("strength", 0.78, "坚实"),
    "strong": ("strength", 0.84, "强壮"),
    "sharp": ("strength", 0.82, "锋利"),
    "fierce": ("strength", 0.92, "凶猛"),
    "intense": ("strength", 0.90, "强烈"),
    "severe": ("strength", 0.90, "严峻"),
    "extreme": ("strength", 0.96, "极端"),
    "powerful": ("strength", 0.90, "强大"),
    # Moisture
    "dry": ("moisture", 0.10, "干燥"),
    "arid": ("moisture", 0.06, "干旱"),
    "damp": ("moisture", 0.56, "潮湿"),
    "wet": ("moisture", 0.86, "湿润"),
    "soaked": ("moisture", 0.96, "浸透"),
}

# ---------------------------------------------------------------------------
# 家族 3B：🙂 情绪与感官微表情（10 种矢量图）
# ---------------------------------------------------------------------------

EMOTION_MOTIF_SPECS: dict[str, tuple[str, str]] = {
    "joy": ("欣喜愉悦", "嘴角上扬，轻快愉悦的正面情绪"),
    "sad": ("悲伤低落", "眉眼低垂，痛苦失落或哀伤"),
    "angry": ("愤怒怒火", "双眉倒竖，情绪激烈对抗"),
    "fear": ("恐惧不安", "惊慌退缩、紧张或焦虑担心"),
    "awkward": ("尴尬别扭", "局促失衡、不自然或难为情"),
    "naive": ("天真懵懂", "双眼澄澈轻信，缺乏世故防备"),
    "calm": ("平静安宁", "心绪舒缓放松、泰然自若"),
    "disgust": ("厌恶恶臭", "感官排斥、难闻或令人反感"),
    "surprise": ("震惊惊讶", "突发意外令眼睛瞪圆愣住"),
    "love": ("喜爱眷恋", "内心温暖倾慕、珍视与善意"),
}

_EN_EMOTION_WORDS: dict[str, str] = {
    # joy
    "happy": "joy", "joy": "joy", "glad": "joy", "cheerful": "joy", "delighted": "joy",
    "excited": "joy", "smile": "joy", "fun": "joy", "funny": "joy", "pleasant": "joy",
    "wonderful": "joy", "amazing": "joy", "proud": "joy", "hope": "joy", "hopeful": "joy",
    "grateful": "joy", "thank": "joy", "thankful": "joy", "lucky": "joy", "enjoy": "joy",
    # sad
    "sad": "sad", "misery": "sad", "miserable": "sad", "sorrow": "sad", "grief": "sad",
    "pain": "sad", "painful": "sad", "suffer": "sad", "lonely": "sad", "alone": "sad",
    "depressed": "sad", "despair": "sad", "hopeless": "sad", "regret": "sad", "sorry": "sad",
    "pity": "sad", "tragic": "sad", "tragedy": "sad", "gloomy": "sad", "tired": "sad",
    "exhausted": "sad", "weary": "sad", "guilty": "sad", "shame": "sad", "ashamed": "sad",
    # angry
    "angry": "angry", "anger": "angry", "mad": "angry", "furious": "angry", "rage": "angry",
    "hate": "angry", "hatred": "angry", "annoy": "angry", "annoyed": "angry", "frustrated": "angry",
    "cruel": "angry", "rude": "angry", "hostile": "angry", "bitter": "angry", "jealous": "angry",
    "envy": "angry", "revenge": "angry", "betray": "angry", "blame": "angry",
    # fear
    "afraid": "fear", "fear": "fear", "scared": "fear", "terrified": "fear", "horrible": "fear",
    "terrible": "fear", "awful": "fear", "anxious": "fear", "anxiety": "fear", "nervous": "fear",
    "worried": "fear", "worry": "fear", "panic": "fear", "dread": "fear", "frightened": "fear",
    "danger": "fear", "dangerous": "fear", "threat": "fear", "risk": "fear", "doubt": "fear",
    "suspicious": "fear", "hesitate": "fear", "coward": "fear",
    # awkward
    "awkward": "awkward", "embarrassed": "awkward", "embarrassing": "awkward", "clumsy": "awkward",
    "weird": "awkward", "strange": "awkward", "odd": "awkward", "shy": "awkward",
    "tense": "awkward", "tension": "awkward", "stiff": "awkward",
    "confused": "awkward", "confuse": "awkward", "puzzled": "awkward", "ridiculous": "awkward",
    "absurd": "awkward", "silly": "awkward", "foolish": "awkward", "stupid": "awkward",
    # naive
    "naive": "naive", "innocent": "naive", "pure": "naive", "curious": "naive",
    "wonder": "naive", "dream": "naive", "imagine": "naive", "honest": "naive",
    "sincere": "naive", "trust": "naive", "believe": "naive", "faith": "naive",
    # calm
    "calm": "calm", "peace": "calm", "peaceful": "calm", "quiet": "calm", "silent": "calm",
    "silence": "calm", "relax": "calm", "relaxed": "calm", "comfortable": "calm", "relief": "calm",
    "relieved": "calm", "patient": "calm", "safe": "calm", "safety": "calm", "sleep": "calm",
    "rest": "calm", "cool": "calm", "brave": "calm", "courage": "calm", "confident": "calm",
    # disgust
    "stink": "disgust", "smell": "disgust", "rotten": "disgust", "dirty": "disgust",
    "filthy": "disgust", "ugly": "disgust", "nasty": "disgust", "disgust": "disgust",
    "disgusting": "disgust", "gross": "disgust", "sick": "disgust", "poison": "disgust",
    "foul": "disgust", "vile": "disgust", "trash": "disgust", "garbage": "disgust",
    # surprise
    "surprise": "surprise", "surprised": "surprise", "shock": "surprise", "shocked": "surprise",
    "stunned": "surprise", "amazed": "surprise", "astonished": "surprise", "unexpected": "surprise",
    "miracle": "surprise", "gasp": "surprise", "startle": "surprise",
    # love
    "love": "love", "like": "love", "adore": "love", "fond": "love", "dear": "love",
    "sweet": "love", "kind": "love", "care": "love", "tender": "love", "warmth": "love",
    "cherish": "love", "miss": "love", "kiss": "love", "passion": "love", "loyalty": "love",
    "loyal": "love", "friend": "love", "mercy": "love", "forgive": "love",
}

# ---------------------------------------------------------------------------
# 家族 4：⏱️ 时间轴与逻辑流程图（14 种矢量图）
# ---------------------------------------------------------------------------

TIME_LOGIC_SPECS: dict[str, tuple[str, str]] = {
    "time_before": ("时间在先", "位于参考时间点之前"),
    "time_after": ("时间在后", "位于参考时间点之后"),
    "time_during": ("持续区间", "贯穿某一段时间区间之内"),
    "time_until": ("延伸至终点", "动作持续直到某个截止壁"),
    "time_since": ("起点延续至今", "从过去某点起一直延续到现在"),
    "time_already": ("提前已完成", "在预期点之前就已经达成"),
    "time_still": ("跨越仍在继续", "从过去延续到现在尚未结束"),
    "time_yet": ("截至目前尚未", "延伸到现在仍未到达完成点"),
    "time_soon": ("紧邻即将到来", "距离现在极近的下一刻"),
    "time_ago": ("回溯过去", "以现在为原点向过去回推"),
    "logic_cause": ("因果推导", "由前因自然推导出结果"),
    "logic_contrast": ("逆接折返", "结果出乎前提预期、反转折回"),
    "logic_condition": ("条件分岔", "满足前提分支才通向结论"),
    "logic_choice": ("并列 / 选择", "在多个选项之间分叉择一"),
}

_EN_TIME_LOGIC_WORDS: dict[str, str] = {
    "before": "time_before", "previous": "time_before", "earlier": "time_before",
    "prior": "time_before", "former": "time_before", "first": "time_before", "early": "time_before",
    "after": "time_after", "later": "time_after", "then": "time_after", "next": "time_after",
    "finally": "time_after", "eventually": "time_after", "late": "time_after", "future": "time_after",
    "tomorrow": "time_after", "afterward": "time_after", "afterwards": "time_after",
    "during": "time_during", "while": "time_during", "meanwhile": "time_during", "when": "time_during",
    "whenever": "time_during", "now": "time_during", "today": "time_during", "currently": "time_during",
    "until": "time_until", "till": "time_until", "deadline": "time_until", "end": "time_until",
    "since": "time_since", "ever": "time_since",
    "already": "time_already", "done": "time_already", "once": "time_already",
    "still": "time_still", "continue": "time_still", "remain": "time_still", "last": "time_still",
    "yet": "time_yet", "wait": "time_yet",
    "soon": "time_soon", "shortly": "time_soon", "almost": "time_soon", "nearly": "time_soon",
    "ago": "time_ago", "yesterday": "time_ago", "history": "time_ago", "ancient": "time_ago",
    "memory": "time_ago", "remember": "time_ago", "forget": "time_ago",
    # Logic
    "because": "logic_cause", "therefore": "logic_cause", "thus": "logic_cause", "hence": "logic_cause",
    "so": "logic_cause", "cause": "logic_cause", "reason": "logic_cause", "result": "logic_cause",
    "consequently": "logic_cause", "lead": "logic_cause", "effect": "logic_cause",
    "although": "logic_contrast", "though": "logic_contrast", "however": "logic_contrast",
    "but": "logic_contrast", "despite": "logic_contrast", "nevertheless": "logic_contrast",
    "nonetheless": "logic_contrast", "whereas": "logic_contrast", "instead": "logic_contrast",
    "contrary": "logic_contrast", "opposite": "logic_contrast", "except": "logic_contrast",
    "if": "logic_condition", "unless": "logic_condition", "whether": "logic_condition",
    "suppose": "logic_condition", "assuming": "logic_condition", "provided": "logic_condition",
    "condition": "logic_condition", "case": "logic_condition",
    "or": "logic_choice", "either": "logic_choice", "neither": "logic_choice",
    "else": "logic_choice", "otherwise": "logic_choice", "option": "logic_choice",
    "choice": "logic_choice", "alternative": "logic_choice",
}

# ---------------------------------------------------------------------------
# 家族 5：🧩 词根词缀积木拼装（82 词根 × 70 词缀 + 防假拆词白名单）
# ---------------------------------------------------------------------------

_MORPHEME_BLOCKLIST: frozenset[str] = frozenset({
    "uncle", "under", "unit", "union", "unite", "universe", "enter", "press", "real",
    "really", "ready", "reach", "read", "reason", "rest", "red", "ring", "river",
    "single", "sister", "master", "water", "father", "mother", "brother", "paper",
    "letter", "matter", "better", "little", "table", "people", "simple", "apple",
    "middle", "bottle", "corner", "silver", "summer", "winter", "finger", "anger",
    "hunger", "danger", "stranger", "number", "remember", "member", "forest", "honest",
    "modest", "earnest", "interest", "harvest", "garden", "burden", "sudden", "wooden",
    "golden", "inside", "outside", "into", "onto", "until", "unless", "understand",
    "important", "different", "possible", "terrible", "horrible", "pretty", "before",
    "prepare", "present", "pretty", "problem", "promise", "proper", "proud", "prove",
    "provide", "public", "punish", "purpose", "pursue", "person", "period", "perfect",
    "perhaps", "permit", "detail", "decide", "defend", "degree", "demand", "depend",
    "desert", "design", "desire", "destroy", "record", "remain", "remark", "remind",
    "remove", "render", "repair", "repeat", "reply", "report", "require", "rescue",
    "research", "resemble", "reserve", "resign", "resist", "resolve", "respect",
    "respond", "restore", "result", "retain", "retire", "return", "reveal", "revenge",
    "review", "reward", "common", "company", "compare", "compete", "complain",
    "complete", "complex", "compose", "computer", "concept", "concern", "conclude",
    "concrete", "condition", "conduct", "confess", "confirm", "conflict", "confuse",
    "connect", "conquer", "consent", "consider", "consist", "constant", "contain",
    "content", "contest", "context", "continue", "contract", "contrast", "control",
    "convert", "convince", "dinner", "butter", "bitter", "flower", "power", "tower",
    "shower", "answer", "silver", "murder", "order", "border", "wonder", "thunder",
    "monster", "chapter", "character", "shoulder", "soldier", "shelter", "whisper",
})

_PREFIX_TABLE: tuple[tuple[str, str], ...] = (
    ("counter", "对抗/反"),
    ("extra", "超出/额外"),
    ("inter", "在…之间"),
    ("super", "超级/在上"),
    ("trans", "跨越/转变"),
    ("under", "在下方/不足"),
    ("multi", "多/复合"),
    ("micro", "微小"),
    ("macro", "宏观"),
    ("hyper", "过度/超"),
    ("auto", "自动/自身"),
    ("anti", "反对/抗"),
    ("over", "过度/越过"),
    ("fore", "预先/在前"),
    ("post", "在…之后"),
    ("semi", "半"),
    ("tele", "远程"),
    ("out", "超出/向外"),
    ("mis", "错误/误"),
    ("dis", "否定/分开"),
    ("non", "非/无"),
    ("pre", "预先/在前"),
    ("pro", "向前/支持"),
    ("sub", "在下方/次"),
    ("con", "共同/加强"),
    ("com", "共同/加强"),
    ("col", "共同"),
    ("sym", "共同/同步"),
    ("syn", "共同/合成"),
    ("un", "否定/相反"),
    ("in", "不/向内"),
    ("im", "不/向内"),
    ("il", "否定"),
    ("ir", "否定"),
    ("re", "再/回"),
    ("de", "向下/去除"),
    ("ex", "向外/前任"),
    ("co", "共同"),
    ("bi", "双/两"),
    ("en", "使进入"),
)

_SUFFIX_TABLE: tuple[tuple[str, str], ...] = (
    ("ation", "名词(过程)"),
    ("ition", "名词(状态)"),
    ("ment", "名词(行为/结果)"),
    ("ness", "名词(性质/状态)"),
    ("less", "无/缺乏"),
    ("able", "能够/可…的"),
    ("ible", "能够/可…的"),
    ("tion", "名词(动作/结果)"),
    ("sion", "名词(动作/状态)"),
    ("ship", "关系/身份"),
    ("hood", "时期/身份"),
    ("ward", "朝向…"),
    ("wise", "方式/方面"),
    ("like", "像…一样"),
    ("ible", "可…的"),
    ("ical", "…相关的"),
    ("ious", "充满…的"),
    ("eous", "具有…的"),
    ("ive", "形容词(具…性)"),
    ("ful", "充满…的"),
    ("ous", "充满…的"),
    ("ity", "名词(性质)"),
    ("ize", "动词(使…化)"),
    ("ise", "动词(使…化)"),
    ("ify", "动词(使成为)"),
    ("ate", "动词/形容词"),
    ("ist", "人/主义者"),
    ("ism", "主义/学说"),
    ("ant", "人/形容词"),
    ("ent", "人/形容词"),
    ("ary", "场所/形容词"),
    ("ory", "场所/形容词"),
    ("al", "形容词(…的)"),
    ("ic", "形容词(…的)"),
    ("er", "人/器物"),
    ("or", "人/器物"),
    ("ly", "副词(…地)"),
)

_LATIN_GREEK_ROOTS: dict[str, str] = {
    "act": "行动", "ag": "做/驱动", "aud": "听", "bio": "生命", "cap": "抓/头",
    "cept": "拿/接", "ced": "走/让", "ceed": "走", "cess": "走/过程", "chron": "时间",
    "cid": "切/杀", "cis": "切", "claim": "喊/宣称", "clam": "喊", "clud": "关",
    "clus": "关", "cord": "心", "corp": "身体", "cred": "相信", "cur": "跑/流",
    "curr": "跑/流", "cycl": "圆/环", "dem": "民众", "dict": "说/断言", "duc": "引导",
    "duct": "引导", "equ": "平等", "fac": "做/造", "fact": "做/造", "fect": "做/影响",
    "fer": "带/搬运", "fid": "信任", "fin": "终点/界限", "flect": "弯曲", "flex": "弯曲",
    "flu": "流动", "form": "形状", "fort": "强壮", "frag": "碎裂", "fract": "碎裂",
    "fug": "逃离", "fund": "底部/基础", "fus": "倾倒/融合", "gen": "产生/种", "geo": "大地",
    "grad": "步/级", "gress": "走/步", "graph": "写/画", "gram": "写/字", "grat": "感激",
    "grav": "重", "hab": "持有/住", "hydr": "水", "ject": "投掷", "junct": "连接",
    "jur": "法律/发誓", "just": "公正", "lect": "选/读", "leg": "选/法律", "lev": "轻/举",
    "liber": "自由", "loc": "地方", "log": "言语/学科", "loqu": "说", "luc": "光",
    "lum": "光", "magn": "大", "mal": "坏/恶", "man": "手", "mand": "命令",
    "mar": "海", "matr": "母", "med": "中间", "mem": "记忆", "ment": "心智",
    "merg": "沉没", "meter": "测量", "migr": "迁移", "min": "小", "mir": "惊奇",
    "miss": "送/派", "mit": "送/派", "mob": "动", "mod": "方式/尺度", "morph": "形态",
    "mort": "死亡", "mot": "动", "mov": "动", "mut": "变化", "nat": "出生/天生",
    "nav": "船", "neg": "否定", "nom": "名称", "not": "知道/标记", "nov": "新",
    "nounc": "报告", "num": "数", "opt": "选择", "ord": "秩序", "ori": "升起/起源",
    "pac": "和平", "par": "平等/准备", "part": "部分", "pass": "通过/感受", "pat": "承受/父",
    "path": "感受/病", "ped": "脚/儿童", "pel": "推动", "puls": "推/搏动", "pend": "悬挂/称重",
    "pens": "称重/花费", "pet": "寻求", "phil": "爱", "phob": "恐惧", "phon": "声音",
    "photo": "光", "plac": "平静/取悦", "plen": "满", "plet": "填满", "plic": "折叠",
    "ply": "折叠", "pol": "城邦", "pon": "放置", "pos": "放置", "port": "搬运/港口",
    "pot": "力量", "prehend": "抓住", "press": "压", "prim": "第一", "priv": "私人",
    "prob": "检验", "psych": "心灵", "punct": "点/刺", "put": "思考", "quer": "询问",
    "quest": "寻求", "quir": "寻求", "rad": "根/射线", "rect": "直/正", "reg": "统治/规则",
    "rupt": "破裂", "sacr": "神圣", "sal": "盐/跳", "san": "健康", "sat": "满足",
    "sci": "知道", "scope": "观察", "scrib": "写", "script": "写", "sec": "切",
    "sect": "切割", "sed": "坐", "sens": "感觉", "sent": "感觉", "sequ": "跟随",
    "secut": "跟随", "serv": "服务/保存", "sid": "坐", "sign": "记号", "simil": "相似",
    "sist": "站立", "soci": "同伴", "sol": "太阳/独自", "solv": "松开/解", "solut": "解开",
    "somn": "睡眠", "son": "声音", "soph": "智慧", "spec": "看", "spect": "看",
    "spic": "看", "spir": "呼吸", "spond": "承诺", "sta": "站立", "stat": "站立/状态",
    "stell": "星", "strict": "拉紧", "string": "拉紧", "struct": "建造", "sum": "拿/总计",
    "surg": "升起", "tact": "接触", "tang": "接触", "tain": "握持", "ten": "握持",
    "tect": "遮盖", "temp": "时间", "tend": "伸展", "tens": "拉紧", "tent": "伸展",
    "term": "界限", "terr": "土地/恐惧", "test": "见证", "text": "编织", "therm": "热",
    "tim": "害怕", "tort": "扭曲", "tract": "拉/拖", "trib": "给予", "trud": "推挤",
    "turb": "搅动", "ultim": "最后", "urb": "城市", "us": "使用", "ut": "使用",
    "vac": "空", "vad": "走", "val": "价值/强壮", "van": "空", "var": "变化",
    "ven": "来", "vent": "来", "ver": "真实", "verb": "词语", "vers": "转",
    "vert": "转", "vest": "衣服", "vi": "路", "vict": "征服", "vinc": "征服",
    "vid": "看", "vis": "看", "vit": "生命", "viv": "活", "voc": "声音/召唤",
    "vok": "召唤", "vol": "意愿/飞", "volv": "滚动", "vor": "吞食",
    # 高频英语实词词干（便于拆解复合派生词）
    "nation": "国家", "agree": "同意", "comfort": "舒适", "friend": "朋友", "care": "关心",
    "hope": "希望", "help": "帮助", "harm": "伤害", "power": "力量", "use": "使用",
    "meaning": "意义", "sense": "感觉", "believe": "相信", "trust": "信任", "know": "知道",
    "fear": "恐惧", "pain": "痛苦", "joy": "喜悦", "peace": "和平", "love": "爱",
    "happy": "快乐", "kind": "善良", "fair": "公平", "clear": "清晰", "safe": "安全",
    "danger": "危险", "count": "计算", "break": "打破", "protect": "保护", "destroy": "摧毁",
    "create": "创造", "build": "建造", "move": "移动", "change": "改变", "appear": "出现",
    "connect": "连接", "cover": "覆盖", "lock": "锁", "pack": "打包", "wrap": "包裹",
    "do": "做", "tie": "系", "fold": "折叠", "load": "装载", "read": "阅读",
    "write": "书写", "play": "玩/演", "work": "工作", "think": "思考", "speak": "说话",
    "live": "生活", "sleep": "睡眠", "home": "家", "world": "世界", "time": "时间",
    "law": "法律", "value": "价值", "reason": "理由", "nature": "自然", "person": "人",
    "logic": "逻辑", "music": "音乐", "magic": "魔法", "art": "艺术", "science": "科学",
    "emotion": "情绪", "memory": "记忆", "history": "历史", "culture": "文化",
    "expect": "期待", "accept": "接受", "forget": "忘记", "forgive": "原谅",
    "replace": "替代", "manage": "管理", "achieve": "达成", "develop": "发展", "govern": "统治",
    "judge": "判断", "punish": "惩罚", "treat": "对待", "amaze": "惊叹", "excite": "兴奋",
    "disappoint": "失望", "embarrass": "尴尬", "encourage": "鼓励", "entertain": "娱乐",
}

_SPA_PREFIX_TO_SCHEMA: dict[str, tuple[str, str]] = {
    "trans": ("across", "前缀 trans-（跨越/穿越）"),
    "sub": ("under", "前缀 sub-（在下方/次级）"),
    "inter": ("between", "前缀 inter-（在两者之间/相互）"),
    "circum": ("around", "前缀 circum-（环绕四周）"),
    "over": ("over", "前缀 over-（在上方/过度越过）"),
    "out": ("out", "前缀 out-（向外/超出）"),
    "contra": ("against", "前缀 contra-（反向对抗）"),
    "anti": ("against", "前缀 anti-（反对/抗）"),
}

# ---------------------------------------------------------------------------
# 家族 6：🏷️ 具象核心概念矢量图标（20 种） + 语义自动归类器
# ---------------------------------------------------------------------------

CONCEPT_MOTIF_SPECS: dict[str, tuple[str, str]] = {
    "fire": ("火焰灼燃", "光热、燃烧、激情或毁灭之火"),
    "water": ("水波海洋", "液态水流、海浪、江河与雨露"),
    "eye": ("视觉目光", "观看、视线、洞察与清醒"),
    "heart": ("内心情感", "心扉、灵魂、爱意与核心生命"),
    "hand": ("手部触握", "伸手触碰、操持、掌握与协助"),
    "gate": ("门扉通道", "出入口、关卡、界限与开启"),
    "house": ("建筑居所", "房屋、城邦、宫殿与归宿"),
    "road": ("道路方向", "路径、旅途、人生方向与方式"),
    "blade": ("利刃武器", "刀剑斧刃、锋利切割与战斗"),
    "book": ("文字典籍", "书卷、故事、知识与言语记录"),
    "clock": ("时钟时刻", "时间流逝、期限、瞬间与岁月"),
    "star": ("星光希望", "星辰、光芒、理想与闪耀"),
    "moon": ("夜幕月色", "黑夜、月影、沉静与梦境"),
    "mountain": ("山岳险峰", "高山、自然风光与雄伟障碍"),
    "tree": ("草木生长", "自然植物、生机、根系与森林"),
    "crown": ("王权人物", "王者、领袖、荣耀与尊贵身份"),
    "coin": ("财富价值", "货币、代价、宝藏与经济往来"),
    "voice": ("言语对话", "话语、消息、问答与人声交流"),
    "world": ("世界天地", "地球、天下、社会与广阔舞台"),
    "key": ("钥匙线索", "开启秘密、答案与关键枢纽"),
}

_EN_CONCEPT_WORDS: dict[str, str] = {
    "fire": "fire", "flame": "fire", "burn": "fire", "heat": "fire", "ash": "fire",
    "smoke": "fire", "spark": "fire", "blaze": "fire", "hell": "fire", "sun": "fire",
    "water": "water", "sea": "water", "ocean": "water", "river": "water", "lake": "water",
    "rain": "water", "wave": "water", "storm": "water", "ice": "water", "snow": "water",
    "tear": "water", "blood": "water", "wine": "water", "ship": "water", "boat": "water",
    "island": "water", "shore": "water", "coast": "water", "harbor": "water",
    "eye": "eye", "eyes": "eye", "sight": "eye", "vision": "eye", "view": "eye",
    "scene": "eye", "witness": "eye", "blind": "eye", "mirror": "eye",
    "heart": "heart", "soul": "heart", "spirit": "heart", "mind": "heart", "feeling": "heart",
    "chest": "heart", "life": "heart", "alive": "heart", "breath": "heart",
    "hand": "hand", "finger": "hand", "arm": "hand", "touch": "hand", "palm": "hand",
    "fist": "hand", "clap": "hand",
    "gate": "gate", "door": "gate", "entrance": "gate", "exit": "gate", "wall": "gate",
    "bridge": "gate", "window": "gate", "border": "gate", "portal": "gate", "prison": "gate",
    "house": "house", "home": "house", "city": "house", "town": "house", "village": "house",
    "palace": "house", "castle": "house", "room": "house", "hall": "house", "temple": "house",
    "school": "house", "church": "house", "building": "house", "kingdom": "house", "country": "house",
    "road": "road", "way": "road", "path": "road", "street": "road", "route": "road",
    "journey": "road", "trip": "road", "adventure": "road", "step": "road", "direction": "road",
    "ax": "blade", "axe": "blade", "sword": "blade", "knife": "blade", "blade": "blade",
    "spear": "blade", "arrow": "blade", "bow": "blade", "weapon": "blade", "war": "blade",
    "battle": "blade", "enemy": "blade", "wound": "blade", "scar": "blade",
    "book": "book", "story": "book", "tale": "book", "letter": "book", "word": "book",
    "language": "book", "truth": "book", "fact": "book", "knowledge": "book", "poem": "book",
    "law": "book", "rule": "book", "diary": "book", "note": "book", "paper": "book",
    "time": "clock", "hour": "clock", "minute": "clock", "second": "clock", "day": "clock",
    "year": "clock", "age": "clock", "era": "clock", "moment": "clock", "century": "clock",
    "star": "star", "sky": "star", "heaven": "star", "light": "star", "ray": "star",
    "magic": "star", "destiny": "star", "fate": "star", "angel": "star", "god": "star",
    "moon": "moon", "night": "moon", "midnight": "moon", "evening": "moon", "shadow": "moon",
    "darkness": "moon", "ghost": "moon", "sleep": "moon", "nightmare": "moon",
    "mountain": "mountain", "hill": "mountain", "rock": "mountain", "stone": "mountain",
    "cliff": "mountain", "valley": "mountain", "cave": "mountain", "ground": "mountain", "earth": "mountain",
    "tree": "tree", "forest": "tree", "wood": "tree", "woods": "tree", "flower": "tree",
    "leaf": "tree", "root": "tree", "seed": "tree", "fruit": "tree", "nature": "tree", "garden": "tree",
    "king": "crown", "queen": "crown", "prince": "crown", "princess": "crown", "crown": "crown",
    "lord": "crown", "master": "crown", "hero": "crown", "leader": "crown", "glory": "crown",
    "honor": "crown", "throne": "crown", "emperor": "crown", "noble": "crown", "knight": "crown",
    "money": "coin", "gold": "coin", "silver": "coin", "coin": "coin", "treasure": "coin",
    "wealth": "coin", "rich": "coin", "poor": "coin", "price": "coin", "cost": "coin", "value": "coin",
    "voice": "voice", "sound": "voice", "music": "voice", "song": "voice", "message": "voice",
    "news": "voice", "rumor": "voice", "speech": "voice", "question": "voice", "answer": "voice",
    "world": "world", "planet": "world", "globe": "world", "universe": "world", "society": "world",
    "human": "world", "mankind": "world", "realm": "world",
    "key": "key", "clue": "key", "mystery": "key", "puzzle": "key", "riddle": "key",
    "secret": "key", "solution": "key", "unlock": "key", "code": "key", "answer": "key",
}

# 针对 77 万 ECDICT 未手工标定词的离线简中核心义安全语义归类规则（仅扫描首行核心义前 18 字，绝不乱匹配偏僻次义！）
_ZH_SEMANTIC_RULES: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    # (family, motif_id, pos_filter ""|"v"|"n"|"a", compiled regex)
    ("force", "shield", "v", re.compile(r"(?:保护|守护|防护|防卫|抵御|抵挡|庇护|拯救|保卫|防御)")),
    ("force", "shatter", "v", re.compile(r"(?:破坏|摧毁|毁灭|打碎|粉碎|击碎|撕裂|砸碎|崩溃|坍塌|折断|破碎)")),
    ("force", "pour", "v", re.compile(r"(?:倾倒|倾泻|倒出|灌注|注入|涌出|流出|流淌|滴落|漏出|泛滥|淹没|融化)")),
    ("force", "grasp", "v", re.compile(r"(?:握住|抓住|紧握|抓紧|拥抱|抱住|紧抱|捕获|俘获|攥紧)")),
    ("force", "push", "v", re.compile(r"(?:推动|推开|挤压|按压|压迫|猛推|投掷|扔出|发射|射击|冲击)")),
    ("force", "pull", "v", re.compile(r"(?:拉动|拖拉|拖拽|牵引|吸引|拉扯|拔出|吸取)")),
    ("force", "rise", "v", re.compile(r"(?:上升|升高|攀升|攀登|飞涨|抬高|举起|增长|增加|崛起|腾飞)")),
    ("force", "fall", "v", re.compile(r"(?:跌落|坠落|下降|下跌|掉落|沉没|下沉|滑倒|衰退|凋谢)")),
    ("force", "expand", "v", re.compile(r"(?:扩张|扩大|膨胀|蔓延|扩散|伸展|散开|传播|散布)")),
    ("force", "shrink", "v", re.compile(r"(?:收缩|缩小|缩水|压缩|减弱|消退|枯萎|衰减|消失)")),
    ("force", "connect", "v", re.compile(r"(?:连接|联结|结合|合并|联合|团结|捆绑|系紧|汇合|聚集)")),
    ("force", "cut", "v", re.compile(r"(?:切断|切开|割断|砍断|劈开|分割|分离|拆分|拆散|隔绝|剥离)")),
    ("force", "hide", "v", re.compile(r"(?:隐藏|躲藏|隐瞒|掩盖|掩藏|埋藏|伪装|遮蔽|遮盖)")),
    ("force", "reveal", "v", re.compile(r"(?:揭示|揭露|暴露|展现|显露|公开|发现|揭晓|坦白|阐明)")),
    ("force", "give", "v", re.compile(r"(?:给予|赠送|递给|交付|提供|供给|赐予|奉献|捐赠|资助)")),
    ("force", "take", "v", re.compile(r"(?:拿取|获取|获得|夺取|抢劫|偷窃|窃取|接受|领受|收下)")),
    ("force", "exchange", "v", re.compile(r"(?:交换|互换|交易|置换|交流|沟通|协商|谈判|替换)")),
    ("force", "sound", "v", re.compile(r"(?:尖叫|喊叫|大喊|呼喊|咆哮|怒吼|低语|喃喃|哭泣|啼哭|歌唱|回响|警告|宣称)")),
    ("force", "escape", "v", re.compile(r"(?:逃跑|逃脱|逃离|逃避|躲避|避开|闪避|越狱|脱身|奔逃)")),
    ("force", "chase", "v", re.compile(r"(?:追逐|追赶|追击|追踪|跟随|尾随|狩猎|搜寻|寻找|探索)")),
    ("force", "build", "v", re.compile(r"(?:建造|建设|建筑|构建|创建|创造|设立|建立|打造|修复|修补|编造)")),
    ("force", "cycle", "v", re.compile(r"(?:旋转|转动|翻转|扭转|转变|改变|变换|转化|演变|进化|循环|重复)")),
    ("force", "observe", "v", re.compile(r"(?:观察|注视|凝视|盯着|审视|检查|查看|侦察|察觉|目睹|监视)")),
    ("force", "balance", "v", re.compile(r"(?:平衡|权衡|比较|对比|衡量|测量|评估|评判|判断|裁决)")),
    # Emotions (adj / n / v)
    ("emotion", "disgust", "", re.compile(r"(?:恶臭|发臭|腥臭|腐烂|腐臭|肮脏|污秽|恶心|厌恶|令人作呕|卑鄙)")),
    ("emotion", "awkward", "", re.compile(r"(?:尴尬|别扭|笨拙|难为情|窘迫|局促|怪异|荒谬|滑稽|害羞)")),
    ("emotion", "sad", "", re.compile(r"(?:悲惨|悲伤|痛苦|哀伤|忧郁|沮丧|绝望|凄凉|孤独|寂寞|疲惫|精疲力竭|愧疚|羞耻)")),
    ("emotion", "angry", "", re.compile(r"(?:愤怒|狂怒|暴怒|生气|恼火|憎恨|仇恨|厌恨|残忍|残酷|敌意|嫉妒|报复|复仇)")),
    ("emotion", "fear", "", re.compile(r"(?:恐惧|害怕|惊恐|惊慌|恐慌|可怕|恐怖|焦虑|紧张|担忧|畏惧|胆怯|危险|威胁)")),
    ("emotion", "joy", "", re.compile(r"(?:快乐|高兴|喜悦|欣喜|愉快|欢喜|兴奋|激动|幸福|得意|自豪|庆幸|感激)")),
    ("emotion", "surprise", "", re.compile(r"(?:惊讶|震惊|惊愕|惊奇|惊叹|骇然|诧异|意外|奇迹)")),
    ("emotion", "calm", "", re.compile(r"(?:平静|安静|宁静|平和|安详|祥和|放松|宽慰|镇定|沉着|勇敢|无畏|自信)")),
    ("emotion", "love", "", re.compile(r"(?:深爱|热爱|宠爱|喜爱|钟爱|眷恋|温柔|慈爱|仁慈|善良|忠诚|宽恕|原谅)")),
    ("emotion", "naive", "", re.compile(r"(?:天真|幼稚|纯真|单纯|好奇|真诚|坦诚|虔诚|梦幻)")),
    # Concrete concepts
    ("concept", "fire", "", re.compile(r"(?:火焰|烈火|大火|燃烧|火花|灰烬|烟雾|炙热|太阳|地狱)")),
    ("concept", "water", "", re.compile(r"(?:海洋|大海|湖泊|河流|溪流|波浪|海浪|暴雨|风暴|洪水|冰雪|船只|帆船|港口|岛屿|海滩|海岸|眼泪|鲜血)")),
    ("concept", "blade", "", re.compile(r"(?:斧头|板斧|宝剑|长剑|匕首|利刃|刀剑|长矛|箭矢|武器|兵器|战争|战役|战斗|伤口|伤疤)")),
    ("concept", "gate", "", re.compile(r"(?:大门|城门|门扉|入口|出口|围墙|城墙|桥梁|边界|监狱|牢笼)")),
    ("concept", "house", "", re.compile(r"(?:房屋|住宅|城市|城镇|村庄|宫殿|城堡|神殿|教堂|房间|大厅|王国|帝国|家园)")),
    ("concept", "road", "", re.compile(r"(?:道路|街道|小径|路线|旅途|旅程|冒险|方向|脚步)")),
    ("concept", "crown", "", re.compile(r"(?:国王|女王|王子|公主|王冠|皇冠|皇帝|君主|领主|英雄|领袖|骑士|贵族|荣耀|王座)")),
    ("concept", "coin", "", re.compile(r"(?:金钱|货币|硬币|金币|黄金|白银|财宝|宝藏|财富|富裕|贫穷|价格|代价)")),
    ("concept", "book", "", re.compile(r"(?:书籍|典籍|故事|传说|诗篇|信件|文章|文字|语言|真理|知识|法律|日记)")),
    ("concept", "clock", "", re.compile(r"(?:时钟|钟表|时刻|时间|岁月|世纪|年代|瞬间|片刻|黎明|黄昏)")),
    ("concept", "star", "", re.compile(r"(?:星辰|星星|星空|天空|天堂|光芒|阳光|魔法|命运|宿命|天使|神明)")),
    ("concept", "moon", "", re.compile(r"(?:月亮|月光|黑夜|夜晚|午夜|黄昏|阴影|黑暗|幽灵|鬼魂|梦境|噩梦)")),
    ("concept", "mountain", "", re.compile(r"(?:山峰|高山|山脉|山谷|悬崖|岩石|石头|洞穴|大地|山丘)")),
    ("concept", "tree", "", re.compile(r"(?:树木|大树|森林|树林|花朵|树叶|树根|种子|果实|花园|草木)")),
    ("concept", "heart", "", re.compile(r"(?:心脏|内心|灵魂|精神|心智|生命|呼吸|胸膛)")),
    ("concept", "eye", "", re.compile(r"(?:眼睛|双眼|目光|视线|视野|风景|景象|目击|盲人|镜子)")),
    ("concept", "hand", "", re.compile(r"(?:手指|手掌|手臂|拳头|双掌|触碰)")),
    ("concept", "world", "", re.compile(r"(?:世界|星球|地球|宇宙|天下|社会|人类|人间|领域)")),
    ("concept", "key", "", re.compile(r"(?:钥匙|线索|谜团|谜题|秘密|奥秘|密码|答案|关键)")),
)

# ---------------------------------------------------------------------------
# 日语 16+ 核心助词（Amber.L 空间/逻辑意象图式）
# ---------------------------------------------------------------------------

_JA_PARTICLE_MOTIFS: dict[str, tuple[str, str, str, str]] = {
    # surface -> (family, motif_id, title, caption)
    "に": ("spatial", "to", "に · 到达点 / 落点", "动作朝向目标或精准落到一点"),
    "へ": ("spatial", "toward", "へ · 朝向方向", "强调面朝某方向前进（不限终点）"),
    "で": ("spatial", "inside", "で · 动作发生舞台", "在划定场景内执行动作 / 手段"),
    "を": ("force", "push", "を · 动作直击对象", "他动词施力直接作用在宾语上"),
    "から": ("spatial", "from", "から · 起点 / 原因源头", "从时间·空间起点或原因源头出发"),
    "まで": ("time_logic", "time_until", "まで · 延伸至终点壁", "持续推进直到最终边界"),
    "より": ("force", "balance", "より · 比较基准点", "以某基准为参照衡量高低差异"),
    "の": ("spatial", "in", "の · 归属包裹 / 限定", "将后项收进前项所属范围之内"),
    "は": ("spatial", "at", "は · 舞台主题聚光灯", "把话题推到舞台中央划定讨论范围"),
    "が": ("force", "reveal", "が · 焦点新信息凸显", "聚光灯直接锁定动作主体或新事实"),
    "と": ("spatial", "together", "と · 并列结伴 / 引用", "与同伴共同行动，或完整引用内容"),
    "や": ("time_logic", "logic_choice", "や · 举例列举", "从多项事物中挑出代表举例"),
    "のに": ("time_logic", "logic_contrast", "のに · 预期逆接折返", "事实违背前件预期，带遗憾/惊讶"),
    "けど": ("time_logic", "logic_contrast", "けど · 柔和转折衔接", "前后语意转折或委婉铺垫引出下文"),
    "けれど": ("time_logic", "logic_contrast", "けれど · 书面转折", "前后语意转折对比"),
    "けれども": ("time_logic", "logic_contrast", "けれども · 郑重转折", "前后语意转折对比"),
    "ながら": ("spatial", "along", "ながら · 双轨并行", "两件动作沿着同一时间线同时进行"),
    "ばかり": ("scale", "fullness", "ばかり · 满满全是", "几乎被单一事物/动作占满（~92%）"),
    "だけ": ("spatial", "within", "だけ · 精确画圈限定", "严格限定在所划范围之内（仅仅）"),
    "しか": ("spatial", "without", "しか…ない · 排除其余", "除此以外全部排除（只有…才）"),
    "ても": ("time_logic", "logic_contrast", "ても · 让步条件", "即便假设前件成立，结论依然不变"),
    "たら": ("time_logic", "logic_condition", "たら · 条件触发", "跨过前件完成门槛后触发后件"),
    "なら": ("time_logic", "logic_condition", "なら · 话题条件分岔", "承接对方话题「要是…的话」"),
    "ので": ("time_logic", "logic_cause", "ので · 客观因果推导", "自然客观地由前因引出结果"),
}

_JA_WORD_MOTIFS: dict[str, tuple[str, str, str, str]] = {
    "守る": ("force", "shield", "守る · 护盾守护", "抵挡外力威胁，守住重要事物"),
    "護る": ("force", "shield", "護る · 护盾守护", "贴身守护防卫"),
    "保護": ("force", "shield", "保護 · 护盾保护", "保护免受伤害"),
    "壊す": ("force", "shatter", "壊す · 击碎破坏", "施加外力使完整事物破损"),
    "破壊": ("force", "shatter", "破壊 · 击碎摧毁", "彻底摧毁原有结构"),
    "逃げる": ("force", "escape", "逃げる · 破围逃离", "冲出困境或追捕向远处逃脱"),
    "叫ぶ": ("force", "sound", "叫ぶ · 声波呼喊", "放声大喊，声波向外扩散"),
    "注ぐ": ("force", "pour", "注ぐ · 倾倒注入", "液体或心力倾注流下"),
    "流す": ("force", "pour", "流す · 水流倾泻", "让水流或情绪顺势流淌"),
    "気まずい": ("emotion", "awkward", "気まずい · 尴尬别扭", "气氛僵硬局促、难为情"),
    "悲惨": ("emotion", "sad", "悲惨 · 悲痛凄惨", "极度不幸与哀痛"),
    "悲しい": ("emotion", "sad", "悲しい · 悲伤低落", "内心难过哀伤"),
    "嬉しい": ("emotion", "joy", "嬉しい · 欣喜愉悦", "发自内心的喜悦开心"),
    "怒る": ("emotion", "angry", "怒る · 愤怒爆发", "情绪激动不满发火"),
    "怖い": ("emotion", "fear", "怖い · 恐惧畏惧", "感到害怕退缩不安"),
    "甘い": ("emotion", "naive", "甘い · 天真轻信", "想法过于乐观缺乏防备"),
    "世界": ("concept", "world", "世界 · 广阔天地", "地球、天下与人类舞台"),
    "道": ("concept", "road", "道 · 道路征途", "前行的道路与人生方向"),
    "心": ("concept", "heart", "心 · 内心情感", "心扉、思绪与真实感受"),
    "想い": ("concept", "heart", "想い · 心念思绪", "深藏内心的愿望与情感"),
    "貫く": ("spatial", "through", "貫く · 内部贯穿", "从一端直穿另一端、坚持到底"),
}

_CLEAN_ZH_POS_RE = re.compile(r"^(?:[a-z]{1,5}\.\s*)+", re.IGNORECASE)


# ---------------------------------------------------------------------------
# 词根词缀积木拆解器（82 词根 × 70 词缀 + ECDICT 实词校验）
# ---------------------------------------------------------------------------


def _short_stem_gloss(raw_trans: str) -> str:
    lines = [ln.strip() for ln in (raw_trans or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    txt = _CLEAN_ZH_POS_RE.sub("", lines[0])
    core = re.split(r"[；;，,。/]", txt)[0].strip()
    core = re.sub(r"[（(][^）)]*$", "", core).strip()
    return core[:6]


def decompose_morphemes(
    word: str,
    *,
    ecdict_lookup_fn: Callable[[str], dict[str, Any] | None] | None = None,
) -> tuple[tuple[str, str, str], ...]:
    """将英文派生词精准拆解为 2~4 块词素积木 ((piece, zh_gloss, role), ...)。

    严格校验：非白名单阻断词 + 剩余词干必须命中已知拉丁/希腊词根或本地 ECDICT 真实高频词，
    彻底杜绝 uncle → un+cle、water → wat+er 等伪拆词。
    """
    base = (word or "").strip().lower()
    if (
        not base
        or " " in base
        or "-" in base
        or "'" in base
        or len(base) < 6
        or base in _MORPHEME_BLOCKLIST
    ):
        return ()

    def _lookup_stem(stem: str) -> tuple[str, str] | None:
        if len(stem) < 3:
            return None
        if stem in _LATIN_GREEK_ROOTS:
            return stem, _LATIN_GREEK_ROOTS[stem]
        # 常见去 e / 变 i 还原（如 believ -> believe, happi -> happy, creat -> create）
        variants = [stem]
        if not stem.endswith("e"):
            variants.append(stem + "e")
        if stem.endswith("i") and len(stem) >= 4:
            variants.append(stem[:-1] + "y")
        if len(stem) >= 4 and stem[-1] == stem[-2]:
            variants.append(stem[:-1])
        for v in variants:
            if v in _LATIN_GREEK_ROOTS:
                return v, _LATIN_GREEK_ROOTS[v]
        if ecdict_lookup_fn is not None:
            for v in variants:
                if len(v) < 4:
                    continue
                row = ecdict_lookup_fn(v)
                if row and row.get("translation"):
                    # 要求是真实常见词（有频次/考纲/柯林斯星级），避免冷门缩写干扰
                    if (
                        int(row.get("collins") or 0) > 0
                        or int(row.get("oxford") or 0) > 0
                        or int(row.get("bnc") or 0) > 0
                        or int(row.get("frq") or 0) > 0
                        or bool(row.get("tag"))
                    ):
                        gl = _short_stem_gloss(str(row["translation"]))
                        if gl:
                            return v, gl
        return None

    rem = base
    prefixes: list[tuple[str, str, str]] = []
    suffixes: list[tuple[str, str, str]] = []

    # 1) 剥离最多 2 层前缀（如 un- + pre- + dict + -able；若一层剥离后已是清晰词干如 comfort+able 则不再硬拆）
    for layer in range(2):
        if layer == 1 and (
            _lookup_stem(rem) is not None
            or any(
                rem.endswith(s) and len(rem) - len(s) >= 4 and _lookup_stem(rem[: -len(s)]) is not None
                for s, _ in _SUFFIX_TABLE
            )
        ):
            break
        matched_p = False
        for pre, pre_zh in _PREFIX_TABLE:
            if rem.startswith(pre) and len(rem) - len(pre) >= 4:
                nxt = rem[len(pre) :]
                # 检查剩余部分或其去后缀部分是否为有效词干/词根，防止错剥
                if _lookup_stem(nxt) is not None or any(
                    nxt.endswith(s) and len(nxt) - len(s) >= 3 and _lookup_stem(nxt[: -len(s)]) is not None
                    for s, _ in _SUFFIX_TABLE
                ) or any(
                    nxt.startswith(p2) and len(nxt) - len(p2) >= 4
                    for p2, _ in _PREFIX_TABLE
                ):
                    prefixes.append((f"{pre}-", pre_zh.split("/")[0], "prefix"))
                    rem = nxt
                    matched_p = True
                    break
        if not matched_p:
            break

    # 2) 剥离最多 2 层后缀（如 -ion + -al, -ful + -ly）
    for _ in range(2):
        matched_s = False
        for suf, suf_zh in _SUFFIX_TABLE:
            if rem.endswith(suf) and len(rem) - len(suf) >= 3:
                nxt = rem[: -len(suf)]
                # 对单字母后缀或短后缀保持谨慎：必须剩余为有效词干或还能继续剥一层得到有效词干
                if _lookup_stem(nxt) is not None or (
                    len(suffixes) == 0
                    and any(
                        nxt.endswith(s2) and len(nxt) - len(s2) >= 3 and _lookup_stem(nxt[: -len(s2)]) is not None
                        for s2, _ in _SUFFIX_TABLE
                    )
                ):
                    short_s = re.sub(r"^(?:名词|形容词|动词|副词)[（(]([^）)]+)[）)]$", r"\1", suf_zh)
                    suffixes.insert(0, (f"-{suf}", short_s.split("/")[0][:5], "suffix"))
                    rem = nxt
                    matched_s = True
                    break
        if not matched_s:
            break

    if not prefixes and not suffixes:
        return ()

    root_hit = _lookup_stem(rem)
    if root_hit is None:
        return ()

    root_word, root_zh = root_hit
    blocks: list[tuple[str, str, str]] = [*prefixes, (root_word, root_zh[:6], "root"), *suffixes]
    if len(blocks) < 2 or len(blocks) > 4:
        return ()
    return tuple(blocks)


def format_morpheme_hint_text(blocks: tuple[tuple[str, str, str], ...]) -> str:
    """将词素积木序列格式化为紧凑文字助记（供主面板/旧卡片复用）。"""
    if not blocks:
        return ""
    return " + ".join(f"{piece}({gl})" for piece, gl, _role in blocks)


# ---------------------------------------------------------------------------
# 统一英文视觉原型决策器（4 层零延迟管道）
# ---------------------------------------------------------------------------


def _parse_explicit_visual(spec: str, lemma: str, zh_gloss: str) -> VisualMotif | None:
    """解析精选词库中的显式 visual 标注（如 force:shield / scale:freq:0.70 / emotion:awkward）。"""
    s = (spec or "").strip()
    if not s or ":" not in s:
        return None
    parts = s.split(":")
    fam = parts[0].strip().lower()
    mid = parts[1].strip().lower() if len(parts) > 1 else ""
    if fam == "spatial" and mid in SPATIAL_SCHEMA_SPECS:
        t, cap = SPATIAL_SCHEMA_SPECS[mid]
        return VisualMotif("spatial", mid, t, cap, header_hint="🧭 核心空间意象简图 & 英日联想")
    if fam == "force" and mid in FORCE_MOTIF_SPECS:
        t, cap = FORCE_MOTIF_SPECS[mid]
        return VisualMotif("force", mid, f"{lemma} · {t}", cap, header_hint="⚡ 动作力学意象 & 英日联想")
    if fam == "emotion" and mid in EMOTION_MOTIF_SPECS:
        t, cap = EMOTION_MOTIF_SPECS[mid]
        return VisualMotif("emotion", mid, f"{lemma} · {t}", cap, header_hint="🙂 情绪微表情意象 & 英日联想")
    if fam == "time_logic" and mid in TIME_LOGIC_SPECS:
        t, cap = TIME_LOGIC_SPECS[mid]
        return VisualMotif("time_logic", mid, f"{lemma} · {t}", cap, header_hint="⏱️ 时间与逻辑流图 & 英日联想")
    if fam == "concept" and mid in CONCEPT_MOTIF_SPECS:
        t, cap = CONCEPT_MOTIF_SPECS[mid]
        return VisualMotif("concept", mid, f"{lemma} · {t}", cap, header_hint="🏷️ 具象概念意象 & 英日联想")
    if fam == "scale" and mid in _SCALE_DIMENSIONS:
        val = 0.5
        if len(parts) >= 3:
            try:
                val = max(0.02, min(0.98, float(parts[2])))
            except ValueError:
                val = 0.5
        left_l, right_l, cap = _SCALE_DIMENSIONS[mid]
        marker = parts[3].strip() if len(parts) >= 4 else f"{lemma}"
        return VisualMotif(
            "scale",
            mid,
            f"{lemma} · {cap}",
            cap,
            scale_value=val,
            scale_left=left_l,
            scale_right=right_l,
            scale_marker=marker,
            header_hint="🌡️ 程度光谱标尺 & 英日联想",
        )
    return None


def _build_morpheme_motif(lemma: str, blocks: tuple[tuple[str, str, str], ...], zh_gloss: str) -> VisualMotif:
    first_zh = _short_stem_gloss(zh_gloss)
    chain = " + ".join(gl for _p, gl, _r in blocks)
    summary = f"{chain} = {first_zh}" if first_zh else chain
    return VisualMotif(
        family="morpheme",
        motif_id="blocks",
        title=f"{lemma} · 词根词缀积木",
        caption=summary,
        morpheme_blocks=blocks,
        morpheme_summary=summary,
        header_hint="🧩 词根词缀积木拼装 & 英日联想",
    )


def resolve_english_visual_motif(
    lemma: str,
    *,
    pos: str = "",
    zh_gloss: str = "",
    spatial_schema: str = "",
    explicit_visual: str = "",
    is_proper_noun: bool = False,
    ecdict_lookup_fn: Callable[[str], dict[str, Any] | None] | None = None,
) -> VisualMotif | None:
    """四层零延迟认知视觉原型决策器：让绝大多数英文单词与短语都能呈现直观的联想图形。"""
    low = (lemma or "").strip().lower()
    if not low or is_proper_noun:
        return None

    # Tier 1a: 精选库显式 visual 标注
    if explicit_visual:
        m = _parse_explicit_visual(explicit_visual, lemma, zh_gloss)
        if m is not None:
            return m

    # Tier 1b: 空间介词（36 种）与显式 spatial_schema
    if spatial_schema in SPATIAL_SCHEMA_SPECS:
        t, cap = SPATIAL_SCHEMA_SPECS[spatial_schema]
        return VisualMotif("spatial", spatial_schema, t, cap, header_hint="🧭 核心空间意象简图 & 英日联想")
    if low in _EN_SPATIAL_ALIASES:
        sid = _EN_SPATIAL_ALIASES[low]
        t, cap = SPATIAL_SCHEMA_SPECS[sid]
        title = t if low == sid else f"{lemma} · {t.split('·')[-1].strip()}"
        return VisualMotif("spatial", sid, title, cap, header_hint="🧭 核心空间意象简图 & 英日联想")

    # Tier 1c: 动词短语自动继承小品词空间意象（如 give up -> up, figure out -> out, get over -> over）
    if " " in low:
        parts = low.split()
        # 从末尾或次末尾寻找核心空间小品词（兼容 give up on / look forward to）
        for cand_p in (parts[-1], parts[-2] if len(parts) >= 3 else ""):
            if cand_p in _PHRASAL_PARTICLE_NUANCES:
                sid = _EN_SPATIAL_ALIASES.get(cand_p, cand_p)
                if sid in SPATIAL_SCHEMA_SPECS:
                    nuance_lbl, nuance_cap = _PHRASAL_PARTICLE_NUANCES[cand_p]
                    head_v = parts[0]
                    return VisualMotif(
                        "spatial",
                        sid,
                        f"{head_v} + {cand_p} ({nuance_lbl})",
                        nuance_cap,
                        header_hint="🧭 短语空间意象继承 & 英日联想",
                    )

    # Tier 2: 核心高频直映表（时间逻辑 -> 光谱标尺 -> 情绪微表情 -> 动作力学 -> 具象概念）
    # 先判断词根积木（对 3~4 块多词缀长词如 unpredictable / transportation 优先显示积木图，
    # 而具体高频核心词如 protect / destroy / awkward 优先显示动作/情绪画面！）
    blocks = decompose_morphemes(low, ecdict_lookup_fn=ecdict_lookup_fn)
    if len(blocks) >= 3 and low not in _EN_FORCE_WORDS and low not in _EN_EMOTION_WORDS:
        return _build_morpheme_motif(lemma, blocks, zh_gloss)

    if low in _EN_TIME_LOGIC_WORDS:
        mid = _EN_TIME_LOGIC_WORDS[low]
        t, cap = TIME_LOGIC_SPECS[mid]
        return VisualMotif("time_logic", mid, f"{lemma} · {t}", cap, header_hint="⏱️ 时间与逻辑流图 & 英日联想")

    if low in _EN_SCALE_WORDS:
        dim, val, marker = _EN_SCALE_WORDS[low]
        left_l, right_l, cap = _SCALE_DIMENSIONS[dim]
        return VisualMotif(
            "scale",
            dim,
            f"{lemma} · {marker}",
            cap,
            scale_value=val,
            scale_left=left_l,
            scale_right=right_l,
            scale_marker=f"{lemma} ({marker})",
            header_hint="🌡️ 程度光谱标尺 & 英日联想",
        )

    if low in _EN_EMOTION_WORDS:
        mid = _EN_EMOTION_WORDS[low]
        t, cap = EMOTION_MOTIF_SPECS[mid]
        return VisualMotif("emotion", mid, f"{lemma} · {t}", cap, header_hint="🙂 情绪微表情意象 & 英日联想")

    if low in _EN_FORCE_WORDS:
        mid = _EN_FORCE_WORDS[low]
        t, cap = FORCE_MOTIF_SPECS[mid]
        return VisualMotif("force", mid, f"{lemma} · {t}", cap, header_hint="⚡ 动作力学意象 & 英日联想")

    if low in _EN_CONCEPT_WORDS:
        mid = _EN_CONCEPT_WORDS[low]
        t, cap = CONCEPT_MOTIF_SPECS[mid]
        return VisualMotif("concept", mid, f"{lemma} · {t}", cap, header_hint="🏷️ 具象概念意象 & 英日联想")

    # Tier 3: 2 块清晰词素拆解（如 hopeless = hope + -less, rebuild = re- + build, protection = protect + -ion）
    if len(blocks) >= 2:
        # 若前缀本身是典型空间前缀且只有 2 块（如 submarine / transport / interact），也可走积木拼装（信息更全！）
        return _build_morpheme_motif(lemma, blocks, zh_gloss)

    # 空间前缀兜底（当词根不在拉丁词根表但前缀极典型时，如 circum-）
    for pre, (sid, pre_note) in _SPA_PREFIX_TO_SCHEMA.items():
        if low.startswith(pre) and len(low) - len(pre) >= 4 and low not in _MORPHEME_BLOCKLIST:
            t, _cap = SPATIAL_SCHEMA_SPECS[sid]
            return VisualMotif("spatial", sid, f"{pre}- · {t.split('·')[-1].strip()}", pre_note, header_hint="🧭 空间构词意象 & 英日联想")

    # Tier 4: 离线 ECDICT 简中核心义安全语义分类器（仅检查首行核心义前 20 字 + 词性匹配，跳过虚词）
    if zh_gloss:
        pos_low = (pos or "").lower()
        if any(pos_low.startswith(fp) for fp in ("prep.", "conj.", "pron.", "art.", "aux.", "det.", "int.")):
            return None
        is_verb = any(k in pos_low for k in ("v", "动"))
        head_zh = _CLEAN_ZH_POS_RE.sub("", zh_gloss.splitlines()[0].strip())[:22]
        if head_zh:
            for fam, mid, pos_req, rx in _ZH_SEMANTIC_RULES:
                if pos_req == "v" and pos_low and not is_verb:
                    continue
                if rx.search(head_zh):
                    if fam == "force":
                        t, cap = FORCE_MOTIF_SPECS[mid]
                        return VisualMotif("force", mid, f"{lemma} · {t}", cap, header_hint="⚡ 动作力学意象 & 英日联想")
                    if fam == "emotion":
                        t, cap = EMOTION_MOTIF_SPECS[mid]
                        return VisualMotif("emotion", mid, f"{lemma} · {t}", cap, header_hint="🙂 情绪微表情意象 & 英日联想")
                    if fam == "concept":
                        t, cap = CONCEPT_MOTIF_SPECS[mid]
                        return VisualMotif("concept", mid, f"{lemma} · {t}", cap, header_hint="🏷️ 具象概念意象 & 英日联想")

    return None


# ---------------------------------------------------------------------------
# 日语助词 & 核心实词认知视觉原型解析器
# ---------------------------------------------------------------------------


def resolve_japanese_visual_motif(
    term: str,
    *,
    reading: str = "",
    pos: str = "",
    zh_gloss: str = "",
    particle_surface: str = "",
    en_hint: str = "",
) -> VisualMotif | None:
    """为日语 16+ 核心助词（Amber 空间逻辑）及常用日语实词生成轻量 `<0.2ms` 认知图形。"""
    p_key = (particle_surface or term or "").strip()
    if p_key in _JA_PARTICLE_MOTIFS:
        fam, mid, title, cap = _JA_PARTICLE_MOTIFS[p_key]
        if fam == "scale":
            left_l, right_l, _ = _SCALE_DIMENSIONS[mid]
            return VisualMotif(
                "scale",
                mid,
                title,
                cap,
                scale_value=0.92,
                scale_left=left_l,
                scale_right=right_l,
                scale_marker=f"{p_key} (~92%)",
                header_hint="🧭 日语助词意象图式（Amber 逻辑）",
            )
        return VisualMotif(fam, mid, title, cap, header_hint="🧭 日语助词意象图式（Amber 逻辑）")

    t = (term or "").strip()
    if t in _JA_WORD_MOTIFS:
        fam, mid, title, cap = _JA_WORD_MOTIFS[t]
        return VisualMotif(fam, mid, title, cap, header_hint="🕸 日语认知意象 & 联动微图谱")

    # 借助反向英文核心词复用英文 6 大家族（如 守る <- protect）
    if en_hint:
        first_en = re.split(r"[,;/·\s]+", en_hint.strip())[0].lower()
        if first_en in _EN_FORCE_WORDS:
            mid = _EN_FORCE_WORDS[first_en]
            lbl, cap = FORCE_MOTIF_SPECS[mid]
            return VisualMotif("force", mid, f"{t} · {lbl}", cap, header_hint="⚡ 日语动作意象 & 联动微图谱")
        if first_en in _EN_EMOTION_WORDS:
            mid = _EN_EMOTION_WORDS[first_en]
            lbl, cap = EMOTION_MOTIF_SPECS[mid]
            return VisualMotif("emotion", mid, f"{t} · {lbl}", cap, header_hint="🙂 日语情绪意象 & 联动微图谱")
        if first_en in _EN_CONCEPT_WORDS:
            mid = _EN_CONCEPT_WORDS[first_en]
            lbl, cap = CONCEPT_MOTIF_SPECS[mid]
            return VisualMotif("concept", mid, f"{t} · {lbl}", cap, header_hint="🏷️ 日语概念意象 & 联动微图谱")

    # 离线简中首义安全语义归类（仅检查首 16 字）
    if zh_gloss:
        head_zh = _CLEAN_ZH_POS_RE.sub("", zh_gloss.splitlines()[0].strip())[:18]
        if head_zh:
            pos_low = (pos or "").lower()
            is_verb = any(k in pos_low for k in ("v", "动", "五段", "一段", "サ変"))
            for fam, mid, pos_req, rx in _ZH_SEMANTIC_RULES:
                if pos_req == "v" and pos_low and not is_verb:
                    continue
                if rx.search(head_zh):
                    if fam == "force":
                        lbl, cap = FORCE_MOTIF_SPECS[mid]
                        return VisualMotif("force", mid, f"{t} · {lbl}", cap, header_hint="⚡ 日语动作意象 & 联动微图谱")
                    if fam == "emotion":
                        lbl, cap = EMOTION_MOTIF_SPECS[mid]
                        return VisualMotif("emotion", mid, f"{t} · {lbl}", cap, header_hint="🙂 日语情绪意象 & 联动微图谱")
                    if fam == "concept":
                        lbl, cap = CONCEPT_MOTIF_SPECS[mid]
                        return VisualMotif("concept", mid, f"{t} · {lbl}", cap, header_hint="🏷️ 日语概念意象 & 联动微图谱")

    return None
