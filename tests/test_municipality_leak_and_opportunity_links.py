"""トップ・県・市町村ページの一次数値サマリー・leak即離脱防止・opportunity内部リンク検証（EXP-20261227-01）。"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sitemill import commands
from sitemill.build.site import SiteBuilder, yen
from sitemill.models import FieldStatus, FieldValue
from sitemill.settings import Workspace

from akiya_atlas import ad_check, pages, publish_check
from akiya_atlas.data import Dataset
from akiya_atlas.schema import Listing, record_id_for
from akiya_atlas.service import service

REPO = Path(__file__).resolve().parents[1]

IWATE_YAML = """
sources:
  - id: iwate-oshu
    name: 奥州市空き家バンク
    operator: 奥州市
    operator_kind: municipality
    operator_evidence:
      quote: "奥州市役所"
      url: https://www.city.oshu.iwate.jp/akiya/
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
        - name: 奥州市移住支援補助
          kind: 移住
          scope: 空き家
          url: https://www.city.oshu.iwate.jp/akiya/sub1
          summary: 移住支援の補助
          amount_text: "上限100万円"
          checked_on: 2026-10-01
  - id: iwate-morioka
    name: 盛岡市空き家バンク
    operator: 盛岡市
    operator_kind: municipality
    operator_evidence:
      quote: "盛岡市役所"
      url: https://www.city.morioka.iwate.jp/akiya/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.city.morioka.iwate.jp/
    pages:
      - url: https://www.city.morioka.iwate.jp/akiya/list/
        kind: listing_index
    municipality:
      code: "032018"
      name: 盛岡市
      prefecture: 岩手県
      prefecture_slug: iwate
      slug: "032018"
      bank_url: https://www.city.morioka.iwate.jp/akiya/list/
"""

KANAGAWA_YAML = """
sources:
  - id: kanagawa-kamakura
    name: 鎌倉市空き家バンク
    operator: 鎌倉市
    operator_kind: municipality
    operator_evidence:
      quote: "鎌倉市役所"
      url: https://www.city.kamakura.kanagawa.jp/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://www.city.kamakura.kanagawa.jp/
    municipality:
      code: "142042"
      name: 鎌倉市
      prefecture: 神奈川県
      prefecture_slug: kanagawa
      slug: "142042"
      bank_url: https://www.city.kamakura.kanagawa.jp/
      bank_status: none
  - id: kanagawa-odawara
    name: 小田原市空き家バンク
    operator: 小田原市
    operator_kind: municipality
    operator_evidence:
      quote: "小田原市役所"
      url: https://www.city.odawara.kanagawa.jp/akiya/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.city.odawara.kanagawa.jp/
    pages:
      - url: https://www.city.odawara.kanagawa.jp/akiya/list/
        kind: listing_index
    municipality:
      code: "142069"
      name: 小田原市
      prefecture: 神奈川県
      prefecture_slug: kanagawa
      slug: "142069"
      bank_url: https://www.city.odawara.kanagawa.jp/akiya/list/
      subsidies:
        - name: 小田原市空き家改修費補助
          kind: 改修
          scope: 空き家
          url: https://www.city.odawara.kanagawa.jp/akiya/sub1
          summary: 改修費の一部を補助
          amount_text: "上限50万円"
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
        - name: 北栄町空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://www.e-hokuei.net/akiya/sub1
          summary: 改修費を補助
          amount_text: "上限90万円"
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

EXTRA_YAML = """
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
  - id: kumamoto-minamioguni
    name: 南小国町空き家バンク
    operator: 南小国町
    operator_kind: municipality
    operator_evidence:
      quote: "南小国町役場"
      url: https://www.town.minamioguni.lg.jp/akiya/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.town.minamioguni.lg.jp/
    pages:
      - url: https://www.town.minamioguni.lg.jp/akiya/list/
        kind: listing_index
    municipality:
      code: "434230"
      name: 南小国町
      prefecture: 熊本県
      prefecture_slug: kumamoto
      slug: "434230"
      bank_url: https://www.town.minamioguni.lg.jp/akiya/list/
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
    (tmp_path / "data" / "sources" / "iwate.yaml").write_text(IWATE_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "kanagawa.yaml").write_text(KANAGAWA_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "tottori.yaml").write_text(TOTTORI_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "shimane.yaml").write_text(SHIMANE_YAML, encoding="utf-8")
    (tmp_path / "data" / "sources" / "extra.yaml").write_text(EXTRA_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()

    records_by_source = {
        "iwate-morioka": [
            _listing(
                "iwate-morioka",
                "032018",
                "M1",
                deal_type="sale",
                price=_fv(3_000_000, "300万円"),
            ),
        ],
        "kanagawa-odawara": [
            _listing(
                "kanagawa-odawara",
                "142069",
                "O1",
                deal_type="sale",
                price=_fv(2_000_000, "200万円"),
                floor_area_m2=_fv(85.0, "85㎡"),
            ),
            _listing(
                "kanagawa-odawara",
                "142069",
                "O2",
                deal_type="sale",
                price=_fv(5_000_000, "500万円"),
                floor_area_m2=_fv(120.0, "120㎡"),
            ),
        ],
        "tottori-kurayoshi": [
            _listing(
                "tottori-kurayoshi",
                "312037",
                "K1",
                deal_type="sale",
                title="倉吉の住宅1",
                price=_fv(2_000_000, "200万円"),
                floor_area_m2=_fv(90.0, "90㎡"),
            ),
            _listing(
                "tottori-kurayoshi",
                "312037",
                "K2",
                deal_type="sale",
                title="倉吉の住宅2",
                price=_fv(4_000_000, "400万円"),
                floor_area_m2=_fv(130.0, "130㎡"),
            ),
            _listing(
                "tottori-kurayoshi",
                "312037",
                "K3",
                deal_type="sale",
                title="倉吉の住宅3",
                price=_fv(6_000_000, "600万円"),
            ),
        ],
        "shimane-ohnan": [
            _listing("shimane-ohnan", "324493", "S1", deal_type="sale", title="邑南の住宅1"),
        ],
        "shimane-yoshika": [
            _listing(
                "shimane-yoshika",
                "325058",
                "Y1",
                deal_type="sale",
                title="吉賀の住宅1",
                price=_fv(3_000_000, "300万円"),
            ),
        ],
        "nagano-tomi": [
            _listing(
                "nagano-tomi",
                "202193",
                "T1",
                deal_type="sale",
                title="東御の住宅1",
                price=_fv(4_500_000, "450万円"),
            ),
        ],
        "kumamoto-minamioguni": [
            _listing(
                "kumamoto-minamioguni",
                "434230",
                "B1",
                deal_type="sale",
                title="南小国の住宅1",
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


def test_municipality_summary_table_and_leak_peer_comparison(ws: Workspace) -> None:
    """巡回市町村の一次数値サマリー表・横断比較バーと、非巡回leak市町村の比較表昇格を検証。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    # 1. 巡回市町村（倉吉市）
    kurayoshi_path = dist / "tottori/312037/index.html"
    assert kurayoshi_path.stat().st_size < 1_000_000
    kurayoshi = kurayoshi_path.read_text(encoding="utf-8")
    assert "data-primary-summary" in kurayoshi
    assert "3件" in kurayoshi
    assert "売買最安 200万円・中央 400万円" in kurayoshi
    assert "90〜130㎡" in kurayoshi
    assert "上限20万円" in kurayoshi
    assert 'href="https://www.city.kurayoshi.lg.jp/akiya/list/"' in kurayoshi
    assert 'class="hero-tiles"' not in kurayoshi
    assert "data-sitemill-trust" in kurayoshi
    assert "data-sitemill-volatile" in kurayoshi
    assert "data-ad-notice" not in kurayoshi and "/go/" not in kurayoshi

    # 巡回かつ同県に別の掲載あり市町村がある場合（邑南町→吉賀町）
    ohnan = (dist / "shimane/324493/index.html").read_text(encoding="utf-8")
    assert "data-pref-peer-bar" in ohnan
    assert 'id="pref-peers-title"' in ohnan
    assert "/shimane/325058/" in ohnan
    assert ohnan.index("data-pref-peer-bar") < ohnan.index('id="listing-title"')

    # 2. 非巡回 leak 市町村（鎌倉市）
    kamakura_path = dist / "kanagawa/142042/index.html"
    assert kamakura_path.stat().st_size < 1_000_000
    kamakura = kamakura_path.read_text(encoding="utf-8")
    assert "status-card" not in kamakura
    assert "data-primary-summary" in kamakura
    assert 'id="pref-peers-title"' in kamakura
    assert kamakura.index('id="pref-peers-title"') < kamakura.index('id="subsidy-title"')
    assert "/kanagawa/142069/" in kamakura
    assert "/kanagawa/142069/simulation/" in kamakura
    assert "data-sitemill-trust" in kamakura
    assert "data-ad-notice" not in kamakura and "/go/" not in kamakura


def test_index_and_prefecture_subtraction_and_opportunity_links(ws: Workspace) -> None:
    """トップ・県ページの定型要素引き算と opportunity 自治体内部リンク網・検査通過を検証。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    # トップ /
    top_path = dist / "index.html"
    assert top_path.stat().st_size < 1_000_000
    top = top_path.read_text(encoding="utf-8")
    assert 'id="how-title"' not in top
    assert 'class="entries"' not in top
    assert "data-primary-summary" in top
    assert "data-opportunity-table" in top
    assert "市町村の空き家バンクを毎日巡回" in top
    for expected in (
        "/iwate/032158/",
        "/shimane/324493/",
        "/shimane/325058/",
        "/tottori/312037/",
        "/tottori/313726/",
        "/kumamoto/434230/",
        "/nagano/202193-tomi/",
    ):
        assert expected in top, expected
    # 邑南町は simulation 非対象のため /simulation/ を出力しない
    assert "/shimane/324493/simulation/" not in top
    assert "data-sitemill-trust" in top
    assert "data-sitemill-volatile" in top
    assert "data-ad-notice" not in top and "/go/" not in top

    # 県ページ（岩手県: 奥州市は link_only でも折りたたみ外に露出）
    iwate_path = dist / "iwate/index.html"
    assert iwate_path.stat().st_size < 1_000_000
    iwate = iwate_path.read_text(encoding="utf-8")
    assert "data-primary-summary" in iwate
    assert "data-pref-opportunity-table" in iwate
    assert iwate.index("data-pref-opportunity-table") < iwate.index('id="others-title"')
    assert "/iwate/032158/" in iwate
    assert "登録制で物件を案内している" not in iwate
    assert "物件ページを確認できていない" not in iwate
    assert "data-sitemill-trust" in iwate
    assert "data-ad-notice" not in iwate and "/go/" not in iwate

    # 鳥取県（倉吉市＋北栄町）・島根県（邑南町＋吉賀町）
    tottori = (dist / "tottori/index.html").read_text(encoding="utf-8")
    assert "data-pref-opportunity-table" in tottori
    assert "/tottori/312037/" in tottori
    assert "/tottori/313726/" in tottori
    assert tottori.index("data-pref-opportunity-table") < tottori.index('id="open-title"')

    shimane = (dist / "shimane/index.html").read_text(encoding="utf-8")
    assert "data-pref-opportunity-table" in shimane
    assert "/shimane/324493/" in shimane
    assert "/shimane/325058/" in shimane

    assert ad_check.check(dist)[0] == []
    assert publish_check.check(ws, dist)[0] == []


def test_dict_and_object_context_compatibility_strict_undefined(ws: Workspace) -> None:
    """StrictUndefined 下で dict / SimpleNamespace の最小コンテキストが例外なく描画できる。"""
    env = Environment(
        loader=FileSystemLoader(str(REPO / "templates")),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["number"] = lambda v: f"{int(v):,}"
    env.filters["yen"] = yen

    macro_tmpl = env.from_string(
        '{% import "partials/macros.html" as ui %}'
        "[{{ ui.safe_sim_url(obj)|trim }}]"
        "{{ ui.muni_summary_table(muni, row, st, items, subs) }}"
        "{{ ui.pref_peer_bar(peers, '鳥取県', 'tottori') }}"
    )
    rendered = macro_tmpl.render(
        obj={"sim_url": "/tottori/312037/simulation/"},
        muni={
            "name": "倉吉市",
            "prefecture": "鳥取県",
            "prefecture_slug": "tottori",
            "bank_url": "https://example.invalid/",
            "crawled": True,
        },
        row={"count": 2},
        st={"price_min": 2_000_000},
        items=[{"floor_area_m2": 95.0}],
        subs=[SimpleNamespace(name="補助A", amount_text="上限30万円")],
        peers=[
            SimpleNamespace(name="北栄町", url="/tottori/313726/", count=0),
            {
                "name": "米子市",
                "url": "/tottori/312029/",
                "count": 5,
                "sim_url": "/tottori/312029/simulation/",
            },
        ],
    )
    assert "[/tottori/312037/simulation/]" in rendered
    assert "data-primary-summary" in rendered
    assert "95㎡" in rendered
    assert "上限30万円" in rendered
    assert "data-pref-peer-bar" in rendered
    assert "米子市" in rendered

    now = datetime(2026, 12, 27, 0, 0, tzinfo=UTC)
    built_pages = pages.build_pages(ws, Dataset.load(ws), now=now)
    builder = SiteBuilder(ws, service, now=now)

    # index.html（has_simulation_hub 未定義・dict に simulation_url なし）
    idx = next(p for p in built_pages if p.meta.path == "index.html")
    idx.context.pop("has_simulation_hub", None)
    idx.context["prefectures"] = [
        {
            "slug": p["slug"],
            "name": p["name"],
            "url": p["url"],
            "count": p["count"],
            "open": p["open"],
            "subsidy_count": p["subsidy_count"],
        }
        for p in idx.context["prefectures"]
    ]
    html_idx = builder.render_page(idx)
    assert "data-sitemill-trust" in html_idx
    assert "/simulation/" not in html_idx

    # prefecture.html（dict と SimpleNamespace 混在）
    pref = next(p for p in built_pages if p.meta.path == "tottori/index.html")
    pref.context["prefecture"] = SimpleNamespace(slug="tottori", name="鳥取県")
    pref.context["stats"] = {
        "listings": 3,
        "municipalities": 2,
        "crawled_municipalities": 1,
        "open_municipalities": 1,
        "subsidy_municipalities": 2,
    }
    html_pref = builder.render_page(pref)
    assert "data-sitemill-trust" in html_pref
    assert "data-pref-opportunity-table" in html_pref

    # municipality.html（最小 dict・crawled=True / False）
    for path, crawled_flag in (
        ("tottori/312037/index.html", True),
        ("kanagawa/142042/index.html", False),
    ):
        mp = next(p for p in built_pages if p.meta.path == path)
        mp.context["muni"] = {
            "name": "テスト市",
            "prefecture": "鳥取県",
            "prefecture_slug": "tottori",
            "bank_url": "https://example.invalid/",
            "crawled": crawled_flag,
        }
        mp.context["muni_row"] = {
            "count": 1,
            "sale": 1,
            "rent": 0,
            "last_fetched": "2026年12月27日",
        }
        mp.context["stats"] = {}
        mp.context["pref_peers"] = [
            {"name": "近隣町", "url": "/tottori/999999/", "count": 2, "subsidy_count": 1}
        ]
        html_m = builder.render_page(mp)
        assert "data-sitemill-trust" in html_m
        assert "data-primary-summary" in html_m
        assert "近隣町" in html_m
