"""可离线搜索的日语要点与读法。句型、助词和活用沿用各自的资料来源。"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from weakref import WeakKeyDictionary
import json
import re
import unicodedata

from galgame_anki.core.study_map import CONCEPTS
from galgame_anki.core.verb_lesson import FORMS, GODAN_EXAMPLES, GROUP_GUIDES, build_lesson


@dataclass(frozen=True)
class Topic:
    key: str
    group: str
    title: str
    rule: str
    rows: tuple  # 日文、读音或接续、中文说明
    before: str = ""
    tags: str = ""
    sources: tuple[tuple[str, str], ...] = ()
    concept: str = ""


ONES = "零一二三四五六七八九"
READINGS = "れい いち に さん よん ご ろく なな はち きゅう".split()


def numeral(n):
    if n < 10:
        return ONES[n]
    tens, units = divmod(n, 10)
    return (ONES[tens] if tens > 1 else "") + "十" + (ONES[units] if units else "")


def number_reading(n):
    if n < 10:
        return READINGS[n]
    tens, units = divmod(n, 10)
    return (READINGS[tens] if tens > 1 else "") + "じゅう" + (READINGS[units] if units else "")


def numbered_rows(suffix, readings, chinese):
    return tuple((numeral(i) + suffix, reading, chinese.format(n=i)) for i, reading in enumerate(readings, 1))


def quantity_topics():
    group = "数字与数量"
    yield Topic("numbers", group, "数字、十进位与万进位", "先找位值，再读各位上的数。十、百、千前面的一通常省略；到了万位要读一万。",
                tuple((numeral(n), number_reading(n), str(n)) for n in range(21)) + (
                    ("零／ゼロ", "れい／ゼロ", "0"), ("四／七／九", "し／しち／く", "和特定单位连读时会用到"),
                    ("三百／六百／八百", "さんびゃく／ろっぴゃく／はっぴゃく", "300／600／800"),
                    ("三千／八千", "さんぜん／はっせん", "3000／8000"),
                    ("一万／一亿／一兆", "いちまん／いちおく／いっちょう", "一万／一亿／一兆"),
                    ("二万三千", "にまんさんぜん", "23,000")), tags="数词 数量 基数 百千万亿")
    yield Topic("counters", group, "数量词怎么选", "先找被数的东西，再菜单位，最后把数字和单位连起来读。数量可放在动词前，也可用「數量＋の」修饰名词。",
                (("切手を三枚買う。", "きってを さんまい かう", "买三张邮票。枚用来数薄片。"),
                 ("三枚の切手を買う。", "さんまいの きってを かう", "把「三张」直接放在邮票前。"),
                 ("何枚ですか。", "なんまいですか", "问几张时保留同一个单位。")), "numbers", "量词 助数词 助数词 数量 数量词 几个")
    counters = (
        ("つ", "一般物件", "个", "ひとつ ふたつ みっつ よっつ いつつ むっつ ななつ やっつ ここのつ とお", "いくつ", "不知道专用单位时常用和语数法。一至九写作数字加つ，十写「十」。"),
        ("人", "人数", "个人", "ひとり ふたり さんにん よにん ごにん ろくにん ななにん はちにん きゅうにん じゅうにん", "なんにん", "一人、二人各有读法。从三人起接にん；四人读よにん。七人也可读しちにん。"),
        ("个", "小物件", "个物件", "いっこ にこ さんこ よんこ ごこ ろっこ ななこ はっこ きゅうこ じゅっこ", "なんこ", "用于可逐个计数的小物件，例如苹果。留意一、六、八、十的促音。"),
        ("本", "细长物", "支", "いっぽん にほん さんぼん よんほん ごほん ろっぽん ななほん はっぽん きゅうほん じゅっぽん", "なんぼん", "雨伞、铅笔、瓶子常用本。比较一本、二本、三本的ぽん、ほん、ぼん。"),
        ("枚", "薄片", "张", "", "なんまい", "纸、票、照片等薄片用枚。"),
        ("册", "书刊", "本书", "いっさつ にさつ さんさつ よんさつ ごさつ ろくさつ ななさつ はっさつ きゅうさつ じゅっさつ", "なんさつ", "装订成册的书本、笔记本用册。"),
        ("台", "机器与车辆", "台", "", "なんだい", "数车辆、电脑等机器时用台。"),
        ("匹", "小动物", "只", "いっぴき にひき さんびき よんひき ごひき ろっぴき ななひき はっぴき きゅうひき じゅっぴき", "なんびき", "猫、狗、小鱼等常用匹。大型动物常用头，鸟常用羽。"),
        ("杯", "杯碗的份量", "杯", "いっぱい にはい さんばい よんはい ごはい ろっぱい ななはい はっぱい きゅうはい じゅっぱい", "なんばい", "计算饮料或盛好的饭时，以容器为单位。"),
        ("回", "次数", "次", "いっかい にかい さんかい よんかい ごかい ろっかい ななかい はっかい きゅうかい じゅっかい", "なんかい", "数动作发生几次。加目可以表示第几次。"),
        ("阶", "楼层", "楼", "いっかい にかい さんがい よんかい ごかい ろっかい ななかい はっかい きゅうかい じゅっかい", "なんがい", "问楼层用何阶。三阶常读さんがい，注意与三回的差别。"),
        ("歳", "年龄", "岁", "いっさい にさい さんさい よんさい ごさい ろくさい ななさい はっさい きゅうさい じゅっさい", "なんさい", "数年龄用歳，也常写才。二十岁有专用读法。"),
    )
    for suffix, kind, chinese, series, question, rule in counters:
        base = series.split() if series else [number_reading(i) + {"枚":"まい", "台":"だい"}[suffix] for i in range(1, 11)]
        rows = list(numbered_rows(suffix, base, "{n}" + chinese))
        if suffix == "つ":
            rows[-1] = ("十", "とお", "10个")
        if suffix == "歳":
            rows.append(("二十歳", "はたち", "20岁"))
        rows.append(("いくつ" if suffix == "つ" else "何" + suffix, question, "几" + chinese))
        yield Topic("counter-" + suffix, group, kind + "（" + suffix + "）", rule, tuple(rows), "counters", "量词 助数词")


def calendar_topics():
    group = "日历与时间"
    months = "いち に さん し ご ろく しち はち く じゅう じゅういち じゅうに".split()
    yield Topic("months", group, "月份：一年十二个月", "说日历上的月份，用数字加「がつ」。四月、七月、九月分別取し、しち、く。",
                numbered_rows("月", [n+"がつ" for n in months], "{n}月") + (("何月", "なんがつ", "几月"),), "numbers", "月份 月份表 月历")
    days = "ついたち ふつか みっか よっか いつか むいか なのか ようか ここのか とおか".split()
    for n in range(11, 32):
        special = {14:"じゅうよっか", 17:"じゅうしちにち", 19:"じゅうくにち", 20:"はつか",
                   24:"にじゅうよっか", 27:"にじゅうしちにち", 29:"にじゅうくにち"}
        days.append(special.get(n, number_reading(n)+"にち"))
    yield Topic("dates", group, "日期：一号到三十一号", "日历先说月，再说日。月初十天、十四、二十、二十四要整个辨认。问几号用何日。",
                numbered_rows("日", days, "{n}号") + (("四月一日", "しがつついたち", "4月1日"), ("何日", "なんにち", "几号／几天")), "months", "日付 日期 几号 几日")
    yield Topic("weekdays", group, "星期与周末", "取星期名称的第一个汉字，加曜日。日历上的（月）是星期一。",
                tuple((k+"曜日", r+"ようび", "星期"+c) for k,r,c in zip("月火水木金土日", "げつ か すい もく きん ど にち".split(), "一二三四五六日")) +
                (("何曜日", "なんようび", "星期几"), ("平日／周末", "へいじつ／しゅうまつ", "平日／周末")), tags="礼拜 星期天 星期日 周一 曜日")
    yield Topic("hours", group, "时刻：几点与半点", "在钟面上定位，用数字加时。四时、七时、九时分别读よじ、しちじ、くじ；24 小时制直接念十三时至二十四时。",
                numbered_rows("时", [("よ" if i == 4 else r)+"じ" for i,r in enumerate(months,1)], "{n}点") +
                tuple((numeral(h) + "时",
                       {14: "じゅうよじ", 17: "じゅうしちじ", 19: "じゅうくじ", 24: "にじゅうよじ"}.get(h, number_reading(h) + "じ"),
                       f"{h}点") for h in range(13, 25)) +
                (("零时", "れいじ", "0点／午夜"), ("午前／午后", "ごぜん／ごご", "上午／下午"), ("七时半", "しちじはん", "7点半"), ("何时", "なんじ", "几点")), "numbers", "小时 时钟 点钟 24小时制")
    minute = "いっぷん にふん さんぷん よんぷん ごふん ろっぷん ななふん はっぷん きゅうふん じゅっぷん".split()
    def read_minute(n):
        tens, unit = divmod(n,10)
        if not tens:
            return minute[unit-1]
        prefix = number_reading(tens) if tens > 1 else ""
        return prefix + ("じゅう" + minute[unit-1] if unit else minute[-1])
    yield Topic("minutes", group, "分钟：分和半怎么读", "先读几时，再读几分。「分」读ふん或ぷん。十位后若还有个位，用个位来决定结尾。",
                numbered_rows("分", [read_minute(i) for i in range(1,61)], "{n}分钟") + (("何分", "なんぷん", "几分钟"),), "hours", "时间 分钟 几分")
    elapsed = "いっ に さん よん ご ろっ なな はっ きゅう じゅっ じゅういっ じゅうに".split()
    yield Topic("monthspan", group, "期间：经过几个月", "回答「多久」时用か月（かげつ），可写作个月、カ月或ヶ月。「四月」是四月，「四か月」是四个月。",
                numbered_rows("か月", [n+"かげつ" for n in elapsed], "{n}个月") + (("何か月", "なんかげつ", "几个月"),), "months", "期间 时长 月数 几个月")
    yield Topic("durations", group, "时点与时长：几天、几周、几年", "看问题是「什么时候」或「多久」。同样写一日，日期读ついたち，一整天读いちにち。",
                (("一日", "いちにち", "1天／一整天"), ("三日间", "みっかかん", "3天"), ("四时间", "よじかん", "4小时"),
                 ("一周间", "いっしゅうかん", "1周／一个星期"), ("一年间", "いちねんかん", "1年"), ("三年目", "さんねんめ", "第3年"),
                 ("二時に会う。", "にじに あう", "两点见面。"), ("二時間待つ。", "にじかん まつ", "等两小时。")), "dates", "持续 天数 小时 星期 年份 期间")


OFFICIAL_VOLUMES = {
    "tufs": "东外大 · 从零学文法",
    "starter": "生活日语 · 入门 A1",
    "elementary01": "生活日语 · 初级一 A2",
    "elementary02": "生活日语 · 初级二 A2",
    "pre-intermediate": "生活日语 · 初中级 A2／B1",
}
VERB_SOURCE = ("东京外国语大学 · 三类动词（简中解说）",
               "https://www.coelang.tufs.ac.jp/ja/zt/gmod/contents/explanation/039.html")


@lru_cache(maxsize=1)
def _cached_official_topics() -> tuple[Topic, ...]:
    path = Path(__file__).resolve().parents[1] / "data" / "official_lessons.json"
    out: list[Topic] = []
    for course in json.loads(path.read_text(encoding="utf-8")):
        volume = course["volume"]
        previous = ""
        for number, lesson in enumerate(course["lessons"], 1):
            key = f"course-{volume}-{number:02}"
            if volume == "tufs":
                source = f"https://www.coelang.tufs.ac.jp/ja/zt/gmod/courses/c01/lesson{number:02}/"
                links = (("东京外国语大学 · 本课文法与练习（简中）", source),)
                if number == 11:
                    links += (VERB_SOURCE,)
            else:
                base = f"https://www.irodori.jpf.go.jp/{volume}"
                links = (("日本国际交流基金 · 本册课本", base + "/pdf.html"),
                         (f"第 {number} 课 · 官方听力", f"{base}/audio/lesson{number:02}.html"))
            out.append(Topic(key, OFFICIAL_VOLUMES[volume], f"第 {number} 课　{lesson['title']}",
                             lesson["explanation"], ((lesson["example"], lesson["reading"], lesson["translation"]),),
                             before=previous, sources=links, concept=lesson["concept"]))
            previous = key
    return tuple(out)


def official_topics():
    yield from _cached_official_topics()


@lru_cache(maxsize=1)
def _static_reference_topics() -> tuple[Topic, ...]:
    basics = "日语从零开始"
    topics = [
        Topic("first-verb", basics, "从「写」和「写了」认识原形、词尾和活用",
              "动词是说动作或状态的词。字典里用「書く」表示「写」，这个写法叫原形。台词中换了结尾，就能告诉你做了没、想不想做。这种改法叫活用。",
              (("手紙を書く。", "てがみを かく", "写信。「手紙」是信，「を」指出写的是什么。"),
               ("手紙を書いた。", "てがみを かいた", "写了信。「書く」的结尾「く」换成「いた」，事情已经发生了。"),
               ("手紙を書かない。", "てがみを かかない", "不写信。写的仍然是信，改的是做不做。")), tags="入门 零基础 辞书形 动词 词尾 字典形"),
        Topic("first-godan", basics, "五段是什么？用「写」听五个音", GROUP_GUIDES["v5"],
              GODAN_EXAMPLES, "first-verb", "第一类动词 五段 五十音", sources=(VERB_SOURCE,)),
        Topic("first-ichidan", basics, "一段是什么？用「吃」换三个说法", GROUP_GUIDES["v1"],
              (("食べます", "たべます", "吃。说得比较客气。"), ("食べない", "たべない", "不吃。"),
               ("食べた", "たべた", "吃了。"), ("帰る → 帰らない", "かえる → かえらない", "回家 → 不回家。「帰る」虽然也以「る」结尾，却是五段。遇到生词可以看词典标的类别。")),
              "first-godan", "第二类动词 一段 上一段 下一段", sources=(VERB_SOURCE,)),
        Topic("first-irregular", basics, "做和来怎么说？认识两组特别的动词", GROUP_GUIDES["vs"],
              (("する → した", "する → した", "做 → 做了。"), ("来る → 来ない", "くる → こない", "来 → 不来。"),
               ("来る → 来た", "くる → きた", "来 → 来了。写法一样的「来」，读音换了。")),
              "first-ichidan", "第三类动词 不规则 サ变 カ变", sources=(VERB_SOURCE,)),
        Topic("first-sentence", basics, "一句话里的名词、助词和动词", "把「猫が魚を食べた」分成三段。先问谁吃了，再问吃的是什么，最后看动作。",
              (("猫が", "ねこが", "猫。给人或东西取名字的词叫名词。「が」接在猫后面，指出是猫在吃。做动作的猫就是这句的主语。"),
               ("魚を", "さかなを", "鱼。「を」指出被吃的是鱼。像「が、を」这种接在词后、帮你看懂关系的小词叫助词。"),
               ("食べた", "たべた", "吃了。这里用动词说猫做了什么。「た」告诉你事情已经发生。")),
              "first-verb", "主语 主语 宾语 助词 名词 动词 过去 否定"),
        *quantity_topics(), *calendar_topics(),
    ]
    data = Path(__file__).resolve().parents[1] / "data" / "reference_topics.json"
    for item in json.loads(data.read_text(encoding="utf-8")):
        topics.append(Topic(**{**item, "rows": tuple(map(tuple, item["rows"]))}))
    for key, concept in CONCEPTS.items():
        topics.append(Topic("study-" + key, "逐步拆解", concept.title, concept.rule + " " + concept.contrast, (
            (concept.first, concept.first_reading, concept.first_zh),
            (concept.second, concept.second_reading, concept.second_zh),
            (concept.prompt, "", concept.solution)), "study-" + concept.parent if concept.parent else "", concept.branch))
    for key, (title, form, meaning) in FORMS.items():
        rows = []
        for verb, kind in (("食べる","v1"), ("読む","v5"), ("する","vs"), ("来る","vk")):
            lesson = build_lesson(verb, kind, key)
            if lesson:
                rows.append((lesson.surface, verb, lesson.rule))
        if rows:
            topics.append(Topic("verb-" + key, "动词活用", form + " · " + title, meaning, tuple(rows), "study-form"))
    return tuple(topics)


_GRAMMAR_TOPICS_CACHE: WeakKeyDictionary[object, tuple[Topic, ...]] = WeakKeyDictionary()


def reference_topics(grammar):
    if grammar is not None:
        cached = _GRAMMAR_TOPICS_CACHE.get(grammar)
        if cached is not None:
            return list(cached)
    topics = list(_static_reference_topics())
    if grammar is not None:
        for p in grammar.particles.values():
            topics.append(Topic("particle-" + p.surface, "助词", p.surface + " · " + p.role, p.meaning,
                                ((p.surface, p.formula, p.role),), "study-roles", p.level))
        for p in grammar.patterns:
            topics.append(Topic("pattern-" + p["id"], "句型 · " + p["category"], p["name"], p["meaning"],
                                ((p["example"], p["formula"], p["meaning"]),), tags=p["level"]))
    topics.extend(_cached_official_topics())
    if grammar is not None:
        try:
            _GRAMMAR_TOPICS_CACHE[grammar] = tuple(topics)
        except TypeError:
            pass
    return topics


# 同一条目可从中文数字、阿拉伯数字、简繁中文、片假名、罗马音及常见输入形式查到。
_DIGITS = "〇一二三四五六七八九"
_EXTRA_NORM = str.maketrans("两兩週", "二二周")
_FIELD_TOKEN_SPLIT_RE = re.compile(r"[\s/／()（）·・、，,；;。]+")


def _decimal(match):
    value = match.group().replace("零", "〇")
    if "十" in value:
        if value.count("十") != 1:
            return value
        tens, ones = value.split("十")
        if len(tens) > 1 or len(ones) > 1:
            return value
        return str((_DIGITS.index(tens) if tens else 1) * 10 + (_DIGITS.index(ones) if ones else 0))
    return "".join(str(_DIGITS.index(c)) for c in value)


def normalized(value):
    from galgame_anki.core.zh_convert import to_simplified_zh

    value = unicodedata.normalize("NFKC", value or "")
    value = to_simplified_zh(value)
    value = value.casefold()
    value = re.sub(r"(?<=\d),(?=\d)", "", value)
    value = value.translate(_EXTRA_NORM)
    for variant in ("ヶ月", "个月", "カ月", "ヵ月"):
        value = value.replace(variant, "か月")
    value = "".join(chr(ord(c)-96) if "ァ" <= c <= "ヶ" else c for c in value)
    # 保护「五十音」不被转为「50音」
    return re.sub(r"[〇零一二三四五六七八九十]+(?!音)", _decimal, value)


class ReferenceIndex:
    def __init__(self, grammar):
        self.topics = {t.key: t for t in reference_topics(grammar)}
        self.terms = {}
        for t in self.topics.values():
            norm_rows = []
            row_atoms = []
            for r in t.rows:
                nr = tuple(normalized(c) for c in r)
                norm_rows.append(nr)
                atoms: set[str] = set()
                for f in nr:
                    atoms.add(f)
                    for part in _FIELD_TOKEN_SPLIT_RE.split(f):
                        if part:
                            atoms.add(part)
                row_atoms.append(atoms)
            title_norm = normalized(t.title)
            title_atoms = {p for p in _FIELD_TOKEN_SPLIT_RE.split(title_norm) if p}
            self.terms[t.key] = (
                title_norm,
                title_atoms,
                normalized(t.tags + " " + t.group),
                norm_rows,
                row_atoms,
                normalized(t.rule),
            )

    def date_parts(self, query):
        """未指定年份的月日允许闰日，不将月份或日期错当期间。"""
        match = re.fullmatch(r"(\d{1,2})月(\d{1,2})[日号號]", normalized(query).strip())
        if not match:
            return None
        month, day = map(int, match.groups())
        last_days = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
        if 1 <= month <= 12 and 1 <= day <= last_days[month - 1]:
            return month, day
        return None

    def find(self, query, *, course_only=False):
        """传回条目与该页最相关的列；精确命中的助词、词头、数字或读音优先于子字串命中。"""
        date = self.date_parts(query)
        if date and not course_only:
            month, day = date
            return [("dates", day - 1), ("months", month - 1)]
        terms = normalized(query).split()
        matches = []
        for key, (title, title_atoms, tags, rows, row_atoms, rule) in self.terms.items():
            if course_only and not key.startswith("course-"):
                continue
            if not terms:
                matches.append((0, 0, key, None))
                continue
            scores = []
            best_row = None
            best_score = 0
            for i, (fields, atoms) in enumerate(zip(rows, row_atoms)):
                row_score = 0
                for term in terms:
                    if term in fields:
                        row_score += 8
                    elif term in atoms:
                        row_score += 6
                    elif any(term in f for f in fields):
                        row_score += 2
                if row_score > best_score:
                    best_row, best_score = i, row_score

            is_exact_particle = len(terms) == 1 and key == "particle-" + terms[0]
            for term in terms:
                if is_exact_particle or term == title:
                    score = 16
                elif term in title_atoms:
                    score = 13
                elif any(term in fields for fields in rows):
                    score = 11
                elif any(term in atoms for atoms in row_atoms):
                    score = 9
                elif term in title:
                    score = 7
                elif term in tags:
                    score = 5
                elif any(term in field for fields in rows for field in fields):
                    score = 3
                elif term in rule:
                    score = 1
                else:
                    break
                scores.append(score)
            if len(scores) == len(terms):
                # 基础主题（数字／日历／假名／助词／逐步拆解）在同分时优先于大量句型子字串
                group_tiebreak = 1 if key.startswith("pattern-") else 0
                matches.append((-sum(scores), group_tiebreak, key, best_row))
        matches.sort(key=lambda m: (m[0], m[1]))
        return [(key, row) for _, _, key, row in matches]


_INDEX_CACHE: dict[tuple[int, int], ReferenceIndex] = {}


def get_reference_index(grammar) -> ReferenceIndex:
    """快取 ReferenceIndex，避免每次打开语法与词汇地图时重复建构索引。"""
    cache_key = (id(grammar), len(getattr(grammar, "patterns", ())))
    cached = _INDEX_CACHE.get(cache_key)
    if cached is None:
        cached = ReferenceIndex(grammar)
        _INDEX_CACHE[cache_key] = cached
    return cached
