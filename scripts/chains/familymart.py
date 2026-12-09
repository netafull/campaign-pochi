"""ファミリーマート(https://www.family.co.jp/campaign.html)のキャンペーン。

起点は一覧ページ1枚だけ(robots.txt は取得時点の 2026-12-09 に 404 = 全許可。取得はエンジンが自動で行う)。
一覧の1件ごとに「名前(h3)・期間(notes)・区分タグ(一般/ファミペイ)・公式の分類コード」が並ぶので、
期間が読める項目は詳細ページを取らない。
詳細(/campaign/spot/*.html)は画像中心で、本文に期間が書かれていないことを2件(朝ファミマのコンビ割・
カッキーン!生活応援割)で確認した。そのため、一覧に期間が無い項目は詳細を取らず、記録せずに除外する。
別一覧 /famipay/point-campaign.htm は決済系なので使わない。

記録するかどうかの判断基準:
  初期スコープは「店舗で使える施策」(値引き・クーポン・ポイント・抽選・プレゼント・福袋)。
  次のものは記録しない(excluded に理由つきで返す)。
   1. 決済系・POSA・プリペイド・他社ポイント(ファミペイ払い・還元・POSA・ストアカード・楽天/dポイント/Vポイント・
      teppay・NP後払いなど。タイトルかURLに語がある)。ファミペイ限定の無料引換クーポン・回数券・スタンプなど、
      店舗で使うものは記録し、conditions_note に「ファミペイ対象」と書く。
   2. 転送用のリンク(URLに /redirect/ を含む。ブランドページ・同一施策の別導線)。
   3. 公式サイト(www.family.co.jp)以外へのリンク。ただし「購入して応募」の抽選(ゲームソフト購入の応募など)は
      店舗の施策なので記録する。
   4. タイトルにも公式の分類(当たる・もらえる)にも施策の語が無いもの(新商品・フェア・案内・ブランドページ)。
   5. 一覧に期間が読めないもの(常設・案内の可能性。上に書いた通り詳細でも読めない)。
   6. 週替わりのローテーション施策「1個買うと、1個もらえる」(一般版 2023_1buy1-receipt_cp とファミペイ版 famipay_1buy1)。
      オーナー決定(2026-12-09)で、セブンのプライチと同じく初期スコープ外。同じURLのまま期間だけが毎週変わる
      常時型の企画で、1件ずつの「いつまで」を記録する価値が薄いため。
      区別の基準: タイトルが「1個買うと(、)1個もらえる」の形(買う数と、もらう数が同じで、対象商品が週ごとに入れ替わる
      汎用の企画)か、URLに 1buy1 を含むものだけを除外する。「対象のキリンビールいずれか2本同時に買うごとに
      ファミから1個もらえる！」「対象の菓子2個同時に買うごとに…1枚もらえる」のような、特定商品・特定期間の
      単発キャンペーンは対象のまま記録する。
  期間は一覧の notes の最初の「開始〜終了」。終了が無い(「12月1日(火) ～」)ものは終了日なしで記録する。
"""

from __future__ import annotations

import datetime
import hashlib
import html
import re
from urllib.parse import urljoin, urlsplit

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_period)

BASE = "https://www.family.co.jp"
LIST_URL = BASE + "/campaign.html"

CHAIN = {
    "slug": "familymart",
    "name": "ファミリーマート",
    "base_url": BASE,
    "official_url": LIST_URL,
    "source_label": "ファミリーマート公式サイト",
    "color": "#0277BD",
    "color_dark": "#4FC3F7",
    "order": 20,
    "max_requests_per_run": 6,  # 通常は一覧1回(+robots.txt 1回)
    "request_interval_seconds": 3,
}

FIXTURE_MAP = {LIST_URL: "familymart-campaign.html"}

_BLOCK = re.compile(r'<div class="ly-mod-infoset5">(.*?)</a>\s*</div>', re.S)
_META = re.compile(r'name="metaData"\s+value="([^"]*)"')
_HREF = re.compile(r'href="([^"]+)"')
_TAG = re.compile(r'<span class="ly-mod-tag[^"]*">(.*?)</span>', re.S)
_TITLE = re.compile(r'infoset5-ttl">(.*?)</h3>', re.S)
_NOTES = re.compile(r'infoset5-notes">(.*?)</p>', re.S)
_CODE = re.compile(r'campaignCategory&#034;:&#034;(\d+)|"campaignCategory":"(\d+)"')
_OWN_ID = re.compile(r"^/campaign/(?:spot/)?([A-Za-z0-9][A-Za-z0-9_.-]*?)\.html$")

_PAYMENT = re.compile(
    r"POSA|プリペイド|ストアカード|払い|決済|チャージ|還元|楽天|dポイント|Vポイント|SPU|teppay|クレジット|ポイントプラス", re.I)
_WEEKLY_1BUY1 = re.compile(r"1個(?:を)?買うと[、,\s]*1個(?:もらえる|無料|プレゼント)")
_PURCHASE_LOTTERY = re.compile(r"(?:購入|買).*(?:抽選|プレゼント|応募|当たる)")
_EXTRA_DISCOUNT = re.compile(r"割(?![りあ])|お買い得|挑戦価格|セール")
_EXTRA_COUPON = re.compile(r"回数券|ボトルキープ")


def parse_list(html_text: str, today: datetime.date) -> list[dict]:
    """一覧HTML → [{"id","title","url","tags","code","notes","start","end"}](ページの並び順)。
    構造が違う(ly-mod-infoset5 が無い)ときは ValueError。0件は空リスト(目印の枠があるとき)。"""
    if "ly-mod-infoset5" not in html_text and "campaignWrap" not in html_text:
        raise ValueError("ファミリーマートのキャンペーン一覧の構造が想定と違います(ly-mod-infoset5 も campaignWrap も無い)")
    out, seen = [], set()
    for m in _BLOCK.finditer(html_text):
        block = m.group(1)
        t, h = _TITLE.search(block), _HREF.search(block)
        if not t or not h:
            continue
        url = urljoin(LIST_URL, html.unescape(h.group(1)).strip())
        if url in seen:
            continue
        seen.add(url)
        title = html_to_text(t.group(1))
        if not title:
            continue
        meta = _META.search(block)
        code = ""
        if meta:
            cm = _CODE.search(meta.group(1)) or _CODE.search(html.unescape(meta.group(1)))
            code = (cm.group(1) or cm.group(2)) if cm else ""
        n = _NOTES.search(block)
        notes = html_to_text(n.group(1)) if n else ""
        tags = [html_to_text(x) for x in _TAG.findall(block)]
        start, end = parse_period(notes, today)
        out.append({"id": local_id(url), "title": title, "url": url, "tags": tags, "code": code,
                    "notes": notes, "start": start, "end": end})
    return out


def local_id(url: str) -> str:
    """公式の特設ページは名前(拡張子なし)を、外部リンクはURLのハッシュを識別子にする。"""
    parts = urlsplit(url)
    if parts.netloc == "www.family.co.jp":
        m = _OWN_ID.match(parts.path)
        if m:
            return m.group(1)
    return "ext-" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


def categorize(title: str, code: str = "") -> str:
    """カテゴリ。福袋 > 抽選・当選の語 > クーポン > 共通の推定 > ファミマ固有の語(割・回数券など) > 公式の分類(当たる・もらえる)。"""
    if "福袋" in title:
        return "福袋"
    if re.search(r"抽選|当選|当たる|応募", title):
        return "抽選・プレゼント"
    if "クーポン" in title:
        return "クーポン"
    c = infer_category(title)
    if c != "その他":
        return c
    if _EXTRA_COUPON.search(title):
        return "クーポン"
    if _EXTRA_DISCOUNT.search(title):
        return "値引き"
    if code == "3":  # 公式の分類「当たる・もらえる」
        return "抽選・プレゼント"
    return "その他"


def is_measure(e: dict) -> tuple[bool, str]:
    """記録するか。(記録する?, 除外理由)。基準は上のモジュール説明を参照。"""
    if "/redirect/" in e["url"]:
        return False, "転送用のリンク(ブランドページ・同一施策の別導線)"
    if _WEEKLY_1BUY1.search(e["title"]) or "1buy1" in e["url"].lower():
        return False, "週替わりの「1個買うと、1個もらえる」(セブンのプライチと同じく初期スコープ外)"
    if _PAYMENT.search(e["title"]) or "posa" in e["url"].lower():
        return False, "決済系・POSA・プリペイド・他社ポイント(今回は記録しない)"
    if urlsplit(e["url"]).netloc != "www.family.co.jp" and not _PURCHASE_LOTTERY.search(e["title"]):
        return False, "公式サイト外へのリンク(他社の施策・サービス)"
    category = categorize(e["title"], e["code"])
    if category not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(新商品・フェア・案内の可能性)"
    if e["start"] is None and e["end"] is None:
        return False, "一覧に期間が読めない(常設・案内の可能性。詳細も画像で期間が読めない)"
    return True, ""


def conditions_for(e: dict) -> str | None:
    parts = []
    if "ファミペイ" in e["tags"]:
        parts.append("ファミペイ対象")
    other = extract_conditions(e["title"])
    if other and not any(other in p or p in other for p in parts):
        parts.append(other)
    return "、".join(parts[:2]) or None


def build(entries: list[dict]) -> tuple[list[dict], list[dict]]:
    campaigns, excluded = [], []
    for e in entries:
        ok, why = is_measure(e)
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        campaigns.append({
            "id": e["id"],
            "title": e["title"],
            "category": categorize(e["title"], e["code"]),
            "start_date": iso(e["start"]),
            "end_date": iso(e["end"]),
            "benefit": extract_benefit(e["title"]),
            "conditions_note": conditions_for(e),
            "official_url": e["url"],
            "source_url": LIST_URL,
        })
    return campaigns, excluded


def crawl(getter, today: datetime.date) -> CrawlResult:
    campaigns, excluded = build(parse_list(getter(LIST_URL), today))
    return CrawlResult(complete=True, campaigns=campaigns, excluded=excluded)
