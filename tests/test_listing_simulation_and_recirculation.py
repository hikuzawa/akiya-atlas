"""物件詳細・公開終了ページのクイック試算・県内横断回遊ナビ・推測値非混入・dict互換ガード検証（EXP-20261228-01）。"""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sitemill import commands
from sitemill.build.lastmod import fingerprint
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
        - name: 倉吉市空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.city.kurayoshi.lg.jp/akiya/sub1
          summary: 改修費を一部補助
          amount_text: "上限100万円"
          checked_on: 2026-10-01
  - id: tottori-tottori
    name: 鳥取市空き家バンク
    operator: 鳥取市
    operator_kind: municipality
    operator_evidence:
      quote: "鳥取市役所"
      url: https://www.city.tottori.lg.jp/akiya/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.city.tottori.lg.jp/
    pages:
      - url: https://www.city.tottori.lg.jp/akiya/list/
        kind: listing_index
    municipality:
      code: "312011"
      name: 鳥取市
      prefecture: 鳥取県
      prefecture_slug: tottori
      slug: "312011"
      bank_url: https://www.city.tottori.lg.jp/akiya/list/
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
"""

RETIRED_YAML = """
sources:
  - id: tokyo-ome
    name: 青梅市空き家バンク
    operator: 青梅市
    operator_kind: municipality
    operator_evidence:
      quote: "青梅市役所"
      url: https://www.city.ome.tokyo.jp/akiya/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://www.city.ome.tokyo.jp/
    municipality:
      code: "132055"
      name: 青梅市
      prefecture: 東京都
      prefecture_slug: tokyo
      slug: "132055"
      bank_url: https://www.city.ome.tokyo.jp/akiya/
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
        last_seen_at="2026-12-20T00:00:00+00:00",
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
    (tmp_path / "data" / "sources" / "tokyo.yaml").write_text(RETIRED_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()

    kurayoshi_rows = [
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K1",
            deal_type="sale",
            title="倉吉の古民家",
            summary="倉吉市内の木造住宅。庭付き。",
            address=_fv("倉吉市上井", "倉吉市上井"),
            price=_fv(2_500_000, "250万円"),
            floor_area_m2=_fv(112.0, "112㎡"),
            land_area_m2=_fv(280.0, "280㎡"),
            built_year=_fv(1975, "昭和50年"),
            detail_url="https://www.city.kurayoshi.lg.jp/akiya/k1",
            page_kind="listing_detail",
            provenance={"fetched_at": "2026-12-20T01:02:03+00:00", "extractor": {"model": "m"}},
        ),
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K2",
            deal_type="sale",
            title="倉吉の応相談物件",
            summary="価格相談可能な平屋。",
            address=_fv("倉吉市河原町", "倉吉市河原町"),
            price=_fv(None, "応相談", FieldStatus.unparsed),
        ),
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K3",
            deal_type="rent",
            title="倉吉の賃貸物件",
            summary="月額賃貸の木造住宅。",
            rent_monthly=_fv(55_000, "55,000円"),
        ),
    ]
    tottori_rows = [
        _listing(
            "tottori-tottori",
            "312011",
            "T1",
            deal_type="sale",
            title="鳥取市の住宅",
            price=_fv(2_800_000, "280万円"),
        ),
    ]
    ohnan_rows = [
        _listing(
            "shimane-ohnan",
            "324493",
            "O1",
            deal_type="sale",
            title="邑南町の住宅",
            summary="島根県邑南町の木造住宅。",
        ),
    ]
    ome_rows = [
        _listing(
            "tokyo-ome",
            "132055",
            "M9",
            deal_type="sale",
            title="秘密の退役物件",
            summary="公開してはならない要約",
            address=_fv("青梅市秘匿町", "青梅市秘匿町"),
            price=_fv(9_990_000, "999万円"),
            status=STATUS_RETIRED,
        ),
    ]
    for sid, rows in (
        ("tottori-kurayoshi", kurayoshi_rows),
        ("tottori-tottori", tottori_rows),
        ("shimane-ohnan", ohnan_rows),
        ("tokyo-ome", ome_rows),
    ):
        (tmp_path / "data" / "records" / f"{sid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
        )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_priced_listing_quick_sim_recirculation_and_trust_signals(ws: Workspace) -> None:
    """価格確定物件は一次価格を初期セットし、ファーストビュー・信頼シグナル・回遊導線を満たす。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    html = (dist / "tottori/312037/k1/index.html").read_text(encoding="utf-8")

    # 1MB未満・画像なし・広告なし
    assert len(html.encode("utf-8")) < 1_000_000
    assert "<img" not in html
    assert "data-ad-notice" not in html
    assert "/go/" not in html

    # ファーストビュー順序維持（数値タイル -> 公式CTA -> 要約 -> 基本情報）
    tiles_at = html.index('class="hero-tiles"')
    cta_at = html.index('class="cta-block window-card"')
    summary_at = html.index('id="summary-title"')
    facts_at = html.index('id="facts-title"')
    assert tiles_at < cta_at < summary_at < facts_at
    assert "倉吉市内の木造住宅。庭付き。" in html
    assert "https://www.city.kurayoshi.lg.jp/akiya/k1" in html[cta_at:summary_at]

    # 一次価格初期値入りクイック試算パネル
    assert "data-listing-quick-sim" in html
    assert 'data-price-source="primary"' in html
    assert 'data-initial-price-yen="2500000"' in html
    assert 'id="ls-sim-price"' in html and 'value="250"' in html
    assert 'data-ls-sub-cap-text' not in html
    assert 'data-sub-cap-text="100万円"' in html
    assert "data-ls-reno-man=" in html
    assert "data-ls-maint-year=" in html
    assert "/tottori/312037/simulation/?price=250#sim-title" in html
    assert "/land-tax/?pref=tottori&amp;price=250&amp;floor=112&amp;land=280#tax-sim" in html

    # 県内横断比較ナビ＋opportunityリンク（自身の倉吉市は除外）
    assert 'data-pref-inventory-nav' in html
    assert 'data-pref-slug="tottori"' in html
    assert "/search/" in html
    opp_start = html.index("data-opportunity-nav")
    opp_end = html.index("</ul>", opp_start)
    opp_block = html[opp_start:opp_end]
    assert "/nagasaki/422096/" in opp_block
    assert "/shimane/324493/" in opp_block
    assert "/kumamoto/434230/" in opp_block
    assert "/tottori/312037/" not in opp_block

    # 信頼シグナル & fingerprint 安定性
    assert "data-sitemill-trust" in html
    assert "取得日時:" in html
    assert "空き家アトラス 運営" in html
    assert "data-sitemill-volatile" in html
    later = re.sub(r"20\d\d年\d{1,2}月\d{1,2}日[^<]*", "2030年1月1日", html)
    later = re.sub(r"20\d\d-\d\d-\d\d", "2030-01-01", later)
    assert fingerprint(later) == fingerprint(html)

    # 引き算検証（削除した定型重複文が無い）
    assert "自治体ページからの自動要約（本文の転載ではありません）。" not in html
    assert "物件の内覧・申込みは自治体の窓口で受け付けています" not in html


def test_unpriced_and_rent_listings_do_not_inject_guessed_values(ws: Workspace) -> None:
    """価格未定・応相談・賃貸・試算未対応自治体では推測値を入れず安全フォールバックする。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    # 1. 応相談物件（K2）
    k2 = (dist / "tottori/312037/k2/index.html").read_text(encoding="utf-8")
    assert 'data-price-source="none"' in k2
    assert 'data-initial-price-yen=""' in k2
    assert re.search(r'<input[^>]*id="ls-sim-price"[^>]*value=""', k2)
    assert "価格未定・応相談のため推測値は入れていません。" in k2
    assert 'data-ls-price-man="100"' in k2
    assert 'data-ls-price-clear' in k2
    assert 'href="/land-tax/?pref=tottori#tax-sim"' in k2
    assert "price=" not in k2.split('data-ls-tax-link', 1)[1].split(">", 1)[0]

    # 2. 賃貸物件（K3）
    k3 = (dist / "tottori/312037/k3/index.html").read_text(encoding="utf-8")
    assert 'data-price-source="none"' in k3
    assert re.search(r'<input[^>]*id="ls-sim-price"[^>]*value=""', k3)
    assert "価格未定・応相談のため推測値は入れていません。" in k3

    # 3. 試算SSR未対応自治体（邑南町 O1）
    o1 = (dist / "shimane/324493/o1/index.html").read_text(encoding="utf-8")
    assert 'data-price-source="none"' in o1
    assert "/shimane/324493/simulation/" not in o1
    assert not re.search(r"<a[^>]*\bdata-ls-sim-link\b", o1)
    assert 'href="/land-tax/?pref=shimane#tax-sim"' in o1
    assert "data-opportunity-nav" in o1
    opp_start = o1.index("data-opportunity-nav")
    opp_block = o1[opp_start : o1.index("</ul>", opp_start)]
    assert "/shimane/324493/" not in opp_block
    assert "/tottori/312037/" in opp_block


def test_retired_listing_hides_private_data_and_offers_recirculation(ws: Workspace) -> None:
    """公開終了ページは非公開データを漏らさず、県内横断回遊ナビとプリセット試算を提供する。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    retired = (dist / "tokyo/132055/m9/index.html").read_text(encoding="utf-8")

    assert len(retired.encode("utf-8")) < 1_000_000
    assert '<meta name="robots" content="noindex' in retired
    assert "この物件の掲載は終了しました" in retired
    assert "data-ad-notice" not in retired
    assert "/go/" not in retired
    assert "<img" not in retired

    # 非公開原則（価格・所在地・要約・タイトルを出さない）
    assert "999万円" not in retired
    assert "9,990,000" not in retired
    assert "青梅市秘匿町" not in retired
    assert "秘密の退役物件" not in retired
    assert "公開してはならない要約" not in retired

    # 引き算検証
    assert "物件そのものの募集状況を表すものではありません" not in retired

    # 離脱防止ナビ & プリセット選択のみクイック試算
    assert 'data-pref-inventory-nav' in retired
    assert 'data-pref-slug="tokyo"' in retired
    assert 'data-opportunity-nav' in retired
    assert 'data-listing-quick-sim data-price-source="none"' in retired
    assert re.search(r'<input[^>]*id="ls-sim-price"[^>]*value=""', retired)
    assert 'href="/land-tax/?pref=tokyo#tax-sim"' in retired
    assert "data-sitemill-trust" in retired


def test_listing_templates_strict_undefined_dict_and_namespace_guards(ws: Workspace) -> None:
    """最小 dict / SimpleNamespace で主要コンテキスト欠落時でも StrictUndefined 描画できる。"""
    now = datetime(2026, 12, 28, 0, 0, tzinfo=UTC)
    built_pages = pages.build_pages(ws, Dataset.load(ws), now=now)
    builder = SiteBuilder(ws, service, now=now)

    # listing.html: dict & 補助コンテキスト欠落
    lp = next(p for p in built_pages if p.meta.path == "tottori/312037/k1/index.html")
    for k in (
        "has_simulation_hub",
        "extractor",
        "listing_insights",
        "row",
        "peer_listings",
        "owners_url",
    ):
        lp.context.pop(k, None)
    lp.context["muni"] = {
        "name": "倉吉市",
        "prefecture": "鳥取県",
        "prefecture_slug": "tottori",
        "path": "tottori/312037/",
    }
    lp.context["listing"] = {
        "listing_no": "K1",
        "display_title": "倉吉の古民家",
        "deal_label": "売買",
        "primary_url": "https://www.city.kurayoshi.lg.jp/akiya/k1",
    }
    html_dict = builder.render_page(lp)
    assert "倉吉の古民家" in html_dict
    assert 'data-price-source="none"' in html_dict
    assert "data-sitemill-trust" in html_dict

    # listing.html: SimpleNamespace で価格が bool の場合は推測/誤認識しない
    lp.context["muni"] = SimpleNamespace(
        name="倉吉市",
        prefecture="鳥取県",
        prefecture_slug="tottori",
        path="tottori/312037/",
    )
    lp.context["row"] = {"price_yen": True, "url": "/tottori/312037/k1/"}
    html_bool = builder.render_page(lp)
    assert 'data-price-source="none"' in html_bool

    # listing_retired.html: 最小 dict & SimpleNamespace
    rp = next(p for p in built_pages if p.meta.path == "tokyo/132055/m9/index.html")
    for k in ("has_simulation_hub", "owners_url"):
        rp.context.pop(k, None)
    rp.context["muni"] = {
        "name": "青梅市",
        "prefecture": "東京都",
        "prefecture_slug": "tokyo",
        "path": "tokyo/132055/",
    }
    assert "この物件の掲載は終了しました" in builder.render_page(rp)

    rp.context["muni"] = SimpleNamespace(
        name="青梅市",
        prefecture="東京都",
        prefecture_slug="tokyo",
        path="tokyo/132055/",
    )
    assert "この物件の掲載は終了しました" in builder.render_page(rp)


def test_quality_gates_pass_with_listing_changes(ws: Workspace) -> None:
    """ビルド成果物が ad_check および publish_check をエラー 0 件で通過する。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    ad_problems, _ = ad_check.check(dist)
    assert ad_problems == []
    pub_problems = publish_check.check_dist(ws, dist)
    assert pub_problems == []
