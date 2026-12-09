"""タリーズコーヒー(https://www.tullys.co.jp/campaign/)のキャンペーン。

起点は一覧ページ(キャンペーン名と、名前の頭の【12/2（水）～】で開始日だけが読める)。
終了日は詳細ページの「■応募期間／■キャンペーン期間／■実施期間」にあるので、未記録の項目だけ詳細を1回取る
(crawl の第3引数 known で記録済みを省く)。robots.txt は取得して従う(Googlebot向けの行だけで制限なし)。
パーサ(parse_list・parse_period_from_detail)はネットワークに触れない純粋関数。

記録するかどうかの判断基準(is_measure):
  1. 一覧のタイトルに【開始日～】がある(=期間つきの施策)。日付の無い項目
     (「会員登録なし、LINEでかんたんモバイルオーダー！」「マイタンブラー・マグを持ってお店へ行こう。」
      「タリーズカード」のようなサービス・商品の常設案内)は記録しない。
  2. 施策のカテゴリであること(値引き・クーポン・ポイント・抽選・プレゼント・福袋)。タイトルの語から判定し、
     その他になるもの(期間限定商品・フェアの紹介の可能性)は記録しない。ただしタイトルに「キャンペーン」があり
     新商品・新発売・フェアの語が無いものは、語から分類できなくても(例: LINE ギフトの「Gift1 Get1 キャンペーン」)
     施策として記録する(カテゴリはその他)。
タイトルの先頭の【12/2（水）～】は日付の印なので、記録するタイトルからは外して開始日に使う。
詳細で期間が読めなかった項目は、開始日だけで記録し complete=False(その日は終了判定をしない)。
一覧は1ページ(7件程度)で、ページ送りは無い。応募期間は「10:59まで」のように時刻つきだが、日付だけを記録する。
"""

from __future__ import annotations

import datetime
import re
from urllib.parse import urljoin

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_date, parse_period)

BASE = "https://www.tullys.co.jp"
LIST_URL = BASE + "/campaign/"

CHAIN = {
    "slug": "tullys",
    "name": "タリーズ",
    "base_url": BASE,
    "official_url": LIST_URL,
    "source_label": "タリーズコーヒー公式サイト",
    "color": "#8B1A1A",
    "color_dark": "#FF8A80",
    "order": 40,
    "max_requests_per_run": 10,  # robots.txt + 一覧1回 + 未記録の詳細(通常は0〜2件、初回は4件)
    "request_interval_seconds": 3,
}

# オフライン実行(crawl.py --offline)で使うfixture
FIXTURE_MAP = {
    LIST_URL: "tullys-campaign.html",
    BASE + "/campaign/2026/12/122line-gift1-get1.html": "tullys-detail-gift1get1.html",
    BASE + "/campaign/2026/11/121-2.html": "tullys-detail-rakuten.html",
    BASE + "/campaign/2026/11/1119500offget-holiday.html": "tullys-detail-holiday.html",
    BASE + "/campaign/2026/10/1118get-line.html": "tullys-detail-stamp.html",
}

_ITEM = re.compile(r'<a\s+class="campaignitem_link"\s+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_SPAN = re.compile(r"<span>(.*?)</span>", re.S)
_LEAD = re.compile(r"^\s*【([^】]*?)[～~〜]\s*】\s*")
_PATH = re.compile(r"/campaign/(\d{4})/(\d{2})/([A-Za-z0-9][A-Za-z0-9_.-]*?)\.html$")
_PRODUCT_WORDS = re.compile(r"新商品|新発売|新登場|フェア|発売")
_LABEL = re.compile(r"■\s*(?:応募期間|キャンペーン期間|実施期間|開催期間)")


def parse_list(html: str, today: datetime.date) -> list[dict]:
    """一覧HTML → [{"id","title","url","start"}]。start は【12/2（水）～】の開始日(無ければ None)。
    構造が違う(キャンペーン一覧の目印が無い)ときは ValueError。0件は空リスト。"""
    if "campaignitem_list" not in html:
        raise ValueError("タリーズのキャンペーン一覧の構造が想定と違います(campaignitem_list が無い)")
    out, seen = [], set()
    for m in _ITEM.finditer(re.sub(r"<!--.*?-->", "", html, flags=re.S)):
        url = urljoin(LIST_URL, m.group(1))
        pm = _PATH.search(url)
        if not pm or url in seen:
            continue
        sp = _SPAN.search(m.group(2))
        raw = html_to_text(sp.group(1)) if sp else ""
        if not raw:
            continue
        seen.add(url)
        lead = _LEAD.match(raw)
        start = parse_date(lead.group(1), today) if lead else None
        title = raw[lead.end():].strip() if lead else raw
        out.append({"id": f"{pm.group(1)}-{pm.group(2)}-{pm.group(3)}", "title": title, "url": url, "start": start})
    return out


def parse_period_from_detail(html: str, today: datetime.date):
    """詳細HTML → (開始日, 終了日)。「■応募期間／■キャンペーン期間／■実施期間」の欄(次の■まで)だけを読む。無ければ (None, None)。"""
    i = html.find("<main")
    j = html.find("キャンペーン一覧へ")
    text = html_to_text(html[i if i >= 0 else 0: j if j > 0 else len(html)])
    m = _LABEL.search(text)
    if not m:
        return None, None
    section = re.split(r"■", text[m.end():], maxsplit=1)[0]
    return parse_period(section, today)


def is_measure(entry: dict, category: str) -> tuple[bool, str]:
    if entry["start"] is None:
        return False, "一覧のタイトルに開始日(【12/2～】)が無い(サービス・商品の常設案内)"
    if category in MEASURE_CATEGORIES:
        return True, ""
    if "キャンペーン" in entry["title"] and not _PRODUCT_WORDS.search(entry["title"]):
        return True, ""
    return False, "施策の語が無い(期間限定商品・フェアの紹介の可能性)"


def crawl(getter, today: datetime.date, known: dict | None = None) -> CrawlResult:
    known = known or {}
    entries = parse_list(getter(LIST_URL), today)
    campaigns, excluded, complete = [], [], True
    for e in entries:
        category = infer_category(e["title"])
        if category == "その他" and re.search(r"\bGet\d?\b", e["title"], re.I):
            category = "抽選・プレゼント"  # 「Gift1 Get1」(贈るともらえる)など、英語の Get はプレゼント系
        ok, why = is_measure(e, category)
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        start, end = e["start"], None
        rec = known.get(e["id"])
        if rec and rec.get("end_date"):
            start = datetime.date.fromisoformat(rec["start_date"]) if rec.get("start_date") else start
            end = datetime.date.fromisoformat(rec["end_date"])
        else:
            ds, de = parse_period_from_detail(getter(e["url"]), today)
            if de is None:
                complete = False  # 終了日が読めなかった(構造変更か未掲載)。その日は終了判定をしない
            start, end = ds or start, de
        campaigns.append({
            "id": e["id"],
            "title": e["title"],
            "category": category,
            "start_date": iso(start),
            "end_date": iso(end),
            "benefit": extract_benefit(e["title"]),
            "conditions_note": extract_conditions(e["title"]),
            "official_url": e["url"],
            "source_url": LIST_URL,
        })
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded)
