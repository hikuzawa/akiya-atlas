# ADR 0020: 統合アクセス解析レポート配信とメール返信トリガーの自動改修エージェント

- ステータス: 採用（2026-11-29）
- 関連: ADR 0010（広告の掲載場所・規約の検査）、ADR 0011（Cloudflare RUM 自動挿入）、ADR 0016（公開直前の性質の検査）、sitemill ADR 0014・0023

## 背景

週次 Issue（`weekly.yml`）で Search Console と `/go/` 転送ページのクリック数は見えるようになったが、日々のアクセス推移・時間帯・デバイス・参照元・`/owners/` 到達率・Google Analytics 4（GA4）での自治体公式リンク送客数を横断して把握し、そのままメール返信1本で安全にサイト改修を回せる仕組み（`cammetry2` と同じ運用体験）が求められた。

一方で、空き家アトラスは動的 DB サーバーを持たない静的サイト（GitHub Actions + Cloudflare Pages）であり、かつリポジトリが public であるため、秘密情報・ビルド副作用（`lastmod.json`）・公開前検査（`ad-check` / `publish-check`）の規律を崩さずに組み込む必要がある。

## 決定

1. **GA4 は `.env` / GitHub Secrets の `GA4_MEASUREMENT_ID` があるときだけ出力する**。
   - 未設定時は従来の HTML・プライバシーポリシー（Cookie 不使用）と完全に一致させる。
   - 設定時は `<head>` 冒頭で `?optout=1` / `?ignore_me=1`（Cookie・LocalStorage 保存）による `window["ga-disable-G-..."] = true` を評価してから `gtag.js` を読み込み、`/about/` に GA4・Cookie の開示とワンクリックのオプトアウト切り替え UI を出す。
   - 重要な送客行動として `official_link_click`（自治体公式ページ・補助制度への外部遷移）、`owner_cta_click`（`/owners/` 誘導カード押下）、`affiliate_click` / `affiliate_redirect`（`/go/` 広告枠遷移）をビーコン送信する。

2. **分析は 3 ソース（GA4 Data API + Cloudflare RUM GraphQL + Search Console JSONL）を統合し、外部パッケージは増やさない**。
   - `httpx` と `google-auth`（既存の `sitemill` 依存）および Python 標準ライブラリ（`smtplib`, `imaplib`, `email`, `sqlite3`）のみで実装し、`pyproject.toml` と `uv.lock` を変更しない。
   - GA4 Data API のサービスアカウント鍵は `GA4_SERVICE_ACCOUNT_KEY` が空なら既存の `GOOGLE_SEARCH_CONSOLE_KEY` を共用できるようにする（GA4 プロパティに同じサービスアカウントを「閲覧者」で追加するだけで動く）。

3. **Raspberry Pi 等の常駐エージェント（`akiya-atlas ai-agent`）で定時メール配信と返信改修を行う**。
   - 配信時刻は日次 09:15 JST・週次月曜 09:20 JST・月次1日 09:25 JST とし、同一ホスト上の `cammetry2`（09:00〜09:10 JST）と `agy` CLI 呼び出しが重ならないようにずらす。
   - メール件名は `[空き家アトラス]` プレフィックスに固定し、`X-Akiya-Atlas-Auto: true` ヘッダーで自己返信ループを防止する。同一 Gmail アカウントを他プロジェクトと共用しても混線しない。
   - 送信・実行履歴は git 管理外の `logs/ai_agent.db`（SQLite）に保存する。

4. **メール返信による自動改修は、5段階の公開前検査をすべて通過したときだけ反映する**。
   - `agy` CLI 実行後、`.env*`・`uv.lock`・`data/records/`・`data/sources/*-auto.yaml` 等の保護ファイルに触れていれば即座にロールバックする。
   - `ruff check` → `pytest` → `sitemill build` → `akiya-atlas ad-check` → `akiya-atlas publish-check` → `sitemill scan-secrets --staged` をすべて通す。1 つでも失敗したら `git reset --hard` で元に戻し、エラー詳細をメール返信する。
   - 手元ビルドが書き換える `data/state/lastmod.json` と新規 build 記録はコミット前に自動で元に戻し、日次パイプラインとの push 競合を防ぐ。
   - コミットは変更ファイルを明示指定して作成し、`origin/main` へ push した上で `gh workflow run pipeline.yml -f mode=deploy-only -f deploy=true` を起動して Cloudflare Pages 本番へ反映する。
