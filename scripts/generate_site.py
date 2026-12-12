#!/usr/bin/env python3
"""data/campaigns/*/*.json から docs/ 一式を生成する静的サイトジェネレータ(キャンペーンポチ campaign.netaful.jp)。

ファミレスポチ・カフェポチ等の骨格(ページ外枠・CSS・広告枠・検索・パンくず・sitemap・robots)を踏襲している。
軸は「いつまで」: 開催中の一覧(終了が近い順)・チェーン別・カテゴリ別・まもなく終了(3日以内)・近日開始・
終了したキャンペーン・個別ページ(事実表+「いつまで」行)・検索・sitemap・robots・feed.json(ポチフル連携)。

表示するのは事実(キャンペーン名・期間・特典の骨格・対象条件の要点)と公式ページへのリンクだけ。
説明文・画像・応募手順は載せない(保存もしていない)。
"""

from __future__ import annotations

import argparse
import datetime
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import campaign_common as cc  # noqa: E402
from chain_registry import load_chains  # noqa: E402
from fileio import atomic_write_text  # noqa: E402

CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
JST = datetime.timezone(datetime.timedelta(hours=9))
DATA = ROOT / "data"
DOCS = ROOT / "docs"

# ポチシリーズ全体の一覧ページ(ポチフル)へのリンク。関連サイトの直後に1行で出す
SERIES_INDEX_HTML = (
    '<nav class="sites"><span class="lbl">ポチシリーズ一覧：</span>\n'
    '<a href="https://pochi.netaful.jp/">ポチフル</a>\n</nav>'
)

# チェーン定義(chains/*.py の CHAIN)。main で load_chains() の結果を入れる
CHAINS: list[dict] = []
CHAIN_BY_SLUG: dict[str, dict] = {}
CHAIN_LIST_TEXT = ""


def set_chains(defs: list[dict]) -> None:
    global CHAINS, CHAIN_BY_SLUG, CHAIN_LIST_TEXT
    CHAINS = defs
    CHAIN_BY_SLUG = {c["slug"]: c for c in defs}
    CHAIN_LIST_TEXT = "・".join(c["name"] for c in defs)


def esc(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def safe_http_url(url) -> str:
    """外部URLを href に入れてよいか検証する。http(s):// で始まる文字列だけ返し、それ以外（javascript: / data: / 相対 / 空）は空文字。"""
    if not isinstance(url, str):
        return ""
    u = url.strip()
    return u if re.match(r"https?://", u, re.I) and not re.search(r"[\x00-\x20]", u) else ""


def has_asset(name: str) -> bool:
    return (DOCS / "assets" / name).is_file()


def chain_name(slug: str) -> str:
    return CHAIN_BY_SLUG.get(slug, {}).get("name", slug)


# ---------------------------------------------------------------------------
# データの読み込みと状態
# ---------------------------------------------------------------------------

def load_all_campaigns(data_dir: Path) -> list[dict]:
    """記録済みのキャンペーンを全部読む(chains/ に無いチェーンのデータは載せない)。"""
    items = []
    for chain in CHAIN_BY_SLUG:
        d = data_dir / "campaigns" / chain
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                items.append(json.loads(f.read_text(encoding="utf-8")))
            except json.JSONDecodeError as e:
                # 黙って飛ばすと、そのページ・検索・サイトマップから静かに消える。止めて気づけるようにする
                raise ValueError(f"キャンペーンJSONが読めません: {f} ({e})") from e
    return items


def d_of(s):
    try:
        return datetime.date.fromisoformat(s) if s else None
    except ValueError:
        return None


def state_of(item: dict, today: datetime.date) -> str:
    """表示上の状態: ended / upcoming / active。終了日を過ぎたものは、巡回が止まっていても終了として見せる。"""
    end, start = d_of(item.get("end_date")), d_of(item.get("start_date"))
    if item.get("status") == "ended" or (end and end < today):
        return "ended"
    if start and start > today:
        return "upcoming"
    return "active"


STATE_LABEL = {"active": "開催中", "upcoming": "開始前", "ended": "終了"}


def days_left(item: dict, today: datetime.date):
    end = d_of(item.get("end_date"))
    return (end - today).days if end else None


def item_url(item: dict) -> str:
    return f"campaigns/{item['chain']}-{item['id']}.html"


def _neg(s: str) -> str:
    # 新しい日付ほど先に並べるための反転キー(数字を 9 の補数に)
    return "".join(str(9 - int(ch)) if ch.isdigit() else ch for ch in s)


def sort_active(items: list[dict]) -> list[dict]:
    """終了が近い順。終了日の無いものは最後(開始・発見が新しい順)。"""
    return sorted(items, key=lambda it: (it.get("end_date") or "9999-12-31",
                                         "" if it.get("end_date") else _neg(it.get("start_date") or it.get("first_seen") or ""),
                                         it["title"]))


def ended_date(item: dict) -> str:
    return item.get("ended_on") or item.get("end_date") or item.get("last_seen") or ""


def short_date(d: datetime.date, ref: datetime.date) -> str:
    return f"{d.month}月{d.day}日" if d.year == ref.year else f"{d.year}年{d.month}月{d.day}日"


def period_short(item: dict, today: datetime.date) -> str:
    """カード用の短い期間。「12月1日〜12月28日」「12月28日まで」「12月1日から」。"""
    s, e = d_of(item.get("start_date")), d_of(item.get("end_date"))
    if s and e:
        return f"{short_date(s, today)}〜{short_date(e, today)}"
    if e:
        return f"{short_date(e, today)}まで"
    if s:
        return f"{short_date(s, today)}から"
    return "期間の公式発表なし"


def period_full(item: dict) -> str:
    s, e = d_of(item.get("start_date")), d_of(item.get("end_date"))
    if s and e:
        return f"{cc.jp_date(s)}〜{cc.jp_date(e)}"
    if e:
        return f"{cc.jp_date(e)}まで"
    if s:
        return f"{cc.jp_date(s)}から"
    return "公式発表が見当たりません"


def until_text(item: dict) -> str:
    """個別ページの「いつまで」行。終了日があれば日付、無ければ「公式発表が見当たりません」。"""
    e = d_of(item.get("end_date"))
    if e:
        return f"{cc.jp_date(e)}まで"
    return "公式発表が見当たりません"


def left_label(item: dict, today: datetime.date) -> str:
    n = days_left(item, today)
    if n is None or n < 0:
        return ""
    return "本日まで" if n == 0 else f"あと{n}日"


# ---------------------------------------------------------------------------
# CSS・広告・共通部品(ファミレスポチ由来)
# ---------------------------------------------------------------------------

CSS = """
:root {
  --bg: #faf7f4; --card: #ffffff; --text: #1f1a17; --muted: #6f655f;
  --accent: __ACCENT__; --line: #e7dfd8;
__CHAIN_VARS_LIGHT__
}
@media (prefers-color-scheme: dark) {
  :root { --bg: #17130f; --card: #221c17; --text: #efe8e2; --muted: #a79d95;
    --line: #38302a; --accent: #EF9A9A;
__CHAIN_VARS_DARK__ }
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body { background: var(--bg); color: var(--text);
  font-family: "Hiragino Sans", "Noto Sans JP", sans-serif; line-height: 1.6; }
a { color: inherit; }
header { padding: 24px 16px 12px; max-width: 980px; margin: 0 auto; }
header h1 a { text-decoration: none; font-size: 22px;
  display: inline-flex; align-items: center; gap: 8px; }
/* ロゴは文字とほぼ同じ高さに揃える(96px画像を縮小して表示。姉妹サイトと同じ) */
header h1 img { width: 44px; height: 44px; }
/* トップ以外ではサイト名をh1にしない(ページごとのh1は1つ)。見た目はh1のときと同じにする */
header .site-title { font-size: 2em; font-weight: 700; }
header .site-title a { text-decoration: none; font-size: 22px;
  display: inline-flex; align-items: center; gap: 8px; }
header .site-title img { width: 44px; height: 44px; }
header p { color: var(--muted); font-size: 13px; margin-top: 4px; }
nav.crumbs { font-size: 12px; color: var(--muted); margin-top: 8px; }
nav.crumbs a { text-decoration: none; color: var(--accent); }
.sites { margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap; align-items: baseline; }
.sites .lbl { font-size: 12px; color: var(--muted); }
.sites a { font-size: 12px; padding: 3px 10px; border-radius: 999px;
  border: 1px solid var(--line); background: var(--card); text-decoration: none; }
main { max-width: 980px; margin: 0 auto; padding: 8px 16px 48px; }
h2, h1.pt { font-size: 18px; padding-left: 10px; border-left: 4px solid var(--accent); margin: 24px 0 12px; }
.sort-bar { display: flex; gap: 8px; margin: 8px 0 16px; flex-wrap: wrap; align-items: center; }
.sort-bar select, .sort-bar input { font-size: 13px; padding: 5px 8px; border-radius: 6px;
  border: 1px solid var(--line); background: var(--card); color: var(--text); font-family: inherit; }
.chain-group h3 { font-size: 15px; margin: 18px 0 8px; padding-left: 8px; border-left: 4px solid var(--line); }
.regular-menu { margin-top: 28px; }
.regular-menu h2 { font-size: 17px; margin: 0 0 6px; }
.regular-menu .lead { color: var(--muted); font-size: 13px; margin-bottom: 4px; }
.regular-menu h3 { font-size: 15px; margin: 18px 0 8px; padding-left: 8px; border-left: 4px solid var(--line); }
.grid { display: grid; gap: 10px; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); }
.item { display: block; background: var(--card); border: 1px solid var(--line);
  border-radius: 10px; padding: 12px; text-decoration: none; }
.item:hover { border-color: var(--accent); }
.item .badge { display: inline-block; font-size: 10px; font-weight: 700; color: #fff;
  border-radius: 4px; padding: 1px 6px; margin-bottom: 6px; }
.item .st { display: inline-block; font-size: 10px; border-radius: 4px; padding: 0 6px; margin-left: 6px;
  border: 1px solid var(--line); color: var(--muted); }
.item .st-on { color: var(--accent); border-color: var(--accent); }
.item[data-state="ended"] { opacity: .82; }
.item .t { font-size: 14px; font-weight: 600; display: -webkit-box;
  -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; min-height: 2.6em; }
.item .price { margin-top: 6px; font-size: 13px; }
.item .meta { font-size: 11px; color: var(--muted); margin-top: 4px; }
.monthlist { display: flex; flex-direction: column; gap: 6px; margin-top: 12px; }
.monthlist a { text-decoration: none; padding: 10px 14px; background: var(--card);
  border: 1px solid var(--line); border-radius: 8px; font-size: 14px; }
.monthlist a:hover { border-color: var(--accent); }
.monthlist .n { color: var(--muted); font-size: 12px; margin-left: 8px; }
.chainlist { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 8px; }
.chainlist a { text-decoration: none; padding: 8px 16px; border-radius: 999px;
  border: 1px solid var(--line); background: var(--card); font-size: 13px; }
.detail { background: var(--card); border: 1px solid var(--line); border-radius: 12px;
  padding: 20px; margin-top: 12px; }
.detail h1 { font-size: 20px; margin-bottom: 8px; }
.chain-badge { display: inline-block; font-size: 11px; font-weight: 700; color: #fff;
  border-radius: 4px; padding: 2px 8px; }
.detail .price { font-size: 18px; font-weight: 700; margin: 8px 0; }
.detail .price small { font-size: 12px; font-weight: 400; color: var(--muted); }
.detail table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 13px; }
.detail table th, .detail table td { border-bottom: 1px solid var(--line); text-align: left;
  padding: 6px 4px; }
.detail table th { color: var(--muted); font-weight: 500; width: 40%; }
.detail .tablewrap { overflow-x: auto; }
.detail table.multi th, .detail table.multi td { width: auto; text-align: right; white-space: nowrap; }
.detail table.multi th:first-child { text-align: left; }
.detail table.pv { max-width: 320px; }
.detail table.facts { max-width: 420px; margin-bottom: 4px; }
.detail h3 { margin-top: 16px; font-size: 14px; }
/* 商品ページの節見出しはh2。以前のh3と同じ見た目にする */
.detail h2 { margin: 16px 0 0; font-size: 14px; padding: 0; border: 0; }
.detail h1 .sub { font-size: 13px; font-weight: 500; color: var(--muted); }
.detail ul.rel { list-style: none; margin-top: 6px; font-size: 13px; }
.detail ul.rel li { border-bottom: 1px solid var(--line); padding: 6px 4px; }
.detail ul.rel a { color: var(--accent); text-decoration: none; }
.detail ul.rel .m { color: var(--muted); font-size: 12px; margin-left: 8px; }
.detail details { margin-top: 10px; font-size: 13px; }
.detail details summary { cursor: pointer; color: var(--accent); }
.detail blockquote { border-left: 3px solid var(--accent); margin: 12px 0; padding: 8px 14px;
  color: var(--text); background: var(--bg); border-radius: 4px; font-size: 14px; }
.detail .source { font-size: 12px; color: var(--muted); margin-top: 4px; }
.detail .warn { font-size: 12px; color: var(--muted); margin-top: 2px; }
.detail .note { font-size: 12px; color: var(--muted); margin-top: 6px; }
.tags { display: flex; gap: 6px; flex-wrap: wrap; margin: 8px 0; }
.tags span { font-size: 11px; border: 1px solid var(--line); border-radius: 4px; padding: 1px 6px; }
.searchbox { margin: 16px 0; }
.searchbox input { width: 100%; font-size: 14px; padding: 10px 12px; border-radius: 8px;
  border: 1px solid var(--line); background: var(--card); color: var(--text); font-family: inherit; }
footer { max-width: 980px; margin: 0 auto; padding: 16px; color: var(--muted); font-size: 12px;
  border-top: 1px solid var(--line); }
.about { max-width: 980px; margin: 40px auto 0; padding: 20px 16px 0; border-top: 1px solid var(--line);
  color: var(--muted); font-size: 13px; line-height: 1.9; }
.about h2 { font-size: 14px; border-left-width: 3px; margin-bottom: 8px; color: var(--text); }
.about p { margin-top: 8px; }
.about a { color: var(--accent); }
.empty { color: var(--muted); font-size: 14px; padding: 12px 0; }
.item .review-badge { display: inline-block; margin-top: 4px; font-size: 10px; color: var(--accent);
  border: 1px solid var(--accent); border-radius: 4px; padding: 0 5px; }
.review-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: 10px; margin-top: 8px; }
.review-card { display: block; background: var(--card); border: 1px solid var(--line);
  border-radius: 10px; overflow: hidden; text-decoration: none; color: inherit; }
.review-card:hover { border-color: var(--accent); }
.review-card img { width: 100%; height: 110px; object-fit: cover; display: block; background: var(--line); }
.review-card .rc-body { padding: 8px 10px; }
.review-card .rc-t { font-size: 12.5px; font-weight: 600; display: -webkit-box;
  -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; line-height: 1.4; }
.review-card .rc-date { color: var(--muted); font-size: 11px; margin-top: 4px; }
.detail .review-grid { margin-top: 4px; }
@media (max-width: 480px) {
  .review-grid { grid-template-columns: repeat(2, 1fr); }
}
/* 手動のAdSense広告枠(Auto adsは使わない)。設定が空の間は何も出力しない。
   width:100%指定必須: グリッドやflexの中で幅が0に潰れるとAdSenseが配信に失敗する。
   overflow:hiddenは付けない。未充填だけ畳む */
.ad-slot { width: 100%; max-width: 960px; margin: 16px auto; background: var(--card);
  border: 1px solid var(--line); border-radius: 10px; padding: 12px; text-align: center; }
.ad-slot:has(ins[data-ad-status="unfilled"]) { display: none; }
/* カード一覧(.grid)の中に差し込まれる枠は、カード1枚ぶんのマス(列幅)を使う */
.grid > .ad-slot { max-width: none; margin: 0; }
/* 2026-11-18 カードのカテゴリアイコン（ドット絵32px）。元の32マスの倍数で出すと点がそろう */
.cat-icon { width: 48px; height: 48px; flex-shrink: 0; image-rendering: pixelated; }
.item:has(> .cat-icon) { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: 10px; align-items: start; }
.item-body { min-width: 0; }
.detail h1.with-icon { display: flex; align-items: center; gap: 12px; }
.detail h1.with-icon .h1-text { min-width: 0; }
@media (min-width: 700px) {
  .cat-icon { width: 64px; height: 64px; }
  .grid:has(.cat-icon) { grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); }
}
"""

EXTRA_CSS = """
.item .cat { display: inline-block; font-size: 10px; border-radius: 4px; padding: 0 6px; margin-left: 6px;
  border: 1px solid var(--line); color: var(--muted); }
.item .st-up { color: var(--muted); }
.item .left { color: var(--accent); font-weight: 700; }
.item .benefit { margin-top: 6px; font-size: 13px; min-height: 1.4em; }
.linkrow { margin: 10px 0; font-size: 13px; }
.linkrow a { color: var(--accent); }
.detail td a { color: var(--accent); }
"""


def build_css() -> str:
    accent = CONFIG.get("site_accent") or "#7A7015"
    accent_dark = CONFIG.get("site_accent_dark") or "#C0CA33"
    light = "\n".join(f"  --{c['slug']}: {c['color']};" for c in CHAINS)
    dark = "\n".join(f"    --{c['slug']}: {c.get('color_dark') or c['color']};" for c in CHAINS)
    per_chain = "".join(
        f'.chain-group[data-chain="{c["slug"]}"] h3 {{ border-color: var(--{c["slug"]}); }}\n'
        f'.item[data-chain="{c["slug"]}"] .badge {{ background: var(--{c["slug"]}); }}\n'
        for c in CHAINS)
    badge_dark = "@media (prefers-color-scheme: dark) { .item .badge, .chain-badge { color: #17130f; } }\n"
    css = (CSS.replace("__ACCENT__", accent).replace("__CHAIN_VARS_LIGHT__", light)
           .replace("__CHAIN_VARS_DARK__", dark))
    css = css.replace("--accent: #EF9A9A;", f"--accent: {accent_dark};")  # ダークモードのアクセント色
    return css + EXTRA_CSS + per_chain + badge_dark


ADS_EVERY = 12
ADS_MAX_PER_GRID = 3

def render_ad_slot() -> str:
    """手動設置のディスプレイ広告ユニット。

    adsense_client_id / adsense_ad_slot のどちらかが未設定なら何も出さない。
    HTMLに置くのは、ヘッダー下・個別ページの枠・カード一覧の中(render_grid が一定枚数ごとに差し込む)。
    push(読み込み)は枠ごとのインラインscriptではなく、ページ下部のAD_JS(syncAds)がまとめて行う。
    data-ad-formatはrectangle(autoだと縦長の広告が来る)
    """
    ad_slot = CONFIG.get("adsense_ad_slot", "")
    adsense_id = CONFIG.get("adsense_client_id", "")
    if not ad_slot or not adsense_id:
        return ""
    return f"""<div class="ad-slot">
<ins class="adsbygoogle"
     style="display:block"
     data-ad-client="{esc(adsense_id)}"
     data-ad-slot="{esc(ad_slot)}"
     data-ad-format="rectangle"
     data-full-width-responsive="true"></ins>
</div>"""


# 広告のpush(AdSenseへ読み込みを依頼する)をまとめて行う。広告が設定されているページだけに入る。
# 一度pushした<ins>は再利用できないので、印(dataset.pushed)を付けて二重pushを防ぐ。
# 隠れている枠は幅0で失敗し、あとで表示しても二度と入らないので、adsbygoogleクラスを
# 外してAdSenseの対象から除外しておく(次のsyncAdsで表示中なら戻してpushする)
AD_JS = """
<script>
function syncAds() {
  document.querySelectorAll("ins[data-ad-slot]").forEach(function (ins) {
    if (ins.dataset.pushed) return;
    if (ins.offsetParent === null) {
      ins.classList.remove("adsbygoogle");
      return;
    }
    ins.classList.add("adsbygoogle");
    ins.dataset.pushed = "1";
    (window.adsbygoogle = window.adsbygoogle || []).push({});
  });
}
syncAds();
</script>
"""


def updated_label(now=None) -> str:
    """トップの「最終更新: 2026年12月9日 07:37」(日本時間)。トップページだけに出す
    (全ページに入れると、毎日すべてのページのファイルが変わってしまう)。"""
    now = now or datetime.datetime.now(JST)
    return f"最終更新: {now.strftime('%Y年%m月%d日 %H:%M')}"


def disclosure_text() -> str:
    """広告・解析の開示文(実際に使っているものだけ書く)。広告あり版が基本。"""
    ads = bool(CONFIG.get("adsense_client_id"))
    ga = bool(CONFIG.get("ga_measurement_id"))
    if ads and ga:
        return "当サイトはGoogle AdSenseを掲載し、Googleアナリティクスを使っています。いずれもCookieを使うことがあります。"
    if ads:
        return "当サイトはGoogle AdSenseを掲載しています。Cookieを使うことがあります。"
    if ga:
        return "当サイトはアクセス解析（Googleアナリティクス）を使っています。Cookieを使うことがあります。"
    return ""


def page_shell(title: str, description: str, body: str, canonical: str, extra_head: str = "",
               header_ad: bool = False, header_note: str = "", is_top: bool = False) -> str:
    site_url_ = CONFIG.get("site_url", "")
    page_title = (f'{esc(title)}｜{esc(CONFIG["site_title"])}' if title != CONFIG["site_title"]
                  else esc(CONFIG.get("top_title") or title))

    ga_id = CONFIG.get("ga_measurement_id")
    ga_tag = ""
    if ga_id:  # 未発行(空)の間はタグを出さない
        ga_tag = (
            f'<script async src="https://www.googletagmanager.com/gtag/js?id={esc(ga_id)}"></script>\n'
            "<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}"
            f"gtag('js',new Date());gtag('config','{esc(ga_id)}');</script>"
        )

    adsense_id = CONFIG.get("adsense_client_id", "")
    adsense_tag = (
        '<script async src="https://pagead2.googlesyndication.com/pagead/js/'
        f'adsbygoogle.js?client={esc(adsense_id)}" crossorigin="anonymous"></script>'
        if adsense_id else ""
    )
    header_ad_html = render_ad_slot() if header_ad else ""
    ad_js = AD_JS if adsense_id and CONFIG.get("adsense_ad_slot") else ""

    # アイコンは未作成でよい(画像が置かれていなければ何も出さない)
    logo_img = '<img src="/assets/logo.png" alt="" width="44" height="44">' if has_asset("logo.png") else ""
    icon_tags = []
    if has_asset("favicon.png"):
        icon_tags.append('<link rel="icon" type="image/png" sizes="96x96" href="/assets/favicon.png">')
    if has_asset("apple-touch-icon.png"):
        icon_tags.append('<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png">')
    ogp_tags = []
    if has_asset("ogp.jpg"):
        ogp_tags = [
            f'<meta property="og:image" content="{esc(site_url_)}assets/ogp.jpg">',
            '<meta property="og:image:width" content="1200">',
            '<meta property="og:image:height" content="630">',
            '<meta name="twitter:card" content="summary_large_image">',
        ]

    related = CONFIG.get("related_sites") or []
    links = "\n".join(
        f'<a href="{esc(s["url"])}">{esc(s["name"])}'
        + (f'<span class="lbl"> {esc(s["desc"])}</span>' if s.get("desc") else "")
        + "</a>"
        for s in related
    )
    related_html = f'<nav class="sites"><span class="lbl">関連サイト</span>\n{links}\n</nav>' if related else ""
    disclosure = disclosure_text()
    disclosure_line = disclosure + "\n" if disclosure else ""

    site_name = f'<a href="/">{logo_img}{esc(CONFIG["site_title"])}</a>'
    site_head = f"<h1>{site_name}</h1>" if is_top else f'<div class="site-title">{site_name}</div>'

    out = f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{page_title}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(canonical)}">
{ga_tag}
{adsense_tag}
{chr(10).join(icon_tags)}
<meta property="og:type" content="website">
<meta property="og:title" content="{page_title}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{esc(canonical)}">
<meta property="og:site_name" content="{esc(CONFIG['site_title'])}">
<meta property="og:locale" content="ja_JP">
{chr(10).join(ogp_tags)}
<style>{build_css()}</style>
{extra_head}
</head>
<body>
<header>
{site_head}
<p>{esc(CONFIG["site_description"])}{(" ｜ " + esc(header_note)) if header_note else ""}</p>
</header>
{header_ad_html}
<main>
{body}
</main>
<footer>
掲載の期間・内容は取得した時点のものです。対象店舗・条件・終了日は変更されることがあります。最新の状況は各社公式サイトでご確認ください。
当サイトは{esc(CHAIN_LIST_TEXT)}{'各社' if len(CHAINS) > 1 else ''}とは関係のない非公式サイトです。
{disclosure_line}｜ <a href="/ending-soon/">まもなく終了</a> ｜ <a href="/upcoming/">近日開始</a> ｜ <a href="/ended/">終了したキャンペーン</a>
{related_html}
{SERIES_INDEX_HTML}
</footer>
{ad_js}
</body>
</html>
"""
    if adsense_id:
        # AdSenseダッシュボードではvignette(全画面)広告をサブドメイン単位で無効化できないため、
        # リンクごとにdata-google-vignette="false"を付ける
        out = re.sub(r'<a (?![^>]*data-google-vignette)', '<a data-google-vignette="false" ', out)
    return out


def breadcrumb_ld(crumbs: list[tuple[str, str]]) -> str:
    """BreadcrumbList の JSON-LD(script要素)。crumbs は (名前, 絶対URL) の並び。"""
    data = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": url}
            for i, (name, url) in enumerate(crumbs, 1)
        ],
    }
    return ('<script type="application/ld+json">'
            + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>")


def breadcrumb_nav(crumbs: list[tuple[str, str]]) -> str:
    """見えるパンくず（タイトルの下）。JSON-LD と同じ crumbs を渡し、末尾（現在のページ）はリンクにしない。
    href はサイト内パスにする（商品ページの既存の nav.crumbs と同じ書き方）。"""
    site_url = CONFIG.get("site_url", "")
    parts = []
    for name, url in crumbs[:-1]:
        href = url[len(site_url):] if site_url and url.startswith(site_url) else url
        parts.append(f'<a href="/{esc(href.lstrip("/"))}">{esc(name)}</a>')
    if crumbs:
        parts.append(f'<span aria-current="page">{esc(crumbs[-1][0])}</span>')
    return '<nav class="crumbs" aria-label="パンくずリスト">' + " &gt; ".join(parts) + "</nav>"


def link_html(label: str, url) -> str:
    url = safe_http_url(url)
    if not url:
        return esc(label)
    return f'<a href="{esc(url)}" target="_blank" rel="noopener">{esc(label)}</a>'


# ---------------------------------------------------------------------------
# カード・一覧
# ---------------------------------------------------------------------------

def render_card(item: dict, today: datetime.date, show_left: bool = False) -> str:
    st = state_of(item, today)
    st_cls = {"active": "st st-on", "upcoming": "st st-up", "ended": "st st-ended"}[st]
    left = left_label(item, today) if show_left and st == "active" else ""
    meta = esc(period_short(item, today)) + (f"・<span class=\"left\">{esc(left)}</span>" if left else "")
    benefit = f'<div class="benefit">{esc(item["benefit"])}</div>' if item.get("benefit") else '<div class="benefit"></div>'
    return f"""<a class="item" href="/{esc(item_url(item))}" data-chain="{esc(item['chain'])}" data-state="{st}">
  <div class="badge">{esc(chain_name(item['chain']))}</div><span class="{st_cls}">{STATE_LABEL[st]}</span><span class="cat">{esc(item['category'])}</span>
  <div class="t">{esc(item['title'])}</div>
  {benefit}
  <div class="meta">{meta}</div>
</a>"""


def render_grid(items: list, today: datetime.date, show_left: bool = False) -> str:
    """カードの並び。広告枠は ADS_EVERY 枚ごとに(1ページ ADS_MAX_PER_GRID 個まで)サーバー側で差し込む。"""
    parts, ads = [], 0
    for i, it in enumerate(items):
        if i and i % ADS_EVERY == 0 and ads < ADS_MAX_PER_GRID:
            slot = render_ad_slot()
            if slot:
                parts.append(slot)
                ads += 1
        parts.append(render_card(it, today, show_left))
    return '<div class="grid">\n' + "\n".join(parts) + "\n</div>"


def section(heading: str, items: list, today: datetime.date, show_left: bool = False, empty: str = "") -> str:
    if not items:
        return f"<h2>{esc(heading)}</h2>\n<p class='empty'>{esc(empty)}</p>" if empty else ""
    return f"<h2>{esc(heading)} ({len(items)}件)</h2>\n{render_grid(items, today, show_left)}"


def list_page(title: str, h1: str, description: str, canonical: str, crumbs, sections_html: str,
              lead: str = "") -> str:
    nav = breadcrumb_nav(crumbs)
    lead_html = f"<p class='empty'>{esc(lead)}</p>" if lead else ""
    body = f"<h1 class=\"pt\">{esc(h1)}</h1>\n{nav}\n{lead_html}\n{sections_html}"
    return page_shell(title, description, body, canonical, extra_head=breadcrumb_ld(crumbs), header_ad=True)


SEARCH_JS = """
<script>
(function () {
  var box = document.getElementById('search-input');
  var results = document.getElementById('search-results');
  if (!box || !results) return;
  var index = null;
  function esc(v) {
    return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function safeUrl(u) {
    u = String(u == null ? '' : u);
    return (/^(https?:\\/\\/|\\/)/.test(u) && u.indexOf('//') !== 0) ? u : '#';
  }
  box.addEventListener('input', function () {
    var q = box.value.trim();
    if (!q) { results.innerHTML = ''; return; }
    function render() {
      var lower = q.toLowerCase();
      var hits = index.filter(function (it) {
        return (it.n + ' ' + it.cn + ' ' + (it.b || '')).toLowerCase().indexOf(lower) !== -1;
      }).slice(0, 50);
      results.innerHTML = hits.map(function (it) {
        return '<a class="item" data-chain="' + esc(it.c) + '" href="' + esc(safeUrl(it.u)) + '">' +
          '<div class="badge">' + esc(it.cn) + '</div><div class="t">' + esc(it.n) +
          '</div><div class="benefit">' + esc(it.b || '') + '</div><div class="meta">' + esc(it.d || '') + (it.s === 'ended' ? '　終了' : '') + '</div></a>';
      }).join('');
    }
    if (index) { render(); return; }
    fetch('/search-index.json').then(function (r) { return r.json(); }).then(function (data) {
      index = data; render();
    });
  });
})();
</script>
"""


def build_search_index(items: list, today: datetime.date) -> list:
    return [
        {"n": it["title"], "u": "/" + item_url(it), "c": it["chain"], "cn": chain_name(it["chain"]),
         "b": it.get("benefit") or "", "d": period_short(it, today), "s": state_of(it, today)}
        for it in items
    ]


# ---------------------------------------------------------------------------
# 各ページ
# ---------------------------------------------------------------------------

def site_url() -> str:
    return CONFIG.get("site_url", "")


def top_crumbs(label: str, path: str) -> list:
    return [("トップ", site_url()), (label, site_url() + path)]


def ending_soon(items: list, today: datetime.date) -> list:
    n = int(CONFIG.get("ending_soon_days", 3))
    out = []
    for it in items:
        if state_of(it, today) != "active":
            continue
        left = days_left(it, today)
        if left is not None and 0 <= left <= n:
            out.append(it)
    return sort_active(out)


def new_items(items: list, today: datetime.date) -> list:
    n = int(CONFIG.get("new_days", 7))
    out = []
    for it in items:
        if state_of(it, today) != "active":  # 開始前は「近日開始」、終了は終了ページに出す
            continue
        fs = d_of(it.get("first_seen"))
        if fs and 0 <= (today - fs).days <= n:
            out.append(it)
    return sorted(out, key=lambda it: (it.get("first_seen") or "", it["title"]), reverse=True)


def nav_links(today: datetime.date, items: list) -> str:
    ending = len(ending_soon(items, today))
    upcoming = len([it for it in items if state_of(it, today) == "upcoming"])
    ended = len([it for it in items if state_of(it, today) == "ended"])
    chain_links = "\n".join(f'<a href="/chains/{c["slug"]}/">{esc(c["name"])}</a>' for c in CHAINS)
    cat_links = "\n".join(f'<a href="/categories/{cc.CATEGORY_SLUGS[c]}/">{esc(c)}</a>' for c in cc.CATEGORIES)
    cuts = (f'<a href="/ending-soon/">まもなく終了（{ending}件）</a>\n<a href="/upcoming/">近日開始（{upcoming}件）</a>\n'
            f'<a href="/ended/">終了したキャンペーン（{ended}件）</a>')
    return (f'<div class="chainlist">\n{chain_links}\n</div>\n<div class="chainlist">\n{cat_links}\n</div>\n'
            f'<div class="chainlist">\n{cuts}\n</div>')


def render_search_box() -> str:
    return """<div class="searchbox"><input id="search-input" type="search"
placeholder="キャンペーン名・チェーン名で検索（例: クーポン、ポイント、吉野家）"></div>
<div class="grid" id="search-results"></div>"""


def render_about() -> str:
    about = CONFIG.get("about") or []
    if not about:
        return ""
    paras = "\n".join(f"<p>{esc(x)}</p>" for x in about)
    return f'<section class="about"><h2>{esc(CONFIG["site_title"])}について</h2>\n{paras}\n</section>'


def render_top(items: list, today: datetime.date, now=None) -> str:
    active = sort_active([it for it in items if state_of(it, today) == "active"])
    soon = ending_soon(items, today)
    fresh = new_items(items, today)
    parts = [nav_links(today, items), "<h2>キャンペーンを検索</h2>", render_search_box(), SEARCH_JS]
    if soon:
        parts.append(section("まもなく終了（3日以内）", soon[:6], today, show_left=True))
    if fresh:
        parts.append(section("新着のキャンペーン", fresh[:6], today))
    parts.append(section("開催中のキャンペーン（終了が近い順）", active, today, show_left=True,
                         empty="開催中のキャンペーンはまだ記録がありません。"))
    parts.append(render_about())
    site_name_ld = json.dumps({"@context": "https://schema.org", "@type": "WebSite", "name": CONFIG["site_title"],
                               "alternateName": ["Campaign Pochi"], "url": site_url()}, ensure_ascii=False)
    return page_shell(CONFIG["site_title"], CONFIG["site_description"], "\n".join(p for p in parts if p),
                      site_url(), extra_head=f'<script type="application/ld+json">{site_name_ld}</script>',
                      header_ad=True, header_note=updated_label(now), is_top=True)


def chain_seo(chain: dict, active: list) -> tuple:
    name = chain["name"]
    title = f"{name}の開催中キャンペーン一覧"
    if not active:
        return title, f"{name}の開催中キャンペーンの一覧。現在、開催中として記録しているキャンペーンはありません。"
    soonest = next((it for it in active if it.get("end_date")), None)
    tail = f"「{soonest['title']}」は{cc.jp_date(d_of(soonest['end_date']))}まで。" if soonest else ""
    return title, (f"{name}で開催中のキャンペーン{len(active)}件を、終了日が近い順に掲載。"
                   f"値引き・クーポン・ポイント・抽選・プレゼントの期間（いつまで）がひと目でわかります。{tail}")


def render_chain_page(chain: dict, items: list, today: datetime.date) -> str:
    mine = [it for it in items if it["chain"] == chain["slug"]]
    active = sort_active([it for it in mine if state_of(it, today) == "active"])
    upcoming = sorted([it for it in mine if state_of(it, today) == "upcoming"], key=lambda it: it.get("start_date") or "")
    ended = sorted([it for it in mine if state_of(it, today) == "ended"], key=ended_date, reverse=True)
    title, desc = chain_seo(chain, active)
    url = f"{site_url()}chains/{chain['slug']}/"
    crumbs = [("トップ", site_url()), (chain["name"], url)]
    official = chain.get("official_url") or chain.get("base_url")
    link = (f"<p class='linkrow'>{esc(chain.get('source_label') or chain['name'] + '公式サイト')}："
            f"{link_html('キャンペーン一覧（公式）', official)}</p>") if official else ""
    secs = [link,
            section(f"{chain['name']}の開催中のキャンペーン", active, today, show_left=True,
                    empty="現在、開催中として記録しているキャンペーンはありません。"),
            section("近日開始", upcoming, today), section("終了したキャンペーン", ended, today)]
    return list_page(title, title, desc, url, crumbs, "\n".join(s for s in secs if s))


def render_chains_top(items: list, today: datetime.date) -> str:
    rows = []
    for c in CHAINS:
        n = len([it for it in items if it["chain"] == c["slug"] and state_of(it, today) == "active"])
        rows.append(f'<a href="/chains/{c["slug"]}/">{esc(c["name"])}の開催中キャンペーン<span class="n">{n}件</span></a>')
    crumbs = top_crumbs("チェーン一覧", "chains/")
    body = (f'<h1 class="pt">チェーン一覧</h1>{breadcrumb_nav(crumbs)}<div class="monthlist">\n' + "\n".join(rows) + "</div>")
    return page_shell("チェーン一覧", f"{CHAIN_LIST_TEXT}のキャンペーンをチェーン別に記録しています。", body,
                      site_url() + "chains/", extra_head=breadcrumb_ld(crumbs))


def render_category_page(category: str, items: list, today: datetime.date) -> str:
    slug = cc.CATEGORY_SLUGS[category]
    mine = [it for it in items if it["category"] == category]
    active = sort_active([it for it in mine if state_of(it, today) == "active"])
    upcoming = sorted([it for it in mine if state_of(it, today) == "upcoming"], key=lambda it: it.get("start_date") or "")
    title = f"{category}のキャンペーン一覧"
    desc = (f"{CHAIN_LIST_TEXT}で開催中の「{category}」のキャンペーン{len(active)}件を、終了日が近い順に掲載。いつまで開催か期間つきで記録しています。"
            if active else f"{category}のキャンペーンの一覧。現在、開催中として記録しているものはありません。")
    url = f"{site_url()}categories/{slug}/"
    crumbs = [("トップ", site_url()), ("カテゴリ", site_url() + "categories/"), (category, url)]
    secs = [section(f"開催中の{category}", active, today, show_left=True, empty="現在、開催中として記録しているものはありません。"),
            section("近日開始", upcoming, today)]
    return list_page(title, title, desc, url, crumbs, "\n".join(s for s in secs if s))


def render_categories_top(items: list, today: datetime.date) -> str:
    rows = []
    for cat in cc.CATEGORIES:
        n = len([it for it in items if it["category"] == cat and state_of(it, today) == "active"])
        rows.append(f'<a href="/categories/{cc.CATEGORY_SLUGS[cat]}/">{esc(cat)}<span class="n">開催中{n}件</span></a>')
    crumbs = top_crumbs("カテゴリ", "categories/")
    body = f'<h1 class="pt">カテゴリ別のキャンペーン</h1>{breadcrumb_nav(crumbs)}<div class="monthlist">\n' + "\n".join(rows) + "</div>"
    return page_shell("カテゴリ別のキャンペーン", "値引き・クーポン・ポイント・抽選・プレゼント・福袋のカテゴリ別に、開催中のキャンペーンを記録しています。",
                      body, site_url() + "categories/", extra_head=breadcrumb_ld(crumbs))


def render_ending_soon(items: list, today: datetime.date) -> str:
    n = int(CONFIG.get("ending_soon_days", 3))
    soon = ending_soon(items, today)
    title = f"まもなく終了のキャンペーン（{n}日以内）"
    desc = (f"{CHAIN_LIST_TEXT}のキャンペーンのうち、{n}日以内に終了するものを終了日順に掲載。" if soon
            else f"{n}日以内に終了するキャンペーンの一覧。現在、該当するものはありません。")
    return list_page(title, title, desc, site_url() + "ending-soon/", top_crumbs("まもなく終了", "ending-soon/"),
                     section("まもなく終了", soon, today, show_left=True, empty=f"{n}日以内に終了するキャンペーンはありません。"))


def render_upcoming(items: list, today: datetime.date) -> str:
    up = sorted([it for it in items if state_of(it, today) == "upcoming"], key=lambda it: (it.get("start_date") or "", it["title"]))
    title = "近日開始のキャンペーン"
    desc = "これから始まるキャンペーンを開始日順に掲載。" if up else "これから始まるキャンペーンの一覧。現在、該当するものはありません。"
    return list_page(title, title, desc, site_url() + "upcoming/", top_crumbs("近日開始", "upcoming/"),
                     section("近日開始", up, today, empty="近日開始として記録しているキャンペーンはありません。"))


def render_ended(items: list, today: datetime.date) -> str:
    ended = sorted([it for it in items if state_of(it, today) == "ended"], key=ended_date, reverse=True)
    title = "終了したキャンペーン一覧"
    desc = (f"終了した{CHAIN_LIST_TEXT}のキャンペーンを、終了日の新しい順に掲載。"
            "終了日が公式に無いものは、公式の一覧から消えたことを確認した日を終了の目安にしています。")
    lead = "終了日が公式に載っていないものは、公式サイトの一覧から消えたことを確認した日で終了と判断しています。"
    return list_page(title, title, desc, site_url() + "ended/", top_crumbs("終了したキャンペーン", "ended/"),
                     section("終了したキャンペーン", ended, today, empty="まだ終了したキャンペーンはありません。"), lead=lead)


def item_seo_title(item: dict) -> str:
    name = chain_name(item["chain"])
    base = f"{item['title']}はいつまで？"
    return base if name in item["title"] else f"{base}（{name}）"


def item_seo_description(item: dict, today: datetime.date) -> str:
    name = chain_name(item["chain"])
    st = state_of(item, today)
    bits = [f"{name}の{item['category']}「{item['title']}」の開催期間。"]
    if item.get("end_date"):
        bits.append(f"{cc.jp_date(d_of(item['end_date']))}まで" + ("（終了しました）。" if st == "ended" else "。"))
    else:
        bits.append("終了日は公式発表が見当たりません。" + ("公式の一覧から消えたため終了と判断しています。" if st == "ended" else ""))
    if item.get("benefit"):
        bits.append(f"特典：{item['benefit']}。")
    return "".join(bits)


def render_facts(item: dict, today: datetime.date) -> str:
    st = state_of(item, today)
    chain = CHAIN_BY_SLUG.get(item["chain"], {})
    rows = [("チェーン", chain_name(item["chain"]))]
    if item.get("brands"):
        rows.append(("対象ブランド", "・".join(item["brands"])))
    rows.append(("カテゴリ", item["category"]))
    rows.append(("状態", STATE_LABEL[st]))
    rows.append(("期間", period_full(item)))
    until = until_text(item)
    if st == "ended" and not item.get("end_date") and d_of(item.get("ended_on")):
        until += f"（{cc.jp_date(d_of(item['ended_on']))}に公式サイトの一覧から消えたことを確認）"
    rows.append(("いつまで", until))
    if item.get("benefit"):
        rows.append(("特典", item["benefit"]))
    if item.get("conditions_note"):
        rows.append(("対象条件の要点", item["conditions_note"]))
    trs = "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in rows)
    trs += f"<tr><th>公式ページ</th><td>{link_html('公式ページで詳細・条件を見る', item.get('official_url'))}</td></tr>"
    src = item.get("source_url")
    if src and src != item.get("official_url"):
        label = chain.get("source_label") or f"{chain_name(item['chain'])}公式サイト"
        if re.match(r"https?://(www\.)?prtimes\.jp/", src):   # 期間の補足で公式リリースを出典にしたとき
            label = f"{chain_name(item['chain'])}の公式プレスリリース（PR TIMES）"
        trs +=f"<tr><th>出典</th><td>{link_html(label, src)}</td></tr>"
    fs = d_of(item.get("first_seen"))
    if fs:
        trs += f"<tr><th>記録を始めた日</th><td>{esc(cc.jp_date(fs, False))}</td></tr>"
    return f"<table class='facts'>{trs}</table>"


def render_history(item: dict) -> str:
    notes = []
    labels = {"start_date": "開始日", "end_date": "終了日"}
    for h in item.get("history") or []:
        f, t, when = d_of(h.get("from")), d_of(h.get("to")), d_of(h.get("date"))
        if h.get("field") in labels and f and t and when:
            notes.append(f"<p class='note'>{esc(cc.jp_date(when, False))}に、公式の{labels[h['field']]}が"
                         f"{esc(cc.jp_date(f, False))}から{esc(cc.jp_date(t, False))}に変わっていました。</p>")
    return "\n".join(notes)


def render_item_page(item: dict, today: datetime.date) -> str:
    name = chain_name(item["chain"])
    st = state_of(item, today)
    tags = f"<div class='tags'><span>{esc(item['category'])}</span><span>{esc(STATE_LABEL[st])}</span></div>"
    chain_url = f"{site_url()}chains/{item['chain']}/"
    canonical = site_url() + item_url(item)
    hist = render_history(item)
    notes_html = f"<h2>補足</h2>\n{hist}" if hist else ""
    body = f"""<nav class="crumbs"><a href="/">トップ</a> &gt; <a href="/chains/{esc(item['chain'])}/">{esc(name)}</a></nav>
<div class="detail">
<div class="chain-badge" style="background:var(--{esc(item['chain'])})">{esc(name)}</div>
<h1>{esc(item['title'])}</h1>
{tags}
{render_facts(item, today)}
<p class="note">キャンペーンの条件・対象店舗・応募方法などの詳細は、公式ページでご確認ください。</p>
{render_ad_slot()}
{notes_html}
<p class="linkrow"><a href="/chains/{esc(item['chain'])}/">{esc(name)}の開催中キャンペーン一覧を見る</a></p>
</div>"""
    ld = breadcrumb_ld([("トップ", site_url()), (name, chain_url), (item["title"], canonical)])
    return page_shell(item_seo_title(item), item_seo_description(item, today), body, canonical, extra_head=ld, header_ad=True)


# ---------------------------------------------------------------------------
# robots・sitemap・feed
# ---------------------------------------------------------------------------

# AIの学習データ集め専用のクローラーは断る。商品説明は各社公式サイトからの引用なので、
# 引用元への配慮として学習用にまとめて持っていかれるのは避ける。
# 検索やAI検索の表示に使うクローラー(Googlebot, Bingbot, OAI-SearchBot, ChatGPT-User,
# PerplexityBot 等)は集客の入口なので止めない。
AI_TRAINING_BOTS = [
    "GPTBot", "CCBot", "Google-Extended", "Applebot-Extended", "anthropic-ai",
    "ClaudeBot", "Bytespider", "meta-externalagent", "cohere-training-data-crawler",
    "Diffbot", "Omgilibot",
]


def generate_robots() -> str:
    lines = [f"User-agent: {bot}" for bot in AI_TRAINING_BOTS]
    lines += ["Disallow: /", "", "User-agent: *", "Allow: /", "",
              f"Sitemap: {CONFIG.get('site_url', '')}sitemap.xml", ""]
    return "\n".join(lines)


def latest_change_date(item: dict):
    """個別ページの lastmod。内容が実際に変わった日(毎日変わる last_seen は使わない)。"""
    cands = [item.get("first_seen"), item.get("ended_on") if item.get("status") == "ended" else None]
    cands += [h.get("date") for h in item.get("history") or []]
    cands = [c for c in cands if c and re.match(r"^\d{4}-\d{2}-\d{2}$", c)]
    return max(cands) if cands else None


def max_lastmod(items: list):
    ds = [d for d in (latest_change_date(it) for it in items) if d]
    return max(ds) if ds else None


def generate_sitemap(items: list) -> str:
    base = site_url()
    urls = [
        (base, max_lastmod(items)), (base + "chains/", max_lastmod(items)), (base + "categories/", max_lastmod(items)),
        (base + "ending-soon/", None), (base + "upcoming/", None),
        (base + "ended/", max_lastmod([it for it in items if it.get("status") == "ended"])),
    ]
    for c in CHAINS:
        urls.append((f"{base}chains/{c['slug']}/", max_lastmod([it for it in items if it["chain"] == c["slug"]])))
    for cat in cc.CATEGORIES:
        urls.append((f"{base}categories/{cc.CATEGORY_SLUGS[cat]}/", max_lastmod([it for it in items if it["category"] == cat])))
    for it in items:
        urls.append((base + item_url(it), latest_change_date(it)))
    body = "\n".join(f"<url><loc>{esc(u)}</loc>" + (f"<lastmod>{d}</lastmod>" if d else "") + "</url>" for u, d in urls)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{body}
</urlset>
"""


def generate_feed(items: list, today: datetime.date, now=None) -> dict:
    """ポチフル連携用の feed.json(ポチフルの feed 仕様 v1)。新しく見つけた(first_seen が直近 feed_days 日以内の)
    開催中・開始前のキャンペーンを、新しい順に最大 feed_max_items 件。画像は無し(brand にチェーン名)。"""
    now = now or datetime.datetime.now(JST)
    days = int(CONFIG.get("feed_days", 3))
    out = []
    for it in items:
        if state_of(it, today) == "ended":
            continue
        fs = d_of(it.get("first_seen"))
        if not fs or not 0 <= (today - fs).days <= days:
            continue
        note_bits = []
        e = d_of(it.get("end_date"))
        if e:
            note_bits.append(f"{e.month}/{e.day}まで")
        if it.get("benefit"):
            note_bits.append(it["benefit"])
        out.append((it["first_seen"], it["chain"], {
            "id": f"campaign:{it['chain']}-{it['id']}",
            "title": it["title"],
            "url": site_url() + item_url(it),
            "date": it["first_seen"],
            "note": " ".join(note_bits) or it["category"],
            "brand": chain_name(it["chain"]),
            "source": "campaign",
            "source_name": CONFIG["site_title"],
            "icon": None,
        }))
    out.sort(key=lambda t: (t[0], t[1], t[2]["id"]), reverse=True)
    return {
        "version": 1, "site": "campaign", "site_name": CONFIG["site_title"], "site_url": site_url(),
        "generated": now.isoformat(timespec="seconds"),
        "items": [t[2] for t in out[:int(CONFIG.get("feed_max_items", 20))]],
    }


# ---------------------------------------------------------------------------
# 書き出し
# ---------------------------------------------------------------------------

def write(path: Path, text: str) -> None:
    atomic_write_text(path, text)


def generate(data_dir: Path, docs_dir: Path, today: datetime.date, now=None) -> dict:
    global DOCS
    DOCS = Path(docs_dir)
    items = load_all_campaigns(Path(data_dir))
    DOCS.mkdir(parents=True, exist_ok=True)

    write(DOCS / "index.html", render_top(items, today, now))
    write(DOCS / "chains" / "index.html", render_chains_top(items, today))
    for c in CHAINS:
        write(DOCS / "chains" / c["slug"] / "index.html", render_chain_page(c, items, today))
    write(DOCS / "categories" / "index.html", render_categories_top(items, today))
    for cat in cc.CATEGORIES:
        write(DOCS / "categories" / cc.CATEGORY_SLUGS[cat] / "index.html", render_category_page(cat, items, today))
    write(DOCS / "ending-soon" / "index.html", render_ending_soon(items, today))
    write(DOCS / "upcoming" / "index.html", render_upcoming(items, today))
    write(DOCS / "ended" / "index.html", render_ended(items, today))

    (DOCS / "campaigns").mkdir(parents=True, exist_ok=True)
    for it in items:
        write(DOCS / item_url(it), render_item_page(it, today))
    valid = {(DOCS / item_url(it)).name for it in items}
    stale = 0
    for f in (DOCS / "campaigns").glob("*.html"):
        if f.name not in valid:
            f.unlink()
            stale += 1

    write(DOCS / "search-index.json", json.dumps(build_search_index(items, today), ensure_ascii=False))
    write(DOCS / "sitemap.xml", generate_sitemap(items))
    write(DOCS / "robots.txt", generate_robots())
    write(DOCS / "feed.json", json.dumps(generate_feed(items, today, now), ensure_ascii=False, indent=1) + "\n")
    write(DOCS / "CNAME", site_url().replace("https://", "").strip("/") + "\n")
    write(DOCS / ".nojekyll", "")
    return {"items": len(items), "stale_removed": stale}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="キャンペーンポチの静的サイト生成")
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--docs-dir", default=str(ROOT / "docs"))
    ap.add_argument("--today", help="今日の日付(YYYY-MM-DD。テスト・ローカル確認用)")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    set_chains([dict(m.CHAIN) for m in load_chains()])
    today = datetime.date.fromisoformat(args.today) if args.today else datetime.datetime.now(JST).date()
    r = generate(Path(args.data_dir), Path(args.docs_dir), today)
    print(f"generated: {r['items']} campaign pages, {len(CHAINS)} chain pages, {len(cc.CATEGORIES)} category pages, "
          "sitemap.xml, search-index.json, feed.json"
          + (f" / removed {r['stale_removed']} stale pages" if r["stale_removed"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
