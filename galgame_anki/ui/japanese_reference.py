"""學習藍圖中的離線總索引。"""
from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from galgame_anki.core.japanese_reference import get_reference_index
from galgame_anki.ui.theme import RICHTEXT_WEIGHT_CSS, get_palette


class JapaneseReference(QWidget):
    lesson_requested = Signal(str)
    pattern_requested = Signal(str)

    def __init__(self, grammar, theme_name):
        super().__init__()
        self.index = get_reference_index(grammar)
        self.groups = tuple(dict.fromkeys(t.group for t in self.index.topics.values()))
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.browse = QPushButton("回到入門")
        self.browse.clicked.connect(self.home)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜尋全部教材，例如「五段」、「4月」或「shi」")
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
        self.categories.setCurrentText("日語從零開始")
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
        matches = self.index.find(query) if query else (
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

    def display(self, current):
        if not current:
            return
        key, row = current.data(Qt.ItemDataRole.UserRole)
        t = self.index.topics[key]
        parts = [f"<small>{escape(t.group)}</small><h2>{escape(t.title)}</h2>"]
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
            if url.scheme() == "lesson":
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
