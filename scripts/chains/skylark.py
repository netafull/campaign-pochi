"""すかいらーくグループ(https://www.skylark.co.jp)のキャンペーン。

グループ横断の施策を「すかいらーく」名義の1チェーンで記録し、対象ブランドがページから読めるときは
brands に入れる。ブランド単独のフェア(/gusto/menu/fair/ など)は期間限定「商品」の紹介なので対象外。

取得するのは www.skylark.co.jp の次の3ページだけ(robots.txt の確認はエンジンが行う):
  1. /skpoint/campaign/ … すかいらーくポイントのキャンペーン一覧。「開催中のキャンペーン」欄だけを読む
     (「終了したキャンペーン」欄は期間が無く、過去分なので読まない)。期間は「2026年12月16日23時59分まで」
     のように文字で書かれる。
  2. /campaign1/ ・ 3. /campaign2/ … グループ合同の特設ページ(枠は使い回され、中身は入れ替わる)。
     本文はほぼ画像で、読めるのは <title>・og:title・meta description だけ。
     そこから期間が読めたときは記録する。読めないときは period_supplements.json の補足(人が公式プレスリリースで
     確認した期間。URLとタイトルの両方が一致したものだけ)を探し、あれば記録、無ければ除外する
     (2026-12-09 時点: /campaign2/ の半額クーポン祭りは補足で記録、/campaign1/ は期間が無く除外)。
     ページから期間が読めたときは、補足があってもページの値を使う。
  /cross_brand/coupon/ は「すかいらーくアプリの紹介」で、個々のクーポンも施策も載っていない常設案内なので、
  取得しない。
  アクセスしてはいけないホスト(corp.skylark.co.jp・takeout.skylark.co.jp)と PR TIMES には触れない。

記録するかどうかの判断基準(is_measure):
  1. 期間が日付で読めること(開始日か終了日のどちらか)。ページの文字で読めないときは、人が公式リリースで
     確認した補足(period_supplements.json)があれば使う。どちらも無いものは記録しない
     (終了日が無いまま「開催中」が残り続けるのを避ける)。
  2. 施策のカテゴリであること(値引き・クーポン・ポイント・抽選・プレゼント・福袋)。
     名前から施策の語が見つからないもの(ジョブチューン掲載メニューの特集のような商品紹介)は記録しない。
  3. 同じ詳細ページを使い回す「第1弾」「第2弾」は別のキャンペーンとして記録するため、id に第N弾を含める。
"""

from __future__ import annotations

import datetime
import hashlib
import html as _html
import re
from urllib.parse import urljoin

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             find_period_supplement, html_to_text, infer_category, iso, load_period_supplements,
                             nfkc, parse_period)

try:  # 404 だけは捕まえてよい(スロットページが無くなることがある)
    from fetch import NotFoundError
except ImportError:  # pragma: no cover
    class NotFoundError(Exception):
        pass

BASE = "https://www.skylark.co.jp"
SKPOINT_URL = BASE + "/skpoint/campaign/"
SLOT_URLS = [BASE + "/campaign1/", BASE + "/campaign2/"]

CHAIN = {
    "slug": "skylark",
    "name": "すかいらーく",
    "base_url": BASE,
    "official_url": SKPOINT_URL,
    "source_label": "すかいらーくグループ公式サイト",
    "color": "#37474F",
    "color_dark": "#B0BEC5",
    "order": 80,
    "max_requests_per_run": 6,  # robots.txt 1 + ポイント一覧 1 + 特設2 = 通常4回
    "request_interval_seconds": 3,
}

# オフライン実行(crawl.py --offline)で使うfixture(tests/fixtures/ 内)
FIXTURE_MAP = {
    SKPOINT_URL: "skylark-skpoint-campaign.html",
    SLOT_URLS[0]: "skylark-campaign1.html",
    SLOT_URLS[1]: "skylark-campaign2.html",
}

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_ITEM = re.compile(r'<dd\s+class="campaign-description"[^>]*>(.*?)</dd>', re.S)
_HREF = re.compile(r'<a\s+[^>]*?href="([^"]+)"', re.S)
_TITLE = re.compile(r'class="campaign-contents-title"[^>]*>(.*?)</h4>', re.S)
_PERIOD = re.compile(r'class="campaign-period"[^>]*>(.*?)</p>', re.S)
_DAI = re.compile(r"第\s*([0-9０-９一二三四五六七八九十]+)\s*弾")
_META_DESC = re.compile(r'<meta\s+name="description"\s+content="([^"]*)"', re.S)
_OG_TITLE = re.compile(r'<meta\s+property="og:title"\s+content="([^"]*)"', re.S)
_BRAND_ALT = re.compile(r'<img[^>]*\balt="([^"]+?)メニュー"', re.S)
_SITE_SUFFIX = re.compile(r"\s*[|｜]\s*すかいらーくグループ\s*$")


# ---------------------------------------------------------------------------
# パーサ(ネットワークに触れない純粋関数)
# ---------------------------------------------------------------------------

def _num(s: str) -> str:
    s = nfkc(s)
    table = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10"}
    return table.get(s, s)


def _slug(url: str) -> str:
    """URL 末尾のファイル名(拡張子なし)。公式の特設は /skpoint/campaign/<slug>.html の形。"""
    path = url.split("?")[0].split("#")[0].rstrip("/")
    last = path.rsplit("/", 1)[-1]
    last = re.sub(r"\.html?$", "", last)
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", last) and last not in ("index",):
        return last
    return "ext-" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


def local_id(url: str, title: str) -> str:
    """skpoint-<ページ名>(第N弾があれば -dai<N>)。同じページを使い回す第2弾を別物にする。"""
    base = "skpoint-" + _slug(url)
    m = _DAI.search(nfkc(title))
    return f"{base}-dai{_num(m.group(1))}" if m else base


def parse_skpoint(html: str, today: datetime.date) -> list[dict]:
    """/skpoint/campaign/ の「開催中のキャンペーン」欄 → [{"title","period_text","url","start","end"}]。
    開催中が無い(欄が空)ときは空リスト。欄そのものが見つからなければ ValueError。"""
    s = _COMMENT.sub("", html)
    m = re.search(r'class="[^"]*campaign-held[^"]*"', s)
    if not m or "campaign-term" not in s:
        raise ValueError("すかいらーくポイントのキャンペーン一覧の構造が想定と違います(開催中の欄が見つからない)")
    block = s[m.end():]
    # 欄の終わり = 「終了したキャンペーン」の見出し(無ければ末尾まで)
    end = re.search(r'end-campaign-term|終了したキャンペーン', block)
    if end:
        block = block[:end.start()]
    out = []
    for it in _ITEM.finditer(block):
        body = it.group(1)
        h, t = _HREF.search(body), _TITLE.search(body)
        if not h or not t:
            continue
        title = html_to_text(t.group(1))
        if not title:
            continue
        p = _PERIOD.search(body)
        period_text = html_to_text(p.group(1)) if p else ""
        start, end_d = parse_period(period_text, today) if period_text else (None, None)
        out.append({"title": title, "period_text": period_text, "url": urljoin(SKPOINT_URL, _html.unescape(h.group(1))),
                    "start": start, "end": end_d})
    return out


def parse_slot(html: str, url: str, today: datetime.date) -> dict:
    """/campaign1/・/campaign2/ のような特設ページ → {"title","description","url","start","end","brands"}。
    読むのは og:title(無ければ <title>)・meta description・「○○メニュー」という画像の alt(ブランド名)だけ。
    構造が違う(タイトルが取れない)ときは ValueError。"""
    s = _COMMENT.sub("", html)
    m = _OG_TITLE.search(s) or re.search(r"<title>(.*?)</title>", s, re.S)
    if not m:
        raise ValueError(f"すかいらーくの特設ページの構造が想定と違います(タイトルが無い): {url}")
    title = _SITE_SUFFIX.sub("", html_to_text(m.group(1)))
    if not title:
        raise ValueError(f"すかいらーくの特設ページのタイトルが空です: {url}")
    d = _META_DESC.search(s)
    description = html_to_text(d.group(1)) if d else ""
    start, end = parse_period(description, today) if description else (None, None)
    brands: list[str] = []
    for b in _BRAND_ALT.findall(s):
        b = html_to_text(b)
        if b and b not in brands:
            brands.append(b)
    return {"title": title, "description": description, "url": url, "start": start, "end": end, "brands": brands}


def is_measure(entry: dict, category: str) -> tuple[bool, str]:
    """記録するか。(記録する?, 除外理由)。基準は上のモジュール説明を参照。"""
    if entry["start"] is None and entry["end"] is None:
        return False, "期間が文字で読めない(画像のみ・常設の案内)"
    if category not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(商品紹介・フェアの可能性)"
    return True, ""


def _record(cid: str, e: dict, category: str, source_url: str, supplement: dict | None = None) -> dict:
    rec = {
        "id": cid,
        "title": e["title"],
        "category": category,
        "start_date": iso(e["start"]),
        "end_date": iso(e["end"]),
        "benefit": extract_benefit(e["title"]),
        "conditions_note": extract_conditions(e["title"]),
        "official_url": e["url"],
        "source_url": source_url,
    }
    if supplement:  # ページに期間が無く、人が公式リリースで確認した補足を使うとき
        rec["start_date"] = supplement["start_date"]
        rec["end_date"] = supplement["end_date"]
        rec["benefit"] = supplement.get("benefit") or rec["benefit"]
        rec["conditions_note"] = supplement.get("conditions_note") or rec["conditions_note"]
        rec["source_url"] = supplement["source_url"]
    if e.get("brands"):
        rec["brands"] = list(e["brands"])
    return rec


def build_skpoint(entries: list[dict]) -> tuple[list[dict], list[dict]]:
    campaigns, excluded = [], []
    for e in entries:
        category = infer_category(e["title"])
        ok, why = is_measure(e, category)
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        campaigns.append(_record(local_id(e["url"], e["title"]), e, category, SKPOINT_URL))
    return campaigns, excluded


def build_slot(entry: dict, supplements=None) -> tuple[list[dict], list[dict]]:
    """supplements: 期間の補足のリスト(省略すると period_supplements.json を読む)。"""
    category = infer_category(entry["title"], entry["description"])
    supplement = None
    if entry["start"] is None and entry["end"] is None:  # ページから期間が読めたときは補足を使わない
        supplement = find_period_supplement("skylark", entry["url"], entry["title"], supplements)
        if supplement:
            entry = {**entry, "start": datetime.date.fromisoformat(supplement["start_date"]),
                     "end": datetime.date.fromisoformat(supplement["end_date"])}
    ok, why = is_measure(entry, category)
    if not ok:
        return [], [{"title": entry["title"], "reason": why}]
    # 枠(/campaignN/)は使い回されるので、id はタイトルから作る(中身が変われば別のキャンペーン)
    cid = "grp-" + hashlib.sha1(nfkc(entry["title"]).encode("utf-8")).hexdigest()[:10]
    return [_record(cid, entry, category, entry["url"], supplement)], []


def crawl(getter, today: datetime.date) -> CrawlResult:
    campaigns, excluded = [], []
    complete = True
    supplements = load_period_supplements()
    c, x = build_skpoint(parse_skpoint(getter(SKPOINT_URL), today))
    campaigns += c
    excluded += x
    for url in SLOT_URLS:
        try:
            html = getter(url)
        except NotFoundError:
            excluded.append({"title": url, "reason": "特設ページが無い(404)"})
            continue
        c, x = build_slot(parse_slot(html, url, today), supplements)
        campaigns += c
        excluded += x
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded)
