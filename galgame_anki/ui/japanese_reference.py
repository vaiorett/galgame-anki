"""學習藍圖中的離線總索引。"""
from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from galgame_anki.core.japanese_reference import OFFICIAL_VOLUMES, get_reference_index
from galgame_anki.core.study_map import CONCEPTS
from galgame_anki.ui.theme import RICHTEXT_WEIGHT_CSS, get_palette


class JapaneseReference(QWidget):
    lesson_requested = Signal(str)
    pattern_requested = Signal(str)

    def __init__(self, grammar, theme_name, *, course_only=False):
        super().__init__()
        self.index = get_reference_index(grammar)
        self.course_only = course_only
        self.groups = (tuple(OFFICIAL_VOLUMES.values()) if course_only else
                       tuple(dict.fromkeys(t.group for t in self.index.topics.values())))
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.browse = QPushButton("回到入門")
        self.browse.clicked.connect(self.home)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜尋全部教材，例如「五段」、「4月」或「shi」")
        if course_only:
            self.search.setPlaceholderText("搜尋官方課程導讀，例如「五段」、「理髮」或「面試」")
        self.search.setAccessibleName("搜尋全部日語要點")
        bar.addWidget(self.browse)
        bar.addWidget(self.search, 1)
        layout.addLayout(bar)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(self.split, 1)
        sidebar = QWidget()
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(0, 0, 4, 0)
        self.categories = QComboBox()
        self.categories.setAccessibleName("選擇教材分類")
        self.categories.addItems(self.groups)
        self.categories.activated.connect(self._browse_category)
        nav.addWidget(self.categories)
        self.count = QLabel()
        nav.addWidget(self.count)
        self.results = QListWidget()
        self.results.setAccessibleName("主題")
        self.results.setWordWrap(True)
        self.results.setSpacing(3)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nav.addWidget(self.results)
        self.reader = QTextBrowser()
        palette = self.colors = get_palette(theme_name)
        self.reader.document().setDefaultStyleSheet(
            f"{RICHTEXT_WEIGHT_CSS} a {{ color: {palette.pill_info_fg}; }} h2 {{ color: {palette.accent_lilac}; }}"
        )
        self.reader.setOpenLinks(False)
        self.reader.document().setDocumentMargin(18)
        self.split.addWidget(sidebar)
        self.split.addWidget(self.reader)
        self.split.setChildrenCollapsible(False)
        self.split.setSizes([210, 580])
        self.split.setStretchFactor(1, 1)
        self.results.currentItemChanged.connect(self.display)
        self.search.textChanged.connect(self.refresh)
        self.reader.anchorClicked.connect(self.follow)
        self.home()

    def home(self):
        self.categories.setCurrentIndex(0)
        self._browse_category()

    def _browse_category(self):
        if self.search.text():
            self.search.clear()
        else:
            self.refresh()

    def refresh(self):
        query = self.search.text().strip()
        self.results.clear()
        self.reader.clear()
        matches = self.index.find(query, course_only=self.course_only) if query else (
            (t.key, None) for t in self.index.topics.values() if t.group == self.categories.currentText()
        )
        for key, row in matches:
            topic = self.index.topics[key]
            item = QListWidgetItem(topic.title, self.results)
            item.setData(Qt.ItemDataRole.UserRole, (key, row))
            item.setToolTip(topic.group)
        total = self.results.count()
        self.count.setText(f"全部分類的搜尋結果 · {total}" if query else f"{total} 個主題")
        if not total:
            self.reader.setPlainText("沒有找到相符項目。可以試試較短的詞、假名或中文意思。")
        if self.results.count():
            self.results.setCurrentRow(0)

    def display(self, current, previous=None, *, practice=False):
        if not current:
            return
        key, row = current.data(Qt.ItemDataRole.UserRole)
        t = self.index.topics[key]
        parts = [f"<small>{escape(t.group)}</small><h2>{escape(t.title)}</h2>"]
        if key.startswith("course-"):
            jp, reading, meaning = t.rows[0]
            if practice:
                parts.append(f"<h3>這句話你會怎麼說？</h3><p>{escape(meaning)}</p>"
                             '<p><a href="answer:current">看一種說法和讀音</a></p>')
            else:
                parts.extend([f"<p><big><b>{escape(jp)}</b></big><br>{escape(reading)}</p>",
                              f"<p>{escape(meaning)}</p><h3>這句怎麼讀懂</h3><p>{escape(t.rule)}</p>",
                              '<p><a href="practice:current">遮住日文，自己說一次</a></p>'])
            parts.append(f'<p><a href="concept:{escape(t.concept)}">比較兩句 · {escape(CONCEPTS[t.concept].title)}</a></p>')
            parts.append("<h3>對照官方教材</h3><p>上面的例句和白話解說由 GalAnki 編寫。下方可連線開啟原教材。</p>")
            parts.extend(f'<p><a href="{escape(url)}">{escape(label)}</a></p>' for label, url in t.sources)
            neighbours = []
            if t.before:
                neighbours.append(f'<a href="topic:{t.before}">上一課</a>')
            following = next((topic for topic in self.index.topics.values() if topic.before == key), None)
            if following:
                neighbours.append(f'<a href="topic:{following.key}">下一課 · {escape(following.title)}</a>')
            parts.append("<p>" + "　　 ".join(neighbours) + "</p>")
            self.reader.setHtml("".join(parts))
            return
        date = self.index.date_parts(self.search.text())
        if date:
            month, day = date
            month_text, month_kana, _ = self.index.topics["months"].rows[month - 1]
            day_text, day_kana, _ = self.index.topics["dates"].rows[day - 1]
            parts.append(f"<p><b>{month_text}{day_text}</b>　{month_kana}　{day_kana}</p>")
        if row is not None:
            parts.append("<p><b>命中條目</b>　" + "　".join(escape(f) for f in t.rows[row] if f) + "</p>")
        parts.append(f"<p>{escape(t.rule)}</p>")
        compact = t.group in {"日曆與時間", "數字與數量"} or key in {"kana", "voicing", "kana-combinations"}
        colors = self.colors
        if compact:
            headings = ("寫法", "讀法", "意思")
            parts.append('<table width="100%" cellspacing="0" cellpadding="6"><tr>' + "".join(
                f'<td bgcolor="{colors.bg_input}"><b>{label}</b></td>' for label in headings) + "</tr>")
            for i, fields in enumerate(t.rows):
                background = colors.pill_info_bg if i == row else (colors.bg_card if i % 2 else colors.bg_surface)
                parts.append("<tr>" + "".join(
                    f'<td bgcolor="{background}">{escape(field)}</td>' for field in fields) + "</tr>")
            parts.append("</table>")
        else:
            for first, second, third in t.rows:
                parts.append(f"<p><big><b>{escape(first)}</b></big>")
                if second:
                    parts.append(f"<br><span style='color:{colors.text_secondary}'>{escape(second)}</span>")
                if third and third != t.rule:
                    parts.append(f"<br>{escape(third)}")
                parts.append("</p>")
        parts.extend(f'<p><a href="{escape(url)}">{escape(label)}</a></p>' for label, url in t.sources)
        if t.before:
            prev = self.index.topics[t.before]
            parts.append(f'<p>想先補基礎？　<a href="topic:{escape(prev.key)}">{escape(prev.title)}</a></p>')
        if key.startswith(("study-", "pattern-")):
            label = "逐步看懂這個用法" if key.startswith("study-") else "開啟句型練習"
            parts.append(f'<p><a href="lesson:current">{label}</a></p>')
        related = [p for p in self.index.topics.values() if p.before == key]
        if related:
            parts.append("<h3>接著可以查</h3>" + "<br>".join(f'<a href="topic:{escape(p.key)}">{escape(p.title)}</a>' for p in related))
        self.reader.setHtml("".join(parts))

    def follow(self, url):
        if url.scheme() == "topic":
            self.open_topic(url.path())
        elif self.results.currentItem():
            key, _ = self.results.currentItem().data(Qt.ItemDataRole.UserRole)
            topic = self.index.topics[key]
            if url.scheme() == "https" and any(url.toString() == target for _, target in topic.sources):
                QDesktopServices.openUrl(url)
            elif url.scheme() == "concept" and topic.concept == url.path():
                self.lesson_requested.emit(topic.concept)
            elif url.scheme() in ("practice", "answer") and key.startswith("course-"):
                self.display(self.results.currentItem(), practice=url.scheme() == "practice")
            elif url.scheme() == "lesson":
                if key.startswith("study-"):
                    self.lesson_requested.emit(key.removeprefix("study-"))
                elif key.startswith("pattern-"):
                    self.pattern_requested.emit(key.removeprefix("pattern-"))

    def open_topic(self, key):
        if key not in self.index.topics:
            return
        self.categories.setCurrentText(self.index.topics[key].group)
        self._browse_category()
        for i in range(self.results.count()):
            if self.results.item(i).data(Qt.ItemDataRole.UserRole)[0] == key:
                self.results.setCurrentRow(i)
                break
