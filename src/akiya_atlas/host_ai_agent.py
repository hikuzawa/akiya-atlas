"""24時間常駐 AI 自動巡回・抽出（API不要）& アクセス解析レポート配信 & 返信自動改修エージェント。

Raspberry Pi 5 等の常駐ホスト上で 60 秒周期で動作し、外部有料 LLM API を一切使わず
Antigravity (`agy`) CLI のみで以下の 3 つを 24 時間自動実行する:
1. 日次データ自動更新（既定 03:30 JST: 自治体巡回 → `agy` 抽出 → 自己修復 → 公開前検査 → 本番反映、
   クォータ到達時は回復時刻に自動で続きから再開）
2. 定時 GA4 アクセス解析 HTML メール配信（日次 09:15 / 週次月曜 09:20 / 月次1日 09:25 JST）
3. レポート返信（「案1を実装して」等）または `[空き家アトラス指示]` メールを Gmail IMAP で検知し、
   `agy` CLI で自動実装 → 品質ゲート → GitHub push & Cloudflare Pages 本番反映 → 結果メール返信。

履歴は git 管理外の `logs/ai_agent.db`（SQLite）に永続化する。
"""

from __future__ import annotations

import email
import imaplib
import json
import re
import shutil
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr
from html import escape
from pathlib import Path

from sitemill.settings import Workspace

from akiya_atlas.agy_session import run_persistent_agy_turn
from akiya_atlas.ai_analyst import resolve_agy_binary
from akiya_atlas.analytics_clients import JST
from akiya_atlas.analytics_report import (
    ReportRangeMode,
    ReportType,
    build_analytics_report_data,
    resolve_report_period_range,
)
from akiya_atlas.env_config import MailerSettings, get_setting
from akiya_atlas.mailer import send_html_email
from akiya_atlas.report_email import render_analytics_report_email

POLL_INTERVAL_SECONDS = 60
MAX_QUOTA_RETRY_ATTEMPTS = 4
MAX_DAILY_SYNC_QUOTA_ATTEMPTS = 8

# 自動改修で絶対に変更・コミットさせないパスパターン
_FORBIDDEN_CHANGE_RE = re.compile(
    r"(?:^|/)(?:\.env(?:\..+)?|uv\.lock)$"
    r"|^data/(?:records|raw|llm_cache|state|runs|search)/"
    r"|^data/sources/.*-auto\.yaml$"
    r"|^data/review/",
    re.I,
)


@dataclass
class ParsedEmailCommand:
    """IMAP から抽出した 1 件の改修・質問指示メール。"""

    uid: str
    message_id: str
    in_reply_to: str
    references: str
    from_email: str
    subject: str
    instruction: str
    quoted_context: str


@dataclass
class PendingQuotaRetry:
    """`agy` CLI のクォータ上限到達時に予約する自動再実行エントリ。"""

    cmd: ParsedEmailCommand
    next_retry_epoch: float
    attempts: int


class AgentStateStore:
    """`logs/ai_agent.db`（SQLite）で送信済みレポートと処理済みメールIDを永続管理する。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS analytics_report_runs (
                    report_type TEXT NOT NULL,
                    period_key TEXT NOT NULL,
                    recipient_email TEXT NOT NULL,
                    status TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    error_message TEXT,
                    sent_at TEXT NOT NULL,
                    PRIMARY KEY (report_type, period_key)
                );

                CREATE TABLE IF NOT EXISTS email_command_runs (
                    message_id TEXT PRIMARY KEY,
                    in_reply_to TEXT,
                    from_email TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    instruction_text TEXT NOT NULL,
                    status TEXT NOT NULL,
                    commit_sha TEXT,
                    changed_files TEXT,
                    ai_summary TEXT,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS daily_data_sync_runs (
                    day_key TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    crawled_pages INTEGER NOT NULL DEFAULT 0,
                    extracted_pages INTEGER NOT NULL DEFAULT 0,
                    extracted_items INTEGER NOT NULL DEFAULT 0,
                    remaining_pending INTEGER NOT NULL DEFAULT 0,
                    commit_sha TEXT,
                    deploy_note TEXT,
                    next_retry_epoch REAL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def has_report_sent(self, report_type: str, period_key: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT status FROM analytics_report_runs WHERE report_type = ? AND period_key = ?",
                (report_type, period_key),
            ).fetchone()
            return bool(row and row["status"] == "sent")

    def record_report_run(
        self,
        *,
        report_type: str,
        period_key: str,
        recipient: str,
        status: str,
        subject: str,
        error_message: str | None = None,
    ) -> None:
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO analytics_report_runs (
                    report_type, period_key, recipient_email, status,
                    subject, error_message, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_type, period_key) DO UPDATE SET
                    recipient_email = excluded.recipient_email,
                    status = excluded.status,
                    subject = excluded.subject,
                    error_message = excluded.error_message,
                    sent_at = excluded.sent_at
                """,
                (
                    report_type,
                    period_key,
                    recipient,
                    status,
                    subject,
                    (error_message or "")[:1000] or None,
                    now_iso,
                ),
            )

    def is_command_processed(self, message_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT status FROM email_command_runs WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            return row is not None

    def upsert_command_run(
        self,
        *,
        message_id: str,
        in_reply_to: str,
        from_email: str,
        subject: str,
        instruction_text: str,
        status: str,
        commit_sha: str = "",
        changed_files: str = "",
        ai_summary: str = "",
        error_message: str | None = None,
    ) -> None:
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        finished_iso = None if status in ("processing", "quota_waiting") else now_iso
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO email_command_runs (
                    message_id, in_reply_to, from_email, subject, instruction_text,
                    status, commit_sha, changed_files, ai_summary, error_message,
                    created_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    status = excluded.status,
                    commit_sha = excluded.commit_sha,
                    changed_files = excluded.changed_files,
                    ai_summary = excluded.ai_summary,
                    error_message = excluded.error_message,
                    finished_at = COALESCE(excluded.finished_at, email_command_runs.finished_at)
                """,
                (
                    message_id[:256],
                    in_reply_to[:256],
                    from_email[:256],
                    subject[:500],
                    instruction_text[:4000],
                    status,
                    commit_sha[:64],
                    changed_files[:2000],
                    ai_summary[:4000],
                    (error_message or "")[:2000] or None,
                    now_iso,
                    finished_iso,
                ),
            )

    def get_data_sync_run(self, day_key: str) -> dict[str, object] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM daily_data_sync_runs WHERE day_key = ?",
                (day_key,),
            ).fetchone()
            return dict(row) if row is not None else None

    def get_latest_data_sync_run(self) -> dict[str, object] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM daily_data_sync_runs ORDER BY day_key DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row is not None else None

    def upsert_data_sync_run(
        self,
        *,
        day_key: str,
        status: str,
        crawled_pages: int = 0,
        extracted_pages: int = 0,
        extracted_items: int = 0,
        remaining_pending: int = 0,
        commit_sha: str = "",
        deploy_note: str = "",
        next_retry_epoch: float | None = None,
        attempts: int = 1,
        error_message: str | None = None,
    ) -> None:
        now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_data_sync_runs (
                    day_key, status, crawled_pages, extracted_pages, extracted_items,
                    remaining_pending, commit_sha, deploy_note, next_retry_epoch,
                    attempts, error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(day_key) DO UPDATE SET
                    status = excluded.status,
                    crawled_pages = CASE
                        WHEN excluded.crawled_pages > 0 THEN excluded.crawled_pages
                        ELSE daily_data_sync_runs.crawled_pages
                    END,
                    extracted_pages = daily_data_sync_runs.extracted_pages
                        + excluded.extracted_pages,
                    extracted_items = daily_data_sync_runs.extracted_items
                        + excluded.extracted_items,
                    remaining_pending = excluded.remaining_pending,
                    commit_sha = excluded.commit_sha,
                    deploy_note = excluded.deploy_note,
                    next_retry_epoch = excluded.next_retry_epoch,
                    attempts = excluded.attempts,
                    error_message = excluded.error_message,
                    updated_at = excluded.updated_at
                """,
                (
                    day_key,
                    status,
                    crawled_pages,
                    extracted_pages,
                    extracted_items,
                    remaining_pending,
                    commit_sha[:64],
                    deploy_note[:500],
                    next_retry_epoch,
                    attempts,
                    (error_message or "")[:1500] or None,
                    now_iso,
                ),
            )


def extract_reply_instruction(raw_text: str) -> tuple[str, str]:
    """メール返信本文から引用・署名を除いた純粋な指示文と元の文脈を分離する。"""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return "", ""

    lines = normalized.split("\n")
    quote_idx = len(lines)
    for i, raw_line in enumerate(lines):
        line = raw_line.strip()
        if (
            re.match(r"^20\d\d年\d{1,2}月\d{1,2}日.*:\s*$", line)
            or re.match(r"^20\d\d/\d{1,2}/\d{1,2}.*(?:書きました|wrote):?\s*$", line, re.I)
            or re.match(r"^On .+ wrote:\s*$", line, re.I)
            or re.match(r"^-{2,}\s*(?:Original Message|Forwarded message)", line, re.I)
            or re.match(r"^(?:From|差出人|送信日時|件名|Subject):\s", line, re.I)
        ):
            quote_idx = i
            break

    before = lines[:quote_idx]
    for i, line in enumerate(before):
        if line.strip() == "--":
            before = before[:i]
            break

    clean_lines = [ln for ln in before if not ln.strip().startswith(">")]
    instruction = "\n".join(clean_lines).strip()
    quoted_context = "\n".join(lines[quote_idx:]).strip()[:3000]
    return instruction, quoted_context


def is_target_instruction_subject(subject: str, has_in_reply_to: bool = False) -> bool:
    """空き家アトラス宛ての返信・直接指示メールかどうかを判定する。

    `[CAMMETRY...]` など他プロジェクトのメールには反応しないため、同一 Gmail を共用できる。
    """
    s = subject.strip()
    if not s:
        return False
    if re.search(r"\[(?:AI受付|AI待機中|AI対応完了|AI対応失敗|AI回答)\]", s):
        return False
    upper = s.upper()
    has_brand = ("空き家アトラス" in s) or ("[AKIYA-ATLAS]" in upper)
    is_reply = bool(re.search(r"(?:^|\s)(?:re|返信)\s*[:：]", s, re.I) or has_in_reply_to)
    if is_reply and has_brand:
        return True
    return any(
        tag in upper or tag in s
        for tag in ("[空き家アトラス指示]", "[空き家アトラスAI]", "[AKIYA指示]", "[AKIYA AI]")
    )


def parse_quota_reset_delay_seconds(raw_error: str) -> int | None:
    """`agy` CLI のクォータ上限（429 / RESOURCE_EXHAUSTED）から待機秒数（+2分バッファ）を返す。"""
    if not re.search(
        r"RESOURCE_EXHAUSTED|Individual quota reached|quota exceeded|error_code\":\s*429",
        raw_error,
        re.I,
    ):
        return None

    m = re.search(r"Resets in\s+(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?", raw_error, re.I)
    if m and (m.group(1) or m.group(2) or m.group(3)):
        total = (
            int(m.group(1) or 0) * 3600
            + int(m.group(2) or 0) * 60
            + int(m.group(3) or 0)
        )
        if total > 0:
            return min(6 * 3600, max(180, total + 120))
    return 3600


def _decode_mime_header(raw_val: str | None) -> str:
    if not raw_val:
        return ""
    parts: list[str] = []
    for chunk, enc in decode_header(raw_val):
        if isinstance(chunk, bytes):
            try:
                parts.append(chunk.decode(enc or "utf-8", errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _strip_html_tags(html: str) -> str:
    text = re.sub(r"<style[\s\S]*?</style>", " ", html, flags=re.I)
    text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(?:p|div|li|tr|h[1-6])>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _extract_message_body(msg: Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get("Content-Disposition") or "")
            if "attachment" in disp.lower():
                continue
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            charset = msg.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)

    if plain_parts and "\n".join(plain_parts).strip():
        return "\n".join(plain_parts).strip()
    if html_parts:
        return _strip_html_tags("\n".join(html_parts))
    return ""


def _build_status_email_html(
    *,
    badge_text: str,
    badge_color: str,
    title: str,
    instruction: str,
    summary_title: str,
    summary_body: str,
    site_url: str,
    details: list[tuple[str, str]] | None = None,
) -> str:
    td_l = (
        "padding:6px 10px;font-size:12px;font-weight:700;"
        "color:#475569;border-bottom:1px solid #e2e8f0;width:130px;"
    )
    td_r = (
        "padding:6px 10px;font-size:12px;color:#0f172a;"
        "border-bottom:1px solid #e2e8f0;word-break:break-all;"
    )
    details_rows = "".join(
        f'<tr><td style="{td_l}">{escape(lbl)}</td><td style="{td_r}">{escape(val)}</td></tr>'
        for lbl, val in (details or [])
    )
    tbl_s = "margin-top:14px;border:1px solid #e2e8f0;border-radius:6px;"
    details_table = (
        f'<table role="presentation" width="100%" cellspacing="0" '
        f'cellpadding="0" style="{tbl_s}">{details_rows}</table>'
        if details_rows
        else ""
    )
    body_s = (
        "margin:0;padding:20px;background:#f1f5f9;"
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#0f172a;"
    )
    card_s = (
        "width:100%;max-width:600px;margin:0 auto;background:#ffffff;"
        "border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;"
    )
    bdg_s = (
        f"display:inline-block;padding:3px 9px;border-radius:999px;"
        f"background:{badge_color};color:#ffffff;font-size:11px;font-weight:800;margin-bottom:6px;"
    )
    inst_s = (
        "padding:10px 12px;background:#f8fafc;border-left:3px solid #1B3A6B;"
        "font-size:13px;color:#1e293b;white-space:pre-wrap;margin-bottom:16px;"
    )
    sum_s = (
        "padding:12px 14px;background:#f8fafc;border:1px solid #e2e8f0;"
        "border-radius:8px;font-size:13px;line-height:1.65;color:#1e293b;white-space:pre-wrap;"
    )
    foot_s = (
        "background:#f8fafc;border-top:1px solid #e2e8f0;"
        "padding:12px 22px;font-size:11px;color:#64748b;"
    )
    safe_url = escape(site_url)
    return (
        '<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8" /></head>'
        f'<body style="{body_s}">'
        f'<table role="presentation" width="600" cellspacing="0" cellpadding="0" style="{card_s}">'
        '<tr><td style="background:#1B3A6B;padding:18px 22px;color:#ffffff;">'
        f'<span style="{bdg_s}">{escape(badge_text)}</span>'
        f'<div style="font-size:16px;font-weight:800;">{escape(title)}</div>'
        "</td></tr>"
        '<tr><td style="padding:18px 22px;">'
        '<div style="font-size:12px;font-weight:700;color:#64748b;margin-bottom:4px;">'
        "受信したご指示</div>"
        f'<div style="{inst_s}">{escape(instruction)}</div>'
        '<div style="font-size:13px;font-weight:800;color:#0f172a;margin-bottom:6px;">'
        f"{escape(summary_title)}</div>"
        f'<div style="{sum_s}">{escape(summary_body)}</div>'
        f"{details_table}"
        "</td></tr>"
        f'<tr><td style="{foot_s}">'
        f'サイト確認: <a href="{safe_url}" style="color:#1B3A6B;font-weight:700;">{safe_url}</a>'
        "</td></tr></table></body></html>"
    )


def _parse_agy_response_text(stdout: str) -> str:
    trimmed = stdout.strip()
    if not trimmed:
        return ""
    try:
        parsed = json.loads(trimmed)
        if isinstance(parsed, dict) and isinstance(parsed.get("response"), str):
            return parsed["response"].strip()
    except ValueError:
        m = re.search(r"\{[\s\S]*\}", trimmed)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict) and isinstance(parsed.get("response"), str):
                    return parsed["response"].strip()
            except ValueError:
                pass
    return trimmed


def _extract_concise_error(stderr: str, fallback: str) -> str:
    text = (stderr or fallback).strip()
    m = re.search(r"AGY_ERROR:\s*(\{[^\n]+\})", text)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict) and obj.get("short_error"):
                return str(obj["short_error"])
        except ValueError:
            pass
    if len(text) > 1200:
        return f"{text[:300]}\n...\n{text[-800:]}"
    return text


def _build_auto_implement_prompt(cmd: ParsedEmailCommand) -> str:
    return "\n".join(
        [
            "あなたは自治体空き家バンク横断検索サイト「空き家アトラス (akiya-atlas)」の"
            "シニア開発者です。",
            "サイト運営者からメールで届いた以下の改善指示・質問に対応してください。",
            "",
            "【絶対遵守ルール】",
            "1. リポジトリ内の `CLAUDE.md` の規約を厳守すること。",
            "2. `.env*`, `uv.lock`, `data/records/`, `data/state/`, `data/runs/`, "
            "`data/sources/*-auto.yaml` は編集しないこと。",
            "3. 物件の写真や詳細本文の転載は禁止。数値のLLM推測も禁止。"
            "持っていないデータを持っているように見せない。",
            "4. 広告（アフィリエイトリンク）は `/owners/` 配下にのみ設置し、"
            "必ず `/go/<案件>/<枠>/` 経由にして冒頭に広告表記を置くこと。",
            "5. 編集後は `uv run ruff check src tests` と `uv run pytest -q` が通る状態を"
            "保つこと（特に `tests/test_pages.py` の既存アサーションを壊さないこと）。",
            "6. `git commit`, `git push`, `gh workflow run` はホスト側エージェントが"
            "品質ゲート通過後に自動実行するため、あなた自身は絶対に実行しないこと。",
            "7. 質問・調査依頼のみでコード変更が不要な場合はファイルを編集せず、"
            "日本語でわかりやすく回答すること。",
            "8. 「安1」「あん1」などの音声入力・変換ゆれは、"
            "返信元メール内の改善提案「案1」等を指すものとして柔軟に解釈すること。",
            "9. 最終回答には「変更した内容と確認ポイント（または回答）」を"
            "日本語で簡潔に記載すること。",
            "",
            f"【件名】{cmd.subject}",
            "【運営者からの指示】",
            cmd.instruction,
            *(
                ["", "【返信元のレポートメール文脈（参考）】", cmd.quoted_context]
                if cmd.quoted_context
                else []
            ),
        ]
    )


def _run_cmd(
    cwd: Path, args: list[str], *, timeout: int = 180, check: bool = True
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        cmd_head = " ".join(args[:4])
        raise RuntimeError(f"`{cmd_head}` failed (exit {proc.returncode}):\n{detail[-1200:]}")
    return proc


def _git_changed_paths(root: Path) -> list[str]:
    proc = _run_cmd(root, ["git", "status", "--porcelain", "-uall"], timeout=30)
    paths: list[str] = []
    for raw in proc.stdout.splitlines():
        if len(raw) < 4:
            continue
        entry = raw[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1].strip()
        entry = entry.strip('"')
        if entry:
            paths.append(entry)
    return paths


def _cleanup_local_build_artifacts(root: Path, pre_existing_runs: set[str]) -> None:
    """手元ビルドが書き換える `lastmod.json` と新規 build 記録を元に戻す（CLAUDE.md 準拠）。"""
    _run_cmd(root, ["git", "checkout", "--", "data/state/lastmod.json"], timeout=15, check=False)
    runs_dir = root / "data" / "runs"
    if runs_dir.is_dir():
        for p in runs_dir.glob("*.json"):
            if p.name not in pre_existing_runs and (
                p.name.endswith("-build.json") or p.name == "latest-build.json"
            ):
                chk = _run_cmd(
                    root,
                    ["git", "ls-files", "--error-unmatch", f"data/runs/{p.name}"],
                    timeout=10,
                    check=False,
                )
                if chk.returncode == 0:
                    _run_cmd(
                        root,
                        ["git", "checkout", "--", f"data/runs/{p.name}"],
                        timeout=10,
                        check=False,
                    )
                else:
                    p.unlink(missing_ok=True)


def _rollback_to_sha(root: Path, base_sha: str) -> None:
    _run_cmd(root, ["git", "reset", "--hard", base_sha], timeout=30, check=False)
    _run_cmd(root, ["git", "clean", "-fd"], timeout=30, check=False)


def send_scheduled_or_manual_report(
    ws: Workspace,
    store: AgentStateStore,
    report_type: ReportType,
    *,
    mode: ReportRangeMode = "previous",
    force: bool = False,
    with_ai: bool = True,
) -> tuple[bool, str]:
    """レポートを生成してメール送信し、`(sent, reason_or_recipient)` を返す。"""
    now_utc = datetime.now(UTC)
    rng = resolve_report_period_range(report_type, mode, now_utc)
    if not force and store.has_report_sent(report_type, rng.period_key):
        return False, "already_sent"

    data = build_analytics_report_data(ws, report_type, mode, now_utc=now_utc, with_ai=with_ai)
    subject, html, text = render_analytics_report_email(data)
    cfg = MailerSettings.load(ws.root)

    try:
        _, recipient = send_html_email(ws.root, subject=subject, html=html, text=text)
        store.record_report_run(
            report_type=report_type,
            period_key=rng.period_key,
            recipient=recipient,
            status="sent",
            subject=subject,
        )
        return True, recipient
    except Exception as exc:  # noqa: BLE001
        err_msg = str(exc)
        store.record_report_run(
            report_type=report_type,
            period_key=rng.period_key,
            recipient=cfg.report_to or "(unset)",
            status="failed",
            subject=subject,
            error_message=err_msg,
        )
        return False, err_msg


def resolve_daily_sync_schedule(root: Path) -> tuple[bool, int, int]:
    """`(enabled, hour_jst, minute_jst)` を返す（既定: 有効・毎日 03:30 JST）。"""
    enabled = get_setting(root, "DAILY_SYNC_ENABLED", "true").lower() not in (
        "false",
        "0",
        "no",
        "off",
    )
    try:
        hour = int(get_setting(root, "DAILY_SYNC_HOUR_JST", "3"))
    except ValueError:
        hour = 3
    try:
        minute = int(get_setting(root, "DAILY_SYNC_MINUTE_JST", "30"))
    except ValueError:
        minute = 30
    hour = min(23, max(0, hour))
    minute = min(59, max(0, minute))
    return enabled, hour, minute


def run_scheduled_data_sync_tick(ws: Workspace, store: AgentStateStore) -> None:
    """日次の自治体巡回・`agy` 抽出・検査・本番反映（およびクォータ回復後の自動再開）を回す。"""
    enabled, target_h, target_m = resolve_daily_sync_schedule(ws.root)
    if not enabled:
        return
    agy_bin = resolve_agy_binary(ws.root)
    if not agy_bin:
        return

    now_jst = datetime.now(UTC).astimezone(JST)
    day_key = now_jst.date().isoformat()
    existing = store.get_data_sync_run(day_key)

    skip_crawl = False
    attempts = 1
    if existing is None:
        due = now_jst.hour > target_h or (
            now_jst.hour == target_h and now_jst.minute >= target_m
        )
        if not due:
            return
    else:
        st = str(existing.get("status") or "")
        prev_attempts = int(existing.get("attempts") or 0)
        next_ep = float(existing.get("next_retry_epoch") or 0.0)
        prev_err = str(existing.get("error_message") or "")
        if st in ("succeeded", "guard_blocked"):
            return
        if st == "quota_waiting":
            if prev_attempts >= MAX_DAILY_SYNC_QUOTA_ATTEMPTS or time.time() < next_ep:
                return
            skip_crawl = True
            attempts = prev_attempts + 1
        elif st == "failed":
            # 個人情報誤検出や検査失敗など決定論的なビルド停止では同日の無駄な再抽出をしない
            if "個人情報らしき文字列" in prev_err or "検査失敗" in prev_err:
                return
            if prev_attempts >= 2 or (next_ep > 0 and time.time() < next_ep):
                return
            skip_crawl = prev_attempts >= 1
            attempts = prev_attempts + 1
        else:
            return

    from sitemill import commands as sm_commands

    from akiya_atlas.agy_pipeline import run_agy_daily_pipeline
    from akiya_atlas.agy_provider import get_agy_gemini_quota_remaining

    weekly_pct, h5_pct = get_agy_gemini_quota_remaining(agy_bin)
    try:
        min_w = int(get_setting(ws.root, "AGY_QUOTA_RESERVE_WEEKLY_PCT", "20"))
    except ValueError:
        min_w = 20
    try:
        min_5h = int(get_setting(ws.root, "AGY_QUOTA_RESERVE_5H_PCT", "25"))
    except ValueError:
        min_5h = 25

    if (weekly_pct is not None and weekly_pct < min_w) or (h5_pct is not None and h5_pct < min_5h):
        wait_sec = 7200
        store.upsert_data_sync_run(
            day_key=day_key,
            status="quota_waiting",
            next_retry_epoch=time.time() + wait_sec,
            attempts=attempts,
            error_message=(
                f"クォータ保護ライン発動により待機 (週次残 {weekly_pct}% / 5時間残 {h5_pct}%)"
            ),
        )
        print(
            f"[ai-agent] Daily agy-sync deferred by quota reserve guard "
            f"(weekly={weekly_pct}%, 5h={h5_pct}%)",
            flush=True,
        )
        return

    mode_str = "resume (skip-crawl)" if skip_crawl else "full"
    print(
        f"[ai-agent] Starting daily agy data sync ({day_key}, {mode_str}, attempt={attempts})...",
        flush=True,
    )
    rt = sm_commands.Runtime.open(ws.root)
    res = run_agy_daily_pipeline(rt, skip_crawl=skip_crawl, push=True, deploy=True)

    if res.status == "quota_paused":
        delay = res.quota_reset_seconds or 3600
        next_epoch = time.time() + delay
        resume_ja = datetime.fromtimestamp(next_epoch, tz=JST).strftime("%H:%M JST")
        store.upsert_data_sync_run(
            day_key=day_key,
            status="quota_waiting",
            crawled_pages=res.crawled_pages,
            extracted_pages=res.extracted_pages,
            extracted_items=res.extracted_items,
            remaining_pending=res.remaining_pending,
            next_retry_epoch=next_epoch,
            attempts=attempts,
            error_message=res.error,
        )
        print(
            f"[ai-agent] Daily agy-sync paused for quota; auto-resuming around {resume_ja} "
            f"(extracted_pages={res.extracted_pages}, remaining={res.remaining_pending})",
            flush=True,
        )
        return

    if res.status == "succeeded":
        store.upsert_data_sync_run(
            day_key=day_key,
            status="succeeded",
            crawled_pages=res.crawled_pages,
            extracted_pages=res.extracted_pages,
            extracted_items=res.extracted_items,
            remaining_pending=res.remaining_pending,
            commit_sha=res.commit_sha,
            deploy_note=res.deploy_note,
            attempts=attempts,
        )
        print(
            f"[ai-agent] Daily agy-sync succeeded ({day_key}): "
            f"crawled={res.crawled_pages} extracted={res.extracted_pages} "
            f"items={res.extracted_items} sha={res.commit_sha or '(no-diff)'} "
            f"deploy={res.deploy_note}",
            flush=True,
        )
        return

    if res.status == "guard_blocked":
        store.upsert_data_sync_run(
            day_key=day_key,
            status="guard_blocked",
            crawled_pages=res.crawled_pages,
            extracted_pages=res.extracted_pages,
            extracted_items=res.extracted_items,
            remaining_pending=res.remaining_pending,
            attempts=attempts,
            error_message=res.error,
        )
        print(f"[ai-agent] Daily agy-sync blocked by publish-guard: {res.error}", flush=True)
        cfg = MailerSettings.load(ws.root)
        if cfg.configured:
            try:
                send_html_email(
                    ws.root,
                    subject=f"[空き家アトラス] [要確認] 公開前の歯止め作動 ({day_key})",
                    html=_build_status_email_html(
                        badge_text="配置保留",
                        badge_color="#d97706",
                        title="日次巡回で判定割合の急変を検知したため本番上書きを保留しました",
                        instruction=f"日次自動更新 ({day_key})",
                        summary_title="publish-guard 検知内容",
                        summary_body=res.error,
                        site_url=ws.site.base_url,
                    ),
                    text=f"公開前の歯止めにより配置を保留しました:\n{res.error}",
                )
            except Exception:  # noqa: BLE001
                pass
        return

    # failed: 30分後に1回だけ自動再試行できるよう next_retry_epoch を入れる
    store.upsert_data_sync_run(
        day_key=day_key,
        status="failed",
        crawled_pages=res.crawled_pages,
        extracted_pages=res.extracted_pages,
        extracted_items=res.extracted_items,
        remaining_pending=res.remaining_pending,
        next_retry_epoch=time.time() + 1800,
        attempts=attempts,
        error_message=res.error,
    )
    print(f"[ai-agent] Daily agy-sync failed ({day_key}): {res.error}", flush=True)


def run_scheduled_report_tick(
    ws: Workspace, store: AgentStateStore, retry_counts: dict[str, int]
) -> None:
    """JST 定時スケジュール（09:15 / 月曜 09:20 / 1日 09:25）を判定して未送信分を送る。"""
    if (ws.root / "logs" / "managed_by_portfolio_pm.json").is_file() or get_setting(
        ws.root, "INDIVIDUAL_REPORT_EMAIL_ENABLED", "true"
    ).lower() in ("false", "0", "no", "off"):
        return
    cfg = MailerSettings.load(ws.root)
    if not cfg.configured:
        return

    now_jst = datetime.now(UTC).astimezone(JST)
    due_types: list[ReportType] = []

    # cammetry2 (09:00〜09:10) と同じラズパイ上で agy が競合しないよう +15分オフセット
    after_0915 = now_jst.hour > 9 or (now_jst.hour == 9 and now_jst.minute >= 15)
    after_0920 = now_jst.hour > 9 or (now_jst.hour == 9 and now_jst.minute >= 20)
    after_0925 = now_jst.hour > 9 or (now_jst.hour == 9 and now_jst.minute >= 25)
    if after_0915:
        due_types.append("daily")
    if now_jst.weekday() == 0 and after_0920:
        due_types.append("weekly")
    if now_jst.day == 1 and after_0925:
        due_types.append("monthly")

    for rtype in due_types:
        rng = resolve_report_period_range(rtype, "previous")
        run_key = f"{rtype}:{rng.period_key}"
        if store.has_report_sent(rtype, rng.period_key):
            continue
        if retry_counts.get(run_key, 0) >= 3:
            continue
        sent, info = send_scheduled_or_manual_report(ws, store, rtype, mode="previous", force=False)
        if sent:
            retry_counts.pop(run_key, None)
            print(f"[ai-agent] Sent {rtype} report ({rng.period_key}) -> {info}", flush=True)
        elif info != "already_sent":
            retry_counts[run_key] = retry_counts.get(run_key, 0) + 1
            print(f"[ai-agent] Failed {rtype} report ({rng.period_key}): {info}", flush=True)


def _resolve_imap_mailboxes(conn: imaplib.IMAP4_SSL) -> list[str]:
    r"""Gmail の `\All`（すべてのメール）を優先検出し、自分宛て既読返信も確実に見つける。"""
    status, raw_list = conn.list()
    if status != "OK" or not raw_list:
        return ["INBOX"]

    all_box = ""
    sent_box = ""
    for item in raw_list:
        if not isinstance(item, bytes):
            continue
        line = item.decode("utf-8", errors="replace")
        m = re.search(r'\(([^)]*)\)\s+"[^"]*"\s+"?([^"]+)"?$', line)
        if not m:
            continue
        flags, name = m.group(1), m.group(2).strip()
        if "\\All" in flags:
            all_box = name
        elif "\\Sent" in flags:
            sent_box = name

    if all_box:
        return [all_box]
    if sent_box and sent_box != "INBOX":
        return ["INBOX", sent_box]
    return ["INBOX"]


def poll_gmail_for_commands(ws: Workspace, store: AgentStateStore) -> list[ParsedEmailCommand]:
    """Gmail IMAP をポーリングし、未処理の返信指示メール一覧を返す。"""
    cfg = MailerSettings.load(ws.root)
    if not cfg.configured:
        return []

    allowed = set(cfg.allowed_senders)
    since_dt = datetime.now(UTC) - timedelta(days=2)
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    imap_since = f"{since_dt.day:02d}-{months[since_dt.month - 1]}-{since_dt.year}"
    hdr_query = (
        "(BODY.PEEK[HEADER.FIELDS "
        "(FROM SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES X-AKIYA-ATLAS-AUTO)])"
    )

    commands_found: list[ParsedEmailCommand] = []
    seen_ids_cycle: set[str] = set()

    conn: imaplib.IMAP4_SSL | None = None
    try:
        conn = imaplib.IMAP4_SSL(cfg.imap_host, cfg.imap_port, timeout=30)
        conn.login(cfg.smtp_user, cfg.smtp_pass)
        mailboxes = _resolve_imap_mailboxes(conn)

        for box in mailboxes:
            sel_status, _ = conn.select(f'"{box}"', readonly=False)
            if sel_status != "OK":
                continue

            srch_status, data = conn.uid("SEARCH", None, f"(SINCE {imap_since})")
            if srch_status != "OK" or not data or not data[0]:
                continue

            uids = [u.decode("ascii") for u in data[0].split() if u]
            for uid in uids[-60:]:
                # 第1段階: ヘッダーのみ軽量取得
                st, hdr_data = conn.uid("FETCH", uid, hdr_query)
                if st != "OK" or not hdr_data:
                    continue
                raw_hdr = b""
                for part in hdr_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                        raw_hdr += part[1]
                if not raw_hdr:
                    continue

                hdr_msg = email.message_from_bytes(raw_hdr)
                if hdr_msg.get("X-Akiya-Atlas-Auto"):
                    continue

                _, from_addr = parseaddr(_decode_mime_header(hdr_msg.get("From")))
                from_addr = from_addr.strip().lower()
                if not from_addr or from_addr not in allowed:
                    continue

                subject = _decode_mime_header(hdr_msg.get("Subject"))
                in_reply_to = str(hdr_msg.get("In-Reply-To") or "").strip()
                if not is_target_instruction_subject(subject, bool(in_reply_to)):
                    continue

                msg_id = str(hdr_msg.get("Message-ID") or f"uid_{box}_{uid}").strip()
                if msg_id in seen_ids_cycle or store.is_command_processed(msg_id):
                    continue

                # 第2段階: 候補メールの全文を取得
                st_full, full_data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                if st_full != "OK" or not full_data:
                    continue
                raw_full = b""
                for part in full_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                        raw_full += part[1]
                if not raw_full:
                    continue

                full_msg = email.message_from_bytes(raw_full)
                if full_msg.get("X-Akiya-Atlas-Auto"):
                    continue

                body_text = _extract_message_body(full_msg)
                instruction, quoted_ctx = extract_reply_instruction(body_text)
                if not instruction:
                    continue

                seen_ids_cycle.add(msg_id)
                refs = re.sub(r"\s+", " ", str(full_msg.get("References") or "").strip())
                commands_found.append(
                    ParsedEmailCommand(
                        uid=uid,
                        message_id=msg_id,
                        in_reply_to=in_reply_to,
                        references=refs,
                        from_email=from_addr,
                        subject=subject,
                        instruction=instruction,
                        quoted_context=quoted_ctx,
                    )
                )
                conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
        conn.logout()
    except Exception as exc:  # noqa: BLE001
        print(f"[ai-agent] IMAP poll warning: {exc}", flush=True)
        if conn is not None:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass

    return commands_found


def execute_email_command(
    ws: Workspace,
    store: AgentStateStore,
    pending_retries: dict[str, PendingQuotaRetry],
    cmd: ParsedEmailCommand,
    *,
    is_retry: bool = False,
    retry_attempt: int = 0,
) -> None:
    """メール指示を `agy` CLI で実行し、品質ゲート検証・push・Cloudflare Pages 反映・返信を行う。"""
    root = ws.root
    site_url = ws.site.base_url
    agy_bin = resolve_agy_binary(root)
    cfg = MailerSettings.load(root)
    git_author = [
        "-c",
        "user.name=Akiya Atlas AI Agent",
        "-c",
        f"user.email={cfg.smtp_user or 'noreply@akiya-atlas.com'}",
    ]

    store.upsert_command_run(
        message_id=cmd.message_id,
        in_reply_to=cmd.in_reply_to,
        from_email=cmd.from_email,
        subject=cmd.subject,
        instruction_text=cmd.instruction,
        status="processing",
    )

    if not agy_bin:
        err_msg = (
            "ホスト上に Antigravity CLI (`agy`) が見つかりませんでした。"
            "PATH または `.env` の `AGY_BIN` を確認してください。"
        )
        store.upsert_command_run(
            message_id=cmd.message_id,
            in_reply_to=cmd.in_reply_to,
            from_email=cmd.from_email,
            subject=cmd.subject,
            instruction_text=cmd.instruction,
            status="failed",
            error_message=err_msg,
        )
        send_html_email(
            root,
            to_addr=cmd.from_email,
            in_reply_to=cmd.message_id,
            references=cmd.references or cmd.message_id,
            subject=f"[AI対応失敗] Re: {cmd.subject}",
            html=_build_status_email_html(
                badge_text="ERROR",
                badge_color="#dc2626",
                title="agy CLI が見つからないため実行できませんでした",
                instruction=cmd.instruction,
                summary_title="エラー内容",
                summary_body=err_msg,
                site_url=site_url,
            ),
            text=f"{err_msg}\n\n指示: {cmd.instruction}",
        )
        return

    if not is_retry:
        try:
            send_html_email(
                root,
                to_addr=cmd.from_email,
                in_reply_to=cmd.message_id,
                references=cmd.references or cmd.message_id,
                subject=f"[AI受付] Re: {cmd.subject}",
                html=_build_status_email_html(
                    badge_text="AI 受付完了",
                    badge_color="#1B3A6B",
                    title="ご指示を受け付けました。AIによる実装と公開前検査を開始します",
                    instruction=cmd.instruction,
                    summary_title="処理フロー",
                    summary_body=(
                        "1. Git最新化＆バックアップ\n"
                        "2. Antigravity (agy) による自動実装\n"
                        "3. 品質ゲート検証 (ruff / pytest / build / ad-check / publish-check)\n"
                        "4. 通過時のみ GitHub push ＆ Cloudflare Pages 配置を起動"
                        "（失敗時は自動ロールバック）"
                    ),
                    site_url=site_url,
                ),
                text=(
                    "ご指示を受け付けました。AIによる修正・検査・本番反映を開始します。\n\n"
                    f"指示:\n{cmd.instruction}"
                ),
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[ai-agent] ACK mail warning: {exc}", flush=True)

    base_sha = ""
    try:
        base_sha = _run_cmd(root, ["git", "rev-parse", "HEAD"], timeout=15).stdout.strip()
        if _git_changed_paths(root):
            _run_cmd(
                root,
                [
                    "git",
                    *git_author,
                    "stash",
                    "push",
                    "-u",
                    "-m",
                    f"pre-ai-mail-{int(time.time())}",
                ],
                timeout=30,
            )
            base_sha = _run_cmd(root, ["git", "rev-parse", "HEAD"], timeout=15).stdout.strip()

        # 日次パイプラインの最新データを取り込む
        fetch_res = _run_cmd(root, ["git", "fetch", "origin", "main"], timeout=30, check=False)
        if fetch_res.returncode == 0:
            _run_cmd(root, ["git", "merge", "--ff-only", "origin/main"], timeout=30, check=False)
            base_sha = _run_cmd(root, ["git", "rev-parse", "HEAD"], timeout=15).stdout.strip()

        runs_dir = root / "data" / "runs"
        pre_runs = {p.name for p in runs_dir.glob("*.json")} if runs_dir.is_dir() else set()

        prompt = _build_auto_implement_prompt(cmd)
        builder_model = get_setting(root, "AGY_BUILDER_MODEL", "gemini-pro-orchestrator")
        agy_proc = run_persistent_agy_turn(
            root,
            agy_bin,
            prompt=prompt,
            extra_args=[
                "--dangerously-skip-permissions",
                "--print-timeout",
                "15m",
                "--disable-slash-commands",
            ],
            timeout_seconds=960,
            model=builder_model,
        )
        if agy_proc.returncode != 0:
            raise RuntimeError(f"{agy_proc.stderr}\n{agy_proc.stdout}")

        ai_summary = _parse_agy_response_text(agy_proc.stdout) or "処理が完了しました。"

        # もし agy が手元ビルドを試していた場合の一時ファイルを先に掃除
        _cleanup_local_build_artifacts(root, pre_runs)
        changed_files = _git_changed_paths(root)

        forbidden = [f for f in changed_files if _FORBIDDEN_CHANGE_RE.search(f.replace("\\", "/"))]
        if forbidden:
            _rollback_to_sha(root, base_sha)
            raise RuntimeError(
                "保護対象ファイルへの変更が検知されたため安全のため自動ロールバックしました: "
                f"{', '.join(forbidden)}"
            )

        if not changed_files:
            store.upsert_command_run(
                message_id=cmd.message_id,
                in_reply_to=cmd.in_reply_to,
                from_email=cmd.from_email,
                subject=cmd.subject,
                instruction_text=cmd.instruction,
                status="answered",
                ai_summary=ai_summary,
            )
            send_html_email(
                root,
                to_addr=cmd.from_email,
                in_reply_to=cmd.message_id,
                references=cmd.references or cmd.message_id,
                subject=f"[AI回答] Re: {cmd.subject}",
                html=_build_status_email_html(
                    badge_text="AI 回答",
                    badge_color="#4f46e5",
                    title="AIエージェントからの回答です（コード変更なし）",
                    instruction=cmd.instruction,
                    summary_title="AI 回答内容",
                    summary_body=ai_summary,
                    site_url=site_url,
                ),
                text=f"AI回答:\n{ai_summary}",
            )
            return

        # 厳格品質ゲート（data/raw を巻き込まないよう scan-secrets は --staged で検査）
        try:
            _run_cmd(root, ["uv", "run", "ruff", "check", "src", "tests", "tools"], timeout=120)
            _run_cmd(root, ["uv", "run", "pytest", "-q"], timeout=240)
            _run_cmd(root, ["uv", "run", "sitemill", "build"], timeout=300)
            _run_cmd(root, ["uv", "run", "akiya-atlas", "ad-check"], timeout=120)
            _run_cmd(root, ["uv", "run", "akiya-atlas", "publish-check"], timeout=120)
            _cleanup_local_build_artifacts(root, pre_runs)
            changed_files = _git_changed_paths(root)
            _run_cmd(root, ["git", "add", "--", *changed_files], timeout=30)
            _run_cmd(root, ["uv", "run", "sitemill", "scan-secrets", "--staged"], timeout=60)
        except Exception as verify_err:  # noqa: BLE001
            _rollback_to_sha(root, base_sha)
            err_detail = str(verify_err)
            store.upsert_command_run(
                message_id=cmd.message_id,
                in_reply_to=cmd.in_reply_to,
                from_email=cmd.from_email,
                subject=cmd.subject,
                instruction_text=cmd.instruction,
                status="rolled_back",
                changed_files="\n".join(changed_files),
                ai_summary=ai_summary,
                error_message=f"検査失敗のため自動ロールバック済み: {err_detail}",
            )
            send_html_email(
                root,
                to_addr=cmd.from_email,
                in_reply_to=cmd.message_id,
                references=cmd.references or cmd.message_id,
                subject=f"[AI対応失敗] Re: {cmd.subject}",
                html=_build_status_email_html(
                    badge_text="自動ロールバック",
                    badge_color="#dc2626",
                    title="公開前検査・テストに失敗したため本番反映せず元に戻しました",
                    instruction=cmd.instruction,
                    summary_title="エラー詳細（自動復旧済み）",
                    summary_body=err_detail,
                    site_url=site_url,
                    details=[
                        ("ロールバック先", base_sha[:7]),
                        ("変更しようとしたファイル", ", ".join(changed_files)),
                    ],
                ),
                text=f"検査失敗のため自動ロールバックしました ({base_sha[:7]}).\n\n{err_detail}",
            )
            return

        short_title = re.sub(r"\s+", " ", cmd.instruction).strip()[:48] or "メール指示による改善"
        _run_cmd(
            root,
            [
                "git",
                *git_author,
                "commit",
                "-m",
                f"feat(ai-mail): {short_title}",
                "--",
                *changed_files,
            ],
            timeout=30,
        )
        short_sha = _run_cmd(
            root, ["git", "rev-parse", "--short", "HEAD"], timeout=15
        ).stdout.strip()

        # push（日次パイプラインと同時に走った場合は rebase して最大3回リトライ）
        push_status = "GitHub main への push 成功"
        pushed = False
        for _ in range(3):
            p_res = _run_cmd(root, ["git", "push", "origin", "HEAD:main"], timeout=45, check=False)
            if p_res.returncode == 0:
                pushed = True
                break
            _run_cmd(root, ["git", "fetch", "origin", "main"], timeout=30, check=False)
            rb = _run_cmd(root, ["git", "rebase", "origin/main"], timeout=30, check=False)
            if rb.returncode != 0:
                _run_cmd(root, ["git", "rebase", "--abort"], timeout=15, check=False)
                break
        if not pushed:
            push_status = "GitHub push 失敗（手元コミットは保持。認証・競合を確認してください）"

        # Cloudflare Pages 本番配置ワークフロー（mode=deploy-only）の起動
        deploy_status = "未実行（push 未完了）"
        if pushed:
            gh_bin = shutil.which("gh")
            if gh_bin:
                wf_res = _run_cmd(
                    root,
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
                    deploy_status = (
                        "GitHub Actions `pipeline (mode=deploy-only)` を起動済み"
                        "（数分で Cloudflare Pages に反映）"
                    )
                else:
                    deploy_status = (
                        "push 完了（`gh workflow run` はスキップ。"
                        "次回の定時パイプラインまたは手動実行で反映）"
                    )
            else:
                deploy_status = (
                    "push 完了（ホストに `gh` CLI が無いため次回の定時パイプラインで本番反映）"
                )

        store.upsert_command_run(
            message_id=cmd.message_id,
            in_reply_to=cmd.in_reply_to,
            from_email=cmd.from_email,
            subject=cmd.subject,
            instruction_text=cmd.instruction,
            status="succeeded",
            commit_sha=short_sha,
            changed_files="\n".join(changed_files),
            ai_summary=ai_summary,
        )

        send_html_email(
            root,
            to_addr=cmd.from_email,
            in_reply_to=cmd.message_id,
            references=cmd.references or cmd.message_id,
            subject=f"[AI対応完了] Re: {cmd.subject}",
            html=_build_status_email_html(
                badge_text="検査通過 & 反映完了",
                badge_color="#059669",
                title="ご指示の改善を自動実装し、全検査通過・GitHub反映を完了しました",
                instruction=cmd.instruction,
                summary_title="AI 対応内容サマリー",
                summary_body=ai_summary,
                site_url=site_url,
                details=[
                    ("コミット", f"{short_sha} ({push_status})"),
                    ("変更ファイル", ", ".join(changed_files)),
                    ("本番デプロイ", deploy_status),
                ],
            ),
            text=(
                f"自動改修と全検査が完了しました。\n"
                f"コミット: {short_sha} ({push_status})\n"
                f"本番デプロイ: {deploy_status}\n"
                f"変更ファイル: {', '.join(changed_files)}\n\n"
                f"AI対応内容:\n{ai_summary}\n\n{site_url}"
            ),
        )
    except Exception as exc:  # noqa: BLE001
        raw_err = str(exc)
        concise_err = _extract_concise_error("", raw_err)
        if base_sha:
            _rollback_to_sha(root, base_sha)

        quota_delay = parse_quota_reset_delay_seconds(raw_err)
        next_attempt = retry_attempt + 1
        if quota_delay is not None and next_attempt <= MAX_QUOTA_RETRY_ATTEMPTS:
            next_epoch = time.time() + quota_delay
            resume_jst = datetime.fromtimestamp(next_epoch, tz=JST).strftime("%H:%M JST")
            wait_min = max(1, round(quota_delay / 60))
            pending_retries[cmd.message_id] = PendingQuotaRetry(
                cmd=cmd,
                next_retry_epoch=next_epoch,
                attempts=next_attempt,
            )
            store.upsert_command_run(
                message_id=cmd.message_id,
                in_reply_to=cmd.in_reply_to,
                from_email=cmd.from_email,
                subject=cmd.subject,
                instruction_text=cmd.instruction,
                status="quota_waiting",
                error_message=(
                    f"クォータ回復待ち（{resume_jst} 頃に自動再試行 "
                    f"{next_attempt}/{MAX_QUOTA_RETRY_ATTEMPTS}）"
                ),
            )
            if next_attempt == 1:
                try:
                    send_html_email(
                        root,
                        to_addr=cmd.from_email,
                        in_reply_to=cmd.message_id,
                        references=cmd.references or cmd.message_id,
                        subject=f"[AI待機中] Re: {cmd.subject}",
                        html=_build_status_email_html(
                            badge_text="クォータ回復待ち",
                            badge_color="#d97706",
                            title=(
                                f"AI利用枠の一時上限に達したため、"
                                f"{resume_jst} 頃に自動で再実行します"
                            ),
                            instruction=cmd.instruction,
                            summary_title="自動リトライ予約済み（メール再送は不要です）",
                            summary_body=(
                                "Antigravity (agy) の利用枠が一時上限に達していました。\n"
                                f"約 {wait_min} 分後（{resume_jst} 頃）に自動で実装・検査を再開し、"
                                f"完了メールをお送りします。\n\n詳細: {concise_err}"
                            ),
                            site_url=site_url,
                        ),
                        text=(
                            f"AI利用枠上限のため {resume_jst} 頃に自動再実行します"
                            f"（再送不要）。\n\n{concise_err}"
                        ),
                    )
                except Exception:  # noqa: BLE001
                    pass
            return

        pending_retries.pop(cmd.message_id, None)
        store.upsert_command_run(
            message_id=cmd.message_id,
            in_reply_to=cmd.in_reply_to,
            from_email=cmd.from_email,
            subject=cmd.subject,
            instruction_text=cmd.instruction,
            status="failed",
            error_message=concise_err,
        )
        try:
            send_html_email(
                root,
                to_addr=cmd.from_email,
                in_reply_to=cmd.message_id,
                references=cmd.references or cmd.message_id,
                subject=f"[AI対応失敗] Re: {cmd.subject}",
                html=_build_status_email_html(
                    badge_text="対応失敗",
                    badge_color="#dc2626",
                    title="自動対応中にエラーが発生しました（元状態へ戻しています）",
                    instruction=cmd.instruction,
                    summary_title="エラー詳細",
                    summary_body=concise_err,
                    site_url=site_url,
                ),
                text=f"自動対応中にエラーが発生しました:\n{concise_err}",
            )
        except Exception:  # noqa: BLE001
            pass


def print_agent_diagnostics(ws: Workspace) -> None:
    """`--check-only` 用の環境診断出力。"""
    from akiya_atlas.analytics_clients import resolve_service_account_raw_key

    cfg = MailerSettings.load(ws.root)
    agy_bin = resolve_agy_binary(ws.root)
    gh_bin = shutil.which("gh")
    sync_on, sync_h, sync_m = resolve_daily_sync_schedule(ws.root)
    ga4_mid = get_setting(ws.root, "GA4_MEASUREMENT_ID")
    ga4_pid = get_setting(ws.root, "GA4_PROPERTY_ID")
    has_sa = bool(resolve_service_account_raw_key(ws))
    prop_label = ga4_pid or ("Admin API自動解決" if ga4_mid else "(未設定)")
    sa_label = "設定済み" if has_sa else "未設定 (GA4_SERVICE_ACCOUNT_KEY)"
    mail_status = cfg.smtp_user if cfg.configured else "未設定 (SMTP_USER / SMTP_PASS)"
    sync_label = (
        f"有効 (毎日 {sync_h:02d}:{sync_m:02d} JST / API不要・agy抽出)"
        if sync_on
        else "無効 (DAILY_SYNC_ENABLED=false)"
    )

    print("====================================================")
    print("空き家アトラス Host AI Agent - 環境診断")
    print("====================================================")
    print(f"リポジトリ       : {ws.root}")
    print(f"agy CLI パス     : {agy_bin or '(未検出)'}")
    print(f"gh CLI パス      : {gh_bin or '(未検出 - pushのみ実行)'}")
    print(f"日次データ更新   : {sync_label}")
    print(f"GA4 測定ID       : {ga4_mid or '(未設定)'}")
    print(f"GA4 プロパティID : {prop_label}")
    print(f"GA4 API 認証鍵   : {sa_label}")
    print(f"メール送受信     : {mail_status}")
    print(f"許可返信アドレス : {', '.join(cfg.allowed_senders) or '(なし)'}")
    print("====================================================")


def run_agent_loop(ws: Workspace, *, poll_once: bool = False) -> None:
    """常駐ループ（または `--poll-once` で1サイクルのみ実行）。"""
    store = AgentStateStore(ws.root / "logs" / "ai_agent.db")
    report_retry_counts: dict[str, int] = {}
    pending_quota_retries: dict[str, PendingQuotaRetry] = {}
    sync_on, sync_h, sync_m = resolve_daily_sync_schedule(ws.root)

    def _cycle() -> None:
        run_scheduled_data_sync_tick(ws, store)
        run_scheduled_report_tick(ws, store, report_retry_counts)

        # クォータ回復待ちの再試行消化
        now_ep = time.time()
        for msg_id, entry in list(pending_quota_retries.items()):
            if now_ep < entry.next_retry_epoch:
                continue
            pending_quota_retries.pop(msg_id, None)
            execute_email_command(
                ws,
                store,
                pending_quota_retries,
                entry.cmd,
                is_retry=True,
                retry_attempt=entry.attempts,
            )

        # Gmail IMAP ポーリング
        for cmd in poll_gmail_for_commands(ws, store):
            print(f"[ai-agent] Executing mail instruction: {cmd.subject}", flush=True)
            execute_email_command(ws, store, pending_quota_retries, cmd)

    if poll_once:
        _cycle()
        return

    sync_desc = f"Sync {sync_h:02d}:{sync_m:02d}" if sync_on else "Sync off"
    print(
        "[ai-agent] Started 24/7 Agy Data Sync & GA4 Report & Gmail Reply Agent "
        f"({sync_desc} / Daily 09:15 / Weekly Mon 09:20 / Monthly 1st 09:25 JST, 60s poll)...",
        flush=True,
    )
    while True:
        try:
            _cycle()
        except Exception as exc:  # noqa: BLE001
            print(f"[ai-agent] Cycle error: {exc}", flush=True)
        time.sleep(POLL_INTERVAL_SECONDS)
