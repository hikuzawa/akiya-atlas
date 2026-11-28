"""アクセス解析データ取得クライアント（Google Analytics 4 専用）。

外部パッケージを増やさず、sitemill が既に持つ `httpx` と `google-auth` のみで動作する。
`GA4_PROPERTY_ID` 未設定でも、`GA4_MEASUREMENT_ID` とサービスアカウント鍵があれば
Google Analytics Admin API からプロパティ ID を自動解決してキャッシュする。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from sitemill.search.client import load_service_account
from sitemill.settings import SecretsError, Workspace

from akiya_atlas.env_config import get_setting, resolve_ga4_measurement_id

JST = timezone(timedelta(hours=9))
GA4_TOKEN_URI = "https://oauth2.googleapis.com/token"
GA4_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
GA4_DATA_API_BASE = "https://analyticsdata.googleapis.com/v1beta"
GA4_ADMIN_API_BASE = "https://analyticsadmin.googleapis.com/v1beta"


@dataclass
class Ga4WindowStats:
    """Google Analytics 4（Data API v1beta）の期間集計。"""

    status: str = "unconfigured"  # "ok" | "unconfigured" | "error"
    property_id: str = ""
    error: str = ""
    page_views: int = 0
    active_users: int = 0
    sessions: int = 0
    by_path: dict[str, int] = field(default_factory=dict)
    users_by_path: dict[str, int] = field(default_factory=dict)
    hourly_jst: dict[int, int] = field(default_factory=lambda: dict.fromkeys(range(24), 0))
    devices: dict[str, int] = field(default_factory=dict)
    referrers: dict[str, int] = field(default_factory=dict)
    events: dict[str, int] = field(default_factory=dict)


def _ga4_jwt_assertion(info: dict[str, Any]) -> str:
    """サービスアカウント鍵で GA4 読み取りスコープ（Admin + Data API 共通）の JWT を署名する。"""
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


def _property_cache_path(root: Path) -> Path:
    return root / "logs" / "ga4_property_cache.json"


def _read_cached_property_id(root: Path, cache_key: str) -> str:
    path = _property_cache_path(root)
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            val = str(data.get(cache_key) or "").strip()
            return val.removeprefix("properties/")
    except (OSError, ValueError):
        return ""
    return ""


def _write_cached_property_id(root: Path, cache_key: str, property_id: str) -> None:
    path = _property_cache_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, str] = {}
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = {str(k): str(v) for k, v in loaded.items()}
        data[cache_key] = property_id
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError):
        pass


def discover_ga4_property_id(
    client: httpx.Client,
    headers: dict[str, str],
    *,
    measurement_id: str | None,
    site_host: str,
) -> tuple[str, str]:
    """Admin API (`accountSummaries` + `dataStreams`) から対象サイトの Property ID を自動特定する。

    戻り値: `(property_id, error_message)`。見つかれば `error_message` は空文字列。
    """
    prop_ids: list[str] = []
    page_token = ""
    while True:
        params: dict[str, str] = {"pageSize": "200"}
        if page_token:
            params["pageToken"] = page_token
        resp = client.get(
            f"{GA4_ADMIN_API_BASE}/accountSummaries",
            headers=headers,
            params=params,
        )
        if resp.status_code != 200:
            if "Project has been deleted" in resp.text:
                return (
                    "",
                    "サービスアカウントの Google Cloud プロジェクトが削除済みです。"
                    "有効な鍵を GA4_SERVICE_ACCOUNT_KEY に設定してください",
                )
            return (
                "",
                f"GA4 Admin API HTTP {resp.status_code}: "
                "Admin API の有効化、または GA4_PROPERTY_ID の設定を確認してください",
            )
        body = resp.json()
        for acc in body.get("accountSummaries") or []:
            for ps in acc.get("propertySummaries") or []:
                raw_prop = str(ps.get("property") or "").removeprefix("properties/").strip()
                if raw_prop and raw_prop not in prop_ids:
                    prop_ids.append(raw_prop)
        page_token = str(body.get("nextPageToken") or "").strip()
        if not page_token:
            break

    if not prop_ids:
        return (
            "",
            "サービスアカウントから閲覧可能な GA4 プロパティが見つかりません"
            "（GA4 管理画面の「プロパティのアクセス管理」で閲覧者権限を付与してください）",
        )

    target_mid = (measurement_id or "").strip().upper()
    host_fallback_prop = ""

    for pid in prop_ids:
        ds_resp = client.get(
            f"{GA4_ADMIN_API_BASE}/properties/{pid}/dataStreams",
            headers=headers,
        )
        if ds_resp.status_code != 200:
            continue
        for ds in ds_resp.json().get("dataStreams") or []:
            web = ds.get("webStreamData") or {}
            mid = str(web.get("measurementId") or "").strip().upper()
            default_uri = str(web.get("defaultUri") or "").strip()
            uri_host = (urlsplit(default_uri).hostname or "").lower()
            if target_mid and mid == target_mid:
                return pid, ""
            if site_host and uri_host == site_host.lower() and not host_fallback_prop:
                host_fallback_prop = pid

    if host_fallback_prop:
        return host_fallback_prop, ""
    if not target_mid and len(prop_ids) == 1:
        return prop_ids[0], ""

    hint = f"測定ID {target_mid}" if target_mid else f"ホスト {site_host}"
    return (
        "",
        f"閲覧可能な GA4 プロパティ（{len(prop_ids)}件）内に "
        f"{hint} と一致するウェブストリームが見つかりません",
    )


def resolve_service_account_raw_key(ws: Workspace) -> str:
    """GA4 読み取りに使うサービスアカウント鍵文字列を返す（`GA4_SERVICE_ACCOUNT_KEY` 優先）。"""
    return (
        get_setting(ws.root, "GA4_SERVICE_ACCOUNT_KEY")
        or ws.secrets.google_search_console_key
        or get_setting(ws.root, "GOOGLE_SEARCH_CONSOLE_KEY")
    )


def fetch_ga4_report(
    ws: Workspace, start_day: date, end_day: date, *, timeout: float = 45.0
) -> Ga4WindowStats:
    """GA4 Data API v1beta から指定期間のアクセス・イベント統計を取得する。"""
    prop_raw = get_setting(ws.root, "GA4_PROPERTY_ID").removeprefix("properties/").strip()
    try:
        measurement_id = resolve_ga4_measurement_id(ws.root)
    except ValueError as exc:
        return Ga4WindowStats(status="error", error=str(exc))

    raw_key = resolve_service_account_raw_key(ws)
    if not raw_key:
        return Ga4WindowStats(
            status="unconfigured",
            property_id=prop_raw,
            error="GA4_SERVICE_ACCOUNT_KEY が未設定です（ブラウザ上の GA4 計測自体は稼働中）",
        )

    if not prop_raw and not measurement_id:
        return Ga4WindowStats(
            status="unconfigured",
            error="GA4_MEASUREMENT_ID（または GA4_PROPERTY_ID）が未設定です",
        )

    try:
        sa_info = load_service_account(raw_key)
    except SecretsError as exc:
        return Ga4WindowStats(status="error", property_id=prop_raw, error=str(exc)[:200])

    date_ranges = [{"startDate": start_day.isoformat(), "endDate": end_day.isoformat()}]
    site_host = urlsplit(ws.site.base_url).hostname or ""
    cache_key = measurement_id or site_host or "default"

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
                    property_id=prop_raw,
                    error=f"GA4 OAuth HTTP {token_res.status_code}: {token_res.text[:160]}",
                )
            access_token = token_res.json()["access_token"]
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            }

            prop_id = prop_raw or _read_cached_property_id(ws.root, cache_key)
            if not prop_id:
                discovered_id, disc_err = discover_ga4_property_id(
                    client,
                    headers,
                    measurement_id=measurement_id,
                    site_host=site_host,
                )
                if not discovered_id:
                    return Ga4WindowStats(status="error", error=disc_err)
                prop_id = discovered_id
                _write_cached_property_id(ws.root, cache_key, prop_id)

            stats = Ga4WindowStats(status="ok", property_id=prop_id)
            batch_url = f"{GA4_DATA_API_BASE}/properties/{prop_id}:batchRunReports"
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
                        "metrics": [
                            {"name": "screenPageViews"},
                            {"name": "activeUsers"},
                        ],
                        "limit": "250",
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
                        "dimensions": [{"name": "sessionSourceMedium"}],
                        "metrics": [{"name": "sessions"}],
                        "limit": "20",
                    },
                ]
            }
            resp = client.post(batch_url, headers=headers, json=batch_body)
            if resp.status_code != 200:
                err_txt = resp.text[:180]
                if "Project has been deleted" in resp.text:
                    err_txt = (
                        "サービスアカウントの Google Cloud プロジェクトが削除済みです。"
                        "有効な鍵を GA4_SERVICE_ACCOUNT_KEY に設定してください"
                    )
                return Ga4WindowStats(
                    status="error",
                    property_id=prop_id,
                    error=f"GA4 Data API HTTP {resp.status_code}: {err_txt}",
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

            # 2. ページパス別（PV + アクティブユーザー）
            if len(reports) >= 2:
                for row in reports[1].get("rows") or []:
                    dims = row.get("dimensionValues") or []
                    vals = row.get("metricValues") or []
                    if dims and vals:
                        path = str(dims[0].get("value") or "/")
                        pv_val = int(vals[0].get("value") or 0)
                        uu_val = int(vals[1].get("value") or 0) if len(vals) >= 2 else 0
                        stats.by_path[path] = stats.by_path.get(path, 0) + pv_val
                        stats.users_by_path[path] = stats.users_by_path.get(path, 0) + uu_val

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

            # 5. 流入チャネル別（sessionSourceMedium）
            if len(reports) >= 5:
                for row in reports[4].get("rows") or []:
                    dims = row.get("dimensionValues") or []
                    vals = row.get("metricValues") or []
                    if dims and vals:
                        src = str(dims[0].get("value") or "(direct) / (none)").strip()
                        stats.referrers[src] = stats.referrers.get(src, 0) + int(
                            vals[0].get("value") or 0
                        )

            # 6. カスタムイベント集計（batch 上限5件のためもう1リクエスト）
            ev_resp = client.post(
                f"{GA4_DATA_API_BASE}/properties/{prop_id}:runReport",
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
        return Ga4WindowStats(status="error", property_id=prop_raw, error=str(exc)[:200])

    return stats
