"""ジョイフル(https://www.joyfull.co.jp/ ※現行の公式。旧 joyful.co.jp は別事業者のサイトなので使わない)のキャンペーン。

起点はお知らせの「キャンペーン」カテゴリ https://www.joyfull.co.jp/news?category=campaign の1ページ(件数は少なく、
ページ送りは出ていない)。一覧にカテゴリ・日付・タイトルが並び、タイトルに期間が入っているものがある
(例: 「…スタンプラリーキャンペーン開催！／2026年11月24日（火）15時～2027年3月30日（火）14時59分」)。
期間がタイトルに無い項目だけ、詳細(/news/<番号>)を1回取り、本文の「期間」欄か最初の日付範囲を読む。
robots.txt は「User-agent: * / Disallow:(空)」で制限なし。
パーサ(parse_list・parse_period_from_detail)はネットワークに触れない純粋関数。

記録するかどうかの判断基準(is_measure):
  1. 一覧の「キャンペーン」カテゴリの項目のうち、タイトルの語から施策のカテゴリ
     (値引き・クーポン・ポイント・抽選・プレゼント・福袋)になるものを記録する。
     スタンプラリーは「スタンプ」の語でポイントに分類される。
  2. その他になるもの(コラボメニュー・グッズ・企画の開催案内。例: 「開催決定！ジョイフル×ハイキュー!!
     コラボキャンペーン」)は、期間限定商品・フェアそのものとみなして記録しない。
  3. 期間(開始日・終了日)がタイトルにも本文にも読めないものは、読めた分だけで記録し、
     開始日も終了日も読めないときは complete=False(その日は終了判定をしない)。
識別子はお知らせの番号(/news/120 → 120)。
"""

from __future__ import annotations

import datetime
import re
from urllib.parse import urljoin

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_period)

BASE = "https://www.joyfull.co.jp"
LIST_URL = BASE + "/news?category=campaign"

CHAIN = {
    "slug": "joyfull",
    "name": "ジョイフル",
    "base_url": BASE,
    "official_url": LIST_URL,
    "source_label": "ジョイフル公式サイト",
    "color": "#E65100",
    "color_dark": "#FFCC80",
    "order": 70,
    "max_requests_per_run": 8,  # robots.txt + 一覧1回 + 期間がタイトルに無い未記録の詳細(通常0〜1件)
    "request_interval_seconds": 3,
}

FIXTURE_MAP = {LIST_URL: "joyfull-news-campaign.html"}

_CARD = re.compile(r'<a\s+href="(https://www\.joyfull\.co\.jp/news/(\d+))"[^>]*data-cat="([^"]*)"[^>]*>(.*?)</a>', re.S)
_DATE = re.compile(r'class="date"[^>]*>\s*(\d{4})\.(\d{2})\.(\d{2})')
_TITLE = re.compile(r'class="news-title"[^>]*>(.*?)</h3>', re.S)
_LABEL = re.compile(r"(?:実施|開催|キャンペーン|応募)?期間\s*[】\]：:]?\s*")


def parse_list(html: str) -> list[dict]:
    """一覧HTML → [{"id","title","url","posted"}](data-cat が campaign のものだけ)。
    構造が違う(news-title も menu-card も無い)ときは ValueError。0件は空リスト。"""
    if "news-title" not in html and "menu-card" not in html:
        raise ValueError("ジョイフルのお知らせ一覧の構造が想定と違います(news-title も menu-card も無い)")
    out = []
    for m in _CARD.finditer(html):
        if m.group(3) != "campaign":
            continue
        t, d = _TITLE.search(m.group(4)), _DATE.search(m.group(4))
        if not t:
            continue
        out.append({"id": m.group(2), "title": html_to_text(t.group(1)), "url": urljoin(BASE, m.group(1)),
                    "posted": datetime.date(int(d.group(1)), int(d.group(2)), int(d.group(3))) if d else None})
    return out


def parse_period_from_detail(html: str, today: datetime.date):
    """詳細HTML → (開始日, 終了日)。本文の「期間」欄(直後90字)を第一に、無ければ最初の日付範囲を読む。"""
    i = html.find("news-title")
    j = html.find("一覧に戻る")
    text = html_to_text(html[i if i >= 0 else 0: j if j > i else len(html)])
    for m in _LABEL.finditer(text):
        s, e = parse_period(text[m.end(): m.end() + 90], today)
        if s or e:
            return s, e
    return parse_period(text, today)


def is_measure(entry: dict, category: str) -> tuple[bool, str]:
    if category not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(コラボ・グッズ・企画の開催案内の可能性)"
    return True, ""


def _d(v):
    return datetime.date.fromisoformat(v) if v else None


def crawl(getter, today: datetime.date, known: dict | None = None) -> CrawlResult:
    known = known or {}
    campaigns, excluded, complete = [], [], True
    for e in parse_list(getter(LIST_URL)):
        category = infer_category(e["title"])
        ok, why = is_measure(e, category)
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        start, end = parse_period(e["title"], today)  # タイトルに期間が入っていることがある
        rec = known.get(e["id"])
        if not (start and end):
            if rec is not None:  # 記録済みは詳細を取り直さない
                start, end = start or _d(rec.get("start_date")), end or _d(rec.get("end_date"))
            else:
                ds, de = parse_period_from_detail(getter(e["url"]), today)
                start, end = start or ds, end or de
                if start is None and end is None:
                    complete = False
        campaigns.append({
            "id": e["id"],
            "title": re.sub(r"\s*／\s*\d{4}年.*$", "", e["title"]) if (start and end) else e["title"],  # 末尾の「／期間」は期間欄に出すので外す
            "category": category,
            "start_date": iso(start),
            "end_date": iso(end),
            "benefit": extract_benefit(e["title"]),
            "conditions_note": extract_conditions(e["title"]) or ("公式アプリ" if "公式アプリ" in e["title"] else None),
            "official_url": e["url"],
            "source_url": LIST_URL,
        })
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded)
