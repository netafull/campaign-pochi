"""セブン-イレブン(https://www.sej.co.jp/cmp/?vm=r)のキャンペーン。

取得は「一覧 → 詳細」の2段。
  1. 一覧 https://www.sej.co.jp/cmp/?vm=r  (キャンペーン名とリンク先だけ。期間は無い)
  2. 詳細 https://www.sej.co.jp/cmp/<名前>.html  (「実施期間」「実施予定期間」などの欄を読む)
  詳細は、まだ記録していない(known に無い)ものだけ取る。記録済みは、前回の値をそのまま返す(再取得しない)。
  robots.txt は取得時点(2026-12-09)で www.sej.co.jp では 404(= 全許可)。使うのは /cmp/ 配下だけ。
  /company/news_release と /cmp/stcam.html は触らない。

記録するかどうかの判断基準(gate / is_measure):
  初期スコープは「店舗で使える施策」(値引き・クーポン・ポイント・抽選・プレゼント・福袋)。
  次のものは記録しない(excluded に理由つきで返す)。
   - /cmp/ 配下の詳細でないリンク(他社サイト・/products/ のフェア・サービス案内)。
     一覧の「POSA」枠(U-NEXT・IIJmio・PSストアカードなど)もすべて他社サイトへのリンクなのでここで外れる。
   - プライチ(1個買うと1個無料の週替わり。今回は記録しない)。
   - 決済系・POSA・プリペイド(PayPay・nanaco・チャージなど)。
   - タイトルに施策の語が無いもの(コラボのフェア案内など)。ただし ID_CATEGORY に載せたものは例外。
  アプリ限定(一覧の「アプリキャンペーン」欄)・地域限定(「地域限定」欄)は、店舗で使えるので記録する。
  予告(「予告」欄)も、期間が読めれば記録する(開始日が未来になる)。
  期間の決め方: 詳細にある期間欄(実施期間・クーポン発券期間・クーポン利用期間・抽選期限・前半/後半など)のうち、
   一番早い開始日〜一番遅い終了日。クーポンは「使える期間」の終わりまでを施策の期間とみなす。
   発券・交換の期間が複数ある(週替わりで差し替わる)ページは、終了日を None にする
   (差し替わるたびに終了日が古くなって誤って終了扱いになるのを避け、一覧から消えたときに終了判定する)。
  タイトルは詳細ページの <title> を使う(一覧の短い名前は「抽選は、2026年12月11日(金)まで」のように
  施策の名前にならないものがあるため)。説明文・画像・応募方法・注意事項は読まない。
"""

from __future__ import annotations

import datetime
import html
import re
import sys

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_date, parse_period)
from fetch import NotFoundError

BASE = "https://www.sej.co.jp"
LIST_URL = BASE + "/cmp/?vm=r"

CHAIN = {
    "slug": "seven",
    "name": "セブン-イレブン",
    "base_url": BASE,
    "official_url": LIST_URL,
    "source_label": "セブン-イレブン公式サイト",
    "color": "#2E7D32",
    "color_dark": "#81C784",
    "order": 10,
    # robots.txt 1 + 一覧 1 + 詳細(未記録のものだけ。通常は毎日0〜数件、初回は約20件)
    "max_requests_per_run": 30,
    "request_interval_seconds": 3,
}

FIXTURE_MAP = {LIST_URL: "seven-cmp-list.html"}
for _slug in ("krlbr2611", "chkn2612", "fr_ck2612", "kigd2612", "mcc2611", "tt2611", "hotdrink2610", "okwr",
              "app_ktb", "app_asahi2612", "app_suntory2612", "app_mlcp", "app_lottery2612", "app_campaign",
              "app_kmc2611", "app_kirin2611", "sntt_sweets2612", "sauna2611", "burrito2612"):
    FIXTURE_MAP[f"{BASE}/cmp/{_slug}.html"] = f"seven-cmp-{_slug}.html"

# タイトルから施策と読めないが、詳細の中身から施策と確認したもの(ページ名は変わらない常設URL)
ID_CATEGORY = {
    "app_campaign": "ポイント",   # 【アプリ限定】買うほどランクアップチャレンジ(セブンマイルのボーナス付与)
    "sauna2611": "クーポン",      # 九州ジモサウナデーキャンペーン(クーポン引換期間つき)
}

SECTION_BY_ANCHOR = {"app": "app", "localCampaign": "local", "preCampaign": "pre"}

_PAYMENT = re.compile(r"PayPay|nanaco|クレジット|キャッシュレス|チャージ|プリペイド|POSA|ポイント購入", re.I)
_RE_ITEM = re.compile(r'<li>\s*<a\s+href="([^"]+)"[^>]*>\s*<figure>.*?<p class="ttl">(.*?)</p>', re.S)
_RE_H2 = re.compile(r'<h2\b([^>]*)>', re.S)
_RE_ID = re.compile(r'\bid="([^"]+)"')
_RE_CMP = re.compile(r"^/cmp/([A-Za-z0-9][A-Za-z0-9_.-]*?)\.html$")

# 詳細の期間欄(ラベルの直後に日付が来るものだけ。「期間中、」のような本文は拾わない)
_LABEL = (r"(?:実施予定期間|実施期間|キャンペーン期間|対象期間|(?:クーポン)?(?:発券|利用|交換|引換)期間|"
          r"抽選期間|抽選期限|応募期間|前半|後半|期間)")
_RE_PERIOD_LABEL = re.compile(r"【?(" + _LABEL + r")】?[：:\s]*(?=\d{1,4}\s*[年月/]|\d{1,2}\s*月)")
_PRIMARY = {"実施期間", "実施予定期間", "クーポン発券期間", "発券期間", "クーポン交換期間", "交換期間"}
_RE_DAYS_LABEL = re.compile(r"実施日\s")
_RE_DATE_TEXT = re.compile(r"(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日")


# ---------------------------------------------------------------------------
# 一覧
# ---------------------------------------------------------------------------

def parse_list(html_text: str) -> list[dict]:
    """一覧HTML → [{"id","title","href","section","kind"}](ページの並び順)。
    kind: cmp(/cmp/ 配下の詳細) / internal(sej.co.jp 内のそれ以外) / external(他社サイト)。
    section: sale(通常) / app / local / pre。構造が違う(一覧の目印が無い)ときは ValueError。"""
    if "link-img-list" not in html_text:
        raise ValueError("セブン-イレブンのキャンペーン一覧の構造が想定と違います(link-img-list が無い)")
    events: list[tuple[int, str, object]] = []
    for m in _RE_H2.finditer(html_text):
        mid = _RE_ID.search(m.group(1))
        events.append((m.start(), "h2", mid.group(1) if mid else ""))
    for m in _RE_ITEM.finditer(html_text):
        events.append((m.start(), "item", m))
    events.sort(key=lambda e: e[0])
    out, section, seen = [], "sale", set()
    for _, kind, val in events:
        if kind == "h2":
            if val in SECTION_BY_ANCHOR:
                section = SECTION_BY_ANCHOR[val]
            continue
        href = html.unescape(val.group(1)).strip()
        title = html_to_text(val.group(2))
        if not title or href in seen:
            continue
        seen.add(href)
        cm = _RE_CMP.match(href)
        if cm:
            kind_, cid = "cmp", cm.group(1)
        elif href.startswith("/") and not href.startswith("//"):
            kind_, cid = "internal", href.strip("/").replace("/", "_").replace(".html", "")
        else:
            kind_, cid = "external", ""
        out.append({"id": cid, "title": title, "href": href, "section": section, "kind": kind_})
    return out


# ---------------------------------------------------------------------------
# 詳細
# ---------------------------------------------------------------------------

def parse_detail(html_text: str, today: datetime.date) -> dict:
    """詳細HTML → {"title","start","end","rolling"}。ネットワークに触れない。
    title は <title> から「｜セブン-イレブン」を除いたもの。期間が読めなければ start/end が None。
    rolling: 発券・交換の期間が複数ある(週替わりで差し替わる)ページ。"""
    m = re.search(r"<title>(.*?)</title>", html_text, re.S)
    if not m:
        raise ValueError("セブン-イレブンの詳細の構造が想定と違います(<title> が無い)")
    title = html_to_text(m.group(1))
    title = re.sub(r"\s*[｜|]\s*セブン.{0,3}イレブン\s*$", "", title).strip()

    text = html_to_text(html_text)
    a = text.rfind("トップ セール・キャンペーン ")
    a = a if a >= 0 else 0
    b = re.search(r"実施中の\S{0,10}?キャンペーン", text[a:])
    body = text[a:a + b.start()] if b else text[a:]

    labels = list(_RE_PERIOD_LABEL.finditer(body))
    starts, ends, primary = [], [], 0
    for i, lab in enumerate(labels):
        stop = labels[i + 1].start() if i + 1 < len(labels) else len(body)
        seg = body[lab.end():min(stop, lab.end() + 60)]
        s, e = parse_period(seg, today)
        if s is None and e is None:
            continue
        if s:
            starts.append(s)
        if e:
            ends.append(e)
        if lab.group(1) in _PRIMARY:
            primary += 1
    if not starts and not ends:
        # 「実施日 1週目 12月4日・12月5日… 2週目 …」のように日が並ぶ形式
        dm = _RE_DAYS_LABEL.search(body)
        if dm:
            seg = body[dm.end():dm.end() + 160]
            seg = seg.split("概要")[0]
            days = [parse_date(t, today) for t in _RE_DATE_TEXT.findall(seg)]
            days = [d for d in days if d]
            if days:
                starts, ends = [min(days)], [max(days)]
    rolling = primary >= 2
    start = min(starts) if starts else None
    end = None if rolling else (max(ends) if ends else None)
    return {"title": title, "start": start, "end": end, "rolling": rolling}


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------

def categorize(title: str, cid: str = "") -> str:
    """カテゴリ。ID_CATEGORY > 福袋 > 抽選・当選の語 > クーポン > 共通の推定。
    「50円引きクーポンをプレゼント」「無料クーポンと交換」は、くじではなくクーポンなので共通推定より先にクーポンにする。"""
    if cid in ID_CATEGORY:
        return ID_CATEGORY[cid]
    if "福袋" in title:
        return "福袋"
    if re.search(r"抽選|当選|当たる|応募", title):
        return "抽選・プレゼント"
    if "クーポン" in title:
        return "クーポン"
    return infer_category(title)


def gate(entry: dict) -> tuple[bool, str]:
    """一覧の1件を、詳細を取る前に判定する。(続けるか, 除外理由)。"""
    if entry["kind"] == "external":
        return False, "他社サイトへのリンク(POSA・決済・他社施策。今回は記録しない)"
    if entry["kind"] == "internal":
        return False, "/cmp/ 配下の詳細でない(商品フェア・サービス案内)"
    if entry["id"].startswith("plaichi") or "プライチ" in entry["title"]:
        return False, "プライチ(週替わりの1個買うと1個無料。今回は記録しない)"
    if _PAYMENT.search(entry["title"]) or _PAYMENT.search(entry["id"]):
        return False, "決済系・POSA・プリペイド(今回は記録しない)"
    if categorize(entry["title"], entry["id"]) not in MEASURE_CATEGORIES:
        return False, "タイトルに施策の語が無い(フェア・コラボの案内などの可能性)"
    return True, ""


_REGION = re.compile(r"【([^【】]*?(?:県|府|都|道)[^【】]*?)限定】")
_REGION_HEAD = re.compile(r"^(北海道|東北|関東|中部|近畿|中国|四国|九州|沖縄)")


def conditions_for(entry: dict, title: str) -> str | None:
    parts = []
    if entry["section"] == "app":
        parts.append("アプリ限定")
    elif entry["section"] == "local":
        m = _REGION.search(title) or _REGION_HEAD.search(title)
        parts.append("地域限定" + (f"({m.group(1)})" if m else ""))
    other = extract_conditions(title)
    if other and not any(other in p or p in other for p in parts):
        parts.append(other)
    return "、".join(parts[:2]) or None


def build_one(entry: dict, detail: dict) -> dict:
    cid, title = entry["id"], detail["title"] or entry["title"]
    category = categorize(title, cid)
    if category not in MEASURE_CATEGORIES:
        category = categorize(entry["title"], cid)
    return {
        "id": cid,
        "title": title,
        "category": category,
        "start_date": iso(detail["start"]),
        "end_date": iso(detail["end"]),
        "benefit": extract_benefit(title),
        "conditions_note": conditions_for(entry, title),
        "official_url": BASE + entry["href"],
        "source_url": LIST_URL,
    }


_KEEP = ("id", "title", "category", "start_date", "end_date", "benefit", "conditions_note", "official_url", "source_url")


def _skip(excluded: list[dict], entry: dict, reason: str) -> None:
    """complete=False にする1件を記録し、どの施策かをログに出す(除外の一覧はログに先頭の数件しか出ないため)。"""
    excluded.append({"title": entry["title"], "reason": reason})
    print(f"[warn] seven: {reason}: {entry['title']} ({BASE}{entry['href']})", file=sys.stderr)


def crawl(getter, today: datetime.date, known: dict | None = None) -> CrawlResult:
    known = known or {}
    entries = parse_list(getter(LIST_URL))
    campaigns, excluded = [], []
    complete = True
    budget = CHAIN["max_requests_per_run"] - 2  # robots.txt と一覧の分
    for e in entries:
        ok, why = gate(e)
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        if e["id"] in known:  # 記録済み: 詳細は再取得しない
            campaigns.append({k: known[e["id"]].get(k) for k in _KEEP})
            continue
        if budget <= 0:
            complete = False
            _skip(excluded, e, "この回の詳細の取得上限に達した(次回に回す)")
            continue
        budget -= 1
        try:
            detail = parse_detail(getter(BASE + e["href"]), today)
        except NotFoundError:
            complete = False
            _skip(excluded, e, "詳細ページが404")
            continue
        if detail["start"] is None and detail["end"] is None:
            complete = False  # 期間が不明な項目がある回は終了判定をしない
            _skip(excluded, e, "詳細に期間が読めない")
            continue
        campaigns.append(build_one(e, detail))
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded)
