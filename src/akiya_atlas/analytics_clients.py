"""アクセス解析データ取得クライアント（Cloudflare RUM / GA4 Data API / Search Console）。

外部パッケージを増やさず、sitemill が既に持つ `httpx` と `google-auth` のみで動作する。
いずれのデータソースも「未設定」「権限・通信エラー」「0件（正常稼働）」を明確に区別して返す。
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx
from sitemill.search.client import load_service_account
from sitemill.search.report import COVERAGE_LABELS, INDEXED_VERDICT
from sitemill.search.store import SearchStore
from sitemill.settings import SecretsError, Workspace

from akiya_atlas.env_config import get_setting

JST = timezone(timedelta(hours=9))
CF_GRAPHQL_ENDPOINT = "https://api.cloudflare.com/client/v4/graphql"
GA4_TOKEN_URI = "https://oauth2.googleapis.com/token"
GA4_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
GA4_API_BASE = "https://analyticsdata.googleapis.com/v1beta"

CF_RUM_MULTI_QUERY = """
query($account: string!, $host: string!, $since: Time!, $until: Time!) {
  viewer {
    accounts(filter: {accountTag: $account}) {
      totals: rumPageloadEventsAdaptiveGroups(
        filter: {requestHost: $host, datetime_geq: $since, datetime_leq: $until}
        limit: 1
      ) {
        count
        sum { visits }
      }
      byPath: rumPageloadEventsAdaptiveGroups(
        filter: {requestHost: $host, datetime_geq: $since, datetime_leq: $until}
        limit: 500
        orderBy: [count_DESC]
      ) {
        count
        sum { visits }
        dimensions { requestPath }
      }
      byHour: rumPageloadEventsAdaptiveGroups(
        filter: {requestHost: $host, datetime_geq: $since, datetime_leq: $until}
        limit: 500
        orderBy: [datetimeHour_ASC]
      ) {
        count
        dimensions { datetimeHour }
      }
      byDevice: rumPageloadEventsAdaptiveGroups(
        filter: {requestHost: $host, datetime_geq: $since, datetime_leq: $until}
        limit: 20
        orderBy: [count_DESC]
      ) {
        count
        dimensions { deviceType }
      }
      byReferer: rumPageloadEventsAdaptiveGroups(
        filter: {requestHost: $host, datetime_geq: $since, datetime_leq: $until}
        limit: 50
        orderBy: [count_DESC]
      ) {
        count
        dimensions { refererHost }
      }
    }
  }
}
"""


@dataclass
class RumWindowStats:
    """Cloudflare Web Analytics（RUM）の期間集計。"""

    status: str = "unconfigured"  # "ok" | "unconfigured" | "error"
    error: str = ""
    page_views: int = 0
    visits: int = 0
    by_path: dict[str, int] = field(default_factory=dict)
    hourly_jst: dict[int, int] = field(default_factory=lambda: dict.fromkeys(range(24), 0))
    devices: dict[str, int] = field(default_factory=dict)
    referrers: dict[str, int] = field(default_factory=dict)


@dataclass
class Ga4WindowStats:
    """Google Analytics 4（Data API v1beta）の期間集計。"""

    status: str = "unconfigured"  # "ok" | "unconfigured" | "error"
    error: str = ""
    page_views: int = 0
    active_users: int = 0
    sessions: int = 0
    by_path: dict[str, int] = field(default_factory=dict)
    hourly_jst: dict[int, int] = field(default_factory=lambda: dict.fromkeys(range(24), 0))
    devices: dict[str, int] = field(default_factory=dict)
    referrers: dict[str, int] = field(default_factory=dict)
    events: dict[str, int] = field(default_factory=dict)


@dataclass
class SearchPageStat:
    """Search Console ページ単位の集計行。"""

    path: str
    impressions: int = 0
    clicks: int = 0
    position_weighted: float = 0.0

    @property
    def ctr_pct(self) -> float:
        return round(self.clicks / self.impressions * 100, 1) if self.impressions else 0.0

    @property
    def position(self) -> float:
        return round(self.position_weighted / self.impressions, 1) if self.impressions else 0.0


@dataclass
class SearchQueryStat:
    """Search Console 検索クエリ単位の集計行。"""

    query: str
    impressions: int = 0
    clicks: int = 0
    position_weighted: float = 0.0

    @property
    def ctr_pct(self) -> float:
        return round(self.clicks / self.impressions * 100, 1) if self.impressions else 0.0

    @property
    def position(self) -> float:
        return round(self.position_weighted / self.impressions, 1) if self.impressions else 0.0


@dataclass
class SearchWindowStats:
    """`data/search/` から集計した Search Console の期間統計。"""

    status: str = "empty"  # "ok" | "empty"
    latest_available_day: str = ""
    impressions: int = 0
    clicks: int = 0
    ctr_pct: float = 0.0
    avg_position: float = 0.0
    by_path: dict[str, SearchPageStat] = field(default_factory=dict)
    top_queries: list[SearchQueryStat] = field(default_factory=list)
    low_ctr_pages: list[SearchPageStat] = field(default_factory=list)
    indexed_urls: int = 0
    inspected_urls: int = 0
    submitted_urls: int = 0
    not_indexed_top: list[tuple[str, int]] = field(default_factory=list)


def _jst_day_bounds_utc(start_day: date, end_day: date) -> tuple[datetime, datetime]:
    """JST の `[start_day 00:00:00, end_day 23:59:59]` を UTC datetime に変換する。"""
    start_jst = datetime(start_day.year, start_day.month, start_day.day, 0, 0, 0, tzinfo=JST)
    end_jst = datetime(end_day.year, end_day.month, end_day.day, 23, 59, 59, tzinfo=JST)
    return start_jst.astimezone(UTC), end_jst.astimezone(UTC)


def _iter_date_chunks(start_day: date, end_day: date, max_days: int = 7) -> list[tuple[date, date]]:
    """Cloudflare RUM のクエリ期間上限を避けるため、最大 `max_days` 日ずつに分割する。"""
    chunks: list[tuple[date, date]] = []
    cur = start_day
    while cur <= end_day:
        chunk_end = min(end_day, cur + timedelta(days=max_days - 1))
        chunks.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return chunks


def _utc_stamp(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def fetch_cloudflare_rum(
    ws: Workspace, start_day: date, end_day: date, *, timeout: float = 45.0
) -> RumWindowStats:
    """Cloudflare GraphQL API から指定期間（JST日付）の RUM アクセス統計を取得する。"""
    token = ws.secrets.cloudflare_api_token or get_setting(ws.root, "CLOUDFLARE_API_TOKEN")
    account = ws.secrets.cloudflare_account_id or get_setting(ws.root, "CLOUDFLARE_ACCOUNT_ID")
    host = urlsplit(ws.site.base_url).hostname or ""
    if not (token and account and host):
        return RumWindowStats(status="unconfigured")

    stats = RumWindowStats(status="ok")
    by_path: dict[str, int] = defaultdict(int)
    devices: dict[str, int] = defaultdict(int)
    referrers: dict[str, int] = defaultdict(int)

    try:
        with httpx.Client(timeout=timeout) as client:
            for c_start, c_end in _iter_date_chunks(start_day, end_day, max_days=7):
                since_utc, until_utc = _jst_day_bounds_utc(c_start, c_end)
                resp = client.post(
                    CF_GRAPHQL_ENDPOINT,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "query": CF_RUM_MULTI_QUERY,
                        "variables": {
                            "account": account,
                            "host": host,
                            "since": _utc_stamp(since_utc),
                            "until": _utc_stamp(until_utc),
                        },
                    },
                )
                if resp.status_code != 200:
                    return RumWindowStats(
                        status="error",
                        error=f"Cloudflare GraphQL HTTP {resp.status_code}",
                    )
                body = resp.json()
                if body.get("errors"):
                    first_msg = str(body["errors"][0].get("message", "GraphQL error"))
                    return RumWindowStats(status="error", error=first_msg[:200])

                accounts = ((body.get("data") or {}).get("viewer") or {}).get("accounts") or []
                if not accounts:
                    continue
                acc = accounts[0]

                for row in acc.get("totals") or []:
                    stats.page_views += int(row.get("count") or 0)
                    stats.visits += int((row.get("sum") or {}).get("visits") or 0)

                for row in acc.get("byPath") or []:
                    p = str((row.get("dimensions") or {}).get("requestPath") or "/")
                    by_path[p] += int(row.get("count") or 0)

                for row in acc.get("byHour") or []:
                    dt_str = str((row.get("dimensions") or {}).get("datetimeHour") or "")
                    cnt = int(row.get("count") or 0)
                    if dt_str:
                        try:
                            dt_utc = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                            jst_h = dt_utc.astimezone(JST).hour
                            stats.hourly_jst[jst_h] = stats.hourly_jst.get(jst_h, 0) + cnt
                        except ValueError:
                            pass

                for row in acc.get("byDevice") or []:
                    dev = str((row.get("dimensions") or {}).get("deviceType") or "unknown").lower()
                    devices[dev] += int(row.get("count") or 0)

                for row in acc.get("byReferer") or []:
                    ref = str((row.get("dimensions") or {}).get("refererHost") or "").strip()
                    if ref and ref != host:
                        referrers[ref] += int(row.get("count") or 0)
    except (httpx.HTTPError, ValueError) as exc:
        return RumWindowStats(status="error", error=str(exc)[:200])

    # totals が 0 でも byPath に値がある場合の補正
    if stats.page_views == 0 and by_path:
        stats.page_views = sum(by_path.values())

    stats.by_path = dict(by_path)
    stats.devices = dict(devices)
    stats.referrers = dict(referrers)
    return stats


def _ga4_jwt_assertion(info: dict[str, Any]) -> str:
    """サービスアカウント鍵で GA4 Data API 読み取りスコープの JWT を署名する。"""
    from google.auth import crypt, jwt

    signer = crypt.RSASigner.from_service_account_info(info)
    now = int(time.time())
    payload = {
        "iss": info["client_email"],
        "scope": GA4_SCOPE,
        "aud": info.get("token_uri", GA4_TOKEN_URI),
        "iat": now,
        "exp": now + 3600,
    }
    encoded = jwt.encode(signer, payload)
    return encoded.decode("utf-8") if isinstance(encoded, bytes) else str(encoded)


def fetch_ga4_report(
    ws: Workspace, start_day: date, end_day: date, *, timeout: float = 45.0
) -> Ga4WindowStats:
    """GA4 Data API v1beta から指定期間のアクセス・イベント統計を取得する。"""
    prop_raw = get_setting(ws.root, "GA4_PROPERTY_ID")
    if not prop_raw:
        return Ga4WindowStats(status="unconfigured")

    prop_id = prop_raw.removeprefix("properties/").strip()
    raw_key = (
        get_setting(ws.root, "GA4_SERVICE_ACCOUNT_KEY")
        or ws.secrets.google_search_console_key
        or get_setting(ws.root, "GOOGLE_SEARCH_CONSOLE_KEY")
    )
    if not raw_key:
        return Ga4WindowStats(
            status="unconfigured",
            error="GA4_SERVICE_ACCOUNT_KEY（または GOOGLE_SEARCH_CONSOLE_KEY）が未設定です",
        )

    try:
        sa_info = load_service_account(raw_key)
    except SecretsError as exc:
        return Ga4WindowStats(status="error", error=str(exc)[:200])

    date_ranges = [{"startDate": start_day.isoformat(), "endDate": end_day.isoformat()}]
    stats = Ga4WindowStats(status="ok")

    try:
        with httpx.Client(timeout=timeout) as client:
            token_res = client.post(
                sa_info.get("token_uri", GA4_TOKEN_URI),
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": _ga4_jwt_assertion(sa_info),
                },
            )
            if token_res.status_code != 200:
                return Ga4WindowStats(
                    status="error",
                    error=f"GA4 OAuth HTTP {token_res.status_code}: {token_res.text[:160]}",
                )
            access_token = token_res.json()["access_token"]
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            }
            batch_url = f"{GA4_API_BASE}/properties/{prop_id}:batchRunReports"
            batch_body = {
                "requests": [
                    {
                        "dateRanges": date_ranges,
                        "metrics": [
                            {"name": "screenPageViews"},
                            {"name": "activeUsers"},
                            {"name": "sessions"},
                        ],
                    },
                    {
                        "dateRanges": date_ranges,
                        "dimensions": [{"name": "pagePath"}],
                        "metrics": [{"name": "screenPageViews"}],
                        "limit": "200",
                    },
                    {
                        "dateRanges": date_ranges,
                        "dimensions": [{"name": "hour"}],
                        "metrics": [{"name": "screenPageViews"}],
                        "limit": "24",
                    },
                    {
                        "dateRanges": date_ranges,
                        "dimensions": [{"name": "deviceCategory"}],
                        "metrics": [{"name": "screenPageViews"}],
                        "limit": "10",
                    },
                    {
                        "dateRanges": date_ranges,
                        "dimensions": [{"name": "sessionSource"}],
                        "metrics": [{"name": "sessions"}],
                        "limit": "20",
                    },
                ]
            }
            resp = client.post(batch_url, headers=headers, json=batch_body)
            if resp.status_code != 200:
                return Ga4WindowStats(
                    status="error",
                    error=f"GA4 Data API HTTP {resp.status_code}: {resp.text[:180]}",
                )
            reports = resp.json().get("reports") or []

            # 1. 総計 KPI
            if len(reports) >= 1:
                for row in reports[0].get("rows") or []:
                    vals = [int(v.get("value") or 0) for v in row.get("metricValues") or []]
                    if len(vals) >= 3:
                        stats.page_views += vals[0]
                        stats.active_users += vals[1]
                        stats.sessions += vals[2]

            # 2. ページパス別
            if len(reports) >= 2:
                for row in reports[1].get("rows") or []:
                    dims = row.get("dimensionValues") or []
                    vals = row.get("metricValues") or []
                    if dims and vals:
                        path = str(dims[0].get("value") or "/")
                        stats.by_path[path] = stats.by_path.get(path, 0) + int(
                            vals[0].get("value") or 0
                        )

            # 3. 時間帯別（GA4 プロパティのタイムゾーン基準、日本向けサイトのため JST 0-23）
            if len(reports) >= 3:
                for row in reports[2].get("rows") or []:
                    dims = row.get("dimensionValues") or []
                    vals = row.get("metricValues") or []
                    if dims and vals:
                        try:
                            h = int(dims[0].get("value") or 0)
                            if 0 <= h <= 23:
                                stats.hourly_jst[h] = stats.hourly_jst.get(h, 0) + int(
                                    vals[0].get("value") or 0
                                )
                        except ValueError:
                            pass

            # 4. デバイス別
            if len(reports) >= 4:
                for row in reports[3].get("rows") or []:
                    dims = row.get("dimensionValues") or []
                    vals = row.get("metricValues") or []
                    if dims and vals:
                        dev = str(dims[0].get("value") or "unknown").lower()
                        stats.devices[dev] = stats.devices.get(dev, 0) + int(
                            vals[0].get("value") or 0
                        )

            # 5. 流入元別
            if len(reports) >= 5:
                for row in reports[4].get("rows") or []:
                    dims = row.get("dimensionValues") or []
                    vals = row.get("metricValues") or []
                    if dims and vals:
                        src = str(dims[0].get("value") or "(direct)").strip()
                        stats.referrers[src] = stats.referrers.get(src, 0) + int(
                            vals[0].get("value") or 0
                        )

            # 6. カスタムイベント集計（batch 上限5件のためもう1リクエスト）
            ev_resp = client.post(
                f"{GA4_API_BASE}/properties/{prop_id}:runReport",
                headers=headers,
                json={
                    "dateRanges": date_ranges,
                    "dimensions": [{"name": "eventName"}],
                    "metrics": [{"name": "eventCount"}],
                    "limit": "50",
                },
            )
            if ev_resp.status_code == 200:
                for row in ev_resp.json().get("rows") or []:
                    dims = row.get("dimensionValues") or []
                    vals = row.get("metricValues") or []
                    if dims and vals:
                        ev_name = str(dims[0].get("value") or "")
                        stats.events[ev_name] = int(vals[0].get("value") or 0)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        return Ga4WindowStats(status="error", error=str(exc)[:200])

    return stats


def read_search_console_window(
    ws: Workspace, start_day: date, end_day: date
) -> SearchWindowStats:
    """`data/search/` に保存済みの Search Console 記録から指定期間を集計する。"""
    search_dir = ws.data_dir / "search"
    if not search_dir.is_dir():
        return SearchWindowStats(status="empty")

    store = SearchStore(search_dir)
    base_url = ws.site.base_url.rstrip("/")

    all_page_facts = store.read("page")
    latest_day = max((f.day.isoformat() for f in all_page_facts), default="")

    page_facts = [f for f in all_page_facts if start_day <= f.day <= end_day]
    query_facts = [
        f for f in store.read("query", since=start_day) if start_day <= f.day <= end_day
    ]

    out = SearchWindowStats(
        status="ok" if all_page_facts else "empty",
        latest_available_day=latest_day,
    )

    by_path: dict[str, SearchPageStat] = {}
    total_imp = 0
    total_clk = 0
    total_pos_w = 0.0
    for f in page_facts:
        raw_url = f.keys[0] if f.keys else ""
        path = raw_url[len(base_url) :] if raw_url.startswith(base_url) else raw_url
        if not path:
            path = "/"
        st = by_path.setdefault(path, SearchPageStat(path=path))
        st.impressions += f.impressions
        st.clicks += f.clicks
        st.position_weighted += f.position * f.impressions
        total_imp += f.impressions
        total_clk += f.clicks
        total_pos_w += f.position * f.impressions

    out.impressions = total_imp
    out.clicks = total_clk
    out.ctr_pct = round(total_clk / total_imp * 100, 1) if total_imp else 0.0
    out.avg_position = round(total_pos_w / total_imp, 1) if total_imp else 0.0
    out.by_path = by_path

    # 表示が多く（15回以上）CTR が低い（3.0%未満）改善チャンスページ
    out.low_ctr_pages = sorted(
        (p for p in by_path.values() if p.impressions >= 15 and p.ctr_pct < 3.0),
        key=lambda p: (-p.impressions, p.ctr_pct),
    )[:8]

    by_query: dict[str, SearchQueryStat] = {}
    for f in query_facts:
        if not f.keys:
            continue
        q = f.keys[0]
        qst = by_query.setdefault(q, SearchQueryStat(query=q))
        qst.impressions += f.impressions
        qst.clicks += f.clicks
        qst.position_weighted += f.position * f.impressions

    out.top_queries = sorted(
        by_query.values(), key=lambda q: (-q.clicks, -q.impressions, q.query)
    )[:10]

    # インデックス状況
    sitemaps = store.read_sitemaps()
    for sm in sitemaps.get("sitemaps", []):
        for content in sm.get("contents", []):
            out.submitted_urls += int(content.get("submitted", 0))

    urls = store.read_urls()
    out.inspected_urls = len(urls)
    out.indexed_urls = sum(1 for v in urls.values() if v.get("verdict") == INDEXED_VERDICT)

    not_idx_counts: dict[str, int] = defaultdict(int)
    for v in urls.values():
        if v.get("verdict") == INDEXED_VERDICT:
            continue
        raw_state = str(v.get("coverage_state") or "（状態なし）")
        ja_label = COVERAGE_LABELS.get(raw_state, (raw_state, ""))[0]
        not_idx_counts[ja_label] += 1
    out.not_indexed_top = sorted(not_idx_counts.items(), key=lambda kv: -kv[1])[:4]

    return out
