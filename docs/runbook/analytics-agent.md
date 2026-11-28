# アクセス解析レポート配信 & メール返信自動改修エージェント 運用手順書

`cammetry2` と同様に、日次・週次・月次のアクセス解析 HTML メール（AI アナリスト総評＋改善案①②③付き）を受け取り、そのメールに「案1を実装して」等と返信するだけで自動実装・公開前検査・Cloudflare Pages 本番反映まで回すための手順書です。

---

## 1. 事前準備（Google Analytics 4・Cloudflare・Gmail）

### 1-1. Google Analytics 4（GA4）の設定
1. [Google Analytics](https://analytics.google.com/) で空き家アトラス用の GA4 プロパティを作成し、ウェブストリーム（`https://akiya-atlas.com`）から **測定 ID（`G-XXXXXXXXXX`）** と **プロパティ ID（数字のみ、例: `123456789`）** を控えます。
2. [Google Cloud Console](https://console.cloud.google.com/) で（Search Console 用のサービスアカウントと同じプロジェクトで）**Google Analytics Data API** を有効化します。
3. GA4 管理画面の「プロパティのアクセス管理」を開き、Search Console で使っているサービスアカウントのメールアドレス（`xxx@xxx.iam.gserviceaccount.com`）を **「閲覧者（Viewer）」** 権限で追加します。
   - これにより、`.env` の `GOOGLE_SEARCH_CONSOLE_KEY` をそのまま GA4 集計にも共用できます（別キーにしたい場合のみ `GA4_SERVICE_ACCOUNT_KEY` を設定）。
4. 本番サイトの HTML にも GA4 タグを埋め込むため、GitHub Secrets に測定 ID を登録します：
   ```bash
   gh secret set GA4_MEASUREMENT_ID --repo hikuzawa/akiya-atlas
   # 即時反映したい場合
   gh workflow run pipeline.yml -f mode=deploy-only -f deploy=true
   ```
5. **自分のアクセスの除外（オプトアウト）**:
   PC・スマホそれぞれのブラウザで一度だけ `https://akiya-atlas.com/about/?optout=1#analytics-optout` を開くと、そのブラウザに除外設定が保存され、GA4 の統計・クリック計測から自分の操作が除外されます。

### 1-2. Cloudflare Web Analytics 読み取り権限の確認
`.env` の `CLOUDFLARE_API_TOKEN` に **Account > Account Analytics: Read** 権限が含まれていることを確認してください（これがあると `/go/` 広告枠クリック数・時間帯・デバイス・参照元も取得できます）。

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
# 抽出・AI分析用（任意だが設定推奨）
ANTHROPIC_API_KEY=sk-ant-...

# Cloudflare RUM 集計用（Account Analytics: Read 権限つきトークン）
CLOUDFLARE_API_TOKEN=...
CLOUDFLARE_ACCOUNT_ID=...

# Search Console & GA4 集計用（base64化したサービスアカウントJSON 1行）
GOOGLE_SEARCH_CONSOLE_KEY=...
GA4_MEASUREMENT_ID=G-...
GA4_PROPERTY_ID=123456789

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
# 1. 環境診断（agy / gh / GA4 / Cloudflare / Gmail の設定確認）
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
   - `いま一番表示されていてクリックされていない市町村ページの原因を調べて教えて`（質問のみの場合はコードを触らず `[AI回答]` メールが返ります）
2. **新規メールで直接指示を送る**:
   件名に `[空き家アトラス指示]` または `[AKIYA指示]` を入れて自分宛て（`SMTP_USER`）にメールを送ると、レポートへの返信でなくても同じ自動改修フローが起動します。
3. **自動安全装置**:
   AI の変更後に `ruff check`・`pytest`・`sitemill build`・`ad-check`・`publish-check`・`scan-secrets --staged` がすべて自動実行されます。1 つでも違反があれば本番には一切反映されず自動で元のコミットへロールバックされ、`[AI対応失敗]` メールで理由が通知されます。
