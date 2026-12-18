"""simulation_url 未定義 dict フォールバックと市町村 leak 導線スリム化の検証（EXP-20261219-01）。"""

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
from sitemill.build.site import SiteBuilder
from sitemill.models import FieldStatus, FieldValue
from sitemill.settings import Workspace

from akiya_atlas import ad_check, pages, publish_check
from akiya_atlas.data import Dataset
from akiya_atlas.schema import Listing, record_id_for
from akiya_atlas.service import service

REPO = Path(__file__).resolve().parents[1]

SOURCES_YAML = """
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
      bank_note: >-
        本サイトが確認した範囲では、この自治体の空き家バンクの物件ページを
        見つけられませんでした。移住・空き家の情報は公式サイトや県の窓口をご確認ください。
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
  - id: kanagawa-hakone
    name: 箱根町空き家バンク
    operator: 箱根町
    operator_kind: municipality
    operator_evidence:
      quote: "箱根町役場"
      url: https://www.town.hakone.kanagawa.jp/akiya/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://www.town.hakone.kanagawa.jp/
    municipality:
      code: "143821"
      name: 箱根町
      prefecture: 神奈川県
      prefecture_slug: kanagawa
      slug: "143821"
      bank_url: https://www.town.hakone.kanagawa.jp/akiya/
      bank_status: none
      bank_note: >-
        物件一覧は PDF で公開されています。本サイトでは PDF の内容を
        要約しないため、公式ページでご確認ください。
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
    (tmp_path / "data" / "sources" / "kanagawa.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()
    rows = [
        _listing(
            "kanagawa-odawara",
            "142069",
            "O1",
            deal_type="sale",
            title="小田原の木造住宅1",
            price=_fv(2_000_000, "200万円"),
            built_year=_fv(1980, "昭和55年"),
        ),
        _listing(
            "kanagawa-odawara",
            "142069",
            "O2",
            deal_type="sale",
            title="小田原の木造住宅2",
            price=_fv(5_000_000, "500万円"),
        ),
    ]
    (tmp_path / "data" / "records" / "kanagawa-odawara.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_safe_sim_url_and_macros_under_strict_undefined() -> None:
    """StrictUndefined 環境で dict・オブジェクト・None の全パターンが例外なく処理される。"""
    env = Environment(
        loader=FileSystemLoader(str(REPO / "templates")),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["number"] = lambda v: f"{int(v):,}"
    tmpl = env.from_string(
        '{% import "partials/macros.html" as ui %}'
        "[{{ ui.safe_sim_url(obj)|trim }}]"
    )

    cases: list[tuple[Any, str]] = [
        ({"name": "A"}, "[]"),
        ({"name": "B", "simulation_url": None}, "[]"),
        (
            {"name": "C", "simulation_url": "/kanagawa/142069/simulation/"},
            "[/kanagawa/142069/simulation/]",
        ),
        (SimpleNamespace(name="D"), "[]"),
        (
            SimpleNamespace(name="E", simulation_url="/kanagawa/142069/simulation/"),
            "[/kanagawa/142069/simulation/]",
        ),
        (None, "[]"),
    ]
    for obj, expected in cases:
        assert tmpl.render(obj=obj) == expected

    card_tmpl = env.from_string(
        '{% import "partials/macros.html" as ui %}{{ ui.muni_card(m) }}'
    )
    raw_muni = {
        "name": "鎌倉市",
        "url": "/kanagawa/142042/",
        "count": 0,
        "sale": 0,
        "rent": 0,
        "subsidy_migration": False,
        "subsidy_renovation": False,
        "subsidy_demolition": False,
        "last_fetched": "2026年10月10日",
    }
    html_no_sim = card_tmpl.render(m=raw_muni)
    assert "鎌倉市" in html_no_sim
    assert "費用試算" not in html_no_sim

    html_with_sim = card_tmpl.render(
        m={**raw_muni, "simulation_url": "/kanagawa/142042/simulation/"}
    )
    assert 'href="/kanagawa/142042/simulation/"' in html_with_sim
    assert "費用試算" in html_with_sim

    status_tmpl = env.from_string(
        '{% import "partials/macros.html" as ui %}'
        "{{ ui.status_card(m, owners_url=owners_url, has_simulation_hub=has_sim_hub) }}"
    )
    raw_status_muni = {
        "name": "鎌倉市",
        "prefecture": "神奈川県",
        "prefecture_slug": "kanagawa",
        "bank_url": "https://www.city.kamakura.kanagawa.jp/",
    }
    status_html = status_tmpl.render(
        m=raw_status_muni, owners_url="/owners/kanagawa/", has_sim_hub=False
    )
    assert "神奈川県の他市町村を比較" in status_html
    assert 'href="/owners/kanagawa/"' in status_html
    assert "/simulation/" not in status_html


def test_templates_render_with_raw_dicts_missing_simulation_url(ws: Workspace) -> None:
    """simulation_url 未定義の生 dict を渡しても主要テンプレートが StrictUndefined で描画できる。"""
    now = datetime(2026, 12, 19, 0, 0, tzinfo=UTC)
    built_pages = pages.build_pages(ws, Dataset.load(ws), now=now)
    builder = SiteBuilder(ws, service, now=now)

    # 1. municipality.html (crawled=True / crawled=False を生 dict で検証)
    crawled_page = next(p for p in built_pages if p.meta.path == "kanagawa/142069/index.html")
    raw_crawled_muni = {
        "name": "小田原市",
        "prefecture": "神奈川県",
        "prefecture_slug": "kanagawa",
        "bank_url": "https://www.city.odawara.kanagawa.jp/akiya/list/",
        "crawled": True,
    }
    crawled_page.context["muni"] = raw_crawled_muni
    crawled_page.context["muni_row"] = dict(crawled_page.context["muni_row"])
    crawled_page.context["muni_row"].pop("simulation_url", None)
    html_crawled = builder.render_page(crawled_page)
    assert "data-sitemill-trust" in html_crawled
    assert 'href="https://www.city.odawara.kanagawa.jp/akiya/list/"' in html_crawled
    assert "神奈川県の他市町村を比較" in html_crawled
    assert "実質負担額を試算" not in html_crawled

    crawled_page.context["muni"] = {
        **raw_crawled_muni,
        "simulation_url": "/kanagawa/142069/simulation/",
    }
    html_crawled_sim = builder.render_page(crawled_page)
    assert 'href="/kanagawa/142069/simulation/"' in html_crawled_sim
    assert "実質負担額を試算" in html_crawled_sim

    uncrawled_page = next(p for p in built_pages if p.meta.path == "kanagawa/142042/index.html")
    uncrawled_page.context["muni"] = {
        "name": "鎌倉市",
        "prefecture": "神奈川県",
        "prefecture_slug": "kanagawa",
        "bank_url": "https://www.city.kamakura.kanagawa.jp/",
        "crawled": False,
    }
    uncrawled_page.context["muni_row"] = dict(uncrawled_page.context["muni_row"])
    uncrawled_page.context["muni_row"].pop("simulation_url", None)
    html_uncrawled = builder.render_page(uncrawled_page)
    assert "data-sitemill-trust" in html_uncrawled
    assert 'href="https://www.city.kamakura.kanagawa.jp/"' in html_uncrawled
    assert "神奈川県の他市町村を比較" in html_uncrawled

    # 2. prefecture.html (simulation_url なし dict とあり dict の混在)
    pref_page = next(p for p in built_pages if p.meta.path == "kanagawa/index.html")
    mixed_munis = []
    for row in pref_page.context["municipalities"]:
        d = dict(row)
        d.pop("simulation_url", None)
        if d["code"] == "142069":
            d["simulation_url"] = "/kanagawa/142069/simulation/"
        mixed_munis.append(d)
    pref_page.context["municipalities"] = mixed_munis
    html_pref = builder.render_page(pref_page)
    assert "試算対応" in html_pref
    assert 'href="/kanagawa/142069/simulation/"' in html_pref
    assert "/kanagawa/142042/simulation/" not in html_pref

    # 3. index.html (simulation_url なし dict、has_simulation_hub 未定義 / True)
    index_page = next(p for p in built_pages if p.meta.path == "index.html")
    index_page.context["prefectures"] = [
        {k: v for k, v in p.items() if k != "simulation_url"}
        for p in index_page.context["prefectures"]
    ]
    index_page.context.pop("has_simulation_hub", None)
    html_index_no_hub = builder.render_page(index_page)
    assert "/simulation/" not in html_index_no_hub

    index_page.context["has_simulation_hub"] = True
    html_index_hub = builder.render_page(index_page)
    assert 'href="/simulation/"' in html_index_hub


def test_leak_municipality_subtraction_navigation_and_checks(ws: Workspace) -> None:
    """非巡回 leak ページと巡回ページの引き算・回遊導線・検査通過を確認する。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    # 非巡回（定型 bank_note は削除、PDF 例外 note は維持）
    kamakura = (dist / "kanagawa/142042/index.html").read_text(encoding="utf-8")
    assert "物件ページを見つけられませんでした" not in kamakura
    assert "当サイトは紹介・仲介を行いません" not in kamakura
    assert 'href="https://www.city.kamakura.kanagawa.jp/"' in kamakura
    assert 'href="/kanagawa/"' in kamakura and "神奈川県の他市町村を比較" in kamakura
    assert 'href="/owners/kanagawa/"' in kamakura and "神奈川県の補助制度一覧" in kamakura
    assert 'href="/simulation/#sim-pref-kanagawa"' in kamakura
    assert "data-sitemill-trust" in kamakura
    assert "data-ad-notice" not in kamakura and "/go/" not in kamakura

    hakone = (dist / "kanagawa/143821/index.html").read_text(encoding="utf-8")
    assert "物件一覧は PDF で公開されています" in hakone

    # 巡回ページ（一次データサマリー＋他市町村比較リンク＋不要注記の削除）
    odawara = (dist / "kanagawa/142069/index.html").read_text(encoding="utf-8")
    cta_start = odawara.index('class="cta-block window-card"')
    cta_block = odawara[cta_start : odawara.index('id="listing-title"')]
    assert "売買最安 200万円" in cta_block
    assert "補助 1件" in cta_block
    assert 'href="/kanagawa/"' in cta_block
    assert 'href="/simulation/#sim-pref-kanagawa"' in cta_block
    assert "数値が 3 件以上そろうと表示されます" not in odawara
    assert "data-sitemill-trust" in odawara
    assert "data-ad-notice" not in odawara and "/go/" not in odawara

    # ad-check / publish-check
    assert ad_check.check(dist)[0] == []
    assert publish_check.check(ws, dist)[0] == []
