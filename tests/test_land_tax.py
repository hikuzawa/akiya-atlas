"""固定資産税・土地活用10年収支シミュレーター（/land-tax/）の計算・ビルド・広告検査テスト。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from sitemill import commands
from sitemill.settings import Workspace

from akiya_atlas import ad_check, affiliates
from akiya_atlas.affiliates import Offer
from akiya_atlas.land_tax import calculate_property_tax_scenarios
from akiya_atlas.schema import Listing, record_id_for
from akiya_atlas.service import service

REPO = Path(__file__).resolve().parents[1]

SOURCES_YAML = """
sources:
  - id: nagano-tomi
    name: 東御市空き家バンク
    operator: 東御市
    operator_kind: municipality
    operator_evidence:
      quote: "東御市役所 Copyright © TOMI City."
      url: https://akiya.city.tomi.nagano.jp/
      checked_on: 2026-09-10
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
          checked_on: 2026-09-10
        - name: 空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.city.tomi.nagano.jp/reno
          summary: 改修費の一部を補助
          amount_text: "上限90万円"
          checked_on: 2026-09-10
"""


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
    (tmp_path / "data" / "sources" / "nagano.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()
    row = Listing(
        record_id=record_id_for("nagano-tomi", "322"),
        source_id="nagano-tomi",
        municipality_code="202193",
        listing_no="322",
        source_url="https://example.invalid/nagano-tomi/322",
        first_seen_at="2026-09-01T00:00:00+00:00",
        last_seen_at="2026-09-10T00:00:00+00:00",
        deal_type="sale",
        title="原口の木造住宅",
        summary="東御市原口の住宅。",
    ).model_dump(mode="json")
    (tmp_path / "data" / "records" / "nagano-tomi.jsonl").write_text(
        json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_statutory_tax_scenarios_math() -> None:
    res = calculate_property_tax_scenarios(
        land_m2=200.0,
        land_eval_yen=10_000_000,
        floor_m2=100.0,
        house_eval_yen=1_500_000,
        has_city_tax=True,
    )
    t = res["taxes"]
    assert t["fixed_land_res"] == 23_333
    assert t["city_land_res"] == 10_000
    assert t["land_res"] == 33_333
    assert t["fixed_land_vacant"] == 98_000
    assert t["city_land_vacant"] == 21_000
    assert t["land_vacant"] == 119_000
    assert t["land_tax_diff"] == 85_667
    assert t["land_fixed_multiplier"] == 4.2
    assert t["house_tax"] == 25_500
    assert res["scenarios"]["demolish_landuse"]["annual_tax"] == 119_000

    # 300㎡ splits 200㎡ (1/6 fixed, 1/3 city) and 100㎡ (1/3 fixed, 2/3 city)
    res_300 = calculate_property_tax_scenarios(
        land_m2=300.0,
        land_eval_yen=12_000_000,
        floor_m2=100.0,
        house_eval_yen=1_000_000,
        has_city_tax=True,
    )
    assert res_300["areas"]["small_m2"] == 200.0
    assert res_300["areas"]["general_m2"] == 100.0
    assert res_300["areas"]["non_res_m2"] == 0.0
    expected_fixed_300 = int(12_000_000 * (((200 / 300) / 6) + ((100 / 300) / 3)) * 0.014 + 1e-6)
    expected_city_300 = int(
        12_000_000 * (((200 / 300) / 3) + ((100 / 300) * (2 / 3))) * 0.003 + 1e-6
    )
    assert res_300["taxes"]["fixed_land_res"] == expected_fixed_300
    assert res_300["taxes"]["city_land_res"] == expected_city_300


def test_land_tax_page_pending_and_active_valuecommerce_offers(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未提携時はダミーリンク無し、提携後はファーストビューPR表記と【PR】タウンライフが通る。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    lt = (dist / "land-tax/index.html").read_text(encoding="utf-8")
    home = (dist / "index.html").read_text(encoding="utf-8")
    owners = (dist / "owners/index.html").read_text(encoding="utf-8")
    owners_pref = (dist / "owners/nagano/index.html").read_text(encoding="utf-8")
    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")

    assert "/land-tax/" in sitemap
    assert 'href="/land-tax/"' in home and "固定資産税・活用試算" in home
    assert 'href="/land-tax/"' in owners and "固定資産税・土地活用 10年収支シミュレーター" in owners
    assert 'href="/land-tax/?pref=nagano"' in owners_pref
    assert "最大 50万円" in lt and "最大 90万円" in lt
    assert "/go/" not in lt and "data-ad-notice" not in lt
    assert "提携準備中" in lt
    problems, _ = ad_check.check(dist)
    assert problems == []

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

    lt_ad = (dist / "land-tax/index.html").read_text(encoding="utf-8")
    body = lt_ad[lt_ad.index("<main") :]
    assert body.index("data-ad-notice") < ad_check.FIRST_VIEW_CHARS
    assert body.index("data-ad-notice") < body.index("/go/land-use/land-tax-landuse/")
    assert "/go/land-use/land-tax-landuse/" in lt_ad
    assert "/go/reform/land-tax-renovation/" in lt_ad
    assert "【PR】タウンライフ" in lt_ad

    problems_ad, summary_ad = ad_check.check(dist)
    assert problems_ad == []
    assert "land-use" in summary_ad and "reform" in summary_ad
