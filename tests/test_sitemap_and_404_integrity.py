"""sitemap.xml・内部リンク・終了物件・0件自治体の404整合検証テスト（EXP-20261231-01）。"""

from __future__ import annotations

import json
import re
import shutil
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from sitemill import commands
from sitemill.models import (
    FieldStatus,
    FieldValue,
    OperatorInfo,
    Page,
    PageMeta,
    SourceLink,
    TrustSignals,
)
from sitemill.settings import Workspace

from akiya_atlas import ad_check, publish_check
from akiya_atlas.pages import canonical_url_path, reconcile_pages_and_internal_links
from akiya_atlas.schema import STATUS_RETIRED, Listing, record_id_for
from akiya_atlas.service import service
from akiya_atlas.takedown import Takedown, TakedownList

REPO = Path(__file__).resolve().parents[1]
SM_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
HREF_RE = re.compile(r'href="([^"]+)"')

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
        - name: 奥州市移住支援補助
          kind: 移住
          scope: 空き家
          url: https://oshu.example.invalid/sub2
          summary: 移住支援
          amount_text: "上限50万円"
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
  - id: nagano-kiso
    name: 木曽町空き家バンク
    operator: 木曽町
    operator_kind: municipality
    operator_evidence:
      quote: "木曽町役場"
      url: https://kiso.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://kiso.example.invalid/
    pages:
      - url: https://kiso.example.invalid/list/
        kind: listing_index
    municipality:
      code: "204323"
      name: 木曽町
      prefecture: 長野県
      prefecture_slug: nagano
      slug: "204323"
      bank_url: https://kiso.example.invalid/list/
  - id: nagano-zero
    name: ゼロ市空き家バンク
    operator: ゼロ市
    operator_kind: municipality
    operator_evidence:
      quote: "ゼロ市役所"
      url: https://zero.example.invalid/
      checked_on: 2026-10-01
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
        - name: 北栄町空き家解体補助
          kind: 解体
          scope: 空き家
          url: https://hokuei.example.invalid/sub2
          summary: 解体費を補助
          amount_text: "上限50万円"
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
  - id: kochi-ochi
    name: 越知町空き家バンク
    operator: 越知町
    operator_kind: municipality
    operator_evidence:
      quote: "越知町役場"
      url: https://ochi.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://ochi.example.invalid/
    pages:
      - url: https://ochi.example.invalid/list/
        kind: listing_index
    municipality:
      code: "394033"
      name: 越知町
      prefecture: 高知県
      prefecture_slug: kochi
      slug: "394033"
      bank_url: https://ochi.example.invalid/list/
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
  - id: tokyo-akiruno
    name: あきる野市空き家バンク
    operator: あきる野市
    operator_kind: municipality
    operator_evidence:
      quote: "あきる野市役所"
      url: https://akiruno.example.invalid/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://akiruno.example.invalid/
    municipality:
      code: "132284"
      name: あきる野市
      prefecture: 東京都
      prefecture_slug: tokyo
      slug: "132284"
      bank_url: https://akiruno.example.invalid/akiya/
      bank_status: info
      subsidies:
        - name: あきる野市空き家改修補助
          kind: 改修
          scope: 空き家
          url: https://akiruno.example.invalid/sub
          summary: 改修費を補助
          amount_text: "上限50万円"
          checked_on: 2026-10-01
  - id: tokyo-ome
    name: 青梅市空き家バンク
    operator: 青梅市
    operator_kind: municipality
    operator_evidence:
      quote: "青梅市役所"
      url: https://ome.example.invalid/
      checked_on: 2026-10-01
    policy: link_only
    official_url: https://ome.example.invalid/
    municipality:
      code: "132055"
      name: 青梅市
      prefecture: 東京都
      prefecture_slug: tokyo
      slug: "132055"
      bank_url: https://ome.example.invalid/akiya/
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
                address=_fv("東御市原口", "東御市原口"),
                price=_fv(3_000_000, "300万円"),
                built_year=_fv(1980, "1980年"),
                floor_area_m2=_fv(95.0, "95㎡"),
            ),
            _listing(
                "nagano-tomi",
                "202193",
                "102",
                deal_type="sale",
                title="東御市の成約済み古民家",
                summary="成約済みのため非公開にすべき要約",
                address=_fv("東御市秘匿地区", "東御市秘匿地区"),
                price=_fv(8_880_000, "888万円"),
                status_text=_fv("成約済", "成約済"),
            ),
            _listing(
                "nagano-tomi",
                "202193",
                "103",
                deal_type="sale",
                title="東御市の商談中住宅",
                summary="商談中のため非公開にすべき要約",
                address=_fv("東御市商談地区", "東御市商談地区"),
                price=_fv(4_440_000, "444万円"),
                status_text=_fv("商談中", "商談中"),
            ),
            _listing(
                "nagano-tomi",
                "202193",
                "104",
                deal_type="sale",
                title="取り下げ対象の物件",
                summary="取り下げ依頼により非出力。",
                address=_fv("東御市取下地区", "東御市取下地区"),
                price=_fv(5_000_000, "500万円"),
            ),
        ],
        "nagano-kiso": [
            _listing(
                "nagano-kiso",
                "204323",
                "K1",
                deal_type="sale",
                title="木曽町の住宅1",
                summary="木曽町の物件1。",
                price=_fv(2_000_000, "200万円"),
            ),
            _listing(
                "nagano-kiso",
                "204323",
                "K2",
                deal_type="sale",
                title="木曽町の住宅2",
                summary="木曽町の物件2。",
                price=_fv(3_500_000, "350万円"),
            ),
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
            ),
        ],
        "shimane-ohnan": [
            _listing(
                "shimane-ohnan",
                "324493",
                "O1",
                deal_type="sale",
                title="邑南町の住宅",
                summary="邑南町の物件。",
            ),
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
            ),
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
            ),
        ],
        "kochi-ochi": [
            _listing(
                "kochi-ochi",
                "394033",
                "OC1",
                deal_type="sale",
                title="越知町の住宅1",
                summary="越知町の物件1。",
                price=_fv(1_500_000, "150万円"),
            ),
            _listing(
                "kochi-ochi",
                "394033",
                "OC2",
                deal_type="sale",
                title="越知町の住宅2",
                summary="越知町の物件2。",
                price=_fv(2_800_000, "280万円"),
            ),
        ],
        "nagasaki-tsushima": [
            _listing(
                "nagasaki-tsushima",
                "422096",
                "TS1",
                deal_type="sale",
                title="対馬市の住宅1",
                summary="対馬市の物件1。",
                price=_fv(3_000_000, "300万円"),
            ),
            _listing(
                "nagasaki-tsushima",
                "422096",
                "TS2",
                deal_type="sale",
                title="対馬市の住宅2",
                summary="対馬市の物件2。",
                price=_fv(4_200_000, "420万円"),
            ),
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
            ),
        ],
        "tokyo-ome": [
            _listing(
                "tokyo-ome",
                "132055",
                "R9",
                deal_type="sale",
                title="青梅市の退役物件",
                summary="公開してはならない退役要約",
                address=_fv("青梅市秘匿町", "青梅市秘匿町"),
                price=_fv(9_990_000, "999万円"),
                status=STATUS_RETIRED,
            ),
        ],
    }
    for sid, rows in records.items():
        (tmp_path / "data" / "records" / f"{sid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )

    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    TakedownList(
        items=[
            Takedown(
                issue=42,
                url="https://akiya-atlas.com/nagano/202193-tomi/104/",
                path="/nagano/202193-tomi/104/",
                received_at="2026-12-20T00:00:00Z",
            )
        ]
    ).save(w)
    return w


def test_sitemap_urls_all_exist_and_canonical(ws: Workspace) -> None:
    """sitemap.xml の全URLが実在・末尾スラッシュ統一・noindex外・opportunity優先収録であること。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    base_url = ws.site.base_url
    valid = _valid_dist_paths(dist)

    tree = ET.parse(dist / "sitemap.xml")
    entries: list[tuple[str, float]] = []
    for url_el in tree.findall(".//sm:url", SM_NS):
        loc = url_el.findtext("sm:loc", default="", namespaces=SM_NS)
        prio = float(url_el.findtext("sm:priority", default="0", namespaces=SM_NS))
        entries.append((loc, prio))

    locs = [loc for loc, _ in entries]
    assert len(locs) == len(set(locs)), "sitemap.xml に重複 URL がある"

    by_path: dict[str, float] = {}
    for loc, prio in entries:
        assert loc.startswith(base_url), loc
        path = loc[len(base_url) :]
        assert path == "/" or path.endswith("/"), f"末尾スラッシュ欠落: {path}"
        assert path in valid, f"sitemap に実ファイル無し URL がある: {path}"
        rel = "index.html" if path == "/" else f"{path.strip('/')}/index.html"
        html = (dist / rel).read_text(encoding="utf-8")
        assert '<meta name="robots" content="noindex' not in html, path
        by_path[path] = prio

    for excluded in (
        "/404.html",
        "/nagano/202193-tomi/102/",
        "/nagano/202193-tomi/103/",
        "/nagano/202193-tomi/104/",
        "/nagano/209991-zero/",
        "/tokyo/132055/r9/",
    ):
        assert excluded not in by_path, f"除外すべき URL が sitemap にある: {excluded}"

    opportunity_paths = (
        "/iwate/032158/",
        "/nagano/202193-tomi/",
        "/nagano/204323/",
        "/tottori/312037/",
        "/tottori/313726/",
        "/shimane/324493/",
        "/shimane/325058/",
        "/kochi/393070/",
        "/kochi/394033/",
        "/nagasaki/422096/",
        "/kumamoto/434230/",
    )
    for opp in opportunity_paths:
        assert opp in by_path, f"opportunity URL が sitemap に無い: {opp}"
        assert by_path[opp] == 0.9, f"opportunity priority が 0.9 ではない: {opp}={by_path[opp]}"


def test_all_generated_html_internal_links_resolve_without_404(ws: Workspace) -> None:
    """全生成 HTML の内部リンクと検索索引 URL が例外ゼロで実ファイルに解決され、<1MB であること。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    base_url = ws.site.base_url
    valid = _valid_dist_paths(dist)

    broken: list[tuple[str, str]] = []
    no_slash: list[tuple[str, str]] = []
    for html_file in sorted(dist.rglob("*.html")):
        size = html_file.stat().st_size
        rel = "/" + html_file.relative_to(dist).as_posix()
        assert size < 1_000_000, f"軽量SSR上限超過: {rel} ({size} bytes)"
        text = html_file.read_text(encoding="utf-8")
        for raw in HREF_RE.findall(text):
            if raw.startswith(("http://", "https://")):
                if raw.startswith(base_url):
                    raw = raw[len(base_url) :] or "/"
                else:
                    continue
            if raw.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            path = urlsplit(raw).path
            if not path:
                continue
            if path in valid:
                continue
            if (path + "/") in valid:
                no_slash.append((rel, raw))
            else:
                broken.append((rel, raw))

    assert broken == [], f"壊れた内部リンク: {broken[:10]}"
    assert no_slash == [], f"末尾スラッシュ欠落リンク: {no_slash[:10]}"

    for jf in sorted((dist / "search").glob("*.json")):
        if jf.name == "index.json":
            continue
        rows = json.loads(jf.read_text(encoding="utf-8"))
        for row in rows:
            assert row["url"] in valid, f"search JSON に壊れた URL: {jf.name} -> {row['url']}"


def test_closed_and_retired_listings_output_noindex_ended_page_without_404(ws: Workspace) -> None:
    """成約済・商談中・退役物件は 200+noindex 終了案内を残し、取り下げ物件は非出力とする。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")
    nagano_json = (dist / "search/nagano.json").read_text(encoding="utf-8")
    muni_html = (dist / "nagano/202193-tomi/index.html").read_text(encoding="utf-8")

    # 市町村ページ一覧には現行物件のみ表示し、成約済・商談中・取り下げは載せない
    assert "東御市の木造住宅" in muni_html
    for hidden_title in ("東御市の成約済み古民家", "東御市の商談中住宅", "取り下げ対象の物件"):
        assert hidden_title not in muni_html

    # 成約済 (102)・商談中 (103)・退役 (r9) は HTML が実在し noindex 終了案内＋非公開保護
    cases = [
        (
            "nagano/202193-tomi/102/index.html",
            (
                "888万円",
                "東御市秘匿地区",
                "東御市の成約済み古民家",
                "成約済みのため非公開にすべき要約",
            ),
        ),
        (
            "nagano/202193-tomi/103/index.html",
            (
                "444万円",
                "東御市商談地区",
                "東御市の商談中住宅",
                "商談中のため非公開にすべき要約",
            ),
        ),
        (
            "tokyo/132055/r9/index.html",
            (
                "999万円",
                "青梅市秘匿町",
                "青梅市の退役物件",
                "公開してはならない退役要約",
            ),
        ),
    ]
    for rel, secrets in cases:
        page = dist / rel
        assert page.is_file(), f"終了案内ページが未出力: {rel}"
        html = page.read_text(encoding="utf-8")
        assert '<meta name="robots" content="noindex' in html, rel
        assert "この物件の掲載は終了しました" in html, rel
        assert "adsbygoogle.js" not in html, rel
        for secret in secrets:
            assert secret not in html, f"非公開情報が漏洩: {rel} -> {secret}"
        url_path = canonical_url_path(rel)
        assert f"{ws.site.base_url}{url_path}" not in sitemap
        assert url_path not in nagano_json

    # 取り下げ物件 (104) は HTML 未生成・sitemap / search / 内部リンクに存在しない
    assert not (dist / "nagano/202193-tomi/104/index.html").exists()
    assert "/nagano/202193-tomi/104/" not in sitemap
    assert "/nagano/202193-tomi/104/" not in nagano_json
    for html_file in dist.rglob("*.html"):
        assert "/nagano/202193-tomi/104/" not in html_file.read_text(encoding="utf-8")


def test_zero_listing_muni_and_zero_subsidy_pref_produce_no_broken_links(
    ws: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0件巡回自治体と補助0件県でも /land-tax/ や sitemap に壊れたリンク・Soft 404 を生まない。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")

    # 0件巡回自治体（ゼロ市）は HTML 実在・noindex・sitemap 外
    zero_html = (dist / "nagano/209991-zero/index.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex' in zero_html
    assert "/nagano/209991-zero/" not in sitemap

    # 補助0件県（佐賀県）専用 WS で /owners/saga/ 未生成時の /land-tax/ フォールバックを検証
    saga_root = tmp_path / "saga_only"
    saga_root.mkdir()
    shutil.copy(REPO / "site.toml", saga_root / "site.toml")
    shutil.copytree(REPO / "templates", saga_root / "templates")
    shutil.copytree(REPO / "static", saga_root / "static")
    (saga_root / "data" / "sources").mkdir(parents=True)
    (saga_root / "data" / "records").mkdir()
    (saga_root / "data" / "sources" / "saga.yaml").write_text(
        """
sources:
  - id: saga-nosub
    name: 補助ゼロ市空き家バンク
    operator: 補助ゼロ市
    operator_kind: municipality
    operator_evidence:
      quote: "補助ゼロ市役所"
      url: https://nosub.example.invalid/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://nosub.example.invalid/
    pages:
      - url: https://nosub.example.invalid/list/
        kind: listing_index
    municipality:
      code: "412015"
      name: 補助ゼロ市
      prefecture: 佐賀県
      prefecture_slug: saga
      slug: "412015"
      bank_url: https://nosub.example.invalid/list/
""",
        encoding="utf-8",
    )
    (saga_root / "data" / "records" / "saga-nosub.jsonl").write_text(
        json.dumps(
            _listing(
                "saga-nosub",
                "412015",
                "S1",
                deal_type="sale",
                title="補助ゼロ市の住宅",
                summary="補助ゼロ市の物件。",
                price=_fv(1_200_000, "120万円"),
            ),
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ADSENSE_CLIENT_ID", "ca-pub-1234567890123456")
    saga_ws = Workspace.open(saga_root)
    saga_ws.ensure_dirs()
    commands.cmd_build(commands.Runtime(ws=saga_ws, service=service))
    saga_dist = saga_ws.dist_dir
    assert not (saga_dist / "owners/saga/index.html").exists()
    land_tax_html = (saga_dist / "land-tax/index.html").read_text(encoding="utf-8")
    assert 'href="/owners/saga/"' not in land_tax_html
    assert '"owners_pref_url": "/owners/saga/"' not in land_tax_html
    assert '"slug": "saga"' in land_tax_html
    assert '"owners_pref_url": "/owners/"' in land_tax_html


def test_reconcile_pages_and_internal_links_filters_missing_targets_and_normalizes_slashes() -> (
    None
):
    """reconcile_pages_and_internal_links が欠損URL除去・正規化・フォールバックを行う。"""
    now = datetime(2026, 12, 31, 0, 0, tzinfo=UTC)
    op = OperatorInfo(
        name="運営", contact="https://example.invalid/", url="https://example.invalid/"
    )

    def _mk(
        path: str,
        template: str,
        context: dict[str, Any],
        *,
        sources: list[SourceLink] | None = None,
    ) -> Page:
        return Page(
            meta=PageMeta(title="t", path=path, noindex=(path == "404.html")),
            template=template,
            context=context,
            trust=TrustSignals(
                updated_at=now, sources=sources or [], operator=op, generated_at=now
            ),
        )

    pages = [
        _mk(
            "index.html",
            "index.html",
            {
                "prefectures": [
                    {"slug": "nagano", "url": "/nagano"},
                    {"slug": "gone", "url": "/gone/"},
                ]
            },
        ),
        _mk(
            "nagano/index.html",
            "prefecture.html",
            {
                "municipalities": [
                    {"url": "/nagano/1"},
                    {"url": "/nagano/missing/"},
                ]
            },
        ),
        _mk(
            "owners/index.html",
            "owners.html",
            {"prefectures": [{"slug": "nagano"}, {"slug": "saga"}]},
        ),
        _mk(
            "owners/nagano/index.html",
            "owners_pref.html",
            {
                "subsidies": [
                    {"muni_url": "/nagano/1"},
                    {"muni_url": "/nagano/missing/"},
                ]
            },
        ),
        _mk(
            "data/index.html",
            "data.html",
            {"prefectures": [{"slug": "nagano"}, {"slug": "gone"}]},
        ),
        _mk(
            "data/nagano/index.html",
            "data_pref.html",
            {
                "sources": [
                    {
                        "municipality_url": "/nagano/1",
                        "simulation_url": "/nagano/1/simulation/",
                    }
                ]
            },
        ),
        _mk(
            "nagano/1/index.html",
            "municipality.html",
            {
                "has_simulation_hub": True,
                "owners_url": "/owners/missing/",
                "listings": [{"url": "/nagano/1/a"}, {"url": "/nagano/1/gone/"}],
                "pref_peers": [{"url": "/nagano/1", "sim_url": "/nagano/1/simulation/"}],
                "muni_row": {"url": "/nagano/1"},
            },
            sources=[
                SourceLink(label="内部実在", url="/data/nagano"),
                SourceLink(label="内部欠損", url="/data/missing/"),
                SourceLink(label="外部", url="https://example.lg.jp/"),
            ],
        ),
        _mk(
            "nagano/1/a/index.html",
            "listing.html",
            {
                "peer_listings": [{"url": "/nagano/1/a"}, {"url": "/nagano/1/gone/"}],
                "listing_insights": {
                    "sim_url": "/nagano/1/simulation/",
                    "land_tax_url": "/land-tax?pref=nagano#tax-sim",
                },
            },
        ),
        _mk(
            "land-tax/index.html",
            "land_tax.html",
            {
                "pref_benchmarks": [
                    {"slug": "nagano", "owners_pref_url": "/owners/nagano"},
                    {"slug": "saga", "owners_pref_url": "/owners/saga/"},
                ],
                "pref_benchmarks_json": "[]",
            },
        ),
        _mk("404.html", "404.html", {}),
        # 重複パスは先勝ちで除外
        _mk("/nagano/1/index.html", "municipality.html", {"owners_url": "/owners/nagano/"}),
    ]

    result = reconcile_pages_and_internal_links(pages)
    assert len(result) == 10
    by_path = {p.meta.path: p for p in result}

    assert by_path["index.html"].context["prefectures"] == [{"slug": "nagano", "url": "/nagano/"}]
    assert by_path["nagano/index.html"].context["municipalities"] == [{"url": "/nagano/1/"}]
    assert by_path["owners/index.html"].context["prefectures"] == [{"slug": "nagano"}]
    assert by_path["owners/nagano/index.html"].context["subsidies"] == [
        {"muni_url": "/nagano/1/"},
        {"muni_url": None},
    ]
    assert by_path["data/index.html"].context["prefectures"] == [{"slug": "nagano"}]
    assert by_path["data/nagano/index.html"].context["sources"] == [
        {"municipality_url": "/nagano/1/", "simulation_url": None}
    ]

    muni = by_path["nagano/1/index.html"]
    assert muni.context["has_simulation_hub"] is False
    assert muni.context["owners_url"] == "/owners/"
    assert muni.context["listings"] == [{"url": "/nagano/1/a/"}]
    assert muni.context["pref_peers"] == [{"url": "/nagano/1/", "sim_url": None}]
    assert muni.context["muni_row"] == {"url": "/nagano/1/"}
    assert [s.url for s in muni.trust.sources] == [
        "/data/nagano/",
        "/data/",
        "https://example.lg.jp/",
    ]

    listing = by_path["nagano/1/a/index.html"]
    assert listing.context["peer_listings"] == [{"url": "/nagano/1/a/"}]
    assert listing.context["listing_insights"] == {
        "sim_url": None,
        "land_tax_url": "/land-tax/?pref=nagano#tax-sim",
    }

    lt = by_path["land-tax/index.html"]
    assert lt.context["pref_benchmarks"] == [
        {"slug": "nagano", "owners_pref_url": "/owners/nagano/"},
        {"slug": "saga", "owners_pref_url": "/owners/"},
    ]
    assert json.loads(lt.context["pref_benchmarks_json"]) == lt.context["pref_benchmarks"]
    assert by_path["404.html"].meta.noindex is True


def test_quality_gates_pass(ws: Workspace) -> None:
    """ビルド成果物が ad_check および publish_check をエラー 0 件で通過する。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    assert ad_check.check(dist)[0] == []
    assert publish_check.check(ws, dist)[0] == []
