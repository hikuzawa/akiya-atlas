# アクセス解析レポート配信（GA4 単独）& メール返信自動改修エージェント 運用手順書

`cammetry2` と同様に、Google Analytics 4（GA4）単独で集計した日次・週次・月次のアクセス解析 HTML メール（AI アナリスト総評＋改善案①②③付き）を受け取り、そのメールに「案1を実装して」等と返信するだけで自動実装・公開前検査・Cloudflare Pages 本番反映まで回すための手順書です。

---

## 1. 事前準備（GA4・Gmail）

### 1-1. Web サイト側の GA4 計測（設定済み: `G-F515P6E1CQ`）
- 公開サイト（`https://akiya-atlas.com`）への GA4 タグ埋め込みは **`GA4_MEASUREMENT_ID=G-F515P6E1CQ` だけで完了** しています。GA4 の管理画面（リアルタイム・レポート画面）でそのままアクセス数・クリックイベントを確認できます。
- **自分のアクセスの除外（オプトアウト）**:
  PC・スマホそれぞれのブラウザで一度だけ `https://akiya-atlas.com/about/?optout=1#analytics-optout` を開くと、そのブラウザに除外設定が保存され、GA4 の統計・クリック計測から自分の操作が除外されます。

### 1-2. HTML メールレポートに GA4 の数値を自動取得させる設定（任意）
プログラムから Google のサーバーへアクセスして数値を読み取るため、サービスアカウントの閲覧権限のみ設定します（**数値のプロパティ ID は `G-F515P6E1CQ` から自動解決されるため手入力不要です**）。

1. [Google Cloud Console](https://console.cloud.google.com/) でプロジェクトを開き、以下の 2 つの API を有効化します：
   - **Google Analytics Data API**（数値レポート取得用）
   - **Google Analytics Admin API**（`G-F515P6E1CQ` からプロパティ ID を自動解決するため）
2. 「IAM と管理 > サービスアカウント」でサービスアカウントを作成し、JSON キーを発行します。
3. GA4 管理画面の「プロパティのアクセス管理」を開き、発行したサービスアカウントのメールアドレス（`xxx@xxx.iam.gserviceaccount.com`）を **「閲覧者（Viewer）」** 権限で追加します。
4. JSON キーを base64 1行（または JSON 文字列）にして `.env` の `GA4_SERVICE_ACCOUNT_KEY=` に設定します。

### 1-3. Gmail アプリパスワードの設定
`cammetry2` で使用している Gmail アカウントとアプリパスワードをそのまま共用できます。
- 空き家アトラスのレポートは `[空き家アトラス]` の件名で配信され、返信検知も `[空き家アトラス]`（または直接指示の件名 `[空き家アトラス指示]` / `[AKIYA指示]`）のみに反応するため、**同じラズパイ・同じ Gmail アカウントで `cammetry2` と同時稼働しても混線しません**。
- 定時配信時刻も `cammetry2`（09:00 / 09:05 / 09:10 JST）と重ならないよう、**日次 09:15 / 週次月曜 09:20 / 月次1日 09:25 JST** に設定されています。

---

## 2. Raspberry Pi 5 へのセットアップ手順

Raspberry Pi 5 上に `akiya-atlas` と隣り合う `sitemill` を配置します（`pyproject.toml` が `../sitemill` を参照するため、同じ親ディレクトリに並べます）。

```bash
mkdir -p ~/projects && cd ~/projects
git clone https://github.com/hikuzawa/sitemill.git
git clone https://github.com/hikuzawa/akiya-atlas.git

cd ~/projects/akiya-atlas
uv sync --frozen
cp .env.example .env
nano .env
```

### `.env` に設定する項目

```env
# GA4 測定 ID（設定済み）と API 読み取り用サービスアカウント鍵
GA4_MEASUREMENT_ID=G-F515P6E1CQ
GA4_SERVICE_ACCOUNT_KEY=...
# ※ GA4_PROPERTY_ID は空のままで G-F515P6E1CQ から自動解決されます

# Gmail 送受信（cammetry2 と同じ設定でOK）
SMTP_USER=あなたのGmailアドレス
SMTP_PASS=16文字のGoogleアプリパスワード
REPORT_TO_EMAIL=レポートを受け取るメールアドレス
```

また、AI 自動改修後に GitHub への `git push` と `gh workflow run pipeline.yml -f mode=deploy-only`（Cloudflare Pages 即時配置）を自動実行できるよう、Raspberry Pi 上で一度だけ GitHub CLI のログインを済ませておきます：

```bash
gh auth login
gh auth setup-git
```

---

## 3. 動作確認コマンド（手元 PC / Raspberry Pi 共通）

```bash
# 1. 環境診断（agy / gh / GA4 / Gmail の設定確認）
uv run akiya-atlas ai-agent --check-only

# 2. レポートを手元でプレビュー生成（メール送信せず HTML を確認）
uv run akiya-atlas analytics-report --type weekly --preview logs/preview-weekly.html

# 3. テストとして今すぐ 1 通 HTML メールを送信してみる
uv run akiya-atlas analytics-report --type daily --send --force

# 4. 定時送信判定＋Gmail 返信チェックを 1 サイクルだけ実行する
uv run akiya-atlas ai-agent --poll-once
```

---

## 4. Raspberry Pi 5 での 24 時間常駐化（systemd 登録）

```bash
cd ~/projects/akiya-atlas
chmod +x tools/install_host_agent_systemd.sh
./tools/install_host_agent_systemd.sh
```

### 稼働確認・ログ監視・再起動コマンド

```bash
# ステータス確認
sudo systemctl status akiya-atlas-ai-agent

# リアルタイムログ確認
sudo journalctl -u akiya-atlas-ai-agent -f

# .env を変更した後の再起動
sudo systemctl restart akiya-atlas-ai-agent
```

---

## 5. メールからの改修指示の使い方

1. **レポートメールにそのまま返信する**:
   毎日・毎週・毎月届く `[空き家アトラス] ...` のメールに返信し、本文の先頭に以下のように書くだけです：
   - `案1を実装して`
   - `案2と案3の間を取って、市町村ページの /owners/ 導線カードにもう少し補助制度件数が分かる説明を足して`
   - `いま一番閲覧されている市町村ページから近隣自治体へ回遊しやすくするにはどうすべき？`（質問のみの場合はコードを触らず `[AI回答]` メールが返ります）
2. **新規メールで直接指示を送る**:
   件名に `[空き家アトラス指示]` または `[AKIYA指示]` を入れて自分宛て（`SMTP_USER`）にメールを送ると、レポートへの返信でなくても同じ自動改修フローが起動します。
3. **自動安全装置**:
   AI の変更後に `ruff check`・`pytest`・`sitemill build`・`ad-check`・`publish-check`・`scan-secrets --staged` がすべて自動実行されます。1 つでも違反があれば本番には一切反映されず自動で元のコミットへロールバックされ、`[AI対応失敗]` メールで理由が通知されます。
