"""統合アクセス解析レポートデータ構築（Cloudflare RUM + GA4 + Search Console + アフィリエイト枠）。

日次・週次・月次の期間計算（JST基準）と、前期比較・時間帯傾向・ページ種別分析・改善候補の抽出を行う。
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sitemill.settings import Workspace

from akiya_atlas import affiliates
from akiya_atlas.analytics_clients import (
    JST,
    Ga4WindowStats,
    RumWindowStats,
    SearchPageStat,
    SearchQueryStat,
    SearchWindowStats,
    fetch_cloudflare_rum,
    fetch_ga4_report,
    read_search_console_window,
)

ReportType = Literal["daily", "weekly", "monthly"]
ReportRangeMode = Literal["previous", "current"]


@dataclass(frozen=True)
class ReportPeriodRange:
    """集計対象期間と前期比較期間（すべて JST 日付）。"""

    report_type: ReportType
    mode: ReportRangeMode
    period_key: str
    start_day: date
    end_day: date
    prev_start_day: date
    prev_end_day: date
    period_label_ja: str
    previous_label_ja: str


@dataclass
class AiImprovementProposal:
    """AI アナリストが提示する具体的な改修案。"""

    id: str
    title: str
    reason: str
    expected_impact: str
    reply_hint: str


@dataclass
class AiAnalystCommentary:
    """レポートに添える AI 総評と改善提案①②③。"""

    provider: str  # "agy-cli" | "anthropic-api" | "gemini-api" | "rule-based"
    headline: str
    detailed_analysis: str
    proposals: list[AiImprovementProposal] = field(default_factory=list)


@dataclass
class KpiSummary:
    """レポート冒頭の主要 KPI 4カード用データ。"""

    traffic_source_label: str  # "GA4" | "Cloudflare RUM" | "計測待機中"
    page_views: int = 0
    unique_visitors: int = 0
    prev_page_views: int = 0
    pv_delta_pct: float | None = None

    search_clicks: int = 0
    search_impressions: int = 0
    search_ctr_pct: float = 0.0
    search_avg_position: float = 0.0
    prev_search_clicks: int = 0
    search_clicks_delta_pct: float | None = None
    search_lag_note: str = ""

    owners_pv: int = 0
    owners_reach_pct: float = 0.0
    official_link_clicks: int = 0
    owner_cta_clicks: int = 0
    prev_owners_pv: int = 0
    owners_delta_pct: float | None = None

    ad_clicks: int = 0
    owners_ad_ctr_pct: float = 0.0
    prev_ad_clicks: int = 0
    ad_clicks_delta_pct: float | None = None


@dataclass
class HourlySlot:
    """JST 0〜23時の時間帯別アクセス。"""

    hour: int
    page_views: int = 0


@dataclass
class PageTrafficRow:
    """人気ページランキング行（PV + Search Console 指標統合）。"""

    path: str
    kind_label: str
    page_views: int
    search_impressions: int = 0
    search_clicks: int = 0
    search_ctr_pct: float = 0.0
    search_position: float = 0.0


@dataclass
class PlacementClickRow:
    """アフィリエイト案件・配置枠別のクリック集計行。"""

    offer_id: str
    offer_label: str
    advertiser: str
    placement_id: str
    url_path: str
    clicks: int
    share_pct: float


@dataclass
class DeviceBreakdown:
    """デバイス比率。"""

    mobile: int = 0
    desktop: int = 0
    tablet: int = 0
    mobile_pct: float = 0.0
    desktop_pct: float = 0.0
    tablet_pct: float = 0.0


@dataclass
class ReferrerRow:
    """流入元ホスト・チャネル集計。"""

    source: str
    label_ja: str
    count: int
    share_pct: float


@dataclass
class AnalyticsReportData:
    """HTMLメール・CLIプレビュー・AI分析で共有する統合レポートデータ。"""

    report_type: ReportType
    period_key: str
    period_label_ja: str
    previous_label_ja: str
    generated_at_ja: str
    site_url: str
    site_name: str
    sources_status: dict[str, str]
    kpi: KpiSummary
    insights: list[str]
    hourly_jst: list[HourlySlot]
    peak_hour: int
    peak_hour_pv: int
    peak_hour_share_pct: float
    top_pages: list[PageTrafficRow]
    page_kind_shares: list[tuple[str, int, float]]
    low_ctr_pages: list[SearchPageStat]
    top_queries: list[SearchQueryStat]
    placements: list[PlacementClickRow]
    devices: DeviceBreakdown
    referrers: list[ReferrerRow]
    indexed_urls: int
    inspected_urls: int
    submitted_urls: int
    not_indexed_top: list[tuple[str, int]]
    ai_commentary: AiAnalystCommentary | None = None


def resolve_report_period_range(
    report_type: ReportType,
    mode: ReportRangeMode = "previous",
    now_utc: datetime | None = None,
) -> ReportPeriodRange:
    """JST 現在時刻から日次・週次・月次の対象期間と前期比較期間を算出する。"""
    now_jst = (now_utc or datetime.now(UTC)).astimezone(JST)
    today = now_jst.date()

    if report_type == "daily":
        target = today if mode == "current" else today - timedelta(days=1)
        prev = target - timedelta(days=1)
        return ReportPeriodRange(
            report_type="daily",
            mode=mode,
            period_key=target.isoformat(),
            start_day=target,
            end_day=target,
            prev_start_day=prev,
            prev_end_day=prev,
            period_label_ja=target.strftime("%Y/%m/%d"),
            previous_label_ja=prev.strftime("%m/%d"),
        )

    if report_type == "weekly":
        # 月曜始まりの週
        this_monday = today - timedelta(days=today.weekday())
        if mode == "current":
            start = this_monday
            end = today
            span = (end - start).days + 1
            prev_start = start - timedelta(days=7)
            prev_end = prev_start + timedelta(days=span - 1)
        else:
            start = this_monday - timedelta(days=7)
            end = this_monday - timedelta(days=1)
            prev_start = start - timedelta(days=7)
            prev_end = end - timedelta(days=7)
        iso_year, iso_week, _ = start.isocalendar()
        return ReportPeriodRange(
            report_type="weekly",
            mode=mode,
            period_key=f"{iso_year}-W{iso_week:02d}" + ("-cur" if mode == "current" else ""),
            start_day=start,
            end_day=end,
            prev_start_day=prev_start,
            prev_end_day=prev_end,
            period_label_ja=f"{start:%Y/%m/%d}〜{end:%m/%d}",
            previous_label_ja=f"{prev_start:%m/%d}〜{prev_end:%m/%d}",
        )

    # monthly
    if mode == "current":
        start = today.replace(day=1)
        end = today
        prev_month_end = start - timedelta(days=1)
        prev_start = prev_month_end.replace(day=1)
        prev_day_num = min(today.day, calendar.monthrange(prev_start.year, prev_start.month)[1])
        prev_end = prev_start.replace(day=prev_day_num)
    else:
        first_this = today.replace(day=1)
        end = first_this - timedelta(days=1)
        start = end.replace(day=1)
        prev_end = start - timedelta(days=1)
        prev_start = prev_end.replace(day=1)

    return ReportPeriodRange(
        report_type="monthly",
        mode=mode,
        period_key=f"{start:%Y-%m}" + ("-cur" if mode == "current" else ""),
        start_day=start,
        end_day=end,
        prev_start_day=prev_start,
        prev_end_day=prev_end,
        period_label_ja=f"{start:%Y年%m月} ({start:%m/%d}〜{end:%m/%d})",
        previous_label_ja=f"{prev_start:%Y年%m月}",
    )


def _calc_delta_pct(current: int, previous: int) -> float | None:
    if previous <= 0:
        return None if current > 0 else 0.0
    return round((current - previous) / previous * 100, 1)


def classify_page_kind(path: str) -> str:
    """URL パスから空き家アトラスのページ種別名を返す。"""
    clean = path.split("?", 1)[0]
    if clean in ("/", "/index.html"):
        return "トップ"
    if clean == "/owners/" or clean.startswith("/owners/"):
        return "所有者向け"
    if clean.startswith("/go/"):
        return "広告転送"
    if clean == "/data/" or clean.startswith("/data/"):
        return "出典一覧"
    if clean == "/about/" or clean.startswith("/about/"):
        return "運営者情報"
    segs = [s for s in clean.strip("/").split("/") if s]
    if len(segs) == 1:
        return "都道府県"
    if len(segs) == 2:
        return "市町村"
    if len(segs) >= 3:
        return "物件詳細"
    return "その他"


def _label_referrer(raw: str) -> str:
    low = raw.lower()
    if low in ("(direct)", "direct", "(none)"):
        return "直接流入 / ブックマーク"
    if "google." in low or low == "google":
        return f"Google 検索 ({raw})"
    if "yahoo." in low or low == "yahoo":
        return f"Yahoo! 検索 ({raw})"
    if "bing." in low or low == "bing":
        return f"Bing 検索 ({raw})"
    if "t.co" in low or "twitter" in low or "x.com" in low:
        return f"X / Twitter ({raw})"
    return raw


def _count_ad_clicks(rum: RumWindowStats, ga4: Ga4WindowStats) -> tuple[int, dict[str, int]]:
    """案件・枠別の `/go/` クリック数を集計する。"""
    per_path: dict[str, int] = {}
    targets = affiliates.go_targets()
    for t in targets:
        rum_n = rum.by_path.get(t.url_path, 0)
        ga_n = ga4.by_path.get(t.url_path, 0)
        per_path[t.url_path] = max(rum_n, ga_n)

    # 宣言外の /go/ パスがあれば加算
    for src_map in (rum.by_path, ga4.by_path):
        for p, n in src_map.items():
            if p.startswith("/go/") and p not in per_path:
                per_path[p] = max(per_path.get(p, 0), n)

    total_by_path = sum(per_path.values())
    ev_clicks = max(
        ga4.events.get("affiliate_click", 0),
        ga4.events.get("affiliate_redirect", 0),
    )
    return max(total_by_path, ev_clicks), per_path


def build_analytics_report_data(
    ws: Workspace,
    report_type: ReportType = "daily",
    mode: ReportRangeMode = "previous",
    *,
    now_utc: datetime | None = None,
    with_ai: bool = True,
    rum_override: tuple[RumWindowStats, RumWindowStats] | None = None,
    ga4_override: tuple[Ga4WindowStats, Ga4WindowStats] | None = None,
    gsc_override: tuple[SearchWindowStats, SearchWindowStats] | None = None,
) -> AnalyticsReportData:
    """全データソースを統合してレポート用データ構造を生成する。"""
    rng = resolve_report_period_range(report_type, mode, now_utc)
    now_jst = (now_utc or datetime.now(UTC)).astimezone(JST)

    rum_now, rum_prev = rum_override or (
        fetch_cloudflare_rum(ws, rng.start_day, rng.end_day),
        fetch_cloudflare_rum(ws, rng.prev_start_day, rng.prev_end_day),
    )
    ga4_now, ga4_prev = ga4_override or (
        fetch_ga4_report(ws, rng.start_day, rng.end_day),
        fetch_ga4_report(ws, rng.prev_start_day, rng.prev_end_day),
    )
    gsc_now, gsc_prev = gsc_override or (
        read_search_console_window(ws, rng.start_day, rng.end_day),
        read_search_console_window(ws, rng.prev_start_day, rng.prev_end_day),
    )

    # Search Console は 2〜3 日の確定遅延があるため、日次で未確定 0 件なら直近確定 7 日を参考取得
    search_lag_note = ""
    if (
        report_type == "daily"
        and gsc_now.impressions == 0
        and gsc_now.latest_available_day
        and gsc_now.latest_available_day < rng.start_day.isoformat()
    ):
        latest_d = date.fromisoformat(gsc_now.latest_available_day)
        fallback_gsc = read_search_console_window(ws, latest_d - timedelta(days=6), latest_d)
        search_lag_note = (
            f"※GSCは2〜3日確定遅延のため最新確定日({gsc_now.latest_available_day})"
            "時点の検索語・改善候補を併記"
        )
        gsc_now.top_queries = fallback_gsc.top_queries
        gsc_now.low_ctr_pages = fallback_gsc.low_ctr_pages

    # 主軸ソースの決定（GA4 が稼働して値があるか RUM 未設定なら GA4、それ以外は RUM）
    use_ga4_primary = ga4_now.status == "ok" and (
        ga4_now.page_views > 0 or rum_now.status != "ok"
    )
    if use_ga4_primary:
        traffic_label = "GA4"
        pv_now = ga4_now.page_views
        uu_now = ga4_now.active_users
        pv_prev = ga4_prev.page_views
        path_counts = dict(ga4_now.by_path)
        prev_path_counts = dict(ga4_prev.by_path)
        hourly_map = dict(ga4_now.hourly_jst)
        dev_map = dict(ga4_now.devices)
        ref_map = dict(ga4_now.referrers)
    elif rum_now.status == "ok":
        traffic_label = "Cloudflare RUM"
        pv_now = rum_now.page_views
        uu_now = rum_now.visits
        pv_prev = rum_prev.page_views
        path_counts = dict(rum_now.by_path)
        prev_path_counts = dict(rum_prev.by_path)
        hourly_map = dict(rum_now.hourly_jst)
        dev_map = dict(rum_now.devices)
        ref_map = dict(rum_now.referrers)
    else:
        traffic_label = "計測待機中"
        pv_now = 0
        uu_now = 0
        pv_prev = 0
        path_counts = {}
        prev_path_counts = {}
        hourly_map = dict.fromkeys(range(24), 0)
        dev_map = {}
        ref_map = {}

    owners_pv = sum(
        n for p, n in path_counts.items() if p == "/owners/" or p.startswith("/owners/")
    )
    prev_owners_pv = sum(
        n for p, n in prev_path_counts.items() if p == "/owners/" or p.startswith("/owners/")
    )
    owners_reach_pct = round(owners_pv / pv_now * 100, 1) if pv_now else 0.0

    ad_clicks_now, ad_per_path = _count_ad_clicks(rum_now, ga4_now)
    ad_clicks_prev, _ = _count_ad_clicks(rum_prev, ga4_prev)
    owners_ad_ctr_pct = round(ad_clicks_now / owners_pv * 100, 1) if owners_pv else 0.0

    kpi = KpiSummary(
        traffic_source_label=traffic_label,
        page_views=pv_now,
        unique_visitors=uu_now,
        prev_page_views=pv_prev,
        pv_delta_pct=_calc_delta_pct(pv_now, pv_prev),
        search_clicks=gsc_now.clicks,
        search_impressions=gsc_now.impressions,
        search_ctr_pct=gsc_now.ctr_pct,
        search_avg_position=gsc_now.avg_position,
        prev_search_clicks=gsc_prev.clicks,
        search_clicks_delta_pct=_calc_delta_pct(gsc_now.clicks, gsc_prev.clicks),
        search_lag_note=search_lag_note,
        owners_pv=owners_pv,
        owners_reach_pct=owners_reach_pct,
        official_link_clicks=ga4_now.events.get("official_link_click", 0),
        owner_cta_clicks=ga4_now.events.get("owner_cta_click", 0),
        prev_owners_pv=prev_owners_pv,
        owners_delta_pct=_calc_delta_pct(owners_pv, prev_owners_pv),
        ad_clicks=ad_clicks_now,
        owners_ad_ctr_pct=owners_ad_ctr_pct,
        prev_ad_clicks=ad_clicks_prev,
        ad_clicks_delta_pct=_calc_delta_pct(ad_clicks_now, ad_clicks_prev),
    )

    # 時間帯分布
    hourly_slots = [HourlySlot(hour=h, page_views=hourly_map.get(h, 0)) for h in range(24)]
    total_hourly = sum(s.page_views for s in hourly_slots)
    peak_slot = max(hourly_slots, key=lambda s: s.page_views)
    peak_share = round(peak_slot.page_views / total_hourly * 100, 1) if total_hourly else 0.0

    # ページ種別シェア & 人気ページ TOP 10
    kind_totals: dict[str, int] = {}
    for p, n in path_counts.items():
        if p.startswith("/go/"):
            continue
        k = classify_page_kind(p)
        kind_totals[k] = kind_totals.get(k, 0) + n
    non_go_total = sum(kind_totals.values())
    page_kind_shares = [
        (k, n, round(n / non_go_total * 100, 1) if non_go_total else 0.0)
        for k, n in sorted(kind_totals.items(), key=lambda kv: -kv[1])
    ]

    # パス別PVがない場合（Cloudflare/GA4未設定時）でもGSCのクリック・表示上位ページを出す
    candidate_paths = {p for p in path_counts if not p.startswith("/go/")} | set(gsc_now.by_path)
    page_rows: list[PageTrafficRow] = []
    for p in candidate_paths:
        g = gsc_now.by_path.get(p)
        page_rows.append(
            PageTrafficRow(
                path=p,
                kind_label=classify_page_kind(p),
                page_views=path_counts.get(p, 0),
                search_impressions=g.impressions if g else 0,
                search_clicks=g.clicks if g else 0,
                search_ctr_pct=g.ctr_pct if g else 0.0,
                search_position=g.position if g else 0.0,
            )
        )
    top_pages = sorted(
        page_rows,
        key=lambda r: (-r.page_views, -r.search_clicks, -r.search_impressions, r.path),
    )[:10]

    # アフィリエイト枠別集計（公開中の全枠を0回でも表示）
    placements: list[PlacementClickRow] = []
    targets = affiliates.go_targets()
    total_target_clicks = sum(ad_per_path.get(t.url_path, 0) for t in targets)
    for t in targets:
        c = ad_per_path.get(t.url_path, 0)
        placements.append(
            PlacementClickRow(
                offer_id=t.offer.id,
                offer_label=t.offer.label,
                advertiser=t.offer.advertiser,
                placement_id=t.placement.id,
                url_path=t.url_path,
                clicks=c,
                share_pct=round(c / total_target_clicks * 100, 1) if total_target_clicks else 0.0,
            )
        )
    placements.sort(key=lambda r: (-r.clicks, r.offer_id, r.placement_id))

    # デバイス比率
    mob = dev_map.get("mobile", 0)
    dsk = dev_map.get("desktop", 0)
    tab = dev_map.get("tablet", 0)
    dev_total = mob + dsk + tab
    devices = DeviceBreakdown(
        mobile=mob,
        desktop=dsk,
        tablet=tab,
        mobile_pct=round(mob / dev_total * 100, 1) if dev_total else 0.0,
        desktop_pct=round(dsk / dev_total * 100, 1) if dev_total else 0.0,
        tablet_pct=round(tab / dev_total * 100, 1) if dev_total else 0.0,
    )

    # 流入元 TOP 6
    ref_total = sum(ref_map.values())
    referrers = [
        ReferrerRow(
            source=src,
            label_ja=_label_referrer(src),
            count=cnt,
            share_pct=round(cnt / ref_total * 100, 1) if ref_total else 0.0,
        )
        for src, cnt in sorted(ref_map.items(), key=lambda kv: -kv[1])[:6]
    ]

    sources_status = {
        "cloudflare_rum": rum_now.status + (f" ({rum_now.error})" if rum_now.error else ""),
        "ga4": ga4_now.status + (f" ({ga4_now.error})" if ga4_now.error else ""),
        "search_console": gsc_now.status,
    }

    insights = _build_insights(kpi, gsc_now, page_kind_shares, sources_status)

    report_data = AnalyticsReportData(
        report_type=report_type,
        period_key=rng.period_key,
        period_label_ja=rng.period_label_ja,
        previous_label_ja=rng.previous_label_ja,
        generated_at_ja=now_jst.strftime("%Y/%m/%d %H:%M JST"),
        site_url=ws.site.base_url,
        site_name=ws.site.name,
        sources_status=sources_status,
        kpi=kpi,
        insights=insights,
        hourly_jst=hourly_slots,
        peak_hour=peak_slot.hour,
        peak_hour_pv=peak_slot.page_views,
        peak_hour_share_pct=peak_share,
        top_pages=top_pages,
        page_kind_shares=page_kind_shares,
        low_ctr_pages=gsc_now.low_ctr_pages,
        top_queries=gsc_now.top_queries,
        placements=placements,
        devices=devices,
        referrers=referrers,
        indexed_urls=gsc_now.indexed_urls,
        inspected_urls=gsc_now.inspected_urls,
        submitted_urls=gsc_now.submitted_urls,
        not_indexed_top=gsc_now.not_indexed_top,
    )

    if with_ai:
        from akiya_atlas.ai_analyst import generate_ai_report_commentary

        report_data.ai_commentary = generate_ai_report_commentary(ws, report_data)

    return report_data


def _build_insights(
    kpi: KpiSummary,
    gsc: SearchWindowStats,
    kind_shares: list[tuple[str, int, float]],
    sources_status: dict[str, str],
) -> list[str]:
    """数値から自動で読み取れるハイライト箇条書きを作る。"""
    lines: list[str] = []
    active_sources = [k for k, v in sources_status.items() if v.startswith("ok")]
    lines.append(
        f"有効データソース: {', '.join(active_sources) if active_sources else 'ローカル記録のみ'}"
        f"（主軸PV集計: {kpi.traffic_source_label}）"
    )
    if kind_shares:
        top_k, top_n, top_pct = kind_shares[0]
        lines.append(
            f"最も閲覧されているページ種別は「{top_k}」"
            f"（{top_n:,} PV / 全体の {top_pct}%）です。"
        )
    if kpi.page_views > 0:
        lines.append(
            f"広告枠のある `/owners/` への到達率は {kpi.owners_reach_pct}%"
            f"（{kpi.owners_pv:,} / {kpi.page_views:,} PV）、"
            f"広告転送クリックは {kpi.ad_clicks} 回です。"
        )
    if kpi.official_link_clicks > 0:
        lines.append(
            "自治体の一次情報（空き家バンク公式・補助制度）への送客クリックが "
            f"{kpi.official_link_clicks:,} 回発生しています。"
        )
    if gsc.inspected_urls > 0:
        idx_pct = round(gsc.indexed_urls / gsc.inspected_urls * 100, 1)
        lines.append(
            f"Search Console URL検査の進捗: 検査済み {gsc.inspected_urls:,} 件中 "
            f"{gsc.indexed_urls:,} 件（{idx_pct}%）がインデックス登録済みです。"
        )
    if kpi.search_lag_note:
        lines.append(kpi.search_lag_note)
    return lines
