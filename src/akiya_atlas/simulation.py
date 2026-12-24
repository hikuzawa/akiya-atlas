"""市町村別「実在物件×補助金」実質負担額試算＆近隣比較ページ（EXP-20261217-04）。

すべての数値は既存の抽出済み一次データ（quote-then-parse 済みの物件価格・面積・築年・
補助金の引用上限額）のみを用い、推測値や一般論テキストは生成しない。
"""

from __future__ import annotations

import re
from collections.abc import Callable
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


def simulation_url_path(muni: Municipality) -> str:
    return f"/{muni.path}{SIMULATION_SUBDIR}/"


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


def simulation_meta(
    muni: Municipality,
    *,
    active_count: int,
    priced_rows: list[dict[str, Any]],
    stats: dict[str, Any],
    sub_rows: list[dict[str, Any]],
) -> tuple[str, str]:
    """実在一次データのみに基づく動的 title / meta description（SERP CTR 最適化）。"""
    max_cap = _max_open_cap(sub_rows)
    price_range = _price_range_text(priced_rows, stats)

    if priced_rows and max_cap is not None:
        title = (
            f"{muni.name}の空き家 実質負担額試算"
            f"（物件{active_count}件・補助上限最大{yen(max_cap)}）"
        )
    elif priced_rows:
        title = f"{muni.name}の空き家 実質負担額試算（掲載{active_count}件・{muni.prefecture}）"
    elif max_cap is not None:
        title = (
            f"{muni.name}の空き家補助金・実質負担額試算"
            f"（上限最大{yen(max_cap)}・{muni.prefecture}）"
        )
    else:
        title = f"{muni.name}の空き家 実質負担額試算・近隣比較（{muni.prefecture}）"

    parts: list[str] = [f"{muni.prefecture}{muni.name}の空き家一次データ試算。"]
    if priced_rows and price_range:
        parts.append(f"掲載{active_count}件（売買{price_range}）。")
    elif active_count:
        parts.append(f"掲載{active_count}件。")
    else:
        parts.append("物件は公式ページで確認。")

    if max_cap is not None:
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
        rows.append(
            {
                "name": target.name,
                "is_current": target.id == muni.id,
                "muni_url": f"/{target.path}",
                "sim_url": simulation_url_path(target) if s["eligible"] else None,
                "active_count": s["active_count"],
                "crawled": target.crawled,
                "price_range": s["price_range"],
                "price_median": yen(s["price_median"]) if s["price_median"] is not None else None,
                "subsidy_count": s["subsidy_count"],
                "max_cap_text": yen(s["max_cap"]) if s["max_cap"] is not None else None,
                "bank_url": target.bank_url,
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
        summaries[muni.id] = {
            "active_count": len(active),
            "priced_rows": priced_rows,
            "priced_count": len(priced_rows),
            "stats": st,
            "price_range": _price_range_text(priced_rows, st),
            "price_median": st["price_median"],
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
    for m in ds.municipalities:
        by_pref.setdefault(m.prefecture_slug, []).append(m)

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
                    "updated_label": date_ja(updated_at) if updated_at else None,
                    "owners_url": owners_url_fn(muni.prefecture_slug),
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
                        "name": m.name,
                        "url": simulation_url_path(m),
                        "active_count": summaries[m.id]["active_count"],
                        "max_cap_text": (
                            yen(summaries[m.id]["max_cap"])
                            if summaries[m.id]["max_cap"] is not None
                            else None
                        ),
                    }
                    for m in pref_eligible
                ],
            }
        )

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
