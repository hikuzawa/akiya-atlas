"""API キー不要・Antigravity (`agy`) 専用の自治体巡回・抽出・検査・本番反映パイプライン。

Raspberry Pi 5 等の常駐ホスト上で外部の有料 LLM API（`ANTHROPIC_API_KEY` 等）を一切使わずに、
以下の日次データ更新フローを一気通貫で実行する:
1. Crawl（自治体サイトの巡回・差分検知）
2. Extract（`AgyLLMProvider` による物件・補助制度の構造化抽出、クォータ到達時は自動一時停止＆再開）
3. Heal（掲載 0 件自治体の自己修復・再巡回抽出）
4. Recheck（確認日の古い順の運営主体再確認）
5. Build & 公開前検査（公開URL・`ad-check`・`publish-check`・`sitemill guard`）
6. Git コミット・`origin/main` への push・Cloudflare Pages 本番配置
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sitemill import commands
from sitemill.build.site import SiteBuilder
from sitemill.diff.state import CrawlState
from sitemill.extract.llm.base import LLMProvider
from sitemill.metrics.reports import new_report, save_report
from sitemill.models import RunReport
from sitemill.settings import Workspace

from akiya_atlas import ad_check, publish_check
from akiya_atlas.agy_provider import make_agy_provider
from akiya_atlas.env_config import MailerSettings, get_setting, resolve_adsense_client_id

DATA_COMMIT_PATHS = (
    "data/state",
    "data/records",
    "data/runs",
    "data/subsidies",
    "data/sources",
    "data/review",
    "data/reference/takedowns.json",
)
DEFAULT_DAILY_EXTRACT_LIMIT = 20
TEMPLATE_ENV_DEFAULTS: dict[str, Any] = {
    "has_simulation_hub": False,
    "allow_adsense": True,
}


@dataclass
class AgySyncResult:
    """`run_agy_daily_pipeline` の実行結果サマリー。"""

    status: str  # "succeeded" | "quota_paused" | "guard_blocked" | "failed"
    crawled_pages: int = 0
    extracted_pages: int = 0
    extracted_items: int = 0
    remaining_pending: int = 0
    heal_checked: int = 0
    built_pages: int = 0
    quota_reset_seconds: int | None = None
    commit_sha: str = ""
    pushed: bool = False
    deploy_note: str = ""
    error: str = ""


def _run_git_or_cli(
    cwd: Path,
    args: list[str],
    *,
    timeout: int = 180,
    check: bool = True,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        args,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        cmd_head = " ".join(args[:4])
        raise RuntimeError(f"`{cmd_head}` failed (exit {proc.returncode}):\n{detail[-1000:]}")
    return proc


def run_heal_with_provider(
    rt: commands.Runtime,
    provider: LLMProvider,
    *,
    source_ids: list[str] | None = None,
    extract_workers: int = 1,
) -> RunReport:
    """`sitemill.commands.cmd_heal` 相当を任意の `LLMProvider`（`agy`）で実行する。"""
    report = new_report(rt.service.id, "heal")
    hook = getattr(rt.service, "heal", None)
    if hook is None:
        report.notes.append("サービスに heal フックが無いため何もしない")
        save_report(rt.ws.runs_dir, report)
        return report

    with rt.client() as client:
        result: dict[str, Any] = hook(rt.ws, client=client, source_ids=source_ids) or {}
        report.bump("heal", "requests", client.request_count)

    for line in result.get("changed", []):
        report.notes.append(str(line))
    recrawl = [str(s) for s in result.get("recrawl", [])]
    report.bump("heal", "checked", int(result.get("checked", 0)))
    report.bump("heal", "swapped", len(recrawl))
    report.bump("heal", "downgraded", len(result.get("downgraded", [])))

    if recrawl:
        crawl = commands.cmd_crawl(rt, recrawl, force=True)
        extract = commands.cmd_extract(
            rt,
            recrawl,
            limit=None,
            provider=provider,
            workers=max(1, extract_workers),
        )
        for key in ("fetched", "errors"):
            report.bump("recrawl", key, crawl.stages.get("crawl", {}).get(key, 0))
        for key in ("pages", "items"):
            report.bump("recrawl", key, extract.stages.get("extract", {}).get(key, 0))
        report.errors.extend(crawl.errors + extract.errors)

    save_report(rt.ws.runs_dir, report)
    return report


def _check_public_urls(ws: Workspace) -> list[str]:
    script_path = ws.root / ".github" / "scripts" / "check_public_urls.py"
    if not script_path.is_file():
        return []
    spec = importlib.util.spec_from_file_location("check_public_urls", script_path)
    if spec is None or spec.loader is None:
        return []
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    problems, _ = mod.check(ws.root / "site.toml", ws.dist_dir, expect_base=ws.site.base_url)
    return list(problems)


def build_site_for_sync(rt: commands.Runtime, *, track_lastmod: bool = True) -> RunReport:
    """同期パイプライン用のビルドを実行し、Jinja2 グローバル既定値を安全に補完する。"""
    report = new_report(rt.service.id, "build")
    builder = SiteBuilder(rt.ws, rt.service, track_lastmod=track_lastmod)
    for key, default_val in TEMPLATE_ENV_DEFAULTS.items():
        builder.env.globals.setdefault(key, default_val)
    result = builder.build()
    adsense_id = resolve_adsense_client_id(rt.ws.root)
    if adsense_id:
        pub_id = adsense_id.removeprefix("ca-")
        (rt.ws.dist_dir / "ads.txt").write_text(
            f"google.com, {pub_id}, DIRECT, f08c47fec0942fa0\n",
            encoding="utf-8",
        )
    report.bump("build", "pages", result.pages)
    report.bump("build", "files", len(result.files))
    report.bump("build", "lastmod_changed", result.lastmod_changed)
    report.bump("build", "lastmod_added", result.lastmod_added)
    report.bump("build", "lastmod_kept", result.lastmod_kept)
    report.bump("build", "lastmod_relearned", result.lastmod_relearned)
    report.notes.extend(result.warnings)
    save_report(rt.ws.runs_dir, report)
    return report


def _deploy_dist(ws: Workspace, *, pushed: bool) -> str:
    """直接 Cloudflare Pages へ配置するか、GitHub Actions `deploy-only` を起動する。"""
    cf_token = ws.secrets.cloudflare_api_token or get_setting(ws.root, "CLOUDFLARE_API_TOKEN")
    cf_account = ws.secrets.cloudflare_account_id or get_setting(ws.root, "CLOUDFLARE_ACCOUNT_ID")
    npx_bin = shutil.which("npx")

    if cf_token and cf_account and npx_bin:
        res = _run_git_or_cli(
            ws.root,
            [
                npx_bin,
                "--yes",
                "wrangler@4",
                "pages",
                "deploy",
                str(ws.dist_dir),
                f"--project-name={ws.site.id}",
                "--branch=main",
            ],
            timeout=300,
            check=False,
            extra_env={
                "CLOUDFLARE_API_TOKEN": cf_token,
                "CLOUDFLARE_ACCOUNT_ID": cf_account,
            },
        )
        if res.returncode == 0:
            return "Cloudflare Pages へ直接デプロイ完了"

    if pushed:
        gh_bin = shutil.which("gh")
        if gh_bin:
            wf_res = _run_git_or_cli(
                ws.root,
                [
                    gh_bin,
                    "workflow",
                    "run",
                    "pipeline.yml",
                    "-f",
                    "mode=deploy-only",
                    "-f",
                    "deploy=true",
                ],
                timeout=30,
                check=False,
            )
            if wf_res.returncode == 0:
                return "GitHub Actions `pipeline (mode=deploy-only)` を起動済み"
            return "push 完了（`gh workflow run` の起動はスキップ）"
        return "push 完了（`gh` CLI 未検出のため手動または直接トークン設定でデプロイ）"

    return "未実行（push 未完了）"


def _commit_and_push_data(ws: Workspace) -> tuple[str, bool]:
    """変更された `data/` をシークレット検査の上でコミットし `origin/main` へ push する。"""
    root = ws.root
    cfg = MailerSettings.load(root)
    git_author = [
        "-c",
        "user.name=Akiya Atlas Agy Agent",
        "-c",
        f"user.email={cfg.smtp_user or 'sitemill-bot@users.noreply.github.com'}",
    ]
    existing_paths = [p for p in DATA_COMMIT_PATHS if (root / p).exists()]
    if not existing_paths:
        return "", False

    _run_git_or_cli(root, ["git", "add", "--", *existing_paths], timeout=30)
    diff_chk = _run_git_or_cli(
        root, ["git", "diff", "--cached", "--quiet"], timeout=15, check=False
    )
    if diff_chk.returncode == 0:
        return "", True

    _run_git_or_cli(root, ["uv", "run", "sitemill", "scan-secrets", "--staged"], timeout=90)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ")
    _run_git_or_cli(
        root,
        ["git", *git_author, "commit", "-m", f"data: {stamp} の巡回・抽出結果 (agy)"],
        timeout=30,
    )
    short_sha = _run_git_or_cli(
        root, ["git", "rev-parse", "--short", "HEAD"], timeout=15
    ).stdout.strip()

    for _ in range(3):
        p_res = _run_git_or_cli(
            root, ["git", "push", "origin", "HEAD:main"], timeout=60, check=False
        )
        if p_res.returncode == 0:
            return short_sha, True
        _run_git_or_cli(root, ["git", "fetch", "origin", "main"], timeout=30, check=False)
        rb = _run_git_or_cli(root, ["git", "rebase", "origin/main"], timeout=45, check=False)
        if rb.returncode != 0:
            _run_git_or_cli(root, ["git", "rebase", "--abort"], timeout=15, check=False)
            break

    return short_sha, False


def run_agy_daily_pipeline(
    rt: commands.Runtime,
    *,
    source_ids: list[str] | None = None,
    extract_limit: int | None = None,
    skip_crawl: bool = False,
    accept_guard: bool = False,
    push: bool = True,
    deploy: bool = True,
    skip_recheck: bool = False,
) -> AgySyncResult:
    """Antigravity (`agy`) のみを使って巡回→抽出→修復→ビルド→検査→反映を実行する。"""
    ws = rt.ws
    root = ws.root
    crawl_workers = ws.site.crawl.max_workers

    ext_workers_raw = get_setting(root, "AGY_EXTRACT_WORKERS", "1")
    try:
        extract_workers = max(1, int(ext_workers_raw))
    except ValueError:
        extract_workers = 1

    if extract_limit is None:
        lim_raw = get_setting(root, "AGY_EXTRACT_LIMIT")
        if lim_raw:
            try:
                parsed_lim = int(lim_raw)
                extract_limit = None if parsed_lim < 0 else parsed_lim
            except ValueError:
                extract_limit = DEFAULT_DAILY_EXTRACT_LIMIT
        else:
            extract_limit = DEFAULT_DAILY_EXTRACT_LIMIT

    try:
        if push:
            f_res = _run_git_or_cli(
                root, ["git", "fetch", "origin", "main"], timeout=30, check=False
            )
            if f_res.returncode == 0:
                _run_git_or_cli(
                    root, ["git", "merge", "--ff-only", "origin/main"], timeout=30, check=False
                )

        crawled_pages = 0
        if not skip_crawl:
            crawl_rep = commands.cmd_crawl(rt, source_ids, workers=crawl_workers)
            crawled_pages = int(crawl_rep.stages.get("crawl", {}).get("fetched", 0))

        cached_provider, raw_agy = make_agy_provider(ws, max_uncached_calls=extract_limit)
        ext_rep = commands.cmd_extract(
            rt,
            source_ids,
            limit=None,
            provider=cached_provider,
            workers=extract_workers,
        )
        extracted_pages = int(ext_rep.stages.get("extract", {}).get("pages", 0))
        extracted_items = int(ext_rep.stages.get("extract", {}).get("items", 0))

        state_after = CrawlState.load(rt.state_path)
        remaining = (
            sum(len(state_after.pending(sid)) for sid in source_ids)
            if source_ids
            else len(state_after.pending())
        )

        # クォータ上限に達して未抽出ページが残っている場合は、Heal を走らせず再開予約へ回す
        if raw_agy.quota_exhausted and remaining > 0:
            return AgySyncResult(
                status="quota_paused",
                crawled_pages=crawled_pages,
                extracted_pages=extracted_pages,
                extracted_items=extracted_items,
                remaining_pending=remaining,
                quota_reset_seconds=raw_agy.quota_reset_seconds,
                error=raw_agy.quota_error_message,
            )

        # Heal（HTTP探索・link_only整理は0トークン）は通常毎晩実行するが、
        # --skip-crawl --limit 0 のビルド・デプロイ仕上げ実行時はスキップする
        heal_checked = 0
        if not (skip_crawl and extract_limit == 0):
            heal_rep = run_heal_with_provider(
                rt,
                cached_provider,
                source_ids=source_ids,
                extract_workers=extract_workers,
            )
            heal_checked = int(heal_rep.stages.get("heal", {}).get("checked", 0))

            if raw_agy.quota_exhausted:
                rem_after_heal = len(CrawlState.load(rt.state_path).pending())
                if rem_after_heal > 0:
                    return AgySyncResult(
                        status="quota_paused",
                        crawled_pages=crawled_pages,
                        extracted_pages=extracted_pages,
                        extracted_items=extracted_items,
                        remaining_pending=rem_after_heal,
                        heal_checked=heal_checked,
                        quota_reset_seconds=raw_agy.quota_reset_seconds,
                        error=raw_agy.quota_error_message,
                    )

        if source_ids is None and not skip_recheck:
            try:
                commands.cmd_recheck(rt, workers=crawl_workers)
            except Exception as recheck_exc:  # noqa: BLE001
                print(f"[agy-sync] recheck warning: {recheck_exc}", flush=True)

        # ビルドと全公開前検査
        build_rep = build_site_for_sync(rt)
        built_pages = int(build_rep.stages.get("build", {}).get("pages", 0))

        url_problems = _check_public_urls(ws)
        if url_problems:
            return AgySyncResult(
                status="failed",
                crawled_pages=crawled_pages,
                extracted_pages=extracted_pages,
                extracted_items=extracted_items,
                remaining_pending=remaining,
                heal_checked=heal_checked,
                built_pages=built_pages,
                error=f"公開URL検査失敗 ({len(url_problems)}件): {url_problems[0]}",
            )

        ad_problems, _ = ad_check.check(ws.dist_dir)
        if ad_problems:
            return AgySyncResult(
                status="failed",
                crawled_pages=crawled_pages,
                extracted_pages=extracted_pages,
                extracted_items=extracted_items,
                remaining_pending=remaining,
                heal_checked=heal_checked,
                built_pages=built_pages,
                error=f"広告検査失敗 ({len(ad_problems)}件): {ad_problems[0]}",
            )

        pub_problems, _ = publish_check.check(ws, ws.dist_dir)
        if pub_problems:
            return AgySyncResult(
                status="failed",
                crawled_pages=crawled_pages,
                extracted_pages=extracted_pages,
                extracted_items=extracted_items,
                remaining_pending=remaining,
                heal_checked=heal_checked,
                built_pages=built_pages,
                error=f"公開前性質検査失敗 ({len(pub_problems)}件): {pub_problems[0]}",
            )

        _, guard_res = commands.cmd_guard(rt, accept=accept_guard)
        if guard_res.breaches and not guard_res.accepted:
            return AgySyncResult(
                status="guard_blocked",
                crawled_pages=crawled_pages,
                extracted_pages=extracted_pages,
                extracted_items=extracted_items,
                remaining_pending=remaining,
                heal_checked=heal_checked,
                built_pages=built_pages,
                error=" / ".join(guard_res.breaches[:3]),
            )

        commit_sha = ""
        pushed = False
        deploy_note = "スキップ (--no-push / --no-deploy)"
        if push:
            commit_sha, pushed = _commit_and_push_data(ws)
            if deploy:
                deploy_note = _deploy_dist(ws, pushed=pushed)
            else:
                deploy_note = "スキップ (--no-deploy)"
        else:
            # 手元確認（--no-push）時は CLAUDE.md に従い lastmod.json の競合種を残さない
            _run_git_or_cli(
                root, ["git", "checkout", "--", "data/state/lastmod.json"], timeout=15, check=False
            )

        return AgySyncResult(
            status="succeeded",
            crawled_pages=crawled_pages,
            extracted_pages=extracted_pages,
            extracted_items=extracted_items,
            remaining_pending=remaining,
            heal_checked=heal_checked,
            built_pages=built_pages,
            commit_sha=commit_sha,
            pushed=pushed,
            deploy_note=deploy_note,
        )
    except Exception as exc:  # noqa: BLE001
        return AgySyncResult(status="failed", error=str(exc)[:1000])


_SUBPROCESS_SYNC_CODE = """
import json, sys
from dataclasses import asdict
from pathlib import Path
from sitemill import commands
from akiya_atlas.agy_pipeline import run_agy_daily_pipeline

root = Path(sys.argv[1])
out_path = Path(sys.argv[2])
skip_crawl = sys.argv[3] == "1"
push = sys.argv[4] == "1"
deploy = sys.argv[5] == "1"
skip_recheck = sys.argv[6] == "1"
rt = commands.Runtime.open(root)
res = run_agy_daily_pipeline(
    rt,
    skip_crawl=skip_crawl,
    push=push,
    deploy=deploy,
    skip_recheck=skip_recheck,
)
out_path.write_text(json.dumps(asdict(res), ensure_ascii=False), encoding="utf-8")
"""


def run_agy_daily_pipeline_subprocess(
    root: Path,
    *,
    skip_crawl: bool = False,
    push: bool = True,
    deploy: bool = True,
    skip_recheck: bool = False,
    timeout: int = 7200,
) -> AgySyncResult:
    """別プロセスで `run_agy_daily_pipeline` を実行し、常に最新のコードとテンプレートを使う。"""
    fd, tmp_name = tempfile.mkstemp(prefix="agy_sync_", suffix=".json")
    os.close(fd)
    out_path = Path(tmp_name)
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                _SUBPROCESS_SYNC_CODE,
                str(root),
                str(out_path),
                "1" if skip_crawl else "0",
                "1" if push else "0",
                "1" if deploy else "0",
                "1" if skip_recheck else "0",
            ],
            cwd=str(root),
            timeout=timeout,
            check=False,
        )
        if out_path.is_file():
            raw = out_path.read_text(encoding="utf-8").strip()
            if raw:
                payload = json.loads(raw)
                valid_keys = {f.name for f in fields(AgySyncResult)}
                filtered = {k: v for k, v in payload.items() if k in valid_keys}
                return AgySyncResult(**filtered)
        return AgySyncResult(
            status="failed",
            error=f"agy-sync subprocess exited with code {proc.returncode} without result payload",
        )
    except subprocess.TimeoutExpired:
        return AgySyncResult(
            status="failed",
            error=f"agy-sync subprocess timed out after {timeout}s",
        )
    except Exception as exc:  # noqa: BLE001
        return AgySyncResult(status="failed", error=str(exc)[:1000])
    finally:
        out_path.unlink(missing_ok=True)
