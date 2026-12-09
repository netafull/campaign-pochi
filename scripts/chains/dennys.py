"""デニーズ(https://www.dennys.jp/campaign/ 「おすすめ情報」)のキャンペーン。

起点は一覧ページ1枚。一覧は「LPへのリンク+見出し+1〜2行の紹介文」で、期間は一覧に出ない。
robots.txt は 404(全許可)。取得はエンジンが自動で行う。
HTML コメントで外されている項目(過去のLP)は公開されていないので読まない(コメントを先に捨てる)。
パーサ(parse_list・parse_period_from_detail)はネットワークに触れない純粋関数。

記録するかどうかの判断基準(is_measure):
  一覧の見出し+紹介文の語(分類のためだけに読み、保存はしない)から施策のカテゴリ
  (値引き・クーポン・ポイント・抽選・プレゼント・福袋)になるものだけ記録する。
  「冬ギフト」「ウェルネス」「完全メシ」「店舗限定メニュー」のようなメニュー・商品・店舗の紹介や、
  商品の予約案内(予約特典つきの冬ギフトは施策の語がクーポン・割引ではなく「特典」とだけ書かれ、
  期間も予約商品ごとにばらつくため記録しない)は記録しない。
期間: 一覧に無いので、記録する項目だけLPを1回取り、「期間」の欄から読む。LPに期間が無い常設型
(おこさまメニュー50円: 毎月2日・22日)は start/end とも None で記録する(表示は「公式発表が見当たりません」)。
識別子はLPのパス(/campaign/kids50/ → kids50)。
"""

from __future__ import annotations

import datetime
import re
from urllib.parse import urljoin, urlsplit

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, nfkc, parse_period)

BASE = "https://www.dennys.jp"
LIST_URL = BASE + "/campaign/"

CHAIN = {
    "slug": "dennys",
    "name": "デニーズ",
    "base_url": BASE,
    "official_url": LIST_URL,
    "source_label": "デニーズ公式サイト",
    "color": "#7F6000",
    "color_dark": "#FFEE58",
    "order": 50,
    "max_requests_per_run": 8,  # robots.txt + 一覧1回 + 記録対象で未記録のLP(通常0〜2件)
    "request_interval_seconds": 3,
}

FIXTURE_MAP = {
    LIST_URL: "dennys-campaign.html",
    BASE + "/campaign/kids50/": "dennys-detail-kids50.html",
}

_ITEM = re.compile(r'<li>\s*<a\s+href="([^"]+)"[^>]*>(.*?)</a>\s*</li>', re.S)
_TITLE = re.compile(r'class="cli-title"[^>]*>(.*?)</h2>', re.S)
_SUB = re.compile(r'class="cli-sub"[^>]*>(.*?)</p>', re.S)
_PERIOD_LABEL = re.compile(r"(?:キャンペーン|実施|開催|応募|対象)?期間\s*[】\]：:]?\s*")


def _strip(html: str) -> str:
    return re.sub(r"<!--.*?-->", "", html, flags=re.S)


def local_id(url: str) -> str:
    path = urlsplit(url).path.strip("/")
    path = re.sub(r"^campaign/", "", path)
    return re.sub(r"[^A-Za-z0-9._-]+", "-", path) or "top"


def parse_list(html: str) -> list[dict]:
    """一覧HTML → [{"id","title","sub","url"}]。sub は分類のためだけに使い、保存しない。
    構造が違う(contents-list が無い)ときは ValueError。0件は空リスト。"""
    if "contents-list" not in html:
        raise ValueError("デニーズのおすすめ情報の構造が想定と違います(contents-list が無い)")
    out, seen = [], set()
    for m in _ITEM.finditer(_strip(html)):
        t = _TITLE.search(m.group(2))
        if not t:
            continue
        url = urljoin(LIST_URL, m.group(1))
        if url in seen:
            continue
        seen.add(url)
        sub = _SUB.search(m.group(2))
        out.append({"id": local_id(url), "title": html_to_text(t.group(1)), "url": url,
                    "sub": html_to_text(sub.group(1)) if sub else ""})
    return out


def parse_period_from_detail(html: str, today: datetime.date):
    """LP → (開始日, 終了日)。「期間」の語の直後60字から日付範囲を読む。期間の欄が無ければ (None, None)。"""
    i = html.find('id="container"')
    text = html_to_text(re.sub(r"<script.*?</script>", "", _strip(html[i if i >= 0 else 0:]), flags=re.S))
    for m in _PERIOD_LABEL.finditer(text):
        s, e = parse_period(text[m.end(): m.end() + 60], today)
        if s or e:
            return s, e
    return None, None


def is_measure(entry: dict, category: str) -> tuple[bool, str]:
    if category not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(メニュー・商品・店舗・予約の紹介)"
    return True, ""


def conditions(entry: dict) -> str | None:
    c = extract_conditions(entry["title"])
    if c:
        return c
    s = nfkc(entry["title"] + " " + entry["sub"])
    return "アプリ会員限定" if "アプリ" in s and "限定" in s else None


def crawl(getter, today: datetime.date, known: dict | None = None) -> CrawlResult:
    known = known or {}
    campaigns, excluded, complete = [], [], True
    for e in parse_list(getter(LIST_URL)):
        category = infer_category(e["title"], e["sub"])
        ok, why = is_measure(e, category)
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        rec = known.get(e["id"])
        if rec is not None:
            start, end = rec.get("start_date"), rec.get("end_date")
        else:
            s, en = parse_period_from_detail(getter(e["url"]), today)
            start, end = iso(s), iso(en)
        campaigns.append({
            "id": e["id"],
            "title": e["title"],
            "category": category,
            "start_date": start,
            "end_date": end,
            "benefit": extract_benefit(e["title"]),
            "conditions_note": conditions(e),
            "official_url": e["url"],
            "source_url": LIST_URL,
        })
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded)
