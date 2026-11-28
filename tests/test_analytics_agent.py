"""統合アクセス解析・GA4タグ/オプトアウト・HTMLメール生成・メール返信自動改修エージェントの試験。"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sitemill import commands
from sitemill.settings import Workspace
from tests.test_affiliates import _ready_offers
from tests.test_pages import SOURCES_YAML, _fv, _listing

from akiya_atlas import ad_check, affiliates
from akiya_atlas.analytics_clients import (
    Ga4WindowStats,
    RumWindowStats,
    SearchPageStat,
    SearchQueryStat,
    SearchWindowStats,
)
from akiya_atlas.analytics_report import (
    build_analytics_report_data,
    classify_page_kind,
    resolve_report_period_range,
)
from akiya_atlas.env_config import MailerSettings, resolve_ga4_measurement_id
from akiya_atlas.host_ai_agent import (
    AgentStateStore,
    extract_reply_instruction,
    is_target_instruction_subject,
    parse_quota_reset_delay_seconds,
)
from akiya_atlas.report_email import render_analytics_report_email
from akiya_atlas.service import service

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def sample_ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.delenv("GOOGLE_MAPS_EMBED_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GA4_MEASUREMENT_ID", raising=False)
    shutil.copy(REPO / "site.toml", tmp_path / "site.toml")
    shutil.copytree(REPO / "templates", tmp_path / "templates")
    shutil.copytree(REPO / "static", tmp_path / "static")
    (tmp_path / "data" / "sources").mkdir(parents=True)
    (tmp_path / "data" / "sources" / "nagano.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()
    row = _listing(
        "nagano-tomi", "202193", "322", deal_type="sale", price=_fv(5_000_000, "500万円")
    )
    (tmp_path / "data" / "records" / "nagano-tomi.jsonl").write_text(
        json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_ga4_tags_and_privacy_disclosure_switch_cleanly(
    sample_ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(affiliates, "OFFERS", _ready_offers())

    # 1. 未設定時: gtag.js を出さず、Cookie 不使用の従来記載を保つ
    commands.cmd_build(commands.Runtime(ws=sample_ws, service=service))
    top_no_ga = (sample_ws.dist_dir / "index.html").read_text(encoding="utf-8")
    about_no_ga = (sample_ws.dist_dir / "about/index.html").read_text(encoding="utf-8")
    assert "googletagmanager.com/gtag/js" not in top_no_ga
    assert "本サイトは Cookie を使用していません" in about_no_ga
    assert "analytics-optout" not in about_no_ga

    # 2. GA4_MEASUREMENT_ID 設定時: オプトアウト判定・gtag.js・イベント計測・/about/ 開示が出る
    monkeypatch.setenv("GA4_MEASUREMENT_ID", "G-TEST1234AB")
    commands.cmd_build(commands.Runtime(ws=sample_ws, service=service))
    top_ga = (sample_ws.dist_dir / "index.html").read_text(encoding="utf-8")
    about_ga = (sample_ws.dist_dir / "about/index.html").read_text(encoding="utf-8")
    go_ga = (sample_ws.dist_dir / "go/kaitai-110/owners-consult/index.html").read_text(
        encoding="utf-8"
    )

    assert "googletagmanager.com/gtag/js?id=G-TEST1234AB" in top_ga
    assert "aa_analytics_optout" in top_ga
    assert "official_link_click" in top_ga
    assert "affiliate_redirect" in go_ga
    assert "Google Analytics（GA4）" in about_ga
    assert "analytics-optout" in about_ga
    assert "本サイトは Cookie を使用していません" not in about_ga

    # ad-check も問題なく通過する
    problems, _ = ad_check.check(sample_ws.dist_dir)
    assert problems == []


def test_invalid_ga4_measurement_id_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GA4_MEASUREMENT_ID", "UA-12345-1")
    with pytest.raises(ValueError, match="GA4_MEASUREMENT_ID"):
        resolve_ga4_measurement_id(tmp_path)


def test_report_period_ranges_in_jst() -> None:
    # 2026-11-30 01:00 UTC == 2026-11-30 10:00 JST (月曜)
    now = datetime(2026, 11, 30, 1, 0, tzinfo=UTC)

    daily = resolve_report_period_range("daily", "previous", now)
    assert daily.start_day == date(2026, 11, 29)
    assert daily.prev_start_day == date(2026, 11, 28)

    weekly = resolve_report_period_range("weekly", "previous", now)
    assert weekly.start_day == date(2026, 11, 23)
    assert weekly.end_day == date(2026, 11, 29)
    assert weekly.prev_start_day == date(2026, 11, 16)
    assert weekly.prev_end_day == date(2026, 11, 22)

    monthly = resolve_report_period_range("monthly", "previous", now)
    assert monthly.start_day == date(2026, 10, 1)
    assert monthly.end_day == date(2026, 10, 31)
    assert monthly.prev_start_day == date(2026, 9, 1)
    assert monthly.prev_end_day == date(2026, 9, 30)


def test_classify_page_kind() -> None:
    assert classify_page_kind("/") == "トップ"
    assert classify_page_kind("/owners/") == "所有者向け"
    assert classify_page_kind("/owners/nagano/") == "所有者向け"
    assert classify_page_kind("/nagano/") == "都道府県"
    assert classify_page_kind("/nagano/202193-tomi/") == "市町村"
    assert classify_page_kind("/nagano/202193-tomi/322/") == "物件詳細"
    assert classify_page_kind("/go/kaitai-110/owners-consult/") == "広告転送"


def test_integrated_report_and_email_rendering(sample_ws: Workspace) -> None:
    rum_now = RumWindowStats(
        status="ok",
        page_views=420,
        visits=310,
        by_path={
            "/": 120,
            "/nagano/202193-tomi/": 180,
            "/owners/": 25,
            "/go/kaitai-110/owners-consult/": 3,
        },
        hourly_jst={**dict.fromkeys(range(24), 5), 21: 65},
        devices={"mobile": 280, "desktop": 130, "tablet": 10},
        referrers={"www.google.com": 210, "search.yahoo.co.jp": 40},
    )
    rum_prev = RumWindowStats(status="ok", page_views=350, visits=260, by_path={"/owners/": 15})

    ga4_now = Ga4WindowStats(
        status="ok",
        page_views=450,
        active_users=330,
        sessions=360,
        by_path={
            "/": 130,
            "/nagano/202193-tomi/": 190,
            "/owners/": 30,
            "/go/kaitai-110/owners-consult/": 4,
        },
        hourly_jst={**dict.fromkeys(range(24), 6), 21: 70},
        devices={"mobile": 300, "desktop": 140, "tablet": 10},
        referrers={"google": 240, "(direct)": 80},
        events={"official_link_click": 48, "owner_cta_click": 12, "affiliate_click": 4},
    )
    ga4_prev = Ga4WindowStats(
        status="ok", page_views=360, active_users=270, by_path={"/owners/": 20}
    )

    low_page = SearchPageStat(
        path="/kochi/392031-aki/", impressions=120, clicks=1, position_weighted=960.0
    )
    gsc_now = SearchWindowStats(
        status="ok",
        impressions=1500,
        clicks=65,
        ctr_pct=4.3,
        avg_position=8.2,
        by_path={
            "/nagano/202193-tomi/": SearchPageStat(
                path="/nagano/202193-tomi/", impressions=200, clicks=18, position_weighted=1300.0
            ),
            "/kochi/392031-aki/": low_page,
        },
        top_queries=[
            SearchQueryStat(
                query="東御市 空き家バンク", impressions=90, clicks=14, position_weighted=540.0
            )
        ],
        low_ctr_pages=[low_page],
        indexed_urls=1844,
        inspected_urls=2400,
        submitted_urls=6126,
    )
    gsc_prev = SearchWindowStats(status="ok", impressions=1200, clicks=50)

    data = build_analytics_report_data(
        sample_ws,
        "weekly",
        "previous",
        now_utc=datetime(2026, 11, 30, 1, 0, tzinfo=UTC),
        with_ai=False,
        rum_override=(rum_now, rum_prev),
        ga4_override=(ga4_now, ga4_prev),
        gsc_override=(gsc_now, gsc_prev),
    )
    from akiya_atlas.ai_analyst import build_rule_based_commentary

    data.ai_commentary = build_rule_based_commentary(data)

    assert data.kpi.traffic_source_label == "GA4"
    assert data.kpi.page_views == 450
    assert data.kpi.pv_delta_pct == 25.0
    assert data.kpi.owners_pv == 30
    assert data.kpi.official_link_clicks == 48
    assert data.kpi.ad_clicks == 4
    assert data.peak_hour == 21
    assert len(data.ai_commentary.proposals) == 3

    subject, html, text = render_analytics_report_email(data)
    assert subject.startswith("[空き家アトラス] 週次レポート")
    assert "450PV" in subject and "検索65Click" in subject and "広告4Click" in subject
    assert "🤖 AI アナリスト総評" in html
    assert "東御市 空き家バンク" in html
    assert "/kochi/392031-aki/" in html
    assert "案1:" in text


def test_reply_parser_and_subject_isolation() -> None:
    raw_mail = (
        "案1を実装して\n"
        "よろしくお願いします。\n\n"
        "2026年11月29日(日) 9:15 空き家アトラス Analytics <test@gmail.com>:\n"
        "> [空き家アトラス] 日次レポート\n"
        "> 案1: 市町村ページの導線強化\n"
    )
    inst, ctx = extract_reply_instruction(raw_mail)
    assert inst == "案1を実装して\nよろしくお願いします。"
    assert "案1: 市町村ページの導線強化" in ctx

    # 空き家アトラス宛て返信・直接指示のみ受理
    assert is_target_instruction_subject(
        "Re: [空き家アトラス] 日次レポート (2026/11/28) | 120PV", True
    )
    assert is_target_instruction_subject("[空き家アトラス指示] トップの見出しを調整して", False)
    assert is_target_instruction_subject("[AKIYA指示] 案2を進めて", False)

    # 自身の自動返信メールや cammetry2 のメールには絶対に反応しない
    assert not is_target_instruction_subject("[AI受付] Re: [空き家アトラス] 日次レポート", True)
    assert not is_target_instruction_subject(
        "[AI対応完了] Re: [空き家アトラス] 日次レポート", True
    )
    assert not is_target_instruction_subject(
        "Re: [CAMMETRY // JP] 日次レポート (2026/11/28)", True
    )


def test_quota_delay_and_sqlite_state_store(tmp_path: Path) -> None:
    sample_err = (
        'AGY_ERROR: {"error_code": 429, '
        '"short_error": "Individual quota reached. Resets in 1h 10m 0s"}'
    )
    delay = parse_quota_reset_delay_seconds(sample_err)
    # 70分 (4200秒) + 2分バッファ (120秒) = 4320秒
    assert delay == 4320
    assert parse_quota_reset_delay_seconds("SyntaxError: invalid syntax") is None

    store = AgentStateStore(tmp_path / "logs" / "ai_agent.db")
    assert not store.has_report_sent("daily", "2026-11-28")
    store.record_report_run(
        report_type="daily",
        period_key="2026-11-28",
        recipient="admin@example.com",
        status="sent",
        subject="[空き家アトラス] 日次レポート",
    )
    assert store.has_report_sent("daily", "2026-11-28")

    assert not store.is_command_processed("<msg-1@example.com>")
    store.upsert_command_run(
        message_id="<msg-1@example.com>",
        in_reply_to="<rep@example.com>",
        from_email="admin@example.com",
        subject="Re: [空き家アトラス] 日次レポート",
        instruction_text="案1を実装して",
        status="succeeded",
        commit_sha="abc1234",
    )
    assert store.is_command_processed("<msg-1@example.com>")


def test_mailer_settings_strips_app_password_spaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.delenv("SMTP_PASS", raising=False)
    monkeypatch.delenv("REPORT_TO_EMAIL", raising=False)
    (tmp_path / ".env").write_text(
        "SMTP_USER=owner@example.com\nSMTP_PASS='abcd efgh ijkl mnop'\n",
        encoding="utf-8",
    )
    cfg = MailerSettings.load(tmp_path)
    assert cfg.configured
    assert cfg.smtp_pass == "abcdefghijklmnop"
    assert cfg.report_to == "owner@example.com"
