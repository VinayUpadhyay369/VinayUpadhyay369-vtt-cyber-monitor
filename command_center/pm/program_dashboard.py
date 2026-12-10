#!/usr/bin/env python3
"""Executive Program Manager Command Center Dashboard Generator (Feature F5).

Synthesizes M1 core state (`runway_status.json`, `publish_mutex.json`,
`staging_vault/`) together with optional M2/M3 state (`growth_kpi.json`,
`metrics_ledger.json`, `optimization_directives.json`, `editorial_calendar.json`,
`audit_report.json`) into:
- `state/EXECUTIVE_DASHBOARD.md`
- `state/executive_dashboard.json`

Gracefully degrades when M2/M3 state files are not yet present.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sys
from typing import Any

if __package__:
    from . import buffer_client, runway_watchdog
else:
    _SCRIPT_DIR = str(Path(__file__).resolve().parent)
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    import buffer_client  # type: ignore[no-redef]
    import runway_watchdog  # type: ignore[no-redef]

UTC_TZ = buffer_client.UTC_TZ
AST_TZ = buffer_client.AST_TZ


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Safely coerce a numeric value to a finite float, defaulting on invalid types."""
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _safe_int(value: Any, default: int = 0) -> int:
    """Safely coerce a value to int, defaulting on invalid types."""
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_list(value: Any) -> list[Any]:
    """Return `value` if it is a list, otherwise an empty list."""
    return value if isinstance(value, list) else []


def _load_optional_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data, None
        return None, f"{path.name} root is not a JSON object"
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"Failed to parse {path.name}: {exc}"


def summarize_staging_vault(vault_dir: Path, now_utc: datetime) -> dict[str, Any]:
    """Inspect `staging_vault/{personal,company}/*/manifest.json` without mutating files."""
    now_utc = buffer_client.ensure_utc_datetime(now_utc)
    summary: dict[str, Any] = {}
    for ch_name in ("personal", "company"):
        ch_dir = vault_dir / ch_name
        ready = 0
        promoted = 0
        expired = 0
        malformed = 0
        ready_dts: list[tuple[datetime, str]] = []
        if ch_dir.is_dir():
            for mpath in sorted(ch_dir.glob("*/manifest.json")):
                try:
                    data = json.loads(mpath.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    malformed += 1
                    continue
                if not isinstance(data, dict):
                    malformed += 1
                    continue
                if data.get("promoted_post_id"):
                    promoted += 1
                    continue
                due_dt = buffer_client.parse_iso_datetime(data.get("due_at_ast"))
                if due_dt is None:
                    malformed += 1
                    continue
                if due_dt <= now_utc:
                    expired += 1
                else:
                    ready += 1
                    ready_dts.append((due_dt, buffer_client.format_ast_iso(due_dt)))
        ready_dts.sort(key=lambda item: item[0])
        summary[ch_name] = {
            "ready_unpromoted": ready,
            "promoted": promoted,
            "expired": expired,
            "malformed": malformed,
            "earliest_staged_ast": ready_dts[0][1] if ready_dts else None,
            "latest_staged_ast": ready_dts[-1][1] if ready_dts else None,
        }
    return summary


def summarize_publish_mutex(mutex_data: dict[str, Any] | None, now_utc: datetime) -> dict[str, Any]:
    """Summarize recent 72h and AST-today activity from `state/publish_mutex.json`."""
    now_utc = buffer_client.ensure_utc_datetime(now_utc)
    empty_lanes = {
        "cyber_intel": 0,
        "product_release": 0,
        "netsec_comparator": 0,
        "unclassified": 0,
        "deferred_today": 0,
    }
    if not mutex_data:
        return {
            "available": False,
            "updated_utc": None,
            "total_entries": 0,
            "entries_last_72h": 0,
            "company_share_now_today": 0,
            "company_lanes_today": empty_lanes,
        }
    entries = mutex_data.get("entries")
    if not isinstance(entries, list):
        entries = []
    cutoff_72h = now_utc - timedelta(hours=72)
    today_ast = now_utc.astimezone(AST_TZ).date()
    recent_72h = 0
    company_sn_today = 0
    lanes_today = dict(empty_lanes)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        ts = buffer_client.parse_iso_datetime(
            entry.get("published_at_utc") or entry.get("recorded_utc")
        )
        if ts is None:
            continue
        if ts >= cutoff_72h:
            recent_72h += 1
        if (
            entry.get("channel_id") == buffer_client.COMPANY_CHANNEL_ID
            and ts.astimezone(AST_TZ).date() == today_ast
        ):
            if entry.get("mode") == "shareNow":
                company_sn_today += 1
            raw_lane = entry.get("lane")
            lane_key = (
                raw_lane.strip().lower()
                if isinstance(raw_lane, str)
                and raw_lane.strip().lower()
                in ("cyber_intel", "product_release", "netsec_comparator")
                else "unclassified"
            )
            lanes_today[lane_key] += 1
            if entry.get("mode") == "customScheduled" and lane_key in (
                "cyber_intel",
                "product_release",
            ):
                lanes_today["deferred_today"] += 1
    return {
        "available": True,
        "updated_utc": mutex_data.get("updated_utc"),
        "total_entries": len(entries),
        "entries_last_72h": recent_72h,
        "company_share_now_today": company_sn_today,
        "company_lanes_today": lanes_today,
    }


def _build_alerts(
    runway: dict[str, Any] | None,
    staging: dict[str, Any],
    compliance: dict[str, Any] | None,
    parse_warnings: list[str],
) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    for warn in parse_warnings:
        alerts.append({"severity": "WARNING", "source": "state_loader", "message": warn})

    if runway is None:
        alerts.append(
            {
                "severity": "WARNING",
                "source": "runway_watchdog",
                "message": "state/runway_status.json not found; run runway_watchdog.py first.",
            }
        )
    else:
        raw_channels = runway.get("channels")
        channels = raw_channels if isinstance(raw_channels, dict) else {}
        for ch_key in ("personal", "company"):
            raw_ch = channels.get(ch_key)
            ch = raw_ch if isinstance(raw_ch, dict) else {}
            ch_health = ch.get("channel_health") if isinstance(ch.get("channel_health"), dict) else {}
            active_health_flags = [
                flag
                for flag in ("isDisconnected", "isLocked", "isQueuePaused")
                if ch_health.get(flag) is True
            ]
            if active_health_flags:
                alerts.append(
                    {
                        "severity": "CRITICAL",
                        "source": "runway_watchdog",
                        "message": (
                            f"{ch_key.title()} channel health CRITICAL: "
                            f"{', '.join(active_health_flags)}."
                        ),
                    }
                )
            err_count = _safe_int(ch.get("error_count"), 0)
            if err_count > 0:
                alerts.append(
                    {
                        "severity": "CRITICAL",
                        "source": "runway_watchdog",
                        "message": f"{ch_key.title()} channel has {err_count} Buffer post(s) in error status.",
                    }
                )
            runway_h = _safe_float(ch.get("runway_hours"), 0.0)
            if ch.get("sla_48h_ok") is False:
                alerts.append(
                    {
                        "severity": "CRITICAL",
                        "source": "runway_watchdog",
                        "message": (
                            f"{ch_key.title()} channel below 48h SLA floor "
                            f"(runway={runway_h:.1f}h, "
                            f"missing_48h={len(_safe_list(ch.get('missing_slots_48h')))})."
                        ),
                    }
                )
            elif ch.get("sla_72h_ok") is False:
                alerts.append(
                    {
                        "severity": "WARNING",
                        "source": "runway_watchdog",
                        "message": (
                            f"{ch_key.title()} channel below 72h rolling target "
                            f"(runway={runway_h:.1f}h, "
                            f"missing_72h={len(_safe_list(ch.get('missing_slots_72h')))})."
                        ),
                    }
                )
            drifts = _safe_list(ch.get("slot_drifts"))
            if drifts:
                alerts.append(
                    {
                        "severity": "WARNING",
                        "source": "runway_watchdog",
                        "message": f"{ch_key.title()} has {len(drifts)} slot drift(s) requiring reschedule.",
                    }
                )
            orphans = _safe_list(ch.get("orphan_drafts"))
            if orphans:
                alerts.append(
                    {
                        "severity": "WARNING",
                        "source": "runway_watchdog",
                        "message": f"{ch_key.title()} has {len(orphans)} orphan draft(s) in Buffer.",
                    }
                )
            missing_fc = _safe_list(ch.get("missing_first_comment_ids"))
            if missing_fc:
                alerts.append(
                    {
                        "severity": "INFO",
                        "source": "runway_watchdog",
                        "message": (
                            f"{ch_key.title()} has {len(missing_fc)} scheduled post(s) missing native firstComment."
                        ),
                    }
                )
            if ch_key == "company" and ch.get("share_now_cooldown_ok") is False:
                alerts.append(
                    {
                        "severity": "WARNING",
                        "source": "publish_mutex",
                        "message": (
                            f"Company shareNow cooldown/cap/blackout active "
                            f"(today={_safe_int(ch.get('share_now_today_count'), 0)}/3)."
                        ),
                    }
                )

    for ch_name, st in staging.items():
        if st.get("malformed", 0) > 0:
            alerts.append(
                {
                    "severity": "WARNING",
                    "source": "staging_vault",
                    "message": f"staging_vault/{ch_name} has {st['malformed']} malformed bundle(s).",
                }
            )
        if st.get("expired", 0) > 0:
            alerts.append(
                {
                    "severity": "INFO",
                    "source": "staging_vault",
                    "message": f"staging_vault/{ch_name} has {st['expired']} expired unpromoted bundle(s).",
                }
            )

    if compliance:
        overall_comp = str(compliance.get("overall_status") or compliance.get("status") or "").upper()
        raw_findings = compliance.get("findings")
        if raw_findings is None:
            raw_findings = compliance.get("issues")
        findings = _safe_list(raw_findings)
        if overall_comp in ("CRITICAL", "FAIL", "FAILED"):
            alerts.append(
                {
                    "severity": "CRITICAL",
                    "source": "compliance_auditor",
                    "message": f"Ecosystem compliance audit status={overall_comp} ({len(findings)} finding(s)).",
                }
            )
        elif overall_comp in ("WARNING", "WARN") or findings:
            alerts.append(
                {
                    "severity": "WARNING",
                    "source": "compliance_auditor",
                    "message": f"Ecosystem compliance audit reported {len(findings)} finding(s).",
                }
            )

    return alerts


def _render_markdown(payload: dict[str, Any]) -> str:
    runway = payload.get("runway") if isinstance(payload.get("runway"), dict) else {}
    channels = runway.get("channels") if isinstance(runway.get("channels"), dict) else {}
    personal = channels.get("personal") if isinstance(channels.get("personal"), dict) else {}
    company = channels.get("company") if isinstance(channels.get("company"), dict) else {}
    dispatch_orders = [o for o in _safe_list(payload.get("dispatch_orders")) if isinstance(o, dict)]
    staging = payload.get("staging_vault") if isinstance(payload.get("staging_vault"), dict) else {}
    mutex = payload.get("publish_mutex") if isinstance(payload.get("publish_mutex"), dict) else {}
    growth = payload.get("growth_kpi")
    metrics = payload.get("metrics_summary")
    editorial = payload.get("editorial_summary")
    compliance = payload.get("compliance_summary")
    alerts = [a for a in _safe_list(payload.get("alerts")) if isinstance(a, dict)]

    sla_floor = runway.get("sla_floor_hours", 48)
    sla_target = runway.get("sla_target_hours", 72)
    org_cap = runway.get("org_scheduled_limit", 5000)

    lines: list[str] = [
        "# VTT LinkedIn Executive Program Manager — Command Center Dashboard",
        "",
        "## 1. Executive Summary",
        "",
        f"- **Overall Status:** `{payload['overall_status']}`",
        f"- **Generated (AST / Asia/Qatar):** `{payload['generated_ast']}`",
        f"- **Generated (UTC):** `{payload['generated_utc']}`",
        f"- **Runway SLA Policy:** Hard Floor `>= {sla_floor}h` (P0) | Rolling Target `>= {sla_target}h` (P1)",
        f"- **Buffer Org Scheduled Capacity:** `{org_cap}` posts (`Org 6a24471ec35a1b9f38b08a7a`)",
        f"- **Active Alerts:** `{len(alerts)}` | **Dispatch Orders:** `{len(dispatch_orders)}`",
        "",
        "## 2. Channel Runway & Queue Hygiene",
        "",
    ]

    if runway:
        lines.extend(
            [
                "| Channel | Scheduled | Drafts | Runway (h) | 48h SLA | 72h SLA | Missing 48h | Missing 72h | Drifts | Missing firstComment | shareNow Today / Cooldown |",
                "|---|---:|---:|---:|---|---|---:|---:|---:|---:|---|",
                (
                    f"| **Personal** (`6a244779c687a22dd469cdc4`) "
                    f"| {_safe_int(personal.get('scheduled_count'), 0)} "
                    f"| {_safe_int(personal.get('draft_count'), 0)} "
                    f"| {_safe_float(personal.get('runway_hours'), 0.0):.1f}h "
                    f"| {'PASS' if personal.get('sla_48h_ok') else 'BREACH'} "
                    f"| {'PASS' if personal.get('sla_72h_ok') else 'BELOW'} "
                    f"| {len(_safe_list(personal.get('missing_slots_48h')))} "
                    f"| {len(_safe_list(personal.get('missing_slots_72h')))} "
                    f"| {len(_safe_list(personal.get('slot_drifts')))} "
                    f"| {len(_safe_list(personal.get('missing_first_comment_ids')))} "
                    f"| N/A |"
                ),
                (
                    f"| **Company** (`6adddd022f1f5ed648c718d5`) "
                    f"| {_safe_int(company.get('scheduled_count'), 0)} "
                    f"| {_safe_int(company.get('draft_count'), 0)} "
                    f"| {_safe_float(company.get('runway_hours'), 0.0):.1f}h "
                    f"| {'PASS' if company.get('sla_48h_ok') else 'BREACH'} "
                    f"| {'PASS' if company.get('sla_72h_ok') else 'BELOW'} "
                    f"| {len(_safe_list(company.get('missing_slots_48h')))} "
                    f"| {len(_safe_list(company.get('missing_slots_72h')))} "
                    f"| {len(_safe_list(company.get('slot_drifts')))} "
                    f"| {len(_safe_list(company.get('missing_first_comment_ids')))} "
                    f"| {_safe_int(company.get('share_now_today_count'), 0)}/3 ({'OK' if company.get('share_now_cooldown_ok', True) else 'ACTIVE'}) |"
                ),
                "",
            ]
        )
    else:
        lines.extend(["*Awaiting `state/runway_status.json` (run `runway_watchdog.py`).*", ""])

    lines.extend(["## 3. Priority Dispatch Orders", ""])
    if dispatch_orders:
        lines.extend(
            [
                "| Priority | Channel | Slot (AST) | Pillar | Target Skill | Action | Reason |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for order in dispatch_orders:
            lines.append(
                f"| `{order.get('priority', 'P2')}` "
                f"| {order.get('channel', '')} "
                f"| `{order.get('slot_ast', '')}` "
                f"| {order.get('pillar', '')} "
                f"| `{order.get('target_skill', '')}` "
                f"| {order.get('action', 'dispatch')} "
                f"| {order.get('reason', '')} |"
            )
        lines.append("")
    else:
        lines.extend(["No open dispatch orders — both channels meet 72h+ runway and hygiene targets.", ""])

    lines.extend(
        [
            "## 4. Staging Vault Readiness (Days 3–7 Sealed Buffer)",
            "",
            "| Channel | Ready (Unpromoted) | Promoted | Expired | Malformed | Earliest Ready (AST) | Latest Ready (AST) |",
            "|---|---:|---:|---:|---:|---|---|",
        ]
    )
    for ch_name in ("personal", "company"):
        st = staging.get(ch_name) if isinstance(staging.get(ch_name), dict) else {}
        lines.append(
            f"| **{ch_name.title()}** "
            f"| {st.get('ready_unpromoted', 0)} "
            f"| {st.get('promoted', 0)} "
            f"| {st.get('expired', 0)} "
            f"| {st.get('malformed', 0)} "
            f"| `{st.get('earliest_staged_ast') or '—'}` "
            f"| `{st.get('latest_staged_ast') or '—'}` |"
        )
    lines.append("")

    lines.extend(
        [
            "## 5. 60-Day 15,000 Follower & Top 1% Tech World KPI Tracker",
            "",
            "- **Mission Targets:** `+15,000` net new followers in `60` days (`250/day` avg ramped curve) | LinkedIn SSI `>= 85/100` across all 4 pillars (Top 1% Tech World).",
        ]
    )
    if growth and isinstance(growth, dict) and growth.get("available"):
        g_raw = growth.get("data") if isinstance(growth.get("data"), dict) else {}
        lines.extend(
            [
                f"- **Current Followers:** `{g_raw.get('current_followers', 'N/A')}` | **Target (60d):** `{g_raw.get('target_followers', 15000)}` | **Pacing Status:** `{g_raw.get('pacing_status', 'TRACKING')}`",
                f"- **Daily Velocity:** `{g_raw.get('daily_velocity', 'N/A')}` followers/day | **Required Velocity:** `{g_raw.get('required_daily_velocity', 250)}` followers/day",
                f"- **LinkedIn SSI Composite:** `{g_raw.get('ssi_total', 'N/A')}/100` (Target `>= 85/100`)",
            ]
        )
    else:
        lines.append("- **Follower & SSI Curve:** *Awaiting M2/M3 sync (`state/growth_kpi.json` not yet populated).*")

    if metrics and metrics.get("available"):
        m_raw = metrics.get("data") if isinstance(metrics.get("data"), dict) else {}
        lines.append(
            f"- **Buffer Metrics Ledger:** Updated `{m_raw.get('generated_utc', 'N/A')}` | "
            f"Tracked Posts: `{m_raw.get('post_count', len(_safe_list(m_raw.get('posts'))))}`"
        )
    else:
        lines.append("- **Buffer Performance Metrics:** *Awaiting M2/M3 sync (`state/metrics_ledger.json` not yet populated).*")

    if editorial and editorial.get("available"):
        e_raw = editorial.get("data") if isinstance(editorial.get("data"), dict) else {}
        lines.append(
            f"- **Master Editorial Calendar:** Horizon `{e_raw.get('days', 'N/A')}d` | "
            f"Generated `{e_raw.get('generated_utc', 'N/A')}`"
        )
    else:
        lines.append("- **Master Editorial Calendar:** *Awaiting M2/M3 sync (`state/editorial_calendar.json` not yet populated).*")
    lines.append("")

    lanes_today = (
        mutex.get("company_lanes_today")
        if isinstance(mutex.get("company_lanes_today"), dict)
        else {}
    )
    lines.extend(
        [
            "## 6. Fleet Health, Publish Mutex & Governance Drift Alerts",
            "",
            (
                f"- **Publish Mutex Ledger:** `entries_total={mutex.get('total_entries', 0)}`, "
                f"`entries_last_72h={mutex.get('entries_last_72h', 0)}`, "
                f"`company_share_now_today={mutex.get('company_share_now_today', 0)}/3`"
            ),
            (
                f"- **Company Smart Lanes Today (AST):** "
                f"`cyber_intel={lanes_today.get('cyber_intel', 0)}/2`, "
                f"`product_release={lanes_today.get('product_release', 0)}/2`, "
                f"`netsec_comparator={lanes_today.get('netsec_comparator', 0)}/2`, "
                f"`deferred_to_slot={lanes_today.get('deferred_today', 0)}`"
            ),
        ]
    )
    if compliance and compliance.get("available"):
        c_raw = compliance.get("data") if isinstance(compliance.get("data"), dict) else {}
        raw_findings = c_raw.get("findings")
        if raw_findings is None:
            raw_findings = c_raw.get("issues")
        findings = _safe_list(raw_findings)
        lines.append(
            f"- **Ecosystem Compliance Audit:** Status=`{c_raw.get('overall_status', c_raw.get('status', 'OK'))}` | "
            f"Findings=`{len(findings)}`"
        )
    else:
        lines.append("- **Ecosystem Compliance Audit:** *Awaiting M2/M3 sync (`state/audit_report.json` not yet populated).*")
    lines.append("")

    if alerts:
        lines.extend(["### Active Alerts", ""])
        for alert in alerts:
            lines.append(f"- **[{alert['severity']}]** (`{alert['source']}`): {alert['message']}")
        lines.append("")
    else:
        lines.extend(["No active governance or operational alerts.", ""])

    return "\n".join(lines)


def generate_dashboard(
    *,
    state_dir: Path = Path("state"),
    vault_dir: Path = Path("staging_vault"),
    out_md: Path = Path("state/EXECUTIVE_DASHBOARD.md"),
    out_json: Path = Path("state/executive_dashboard.json"),
    now_utc: datetime | None = None,
    live_refresh: bool = False,
    client: buffer_client.BufferClient | None = None,
) -> dict[str, Any]:
    """Build and atomically write both Executive Markdown and JSON dashboards."""
    now = buffer_client.ensure_utc_datetime(now_utc)
    sdir = Path(state_dir)
    vdir = Path(vault_dir)

    parse_warnings: list[str] = []

    if live_refresh:
        runway_data: dict[str, Any] | None = runway_watchdog.audit_runway(
            client=client, now_utc=now
        )
    else:
        runway_data, warn = _load_optional_json(sdir / "runway_status.json")
        if warn:
            parse_warnings.append(warn)

    mutex_raw, warn = _load_optional_json(sdir / "publish_mutex.json")
    if warn:
        parse_warnings.append(warn)

    growth_raw, warn = _load_optional_json(sdir / "growth_kpi.json")
    if warn:
        parse_warnings.append(warn)

    metrics_raw, warn = _load_optional_json(sdir / "metrics_ledger.json")
    if warn:
        parse_warnings.append(warn)

    opt_raw, warn = _load_optional_json(sdir / "optimization_directives.json")
    if warn:
        parse_warnings.append(warn)

    editorial_raw, warn = _load_optional_json(sdir / "editorial_calendar.json")
    if warn:
        parse_warnings.append(warn)

    audit_raw, warn = _load_optional_json(sdir / "audit_report.json")
    if warn:
        parse_warnings.append(warn)

    staging_summary = summarize_staging_vault(vdir, now)
    mutex_summary = summarize_publish_mutex(mutex_raw, now)
    alerts = _build_alerts(runway_data, staging_summary, audit_raw, parse_warnings)

    # Determine unified overall_status
    if runway_data and runway_data.get("overall_status") in ("HEALTHY", "WARNING", "CRITICAL"):
        overall_status = str(runway_data["overall_status"])
    else:
        overall_status = "WARNING"

    if any(a["severity"] == "CRITICAL" for a in alerts):
        overall_status = "CRITICAL"
    elif overall_status == "HEALTHY" and any(a["severity"] == "WARNING" for a in alerts):
        overall_status = "WARNING"

    payload: dict[str, Any] = {
        "generated_utc": buffer_client.format_utc_iso(now),
        "generated_ast": buffer_client.format_ast_iso(now),
        "overall_status": overall_status,
        "runway": runway_data,
        "dispatch_orders": [
            o for o in _safe_list((runway_data or {}).get("dispatch_orders")) if isinstance(o, dict)
        ],
        "staging_vault": staging_summary,
        "publish_mutex": mutex_summary,
        "growth_kpi": {
            "available": growth_raw is not None,
            "target_followers_60d": 15000,
            "target_daily_avg": 250,
            "target_ssi_min": 85,
            "data": growth_raw,
        },
        "metrics_summary": {
            "available": metrics_raw is not None,
            "data": metrics_raw,
            "optimization_directives": opt_raw,
        },
        "editorial_summary": {
            "available": editorial_raw is not None,
            "data": editorial_raw,
        },
        "compliance_summary": {
            "available": audit_raw is not None,
            "data": audit_raw,
        },
        "alerts": alerts,
    }

    markdown = buffer_client.sanitize_secret_text(_render_markdown(payload))
    buffer_client.atomic_write_text(Path(out_md), markdown)
    buffer_client.atomic_write_json(Path(out_json), payload)
    return payload


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="program_dashboard",
        description="Generate VTT Executive Command Center Markdown + JSON dashboard (F5).",
    )
    parser.add_argument("--state-dir", default="state", help="Directory containing JSON state ledgers.")
    parser.add_argument("--vault-dir", default="staging_vault", help="Root staging_vault directory.")
    parser.add_argument(
        "--out-md",
        default="state/EXECUTIVE_DASHBOARD.md",
        help="Output path for Markdown executive dashboard.",
    )
    parser.add_argument(
        "--out-json",
        default="state/executive_dashboard.json",
        help="Output path for machine-readable JSON dashboard.",
    )
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Override current UTC ISO-8601 timestamp.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Refresh live runway audit from Buffer before rendering dashboard.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    try:
        now_dt: datetime | None = None
        if args.now_utc:
            now_dt = buffer_client.parse_iso_datetime(args.now_utc)
            if now_dt is None:
                raise ValueError(f"Invalid --now-utc ISO timestamp: {args.now_utc!r}")
        result = generate_dashboard(
            state_dir=Path(args.state_dir),
            vault_dir=Path(args.vault_dir),
            out_md=Path(args.out_md),
            out_json=Path(args.out_json),
            now_utc=now_dt,
            live_refresh=args.live,
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "overall_status": result["overall_status"],
                    "generated_utc": result["generated_utc"],
                    "generated_ast": result["generated_ast"],
                    "out_md": args.out_md,
                    "out_json": args.out_json,
                    "alert_count": len(result["alerts"]),
                    "dispatch_order_count": len(result["dispatch_orders"]),
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    except (buffer_client.BufferAPIError, ValueError) as exc:
        print(
            json.dumps(
                {"ok": False, "error": buffer_client.sanitize_secret_text(str(exc))},
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
