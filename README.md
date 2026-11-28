# ストックのおすそわけ屋さん（リンクページ）

プロフィールのリンク先ページです。GitHub Pages（GitHub Actions デプロイ）で公開します。ビルド作業はありません。

## 商品の編集

`public/products.json` を編集して main に push すると、自動で公開されます。

- 表示順は配列の順です。No. は各商品の `no`（固定番号）で、一度使った番号は変えず、新しい商品には次の番号を付けます。期限切れで消えても他の番号はずれません。
- `active: false` にすると非表示になります。
- `until` に日付（YYYY-MM-DD）を入れると、その日の翌日から自動で非表示になります（日本時間）。
- `label` は「期間限定」などの小さな表示です（なければ `null`）。
- URL は `https://www.amazon.co.jp/...` で、`tag=stockosusowak-22` を必ず含めます。
- 価格・星評価・レビュー・商品画像は載せません（Amazonアソシエイトの規約）。

デプロイ前に `scripts/check_products.py` が自動で検証します。手元でも `python3 scripts/check_products.py` で確認できます。

## 予約投稿

`publisher/` と `.github/workflows/publish.yml` は Instagram への予約投稿用です。設定は `SETUP.md` を参照してください。

テスト: `cd publisher && python3 -m unittest`

## 毎週の数字まとめ

`.github/workflows/weekly-stats.yml` が、毎週土曜 9:30（日本時間）に、昨日までの7日間の数字（フォロワー数・リーチ・投稿ごとの再生数など）を Slack に知らせます。実行内容は `publisher/stats.py` です。記録は非公開リポジトリ `post-queue` の `stats/` に保存し、翌週のフォロワー増減の計算に使います。手動でも実行できます。

必要な設定（名前のみ）: Secrets に `IG_INSIGHTS_TOKEN`（数字用の読み取り専用トークン）・`IG_USER_ID`・`BOT_PAT`・`SLACK_BOT_TOKEN`、Variables に `SLACK_NOTICE_CHANNEL`。

## 数字用トークンの延長

`.github/workflows/refresh-insights-token.yml` が、毎月1日 9:07（日本時間）に `IG_INSIGHTS_TOKEN` の期限を延長して Secret を更新し、結果を Slack に知らせます。失敗すると土曜の数字まとめが止まります（投稿には影響しません）。

必要な設定（名前のみ）: Secrets に `IG_INSIGHTS_TOKEN`・`META_APP_SECRET`・`BOT_PAT`（このリポジトリの Secrets を書き込める権限）・`SLACK_BOT_TOKEN`、`META_APP_ID`（Variables か Secrets のどちらか。両方あれば Variables を使います）、Variables に `SLACK_NOTICE_CHANNEL`。
