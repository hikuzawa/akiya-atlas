"""404.html リカバリーハブ検証テスト（EXP-20270101-09）。"""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import yaml
from sitemill import commands
from sitemill.build.site import SiteBuilder
from sitemill.models import FieldStatus, FieldValue, Page, PageMeta, TrustSignals
from sitemill.settings import Workspace

from akiya_atlas import ad_check, pages, publish_check
from akiya_atlas.schema import Listing, record_id_for
from akiya_atlas.service import service

REPO = Path(__file__).resolve().parents[1]
HREF_RE = re.compile(r'href="([^"]+)"')
MAIN_RE = re.compile(r"<main\b[^>]*>(.*?)</main>", re.S | re.I)

EXPECTED_OPP_LINKS: tuple[tuple[str, str, str], ...] = (
    ("熊本県", "南小国町", "/kumamoto/434230/"),
    ("島根県", "吉賀町", "/shimane/325058/"),
    ("島根県", "邑南町", "/shimane/324493/"),
    ("鳥取県", "倉吉市", "/tottori/312037/"),
    ("鳥取県", "北栄町", "/tottori/313726/"),
    ("長崎県", "対馬市", "/nagasaki/422096/"),
    ("長野県", "東御市", "/nagano/202193-tomi/"),
    ("高知県", "芸西村", "/kochi/393070/"),
)

SOURCES_YAML = """
sources:
  - id: iwate-oshu
    name: 奥州市空き家バンク
    operator: 奥州市
    operator_kind: municipality
    operator_evidence:
      quote: "奥州市役所"
      url: https://oshu.example.invalid/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://oshu.example.invalid/
    municipality:
      code: "032158"
      name: 奥州市
      prefecture: 岩手県
      prefecture_slug: iwate
      slug: "032158"
      bank_url: https://oshu.example.invalid/akiya/
      bank_status: info
      subsidies:
        - name: 奥州市空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://oshu.example.invalid/sub1
          summary: 改修費を一部補助
          amount_text: "上限100万円"
          checked_on: 2026-10-01
  - id: nagano-tomi
    name: 東御市空き家バンク
    operator: 東御市
    operator_kind: municipality
    operator_evidence:
      quote: "東御市役所"
      url: https://tomi.example.invalid/
      checked_on: 2026-10-01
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
      subsidies:
        - name: 東御市空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://tomi.example.invalid/sub
          summary: 改修費を一部補助
          amount_text: "上限50万円"
          checked_on: 2026-10-01
  - id: tottori-kurayoshi
    name: 倉吉市空き家バンク
    operator: 倉吉市
    operator_kind: municipality
    operator_evidence:
      quote: "倉吉市役所"
      url: https://kurayoshi.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://kurayoshi.example.invalid/
    pages:
      - url: https://kurayoshi.example.invalid/list/
        kind: listing_index
    municipality:
      code: "312037"
      name: 倉吉市
      prefecture: 鳥取県
      prefecture_slug: tottori
      slug: "312037"
      bank_url: https://kurayoshi.example.invalid/list/
      subsidies:
        - name: 倉吉市家財処分費助成
          kind: 家財
          scope: 空き家
          url: https://kurayoshi.example.invalid/sub
          summary: 家財処分費を助成
          amount_text: "上限20万円"
          checked_on: 2026-10-01
  - id: tottori-hokuei
    name: 北栄町空き家バンク
    operator: 北栄町
    operator_kind: municipality
    operator_evidence:
      quote: "北栄町役場"
      url: https://hokuei.example.invalid/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://hokuei.example.invalid/
    municipality:
      code: "313726"
      name: 北栄町
      prefecture: 鳥取県
      prefecture_slug: tottori
      slug: "313726"
      bank_url: https://hokuei.example.invalid/akiya/
      bank_status: none
      subsidies:
        - name: 北栄町空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://hokuei.example.invalid/sub1
          summary: 改修費を補助
          amount_text: "上限90万円"
          checked_on: 2026-10-01
  - id: shimane-ohnan
    name: 邑南町空き家バンク
    operator: 邑南町
    operator_kind: municipality
    operator_evidence:
      quote: "邑南町役場"
      url: https://ohnan.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://ohnan.example.invalid/
    pages:
      - url: https://ohnan.example.invalid/list/
        kind: listing_index
    municipality:
      code: "324493"
      name: 邑南町
      prefecture: 島根県
      prefecture_slug: shimane
      slug: "324493"
      bank_url: https://ohnan.example.invalid/list/
  - id: shimane-yoshika
    name: 吉賀町空き家バンク
    operator: 吉賀町
    operator_kind: municipality
    operator_evidence:
      quote: "吉賀町役場"
      url: https://yoshika.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://yoshika.example.invalid/
    pages:
      - url: https://yoshika.example.invalid/list/
        kind: listing_index
    municipality:
      code: "325058"
      name: 吉賀町
      prefecture: 島根県
      prefecture_slug: shimane
      slug: "325058"
      bank_url: https://yoshika.example.invalid/list/
      subsidies:
        - name: 吉賀町空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://yoshika.example.invalid/sub
          summary: 改修費を補助
          amount_text: "上限50万円"
          checked_on: 2026-10-01
  - id: kochi-geisei
    name: 芸西村空き家バンク
    operator: 芸西村
    operator_kind: municipality
    operator_evidence:
      quote: "芸西村役場"
      url: https://geisei.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://geisei.example.invalid/
    pages:
      - url: https://geisei.example.invalid/list/
        kind: listing_index
    municipality:
      code: "393070"
      name: 芸西村
      prefecture: 高知県
      prefecture_slug: kochi
      slug: "393070"
      bank_url: https://geisei.example.invalid/list/
      subsidies:
        - name: 芸西村空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://geisei.example.invalid/sub
          summary: 改修費を補助
          amount_text: "上限50万円"
          checked_on: 2026-10-01
  - id: nagasaki-tsushima
    name: 対馬市空き家バンク
    operator: 対馬市
    operator_kind: municipality
    operator_evidence:
      quote: "対馬市役所"
      url: https://tsushima.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://tsushima.example.invalid/
    pages:
      - url: https://tsushima.example.invalid/list/
        kind: listing_index
    municipality:
      code: "422096"
      name: 対馬市
      prefecture: 長崎県
      prefecture_slug: nagasaki
      slug: "422096"
      bank_url: https://tsushima.example.invalid/list/
      subsidies:
        - name: 対馬市空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://tsushima.example.invalid/sub
          summary: 改修費を補助
          amount_text: "上限50万円"
          checked_on: 2026-10-01
  - id: kumamoto-minamioguni
    name: 南小国町空き家バンク
    operator: 南小国町
    operator_kind: municipality
    operator_evidence:
      quote: "南小国町役場"
      url: https://minamioguni.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://minamioguni.example.invalid/
    pages:
      - url: https://minamioguni.example.invalid/list/
        kind: listing_index
    municipality:
      code: "434230"
      name: 南小国町
      prefecture: 熊本県
      prefecture_slug: kumamoto
      slug: "434230"
      bank_url: https://minamioguni.example.invalid/list/
      subsidies:
        - name: 南小国町空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://minamioguni.example.invalid/sub
          summary: 改修費を補助
          amount_text: "上限80万円"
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
        last_seen_at="2026-12-20T00:00:00+00:00",
        **kw,
    )
    return ls.model_dump(mode="json")


def _valid_dist_paths(dist: Path) -> set[str]:
    valid: set[str] = set()
    for f in dist.rglob("*"):
        if not f.is_file():
            continue
        rel = f.relative_to(dist).as_posix()
        valid.add("/" + rel)
        if rel == "index.html":
            valid.add("/")
        elif rel.endswith("/index.html"):
            valid.add("/" + rel[: -len("index.html")])
    return valid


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
    (tmp_path / "data" / "sources" / "all.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()

    records: dict[str, list[dict[str, Any]]] = {
        "nagano-tomi": [
            _listing(
                "nagano-tomi",
                "202193",
                "101",
                deal_type="sale",
                title="東御市の木造住宅",
                summary="東御市の掲載中物件。",
                price=_fv(3_000_000, "300万円"),
            )
        ],
        "tottori-kurayoshi": [
            _listing(
                "tottori-kurayoshi",
                "312037",
                "C1",
                deal_type="sale",
                title="倉吉市の住宅",
                summary="倉吉市の物件。",
                price=_fv(2_500_000, "250万円"),
            )
        ],
        "shimane-ohnan": [
            _listing(
                "shimane-ohnan",
                "324493",
                "O1",
                deal_type="sale",
                title="邑南町の住宅",
                summary="邑南町の物件。",
            )
        ],
        "shimane-yoshika": [
            _listing(
                "shimane-yoshika",
                "325058",
                "Y1",
                deal_type="sale",
                title="吉賀町の住宅",
                summary="吉賀町の物件。",
                price=_fv(1_800_000, "180万円"),
            )
        ],
        "kochi-geisei": [
            _listing(
                "kochi-geisei",
                "393070",
                "G1",
                deal_type="sale",
                title="芸西村の住宅",
                summary="芸西村の物件。",
                price=_fv(2_200_000, "220万円"),
            )
        ],
        "nagasaki-tsushima": [
            _listing(
                "nagasaki-tsushima",
                "422096",
                "TS1",
                deal_type="sale",
                title="対馬市の住宅",
                summary="対馬市の物件。",
                price=_fv(3_000_000, "300万円"),
            )
        ],
        "kumamoto-minamioguni": [
            _listing(
                "kumamoto-minamioguni",
                "434230",
                "M1",
                deal_type="sale",
                title="南小国町の住宅",
                summary="南小国町の物件。",
                price=_fv(3_900_000, "390万円"),
            )
        ],
    }
    for sid, rows in records.items():
        (tmp_path / "data" / "records" / f"{sid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )

    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_404_recovery_hub_structure_subtraction_and_trust(ws: Workspace) -> None:
    """404.html の定型文削減・主要復帰リンク・中立表現・信頼シグナル・非広告を検証する。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    html = (dist / "404.html").read_text(encoding="utf-8")

    # 軽量かつ noindex・非広告
    assert len(html.encode("utf-8")) < 50_000
    assert '<meta name="robots" content="noindex' in html
    assert "adsbygoogle.js" not in html
    assert "data-ad-notice" not in html
    assert "/go/" not in html

    # 信頼シグナル維持
    assert "data-sitemill-trust" in html
    assert "空き家アトラス 運営" in html

    main_m = MAIN_RE.search(html)
    assert main_m is not None
    main_html = main_m.group(1)

    # 定型文・冗長案内を削除している
    for old_phrase in (
        "お探しのページは移動または削除された可能性があります",
        "URL をご確認ください",
        "トップページ</a>から探す",
        "運営者情報</a>を見る",
    ):
        assert old_phrase not in main_html, old_phrase

    # 既存CSSクラスのみで完結し、外部スクリプトなし
    assert "<style" not in main_html
    assert not re.search(r"<script\b[^>]*\bsrc=", main_html, re.I)

    # JS無効時でも静的リンクがそのまま見える
    assert re.search(r'<ul[^>]*data-recovery-tools(?![^>]*\bhidden\b)', main_html)
    assert re.search(r'<ul[^>]*data-opportunity-nav(?![^>]*\bhidden\b)', main_html)

    # 主要機能ハブ直結リンク
    for required_href in (
        "/data/",
        "/simulation/",
        "/land-tax/",
        "/owners/",
        "/#search",
        "/#pref-title",
    ):
        assert f'href="{required_href}"' in main_html, required_href

    # 注目自治体の名称とURLの完全一致（入れ違い再発防止）
    for pref, name, url in EXPECTED_OPP_LINKS:
        pattern = re.compile(
            rf'href="{re.escape(url)}"[^>]*>\s*{re.escape(pref)}\s+{re.escape(name)}'
        )
        assert pattern.search(main_html), f"404.html に {pref} {name} -> {url} が無い"

    # 押し売り表現を含めない
    for pushy in ("今すぐ無料", "無料査定", "お得に売却", "期間限定"):
        assert pushy not in main_html, pushy

    # 全内部リンクが実在ファイルへ末尾スラッシュ統一で解決される
    valid = _valid_dist_paths(dist)
    for raw in HREF_RE.findall(html):
        if raw.startswith(("http://", "https://", "#", "mailto:", "tel:", "javascript:")):
            continue
        path = urlsplit(raw).path
        if not path:
            continue
        assert path in valid, f"404.html に実在しない内部リンク: {raw}"

    assert ad_check.check(dist)[0] == []
    assert publish_check.check(ws, dist)[0] == []


def test_404_opportunity_links_match_real_repository_sources() -> None:
    """templates/404.html の注目自治体URL・名称が実リポジトリの sources/*.yaml と完全一致する。"""
    tmpl = (REPO / "templates" / "404.html").read_text(encoding="utf-8")
    real_munis: dict[str, tuple[str, str, str]] = {}
    for yf in sorted((REPO / "data" / "sources").glob("*.yaml")):
        data = yaml.safe_load(yf.read_text(encoding="utf-8")) or {}
        for src in data.get("sources") or []:
            m = src.get("municipality")
            if not isinstance(m, dict):
                continue
            pref_slug = str(m.get("prefecture_slug") or "")
            slug = str(m.get("slug") or "")
            if not pref_slug or not slug:
                continue
            url = f"/{pref_slug}/{slug}/"
            real_munis[url] = (
                str(m.get("prefecture") or ""),
                str(m.get("name") or ""),
                str(m.get("code") or ""),
            )

    matches = re.findall(
        r'"pref":\s*"([^"]+)",\s*"name":\s*"([^"]+)",\s*"code":\s*"([^"]+)",\s*"url":\s*"([^"]+)"',
        tmpl,
    )
    assert len(matches) == len(EXPECTED_OPP_LINKS)
    for pref, name, code, url in matches:
        assert url in real_munis, f"実データに存在しない自治体 URL: {url}"
        assert real_munis[url] == (pref, name, code), (
            f"自治体情報の不一致: {url} expected={real_munis[url]} actual={(pref, name, code)}"
        )


def test_404_renders_safely_without_simulation_hub(ws: Workspace) -> None:
    """has_simulation_hub 未定義・False でも例外なく描画し、/simulation/ を非表示にする。"""
    now = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
    builder = SiteBuilder(ws, service, now=now)
    for ctx_extra in ({}, {"has_simulation_hub": False}):
        page = Page(
            meta=PageMeta(
                title="ページが見つかりません",
                description="404",
                path="404.html",
                noindex=True,
            ),
            template="404.html",
            context={
                "chart_css": "",
                "ga4_id": None,
                "adsense_client_id": None,
                **ctx_extra,
            },
            trust=TrustSignals(
                updated_at=now,
                operator=pages.operator_info(ws),
                sources=[],
            ),
        )
        html = builder.render_page(page)
        main_m = MAIN_RE.search(html)
        assert main_m is not None
        main_html = main_m.group(1)
        assert 'href="/simulation/"' not in main_html
        for href in ("/data/", "/land-tax/", "/owners/", "/#search"):
            assert f'href="{href}"' in main_html
