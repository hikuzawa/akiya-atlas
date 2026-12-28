"""維持費試算（/land-tax/）と所有者相談（/owners/・/owners/<県>/）の改修検証（EXP-20261229-01）。"""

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

from akiya_atlas import ad_check, affiliates, pages, publish_check
from akiya_atlas.affiliates import Offer
from akiya_atlas.data import Dataset
from akiya_atlas.schema import Listing, record_id_for
from akiya_atlas.service import service

REPO = Path(__file__).resolve().parents[1]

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
        - name: 老朽危険空き家解体補助
          kind: 解体
          scope: 空き家
          url: https://www.city.tomi.nagano.jp/demo
          summary: 解体工事費の一部を補助
          amount_text: "上限50万円"
          checked_on: 2026-10-01
        - name: 空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.city.tomi.nagano.jp/reno
          summary: 改修費の一部を補助
          amount_text: "上限90万円"
          checked_on: 2026-10-01
        - name: 住宅耐震改修補助
          kind: 改修
          scope: 住宅一般
          url: https://www.city.tomi.nagano.jp/quake
          summary: 耐震改修費の一部を補助
          amount_text: "上限100万円"
          checked_on: 2026-10-01
"""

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
        - name: 倉吉市家財処分補助
          kind: 家財
          scope: 空き家
          url: https://www.city.kurayoshi.lg.jp/akiya/sub1
          summary: 家財処分費を補助
          amount_text: "上限20万円"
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
          amount_text: "上限60万円"
          checked_on: 2026-10-01
"""

MIYAZAKI_YAML = """
sources:
  - id: miyazaki-aya
    name: 綾町空き家バンク
    operator: 綾町
    operator_kind: municipality
    operator_evidence:
      quote: "綾町役場"
      url: https://www.town.aya.miyazaki.jp/akiya/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://www.town.aya.miyazaki.jp/
    municipality:
      code: "453838"
      name: 綾町
      prefecture: 宮崎県
      prefecture_slug: miyazaki
      slug: "453838"
      bank_url: https://www.town.aya.miyazaki.jp/akiya/
      bank_status: info
      subsidies:
        - name: 綾町移住定住補助
          kind: 移住
          scope: 空き家
          url: https://www.town.aya.miyazaki.jp/akiya/sub1
          summary: 移住定住に関する補助
          checked_on: 2026-10-01
"""


def _fv(value: Any, quote: str) -> FieldValue:
    return FieldValue(value=value, quote=quote, status=FieldStatus.parsed)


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
    (tmp_path / "data" / "sources" / "nagano.yaml").write_text(NAGANO_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "tottori.yaml").write_text(TOTTORI_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "shimane.yaml").write_text(SHIMANE_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "miyazaki.yaml").write_text(MIYAZAKI_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()
    for sid, code, no, title, price in (
        ("nagano-tomi", "202193", "T1", "東御の住宅", 4_500_000),
        ("tottori-kurayoshi", "312037", "K1", "倉吉の住宅", 2_000_000),
        ("shimane-ohnan", "324493", "O1", "邑南の住宅", None),
        ("shimane-yoshika", "325058", "Y1", "吉賀の住宅", 3_000_000),
    ):
        kw: dict[str, Any] = {"deal_type": "sale", "title": title}
        if price is not None:
            kw["price"] = _fv(price, f"{price // 10000}万円")
        (tmp_path / "data" / "records" / f"{sid}.jsonl").write_text(
            json.dumps(_listing(sid, code, no, **kw), ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_target_templates_render_with_minimal_dicts_and_namespaces(ws: Workspace) -> None:
    """land_tax.html / owners.html / owners_pref.html が dict・SimpleNamespace で描画できる。"""
    now = datetime(2026, 12, 29, 0, 0, tzinfo=UTC)
    built_pages = pages.build_pages(ws, Dataset.load(ws), now=now)
    builder = SiteBuilder(ws, service, now=now)

    # 1. land_tax.html（dict / SimpleNamespace 混在、has_simulation_hub 欠落）
    lt_page = next(p for p in built_pages if p.meta.path == "land-tax/index.html")
    lt_page.context.pop("has_simulation_hub", None)
    lt_page.context["slots"] = {}
    lt_page.context["default_calc"] = {
        "inputs": SimpleNamespace(land_m2=200, land_eval_yen=10_000_000),
        "taxes": {"land_res": 33_333, "house_tax": 25_500, "land_vacant": 119_000},
        "scenarios": {
            "keep_normal": {"label": "① 現状維持", "annual_tax": 58_833, "annual_cf": -118_833},
            "keep_revoked": {"label": "② 特例解除", "annual_tax": 144_500, "annual_cf": -204_500},
            "renovate_rent": SimpleNamespace(
                label="③ 改修賃貸",
                annual_tax=58_833,
                initial_net=2_500_000,
                annual_cf=502_167,
                ten_year_net=2_521_670,
                ten_year_text="+2,521,670円",
                payback_years=5.0,
            ),
            "demolish_landuse": {"label": "④ 解体活用", "annual_tax": 119_000},
        },
    }
    lt_page.context["pref_benchmarks"] = [
        {
            "slug": "nagano",
            "name": "長野県",
            "demo_count": 1,
            "demo_max_text": "50万円",
            "reno_count": 2,
            "reno_max_text": "90万円",
        },
        SimpleNamespace(
            slug="miyazaki",
            name="宮崎県",
            owners_pref_url="/owners/miyazaki/",
            demo_count=0,
            demo_max_text=None,
            reno_count=0,
            reno_max_text=None,
        ),
    ]
    lt_html = builder.render_page(lt_page)
    assert "data-sitemill-trust" in lt_html
    assert "lt-out-5y-keep" in lt_html
    assert "試算用の仮入力値（自由に変更可能）" in lt_html

    # 2. owners.html（has_simulation_hub 欠落、dict/SimpleNamespace 混在）
    owners_page = next(p for p in built_pages if p.meta.path == "owners/index.html")
    owners_page.context.pop("has_simulation_hub", None)
    owners_page.context["slots"] = {}
    owners_page.context["prefectures"] = [
        {"slug": "nagano", "name": "長野県", "subsidies": 3, "municipalities": 1},
        SimpleNamespace(slug="miyazaki", name="宮崎県", subsidies=1, municipalities=1),
    ]
    owners_page.context["subsidy_kinds"] = [
        {"kind": "改修", "count": 2},
        SimpleNamespace(kind="解体", count=1),
    ]
    owners_html = builder.render_page(owners_page)
    assert "data-sitemill-trust" in owners_html
    assert "data-owners-quick-calc" in owners_html
    assert "data-leak-links" in owners_html

    # 3. owners_pref.html（has_simulation_hub 欠落、dict/SimpleNamespace 混在）
    pref_page = next(p for p in built_pages if p.meta.path == "owners/shimane/index.html")
    pref_page.context.pop("has_simulation_hub", None)
    pref_page.context["prefecture"] = {"slug": "shimane", "name": "島根県"}
    pref_page.context["stats"] = {
        "with_bank": 2,
        "municipalities": 2,
        "listings": 2,
        "subsidy_municipalities": 2,
    }
    pref_page.context["slots"] = {}
    pref_page.context["municipalities"] = [
        {
            "name": "邑南町",
            "code": "324493",
            "url": "/shimane/324493/",
            "crawled": True,
            "count": 1,
        },
        SimpleNamespace(
            name="吉賀町",
            code="325058",
            url="/shimane/325058/",
            crawled=True,
            count=1,
        ),
    ]
    pref_page.context["subsidies"] = [
        {
            "name": "吉賀町空き家改修補助",
            "kind": "改修",
            "scope": "空き家",
            "muni": "吉賀町",
            "muni_url": "/shimane/325058/",
            "url": "https://www.town.yoshika.lg.jp/akiya/sub1",
            "summary": "改修費を補助",
            "amount_text": "上限60万円",
            "closed": False,
            "maybe_past_year": False,
            "stale": False,
            "year_text": "",
            "period_text": "",
            "checked_on": "2026-10-01",
            "kind_quote": "",
        }
    ]
    pref_html = builder.render_page(pref_page)
    assert "data-sitemill-trust" in pref_html
    assert "data-pref-calc-hub" in pref_html
    assert "data-pref-focus-munis" in pref_html


def test_land_tax_owners_and_owners_pref_integration(ws: Workspace) -> None:
    """3ページの統合UI・仮入力明記・内部リンク・引き算・信頼シグナル・1MB上限を検証する。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    # /land-tax/
    lt = (dist / "land-tax/index.html").read_text(encoding="utf-8")
    assert len(lt.encode("utf-8")) < 1_000_000
    assert "試算用の仮入力値（自由に変更可能）" in lt
    assert "lt-out-5y-keep" in lt
    assert 'data-lt-preset="standard"' in lt
    assert 'data-lt-preset="compact"' in lt
    assert 'data-lt-preset="wide"' in lt
    assert "5年累計" in lt and "10年累計" in lt
    assert "data-scenario=\"sell_reference\"" in lt
    assert "最大 50万円" in lt and "最大 100万円" in lt
    assert "/owners/#offers-title" in lt
    assert "/owners/nagano/" in lt
    assert "/data/nagano/" in lt
    assert "data-lt-opportunity-links" in lt
    assert "data-lt-leak-links" in lt
    assert "/miyazaki/453838/" in lt
    assert "/shimane/324493/" in lt
    assert "/shimane/324493/simulation/" not in lt
    assert "/nagano/202193-tomi/simulation/" in lt
    assert "<details class=\"fold\">" in lt
    assert "算出根拠と免責事項（標準税率・特例・仮入力値の扱い）" in lt
    assert "data-sitemill-trust" in lt and "空き家アトラス 運営" in lt

    # /owners/
    owners = (dist / "owners/index.html").read_text(encoding="utf-8")
    assert len(owners.encode("utf-8")) < 1_000_000
    assert "data-owners-quick-calc" in owners
    assert "固定資産税・土地活用 10年収支シミュレーター" in owners
    assert (
        owners.index('id="offers-title"')
        < owners.index('id="subsidy-title"')
        < owners.index('id="options-title"')
        < owners.index('id="flow-sale-title"')
        < owners.index('id="flow-demo-title"')
    )
    assert "data-opportunity-links" in owners
    assert "data-leak-links" in owners
    assert "/miyazaki/453838/" in owners
    assert "/shimane/324493/simulation/" not in owners
    assert "/land-tax/?pref=nagano#tax-sim" in owners
    assert "<summary>文章で読む</summary>" not in owners
    assert "6つの選択肢の図解を見る（自動生成SVG）" in owners
    assert "売却・賃貸の手順図を見る" in owners
    assert "解体の手順図を見る" in owners
    assert "data-sitemill-trust" in owners

    # /owners/nagano/
    nagano = (dist / "owners/nagano/index.html").read_text(encoding="utf-8")
    assert len(nagano.encode("utf-8")) < 1_000_000
    assert "data-pref-calc-hub" in nagano
    assert "試算用の仮入力値（自由に変更可能）" in nagano
    assert '/land-tax/?pref=nagano#tax-sim' in nagano
    assert '/owners/#offers-title' in nagano
    assert "data-sub-compare-table" in nagano
    assert "data-pref-focus-munis" in nagano
    akiya, general = nagano.find("空き家改修補助"), nagano.find("住宅耐震改修補助")
    assert akiya > 0 and general > akiya
    assert "空き家に限らず住宅一般に使える制度です" in nagano
    assert "data-sitemill-trust" in nagano

    # /owners/shimane/（邑南町に /simulation/ を付けない、吉賀町には付ける）
    shimane = (dist / "owners/shimane/index.html").read_text(encoding="utf-8")
    assert len(shimane.encode("utf-8")) < 1_000_000
    assert "data-pref-focus-munis" in shimane
    assert "/shimane/324493/simulation/" not in shimane
    assert "/shimane/325058/simulation/" in shimane

    # /owners/miyazaki/（leak 自治体に /simulation/ を付けない）
    miyazaki = (dist / "owners/miyazaki/index.html").read_text(encoding="utf-8")
    assert len(miyazaki.encode("utf-8")) < 1_000_000
    assert "data-pref-focus-munis" in miyazaki
    assert "/miyazaki/453838/" in miyazaki
    assert "/miyazaki/453838/simulation/" not in miyazaki

    # 未提携時の広告・公開検査
    ad_problems, _ = ad_check.check(dist)
    assert ad_problems == []
    pub_problems = publish_check.check_dist(ws, dist)
    assert pub_problems == []


def test_valuecommerce_active_passes_ad_and_publish_checks(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """バリューコマース有効化時に広告表記位置・転送先・非対象ページ無広告を満たす。"""
    vc_url_lu = "https://ck.jp.ap.valuecommerce.com/servlet/referral?sid=3793793&pid=100001"
    vc_url_rf = "https://ck.jp.ap.valuecommerce.com/servlet/referral?sid=3793793&pid=100002"
    active_offers = tuple(
        Offer(
            **{
                **vars(o),
                "url": vc_url_lu
                if o.id == "land-use"
                else (vc_url_rf if o.id == "reform" else None),
            }
        )
        for o in affiliates.OFFERS
    )
    monkeypatch.setattr(affiliates, "OFFERS", active_offers)
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    for rel in ("land-tax/index.html", "owners/index.html"):
        html = (dist / rel).read_text(encoding="utf-8")
        body = html[html.index("<main") :]
        assert body.index("data-ad-notice") < ad_check.FIRST_VIEW_CHARS
        assert body.index("data-ad-notice") < body.index("/go/")
        assert "【PR】タウンライフ" in html

    for clean_rel in (
        "index.html",
        "nagano/index.html",
        "nagano/202193-tomi/index.html",
        "nagano/202193-tomi/t1/index.html",
    ):
        clean_html = (dist / clean_rel).read_text(encoding="utf-8")
        assert "data-ad-notice" not in clean_html
        assert "/go/" not in clean_html

    ad_problems, summary = ad_check.check(dist)
    assert ad_problems == []
    assert "land-use" in summary and "reform" in summary
    pub_problems = publish_check.check_dist(ws, dist)
    assert pub_problems == []
