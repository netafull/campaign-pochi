# チェーンの足し方

チェーンの追加は **`scripts/chains/<slug>.py` を1つ足すだけ**。エンジン（`crawl.py`）とサイト生成（`generate_site.py`）が `chains/` を自動で読み込むので、登録用の共通ファイル・`config.json` は編集しない。複数の担当が並行して別々のチェーンを足しても衝突しない。

## 1. 準備（先に読む）

1. `AGENTS.md`（禁止ホスト・事実だけ・上限と間隔・偽装UA禁止）と、手本の `scripts/chains/yoshinoya.py`。
2. 公式サイトのキャンペーン一覧を**1回だけ**取得して `tests/fixtures/<slug>-<ページ名>.html` に保存する（`curl -A 'CampaignPochi/1.0 (+https://campaign.netaful.jp/)'`。同じホストへ3秒以上あける。詳細ページも必要なものを1〜2件だけ）。403・429・チャレンジ画面が出たら回避せず止めて報告する。
3. 以後のパーサ開発は、保存したコピーだけで行う。

## 2. `scripts/chains/<slug>.py` に書くもの

```python
from campaign_common import CrawlResult, ...   # 共通部品は campaign_common だけを import する

CHAIN = {
    "slug": "yoshinoya",            # 必須。ファイル名と一致、英小文字で始まる英数字（2〜31字）
    "name": "吉野家",                # 必須。表示名
    "base_url": "https://www.yoshinoya.com",   # 必須。https で始める
    "color": "#B85C00",             # 必須。バッジ色（ライト）。白文字で読める濃さ(コントラスト4.5以上)。他チェーン・サイトのアクセント紫と被らない色
    "color_dark": "#FFA726",        # 必須。ダークモード用の明るい色(文字色 #17130f で読める)
    "max_requests_per_run": 10,     # 必須。1回の実行で使える最大リクエスト数（robots.txt 1回を含む）。小さく
    "official_url": "https://www.yoshinoya.com/campaign/",  # 任意。チェーン別ページの「公式の一覧」リンク
    "source_label": "吉野家公式サイト",   # 任意。個別ページの「出典」表記
    "order": 30,                    # 任意。表示順（小さいほど先。既定100、同順位は slug 順）。他チェーンと重ねない
    "request_interval_seconds": 3,  # 任意。3秒未満にしても3秒に引き上げられる
    "new_burst_min": 8,             # 任意。歯止め(新規が一度にこの件数を超えたら保留)の下限。件数が多いチェーンだけ上げる
}

FIXTURE_MAP = {"https://www.yoshinoya.com/campaign/": "yoshinoya-campaign.html"}  # 任意。--offline 用 {URL: fixtures内のファイル名}

def crawl(getter, today):   # today は datetime.date（日本時間）
    html = getter(url)       # 取得は必ず getter(url) 経由（上限・3秒間隔・robots.txt はエンジンが処理）
    ...
    return CrawlResult(complete=True, campaigns=[...], excluded=[...])
```

### `crawl(getter, today) -> CrawlResult`
- `getter(url) -> str`: 上限・間隔・robots.txt はエンジンが管理する。robots.txt で禁止されたURLは `RobotsDisallowedError` になり、そのチェーンはその日「一覧取得失敗」扱い（終了判定をしない）。自分で `urllib` などを使わない。`BlockedError`（403・429・チャレンジ）は**捕まえずにそのまま投げる**（エンジンが止めて通知する）。ただし robots.txt だけは、401・403・404 などの4xx（429を除く）をエンジンが「robots.txt 無し＝全許可」として扱う（RFC 9309。ココスが該当）。404 だけは `fetch.NotFoundError` を捕まえてよい。
- `complete`: **一覧が完全に取れたか**。ページ送りの途中で失敗した・詳細が取れず期間が不明な項目があった・一部の一覧をスキップした、のどれかなら `False`。`False` の日は、そのチェーンの終了判定を一切しない（取れた分の新規は記録される）。迷ったら `False`。
- `campaigns`: キャンペーンの dict のリスト。
- `excluded`: 記録しなかった項目 `[{"title": ..., "reason": ...}]`（実行ログ・レポート用。保存はしない）。
- 例外: 構造が想定と違うときは `ValueError` を投げる（そのチェーンだけエラー扱いで他に波及しない）。一覧が正当に0件なら空リスト。
- 詳細ページを取る場合に、すでに記録済みの項目の再取得を省きたければ、`def crawl(getter, today, known)` と第3引数を受け取る（`known` は `{id: 記録済みのレコード}`。受け取らなくてもよい）。

### キャンペーン dict の項目
| 項目 | 必須 | 中身 |
|---|---|---|
| `id` | ○ | チェーン内で一意な公式側の識別子。英数字と `. _ -` のみ（100字まで）。公式URLの末尾のslugなど。**変わらない値**を選ぶ（変わると別のキャンペーンになる） |
| `title` | ○ | 公式のキャンペーン名（200字まで） |
| `official_url` | ○ | 公式の詳細ページ（http/https） |
| `category` |  | 値引き／クーポン／ポイント／抽選・プレゼント／福袋／その他。省略すると `infer_category(title)` で推定。チェーン側で上書きしてよい |
| `start_date` / `end_date` |  | `YYYY-MM-DD` の文字列か `datetime.date`。公式に無ければ `None`（`end_date` が無いものは「一覧から消えた状態が別々の日に2回」で終了判定される） |
| `benefit` |  | 特典の骨格（「100円引き」「最大5%戻ってくる」など、事実だけ短く）。`extract_benefit(title)` が使える |
| `conditions_note` |  | 対象条件の要点（「公式アプリ限定」など）。`extract_conditions(title)` が使える |
| `source_url` |  | 裏取りに使った出典。省略すると `official_url` |
| `brands` |  | 対象ブランド名のリスト（すかいらーく用。例 `["ガスト", "バーミヤン"]`） |

これ以外の項目（説明文・画像・応募手順など）を入れても `normalize_campaign` が捨てる。**説明文・画像・応募手順・注意事項の全文は、パーサでも読み取らない**。

### 共通部品（`campaign_common`）
- 日付: `parse_period(text, today) -> (開始日, 終了日)`（「2026年12月1日～12月28日」「12月8日（火） ～ 12月21日（月）」「2026年12月2日(水) 10:00 ～ 2026年12月25日(金) 10:59」「12月28日まで」など。年の省略は今日に一番近い年で推定。読めなければ `None`）、`parse_date`、`iso`。
- カテゴリ: `infer_category(title, body="")`、`MEASURE_CATEGORIES`（施策のカテゴリ。「その他」を除く5つ）。
- 事実の抜き出し: `extract_benefit`、`extract_conditions`。
- テキスト: `html_to_text`、`nfkc`。

### 期間の補足（任意）
特設ページが画像だけで期間が文字に無いときは、`campaign_common.find_period_supplement(chain_slug, 公式ページURL, タイトル, supplements)` で `period_supplements.json` の補足（人が公式リリースで確認した期間）を探せる。**ページから期間が取れなかったときだけ**呼び、見つかれば `start_date`・`end_date`・`benefit`・`conditions_note`・`source_url` を補足の値で記録、`None` なら従来どおり除外する（ページに期間があれば補足は使わない）。`supplements` を省略するとファイルを読む（テストでは `[]` や自作のリストを渡せる）。手本は `chains/skylark.py` の `build_slot`。補足の書き方・運用は README の「期間の補足」。補足ファイルの編集は人がやる（エージェントが自分で期間を書き足さない）。

### パーサの書き方（ルール）
- パーサ（HTML → 項目のリスト）は**ネットワークに触れない純粋関数**にして、`crawl` から呼ぶ。テストが fixture だけで回る。
- 構造が違えば `ValueError`、0件は空リスト。
- **記録するかどうかの判断基準**（施策か、期間限定商品・フェアの紹介か）をモジュールの冒頭コメントに書く。基準は共通: 期間が読めて、名前に施策の語（値引き・クーポン・ポイント・抽選・プレゼント・福袋）があるものを記録し、「新発売」「フェア開催」だけのものは記録しない。フェアに紐づく施策は記録する。
- 終了日が無い常設型の施策は `end_date=None` のまま記録する（「公式発表が見当たりません」と表示される）。

### 色・表示順の割り当て済みの値（新しいチェーンは被らない値を選ぶ）
コンビニ→ファストフード→カフェ→ファミレス→回転寿司の順に10刻み。色はライト（白文字のバッジ）／ダーク（文字色 #17130f）。サイトのアクセント（オリーブ `#7A7015`／`#C0CA33`）に近い色は使わない。デニーズは2026-12-09にアクセント変更に合わせて紫 `#6A1B9A`／`#CE93D8` へ変えた。
`tests/test_getter.py` の `test_chain_colors_and_orders_are_unique_and_readable` が、重複とコントラスト(4.5以上)を確認する。

| order | slug | color | color_dark |
|---|---|---|---|
| 10 | seven | `#2E7D32` | `#81C784` |
| 20 | familymart | `#0277BD` | `#4FC3F7` |
| 25 | lawson | `#283593` | `#9FA8DA` |
| 30 | yoshinoya | `#B85C00` | `#FFA726` |
| 35 | kfc | `#BF360C` | `#FF8A65` |
| 38 | mcdonalds | `#C8102E` | `#FFC72C` |
| 40 | tullys | `#8D6E63` | `#D7A98B` |
| 50 | dennys | `#6A1B9A` | `#CE93D8` |
| 60 | cocos | `#AD1457` | `#F48FB1` |
| 70 | joyfull | `#B71C1C` | `#FF5252` |
| 80 | skylark | `#37474F` | `#B0BEC5` |
| 90 | kura | `#00796B` | `#4DB6AC` |

## 3. テスト（`tests/test_<slug>.py`、unittest、ネットワークなし）

最低限: 実ページのfixtureで **件数・id・期間・カテゴリ・除外されるもの** を確認する。構造変更（`ValueError`）と0件のテスト、`run_chain` を通して記録・終了まで確認するテストもあると安心。手本は `tests/test_yoshinoya.py`。

```bash
python3 -m unittest discover -s tests          # 全件成功すること
python3 scripts/crawl.py --offline --today 2026-12-09 --data-dir <作業用の一時ディレクトリ>/data <slug>   # FIXTURE_MAP を使うオフライン実行
python3 scripts/generate_site.py --today 2026-12-09 --data-dir <同じ>/data --docs-dir <作業用の一時ディレクトリ>/docs
```

本番用の `data/`・`docs/` はコミットしない（初回は定期実行が作る）。ローカル確認は `--data-dir`・`--docs-dir` で別の場所に出す。

## 4. やらないこと
- `scripts/crawl.py`・`scripts/campaign_common.py`・`scripts/generate_site.py`・`config.json`・`.github/` の編集（直したいことはレポートに書く）。
- 説明文・画像の保存・表示。偽装UA。禁止ホスト（`AGENTS.md`）へのアクセス。push。
- 記事の公開・DNS・GA4・Pages・Cloud Scheduler の設定。

## 5. 完了報告に書くこと
取れた件数・除外した件数と理由、使ったリクエスト数、fixtureの取得日時、robots.txt の結果、未確認のこと（利用規約の自動収集禁止文言など）。
