"""テスト共通: 偽のチェーン・一時データ・日付つきの巡回ヘルパー。ネットワークは使わない。"""

from __future__ import annotations

import datetime
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import crawl  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


def d(s: str) -> datetime.date:
    return datetime.date.fromisoformat(s)


class TempStore:
    """一時ディレクトリの data/ を持つ with ブロック。"""

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = crawl.Store(Path(self.tmp.name) / "data")
        return self.store

    def __exit__(self, *a):
        self.tmp.cleanup()


def fake_chain(slug: str = "fake", **chain_over) -> types.ModuleType:
    """crawl() が mod.items(CrawlResult用のdictのリスト)・mod.complete・mod.error を返す偽のチェーン。"""
    from campaign_common import CrawlResult
    mod = types.ModuleType(f"chains.{slug}")
    mod.CHAIN = {"slug": slug, "name": "テスト店", "base_url": "https://example.test", "color": "#112233",
                 "color_dark": "#DDEEFF", "max_requests_per_run": 5, **chain_over}
    mod.items = []
    mod.complete = True
    mod.error = None

    def _crawl(getter, today):
        if mod.error:
            raise mod.error
        return CrawlResult(complete=mod.complete, campaigns=list(mod.items))
    mod.crawl = _crawl
    return mod


def camp(cid: str, title: str = "テストクーポン配信", start=None, end=None, **over) -> dict:
    return {"id": cid, "title": title, "category": over.pop("category", "クーポン"), "start_date": start,
            "end_date": end, "official_url": f"https://example.test/c/{cid}/", **over}


def run_day(store, mod, day: str, stats=None) -> dict:
    """指定の日付で1チェーンを1回巡回する(pending・_health も保存する)。stats を返す。"""
    pending = crawl.load_json(store.pending_path, {})
    stats = {} if stats is None else stats
    crawl.run_chain(store, mod, lambda url: "", d(day), pending, stats)
    crawl.update_health(pending, stats, day)
    crawl.save_json(store.pending_path, pending, sort_keys=True)
    return stats[mod.CHAIN["slug"]]


def rec(store, chain: str, cid: str) -> dict:
    return store.load(chain, cid)
