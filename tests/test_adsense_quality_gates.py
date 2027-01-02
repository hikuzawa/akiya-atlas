"""Google AdSense 審査対策（有用性の低いコンテンツ）の品質ゲート・算出表示テスト。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from sitemill import commands
from sitemill.models import FieldStatus, FieldValue
from sitemill.settings import Workspace

from akiya_atlas import ad_check, publish_check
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
  - id: nagano-saku
    name: 佐久市空き家バンク
    operator: 佐久市
    operator_kind: municipality
    operator_evidence:
      quote: "佐久市 企画部 移住交流推進課"
      url: https://39ijyu.com/
    policy: crawl
    official_url: https://www.city.saku.nagano.jp/
    pages:
      - url: https://39ijyu.com/all.php?kubun=IE
        kind: listing_index
    municipality:
      code: "202177"
      name: 佐久市
      prefecture: 長野県
      prefecture_slug: nagano
      slug: 202177-saku
      bank_url: https://39ijyu.com/index2.php?kubun=IE
  - id: nagano-empty
    name: 空データ市空き家バンク
    operator: 空データ市
    operator_kind: municipality
    operator_evidence:
      quote: "空データ市役所"
      url: https://empty.example.invalid/
    policy: link_only
    official_url: https://empty.example.invalid/
    municipality:
      code: "209999"
      name: 空データ市
      prefecture: 長野県
      prefecture_slug: nagano
      slug: 209999-empty
      bank_url: https://empty.example.invalid/
      bank_status: none
"""


def _fv(value: object, quote: str, status: FieldStatus = FieldStatus.parsed) -> FieldValue:
    return FieldValue(value=value, quote=quote, status=status)


def _listing(source_id: str, code: str, no: str, **kw: object) -> dict[str, object]:
    ls = Listing(
        record_id=record_id_for(source_id, no),
        source_id=source_id,
        municipality_code=code,
        listing_no=no,
        source_url=f"https://example.invalid/{source_id}/{no}",
        first_seen_at="2026-09-01T00:00:00+00:00",
        last_seen_at="2026-09-10T00:00:00+00:00",
        **kw,
    )
    return ls.model_dump(mode="json")


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.delenv("GOOGLE_MAPS_EMBED_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GA4_MEASUREMENT_ID", raising=False)
    monkeypatch.setenv("ADSENSE_CLIENT_ID", "ca-pub-1234567890123456")
    shutil.copy(REPO / "site.toml", tmp_path / "site.toml")
    shutil.copytree(REPO / "templates", tmp_path / "templates")
    shutil.copytree(REPO / "static", tmp_path / "static")
    (tmp_path / "data" / "sources").mkdir(parents=True)
    (tmp_path / "data" / "sources" / "nagano.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()
    tomi_rows = [
        _listing(
            "nagano-tomi",
            "202193",
            "322",
            deal_type="sale",
            title="原口の木造住宅",
            summary="東御市原口の住宅。",
            address=_fv("東御市原口", "東御市原口"),
            price=_fv(10_000_000, "1000万円"),
            built_year=_fv(1970, "昭和45年"),
            floor_area_m2=_fv(98.5, "98.5㎡"),
            detail_url="https://akiya.city.tomi.nagano.jp/2026/08/1000no277.html",
            page_kind="listing_detail",
        ),
        _listing(
            "nagano-tomi",
            "202193",
            "290",
            deal_type="rent",
            rent_monthly=_fv(85_000, "85,000円"),
            built_year=_fv(None, "築40年", FieldStatus.unparsed),
        ),
        _listing("nagano-tomi", "202193", "8", deal_type="sale", status="stale"),
    ]
    saku_row = _listing(
        "nagano-saku",
        "202177",
        "293",
        deal_type="sale",
        price=_fv(2_500_000, "250万円"),
    )
    (tmp_path / "data" / "records" / "nagano-tomi.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in tomi_rows) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "data" / "records" / "nagano-saku.jsonl").write_text(
        json.dumps(saku_row, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_adsense_tag_and_noindex_quality_gates(ws: Workspace) -> None:
    """AdSenseタグとsitemapは充実ページのみに絞り、薄いページは200+noindexで残す。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    ad_enabled = [
        "index.html",
        "owners/index.html",
        "land-tax/index.html",
        "nagano/index.html",
        "nagano/202193-tomi/index.html",
    ]
    for rel in ad_enabled:
        html = (dist / rel).read_text(encoding="utf-8")
        assert "adsbygoogle.js" in html, rel

    ad_disabled = [
        "404.html",
        "about/index.html",
        "privacy/index.html",
        "data/index.html",
        "data/nagano/index.html",
        "nagano/202193-tomi/322/index.html",
        "nagano/202193-tomi/8/index.html",
        "nagano/202177-saku/293/index.html",
        "nagano/209999-empty/index.html",
    ]
    for rel in ad_disabled:
        html = (dist / rel).read_text(encoding="utf-8")
        assert "adsbygoogle.js" not in html, rel

    noindex_pages = [
        "data/nagano/index.html",
        "nagano/202193-tomi/8/index.html",
        "nagano/202177-saku/293/index.html",
        "nagano/209999-empty/index.html",
    ]
    for rel in noindex_pages:
        p = dist / rel
        assert p.is_file(), rel
        html = p.read_text(encoding="utf-8")
        assert '<meta name="robots" content="noindex' in html, rel

    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")
    for included in (
        "/nagano/202193-tomi/322/",
        "/nagano/202193-tomi/",
        "/land-tax/",
        "/about/",
        "/data/",
    ):
        assert included in sitemap, included
    for excluded in (
        "/nagano/202193-tomi/8/",
        "/nagano/202177-saku/293/",
        "/data/nagano/",
        "/nagano/209999-empty/",
    ):
        assert excluded not in sitemap, excluded

    listing = (dist / "nagano/202193-tomi/322/index.html").read_text(encoding="utf-8")
    assert "相場比較・費用試算（一次データ算出）" in listing
    assert "10.2万円 / ㎡（101,523円/㎡）" in listing
    assert "/land-tax/?pref=nagano" in listing
    assert "/nagano/202193-tomi/290/" in listing

    about = (dist / "about/index.html").read_text(encoding="utf-8")
    assert "本サイトでできること" in about
    assert "adssettings.google.com" in about
    assert "www.aboutads.info" in about

    pub_problems, _ = publish_check.check(ws, dist)
    assert pub_problems == []
    ad_problems, _ = ad_check.check(dist)
    assert ad_problems == []


def test_soft404_prevention_for_zero_listing_crawled_muni_pref_and_general_sim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Soft 404 対策: 掲載0件の巡回自治体・県・住宅一般のみ試算を除外し比較表を出す。"""
    monkeypatch.delenv("GOOGLE_MAPS_EMBED_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GA4_MEASUREMENT_ID", raising=False)
    monkeypatch.setenv("ADSENSE_CLIENT_ID", "ca-pub-1234567890123456")
    shutil.copy(REPO / "site.toml", tmp_path / "site.toml")
    shutil.copytree(REPO / "templates", tmp_path / "templates")
    shutil.copytree(REPO / "static", tmp_path / "static")
    (tmp_path / "data" / "sources").mkdir(parents=True)
    (tmp_path / "data" / "records").mkdir()

    yaml_text = """
sources:
  - id: nagano-tomi
    name: 東御市空き家バンク
    operator: 東御市
    operator_kind: municipality
    operator_evidence:
      quote: "東御市役所"
      url: https://tomi.example.invalid/
    policy: crawl
    official_url: https://tomi.example.invalid/
    pages:
      - url: https://tomi.example.invalid/list/
        kind: listing_index
    municipality:
      code: "202193"
      name: 東御市
      prefecture: 長野県
      prefecture_slug: nagano
      slug: 202193-tomi
      bank_url: https://tomi.example.invalid/list/
  - id: nagano-saku
    name: 佐久市空き家バンク
    operator: 佐久市
    operator_kind: municipality
    operator_evidence:
      quote: "佐久市役所"
      url: https://saku.example.invalid/
    policy: crawl
    official_url: https://saku.example.invalid/
    pages:
      - url: https://saku.example.invalid/list/
        kind: listing_index
    municipality:
      code: "202177"
      name: 佐久市
      prefecture: 長野県
      prefecture_slug: nagano
      slug: 202177-saku
      bank_url: https://saku.example.invalid/list/
  - id: nagano-zero
    name: ゼロ市空き家バンク
    operator: ゼロ市
    operator_kind: municipality
    operator_evidence:
      quote: "ゼロ市役所"
      url: https://zero.example.invalid/
    policy: crawl
    official_url: https://zero.example.invalid/
    pages:
      - url: https://zero.example.invalid/list/
        kind: listing_index
    municipality:
      code: "209991"
      name: ゼロ市
      prefecture: 長野県
      prefecture_slug: nagano
      slug: 209991-zero
      bank_url: https://zero.example.invalid/list/
      subsidies:
        - name: ゼロ市空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://zero.example.invalid/sub1
          summary: 空き家改修を補助
          checked_on: 2026-10-01
        - name: ゼロ市空き家解体補助
          kind: 解体
          scope: 空き家
          url: https://zero.example.invalid/sub2
          summary: 空き家解体を補助
          checked_on: 2026-10-01
  - id: kagawa-gen
    name: 香川一般市空き家バンク
    operator: 香川一般市
    operator_kind: municipality
    operator_evidence:
      quote: "香川一般市役所"
      url: https://kg-gen.example.invalid/
    policy: link_only
    official_url: https://kg-gen.example.invalid/
    municipality:
      code: "372013"
      name: 香川一般市
      prefecture: 香川県
      prefecture_slug: kagawa
      slug: 372013-gen
      bank_url: https://kg-gen.example.invalid/
      bank_status: info
      subsidies:
        - name: 脱炭素設備補助
          kind: 改修
          scope: 住宅一般
          url: https://kg-gen.example.invalid/sub
          summary: 断熱窓などの補助
          amount_text: "上限10万円"
          checked_on: 2026-10-01
  - id: kagawa-akiya
    name: 香川空き家町空き家バンク
    operator: 香川空き家町
    operator_kind: municipality
    operator_evidence:
      quote: "香川空き家町役場"
      url: https://kg-akiya.example.invalid/
    policy: link_only
    official_url: https://kg-akiya.example.invalid/
    municipality:
      code: "373222"
      name: 香川空き家町
      prefecture: 香川県
      prefecture_slug: kagawa
      slug: 373222-akiya
      bank_url: https://kg-akiya.example.invalid/
      bank_status: info
      subsidies:
        - name: 空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://kg-akiya.example.invalid/sub
          summary: 空き家の改修を補助
          amount_text: "上限90万円"
          checked_on: 2026-10-01
"""
    (tmp_path / "data" / "sources" / "sample.yaml").write_text(yaml_text, encoding="utf-8")
    (tmp_path / "data" / "records" / "nagano-tomi.jsonl").write_text(
        json.dumps(
            _listing(
                "nagano-tomi",
                "202193",
                "1",
                deal_type="sale",
                title="東御の住宅",
                summary="東御市の住宅。",
                price=_fv(3_000_000, "300万円"),
            ),
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "data" / "records" / "nagano-saku.jsonl").write_text(
        json.dumps(
            _listing(
                "nagano-saku",
                "202177",
                "2",
                deal_type="sale",
                title="佐久の住宅",
                summary="佐久市の住宅。",
                price=_fv(5_000_000, "500万円"),
            ),
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    commands.cmd_build(commands.Runtime(ws=w, service=service))
    dist = w.dist_dir
    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")

    # 1. 巡回中だが掲載0件の自治体は補助金が2件あっても noindex・sitemap除外・広告なし
    zero_html = (dist / "nagano/209991-zero/index.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex' in zero_html
    assert "adsbygoogle.js" not in zero_html
    assert "/nagano/209991-zero/" not in sitemap

    # 2. 掲載0件の都道府県（香川県）は noindex・sitemap除外
    kagawa_html = (dist / "kagawa/index.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex' in kagawa_html
    assert "adsbygoogle.js" not in kagawa_html
    assert "<loc>https://akiya-atlas.com/kagawa/</loc>" not in sitemap

    # 3. 住宅一般のみの0件自治体は /simulation/ を生成せず、空き家補助上限ありは最大額を表示
    assert not (dist / "kagawa/372013-gen/simulation/index.html").exists()
    sim_akiya = (dist / "kagawa/373222-akiya/simulation/index.html").read_text(encoding="utf-8")
    sim_akiya_ssr = sim_akiya.split("<script>", 1)[0]
    assert "利用可能な空き家補助上限の目安" in sim_akiya_ssr
    assert "最大 90万円" in sim_akiya_ssr
    assert "実質自己負担額の目安（任意入力の試算）" not in sim_akiya_ssr

    # 4. 掲載中の市町村ページに同一県内の他市町村比較テーブルが表示される
    tomi_html = (dist / "nagano/202193-tomi/index.html").read_text(encoding="utf-8")
    assert 'id="pref-peers-title"' in tomi_html
    assert "長野県内の他市町村との比較" in tomi_html
    assert "/nagano/202177-saku/" in tomi_html

    assert publish_check.check(w, dist)[0] == []
    assert ad_check.check(dist)[0] == []
