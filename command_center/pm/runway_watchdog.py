#!/usr/bin/env python3
"""48h+ / 72h+ Buffer Runway Watchdog & Dispatch Planner (Feature F2).

Audits Personal Profile (Option B 4-slot cadence) and Company Page (Comparator
2-slot cadence + shareNow telemetry) via BufferClient, detects:
- < 48h P0 CRITICAL runway breaches & interior slot gaps
- < 72h P1 WARNING runway deficits (including boundary-extension slots)
- Legacy & off-slot scheduling drifts (e.g. 14:30 -> 16:30, 19:00 -> 20:30 AST)
- Orphan drafts, failed/error posts, disconnected/paused channels
- Scheduled posts missing native LinkedIn `firstComment`
Emits `state/runway_status.json` matching PROJECT.md Interface Contract #2.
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
    from . import buffer_client, publish_mutex
else:
    _SCRIPT_DIR = str(Path(__file__).resolve().parent)
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    import buffer_client  # type: ignore[no-redef]
    import publish_mutex  # type: ignore[no-redef]

AST_TZ = buffer_client.AST_TZ
UTC_TZ = buffer_client.UTC_TZ
DEFAULT_ORG_ID = buffer_client.DEFAULT_ORG_ID
PERSONAL_CHANNEL_ID = buffer_client.PERSONAL_CHANNEL_ID
COMPANY_CHANNEL_ID = buffer_client.COMPANY_CHANNEL_ID

DEFAULT_SLA_FLOOR_HOURS = 48
DEFAULT_SLA_TARGET_HOURS = 72
RUNWAY_SCAN_HORIZON_HOURS = 168
SLOT_MATCH_TOLERANCE_MINUTES = 15.0
MIN_LEAD_MINUTES = 15.0

PERSONAL_SLOTS: tuple[dict[str, Any], ...] = (
    {
        "hour": 8,
        "minute": 30,
        "pillar": "architect_to_cto",
        "target_skill": "vtt-personal-ccde-cyber-decks",
        "media_type": "image/png",
    },
    {
        "hour": 12,
        "minute": 30,
        "pillar": "cybersecurity_knowledge",
        "target_skill": "vtt-personal-ccde-cyber-decks",
        "media_type": "application/pdf",
    },
    {
        "hour": 16,
        "minute": 30,
        "pillar": "daily_tech_learning",
        "target_skill": "vtt-personal-daily-tech-learning",
        "media_type": "image/png",
    },
    {
        "hour": 20,
        "minute": 30,
        "pillar": "ccde_architecture",
        "target_skill": "vtt-personal-ccde-cyber-decks",
        "media_type": "application/pdf",
    },
)

COMPANY_SLOTS: tuple[dict[str, Any], ...] = (
    {
        "hour": 10,
        "minute": 30,
        "pillar": "netsec_comparator",
        "target_skill": "netsec-linkedin-comparator",
        "media_type": "image/png",
    },
    {
        "hour": 18,
        "minute": 0,
        "pillar": "netsec_comparator",
        "target_skill": "netsec-linkedin-comparator",
        "media_type": "image/png",
    },
)

PERSONAL_LEGACY_SLOT_MAP: dict[tuple[int, int], tuple[tuple[int, int], str]] = {
    (14, 30): ((16, 30), "legacy_1430_to_1630"),
    (19, 0): ((20, 30), "legacy_1900_to_2030"),
}

_PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2}


def _generate_nominal_slots(
    slot_specs: tuple[dict[str, Any], ...],
    start_exclusive_ast: datetime,
    end_inclusive_ast: datetime,
) -> list[dict[str, Any]]:
    """Generate ordered nominal slot instances in `(start_exclusive_ast, end_inclusive_ast]`."""
    slots: list[dict[str, Any]] = []
    start_day = start_exclusive_ast.date() - timedelta(days=1)
    end_day = end_inclusive_ast.date() + timedelta(days=1)
    day = start_day
    while day <= end_day:
        for spec in slot_specs:
            dt_ast = datetime(
                day.year,
                day.month,
                day.day,
                spec["hour"],
                spec["minute"],
                tzinfo=AST_TZ,
            )
            if start_exclusive_ast < dt_ast <= end_inclusive_ast:
                slots.append(
                    {
                        "dt": dt_ast,
                        "iso": buffer_client.format_ast_iso(dt_ast),
                        "pillar": spec["pillar"],
                        "target_skill": spec["target_skill"],
                        "media_type": spec["media_type"],
                        "hour": spec["hour"],
                        "minute": spec["minute"],
                    }
                )
        day += timedelta(days=1)
    slots.sort(key=lambda s: s["dt"])
    return slots


def _slot_spec_for_hm(
    slot_specs: tuple[dict[str, Any], ...],
    hour: int,
    minute: int,
) -> dict[str, Any]:
    for spec in slot_specs:
        if spec["hour"] == hour and spec["minute"] == minute:
            return spec
    return slot_specs[0]


def _classify_scheduled_posts(
    channel_key: str,
    slot_specs: tuple[dict[str, Any], ...],
    scheduled_posts: list[dict[str, Any]],
    now_ast: datetime,
) -> tuple[set[str], list[dict[str, Any]], float]:
    """Match scheduled posts to nominal slots, flagging legacy & off-slot drifts."""
    covered_slot_isos: set[str] = set()
    slot_drifts: list[dict[str, Any]] = []
    max_horizon_hours = 0.0
    cutoff_ast = now_ast - timedelta(minutes=5)

    for post in scheduled_posts:
        if not isinstance(post, dict):
            continue
        due_utc = buffer_client.parse_iso_datetime(post.get("dueAt"))
        if due_utc is None:
            continue
        due_ast = due_utc.astimezone(AST_TZ)
        if due_ast < cutoff_ast:
            continue

        horizon_h = max(0.0, (due_ast - now_ast).total_seconds() / 3600.0)
        if horizon_h > max_horizon_hours:
            max_horizon_hours = horizon_h

        # Candidate nominal slots across due_ast.date() +/- 1 day
        candidates: list[tuple[float, datetime, dict[str, Any]]] = []
        for offset in (-1, 0, 1):
            d = due_ast.date() + timedelta(days=offset)
            for spec in slot_specs:
                nom = datetime(d.year, d.month, d.day, spec["hour"], spec["minute"], tzinfo=AST_TZ)
                delta_min = abs((due_ast - nom).total_seconds()) / 60.0
                candidates.append((delta_min, nom, spec))
        candidates.sort(key=lambda item: (item[0], item[1]))
        best_delta, best_nom, _ = candidates[0]

        if best_delta <= SLOT_MATCH_TOLERANCE_MINUTES:
            covered_slot_isos.add(buffer_client.format_ast_iso(best_nom))
            continue

        # F19: Valid deferred Company intel posts scheduled >= 90m away from
        # nominal Comparator slots (10:30 / 18:00 AST) are NOT Comparator slot
        # drifts and MUST NOT falsely mark Comparator slots as covered.
        if channel_key == "company" and best_delta >= publish_mutex.COMPARATOR_BLACKOUT_MINUTES:
            continue

        # Post is > 15m off nominal slot -> classify drift
        expected_nom: datetime | None = None
        expected_spec: dict[str, Any] | None = None
        legacy_match = "off_slot_drift"

        if channel_key == "personal":
            for (leg_h, leg_m), ((tgt_h, tgt_m), label) in PERSONAL_LEGACY_SLOT_MAP.items():
                leg_dt = datetime(
                    due_ast.year, due_ast.month, due_ast.day, leg_h, leg_m, tzinfo=AST_TZ
                )
                if abs((due_ast - leg_dt).total_seconds()) / 60.0 <= SLOT_MATCH_TOLERANCE_MINUTES:
                    expected_nom = datetime(
                        due_ast.year, due_ast.month, due_ast.day, tgt_h, tgt_m, tzinfo=AST_TZ
                    )
                    expected_spec = _slot_spec_for_hm(slot_specs, tgt_h, tgt_m)
                    legacy_match = label
                    break

        if expected_nom is None or expected_spec is None:
            same_day_cands: list[tuple[float, datetime, dict[str, Any]]] = []
            for spec in slot_specs:
                nom = datetime(
                    due_ast.year, due_ast.month, due_ast.day, spec["hour"], spec["minute"], tzinfo=AST_TZ
                )
                delta_min = abs((due_ast - nom).total_seconds()) / 60.0
                same_day_cands.append((delta_min, nom, spec))
            # Tie-break forward to later slot (-nom.timestamp() on equal delta)
            same_day_cands.sort(key=lambda item: (item[0], -item[1].timestamp()))
            _, expected_nom, expected_spec = same_day_cands[0]

        expected_iso = buffer_client.format_ast_iso(expected_nom)
        covered_slot_isos.add(expected_iso)
        signed_delta_min = int(round((due_ast - expected_nom).total_seconds() / 60.0))
        abs_delta_min = abs(signed_delta_min)
        slot_label = f"{expected_spec['hour']:02d}:{expected_spec['minute']:02d} AST"
        if legacy_match.startswith("legacy_"):
            leg_str = due_ast.strftime("%H:%M AST")
            reason = f"Scheduled {abs_delta_min}m off Option B slot {slot_label} (legacy {leg_str})"
        else:
            reason = f"Scheduled {abs_delta_min}m off nominal slot {slot_label}"

        slot_drifts.append(
            {
                "post_id": str(post.get("id") or ""),
                "due_at_ast": buffer_client.format_ast_iso(due_ast),
                "expected_slot_ast": expected_iso,
                "delta_minutes": signed_delta_min,
                "legacy_match": legacy_match,
                "pillar": expected_spec["pillar"],
                "reason": reason,
            }
        )

    slot_drifts.sort(key=lambda d: d["due_at_ast"])
    return covered_slot_isos, slot_drifts, round(max_horizon_hours, 1)


def _format_orphan_drafts(draft_posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    orphans: list[dict[str, Any]] = []
    for post in draft_posts:
        if not isinstance(post, dict):
            continue
        text = str(post.get("text") or "")
        assets = post.get("assets") or []
        headline = publish_mutex.extract_headline(text)
        reason = "Asset-less draft sitting in Buffer" if len(assets) == 0 else "Unscheduled draft sitting in Buffer"
        orphans.append(
            {
                "post_id": str(post.get("id") or ""),
                "created_at": post.get("createdAt"),
                "due_at": post.get("dueAt"),
                "asset_count": len(assets),
                "char_count": len(text),
                "headline": headline[:120],
                "reason": reason,
            }
        )
    return orphans


def _evaluate_channel(
    *,
    channel_key: str,
    channel_id: str,
    slot_specs: tuple[dict[str, Any], ...],
    channel_meta: dict[str, Any],
    scheduled_posts: list[dict[str, Any]],
    draft_posts: list[dict[str, Any]],
    error_posts: list[dict[str, Any]],
    sent_posts: list[dict[str, Any]],
    now_utc: datetime,
    sla_floor_hours: float,
    sla_target_hours: float,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    now_utc = buffer_client.ensure_utc_datetime(now_utc)
    now_ast = now_utc.astimezone(AST_TZ)
    covered_isos, slot_drifts, max_horizon_hours = _classify_scheduled_posts(
        channel_key, slot_specs, scheduled_posts, now_ast
    )

    lead_start_ast = now_ast + timedelta(minutes=MIN_LEAD_MINUTES)
    scan_end_ast = now_ast + timedelta(hours=max(RUNWAY_SCAN_HORIZON_HOURS, sla_target_hours + 48))
    floor_end_ast = now_ast + timedelta(hours=sla_floor_hours)
    target_end_ast = now_ast + timedelta(hours=sla_target_hours)

    nominal_slots = _generate_nominal_slots(slot_specs, lead_start_ast, scan_end_ast)

    # Contiguous runway walk (prevents interior-gap false positives)
    last_contiguous_dt: datetime | None = None
    first_uncovered_slot: dict[str, Any] | None = None
    for slot in nominal_slots:
        if slot["iso"] in covered_isos:
            last_contiguous_dt = slot["dt"]
        else:
            first_uncovered_slot = slot
            break

    if last_contiguous_dt is None:
        raw_runway_hours = 0.0
        runway_hours = 0.0
    else:
        delta_sec = max(0.0, (last_contiguous_dt - now_ast).total_seconds())
        raw_runway_hours = delta_sec / 3600.0
        runway_hours = math.floor(delta_sec / 360.0) / 10.0

    missing_48h_slots = [
        s for s in nominal_slots
        if s["dt"] <= floor_end_ast and s["iso"] not in covered_isos
    ]
    missing_72h_slots = [
        s for s in nominal_slots
        if s["dt"] <= target_end_ast and s["iso"] not in covered_isos
    ]
    missing_slots_48h = [s["iso"] for s in missing_48h_slots]
    missing_slots_72h = [s["iso"] for s in missing_72h_slots]

    sla_48h_ok = (len(missing_slots_48h) == 0) and (raw_runway_hours >= sla_floor_hours)
    sla_72h_ok = (len(missing_slots_72h) == 0) and (raw_runway_hours >= sla_target_hours)

    # Missing firstComment audit on scheduled posts
    missing_first_comment_ids: list[str] = []
    for post in scheduled_posts:
        if not isinstance(post, dict):
            continue
        pid = str(post.get("id") or "")
        if not pid:
            continue
        if not buffer_client.extract_first_comment(post):
            missing_first_comment_ids.append(pid)

    orphan_drafts = _format_orphan_drafts(draft_posts)
    channel_health = {
        "name": channel_meta.get("name", ""),
        "timezone": channel_meta.get("timezone", ""),
        "isDisconnected": bool(channel_meta.get("isDisconnected", False)),
        "isLocked": bool(channel_meta.get("isLocked", False)),
        "isQueuePaused": bool(channel_meta.get("isQueuePaused", False)),
    }

    # Build dispatch orders
    orders: list[dict[str, Any]] = []
    emitted_produce_slots: set[str] = set()

    health_flags = [
        flag
        for flag in ("isDisconnected", "isLocked", "isQueuePaused")
        if channel_health[flag]
    ]
    if health_flags:
        orders.append(
            {
                "priority": "P0",
                "action": "restore_channel_health",
                "target_skill": "vtt-program-manager",
                "channel": channel_key,
                "slot_ast": buffer_client.format_ast_iso(now_ast),
                "pillar": "channel_health",
                "reason": (
                    f"{channel_key.title()} Buffer channel unhealthy: "
                    f"{', '.join(health_flags)} active"
                ),
            }
        )

    if error_posts:
        err_ids = [str(p.get("id") or "unknown") for p in error_posts[:5]]
        orders.append(
            {
                "priority": "P0",
                "action": "investigate_error_posts",
                "target_skill": "vtt-program-manager",
                "channel": channel_key,
                "slot_ast": buffer_client.format_ast_iso(now_ast),
                "pillar": "channel_health",
                "reason": (
                    f"{len(error_posts)} Buffer post(s) in error status on {channel_key} "
                    f"(ids: {', '.join(err_ids)})"
                ),
            }
        )

    for slot in missing_48h_slots:
        emitted_produce_slots.add(slot["iso"])
        orders.append(
            {
                "priority": "P0",
                "action": "produce_and_schedule",
                "target_skill": slot["target_skill"],
                "channel": channel_key,
                "slot_ast": slot["iso"],
                "pillar": slot["pillar"],
                "reason": f"Missing {channel_key} slot inside {int(sla_floor_hours)}h SLA floor",
            }
        )

    # Boundary extension rule for 48h floor (e.g., last slot inside 48h at +47.4h -> runway < 48.0h)
    if not sla_48h_ok and len(missing_48h_slots) == 0 and first_uncovered_slot is not None:
        if first_uncovered_slot["iso"] not in emitted_produce_slots:
            emitted_produce_slots.add(first_uncovered_slot["iso"])
            orders.append(
                {
                    "priority": "P0",
                    "action": "produce_and_schedule",
                    "target_skill": first_uncovered_slot["target_skill"],
                    "channel": channel_key,
                    "slot_ast": first_uncovered_slot["iso"],
                    "pillar": first_uncovered_slot["pillar"],
                    "reason": (
                        f"Contiguous runway ({runway_hours:.1f}h) below {int(sla_floor_hours)}h floor; "
                        "extend queue with next nominal slot"
                    ),
                }
            )

    for slot in missing_72h_slots:
        if slot["iso"] in emitted_produce_slots:
            continue
        emitted_produce_slots.add(slot["iso"])
        orders.append(
            {
                "priority": "P1",
                "action": "produce_and_schedule",
                "target_skill": slot["target_skill"],
                "channel": channel_key,
                "slot_ast": slot["iso"],
                "pillar": slot["pillar"],
                "reason": f"Missing {channel_key} slot inside {int(sla_target_hours)}h target horizon",
            }
        )

    # Boundary extension rule for 72h target
    if not sla_72h_ok and len(missing_72h_slots) == 0 and first_uncovered_slot is not None:
        if first_uncovered_slot["iso"] not in emitted_produce_slots:
            emitted_produce_slots.add(first_uncovered_slot["iso"])
            orders.append(
                {
                    "priority": "P1",
                    "action": "produce_and_schedule",
                    "target_skill": first_uncovered_slot["target_skill"],
                    "channel": channel_key,
                    "slot_ast": first_uncovered_slot["iso"],
                    "pillar": first_uncovered_slot["pillar"],
                    "reason": (
                        f"Contiguous runway ({runway_hours:.1f}h) below {int(sla_target_hours)}h target; "
                        "extend queue with next nominal slot"
                    ),
                }
            )

    for drift in slot_drifts:
        orders.append(
            {
                "priority": "P2",
                "action": "reschedule_drift",
                "target_skill": "vtt-program-manager",
                "channel": channel_key,
                "slot_ast": drift["expected_slot_ast"],
                "pillar": drift["pillar"],
                "reason": (
                    f"Reschedule post {drift['post_id']} from {drift['due_at_ast']} to "
                    f"{drift['expected_slot_ast']} ({drift['legacy_match']})"
                ),
            }
        )

    for draft in orphan_drafts:
        orders.append(
            {
                "priority": "P2",
                "action": "cleanup_orphan_draft",
                "target_skill": "vtt-program-manager",
                "channel": channel_key,
                "slot_ast": buffer_client.format_ast_iso(now_ast),
                "pillar": "queue_hygiene",
                "reason": f"Remove or resolve orphan draft {draft['post_id']}: {draft['reason']}",
            }
        )

    if missing_first_comment_ids:
        orders.append(
            {
                "priority": "P2",
                "action": "attach_first_comment",
                "target_skill": "vtt-linkedin-golden-hour-agent",
                "channel": channel_key,
                "slot_ast": buffer_client.format_ast_iso(now_ast),
                "pillar": "first_comment_enrichment",
                "reason": (
                    f"{len(missing_first_comment_ids)} scheduled {channel_key} post(s) missing "
                    "native LinkedIn firstComment"
                ),
            }
        )

    channel_report: dict[str, Any] = {
        "channel_id": channel_id,
        "scheduled_count": len(scheduled_posts),
        "draft_count": len(draft_posts),
        "error_count": len(error_posts),
        "runway_hours": runway_hours,
        "max_scheduled_horizon_hours": max_horizon_hours,
        "sla_48h_ok": sla_48h_ok,
        "sla_72h_ok": sla_72h_ok,
        "missing_slots_48h": missing_slots_48h,
        "missing_slots_72h": missing_slots_72h,
        "slot_drifts": slot_drifts,
        "missing_first_comment_ids": missing_first_comment_ids,
        "orphan_drafts": orphan_drafts,
        "channel_health": channel_health,
    }

    if channel_key == "company":
        # Sort sent posts locally by sentAt descending (live Buffer forbids sort_field='sentAt')
        def _sent_sort_key(p: dict[str, Any]) -> float:
            dt = (
                buffer_client.parse_iso_datetime(p.get("sentAt"))
                or buffer_client.parse_iso_datetime(p.get("dueAt"))
                or buffer_client.parse_iso_datetime(p.get("createdAt"))
            )
            return dt.timestamp() if dt else 0.0

        valid_sent = [p for p in sent_posts if isinstance(p, dict)]
        sorted_sent = sorted(valid_sent, key=_sent_sort_key, reverse=True)
        share_now_posts = [p for p in sorted_sent if publish_mutex.is_share_now_post(p)]
        share_now_today = 0
        last_share_now_dt: datetime | None = None
        for p in share_now_posts:
            ts = (
                buffer_client.parse_iso_datetime(p.get("sentAt"))
                or buffer_client.parse_iso_datetime(p.get("dueAt"))
                or buffer_client.parse_iso_datetime(p.get("createdAt"))
            )
            if ts is None or ts > now_utc + timedelta(minutes=1):
                continue
            if last_share_now_dt is None or ts > last_share_now_dt:
                last_share_now_dt = ts
            if ts.astimezone(AST_TZ).date() == now_ast.date():
                share_now_today += 1

        elapsed_ok = True
        if last_share_now_dt is not None:
            elapsed_min = (now_utc - last_share_now_dt).total_seconds() / 60.0
            elapsed_ok = elapsed_min >= publish_mutex.MIN_SHARE_NOW_SPACING_MINUTES

        min_blackout_delta, _ = publish_mutex.nearest_comparator_blackout_delta(
            now_ast, scheduled_company_posts=scheduled_posts
        )
        blackout_ok = min_blackout_delta >= publish_mutex.COMPARATOR_BLACKOUT_MINUTES

        channel_report["share_now_today_count"] = share_now_today
        channel_report["last_share_now_utc"] = (
            buffer_client.format_utc_iso(last_share_now_dt) if last_share_now_dt else None
        )
        channel_report["share_now_cooldown_ok"] = bool(
            (share_now_today < publish_mutex.MAX_COMPANY_SHARE_NOW_PER_DAY)
            and elapsed_ok
        )
        channel_report["comparator_blackout_active"] = not blackout_ok

    return channel_report, orders


def audit_runway(
    *,
    client: buffer_client.BufferClient | None = None,
    now_utc: datetime | None = None,
    sla_floor_hours: float = DEFAULT_SLA_FLOOR_HOURS,
    sla_target_hours: float = DEFAULT_SLA_TARGET_HOURS,
) -> dict[str, Any]:
    """Run a complete read-only Buffer runway & hygiene audit across both channels."""
    now = buffer_client.ensure_utc_datetime(now_utc)
    buf = client or buffer_client.BufferClient()

    org_info = buf.get_organization_limits()
    raw_limit = org_info.get("scheduledPosts")
    org_scheduled_limit = int(raw_limit) if raw_limit is not None else 5000

    personal_meta = buf.get_channel(PERSONAL_CHANNEL_ID)
    company_meta = buf.get_channel(COMPANY_CHANNEL_ID)

    personal_scheduled = buf.list_posts(
        PERSONAL_CHANNEL_ID, ["scheduled"], first=100, sort_field="dueAt", direction="asc"
    )
    personal_drafts = buf.list_posts(
        PERSONAL_CHANNEL_ID, ["draft"], first=50, sort_field="createdAt", direction="desc"
    )
    personal_errors = buf.list_posts(
        PERSONAL_CHANNEL_ID, ["error"], first=50, sort_field="dueAt", direction="desc"
    )

    company_scheduled = buf.list_posts(
        COMPANY_CHANNEL_ID, ["scheduled"], first=100, sort_field="dueAt", direction="asc"
    )
    company_drafts = buf.list_posts(
        COMPANY_CHANNEL_ID, ["draft"], first=50, sort_field="createdAt", direction="desc"
    )
    company_errors = buf.list_posts(
        COMPANY_CHANNEL_ID, ["error"], first=50, sort_field="dueAt", direction="desc"
    )
    # Use sort_field="dueAt" (live Buffer rejects sort_field="sentAt"), then sort locally by sentAt.
    company_sent = buf.list_posts(
        COMPANY_CHANNEL_ID, ["sent"], first=50, sort_field="dueAt", direction="desc"
    )

    personal_report, personal_orders = _evaluate_channel(
        channel_key="personal",
        channel_id=PERSONAL_CHANNEL_ID,
        slot_specs=PERSONAL_SLOTS,
        channel_meta=personal_meta,
        scheduled_posts=personal_scheduled,
        draft_posts=personal_drafts,
        error_posts=personal_errors,
        sent_posts=[],
        now_utc=now,
        sla_floor_hours=sla_floor_hours,
        sla_target_hours=sla_target_hours,
    )
    company_report, company_orders = _evaluate_channel(
        channel_key="company",
        channel_id=COMPANY_CHANNEL_ID,
        slot_specs=COMPANY_SLOTS,
        channel_meta=company_meta,
        scheduled_posts=company_scheduled,
        draft_posts=company_drafts,
        error_posts=company_errors,
        sent_posts=company_sent,
        now_utc=now,
        sla_floor_hours=sla_floor_hours,
        sla_target_hours=sla_target_hours,
    )

    all_orders = personal_orders + company_orders
    all_orders.sort(
        key=lambda o: (
            _PRIORITY_RANK.get(o["priority"], 99),
            o.get("slot_ast") or "",
            o.get("channel") or "",
            o.get("action") or "",
        )
    )

    any_unhealthy = any(
        ch["channel_health"]["isDisconnected"]
        or ch["channel_health"]["isLocked"]
        or ch["channel_health"]["isQueuePaused"]
        or ch["error_count"] > 0
        for ch in (personal_report, company_report)
    )

    if (not personal_report["sla_48h_ok"]) or (not company_report["sla_48h_ok"]) or any_unhealthy:
        overall_status = "CRITICAL"
    elif (
        (not personal_report["sla_72h_ok"])
        or (not company_report["sla_72h_ok"])
        or bool(personal_report["slot_drifts"])
        or bool(company_report["slot_drifts"])
        or bool(personal_report["orphan_drafts"])
        or bool(company_report["orphan_drafts"])
        or (not company_report.get("share_now_cooldown_ok", True))
    ):
        overall_status = "WARNING"
    else:
        overall_status = "HEALTHY"

    return {
        "generated_utc": buffer_client.format_utc_iso(now),
        "generated_ast": buffer_client.format_ast_iso(now),
        "sla_floor_hours": int(sla_floor_hours) if float(sla_floor_hours).is_integer() else sla_floor_hours,
        "sla_target_hours": int(sla_target_hours) if float(sla_target_hours).is_integer() else sla_target_hours,
        "org_scheduled_limit": org_scheduled_limit,
        "overall_status": overall_status,
        "channels": {
            "personal": personal_report,
            "company": company_report,
        },
        "dispatch_orders": all_orders,
    }


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="runway_watchdog",
        description="Audit Personal & Company Buffer queues against 48h/72h runway SLAs (F2).",
    )
    parser.add_argument(
        "--out",
        default="state/runway_status.json",
        help="Destination path for runway_status.json (skipped with --dry-run).",
    )
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Override current UTC ISO-8601 timestamp for deterministic auditing.",
    )
    parser.add_argument(
        "--sla-floor-hours",
        type=float,
        default=DEFAULT_SLA_FLOOR_HOURS,
        help="Hard SLA floor in hours (default: 48).",
    )
    parser.add_argument(
        "--sla-target-hours",
        type=float,
        default=DEFAULT_SLA_TARGET_HOURS,
        help="Rolling SLA target in hours (default: 72).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run read-only audit and print JSON without writing --out.",
    )
    parser.add_argument(
        "--fail-on-critical",
        action="store_true",
        help="Exit with status 2 if overall_status == CRITICAL.",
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
        report = audit_runway(
            now_utc=now_dt,
            sla_floor_hours=args.sla_floor_hours,
            sla_target_hours=args.sla_target_hours,
        )
        if not args.dry_run:
            buffer_client.atomic_write_json(Path(args.out), report)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if args.fail_on_critical and report["overall_status"] == "CRITICAL":
            return 2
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
