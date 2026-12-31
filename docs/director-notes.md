# 空き家アトラス (`akiya-atlas`) 編集・開発方針メモ（上司指示帳）

AI組織（アナリスト・編集長／監査役・実装エンジニア）は、すべての起案・審査・実装の前に必ず本ドキュメントと `CLAUDE.md` を確認すること。

## 基本ミッション・絶対遵守ルール
- **一次情報主義と転載禁止**：自治体公式空き家バンク・補助制度への正確で迷わない送客が主目的。物件写真・詳細本文の転載（要約120字以内＋数値＋一次情報リンクのみ）および実在物件のAI画像生成は絶対禁止。
- **推測値禁止**：価格・面積・築年等の数値は `sitemill` の quote-then-parse のみ。LLM による推測値・補完値の混入は厳禁。
- **広告枠ルール（方針B・2026-12-12 改定 / 2026-12-20 バリューコマース併用追記）**：APIで自動売上計測できない非API ASPアフィリエイト（A8.net・もしも等）は引き続き停止（`affiliates.py` で `url=None`）とし、基本収益源は **Google AdSense（全ページ / `ADSENSE_CLIENT_ID` + `AdSense Management API v2` 自動計測）** とする。APIで自動売上計測できる **バリューコマース（注文別レポートAPI v3 連携）** のみ、`/owners/`・`/owners/<県>/`・`/land-tax/` の相談・試算枠（査定・解体・片付け・リフォーム・買取・土地活用）での併用を許可する。日常スプリントの目標は引き続き物件・市町村・都道府県・補助金ページの自然な検索流入PV拡大と回遊性に集中する。
- **品質とビルド保全**：`data/state/lastmod.json` の手元差分はコミットしない。`uv run ruff check src tests tools`、`uv run pytest -q`、`uv run sitemill build`、`uv run akiya-atlas ad-check`、`uv run akiya-atlas publish-check` をすべて通過すること。

## UI / UX アンチ肥大化ポリシー（引き算の審査基準）
1. 既存ページにバッジ・カード・バナーをただ足すだけの提案は却下する。何かを足す場合は、既存要素の統合・整理・簡素化をセットにすること。
2. モバイル閲覧時のファーストビューを重くしない（一次情報リンク・物件一覧・検索導線が1スクロール以内に収まる状態を維持）。
3. 既存の `tests/test_pages.py` や信頼シグナル（更新日時・一次情報リンク・運営者・件数）を壊さない。

## オーナー（上司）からの指示・フィードバック履歴
- 2026-12-07: 自律運用初期設定完了。事後報告の統合ブリーフィングに対してオーナーが返信で方針修正・ダメ出しを入れた場合、PMがここへ一般原則を自動追記する。
- 2026-12-10 [Re: [AI事業本部 日次ブリーフィング] 2026/12/10 (Thu) ]: 自律改善（自律スプリント）は週3回の頻度で実施する。
- 2026-12-12 [方針B確定・Google AdSense 100%一本化]: 完全自動分析運用（人間介入最小化）のため A8.net / もしも 等のASPアフィリエイトは使わず、全国空き家・自治体・補助金SEOと回遊導線による PV × AdSense RPM 最適化へ100%集中する。Google Cloud の AdSense Management API v2 経由でLIA側が日別収益を自動集計する。
- 2026-12-12 [AI検索・ゼロクリック時代戦略]: AI検索の要約だけで完結する一般解説記事（「空き家バンクとは」等）はPVにならないため作成禁止。自治体公式の実在物件一次データ比較、自治体別補助金条件の横断検索、物件価格＋改修費−補助金の実質負担額シミュレーション、複数ページ回遊導線（PV/Session × AdSense RPM 最大化）に特化する。
- 2026-12-20 [バリューコマース導入準備（/owners/・/land-tax/ 相談・試算枠）]: API自動計測できないA8・もしもは引き続き不使用とし、注文別レポートAPIで自動売上取得できるバリューコマースのみ /owners/・/owners/<県>/・/land-tax/ の相談・試算枠（査定・解体・片付け・リフォーム・買取・土地活用）での併用を解禁（審査・提携完了後に計測URLを設定。日常スプリントの目標は引き続きPVのみ）。
- 2027-01-01 [ファイル実在確認の徹底（`templates/subsidies*.html` 不在の再発防止）]: 本リポジトリに `templates/subsidies.html` および `templates/subsidies_pref.html` は存在しない。起案前に必ず実在ファイル（例: `templates/data.html`, `templates/data_pref.html`, `templates/municipality_simulation.html`, `templates/prefecture.html`, `templates/404.html`）を確認すること。
- 2027-01-01 [QAゲート復旧完了済]: `src/akiya_atlas/agy_pipeline.py` / `host_ai_agent.py` の `ruff F841` および `tests/test_data_hub_comparison.py` の西暦2026年ハードコードは、すでに `origin/main`（`64c5db6c` / `e1ef1688`）で修正・通過済みのため、新規起案やDiff監査の変更必須対象に含めないこと（`templates/404.html` 等の改善のみを最小差分で実装する）。
