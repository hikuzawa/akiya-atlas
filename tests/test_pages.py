"""サンプルデータから全ページを生成し、信頼シグナル・検索索引・写真なしの方針を確かめる。"""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sitemill import commands
from sitemill.models import FieldStatus, FieldValue
from sitemill.settings import Workspace

from akiya_atlas import affiliates
from akiya_atlas.data import Dataset
from akiya_atlas.pages import price_band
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
    external_links:
      - label: アットホーム 空き家バンク（東御市）
        url: https://tomi-c20219.akiya-athome.jp/
        note: 民間プラットフォーム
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
        - name: 住宅耐震改修補助
          kind: 改修
          scope: 住宅一般
          url: https://www.city.tomi.nagano.jp/y
          summary: 耐震改修費の一部を補助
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
    shutil.copy(REPO / "site.toml", tmp_path / "site.toml")
    shutil.copytree(REPO / "templates", tmp_path / "templates")
    shutil.copytree(REPO / "static", tmp_path / "static")
    (tmp_path / "data" / "sources").mkdir(parents=True)
    (tmp_path / "data" / "sources" / "nagano.yaml").write_text(SOURCES_YAML, encoding="utf-8")
    (tmp_path / "data" / "records").mkdir()
    rows = [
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
            provenance={"fetched_at": "2026-09-10T01:02:03+00:00", "extractor": {"model": "m"}},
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
        _listing("nagano-saku", "202177", "293", deal_type="sale", price=_fv(2_500_000, "250万円")),
    ]
    (tmp_path / "data" / "records" / "nagano-tomi.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows[:3]) + "\n", encoding="utf-8"
    )
    (tmp_path / "data" / "records" / "nagano-saku.jsonl").write_text(
        json.dumps(rows[3], ensure_ascii=False) + "\n", encoding="utf-8"
    )
    w = Workspace.open(tmp_path)
    w.ensure_dirs()
    return w


def test_price_band() -> None:
    assert (
        price_band(Listing.model_validate(_listing("s", "1", "a", price=_fv(500_000, "50万円"))))
        == "100万円未満"
    )
    assert (
        price_band(Listing.model_validate(_listing("s", "1", "b", price=_fv(3_000_000, "300万円"))))
        == "300〜500万円"
    )
    assert (
        price_band(
            Listing.model_validate(_listing("s", "1", "c", price=_fv(20_000_000, "2000万円")))
        )
        == "1,000万円以上"
    )
    assert price_band(Listing.model_validate(_listing("s", "1", "d", deal_type="rent"))) == "賃貸"
    assert price_band(Listing.model_validate(_listing("s", "1", "e"))) == "価格記載なし・応相談"


def test_dataset_and_search_index(ws: Workspace) -> None:
    ds = Dataset.load(ws)
    assert [m.name for m in ds.municipalities] == ["東御市", "佐久市"]
    assert len(ds.listings) == 4
    tomi = ds.muni_by_source["nagano-tomi"]
    assert len(ds.listings_for(tomi, active_only=True)) == 2
    index = service.search_index(ws)
    # 索引は都道府県ごとに分かれている（入口・最近確認した分・県ごとのファイル）
    assert set(index) == {"index.json", "recent.json", "nagano.json"}
    assert index["index.json"]["total"] == 3  # stale は検索に出さない
    rows = index["nagano.json"]
    assert len(rows) == 3 and len(index["recent.json"]) == 3
    row = next(r for r in rows if r["no"] == "322")
    assert row["band"] == "1,000万円以上" and row["subsidy_renovation"] is True
    assert row["url"] == "/nagano/202193-tomi/322/"
    assert row["has_detail"] is True and row["floor_area_m2"] == 98.5  # 詳細ページあり
    pref = index["index.json"]["prefectures"][0]
    assert pref["slug"] == "nagano" and pref["count"] == 3
    assert {m["code"] for m in pref["municipalities"]} == {"202193", "202177"}


def test_build_generates_all_pages_with_trust_and_no_photos(ws: Workspace) -> None:
    rt = commands.Runtime(ws=ws, service=service)
    report = commands.cmd_build(rt)
    dist = ws.dist_dir
    expected = [
        "index.html",
        "nagano/index.html",
        "nagano/202193-tomi/index.html",
        "nagano/202193-tomi/322/index.html",
        "nagano/202193-tomi/8/index.html",
        "nagano/202177-saku/293/index.html",
        "owners/index.html",
        "go/kaitai-110/owners-consult/index.html",
        "go/kaitai-110/owners-flow-demolition/index.html",
        "about/index.html",
        "data/index.html",
        "data/nagano/index.html",
        "404.html",
        "search/index.json",
        "sitemap.xml",
        "robots.txt",
        "_redirects",
        "static/style.css",
        "static/search.js",
    ]
    for rel in expected:
        assert (dist / rel).is_file(), rel
    # 転送ページ 5 枚（公開中 3 案件）、長野県の所有者向けページ 1 枚、
    # 県ごとの出典一覧 1 枚を含む（ADR 0010・0012・0014）。5 枚目は北海道限定の案件の分で、
    # このデータには北海道が無いので掲載先のページは無いが、転送ページは案件ごとに作られる
    assert report.stages["build"]["pages"] == 19

    # 補助制度のある県には所有者向けページを作り、市町村ページの導線をそちらに向ける（ADR 0012）
    pref_owners = (dist / "owners/nagano/index.html").read_text(encoding="utf-8")
    assert "長野県で空き家をお持ちの方へ" in pref_owners and "空き家改修補助" in pref_owners
    assert "data-ad-notice" not in pref_owners  # その県の広告案件がまだ無いので表記も出さない
    muni_page = (dist / "nagano/202193-tomi/index.html").read_text(encoding="utf-8")
    assert 'href="/owners/nagano/"' in muni_page

    listing = (dist / "nagano/202193-tomi/322/index.html").read_text(encoding="utf-8")
    assert (
        "data-sitemill-trust" in listing
        and "1,000万円" in listing
        and "昭和45年" not in listing.split("原文:")[0]
    )
    assert "https://akiya.city.tomi.nagano.jp/2026/08/1000no277.html" in listing
    assert "<img" not in listing  # 写真は載せない
    assert "sm-embed-fallback" in listing  # 地図キーが無いので外部リンクにフォールバック
    assert "空き家アトラス 運営" in listing  # 運営者情報はフッターの信頼ブロックに出る
    assert "data-ad-notice" not in listing  # 物件ページには広告を置かない（ADR 0010）

    muni = (dist / "nagano/202193-tomi/index.html").read_text(encoding="utf-8")
    assert "掲載終了の可能性" in muni and "空き家改修補助" in muni
    assert "アットホーム 空き家バンク（東御市）" in muni and 'rel="noopener nofollow"' in muni

    owners = (dist / "owners/index.html").read_text(encoding="utf-8")
    # 契約済みの解体は広告リンク、未契約の査定・買取は「準備中」（ダミーリンクを置かない）
    assert "/go/kaitai-110/owners-consult/" in owners and "準備中" in owners
    assert "data-ad-notice" in owners and "px.a8.net" not in owners

    about = (dist / "about/index.html").read_text(encoding="utf-8")
    assert "プライバシーポリシー" in about and "docs.google.com/forms" in about
    # 地図キーが無い間は埋め込まないので、Google の Cookie と通信には触れない
    assert "本サイトは Cookie を使用していません" in about
    # 計測は Cloudflare の自動挿入。トークンが無くても使用している事実は開示する（ADR 0011）
    assert "Cloudflare Web Analytics を使用しています" in about
    assert "ページを開いただけでは Google への通信は発生しません" in about
    assert 'data-generated="sitemill.charts"' in owners

    # _redirects に出るのは公開中の案件の /go/ だけ。www / pages.dev → apex は Bulk Redirects で行う
    redirects = (dist / "_redirects").read_text(encoding="utf-8").strip().splitlines()
    assert redirects and all(r.startswith("/go/") and r.endswith(" 302") for r in redirects)
    assert {r.split()[0] for r in redirects} == {o.path for o in affiliates.active_offers()}
    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")
    assert f"{ws.site.base_url}/nagano/202193-tomi/322/" in sitemap  # 基準 URL は site.toml に従う


def test_a_listing_page_dates_its_source_by_the_last_read(ws: Workspace) -> None:
    """取得日時は、出どころのページを最後に読めた時刻（`last_seen_at`）で出す。

    抽出した時刻（provenance）で出すと、中身が変わらず抽出し直さない物件は、毎晩読めていても
    いつまでも抽出した日のまま出る。同じページに「更新 9/28」と「取得 9/10」が並んでいた
    （japan-open-today の鮮度の障害と同じ形。2026-09-28）。
    """
    path = ws.root / "data" / "records" / "nagano-tomi.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    for row in rows:
        if row["listing_no"] == "322":  # 抽出（provenance）は 09-10
            row["last_seen_at"] = "2026-09-27T21:30:00+00:00"  # 日本時間 09-28 に読めた
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    listing = (ws.dist_dir / "nagano/202193-tomi/322/index.html").read_text(encoding="utf-8")
    assert "取得日時: 2026年9月28日" in listing
    assert "2026年9月10日" not in listing


def test_extracted_subsidies_reach_the_page_and_do_not_shadow_hand_written_ones(
    ws: Workspace,
) -> None:
    """全国収集で取り込んだ制度（data/subsidies/*.jsonl）がページに出るまでを通しで見る。

    抽出 → 保存 → 手書きとの重ね合わせ → 生成、の 4 段。同じ名前の制度は手で書いた方を残す
    （人が確かめた要約を、抽出した要約で上書きしない）。
    """
    from sitemill.extract import ExtractedItem
    from sitemill.models import ExtractorInfo, Provenance

    from akiya_atlas.subsidies import ingest_subsidies

    def _item(name: str, kind: str, summary: str) -> ExtractedItem:
        free = {"name": name, "kind": kind, "scope": "空き家", "summary": summary}
        return ExtractedItem(fields={}, free=free, raw=dict(free))

    source = next(s for s in service.sources(ws) if s.id == "nagano-tomi")
    prov = Provenance(
        source_id=source.id,
        source_url="https://www.city.tomi.nagano.jp/z",
        fetched_at=datetime(2026, 9, 14, 1, 2, 3, tzinfo=UTC),
        content_hash="deadbeef",
        extractor=ExtractorInfo(
            provider="anthropic",
            model="m",
            prompt_version="subsidy_v1",
            extracted_at=datetime(2026, 9, 14, 1, 5, 0, tzinfo=UTC),
        ),
    )
    counts = ingest_subsidies(
        ws,
        source=source,
        url="https://www.city.tomi.nagano.jp/z",
        items=[
            _item("空き家解体費補助金", "解体", "解体費の一部を補助"),
            _item("空き家改修補助", "改修", "抽出した要約"),  # 手書きと同名
        ],
        provenance=prov,
    )
    assert counts["created"] == 2

    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    html = (ws.dist_dir / "nagano/202193-tomi/index.html").read_text(encoding="utf-8")
    assert "空き家解体費補助金" in html and "解体費の一部を補助" in html  # 取り込んだ制度が出る
    assert html.count("空き家改修補助") == 1 and "抽出した要約" not in html  # 手書きが残る
    assert "確認日 2026-09-14" in html  # 取得した日を鮮度として出す


def test_national_pages_send_the_full_lists_to_prefecture_pages(ws: Workspace) -> None:
    """全国ページに全件を並べない（ADR 0014）。

    /owners/ は補助制度の件数と県への導線だけを持ち、制度名は県ページに置く。
    /data/ は出典一覧の目次で、出典そのものは /data/<県>/ に置く。
    どちらも「畳む」ではなく「載せない」。details は表示を隠すだけで転送量は減らないため。
    """
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    owners = (ws.dist_dir / "owners/index.html").read_text(encoding="utf-8")
    assert "/owners/nagano/" in owners  # 県への導線がある
    assert "空き家改修補助" not in owners  # 制度名は載せない
    assert "subsidy-title" in owners  # 件数と種別の内訳は残す

    data = (ws.dist_dir / "data/index.html").read_text(encoding="utf-8")
    assert "/data/nagano/" in data
    assert "東御市空き家バンク" not in data  # 出典そのものは県ページへ
    pref = (ws.dist_dir / "data/nagano/index.html").read_text(encoding="utf-8")
    assert "東御市空き家バンク" in pref


def test_subsidies_are_shown_in_two_groups_by_scope(ws: Workspace) -> None:
    """空き家に直接関わる制度と住宅一般の制度は、混ぜずに分けて並べる（ADR 0012 の追記）。

    見せ方を変えるときも、この区別は残す（住宅一般の制度は相続した家に使えるが、
    空き家向けの制度と同じものだと読ませてはいけない）。
    """
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    for rel in ("nagano/202193-tomi/index.html", "owners/nagano/index.html"):
        html = (ws.dist_dir / rel).read_text(encoding="utf-8")
        akiya, general = html.find("空き家改修補助"), html.find("住宅耐震改修補助")
        assert akiya > 0 and general > akiya, rel  # 空き家向けが先
        assert "空き家に限らず住宅一般に使える制度です" in html, rel  # 間に断りが入る


def test_pii_check_passes_clean_and_flags_personal_info(ws: Workspace) -> None:
    from sitemill.build.site import BuildError

    from akiya_atlas.pages import ensure_no_pii

    ds = Dataset.load(ws)
    ensure_no_pii(ds, ws)  # サンプルデータは合格

    # 個人の氏名・メール・電話を要約に混ぜると検出してビルドを止める
    ds.listings[0].summary = "所有者 佐藤一郎 様 連絡先 taro@gmail.com 090-1234-5678"
    with pytest.raises(BuildError, match="個人情報"):
        ensure_no_pii(ds, ws)


def test_municipal_representative_phone_is_whitelisted(ws: Workspace) -> None:
    from sitemill.build.pii import scan_text

    from akiya_atlas.pages import _pii_policy

    # 運営根拠の引用に代表電話を載せると、その番号は代表電話として許可される
    yaml_path = ws.sources_dir / "nagano.yaml"
    text = yaml_path.read_text(encoding="utf-8").replace(
        'quote: "東御市役所 Copyright © TOMI City."',
        'quote: "東御市役所 電話：0268-62-1111（代表） Copyright © TOMI City."',
    )
    yaml_path.write_text(text, encoding="utf-8")
    policy = _pii_policy(ws)
    assert scan_text("お問い合わせ 0268-62-1111", policy=policy) == []
    # 一方で個人の携帯番号は許可されない
    assert [f.kind for f in scan_text("090-1234-5678", policy=policy)] == ["phone"]


def test_is_closed_and_is_active() -> None:
    sold = Listing.model_validate(
        _listing("s", "1", "a", title="【ご成約済】古民家", price=_fv(3_000_000, "300万円"))
    )
    assert sold.is_closed and not sold.is_active
    live = Listing.model_validate(_listing("s", "1", "b", title="静かな古民家"))
    assert not live.is_closed and live.is_active
    # stale も非アクティブ
    stale = Listing.model_validate(_listing("s", "1", "c", title="家", status="stale"))
    assert not stale.is_active


def test_listing_slug_separates_japanese_prefixed_numbers() -> None:
    """「地-24」と「家-24」は英数字だけ残すと同じになる（北海道当別町の実例）。"""
    from akiya_atlas.schema import listing_slug

    a = listing_slug("地-24", "fallbackA")
    b = listing_slug("家-24", "fallbackB")
    assert a != b and a.startswith("24-") and b.startswith("24-")
    # 英数字だけの番号はこれまでどおり
    assert listing_slug("A-12", "x") == "a-12" and listing_slug("25", "x") == "25"
    assert listing_slug("？？", "fallback") == "fallback"


def test_page_says_not_yet_imported_when_the_listing_exists_but_we_read_nothing() -> None:
    """一覧は確認できているのに 0 件のとき、「募集なし」ではなく「取り込めていない」と出す。"""
    from akiya_atlas.schema import Municipality

    payload = {
        "id": "niigata-152021",
        "code": "152021",
        "name": "架空市",
        "prefecture": "新潟県",
        "prefecture_slug": "niigata",
        "slug": "152021",
        "official_url": "https://example.lg.jp/",
        "bank_url": "https://example.lg.jp/akiya/",
        "bank_status": "available",
        "extract_pending": True,
    }
    muni = Municipality.model_validate(payload)
    assert muni.crawled and muni.extract_pending
    plain = Municipality.model_validate({**payload, "extract_pending": False})
    assert not plain.extract_pending


def test_numbers_that_collapse_to_the_same_slug_get_separate_pages(ws: Workspace) -> None:
    """記号を落とすと同じ綴りになる別々の物件番号でも、ページのパスは分かれる。

    先に見つけたほうの URL は変えず、あとから来たほうにしるしを足す。なお砂川市で起きた
    「H30-15」と「<H30-15>」は別の物件ではなく同じ物件の表記ゆれで、正規化で 1 件にまとまる
    （tests/test_renormalize.py）。ここで見るのは「H30-15」と「H30.15」のような本当に別の番号。
    """
    rows = []
    for no, seen in (("H30-15", "2026-09-01"), ("H30.15", "2026-09-12")):
        row = _listing("nagano-tomi", "202193", no)
        row["first_seen_at"] = f"{seen}T00:00:00+00:00"
        rows.append(row)
    (ws.data_dir / "records" / "nagano-tomi.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    commands.cmd_build(commands.Runtime(ws=ws, service=service))  # パスが重なれば失敗する
    dist = ws.dist_dir / "nagano" / "202193-tomi"
    assert (dist / "h30-15" / "index.html").is_file()  # 先に見つけたほうは変わらない
    later = [d.name for d in dist.iterdir() if d.name.startswith("h30-15-")]
    assert len(later) == 1, later


def test_takedown_hides_the_listing_from_pages_and_search(ws: Workspace) -> None:
    """取り下げ依頼のあったページは次のビルドから消える（Issue を閉じれば戻る）。"""
    import json as _json

    from akiya_atlas.takedown import collect

    target = "https://akiya-atlas.com/nagano/202193-tomi/322/"
    issue = {
        "number": 7,
        "title": "[お問い合わせ] 掲載の削除依頼",
        "body": '<!-- {"kind":"akiya-atlas-contact","category":"takedown","urls":["'
        + target
        + '"]} -->',
        "labels": [{"name": "takedown"}],
    }
    collect([issue], base_url="https://akiya-atlas.com").save(ws)

    rt = commands.Runtime(ws=ws, service=service)
    commands.cmd_build(rt)
    dist = ws.dist_dir
    assert not (dist / "nagano/202193-tomi/322/index.html").exists()
    muni_page = (dist / "nagano/202193-tomi/index.html").read_text(encoding="utf-8")
    assert "原口の木造住宅" not in muni_page
    rows = _json.loads((dist / "search/nagano.json").read_text(encoding="utf-8"))
    assert all(r["url"] != "/nagano/202193-tomi/322/" for r in rows)
    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")
    assert "/nagano/202193-tomi/322/" not in sitemap


def test_weekly_counts_the_pages_a_takedown_hides(ws: Workspace) -> None:
    """依頼 1 件でも市町村ページを指せば、その市町村の掲載中の物件がすべて隠れる。

    週次はそれを依頼の件数ではなく、ページで数える。
    """
    from akiya_atlas import weekly
    from akiya_atlas.takedown import Takedown, TakedownList

    takedown = Takedown(
        issue=9,
        url="https://akiya-atlas.com/nagano/202193-tomi/",
        path="/nagano/202193-tomi/",
        received_at="2026-09-17T00:00:00Z",
    )
    TakedownList(items=[takedown]).save(ws)
    scope = weekly.takedown_scope(ws)
    assert scope.per_request == [(9, 2)]  # 東御市の掲載中は 2 件（成約済み・掲載終了は数えない）
    assert scope.pages == 2


def test_price_quote_is_shown_without_brackets() -> None:
    """数値化できない価格は原文の引用を出す。囲みの角括弧は表示崩れに見えるので外す。"""
    from sitemill.models import FieldStatus, FieldValue

    from akiya_atlas.pages import price_text
    from akiya_atlas.schema import Listing

    def _mk(quote: str) -> Listing:
        return Listing(
            record_id="a",
            source_id="s",
            municipality_code="000000",
            listing_no="1",
            source_url="https://example.invalid/",
            price=FieldValue(quote=quote, status=FieldStatus.unparsed),
        )

    assert price_text(_mk("[無償譲渡]")) == "無償譲渡"
    assert price_text(_mk("［応相談］")) == "応相談"
    assert price_text(_mk("応相談")) == "応相談"
    assert price_text(_mk("[]")) == "—"


def test_check_times_are_kept_out_of_the_sitemap_fingerprint(ws: Workspace) -> None:
    """「いつ確認したか」の表示で lastmod を動かさない（2026-09-19）。

    巡回しただけのページまで毎晩「変わった」になっていた。一晩 972 ページのうち 367 ページは
    日付・時刻の表示だけが違い、値は動いていなかった（docs/data-issues.md）。取得時刻・確認日には
    `data-sitemill-volatile` を付け、sitemill の指紋から外す（sitemill ADR 0025）。
    """
    from sitemill.build.lastmod import fingerprint

    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    for rel in (
        "index.html",
        "nagano/index.html",
        "nagano/202193-tomi/index.html",
        "nagano/202193-tomi/322/index.html",
        "data/nagano/index.html",
    ):
        html = (ws.dist_dir / rel).read_text(encoding="utf-8")
        assert "data-sitemill-volatile" in html, rel
        later = re.sub(r"20\d\d年\d{1,2}月\d{1,2}日[^<]*", "2030年1月1日", html)
        later = re.sub(r"20\d\d-\d\d-\d\d", "2030-01-01", later)
        assert later != html, rel
        assert fingerprint(later) == fingerprint(html), rel


def test_top_page_has_quick_filter_chips(ws: Workspace) -> None:
    """トップページの検索エリアにワンタップ絞り込みチップが配置されている。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    top = (ws.dist_dir / "index.html").read_text(encoding="utf-8")
    assert "data-quick-filters" in top
    assert 'data-quick-filter="subsidy"' in top and "補助金あり" in top
    assert 'data-quick-filter="band" data-quick-value="100万円未満"' in top
    assert "100万円未満" in top
    assert "data-quick-reset" in top
    assert top.index("data-quick-filters") < top.index('id="search-fold"')
    search_js = (ws.dist_dir / "static/search.js").read_text(encoding="utf-8")
    assert "data-quick-filter" in search_js and "search-fold" in search_js


def test_municipality_and_listing_have_visible_owner_cta_without_ads(ws: Workspace) -> None:
    """市町村・物件ページに視認性を高めた所有者案内カードがあり、広告リンクは混ざらない。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    muni = (ws.dist_dir / "nagano/202193-tomi/index.html").read_text(encoding="utf-8")
    listing = (ws.dist_dir / "nagano/202193-tomi/322/index.html").read_text(encoding="utf-8")
    for html in (muni, listing):
        assert 'class="owner-cta' in html
        assert 'href="/owners/nagano/"' in html
        assert "東御市に空き家をお持ちですか" in html
        assert "owner-cta-action" in html
        assert "data-ad-notice" not in html
        assert "/go/" not in html
    assert "owner-cta-inline" in muni


def test_prefecture_page_has_top5_municipality_quick_links(ws: Workspace) -> None:
    """都道府県ページに『掲載件数が多い市町村 TOP5』のクイック導線がタイル図より前に出る。"""
    # 6 市町村を用意して上位 5 件だけが出ることを確かめる
    extra_sources = []
    for i, (slug, name, count) in enumerate(
        [
            ("202011-nagano", "長野市", 6),
            ("202029-matsumoto", "松本市", 5),
            ("202037-ueda", "上田市", 4),
            ("202045-okaya", "岡谷市", 3),
            ("202053-iida", "飯田市", 2),
            ("202061-suwa", "諏訪市", 1),
        ],
        start=1,
    ):
        code = slug.split("-", 1)[0]
        sid = f"nagano-m{i}"
        extra_sources.append(
            f"""  - id: {sid}
    name: {name}空き家バンク
    operator: {name}
    operator_kind: municipality
    operator_evidence:
      quote: "{name}役所"
      url: https://example.invalid/{sid}/
    policy: crawl
    official_url: https://example.invalid/{sid}/
    pages:
      - url: https://example.invalid/{sid}/list/
        kind: listing_index
    municipality:
      code: "{code}"
      name: {name}
      prefecture: 長野県
      prefecture_slug: nagano
      slug: {slug}
      bank_url: https://example.invalid/{sid}/list/"""
        )
        rows = [
            _listing(sid, code, str(n), deal_type="sale", price=_fv(1_000_000, "100万円"))
            for n in range(1, count + 1)
        ]
        (ws.data_dir / "records" / f"{sid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
        )

    (ws.sources_dir / "nagano.yaml").write_text(
        "sources:\n" + "\n".join(extra_sources) + "\n", encoding="utf-8"
    )
    for stale_file in ("nagano-tomi.jsonl", "nagano-saku.jsonl"):
        (ws.data_dir / "records" / stale_file).unlink()

    commands.cmd_build(commands.Runtime(ws=ws, service=service))
    pref = (ws.dist_dir / "nagano/index.html").read_text(encoding="utf-8")
    assert "掲載件数が多い市町村 TOP5" in pref
    assert pref.index('id="top-munis-title"') < pref.index('id="map-title"')

    top_block = pref[pref.index('class="top-munis"') : pref.index('id="map-title"')]
    links = re.findall(r'class="top-muni" href="([^"]+)"', top_block)
    assert links == [
        "/nagano/202011-nagano/",
        "/nagano/202029-matsumoto/",
        "/nagano/202037-ueda/",
        "/nagano/202045-okaya/",
        "/nagano/202053-iida/",
    ]
    assert "/nagano/202061-suwa/" not in top_block
    assert 'href="#open-title"' in top_block


def test_mobile_first_view_prioritizes_official_links_and_listings(ws: Workspace) -> None:
    """モバイルファーストビューで一次情報リンクと物件一覧が先頭側に配置され、信頼シグナルを保つ。"""
    commands.cmd_build(commands.Runtime(ws=ws, service=service))

    # 1. 市町村ページ: 冗長な eyebrow を削り、一次情報 CTA → 物件一覧 → 補助金 → 地図の順に並ぶ
    muni = (ws.dist_dir / "nagano/202193-tomi/index.html").read_text(encoding="utf-8")
    assert 'class="eyebrow"' not in muni
    cta_at = muni.index('class="cta-block window-card"')
    listing_at = muni.index('id="listing-title"')
    subsidy_at = muni.index('id="subsidy-title"')
    map_at = muni.index('id="map-title"')
    inline_cta_at = muni.index("owner-cta-inline")
    assert cta_at < listing_at < subsidy_at < map_at
    assert listing_at < inline_cta_at
    cta_block = muni[cta_at:listing_at]
    assert 'href="https://akiya.city.tomi.nagano.jp/"' in cta_block
    lcards_block = muni[muni.index('class="lcards"') : subsidy_at]
    assert "1,000万円" in lcards_block
    assert "1970年築" in lcards_block
    assert "延床 98.5㎡" in lcards_block
    assert "data-sitemill-volatile" in lcards_block
    assert "補助金あり" not in lcards_block  # 市町村ページの物件カードでは重複バッジを出さない
    assert "data-sitemill-trust" in muni and "空き家アトラス 運営" in muni
    assert "data-ad-notice" not in muni and "/go/" not in muni

    # 2. 物件ページ: ヒーローの数値タイル + 公式リンクが要約・基本情報より先に出る
    listing = (ws.dist_dir / "nagano/202193-tomi/322/index.html").read_text(encoding="utf-8")
    assert 'class="eyebrow"' not in listing
    tiles_block = listing[listing.index('class="hero-tiles"') : listing.index('class="layout')]
    assert "1,000万円" in tiles_block and "98.5㎡" in tiles_block and "1970年" in tiles_block
    listing_cta_at = listing.index('class="cta-block window-card"')
    summary_at = listing.index('id="summary-title"')
    facts_at = listing.index('id="facts-title"')
    assert listing_cta_at < summary_at < facts_at
    assert 'href="https://akiya.city.tomi.nagano.jp/2026/08/1000no277.html"' in listing[
        listing_cta_at:summary_at
    ]
    assert "data-sitemill-trust" in listing
    assert "取得日時:" in listing and "空き家アトラス 運営" in listing
    assert "data-ad-notice" not in listing and "/go/" not in listing

    # 3. 都道府県ページ: 冗長な eyebrow を削り、簡潔な注記と TOP5 導線を保つ
    pref = (ws.dist_dir / "nagano/index.html").read_text(encoding="utf-8")
    assert 'class="eyebrow"' not in pref
    assert 'class="meta page-note"' in pref
    assert pref.index('id="top-munis-title"') < pref.index('id="map-title"')
    assert "data-sitemill-trust" in pref
    assert "data-ad-notice" not in pref and "/go/" not in pref


