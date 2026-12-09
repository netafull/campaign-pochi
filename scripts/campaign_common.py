#!/usr/bin/env python3
"""チェーン共通の部品(ネットワークに触れない純粋関数)。

・日付の読み取り: parse_period / parse_date(年の省略は「今日に一番近い年」で推定)
・カテゴリ推定: infer_category(チェーン側で上書きしてよい)
・特典・条件の骨格の抜き出し: extract_benefit / extract_conditions(タイトルの語だけから。説明文は読まない)
・テキスト整形: html_to_text など
・期間の補足(人が公式リリースで確認した期間): load_period_supplements / find_period_supplement
・チェーンが返す結果の型: CrawlResult

チェーンのパーサ(scripts/chains/<slug>.py)はこのモジュールだけを import すればよい。
"""

from __future__ import annotations

import datetime
import html
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

CATEGORIES = ("値引き", "クーポン", "ポイント", "抽選・プレゼント", "福袋", "その他")
# カテゴリ別ページのURL用スラッグ
CATEGORY_SLUGS = {
    "値引き": "discount",
    "クーポン": "coupon",
    "ポイント": "point",
    "抽選・プレゼント": "present",
    "福袋": "fukubukuro",
    "その他": "other",
}
# 「施策」として記録するカテゴリ(その他は、チェーン側が明示しない限り記録対象にしない目安)
MEASURE_CATEGORIES = ("値引き", "クーポン", "ポイント", "抽選・プレゼント", "福袋")


@dataclass
class CrawlResult:
    """チェーンの crawl() が返す結果。

    complete: 一覧が完全に取れたか。取得失敗・ページ欠落・途中で止めたときは False
              (False の日は、そのチェーンの終了判定を一切しない)。
    campaigns: キャンペーンの dict のリスト(下の CAMPAIGN_KEYS)。
    excluded: 記録しなかった項目 [{"title":..., "reason":...}](実行ログ・レポート用。保存はしない)。
    """
    complete: bool
    campaigns: list = field(default_factory=list)
    excluded: list = field(default_factory=list)
    note: str = ""


# チェーンが返すキャンペーン dict の項目(id・title・official_url が必須、残りは任意)
CAMPAIGN_KEYS = ("id", "title", "category", "start_date", "end_date", "benefit",
                 "conditions_note", "official_url", "source_url", "brands")


# ---------------------------------------------------------------------------
# テキスト整形
# ---------------------------------------------------------------------------

def nfkc(s: Optional[str]) -> str:
    return unicodedata.normalize("NFKC", s or "")


def html_to_text(fragment: str) -> str:
    """タグを落とし、実体参照を戻し、空白をまとめる(スクリプト・スタイルは中身ごと捨てる)。"""
    s = re.sub(r"<(script|style)\b.*?</\1>", "", fragment or "", flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------------------
# 日付
# ---------------------------------------------------------------------------

_WEEKDAY = re.compile(r"[(（][月火水木金土日祝・、]+[)）]")
_TIME = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?|\d{1,2}時(?:\d{1,2}分)?")
# 日付の字面: 年つき(2026年12月1日・2026/12/1) / 月日(12月1日・12/1) / 日のみ(28日。範囲の終わりでだけ使う)
_TOKEN = re.compile(
    r"(?P<full>(?P<fy>\d{4})\s*[年/.\-]\s*(?P<fm>\d{1,2})\s*[月/.\-]\s*(?P<fd>\d{1,2})\s*日?)"
    r"|(?P<md>(?P<mm>\d{1,2})\s*[月/]\s*(?P<md_d>\d{1,2})\s*日?)"
    r"|(?P<dd>(?P<d_only>\d{1,2})\s*日)"
)
_SEP = re.compile(r"^\s*(?:[~〜～\-–—−]|から|より)\s*$")


def _prep(text: str) -> str:
    s = nfkc(text)
    s = _WEEKDAY.sub("", s)
    s = _TIME.sub("", s)
    return s


def _tokens(s: str) -> list[dict]:
    out = []
    for m in _TOKEN.finditer(s):
        try:
            if m.group("full"):
                t = {"y": int(m["fy"]), "m": int(m["fm"]), "d": int(m["fd"])}
            elif m.group("md"):
                t = {"y": None, "m": int(m["mm"]), "d": int(m["md_d"])}
            else:
                t = {"y": None, "m": None, "d": int(m["d_only"])}
        except ValueError:
            continue
        if t["m"] is not None and not 1 <= t["m"] <= 12:
            continue
        if not 1 <= t["d"] <= 31:
            continue
        t["start"], t["end"] = m.start(), m.end()
        out.append(t)
    return out


def _mk(y: int, m: int, d: int) -> Optional[datetime.date]:
    try:
        return datetime.date(y, m, d)
    except ValueError:
        return None


def _nearest_year(m: int, d: int, today: datetime.date) -> Optional[datetime.date]:
    """年が省略された「m月d日」を、今日に一番近い年の日付として返す。"""
    cands = [c for c in (_mk(today.year + k, m, d) for k in (-1, 0, 1)) if c]
    return min(cands, key=lambda c: abs((c - today).days)) if cands else None


def _after(ref: datetime.date, m: Optional[int], d: int) -> Optional[datetime.date]:
    """ref(開始日)より前にならない最初の「m月d日」(m が無ければ ref と同じ月、無理なら翌月)。"""
    if m is None:
        for k in (0, 1):
            y, mo = ref.year, ref.month + k
            if mo > 12:
                y, mo = y + 1, 1
            c = _mk(y, mo, d)
            if c and c >= ref:
                return c
        return None
    for k in (0, 1):
        c = _mk(ref.year + k, m, d)
        if c and c >= ref:
            return c
    return None


def parse_period(text: str, today: datetime.date) -> tuple[Optional[datetime.date], Optional[datetime.date]]:
    """期間の文字列から (開始日, 終了日) を返す。読めない側は None。

    対応する書き方の例:
      2026年12月1日～12月28日 / 12月8日（火） ～ 12月21日（月） / 12月1日(火)〜28日(月)
      2026年12月2日(水) 10:00 ～ 2026年12月25日(金) 10:59 / 2026/12/1-2026/12/28
      12月28日まで / ～12月28日 (終了日のみ) / 12月1日から / 12月1日～ (開始日のみ)
    年の省略は、開始日は今日に一番近い年、終了日は開始日以降で最初の年とする。
    日付が1つだけで「から/まで」などの手がかりが無いときは (None, None)(期間かどうか分からない)。
    日付が逆転するなど矛盾したときも (None, None)。
    """
    s = _prep(text)
    toks = _tokens(s)
    if not toks:
        return None, None

    first = toks[0]
    second = toks[1] if len(toks) > 1 else None
    is_range = bool(second) and bool(_SEP.match(s[first["end"]:second["start"]]))

    if is_range and first["m"] is not None:
        # 開始日の年
        if first["y"] is not None:
            start = _mk(first["y"], first["m"], first["d"])
        elif second["y"] is not None:
            start = _mk(second["y"], first["m"], first["d"])
            if start and _mk(second["y"], second["m"] or first["m"], second["d"]) and \
                    start > _mk(second["y"], second["m"] or first["m"], second["d"]):
                start = _mk(second["y"] - 1, first["m"], first["d"])
        else:
            start = _nearest_year(first["m"], first["d"], today)
        if start is None:
            return None, None
        # 終了日
        if second["y"] is not None:
            end = _mk(second["y"], second["m"], second["d"]) if second["m"] is not None else None
        else:
            end = _after(start, second["m"], second["d"])
        if end is None or end < start:
            return None, None
        return start, end

    # 範囲でないとき: 「…まで」「…から」の手がかりを探す
    t = first
    if t["m"] is None:
        return None, None
    tail = s[t["end"]:t["end"] + 6]
    head = s[max(0, t["start"] - 3):t["start"]]
    d = _mk(t["y"], t["m"], t["d"]) if t["y"] else _nearest_year(t["m"], t["d"], today)
    if d is None:
        return None, None
    if re.match(r"\s*(?:まで|迄|終了|締切)", tail) or re.search(r"[~〜～\-–—−]\s*$", head):
        return None, d  # 終了日だけ
    if re.match(r"\s*(?:から|より|スタート|開始)", tail) or re.match(r"\s*[~〜～\-–—−](?!\s*\d)", tail):
        return d, None  # 開始日だけ
    return None, None


def parse_date(text: str, today: datetime.date) -> Optional[datetime.date]:
    """文字列の最初の日付(年の省略は今日に一番近い年)。無ければ None。"""
    toks = [t for t in _tokens(_prep(text)) if t["m"] is not None]
    if not toks:
        return None
    t = toks[0]
    return _mk(t["y"], t["m"], t["d"]) if t["y"] else _nearest_year(t["m"], t["d"], today)


def iso(d: Optional[datetime.date]) -> Optional[str]:
    return d.isoformat() if d else None


_WD = "月火水木金土日"


def jp_date(d: datetime.date, weekday: bool = True) -> str:
    """2026年12月28日（月）"""
    s = f"{d.year}年{d.month}月{d.day}日"
    return s + (f"（{_WD[d.weekday()]}）" if weekday else "")


# ---------------------------------------------------------------------------
# カテゴリ推定
# ---------------------------------------------------------------------------

_RE_FUKUBUKURO = re.compile(r"福袋")
_RE_PRESENT = re.compile(r"当たる|当選|抽選|プレゼント|応募|ガチャ|くじ|山分け|サンプリング")
_RE_POINT = re.compile(r"ポイント|還元|ボーナスチャージ|チャージ|スタンプ|マイル|キャッシュバック|\d\s*[%％]\s*(?:戻|分)|\d\s*倍")
_RE_COUPON = re.compile(r"クーポン|引換券|無料券|チケット")
_RE_DISCOUNT = re.compile(r"円引|[%％]\s*(?:OFF|オフ|引)|割引|半額|値引|OFF|オフ|\d\s*割|特価|セール|ワンコイン")
_RE_WEAK_PRESENT = re.compile(r"もらえる|ゲット|進呈|無料|ノベルティ|おまけ")


def infer_category(title: str, body: str = "") -> str:
    """タイトル(と、あれば短い本文)の語から施策のカテゴリを推定する。判定は上から順:
    福袋 > 抽選・プレゼント > ポイント > クーポン > 値引き > (弱いプレゼント語) > その他。
    チェーン側で違う判断をしたいときは、自分のモジュールで上書きしてよい。"""
    s = nfkc(f"{title} {body}")
    if _RE_FUKUBUKURO.search(s):
        return "福袋"
    if _RE_PRESENT.search(s):
        return "抽選・プレゼント"
    if _RE_POINT.search(s):
        return "ポイント"
    if _RE_COUPON.search(s):
        return "クーポン"
    if _RE_DISCOUNT.search(s):
        return "値引き"
    if _RE_WEAK_PRESENT.search(s):
        return "抽選・プレゼント"
    return "その他"


# ---------------------------------------------------------------------------
# 特典・条件の骨格(タイトルの語から。説明文は読まない)
# ---------------------------------------------------------------------------

_BENEFIT_PATTERNS = [
    re.compile(r"(?:最大)?\d+(?:\.\d+)?[%％](?:から\d+(?:\.\d+)?[%％])?(?:\s*(?:OFF|オフ|引き|割引|還元|増額|アップ|戻ってくる|戻る|戻り|分))?"),
    re.compile(r"(?:最大)?\d[\d,]*円(?:引き|OFF|オフ|割引|分|相当|オフ)?"),
    re.compile(r"(?:ポイント)?\d+倍"),
    re.compile(r"\d[\d,]*名様(?:に(?:当たる|プレゼント))?"),
    re.compile(r"半額"),
    re.compile(r"\d割引?"),
]


def extract_benefit(title: str) -> Optional[str]:
    """タイトルから、特典の骨格(「2％から10％に増額」「最大5%戻ってくる」「205名様」など)を最大2つ抜き出す。
    数字が無いときは None(推測で文を作らない)。"""
    s = nfkc(title)
    found: list[tuple[int, str]] = []
    for pat in _BENEFIT_PATTERNS:
        for m in pat.finditer(s):
            txt = m.group(0).strip()
            # 「から10％に増額」のように「に」が続くときは、増額・アップの語を拾えるよう直後を足す
            tail = s[m.end():m.end() + 3]
            if re.match(r"に(?:増額|アップ|UP)", tail):
                txt += tail[:1] + re.match(r"に(増額|アップ|UP)", tail)[1]
            if re.fullmatch(r"\d[\d,]*名様", txt):  # 「205名様」だけでは意味が通らないので、タイトルの動詞を添える
                txt += "に当たる" if re.search(r"当たる|当選", s) else ("にプレゼント" if "プレゼント" in s else "")
            found.append((m.start(), txt))
    found.sort()
    out: list[str] = []
    for _, t in found:
        if not any(t in o or o in t for o in out):
            out.append(t)
    return "・".join(out[:2]) or None


_CONDITION_PATTERNS = [
    re.compile(r"(?:公式)?アプリ限定"),
    re.compile(r"[ぁ-んァ-ヶA-Za-z0-9一-龥]{0,12}会員(?:限定|なら|のみ|向け)"),
    re.compile(r"(?:ネット|オンライン|モバイルオーダー|テイクアウト|店舗|数量|期間|先着)限定"),
    re.compile(r"先着\d[\d,]*名様?"),
    re.compile(r"[^、。！!「」『』\s]{1,14}の購入レシート"),
]


def extract_conditions(title: str) -> Optional[str]:
    """タイトルに書かれた対象条件の要点(「公式アプリ限定」「LYPプレミアム会員」など)。無ければ None。細部は公式へ。"""
    s = nfkc(title)
    out: list[str] = []
    for pat in _CONDITION_PATTERNS:
        for m in pat.finditer(s):
            t = re.sub(r"(?:なら|のみ|向け)$", "", m.group(0)).strip()
            if t and not any(t in o or o in t for o in out):
                out.append(t)
    return "、".join(out[:2]) or None


# ---------------------------------------------------------------------------
# 期間の補足(人が公式プレスリリース等で確認した期間。period_supplements.json)
# ---------------------------------------------------------------------------
# 特設ページが画像だけで期間が文字で取れないときに、チェーン側が使う。ページから期間が取れたときは
# 使わない(ページの値が優先)。自動巡回で PR TIMES などへは行かない。人が確認した事実を書くだけ。

PERIOD_SUPPLEMENTS_PATH = Path(__file__).resolve().parent.parent / "period_supplements.json"
_SUPPLEMENT_REQUIRED = ("chain", "official_url", "title_contains", "start_date", "end_date", "source_url")


def _norm_url(u: str) -> str:
    """URL照合用: 前後の空白・フラグメント・末尾のスラッシュを無視する。"""
    return (u or "").strip().split("#")[0].rstrip("/")


def load_period_supplements(path=None) -> list:
    """period_supplements.json の supplements を検証して返す。ファイルが無ければ空リスト。
    形式が壊れていれば ValueError(黙って無視すると、期間が付かない理由が分からなくなるため)。"""
    p = Path(path) if path else PERIOD_SUPPLEMENTS_PATH
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{p.name} がJSONとして読めません: {e}") from e
    items = data.get("supplements", []) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError(f"{p.name}: supplements が配列ではありません")
    out = []
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            raise ValueError(f"{p.name}: supplements[{i}] がオブジェクトではありません")
        for k in _SUPPLEMENT_REQUIRED:
            if not it.get(k):
                raise ValueError(f"{p.name}: supplements[{i}] に {k} がありません")
        try:
            sd = datetime.date.fromisoformat(it["start_date"])
            ed = datetime.date.fromisoformat(it["end_date"])
        except (TypeError, ValueError) as e:
            raise ValueError(f"{p.name}: supplements[{i}] の日付が YYYY-MM-DD ではありません") from e
        if ed < sd:
            raise ValueError(f"{p.name}: supplements[{i}] の終了日が開始日より前です")
        if not re.match(r"^https?://", it["official_url"]) or not re.match(r"^https?://", it["source_url"]):
            raise ValueError(f"{p.name}: supplements[{i}] のURLが http(s) ではありません")
        out.append(it)
    return out


def find_period_supplement(chain: str, url: str, title: str, supplements=None) -> Optional[dict]:
    """チェーン・公式ページのURL・タイトルに含まれる語の**すべてが一致**した補足を返す(無ければ None)。
    URLだけ一致してタイトルが違うとき(同じ枠に別のキャンペーンが載ったとき)は当てない。
    supplements を省略すると period_supplements.json を読む。"""
    if supplements is None:
        supplements = load_period_supplements()
    t = nfkc(title)
    for it in supplements:
        if it["chain"] != chain:
            continue
        if _norm_url(it["official_url"]) != _norm_url(url):
            continue
        if nfkc(it["title_contains"]) in t:
            return it
    return None
