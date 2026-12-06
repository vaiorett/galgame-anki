"""以當前台詞為索引的語法與詞彙關係。只用可核對的詞形或實際相鄰的詞組。"""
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


# 對齊 Amber.L (@amberjapanese) 語言學架構：零基礎打底 ＋ 五大系統邏輯軸（共 6 階 26 關）
_B_FOUNDATION = "⓪ 五十音與音調打底"
_B_SKELETON = "① 句子骨架（主要部 vs 修飾部）"
_B_PARTICLE = "② 助詞思維與修飾"
_B_VERB = "③ 動詞語幹活用系統"
_B_VIEW = "④ 視點・動詞體・時態真相"
_B_NUANCE = "⑤ 語感與母語者自然度"

CONCEPTS = {
    # === Stage 0：五十音與音調打底 ===
    "kana_rows": Concept(_B_FOUNDATION, "五十音行段規律（動詞活用鑰匙）", "", "別死背 46 個零散符號！五十音是『5 個母音（あいうえお段）× 子音行』的座標表——日後五段動詞活用，全靠這 5 個段位上下移動。",
        "書く → 書かない（か段）", "書く → 書きます（き段）", "「く（u段）」往上移到「か（a段）」接ない表否定，移到「き（i段）」接ます表禮貌；看懂行段座標，動詞變化不必死背。",
        "五段動詞「行く（いく）」的詞尾「く」往下移到 e 段（能去）會變成哪個音？", "け → 行ける（能去）。か・き・く・け・こ 正好對應五個活用段！", "gmod/", "寫 → 不寫（u段 → a段）。", "寫 → 寫（禮貌：u段 → i段）。",
        "かく → かかない", "かく → かきます"),
    "kana_voicing": Concept(_B_FOUNDATION, "清濁音・促音・長音節拍", "kana_rows", "日語是嚴格算拍子的語言（モーラ）：促音「っ」佔一整拍停頓、長音拉長一拍，漏拍或濁音混掉會變成完全不同的詞。",
        "きて（2 拍）", "きって（3 拍）", "「きて」是 ki-te 兩拍（來吧）；「きって」中間多了促音小「っ」停頓一拍成 ki-Q-te（郵票／切）。長音同理：おばさん（阿姨）vs おばあさん（奶奶）。",
        "「おじさん」和「おじいさん」差在一個長音「い」，意思各自是什麼？", "おじさん＝叔叔／大叔；おじいさん＝爺爺。長短拍直接改變詞義。", "gmod/", "來吧（来て · 2 拍）。", "郵票／請切開（切手／切って · 3 拍）。",
        "き・て", "き・っ・て"),
    "pitch_accent": Concept(_B_FOUNDATION, "高低音調直覺（平板・頭高・尾高）", "kana_voicing", "日語不是中文四聲，而是『高／低』兩階落差：[0] 平板低起高平不降，[1] 頭高第一拍降，[2] 以上在該拍後下降。",
        "あめ [1]（雨 · 高→低）", "あめ [0]（糖果 · 低→高）", "同樣讀音「あめ」，頭高 [1] 是天空下的雨；平板 [0] 是吃的糖果。看動漫跟讀時跟著高低線模仿，就能快速聽出母語節奏。",
        "音調「はし [1]（高→低）」和「はし [2]（低→高→低）」，哪一個是吃飯用的『筷子』？", "はし [1]（頭高）是筷子；はし [2]（尾高）是橋。", "gmod/", "雨（第一拍高、第二拍降）。", "糖果（第一拍低、第二拍升平）。",
        "あ↘め [1]", "あ↗め [0]"),

    # === 軸一：句子骨架（主要部 vs 修飾部） ===
    "skeleton_mod": Concept(_B_SKELETON, "主要部 vs 修飾部拆解", "", "日語核心結論永遠在句尾『主要部』；前方所有形容詞、子句與助詞片語都是限定它的『修飾部』。",
        "友達に声をかけた。", "昨日駅で偶然会った友達に声をかけた。", "不管句子拉得多長，先跳到句尾抓主要部「声をかけた（搭話了）」，再回頭看「昨日駅で偶然会った」如何修飾「友達」。",
        "長句「昨日買ったとても高い本をなくした」的核心結論（主要部）是什麼？", "本をなくした（把書弄丟了）。前面全在修飾是哪一本書。", "gmod/", "向朋友搭話了。", "向昨天在車站偶遇的朋友搭話了。",
        "ともだちに こえを かけた", "きのう えきで ぐうぜん あった ともだちに こえを かけた"),
    "roles": Concept(_B_SKELETON, "誰對什麼做什麼", "skeleton_mod", "鎖定句尾主要部動作後，再看前面每個名詞透過哪個格助詞接到動作。",
        "猫が魚を食べる。", "魚が餌を食べる。", "先讀句尾「魚を食べる」就是吃魚。再看前面的「猫が」，就知道是貓在吃。第二句換成「魚が」，吃東西的主體就換成魚。",
        "「猫が魚を食べる」裡，哪個字告訴你魚是被吃的？", "を。整組讀成「魚を食べる」。", "gmod/", "貓吃魚。", "魚吃飼料。",
        "ねこが さかなを たべる", "さかなが えさを たべる"),
    "condition": Concept(_B_SKELETON, "把前句當作條件", "roles", "日語條件子句放在前方當修飾前提：「開いた」加「ら」成「開いたら」，修飾後半句的結果。",
        "ドアが開いた。", "ドアが開いたら、入って。", "前句單純陳述門開了；後句把「開門」設成進入的前提條件，真正結論仍在後半句。",
        "「地球が壊れたら…」有沒有說地球已經壞了？", "沒有。這裡提出「要是地球毀了……」的假設前提，結果由後半句交代。", "gmod/", "門開了。", "門開了就進來。",
        "ドアが あいた", "ドアが あいたら、はいって"),
    "trend": Concept(_B_SKELETON, "變化往哪裡發展", "roles", "把表示變化的動詞放在「一方だ」前面，讓整個趨勢修飾結尾判斷。",
        "不安が募った。", "不安は募る一方だ。", "第一句回顧不安加深了；第二句用「一方だ」強調同一趨勢仍在持續發展。",
        "用「増える」說工作量一直在增加。", "仕事は増える一方だ。", "gmod/", "越來越不安了。", "心裡的不安還在不斷加深。",
        "ふあんが つのった", "ふあんは つのる いっぽうだ"),

    # === 軸二：助詞思維（非死背翻譯） ===
    "particle_wa_ga": Concept(_B_PARTICLE, "は（主題）vs が（焦點）", "", "「は」拉出大方向主題或隱含對比；「が」把聚光燈打在前面的名詞（新資訊、疑問焦點、自然現象）。",
        "私は行きます。", "私が行きます。", "「私は」先交代『說到我呢』，重點在後面的『要去』；「私が」把焦點鎖定在『是我（不是別人）要去』。",
        "別人問「誰が作ったの？」時，回答『是我做的』要用「私は」還是「私が」？", "私が作りました。回答疑問詞的焦點新資訊要用「が」。", "gmod/", "（說到我）我要去。", "（是我）要去。",
        "わたしは いきます", "わたしが いきます"),
    "particle_space": Concept(_B_PARTICLE, "を・に・で 動作與空間方向", "particle_wa_ga", "別把助詞死背成中文『在／把』，要看空間方向：を＝受力對象或穿越、に＝落點與靜態存在、で＝動態活動舞台與手段。",
        "部屋にいる。", "部屋で勉強する。", "單純存在於空間（いる／ある）是靜態落點用「に」；在空間裡執行動作（勉強する）是動態舞台用「で」。",
        "『在車站等朋友』因為『等』是動作，車站後面要用「に」還是「で」？", "駅で待つ。動態動作的發生地點用「で」。", "gmod/", "在房間裡。", "在房間讀書。",
        "へやに いる", "へやで べんきょうする"),
    "adj_modifier": Concept(_B_PARTICLE, "い形容詞 vs な形容詞修飾", "particle_space", "修飾名詞永遠放前面：い形容詞直接「〜い＋名詞」；な形容詞修飾名詞時一定要補上連結器「な」。",
        "広い部屋。", "静かな部屋。", "「広い」是い形容詞直接接名詞；「静か」是な形容詞，接名詞必補「な」。注意「きれい／有名」雖以い結尾卻屬於な形容詞！",
        "想說『美麗的花』，「きれい」是な形容詞，應說「きれいの花」還是「きれいな花」？", "きれいな花。な形容詞修飾名詞固定加「な」，不加「の」。", "gmod/", "寬敞的房間。", "安靜的房間。",
        "ひろい へや", "しずかな へや"),

    # === 軸三：動詞語幹活用系統 ===
    "form": Concept(_B_VERB, "語幹不變，系統化換詞尾", "", "不死背零散口訣：先分清五段／一段／不規則，保留詞幹不變，只替換詞尾段音來加一層語法意義。",
        "明日、行く。", "昨日、行った。", "動作原形都是「行く」，第二句只把五段詞尾「く」依音便換成「った」，事件就落定在已發生。",
        "把「昨日、帰る」改成已經回家了。", "昨日、帰った。", "gmod/", "明天去。", "昨天去了。",
        "あした、いく", "きのう、いった"),
    "negative": Concept(_B_VERB, "否定與過去疊層", "form", "否定與過去不是背兩套表，而是逐層疊加：先切到未然形＋「ない」，再把「ない」換「なかった」。",
        "本音を言わない。", "本音を言わなかった。", "「言わない」是不說。「言わなかった」是在否定層上再疊一層過去，回顧當時沒說。",
        "「沒去」和「不去」怎麼區分？", "行かない＝不去；行かなかった＝那次沒去。", "gmod/", "不說真心話。", "那時沒說真心話。",
        "ほんねを いわない", "ほんねを いわなかった"),
    "ability": Concept(_B_VERB, "沒做，還是沒能做到", "negative", "能力（可能形）同樣走一段動詞邏輯再疊否定與過去，一步一層清楚拆解。",
        "本音を言わなかった。", "本音を言えなかった。", "前句只說當時沒說（意志）。後句多了可能形，變成『當時沒能說出口（能力或情境受限）』。",
        "如果知道答案，卻緊張得說不出口，應選哪句？", "言えなかった。言う → 言える（能說）→ 言えない → 言えなかった。", "dmod/lp/15_1_1.html", "那時沒說真心話。", "那時沒能說出真心話。",
        "ほんねを いわなかった", "ほんねを いえなかった"),
    "connect": Concept(_B_VERB, "て形連接與補助動詞", "form", "「て／で」是動詞的萬用接頭：看到它別急著翻譯，往後看它接了另一個動作、請求，還是補助動詞。",
        "座って、話す。", "座ってください。", "「座って」接「話す」是先後連續動作；接「ください」則轉為禮貌請求。",
        "「待って」後面接什麼可以明確表示禮貌請求？", "待ってください。", "dmod/lp/21_1_1.html", "坐下來說話。", "請坐。",
        "すわって、はなす", "すわって ください"),
    "completion": Concept(_B_VERB, "做完或懊惱（てしまう）", "connect", "「てしまう」把焦點放在難以挽回的結果（徹底完成或懊惱），口語縮約為「ちゃう／じゃう」。",
        "全部読んだ。", "全部読んじゃった。", "兩句都說讀完。後句透過「じゃった」讓『竟然全讀完了／一口氣讀光』的結果感更強烈。",
        "「食べちゃった」還原成沒有縮約的寫法。", "食べてしまった。", "gmod/", "全都讀了。", "全都讀完啦。",
        "ぜんぶ よんだ", "ぜんぶ よんじゃった"),
    "prepare": Concept(_B_VERB, "事先準備（ておく）", "connect", "「ておく」強調為了接下來方便而提前做好，或讓狀態暫時維持；口語常縮成「とく／どく」。",
        "資料を読んで。", "先に資料を読んどいて。", "後句多了「為了待會兒而事先讀好」的準備語感。",
        "「買っとく」省略前怎麼說？", "買っておく。", "gmod/", "讀一下資料。", "先把資料讀一下。",
        "しりょうを よんで", "さきに しりょうを よんどいて"),

    # === 軸四：視點・動詞體・時態真相 ===
    "pair": Concept(_B_VIEW, "自動詞 vs 他動詞", "", "日語極度重視事件視角：描述事物自己發生變化用『自動詞＋が』；強調某人施力操作用『他動詞＋を』。",
        "窓が開く。", "窓を開ける。", "前句站在旁觀視角說窗戶自己打開了（が）；後句站在施動者視角說有人把窗打開（を）。",
        "把「ドアが閉まる」改成『把門關上』。", "ドアを閉める。", "vmod/", "窗戶打開了。", "把窗戶打開。",
        "まどが あく", "まどを あける"),
    "state": Concept(_B_VIEW, "ている：進行 vs 結果狀態", "pair", "「ている」絕不等於英文 -ing！持續動詞（食べる）表『正在做』，但瞬間變化動詞（死ぬ／開く／知る）表『已經…了的結果狀態』。",
        "今、ご飯を食べている。", "彼はもう死んでいる。", "「食べる」是持續動作→正在吃；「死ぬ」是瞬間變化→已經死了（結果狀態），絕不能翻成『正在死』！",
        "「知っている」和「窓が開いている」是在說正在進行，還是已經完成的結果狀態？", "結果狀態：已經知道、窗戶已經開著。", "gmod/", "現在正在吃飯。", "他已經死了。",
        "いま、ごはんを たべている", "かれは もう しんでいる"),
    "perspective_dir": Concept(_B_VIEW, "てくる／ていく 方向視點", "pair", "以說話者（我／現在）為原點：朝向我或從過去演變至今用「〜てくる」；遠離我或往未來持續用「〜ていく」。",
        "友達がこっちに歩いてきた。", "これからも続けていく。", "第一句動作朝向說話者靠近（てきた）；第二句從現在邁向未來持續下去（ていく）。",
        "天氣『從以前到現在越來越冷了』，要用「寒くなってきた」還是「寒くなっていった」？", "寒くなってきた。變化一路來到「現在」這個說話者原點，用「てきた」。", "gmod/", "朋友朝這邊走過來了。", "今後也會繼續堅持下去。",
        "ともだちが こっちに あるいてきた", "これからも つづけていく"),
    "giving_receiving": Concept(_B_VIEW, "授受與內外視點", "perspective_dir", "日語把人際分成『己方（うち）』與『外人（そと）』：我給外用「あげる」、外給我用「くれる」、我從對方得到用「もらう」。",
        "友達が本を貸してくれた。", "友達に本を貸してもらった。", "兩句事實相同，但「くれた」以朋友為主語強調對方的好意；「もらった」以我為主語強調我獲得幫忙。",
        "對方主動幫了我忙，想以對方為主語表達感謝，要用「てあげた」還是「てくれた」？", "てくれた（對方朝己方施惠）。", "dmod/lp/", "朋友借我書了（感謝對方好意）。", "我請朋友借了我書。",
        "ともだちが ほんを かしてくれた", "ともだちに ほんを かしてもらった"),

    # === 軸五：語感與母語者自然度 ===
    "word": Concept(_B_NUANCE, "詞義與高頻搭配", "", "高頻動詞（かける／つく／取る）離開語境無法翻準，要把「名詞＋助詞＋動詞」當作一整組來記。",
        "声をかける。", "時間をかける。", "同一個「かける」，配「声を」是打招呼，配「時間を」是花費時間；換搭配詞，詞義跟著位移。",
        "「電話をかける」和「眼鏡をかける」各自是什麼意思？", "打電話；戴眼鏡。", "vmod/", "打招呼、搭話。", "花費時間。",
        "こえを かける", "じかんを かける"),
    "stance": Concept(_B_NUANCE, "教科書 vs 母語者口語態度", "word", "語法正確不等於母語自然！真實對話常省掉助詞、把「のだ」縮成「んだ」，並靠句尾「よ／ね／じゃん」傳達立場。",
        "待っていたのです。", "待ってたんだよ。", "前句教科書完整體 100% 正確但略顯生硬；後句是日本人日常自然口語，縮音並帶出想向對方解釋的情緒。",
        "想自然地向朋友解釋『我剛才一直在等啊』，「待ってた」後面常加什麼？", "んだよ（のだ＋よ 的自然口語形）。", "dmod/lp/", "我剛才一直在等（書面完整體）。", "我剛才一直在等啊（自然口語）。",
        "まっていたのです", "まってたんだよ"),
    "register": Concept(_B_NUANCE, "對誰說，怎麼切換距離", "stance", "日語句尾直接標記人際距離：親近用普通體（ごめん／食べる），對不熟或長輩切敬體（すみません／食べます）。",
        "遅れてごめん。", "遅れてすみません。", "兩句都為遲到致歉。第一句適合朋友；第二句保留禮貌距離。「すみません」也常用來禮貌叫住陌生人。",
        "要叫住一位陌生人問路，開頭可以怎麼說？", "すみません、駅はどこですか。", "dmod/lp/", "遲到了，對不起。", "不好意思，我遲到了。",
        "おくれて ごめん", "おくれて すみません"),
    "compound": Concept(_B_NUANCE, "拆開複合詞（右核心）", "word", "漢字複合詞與名詞結構一致：右邊決定本質類別，左邊限定它的場合或種類。",
        "入学式に出る。", "卒業式に出る。", "兩者核心都在右側的「式（典禮）」。前面換成入学或卒業，就精準切換了典禮種類。",
        "在『入學典禮』和『畢業典禮』兩個詞中，共通的核心成分是什麼？", "式（しき）。入学式（にゅうがくしき）、卒業式（そつぎょうしき）。", "vmod/", "參加入學典禮。", "參加畢業典禮。",
        "にゅうがくしきに でる", "そつぎょうしきに でる"),
    "feelings": Concept(_B_NUANCE, "細微語感：気持ち・気分・本音", "word", "中文常都翻成『心情』，但日語區分持續的心意（気持ち）、當下情緒氣氛（気分）與未說出口的真心話（本音）。",
        "気持ちを伝える。", "本音を言う。", "前句重在傳達心意，後句重在說出藏著的真心話。形容當下身體或心情狀態則常用「気分」。",
        "「平常沒說出口的真話」用「気分」還是「本音」更合適？", "本音。例如「やっと本音を言えた」。", "vmod/", "表達自己的心意。", "說出真心話。",
        "きもちを つたえる", "ほんねを いう"),
    "idiom": Concept(_B_NUANCE, "語塊與固定慣用表達", "word", "看到慣用語先整體取義，不要逐字直譯（如「息を殺す」不是殺死呼吸，而是屏住呼吸），再看結尾動詞活用。",
        "息を殺して待つ。", "気を遣って話す。", "「息を殺す」是屏住呼吸；「気を遣う」是顧慮對方感受。兩者都應整組當作一個詞塊記憶。",
        "「息を殺して待つ」裡，等待時做了什麼？", "屏住呼吸。這裡的殺す和息を一起構成慣用說法。", "vmod/", "屏住呼吸等待。", "顧慮對方的感受，小心地說話。",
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
COMPOUNDS = {"入学式": "入学（入學）＋式（典禮）", "卒業式": "卒業（畢業）＋式（典禮）",
             "図書館": "図書（圖書）＋館（場所）", "映画館": "映画（電影）＋館（場所）"}
_COMPOUND_SUFFIX_GLOSS = {
    "式": "典禮／方式", "館": "場館／建築", "場": "場所", "室": "房間／室",
    "屋": "店鋪／人物", "店": "商店", "駅": "車站", "校": "學校",
    "力": "能力／力量", "感": "感覺／感受", "性": "性質",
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
    """辨認完整複合詞或被 Janome 拆開的相鄰複合名詞（如 入学＋式 → 入学式）。"""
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
        vocab += f"　↔　{PAIRS[lemma][0]}（自他對照）"
    lexical_walk = None
    if lexical == "pair":
        other, case_marker = PAIRS[lemma]
        left, _, right = vocab.partition("　↔　")
        perspective = ("從事物本身的變化，改看有人對它做了什麼。" if case_marker == "が"
                       else "從有人對事物做了什麼，改看事物本身的變化。")
        lexical_walk = Walk(surface, (
            ("找出原形與搭配", f"這個用法的原形是「{lemma}」，常用「{case_marker}」標出發生變化的事物。", left),
            ("改變描述視角", perspective + f"換用另一個動詞「{other}」。", right or other),
        ))
    elif lexical == "compound" and compound_hit is not None:
        lexical_walk = Walk(compound_hit[0], (("找出兩個成分", "先看右側核心，再看左側限定它的種類。", compound_hit[1]),
                                              ("合回一個詞", "用右側的類別理解整個詞。", compound_hit[0])))
    elif vocab != lemma and not phrase:
        lexical_walk = Walk(lemma, (("找回台詞裡的形式", "把詞典裡的詞放回它真正出現的位置。", surface),
                                   ("連同相鄰詞一起讀", "助詞把前面的詞接到後面的動作。", vocab)))
    if tokens and token.end > token.start:
        tail = "".join(t.surface for t in tokens if t.start >= token.end)
        if token.verb_type and tail.startswith("一方だ"):
            return Focus("trend", surface + "一方だ", vocab, lexical, Walk(surface, (("確認變化動詞", "用原形來說變化的方向。", lemma), ("指出趨勢持續", "原形加上一方だ，表示這個變化還在繼續。", surface + "一方だ"))), lexical_walk)
    word_evidence = f"{surface} → {lemma}" if surface != lemma else surface
    if phrase or lexical != "word" or not token.verb_type:
        gloss, _ = explain_lookup_in_sentence(token, sentence, translation)
        if gloss:
            word_evidence += "　" + gloss
            if lexical_walk is None:
                lexical_walk = Walk(surface, (
                    ("對照詞典的查詢單位", "先辨認整個語塊。" if phrase else "把台詞中的寫法對回詞頭。", lemma),
                    ("核對這個意思放進原句是否通順", "下面是本機根據詞條與語境給出的候選義。", gloss),
                ))
    if phrase:
        return Focus(lexical, word_evidence, vocab, lexical, lexical_walk, lexical_walk)
    # 五段／一段可能形另接否定或過去（如 言えなかった、泳げない、食べられなかった）。須吻合完整詞形以免誤判。
    group = token_group(token)
    if lemma == "言える" and surface in ("言えなかった", "言えない", "言えた"):
        lemma, group = "言う", "v5"
    if group == "v5" and lemma[-1:] in POTENTIAL_STEMS:
        suffix = POTENTIAL_STEMS[lemma[-1]]
        possible = lemma[:-1] + suffix
        if surface == possible + "なかった":
            walk = Walk(lemma, (("先得到能做的形式", f"五段詞尾「{lemma[-1]}」換成「{suffix}る」。", possible + "る"),
                                ("否定能做這件事", "將る換成ない，表示不能做到。", possible + "ない"),
                                ("回顧當時的情況", "ない換成なかった。現在才同時具備『沒能』和『當時』兩層意思。", surface)))
            return Focus("ability", f"{lemma} → {possible}る（能）→ {possible}ない（不能）→ {surface}（當時沒能）", vocab, lexical, walk, lexical_walk)
        if surface == possible + "ない":
            walk = Walk(lemma, (("先得到能做的形式", f"五段詞尾「{lemma[-1]}」換成「{suffix}る」。", possible + "る"),
                                ("否定能做這件事", "將る換成ない，表示現在無法做到。", surface)))
            return Focus("ability", f"{lemma} → {possible}る（能）→ {surface}（無法）", vocab, lexical, walk, lexical_walk)
    elif group == "v1" and lemma.endswith("る"):
        stem = lemma[:-1]
        for pot_suf in ("られ", "れ"):
            if surface == stem + pot_suf + "なかった":
                walk = Walk(lemma, (("先造出可能形", f"一段動詞去「る」接「{pot_suf}る」。", stem + pot_suf + "る"),
                                    ("否定這份能力", "去「る」接「ない」，表示做不到。", stem + pot_suf + "ない"),
                                    ("回顧當時情況", "「ない」換成「なかった」，表示當時沒能做到。", surface)))
                return Focus("ability", f"{lemma} → {stem}{pot_suf}る（能）→ {stem}{pot_suf}ない（不能）→ {surface}（當時沒能）", vocab, lexical, walk, lexical_walk)
            if surface == stem + pot_suf + "ない":
                walk = Walk(lemma, (("先造出可能形", f"一段動詞去「る」接「{pot_suf}る」。", stem + pot_suf + "る"),
                                    ("否定這份能力", "去「る」接「ない」，表示做不到。", surface)))
                return Focus("ability", f"{lemma} → {stem}{pot_suf}る（能）→ {surface}（無法）", vocab, lexical, walk, lexical_walk)
    if group:
        negative = build_lesson(lemma, group, "nai")
        if negative and surface == negative.surface[:-1] + "かった":
            walk = Walk(lemma, (("先否定動作", negative.rule, negative.surface),
                                ("再放到過去", "保留否定，把ない換成なかった，交代當時沒有做。", surface)))
            return Focus("negative", f"{lemma} → {negative.surface}（否定）→ {surface}（過去）", vocab, lexical, walk, lexical_walk)
    if sentence and token.start > 0:
        before_te = sentence[:token.start].rstrip()
        if before_te.endswith(("て", "で")):
            if lemma in ("くれる", "あげる", "もらう"):
                return Focus("giving_receiving", f"〜て{surface}（授受內外視點）", vocab, lexical,
                             Walk(surface, (("辨認內外方向", "確認動作恩惠是『我→外』還是『外→我』。", f"〜て{surface}"),)), lexical_walk)
            if lemma in ("くる", "来る", "いく", "行く"):
                return Focus("perspective_dir", f"〜て{surface}（方向與視點）", vocab, lexical,
                             Walk(surface, (("以說話者為原點", "朝向我／至今用てくる，遠離我／今後用ていく。", f"〜て{surface}"),)), lexical_walk)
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
                final = ("找到條件成立後的後項", "現在回到原句，讀出條件後面實際接著的話。", tail)
            else:
                final = ("確認後項有沒有說出來", "這段字幕停在條件。結果要等接下來的對白才能確定。", "後項尚未說出")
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
                     Walk(surface, (("看助詞連接了什麼", particle.meaning, vocab if vocab != surface else particle.role),)), lexical_walk)
    return Focus(lexical, word_evidence, vocab, lexical, lexical_walk, lexical_walk)


def lineage(key):
    result = [key]
    while CONCEPTS[result[-1]].parent:
        result.append(CONCEPTS[result[-1]].parent)
    return list(reversed(result))


@dataclass(frozen=True)
class AmberStage:
    """Amber.L（@amberjapanese）六階系統自學路線中的單一階段。"""

    stage_id: str
    order: int
    short_title: str
    full_title: str
    mindset: str
    concept_keys: tuple[str, ...]
    duration_hint: str = "每關約 3 分鐘"


AMBER_STAGES: tuple[AmberStage, ...] = (
    AmberStage(
        stage_id="stage_0_kana",
        order=0,
        short_title="五十音與音調",
        full_title="Stage 0 · 五十音與音調打底",
        mindset="五十音不是零散符號表——看懂行段座標與高低音調，未來五段動詞活用與聽力一次打通。",
        concept_keys=("kana_rows", "kana_voicing", "pitch_accent"),
    ),
    AmberStage(
        stage_id="stage_1_skeleton",
        order=1,
        short_title="句子骨架",
        full_title="Stage 1 · 句子骨架（主要部 vs 修飾部）",
        mindset="別用中文語序從頭硬翻！日語核心結論永遠在最後面的「主要部」，前面全是層層疊加的「修飾部」。",
        concept_keys=("skeleton_mod", "roles", "condition", "trend"),
    ),
    AmberStage(
        stage_id="stage_2_particles",
        order=2,
        short_title="助詞與修飾",
        full_title="Stage 2 · 助詞思維與形容詞修飾",
        mindset="助詞不是死背的中文翻譯，而是日本人的思考座標：主題は vs 焦點が、靜態落點に vs 動態舞台で。",
        concept_keys=("particle_wa_ga", "particle_space", "adj_modifier"),
    ),
    AmberStage(
        stage_id="stage_3_verbs",
        order=3,
        short_title="動詞活用系統",
        full_title="Stage 3 · 動詞語幹活用系統",
        mindset="拒絕死背零散公式：先分五段・一段・不規則，保留語幹不變，逐層替換詞尾加上否定、可能與補助意義。",
        concept_keys=("form", "negative", "ability", "connect", "completion", "prepare"),
    ),
    AmberStage(
        stage_id="stage_4_viewpoint",
        order=4,
        short_title="視點與時態",
        full_title="Stage 4 · 視點・動詞體・時態真相",
        mindset="學會用日本人鏡頭看事件：自他動詞看誰施力、ている分清進行與結果狀態、てくる／ていく／くれる看內外方向。",
        concept_keys=("pair", "state", "perspective_dir", "giving_receiving"),
    ),
    AmberStage(
        stage_id="stage_5_immersion",
        order=5,
        short_title="語感與跟讀",
        full_title="Stage 5 · 母語語感・跟讀與實戰沉浸",
        mindset="從看懂走向聽懂與說出口：搭配語塊、自然口語縮音，搭配每天 10 分鐘動畫／遊戲實戰跟讀。",
        concept_keys=("word", "stance", "register", "compound", "feelings", "idiom"),
    ),
)

ALL_STAGE_CONCEPT_KEYS: tuple[str, ...] = tuple(
    key for st in AMBER_STAGES for key in st.concept_keys
)


def stage_for_concept(key: str) -> AmberStage | None:
    for st in AMBER_STAGES:
        if key in st.concept_keys:
            return st
    return None


def next_recommended_concept(completed: set[str]) -> str:
    """依 Amber 六階順序回傳下一堂尚未過關的微課鍵名；全數通關時回到核心骨架。"""
    for key in ALL_STAGE_CONCEPT_KEYS:
        if key not in completed:
            return key
    return "skeleton_mod"


def next_concept_after(current_key: str, completed: set[str]) -> str | None:
    """完成目前關卡後，優先推往後續第一個未過關關卡（若後半部都過關則回頭補前面未完成關卡）。"""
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
    """統整 Amber 六階自學路線的整體進度、各階完成度與今日推薦微課。"""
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
