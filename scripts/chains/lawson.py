"""ローソン(https://www.lawson.co.jp/)のキャンペーン。

ローソンには施策を1か所にまとめた一覧が無いので、同じ公式サイトの3つの一覧から発見する(robots.txt はエンジンが確認。
2026-12-27 時点の Disallow は /service/collaboration/ubereats/pharmaceuticals/ と /lab/challengers/ だけ):
  1. お得なセール情報 /recommend/sale/index.html
     1件ごとに「名前(p.ttl)」と「開催期間(2026.12.22 - 2027.01.04)」が一覧に並ぶ。詳細は取らない。
  2. ローソンアプリの新着情報 /lab/app/ (「Pick UP!」欄と「アプリの新着情報」欄。機能紹介の記事は対象外)
     一覧は名前と日付だけなので、未記録の記事だけ詳細(/lab/app/art/<番号>_8411.html)の「■キャンペーン期間」を読む。
  3. エンタメ・キャンペーン /campaign/ (ローソン研究所の特設 /lab/campaign/<名前>/ へのリンク)
     名前に施策の語があるものだけ、特設ページの「購入期間・応募期間」などの欄を読む。特設は同じURLのまま
     月替わりで中身が入れ替わる(例: アプリでLガチャ)ので、記録済みでも毎回取り直し、id に開始月を付ける。
パーサ(parse_sale_list・parse_app_list・parse_entame_list・parse_app_period・parse_lab_period)はネットワークに触れない純粋関数。

記録するかどうかの判断基準:
  共通: 期間が日付で読めて、名前に施策の語(値引き・クーポン・ポイント・抽選・プレゼント・福袋)があるもの。
        新商品・フェア・コラボのグッズ/フードの案内(「Mrs. GREEN APPLE キャンペーン」のように名前に施策の語が無い特設)は記録しない。
  1. お得なセール情報: 次の「週替わりの商品別企画」は記録しない(セブンのプライチ・ファミマの「1個買うと1個もらえる」を
     初期スコープ外にしたオーナー決定 2026-12-09 と同じ扱い。2026-12-27 時点で一覧60件のうち57件がこれに当たり、
     メーカー・商品ごとに同じ名前の項目が並ぶため「いつまで」を1件ずつ記録する価値が薄い)。
       - 「お菓子1個もらえるキャンペーン」「飲料1本もらえるキャンペーン」の形(対象商品を買うと1個もらえる。ローソンの 1buy1)
       - 「対象の…を2個同時購入で100円引」「…を2個一緒に買うごとに50円引」の形(まとめ買い値引き)
       - 「… お買い得セール」の形(商品カテゴリの特価)
     残る「アイス値引券がもらえるキャンペーン」のようなレシート値引券(次回使えるクーポン)は記録する(カテゴリはクーポン)。
     範囲を広げるときは ROTATION_PATTERNS を空にする(オーナー判断)。
  2. アプリの新着情報: ギフトカード・POSA・決済系(「驚愕ギフトカード祭」「Google Play ギフトカード」など)は記録しない
     (セブン・ファミマと同じ)。詳細に「■キャンペーン期間」が無い記事は記録せず、その日は complete=False。
     期間は「■キャンペーン期間」欄の中の期間(エントリー・購入期間/応募期間/クーポン利用期間)の一番早い開始日〜一番遅い終了日
     (セブンと同じく、クーポンは使える期間の終わりまでを施策の期間とみなす)。
  3. エンタメ・キャンペーン: 名前に施策の語がある特設だけ(2026-12-27 時点では「買うほど回せる！アプリでLガチャ」の1件)。
     期間は特設の「購入期間/実施期間/キャンペーン期間/応募期間/エントリー期間」欄(画像の代替テキストに書かれている)の
     一番早い開始日〜一番遅い終了日。景品の「発券期間・利用期間」は施策の期間に含めない。
  タイトルは一覧の名前。説明文・画像・応募方法・注意事項・対象商品の一覧は読まない(期間の欄だけを読む)。
"""

from __future__ import annotations

import datetime
import re
from urllib.parse import urljoin

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_period)

BASE = "https://www.lawson.co.jp"
SALE_URL = BASE + "/recommend/sale/index.html"
APP_URL = BASE + "/lab/app/"
ENTAME_URL = BASE + "/campaign/"

# 1回の実行で取る詳細の上限(未記録のアプリ記事 + 特設)。超えた分はその日は取らず complete=False
MAX_DETAILS = 8

CHAIN = {
    "slug": "lawson",
    "name": "ローソン",
    "base_url": BASE,
    "official_url": SALE_URL,
    "source_label": "ローソン公式サイト",
    "color": "#283593",
    "color_dark": "#9FA8DA",
    "order": 25,
    # robots.txt 1 + 一覧3 + 詳細(未記録のアプリ記事と特設。通常1〜3件、上限 MAX_DETAILS)
    "max_requests_per_run": 12,
    "request_interval_seconds": 8,
}

FIXTURE_MAP = {
    SALE_URL: "lawson-sale.html",
    APP_URL: "lawson-lab-app.html",
    ENTAME_URL: "lawson-campaign.html",
    BASE + "/lab/campaign/lgacha/": "lawson-lab-lgacha.html",
}
for _n in ("1534199", "1535094", "1535226", "1534060"):
    FIXTURE_MAP[f"{BASE}/lab/app/art/{_n}_8411.html"] = f"lawson-app-{_n}.html"

# 週替わりの商品別企画(記録しない。モジュール説明の 1)
ROTATION_PATTERNS = (
    re.compile(r"\d+\s*(?:個|本|点|枚)もらえるキャンペーン"),
    re.compile(r"同時購入で|一緒に買うごとに|まとめ買い"),
    re.compile(r"お買い得セール\s*$"),
)
_PAYMENT = re.compile(r"ギフトカード|POSA|プリペイド|PayPay|楽天ペイ|au PAY|d払い|クレジット|チャージ|nanaco", re.I)
_COUPON_WORDS = re.compile(r"値引券|割引券|無料券|引換券")

_RE_SALE_ITEM = re.compile(
    r'<a\s+href="(/recommend/sale/detail/(\d+)_\d+\.html)"[^>]*>(.*?)</a>', re.S)
_RE_TTL = re.compile(r'class="ttl"[^>]*>(.*?)</p>', re.S)
_RE_DATE_DL = re.compile(r'class="date"[^>]*>(.*?)</dl>', re.S)
_RE_APP_ITEM = re.compile(r'<a\s+href="(/lab/app/art/(\d+)_\d+\.html)"[^>]*>(.*?)</a>', re.S)
_RE_APP_TITLE = re.compile(r'class="(?:slider_title|title)"[^>]*>(.*?)</p>', re.S)
_RE_ENTAME_ITEM = re.compile(r'<li>\s*<p class="img"><a href="(/lab/campaign/([A-Za-z0-9][A-Za-z0-9_-]*)/)"', re.S)
_RE_IMG_ALT = re.compile(r'<img\b[^>]*\balt="([^"]*)"[^>]*>', re.S)


def _strip_comments(s: str) -> str:
    return re.sub(r"<!--.*?-->", "", s, flags=re.S)


# ---------------------------------------------------------------------------
# 一覧
# ---------------------------------------------------------------------------

def parse_sale_list(html_text: str, today: datetime.date) -> list[dict]:
    """お得なセール情報 → [{"id","title","url","start","end"}]。構造が違えば ValueError、0件は空リスト。"""
    if 'id="recommendSaleList"' not in html_text:
        raise ValueError("ローソンのお得なセール情報の構造が想定と違います(recommendSaleList が無い)")
    out, seen = [], set()
    for m in _RE_SALE_ITEM.finditer(_strip_comments(html_text)):
        t, dl = _RE_TTL.search(m.group(3)), _RE_DATE_DL.search(m.group(3))
        if not t or m.group(2) in seen:
            continue
        title = html_to_text(t.group(1))
        if not title:
            continue
        seen.add(m.group(2))
        start, end = parse_period(html_to_text(dl.group(1)).replace("開催期間", ""), today) if dl else (None, None)
        out.append({"id": "sale-" + m.group(2), "title": title, "url": urljoin(BASE, m.group(1)),
                    "start": start, "end": end})
    return out


def parse_app_list(html_text: str) -> list[dict]:
    """ローソンアプリの「Pick UP!」欄と「アプリの新着情報」欄 → [{"id","title","url"}]。
    機能紹介(「ローソンアプリの嬉しい機能」欄)の記事は含めない。構造が違えば ValueError。"""
    if 'id="articles"' not in html_text or 'id="pickup"' not in html_text:
        raise ValueError("ローソンアプリのページの構造が想定と違います(pickup / articles が無い)")
    s = _strip_comments(html_text)
    parts = []
    a = s.find('id="pickup"')
    b = s.find('id="mainArticles"', a)
    parts.append(s[a:b if b > a else len(s)])
    c = s.find('id="articles"')
    d_ = s.find('id="more"', c)
    parts.append(s[c:d_ if d_ > c else len(s)])
    out, seen = [], set()
    for part in parts:
        for m in _RE_APP_ITEM.finditer(part):
            t = _RE_APP_TITLE.search(m.group(3))
            if not t or m.group(2) in seen:
                continue
            title = html_to_text(t.group(1))
            if not title:
                continue
            seen.add(m.group(2))
            out.append({"id": "app-" + m.group(2), "title": title, "url": urljoin(BASE, m.group(1))})
    return out


def parse_entame_list(html_text: str) -> list[dict]:
    """エンタメ・キャンペーン一覧 → [{"slug","title","url"}](/lab/campaign/<名前>/ の特設だけ)。構造が違えば ValueError。"""
    s = _strip_comments(html_text)
    if 'id="sec-00"' not in s and 'id="sec-02"' not in s:
        raise ValueError("ローソンのエンタメ・キャンペーン一覧の構造が想定と違います(sec-00 / sec-02 が無い)")
    out, seen = [], set()
    for sec in re.finditer(r'<section class="cf" id="sec-\d+">(.*?)</section>', s, re.S):
        for li in re.finditer(r"<li>(.*?)</li>", sec.group(1), re.S):
            m = _RE_ENTAME_ITEM.match("<li>" + li.group(1))
            t = _RE_TTL.search(li.group(1))
            if not m or not t or m.group(2) in seen:
                continue
            title = html_to_text(t.group(1))
            if not title:
                continue
            seen.add(m.group(2))
            out.append({"slug": m.group(2), "title": title, "url": urljoin(BASE, m.group(1))})
    return out


# ---------------------------------------------------------------------------
# 詳細(期間の欄だけを読む)
# ---------------------------------------------------------------------------

def _span(periods) -> tuple:
    starts = [s for s, _ in periods if s]
    ends = [e for _, e in periods if e]
    start = min(starts) if starts else None
    end = max(ends) if ends else None
    if start and end and end < start:
        return None, None
    return start, end


_RE_APP_SECTION = re.compile(r"■\s*(?:キャンペーン|実施|開催)期間\s*■?")
_RE_SUBLABEL = re.compile(r"[^\s：:■]{0,20}期間\s*[：:]")


def parse_app_period(html_text: str, today: datetime.date) -> tuple:
    """アプリ記事の詳細 → (開始日, 終了日)。「■キャンペーン期間」欄(次の■まで)の中の期間の、一番早い開始日〜一番遅い終了日。
    欄が無ければ (None, None)。"""
    a = html_text.find('<article id="article"')
    b = html_text.find("</article>", a)
    text = html_to_text(html_text[a if a >= 0 else 0: b if b > a else len(html_text)])
    m = _RE_APP_SECTION.search(text)
    if not m:
        return None, None
    section = text[m.end():].split("■", 1)[0]
    pieces = _RE_SUBLABEL.split(section)
    periods = [parse_period(p, today) for p in pieces if p.strip()]
    if not any(s or e for s, e in periods):
        periods = [parse_period(section, today)]
    return _span(periods)


_RE_LAB_LABEL = re.compile(r"(?:購入|実施|キャンペーン|応募|開催|エントリー)期間\s*[：:]?\s*(?=\d)")


def parse_lab_period(html_text: str, today: datetime.date) -> tuple:
    """ローソン研究所の特設 → (開始日, 終了日)。画像の代替テキストを含む本文から「購入期間・応募期間」などの欄
    (ラベルの直後に日付があるものだけ)を読み、一番早い開始日〜一番遅い終了日。景品の発券・利用期間は読まない。"""
    s = re.sub(r"<(script|style)\b.*?</\1>", "", html_text, flags=re.S | re.I)
    s = _RE_IMG_ALT.sub(lambda m: " " + m.group(1) + " ", s)
    text = html_to_text(s)
    periods = []
    for m in _RE_LAB_LABEL.finditer(text):
        periods.append(parse_period(text[m.end():m.end() + 60], today))
    return _span(periods)


# ---------------------------------------------------------------------------
# 判定と組み立て
# ---------------------------------------------------------------------------

def category_of(title: str) -> str:
    """「ポイントカードを連携すると無料券」のような名前でポイントと誤らないよう「ポイントカード」を外して推定し、
    値引券・無料券などがもらえるものはクーポンにする。"""
    cat = infer_category(title.replace("ポイントカード", ""))
    if cat in ("値引き", "抽選・プレゼント") and _COUPON_WORDS.search(title) and not re.search(r"抽選|当たる", title):
        return "クーポン"
    return cat


def gate(title: str, route: str) -> tuple[bool, str, str]:
    """名前だけで決まる除外。(記録候補?, 除外理由, カテゴリ)。"""
    cat = category_of(title)
    if route == "sale":
        for pat in ROTATION_PATTERNS:
            if pat.search(title):
                return False, "週替わりの商品別企画(1個もらえる・まとめ買い値引き・お買い得セール。初期スコープ外)", cat
    if _PAYMENT.search(title):
        return False, "ギフトカード・POSA・決済系", cat
    if cat not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(期間限定商品・フェア・コラボの案内の可能性)", cat
    return True, "", cat


def _record(cid, title, category, start, end, url, source):
    return {
        "id": cid,
        "title": title,
        "category": category,
        "start_date": iso(start),
        "end_date": iso(end),
        "benefit": extract_benefit(title),
        "conditions_note": extract_conditions(title),
        "official_url": url,
        "source_url": source,
    }


def crawl(getter, today: datetime.date, known: dict | None = None) -> CrawlResult:
    known = known or {}
    campaigns, excluded, complete = [], [], True
    details = 0

    # 1. お得なセール情報(一覧だけで完結)
    for e in parse_sale_list(getter(SALE_URL), today):
        ok, why, cat = gate(e["title"], "sale")
        if ok and e["start"] is None and e["end"] is None:
            ok, why = False, "開催期間が日付で読めない"
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        campaigns.append(_record(e["id"], e["title"], cat, e["start"], e["end"], e["url"], SALE_URL))

    # 2. ローソンアプリの新着情報(未記録の記事だけ詳細)
    for e in parse_app_list(getter(APP_URL)):
        ok, why, cat = gate(e["title"], "app")
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        rec = known.get(e["id"])
        if rec and rec.get("end_date"):
            start = datetime.date.fromisoformat(rec["start_date"]) if rec.get("start_date") else None
            end = datetime.date.fromisoformat(rec["end_date"])
        else:
            if details >= MAX_DETAILS:
                complete = False
                excluded.append({"title": e["title"], "reason": "詳細の取得上限に達したため翌日に回す"})
                continue
            details += 1
            start, end = parse_app_period(getter(e["url"]), today)
            if start is None and end is None:
                complete = False  # 定型の欄が無い(構造変更か未掲載)。その日は終了判定をしない
                excluded.append({"title": e["title"], "reason": "詳細に「■キャンペーン期間」が無い"})
                continue
        campaigns.append(_record(e["id"], e["title"], cat, start, end, e["url"], APP_URL))

    # 3. エンタメ・キャンペーン(施策の語がある特設だけ。毎回取り直す)
    for e in parse_entame_list(getter(ENTAME_URL)):
        ok, why, cat = gate(e["title"], "lab")
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        if details >= MAX_DETAILS:
            complete = False
            excluded.append({"title": e["title"], "reason": "詳細の取得上限に達したため翌日に回す"})
            continue
        details += 1
        start, end = parse_lab_period(getter(e["url"]), today)
        if start is None and end is None:
            complete = False
            excluded.append({"title": e["title"], "reason": "特設に期間の欄が見つからない"})
            continue
        month = (start or end).strftime("%Y%m")
        campaigns.append(_record(f"lab-{e['slug']}-{month}", e["title"], cat, start, end, e["url"], ENTAME_URL))

    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded)

