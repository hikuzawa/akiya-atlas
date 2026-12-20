"""同期パイプラインおよび最小コンテキスト時のテンプレート描画フォールバック検証（EXP-20261218-01）。"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sitemill import commands
from sitemill.build.site import SiteBuilder
from sitemill.models import FieldStatus, FieldValue, Page, PageMeta, TrustSignals
from sitemill.settings import Workspace

from akiya_atlas import agy_pipeline, pages
from akiya_atlas.affiliates import Offer, Placement
from akiya_atlas.data import Dataset
from akiya_atlas.schema import STATUS_RETIRED, Listing, record_id_for
from akiya_atlas.service import AkiyaAtlasService, service

REPO = Path(__file__).resolve().parents[1]

SOURCES_YAML = """
sources:
  - id: tottori-kurayoshi
    name: 倉吉市空き家バンク
    operator: 倉吉市
    operator_kind: municipality
    operator_evidence:
      quote: "倉吉市役所"
      url: https://www.city.kurayoshi.lg.jp/akiya/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.city.kurayoshi.lg.jp/
    pages:
      - url: https://www.city.kurayoshi.lg.jp/akiya/list/
        kind: listing_index
    municipality:
      code: "312037"
      name: 倉吉市
      prefecture: 鳥取県
      prefecture_slug: tottori
      slug: "312037"
      bank_url: https://www.city.kurayoshi.lg.jp/akiya/list/
      subsidies:
        - name: 空き家バンク物件家財処分費助成事業
          kind: 家財
          scope: 空き家
          url: https://www.city.kurayoshi.lg.jp/akiya/sub1
          summary: 家財処分費を助成
          amount_text: "1戸あたり20万円"
          checked_on: 2026-10-01
  - id: tottori-hokuei
    name: 北栄町空き家バンク
    operator: 北栄町
    operator_kind: municipality
    operator_evidence:
      quote: "北栄町役場"
      url: https://www.e-hokuei.net/akiya/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://www.e-hokuei.net/
    municipality:
      code: "313726"
      name: 北栄町
      prefecture: 鳥取県
      prefecture_slug: tottori
      slug: "313726"
      bank_url: https://www.e-hokuei.net/akiya/
      bank_status: info
"""


def _fv(value: Any, quote: str, status: FieldStatus = FieldStatus.parsed) -> FieldValue:
    return FieldValue(value=value, quote=quote, status=status)


def _listing(source_id: str, code: str, no: str, **kw: Any) -> dict[str, Any]:
    ls = Listing(
        record_id=record_id_for(source_id, no),
        source_id=source_id,
        municipality_code=code,
        listing_no=no,
        source_url=f"https://example.invalid/{source_id}/{no}",
        first_seen_at="2026-10-01T00:00:00+00:00",
        last_seen_at="2026-10-10T00:00:00+00:00",
        **kw,
    )
    return ls.model_dump(mode="json")


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.delenv("GOOGLE_MAPS_EMBED_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GA4_MEASUREMENT_ID", raising=False)
    monkeypatch.delenv("ADSENSE_CLIENT_ID", raising=False)
    shutil.copy(REPO / "site.toml", tmp_path / "site.toml")
    shutil.copytree(REPO / "templates", tmp_path / "templates")
    shutil.copytree(REPO / "static", tmp_path / "static")
    (tmp_path / "data" / "sources").mkdir(parents=True)
    (tmp_path / "data" / "sources" / "tottori.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()
    rows = [
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K1",
            deal_type="sale",
            title="倉吉の木造住宅1",
            price=_fv(2_000_000, "200万円"),
            built_year=_fv(1978, "昭和53年"),
            floor_area_m2=_fv(95.0, "95㎡"),
        ),
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K2",
            deal_type="sale",
            title="倉吉の木造住宅2",
            price=_fv(4_500_000, "450万円"),
        ),
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K9",
            deal_type="sale",
            title="倉吉の掲載終了物件",
            status=STATUS_RETIRED,
        ),
    ]
    (tmp_path / "data" / "records" / "tottori-kurayoshi.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_all_templates_render_without_has_simulation_hub(ws: Workspace) -> None:
    """全テンプレートが has_simulation_hub 未定義の最小コンテキストでもエラーなく描画できる。"""
    now = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    built_pages = pages.build_pages(ws, Dataset.load(ws), now=now)

    # go.html は広告案件がない時期は build_pages から生成されないためテスト用に補う
    base_ctx = dict(built_pages[0].context)
    demo_offer = Offer(
        id="demo-offer",
        label="解体見積",
        kind="解体",
        description="解体費用の見積もり比較",
        asp="a8",
        name="解体相談サービス",
        advertiser="テスト株式会社",
        url="https://px.a8.net/svt/ejp?a8mat=TEST",
    )
    demo_placement = Placement(
        id="owners-consult",
        page_path="/owners/",
        label="相談先",
        kinds=("解体",),
    )
    built_pages.append(
        Page(
            meta=PageMeta(
                title="解体見積（広告）へ移動します",
                description="移動案内ページ",
                path="go/demo-offer/owners-consult/index.html",
                noindex=True,
            ),
            template="go.html",
            context={**base_ctx, "offer": demo_offer, "placement": demo_placement},
            trust=built_pages[0].trust,
        )
    )

    builder = SiteBuilder(ws, service, now=now)
    rendered_templates: set[str] = set()
    for page in built_pages:
        page.context.pop("has_simulation_hub", None)
        html = builder.render_page(page)
        rendered_templates.add(page.template)
        assert '<a href="/simulation/">費用試算・近隣比較</a>' not in html

    expected_templates = {
        p.name for p in (REPO / "templates").glob("*.html") if p.name != "base.html"
    }
    assert expected_templates <= rendered_templates


def test_has_simulation_hub_true_renders_footer_link(ws: Workspace) -> None:
    """has_simulation_hub=True が渡された場合は従来通りフッター導線が出力される。"""
    now = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    builder = SiteBuilder(ws, service, now=now)
    page = Page(
        meta=PageMeta(
            title="ページが見つかりません",
            description="404",
            path="404.html",
            noindex=True,
        ),
        template="404.html",
        context={
            "chart_css": "",
            "ga4_id": None,
            "adsense_client_id": None,
            "has_simulation_hub": True,
        },
        trust=TrustSignals(
            updated_at=now,
            operator=pages.operator_info(ws),
            sources=[],
        ),
    )
    html = builder.render_page(page)
    assert '<a href="/simulation/">費用試算・近隣比較</a>' in html


def test_service_pages_populates_default_template_context(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AkiyaAtlasService.pages() が欠落した共通テンプレート変数を既定値で補完する。"""
    now = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    trust_sig = TrustSignals(
        updated_at=now,
        operator=pages.operator_info(ws),
        sources=[],
    )
    p_missing = Page(
        meta=PageMeta(title="A", description="A", path="a/index.html"),
        template="404.html",
        context={},
        trust=trust_sig,
    )
    p_present = Page(
        meta=PageMeta(title="B", description="B", path="b/index.html"),
        template="404.html",
        context={"has_simulation_hub": True},
        trust=trust_sig,
    )

    monkeypatch.setattr(pages, "build_pages", lambda _ws, _ds, *, now: [p_missing, p_present])
    svc = AkiyaAtlasService()
    out = svc.pages(ws, now=now)
    assert out[0].context["has_simulation_hub"] is False
    assert out[1].context["has_simulation_hub"] is True


def test_build_site_for_sync_injects_globals_and_recovers_missing_context(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同期ビルド経路が env.globals へ既定値を注入し、コンテキスト欠落時でも成功する。"""
    captured_globals: dict[str, Any] = {}
    orig_build = SiteBuilder.build

    def spy_build(self: SiteBuilder) -> Any:
        captured_globals.update(self.env.globals)
        return orig_build(self)

    monkeypatch.setattr(SiteBuilder, "build", spy_build)

    class StaleContextService(AkiyaAtlasService):
        def pages(self, target_ws: Workspace, *, now: datetime) -> list[Page]:
            built = pages.build_pages(target_ws, Dataset.load(target_ws), now=now)
            for page in built:
                page.context.pop("has_simulation_hub", None)
            return built

    rt = commands.Runtime(ws=ws, service=StaleContextService())
    report = agy_pipeline.build_site_for_sync(rt, track_lastmod=False)

    assert captured_globals["has_simulation_hub"] is False
    assert report.stages["build"]["pages"] > 0
    assert (ws.dist_dir / "index.html").is_file()


def test_data_pref_template_renders_legacy_dict_without_simulation_url(ws: Workspace) -> None:
    """旧プロセス由来の dict（simulation_url 等欠落）でも data_pref.html が描画できる。"""
    builder = SiteBuilder(ws, service, track_lastmod=False)
    for key, default_val in agy_pipeline.TEMPLATE_ENV_DEFAULTS.items():
        builder.env.globals.setdefault(key, default_val)
    now = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    html = builder.env.get_template("data_pref.html").render(
        meta=PageMeta(
            title="鳥取県の出典一覧",
            description="テスト",
            path="data/tottori/index.html",
        ),
        site=ws.site,
        base_url=ws.site.base_url,
        analytics=None,
        site_verification=None,
        ga4_id=None,
        adsense_client_id=None,
        chart_css="",
        trust=TrustSignals(updated_at=now, operator=pages.operator_info(ws), sources=[]),
        build_time=now,
        prefecture={"name": "鳥取県", "slug": "tottori"},
        sources=[
            {
                "name": "倉吉市空き家バンク",
                "municipality": "倉吉市",
                "municipality_url": "/tottori/312037/",
                "operator": "倉吉市",
                "operator_kind": "municipality",
                "policy": "crawl",
                "last_fetched": "2026年12月20日",
                "license": "ok",
            }
        ],
    )
    assert "倉吉市空き家バンク" in html
    assert 'href="/tottori/312037/"' in html


def test_run_agy_daily_pipeline_subprocess_executes_fresh_python(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run_agy_daily_pipeline_subprocess が別プロセスでビルドまで正常完遂する。"""
    rec_path = ws.root / "data" / "records" / "tottori-kurayoshi.jsonl"
    now_iso = datetime.now(UTC).replace(microsecond=0).isoformat()
    updated = []
    for line in rec_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if row.get("status") != STATUS_RETIRED:
                row["last_seen_at"] = now_iso
            updated.append(json.dumps(row, ensure_ascii=False))
    rec_path.write_text("\n".join(updated) + "\n", encoding="utf-8")

    monkeypatch.setenv("AGY_EXTRACT_LIMIT", "0")
    res = agy_pipeline.run_agy_daily_pipeline_subprocess(
        ws.root,
        skip_crawl=True,
        push=False,
        deploy=False,
        skip_recheck=True,
    )
    assert res.status == "succeeded", res.error
    assert res.built_pages > 0
