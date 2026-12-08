"""按需网页查证网址组装器（仅在使用者主动点击详情入口时呼叫，绝不自动联网）。"""

from __future__ import annotations

from urllib.parse import quote

WEB_LOOKUP_SITES: tuple[tuple[str, str, str], ...] = (
    ("kotobank", "日中｜コトバンク・小学馆", "https://kotobank.jp/jazhword/{q}"),
    ("sigure", "日中｜時雨の町（中文语法）", "https://www.sigure.tw/dict/jp/{q}"),
    ("japandict", "日英｜JapanDict", "https://www.japandict.com/{q}"),
    ("jisho", "日英｜Jisho", "https://jisho.org/search/{q}"),
    ("kotobank_ja", "日日｜コトバンク", "https://kotobank.jp/word/{q}"),
)

_SITE_TEMPLATES: dict[str, str] = {site_id: tpl for site_id, _label, tpl in WEB_LOOKUP_SITES}


def sanitize_web_query(query: str) -> str:
    """只保留选取的日文原形或语块，避免误传多行字幕或前后标点。"""
    clean = " ".join((query or "").strip().splitlines()).strip()
    clean = clean.strip("「」『』（）()【】[]。、！？!? ")
    return clean[:40]


def build_web_lookup_url(site: str, query: str) -> str:
    """返回指定词典网站的 URL 编码搜索网址；若词头为空或站点未知返回空字串。"""
    tpl = _SITE_TEMPLATES.get((site or "").strip().lower())
    clean = sanitize_web_query(query)
    if not tpl or not clean:
        return ""
    return tpl.format(q=quote(clean, safe=""))
