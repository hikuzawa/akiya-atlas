"""都道府県別データ比較・出典ページ（/data/<pref>/）の引き算・絞り込み・試算SSR直結の検証。"""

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
  - id: iwate-kunohe
    name: 九戸村空き家バンク
    operator: 九戸村
    operator_kind: municipality
    operator_evidence:
      quote: "九戸村役場"
      url: https://www.vill.kunohe.iwate.jp/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://www.vill.kunohe.iwate.jp/
    municipality:
      code: "035068"
      name: 九戸村
      prefecture: 岩手県
      prefecture_slug: iwate
      slug: "035068"
      bank_url: https://www.vill.kunohe.iwate.jp/akiya/
      bank_status: info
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
        ],
        "nagano-tomi": [
            _listing(
                "nagano-tomi", "202193", "T1", deal_type="sale", price=_fv(1_000_000, "100万円")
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
        ],
    }
    for sid, rows in records_by_source.items():
        (tmp_path / "data" / "records" / f"{sid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
        )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_data_pref_subtraction_first_view_and_lastmod_stability(ws: Workspace) -> None:
    """インラインstyleと重複ブロックを削除し、1行信頼サマリー・比較テーブル・lastmod安定性を保つ。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    html = (ws.dist_dir / "data/tottori/index.html").read_text(encoding="utf-8")
    main_html = html[html.index("<main") : html.index("</main>")]

    # 重複セクションとインラインstyleを引き算
    assert "<style>" not in main_html
    assert 'id="pref-sim-links-title"' not in main_html
    assert 'id="sources-title"' not in main_html

    # 1行信頼サマリー（volatile付き最終更新日）
    summary_start = html.index("data-primary-trust-summary")
    summary_end = html.index("</p>", summary_start)
    summary_block = html[summary_start:summary_end]
    assert "2" in summary_block
    assert "data-sitemill-volatile" in summary_block
    assert "最終更新" in summary_block

    # ファーストビュー順: サマリー → 絞り込み → 比較テーブル → 折りたたみ出典詳細
    controls_at = html.index("data-pref-controls")
    table_at = html.index("data-pref-comparison-table")
    provenance_at = html.index('id="provenance-title"')
    assert summary_start < controls_at < table_at < provenance_at
    assert '<details class="fold">' in html[table_at:provenance_at]

    # 日付が変わっても lastmod 指紋が動かない（西暦ハードコードなし）
    later = re.sub(r"最終更新 \d{4}年", "最終更新 2030年", html)
    later = re.sub(r"20\d\d-\d\d-\d\d", "2030-01-01", later)
    assert later != html
    assert fingerprint(later) == fingerprint(html)


def test_data_pref_initial_filters_table_links_and_no_fabricated_values(ws: Workspace) -> None:
    """初期値入り絞り込みUI・比較テーブル・実在試算SSR直結を備え、推測値や未生成リンクを含まない。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    tottori = (ws.dist_dir / "data/tottori/index.html").read_text(encoding="utf-8")

    # 初期値入り絞り込み・ソート・既存チップ互換
    assert 'data-src-filter="all" aria-pressed="true"' in tottori
    assert 'data-src-filter="crawl" aria-pressed="false"' in tottori
    assert 'data-src-filter="sim" aria-pressed="false"' in tottori
    assert "data-dp-subsidy-only" in tottori
    assert '<option value="3000000" selected>' in tottori
    assert 'data-dp-subsidy-priority aria-pressed="true"' in tottori
    assert "data-dp-reset" in tottori
    for sort_val in ("listings", "min_price", "sub_cap"):
        assert f'<option value="{sort_val}"' in tottori

    # 推測値禁止: SSR未取得セルは「—」
    assert '<span data-cell-listings>—</span>' in tottori
    assert '<span data-cell-price-range>—</span>' in tottori
    assert '<span data-cell-sub-cap>—</span>' in tottori

    # 比較テーブル内に詳細・試算SSR直結リンク（crawl+sim と link_only+sim の双方）
    table_start = tottori.index("data-pref-comparison-table")
    table_end = tottori.index("</table>", table_start)
    table_html = tottori[table_start:table_end]
    assert 'href="/tottori/312037/"' in table_html
    assert 'href="/tottori/312037/simulation/"' in table_html
    assert 'href="/tottori/313726/"' in table_html
    assert 'href="/tottori/313726/simulation/"' in table_html
    assert 'data-code="312037"' in table_html
    assert 'data-code="313726"' in table_html
    assert table_html.index('data-code="312037"') < table_html.index('data-code="313726"')

    # 折りたたみ内に出典詳細が残っている
    prov_start = tottori.index('id="provenance-title"')
    prov_html = tottori[prov_start:]
    assert "倉吉市空き家バンク" in prov_html
    assert "北栄町空き家バンク" in prov_html

    # 試算未生成の自治体（島根県邑南町 324493）へ試算リンクを捏造しない
    shimane = (ws.dist_dir / "data/shimane/index.html").read_text(encoding="utf-8")
    assert 'href="/shimane/324493/"' in shimane
    assert "/shimane/324493/simulation/" not in shimane
    assert 'href="/shimane/325058/simulation/"' in shimane

    # 長野県（slug 付き URL: 202193-tomi）からも6桁コードを正しく抽出
    nagano = (ws.dist_dir / "data/nagano/index.html").read_text(encoding="utf-8")
    assert 'data-code="202193"' in nagano
    assert 'href="/nagano/202193-tomi/simulation/"' in nagano


def test_data_pref_lightweight_no_ads_no_pushy_cta_and_gates(ws: Workspace) -> None:
    """軽量HTML・信頼シグナル維持・広告/押し売りなし・ad-check / publish-check 通過。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    for slug in ("tottori", "shimane", "nagano", "iwate", "kumamoto"):
        html = (dist / f"data/{slug}/index.html").read_text(encoding="utf-8")
        assert len(html.encode("utf-8")) < 1_000_000
        assert "data-sitemill-trust" in html
        assert "data-ad-notice" not in html
        assert "adsbygoogle.js" not in html
        assert "/go/" not in html
        for banned in ("今すぐ", "お早めに", "無料相談はこちら", "限定キャンペーン"):
            assert banned not in html

    ad_problems, _ = ad_check.check(dist)
    assert ad_problems == []
    pub_problems = publish_check.check_dist(ws, dist)
    assert pub_problems == []


def test_data_pref_strict_undefined_legacy_dict_and_namespace_fallback(ws: Workspace) -> None:
    """has_simulation_hub欠落・SimpleNamespace・最小dictでも安全に描画できる。"""
    now = datetime(2026, 12, 30, 0, 0, tzinfo=UTC)
    built_pages = pages.build_pages(ws, Dataset.load(ws), now=now)
    builder = SiteBuilder(ws, service, now=now)
    pref_page = next(p for p in built_pages if p.meta.path == "data/tottori/index.html")
    pref_page.context.pop("has_simulation_hub", None)
    pref_page.context["prefecture"] = SimpleNamespace(slug="tottori", name="鳥取県")
    pref_page.context["sources"] = [
        {"name": "最小市空き家バンク"},
        SimpleNamespace(
            name="仮町空き家バンク",
            municipality="仮町",
            municipality_url="/tottori/319999/",
            policy="crawl",
            operator="仮町",
            last_fetched="確認済み",
            license="未判定",
        ),
    ]
    pref_page.trust = TrustSignals(
        updated_at=now,
        sources=[],
        operator=pref_page.trust.operator,
        record_count=None,
        generated_at=now,
    )
    rendered = builder.render_page(pref_page)
    assert "data-sitemill-trust" in rendered
    assert "data-primary-trust-summary" in rendered
    assert "最小市空き家バンク" in rendered
    assert "仮町" in rendered
    assert 'data-code="319999"' in rendered
    assert 'href="/tottori/319999/"' in rendered
    assert 'href="/simulation/' not in rendered
