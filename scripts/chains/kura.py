"""くら寿司(日本公式 https://www.kurasushi.co.jp。米国法人の kurasushi.com は使わない)のキャンペーン。

起点について(2026-12-09 に実物を確認):
  /topic/ の「おすすめ情報」一覧は、日付も期間も無い常設ページの寄せ集め(25件。みんな割・楽天ポイント・
  キャッシュレス決済など常設のものと、過去のコラボが混ざる)で、リンク先の特設ページ(/topic/<番号>.html)も
  本文はほぼ画像1枚(期間・条件が文字として無い)。このままでは期間を読めない。
  そこで、同じ公式サイトの「くら寿司プレスリリース」(/author/<年>.html の一覧 → /author/<番号>.html)を使う。
  一覧に公開日時とタイトルがあり、本文に「実施期間」などが文字で書かれている。robots.txt は 404(=全許可)。

取得の流れ:
  1. /author/<今年>.html を1回取る(1月だけは前年も取る)。
  2. 直近 WINDOW_DAYS 日に公開されたリリースのうち、タイトルに施策の語があるものだけ詳細(/author/<番号>.html)を取る。
     すでに記録済み(known)のものは詳細を取り直さず、記録をそのまま返す。1回の実行で取る詳細は DETAIL_CAP 件まで
     (超えた分は次回に回し、その日は complete=False にして終了判定をしない)。

記録するかどうかの判断基準(is_measure):
  1. タイトルに施策の語(キャンペーン・クーポン・プレゼント・当たる・割引券・抽選・ポイント・福袋)があること。
     新商品・フェアの紹介・出店・提携・会社情報だけのリリースは記録しない。
     フェアに紐づく施策(「QRクーポンで対象商品が一皿無料」)は記録する。
  2. 本文に、その施策の中身(プレゼント・当たる・景品・ビッくらポン・割引券・クーポン・無料)が書かれていること。
     コラボ商品の紹介だけのキャンペーンは記録しない。
  3. 期間が読めること。本文の「実施期間」「キャンペーン期間」「開催期間」「期間中クーポン配布期間」「応募期間」を優先し、
     無ければタイトルの「○月○日(曜)から」を開始日にする。どちらも読めなければ記録しない。
     終了日が読めないまま公開から NO_END_MAX_DAYS 日を過ぎたものは、一覧が過去分を消さないので、
     記録しない(= 一覧から消えた扱いで終了判定に回る)。
  4. カテゴリは名前(と本文)の語から。施策のカテゴリにならなければ記録しない。
  説明文・賞品の細目・応募方法は読み取らず、保存もしない(条件の要点だけ「税込3,000円のお会計ごと」の形で抜く)。
"""

from __future__ import annotations

import datetime
import re
import sys
from urllib.parse import urljoin

from campaign_common import (CrawlResult, MEASURE_CATEGORIES, extract_benefit, extract_conditions,
                             html_to_text, infer_category, iso, nfkc, parse_period)

try:
    from fetch import NotFoundError
except ImportError:  # pragma: no cover
    class NotFoundError(Exception):
        pass

BASE = "https://www.kurasushi.co.jp"
YEAR_URL = BASE + "/author/{year}.html"

CHAIN = {
    "slug": "kura",
    "name": "くら寿司",
    "base_url": BASE,
    "official_url": BASE + "/topic/",
    "source_label": "くら寿司公式サイト",
    "color": "#00796B",
    "color_dark": "#4DB6AC",
    "order": 90,
    # robots.txt 1 + 一覧 1(1月は2) + 詳細 DETAIL_CAP(12) = 最大15。通常の日は新着と除外済みの数件だけ
    "max_requests_per_run": 16,
    "request_interval_seconds": 3,
    "new_burst_min": 12,  # 初回は直近5週間分の数件がまとめて新規になる(余裕を持たせる)
}

FIXTURE_MAP = {
    YEAR_URL.format(year=2026): "kura-author-2026.html",
    BASE + "/author/009220.html": "kura-pr-009220.html",
    BASE + "/author/009225.html": "kura-pr-009225.html",
    BASE + "/author/007468.html": "kura-pr-007468.html",
}

WINDOW_DAYS = 35       # 公開からこの日数以内のリリースだけ新規に詳細を取る(除外したものは毎回取り直すので広げすぎない)
DETAIL_CAP = 12        # 1回の実行で取る詳細の上限
NO_END_MAX_DAYS = 45   # 終了日が読めないまま、公開からこの日数を過ぎたものは記録しない

_TITLE_WORDS = re.compile(r"キャンペーン|クーポン|プレゼント|当たる|割引券|抽選|ポイント|福袋")
_BODY_WORDS = re.compile(r"プレゼント|当たる|景品|ビッくらポン|割引券|クーポン|無料")
_PERIOD_LABELS = ("実施期間", "キャンペーン期間", "開催期間", "期間中クーポン配布期間", "応募期間")
_LABEL_RE = re.compile(r"(%s)[^：:\n]{0,40}[：:]\s*([^\n]{0,70})" % "|".join(_PERIOD_LABELS))
_TITLE_START = re.compile(r"(\d{1,2}\s*月\s*\d{1,2}\s*日(?:\s*[（(][^）)]*[）)])?)\s*(?:から|より)")

_ITEM_HREF = re.compile(r'href="(/author/(\d+)\.html)"')
_ITEM_TITLE = re.compile(r'class="list-release-title"[^>]*>(.*?)</h3>', re.S)
_ITEM_DATE = re.compile(r'class="list-release-date"[^>]*>\s*(\d{4})/(\d{2})/(\d{2})')


# ---------------------------------------------------------------------------
# パーサ(ネットワークに触れない純粋関数)
# ---------------------------------------------------------------------------

def parse_list(html: str) -> list[dict]:
    """/author/<年>.html → [{"id","url","title","date"(datetime.date)}]。
    リリース一覧の目印が無いときは ValueError。0件は空リスト。"""
    if "list-release" not in html:
        raise ValueError("くら寿司のプレスリリース一覧の構造が想定と違います(list-release が無い)")
    out = []
    for m in re.finditer(r'<div class="list-release-item[^"]*">(.*?)(?=<div class="list-release-item|</section>)', html, re.S):
        body = m.group(1)
        h, t, d = _ITEM_HREF.search(body), _ITEM_TITLE.search(body), _ITEM_DATE.search(body)
        if not h or not t or not d:
            continue
        title = html_to_text(t.group(1))
        out.append({"id": h.group(2), "url": urljoin(BASE, h.group(1)), "title": title,
                    "date": datetime.date(int(d.group(1)), int(d.group(2)), int(d.group(3)))})
    return out


def detail_text(html: str) -> str:
    """詳細ページの本文(<div class="post_content">)をテキストにする(改行は残す)。無ければ ValueError。"""
    m = re.search(r'<div class="post_content">(.*)</div>\s*</div>\s*</section>', html, re.S)
    if not m:
        m = re.search(r'<div class="post_content">(.*?)</main>', html, re.S)
    if not m:
        raise ValueError("くら寿司のプレスリリース詳細の構造が想定と違います(post_content が無い)")
    s = re.sub(r"<(script|style)\b.*?</\1>", "", m.group(1), flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>|</h\d>|</li>|</div>", "\n", s, flags=re.I)
    return nfkc(re.sub(r"[ \t　]+", " ", _unescape(re.sub(r"<[^>]+>", "", s))))


def _unescape(s: str) -> str:
    import html
    return html.unescape(s)


def find_period(title: str, body: str, ref: datetime.date):
    """(開始日, 終了日)。本文のラベル付き期間を優先し、無ければタイトルの「○月○日から」。
    年の省略は公開日 ref に近い年で推定する(今日ではない: 過去のリリースを読むときに年がずれるため)。"""
    for m in _LABEL_RE.finditer(body):
        start, end = parse_period(m.group(2), ref)
        if start or end:
            return start, end
    m = _TITLE_START.search(nfkc(title))
    if m:
        start, _ = parse_period(m.group(1) + "から", ref)
        if start:
            return start, None
    return None, None


def short_title(title: str) -> str:
    """プレスリリースの長い見出しから、施策の名前らしい1語を取る。
    「キャンペーン」「フェア」を含む最初の語(空白区切り)。QRクーポン連動のフェアは「…連動 QRクーポン」にする。
    取れなければ見出しそのまま(200字まで)。"""
    tokens = nfkc(title).split()
    pick = next((t for t in tokens if "キャンペーン" in t), None)
    if pick is None:
        fair = next((t for t in tokens if "フェア" in t), None)
        if fair and re.search(r"QRクーポン", title):
            return f"{fair}連動 QRクーポン"
        pick = fair
    if pick:
        pick = re.sub(r"^[―～〜~\-]+|[―～〜~\-]+$", "", pick)
        return pick[:200]
    return html_to_text(title)[:200]


def benefit_of(title: str) -> str | None:
    t = nfkc(title)
    if re.search(r"(?:一皿|1皿)無料", t):
        return "対象商品が一皿無料"
    return extract_benefit(title)


_COND_PATTERNS = [
    (re.compile(r"税込([\d,]+円)(?:\(※?\d\))?のお会計ごと"), "税込{}のお会計ごと"),
    (re.compile(r"1会計税込([\d,]+円)以上"), "1会計税込{}以上"),
]


def conditions_of(title: str, body: str) -> str | None:
    """対象条件の要点。本文の定型(「税込3,000円のお会計ごと」「1会計税込1,000円以上」)とタイトルの語から。"""
    out: list[str] = []
    for pat, fmt in _COND_PATTERNS:
        m = pat.search(body)
        if m:
            out.append(fmt.format(m.group(1)))
    cond = extract_conditions(title)
    if cond:
        out.append(cond)
    seen: list[str] = []
    for t in out:
        if t and t not in seen:
            seen.append(t)
    return "、".join(seen[:2]) or None


def is_candidate(entry: dict) -> bool:
    return bool(_TITLE_WORDS.search(nfkc(entry["title"])))


def evaluate(entry: dict, body: str, today: datetime.date) -> tuple[dict | None, str]:
    """(記録, 除外理由)。基準はモジュール説明の is_measure を参照。"""
    title = entry["title"]
    if not _BODY_WORDS.search(body):
        return None, "本文に施策の中身(プレゼント・当たる・景品・クーポン等)が無い(商品紹介の可能性)"
    start, end = find_period(title, body, entry["date"])
    if start is None and end is None:
        return None, "期間が読めない"
    if end is None and (today - entry["date"]).days > NO_END_MAX_DAYS:
        return None, f"終了日が読めず、公開から{NO_END_MAX_DAYS}日を過ぎた"
    category = infer_category(title)
    if category not in MEASURE_CATEGORIES:
        category = infer_category(title, body)
    if category not in MEASURE_CATEGORIES:
        return None, "施策のカテゴリにならない"
    return {
        "id": "pr-" + entry["id"],
        "title": short_title(title),
        "category": category,
        "start_date": iso(start),
        "end_date": iso(end),
        "benefit": benefit_of(title),
        "conditions_note": conditions_of(title, body),
        "official_url": entry["url"],
        "source_url": entry["url"],
    }, ""


_KEEP = ("id", "title", "category", "start_date", "end_date", "benefit", "conditions_note",
         "official_url", "source_url", "brands")


def crawl(getter, today: datetime.date, known: dict | None = None) -> CrawlResult:
    known = known or {}
    years = [today.year] + ([today.year - 1] if today.month == 1 else [])
    entries: list[dict] = []
    complete, note = True, ""
    for y in years:
        try:
            entries += parse_list(getter(YEAR_URL.format(year=y)))
        except NotFoundError:
            # 1月(前年の一覧も取る月)に限り、今年の一覧がまだ無い(404)のは正常とみなして前年分で続行する。
            # 前年の一覧の404や、1月以外の404は、URL変更などの異常なので従来どおり例外にする。
            if y != today.year or len(years) < 2:
                raise
            # 404 が「まだ無い」のか「URLが変わった」のか区別できないので、その日は終了判定をしない(安全側)
            complete = False
            note = f"今年({y})の一覧が404(年初でまだ無いとみなし、前年分だけで続行。終了判定はしない)"
            print(f"[warn] kura: {note}", file=sys.stderr)

    campaigns, excluded = [], []
    fetched = 0
    for e in entries:
        if not is_candidate(e):
            continue
        cid = "pr-" + e["id"]
        age = (today - e["date"]).days
        if cid in known:
            rec = {k: known[cid].get(k) for k in _KEEP if known[cid].get(k) is not None}
            # 終了日が無いまま古くなったものは、記録から外す(終了判定に回す)
            if not rec.get("end_date") and age > NO_END_MAX_DAYS:
                excluded.append({"title": rec.get("title", cid), "reason": f"終了日が読めず、公開から{NO_END_MAX_DAYS}日を過ぎた"})
                continue
            campaigns.append(rec)
            continue
        if age > WINDOW_DAYS:
            continue
        if fetched >= DETAIL_CAP:
            complete = False  # 残りは次回(その日は終了判定をしない)
            continue
        fetched += 1
        try:
            body = detail_text(getter(e["url"]))
        except NotFoundError:
            excluded.append({"title": e["title"], "reason": "詳細ページが無い(404)"})
            continue
        rec, why = evaluate(e, body, today)
        if rec:
            campaigns.append(rec)
        else:
            excluded.append({"title": e["title"], "reason": why})
    return CrawlResult(complete=complete, campaigns=campaigns, excluded=excluded, note=note)
