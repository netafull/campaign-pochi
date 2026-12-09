#!/usr/bin/env python3
"""scripts/chains/<slug>.py を自動で読み込んでチェーン一覧を作る(プラグイン方式)。

チェーンを増やすときは chains/ にファイルを1つ足すだけで、このファイルや config.json は編集しない。
各モジュールが持つべきもの(詳しくは ADDING_A_CHAIN.md):
  CHAIN : dict  slug(ファイル名と一致)・name・base_url・color・color_dark・max_requests_per_run ほか
  crawl(getter, today) -> CrawlResult   (known を受け取りたければ第3引数 known を足す)
任意: FIXTURE_MAP(オフライン実行用の {URL: fixtures内のファイル名})
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path
from types import ModuleType

SCRIPTS = Path(__file__).resolve().parent
CHAINS_DIR = SCRIPTS / "chains"
SLUG_RE = re.compile(r"^[a-z][a-z0-9]{1,30}$")
REQUIRED = ("slug", "name", "base_url", "color", "color_dark", "max_requests_per_run")
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def validate_chain_module(mod: ModuleType, filename_slug: str) -> None:
    chain = getattr(mod, "CHAIN", None)
    if not isinstance(chain, dict):
        raise ValueError(f"chains/{filename_slug}.py: CHAIN(dict)がありません")
    missing = [k for k in REQUIRED if chain.get(k) in (None, "")]
    if missing:
        raise ValueError(f"chains/{filename_slug}.py: CHAIN に不足があります: {missing}")
    if chain["slug"] != filename_slug:
        raise ValueError(f"chains/{filename_slug}.py: CHAIN['slug']({chain['slug']})がファイル名と違います")
    if not SLUG_RE.match(chain["slug"]):
        raise ValueError(f"chains/{filename_slug}.py: slug は英小文字で始まる英数字だけ(2〜31字)にしてください")
    for k in ("color", "color_dark"):
        if not HEX_RE.match(str(chain[k])):
            raise ValueError(f"chains/{filename_slug}.py: {k} は #RRGGBB 形式にしてください")
    if not str(chain["base_url"]).startswith("https://"):
        raise ValueError(f"chains/{filename_slug}.py: base_url は https:// で始めてください")
    if int(chain["max_requests_per_run"]) < 1:
        raise ValueError(f"chains/{filename_slug}.py: max_requests_per_run は1以上にしてください")
    if not callable(getattr(mod, "crawl", None)):
        raise ValueError(f"chains/{filename_slug}.py: crawl(getter, today) がありません")


def load_chains(only: list[str] | None = None) -> list[ModuleType]:
    """chains/*.py(先頭が _ のものは除く)を読み込み、CHAIN['order'](既定100)→slug 順で返す。
    壊れたモジュールは黙って飛ばさず例外にする(気づかないまま巡回から消えるのを防ぐ)。"""
    mods = []
    for f in sorted(CHAINS_DIR.glob("*.py")):
        if f.stem.startswith("_"):
            continue
        if only is not None and f.stem not in only:
            continue
        mod = importlib.import_module(f"chains.{f.stem}")
        validate_chain_module(mod, f.stem)
        mods.append(mod)
    mods.sort(key=lambda m: (int(m.CHAIN.get("order", 100)), m.CHAIN["slug"]))
    return mods


def chain_defs(mods: list[ModuleType] | None = None) -> list[dict]:
    return [dict(m.CHAIN) for m in (mods if mods is not None else load_chains())]
