# Raspberry Pi 5 24時間自動稼働セットアップ手順書（API不要・Antigravity 専用）

`ANTHROPIC_API_KEY` などの有料外部 API を一切使わず、**Antigravity CLI (`agy`)** だけで以下の 3 つを **Raspberry Pi 5 上で 24 時間 365 日全自動稼働** させる手順書です（`cammetry2` と同じラズパイ・同じ Gmail アカウントで同時稼働できます）。

1. **毎日のサイト自動更新（毎日 03:30 JST）**: 全国自治体の空き家バンク巡回 → `agy` による物件・補助制度抽出 → 自己修復 → ビルド & 公開前検査 → GitHub push & Cloudflare Pages 本番公開（途中で `agy` の一時クォータ上限に達しても、回復時刻に自動で続きから再開して完走します）
2. **GA4 アクセス解析 HTML メール配信（毎日 09:15 / 月曜 09:20 / 毎月1日 09:25 JST）**: GA4 単独集計 + AI アナリスト改善提案①②③を配信
3. **メール返信による自動サイト改修（60秒周期監視）**: レポートメールに「案1を実装して」等と返信するだけで `agy` が自動実装・全検査・本番デプロイまで実行

---

## 1. Raspberry Pi 5 への配置と初期設定

`akiya-atlas` は共通エンジン `sitemill`（`../sitemill`）を参照するため、同じ親フォルダ（例: `~/projects/`）に並べてクローンします。

```bash
mkdir -p ~/projects && cd ~/projects
git clone https://github.com/hikuzawa/sitemill.git
git clone https://github.com/hikuzawa/akiya-atlas.git

cd ~/projects/akiya-atlas
uv sync --frozen
```

### GitHub CLI と Antigravity CLI のログイン確認
すでに `cammetry2` 用にラズパイへ `agy` と `gh` が入っていればそのまま使えます。未ログインの場合のみ 1 度だけ実行します：

```bash
# Antigravity CLI の確認（ログイン済みならモデル一覧が出ます）
agy models

# GitHub CLI のログイン（git push と Cloudflare Pages 自動配置トリガーに使用）
gh auth login
gh auth setup-git
```

---

## 2. `.env` の作成（API キー不要）

```bash
cd ~/projects/akiya-atlas
cp .env.example .env
nano .env
```

最低限、以下の項目だけ書けば稼働します（`ANTHROPIC_API_KEY` は不要です）：

```env
# Web サイトの GA4 計測 ID（本番反映済み）
GA4_MEASUREMENT_ID=G-F515P6E1CQ

# メールレポート内に GA4 API の実数値を載せる場合（任意・後からでもOK）
# ※ GA4_PROPERTY_ID は G-F515P6E1CQ から自動解決されるため記入不要
GA4_SERVICE_ACCOUNT_KEY=

# Gmail 送受信（cammetry2 と同じ Gmail・アプリパスワードをそのまま共用可能）
SMTP_USER=あなたのGmailアドレス
SMTP_PASS=16文字のGoogleアプリパスワード
REPORT_TO_EMAIL=レポートを受け取るメールアドレス
```

---

## 3. 動作確認コマンド

systemd に登録する前に、手元で 1 コマンドずつ確認できます：

```bash
# 1. 環境診断（agy / gh / 日次更新スケジュール / GA4 / Gmail の確認）
uv run akiya-atlas ai-agent --check-only

# 2. Antigravity (agy) によるデータ更新テスト（例: 1自治体だけ・pushなしで確認）
uv run akiya-atlas agy-sync --source nagano-202193 --limit 2 --no-push --no-deploy

# 3. 今すぐ本番データ更新（巡回→agy抽出→検査→GitHub push→Cloudflare Pages反映）を1回回す場合
uv run akiya-atlas agy-sync

# 4. GA4 レポートメールを今すぐ 1 通テスト送信する
uv run akiya-atlas analytics-report --type daily --send --force
```

---

## 4. Raspberry Pi 5 での 24 時間常駐化（systemd 自動起動登録）

`cammetry2` と同じく、ラズパイの電源を入れたらバックグラウンドで 24 時間動き続け、万一プロセスが落ちても 15 秒後に自動復旧するよう systemd に登録します。

```bash
cd ~/projects/akiya-atlas
chmod +x tools/install_host_agent_systemd.sh
./tools/install_host_agent_systemd.sh
```

### よく使う運用・確認コマンド

```bash
# 稼働ステータスの確認
sudo systemctl status akiya-atlas-ai-agent

# リアルタイムログの監視（Ctrl+C で終了）
sudo journalctl -u akiya-atlas-ai-agent -f

# .env や設定を変更したときの再起動
sudo systemctl restart akiya-atlas-ai-agent
```

---

## 5. `cammetry2` と同じラズパイで動かす際の安心設計

- **時間帯の自動分散**:
  - `03:30 JST`: 空き家アトラスの日次自治体巡回 & `agy` 抽出 & 本番デプロイ
  - `09:00〜09:10 JST`: `cammetry2` の日次・週次・月次レポート生成
  - `09:15〜09:25 JST`: 空き家アトラスの日次・週次・月次レポート生成
  `agy` の呼び出しタイミングが重ならないように自動でオフセットされています。
- **Gmail 共用でも混線ゼロ**:
  空き家アトラスのメールは `[空き家アトラス]` の件名にのみ反応するため、`[CAMMETRY // JP]` の返信と混線することはありません。
- **クォータ上限の自動待機＆再開**:
  自治体の更新が多い日に `agy` の時間あたり利用枠に達しても、そこまでの抽出結果を保存して自動で待機し、枠がリセットされた時刻に続きのページから自動再開して最後まで公開します。
