"""ココス(https://www.cocos-jpn.co.jp/)のキャンペーン。

起点はお知らせの「キャンペーン」カテゴリ(年別: /news/<年>/campaign/)の**1ページ目だけ**(新しい順に10件)。
2ページ目以降(index_2.html〜)は取らない。1月・2月は年の替わり目なので前年の1ページ目も見る。
一覧はタイトルと投稿日だけで期間が無いため、記録対象になった**未記録の記事だけ**詳細を1回取る
(crawl の第3引数 known)。詳細の期間は「■期間：…」の定型を第一に読み、無ければ
「予約期間」「実施期間」などの欄、それも無ければ本文で最初に出る日付範囲を使う。
取得の注意: robots.txt は HTTP 403(S3 の「キーなし」ページ。中身は404相当のHTML)を返す。エンジン(Getter._robots)は
RFC 9309 に従い、robots.txt の 401・403・404 などの4xx(429を除く)を「robots.txt 無し=全許可」として扱う。
一覧・詳細ページの 403 は従来どおりブロック扱いで止まる。
パーサ(parse_list・parse_detail)はネットワークに触れない純粋関数。

記録するかどうかの判断基準(is_measure):
  1. タイトルの語から施策のカテゴリ(値引き・クーポン・ポイント・抽選・プレゼント・福袋)になるもの。
     その他になるもの(グッズ・コラボ・店舗・メニューの紹介。例: 「ラスカル コラボマグネット」
     「プロジェクトセカイ コラボキャンペーン」)は、期間限定商品・フェアそのものとみなして記録しない。
  2. 先頭が【終了しました】の記事は、終了後に付け替えられた表示なので新規に記録しない(開始時の記事で記録済み)。
     先頭が【予告】の記事は、開始時に出る本記事と重複するので記録しない。
  3. 【終了しました】の記事と同じタイトルの記事は、終了表示済みなので記録しない(開始日は同じ記事から取れても、
     公式が終了を告げているのに終了日が分からないまま「開催中」にしないため。記録済みなら消失で終了になる)。
  4. 未記録で、投稿から120日を超えた記事は詳細を取らない(1〜2月に前年分を見るときの無駄を省く)。
  5. 詳細から終了日が読めない記事は、読めた開始日だけで記録する。開始日も読めないときは
     complete=False(その日は終了判定をしない)。「なくなり次第終了」の記事は終了日なしで記録する。
タイトルの先頭の【11月24日(火)開始】【11月4日(水)予約開始】は告知の印なので、記録するタイトルからは外す。
"""

from __future__ import annotations

import datetime
import re
import sys
from urllib.parse import urljoin

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_period)

try:
    from fetch import NotFoundError
except ImportError:  # pragma: no cover
    class NotFoundError(Exception):
        pass

BASE = "https://www.cocos-jpn.co.jp"

CHAIN = {
    "slug": "cocos",
    "name": "ココス",
    "base_url": BASE,
    "official_url": BASE + "/news/{year}/campaign/".format(year=datetime.date.today().year),
    "source_label": "ココス公式サイト",
    "color": "#AD1457",
    "color_dark": "#F48FB1",
    "order": 60,
    "max_requests_per_run": 14,  # robots.txt + 一覧1〜2回(1〜2月は前年も) + 未記録の詳細(通常0〜3件、初回は5件前後)
    "request_interval_seconds": 3,
}

FIXTURE_MAP = {
    BASE + "/news/2026/campaign/": "cocos-campaign-2026.html",
    BASE + "/news/2026/campaign/1201-124648.html": "cocos-detail-uber.html",
    BASE + "/news/2026/campaign/1120-123001.html": "cocos-detail-fukubukuro.html",
    BASE + "/news/2026/campaign/1112-122028.html": "cocos-detail-couponfes.html",
    BASE + "/news/2026/campaign/1104-120115.html": "cocos-detail-xmas.html",
}

_ITEM = re.compile(r'<li><a\s+href="(/news/(\d{4})/campaign/([A-Za-z0-9][A-Za-z0-9_-]*)\.html)"[^>]*>(.*?)</a></li>', re.S)
_DATE = re.compile(r'data-postdate="(\d{4}-\d{2}-\d{2})"')
_P = re.compile(r"<p>(.*?)</p>", re.S)
_LEAD = re.compile(r"^\s*【([^】]*)】\s*")
_ANNOUNCE = re.compile(r"開始|予約開始")
_BODY_START = 'class="base_entry"'
_BODY_END = "お知らせ一覧に戻る"
_LABELS = [
    re.compile(r"■\s*期間\s*[：:]"),
    re.compile(r"(?:ご)?予約期間\s*[：:]"),
    re.compile(r"(?:実施|開催|キャンペーン|応募)期間\s*[：:]"),
    re.compile(r"予約開始日\s*[】\]：:]?"),
]
_COND = re.compile(r"■\s*対象条件\s*[：:]\s*(\S{1,30})")
MAX_AGE_DAYS = 120


def list_url(year: int) -> str:
    return f"{BASE}/news/{year}/campaign/"


def parse_list(html: str) -> list[dict]:
    """一覧HTML → [{"id","title","raw_title","url","posted","status"}]。status は 'normal'/'ended'/'notice'。
    構造が違う(お知らせ一覧の目印が無い)ときは ValueError。0件は空リスト。"""
    if "postdate" not in html and "/news/" not in html:
        raise ValueError("ココスのお知らせ一覧の構造が想定と違います(news も postdate も無い)")
    out = []
    for m in _ITEM.finditer(html):
        d, p = _DATE.search(m.group(4)), _P.search(m.group(4))
        if not d or not p:
            continue
        raw = html_to_text(p.group(1))
        status, title = "normal", raw
        lead = _LEAD.match(raw)
        if lead:
            tag = lead.group(1)
            if "終了" in tag:
                status = "ended"
            elif "予告" in tag:
                status = "notice"
            if status != "normal" or _ANNOUNCE.search(tag):
                title = raw[lead.end():].strip()
        out.append({"id": f"{m.group(2)}-{m.group(3)}", "title": title, "raw_title": raw,
                    "url": urljoin(BASE, m.group(1)), "posted": datetime.date.fromisoformat(d.group(1)),
                    "status": status})
    return out


def parse_detail(html: str, today: datetime.date) -> dict:
    """詳細HTML → {"start","end","conditions"}。本文(base_entry〜「お知らせ一覧に戻る」)だけを読む。
    期間が読めなければ start/end とも None。"""
    i = html.find(_BODY_START)
    j = html.find(_BODY_END)
    text = html_to_text(html[i if i >= 0 else 0: j if j > i else len(html)])
    start = end = None
    for pat in _LABELS:
        m = pat.search(text)
        if m:
            start, end = parse_period(text[m.end(): m.end() + 90], today)
            if start or end:
                break
    if not (start or end):
        start, end = parse_period(text, today)
    c = _COND.search(text)
    return {"start": start, "end": end, "conditions": c.group(1) if c else None}


def is_measure(entry: dict, category: str) -> tuple[bool, str]:
    if entry["status"] == "ended":
        return False, "【終了しました】の記事(開始時の記事で記録済み)"
    if entry["status"] == "notice":
        return False, "【予告】の記事(開始時の本記事で記録する)"
    if category not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(グッズ・コラボ・メニュー・店舗の紹介の可能性)"
    return True, ""


def crawl(getter, today: datetime.date, known: dict | None = None) -> CrawlResult:
    known = known or {}
    years = [today.year] + ([today.year - 1] if today.month <= 2 else [])
    entries = []
    complete, note = True, ""
    for y in years:
        try:
            entries += parse_list(getter(list_url(y)))
        except NotFoundError:
            # 年初(前年の一覧も取る月)に限り、今年の一覧がまだ無い(404)のは正常とみなして前年分で続行する。
            # 前年の一覧の404や、年初以外の月の404は、URL変更などの異常なので従来どおり例外にする。
            if y != today.year or len(years) < 2:
                raise
            # 404 が「まだ無い」のか「URLが変わった」のか区別できないので、その日は終了判定をしない(安全側)
            complete = False
            note = f"今年({y})の一覧が404(年初でまだ無いとみなし、前年分だけで続行。終了判定はしない)"
            print(f"[warn] cocos: {note}", file=sys.stderr)
    campaigns, excluded = [], []
    ended_titles = {e["title"] for e in entries if e["status"] == "ended"}
    for e in entries:
        category = infer_category(e["title"])
        ok, why = is_measure(e, category)
        if ok and e["status"] == "normal" and e["title"] in ended_titles:
            ok, why = False, "同じタイトルの【終了しました】の記事があり、終了済み"
        if not ok:
            excluded.append({"title": e["raw_title"], "reason": why})
            continue
        rec = known.get(e["id"])
        if rec is not None:
            start, end, cond = rec.get("start_date"), rec.get("end_date"), rec.get("conditions_note")
        else:
            if (today - e["posted"]).days > MAX_AGE_DAYS:
                excluded.append({"title": e["raw_title"], "reason": f"投稿から{MAX_AGE_DAYS}日を超えた未記録の記事"})
                continue
            d = parse_detail(getter(e["url"]), today)
            if d["start"] is None and d["end"] is None:
                complete = False
            start, end = iso(d["start"]), iso(d["end"])
            cond = d["conditions"] or extract_conditions(e["title"])
        campaigns.append({
            "id": e["id"],
            "title": e["title"],
            "category": category,
            "start_date": start,
            "end_date": end,
            "benefit": extract_benefit(e["title"]),
            "conditions_note": cond,
            "official_url": e["url"],
            "source_url": list_url(int(e["id"][:4])),
        })
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded, note=note)
