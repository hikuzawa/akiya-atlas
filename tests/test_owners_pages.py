"""所有者向けページ（/owners/ と /owners/<県>/）の導線整理・広告規約・信頼シグナルを確かめる。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from sitemill import commands
from sitemill.settings import Workspace

from akiya_atlas import ad_check, affiliates
from akiya_atlas.affiliates import Offer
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
        - name: 空き家改修補助
          kind: 改修
          url: https://www.city.tomi.nagano.jp/x
          summary: 改修費の一部を補助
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


def test_owners_page_prioritizes_consult_and_subsidies_with_ad_disclosure(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """方針Bでは既定でASPリンクを出さず「準備中」とし、相談先・補助制度の整理を保つ。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    owners = (dist / "owners/index.html").read_text(encoding="utf-8")

    assert 'class="eyebrow"' not in owners
    assert 'class="page-head"' not in owners
    assert 'class="meta page-note"' in owners

    offers_at = owners.index('id="offers-title"')
    subsidy_at = owners.index('id="subsidy-title"')
    options_at = owners.index('id="options-title"')
    flow_sale_at = owners.index('id="flow-sale-title"')
    flow_demo_at = owners.index('id="flow-demo-title"')
    assert offers_at < subsidy_at < options_at < flow_sale_at < flow_demo_at

    offers_block = owners[offers_at:subsidy_at]
    offers_list = offers_block[offers_block.index('<ul class="offers">') :]
    assert "準備中" in offers_list
    assert "/go/" not in offers_list
    assert "data-ad-notice" not in owners

    assert "解体までの流れ" in owners
    assert 'data-generated="sitemill.charts"' in owners
    assert "/owners/nagano/" in owners
    assert "data-sitemill-trust" in owners and "空き家アトラス 運営" in owners
    assert "px.a8.net" not in owners and "af.moshimo.com" not in owners

    problems, _ = ad_check.check(dist)
    assert problems == []


def test_adsense_client_id_injects_script_and_privacy_disclosure(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADSENSE_CLIENT_ID を設定すると Auto Ads スクリプトとプライバシー表記が出力される。"""
    monkeypatch.setenv("ADSENSE_CLIENT_ID", "ca-pub-1234567890123456")
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    home = (dist / "index.html").read_text(encoding="utf-8")
    about = (dist / "about/index.html").read_text(encoding="utf-8")
    expected_src = (
        "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js"
        "?client=ca-pub-1234567890123456"
    )
    assert expected_src in home
    assert "Google AdSense" in about


def test_owners_pref_page_compresses_header_and_preserves_ad_and_official_links(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """都道府県版 /owners/<県>/ の冒頭を圧縮し、案件有無に応じた広告表記と公式窓口を保つ。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    pref = (ws.dist_dir / "owners/nagano/index.html").read_text(encoding="utf-8")

    assert 'class="eyebrow"' not in pref
    assert 'class="page-head"' not in pref
    assert 'class="hero-tiles"' in pref
    assert 'class="meta page-note"' in pref
    assert 'href="/owners/"' in pref
    assert 'id="subsidy-title"' in pref and 'id="window-title"' in pref
    assert "data-sitemill-trust" in pref
    assert "data-ad-notice" not in pref and "/go/" not in pref

    local_offer = Offer(
        id="katazuke-nagano",
        label="長野の空き家片付け",
        kind=affiliates.KIND_KATAZUKE,
        description="県内の片づけ・残置物撤去の相談先。",
        asp="a8",
        advertiser="テスト事業者",
        url="https://px.a8.net/svt/ejp?a8mat=TEST0001",
        regions=("長野県",),
        region_quote="長野県内のみ対応",
        placements=("owners-pref-consult",),
    )
    monkeypatch.setattr(affiliates, "OFFERS", (local_offer,))
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    pref_with_ad = (ws.dist_dir / "owners/nagano/index.html").read_text(encoding="utf-8")

    body = pref_with_ad[pref_with_ad.index("<main") :]
    assert body.index("data-ad-notice") < ad_check.FIRST_VIEW_CHARS
    assert body.index("data-ad-notice") < body.index("/go/katazuke-nagano/owners-pref-consult/")
    assert (
        pref_with_ad.index('id="consult-title"')
        < pref_with_ad.index('id="subsidy-title"')
        < pref_with_ad.index('id="window-title"')
    )

    problems, _ = ad_check.check(ws.dist_dir)
    assert problems == []
