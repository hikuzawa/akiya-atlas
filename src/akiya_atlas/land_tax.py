"""空き家・土地の固定資産税（住宅用地特例解除・更地比較）＆土地活用10年収支試算（/land-tax/）。

税額計算は地方税法・空家等対策特別措置法の標準的な枠組みに基づく決定的な計算式のみを使用し、
自治体の解体・改修補助上限額は `data/sources/` の原文引用（quote-then-parse）から集計した
実在データのみを表示する（推測値・架空の統計値は含めない）。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from sitemill.build.site import yen
from sitemill.models import Page

from akiya_atlas import affiliates
from akiya_atlas.simulation import parse_subsidy_cap_yen

if TYPE_CHECKING:
    from akiya_atlas.pages import Ctx

LAND_TAX_PATH = "land-tax/index.html"
LAND_TAX_URL = "/land-tax/"

STANDARD_FIXED_ASSET_TAX_RATE = 0.014  # 固定資産税 標準税率 1.4%
STANDARD_CITY_PLANNING_TAX_RATE = 0.003  # 都市計画税 制限税率 0.3%
VACANT_LAND_BURDEN_CAP_RATIO = 0.70  # 非住宅用地・特例解除時の負担調整上限目安 70%


def _payback_years(initial_net: int, annual_cf: int) -> float | None:
    if initial_net <= 0:
        return 0.0
    if annual_cf <= 0:
        return None
    return round(initial_net / annual_cf, 1)


def _signed_yen_ja(amount: int) -> str:
    if amount == 0:
        return "0円"
    sign = "+" if amount > 0 else "−"
    return f"{sign}{yen(abs(amount))}"


def calculate_property_tax_scenarios(
    *,
    land_m2: float = 200.0,
    land_eval_yen: int = 10_000_000,
    floor_m2: float = 100.0,
    house_eval_yen: int = 1_500_000,
    has_city_tax: bool = True,
    annual_maint_yen: int = 60_000,
    demo_cost_yen: int = 1_800_000,
    demo_subsidy_yen: int = 0,
    reno_cost_yen: int = 2_500_000,
    reno_subsidy_yen: int = 0,
    reno_monthly_rent_yen: int = 55_000,
    landuse_init_cost_yen: int = 400_000,
    landuse_monthly_rev_yen: int = 35_000,
    landuse_is_residential: bool = False,
    expense_buffer_pct: float = 0.15,
) -> dict[str, Any]:
    """法定標準税率と住宅用地特例（1/6・1/3）から4シナリオの10年収支を決定的に算出する。"""
    l_m2 = max(0.0, float(land_m2))
    l_eval = max(0, int(land_eval_yen))
    f_m2 = max(0.0, float(floor_m2))
    h_eval = max(0, int(house_eval_yen))
    maint = max(0, int(annual_maint_yen))
    demo_cost = max(0, int(demo_cost_yen))
    demo_sub = max(0, int(demo_subsidy_yen))
    reno_cost = max(0, int(reno_cost_yen))
    reno_sub = max(0, int(reno_subsidy_yen))
    reno_rent = max(0, int(reno_monthly_rent_yen))
    lu_init = max(0, int(landuse_init_cost_yen))
    lu_rev = max(0, int(landuse_monthly_rev_yen))
    buf = min(0.8, max(0.0, float(expense_buffer_pct)))

    if l_m2 > 0.0 and f_m2 > 0.0:
        max_res_m2 = 10.0 * f_m2
        res_m2 = min(l_m2, max_res_m2)
        small_m2 = min(res_m2, 200.0)
        general_m2 = max(0.0, res_m2 - 200.0)
        non_res_m2 = max(0.0, l_m2 - res_m2)
        fixed_ratio = (
            (small_m2 / l_m2) / 6.0
            + (general_m2 / l_m2) / 3.0
            + (non_res_m2 / l_m2) * VACANT_LAND_BURDEN_CAP_RATIO
        )
        city_ratio = (
            (small_m2 / l_m2) / 3.0
            + (general_m2 / l_m2) * (2.0 / 3.0)
            + (non_res_m2 / l_m2) * VACANT_LAND_BURDEN_CAP_RATIO
        )
        fixed_land_res = int(l_eval * fixed_ratio * STANDARD_FIXED_ASSET_TAX_RATE + 1e-6)
        city_land_res = (
            int(l_eval * city_ratio * STANDARD_CITY_PLANNING_TAX_RATE + 1e-6)
            if has_city_tax
            else 0
        )
    else:
        small_m2 = 0.0
        general_m2 = 0.0
        non_res_m2 = l_m2
        fixed_land_res = int(
            l_eval * VACANT_LAND_BURDEN_CAP_RATIO * STANDARD_FIXED_ASSET_TAX_RATE + 1e-6
        )
        city_land_res = (
            int(l_eval * VACANT_LAND_BURDEN_CAP_RATIO * STANDARD_CITY_PLANNING_TAX_RATE + 1e-6)
            if has_city_tax
            else 0
        )

    fixed_land_vacant = int(
        l_eval * VACANT_LAND_BURDEN_CAP_RATIO * STANDARD_FIXED_ASSET_TAX_RATE + 1e-6
    )
    city_land_vacant = (
        int(l_eval * VACANT_LAND_BURDEN_CAP_RATIO * STANDARD_CITY_PLANNING_TAX_RATE + 1e-6)
        if has_city_tax
        else 0
    )

    land_res = fixed_land_res + city_land_res
    land_vacant = fixed_land_vacant + city_land_vacant
    house_rate = STANDARD_FIXED_ASSET_TAX_RATE + (
        STANDARD_CITY_PLANNING_TAX_RATE if has_city_tax else 0.0
    )
    house_tax = int(h_eval * house_rate + 1e-6)

    keep_normal_tax = land_res + house_tax
    keep_normal_cf = -(keep_normal_tax + maint)
    keep_normal_10y = 10 * keep_normal_cf

    keep_revoked_tax = land_vacant + house_tax
    keep_revoked_cf = -(keep_revoked_tax + maint)
    keep_revoked_10y = 10 * keep_revoked_cf
    land_tax_diff = land_vacant - land_res
    land_fixed_multiplier = (
        round(fixed_land_vacant / fixed_land_res, 1) if fixed_land_res > 0 else 0.0
    )
    land_total_multiplier = round(land_vacant / land_res, 1) if land_res > 0 else 0.0

    reno_init_net = max(0, reno_cost - reno_sub)
    reno_tax = land_res + house_tax
    reno_net_rent = int(round(reno_rent * 12 * (1.0 - buf)))
    reno_cf = reno_net_rent - reno_tax
    reno_10y = 10 * reno_cf - reno_init_net

    lu_init_net = max(0, demo_cost - demo_sub) + lu_init
    lu_tax = land_res if landuse_is_residential else land_vacant
    lu_net_rev = int(round(lu_rev * 12 * (1.0 - buf)))
    lu_cf = lu_net_rev - lu_tax
    lu_10y = 10 * lu_cf - lu_init_net

    return {
        "inputs": {
            "land_m2": l_m2,
            "land_eval_yen": l_eval,
            "floor_m2": f_m2,
            "house_eval_yen": h_eval,
            "has_city_tax": has_city_tax,
            "annual_maint_yen": maint,
            "demo_cost_yen": demo_cost,
            "demo_subsidy_yen": demo_sub,
            "reno_cost_yen": reno_cost,
            "reno_subsidy_yen": reno_sub,
            "reno_monthly_rent_yen": reno_rent,
            "landuse_init_cost_yen": lu_init,
            "landuse_monthly_rev_yen": lu_rev,
            "landuse_is_residential": landuse_is_residential,
            "expense_buffer_pct": buf,
        },
        "areas": {
            "small_m2": round(small_m2, 1),
            "general_m2": round(general_m2, 1),
            "non_res_m2": round(non_res_m2, 1),
        },
        "taxes": {
            "fixed_land_res": fixed_land_res,
            "city_land_res": city_land_res,
            "land_res": land_res,
            "fixed_land_vacant": fixed_land_vacant,
            "city_land_vacant": city_land_vacant,
            "land_vacant": land_vacant,
            "house_tax": house_tax,
            "land_tax_diff": land_tax_diff,
            "land_fixed_multiplier": land_fixed_multiplier,
            "land_total_multiplier": land_total_multiplier,
        },
        "scenarios": {
            "keep_normal": {
                "label": "① 現状維持（住宅用地特例あり）",
                "annual_tax": keep_normal_tax,
                "initial_net": 0,
                "annual_cf": keep_normal_cf,
                "ten_year_net": keep_normal_10y,
                "ten_year_text": _signed_yen_ja(keep_normal_10y),
                "annual_cf_text": _signed_yen_ja(keep_normal_cf),
                "payback_years": None,
            },
            "keep_revoked": {
                "label": "② 放置リスク（管理不全・特定空家で特例解除）",
                "annual_tax": keep_revoked_tax,
                "initial_net": 0,
                "annual_cf": keep_revoked_cf,
                "ten_year_net": keep_revoked_10y,
                "ten_year_text": _signed_yen_ja(keep_revoked_10y),
                "annual_cf_text": _signed_yen_ja(keep_revoked_cf),
                "payback_years": None,
            },
            "renovate_rent": {
                "label": "③ 改修して賃貸活用（特例1/6維持）",
                "annual_tax": reno_tax,
                "initial_net": reno_init_net,
                "annual_cf": reno_cf,
                "ten_year_net": reno_10y,
                "ten_year_text": _signed_yen_ja(reno_10y),
                "annual_cf_text": _signed_yen_ja(reno_cf),
                "payback_years": _payback_years(reno_init_net, reno_cf),
            },
            "demolish_landuse": {
                "label": "④ 解体して土地活用（家屋税0円）",
                "annual_tax": lu_tax,
                "initial_net": lu_init_net,
                "annual_cf": lu_cf,
                "ten_year_net": lu_10y,
                "ten_year_text": _signed_yen_ja(lu_10y),
                "annual_cf_text": _signed_yen_ja(lu_cf),
                "payback_years": _payback_years(lu_init_net, lu_cf),
            },
        },
    }


def collect_prefecture_subsidy_benchmarks(ctx: Ctx) -> list[dict[str, Any]]:
    """都道府県ごとに抽出済みの解体・改修補助金（募集終了を除く）の件数と引用上限最大値を集計する。"""
    benchmarks: list[dict[str, Any]] = []
    for slug, name in ctx.ds.prefectures():
        munis = ctx.ds.municipalities_in(slug)
        demo_count = 0
        reno_count = 0
        demo_max_yen: int | None = None
        reno_max_yen: int | None = None
        demo_example: dict[str, str] | None = None
        reno_example: dict[str, str] | None = None

        for muni in munis:
            for sub in muni.subsidies:
                if sub.closed:
                    continue
                cap = parse_subsidy_cap_yen(sub.amount_text)
                if sub.kind == "解体":
                    demo_count += 1
                    if cap is not None and (demo_max_yen is None or cap > demo_max_yen):
                        demo_max_yen = cap
                        demo_example = {
                            "muni": muni.name,
                            "name": sub.name,
                            "quote": sub.amount_text or "",
                            "url": sub.url,
                        }
                elif sub.kind == "改修":
                    reno_count += 1
                    if cap is not None and (reno_max_yen is None or cap > reno_max_yen):
                        reno_max_yen = cap
                        reno_example = {
                            "muni": muni.name,
                            "name": sub.name,
                            "quote": sub.amount_text or "",
                            "url": sub.url,
                        }

        benchmarks.append(
            {
                "slug": slug,
                "name": name,
                "owners_pref_url": f"/owners/{slug}/",
                "demo_count": demo_count,
                "demo_max_yen": demo_max_yen,
                "demo_max_text": yen(demo_max_yen) if demo_max_yen is not None else None,
                "demo_example": demo_example,
                "reno_count": reno_count,
                "reno_max_yen": reno_max_yen,
                "reno_max_text": yen(reno_max_yen) if reno_max_yen is not None else None,
                "reno_example": reno_example,
            }
        )
    return benchmarks


def build_land_tax_page(
    ctx: Ctx,
    *,
    _page_fn: Callable[..., Page],
    trust_fn: Callable[..., Any],
    trust_sources_fn: Callable[..., list[Any]],
    all_sources: list[Any],
) -> Page:
    """/land-tax/ の固定資産税・土地活用10年収支シミュレーターページを生成する。"""
    default_calc = calculate_property_tax_scenarios()
    pref_benchmarks = collect_prefecture_subsidy_benchmarks(ctx)
    total_demo = sum(int(p["demo_count"]) for p in pref_benchmarks)
    total_reno = sum(int(p["reno_count"]) for p in pref_benchmarks)

    landuse_offers = affiliates.offers_for("land-tax-landuse")
    reno_offers = affiliates.offers_for("land-tax-renovation")
    pending_landuse = [
        o for o in affiliates.offers_for("land-tax-landuse", include_pending=True) if not o.ready
    ]
    pending_reno = [
        o
        for o in affiliates.offers_for("land-tax-renovation", include_pending=True)
        if not o.ready
    ]

    return _page_fn(
        ctx,
        path=LAND_TAX_PATH,
        template="land_tax.html",
        title="空き家・土地の固定資産税（特例解除・更地比較）＆土地活用10年収支シミュレーター",
        description=(
            "空き家の住宅用地特例（1/6軽減）と管理不全空家・更地化による固定資産税の変化、"
            "都道府県別の解体・改修補助上限を反映した10年収支を試算・比較できます。"
        ),
        context={
            "default_calc": default_calc,
            "pref_benchmarks": pref_benchmarks,
            "pref_benchmarks_json": json.dumps(pref_benchmarks, ensure_ascii=False),
            "total_demo_subsidies": total_demo,
            "total_reno_subsidies": total_reno,
            "slots": {
                "land-tax-landuse": landuse_offers,
                "land-tax-renovation": reno_offers,
            },
            "pending_landuse": pending_landuse,
            "pending_renovation": pending_reno,
            "ad_offers": affiliates.page_offers(LAND_TAX_URL),
        },
        trust_signals=trust_fn(
            ctx,
            sources=trust_sources_fn(all_sources),
            count=total_demo + total_reno,
        ),
        priority=0.85,
        changefreq="weekly",
    )
