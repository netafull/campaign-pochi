"""マクドナルド(https://www.mcdonalds.co.jp)のキャンペーン。

起点について(2026-12-27 に実物を確認):
  公式の「キャンペーン」一覧(/campaign/)は4つの欄に分かれる。
    - 「キャンペーン」「商品」欄: 期間限定メニュー・定番メニュー・おトクなセットの紹介ページ(/campaign/<商品>/)。
    - 「ファミリーサービス」欄: ハッピーセットのおもちゃ・本・ゲームの紹介。
    - 「インフォメーション」欄: 決済(PayPay)のお知らせ、リワードのコラボ案内、採用・物件募集など。
  一覧そのものは商品の紹介が中心で、施策(抽選・プレゼント・福袋)は一覧から直接リンクされていない。
  施策は、同じ公式サイトの次の3種類のページにある(どれも期間が定型の欄に文字で書かれている):
    A. 商品ページの下に付く応募ページ /campaign/<商品>/cmpNN/ と、ハッピーセットの /family/happyset/...cmpNN/
       (公式Xへのリプライなどで当たる抽選。「■キャンペーン期間・ハッシュタグ■」の欄)
    B. Myマクドナルド リワードの抽選ページ /shop/rewards/<名前>/(ポイントと交換して応募。「【キャンペーン期間】」の欄)
    C. 事前抽選販売の特設 /campaign/<名前>-<年>-<記号>/(福袋など。期間は画像の代替テキスト
       「事前抽選販売応募受付期間 …」「当選されたお客さまへの販売期間 …」)
  A〜C は一覧ページからたどれない(A は商品ページの下、B・C はアプリ内の導線)ので、公式の sitemap.xml を
  索引として使う。sitemap にはページの更新日(lastmod)があるので、詳細を開くのは「まだ記録していない、最近更新された
  ページ」だけにする。
robots.txt はエンジンが確認する(2026-12-27 時点で /campaign/・/shop/rewards/・/family/・/sitemap.xml は許可。
/coupon-details/ などクーポンのパスは不許可で、触らない)。ニュースリリース(/company/news/)は新商品の発表が中心なので使わない。
パーサ(parse_list・parse_sitemap・parse_detail)はネットワークに触れない純粋関数。

取得の流れ:
  1. 一覧 /campaign/ を1回取る。インフォメーション欄だけを候補にし、残りの欄は商品・メニュー・サービスの紹介として記録しない。
  2. sitemap.xml を1回取り、A〜C の形のURLを拾う。
  3. 記録済み(known に同じURLのレコードがある)は詳細を取り直さず、記録をそのまま返す。ただし sitemap の更新日が
     記録した日より後で、かつ昨日以降なら取り直す(同じURLの使い回し・期間の延長に追いつくため。例: /campaign/yorumac/cmp01/)。
  4. まだ記録していないページは、更新日が RECENT_DAYS 日以内のものだけ詳細を取る。導入から BACKFILL_DAYS 日の間
     (記録が無い、または一番古い記録がそれより新しい間)は、更新日が BACKFILL_DAYS 日以内のものまで広げる。
     1回に取る詳細は MAX_DETAILS 件まで(超えた分は翌日に回し、その日は complete=False)。
  sitemap は全ページの索引なので、sitemap に載っている記録済みの施策は「一覧に載っている」として毎回返す。
  sitemap から消えたら一覧から消えた扱いになる(終了日の無いものだけ、別の日に2回で終了)。

記録するかどうかの判断基準:
  1. 一覧の「キャンペーン」「商品」「ファミリーサービス」欄は記録しない。期間限定・定番のメニューやおトクなセット
     (例「今だけ￥500おトク！… トクニナルド パーティーセット」「セット500」「ひるまック」)の紹介で、
     ファストフードポチ・新発売ポチが商品として記録している。商品に付く抽選は A の応募ページで拾う。
  2. インフォメーション欄のうち、他社サイトへのリンク(PayPay など)と決済・他社ポイントは記録しない(ケンタッキーの提携
     キャンペーン、セブン・ファミマの決済系と同じ)。名前に施策の語が無いもの(コラボ案内・採用・物件募集)も記録しない。
  3. A〜C は、ページのタイトルに施策の語(値引き・クーポン・ポイント・抽選・プレゼント・福袋)があること。
     コラボグッズの事前抽選販売(例「マクドナルド×鬼滅の刃 鬼滅の刃クルーセット」)は名前に施策の語が無いので記録しない
     (ココス・ローソンのコラボグッズの扱いと同じ)。福袋は記録する。
     リワードの「【当選者限定】」ページ(/shop/rewards/win…/。当選した人がグッズを受け取るページ)は施策ではないので
     詳細を取らずに外す。FAQ・規約のページも外す。
  4. 期間がラベルつきの欄で読めないものは記録しない(推測しない)。期間は欄の中の一番早い開始日〜一番遅い終了日。
     「抽選結果発表期間」「当選発表期間」は期間に含めない(ローソンの発券期間と同じ扱い)。
     福袋のような事前抽選販売は「応募受付期間」の開始日〜「販売期間」の終了日とし、対象条件に応募受付の期間を書く。
  5. 記録する前に終了していた施策も、期間が読めて終了から ENDED_KEEP_DAYS 日以内なら記録する(エンジンがその場で終了にする)。
     公式のページは終了後も残るので、記録しないと除外のまま毎日詳細を取り直すことになるため。
  id は種類とURLの名前に開始月を付ける(例 cmp-gracoro-cmp06-202612、rewards-ayumug-202610、special-lb-2027-fgvi2-202611)。
タイトルはページの <title>(「 | マクドナルド公式」を除く)。説明文・画像・応募方法・注意事項は読まない(期間の欄だけを読む)。
"""

from __future__ import annotations

import datetime
import html
import re
from urllib.parse import urljoin, urlparse

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, parse_period)

try:
    from fetch import NotFoundError
except ImportError:  # pragma: no cover
    class NotFoundError(Exception):
        pass

BASE = "https://www.mcdonalds.co.jp"
LIST_URL = BASE + "/campaign/"
SITEMAP_URL = BASE + "/sitemap.xml"

RECENT_DAYS = 7      # まだ記録していないページは、sitemap の更新日がこの日数以内のものだけ詳細を取る
BACKFILL_DAYS = 30   # 導入直後はここまで広げる
MAX_DETAILS = 10     # 1回の実行で取る詳細の上限
ENDED_KEEP_DAYS = 45  # 記録前に終わっていた施策を記録する範囲(終了日がこの日数より古いものは記録しない)

CHAIN = {
    "slug": "mcdonalds",
    "name": "マクドナルド",
    "base_url": BASE,
    "official_url": LIST_URL,
    "source_label": "マクドナルド公式サイト",
    "color": "#C8102E",
    "color_dark": "#FFC72C",
    "order": 38,
    # robots.txt 1 + 一覧 1 + sitemap 1 + 詳細(通常0〜3件、上限 MAX_DETAILS) = 最大13
    "max_requests_per_run": 14,
    "request_interval_seconds": 8,
}

# --offline 用。fixture はどれも 2026-12-27 に1回だけ取得(sitemap は /campaign/・/shop/・/family/ の項目だけに縮めた写し)
FIXTURE_MAP = {
    LIST_URL: "mcdonalds-campaign.html",
    SITEMAP_URL: "mcdonalds-sitemap.xml",
    **{BASE + path: f"mcdonalds-{name}.html" for path, name in (
        ("/campaign/beef-stew-pie/cmp03/", "beef-stew-pie-cmp03"),
        ("/campaign/gracoro/cmp05/", "gracoro-cmp05"),
        ("/campaign/gracoro/cmp06/", "gracoro-cmp06"),
        ("/campaign/kimetsunoyaiba/cmp01/", "kimetsunoyaiba-cmp01"),
        ("/campaign/kimetsunoyaiba/cmp02/", "kimetsunoyaiba-cmp02"),
        ("/campaign/kimetsunoyaiba/cmp03/", "kimetsunoyaiba-cmp03"),
        ("/campaign/shakashaka-potato/cmp01/", "shakashaka-potato-cmp01"),
        ("/campaign/shakashaka-potato/cmp02/", "shakashaka-potato-cmp02"),
        ("/campaign/winter-nuggets/cmp02/", "winter-nuggets-cmp02"),
        ("/campaign/yorumac/cmp01/", "yorumac-cmp01"),
        ("/campaign/lb-2027-fgvi2/", "lb-2027"),
        ("/campaign/kimetsunoyaiba-2027-d7nwz/", "kimetsu-2027"),
        ("/family/happyset/book/sora-cmp01/", "hs-book-sora-cmp01"),
        ("/family/happyset/book/story-book-contest/cmp02/", "hs-book-story-book-contest-cmp02"),
        ("/family/happyset/book/story-book-contest/cmp-02/", "hs-book-story-book-contest-cmp-02"),
        ("/family/happyset/mymelody-kuromi-cmp01/", "hs-mymelody-cmp01"),
        ("/family/happyset/mymelody-kuromi-cmp02/", "hs-mymelody-kuromi-cmp02"),
        ("/shop/rewards/ayugoodsall/", "rw-ayugoodsall"),
        ("/shop/rewards/ayumug/", "rw-ayumug"),
        ("/shop/rewards/fryminitable/", "rw-fryminitable"),
        ("/shop/rewards/goldenlive/", "rw-goldenlive"),
        ("/shop/rewards/ngtcsn/", "rw-ngtcsn"),
        ("/shop/rewards/ngtpouch/", "rw-ngtpouch"),
        ("/shop/rewards/winayucup/", "rw-winayucup"),
    )},
}

SECTION_LABELS = {
    "campaign-campaign": "キャンペーン",
    "campaign-products": "商品",
    "campaign-family-service": "ファミリーサービス",
    "campaign-information": "インフォメーション",
}

_PAYMENT = re.compile(r"PayPay|楽天\s*Pay|楽天ペイ|楽天ポイント|Vポイント|dポイント|Ponta|au PAY|d払い|クレジット|"
                      r"プリペイド|チャージ|商品券|ギフト券|ギフトカード|カード会員|メルペイ|LINE\s*Pay", re.I)
_RE_CARD = re.compile(r"<a\b[^>]*\bhref=['\"]([^'\"]*)['\"][^>]*class=['\"]container-card-link['\"][^>]*>.*?"
                      r"<h3\b[^>]*>(.*?)</h3>", re.S)
_RE_SECTION = re.compile(r"<div id=['\"]([^'\"]+)['\"] data-container-fullwidth=", re.S)
_RE_SITEMAP_URL = re.compile(r"<url>\s*<loc>([^<]+)</loc>\s*(?:<lastmod>([^<]+)</lastmod>)?", re.S)

# sitemap の中で拾うURLの形(パスだけを見る。/en/ の英語版は拾わない)
_RE_CMP = re.compile(r"^/campaign/([a-z0-9][a-z0-9_-]*)/(cmp-?\d{1,3})/$")
_RE_HS_CMP = re.compile(r"^/family/happyset/((?:book/)?[a-z0-9][a-z0-9_-]*?)(?:/|-)(cmp-?\d{1,3})/$")
_RE_REWARDS = re.compile(r"^/shop/rewards/([a-z0-9][a-z0-9_-]*)/$")
_RE_SPECIAL = re.compile(r"^/campaign/([a-z0-9][a-z0-9_]*(?:-[a-z0-9_]+)*-\d{4}-[a-z0-9]{5})/$")
_REWARDS_NOT_CAMPAIGN = {"faq", "terms-and-conditions"}

_RE_TITLE = re.compile(r"<title>(.*?)</title>", re.S | re.I)
_RE_ALT = re.compile(r"<img\b[^>]*\balt=(['\"])(.*?)\1", re.S)
# 「(金)8:00」の曜日を消すと「1/1」と「8:00」がくっついて「1/18:00」になるので、先に空白を入れる
_RE_TIME_AFTER_WEEKDAY = re.compile(r"([)）])(?=\d{1,2}:\d{2})")
_RE_LABEL_ALT = re.compile(r"(?:応募受付|応募|販売|購入|キャンペーン|実施|開催|配布|参加|エントリー)期間")


def _clean_title(t: str) -> str:
    t = html_to_text(t)
    return re.sub(r"\s*[|｜]\s*マクドナルド公式\s*$", "", t).strip()


def parse_list(html_text: str) -> list[dict]:
    """一覧HTML → [{"section","title","url"}](欄の順・欄の中の順)。
    欄(キャンペーン・商品・ファミリーサービス・インフォメーション)のどれも無いときは ValueError。0件は空リスト。"""
    s = re.sub(r"<(script|style)\b.*?</\1>", "", html_text, flags=re.S | re.I)
    marks = [(m.start(), m.group(1)) for m in _RE_SECTION.finditer(s)]
    # 先頭の欄(キャンペーン)は id が無い。最初のカードから最初の id つきの欄までを「キャンペーン」とみなす
    if not any(sec in SECTION_LABELS for _, sec in marks) or "<h2>キャンペーン</h2>" not in s:
        raise ValueError("マクドナルドのキャンペーン一覧の構造が想定と違います(欄の見出し・id が無い)")
    out, seen = [], set()
    for m in _RE_CARD.finditer(s):
        prev = [sec for pos, sec in marks if pos < m.start()]
        sec = prev[-1] if prev else "campaign-campaign"
        if sec not in SECTION_LABELS:
            # id が自動の欄(cards-… など)は、直前の名前つきの欄に属する(ファミリーサービスの2段目など)
            named = [x for x in prev if x in SECTION_LABELS]
            sec = named[-1] if named else "campaign-campaign"
        href = html.unescape(m.group(1)).strip()
        title = html_to_text(m.group(2))
        url = urljoin(BASE, href)
        if not title or url in seen:
            continue
        seen.add(url)
        # 「キャンペーン」欄の後に「商品」欄の見出しが来るので、見出しの位置で分ける
        out.append({"section": SECTION_LABELS[sec], "title": title, "url": url, "pos": m.start()})
    h_products = s.find("<h2>商品</h2>")
    for e in out:
        if e["section"] == "キャンペーン" and h_products >= 0 and e["pos"] > h_products:
            e["section"] = "商品"
        del e["pos"]
    return out


def parse_sitemap(xml_text: str) -> list[dict]:
    """sitemap.xml → [{"kind","key","url","lastmod"}](A〜C の形のURLだけ)。
    <urlset> が無い・URLがほとんど無いときは ValueError(sitemap は数千件あるので、極端に少なければ取得の異常)。"""
    if "<urlset" not in xml_text:
        raise ValueError("マクドナルドの sitemap.xml の構造が想定と違います(urlset が無い)")
    rows = _RE_SITEMAP_URL.findall(xml_text)
    if len(rows) < 100:
        raise ValueError(f"マクドナルドの sitemap.xml のURLが少なすぎます({len(rows)}件)")
    out, seen = [], set()
    for loc, lastmod in rows:
        loc = html.unescape(loc).strip()
        u = urlparse(loc)
        if u.netloc != urlparse(BASE).netloc or loc in seen:
            continue
        path = u.path
        try:
            lm = datetime.date.fromisoformat(lastmod.strip()[:10]) if lastmod else None
        except ValueError:
            lm = None
        m = _RE_CMP.match(path)
        if m:
            kind, key = "cmp", f"{m.group(1)}-{m.group(2)}"
        elif (m := _RE_HS_CMP.match(path)):
            kind, key = "hs", f"{m.group(1).replace('/', '-')}-{m.group(2)}"
        elif (m := _RE_REWARDS.match(path)):
            if m.group(1) in _REWARDS_NOT_CAMPAIGN:
                continue
            kind, key = "rewards", m.group(1)
        elif (m := _RE_SPECIAL.match(path)):
            kind, key = "special", m.group(1)
        else:
            continue
        seen.add(loc)
        out.append({"kind": kind, "key": key, "url": loc, "lastmod": lm})
    return out


def _prep_dates(text: str) -> str:
    return _RE_TIME_AFTER_WEEKDAY.sub(r"\1 ", text)


def _span(chunks: list[str], today: datetime.date) -> tuple:
    starts, ends = [], []
    for c in chunks:
        s, e = parse_period(_prep_dates(c), today)
        if s:
            starts.append(s)
        if e:
            ends.append(e)
    start, end = (min(starts) if starts else None), (max(ends) if ends else None)
    if start and end and end < start:
        return None, None
    return start, end


def _body_lines(html_text: str) -> list[str]:
    s = re.sub(r"<(script|style|noscript)\b.*?</\1>", "", html_text, flags=re.S | re.I)
    s = re.sub(r"<(br|/p|/div|/h\d|/li|/dt|/dd|/tr)\b[^>]*>", "\n", s, flags=re.I)
    return [x for x in (html_to_text(line) for line in s.split("\n")) if x]


def parse_detail(html_text: str, today: datetime.date) -> dict:
    """詳細HTML → {"title", "start", "end", "apply"}。読めない項目は None。
    期間はラベルつきの欄だけから読む(説明文・応募方法・注意事項は読まない):
      1. 「■キャンペーン期間…■」の欄(次の「■」まで)
      2. 「【キャンペーン期間】」の欄(次の「【」まで)
      3. 画像の代替テキストのうち「…応募受付期間」「…販売期間」などのラベルで始まるもの(結果・当選の発表期間は除く)
    apply は 3 のときの応募受付期間 (開始日, 終了日)(事前抽選販売の対象条件用)。
    <title> が無いときは ValueError。"""
    tm = _RE_TITLE.search(html_text)
    if not tm:
        raise ValueError("マクドナルドの詳細ページに <title> がありません")
    title = _clean_title(tm.group(1))
    lines = _body_lines(html_text)
    # 1. ■キャンペーン期間■(「■キャンペーン期間・ハッシュタグ■」も含む)
    for i, ln in enumerate(lines):
        if re.match(r"^■キャンペーン期間[^■]*■", ln):
            chunk = []
            rest = ln.split("■", 2)[-1]
            if rest.strip():
                chunk.append(rest)
            for nxt in lines[i + 1:]:
                if nxt.startswith("■"):
                    break
                chunk.append(nxt)
            start, end = _span(chunk, today)
            if start or end:
                return {"title": title, "start": start, "end": end, "apply": None}
            break
    # 2. 【キャンペーン期間】
    for i, ln in enumerate(lines):
        if ln.startswith("【キャンペーン期間】"):
            chunk = [ln[len("【キャンペーン期間】"):]]
            for nxt in lines[i + 1:]:
                if nxt.startswith("【"):
                    break
                chunk.append(nxt)
            start, end = _span(chunk, today)
            if start or end:
                return {"title": title, "start": start, "end": end, "apply": None}
            break
    # 3. 画像の代替テキスト(ラベルで始まるものだけ。同じ文言の重複は1回)
    alts, apply = [], None
    for _, alt in _RE_ALT.findall(html_text):
        a = html_to_text(alt)
        lm = _RE_LABEL_ALT.search(a[:30])
        if not lm or re.search(r"発表", a[:lm.end()]) or a in alts:
            continue
        alts.append(a)
        if "応募" in lm.group(0) and apply is None:
            s, e = _span([a[lm.end():lm.end() + 80]], today)
            if s or e:
                apply = (s, e)
    start, end = _span([a[_RE_LABEL_ALT.search(a).end():][:80] for a in alts], today)
    return {"title": title, "start": start, "end": end, "apply": apply}


def gate(title: str) -> tuple[bool, str, str]:
    """名前 → (記録するか, 記録しない理由, カテゴリ)。"""
    cat = infer_category(title)
    if cat == "抽選・プレゼント" and "クーポン" in title and not re.search(r"抽選|当たる|当選", title):
        cat = "クーポン"
    if _PAYMENT.search(title):
        return False, "決済・他社ポイント・プリペイド", cat
    if cat not in MEASURE_CATEGORIES:
        return False, "施策の語が無い(商品・コラボ・サービスの案内の可能性)", cat
    return True, "", cat


def _md(d: datetime.date) -> str:
    return f"{d.month}/{d.day}"


_KEEP = ("id", "title", "category", "start_date", "end_date", "benefit", "conditions_note",
         "official_url", "source_url")


def _build(kind: str, key: str, url: str, detail: dict, cat: str, today: datetime.date):
    """詳細の結果 → (レコード, 記録しない理由)。"""
    start, end, title = detail["start"], detail["end"], detail["title"]
    if start is None and end is None:
        return None, "ラベルつきの期間の欄が読めない"
    if end and (today - end).days > ENDED_KEEP_DAYS:
        return None, f"終了から{ENDED_KEEP_DAYS}日より前に終わっている(古いページの更新)"
    cond = extract_conditions(title)
    if kind == "rewards":
        cond = "Myマクドナルド リワードのポイントで応募"
    elif kind == "special" and detail.get("apply"):
        a_s, a_e = detail["apply"]
        span = "〜".join(x for x in (_md(a_s) if a_s else "", _md(a_e) if a_e else "") if x)
        cond = f"事前抽選販売(応募受付 {span})" if span else "事前抽選販売"
    rec = {
        "id": f"{kind}-{key}-{(start or end).strftime('%Y%m')}"[:100],
        "title": title,
        "category": cat,
        "start_date": iso(start),
        "end_date": iso(end),
        "benefit": extract_benefit(title),
        "conditions_note": cond,
        "official_url": url,
        "source_url": url,
    }
    return rec, ""


def crawl(getter, today: datetime.date, known: dict | None = None) -> CrawlResult:
    known = known or {}
    by_url: dict[str, dict] = {}
    for r in known.values():
        u = r.get("official_url")
        if u and (u not in by_url or (r.get("first_seen") or "") > (by_url[u].get("first_seen") or "")):
            by_url[u] = r  # 同じURLの使い回しは、一番新しく記録したものを使う
    oldest = min((r.get("first_seen") or today.isoformat() for r in known.values()), default=None)
    backfill = oldest is None or (today - datetime.date.fromisoformat(oldest)).days < BACKFILL_DAYS
    window = BACKFILL_DAYS if backfill else RECENT_DAYS

    campaigns, excluded, complete, details = [], [], True, 0
    yesterday = today - datetime.timedelta(days=1)

    def fetch_detail(title_hint: str, url: str):
        nonlocal details, complete
        if details >= MAX_DETAILS:
            complete = False
            excluded.append({"title": title_hint, "reason": "詳細の取得上限に達したため翌日に回す"})
            return None
        details += 1
        try:
            return parse_detail(getter(url), today)
        except NotFoundError:
            excluded.append({"title": title_hint, "reason": "詳細ページが無い(404)"})
            return None

    # 1. 一覧(インフォメーション欄だけ候補)
    for e in parse_list(getter(LIST_URL)):
        if e["section"] != "インフォメーション":
            excluded.append({"title": e["title"], "reason": f"「{e['section']}」欄(商品・メニュー・サービスの紹介)"})
            continue
        if urlparse(e["url"]).netloc != urlparse(BASE).netloc:
            excluded.append({"title": e["title"], "reason": "他社サイトへのリンク(期間がマクドナルド公式サイトに無い)"})
            continue
        ok, why, cat = gate(e["title"])
        if not ok:
            excluded.append({"title": e["title"], "reason": why})
            continue
        if e["url"] in by_url:
            campaigns.append({k: by_url[e["url"]].get(k) for k in _KEEP if by_url[e["url"]].get(k) is not None})
            continue
        det = fetch_detail(e["title"], e["url"])
        if det is None:
            continue
        det = dict(det, title=e["title"])  # 一覧の名前を使う
        if det["start"] is None and det["end"] is None:
            det["start"], det["end"] = _span([e["title"]], today)  # 名前に「12/29(火)まで」のように書かれている場合
        key = re.sub(r"[^A-Za-z0-9_.-]+", "-", urlparse(e["url"]).path.strip("/")) or "info"
        rec, why = _build("info", key, e["url"], det, cat, today)
        (campaigns.append(rec) if rec else excluded.append({"title": e["title"], "reason": why}))

    # 2. sitemap(A〜C)
    listed = {c["official_url"] for c in campaigns}
    # 更新日の新しい順に見る(上限に達したとき、これから始まる・開催中のものを先に取るため)
    entries = sorted(parse_sitemap(getter(SITEMAP_URL)), key=lambda x: (x["lastmod"] or datetime.date.min), reverse=True)
    for s in entries:
        url, lm = s["url"], s["lastmod"]
        if url in listed:
            continue
        listed.add(url)
        rec = by_url.get(url)
        if rec is not None:
            refetch = bool(lm) and lm >= yesterday and lm.isoformat() > (rec.get("first_seen") or "")
            if not refetch:
                campaigns.append({k: rec.get(k) for k in _KEEP if rec.get(k) is not None})
                continue
        recent = bool(lm) and 0 <= (today - lm).days <= window
        if rec is None and not recent:
            continue
        if s["kind"] == "rewards" and s["key"].startswith("win"):
            excluded.append({"title": url, "reason": "リワードの当選者向けの受け取りページ(施策ではない)"})
            continue
        det = fetch_detail(url, url)
        if det is None:
            if rec is not None:  # 取り直せなかった記録済みは、前回の記録のまま返す
                campaigns.append({k: rec.get(k) for k in _KEEP if rec.get(k) is not None})
            continue
        if det["title"].startswith("【当選者限定】"):
            excluded.append({"title": det["title"], "reason": "当選者向けの受け取りページ(施策ではない)"})
            continue
        ok, why, cat = gate(det["title"])
        if not ok:
            excluded.append({"title": det["title"], "reason": why})
            continue
        new, why = _build(s["kind"], s["key"], url, det, cat, today)
        if new:
            campaigns.append(new)
        elif rec is not None:
            campaigns.append({k: rec.get(k) for k in _KEEP if rec.get(k) is not None})
        else:
            excluded.append({"title": det["title"], "reason": why})
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded)
