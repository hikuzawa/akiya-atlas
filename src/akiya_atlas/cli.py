"""`akiya-atlas` コマンド。sitemill の CLI にこのサービス固有のコマンドを足して起動する。

- `expand <都道府県>`: 全市町村を自動発見し、運営主体を確認できたものを sources に採用する
- `rediscover <都道府県> --code ...`: 指定した市町村だけ候補を選び直す（誤採用の再評価）
- `heal` / `crawl` / `extract` / `build` / `run` / `recheck` などは sitemill のものをそのまま使う
  （運営主体の確かめ直しは `sitemill recheck` とサービスのフック。ADR 0018 の 09-30 の追記）
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated

import typer


def _register(app: typer.Typer) -> None:
    from sitemill import commands
    from sitemill.settings import SecretsError

    from akiya_atlas import expand

    @app.command("expand")
    def expand_cmd(
        prefecture: Annotated[str, typer.Argument(help="都道府県名（例: 宮城県）")],
        limit: Annotated[int | None, typer.Option("--limit", help="評価する市町村数の上限")] = None,
        workers: Annotated[
            int | None, typer.Option("--workers", "-w", help="市町村（ホスト）単位の並列数")
        ] = None,
    ) -> None:
        """都道府県の全市町村を自動発見し、運営主体を確認できたものを sources に採用する。"""
        rt = commands.Runtime.open()
        with rt.client() as client:
            report = expand.discover_and_write(
                rt.ws, prefecture, limit=limit, client=client, workers=workers
            )
            requests = client.request_count
        typer.echo(
            f"{report.prefecture}: 対象={report.total} 既存スキップ={report.skipped_existing} "
            f"crawl={report.adopted_crawl} link_only={report.adopted_link_only} "
            f"pending={report.pending} requests={requests}"
        )

    @app.command("rediscover")
    def rediscover_cmd(
        prefecture: Annotated[str, typer.Argument(help="都道府県名")],
        code: Annotated[list[str], typer.Option("--code", "-c", help="市町村コード（6 桁）")],
    ) -> None:
        """指定した市町村だけ候補を選び直し、findings と sources/review を書き直す。"""
        rt = commands.Runtime.open()
        with rt.client() as client:
            for line in expand.rediscover_codes(rt.ws, prefecture, code, client=client):
                typer.echo(line)

    @app.command("subsidy-pages")
    def subsidy_pages_cmd(
        prefecture: Annotated[str, typer.Argument(help="都道府県名")],
        limit: Annotated[
            int, typer.Option("--limit", help="1 自治体あたりに拾うページ数の上限")
        ] = 4,
        workers: Annotated[
            int, typer.Option("--workers", help="市町村の並列数（既定は site.toml の max_workers）")
        ] = 0,
        code: Annotated[
            list[str] | None,
            typer.Option(
                "--code", "-c", help="この市町村コードだけ見る（複数可。省略時は県内すべて）"
            ),
        ] = None,
    ) -> None:
        """空き家バンクのページから補助制度のページを見つけ、巡回の対象に足す。"""
        rt = commands.Runtime.open()
        with rt.client() as client:
            lines = expand.collect_subsidy_pages(
                rt.ws,
                prefecture,
                client=client,
                limit=limit,
                workers=workers or rt.ws.site.crawl.max_workers,
                codes=set(code) if code else None,
            )
        for line in lines:
            typer.echo(line)

    @app.command("subsidy-backfill")
    def subsidy_backfill_cmd(
        only: Annotated[
            list[str] | None,
            typer.Option("--only", help="県名・スラッグ・2 桁コード（省略時は全県）"),
        ] = None,
        limit: Annotated[
            int, typer.Option("--limit", help="1 自治体あたりに拾うページ数の上限")
        ] = 4,
        force: Annotated[bool, typer.Option("--force", help="済みの県もやり直す")] = False,
        status: Annotated[bool, typer.Option("--status", help="進捗だけ出す")] = False,
        workers: Annotated[
            int, typer.Option("--workers", help="市町村の並列数（既定は site.toml の max_workers）")
        ] = 0,
    ) -> None:
        """県ごとに 補助制度のページの探索 → 巡回 → 抽出 を回す（再開可能）。"""
        from akiya_atlas import subsidy_backfill

        rt = commands.Runtime.open()
        if status:
            for line in subsidy_backfill.status_table(rt.ws):
                typer.echo(line)
            return
        subsidy_backfill.run_subsidy_backfill(
            rt, only=only, limit=limit, force=force, workers=workers or None, echo=typer.echo
        )

    @app.command("official-urls")
    def official_urls_cmd(
        prefecture: Annotated[str, typer.Argument(help="都道府県名")],
        page_url: Annotated[str, typer.Argument(help="県サイトの市町村リンク集ページの URL")],
        name: Annotated[str, typer.Option("--name", help="出典名（例: 香川県内市町リンク）")] = "",
    ) -> None:
        """県の市町村リンク集から code→公式URL の対応表を作り data/reference/ に保存する。"""
        from akiya_atlas import reference

        rt = commands.Runtime.open()
        with rt.client() as client:
            table = reference.build_official_urls(
                rt.ws, prefecture, page_url, client=client, name=name
            )
        typer.echo(
            f"{table.prefecture}: 対応 {len(table.matched)} 件・未対応 {len(table.unmatched)} 件 "
            f"→ data/reference/{table.slug}_official_urls.json"
        )
        for n in table.unmatched:
            typer.echo(f"  未対応: {n}（候補ドメインの推測で解決できなければ pending になる）")
        for n in table.ambiguous:
            typer.echo(f"  同名あり: {n}（取り違えを避けるため対応づけない）")
        for n in table.duplicates:
            typer.echo(f"  重複: {n}")
        for n in table.ignored:
            typer.echo(f"  無視: {n}")

    @app.command("weekly-report")
    def weekly_report_cmd(
        days: Annotated[int, typer.Option("--days", help="さかのぼる日数")] = 7,
        save: Annotated[
            bool, typer.Option("--save/--no-save", help="data/runs に記録を残す")
        ] = True,
        source: Annotated[
            str, typer.Option("--source", help="ci（日次のみ）/ local（手元のみ）/ all")
        ] = "ci",
        repo: Annotated[
            str,
            typer.Option(
                "--repo", help="Actions の実行時間を集計する owner/repo（既定は GH_REPO）"
            ),
        ] = "",
    ) -> None:
        """日次パイプラインの直近 N 日をまとめる（実行時間・差分・費用・自己修復・取り下げ）。"""
        from akiya_atlas import weekly

        rt = commands.Runtime.open()
        for line in weekly.report(rt.ws, days=days, source=source, repo=repo or None):
            typer.echo(line)
        # 月の見込みは report の中で 1 つだけ出す（Actions は API の実行時間、LLM は別の節）。
        # ここで data/runs から別の見込みを出すと、同じ報告に 2 つの数字が並んで読み違える
        if save:
            typer.echo(f"記録: {weekly.write_snapshot(rt.ws, days=days, source=source).name}")

    @app.command("improvement-report")
    def improvement_report_cmd(
        baseline: Annotated[Path, typer.Argument(help="docs/improvements/NNNN-baseline.json")],
        start: Annotated[str, typer.Option("--from", help="変更後の期間の初日（YYYY-MM-DD）")],
        end: Annotated[str, typer.Option("--to", help="変更後の期間の最終日（YYYY-MM-DD）")],
    ) -> None:
        """改善の手動検証。変更前に固定したページの組で、変更後の検索の数字を並べる。"""
        from datetime import date

        from akiya_atlas import improvements

        rt = commands.Runtime.open()
        lines = improvements.compare(
            rt.ws, baseline, date.fromisoformat(start), date.fromisoformat(end)
        )
        for line in lines:
            typer.echo(line)

    @app.command("takedowns")
    def takedowns_cmd(
        repo: Annotated[
            str, typer.Option("--repo", help="Issue を読むリポジトリ（owner/name）")
        ] = "hikuzawa/akiya-atlas",
        limit: Annotated[int, typer.Option("--limit", help="読む Issue の上限")] = 100,
    ) -> None:
        """取り下げ依頼の Issue を読み、非表示にするページの一覧を更新する。

        takedown ラベルだけを対象にする。needs-human と municipality は数えるだけで何もしない。
        """
        import os

        from akiya_atlas import takedown
        from akiya_atlas.data import Dataset
        from akiya_atlas.pages import hidden_listing_counts

        rt = commands.Runtime.open()
        result = takedown.sync(rt.ws, repo, limit=limit)
        # どの依頼で何ページ隠れるかを必ず出す。静かに効くと、隠しすぎに誰も気づけない
        # （ADR 0016 追記）
        counts = hidden_listing_counts(Dataset.load(rt.ws), tuple(t.path for t in result.items))
        in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
        typer.echo(
            f"取り下げにより {sum(counts.values())} ページを非表示（依頼 {len(result.items)} 件）"
        )
        # 公開リポジトリの実行ログは誰でも読める。CI では隠した物件のパスを出さない
        for t in result.items:
            where = "" if in_ci else f" {t.path}"
            typer.echo(f"  #{t.issue}{where}: {counts.get(t.path, 0)} ページ")
        for t in result.unscoped:
            where = "" if in_ci else f"（{t.path}）"
            msg = (
                f"取り下げ依頼 #{t.issue}{where} の対象は物件か市町村のページではないため、"
                "自動では隠さない。対象を確かめて Issue の URL を直す"
            )
            typer.echo(f"::warning::{msg}" if in_ci else f"  ! {msg}")
        # 実行のページ（Actions の要約）にも同じ数を出す。ログは誰も読まない
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            from akiya_atlas.weekly import TakedownScope, takedown_lines

            scope = TakedownScope(
                pages=sum(counts.values()),
                per_request=[(t.issue, counts.get(t.path, 0)) for t in result.items],
                unscoped=len(result.unscoped),
                other_issues=dict(result.other_issues),
            )
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write("### 取り下げ\n\n" + "\n".join(takedown_lines(scope)) + "\n\n")
        for name, n in sorted(result.other_issues.items()):
            typer.echo(f"  （{name} の開いている Issue {n} 件は読むだけ）")

    @app.command("renormalize-records")
    def renormalize_records_cmd(
        apply_: Annotated[
            bool, typer.Option("--apply", help="書き換える（省略時は内容を出すだけ）")
        ] = False,
    ) -> None:
        """物件番号の正規化を改めたあと、保存済みレコードの id を付け直し、割れた物件をまとめる。"""
        from akiya_atlas import renormalize

        rt = commands.Runtime.open()
        result = renormalize.plan(rt.ws)
        if result.empty:
            typer.echo("付け直すレコードは無い")
            return
        for source in sorted(set(result.renamed) | set(result.merged)):
            typer.echo(
                f"{source}: id を付け直す {result.renamed.get(source, 0)} 件 / "
                f"同じ物件をまとめる {result.merged.get(source, 0)} 件"
            )
        if apply_:
            typer.echo(f"書き換えた: {renormalize.apply(result)} ファイル")
        else:
            typer.echo("（--apply で書き換える）")

    @app.command("subsidy-deadlines")
    def subsidy_deadlines_cmd(
        apply_: Annotated[
            bool, typer.Option("--apply", help="書き換える（省略時は内容を出すだけ）")
        ] = False,
    ) -> None:
        """保存済みの募集期間の引用から、補助制度の締切を読み直す（LLM は呼ばない）。"""
        from datetime import UTC, datetime

        from sitemill.clock import jst_today

        from akiya_atlas import publish_check, subsidies

        rt = commands.Runtime.open()
        sources, _ = publish_check.load(rt.ws)
        result = subsidies.reparse_deadlines(rt.ws, sources, now=datetime.now(UTC), apply=apply_)
        today = jst_today().isoformat()

        def state(d: str | None) -> str:
            return "不明" if d is None else ("募集終了" if d < today else "受付中")

        moves: dict[tuple[str, str], int] = {}
        for c in result.changes:
            key = (state(c.before), state(c.after))
            moves[key] = moves.get(key, 0) + 1
            typer.echo(
                f"{c.source_id} {c.name[:24]}: {c.before} → {c.after}  「{c.period_text[:60]}」"
            )
        typer.echo("")
        for (a, b), n in sorted(moves.items()):
            typer.echo(f"{a} → {b}: {n} 件")
        typer.echo(
            f"変更 {len(result.changes)} 件 / 本文と照合できず値にしない {result.unverified} 件"
            f" / 本文のキャッシュが無い {result.no_cache} 件"
        )
        if not apply_:
            typer.echo("（--apply で書き換える）")

    @app.command("backfill")
    def backfill_cmd(
        only: Annotated[
            list[str] | None,
            typer.Option("--only", help="対象の都道府県（名・スラッグ・2 桁コード）。省略時は全県"),
        ] = None,
        workers: Annotated[int | None, typer.Option("--workers", "-w", help="並列数")] = None,
        force: Annotated[bool, typer.Option("--force", help="済みの工程もやり直す")] = False,
        stages: Annotated[
            str, typer.Option("--stages", help="実行する工程（カンマ区切り）")
        ] = "discover,crawl,extract,heal",
        status: Annotated[bool, typer.Option("--status", help="進捗を表示して終了")] = False,
    ) -> None:
        """全国バックフィル。県ごとに 発見→巡回→抽出→自己修復 を回す（再開可能）。"""
        from akiya_atlas import backfill

        rt = commands.Runtime.open()
        if status:
            for line in backfill.status_table(rt.ws, only):
                typer.echo(line)
            return
        wanted = tuple(s.strip() for s in stages.split(",") if s.strip())
        try:
            backfill.run_backfill(
                rt, only=only, workers=workers, force=force, stages=wanted, echo=typer.echo
            )
        except SecretsError as e:
            typer.echo(f"停止: {e}", err=True)
            raise typer.Exit(code=3) from e

    @app.command("ad-check")
    def ad_check_cmd(
        dist: Annotated[Path, typer.Option("--dist", help="検査する生成物のディレクトリ")] = Path(
            "dist"
        ),
    ) -> None:
        """広告掲載の検査（ADR 0010）。広告表記の有無と位置、/go/ 経由、宣言との一致を確かめる。

        CI では build の直後に走る。1 件でも問題があれば 1 で終了してビルドを止める。
        """
        from akiya_atlas import ad_check

        problems, summary = ad_check.check(dist)
        if problems:
            typer.echo(f"広告掲載の検査に失敗（{len(problems)} 件）:", err=True)
            for msg in problems[:50]:
                typer.echo(f"  - {msg}", err=True)
            if len(problems) > 50:
                typer.echo(f"  ... 他 {len(problems) - 50} 件", err=True)
            raise typer.Exit(code=1)
        typer.echo(f"広告掲載の検査 OK: {summary}")

    @app.command("publish-check")
    def publish_check_cmd(
        dist: Annotated[Path, typer.Option("--dist", help="検査する生成物のディレクトリ")] = Path(
            "dist"
        ),
    ) -> None:
        """公開直前の性質の検査（ADR 0016）。

        巡回をやめた自治体の物件・固定した扱い・取り下げ・巡回数を確かめる。

        CI では広告掲載の検査の直後、配置の前に走る。1 件でも破れていれば 1 で終了して配置を止める。
        """
        from akiya_atlas import publish_check

        rt = commands.Runtime.open()
        problems, summary = publish_check.check(rt.ws, dist)
        if problems:
            typer.echo(f"公開前の性質の検査に失敗（{len(problems)} 件）:", err=True)
            for msg in problems[:50]:
                typer.echo(f"  - {msg}", err=True)
            if len(problems) > 50:
                typer.echo(f"  ... 他 {len(problems) - 50} 件", err=True)
            raise typer.Exit(code=1)
        typer.echo(f"公開前の性質の検査 OK: {summary}")

    @app.command("ad-urls")
    def ad_urls_cmd(
        offer: Annotated[
            str | None, typer.Option("--offer", help="案件 ID で絞り込む（例: kaitai-110）")
        ] = None,
        dist: Annotated[Path, typer.Option("--dist", help="読む生成物のディレクトリ")] = Path(
            "dist"
        ),
    ) -> None:
        """ASP に届け出る掲載 URL の一覧を出す（反映後に人が提出する）。"""
        from akiya_atlas import ad_check, affiliates

        rt = commands.Runtime.open()
        rows = ad_check.ad_urls(dist, rt.ws.site.base_url, offer_id=offer)
        if not rows:
            typer.echo("掲載中の広告はありません（計測 URL が入っていない、または未ビルド）")
            return
        current = ""
        for item, url in rows:
            if item.id != current:
                current = item.id
                asp = affiliates.asp_of(item)
                if asp is None:
                    where = "ASP の管理画面"
                elif asp.submit_label:
                    where = f"{asp.name} の{asp.submit_label}"
                else:
                    where = f"{asp.name}（掲載 URL の個別届け出は不要）"
                typer.echo("")
                head = f"{item.name or item.label}（{item.id} / プログラム {item.program_id}）"
                typer.echo(f"# {head}")
                typer.echo(f"# 提出先: {where}")
            typer.echo(url)

    @app.command("analytics-report")
    def analytics_report_cmd(
        report_type: Annotated[
            str, typer.Option("--type", help="daily / weekly / monthly")
        ] = "daily",
        current: Annotated[
            bool, typer.Option("--current", help="前期確定分ではなく当期（今日・今週・今月）を集計")
        ] = False,
        send: Annotated[
            bool, typer.Option("--send", help="Gmail / SMTP で実際に HTML メールを送信する")
        ] = False,
        force: Annotated[
            bool, typer.Option("--force", help="送信済み期間でも強制的に再送する")
        ] = False,
        preview: Annotated[
            Path | None, typer.Option("--preview", help="生成した HTML メールをファイルに書き出す")
        ] = None,
        no_ai: Annotated[
            bool, typer.Option("--no-ai", help="LLM / agy を呼ばずルールベース分析のみにする")
        ] = False,
    ) -> None:
        """GA4 アクセス解析レポート（PV・送客・広告枠クリック + AI提案）を生成・送信する。"""
        from akiya_atlas.analytics_report import (
            ReportRangeMode,
            ReportType,
            build_analytics_report_data,
        )
        from akiya_atlas.host_ai_agent import AgentStateStore, send_scheduled_or_manual_report
        from akiya_atlas.report_email import render_analytics_report_email

        if report_type not in ("daily", "weekly", "monthly"):
            typer.echo("--type は daily / weekly / monthly のいずれかを指定してください", err=True)
            raise typer.Exit(code=2)

        rt = commands.Runtime.open()
        rtype: ReportType = report_type  # type: ignore[assignment]
        mode: ReportRangeMode = "current" if current else "previous"

        if send:
            store = AgentStateStore(rt.ws.root / "logs" / "ai_agent.db")
            sent, info = send_scheduled_or_manual_report(
                rt.ws, store, rtype, mode=mode, force=force, with_ai=not no_ai
            )
            if sent:
                typer.echo(f"メール送信完了: {rtype} ({mode}) -> {info}")
                return
            if info == "already_sent":
                typer.echo("この期間のレポートは既に送信済みです（再送する場合は --force）")
                return
            typer.echo(f"メール送信失敗: {info}", err=True)
            raise typer.Exit(code=1)

        data = build_analytics_report_data(rt.ws, rtype, mode, with_ai=not no_ai)
        subject, html, text = render_analytics_report_email(data)
        if preview is not None:
            preview.parent.mkdir(parents=True, exist_ok=True)
            preview.write_text(html, encoding="utf-8")
            typer.echo(f"HTML プレビューを保存しました: {preview}")
        typer.echo(subject)
        typer.echo("")
        typer.echo(text)

    @app.command("kpi-json")
    def kpi_json_cmd(
        report_type: Annotated[
            str, typer.Option("--type", help="daily / weekly / monthly")
        ] = "daily",
        current: Annotated[
            bool, typer.Option("--current", help="前期確定分ではなく当期を集計")
        ] = False,
    ) -> None:
        """統括 PM（portfolio-pm）向けに GA4 KPI と直近同期結果を JSON 出力する。"""
        import json

        from akiya_atlas.analytics_report import (
            ReportRangeMode,
            ReportType,
            build_analytics_report_data,
        )
        from akiya_atlas.host_ai_agent import AgentStateStore

        if report_type not in ("daily", "weekly", "monthly"):
            typer.echo("--type は daily / weekly / monthly のいずれかを指定してください", err=True)
            raise typer.Exit(code=2)

        rt = commands.Runtime.open()
        rtype: ReportType = report_type  # type: ignore[assignment]
        mode: ReportRangeMode = "current" if current else "previous"
        data = build_analytics_report_data(rt.ws, rtype, mode, with_ai=False)

        db_path = rt.ws.root / "logs" / "ai_agent.db"
        latest_sync: dict[str, object] | None = None
        if db_path.is_file():
            latest_sync = AgentStateStore(db_path).get_latest_data_sync_run()

        payload = {
            "projectId": "akiya-atlas",
            "projectName": "空き家アトラス",
            "siteUrl": data.site_url,
            "reportType": data.report_type,
            "periodKey": data.period_key,
            "periodLabelJa": data.period_label_ja,
            "previousLabelJa": data.previous_label_ja,
            "ga4Status": data.ga4_status,
            "ga4Error": data.ga4_error,
            "pageViews": data.kpi.page_views,
            "prevPageViews": data.kpi.prev_page_views,
            "pvDeltaPct": data.kpi.pv_delta_pct,
            "uniqueVisitors": data.kpi.unique_visitors,
            "sessions": data.kpi.sessions,
            "officialLinkClicks": data.kpi.official_link_clicks,
            "officialCtrPct": data.kpi.official_ctr_pct,
            "ownersPv": data.kpi.owners_pv,
            "ownersReachPct": data.kpi.owners_reach_pct,
            "ownerCtaClicks": data.kpi.owner_cta_clicks,
            "adClicks": data.kpi.ad_clicks,
            "ownersAdCtrPct": data.kpi.owners_ad_ctr_pct,
            "mobilePct": data.devices.mobile_pct,
            "topPages": [
                {
                    "path": p.path,
                    "kindLabel": p.kind_label,
                    "pageViews": p.page_views,
                    "activeUsers": p.active_users,
                    "sharePct": p.share_pct,
                }
                for p in data.top_pages[:10]
            ],
            "referrers": [
                {
                    "source": r.source,
                    "labelJa": r.label_ja,
                    "count": r.count,
                    "sharePct": r.share_pct,
                }
                for r in data.referrers[:6]
            ],
            "latestSync": latest_sync,
        }
        typer.echo(json.dumps(payload, ensure_ascii=False))

    @app.command("agy-sync")
    def agy_sync_cmd(
        source: Annotated[
            list[str] | None,
            typer.Option("--source", "-s", help="対象の自治体 source_id（省略時は全巡回対象）"),
        ] = None,
        limit: Annotated[
            int | None,
            typer.Option("--limit", help="1回あたりに agy で抽出する最大ページ数"),
        ] = None,
        skip_crawl: Annotated[
            bool, typer.Option("--skip-crawl", help="巡回を省き未抽出ページの再開から行う")
        ] = False,
        accept_guard: Annotated[
            bool, typer.Option("--accept-guard", help="公開前の歯止め基準を更新して通す")
        ] = False,
        push: Annotated[
            bool, typer.Option("--push/--no-push", help="data 変更を GitHub main に push する")
        ] = True,
        deploy: Annotated[
            bool,
            typer.Option("--deploy/--no-deploy", help="Cloudflare Pages 本番反映を起動する"),
        ] = True,
    ) -> None:
        """API不要・Antigravity (agy) で巡回→抽出→自己修復→ビルド→検査→反映を実行する。"""
        from akiya_atlas.agy_pipeline import run_agy_daily_pipeline

        rt = commands.Runtime.open()
        res = run_agy_daily_pipeline(
            rt,
            source_ids=source or None,
            extract_limit=limit,
            skip_crawl=skip_crawl,
            accept_guard=accept_guard,
            push=push,
            deploy=deploy,
        )
        typer.echo(
            f"[{res.status}] crawled={res.crawled_pages} extracted={res.extracted_pages} "
            f"items={res.extracted_items} remaining={res.remaining_pending} "
            f"pages={res.built_pages} sha={res.commit_sha or '-'} deploy={res.deploy_note}"
        )
        if not source and push and res.status == "succeeded":
            db_path = rt.ws.root / "logs" / "ai_agent.db"
            if db_path.is_file():
                from datetime import UTC, datetime

                from akiya_atlas.host_ai_agent import JST, AgentStateStore

                day_key = datetime.now(UTC).astimezone(JST).date().isoformat()
                AgentStateStore(db_path).upsert_data_sync_run(
                    day_key=day_key,
                    status="succeeded",
                    crawled_pages=res.crawled_pages,
                    extracted_pages=res.extracted_pages,
                    extracted_items=res.extracted_items,
                    remaining_pending=res.remaining_pending,
                    commit_sha=res.commit_sha,
                    deploy_note=res.deploy_note,
                    attempts=1,
                )
        if res.error:
            typer.echo(f"詳細: {res.error}", err=res.status != "quota_paused")
        if res.status in ("failed", "guard_blocked"):
            raise typer.Exit(code=1)

    @app.command("ai-agent")
    def ai_agent_cmd(
        check_only: Annotated[
            bool, typer.Option("--check-only", help="環境診断のみ表示して終了する")
        ] = False,
        poll_once: Annotated[
            bool,
            typer.Option("--poll-once", help="定時更新・レポート送信・IMAPチェックを1回だけ実行"),
        ] = False,
    ) -> None:
        """24時間常駐 AI エージェント（agy日次自動更新 & GA4レポート配信 & 返信改修）を起動する。"""
        from akiya_atlas.host_ai_agent import print_agent_diagnostics, run_agent_loop

        rt = commands.Runtime.open()
        if check_only:
            print_agent_diagnostics(rt.ws)
            return
        run_agent_loop(rt.ws, poll_once=poll_once)


def main() -> None:
    from sitemill.cli import app

    # Windows の既定は cp932 で、表に出る記号（全角ダッシュなど）で落ちる。
    # 手順書は手元での実行を前提にしているので、出力を UTF-8 に寄せる
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    root = Path(__file__).resolve().parents[2]
    if (root / "site.toml").is_file() and "--root" not in sys.argv:
        os.chdir(root)
    _register(app)
    app()
