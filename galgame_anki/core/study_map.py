"""以当前台词为索引的语法与词汇关系。只用可核对的词形或实际相邻的词组。"""
from dataclasses import dataclass
import re

from galgame_anki.core.study_steps import Walk, conjugation_walk
from galgame_anki.core.verb_lesson import FORMS, build_lesson, lesson_for_token, verb_group
from galgame_anki.core.word_associations import TRANSITIVITY_PAIRS
from galgame_anki.core.tokenizer import Token
from galgame_anki.core.context_meaning import explain_lookup_in_sentence


@dataclass(frozen=True)
class Concept:
    branch: str
    title: str
    parent: str
    rule: str
    first: str
    second: str
    contrast: str
    prompt: str
    solution: str
    module: str
    first_zh: str
    second_zh: str
    first_reading: str
    second_reading: str


# 对齐 Amber.L (@amberjapanese) 语言学架构：零基础打底 ＋ 五大系统逻辑轴（共 6 阶 26 关）
_B_FOUNDATION = "⓪ 五十音与音调打底"
_B_SKELETON = "① 句子骨架（主要部 vs 修饰部）"
_B_PARTICLE = "② 助词思维与修饰"
_B_VERB = "③ 动词语干活用系统"
_B_VIEW = "④ 视点・动词体・时态真相"
_B_NUANCE = "⑤ 语感与母语者自然度"

CONCEPTS = {
    # === Stage 0：五十音与音调打底 ===
    "kana_rows": Concept(_B_FOUNDATION, "五十音行段规律（动词活用钥匙）", "", "别死背 46 个零散符号！五十音是『5 個母音（あいうえお段）× 子音行』的座标表——日后五段动词活用，全靠这 5 个段位上下移动。",
        "書く → 書かない（か段）", "書く → 書きます（き段）", "「く（u段）」往上移到「か（a段）」接ない表否定，移到「き（i段）」接ます表礼貌；看懂行段座标，动词变化不必死背。",
        "五段动词「行く（いく）」的词尾「く」往下移到 e 段（能去）会变成哪个音？", "け → 行ける（能去）。か・き・く・け・こ 正好对应五个活用段！", "gmod/", "写 → 不写（u段 → a段）。", "写 → 写（礼貌：u段 → i段）。",
        "かく → かかない", "かく → かきます"),
    "kana_voicing": Concept(_B_FOUNDATION, "清浊音・促音・长音节拍", "kana_rows", "日语是严格算拍子的语言（モーラ）：促音「っ」占一整拍停顿、长音拉长一拍，漏拍或浊音混掉会变成完全不同的词。",
        "きて（2 拍）", "きって（3 拍）", "「きて」是 ki-te 两拍（来吧）；「きって」中间多了促音小「っ」停顿一拍成 ki-Q-te（邮票／切）。长音同理：おばさん（阿姨）vs おばあさん（奶奶）。",
        "「おじさん」和「おじいさん」差在一个长音「い」，意思各自是什么？", "おじさん＝叔叔／大叔；おじいさん＝爷爷。长短拍直接改变词义。", "gmod/", "来吧（来て · 2 拍）。", "邮票／请切开（切手／切って · 3 拍）。",
        "き・て", "き・っ・て"),
    "pitch_accent": Concept(_B_FOUNDATION, "高低音调直觉（平板・头高・尾高）", "kana_voicing", "日语不是中文四声，而是『高／低』两阶落差：[0] 平板低起高平不降，[1] 头高第一拍降，[2] 以上在该拍后下降。",
        "あめ [1]（雨 · 高→低）", "あめ [0]（糖果 · 低→高）", "同样读音「あめ」，头高 [1] 是天空下的雨；平板 [0] 是吃的糖果。看动漫跟读时跟着高低线模仿，就能快速听出母语节奏。",
        "音调「はし [1]（高→低）」和「はし [2]（低→高→低）」，哪一个是吃饭用的『筷子』？", "はし [1]（头高）是筷子；はし [2]（尾高）是桥。", "gmod/", "雨（第一拍高、第二拍降）。", "糖果（第一拍低、第二拍升平）。",
        "あ↘め [1]", "あ↗め [0]"),

    # === 轴一：句子骨架（主要部 vs 修饰部） ===
    "skeleton_mod": Concept(_B_SKELETON, "主要部 vs 修饰部拆解", "", "日语核心结论永远在句尾『主要部』；前方所有形容词、子句与助词片语都是限定它的『修饰部』。",
        "友達に声をかけた。", "昨日駅で偶然会った友達に声をかけた。", "不管句子拉得多长，先跳到句尾抓主要部「声をかけた（搭話了）」，再回头看「昨日駅で偶然会った」如何修饰「友達」。",
        "长句「昨日買ったとても高い本をなくした」的核心结论（主要部）是什么？", "本をなくした（把书弄丢了）。前面全在修饰是哪一本书。", "gmod/", "向朋友搭话了。", "向昨天在车站偶遇的朋友搭话了。",
        "ともだちに こえを かけた", "きのう えきで ぐうぜん あった ともだちに こえを かけた"),
    "roles": Concept(_B_SKELETON, "谁对什么做什么", "skeleton_mod", "锁定句尾主要部动作后，再看前面每个名词通过哪个格助词接到动作。",
        "猫が魚を食べる。", "魚が餌を食べる。", "先读句尾「魚を食べる」就是吃鱼。再看前面的「猫が」，就知道是猫在吃。第二句换成「魚が」，吃东西的主体就换成鱼。",
        "「猫が魚を食べる」里，哪个字告诉你鱼是被吃的？", "を。整组读成「魚を食べる」。", "gmod/", "猫吃鱼。", "鱼吃饲料。",
        "ねこが さかなを たべる", "さかなが えさを たべる"),
    "condition": Concept(_B_SKELETON, "把前句当作条件", "roles", "日语条件子句放在前方当修饰前提：「開いた」加「ら」成「開いたら」，修饰后半句的结果。",
        "ドアが開いた。", "ドアが開いたら、入って。", "前句单纯陈述门开了；后句把「开门」设成进入的前提条件，真正结论仍在后半句。",
        "「地球が壊れたら…」有没有说地球已经坏了？", "没有。这里提出「要是地球毁了……」的假设前提，结果由后半句交代。", "gmod/", "门开了。", "门开了就进来。",
        "ドアが あいた", "ドアが あいたら、はいって"),
    "trend": Concept(_B_SKELETON, "变化往哪里发展", "roles", "把表示变化的动词放在「一方だ」前面，让整个趋势修饰结尾判断。",
        "不安が募った。", "不安は募る一方だ。", "第一句回顾不安加深了；第二句用「一方だ」强调同一趋势仍在持续发展。",
        "用「増える」说工作量一直在增加。", "仕事は増える一方だ。", "gmod/", "越来越不安了。", "心里的不安还在不断加深。",
        "ふあんが つのった", "ふあんは つのる いっぽうだ"),

    # === 轴二：助词思维（非死背翻译） ===
    "particle_wa_ga": Concept(_B_PARTICLE, "は（主题）vs が（焦点）", "", "「は」拉出大方向主题或隐含对比；「が」把聚光灯打在前面的名词（新信息、疑问焦点、自然现象）。",
        "私は行きます。", "私が行きます。", "「私は」先交代『说到我呢』，重点在后面的『要去』；「私が」把焦点锁定在『是我（不是别人）要去』。",
        "别人问「誰が作ったの？」时，回答『是我做的』要用「私は」还是「私が」？", "私が作りました。回答疑问词的焦点新信息要用「が」。", "gmod/", "（说到我）我要去。", "（是我）要去。",
        "わたしは いきます", "わたしが いきます"),
    "particle_space": Concept(_B_PARTICLE, "を・に・で 动作与空间方向", "particle_wa_ga", "别把助词死背成中文『在／把』，要看空间方向：を＝受力对象或穿越、に＝落点与静态存在、で＝动态活动舞台与手段。",
        "部屋にいる。", "部屋で勉強する。", "单纯存在于空间（いる／ある）是静态落点用「に」；在空间里执行动作（勉強する）是动态舞台用「で」。",
        "『在车站等朋友』因为『等』是动作，车站后面要用「に」还是「で」？", "駅で待つ。动态动作的发生地点用「で」。", "gmod/", "在房间里。", "在房间读书。",
        "へやに いる", "へやで べんきょうする"),
    "adj_modifier": Concept(_B_PARTICLE, "い形容词 vs な形容词修饰", "particle_space", "修饰名词永远放前面：い形容词直接「〜い＋名詞」；な形容词修饰名词时一定要补上链接器「な」。",
        "広い部屋。", "静かな部屋。", "「広い」是い形容词直接接名词；「静か」是な形容词，接名词必补「な」。注意「きれい／有名」虽以い结尾却属于な形容词！",
        "想说『美丽的花』，「きれい」是な形容词，应说「きれいの花」还是「きれいな花」？", "きれいな花。な形容词修饰名词固定加「な」，不加「の」。", "gmod/", "宽敞的房间。", "安静的房间。",
        "ひろい へや", "しずかな へや"),

    # === 轴三：动词语干活用系统 ===
    "form": Concept(_B_VERB, "语干不变，系统化换词尾", "", "不死背零散口诀：先分清五段／一段／不规则，保留词干不变，只替换词尾段音来加一层语法意义。",
        "明日、行く。", "昨日、行った。", "动作原形都是「行く」，第二句只把五段词尾「く」依音便换成「った」，事件就落定在已发生。",
        "把「昨日、帰る」改成已经回家了。", "昨日、帰った。", "gmod/", "明天去。", "昨天去了。",
        "あした、いく", "きのう、いった"),
    "negative": Concept(_B_VERB, "否定与过去叠层", "form", "否定与过去不是背两套表，而是逐层叠加：先切到未然形＋「ない」，再把「ない」换「なかった」。",
        "本音を言わない。", "本音を言わなかった。", "「言わない」是不说。「言わなかった」是在否定层上再叠一层过去，回顾当时没说。",
        "「没去」和「不去」怎么区分？", "行かない＝不去；行かなかった＝那次没去。", "gmod/", "不说真心话。", "那时没说真心话。",
        "ほんねを いわない", "ほんねを いわなかった"),
    "ability": Concept(_B_VERB, "没做，还是没能做到", "negative", "能力（可能形）同样走一段动词逻辑再叠否定与过去，一步一层清楚拆解。",
        "本音を言わなかった。", "本音を言えなかった。", "前句只说当时没说（意志）。后句多了可能形，变成『当时没能说出口（能力或情境受限）』。",
        "如果知道答案，却紧张得说不出口，应选哪句？", "言えなかった。言う → 言える（能说）→ 言えない → 言えなかった。", "dmod/lp/15_1_1.html", "那时没说真心话。", "那时没能说出真心话。",
        "ほんねを いわなかった", "ほんねを いえなかった"),
    "connect": Concept(_B_VERB, "て形连接与补助动词", "form", "「て／で」是动词的万用接头：看到它别急着翻译，往后看它接了另一个动作、请求，还是补助动词。",
        "座って、話す。", "座ってください。", "「座って」接「話す」是先后连续动作；接「ください」则转为礼貌请求。",
        "「待って」后面接什么可以明确表示礼貌请求？", "待ってください。", "dmod/lp/21_1_1.html", "坐下来说话。", "请坐。",
        "すわって、はなす", "すわって ください"),
    "completion": Concept(_B_VERB, "做完或懊恼（てしまう）", "connect", "「てしまう」把焦点放在难以挽回的结果（彻底完成或懊恼），口语缩约为「ちゃう／じゃう」。",
        "全部読んだ。", "全部読んじゃった。", "两句都说读完。后句通过「じゃった」让『竟然全读完了／一口气读光』的结果感更强烈。",
        "「食べちゃった」还原成没有缩约的写法。", "食べてしまった。", "gmod/", "全都读了。", "全都读完啦。",
        "ぜんぶ よんだ", "ぜんぶ よんじゃった"),
    "prepare": Concept(_B_VERB, "事先准备（ておく）", "connect", "「ておく」强调为了接下来方便而提前做好，或让状态暂时维持；口语常缩成「とく／どく」。",
        "資料を読んで。", "先に資料を読んどいて。", "后句多了「为了待会儿而事先读好」的准备语感。",
        "「買っとく」省略前怎么说？", "買っておく。", "gmod/", "读一下资料。", "先把资料读一下。",
        "しりょうを よんで", "さきに しりょうを よんどいて"),

    # === 轴四：视点・动词体・时态真相 ===
    "pair": Concept(_B_VIEW, "自动词 vs 他动词", "", "日语极度重视事件视角：描述事物自己发生变化用『自動詞＋が』；强调某人施力操作用『他動詞＋を』。",
        "窓が開く。", "窓を開ける。", "前句站在旁观视角说窗户自己打开了（が）；后句站在施动者视角说有人把窗打开（を）。",
        "把「ドアが閉まる」改成『把门关上』。", "ドアを閉める。", "vmod/", "窗户打开了。", "把窗户打开。",
        "まどが あく", "まどを あける"),
    "state": Concept(_B_VIEW, "ている：进行 vs 结果状态", "pair", "「ている」绝不等于英文 -ing！持续动词（食べる）表『正在做』，但瞬间变化动词（死ぬ／開く／知る）表『已经…了的结果状态』。",
        "今、ご飯を食べている。", "彼はもう死んでいる。", "「食べる」是持续动作→正在吃；「死ぬ」是瞬间变化→已经死了（结果状态），绝不能翻成『正在死』！",
        "「知っている」和「窓が開いている」是在说正在进行，还是已经完成的结果状态？", "结果状态：已经知道、窗户已经开着。", "gmod/", "现在正在吃饭。", "他已经死了。",
        "いま、ごはんを たべている", "かれは もう しんでいる"),
    "perspective_dir": Concept(_B_VIEW, "てくる／ていく 方向视点", "pair", "以说话者（我／现在）为原点：朝向我或从过去演变至今用「〜てくる」；远离我或往未来持续用「〜ていく」。",
        "友達がこっちに歩いてきた。", "これからも続けていく。", "第一句动作朝向说话者靠近（てきた）；第二句从现在迈向未来持续下去（ていく）。",
        "天气『从以前到现在越来越冷了』，要用「寒くなってきた」还是「寒くなっていった」？", "寒くなってきた。变化一路来到「现在」这个说话者原点，用「てきた」。", "gmod/", "朋友朝这边走过来了。", "今后也会继续坚持下去。",
        "ともだちが こっちに あるいてきた", "これからも つづけていく"),
    "giving_receiving": Concept(_B_VIEW, "授受与内外视点", "perspective_dir", "日语把人际分成『己方（うち）』与『外人（そと）』：我给外用「あげる」、外给我用「くれる」、我从对方得到用「もらう」。",
        "友達が本を貸してくれた。", "友達に本を貸してもらった。", "两句事实相同，但「くれた」以朋友为主语强调对方的好意；「もらった」以我为主语强调我获得帮忙。",
        "对方主动帮了我忙，想以对方为主语表达感谢，要用「てあげた」还是「てくれた」？", "てくれた（对方朝己方施惠）。", "dmod/lp/", "朋友借我书了（感谢对方好意）。", "我请朋友借了我书。",
        "ともだちが ほんを かしてくれた", "ともだちに ほんを かしてもらった"),

    # === 轴五：语感与母语者自然度 ===
    "word": Concept(_B_NUANCE, "词义与高频搭配", "", "高频动词（かける／つく／取る）离开语境无法翻准，要把「名词＋助词＋动词」当作一整组来记。",
        "声をかける。", "時間をかける。", "同一个「かける」，配「声を」是打招呼，配「時間を」是花费时间；换搭配词，词义跟着位移。",
        "「電話をかける」和「眼鏡をかける」各自是什么意思？", "打电话；戴眼镜。", "vmod/", "打招呼、搭话。", "花费时间。",
        "こえを かける", "じかんを かける"),
    "stance": Concept(_B_NUANCE, "教科书 vs 母语者口语态度", "word", "语法正确不等于母语自然！真实对话常省掉助词、把「のだ」缩成「んだ」，并靠句尾「よ／ね／じゃん」传达立场。",
        "待っていたのです。", "待ってたんだよ。", "前句教科书完整体 100% 正确但略显生硬；后句是日本人日常自然口语，缩音并带出想向对方解释的情绪。",
        "想自然地向朋友解释『我刚才一直在等啊』，「待ってた」后面常加什么？", "んだよ（のだ＋よ 的自然口语形）。", "dmod/lp/", "我刚才一直在等（书面完整体）。", "我刚才一直在等啊（自然口语）。",
        "まっていたのです", "まってたんだよ"),
    "register": Concept(_B_NUANCE, "对谁说，怎么切换距离", "stance", "日语句尾直接标记人际距离：亲近用普通体（ごめん／食べる），对不熟或长辈切敬体（すみません／食べます）。",
        "遅れてごめん。", "遅れてすみません。", "两句都为迟到致歉。第一句适合朋友；第二句保留礼貌距离。「すみません」也常用来礼貌叫住陌生人。",
        "要叫住一位陌生人问路，开头可以怎么说？", "すみません、駅はどこですか。", "dmod/lp/", "迟到了，对不起。", "不好意思，我迟到了。",
        "おくれて ごめん", "おくれて すみません"),
    "compound": Concept(_B_NUANCE, "拆开复合词（右核心）", "word", "汉字复合词与名词结构一致：右边决定本质类别，左边限定它的场合或种类。",
        "入学式に出る。", "卒業式に出る。", "两者核心都在右侧的「式（典礼）」。前面换成入学或卒业，就精准切换了典礼种类。",
        "在『入学典礼』和『毕业典礼』两个词中，共通的核心成分是什么？", "式（しき）。入学式（にゅうがくしき）、卒业式（そつぎょうしき）。", "vmod/", "参加入学典礼。", "参加毕业典礼。",
        "にゅうがくしきに でる", "そつぎょうしきに でる"),
    "feelings": Concept(_B_NUANCE, "细微语感：気持ち・気分・本音", "word", "中文常都翻成『心情』，但日语区分持续的心意（気持ち）、当下情绪气氛（気分）与未说出口的真心话（本音）。",
        "気持ちを伝える。", "本音を言う。", "前句重在传达心意，后句重在说出藏着的真心话。形容当下身体或心情状态则常用「気分」。",
        "「平常没说出口的真话」用「気分」还是「本音」更合适？", "本音。例如「やっと本音を言えた」。", "vmod/", "表达自己的心意。", "说出真心话。",
        "きもちを つたえる", "ほんねを いう"),
    "idiom": Concept(_B_NUANCE, "语块与固定惯用表达", "word", "看到惯用语先整体取义，不要逐字直译（如「息を殺す」不是杀死呼吸，而是屏住呼吸），再看结尾动词活用。",
        "息を殺して待つ。", "気を遣って話す。", "「息を殺す」是屏住呼吸；「気を遣う」是顾虑对方感受。两者都应整组当作一个词块记忆。",
        "「息を殺して待つ」里，等待时做了什么？", "屏住呼吸。这里的「殺す」和「息を」一起构成惯用说法。", "vmod/", "屏住呼吸等待。", "顾虑对方的感受，小心地说话。",
        "いきを ころして まつ", "きを つかって はなす"),
}

VERB_PAIRS = tuple(dict.fromkeys((
    ("開く", "開ける"), ("閉まる", "閉める"), ("壊れる", "壊す"), ("落ちる", "落とす"),
    *TRANSITIVITY_PAIRS,
)))
PAIRS = {}
for _vi, _vt in VERB_PAIRS:
    PAIRS.setdefault(_vi, (_vt, "が"))
    PAIRS.setdefault(_vt, (_vi, "を"))
COMPOUNDS = {"入学式": "入学（入学）＋式（典礼）", "卒業式": "卒業（毕业）＋式（典礼）",
             "図書館": "図書（图书）＋館（场所）", "映画館": "映画（电影）＋館（场所）"}
_COMPOUND_SUFFIX_GLOSS = {
    "式": "典礼／方式", "館": "场馆／建筑", "場": "场所", "室": "房间／室",
    "屋": "店铺／人物", "店": "商店", "駅": "车站", "校": "学校",
    "力": "能力／力量", "感": "感觉／感受", "性": "性质",
}
POTENTIAL_STEMS = dict(zip("うつるむぶぬくぐす", "えてれめべねけげせ"))

FORM_TOPICS = {
    "te": "connect", "teiru": "state", "teita": "state", "teru": "state", "teta": "state",
    "tenai": "state", "tenakatta": "state",
    "tenda": "stance", "terunda": "stance", "tetanda": "stance", "tero": "stance", "imperative": "stance",
    "chau": "completion", "chatta": "completion",
    "toku": "prepare", "toite": "prepare", "toita": "prepare",
    "tara": "condition", "ba": "condition", "nakya": "condition", "nakucha": "condition",
    "nai": "negative", "nakatta": "negative", "masu_neg": "negative",
    "potential": "ability", "passive": "roles", "causative": "roles",
    "chadame": "stance", "volitional": "stance",
}


@dataclass(frozen=True)
class Focus:
    key: str
    evidence: str
    vocabulary: str
    lexical_key: str
    walk: Walk | None = None
    lexical_walk: Walk | None = None


def token_group(token):
    group = verb_group(token.lemma, token.verb_type)
    if group or not token.lookup:
        return group
    return next((g for e in token.lookup.all_entries if (g := verb_group(token.lemma, e.pos))), "")


def _detect_compound(token: Token, tokens: tuple[Token, ...] | list[Token]) -> tuple[str, str] | None:
    """辨认完整复合词或被 Janome 拆开的相邻复合名词（如 入学＋式 → 入学式）。"""
    if token.lemma in COMPOUNDS:
        return token.lemma, COMPOUNDS[token.lemma]
    if tokens:
        idx = next((i for i, t in enumerate(tokens) if t.start == token.start and t.end == token.end), -1)
        if idx >= 0:
            if idx + 1 < len(tokens) and tokens[idx].end == tokens[idx + 1].start:
                merged = tokens[idx].surface + tokens[idx + 1].surface
                if merged in COMPOUNDS:
                    return merged, COMPOUNDS[merged]
                suf = tokens[idx + 1].surface
                if suf in _COMPOUND_SUFFIX_GLOSS and len(tokens[idx].surface) >= 2 and re.fullmatch(r"[一-龯]+", tokens[idx].surface):
                    return merged, f"{tokens[idx].surface}（限定）＋{suf}（{_COMPOUND_SUFFIX_GLOSS[suf]}）"
            if idx > 0 and tokens[idx - 1].end == tokens[idx].start:
                merged = tokens[idx - 1].surface + tokens[idx].surface
                if merged in COMPOUNDS:
                    return merged, COMPOUNDS[merged]
                suf = tokens[idx].surface
                if suf in _COMPOUND_SUFFIX_GLOSS and len(tokens[idx - 1].surface) >= 2 and re.fullmatch(r"[一-龯]+", tokens[idx - 1].surface):
                    return merged, f"{tokens[idx - 1].surface}（限定）＋{suf}（{_COMPOUND_SUFFIX_GLOSS[suf]}）"
    if len(token.lemma) >= 3 and token.lemma[-1] in _COMPOUND_SUFFIX_GLOSS and re.fullmatch(r"[一-龯]+", token.lemma):
        head, suf = token.lemma[:-1], token.lemma[-1]
        return token.lemma, f"{head}（限定）＋{suf}（{_COMPOUND_SUFFIX_GLOSS[suf]}）"
    return None


def focus_for(token: Token, *, phrase=False, particle=None, tokens=(), sentence="", translation="") -> Focus:
    lemma, surface = token.lemma, token.surface
    lexical = "word"
    compound_hit = None if phrase else _detect_compound(token, tokens)
    if compound_hit is not None:
        lexical = "compound"
    elif surface in ("ごめん", "ごめんなさい", "すみません", "すまない"):
        lexical = "register"
    elif phrase:
        lexical = "idiom"
    elif lemma in PAIRS and not (lemma == "開く" and token.reading == "ひらく"):
        lexical = "pair"
    elif lemma in ("気持ち", "気分", "本音"):
        lexical = "feelings"
    vocab = surface if phrase else (compound_hit[0] if compound_hit else lemma)
    if not phrase:
        for i, t in enumerate(tokens[:-2]):
            marker, verb = tokens[i+1:i+3]
            if token.start < t.start or token.end > verb.end:
                continue
            if (t.end == marker.start and marker.end == verb.start and t.is_content_word and
                    marker.surface in ("を", "が", "に", "で") and token_group(verb)):
                vocab = t.surface + marker.surface + verb.surface
                if lexical == "pair" and token.start == verb.start:
                    other, expected = PAIRS[lemma]
                    if marker.surface == expected:
                        counterpart = "を" if expected == "が" else "が"
                        vocab = f"{t.surface}{expected}{lemma}　↔　{t.surface}{counterpart}{other}"
                break
    if lexical == "compound" and compound_hit is not None:
        vocab = f"{compound_hit[0]}　＝　{compound_hit[1]}"
    if lexical == "pair" and "↔" not in vocab:
        vocab += f"　↔　{PAIRS[lemma][0]}（自他对照）"
    lexical_walk = None
    if lexical == "pair":
        other, case_marker = PAIRS[lemma]
        left, _, right = vocab.partition("　↔　")
        perspective = ("从事物本身的变化，改看有人对它做了什么。" if case_marker == "が"
                       else "从有人对事物做了什么，改看事物本身的变化。")
        lexical_walk = Walk(surface, (
            ("找出原形与搭配", f"这个用法的原形是「{lemma}」，常用「{case_marker}」标出发生变化的事物。", left),
            ("改变描述视角", perspective + f"换用另一个动词「{other}」。", right or other),
        ))
    elif lexical == "compound" and compound_hit is not None:
        lexical_walk = Walk(compound_hit[0], (("找出两个成分", "先看右侧核心，再看左侧限定它的种类。", compound_hit[1]),
                                              ("合回一个词", "用右侧的类别理解整个词。", compound_hit[0])))
    elif vocab != lemma and not phrase:
        lexical_walk = Walk(lemma, (("找回台词里的形式", "把词典里的词放回它真正出现的位置。", surface),
                                   ("连同相邻词一起读", "助词把前面的词接到后面的动作。", vocab)))
    if tokens and token.end > token.start:
        tail = "".join(t.surface for t in tokens if t.start >= token.end)
        if token.verb_type and tail.startswith("一方だ"):
            return Focus("trend", surface + "一方だ", vocab, lexical, Walk(surface, (("确认变化动词", "用原形来说变化的方向。", lemma), ("指出趋势持续", "原形加上一方だ，表示这个变化还在继续。", surface + "一方だ"))), lexical_walk)
    word_evidence = f"{surface} → {lemma}" if surface != lemma else surface
    if phrase or lexical != "word" or not token.verb_type:
        gloss, _ = explain_lookup_in_sentence(token, sentence, translation)
        if gloss:
            word_evidence += "　" + gloss
            if lexical_walk is None:
                lexical_walk = Walk(surface, (
                    ("对照词典的查询单位", "先辨认整个语块。" if phrase else "把台词中的写法对回词头。", lemma),
                    ("核对这个意思放进原句是否通顺", "下面是本机根据词条与语境给出的候选义。", gloss),
                ))
    if phrase:
        return Focus(lexical, word_evidence, vocab, lexical, lexical_walk, lexical_walk)
    # 五段／一段可能形另接否定或过去（如 言えなかった、泳げない、食べられなかった）。须吻合完整词形以免误判。
    group = token_group(token)
    if lemma == "言える" and surface in ("言えなかった", "言えない", "言えた"):
        lemma, group = "言う", "v5"
    if group == "v5" and lemma[-1:] in POTENTIAL_STEMS:
        suffix = POTENTIAL_STEMS[lemma[-1]]
        possible = lemma[:-1] + suffix
        if surface == possible + "なかった":
            walk = Walk(lemma, (("先得到能做的形式", f"五段词尾「{lemma[-1]}」换成「{suffix}る」。", possible + "る"),
                                ("否定能做这件事", "將る換成ない，表示不能做到。", possible + "ない"),
                                ("回顾当时的情况", "ない換成なかった。现在才同时具备『没能』和『当时』两层意思。", surface)))
            return Focus("ability", f"{lemma} → {possible}る（能）→ {possible}ない（不能）→ {surface}（当时没能）", vocab, lexical, walk, lexical_walk)
        if surface == possible + "ない":
            walk = Walk(lemma, (("先得到能做的形式", f"五段词尾「{lemma[-1]}」换成「{suffix}る」。", possible + "る"),
                                ("否定能做这件事", "將る換成ない，表示现在无法做到。", surface)))
            return Focus("ability", f"{lemma} → {possible}る（能）→ {surface}（无法）", vocab, lexical, walk, lexical_walk)
    elif group == "v1" and lemma.endswith("る"):
        stem = lemma[:-1]
        for pot_suf in ("られ", "れ"):
            if surface == stem + pot_suf + "なかった":
                walk = Walk(lemma, (("先造出可能形", f"一段动词去「る」接「{pot_suf}る」。", stem + pot_suf + "る"),
                                    ("否定这份能力", "去「る」接「ない」，表示做不到。", stem + pot_suf + "ない"),
                                    ("回顾当时情况", "「ない」换成「なかった」，表示当时没能做到。", surface)))
                return Focus("ability", f"{lemma} → {stem}{pot_suf}る（能）→ {stem}{pot_suf}ない（不能）→ {surface}（当时没能）", vocab, lexical, walk, lexical_walk)
            if surface == stem + pot_suf + "ない":
                walk = Walk(lemma, (("先造出可能形", f"一段动词去「る」接「{pot_suf}る」。", stem + pot_suf + "る"),
                                    ("否定这份能力", "去「る」接「ない」，表示做不到。", surface)))
                return Focus("ability", f"{lemma} → {stem}{pot_suf}る（能）→ {surface}（无法）", vocab, lexical, walk, lexical_walk)
    if group:
        negative = build_lesson(lemma, group, "nai")
        if negative and surface == negative.surface[:-1] + "かった":
            walk = Walk(lemma, (("先否定动作", negative.rule, negative.surface),
                                ("再放到过去", "保留否定，把ない換成なかった，交代当时没有做。", surface)))
            return Focus("negative", f"{lemma} → {negative.surface}（否定）→ {surface}（过去）", vocab, lexical, walk, lexical_walk)
    if sentence and token.start > 0:
        before_te = sentence[:token.start].rstrip()
        if before_te.endswith(("て", "で")):
            if lemma in ("くれる", "あげる", "もらう"):
                return Focus("giving_receiving", f"〜て{surface}（授受内外视点）", vocab, lexical,
                             Walk(surface, (("辨认内外方向", "确认动作恩惠是『我→外』还是『外→我』。", f"〜て{surface}"),)), lexical_walk)
            if lemma in ("くる", "来る", "いく", "行く"):
                return Focus("perspective_dir", f"〜て{surface}（方向与视点）", vocab, lexical,
                             Walk(surface, (("以说话者为原点", "朝向我／至今用てくる，远离我／今後用ていく。", f"〜て{surface}"),)), lexical_walk)
    lesson = lesson_for_token(token)
    if lesson:
        intermediate = lesson.expanded
        if lesson.form == "tara":
            intermediate = surface[:-1]
        parts = [lemma, *([intermediate] if intermediate else []), surface]
        walk = conjugation_walk(lesson)
        if lesson.form == "tara" and sentence[token.start:token.end] == surface:
            tail = re.split(r"[。！？!?…」』.\n]", sentence[token.end:], maxsplit=1)[0].strip("、，, ")
            if tail:
                final = ("找到条件成立后的后项", "现在回到原句，读出条件后面实际接着的话。", tail)
            else:
                final = ("确认后项有没有说出来", "这段字幕停在条件。结果要等接下来的对白才能确定。", "后项尚未说出")
            walk = Walk(walk.start, walk.steps + (final,))
        return Focus(FORM_TOPICS.get(lesson.form, "form"), " → ".join(parts) + "　" + FORMS[lesson.form][2],
                     vocab, lexical, walk, lexical_walk)
    if particle:
        if surface in ("よ", "ね", "ぞ", "ぜ", "か"):
            key = "stance"
        elif surface in ("は", "が"):
            key = "particle_wa_ga"
        elif surface in ("を", "に", "で", "へ"):
            key = "particle_space"
        else:
            key = "roles"
        return Focus(key, f"{surface}　{particle.role}　{particle.meaning}", vocab, lexical,
                     Walk(surface, (("看助词连接了什么", particle.meaning, vocab if vocab != surface else particle.role),)), lexical_walk)
    return Focus(lexical, word_evidence, vocab, lexical, lexical_walk, lexical_walk)


def lineage(key):
    result = [key]
    while CONCEPTS[result[-1]].parent:
        result.append(CONCEPTS[result[-1]].parent)
    return list(reversed(result))


@dataclass(frozen=True)
class AmberStage:
    """Amber.L（@amberjapanese）六阶系统自学路线中的单一阶段。"""

    stage_id: str
    order: int
    short_title: str
    full_title: str
    mindset: str
    concept_keys: tuple[str, ...]
    duration_hint: str = "每关约 3 分钟"


AMBER_STAGES: tuple[AmberStage, ...] = (
    AmberStage(
        stage_id="stage_0_kana",
        order=0,
        short_title="五十音与音调",
        full_title="Stage 0 · 五十音与音调打底",
        mindset="五十音不是零散符号表——看懂行段座标与高低音调，未来五段动词活用与听力一次打通。",
        concept_keys=("kana_rows", "kana_voicing", "pitch_accent"),
    ),
    AmberStage(
        stage_id="stage_1_skeleton",
        order=1,
        short_title="句子骨架",
        full_title="Stage 1 · 句子骨架（主要部 vs 修饰部）",
        mindset="别用中文语序从头硬翻！日语核心结论永远在最后面的「主要部」，前面全是层层叠加的「修饰部」。",
        concept_keys=("skeleton_mod", "roles", "condition", "trend"),
    ),
    AmberStage(
        stage_id="stage_2_particles",
        order=2,
        short_title="助词与修饰",
        full_title="Stage 2 · 助词思维与形容词修饰",
        mindset="助词不是死背的中文翻译，而是日本人的思考坐标：主题「は」vs 焦点「が」、静态落点「に」vs 动态舞台「で」。",
        concept_keys=("particle_wa_ga", "particle_space", "adj_modifier"),
    ),
    AmberStage(
        stage_id="stage_3_verbs",
        order=3,
        short_title="动词活用系统",
        full_title="Stage 3 · 动词语干活用系统",
        mindset="拒绝死背零散公式：先分五段・一段・不规则，保留语干不变，逐层替换词尾加上否定、可能与补助意义。",
        concept_keys=("form", "negative", "ability", "connect", "completion", "prepare"),
    ),
    AmberStage(
        stage_id="stage_4_viewpoint",
        order=4,
        short_title="视点与时态",
        full_title="Stage 4 · 视点・动词体・时态真相",
        mindset="学会用日本人镜头看事件：自他动词看谁施力、ている分清进行与结果状态、てくる／ていく／くれる看内外方向。",
        concept_keys=("pair", "state", "perspective_dir", "giving_receiving"),
    ),
    AmberStage(
        stage_id="stage_5_immersion",
        order=5,
        short_title="语感与跟读",
        full_title="Stage 5 · 母语语感・跟读与实战沉浸",
        mindset="从看懂走向听懂与说出口：搭配语块、自然口语缩音，搭配每天 10 分钟动画／游戏实战跟读。",
        concept_keys=("word", "stance", "register", "compound", "feelings", "idiom"),
    ),
)

ALL_STAGE_CONCEPT_KEYS: tuple[str, ...] = tuple(
    key for st in AMBER_STAGES for key in st.concept_keys
)

# 从逻辑概念直接对应到日本官方教材单元（完整覆盖 Amber.L 6 阶 26 个系统概念）。
COURSE_FOR_CONCEPT: dict[str, str] = {
    "kana_rows": "tufs-01", "kana_voicing": "starter-01", "pitch_accent": "starter-02",
    "skeleton_mod": "tufs-03", "roles": "tufs-08", "particle_wa_ga": "tufs-01",
    "particle_space": "tufs-08", "adj_modifier": "tufs-03",
    "form": "tufs-11", "negative": "tufs-07",
    "ability": "tufs-18", "connect": "tufs-13", "state": "tufs-12",
    "perspective_dir": "tufs-14", "giving_receiving": "tufs-20",
    "completion": "elementary02-11", "prepare": "tufs-23", "condition": "tufs-21",
    "stance": "tufs-19", "word": "tufs-03", "pair": "tufs-12", "compound": "starter-11",
    "register": "tufs-24", "feelings": "pre-intermediate-14", "trend": "elementary01-03",
    "idiom": "pre-intermediate-08",
}


def stage_for_concept(key: str) -> AmberStage | None:
    for st in AMBER_STAGES:
        if key in st.concept_keys:
            return st
    return None


def next_recommended_concept(completed: set[str]) -> str:
    """依 Amber 六阶顺序返回下一堂尚未过关的微课键名；全数通关时回到核心骨架。"""
    for key in ALL_STAGE_CONCEPT_KEYS:
        if key not in completed:
            return key
    return "skeleton_mod"


def next_concept_after(current_key: str, completed: set[str]) -> str | None:
    """完成目前关卡后，优先推往后续第一个未过关关卡（若后半部都过关则回头补前面未完成关卡）。"""
    if current_key in ALL_STAGE_CONCEPT_KEYS:
        idx = ALL_STAGE_CONCEPT_KEYS.index(current_key)
        for key in ALL_STAGE_CONCEPT_KEYS[idx + 1 :]:
            if key not in completed:
                return key
    for key in ALL_STAGE_CONCEPT_KEYS:
        if key != current_key and key not in completed:
            return key
    return None


def get_amber_roadmap_summary(completed: set[str]) -> dict[str, object]:
    """统整 Amber 六阶自学路线的整体进度、各阶完成度与今日推荐微课。"""
    valid_done = {k for k in completed if k in CONCEPTS}
    next_key = next_recommended_concept(valid_done)
    next_stage = stage_for_concept(next_key) or AMBER_STAGES[0]
    stage_rows = []
    for st in AMBER_STAGES:
        done_cnt = sum(1 for k in st.concept_keys if k in valid_done)
        tot_cnt = len(st.concept_keys)
        if done_cnt >= tot_cnt:
            state = "done"
        elif st.stage_id == next_stage.stage_id:
            state = "current"
        elif done_cnt > 0:
            state = "started"
        else:
            state = "todo"
        first_pending = next((k for k in st.concept_keys if k not in valid_done), st.concept_keys[0])
        stage_rows.append(
            {
                "stage": st,
                "done": done_cnt,
                "total": tot_cnt,
                "state": state,
                "first_pending": first_pending,
            }
        )
    step_in_stage = (
        next_stage.concept_keys.index(next_key) + 1
        if next_key in next_stage.concept_keys
        else 1
    )
    total_all = len(ALL_STAGE_CONCEPT_KEYS)
    done_all = len(valid_done)
    return {
        "done_total": done_all,
        "total": total_all,
        "percent": int(round(done_all * 100 / max(1, total_all))),
        "next_key": next_key,
        "next_concept": CONCEPTS[next_key],
        "next_stage": next_stage,
        "step_in_stage": step_in_stage,
        "stage_total": len(next_stage.concept_keys),
        "stage0_done": all(k in valid_done for k in AMBER_STAGES[0].concept_keys),
        "stages": stage_rows,
    }
