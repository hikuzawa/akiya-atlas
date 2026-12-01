# ADR 0020: API 不要（Antigravity 専用）のラズパイ 24時間常駐データ更新・GA4 レポート・返信改修エージェント

- ステータス: 採用・改訂（2026-12-01）
- 関連: ADR 0010（広告の掲載場所・規約の検査）、ADR 0016（公開直前の性質の検査）、sitemill ADR 0004・0026・0028

## 背景

1. 2026-10-04 以降、`ANTHROPIC_API_KEY` の失効により GitHub Actions 上の日次抽出が停止していた。外部の従量課金 API キーに依存せず、ホスト上の **Antigravity CLI (`agy`)** のみで自治体ページの物件・補助制度抽出と自己修復を完結させたい。
2. 併せて `cammetry2` と同様に **Raspberry Pi 5 上で systemd により 24 時間 365 日自動稼働** し、毎日のサイト自動更新・GA4 単独アクセス解析 HTML メール配信・メール返信1本での自動コード改修と本番デプロイを 1 つの常駐サービスで回したい。

## 決定

1. **外部の有料 LLM API を廃止し、すべて Antigravity CLI (`agy`) で実行する**。
   - `sitemill.extract.llm.base.LLMProvider` を実装した `AgyLLMProvider`（`src/akiya_atlas/agy_provider.py`）を用意し、`CachingProvider` で包んで `commands.cmd_extract` と `run_heal_with_provider` に渡す。
   - リポジトリ外の隔離一時ディレクトリを `cwd` にして実行し、長文ページ（6,000文字超）は一時ファイル経由で渡すことで OS の引数長制限とファイル誤変更リスクを排除する。
   - Antigravity の時間あたり利用枠（429 / `RESOURCE_EXHAUSTED`）に達した場合は即座にサーキットブレーカーを開いて既抽出分を保存し、`Resets in ...` から算出した回復時刻に常駐ループが `skip_crawl=True` で続きから自動再開する。

2. **Raspberry Pi 5 上の単一 systemd サービス（`akiya-atlas-ai-agent`）で 3 業務を 24 時間回す**。
   - **毎日 03:30 JST（`agy-sync`）**: 自治体巡回 → `agy` 物件・補助制度抽出 → 自己修復 → 運営主体再確認 → ビルド → 全公開前検査（URL・`ad-check`・`publish-check`・`sitemill guard`）→ `git push` & Cloudflare Pages 配置。
   - **毎朝 09:15 / 月曜 09:20 / 1日 09:25 JST**: GA4 単独集計レポート + `agy` アナリスト改善提案①②③の HTML メール配信（`cammetry2` の 09:00〜09:10 JST と競合しないよう +15分オフセット）。
   - **60秒周期**: Gmail IMAP で `[空き家アトラス]` 返信または `[空き家アトラス指示]` メールを検知し、`agy` 自動実装 → 全品質ゲート → 本番反映 → 結果メール返信。

3. **GitHub Actions `pipeline.yml` の定時 `cron` を廃止し、`deploy-only` 配置器として使う**。
   - 毎日の巡回・抽出は Raspberry Pi が担うため、GitHub Actions 側での毎晩の `cron` 実行（`ANTHROPIC_API_KEY` 必須）は廃止し、ラズパイからの `gh workflow run pipeline.yml -f mode=deploy-only -f deploy=true`（または直接 `wrangler pages deploy`）による安全な本番配置に専念させる。

4. **GA4 タグと単独集計**。
   - `GA4_MEASUREMENT_ID`（`G-F515P6E1CQ`）で Web 計測・オプトアウト・送客クリック計測を行い、レポート集計時は Google Analytics Admin API で測定 ID からプロパティ ID を自動解決して GA4 単独で集計する。
