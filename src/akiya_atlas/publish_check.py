"""公開直前の性質の検査（ADR 0016、sitemill ADR 0024）。

データがどの経路で今の形になったか（巡回・手編集・マージ・キャッシュの復元）に関係なく、
**公開する生成物とその直前のデータ**に対して、守りたい性質を確かめる。取り込み側の歯止めは
その道具を通ったものしか守らないので、保証はここで持つ。

検査する性質（どれも、破れたら配置を止める）:

1. 物件ページを巡回していない情報源の物件は、インデックスできる形で公開しない
   （兵庫県小野市: 2026-09-12 に巡回をやめたのに、9/11 に取り込んだ 1 件が 9/16 まで公開されていた）
2. 人が固定した扱い（`data/reference/municipal_overrides.json`）が守られている。
   `link_only` の自治体は物件ページを巡回しない。`no_website` の自治体はサイトに載せない。
   `official_url` を固定した自治体は、その公式サイトを指している（直したのに選び直しで戻らない）
3. 取り下げ依頼のパス（自身と配下）の物件ページを、インデックスできる形で公開しない。
   逆に、掲載中の物件のページが無いなら、物件 1 件か市町村 1 つを指す取り下げ依頼で説明できる
   （隠しすぎ。長野県: 県のページを指す依頼 1 件で 241 件が 9/12 から 9/17 まで隠れていた）
4. 「◯市町村の空き家バンクを巡回」の数が、巡回中（`bank_status: available`）の数と一致し、
   その全部が実際に物件ページを巡回している
5. 2 つの市町村が同じ公式サイト（ホスト）を指していない（全国で）。読みから推測した `.lg.jp` が
   同じ読みの別の自治体に当たると、県をまたいで重なる（2026-09-17: 長崎県対馬市が愛知県津島市の
   サイトを指すなど 7 件。docs/data-issues.md）。取り込み側の名前の確認は漢字まで同じ同名
   （伊達市・府中市）を見分けられないので、ここで止める

1・2・4・5 はデータだけで確かめられるので、コミット済みのデータに対するテストにも当てる
（`tests/test_publish_check.py`）。push のたびに気づける。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from sitemill.models import Source
from sitemill.settings import Workspace

from akiya_atlas.data import Dataset, load_entries, municipality_from_entry, records_path
from akiya_atlas.pages import hidden_listing_counts, hidden_paths, is_hidden, listing_url_path
from akiya_atlas.schema import Municipality
from akiya_atlas.service import crawls_listings
from akiya_atlas.takedown import TakedownList, in_scope

OVERRIDES = Path("data/reference/municipal_overrides.json")
NON_LISTING_SUBDIRS = frozenset({"simulation"})
_NOINDEX = re.compile(r"""<meta\s+name=["']robots["']\s+content=["'][^"']*noindex""", re.I)
_LOC = re.compile(r"<loc>([^<]+)</loc>")
# トップのリード文。「巡回している市町村数」を公言している場所（ADR 0015）
_CRAWLED_CLAIM = re.compile(r"全国\s*([\d,]+)\s*市町村の空き家バンクを毎日巡回")


def _site_host(url: str) -> str:
    """公式サイトの比較用のホスト。`www.` の有無は同じサイトとして扱う。"""
    host = (urlsplit(url if "://" in url else f"https://{url}").hostname or "").lower()
    return host.removeprefix("www.")


def _overrides(ws: Workspace) -> list[dict]:
    path = ws.root / OVERRIDES
    if not path.is_file():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")).get("municipalities", []))


Loaded = tuple[dict[str, Source], list[Municipality]]


def load(ws: Workspace) -> Loaded:
    """情報源と市町村を 1 回だけ読む。data/sources は全国分で読むのに 2 秒かかる。"""
    entries = load_entries(ws)
    sources = {e["id"]: Source.model_validate(e) for e in entries}
    munis = [m for m in (municipality_from_entry(e) for e in entries) if m is not None]
    return sources, munis


# ---------------------------------------------------------------------------
# データだけで確かめられるもの（テストからも呼ぶ）
# ---------------------------------------------------------------------------


def check_data(ws: Workspace, loaded: Loaded | None = None) -> list[str]:
    problems: list[str] = []
    sources, munis = loaded or load(ws)

    # 1. 物件ページを巡回していない情報源に、公開される状態（active / stale）のレコードが無い
    for source in sources.values():
        if crawls_listings(source):
            continue
        path = records_path(ws, source.id)
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("status") in ("active", "stale"):
                problems.append(
                    f"{source.id}: 物件ページを巡回していないのに、公開される状態の物件がある"
                    f"（{rec.get('listing_no')}, status={rec.get('status')}）。retire_unlisted が"
                    "効いていない"
                )

    # 2. 人が固定した扱い
    by_code: dict[str, list] = {}
    for m in munis:
        by_code.setdefault(m.code, []).append(m)
    for ov in _overrides(ws):
        code, name = str(ov.get("code")), f"{ov.get('prefecture', '')}{ov.get('name', '')}"
        if ov.get("link_only"):
            for m in by_code.get(code, []):
                if crawls_listings(sources[m.id]):
                    problems.append(
                        f"{code} {name}: municipal_overrides で link_only と決めたのに、"
                        "物件ページを巡回している"
                    )
        if ov.get("no_website") and by_code.get(code):
            problems.append(
                f"{code} {name}: municipal_overrides で no_website（サイトに載せない）なのに、"
                "data/sources に市町村がある"
            )
        if ov.get("official_url") and not ov.get("no_website"):
            want = _site_host(str(ov["official_url"]))
            for m in by_code.get(code, []):
                if _site_host(m.official_url) != want:
                    problems.append(
                        f"{code} {name}: municipal_overrides で公式サイトを {want} に固定したのに、"
                        f"{_site_host(m.official_url)} を指している"
                    )

    # 5. 同じ公式サイトを 2 つの市町村が指していない（全国で）
    by_host: dict[str, list[Municipality]] = {}
    for m in munis:
        host = _site_host(m.official_url)
        if host:
            by_host.setdefault(host, []).append(m)
    for host, group in sorted(by_host.items()):
        if len(group) > 1:
            names = "・".join(f"{m.prefecture}{m.name}" for m in group)
            problems.append(
                f"{host}: {names} が同じ公式サイトを指している。どれかは別の自治体のサイトを"
                "自分の公式サイトとして載せている（docs/data-issues.md）"
            )

    # 4. 巡回中と言っている市町村は、実際に物件ページを巡回している
    for m in munis:
        if m.crawled and not crawls_listings(sources[m.id]):
            problems.append(
                f"{m.code} {m.prefecture}{m.name}: bank_status=available"
                "（巡回中として数える）なのに、"
                "物件ページを巡回していない"
            )
    return problems


# ---------------------------------------------------------------------------
# 生成物を見るもの（配置の直前）
# ---------------------------------------------------------------------------


def _listing_pages(dist: Path, muni_path: str) -> list[Path]:
    """市町村の配下にある物件ページ（/<県>/<市町村>/<物件>/index.html）。"""
    base = dist / muni_path
    if not base.is_dir():
        return []
    return sorted(
        p for p in base.glob("*/index.html") if p.parent.name not in NON_LISTING_SUBDIRS
    )


def _indexable(page: Path) -> bool:
    return not _NOINDEX.search(page.read_text(encoding="utf-8"))


def _sitemap_paths(dist: Path, base_url: str) -> set[str]:
    base = base_url.rstrip("/")
    out: set[str] = set()
    for sm in dist.glob("sitemap*.xml"):
        for loc in _LOC.findall(sm.read_text(encoding="utf-8")):
            out.add(loc[len(base) :] if loc.startswith(base) else loc)
    return out


def check_dist(
    ws: Workspace, dist: Path, loaded: Loaded | None = None, ds: Dataset | None = None
) -> list[str]:
    problems: list[str] = []
    if not dist.is_dir():
        return [f"{dist} が無い。先に build を実行する"]
    sources, munis = loaded or load(ws)
    in_sitemap = _sitemap_paths(dist, ws.site.base_url)

    def _published_listings(muni_path: str) -> list[str]:
        """インデックスできる物件ページと、サイトマップに載っている物件 URL。"""
        found = [
            "/" + p.parent.relative_to(dist).as_posix() + "/"
            for p in _listing_pages(dist, muni_path)
            if _indexable(p)
        ]
        prefix = "/" + muni_path
        non_listing = {f"{prefix}{sub}/" for sub in NON_LISTING_SUBDIRS}
        found += [
            u for u in in_sitemap if u.startswith(prefix) and u != prefix and u not in non_listing
        ]
        return sorted(set(found))

    # 1. 物件ページを巡回していない情報源の物件
    for m in munis:
        if crawls_listings(sources[m.id]):
            continue
        for url in _published_listings(m.path):
            problems.append(
                f"{url}: {m.prefecture}{m.name} は物件ページを巡回していないのに、"
                "物件ページが公開されている"
            )

    # 2. 人が固定した扱い
    for ov in _overrides(ws):
        code = str(ov.get("code"))
        name = f"{ov.get('prefecture', '')}{ov.get('name', '')}"
        if ov.get("link_only"):
            for m in (m for m in munis if m.code == code):
                for url in _published_listings(m.path):
                    problems.append(
                        f"{url}: {name} は link_only と決めたのに、物件ページが公開されている"
                    )
        if ov.get("no_website"):
            for d in dist.glob("*/*/"):
                if d.name == code or d.name.startswith(f"{code}-"):
                    problems.append(
                        f"/{d.relative_to(dist).as_posix()}/: {name} は no_website"
                        "（サイトに載せない）なのにページがある"
                    )

    # 3. 取り下げ依頼
    hidden = hidden_paths(ws)
    if hidden:
        for m in munis:
            for page in _listing_pages(dist, m.path):
                url = "/" + page.parent.relative_to(dist).as_posix() + "/"
                if is_hidden(url, hidden) and _indexable(page):
                    problems.append(
                        f"{url}: 取り下げ依頼の対象なのに、インデックスできる形で公開されている"
                    )
        for url in in_sitemap:
            if url.count("/") >= 4 and is_hidden(url, hidden):  # /<県>/<市町村>/<物件>/
                problems.append(f"{url}: 取り下げ依頼の対象なのに、サイトマップに載っている")

    # 3b. 隠しすぎていない（ADR 0016 追記）。掲載中の物件でページが無いものは、物件 1 件か
    # 市町村 1 つを指す取り下げ依頼で説明できなければならない。2026-09-12 の依頼は県のページを指し、
    # 長野県の 241 件を隠していたが、「隠すべきものが出ていないか」だけを見る検査では気づけなかった
    for h in hidden:
        if not in_scope(h):
            problems.append(f"{h}: 取り下げの範囲が物件か市町村のページより広い")
    ds = ds or Dataset.load(ws)
    for m in ds.municipalities:
        for ls in ds.listings_for(m, active_only=True):
            url = listing_url_path(m, ls)
            if (dist / url.strip("/") / "index.html").is_file():
                continue
            if not any(in_scope(h) and is_hidden(url, (h,)) for h in hidden):
                problems.append(
                    f"{url}: 掲載中の物件なのにページが無い。"
                    "物件か市町村を指す取り下げ依頼でも説明できない"
                )

    # 4. 公言している巡回数
    top = dist / "index.html"
    crawled = sum(1 for m in munis if m.crawled)
    if top.is_file():
        claim = _CRAWLED_CLAIM.search(top.read_text(encoding="utf-8"))
        if claim is None:
            problems.append(
                "index.html: 「全国 N 市町村の空き家バンクを毎日巡回」の文が見つからない"
            )
        elif int(claim.group(1).replace(",", "")) != crawled:
            problems.append(
                f"index.html: 巡回している市町村数を {claim.group(1)} と書いているが、"
                f"巡回中（bank_status=available）は {crawled}"
            )
    return problems


def check(ws: Workspace, dist: Path) -> tuple[list[str], str]:
    """問題の一覧と、通ったときの要約 1 行を返す。"""
    loaded = load(ws)
    ds = Dataset.load(ws)
    problems = list(dict.fromkeys(check_data(ws, loaded) + check_dist(ws, dist, loaded, ds)))
    sources, munis = loaded
    retired_pages = sum(
        1
        for m in munis
        if not crawls_listings(sources[m.id])
        for p in _listing_pages(dist, m.path)
        if not _indexable(p)
    )
    hidden = hidden_paths(ws)
    counts = hidden_listing_counts(ds, hidden)
    unscoped = len(TakedownList.load(ws).unscoped)
    summary = (
        f"巡回中 {sum(1 for m in munis if m.crawled)} 市町村／"
        f"固定した扱い {len(_overrides(ws))} 件／"
        f"取り下げ {len(hidden)} 件で {sum(counts.values())} ページを非表示"
        f"（範囲外で保留 {unscoped} 件）／掲載終了（noindex）{retired_pages} ページ"
    )
    return problems, summary
