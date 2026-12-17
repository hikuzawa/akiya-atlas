"""市町村別「実在物件×補助金」実質負担額試算＆近隣比較ページのテスト（EXP-20261217-04）。"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from sitemill import commands
from sitemill.build.lastmod import fingerprint
from sitemill.models import FieldStatus, FieldValue
from sitemill.settings import Workspace

from akiya_atlas import ad_check, publish_check
from akiya_atlas.schema import Listing, record_id_for
from akiya_atlas.service import service
from akiya_atlas.simulation import parse_subsidy_cap_yen

REPO = Path(__file__).resolve().parents[1]

SOURCES_YAML = """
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
        - name: 空き家バンク物件家財処分費助成事業
          kind: 家財
          scope: 空き家
          url: https://www.city.kurayoshi.lg.jp/akiya/sub1
          summary: 家財処分費を助成
          amount_text: "1戸あたり20万円"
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
        - name: 北栄町空き家利活用流通促進事業補助金（改修）
          kind: 改修
          scope: 空き家
          url: https://www.e-hokuei.net/sub/renovation
          summary: 改修経費の1/2を補助
          amount_text: "空き家の改修に要した経費の1/2で上限90万円"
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
  - id: tottori-yonago
    name: 米子市空き家バンク
    operator: 米子市
    operator_kind: municipality
    operator_evidence:
      quote: "米子市役所"
      url: https://www.city.yonago.lg.jp/akiya/
      checked_on: 2026-10-01
    policy: crawl
    official_url: https://www.city.yonago.lg.jp/
    pages:
      - url: https://www.city.yonago.lg.jp/akiya/list/
        kind: listing_index
    municipality:
      code: "312029"
      name: 米子市
      prefecture: 鳥取県
      prefecture_slug: tottori
      slug: "312029"
      bank_url: https://www.city.yonago.lg.jp/akiya/list/
"""


def _fv(value, quote, status=FieldStatus.parsed):  # noqa: ANN001, ANN202
    return FieldValue(value=value, quote=quote, status=status)


def _listing(source_id: str, code: str, no: str, **kw) -> dict:  # noqa: ANN003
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
    (tmp_path / "data" / "sources" / "tottori.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()
    k_rows = [
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K1",
            deal_type="sale",
            title="倉吉の古民家",
            price=_fv(2_000_000, "200万円"),
            built_year=_fv(1978, "昭和53年"),
            floor_area_m2=_fv(95.0, "95㎡"),
        ),
        _listing(
            "tottori-kurayoshi",
            "312037",
            "K2",
            deal_type="sale",
            title="倉吉の木造住宅",
            price=_fv(4_500_000, "450万円"),
        ),
    ]
    t_rows = [
        _listing(
            "tottori-tottori",
            "312011",
            "T1",
            deal_type="sale",
            title="鳥取市の住宅1",
            price=_fv(1_500_000, "150万円"),
        ),
        _listing(
            "tottori-tottori",
            "312011",
            "T2",
            deal_type="sale",
            title="鳥取市の住宅2",
            price=_fv(3_200_000, "320万円"),
        ),
    ]
    # 米子市は価格確定物件が1件かつ補助金なしのため対象外（既存件数・境界条件の確認）
    y_rows = [
        _listing(
            "tottori-yonago",
            "312029",
            "Y1",
            deal_type="sale",
            title="米子市の住宅1",
            price=_fv(3_000_000, "300万円"),
        ),
    ]
    (tmp_path / "data" / "records" / "tottori-kurayoshi.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in k_rows) + "\n", encoding="utf-8"
    )
    (tmp_path / "data" / "records" / "tottori-tottori.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in t_rows) + "\n", encoding="utf-8"
    )
    (tmp_path / "data" / "records" / "tottori-yonago.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in y_rows) + "\n", encoding="utf-8"
    )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_parse_subsidy_cap_yen_deterministic_cases() -> None:
    assert parse_subsidy_cap_yen("上限50万円") == 500_000
    assert (
        parse_subsidy_cap_yen("工事・設計・監理に要する経費の80%以内、かつ100万円限度")
        == 1_000_000
    )
    assert (
        parse_subsidy_cap_yen(
            "補助対象経費限度額4,254,000円、補助金の上限額978,000円、補助金の額は補助対象経費の23%"
        )
        == 978_000
    )
    assert (
        parse_subsidy_cap_yen("改修工事費用の2分の1の額(1,000円未満切り捨て)で、上限は20万円")
        == 200_000
    )
    assert parse_subsidy_cap_yen("1戸あたり20万円") == 200_000
    assert parse_subsidy_cap_yen("借入金額の500万円以内 年利2パーセント以内 3年以内") is None
    assert parse_subsidy_cap_yen("無料") is None
    assert parse_subsidy_cap_yen("対象経費の2分の1かつ上限額以内") is None
    assert parse_subsidy_cap_yen(None) is None


def test_simulation_pages_generation_links_seo_and_constraints(ws: Workspace) -> None:
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir

    # 対象条件を満たす3自治体（倉吉市・北栄町・鳥取市）＋ハブ /simulation/ が生成され、
    # 米子市は対象外として生成されない
    assert (dist / "tottori/312037/simulation/index.html").is_file()
    assert (dist / "tottori/313726/simulation/index.html").is_file()
    assert (dist / "tottori/312011/simulation/index.html").is_file()
    assert not (dist / "tottori/312029/simulation/index.html").exists()
    assert (dist / "simulation/index.html").is_file()

    # sitemap.xml に新設URLが含まれる
    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")
    for path in (
        "/tottori/312037/simulation/",
        "/tottori/313726/simulation/",
        "/tottori/312011/simulation/",
        "/simulation/",
    ):
        assert f"{ws.site.base_url}{path}" in sitemap

    # 1. 物件価格＋補助上限の両方を持つ自治体（倉吉市）
    kurayoshi = (dist / "tottori/312037/simulation/index.html").read_text(encoding="utf-8")
    assert (dist / "tottori/312037/simulation/index.html").stat().st_size < 1_048_576
    assert "倉吉市の空き家 実質負担額試算（物件2件・補助上限最大20万円）" in kurayoshi
    assert "200万円〜450万円" in kurayoshi
    assert 'id="sim-listing"' in kurayoshi
    assert 'id="sim-reno"' in kurayoshi and 'value="0"' in kurayoshi
    assert 'id="sim-subsidy"' in kurayoshi
    assert "1戸あたり20万円" in kurayoshi
    assert "実質自己負担額の目安" in kurayoshi and "180万円" in kurayoshi  # 200万 - 20万
    assert 'href="/tottori/313726/simulation/"' in kurayoshi  # 近隣自治体横断リンク
    assert 'href="/tottori/312011/simulation/"' in kurayoshi
    assert 'href="https://www.city.kurayoshi.lg.jp/akiya/list/"' in kurayoshi
    assert "data-sitemill-trust" in kurayoshi
    assert "data-sitemill-volatile" in kurayoshi
    assert "<img" not in kurayoshi
    assert "/go/" not in kurayoshi and "data-ad-notice" not in kurayoshi
    assert "空き家バンクとは" not in kurayoshi

    # 日付が変わっても lastmod fingerprint が揺れないこと
    later = re.sub(r"20\d\d年\d{1,2}月\d{1,2}日[^<]*", "2030年1月1日", kurayoshi)
    later = re.sub(r"20\d\d-\d\d-\d\d", "2030-01-01", later)
    assert fingerprint(later) == fingerprint(kurayoshi)

    # 2. link_only で補助金のみ保有する自治体（北栄町）
    hokuei = (dist / "tottori/313726/simulation/index.html").read_text(encoding="utf-8")
    assert "北栄町の空き家補助金・実質負担額試算（上限最大90万円・鳥取県）" in hokuei
    assert "物件価格は未収録です" in hokuei
    assert "仮の物件価格（任意入力・初期値 0万円）" in hokuei
    assert "空き家の改修に要した経費の1/2で上限90万円" in hokuei
    assert 'href="/tottori/312037/simulation/"' in hokuei

    # 3. 物件価格のみで補助上限がない自治体（鳥取市）— 推測補完せず「公式要確認／未収録」表示
    tottori = (dist / "tottori/312011/simulation/index.html").read_text(encoding="utf-8")
    assert "公式要確認／未収録" in tottori
    assert "補助金額未収録（公式要確認）" in tottori

    # 4. 孤立防止リンク（/simulation/ および /data/<pref>/）
    hub = (dist / "simulation/index.html").read_text(encoding="utf-8")
    assert 'href="/tottori/312037/simulation/"' in hub
    assert 'href="/tottori/313726/simulation/"' in hub
    data_pref = (dist / "data/tottori/index.html").read_text(encoding="utf-8")
    assert 'href="/tottori/312037/simulation/"' in data_pref
    assert 'href="/simulation/"' in data_pref  # フッター導線

    # 5. ad-check / publish-check が通過すること（link_only に simulation があっても誤検知しない）
    assert ad_check.check(dist)[0] == []
    assert publish_check.check(ws, dist)[0] == []


def test_takedown_excludes_simulation_page_and_passes_publish_check(ws: Workspace) -> None:
    (ws.root / "data" / "reference").mkdir(parents=True, exist_ok=True)
    (ws.root / "data" / "reference" / "takedowns.json").write_text(
        json.dumps(
            {
                "takedowns": [
                    {
                        "issue": 12,
                        "url": "https://akiya-atlas.com/tottori/312037/",
                        "path": "/tottori/312037/",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    dist = ws.dist_dir
    assert not (dist / "tottori/312037/simulation/index.html").exists()
    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")
    assert "/tottori/312037/simulation/" not in sitemap
    assert publish_check.check(ws, dist)[0] == []
