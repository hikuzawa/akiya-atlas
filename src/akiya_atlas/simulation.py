"""市町村別「実在物件×補助金」実質負担額試算＆近隣比較ページ（EXP-20261217-04）。

すべての数値は既存の抽出済み一次データ（quote-then-parse 済みの物件価格・面積・築年・
補助金の引用上限額）のみを用い、推測値や一般論テキストは生成しない。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sitemill.build.site import date_ja, m2, yen
from sitemill.models import Page
from sitemill.parse.jp import normalize_text, parse_yen

from akiya_atlas.schema import Listing, Municipality

if TYPE_CHECKING:
    from akiya_atlas.pages import Ctx

SIMULATION_SUBDIR = "simulation"
MAX_PEERS = 8
OPPORTUNITY_MUNI_CODE_ORDER: tuple[str, ...] = (
    "032158",
    "312037",
    "313726",
    "324493",
    "325058",
    "202193",
    "393070",
    "422096",
    "434230",
)
OPPORTUNITY_MUNI_CODES: frozenset[str] = frozenset(OPPORTUNITY_MUNI_CODE_ORDER)

_LOAN_OR_INTEREST_RE = re.compile(r"借入(?:金額)?|利子補給|融資(?:限度|額)")
_ROUNDING_RE = re.compile(
    r"(?:\d[\d,]*|千|百|万)\s*円\s*(?:未満|以下)?\s*(?:の端数)?(?:は)?\s*(?:切り?捨て|切捨て|切り上げ)"
)
_EXPENSE_CAP_RE = re.compile(
    r"(?:補助対象)?(?:経費|工事費)(?:の)?(?:上限|限度)(?:額)?[\s:：はが]*\d[\d,]*(?:\.\d+)?\s*(?:億|万|千)?\s*円"
)
_PREFIX_CAP_RE = re.compile(
    r"(?:補助(?:金(?:の)?)?上限(?:額)?|上限(?:額)?|限度(?:額)?|最大|最高)[\sはが:：()（）]*?(?:合計)?[\s]*?"
    r"(?P<amt>\d[\d,]*(?:\.\d+)?\s*(?:億|万|千)?\s*円(?:\s*\d[\d,]*\s*(?:万|千)?\s*円)?)"
)
_SUFFIX_CAP_RE = re.compile(
    r"(?P<amt>\d[\d,]*(?:\.\d+)?\s*(?:億|万|千)?\s*円)\s*(?:を)?(?:上限|限度|まで|以内|[（(]上限[）)])"
)
_SUFFIX_PRECEDING_EXCLUDE_RE = re.compile(r"(?:借入|経費|工事費|対象)[\sの]*$")
_UNIT_RATE_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:kWh?|kw|㎡|m2|平米|坪|人|日|月|年|km|台|基|個|本)\s*"
    r"(?:あたり|当たり|につき)[^、。，,\n（）()]*"
)

_SIM_SUBSIDY_KINDS = frozenset({"改修", "取得", "移住", "解体", "家財"})


def parse_subsidy_cap_yen(amount_text: str | None) -> int | None:
    """補助金額の原文引用から決定的パースで補助上限額（円）を抽出する。

    推測や仮定補完は行わず、借入・利子補給や単価のみの表記、範囲曖昧な表記は None を返す。
    """
    if not amount_text:
        return None
    t = normalize_text(amount_text)
    if _LOAN_OR_INTEREST_RE.search(t):
        return None
    t = _ROUNDING_RE.sub("", t)
    t_no_expense = _EXPENSE_CAP_RE.sub("", t)

    caps: list[int] = []
    for m in _PREFIX_CAP_RE.finditer(t_no_expense):
        val, _ = parse_yen(m.group("amt"))
        if val is not None and 1_000 <= val <= 30_000_000:
            caps.append(val)
    for m in _SUFFIX_CAP_RE.finditer(t_no_expense):
        before = t_no_expense[max(0, m.start() - 16) : m.start()]
        if _SUFFIX_PRECEDING_EXCLUDE_RE.search(before):
            continue
        val, _ = parse_yen(m.group("amt"))
        if val is not None and 1_000 <= val <= 30_000_000:
            caps.append(val)
    if caps:
        return max(caps)

    t_fallback = _UNIT_RATE_RE.sub("", t_no_expense)
    val, _ = parse_yen(t_fallback)
    if val is not None and 1_000 <= val <= 30_000_000:
        return val
    return None


def _get_attr(obj: Any, key: str, default: Any = None) -> Any:
    """dict（Mapping）とオブジェクトの双方から安全に属性/キーを取得する。"""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        val = obj.get(key, default)
    else:
        val = getattr(obj, key, default)
    return default if val is None else val


def safe_simulation_url(obj: Any) -> str | None:
    """dict / オブジェクト双方から試算 SSR URL を安全に解決する。"""
    for key in ("simulation_url", "sim_url"):
        val = _get_attr(obj, key)
        if isinstance(val, str):
            stripped = val.strip()
            if stripped:
                return stripped
    path = _get_attr(obj, "path")
    if isinstance(path, str) and path.strip():
        return f"/{path.strip().lstrip('/')}{SIMULATION_SUBDIR}/"
    return None


def simulation_url_path(muni: Municipality | Mapping[str, Any]) -> str:
    path = str(_get_attr(muni, "path", "")).lstrip("/")
    return f"/{path}{SIMULATION_SUBDIR}/"


def simulation_page_path(muni: Municipality) -> str:
    return f"{muni.path}{SIMULATION_SUBDIR}/index.html"


def subsidy_sim_rows(muni: Municipality) -> list[dict[str, Any]]:
    """試算画面向けの補助制度一覧。一次データの原文引用と決定的パース済み上限額を保持する。"""
    rows: list[dict[str, Any]] = []
    for s in muni.subsidies:
        cap_yen = parse_subsidy_cap_yen(s.amount_text)
        rows.append(
            {
                "name": s.name,
                "kind": s.kind,
                "scope": s.scope,
                "url": s.url,
                "summary": s.summary,
                "amount_text": s.amount_text,
                "cap_yen": cap_yen,
                "cap_text": yen(cap_yen) if cap_yen is not None else None,
                "checked_on": s.checked_on.isoformat() if s.checked_on else None,
                "year_text": s.year_text,
                "closed": s.closed,
                "maybe_past_year": s.maybe_past_year,
                "stale": s.stale,
                "for_cost_sim": (
                    cap_yen is not None and not s.closed and s.kind in _SIM_SUBSIDY_KINDS
                ),
            }
        )
    rows.sort(
        key=lambda r: (
            r["scope"] != "空き家",
            r["closed"],
            r["cap_yen"] is None,
            -(r["cap_yen"] or 0),
            r["name"],
        )
    )
    return rows


def listing_sim_rows(muni: Municipality, active: list[Listing]) -> list[dict[str, Any]]:
    """価格が確定している掲載中物件のみを試算対象として返す。"""
    from akiya_atlas.pages import listing_url_path

    priced = [ls for ls in active if ls.price.ok and ls.price.value is not None]
    priced.sort(key=lambda ls: (int(ls.price.value), ls.listing_no))  # type: ignore[arg-type]
    rows: list[dict[str, Any]] = []
    for ls in priced:
        price_val = int(ls.price.value)  # type: ignore[arg-type]
        rows.append(
            {
                "no": ls.listing_no,
                "title": ls.display_title,
                "price_yen": price_val,
                "price_text": yen(price_val),
                "address": ls.address.value if ls.address.ok else None,
                "built_year": ls.built_year.value if ls.built_year.ok else None,
                "floor_area": m2(ls.floor_area_m2.value) if ls.floor_area_m2.ok else None,
                "land_area": m2(ls.land_area_m2.value) if ls.land_area_m2.ok else None,
                "layout": ls.layout.value if ls.layout.ok else None,
                "url": listing_url_path(muni, ls),
                "source_url": ls.primary_url,
            }
        )
    return rows


def _is_muni_eligible(
    muni: Municipality,
    *,
    all_listings: list[Listing],
    priced_rows: list[dict[str, Any]],
    sub_rows: list[dict[str, Any]],
    hidden: tuple[str, ...],
) -> bool:
    from akiya_atlas.pages import is_hidden

    if is_hidden(f"/{muni.path}", hidden) or is_hidden(simulation_url_path(muni), hidden):
        return False
    if any(ls.slug == SIMULATION_SUBDIR for ls in all_listings):
        return False
    return len(priced_rows) >= 2 or any(
        r["cap_yen"] is not None and r["scope"] == "空き家" for r in sub_rows
    )


def _price_range_text(priced_rows: list[dict[str, Any]], stats: dict[str, Any]) -> str | None:
    if not priced_rows:
        return None
    paid_prices = [r["price_yen"] for r in priced_rows if r["price_yen"] > 0]
    if paid_prices:
        lo, hi = min(paid_prices), max(paid_prices)
        base = yen(lo) if lo == hi else f"{yen(lo)}〜{yen(hi)}"
        if stats["free"]:
            return f"{base}（無償{stats['free']}件）"
        return base
    if stats["free"]:
        return f"無償譲渡 {stats['free']}件"
    return None


def _max_open_cap(sub_rows: list[dict[str, Any]]) -> int | None:
    caps = [r["cap_yen"] for r in sub_rows if r["cap_yen"] is not None and not r["closed"]]
    if not caps:
        caps = [r["cap_yen"] for r in sub_rows if r["cap_yen"] is not None]
    return max(caps) if caps else None


def _price_min_text(stats: Mapping[str, Any]) -> str | None:
    if stats.get("price_min") is not None:
        return yen(int(stats["price_min"]))
    if stats.get("free"):
        return "無償あり"
    return None


def title_numeric_summary(
    *,
    active_count: int,
    priced_rows: list[dict[str, Any]],
    stats: Mapping[str, Any],
    sub_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """既存抽出値のみを用いたタイトル・比較表示用の具体数値サマリ（推測値なし）。"""
    max_cap = _max_open_cap(sub_rows)
    price_min_yen = int(stats["price_min"]) if stats.get("price_min") is not None else None
    price_min_text = _price_min_text(stats)
    price_range = _price_range_text(priced_rows, dict(stats))
    initial_net_yen = (
        max(0, int(priced_rows[0]["price_yen"]) - (max_cap or 0)) if priced_rows else None
    )
    return {
        "active_count": active_count,
        "priced_count": len(priced_rows),
        "price_min_yen": price_min_yen,
        "price_min_text": price_min_text,
        "price_range": price_range,
        "subsidy_count": len(sub_rows),
        "max_cap_yen": max_cap,
        "max_cap_text": yen(max_cap) if max_cap is not None else None,
        "initial_net_yen": initial_net_yen,
        "initial_net_text": yen(initial_net_yen) if initial_net_yen is not None else None,
    }


def simulation_meta(
    muni: Municipality | Mapping[str, Any],
    *,
    active_count: int,
    priced_rows: list[dict[str, Any]],
    stats: Mapping[str, Any],
    sub_rows: list[dict[str, Any]],
) -> tuple[str, str]:
    """実在一次データのみに基づく動的 title / meta description（SERP CTR 最適化）。"""
    muni_name = str(_get_attr(muni, "name", ""))
    muni_pref = str(_get_attr(muni, "prefecture", ""))
    summary = title_numeric_summary(
        active_count=active_count,
        priced_rows=priced_rows,
        stats=stats,
        sub_rows=sub_rows,
    )
    max_cap = summary["max_cap_yen"]
    price_min_text = summary["price_min_text"]
    price_range = summary["price_range"]
    initial_net_text = summary["initial_net_text"]

    if priced_rows and max_cap is not None:
        if price_min_text:
            title = (
                f"{muni_name}の空き家 実質負担額試算"
                f"（物件{active_count}件・最安{price_min_text}・補助上限{yen(max_cap)}）"
            )
        else:
            title = (
                f"{muni_name}の空き家 実質負担額試算"
                f"（物件{active_count}件・補助上限最大{yen(max_cap)}）"
            )
    elif priced_rows:
        if price_min_text:
            title = (
                f"{muni_name}の空き家 実質負担額試算"
                f"（掲載{active_count}件・最安{price_min_text}・{muni_pref}）"
            )
        else:
            title = f"{muni_name}の空き家 実質負担額試算（掲載{active_count}件・{muni_pref}）"
    elif max_cap is not None:
        title = (
            f"{muni_name}の空き家補助金・実質負担額試算"
            f"（補助{len(sub_rows)}件・上限最大{yen(max_cap)}・{muni_pref}）"
        )
    else:
        title = f"{muni_name}の空き家 実質負担額試算・近隣比較（{muni_pref}）"

    parts: list[str] = [f"{muni_pref}{muni_name}の空き家一次データ試算。"]
    if priced_rows and price_range:
        parts.append(f"掲載{active_count}件（売買{price_range}）。")
    elif active_count:
        parts.append(f"掲載{active_count}件。")
    else:
        parts.append("物件は公式ページで確認。")

    if max_cap is not None:
        if initial_net_text is not None:
            parts.append(f"補助金{len(sub_rows)}件（引用上限最大{yen(max_cap)}・最安試算{initial_net_text}〜）。")
        else:
            parts.append(f"補助金{len(sub_rows)}件（引用上限最大{yen(max_cap)}）。")
    elif sub_rows:
        parts.append(f"補助制度{len(sub_rows)}件（上限額は公式要確認）。")
    else:
        parts.append("補助金額未収録（公式要確認）。")
    parts.append("近隣市町村との比較表・公式リンク付き。")

    return title, "".join(parts)[:150]


def _pick_initial_subsidy(sub_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    open_caps = [r for r in sub_rows if r["cap_yen"] is not None and not r["closed"]]
    for r in open_caps:
        if r["scope"] == "空き家" and r["kind"] in ("改修", "取得", "移住"):
            return r
    if open_caps:
        return open_caps[0]
    any_caps = [r for r in sub_rows if r["cap_yen"] is not None]
    return any_caps[0] if any_caps else None


def peer_comparison_rows(
    muni: Municipality,
    *,
    pref_munis: list[Municipality],
    summaries: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """同一都道府県内の実在一次データ比較テーブル（自自治体＋近隣最大8自治体）。"""
    cur_summary = summaries[muni.id]
    cur_median = cur_summary["price_median"]
    cur_code = int(muni.code)

    candidates: list[tuple[tuple[Any, ...], Municipality]] = []
    for peer in pref_munis:
        if peer.id == muni.id:
            continue
        ps = summaries[peer.id]
        if not ps["has_primary_data"]:
            continue
        has_both = bool(ps["priced_count"] and ps["max_cap"] is not None)
        peer_median = ps["price_median"]
        median_diff = (
            abs(peer_median - cur_median)
            if (cur_median is not None and peer_median is not None)
            else 10**12
        )
        key = (
            not ps["eligible"],
            not has_both,
            peer.code not in OPPORTUNITY_MUNI_CODES,
            median_diff if (cur_median is not None and peer_median is not None) else 10**12,
            abs(int(peer.code) - cur_code),
            -ps["active_count"],
            -ps["subsidy_count"],
            peer.code,
        )
        candidates.append((key, peer))

    candidates.sort(key=lambda pair: pair[0])
    chosen = [muni, *(peer for _, peer in candidates[:MAX_PEERS])]
    rows: list[dict[str, Any]] = []
    for target in chosen:
        s = summaries[target.id]
        sim_url = simulation_url_path(target) if s["eligible"] else None
        rows.append(
            {
                "code": target.code,
                "name": target.name,
                "prefecture": target.prefecture,
                "prefecture_slug": target.prefecture_slug,
                "is_current": target.id == muni.id,
                "is_opportunity": target.code in OPPORTUNITY_MUNI_CODES,
                "muni_url": f"/{target.path}",
                "sim_url": sim_url,
                "simulation_url": sim_url,
                "active_count": s["active_count"],
                "priced_count": s["priced_count"],
                "crawled": target.crawled,
                "price_min": s["price_min"],
                "price_min_text": s["price_min_text"],
                "price_range": s["price_range"],
                "price_median": yen(s["price_median"]) if s["price_median"] is not None else None,
                "has_subsidy": bool(s["subsidy_count"]),
                "subsidy_count": s["subsidy_count"],
                "max_cap": s["max_cap"],
                "max_cap_text": yen(s["max_cap"]) if s["max_cap"] is not None else None,
                "net_min_yen": s["net_min_yen"],
                "net_min_text": s["net_min_text"],
                "bank_url": target.bank_url,
            }
        )
    return rows


def opportunity_sim_rows(
    municipalities: list[Municipality],
    summaries: dict[str, dict[str, Any]],
    *,
    exclude_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """opportunity 対象自治体の構造化試算リンク一覧（実在一次データのみ）。"""
    order_rank = {code: idx for idx, code in enumerate(OPPORTUNITY_MUNI_CODE_ORDER)}
    excluded = exclude_ids or set()
    chosen = [
        m
        for m in municipalities
        if m.code in OPPORTUNITY_MUNI_CODES
        and m.id not in excluded
        and m.id in summaries
        and (summaries[m.id]["has_primary_data"] or summaries[m.id]["eligible"])
    ]
    chosen.sort(key=lambda m: (order_rank.get(m.code, len(order_rank)), m.code))
    rows: list[dict[str, Any]] = []
    for m in chosen:
        s = summaries[m.id]
        sim_url = simulation_url_path(m) if s["eligible"] else None
        rows.append(
            {
                "code": m.code,
                "name": m.name,
                "prefecture": m.prefecture,
                "prefecture_slug": m.prefecture_slug,
                "muni_url": f"/{m.path}",
                "sim_url": sim_url,
                "simulation_url": sim_url,
                "active_count": s["active_count"],
                "priced_count": s["priced_count"],
                "price_min_text": s["price_min_text"],
                "price_range": s["price_range"],
                "has_subsidy": bool(s["subsidy_count"]),
                "subsidy_count": s["subsidy_count"],
                "max_cap_text": yen(s["max_cap"]) if s["max_cap"] is not None else None,
                "net_min_text": s["net_min_text"],
                "eligible": bool(s["eligible"]),
            }
        )
    return rows


def build_simulation_pages(
    ctx: Ctx,
    *,
    owners_url_fn: Callable[[str], str],
) -> tuple[list[Page], set[str]]:
    """試算・近隣比較ページ（/<pref>/<muni>/simulation/ と /simulation/）を生成する。"""
    from akiya_atlas.pages import (
        _dt,
        _page,
        source_links,
        stats_of,
        trust,
        trust_sources,
        visible_listings,
    )

    ds = ctx.ds
    summaries: dict[str, dict[str, Any]] = {}

    for muni in ds.municipalities:
        all_vis = visible_listings(muni, ds.listings_for(muni), ctx.hidden)
        listings = [ls for ls in all_vis if not ls.is_retired]
        active = [ls for ls in listings if ls.is_active]
        priced_rows = listing_sim_rows(muni, active)
        st = stats_of(active)
        sub_rows = subsidy_sim_rows(muni)
        max_cap = _max_open_cap(sub_rows)
        eligible = _is_muni_eligible(
            muni,
            all_listings=all_vis,
            priced_rows=priced_rows,
            sub_rows=sub_rows,
            hidden=ctx.hidden,
        )
        updated_candidates: list[datetime] = [
            d for d in (_dt(ls.last_seen_at) for ls in listings) if d is not None
        ]
        fetched = ds.last_fetched(muni.id)
        if fetched is not None:
            updated_candidates.append(fetched)
        initial_price_yen = priced_rows[0]["price_yen"] if priced_rows else None
        net_min_yen = (
            max(0, int(initial_price_yen) - (max_cap or 0))
            if initial_price_yen is not None
            else None
        )
        summaries[muni.id] = {
            "active_count": len(active),
            "priced_rows": priced_rows,
            "priced_count": len(priced_rows),
            "stats": st,
            "price_min": st["price_min"],
            "price_min_text": _price_min_text(st),
            "price_range": _price_range_text(priced_rows, st),
            "price_median": st["price_median"],
            "initial_price_yen": initial_price_yen,
            "net_min_yen": net_min_yen,
            "net_min_text": yen(net_min_yen) if net_min_yen is not None else None,
            "sub_rows": sub_rows,
            "subsidy_count": len(sub_rows),
            "max_cap": max_cap,
            "eligible": eligible,
            "has_primary_data": bool(active or sub_rows),
            "updated": max(updated_candidates) if updated_candidates else None,
            "fetched": fetched,
        }

    eligible_munis = [m for m in ds.municipalities if summaries[m.id]["eligible"]]
    eligible_ids = {m.id for m in eligible_munis}
    if not eligible_munis:
        return [], set()

    # hub ページへのフッターリンクを出すため先にフラグを立てる
    ctx.has_simulation_hub = True
    sim_pages: list[Page] = []

    by_pref: dict[str, list[Municipality]] = {}
    muni_id_by_code: dict[str, str] = {}
    for m in ds.municipalities:
        by_pref.setdefault(m.prefecture_slug, []).append(m)
        muni_id_by_code[m.code] = m.id

    for muni in eligible_munis:
        s = summaries[muni.id]
        priced_rows = s["priced_rows"]
        sub_rows = s["sub_rows"]
        sim_subsidies = [r for r in sub_rows if r["cap_yen"] is not None]
        initial_listing = priced_rows[0] if priced_rows else None
        initial_price_yen = initial_listing["price_yen"] if initial_listing else 0
        initial_subsidy = _pick_initial_subsidy(sub_rows)
        initial_cap_yen = initial_subsidy["cap_yen"] if initial_subsidy else 0
        initial_net_yen = max(0, initial_price_yen - initial_cap_yen)

        peers = peer_comparison_rows(
            muni,
            pref_munis=by_pref.get(muni.prefecture_slug, []),
            summaries=summaries,
        )
        peer_ids = {muni.id}
        for p in peers:
            pid = muni_id_by_code.get(p["code"])
            if pid:
                peer_ids.add(pid)
        opp_links = opportunity_sim_rows(
            ds.municipalities,
            summaries,
            exclude_ids=peer_ids,
        )
        summary = title_numeric_summary(
            active_count=s["active_count"],
            priced_rows=priced_rows,
            stats=s["stats"],
            sub_rows=sub_rows,
        )
        title, description = simulation_meta(
            muni,
            active_count=s["active_count"],
            priced_rows=priced_rows,
            stats=s["stats"],
            sub_rows=sub_rows,
        )
        updated_at = s["updated"]
        sim_pages.append(
            _page(
                ctx,
                path=simulation_page_path(muni),
                template="municipality_simulation.html",
                title=title,
                description=description,
                context={
                    "muni": muni,
                    "title_summary": summary,
                    "active_count": s["active_count"],
                    "priced_listings": priced_rows,
                    "price_range": s["price_range"],
                    "subsidies": sub_rows,
                    "sim_subsidies": sim_subsidies,
                    "max_cap_text": yen(s["max_cap"]) if s["max_cap"] is not None else None,
                    "initial_listing": initial_listing,
                    "initial_price_yen": initial_price_yen,
                    "initial_subsidy": initial_subsidy,
                    "initial_cap_yen": initial_cap_yen,
                    "initial_net_yen": initial_net_yen,
                    "peers": peers,
                    "opportunity_links": opp_links,
                    "updated_label": date_ja(updated_at) if updated_at else None,
                    "owners_url": owners_url_fn(muni.prefecture_slug),
                    "allow_adsense": bool(sim_subsidies),
                },
                trust_signals=trust(
                    ctx,
                    sources=source_links(ctx, muni),
                    count=s["active_count"],
                    updated=updated_at,
                ),
                priority=0.7,
                changefreq="weekly",
            )
        )

    # 孤立防止のためのハブページ（/simulation/）
    pref_groups = []
    for slug, name in ds.prefectures():
        pref_eligible = [m for m in by_pref.get(slug, []) if m.id in eligible_ids]
        if not pref_eligible:
            continue
        pref_groups.append(
            {
                "slug": slug,
                "name": name,
                "pref_url": f"/{slug}/",
                "items": [
                    {
                        "code": m.code,
                        "name": m.name,
                        "url": simulation_url_path(m),
                        "simulation_url": simulation_url_path(m),
                        "muni_url": f"/{m.path}",
                        "active_count": summaries[m.id]["active_count"],
                        "priced_count": summaries[m.id]["priced_count"],
                        "price_min_text": summaries[m.id]["price_min_text"],
                        "subsidy_count": summaries[m.id]["subsidy_count"],
                        "has_subsidy": bool(summaries[m.id]["subsidy_count"]),
                        "has_cap": summaries[m.id]["max_cap"] is not None,
                        "max_cap_text": (
                            yen(summaries[m.id]["max_cap"])
                            if summaries[m.id]["max_cap"] is not None
                            else None
                        ),
                        "net_min_text": summaries[m.id]["net_min_text"],
                        "is_opportunity": m.code in OPPORTUNITY_MUNI_CODES,
                    }
                    for m in pref_eligible
                ],
            }
        )

    with_stock_count = sum(1 for m in eligible_munis if summaries[m.id]["active_count"] > 0)
    with_subsidy_count = sum(1 for m in eligible_munis if summaries[m.id]["max_cap"] is not None)
    with_both_count = sum(
        1
        for m in eligible_munis
        if summaries[m.id]["active_count"] > 0 and summaries[m.id]["max_cap"] is not None
    )
    opportunity_items = opportunity_sim_rows(ds.municipalities, summaries)

    all_sources = [link for m in eligible_munis for link in source_links(ctx, m)]
    sim_pages.append(
        _page(
            ctx,
            path=f"{SIMULATION_SUBDIR}/index.html",
            template="simulation_index.html",
            title="市町村別 空き家 実質負担額試算・近隣比較一覧",
            description=(
                f"全国{len(pref_groups)}都道府県・{len(eligible_munis)}市町村の実在物件価格と"
                "自治体補助金（引用上限額）から実質負担額を試算・比較できます。"
            )[:150],
            context={
                "prefectures": pref_groups,
                "total_municipalities": len(eligible_munis),
                "total_prefectures": len(pref_groups),
                "with_stock_count": with_stock_count,
                "with_subsidy_count": with_subsidy_count,
                "with_both_count": with_both_count,
                "opportunity_items": opportunity_items,
            },
            trust_signals=trust(
                ctx,
                sources=trust_sources(all_sources),
                count=len(eligible_munis),
            ),
            priority=0.7,
            changefreq="weekly",
        )
    )
    return sim_pages, eligible_ids
