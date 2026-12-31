"""全国データ比較ハブ（/data/）の引き算・初期値入り絞り込みUI・内部リンク網の検証（EXP-20261230-01）。"""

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
from sitemill.models import FieldStatus, FieldValue, TrustSignals
from sitemill.settings import Workspace

from akiya_atlas import ad_check, pages, publish_check
from akiya_atlas.data import Dataset
from akiya_atlas.schema import Listing, record_id_for
from akiya_atlas.service import service

REPO = Path(__file__).resolve().parents[1]

SOURCES_YAML = """
sources:
  - id: iwate-oshu
    name: 奥州市空き家バンク
    operator: 奥州市
    operator_kind: municipality
    operator_evidence:
      quote: "奥州市役所"
      url: https://www.city.oshu.iwate.jp/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://www.city.oshu.iwate.jp/
    municipality:
      code: "032158"
      name: 奥州市
      prefecture: 岩手県
      prefecture_slug: iwate
      slug: "032158"
      bank_url: https://www.city.oshu.iwate.jp/akiya/
      bank_status: info
      subsidies:
        - name: 奥州市空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.city.oshu.iwate.jp/sub1
          summary: 改修費を補助
          amount_text: "上限50万円"
          checked_on: 2026-10-01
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
        - name: 東御市空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.city.tomi.nagano.jp/sub1
          summary: 改修費を補助
          amount_text: "上限30万円"
          checked_on: 2026-10-01
  - id: tottori-kurayoshi
    name: 倉吉市空き家バンク
    operator: 倉吉市
    operator_kind: municipality
    operator_evidence:
      quote: "倉吉市役所"
      url: https://www.city.kurayoshi.lg.jp/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.city.kurayoshi.lg.jp/
    pages:
      - url: https://www.city.kurayoshi.lg.jp/akiya/
        kind: listing_index
    municipality:
      code: "312037"
      name: 倉吉市
      prefecture: 鳥取県
      prefecture_slug: tottori
      slug: "312037"
      bank_url: https://www.city.kurayoshi.lg.jp/akiya/
      subsidies:
        - name: 倉吉市空き家補助
          kind: 改修
          scope: 空き家
          url: https://www.city.kurayoshi.lg.jp/sub1
          summary: 改修費を補助
          amount_text: "上限20万円"
          checked_on: 2026-10-01
  - id: tottori-hokuei
    name: 北栄町空き家バンク
    operator: 北栄町
    operator_kind: municipality
    operator_evidence:
      quote: "北栄町役場"
      url: https://www.e-hokuei.net/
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
        - name: 北栄町空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.e-hokuei.net/sub1
          summary: 改修費を補助
          amount_text: "上限100万円"
          checked_on: 2026-10-01
  - id: shimane-onnan
    name: 邑南町空き家バンク
    operator: 邑南町
    operator_kind: municipality
    operator_evidence:
      quote: "邑南町役場"
      url: https://www.town.ohnan.lg.jp/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.town.ohnan.lg.jp/
    pages:
      - url: https://www.town.ohnan.lg.jp/akiya/
        kind: listing_index
    municipality:
      code: "324493"
      name: 邑南町
      prefecture: 島根県
      prefecture_slug: shimane
      slug: "324493"
      bank_url: https://www.town.ohnan.lg.jp/akiya/
  - id: shimane-yoshika
    name: 吉賀町空き家バンク
    operator: 吉賀町
    operator_kind: municipality
    operator_evidence:
      quote: "吉賀町役場"
      url: https://www.town.yoshika.lg.jp/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.town.yoshika.lg.jp/
    pages:
      - url: https://www.town.yoshika.lg.jp/akiya/
        kind: listing_index
    municipality:
      code: "325058"
      name: 吉賀町
      prefecture: 島根県
      prefecture_slug: shimane
      slug: "325058"
      bank_url: https://www.town.yoshika.lg.jp/akiya/
      subsidies:
        - name: 吉賀町移住補助
          kind: 移住
          scope: 空き家
          url: https://www.town.yoshika.lg.jp/sub1
          summary: 移住費を補助
          amount_text: "上限10万円"
          checked_on: 2026-10-01
  - id: kochi-ochi
    name: 越知町空き家バンク
    operator: 越知町
    operator_kind: municipality
    operator_evidence:
      quote: "越知町役場"
      url: https://www.town.ochi.kochi.jp/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.town.ochi.kochi.jp/
    pages:
      - url: https://www.town.ochi.kochi.jp/akiya/
        kind: listing_index
    municipality:
      code: "394033"
      name: 越知町
      prefecture: 高知県
      prefecture_slug: kochi
      slug: "394033"
      bank_url: https://www.town.ochi.kochi.jp/akiya/
  - id: nagasaki-tsushima
    name: 対馬市空き家バンク
    operator: 対馬市
    operator_kind: municipality
    operator_evidence:
      quote: "対馬市役所"
      url: https://www.city.tsushima.nagasaki.jp/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.city.tsushima.nagasaki.jp/
    pages:
      - url: https://www.city.tsushima.nagasaki.jp/akiya/
        kind: listing_index
    municipality:
      code: "422096"
      name: 対馬市
      prefecture: 長崎県
      prefecture_slug: nagasaki
      slug: "422096"
      bank_url: https://www.city.tsushima.nagasaki.jp/akiya/
  - id: kumamoto-minamioguni
    name: 南小国町空き家バンク
    operator: 南小国町
    operator_kind: municipality
    operator_evidence:
      quote: "南小国町役場"
      url: https://www.town.minamioguni.lg.jp/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.town.minamioguni.lg.jp/
    pages:
      - url: https://www.town.minamioguni.lg.jp/akiya/
        kind: listing_index
    municipality:
      code: "434230"
      name: 南小国町
      prefecture: 熊本県
      prefecture_slug: kumamoto
      slug: "434230"
      bank_url: https://www.town.minamioguni.lg.jp/akiya/
      subsidies:
        - name: 南小国町空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.town.minamioguni.lg.jp/sub1
          summary: 改修費を補助
          amount_text: "上限50万円"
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
    (tmp_path / "data" / "records").mkdir()
    (tmp_path / "data" / "sources" / "sample.yaml").write_text(SOURCES_YAML, encoding="utf-8")

    records_by_source = {
        "nagano-tomi": [
            _listing(
                "nagano-tomi", "202193", "T1", deal_type="sale", price=_fv(1_000_000, "100万円")
            ),
            _listing(
                "nagano-tomi", "202193", "T2", deal_type="sale", price=_fv(2_800_000, "280万円")
            ),
        ],
        "tottori-kurayoshi": [
            _listing(
                "tottori-kurayoshi",
                "312037",
                "K1",
                deal_type="sale",
                price=_fv(700_000, "70万円"),
            ),
            _listing(
                "tottori-kurayoshi",
                "312037",
                "K2",
                deal_type="sale",
                price=_fv(2_000_000, "200万円"),
            ),
        ],
        "shimane-onnan": [
            # 価格未確定のみ -> simulation ページは作られない
            _listing("shimane-onnan", "324493", "O1", deal_type="sale"),
        ],
        "shimane-yoshika": [
            _listing(
                "shimane-yoshika", "325058", "Y1", deal_type="sale", price=_fv(300_000, "30万円")
            ),
            _listing(
                "shimane-yoshika",
                "325058",
                "Y2",
                deal_type="sale",
                price=_fv(1_500_000, "150万円"),
            ),
        ],
        "kochi-ochi": [
            _listing(
                "kochi-ochi", "394033", "C1", deal_type="sale", price=_fv(1_000_000, "100万円")
            ),
            _listing(
                "kochi-ochi", "394033", "C2", deal_type="sale", price=_fv(2_400_000, "240万円")
            ),
        ],
        "nagasaki-tsushima": [
            _listing(
                "nagasaki-tsushima",
                "422096",
                "N1",
                deal_type="sale",
                price=_fv(500_000, "50万円"),
            ),
            _listing(
                "nagasaki-tsushima",
                "422096",
                "N2",
                deal_type="sale",
                price=_fv(1_900_000, "190万円"),
            ),
        ],
        "kumamoto-minamioguni": [
            _listing(
                "kumamoto-minamioguni",
                "434230",
                "M1",
                deal_type="sale",
                price=_fv(800_000, "80万円"),
            ),
            _listing(
                "kumamoto-minamioguni",
                "434230",
                "M2",
                deal_type="sale",
                price=_fv(3_500_000, "350万円"),
            ),
        ],
    }
    for sid, rows in records_by_source.items():
        (tmp_path / "data" / "records" / f"{sid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
        )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_data_hub_subtraction_first_view_and_lastmod_stability(ws: Workspace) -> None:
    """定型解説を削除して1行信頼サマリーへ圧縮し、ファーストビュー順と lastmod 安定性を保つ。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    html = (ws.dist_dir / "data/index.html").read_text(encoding="utf-8")

    # 旧定型リード文を削除
    assert "本サイトのデータは、以下の一次情報を巡回して機械的に要約したものです。" not in html
    assert "各行に運営主体の根拠、巡回方針、最終取得日時、ライセンス判定を示します。" not in html

    # 1行の一次データ信頼サマリー（収録自治体数・物件数・volatile付き最終更新日）
    assert "data-primary-trust-summary" in html
    summary_start = html.index("data-primary-trust-summary")
    summary_end = html.index("</p>", summary_start)
    summary_block = html[summary_start:summary_end]
    assert "9" in summary_block
    assert "13" in summary_block
    assert "data-sitemill-volatile" in summary_block
    assert "最終更新" in summary_block

    # ファーストビュー順: サマリー → 注目ショートカット → 操作UI → 比較テーブル → 折りたたみ利用元
    controls_at = html.index("data-dh-controls")
    opp_at = html.index("data-opportunity-links")
    table_at = html.index("data-data-hub-table")
    embed_at = html.index('id="embed-title"')
    assert summary_start < opp_at < controls_at < table_at < embed_at
    assert "<details class=\"fold\">" in html[table_at:embed_at]

    # 日付が変わっても lastmod の指紋は動かない（年が変わっても壊れないよう正規表現で置換）
    later = re.sub(r"最終更新 \d{4}年", "最終更新 2030年", html)
    assert later != html
    assert fingerprint(later) == fingerprint(html)


def test_data_hub_initial_filters_sort_and_no_fabricated_values(ws: Workspace) -> None:
    """初期値入りの絞り込み・ソートUIが揃い、SSR未取得値に推測値を含まない。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    html = (ws.dist_dir / "data/index.html").read_text(encoding="utf-8")

    # 初期値: 上限300万円、補助金あり優先ON、全国選択、地方ブロック切替
    assert '<option value="3000000" selected>' in html
    assert 'data-dh-subsidy-priority aria-pressed="true"' in html
    assert 'data-dh-region="all" aria-pressed="true"' in html
    for region in (
        "hokkaido_tohoku",
        "kanto",
        "chubu",
        "kinki",
        "chugoku_shikoku",
        "kyushu_okinawa",
    ):
        assert f'data-dh-region="{region}"' in html

    # ソート選択肢
    for sort_val in ("listings", "min_price", "sub_cap", "net_cost", "subsidies"):
        assert f'<option value="{sort_val}"' in html

    # 推測値禁止: SSR時は未取得セルが「—」のまま
    assert '<span data-cell-listings>—</span>' in html
    assert '<span data-cell-min-price>—</span>' in html
    assert '<span data-cell-net-cost>—</span>' in html

    # 県別出典一覧リンクがあり、個別の出典サイト名は出さない（ADR 0014）
    for slug in ("iwate", "nagano", "tottori", "shimane", "kochi", "nagasaki", "kumamoto"):
        assert f'href="/data/{slug}/"' in html
    assert "東御市空き家バンク" not in html


def test_data_hub_opportunity_links_internal_routes_and_gates(ws: Workspace) -> None:
    """注目自治体・試算SSR・許容内部リンク網を備え、広告/押し売りなし・軽量・全検査合格。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    html = (dist / "data/index.html").read_text(encoding="utf-8")

    # 軽量 HTML
    size = len(html.encode("utf-8"))
    assert size < 200_000 and size < 1_000_000

    # 広告非掲載 & 押し売り表現なし
    assert "data-ad-notice" not in html
    assert "adsbygoogle.js" not in html
    assert "/go/" not in html
    for banned in ("今すぐ", "お早めに", "無料相談はこちら", "限定キャンペーン"):
        assert banned not in html

    # 注目自治体ショートカット & 試算SSR直結（試算ページ未生成の邑南町324493は除外）
    opp_start = html.index("data-opportunity-links")
    opp_end = html.index("</nav>", opp_start)
    opp_block = html[opp_start:opp_end]
    for url in (
        "/kumamoto/434230/",
        "/kumamoto/434230/simulation/",
        "/iwate/032158/",
        "/iwate/032158/simulation/",
        "/tottori/312037/",
        "/tottori/312037/simulation/",
        "/tottori/313726/",
        "/tottori/313726/simulation/",
        "/shimane/325058/",
        "/shimane/325058/simulation/",
        "/shimane/324493/",
        "/kochi/394033/",
        "/kochi/394033/simulation/",
        "/nagasaki/422096/",
        "/nagasaki/422096/simulation/",
        "/nagano/202193-tomi/",
        "/nagano/202193-tomi/simulation/",
    ):
        assert f'href="{url}"' in opp_block, url
    assert "/shimane/324493/simulation/" not in opp_block

    # 補助0件の県（高知・長崎）には /owners/<slug>/ を張らず /owners/ へリンク
    assert 'href="/owners/tottori/"' in html
    assert 'href="/owners/kochi/"' not in html
    assert 'href="/owners/nagasaki/"' not in html
    assert 'href="/owners/"' in html
    assert 'href="/land-tax/' in html
    assert 'href="/simulation/"' in html
    assert 'href="/simulation/#sim-pref-tottori"' in html

    # 広告・公開検査
    ad_problems, _ = ad_check.check(dist)
    assert ad_problems == []
    pub_problems = publish_check.check_dist(ws, dist)
    assert pub_problems == []


def test_data_hub_strict_undefined_dict_and_namespace_fallback(ws: Workspace) -> None:
    """has_simulation_hub や subsidies を欠く dict / SimpleNamespace でも描画できる。"""
    now = datetime(2026, 12, 30, 0, 0, tzinfo=UTC)
    built_pages = pages.build_pages(ws, Dataset.load(ws), now=now)
    builder = SiteBuilder(ws, service, now=now)
    data_page = next(p for p in built_pages if p.meta.path == "data/index.html")
    data_page.context.pop("has_simulation_hub", None)
    data_page.context["prefectures"] = [
        {"slug": "tottori", "name": "鳥取県", "sources": 2},
        SimpleNamespace(slug="shimane", name="島根県", sources=2),
    ]
    data_page.trust = TrustSignals(
        updated_at=now,
        sources=[],
        operator=data_page.trust.operator,
        record_count=None,
        generated_at=now,
    )
    rendered = builder.render_page(data_page)
    assert "data-sitemill-trust" in rendered
    assert "data-primary-trust-summary" in rendered
    assert 'href="/data/tottori/"' in rendered
    assert 'href="/data/shimane/"' in rendered
    assert 'href="/simulation/"' not in rendered
    assert "data-data-hub-table" in rendered
