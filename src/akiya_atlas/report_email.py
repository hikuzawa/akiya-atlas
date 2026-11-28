"""リッチ HTML アクセス解析レポートメール（＋プレーンテキスト版）の描画。

Gmail（PC / スマホアプリ）で崩れないテーブルレイアウト＋インラインスタイルで出力する。
件名には `[空き家アトラス]` プレフィックスを付け、同じ Gmail アカウントで `cammetry2` 等と
併用しても返信トリガーが混線しないようにしている。
"""
# ruff: noqa: E501

from __future__ import annotations

from html import escape

from akiya_atlas.analytics_report import AnalyticsReportData, ReportType


def _esc(value: object) -> str:
    return escape(str(value), quote=True)


def _badge_meta(report_type: ReportType) -> dict[str, str]:
    if report_type == "daily":
        return {"label": "日次レポート", "bg": "#dbeafe", "fg": "#1e40af"}
    if report_type == "weekly":
        return {"label": "週次レポート", "bg": "#d1fae5", "fg": "#065f46"}
    return {"label": "月次レポート", "bg": "#ffedd5", "fg": "#9a3412"}


def _delta_badge(delta_pct: float | None, prev_label: str) -> str:
    if delta_pct is None:
        return (
            '<span style="display:inline-block;padding:2px 7px;border-radius:999px;'
            'background:#ecfdf5;color:#047857;font-size:11px;font-weight:700;">'
            f"NEW ({_esc(prev_label)}: 0)</span>"
        )
    if delta_pct > 0:
        bg, fg, arrow = "#ecfdf5", "#047857", "▲ +"
    elif delta_pct < 0:
        bg, fg, arrow = "#fef2f2", "#b91c1c", "▼ "
    else:
        bg, fg, arrow = "#f1f5f9", "#475569", "→ "
    return (
        '<span style="display:inline-block;padding:2px 7px;border-radius:999px;'
        f'background:{bg};color:{fg};font-size:11px;font-weight:700;">'
        f"前期比 {arrow}{delta_pct}%</span>"
    )


def _kpi_card(title: str, main_val: str, sub_val: str, badge_html: str, accent: str) -> str:
    return f"""
    <td width="50%" valign="top" style="padding:6px;">
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-top:3px solid {accent};border-radius:8px;">
        <tr>
          <td style="padding:14px 14px 12px 14px;">
            <div style="font-size:11px;font-weight:700;color:#64748b;margin-bottom:4px;">{_esc(title)}</div>
            <div style="font-size:21px;font-weight:800;color:#0f172a;line-height:1.25;margin-bottom:4px;">{_esc(main_val)}</div>
            <div style="font-size:12px;color:#475569;margin-bottom:8px;">{_esc(sub_val)}</div>
            <div>{badge_html}</div>
          </td>
        </tr>
      </table>
    </td>
    """


def _render_ai_section(data: AnalyticsReportData) -> str:
    ai = data.ai_commentary
    if not ai:
        return ""
    provider_map = {
        "agy-cli": "Antigravity (agy)",
        "anthropic-api": "Claude API",
        "gemini-api": "Gemini API",
        "rule-based": "自動分析",
    }
    prov_label = provider_map.get(ai.provider, ai.provider)

    props_html = "".join(
        f"""
        <tr>
          <td style="padding:8px 0;border-bottom:1px dashed #cbd5e1;">
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
              <tr>
                <td valign="top" width="26" style="padding-top:2px;">
                  <span style="display:inline-block;width:20px;height:20px;line-height:20px;text-align:center;border-radius:999px;background:#1B3A6B;color:#ffffff;font-size:11px;font-weight:800;">{_esc(p.id)}</span>
                </td>
                <td valign="top">
                  <div style="font-size:13px;font-weight:800;color:#0f172a;margin-bottom:3px;">{_esc(p.title)}</div>
                  <div style="font-size:12px;color:#334155;line-height:1.5;margin-bottom:4px;"><b>根拠:</b> {_esc(p.reason)}</div>
                  <div style="font-size:12px;color:#047857;margin-bottom:4px;"><b>期待効果:</b> {_esc(p.expected_impact)}</div>
                  <span style="display:inline-block;padding:2px 8px;border-radius:6px;background:#eef2ff;color:#1e3a8a;font-size:11px;font-weight:700;">💬 {_esc(p.reply_hint)}</span>
                </td>
              </tr>
            </table>
          </td>
        </tr>
        """
        for p in ai.proposals
    )

    return f"""
    <tr>
      <td style="padding:4px 24px 18px 24px;">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #cbd5e1;border-top:4px solid #1B3A6B;border-radius:8px;">
          <tr>
            <td style="padding:14px 16px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:8px;">
                <tr>
                  <td style="font-size:14px;font-weight:800;color:#0f172a;">🤖 AI アナリスト総評 &amp; 改修提案</td>
                  <td align="right">
                    <span style="display:inline-block;padding:2px 8px;border-radius:999px;background:#dbeafe;color:#1e3a8a;font-size:10px;font-weight:700;">分析: {_esc(prov_label)}</span>
                  </td>
                </tr>
              </table>
              <div style="font-size:13px;font-weight:800;color:#1e293b;margin-bottom:6px;line-height:1.5;">{_esc(ai.headline)}</div>
              <div style="font-size:12px;color:#334155;line-height:1.65;margin-bottom:10px;">{_esc(ai.detailed_analysis)}</div>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">{props_html}</table>
              <div style="margin-top:10px;padding:9px 12px;background:#eff6ff;border-radius:6px;font-size:11px;color:#1e3a8a;line-height:1.5;">
                ✉️ <b>このままメール返信で自動改修できます:</b> 「案1を実装して」「〇〇ページの導線をこうして」と返信すると、常駐 AI エージェントが自動実装 → テスト・ビルド・広告検査・公開前検査 → GitHub push &amp; Cloudflare Pages 本番反映まで実行して結果を返信します。
              </div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
    """


def _render_hourly_chart(data: AnalyticsReportData) -> str:
    max_pv = max([1, *(s.page_views for s in data.hourly_jst)])
    bar_max_px = 64
    bars = []
    for slot in data.hourly_jst:
        pv_px = max(5, round(slot.page_views / max_pv * bar_max_px)) if slot.page_views > 0 else 2
        is_peak = data.peak_hour_pv > 0 and slot.hour == data.peak_hour
        color = "#c2410c" if is_peak else ("#1B3A6B" if slot.page_views > 0 else "#e2e8f0")
        lbl = str(slot.hour) if (slot.hour % 3 == 0 or slot.hour == 23) else ""
        bars.append(
            f"""
            <td width="4.16%" valign="bottom" align="center" style="padding:0 1px;" title="{slot.hour}時: {slot.page_views}PV">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td valign="bottom" align="center" style="height:{bar_max_px}px;">
                    <div style="width:100%;max-width:14px;height:{pv_px}px;background:{color};border-radius:3px 3px 0 0;margin:0 auto;"></div>
                  </td>
                </tr>
                <tr>
                  <td align="center" style="font-size:10px;color:{'#9a3412' if is_peak else '#64748b'};font-weight:{'700' if is_peak else '400'};padding-top:3px;">{lbl}</td>
                </tr>
              </table>
            </td>
            """
        )

    return f"""
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;">
      <tr>
        <td style="padding:14px;">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
            <tr>{''.join(bars)}</tr>
          </table>
          <div style="margin-top:10px;padding-top:8px;border-top:1px dashed #cbd5e1;font-size:12px;color:#334155;">
            🔥 <b>アクセス最多時間帯:</b> {data.peak_hour:02d}:00台 ({data.peak_hour_pv:,} PV / 全体の {data.peak_hour_share_pct}%)
          </div>
        </td>
      </tr>
    </table>
    """


def _render_top_pages_table(data: AnalyticsReportData) -> str:
    if not data.top_pages:
        return '<div style="padding:12px 14px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;font-size:12px;color:#64748b;">対象期間内のページ別アクセス記録はまだありません。</div>'

    rows = []
    for idx, p in enumerate(data.top_pages):
        bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
        full_url = f"{data.site_url.rstrip('/')}{p.path}"
        pos_str = f"{p.search_position:.1f}位" if p.search_impressions > 0 else "—"
        gsc_str = (
            f"{p.search_clicks:,} / {p.search_impressions:,} ({p.search_ctr_pct:.1f}%)"
            if p.search_impressions > 0
            else "—"
        )
        rows.append(
            f"""
            <tr style="background:{bg};">
              <td style="padding:8px 10px;border-bottom:1px solid #e2e8f0;font-size:12px;">
                <span style="display:inline-block;padding:1px 6px;border-radius:4px;background:#e2e8f0;color:#334155;font-size:10px;font-weight:700;margin-right:4px;">{_esc(p.kind_label)}</span>
                <a href="{_esc(full_url)}" style="color:#1B3A6B;text-decoration:none;font-weight:700;word-break:break-all;">{_esc(p.path)}</a>
              </td>
              <td align="right" style="padding:8px 8px;border-bottom:1px solid #e2e8f0;font-size:12px;font-weight:700;color:#0f172a;">{p.page_views:,}</td>
              <td align="right" style="padding:8px 8px;border-bottom:1px solid #e2e8f0;font-size:11px;color:#334155;">{gsc_str}</td>
              <td align="right" style="padding:8px 10px;border-bottom:1px solid #e2e8f0;font-size:11px;color:#475569;">{pos_str}</td>
            </tr>
            """
        )

    return f"""
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;">
      <thead>
        <tr style="background:#1B3A6B;color:#ffffff;">
          <th align="left" style="padding:8px 10px;font-size:11px;">ページ</th>
          <th align="right" style="padding:8px 8px;font-size:11px;">PV</th>
          <th align="right" style="padding:8px 8px;font-size:11px;">検索Click/表示(CTR)</th>
          <th align="right" style="padding:8px 10px;font-size:11px;">順位</th>
        </tr>
      </thead>
      <tbody>{''.join(rows)}</tbody>
    </table>
    """


def _render_search_opportunities(data: AnalyticsReportData) -> str:
    blocks: list[str] = []
    if data.low_ctr_pages:
        rows = "".join(
            f"""
            <tr>
              <td style="padding:6px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;word-break:break-all;">
                <a href="{_esc(data.site_url.rstrip('/') + p.path)}" style="color:#9a3412;text-decoration:none;font-weight:700;">{_esc(p.path)}</a>
              </td>
              <td align="right" style="padding:6px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;">{p.impressions:,}</td>
              <td align="right" style="padding:6px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;font-weight:700;">{p.clicks:,} ({p.ctr_pct:.1f}%)</td>
              <td align="right" style="padding:6px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;">{p.position:.1f}位</td>
            </tr>
            """
            for p in data.low_ctr_pages[:6]
        )
        blocks.append(
            f"""
            <div style="font-size:13px;font-weight:800;color:#9a3412;margin:8px 0 6px 0;">🔍 改善チャンス: 表示が多いのに CTR が低いページ</div>
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;margin-bottom:12px;">
              <thead>
                <tr style="background:#ffedd5;color:#7c2d12;">
                  <th align="left" style="padding:6px 8px;font-size:11px;">パス</th>
                  <th align="right" style="padding:6px 8px;font-size:11px;">表示</th>
                  <th align="right" style="padding:6px 8px;font-size:11px;">Click (CTR)</th>
                  <th align="right" style="padding:6px 8px;font-size:11px;">平均順位</th>
                </tr>
              </thead>
              <tbody>{rows}</tbody>
            </table>
            """
        )

    if data.top_queries:
        q_rows = "".join(
            f"""
            <tr>
              <td style="padding:5px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;color:#0f172a;font-weight:600;">{_esc(q.query)}</td>
              <td align="right" style="padding:5px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;">{q.clicks:,} / {q.impressions:,}</td>
              <td align="right" style="padding:5px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;">{q.ctr_pct:.1f}%</td>
              <td align="right" style="padding:5px 8px;border-bottom:1px solid #f1f5f9;font-size:12px;">{q.position:.1f}位</td>
            </tr>
            """
            for q in data.top_queries[:8]
        )
        blocks.append(
            f"""
            <div style="font-size:13px;font-weight:800;color:#0f172a;margin:6px 0;">🔎 上位検索クエリ（Search Console）</div>
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;">
              <thead>
                <tr style="background:#e2e8f0;color:#1e293b;">
                  <th align="left" style="padding:6px 8px;font-size:11px;">検索語</th>
                  <th align="right" style="padding:6px 8px;font-size:11px;">Click / 表示</th>
                  <th align="right" style="padding:6px 8px;font-size:11px;">CTR</th>
                  <th align="right" style="padding:6px 8px;font-size:11px;">順位</th>
                </tr>
              </thead>
              <tbody>{q_rows}</tbody>
            </table>
            """
        )
    return "".join(blocks)


def _render_placements(data: AnalyticsReportData) -> str:
    if not data.placements:
        return '<div style="padding:12px 14px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;font-size:12px;color:#64748b;">公開中のアフィリエイト案件はまだありません。</div>'
    max_clk = max([1, *(p.clicks for p in data.placements)])
    rows = "".join(
        f"""
        <tr>
          <td style="padding:6px 0;border-bottom:1px solid #f1f5f9;font-size:12px;">
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
              <tr>
                <td style="font-weight:700;color:#0f172a;">{_esc(p.offer_label)} <span style="color:#64748b;font-weight:400;font-size:11px;">({_esc(p.placement_id)})</span></td>
                <td align="right" style="font-weight:700;color:#0f172a;">{p.clicks} 回 ({p.share_pct}%)</td>
              </tr>
              <tr>
                <td colspan="2" style="padding-top:4px;">
                  <div style="width:100%;height:6px;background:#e2e8f0;border-radius:999px;">
                    <div style="width:{max(4, round(p.clicks / max_clk * 100)) if p.clicks > 0 else 0}%;height:6px;background:#c2410c;border-radius:999px;"></div>
                  </div>
                </td>
              </tr>
            </table>
          </td>
        </tr>
        """
        for p in data.placements
    )
    return f"""
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;">
      <tr><td style="padding:10px 14px;"><table role="presentation" width="100%" cellspacing="0" cellpadding="0">{rows}</table></td></tr>
    </table>
    """


def _render_devices_and_referrers(data: AnalyticsReportData) -> str:
    d = data.devices
    ref_rows = (
        "".join(
            f"""
            <tr>
              <td style="padding:5px 0;font-size:12px;color:#334155;border-bottom:1px solid #f1f5f9;">{_esc(r.label_ja)}</td>
              <td align="right" style="padding:5px 0;font-size:12px;font-weight:700;color:#0f172a;border-bottom:1px solid #f1f5f9;">{r.count:,} ({r.share_pct}%)</td>
            </tr>
            """
            for r in data.referrers
        )
        if data.referrers
        else '<tr><td style="padding:6px 0;font-size:12px;color:#64748b;">外部参照元データはまだありません</td></tr>'
    )
    return f"""
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
      <tr>
        <td width="46%" valign="top" style="padding-right:8px;">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;">
            <tr>
              <td style="padding:12px 14px;font-size:12px;color:#334155;line-height:1.7;">
                <div style="font-weight:800;color:#0f172a;margin-bottom:6px;">📱 デバイス比率</div>
                <div>スマホ: <b>{d.mobile_pct}%</b> ({d.mobile:,})</div>
                <div>PC: <b>{d.desktop_pct}%</b> ({d.desktop:,})</div>
                <div>タブレット: <b>{d.tablet_pct}%</b> ({d.tablet:,})</div>
              </td>
            </tr>
          </table>
        </td>
        <td width="54%" valign="top" style="padding-left:8px;">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;">
            <tr>
              <td style="padding:12px 14px;">
                <div style="font-size:12px;font-weight:800;color:#0f172a;margin-bottom:6px;">🌐 流入元 TOP 6</div>
                <table role="presentation" width="100%" cellspacing="0" cellpadding="0">{ref_rows}</table>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
    """


def render_analytics_report_email(data: AnalyticsReportData) -> tuple[str, str, str]:
    """`(subject, html, text)` を返す。"""
    badge = _badge_meta(data.report_type)
    kpi = data.kpi
    subject = (
        f"[空き家アトラス] {badge['label']} ({data.period_label_ja}) | "
        f"{kpi.page_views:,}PV / 検索{kpi.search_clicks:,}Click / 広告{kpi.ad_clicks}Click"
    )

    insights_html = "".join(
        f'<li style="margin:4px 0;line-height:1.6;">{_esc(line)}</li>' for line in data.insights
    )
    search_opps_html = _render_search_opportunities(data)

    html = f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{_esc(subject)}</title>
</head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Hiragino Kaku Gothic ProN','Yu Gothic',sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f1f5f9;padding:24px 10px;">
    <tr>
      <td align="center">
        <table role="presentation" width="640" cellspacing="0" cellpadding="0" style="width:100%;max-width:640px;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
          <tr>
            <td style="background:#1B3A6B;padding:22px 24px;color:#ffffff;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td>
                    <div style="font-size:18px;font-weight:800;letter-spacing:0.02em;">空き家アトラス // Analytics</div>
                    <div style="font-size:12px;color:#cbd5e1;margin-top:4px;">アクセス解析・検索パフォーマンス・送客レポート</div>
                  </td>
                  <td align="right" valign="top">
                    <span style="display:inline-block;padding:4px 10px;border-radius:999px;background:{badge['bg']};color:{badge['fg']};font-size:11px;font-weight:800;">{_esc(badge['label'])}</span>
                    <div style="font-size:11px;color:#e2e8f0;margin-top:6px;">対象: <b>{_esc(data.period_label_ja)}</b></div>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <tr>
            <td style="padding:18px 18px 8px 18px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  {_kpi_card(
                      f"総ページビュー ({kpi.traffic_source_label})",
                      f"{kpi.page_views:,} PV",
                      f"訪問・UU: {kpi.unique_visitors:,}",
                      _delta_badge(kpi.pv_delta_pct, data.previous_label_ja),
                      "#1B3A6B",
                  )}
                  {_kpi_card(
                      "Google 検索流入 (GSC)",
                      f"{kpi.search_clicks:,} Click",
                      f"表示 {kpi.search_impressions:,} / CTR {kpi.search_ctr_pct}% / {kpi.search_avg_position}位",
                      _delta_badge(kpi.search_clicks_delta_pct, data.previous_label_ja),
                      "#0284c7",
                  )}
                </tr>
                <tr>
                  {_kpi_card(
                      "所有者ページ到達 & 公式送客",
                      f"{kpi.owners_pv:,} PV ({kpi.owners_reach_pct}%)",
                      f"自治体公式クリック: {kpi.official_link_clicks:,} 回",
                      _delta_badge(kpi.owners_delta_pct, data.previous_label_ja),
                      "#059669",
                  )}
                  {_kpi_card(
                      "広告クリック (/go/ 転送枠)",
                      f"{kpi.ad_clicks:,} 回",
                      f"/owners/ 対比 CTR: {kpi.owners_ad_ctr_pct}%",
                      _delta_badge(kpi.ad_clicks_delta_pct, data.previous_label_ja),
                      "#c2410c",
                  )}
                </tr>
              </table>
            </td>
          </tr>

          <tr>
            <td style="padding:8px 24px 16px 24px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#eff6ff;border-left:4px solid #1B3A6B;border-radius:0 8px 8px 0;">
                <tr>
                  <td style="padding:12px 16px;">
                    <div style="font-size:13px;font-weight:800;color:#1e3a8a;margin-bottom:6px;">💡 自動分析ハイライト</div>
                    <ul style="margin:0;padding-left:18px;font-size:12px;color:#334155;">{insights_html}</ul>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          {_render_ai_section(data)}

          <tr>
            <td style="padding:4px 24px 18px 24px;">
              <div style="font-size:15px;font-weight:800;color:#0f172a;margin-bottom:8px;">🕒 時間帯別アクセス分布（日本時間 0〜23時）</div>
              {_render_hourly_chart(data)}
            </td>
          </tr>

          <tr>
            <td style="padding:4px 24px 18px 24px;">
              <div style="font-size:15px;font-weight:800;color:#0f172a;margin-bottom:8px;">📊 人気ページ TOP 10（PV &amp; Search Console 統合）</div>
              {_render_top_pages_table(data)}
            </td>
          </tr>

          {f'<tr><td style="padding:4px 24px 18px 24px;">{search_opps_html}</td></tr>' if search_opps_html else ''}

          <tr>
            <td style="padding:4px 24px 18px 24px;">
              <div style="font-size:15px;font-weight:800;color:#0f172a;margin-bottom:8px;">🎯 アフィリエイト枠（/go/）別のクリック効果</div>
              {_render_placements(data)}
            </td>
          </tr>

          <tr>
            <td style="padding:4px 24px 20px 24px;">
              {_render_devices_and_referrers(data)}
            </td>
          </tr>

          <tr>
            <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:16px 24px;font-size:11px;color:#64748b;">
              <div>配信元: <a href="{_esc(data.site_url)}" style="color:#1B3A6B;text-decoration:none;font-weight:700;">{_esc(data.site_url)}</a> ({_esc(data.site_name)})</div>
              <div style="margin-top:3px;">生成日時: {_esc(data.generated_at_ja)} | 管理者除外URL: <a href="{_esc(data.site_url)}/about/?optout=1#analytics-optout" style="color:#475569;">{_esc(data.site_url)}/about/?optout=1</a></div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    text_lines = [
        f"[空き家アトラス] {badge['label']} ({data.period_label_ja})",
        f"生成日時: {data.generated_at_ja}",
        "----------------------------------------",
        f"総PV ({kpi.traffic_source_label}): {kpi.page_views:,} PV (訪問/UU: {kpi.unique_visitors:,})",
        f"Google検索: {kpi.search_clicks:,} Click / 表示 {kpi.search_impressions:,} (CTR {kpi.search_ctr_pct}%, 平均 {kpi.search_avg_position}位)",
        f"/owners/ 到達: {kpi.owners_pv:,} PV ({kpi.owners_reach_pct}%) / 自治体公式クリック: {kpi.official_link_clicks:,}",
        f"広告クリック (/go/): {kpi.ad_clicks:,} 回",
        "",
        "[自動分析ハイライト]",
        *(f"- {line}" for line in data.insights),
    ]
    if data.ai_commentary:
        text_lines += [
            "",
            f"[AIアナリスト総評 ({data.ai_commentary.provider})]",
            data.ai_commentary.headline,
            data.ai_commentary.detailed_analysis,
            *(
                f"案{p.id}: {p.title}（根拠: {p.reason} / 期待効果: {p.expected_impact}）"
                for p in data.ai_commentary.proposals
            ),
            "※ このメールに「案1を実装して」等と返信するとAIが自動実装・検査・本番反映します。",
        ]
    text_lines += [
        "",
        "[人気ページ TOP 10]",
        *(
            f"{i + 1}. [{p.kind_label}] {p.path}: {p.page_views:,} PV / 検索 {p.search_clicks} Click ({p.search_impressions} 表示)"
            for i, p in enumerate(data.top_pages)
        ),
        "",
        f"サイトURL: {data.site_url}",
    ]

    return subject, html, "\n".join(text_lines)
