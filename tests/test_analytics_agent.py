"""GA4単独アクセス解析・プロパティ自動解決・データ劣化防止ガード・メール返信自動改修エージェントの試験。"""

from __future__ import annotations

import importlib.util
import json
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sitemill import commands
from sitemill.diff.state import CrawlState, UrlState
from sitemill.settings import Workspace
from sitemill.store.records import RecordStore
from tests.test_affiliates import _ready_offers
from tests.test_pages import SOURCES_YAML, _fv, _listing

from akiya_atlas import ad_check, affiliates
from akiya_atlas.analytics_clients import Ga4WindowStats, discover_ga4_property_id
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
    monkeypatch.delenv("GA4_PROPERTY_ID", raising=False)
    monkeypatch.delenv("GA4_SERVICE_ACCOUNT_KEY", raising=False)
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
    monkeypatch.setenv("GA4_MEASUREMENT_ID", "G-F515P6E1CQ")
    commands.cmd_build(commands.Runtime(ws=sample_ws, service=service))
    top_ga = (sample_ws.dist_dir / "index.html").read_text(encoding="utf-8")
    about_ga = (sample_ws.dist_dir / "about/index.html").read_text(encoding="utf-8")
    go_ga = (sample_ws.dist_dir / "go/kaitai-110/owners-consult/index.html").read_text(
        encoding="utf-8"
    )

    assert "googletagmanager.com/gtag/js?id=G-F515P6E1CQ" in top_ga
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


def test_discover_ga4_property_id_from_measurement_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1beta/accountSummaries":
            return httpx.Response(
                200,
                json={
                    "accountSummaries": [
                        {
                            "account": "accounts/111",
                            "propertySummaries": [
                                {"property": "properties/100000001"},
                                {"property": "properties/987654321"},
                            ],
                        }
                    ]
                },
            )
        if path == "/v1beta/properties/100000001/dataStreams":
            return httpx.Response(
                200,
                json={
                    "dataStreams": [
                        {
                            "webStreamData": {
                                "measurementId": "G-OTHER99999",
                                "defaultUri": "https://other.example.com",
                            }
                        }
                    ]
                },
            )
        if path == "/v1beta/properties/987654321/dataStreams":
            return httpx.Response(
                200,
                json={
                    "dataStreams": [
                        {
                            "webStreamData": {
                                "measurementId": "G-F515P6E1CQ",
                                "defaultUri": "https://akiya-atlas.com",
                            }
                        }
                    ]
                },
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        prop_id, err = discover_ga4_property_id(
            client,
            {"Authorization": "Bearer test-token"},
            measurement_id="G-F515P6E1CQ",
            site_host="akiya-atlas.com",
        )
    assert err == ""
    assert prop_id == "987654321"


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


def test_ga4_only_report_and_email_rendering(
    sample_ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GA4_MEASUREMENT_ID", "G-F515P6E1CQ")
    ga4_now = Ga4WindowStats(
        status="ok",
        property_id="987654321",
        page_views=450,
        active_users=330,
        sessions=360,
        by_path={
            "/": 130,
            "/nagano/202193-tomi/": 190,
            "/owners/": 30,
            "/go/kaitai-110/owners-consult/": 4,
        },
        users_by_path={
            "/": 100,
            "/nagano/202193-tomi/": 150,
            "/owners/": 24,
        },
        hourly_jst={**dict.fromkeys(range(24), 6), 21: 70},
        devices={"mobile": 300, "desktop": 140, "tablet": 10},
        referrers={"google / organic": 240, "(direct) / (none)": 80},
        events={"official_link_click": 48, "owner_cta_click": 12, "affiliate_click": 4},
    )
    ga4_prev = Ga4WindowStats(
        status="ok",
        property_id="987654321",
        page_views=360,
        active_users=270,
        by_path={"/owners/": 20},
        events={"official_link_click": 32},
    )

    data = build_analytics_report_data(
        sample_ws,
        "weekly",
        "previous",
        now_utc=datetime(2026, 11, 30, 1, 0, tzinfo=UTC),
        with_ai=False,
        ga4_override=(ga4_now, ga4_prev),
    )
    from akiya_atlas.ai_analyst import build_rule_based_commentary

    data.ai_commentary = build_rule_based_commentary(data)

    assert data.kpi.traffic_source_label == "GA4"
    assert data.kpi.page_views == 450
    assert data.kpi.pv_delta_pct == 25.0
    assert data.kpi.official_link_clicks == 48
    assert data.kpi.official_clicks_delta_pct == 50.0
    assert data.kpi.owners_pv == 30
    assert data.kpi.ad_clicks == 4
    assert data.peak_hour == 21
    assert len(data.ai_commentary.proposals) == 3

    subject, html, text = render_analytics_report_email(data)
    assert subject.startswith("[空き家アトラス] 週次レポート")
    assert "450PV (330UU)" in subject
    assert "公式送客48回" in subject
    assert "広告4回" in subject
    assert "🤖 AI アナリスト総評" in html
    assert "Google 自然検索" in html
    assert "/nagano/202193-tomi/" in html
    assert "Search Console" not in html
    assert "Cloudflare RUM" not in html
    assert "案1:" in text


def test_finalize_protects_pending_extract_records_from_false_stale(
    sample_ws: Workspace,
) -> None:
    now = datetime(2026, 11, 29, 0, 0, tzinfo=UTC)
    old_seen = (now - timedelta(days=45)).isoformat()

    url_pending = "https://www.city.tomi.nagano.jp/akiya/pending"
    url_done = "https://www.city.tomi.nagano.jp/akiya/done"

    r_pending = _listing("nagano-tomi", "202193", "101", deal_type="sale")
    r_pending["source_url"] = url_pending
    r_pending["last_seen_at"] = old_seen

    r_gone = _listing("nagano-tomi", "202193", "102", deal_type="sale")
    r_gone["source_url"] = url_done
    r_gone["last_seen_at"] = old_seen

    rec_file = sample_ws.data_dir / "records" / "nagano-tomi.jsonl"
    rec_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in (r_pending, r_gone)) + "\n",
        encoding="utf-8",
    )

    state = CrawlState()
    # 101 の元ページ: HTTP取得は成功しているが内容変化後に LLM エラーで pending_extract のまま
    state.urls[url_pending] = UrlState(
        url=url_pending,
        source_id="nagano-tomi",
        kind="listing_index",
        content_hash="new_hash",
        extracted_hash="old_hash",
        fetched_at=now,
        pending_extract=True,
    )
    # 102 の元ページ: 新しい内容の抽出まで完了したが 102 はもう一覧に無かった
    state.urls[url_done] = UrlState(
        url=url_done,
        source_id="nagano-tomi",
        kind="listing_index",
        content_hash="same_hash",
        extracted_hash="old_done_hash",
        fetched_at=now,
        pending_extract=False,
    )
    # ※ url_done を「抽出完了済み」にするため content_hash == extracted_hash ではなく、
    # 抽出完了時点で存在しなかったレコードを再現: extracted_hash == content_hash にすると
    # mark_read が「一覧ページを読めた」として同URLの物件を進めてしまうが、
    # 個別詳細URLが 404 になったケース（error あり）を検証する
    state.urls[url_done] = UrlState(
        url=url_done,
        source_id="nagano-tomi",
        kind="listing_detail",
        content_hash="same_hash",
        extracted_hash="same_hash",
        fetched_at=now - timedelta(days=45),
        error="HTTP 404",
        pending_extract=False,
    )
    state.save(sample_ws.state_dir / "crawl.json")

    service.finalize(sample_ws, now=now)

    after = RecordStore(rec_file)
    # 未抽出ページの物件は 45 日経過していても誤って stale にならない
    assert after.get(r_pending["record_id"])["status"] == "active"
    # 取得エラー（404）で 45 日経過した物件は正しく stale になる
    assert after.get(r_gone["record_id"])["status"] == "stale"


def test_check_extract_health_script(tmp_path: Path) -> None:
    script_path = REPO / ".github" / "scripts" / "check_extract_health.py"
    spec = importlib.util.spec_from_file_location("check_extract_health", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    bad_report = tmp_path / "latest-extract.json"
    bad_report.write_text(
        json.dumps(
            {
                "counts": {"extract": {"llm_errors": 28}},
                "errors": [
                    "https://example.lg.jp/akiya: Anthropic API error (HTTP 401): "
                    '{"error":{"type":"authentication_error","message":"invalid x-api-key"}}'
                ],
            }
        ),
        encoding="utf-8",
    )
    healthy, reason = mod.inspect_extract_run(bad_report)
    assert not healthy
    assert "401" in reason

    ok_report = tmp_path / "ok-extract.json"
    ok_report.write_text(
        json.dumps({"counts": {"extract": {"pages": 12}}, "errors": []}),
        encoding="utf-8",
    )
    healthy_ok, _ = mod.inspect_extract_run(ok_report)
    assert healthy_ok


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

    assert is_target_instruction_subject(
        "Re: [空き家アトラス] 日次レポート (2026/11/28) | 120PV", True
    )
    assert is_target_instruction_subject("[空き家アトラス指示] トップの見出しを調整して", False)
    assert is_target_instruction_subject("[AKIYA指示] 案2を進めて", False)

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


def test_agy_llm_provider_extracts_listings_without_api_key(
    sample_ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from sitemill.store.raw import RawCache

    from akiya_atlas.agy_provider import AgyLLMProvider

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    url = "https://www.city.tomi.nagano.jp/akiya/list"
    # INLINE_PROMPT_MAX_CHARS を超える長文で一時ファイル経路も検証
    padding = "空き家案内テキスト。" * 800
    html = (
        "<html><body><h1>東御市空き家バンク</h1>"
        "<article>物件番号 No.555 / 所在地 東御市田中 / 売買価格 380万円 / "
        "土地面積 250㎡ / 建物面積 92㎡ / 建築年 昭和58年 / 木造平屋建 / 間取り 4LDK / "
        f"状況 募集中</article><p>{padding}</p></body></html>"
    )
    raw = RawCache(sample_ws.raw_dir)
    raw.save(
        "nagano-tomi",
        url,
        html.encode("utf-8"),
        {"content_hash": "hash555", "encoding": "utf-8"},
    )

    state = CrawlState()
    state.urls[url] = UrlState(
        url=url,
        source_id="nagano-tomi",
        kind="listing_index",
        content_hash="hash555",
        fetched_at=datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
        pending_extract=True,
    )
    state.save(sample_ws.state_dir / "crawl.json")

    seen_cwds: list[Path] = []

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        cwd = Path(str(kwargs["cwd"]))
        seen_cwds.append(cwd)
        # 長文入力が一時ファイル page_input.txt に書き出されていることを確認
        assert (cwd / "page_input.txt").is_file()
        assert (cwd / "schema.json").is_file()
        payload = {
            "structured_output": {
                "listings": [
                    {
                        "listing_no_quote": "No.555",
                        "deal_type": "sale",
                        "title": "田中地区の木造平屋4LDK",
                        "summary": (
                            "東御市田中にある4LDKの売買物件です。"
                            "詳細は自治体公式ページで確認できます。"
                        ),
                        "address_quote": "東御市田中",
                        "price_quote": "380万円",
                        "rent_quote": None,
                        "land_area_quote": "250㎡",
                        "floor_area_quote": "92㎡",
                        "built_year_quote": "昭和58年",
                        "structure_quote": "木造平屋建",
                        "layout_quote": "4LDK",
                        "status_quote": "募集中",
                    }
                ]
            }
        }
        return subprocess.CompletedProcess(
            args=args,
            returncode=0,
            stdout=json.dumps(payload, ensure_ascii=False),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    prov = AgyLLMProvider(
        "agy",
        work_base_dir=sample_ws.root / "logs" / "agy_tmp",
        effort="low",
    )
    rt = commands.Runtime(ws=sample_ws, service=service)
    rep = commands.cmd_extract(rt, ["nagano-tomi"], provider=prov, workers=1)

    assert rep.stages.get("extract", {}).get("pages") == 1
    assert rep.stages.get("extract", {}).get("items") == 1
    assert len(seen_cwds) == 1
    # 実行後は一時ディレクトリが自動クリーンアップされていること
    assert not seen_cwds[0].exists()

    from akiya_atlas.schema import record_id_for

    store = RecordStore(sample_ws.records_dir / "nagano-tomi.jsonl")
    rec = store.get(record_id_for("nagano-tomi", "555"))
    assert rec is not None
    assert rec["price"]["value"] == 3_800_000
    assert rec["provenance"]["extractor"]["provider"] == "agy"


def test_agy_quota_circuit_breaker_and_daily_sync_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from akiya_atlas.agy_provider import AgyLLMProvider, AgyQuotaExhaustedError

    call_count = 0

    def fake_quota_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal call_count
        call_count += 1
        return subprocess.CompletedProcess(
            args=args,
            returncode=1,
            stdout="",
            stderr=(
                'AGY_ERROR: {"error_code": 429, '
                '"short_error": "Individual quota reached. Resets in 45m 0s"}'
            ),
        )

    monkeypatch.setattr(subprocess, "run", fake_quota_run)
    prov = AgyLLMProvider("agy", work_base_dir=tmp_path / "tmp")

    with pytest.raises(AgyQuotaExhaustedError) as exc_info:
        prov.complete_json(
            system="sys",
            user="usr",
            schema={"type": "object", "required": ["listings"]},
            model="agy",
            max_tokens=1000,
            temperature=0.0,
        )
    # 45分 (2700秒) + 2分バッファ (120秒) = 2820秒
    assert exc_info.value.reset_delay_seconds == 2820
    assert prov.quota_exhausted
    assert call_count == 1

    # 2回目はサーキットブレーカーにより subprocess.run を叩かず即座に例外を返す
    with pytest.raises(AgyQuotaExhaustedError):
        prov.complete_json(
            system="sys",
            user="usr2",
            schema={"type": "object", "required": ["listings"]},
            model="agy",
            max_tokens=1000,
            temperature=0.0,
        )
    assert call_count == 1

    # AgentStateStore の日次同期ステータス永続化とクォータ再開後の件数加算を検証
    store = AgentStateStore(tmp_path / "logs" / "ai_agent.db")
    store.upsert_data_sync_run(
        day_key="2026-12-01",
        status="quota_waiting",
        crawled_pages=120,
        extracted_pages=15,
        extracted_items=40,
        remaining_pending=10,
        next_retry_epoch=1700000000.0,
        attempts=1,
        error_message="429 quota",
    )
    first = store.get_data_sync_run("2026-12-01")
    assert first is not None
    assert first["status"] == "quota_waiting"
    assert first["extracted_pages"] == 15

    store.upsert_data_sync_run(
        day_key="2026-12-01",
        status="succeeded",
        crawled_pages=0,
        extracted_pages=10,
        extracted_items=25,
        remaining_pending=0,
        commit_sha="abcd123",
        deploy_note="GitHub Actions deploy-only 起動済み",
        attempts=2,
    )
    resumed = store.get_data_sync_run("2026-12-01")
    assert resumed is not None
    assert resumed["status"] == "succeeded"
    assert resumed["crawled_pages"] == 120
    assert resumed["extracted_pages"] == 25
    assert resumed["extracted_items"] == 65
    assert resumed["commit_sha"] == "abcd123"


def test_agy_provider_passes_project_and_cleans_ephemeral_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from akiya_atlas.agy_provider import AgyLLMProvider

    calls: list[list[str]] = []

    def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        if len(calls) == 1:
            return subprocess.CompletedProcess(
                args=args,
                returncode=0,
                stdout=json.dumps(
                    {
                        "conversation_id": "conv-ephemeral-123",
                        "structured_output": {"listings": []},
                    }
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    prov = AgyLLMProvider("agy", work_base_dir=tmp_path / "tmp", agy_project="akiya-atlas")
    res = prov.complete_json(
        system="sys",
        user="usr",
        schema={"type": "object", "required": ["listings"]},
        model="agy",
        max_tokens=1000,
        temperature=0.0,
    )
    assert res.data == {"listings": []}
    assert len(calls) == 2
    assert "--project" in calls[0]
    assert calls[0][calls[0].index("--project") + 1] == "akiya-atlas"
    assert calls[1] == ["agy", "conversations", "clean", "-y", "conv-ephemeral-123"]


def test_persistent_agy_session_reuse_fallback_quota_and_rotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from akiya_atlas.agy_session import run_persistent_agy_turn

    session_file = tmp_path / "logs" / "agy_session.json"
    monkeypatch.setenv("AGY_PROJECT", "akiya-atlas")
    monkeypatch.setenv("AGY_MAX_SESSION_TURNS", "3")

    invocations: list[list[str]] = []
    responses: list[subprocess.CompletedProcess[str]] = [
        # 1. 初回: 新規会話を作成し turnCount=1 を保存
        subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "conversation_id": "conv-persist-1",
                    "num_turns": 1,
                    "usage": {"input_tokens": 1200},
                    "response": "ok1",
                }
            ),
            stderr="",
        ),
        # 2. 再利用: --conversation conv-persist-1 付きで実行 -> turnCount=2
        subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "conversation_id": "conv-persist-1",
                    "num_turns": 2,
                    "usage": {"input_tokens": 2400},
                    "response": "ok2",
                }
            ),
            stderr="",
        ),
        # 3a. 429 クォータエラー時は --conversation なしでリトライしない
        subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout="",
            stderr='AGY_ERROR: {"error_code": 429, "short_error": "Individual quota reached"}',
        ),
        # 4a. 非クォータエラー（例: 壊れた/削除済み会話）はフォールバック再試行
        subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout="",
            stderr="conversation not found",
        ),
        # 4b. フォールバック成功 -> 新しい会話IDで復旧し、num_turns=3 で次回ローテーション予約
        subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "conversation_id": "conv-persist-2",
                    "num_turns": 3,
                    "usage": {"input_tokens": 3000},
                    "response": "ok4",
                }
            ),
            stderr="",
        ),
        # 5. ローテーション後なので --conversation なしで新規作成
        subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps(
                {
                    "conversation_id": "conv-persist-3",
                    "num_turns": 1,
                    "usage": {"input_tokens": 1000},
                    "response": "ok5",
                }
            ),
            stderr="",
        ),
    ]

    def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        invocations.append(list(args))
        return responses.pop(0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    # 1回目
    p1 = run_persistent_agy_turn(
        tmp_path, "agy", prompt="p1", extra_args=["--disable-slash-commands"], timeout_seconds=30
    )
    assert p1.returncode == 0
    assert "--conversation" not in invocations[0]
    assert invocations[0][invocations[0].index("--project") + 1] == "akiya-atlas"
    saved1 = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved1["conversationId"] == "conv-persist-1"
    assert saved1["turnCount"] == 1

    # 2回目（再利用）
    p2 = run_persistent_agy_turn(
        tmp_path, "agy", prompt="p2", extra_args=[], timeout_seconds=30
    )
    assert p2.returncode == 0
    assert invocations[1][invocations[1].index("--conversation") + 1] == "conv-persist-1"
    assert json.loads(session_file.read_text(encoding="utf-8"))["turnCount"] == 2

    # 3回目（429クォータ時はフォールバックせず1回だけ実行）
    p3 = run_persistent_agy_turn(
        tmp_path, "agy", prompt="p3", extra_args=[], timeout_seconds=30
    )
    assert p3.returncode == 1
    assert len(invocations) == 3
    saved3 = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved3["conversationId"] == "conv-persist-1"

    # 4回目（非クォータエラー -> --conversation なしで自動復旧し、上限到達でローテーション予約）
    p4 = run_persistent_agy_turn(
        tmp_path, "agy", prompt="p4", extra_args=[], timeout_seconds=30
    )
    assert p4.returncode == 0
    assert "--conversation" in invocations[3]
    assert "--conversation" not in invocations[4]
    saved4 = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved4["conversationId"] == ""
    assert saved4["turnCount"] == 0

    # 5回目（ローテーション後は新規会話から再開）
    p5 = run_persistent_agy_turn(
        tmp_path, "agy", prompt="p5", extra_args=[], timeout_seconds=30
    )
    assert p5.returncode == 0
    assert "--conversation" not in invocations[5]
    saved5 = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved5["conversationId"] == "conv-persist-3"


def test_individual_report_tick_suppressed_when_managed_by_portfolio_pm(
    sample_ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from akiya_atlas.host_ai_agent import run_scheduled_report_tick

    monkeypatch.setenv("SMTP_USER", "bot@example.com")
    monkeypatch.setenv("SMTP_PASS", "abcd efgh ijkl mnop")
    monkeypatch.setenv("REPORT_TO_EMAIL", "owner@example.com")

    called = False

    def fail_if_called(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        nonlocal called
        called = True
        return True, "owner@example.com"

    monkeypatch.setattr("akiya_atlas.host_ai_agent.send_scheduled_or_manual_report", fail_if_called)

    marker = sample_ws.root / "logs" / "managed_by_portfolio_pm.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text('{"managedBy": "portfolio-pm"}\n', encoding="utf-8")

    store = AgentStateStore(sample_ws.root / "logs" / "ai_agent.db")
    run_scheduled_report_tick(sample_ws, store, {})
    assert not called


def test_agy_default_extract_model_and_quota_parser(
    sample_ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from akiya_atlas.agy_provider import (
        DEFAULT_EXTRACT_MODEL,
        get_agy_gemini_quota_remaining,
        make_agy_provider,
    )

    monkeypatch.setenv("AGY_BIN", "agy")
    monkeypatch.delenv("AGY_EXTRACT_MODEL", raising=False)
    monkeypatch.setattr(Path, "is_file", lambda self: str(self) == "agy" or self.exists())
    _, raw = make_agy_provider(sample_ws)
    assert raw.agy_model == DEFAULT_EXTRACT_MODEL

    def fake_usage(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=args,
            returncode=0,
            stdout=(
                "\rQuota:\n"
                "Gemini Models          Weekly Limit Remaining     35%  2026-12-13\n"
                "Gemini Models          Five Hour Limit Remaining  73%  2026-12-08\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_usage)
    w, h5 = get_agy_gemini_quota_remaining("agy")
    assert w == 35
    assert h5 == 73


def test_agy_uncached_budget_allows_unlimited_cache_hits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from sitemill.extract.llm.cache import CachingProvider

    from akiya_atlas.agy_provider import AgyDailyBudgetReachedError, AgyLLMProvider

    sub_calls = 0

    def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal sub_calls
        sub_calls += 1
        return subprocess.CompletedProcess(
            args=args,
            returncode=0,
            stdout=json.dumps(
                {
                    "conversation_id": f"conv-b-{sub_calls}",
                    "structured_output": {"listings": []},
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    raw = AgyLLMProvider("agy", work_base_dir=tmp_path / "tmp", max_uncached_calls=2)
    cached = CachingProvider(raw, tmp_path / "llm_cache")
    schema = {"type": "object", "required": ["listings"]}

    cached.complete_json(
        system="s", user="u1", schema=schema, model="m", max_tokens=100, temperature=0.0
    )
    cached.complete_json(
        system="s", user="u2", schema=schema, model="m", max_tokens=100, temperature=0.0
    )
    assert raw.uncached_calls == 2
    assert raw.budget_exhausted

    with pytest.raises(AgyDailyBudgetReachedError):
        cached.complete_json(
            system="s", user="u3", schema=schema, model="m", max_tokens=100, temperature=0.0
        )
    # u3 で subprocess.run (agy本体) が増えないこと（ここまで u1, u2 と各 clean で計4回）
    assert sub_calls == 4

    # 上限到達後でもキャッシュ済み入力 u1 は 0トークンで正常に返ること
    res_hit = cached.complete_json(
        system="s", user="u1", schema=schema, model="m", max_tokens=100, temperature=0.0
    )
    assert res_hit.cached
    assert sub_calls == 4


def test_pii_false_positive_prevention_on_subsidy_and_spec_terms() -> None:
    from sitemill.build.pii import PiiPolicy, scan_text

    from akiya_atlas.service import scrub_lot_numbers
    from akiya_atlas.subsidies import sanitize_subsidy_label_colons

    # 条件表記の「所有者:片付け等...」は誤検出を防ぎ、実名はそのまま検知すること
    cond = sanitize_subsidy_label_colons(
        "所有者:片付け等の実施前。\n移住者:契約締結日から1年以内。"
    )
    assert cond is not None
    assert scan_text(cond, policy=PiiPolicy()) == []

    real_name = sanitize_subsidy_label_colons("所有者: 山田太郎")
    assert real_name == "所有者: 山田太郎"
    assert [f.kind for f in scan_text(real_name or "", policy=PiiPolicy())] == ["name"]

    # 「雪国仕様」は「雪国の仕様」へ正規化されて氏名敬称「様」誤検出を防ぐこと
    rec = {"title": "南会津町和泉田の雪国仕様売買空き家", "summary": "寒冷地仕様の住まいです"}
    assert scrub_lot_numbers(rec)
    assert rec["title"] == "南会津町和泉田の雪国の仕様売買空き家"
    assert scan_text(f"{rec['title']} {rec['summary']}", policy=PiiPolicy()) == []
