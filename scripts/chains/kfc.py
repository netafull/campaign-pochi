"""ケンタッキーフライドチキン(https://www.kfc.co.jp/campaigns)のキャンペーン。

起点は公式サイトの「キャンペーン」一覧1枚。一覧は2つの欄に分かれる:
  - 先頭の欄: 自社のキャンペーン(/lp/<名前> や /campaign/<名前> の特設ページ)。名前と日付(掲載日とみられ、
    開始日かどうかは確認できないので使わない)だけが並ぶ。
  - 「提携キャンペーン」欄: PayPay・楽天Pay・三井住友カード・JR西日本など他社サイトへのリンク。
期間は特設ページの本文に散らばって書かれ、定型の欄が無い。特設はNext.jsの埋め込みデータ(self.__next_f)に本文が入るので、
エスケープを戻してから「配布期間：」「キャンペーン期間：」のようにラベルの直後に日付がある欄だけを読む。
robots.txt はエンジンが確認する(2026-12-27 時点で /lp/・/campaign/・/campaigns は許可。/coupon/qr などは不許可で、触らない)。
コーポレートサイト japan.kfc.co.jp のニュースリリースは、商品・調査・広告の発表が中心で、施策が商品発表の中に混ざる書き方のため
使わない(2026-12-27 に1件確認して見送り)。パーサ(parse_list・parse_period_from_detail)はネットワークに触れない純粋関数。

記録するかどうかの判断基準:
  1. 「提携キャンペーン」欄(他社サイトの決済・カード・交通系の施策)は記録しない。期間がKFC公式サイトに書かれておらず、
     取得元を各チェーンの公式サイトに限る決まり(AGENTS.md)で他社サイトは読まないため。セブン・ファミマの決済系の除外とも揃う。
  2. 自社の欄でも、他社ポイント・決済・プリペイド(【Vポイント】ID連携、PayPay、KFCカードなど)は記録しない(ファミマと同じ)。
  3. 名前に施策の語(値引き・クーポン・ポイント・抽選・プレゼント・福袋)があること。サービス案内(KFCデリバリー)・
     商品やコラボの紹介は記録しない。
  4. 特設に期間の欄が読めないものは記録しない(常設の案内か、本文から期間を確定できないもの)。
  期間は、ラベルつきの期間(キャンペーン・実施・開催・応募・配布・対象・参加・エントリー・購入期間)の一番早い開始日〜一番遅い終了日。
  特設のURL(/lp/enoteca など)は毎年使い回される可能性があるので、記録済みでも毎回特設を取り直し、id に開始月を付ける
  (例 lp-enoteca-202605)。公式が期間を延長すれば、その日の取得で終了日が更新される。
タイトルは一覧の名前。説明文・画像・応募方法・注意事項は読まない(期間の欄だけを読む)。
"""

from __future__ import annotations

import datetime
import html
import re
from urllib.parse import urljoin

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_period)

BASE = "https://www.kfc.co.jp"
LIST_URL = BASE + "/campaigns"

# 1回の実行で取る特設の上限。超えた分はその日は取らず complete=False
MAX_DETAILS = 6

CHAIN = {
    "slug": "kfc",
    "name": "ケンタッキー",
    "base_url": BASE,
    "official_url": LIST_URL,
    "source_label": "ケンタッキーフライドチキン公式サイト",
    "color": "#BF360C",
    "color_dark": "#FF8A65",
    "order": 35,
    "max_requests_per_run": 8,  # robots.txt 1 + 一覧1 + 特設(通常0〜3件、上限 MAX_DETAILS)
    "request_interval_seconds": 8,
}

FIXTURE_MAP = {
    LIST_URL: "kfc-campaigns.html",
    BASE + "/lp/enoteca": "kfc-lp-enoteca.html",
    BASE + "/lp/vpoint": "kfc-lp-vpoint.html",
}

_PAYMENT = re.compile(r"PayPay|楽天\s*Pay|楽天ペイ|Vポイント|dポイント|Ponta|au PAY|d払い|クレジット|KFCカード|"
                      r"プリペイド|チャージ|商品券|ギフト券|三井住友カード", re.I)
_RE_A = re.compile(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_RE_P = re.compile(r"<p\b[^>]*>(.*?)</p>", re.S)
_RE_ALT = re.compile(r'<img\b[^>]*\balt="([^"]*)"', re.S)
_RE_OWN = re.compile(r"^/(lp|campaign)/([A-Za-z0-9][A-Za-z0-9_.-]*)/?$")
_RE_LABEL = re.compile(r"(?:キャンペーン|実施|開催|応募|配布|対象|参加|エントリー|購入)期間\s*[：:]?\s*(?=\d)")


def parse_list(html_text: str) -> tuple[list[dict], list[dict]]:
    """一覧HTML → (自社の項目 [{"kind","slug","title","url"}], 提携の項目 [{"title","url"}])。
    構造が違う(main か キャンペーンのタブが無い)ときは ValueError。0件は空リスト。"""
    s = re.sub(r"<(script|style)\b.*?</\1>", "", html_text, flags=re.S | re.I)
    i = s.find("<main")
    if i < 0 or 'aria-label="キャンペーン・お知らせ"' not in s:
        raise ValueError("ケンタッキーのキャンペーン一覧の構造が想定と違います(main / キャンペーンのタブが無い)")
    main = s[i:s.find("</main>", i) if s.find("</main>", i) > 0 else len(s)]
    p = main.find("提携キャンペーン")
    cut = main.rfind("<section", 0, p) if p >= 0 else -1
    own_part, partner_part = (main[:cut], main[cut:]) if cut >= 0 else (main, "")
    own, partner, seen = [], [], set()
    for part, bucket in ((own_part, own), (partner_part, partner)):
        for m in _RE_A.finditer(part):
            href = html.unescape(m.group(1)).strip()
            ps = [html_to_text(x) for x in _RE_P.findall(m.group(2))]
            ps = [x for x in ps if x and not re.fullmatch(r"\d{4}/\d{1,2}/\d{1,2}", x)]
            alt = _RE_ALT.search(m.group(2))
            title = ps[0] if ps else (html_to_text(alt.group(1)) if alt else "")
            if not title or href in seen:
                continue
            seen.add(href)
            if bucket is own:
                om = _RE_OWN.match(href)
                if not om:
                    continue  # 一覧の中の自社サイト以外へのリンク(ナビ等)は対象外
                own.append({"kind": om.group(1), "slug": om.group(2), "title": title, "url": urljoin(BASE, href)})
            else:
                partner.append({"title": title, "url": urljoin(BASE, href)})
    return own, partner


def _payload_text(html_text: str) -> str:
    """埋め込みデータ(self.__next_f.push の文字列)のエスケープを戻し、画像の代替テキストを本文に混ぜてテキスト化する。"""
    s = (html_text.replace("\\u003c", "<").replace("\\u003e", ">").replace("\\u0026", "&")
         .replace('\\"', '"').replace("\\n", " "))
    s = re.sub(r"<(script|style)\b[^>]*>(?=\s*self\.__next_f)", " ", s)  # 埋め込みデータの script タグは中身を残す
    s = re.sub(r"<img\b[^>]*\balt=\"([^\"]*)\"[^>]*>", lambda m: " " + m.group(1) + " ", s)
    return html_to_text(s)


def parse_period_from_detail(html_text: str, today: datetime.date) -> tuple:
    """特設HTML → (開始日, 終了日)。ラベルの直後に日付がある期間の、一番早い開始日〜一番遅い終了日。無ければ (None, None)。"""
    text = _payload_text(html_text)
    starts, ends = [], []
    for m in _RE_LABEL.finditer(text):
        s, e = parse_period(text[m.end():m.end() + 60], today)
        if s:
            starts.append(s)
        if e:
            ends.append(e)
    start, end = (min(starts) if starts else None), (max(ends) if ends else None)
    if start and end and end < start:
        return None, None
    return start, end


def gate(title: str) -> tuple[bool, str, str]:
    cat = infer_category(title)
    if cat == "抽選・プレゼント" and "クーポン" in title and not re.search(r"抽選|当たる|当選", title):
        cat = "クーポン"  # 「割引クーポンプレゼント」は配布されるクーポン(抽選ではない)
    if _PAYMENT.search(title):
        return False, "他社ポイント・決済・プリペイド", cat
    if cat not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(サービス・商品・コラボの案内の可能性)", cat
    return True, "", cat


def crawl(getter, today: datetime.date) -> CrawlResult:
    own, partner = parse_list(getter(LIST_URL))
    campaigns, complete, details = [], True, 0
    excluded = [{"title": p["title"], "reason": "提携キャンペーン(他社サイトの施策。期間がKFC公式サイトに無い)"} for p in partner]
    for e in own:
        ok, why, cat = gate(e["title"])
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        if details >= MAX_DETAILS:
            complete = False
            excluded.append({"title": e["title"], "reason": "特設の取得上限に達したため翌日に回す"})
            continue
        details += 1
        start, end = parse_period_from_detail(getter(e["url"]), today)
        if start is None and end is None:
            excluded.append({"title": e["title"], "reason": "特設に期間の欄が読めない(常設の案内か、期間を確定できない)"})
            continue
        cid = f"{e['kind']}-{e['slug']}-{(start or end).strftime('%Y%m')}"
        campaigns.append({
            "id": cid,
            "title": e["title"],
            "category": cat,
            "start_date": iso(start),
            "end_date": iso(end),
            "benefit": extract_benefit(e["title"]),
            "conditions_note": extract_conditions(e["title"]),
            "official_url": e["url"],
            "source_url": LIST_URL,
        })
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded)
