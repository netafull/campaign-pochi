"""吉野家(https://www.yoshinoya.com/campaign/)のキャンペーン。

起点は一覧ページ1枚だけ(robots.txt は 404 = 全許可。取得はエンジンが自動で行う)。
一覧の1件ごとに「期間(camp-date)」と「キャンペーン名(camp-summary)」が並ぶので、詳細ページは取らない。
パーサ(parse_list)はネットワークに触れない純粋関数。

記録するかどうかの判断基準(is_measure):
  1. 期間が日付で読めること(一覧の期間欄に開始日か終了日がある)。
     「【常時販売】」「【吉野家 公式通販ショップ】」のように日付の無い欄は、常設の案内なので記録しない。
  2. 施策のカテゴリであること(値引き・クーポン・ポイント・抽選・プレゼント・福袋)。
     名前から施策の語が見つからない(カテゴリがその他)ものは、期間限定「商品」の紹介やフェアそのもの
     とみなして記録しない(商品は各ポチと新発売ポチが記録している)。
  3. 一覧は「店舗/公式通販/その他」のタブ別で、先頭の「注目のキャンペーン」は同じ項目の再掲なので、
     リンク先URLで重複を除く。
"""

from __future__ import annotations

import datetime
import hashlib
import re
from urllib.parse import urljoin

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_period)

BASE = "https://www.yoshinoya.com"
LIST_URL = BASE + "/campaign/"

CHAIN = {
    "slug": "yoshinoya",
    "name": "吉野家",
    "base_url": BASE,
    "official_url": LIST_URL,
    "source_label": "吉野家公式サイト",
    "color": "#EF6C00",
    "color_dark": "#FFB74D",
    "order": 30,
    "max_requests_per_run": 10,  # 通常は一覧1回(+robots.txt 1回)
    "request_interval_seconds": 3,
}

# オフライン実行(crawl.py --offline)で使うfixture(tests/fixtures/ 内)
FIXTURE_MAP = {LIST_URL: "yoshinoya-campaign.html"}

_UNIT = re.compile(r'<a\s+[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_DATE = re.compile(r'class="camp-date"[^>]*>(.*?)</p>', re.S)
_SUMMARY = re.compile(r'class="camp-summary"[^>]*>(.*?)</p>', re.S)
_ALT = re.compile(r'<img[^>]*\balt="([^"]*)"', re.S)
_OWN_SLUG = re.compile(r"^https://www\.yoshinoya\.com/campaign/([A-Za-z0-9][A-Za-z0-9_-]*)/?$")


def local_id(url: str) -> str:
    """公式の特設ページ(/campaign/<slug>/)は slug を、外部リンクはURLのハッシュを識別子にする。"""
    m = _OWN_SLUG.match(url)
    if m:
        return m.group(1)
    return "ext-" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


def parse_list(html: str, today: datetime.date) -> list[dict]:
    """一覧HTML → [{"title","period_text","url","start","end"}]。重複(同じリンク先)は先頭だけ。
    構造が違う(キャンペーン一覧の目印が無い)ときは ValueError。0件は空リスト。"""
    if "campaign__wrapper" not in html and "camp-date" not in html:
        raise ValueError("吉野家のキャンペーン一覧の構造が想定と違います(campaign__wrapper も camp-date も無い)")
    out, seen = [], set()
    for m in _UNIT.finditer(html):
        block = m.group(2)
        d, s = _DATE.search(block), _SUMMARY.search(block)
        if not d or not s:
            continue
        url = urljoin(LIST_URL, html_unescape(m.group(1)))
        if url in seen:
            continue
        seen.add(url)
        title = html_to_text(s.group(1))
        if not title:
            alt = _ALT.search(block)
            title = html_to_text(alt.group(1)) if alt else ""
        if not title:
            continue
        period_text = html_to_text(d.group(1)).replace("NEW", "").strip()
        start, end = parse_period(period_text, today)
        out.append({"title": title, "period_text": period_text, "url": url, "start": start, "end": end})
    return out


def html_unescape(s: str) -> str:
    import html
    return html.unescape(s)


def is_measure(entry: dict, category: str) -> tuple[bool, str]:
    """記録するか。(記録する?, 除外理由)。基準は上のモジュール説明を参照。"""
    if entry["start"] is None and entry["end"] is None:
        return False, "期間が日付で読めない(常設・案内)"
    if category not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(期間限定商品・フェアの紹介の可能性)"
    return True, ""


def build(entries: list[dict]) -> tuple[list[dict], list[dict]]:
    campaigns, excluded = [], []
    for e in entries:
        category = infer_category(e["title"])
        ok, why = is_measure(e, category)
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        campaigns.append({
            "id": local_id(e["url"]),
            "title": e["title"],
            "category": category,
            "start_date": iso(e["start"]),
            "end_date": iso(e["end"]),
            "benefit": extract_benefit(e["title"]),
            "conditions_note": extract_conditions(e["title"]),
            "official_url": e["url"],
            "source_url": LIST_URL,
        })
    return campaigns, excluded


def crawl(getter, today: datetime.date) -> CrawlResult:
    html = getter(LIST_URL)
    campaigns, excluded = build(parse_list(html, today))
    return CrawlResult(complete=True, campaigns=campaigns, excluded=excluded)
