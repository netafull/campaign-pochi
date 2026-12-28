#!/usr/bin/env python3
"""キャンペーンポチの共通エンジン。scripts/chains/<slug>.py の各チェーンを巡回し、
data/campaigns/{chain}/{id}.json に1キャンペーン1ファイルで蓄積する。

このサイトの核は「施策(値引き・クーポン・ポイント・抽選・プレゼント・福袋)の期間つきの記録」。
ファミレスポチの共通エンジンの型を使う(取得上限と間隔・robots・終了判定・歯止め・list_failed・_health・run summary)。

・終了判定
    - end_date(公式の終了日)があるものは、それで判定する(end_date < 今日 → 終了)。
    - end_date が無いものは、「一覧から消えた状態が別々の日に連続2回」で終了にする。
    - **一覧が完全に取れなかった日(取得失敗・一覧が0件・急減・歯止め)は、そのチェーンの終了判定を一切しない。**
・歯止め(burst): 新規が極端に多い日・消失が極端に多い日は、公式の構造変更とみなして取り込まず保留する。
・取得失敗はチェーン単位で隔離する(他のチェーンに波及させない)。
・ブロック(403・429・チャレンジ)されたら回避せず止める。偽装UAは使わない。
・保存するのは事実(キャンペーン名・期間・特典の骨格・対象条件の要点・公式URL)だけ。説明文・画像は読み取りも保存もしない。

チェーンの足し方は ADDING_A_CHAIN.md。
"""

from __future__ import annotations

import argparse
import datetime
import inspect
import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.robotparser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import campaign_common as cc  # noqa: E402
from chain_registry import load_chains  # noqa: E402
from fetch import BlockedError, NotFoundError, fetch  # noqa: E402
from fileio import atomic_write_text  # noqa: E402

CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
DEFAULT_DATA = ROOT / "data"
JST = datetime.timezone(datetime.timedelta(hours=9))
MIN_INTERVAL = 3.0  # 同じホストへは何があっても3秒未満にしない
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
BURST_KEY = "_suspected_restructure"
BURST_ACCEPTED_KEY = "_burst_accepted"
BURST_ESCALATE_DAYS = 3


def cfg(key: str, default):
    return CONFIG.get(key, default)


def user_agent() -> str:
    return cfg("user_agent", "CampaignPochi/1.0 (+https://campaign.netaful.jp/)")


def now_iso() -> str:
    return datetime.datetime.now(JST).isoformat(timespec="seconds")


def today_jst() -> datetime.date:
    return datetime.datetime.now(JST).date()


# ---------------------------------------------------------------------------
# 保存まわり
# ---------------------------------------------------------------------------

def load_json(path: Path, default):
    """JSON を読む。ファイルが無いときだけ既定値を返す。あるのに読めないときは、既定値で黙って続けると
    履歴を新規として作り直して消してしまうため、パスを添えて例外で止める。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON として読めません: {path} ({e})") from e


def save_json(path: Path, obj, **kw) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=1, **kw))


class Store:
    """data/ 以下の読み書き。テストは一時ディレクトリを渡す。"""

    def __init__(self, data_dir: Path | str = DEFAULT_DATA):
        self.dir = Path(data_dir)
        self.pending_path = self.dir / "pending.json"
        self.baseline_path = self.dir / "baseline_ids.json"
        self.list_state_path = self.dir / "list_state.json"
        self.run_summary_path = self.dir / "run_summary.json"

    def path(self, chain: str, cid: str) -> Path:
        return self.dir / "campaigns" / chain / f"{cid}.json"

    def save(self, rec: dict) -> None:
        save_json(self.path(rec["chain"], rec["id"]), rec)

    def load(self, chain: str, cid: str) -> dict | None:
        return load_json(self.path(chain, cid), None)

    def load_chain(self, chain: str) -> list[dict]:
        d = self.dir / "campaigns" / chain
        out = []
        if d.is_dir():
            for f in sorted(d.glob("*.json")):
                rec = load_json(f, None)
                if rec:
                    out.append(rec)
        return out

    def baseline(self, chain: str):
        ids = load_json(self.baseline_path, {}).get(chain)
        return set(ids) if ids is not None else None

    def save_baseline(self, chain: str, ids: set[str]) -> None:
        data = load_json(self.baseline_path, {})
        data[chain] = sorted(ids)
        save_json(self.baseline_path, data)


# ---------------------------------------------------------------------------
# 取得器(上限・間隔・robots.txt)
# ---------------------------------------------------------------------------

class RobotsDisallowedError(Exception):
    """robots.txt でそのURLが許可されていない。"""


class RequestLimitError(Exception):
    """1回の実行あたりのリクエスト上限に達した。"""


class Getter:
    """チェーンごとに getter(url)->str を作る。リクエスト数の上限・同じホストへの間隔(3秒以上)・
    robots.txt の確認(ホストごとに1回。401・403・404などの4xx(429を除く)とHTMLは全許可)をここで行う。素のUA(config の user_agent)だけを使う。"""

    def __init__(self, fetcher=fetch, sleep=time.sleep, monotonic=time.monotonic):
        self.fetcher = fetcher
        self.sleep = sleep
        self.monotonic = monotonic
        self.last: dict[str, float] = {}
        self.counts: dict[str, int] = {}
        self.robots: dict[str, urllib.robotparser.RobotFileParser] = {}

    def _request(self, chain_def: dict, url: str) -> str:
        chain = chain_def["slug"]
        limit = int(chain_def.get("max_requests_per_run") or cfg("max_requests_per_run_default", 10))
        if self.counts.get(chain, 0) >= limit:
            raise RequestLimitError(f"{chain}: 1回の実行あたりのリクエスト上限({limit})に達しました")
        host = urllib.parse.urlsplit(url).netloc
        interval = max(float(chain_def.get("request_interval_seconds") or cfg("request_interval_seconds", 3)),
                       MIN_INTERVAL)
        last = self.last.get(host)
        if last is not None:
            wait = interval - (self.monotonic() - last)
            if wait > 0:
                self.sleep(wait)
        self.last[host] = self.monotonic()
        self.counts[chain] = self.counts.get(chain, 0) + 1
        return self.fetcher(url, user_agent())

    def _robots(self, chain_def: dict, url: str) -> urllib.robotparser.RobotFileParser:
        parts = urllib.parse.urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        rp = self.robots.get(base)
        if rp is None:
            text = None
            try:
                text = self._request(chain_def, base + "/robots.txt")
            except NotFoundError:
                pass
            except BlockedError as e:
                # RFC 9309 2.3.1.3: robots.txt が 4xx(401・403・404 など)なら「robots.txt 無し」=全許可。
                # ただし 429(レート制限)とチャレンジ画面(status=None)は従来どおりブロックとして止める。
                # 一覧・詳細ページの 403 はここを通らず、従来どおりブロック扱い。
                if e.status in (401, 403):
                    print(f"[info] {chain_def['slug']} {base}/robots.txt が HTTP {e.status}(robots.txt無し=全許可として扱う)",
                          file=sys.stderr)
                else:
                    raise
            except RequestLimitError:
                raise
            except Exception as e:  # noqa: BLE001
                print(f"[warn] {chain_def['slug']} {base}/robots.txt 取得失敗(全許可として続行): {e}", file=sys.stderr)
            if text and re.search(r"<\s*html", text[:500], re.I):
                text = None  # robots.txt の代わりにHTMLを返すサイト
            rp = urllib.robotparser.RobotFileParser()
            rp.parse((text or "User-agent: *\nAllow: /").splitlines())
            self.robots[base] = rp
        return rp

    def for_chain(self, chain_def: dict):
        def get(url: str) -> str:
            if not urllib.parse.urlsplit(url).path.endswith("/robots.txt"):
                if not self._robots(chain_def, url).can_fetch(user_agent(), url):
                    raise RobotsDisallowedError(f"robots.txt で許可されていません: {url}")
            return self._request(chain_def, url)
        return get


class OfflineGetter:
    """ネットワークに触れない取得器。各チェーンの FIXTURE_MAP({URL: ファイル名})を fixtures_dir から読む。
    マップに無いURL(robots.txt を含む)は404。"""

    def __init__(self, fixtures_dir: Path | str, mods):
        self.dir = Path(fixtures_dir)
        self.maps = {m.CHAIN["slug"]: dict(getattr(m, "FIXTURE_MAP", {}) or {}) for m in mods}
        self.counts: dict[str, int] = {}

    def for_chain(self, chain_def: dict):
        slug = chain_def["slug"]

        def get(url: str) -> str:
            self.counts[slug] = self.counts.get(slug, 0) + 1
            name = self.maps.get(slug, {}).get(url)
            if not name:
                raise NotFoundError(f"オフライン: fixture が無いURL: {url}")
            return (self.dir / name).read_text(encoding="utf-8")
        return get


# ---------------------------------------------------------------------------
# チェーンの結果の検証・正規化
# ---------------------------------------------------------------------------

def _date_or_none(v, label: str) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime.datetime):
        return v.date().isoformat()
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        try:
            datetime.date.fromisoformat(v)
        except ValueError as e:
            raise ValueError(f"{label} が日付として不正です: {v}") from e
        return v
    raise ValueError(f"{label} の形式が不正です(YYYY-MM-DD の文字列か date): {v!r}")


def _clean_text(v, limit: int = 300) -> str | None:
    if v is None:
        return None
    s = re.sub(r"\s+", " ", str(v)).strip()
    return s[:limit] or None


def normalize_campaign(raw: dict, chain: str) -> dict:
    """チェーンが返した dict を検証して、保存する項目だけに整える。不正なら ValueError(そのチェーンはその日エラー扱い)。
    説明文・画像などの未知の項目は捨てる。"""
    if not isinstance(raw, dict):
        raise ValueError(f"{chain}: キャンペーンが dict ではありません: {raw!r}")
    cid = str(raw.get("id") or "")
    if not ID_RE.match(cid):
        raise ValueError(f"{chain}: id が不正です(英数字と . _ - のみ、100字まで): {cid!r}")
    title = _clean_text(raw.get("title"), 200)
    if not title:
        raise ValueError(f"{chain}/{cid}: title が空です")
    url = str(raw.get("official_url") or "")
    if not re.match(r"^https?://", url):
        raise ValueError(f"{chain}/{cid}: official_url が http(s) ではありません: {url!r}")
    source_url = str(raw.get("source_url") or url)
    if not re.match(r"^https?://", source_url):
        raise ValueError(f"{chain}/{cid}: source_url が http(s) ではありません: {source_url!r}")
    category = raw.get("category") or cc.infer_category(title)
    if category not in cc.CATEGORIES:
        raise ValueError(f"{chain}/{cid}: category が不正です: {category!r}(使えるのは {cc.CATEGORIES})")
    start = _date_or_none(raw.get("start_date"), f"{chain}/{cid} start_date")
    end = _date_or_none(raw.get("end_date"), f"{chain}/{cid} end_date")
    if start and end and end < start:
        raise ValueError(f"{chain}/{cid}: end_date({end}) が start_date({start}) より前です")
    rec = {
        "id": cid, "chain": chain, "title": title, "category": category,
        "start_date": start, "end_date": end,
        "benefit": _clean_text(raw.get("benefit"), 120),
        "conditions_note": _clean_text(raw.get("conditions_note"), 160),
        "official_url": url, "source_url": source_url,
    }
    brands = raw.get("brands")
    if brands:
        if not isinstance(brands, (list, tuple)) or not all(isinstance(b, str) for b in brands):
            raise ValueError(f"{chain}/{cid}: brands は文字列のリストにしてください")
        rec["brands"] = [b.strip() for b in brands if b.strip()]
    return rec


def coerce_result(result, chain: str) -> cc.CrawlResult:
    if isinstance(result, dict):
        result = cc.CrawlResult(complete=bool(result.get("complete")), campaigns=list(result.get("campaigns") or []),
                                excluded=list(result.get("excluded") or []), note=result.get("note", ""))
    if not isinstance(result, cc.CrawlResult):
        raise ValueError(f"{chain}: crawl() の戻り値が CrawlResult ではありません: {type(result).__name__}")
    return result


# ---------------------------------------------------------------------------
# 歯止め・急減の検知
# ---------------------------------------------------------------------------

def new_stats() -> dict:
    return {"requests": 0, "new_campaigns": 0, "ended": 0, "reopened": 0, "listed": 0, "excluded": 0,
            "blocked": False, "list_ok": False}


def burst_threshold(chain_def: dict, list_size: int) -> int:
    """新規候補がいくつを超えたら保留するか。チェーン側の new_burst_min(CHAIN)があれば優先する。
    小さい一覧(吉野家の数件など)は、下限をそのまま使うと永遠に働かないので、一覧の7割(最低 floor 件)にする。"""
    lo = int(chain_def.get("new_burst_min") or cfg("new_burst_min", 8))
    ratio = float(cfg("new_burst_ratio", 0.6))
    small = int(list_size * float(cfg("new_burst_small_list_ratio", 0.7)))
    if small < lo:
        return max(int(cfg("new_burst_small_list_floor", 3)), small)
    return max(lo, int(list_size * ratio))


def candidate_similarity(a, b) -> float:
    """2つの候補ID集合の一致率(Jaccard: 共通/和集合)。どちらも空なら0。"""
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if (a | b) else 0.0


def burst_filter(store: Store, chain_def: dict, items: dict, baseline, pending: dict, st: dict, today: str) -> dict:
    """items({id: 正規化済みキャンペーン}) を受け取り、歯止めが働かなければそのまま返す。
    働いたら、既存レコードのある項目だけを返し(最終確認日の更新だけは続ける)、st["list_ok"]=False にして保留を記録する。
    **初回(baseline が無い)は対象外**(初回はその時点の施策を全部記録する)。"""
    chain = chain_def["slug"]
    chain_pending = pending.setdefault(chain, {})
    if baseline is None:
        chain_pending.pop(BURST_KEY, None)
        return items
    candidates = [cid for cid in items if cid not in baseline and store.load(chain, cid) is None]
    limit = burst_threshold(chain_def, len(items))
    if len(candidates) <= limit:
        chain_pending.pop(BURST_KEY, None)
        return items
    prev = chain_pending.get(BURST_KEY) or {}
    # 自動受け入れ: 前回(別の日)に保留した候補の集合と今回の集合がほぼ同じなら、構造変更ではなく
    # キャンペーンの本当の入れ替わり(年末年始・月替わりなど)とみなして受け入れる。同じ日の再実行は数えない。
    # 集合が日によって大きく違う(ID生成が壊れている疑い)ときは受け入れず、保留を続ける。
    similarity = None
    if (prev.get("reason") == "suspected_restructure" and prev.get("candidates") and prev.get("date")
            and prev["date"] < today):
        similarity = candidate_similarity(prev["candidates"], candidates)
        if similarity >= float(cfg("new_burst_accept_ratio", 0.8)):
            chain_pending.pop(BURST_KEY, None)
            log = chain_pending.setdefault(BURST_ACCEPTED_KEY, [])
            log.append({"date": today, "count": len(candidates), "held_since": prev.get("first_date") or prev["date"],
                        "similarity": round(similarity, 2)})
            del log[:-10]
            st["burst_accepted"] = {"count": len(candidates), "held_since": prev.get("first_date") or prev["date"],
                                    "similarity": round(similarity, 2)}
            print(f"[info] {chain}: 新規候補{len(candidates)}件(閾値{limit}件)を、{prev['date']}に保留した候補と"
                  f"一致率{similarity:.0%}で再び確認。構造変更ではなく本当の入れ替わりとみなして受け入れた({today})",
                  file=sys.stderr)
            return items
    days = int(prev.get("consecutive_days") or 1) if prev.get("date") == today else int(prev.get("consecutive_days") or 0) + 1
    # 同じ日の再実行では、別の日の比較に使う「最初に保留した日の集合」を上書きしない
    keep = prev.get("date") == today and prev.get("candidates")
    chain_pending[BURST_KEY] = {
        "reason": "suspected_restructure", "count": len(candidates), "threshold": limit,
        "list_size": len(items), "date": today, "consecutive_days": days,
        "first_date": prev.get("first_date") or today, "sample": sorted(candidates)[:5],
        "candidates": prev["candidates"] if keep else sorted(candidates),
    }
    st["suspected_restructure"] = {"count": len(candidates), "threshold": limit, "consecutive_days": days}
    st["list_ok"] = False
    msg = (f"[WARNING] {chain}: 新規候補が一度に{len(candidates)}件(閾値{limit}件・一覧{len(items)}件)。"
           "公式のサイト構造変更の疑い。この回は新規を記録せず、終了判定も行わない")
    if similarity is not None:
        msg += (f" [前回の保留との一致率{similarity:.0%}(受け入れは{float(cfg('new_burst_accept_ratio', 0.8)):.0%}以上)。"
                "候補が日によって大きく違うのでID生成の不具合も疑う]")
    if days >= BURST_ESCALATE_DAYS:
        msg += f" [{days}日連続で保留中。運営者の判断が必要]"
    print(msg, file=sys.stderr)
    return {cid: c for cid, c in items.items() if store.load(chain, cid) is not None}


def ratio_ok(store: Store, chain: str, n: int, today: str) -> bool:
    """一覧の件数が前回の半分未満に急減したら、3日続くまで終了判定をしない(取得の不具合の疑い)。
    本当に減ったなら3日目に受け入れて基準を更新する。"""
    state = load_json(store.list_state_path, {})
    cur = state.get(chain) or {}
    prev = int(cur.get("count") or 0)
    if prev >= int(cfg("ratio_min_prev", 8)) and n < prev * float(cfg("ratio_min", 0.5)):
        low = dict(cur.get("low") or {})
        if low.get("date") != today:
            low = {"date": today, "days": int(low.get("days") or 0) + 1, "count": n}
        state[chain] = {**cur, "low": low}
        if low["days"] < int(cfg("ratio_accept_days", 3)):
            save_json(store.list_state_path, state, sort_keys=True)
            print(f"[WARNING] {chain}: 一覧が{n}件(前回{prev}件)に急減。{low['days']}日目なので終了判定はしない", file=sys.stderr)
            return False
    state[chain] = {"count": n, "checked_at": today}
    save_json(store.list_state_path, state, sort_keys=True)
    return True


# ---------------------------------------------------------------------------
# 記録・終了判定
# ---------------------------------------------------------------------------

def _mark_ended(rec: dict, today: str, basis: str) -> None:
    rec["status"] = "ended"
    rec["ended_basis"] = basis  # end_date(公式の終了日) / disappeared(一覧から消えた)
    rec["ended_on"] = rec["end_date"] if basis == "end_date" else today


def _reopen(rec: dict) -> None:
    rec["status"] = "active"
    rec.pop("ended_on", None)
    rec.pop("ended_basis", None)
    rec["missed_runs"] = 0
    rec.pop("last_miss_date", None)


def _note_change(rec: dict, field: str, old, new, today: str) -> None:
    hist = rec.setdefault("history", [])
    hist.append({"date": today, "field": field, "from": old, "to": new})
    del hist[:-20]


def create_record(c: dict, today: str) -> dict:
    rec = dict(c)
    rec.update({"first_seen": today, "last_seen": today, "status": "active", "missed_runs": 0})
    if rec.get("end_date") and rec["end_date"] < today:  # 一覧に載っていた時点で終了日を過ぎていた
        _mark_ended(rec, today, "end_date")
    return rec


def _same_campaign_key(c: dict):
    """公式がURLだけを付け替えたかを見る鍵(タイトルと期間)。期間が全く無いものは区別できないので None。"""
    if not (c.get("start_date") or c.get("end_date")):
        return None
    return (unicodedata.normalize("NFKC", c["title"]), c.get("start_date"), c.get("end_date"))


def merge_moved(records: list[dict], items: dict[str, dict]) -> dict[str, dict]:
    """公式が同じ施策のURL(=id)を付け替えたとき、別の施策にせず、既存レコードのidに読み替えて返す。
    既存レコードと、タイトル・開始日・終了日がすべて同じで、元のidが今日の一覧に無いときだけ。両方が一覧に
    載っているものは、公式が別の施策として出しているとみなしてまとめない。読み替えたidはレコードの aliases に残す。"""
    known_ids = {r["id"] for r in records}
    alias = {a: r["id"] for r in records for a in r.get("aliases") or []}
    movable: dict[tuple, str] = {}
    for r in sorted(records, key=lambda r: r.get("last_seen") or ""):  # 複数あれば最後に見た記録を使う
        key = _same_campaign_key(r)
        if key and r["id"] not in items:
            movable[key] = r["id"]
    out = {cid: c for cid, c in items.items() if cid in known_ids}
    for cid, c in items.items():
        if cid in known_ids:
            continue
        to = alias.get(cid) or movable.get(_same_campaign_key(c))
        if to is None:
            out[cid] = c
        elif to not in out:
            out[to] = {**c, "id": to, "aliases": [cid]}
        elif cid not in alias:
            out[cid] = c  # 同じ記録に2つは読み替えない
    return out


def refresh_record(rec: dict, c: dict, today: str) -> None:
    """既存レコードに、一覧の最新の値を反映する。取れなかった(None)項目は前の値を残す。"""
    for f in ("title", "category", "official_url", "source_url"):
        rec[f] = c[f]
    for f in ("start_date", "end_date"):
        if c.get(f) and c[f] != rec.get(f):
            if rec.get(f):
                _note_change(rec, f, rec.get(f), c[f], today)
            rec[f] = c[f]
    for f in ("benefit", "conditions_note"):
        if c.get(f):
            rec[f] = c[f]
    if c.get("brands"):
        rec["brands"] = c["brands"]
    if c.get("aliases"):
        rec["aliases"] = sorted(set(rec.get("aliases") or []) | set(c["aliases"]))
    rec["last_seen"] = today
    rec["missed_runs"] = 0
    rec.pop("last_miss_date", None)


def judge_endings(store: Store, chain_def: dict, seen: set[str], today: str, pending: dict, st: dict) -> None:
    """一覧が完全に取れた回にだけ呼ぶ。終了日のあるものは日付で、無いものは「別の日に連続2回、一覧から消えた」で終了にする。"""
    chain = chain_def["slug"]
    misses_to_end = int(cfg("misses_to_end", 2))
    recs = store.load_chain(chain)
    would_miss: list[dict] = []
    active_noend = 0
    for rec in recs:
        by_date = bool(rec.get("end_date")) and rec["end_date"] < today
        if rec["id"] in seen:
            if by_date and rec["status"] == "active":
                _mark_ended(rec, today, "end_date")
                st["ended"] += 1
                store.save(rec)
            elif not by_date and rec["status"] == "ended":
                _reopen(rec)  # 終了日が延長された・一覧に再び載った
                st["reopened"] += 1
                store.save(rec)
            if rec["status"] == "active" and not rec.get("end_date"):
                active_noend += 1
            continue
        if rec["status"] != "active":
            continue
        if rec.get("end_date"):
            if by_date:
                _mark_ended(rec, today, "end_date")
                st["ended"] += 1
                store.save(rec)
            continue
        active_noend += 1
        if rec.get("last_miss_date") == today or rec.get("last_seen") == today:
            continue  # 同じ日の2回目の実行では数えない(別の日に2回の猶予を守る)
        would_miss.append(rec)
    # 消失の歯止め: 終了日の無い施策が一度に大量に消えたら、一覧の取得・構造の異常を疑って数えない
    lo = int(cfg("missing_burst_min", 4))
    if would_miss and len(would_miss) >= lo and len(would_miss) >= active_noend * float(cfg("missing_burst_ratio", 0.7)):
        pend = pending.setdefault(chain, {})
        prev = pend.get(BURST_KEY) or {}
        days = int(prev.get("consecutive_days") or 1) if prev.get("date") == today else int(prev.get("consecutive_days") or 0) + 1
        pend[BURST_KEY] = {"reason": "suspected_mass_disappearance", "count": len(would_miss), "threshold": lo,
                           "list_size": len(seen), "date": today, "consecutive_days": days,
                           "first_date": prev.get("first_date") or today,
                           "sample": sorted(r["id"] for r in would_miss)[:5]}
        st["suspected_restructure"] = {"count": len(would_miss), "threshold": lo, "consecutive_days": days}
        print(f"[WARNING] {chain}: 終了日の無い施策が一度に{len(would_miss)}件、一覧から消えた。"
              "公式の構造変更の疑い。この回は消失を数えない", file=sys.stderr)
        return
    for rec in would_miss:
        rec["missed_runs"] = int(rec.get("missed_runs") or 0) + 1
        rec["last_miss_date"] = today
        if rec["missed_runs"] >= misses_to_end:
            _mark_ended(rec, today, "disappeared")
            st["ended"] += 1
        store.save(rec)


def _call_crawl(mod, fetcher, today: datetime.date, known: dict):
    params = inspect.signature(mod.crawl).parameters
    if "known" in params or any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return mod.crawl(fetcher, today, known=known)
    return mod.crawl(fetcher, today)


def run_chain(store: Store, mod, fetcher, today: datetime.date, pending: dict, stats: dict) -> None:
    """1チェーンの1回の巡回。例外は呼び出し側(main)ではなくここで隔離する。"""
    chain_def = dict(mod.CHAIN)
    chain = chain_def["slug"]
    st = stats.setdefault(chain, new_stats())
    pending.setdefault(chain, {})
    today_s = today.isoformat()
    try:
        records = store.load_chain(chain)
        known = {a: r for r in records for a in r.get("aliases") or []}  # 付け替え後のidでも記録済みと分かるように
        known.update({r["id"]: r for r in records})
        result = coerce_result(_call_crawl(mod, fetcher, today, known), chain)
        items: dict[str, dict] = {}
        for raw in result.campaigns:
            c = normalize_campaign(raw, chain)
            if c["id"] in items:
                print(f"[warn] {chain}: id が重複しています(最初の1件を使う): {c['id']}", file=sys.stderr)
                continue
            items[c["id"]] = c
        items = merge_moved(records, items)
    except BlockedError as e:
        st["blocked"] = True
        print(f"[blocked] {chain}: {e}", file=sys.stderr)
        return
    except RobotsDisallowedError as e:
        st["robots_disallowed"] = True  # list_ok のまま立たないので list_failed として通知される
        print(f"[robots] {chain}: {e}", file=sys.stderr)
        return
    except Exception as e:  # noqa: BLE001  (取得失敗・上限・パーサの ValueError など。このチェーンだけ止める)
        st["error"] = f"{type(e).__name__}: {e}"
        print(f"[error] {chain}: {st['error']}", file=sys.stderr)
        return

    st["listed"] = len(items)
    st["excluded"] = len(result.excluded)
    st["excluded_sample"] = [f"{x.get('title', '')}({x.get('reason', '')})" for x in result.excluded[:10]]
    st["list_ok"] = bool(result.complete)
    if result.complete and not items and any(
            r["status"] == "active" and not r.get("end_date") for r in store.load_chain(chain)):
        # 一覧が0件で、終了日の無い開催中の施策がある: 本当に全部終わったのか構造変更か区別できないので判定しない
        st["list_ok"] = False
        st["empty_suspect"] = True
        print(f"[WARNING] {chain}: 一覧が0件。構造変更の疑いがあるので終了判定はしない", file=sys.stderr)
    if st["list_ok"] and not ratio_ok(store, chain, len(items), today_s):
        st["list_ok"] = False
    baseline = store.baseline(chain)
    items = burst_filter(store, chain_def, items, baseline, pending, st, today_s)

    for cid, c in items.items():
        rec = store.load(chain, cid)
        if rec is None:
            rec = create_record(c, today_s)
            st["new_campaigns"] += 1
        else:
            refresh_record(rec, c, today_s)
        store.save(rec)

    if st["list_ok"]:
        if baseline is None:
            store.save_baseline(chain, set(items))
        judge_endings(store, chain_def, set(items), today_s, pending, st)


# ---------------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------------

def collect_problems(stats: dict) -> dict:
    """この実行で問題があったチェーンを種別ごとに集める(通知用)。

    list_failed は「一覧の取得・解析が完全には成功しなかった」チェーン(robots.txtで弾いた・不完全な一覧・
    0件・急減を含む)。ブロック・例外・歯止め(既存の「保留」通知がある)は重複させないため除く。"""
    return {
        "blocked": [c for c, s in stats.items() if s.get("blocked")],
        "list_failed": [c for c, s in stats.items()
                        if not s.get("list_ok") and not s.get("blocked") and not s.get("error")
                        and not s.get("suspected_restructure")],
        "errors": [c for c, s in stats.items() if s.get("error")],
    }


def update_health(pending: dict, stats: dict, today: str) -> dict:
    """チェーンごとの「連続で問題が出ている日数」を pending["_health"] に持ち、今回問題があったチェーンの日数を返す。
    日付で数えるので同じ日の再実行では増えず、1日でも空けば数え直す。"""
    health = pending.setdefault("_health", {})
    bad = {c for names in collect_problems(stats).values() for c in names}
    yesterday = (datetime.date.fromisoformat(today) - datetime.timedelta(days=1)).isoformat()
    streaks: dict[str, int] = {}
    for chain in stats:
        if chain not in bad:
            health.pop(chain, None)
            continue
        prev = health.get(chain) or {}
        n = int(prev.get("days", 0))
        if prev.get("last_date") != today:
            n = n + 1 if prev.get("last_date") == yesterday else 1
        health[chain] = {"days": n, "last_date": today}
        streaks[chain] = n
    if not health:
        pending.pop("_health", None)
    return streaks


def save_run_summary(store: Store, stats: dict, streaks: dict | None = None) -> None:
    """この実行の新規・終了・問題を書き出す(notify.py が読む。実行ごとに上書きする一時ファイルで git には入れない)。"""
    out = {
        "new": {c: s.get("new_campaigns", 0) for c, s in stats.items()},
        "ended": {c: s.get("ended", 0) for c, s in stats.items()},
        "suspected": {c: s["suspected_restructure"] for c, s in stats.items() if s.get("suspected_restructure")},
    }
    out.update(collect_problems(stats))
    out["streaks"] = streaks or {}
    atomic_write_text(store.run_summary_path, json.dumps(out, ensure_ascii=False))


def main(argv: list[str] | None = None, getter_factory=None, store: Store | None = None,
         today: datetime.date | None = None) -> int:
    ap = argparse.ArgumentParser(description="キャンペーンポチの巡回")
    ap.add_argument("chains", nargs="*", help="巡回するチェーンの slug(省略で全チェーン)")
    ap.add_argument("--offline", nargs="?", const=str(ROOT / "tests" / "fixtures"), default=None, metavar="DIR",
                    help="ネットワークを使わず、各チェーンの FIXTURE_MAP のファイルを DIR(既定 tests/fixtures)から読む")
    ap.add_argument("--today", help="今日の日付を指定(YYYY-MM-DD。テスト・ローカル確認用)")
    ap.add_argument("--data-dir", help="data の場所(既定 ./data)")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)

    mods = load_chains()
    slugs = [m.CHAIN["slug"] for m in mods]
    unknown = [a for a in args.chains if a not in slugs]
    if unknown:
        print(f"不明なチェーン: {unknown} (指定できるのは {slugs})", file=sys.stderr)
        return 2
    if not mods:
        print("chains/ にチェーンがありません", file=sys.stderr)
        return 2
    targets = [m for m in mods if not args.chains or m.CHAIN["slug"] in args.chains]
    store = store or Store(args.data_dir or DEFAULT_DATA)
    today = today or (datetime.date.fromisoformat(args.today) if args.today else today_jst())
    if getter_factory is None:
        getter_factory = OfflineGetter(args.offline, mods) if args.offline else Getter()
    pending = load_json(store.pending_path, {})
    stats: dict[str, dict] = {}
    started = time.monotonic()

    for mod in targets:
        run_chain(store, mod, getter_factory.for_chain(mod.CHAIN), today, pending, stats)
        stats[mod.CHAIN["slug"]]["requests"] = getattr(getter_factory, "counts", {}).get(mod.CHAIN["slug"], 0)

    streaks = update_health(pending, stats, today.isoformat())
    save_json(store.pending_path, pending, sort_keys=True)
    save_run_summary(store, stats, streaks)

    print("=== クロール結果 ===")
    for chain, s in stats.items():
        print(f"{chain}: リクエスト{s.get('requests', 0)}件 / 一覧に居た施策{s.get('listed', 0)}件 "
              f"/ 除外{s.get('excluded', 0)}件 / 新規{s.get('new_campaigns', 0)}件 / 終了観測{s.get('ended', 0)}件 "
              f"/ 再開{s.get('reopened', 0)}件 / 一覧取得={'全部成功' if s.get('list_ok') else '不完全・未判定'} "
              f"/ ブロック={'あり' if s.get('blocked') else 'なし'}"
              + (f" / 例外={s['error']}" if s.get("error") else ""))
        for x in s.get("excluded_sample", []):
            print(f"    除外: {x}")
    print(f"所要時間: {time.monotonic() - started:.0f}秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
