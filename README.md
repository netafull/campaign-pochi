# キャンペーンポチ

チェーンの**キャンペーン（値引き・クーポン・ポイント・抽選・プレゼント・福袋）を、期間つきで記録する**静的サイト
（公開予定 https://campaign.netaful.jp/ ）。「商品」ではなく「施策」を、チェーン横断で「いつまで」がひと目でわかる形に残す。
期間限定の**商品**やフェアそのものは、各ポチサイトと新発売ポチが記録しているので扱わない（フェアに紐づく施策は対象）。

姉妹サイト（ファミレスポチ・カフェポチ ほか）と同じく、pip依存なしのPython標準ライブラリだけ（HTML解析は正規表現）。
共通エンジン（取得上限と間隔・robots・終了判定・歯止め・list_failed・`_health`・run summary・ntfy通知・静的ページ生成・sitemap・feed.json）は
ファミレスポチの型で、**チェーンは `scripts/chains/<slug>.py` に1ファイルずつ足すプラグイン方式**（`ADDING_A_CHAIN.md`）。
サイトのアクセント色は紫 `#5E35B1`（ダークモード `#B39DDB`）。アイコン・OGP画像は未作成（`docs/assets/` に置けば自動で使う）。

## 使い方

```bash
python3 scripts/crawl.py                    # 全チェーンを巡回して data/campaigns/ に蓄積
python3 scripts/crawl.py yoshinoya          # チェーンを指定すると、そのチェーンだけ巡回する
python3 scripts/crawl.py --offline          # ネットワークなし: 各チェーンの FIXTURE_MAP のファイルを tests/fixtures/ から読む
python3 scripts/generate_site.py            # docs/ 一式を生成
python3 -m unittest discover -s tests       # fixture でテスト。ネットワーク不要
# ローカル確認（本番の data/・docs/ を汚さない）
python3 scripts/crawl.py --offline --today 2026-12-09 --data-dir /path/to/work/data
python3 scripts/generate_site.py --today 2026-12-09 --data-dir /path/to/work/data --docs-dir /path/to/work/docs
```

定期実行は `.github/workflows/update.yml`（`workflow_dispatch` のみ。scheduleもpushトリガーも無い）を **Cloud Scheduler から起動**する
（ジョブ名の想定 `campaign-pochi-update`、毎朝7:25 JST に1回。カフェ7:05・回転寿司7:10・ファミレス7:15・カップ麺7:20の後）。
通知の `NTFY_TOPIC` は GitHub Secrets（コードに書かない・未設定なら通知なし）。**開発中は公式サイトを必要最小限しか叩かない。**

`data/` と `docs/` は**ローカルではコミットしない**。ファミレスポチなど姉妹サイトと同じく、初回の定期実行（Actions）が作ってコミットする
（本番の記録はActionsだけが書き、手元の生成物と衝突させないため）。`data/run_summary.json` は実行ごとの一時ファイルで git に入れない。

## 何を記録するか（事実だけ）

キャンペーン1件＝1ファイル `data/campaigns/{chain}/{id}.json`。

| 項目 | 中身 |
|---|---|
| `id` / `chain` | 公式側の識別子（チェーン内で一意。ファイル名）／チェーンの slug。ページ名は `campaigns/{chain}-{id}.html` |
| `title` | 公式のキャンペーン名 |
| `category` | 値引き／クーポン／ポイント／抽選・プレゼント／福袋／その他（タイトルの語から推定。チェーン側で上書き可） |
| `start_date` / `end_date` | `YYYY-MM-DD`。終了日が公式に無ければ `null` |
| `benefit` / `conditions_note` | 特典の骨格（「100円引き」「最大5%戻ってくる」）／対象条件の要点（「公式アプリ限定」）。タイトルの語から。細部は公式へ |
| `official_url` / `source_url` | 公式の詳細ページ／裏取りに使った出典 |
| `first_seen` / `last_seen` | 記録を始めた日／最終確認日 |
| `status` | `active`（開催中）／`ended`（終了）。表示は終了日を過ぎたものを巡回前でも終了として見せる |
| `brands` | 任意。すかいらーく用の対象ブランド |
| 追跡用 | `missed_runs`・`last_miss_date`・`ended_on`・`ended_basis`（`end_date` か `disappeared`）・`history`（開始日・終了日が公式で変わった記録） |

記録しない: **説明文の転記、画像、応募手順の詳細、注意事項の全文**（パーサも読み取らない。未知の項目は `normalize_campaign` が捨てる）。

## 終了判定

- **終了日（`end_date`）があるもの**: `end_date < 今日` で終了（終了日の当日はまだ開催中）。一覧にまだ載っていても日付で終了にする。終了日が公式で延長されたら開催中に戻す（`history` に残す）。
- **終了日が無いもの**: 一覧から消えた状態が**別々の日に連続2回**続いたら終了（`ended_basis=disappeared`、`ended_on` は2回目の日）。同じ日の再実行は1回と数える。見失った後に一覧へ戻れば開催中に戻す。
- **一覧が完全に取れなかった日は、そのチェーンの終了判定を一切しない**（上の2つとも）: 取得失敗・例外・`complete=False`・robots.txt で不許可・ブロック・一覧0件（終了日の無い開催中があるとき）・一覧の急減・歯止めの保留。取れた分の新規は記録する。

## しきい値（`config.json`。変えるときはこの表と一緒に直す）

| 項目 | 値 | 意味 |
|---|---|---|
| `misses_to_end` | 2 | 終了日が無いものを終了にする、連続の消失回数（別の日） |
| `new_burst_min` | 8 | 新規候補（baselineにも既存記録にも無い）がこの件数を超えたら保留。チェーンは `CHAIN["new_burst_min"]` で上書き可 |
| `new_burst_ratio` | 0.6 | 一覧の件数×この割合も下限にする（大きい一覧） |
| `new_burst_small_list_ratio` / `_floor` | 0.7 / 3 | 小さい一覧（吉野家の数件など）は、一覧の7割（最低3件）を超えたら保留 |
| `missing_burst_min` / `_ratio` | 4 / 0.7 | 終了日の無い開催中が一度に4件以上かつ7割以上消えたら、消失を数えない |
| `ratio_min` / `ratio_min_prev` / `ratio_accept_days` | 0.5 / 8 / 3 | 一覧が前回（8件以上のとき）の半分未満に急減したら、3日続くまで終了判定しない |
| `request_interval_seconds` | 3（下限3） | 同じホストへの間隔。3秒未満にはしない |
| `max_requests_per_run_default` / `CHAIN["max_requests_per_run"]` | 10 / チェーンごと | 1回の実行あたりの上限（robots.txt の取得も数える） |
| `ending_soon_days` / `new_days` | 3 / 7 | 「まもなく終了」の日数／トップの「新着」の日数 |
| `feed_days` / `feed_max_items` | 3 / 20 | feed.json に入れる、発見から何日以内か／最大件数 |

歯止め（burst）は初回（baselineが無い）は対象外で、初回はその時点の施策を全部記録する。新規の保留は候補が閾値以下に戻れば翌日以降に自然に再開する。
3日連続で保留なら通知が「要判断」に変わる（自動では再開しない場合は `data/baseline_ids.json` のそのチェーンの項目を消すと、次の実行で現状を新しい基準にして全部記録する）。
消失の保留・一覧の急減は `pending.json` と実行ログに警告が出る。連続で問題が出ているチェーンの日数は `pending.json` の `_health` に持つ。

## チェーン一覧

| チェーン | slug | 取得元 | 状態 |
|---|---|---|---|
| 吉野家 | `yoshinoya` | https://www.yoshinoya.com/campaign/ の一覧1枚（期間と名前が一覧で読める。詳細は取らない） | 実装済み（上限10。通常は robots.txt＋一覧の2リクエスト） |

追加予定（設計書の9チェーン）: セブンイレブン・ファミリーマート・タリーズ・デニーズ・ココス・ジョイフル・すかいらーく・くら寿司。`ADDING_A_CHAIN.md` の手順で足す。

### 吉野家で記録するもの・しないものの基準
- 記録: 一覧の期間欄が日付で読め、かつキャンペーン名に施策の語（値引き・クーポン・ポイント・抽選・プレゼント・福袋）がある。外部サイトへのリンク（楽天ペイ・LYPプレミアム・公式通販のプレゼント企画）も、吉野家の公式一覧に載っている施策なので記録する（`official_url` はその先、`source_url` は吉野家の一覧）。
- 記録しない: 期間が日付でない欄（「【常時販売】」「【吉野家 公式通販ショップ】」「【気軽に贈れる♪eギフト】」）、施策の語が無い項目（新商品・フェアの紹介の可能性）。

## 表示（`docs/`）

トップ（まもなく終了・新着・開催中を終了が近い順）／チェーン別／カテゴリ別／まもなく終了（3日以内）／近日開始／終了したキャンペーン／個別ページ（事実表と「いつまで」行。終了日が無ければ「公式発表が見当たりません」）／検索（`search-index.json`）／`sitemap.xml`／`robots.txt`（AI学習用クローラは拒否）／`feed.json`（ポチフル連携。新しく見つけた開催中のキャンペーン、source は `campaign`）／`CNAME`。
ページタイトルは「（チェーン名）の開催中キャンペーン一覧」「（キャンペーン名）はいつまで？」が基本。広告は飲食系ポチと共用のAdSense（`config.json`）、フッターの開示文は広告あり版、GA4 は `ga_measurement_id` が空の間はタグを出さない（未発行）。

## 公開までに必要なこと（未実施・所有者の確認後）

1. GA4プロパティの発行と `config.json` の `ga_measurement_id`、Search Console 登録。
2. GitHub Pages・DNS（campaign.netaful.jp）・Cloud Scheduler のジョブ作成、リポジトリ Secrets（`NTFY_TOPIC`）。
3. ポチフル連携: `sites.json`・各サイトのフッター・ローテーターの3か所セット。**ポチフルの feed 仕様の source キーに `campaign` を追加する必要がある**（`feed-spec.md` の表には未登録）。
4. アイコン（`docs/assets/logo.png`・`favicon.png`・`apple-touch-icon.png`・`ogp.jpg`）。

## 既知の限界

- 公式サイトの利用規約本文の自動収集禁止文言は未確認（設計書のとおり、各ポチで収集中のチェーンのため確認しない判断）。吉野家の robots.txt は404（全許可として扱う）。
- 吉野家は一覧のタイトル・期間だけを使う。特典・対象条件の骨格はタイトルの語から抜き出すので、タイトルに書かれていない特典（例: 「週替わりクーポン」の割引額）は空になる。
- カテゴリはタイトルの語からの推定。誤判定は、チェーン側の `category` で上書きする。
- 初回の実行では、その時点で開催中の全施策が「新規」になり、feed.json に（最大20件まで）入る。
- 終了したキャンペーンの一覧は1ページに全件を出す（件数が増えたら月別に分ける）。
- 外部リンク（楽天ペイなど）の識別子はURLのハッシュ。リンク先URLが変わると別のキャンペーンとして記録される（旧記録は2回の消失か終了日で終了になる）。
