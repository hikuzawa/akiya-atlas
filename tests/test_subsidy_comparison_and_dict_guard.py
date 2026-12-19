"""補助金比較・絞り込みUI・opportunity内部リンク・未ロックテンプレートのdict互換ガード検証（EXP-20261220-01）。"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sitemill import commands
from sitemill.build.site import SiteBuilder
from sitemill.models import FieldStatus, FieldValue
from sitemill.settings import Workspace

from akiya_atlas import ad_check, pages, publish_check
from akiya_atlas.data import Dataset
from akiya_atlas.schema import STATUS_RETIRED, Listing, record_id_for
from akiya_atlas.service import service

REPO = Path(__file__).resolve().parents[1]

TOTTORI_YAML = """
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
        - name: 空き家バンク物件家財処分費助成
          kind: 家財
          scope: 空き家
          url: https://www.city.kurayoshi.lg.jp/akiya/sub1
          summary: 家財処分費を助成
          amount_text: "上限20万円"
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
      subsidies:
        - name: 北栄町空き家改修補助金
          kind: 改修
          scope: 空き家
          url: https://www.e-hokuei.net/akiya/sub2
          summary: 改修費を補助
          amount_text: "上限100万円"
          checked_on: 2026-10-01
"""

SHIMANE_YAML = """
sources:
  - id: shimane-ohnan
    name: 邑南町空き家バンク
    operator: 邑南町
    operator_kind: municipality
    operator_evidence:
      quote: "邑南町役場"
      url: https://www.town.ohnan.lg.jp/akiya/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.town.ohnan.lg.jp/
    pages:
      - url: https://www.town.ohnan.lg.jp/akiya/list/
        kind: listing_index
    municipality:
      code: "324493"
      name: 邑南町
      prefecture: 島根県
      prefecture_slug: shimane
      slug: "324493"
      bank_url: https://www.town.ohnan.lg.jp/akiya/list/
      subsidies:
        - name: 邑南町空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.town.ohnan.lg.jp/akiya/sub1
          summary: 改修費を一部補助
          checked_on: 2026-10-01
  - id: shimane-yoshika
    name: 吉賀町空き家バンク
    operator: 吉賀町
    operator_kind: municipality
    operator_evidence:
      quote: "吉賀町役場"
      url: https://www.town.yoshika.lg.jp/akiya/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.town.yoshika.lg.jp/
    pages:
      - url: https://www.town.yoshika.lg.jp/akiya/list/
        kind: listing_index
    municipality:
      code: "325058"
      name: 吉賀町
      prefecture: 島根県
      prefecture_slug: shimane
      slug: "325058"
      bank_url: https://www.town.yoshika.lg.jp/akiya/list/
      subsidies:
        - name: 吉賀町空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.town.yoshika.lg.jp/akiya/sub1
          summary: 改修費を補助
          amount_text: "上限50万円"
          checked_on: 2026-10-01
"""

NAGANO_YAML = """
sources:
  - id: nagano-tomi
    name: 東御市空き家バンク
    operator: 東御市
    operator_kind: municipality
    operator_evidence:
      quote: "東御市役所"
      url: https://akiya.city.tomi.nagano.jp/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.city.tomi.nagano.jp/
    pages:
      - url: https://akiya.city.tomi.nagano.jp/
        kind: listing_index
    municipality:
      code: "202193"
      name: 東御市
      prefecture: 長野県
      prefecture_slug: nagano
      slug: 202193-tomi
      bank_url: https://akiya.city.tomi.nagano.jp/
      subsidies:
        - name: 空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.city.tomi.nagano.jp/x
          summary: 改修費の一部を補助
          amount_text: "上限60万円"
          checked_on: 2026-10-01
        - name: 住宅耐震改修補助
          kind: 改修
          scope: 住宅一般
          url: https://www.city.tomi.nagano.jp/y
          summary: 耐震改修費の一部を補助
          amount_text: "上限100万円"
          checked_on: 2026-10-01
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
    (tmp_path / "data" / "sources" / "tottori.yaml").write_text(TOTTORI_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "shimane.yaml").write_text(SHIMANE_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "nagano.yaml").write_text(NAGANO_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()

    kurayoshi_rows = [
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K1",
            deal_type="sale",
            title="倉吉の住宅1",
            price=_fv(2_000_000, "200万円"),
        ),
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K9",
            deal_type="sale",
            title="倉吉の退役物件",
            status=STATUS_RETIRED,
        ),
    ]
    ohnan_rows = [
        _listing("shimane-ohnan", "324493", "O1", deal_type="sale", title="邑南の住宅1"),
    ]
    yoshika_rows = [
        _listing(
            "shimane-yoshika",
            "325058",
            "Y1",
            deal_type="sale",
            title="吉賀の住宅1",
            price=_fv(3_000_000, "300万円"),
        ),
    ]
    tomi_rows = [
        _listing(
            "nagano-tomi",
            "202193",
            "T1",
            deal_type="sale",
            title="東御の住宅1",
            price=_fv(4_500_000, "450万円"),
        ),
    ]
    for sid, rows in (
        ("tottori-kurayoshi", kurayoshi_rows),
        ("shimane-ohnan", ohnan_rows),
        ("shimane-yoshika", yoshika_rows),
        ("nagano-tomi", tomi_rows),
    ):
        (tmp_path / "data" / "records" / f"{sid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
        )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_unlocked_templates_render_with_minimal_dicts_and_objects(ws: Workspace) -> None:
    """未ロックの5テンプレートが生 dict / SimpleNamespace で StrictUndefined 描画できる。"""
    now = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    built_pages = pages.build_pages(ws, Dataset.load(ws), now=now)
    builder = SiteBuilder(ws, service, now=now)

    # 1. owners.html
    owners_page = next(p for p in built_pages if p.meta.path == "owners/index.html")
    owners_page.context.pop("has_simulation_hub", None)
    owners_page.context["prefectures"] = [
        {"slug": "tottori", "name": "鳥取県", "subsidies": 2, "municipalities": 2},
        SimpleNamespace(slug="nagano", name="長野県", subsidies=2, municipalities=1),
    ]
    owners_page.context["subsidy_kinds"] = [
        {"kind": "改修", "count": 3},
        SimpleNamespace(kind="家財", count=1),
    ]
    owners_page.context["slots"] = {}
    html_owners = builder.render_page(owners_page)
    assert "data-sitemill-trust" in html_owners
    assert "data-nat-sub-table" in html_owners

    # 2. owners_pref.html
    pref_page = next(p for p in built_pages if p.meta.path == "owners/tottori/index.html")
    pref_page.context.pop("has_simulation_hub", None)
    pref_page.context["prefecture"] = {"slug": "tottori", "name": "鳥取県"}
    pref_page.context["stats"] = {
        "with_bank": 2,
        "municipalities": 2,
        "listings": 1,
        "subsidy_municipalities": 2,
    }
    pref_page.context["slots"] = {}
    pref_page.context["municipalities"] = [
        {
            "name": "倉吉市",
            "code": "312037",
            "url": "/tottori/312037/",
            "crawled": True,
            "count": 1,
        },
        SimpleNamespace(
            name="北栄町",
            code="313726",
            url="/tottori/313726/",
            crawled=False,
            count=0,
        ),
    ]
    pref_page.context["subsidies"] = [
        {
            "name": "空き家バンク物件家財処分費助成",
            "kind": "家財",
            "scope": "空き家",
            "muni": "倉吉市",
            "muni_url": "/tottori/312037/",
            "url": "https://www.city.kurayoshi.lg.jp/akiya/sub1",
            "summary": "家財処分費を助成",
            "amount_text": "上限20万円",
            "closed": False,
            "maybe_past_year": False,
            "stale": False,
            "year_text": "",
            "period_text": "",
            "checked_on": "2026-10-01",
            "kind_quote": "",
        }
    ]
    html_pref = builder.render_page(pref_page)
    assert "data-sitemill-trust" in html_pref
    assert "data-sub-compare-table" in html_pref

    # 3. data.html
    data_page = next(p for p in built_pages if p.meta.path == "data/index.html")
    data_page.context.pop("has_simulation_hub", None)
    data_page.context["prefectures"] = [
        {"slug": "tottori", "name": "鳥取県", "sources": 2},
        SimpleNamespace(slug="shimane", name="島根県", sources=2),
    ]
    html_data = builder.render_page(data_page)
    assert "data-sitemill-trust" in html_data
    assert 'href="/data/tottori/"' in html_data

    # 4. listing.html
    listing_page = next(p for p in built_pages if p.meta.path == "tottori/312037/k1/index.html")
    listing_page.context.pop("has_simulation_hub", None)
    listing_page.context.pop("extractor", None)
    listing_page.context["muni"] = {
        "name": "倉吉市",
        "prefecture": "鳥取県",
        "prefecture_slug": "tottori",
        "path": "tottori/312037/",
    }
    listing_page.context["listing"] = {
        "listing_no": "K1",
        "display_title": "倉吉の住宅1",
        "deal_label": "売買",
        "primary_url": "https://www.city.kurayoshi.lg.jp/akiya/k1",
    }
    html_listing = builder.render_page(listing_page)
    assert "data-sitemill-trust" in html_listing
    assert "倉吉の住宅1" in html_listing

    # 5. listing_retired.html
    retired_page = next(p for p in built_pages if p.meta.path == "tottori/312037/k9/index.html")
    retired_page.context.pop("has_simulation_hub", None)
    retired_page.context["muni"] = {
        "name": "倉吉市",
        "prefecture": "鳥取県",
        "prefecture_slug": "tottori",
        "path": "tottori/312037/",
    }
    html_retired = builder.render_page(retired_page)
    assert "data-sitemill-trust" in html_retired
    assert "この物件の掲載は終了しました" in html_retired


def test_subsidy_comparison_and_opportunity_links_in_built_site(ws: Workspace) -> None:
    """比較テーブル・絞り込み・opportunity自治体リンク・引き算・広告/公開検査を通しで検証。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    # owners/index.html（全国）
    owners = (dist / "owners/index.html").read_text(encoding="utf-8")
    assert len(owners.encode("utf-8")) < 1_000_000
    assert "data-nat-sub-table" in owners
    assert 'data-nat-filter="all"' in owners
    assert 'data-nat-filter="sub50"' in owners
    assert 'data-nat-filter="in_stock"' in owners
    assert "data-nat-sort" in owners
    assert "/owners/tottori/" in owners
    assert "/owners/shimane/" in owners
    assert "/owners/nagano/" in owners
    assert "<summary>文章で読む</summary>" not in owners
    assert "data-ad-notice" not in owners and "/go/" not in owners

    # opportunity 自治体内部リンク（試算未対応の邑南町には /simulation/ を付けない）
    opp_start = owners.index("data-opportunity-links")
    opp_end = owners.index("</ul>", opp_start)
    opp_block = owners[opp_start:opp_end]
    for expected in (
        "/tottori/312037/",
        "/tottori/313726/",
        "/shimane/324493/",
        "/shimane/325058/",
        "/nagano/202193-tomi/",
    ):
        assert expected in opp_block
    assert "/shimane/324493/simulation/" not in opp_block
    assert "/tottori/312037/simulation/" in opp_block
    assert "/nagano/202193-tomi/simulation/" in opp_block

    # owners/tottori/index.html（都道府県別）
    tottori = (dist / "owners/tottori/index.html").read_text(encoding="utf-8")
    assert len(tottori.encode("utf-8")) < 1_000_000
    assert "data-sub-compare-table" in tottori
    assert 'data-sub-filter="in_stock"' in tottori
    assert 'data-sub-filter="has_subsidy"' in tottori
    assert 'data-sub-filter="max_price"' in tottori
    assert "data-sub-sort" in tottori
    assert "上限20万円" in tottori and "上限100万円" in tottori
    assert "倉吉市" in tottori and "北栄町" in tottori
    assert tottori.index('id="compare-title"') < tottori.index('id="subsidy-title"')

    # owners/nagano/index.html（空き家向けと住宅一般の2グループ順・断り文を保持）
    nagano = (dist / "owners/nagano/index.html").read_text(encoding="utf-8")
    akiya, general = nagano.find("空き家改修補助"), nagano.find("住宅耐震改修補助")
    assert akiya > 0 and general > akiya
    assert "空き家に限らず住宅一般に使える制度です" in nagano

    # data/index.html（重複文削除・出典一覧リンク維持）
    data_html = (dist / "data/index.html").read_text(encoding="utf-8")
    assert "出典は都道府県ごとに分けています。" not in data_html
    assert "/data/tottori/" in data_html
    assert "/data/nagano/" in data_html

    # 広告・公開チェック
    ad_problems, _ = ad_check.check(dist)
    assert ad_problems == []
    pub_problems = publish_check.check_dist(ws, dist)
    assert pub_problems == []
