"""レポートメール用の AI アナリスト解説 & 具体的改善提案（案1・案2・案3）生成。

優先順:
1. Antigravity CLI (`agy`) ヘッドレス実行
2. Anthropic API (`ANTHROPIC_API_KEY`)
3. Gemini API (`GEMINI_API_KEY`)
4. ルールベースフォールバック（API障害・未設定時でも必ず有効な分析と提案3件を返す）
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
from sitemill.settings import Workspace

from akiya_atlas.analytics_report import (
    AiAnalystCommentary,
    AiImprovementProposal,
    AnalyticsReportData,
    classify_page_kind,
)
from akiya_atlas.env_config import get_setting

AI_COMMENTARY_JSON_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "headline": {"type": "string"},
            "detailedAnalysis": {"type": "string"},
            "proposals": {
                "type": "array",
                "minItems": 3,
                "maxItems": 3,
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "title": {"type": "string"},
                        "reason": {"type": "string"},
                        "expectedImpact": {"type": "string"},
                        "replyHint": {"type": "string"},
                    },
                    "required": ["id", "title", "reason", "expectedImpact", "replyHint"],
                },
            },
        },
        "required": ["headline", "detailedAnalysis", "proposals"],
    },
    ensure_ascii=False,
)


def resolve_agy_binary(root: Path | None = None) -> str | None:
    """ホスト環境の Antigravity CLI (`agy`) バイナリパスを解決する（Linux / Windows 両対応）。"""
    candidates: list[str] = []
    env_bin = get_setting(root, "AGY_BIN") if root else os.environ.get("AGY_BIN", "").strip()
    if env_bin:
        candidates.append(env_bin)

    home = Path.home()
    candidates.append(str(home / ".local" / "bin" / "agy"))
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
        candidates.append(str(local_app / "agy" / "bin" / "agy.exe"))
        candidates.append(str(local_app / "agy" / "bin" / "agy.cmd"))
    else:
        candidates.extend(["/usr/local/bin/agy", "/usr/bin/agy"])

    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand

    return shutil.which("agy")


def build_rule_based_commentary(data: AnalyticsReportData) -> AiAnalystCommentary:
    """API未設定や障害時でも、実データから的確な総評と改善提案①②③を生成する。"""
    kpi = data.kpi
    peak_h = f"{data.peak_hour:02d}"
    low_ctr = data.low_ctr_pages[0] if data.low_ctr_pages else None
    top_q = data.top_queries[0] if data.top_queries else None

    if kpi.page_views == 0 and kpi.search_impressions == 0:
        return AiAnalystCommentary(
            provider="rule-based",
            headline=(
                "アクセス・検索データの計測蓄積フェーズです。"
                "GA4・Cloudflare権限と検索露出を確認しましょう。"
            ),
            detailed_analysis=(
                "対象期間のページビューおよび検索表示がまだ 0 件（または計測APIの権限設定前）です。"
                "GA4 測定ID・プロパティID と Cloudflare Account Analytics Read 権限を確認しつつ、"
                "都道府県・市町村ページの内部リンク導線や検索フィルターの使いやすさを整えるのが効果的です。"
            ),
            proposals=[
                AiImprovementProposal(
                    id="1",
                    title=(
                        "トップページの検索エリアに「補助金あり」「100万円未満」"
                        "ワンタップ絞り込みチップを追加"
                    ),
                    reason=(
                        "初回訪問者が条件を入力せずに1タップで人気条件の"
                        "空き家一覧を表示できるようにするため。"
                    ),
                    expected_impact="トップページからの回遊率向上と直帰率の低下",
                    reply_hint="「案1を実装して」と返信",
                ),
                AiImprovementProposal(
                    id="2",
                    title="市町村・物件ページの『所有者の方へ（/owners/）』案内カードの視認性を改善",
                    reason=(
                        "広告枠は /owners/ 配下に集約されているため、"
                        "自治体ページ閲覧中の空き家所有者を取りこぼさない導線が重要なため。"
                    ),
                    expected_impact="/owners/ への到達率と相談枠クリック率の底上げ",
                    reply_hint="「案2を実装して」と返信",
                ),
                AiImprovementProposal(
                    id="3",
                    title="都道府県ページに『掲載件数が多い市町村 TOP5』へのクイック導線を追加",
                    reason=(
                        "県内全市町村の一覧から今すぐ物件が見られる自治体へ"
                        "素早く遷移できるようにするため。"
                    ),
                    expected_impact="都道府県ページから市町村・物件詳細への遷移率向上",
                    reply_hint="「案3を実装して」と返信",
                ),
            ],
        )

    headline_parts = []
    if kpi.page_views > 0:
        headline_parts.append(
            f"期間PVは {kpi.page_views:,}（/owners/ 到達率 {kpi.owners_reach_pct}%）"
        )
    if kpi.search_impressions > 0:
        headline_parts.append(
            f"検索表示 {kpi.search_impressions:,}回・{kpi.search_clicks:,}クリック"
            f"（CTR {kpi.search_ctr_pct}%）"
        )
    headline = " / ".join(headline_parts) + " で推移しています。"

    analysis: list[str] = []
    if kpi.page_views > 0:
        analysis.append(
            f"当期は {kpi.page_views:,} PV（訪問 {kpi.unique_visitors:,}）を記録し、"
            f"時間帯では {peak_h}:00台（全体の {data.peak_hour_share_pct}%）がピークです。"
        )
    if kpi.search_impressions > 0:
        analysis.append(
            f"Google検索では平均掲載順位 {kpi.search_avg_position}位で "
            f"{kpi.search_clicks:,} クリックを獲得しています。"
        )
    if top_q:
        analysis.append(f"検索語では「{top_q.query}」（表示 {top_q.impressions:,}回）が上位です。")
    if low_ctr:
        analysis.append(
            f"一方、`{low_ctr.path}` は {low_ctr.impressions:,}回表示されながら "
            f"CTR {low_ctr.ctr_pct}% に留まっており改善余地があります。"
        )
    analysis.append(
        f"収益導線である `/owners/` への到達は {kpi.owners_pv:,} PV、"
        f"広告転送クリックは {kpi.ad_clicks} 回です。"
    )

    p1 = (
        AiImprovementProposal(
            id="1",
            title=(
                f"高表示・低CTRページ（{low_ctr.path} 等 "
                f"{classify_page_kind(low_ctr.path)}）のタイトル・説明文の事実情報強化"
            ),
            reason=(
                f"`{low_ctr.path}` が検索で {low_ctr.impressions:,}回"
                f"（平均 {low_ctr.position}位）表示されつつ CTR {low_ctr.ctr_pct}% と低く、"
                "掲載件数・価格帯・補助制度件数の明示で改善が見込めるため。"
            ),
            expected_impact=(
                "検索結果からのCTR改善（docs/improvements にベースライン固定の上で検証）"
            ),
            reply_hint="「案1を実装して」と返信",
        )
        if low_ctr
        else AiImprovementProposal(
            id="1",
            title="都道府県ページのメタ説明文と冒頭サマリーに掲載物件数・最安価格・補助制度件数を明示",
            reason=(
                "検索結果で他サイトや自治体一覧と並んだ際、"
                "横断比較できる具体的な件数と価格が見える方が選ばれやすいため。"
            ),
            expected_impact="都道府県ページの検索CTRと回遊率の向上",
            reply_hint="「案1を実装して」と返信",
        )
    )

    p2 = (
        AiImprovementProposal(
            id="2",
            title="市町村・物件ページの『所有者の方へ（/owners/）』導線に補助制度件数を添える",
            reason=(
                f"現在の `/owners/` 到達率は {kpi.owners_reach_pct}%"
                f"（{kpi.owners_pv:,} PV）であり、『この地域で使える補助制度と手放し方の流れ』と"
                "事実ベースで示すことで所有者の遷移動機が高まるため。"
            ),
            expected_impact="/owners/ および県別所有者ページへの到達率向上",
            reply_hint="「案2を実装して」と返信",
        )
        if kpi.owners_reach_pct < 5.0
        else AiImprovementProposal(
            id="2",
            title="/owners/ ページの選択肢フローから各相談枠へのページ内誘導を整理",
            reason=(
                f"`/owners/` に {kpi.owners_pv:,} PV 到達している一方、"
                f"広告クリックは {kpi.ad_clicks} 回であり、"
                "課題別の相談先比較を見やすくする余地があるため。"
            ),
            expected_impact="/owners/ 到達ユーザーの相談枠クリック率（CTR）改善",
            reply_hint="「案2を実装して」と返信",
        )
    )

    p3 = (
        AiImprovementProposal(
            id="3",
            title="スマホ閲覧向けに物件・市町村ページの公式リンク＆補助金セクション移動バーを最適化",
            reason=(
                f"モバイル比率が {data.devices.mobile_pct}% と高く、"
                "縦長ページでも一次情報（自治体公式）へ迷わず進めるUIが有効なため。"
            ),
            expected_impact="スマホユーザーの自治体公式ページ送客率と回遊性の向上",
            reply_hint="「案3を実装して」と返信",
        )
        if data.devices.mobile_pct >= 50
        else AiImprovementProposal(
            id="3",
            title="トップ・都道府県ページから『無償譲渡・100万円未満・補助金あり』物件への導線改善",
            reason=(
                "検索流入ユーザーが価格帯や補助制度の有無を軸に横断比較しやすくすることで、"
                "複数自治体の物件閲覧が増えるため。"
            ),
            expected_impact="1訪問あたり閲覧ページ数と自治体公式リンク送客数の増加",
            reply_hint="「案3を実装して」と返信",
        )
    )

    return AiAnalystCommentary(
        provider="rule-based",
        headline=headline,
        detailed_analysis="".join(analysis),
        proposals=[p1, p2, p3],
    )


def _build_analyst_prompt(ws: Workspace, data: AnalyticsReportData) -> str:
    templates_list = sorted(
        p.relative_to(ws.templates_dir).as_posix() for p in ws.templates_dir.rglob("*.html")
    )
    compact_payload = {
        "reportType": data.report_type,
        "periodLabelJa": data.period_label_ja,
        "previousLabelJa": data.previous_label_ja,
        "sourcesStatus": data.sources_status,
        "kpi": {
            "trafficSource": data.kpi.traffic_source_label,
            "pageViews": data.kpi.page_views,
            "uniqueVisitors": data.kpi.unique_visitors,
            "pvDeltaPct": data.kpi.pv_delta_pct,
            "searchClicks": data.kpi.search_clicks,
            "searchImpressions": data.kpi.search_impressions,
            "searchCtrPct": data.kpi.search_ctr_pct,
            "searchAvgPosition": data.kpi.search_avg_position,
            "ownersPv": data.kpi.owners_pv,
            "ownersReachPct": data.kpi.owners_reach_pct,
            "officialLinkClicks": data.kpi.official_link_clicks,
            "adClicks": data.kpi.ad_clicks,
        },
        "peakHourJst": {
            "hour": data.peak_hour,
            "pv": data.peak_hour_pv,
            "sharePct": data.peak_hour_share_pct,
        },
        "pageKindShares": [
            {"kind": k, "pv": n, "sharePct": pct} for k, n, pct in data.page_kind_shares
        ],
        "topPages": [vars(p) for p in data.top_pages[:8]],
        "lowCtrPages": [
            {
                "path": p.path,
                "impressions": p.impressions,
                "clicks": p.clicks,
                "ctrPct": p.ctr_pct,
                "position": p.position,
            }
            for p in data.low_ctr_pages[:6]
        ],
        "topQueries": [
            {
                "query": q.query,
                "impressions": q.impressions,
                "clicks": q.clicks,
                "ctrPct": q.ctr_pct,
                "position": q.position,
            }
            for q in data.top_queries[:8]
        ],
        "placements": [vars(p) for p in data.placements],
        "devices": vars(data.devices),
        "referrers": [vars(r) for r in data.referrers],
        "indexProgress": {
            "indexed": data.indexed_urls,
            "inspected": data.inspected_urls,
            "submitted": data.submitted_urls,
            "notIndexedTop": data.not_indexed_top,
        },
    }

    return "\n".join(
        [
            "あなたは全国の自治体空き家バンク横断検索サイト「空き家アトラス (akiya-atlas.com)」"
            "専属のデータアナリスト兼シニアPython/フロントエンドエンジニアです。",
            "以下のアクセス解析・検索パフォーマンス・アフィリエイト枠クリックJSONと、"
            "このプロジェクトの厳格な設計規約を踏まえ、日本語でJSONスキーマ通りに回答してください。",
            "",
            "【出力条件】",
            "- headline: 今回の状況を1文（60文字前後）で端的に要約",
            "- detailedAnalysis: アクセス傾向・検索流入(CTR/順位)・ページ種別・"
            "/owners/到達率・広告クリックの分析を200〜320文字程度で解説",
            "- proposals: このサイトのコード（pages.py / templates / static）を改修して実装できる"
            "具体的な改善案をちょうど3件（idは '1', '2', '3'、"
            "replyHintは「『案1を実装して』と返信」の形式）",
            "- ファイル編集やコマンド実行は一切せず、分析JSONの返却のみを行うこと",
            "",
            "【絶対に守るべきサイト規約（違反する提案は禁止）】",
            "1. 物件の写真や詳細本文の転載は禁止（要約120字以内＋数値＋自治体公式リンクのみ）。"
            "実在物件のAI画像生成も禁止。",
            "2. 持っていないデータをあるように見せない。価格・面積等のLLM推測は禁止。",
            "3. アフィリエイト広告は `/owners/`（および `/owners/<県>/`）にのみ設置可能。"
            "物件・市町村・都道府県・トップページに広告リンクを置く提案は絶対禁止"
            "（それらのページからは `/owners/` への内部導線のみ改善可）。"
            "広告リンクは必ず `/go/<案件>/<枠>/` 経由で冒頭に広告表記が必要。",
            "4. すでに実装済みの機能（基本的なsitemap.xml/robots.txt、JSON-LD WebSite、"
            "Cloudflare RUM自動挿入、GA4タグ・オプトアウト・クリック計測、"
            "市町村タイトルの件数表示 0001）と同じ重複提案はしないこと。",
            f"現在のテンプレート一覧: {json.dumps(templates_list, ensure_ascii=False)}",
            "",
            "【集計データ】",
            json.dumps(compact_payload, ensure_ascii=False),
        ]
    )


def _try_extract_json(text: str) -> Any:
    trimmed = text.strip()
    if not trimmed:
        return None
    try:
        return json.loads(trimmed)
    except ValueError:
        m = re.search(r"\{[\s\S]*\}", trimmed)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


def _normalize_commentary(raw: Any, provider: str) -> AiAnalystCommentary | None:
    if not isinstance(raw, dict):
        return None
    headline = str(raw.get("headline") or "").strip()
    detailed = str(raw.get("detailedAnalysis") or "").strip()
    raw_props = raw.get("proposals")
    if not isinstance(raw_props, list):
        return None

    proposals: list[AiImprovementProposal] = []
    for idx, item in enumerate(raw_props[:3]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        reason = str(item.get("reason") or "").strip()
        impact = str(item.get("expectedImpact") or "").strip()
        hint = str(item.get("replyHint") or f"「案{idx + 1}を実装して」と返信").strip()
        if title and reason:
            proposals.append(
                AiImprovementProposal(
                    id=str(item.get("id") or idx + 1),
                    title=title,
                    reason=reason,
                    expected_impact=impact or "検索流入・回遊率・送客効率の改善",
                    reply_hint=hint,
                )
            )

    if not headline or not detailed or not proposals:
        return None
    return AiAnalystCommentary(
        provider=provider,
        headline=headline,
        detailed_analysis=detailed,
        proposals=proposals,
    )


def _generate_via_agy(ws: Workspace, prompt: str) -> AiAnalystCommentary | None:
    if get_setting(ws.root, "AI_REPORT_USE_AGY").lower() == "false":
        return None
    agy_bin = resolve_agy_binary(ws.root)
    if not agy_bin:
        return None
    try:
        proc = subprocess.run(
            [
                agy_bin,
                "-p",
                prompt,
                "--output-format",
                "json",
                "--json-schema",
                AI_COMMENTARY_JSON_SCHEMA,
                "--print-timeout",
                "90s",
                "--disable-slash-commands",
            ],
            cwd=str(ws.root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=105,
        )
        if proc.returncode != 0:
            return None
        envelope = _try_extract_json(proc.stdout)
        if not isinstance(envelope, dict):
            return None
        candidate = envelope.get("structured_output")
        if candidate is None and isinstance(envelope.get("response"), str):
            candidate = _try_extract_json(envelope["response"])
        return _normalize_commentary(candidate, "agy-cli")
    except (OSError, subprocess.SubprocessError):
        return None


def _generate_via_anthropic(ws: Workspace, prompt: str) -> AiAnalystCommentary | None:
    api_key = ws.secrets.anthropic_api_key or get_setting(ws.root, "ANTHROPIC_API_KEY")
    if not api_key:
        return None
    model = ws.site.llm.model or "claude-haiku-4-5"
    json_instruction = (
        "\n\n必ず以下のJSONスキーマに厳密に従うJSONオブジェクトのみを出力してください"
        f"（コードブロック不要）:\n{AI_COMMENTARY_JSON_SCHEMA}"
    )
    try:
        res = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 1800,
                "temperature": 0.2,
                "messages": [{"role": "user", "content": prompt + json_instruction}],
            },
            timeout=40.0,
        )
        if res.status_code != 200:
            return None
        blocks = res.json().get("content") or []
        text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict))
        return _normalize_commentary(_try_extract_json(text), "anthropic-api")
    except (httpx.HTTPError, ValueError):
        return None


def _generate_via_gemini(ws: Workspace, prompt: str) -> AiAnalystCommentary | None:
    api_key = get_setting(ws.root, "GEMINI_API_KEY")
    if not api_key:
        return None
    model = get_setting(ws.root, "GEMINI_MODEL", "gemini-2.5-flash")
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    try:
        res = httpx.post(
            endpoint,
            params={"key": api_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "temperature": 0.3,
                },
            },
            timeout=35.0,
        )
        if res.status_code != 200:
            return None
        candidates = res.json().get("candidates") or []
        if not candidates:
            return None
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        text = str(parts[0].get("text") or "") if parts else ""
        return _normalize_commentary(_try_extract_json(text), "gemini-api")
    except (httpx.HTTPError, ValueError):
        return None


def generate_ai_report_commentary(
    ws: Workspace, data: AnalyticsReportData
) -> AiAnalystCommentary:
    """AI アナリスト総評と改善提案①②③を生成する（多段フォールバック付き）。"""
    prompt = _build_analyst_prompt(ws, data)

    for generator in (_generate_via_agy, _generate_via_anthropic, _generate_via_gemini):
        result = generator(ws, prompt)
        if result is not None:
            return result

    return build_rule_based_commentary(data)
