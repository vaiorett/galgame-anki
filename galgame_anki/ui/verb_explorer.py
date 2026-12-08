"""可切换动词与表达目的的词尾对照。"""
from html import escape

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QTextBrowser, QVBoxLayout, QWidget

from galgame_anki.core.verb_lesson import EXAMPLES, FORMS, GROUP_GUIDES, GROUPS, VerbLesson, build_lesson
from galgame_anki.ui.theme import apply_soft_bold_document, get_palette


class VerbExplorer(QWidget):
    def __init__(self, theme_name: str) -> None:
        super().__init__()
        self.palette_colors = get_palette(theme_name)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 10)
        choices = QHBoxLayout()
        choices.addWidget(QLabel("动词"))
        self.verbs = QComboBox()
        for lemma, group, gloss in EXAMPLES:
            self.verbs.addItem(f"{lemma}（{gloss}）", (lemma, group))
        choices.addWidget(self.verbs)
        choices.addSpacing(12)
        choices.addWidget(QLabel("想表达什么"))
        self.forms = QComboBox()
        for form, (intent, _, _) in FORMS.items():
            self.forms.addItem(intent, form)
        choices.addWidget(self.forms)
        choices.addStretch()
        layout.addLayout(choices)
        self.page = QTextBrowser()
        apply_soft_bold_document(self.page)
        layout.addWidget(self.page)
        self.verbs.currentIndexChanged.connect(self.render)
        self.forms.currentIndexChanged.connect(self.render)
        self.render()

    def select_lesson(self, lesson: VerbLesson) -> None:
        pair = (lesson.lemma, lesson.group)
        idx = next((i for i in range(self.verbs.count()) if tuple(self.verbs.itemData(i)) == pair), -1)
        if idx == -1:
            self.verbs.addItem(lesson.lemma, pair)
            idx = self.verbs.count() - 1
        self.verbs.setCurrentIndex(idx)
        self.forms.setCurrentIndex(self.forms.findData(lesson.form))

    def render(self) -> None:
        lemma, group = self.verbs.currentData()
        form = self.forms.currentData()
        lesson = build_lesson(lemma, group, form)
        if lesson is None:
            return
        p = self.palette_colors
        intent, name, purpose = FORMS[form]
        # 同一个意思换动词，观察词尾如何跟着类别换；再固定动词比较不同接法。
        compare_lemma, compare_group = ("帰る", "v5") if group == "v1" else ("食べる", "v1")
        other = build_lesson(compare_lemma, compare_group, form)
        def row(a: str, b: str, c: str) -> str:
            return f'<tr><td>{escape(a)}</td><td><b>{escape(b)}</b></td><td>{escape(c)}</td></tr>'
        compare = row(lemma, lesson.surface, GROUPS[group]) + row(compare_lemma, other.surface, GROUPS[compare_group])
        situations = {
            "teru": (("何してるの？", "你在做什么？问对方眼下正在做的事。"),),
            "teta": (("駅で待ってたよ。", "我刚才在车站等你。"),),
            "tenai": (("まだ食べてないよ。", "我还没吃。"),),
            "tenda": (("何やってんだよ。", "你到底在干嘛啊？语气还要听说话的口吻。"),),
            "tetanda": (("ずっと待ってたんだよ。", "我可是一直在等你啊。"),),
            "chau": (("急がないと電車が出ちゃうよ。", "再不快点，电车就要开走了喔。"),),
            "chatta": (("全部食べちゃった。", "全吃光了。"),),
            "toku": (("席を取っとくね。", "我先帮你占个位子。"),),
            "toite": (("先に読んどいて。", "你先读一下。"),),
            "chadame": (("それ、飲んじゃだめ。", "那个不能喝。"),),
            "nakya": (("もう行かなきゃ。", "我该走了。"),),
            "te": (("パンを食べて、出かける。", "吃完面包再出门。「食べて」把吃和出门接起来。"),
                   ("パンを食べてください。", "请吃面包。接上「ください」，整句成了请求。")),
            "tero": (("ここで座ってろ。", "在这里坐好。「座っていろ」省掉「い」，说话者要求对方继续坐着。"),),
            "teiru": (("今、ご飯を食べている。", "现在正在吃饭。"), ("窓が開いている。", "窗户开着。开窗后的状态持续着。")),
            "tara": (("雨が降ったら、家にいる。", "如果下雨，我就待在家。"),),
            "ta": (("昨日、映画を見た。", "昨天看了电影。"),),
            "nai": (("朝はコーヒーを飲まない。", "早上不喝咖啡。"),),
            "masu": (("明日、学校へ行きます。", "明天要去学校。时间由「明日」交代。"),),
            "tai": (("日本へ行きたい。", "我想去日本。"),),
        }
        examples = ''.join(f'<p><b>{jp}</b><br>{zh}</p>' for jp, zh in situations.get(form, ()))
        self.page.setHtml(f"""
        <style>h3 {{color:{p.accent_lilac}}} td {{padding:4px 14px}} p {{line-height:1.35}}</style>
        <h2>{escape(lemma)}　·　{intent}</h2>
        {lesson.diagram("变化后")}
        <p>{escape(lesson.rule)}</p><p>{escape(GROUP_GUIDES[group])}</p>
        <h3>这个接法在句子里做什么？</h3><p>{purpose} 这个形式叫「{name}」。</p>
        {examples}
        <h3>同样要「{intent}」，换一个动词会怎样？</h3>
        <table cellspacing="3" cellpadding="3"><tr><th>词典里</th><th>变化后</th><th>变化类别</th></tr>{compare}</table>
        <p>「一段／五段」说明一个动词<b>怎么换词尾</b>。「て形／た形」说明这次<b>换成了哪个形式</b>。
        两个都以「る」结尾的动词，也可能采用不同的变法。</p>""")
