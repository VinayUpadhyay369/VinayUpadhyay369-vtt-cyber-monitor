#!/usr/bin/env python3
"""Live Buffer Metrics Harvester (Feature F6).

Collects live ``post.metrics`` (impressions, reach, reactions, comments, shares,
engagementRate) and 7-day / 30-day ``aggregatedPostMetrics`` across both Vinay
Upadhyay Personal Profile (``6a244779c687a22dd469cdc4``) and Vinay's Take on
Tech Company Page (``6adddd022f1f5ed648c718d5``), persisting normalized post
records and historical time-series snapshots atomically to
``state/metrics_ledger.json``.

Pure Python 3.12 stdlib only. Supports package mode
(``python3 -m command_center.analytics.harvest_metrics``) and isolated
standalone mode (``python3 -I scripts/harvest_metrics.py``).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

if __package__:
    from ..pm import buffer_client
else:
    _SCRIPT_DIR = Path(__file__).resolve().parent
    if str(_SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPT_DIR))
    try:
        import buffer_client  # type: ignore[no-redef]
    except ImportError:
        for _cand in (
            _SCRIPT_DIR.parent / "pm",
            _SCRIPT_DIR.parent.parent / "vtt-program-manager" / "scripts",
            Path("/home/antigravity/vtt-command-center/command_center/pm"),
        ):
            if (_cand / "buffer_client.py").is_file():
                if str(_cand) not in sys.path:
                    sys.path.insert(0, str(_cand))
                break
        import buffer_client  # type: ignore[no-redef]

AST_TZ = buffer_client.AST_TZ
UTC_TZ = buffer_client.UTC_TZ
PERSONAL_CHANNEL_ID = buffer_client.PERSONAL_CHANNEL_ID
COMPANY_CHANNEL_ID = buffer_client.COMPANY_CHANNEL_ID

MAX_SNAPSHOTS = 90

CHANNEL_META: dict[str, dict[str, str]] = {
    "personal": {
        "channel_id": PERSONAL_CHANNEL_ID,
        "name": "Vinay Upadhyay.",
    },
    "company": {
        "channel_id": COMPANY_CHANNEL_ID,
        "name": "Vinay's Take on Tech",
    },
}

_CONTRARIAN_RE = re.compile(
    r"\b(stop|myth|wrong|broken|never|most\s+\w+\s+fail|unpopular|nobody|"
    r"trap|mistake|blind\s*spot|instead\s+of|don'?t|hidden|kill(?:ed|s)?|truth)\b",
    re.IGNORECASE,
)
_METRIC_RE = re.compile(
    r"(\b\d+(?:\.\d+)?%|\$\d+|\b\d+(?:\.\d+)?\s*(?:ms|us|gbps|tbps|x|min|hrs?|hours?|days?|slides?|gates?|layers?|pillars?)\b|"
    r"\bCVE-\d{4}-\d{4,}\b|\bCVSS\s*\d|\b[48]00G\b)",
    re.IGNORECASE,
)
_FRAMEWORK_RE = re.compile(
    r"\b(blueprint|framework|playbook|architecture|roadmap|checklist|"
    r"day\s+\d+|togaf|cobit|nist|ccde|3-gate|step-by-step|guide|pillars?)\b",
    re.IGNORECASE,
)
_NEWS_RE = re.compile(
    r"\b(breaking|released?|advisory|zero-?day|alert|cve-\d{4}-\d+|"
    r"patch(?:ed|es)?|eol|end-of-life|announced?|update)\b",
    re.IGNORECASE,
)


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Coerce value to a finite float, returning default on invalid/non-finite/overflowing input."""
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(parsed):
        return default
    return parsed


def _parse_valid_non_negative_float(value: Any) -> float | None:
    """Return finite float >= 0.0 if value is a valid non-bool number, else None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(parsed) or parsed < 0.0:
        return None
    return parsed


def _safe_int(value: Any, default: int = 0) -> int:
    """Coerce value to a non-negative integer safely without OverflowError."""
    if value is None or isinstance(value, bool):
        return max(0, default)
    if isinstance(value, int):
        return max(0, value)
    num = _safe_float(value, float(default))
    if not math.isfinite(num):
        return max(0, default)
    return max(0, int(round(num)))


def _safe_ratio_pct(numerator: int, denominator: int) -> float:
    """Compute ((numerator / denominator) * 100.0) safely for arbitrarily large integers."""
    if denominator <= 0 or numerator <= 0:
        return 0.0
    try:
        pct = float((Decimal(numerator) * Decimal(100)) / Decimal(denominator))
    except (OverflowError, ValueError):
        return sys.float_info.max
    return round(pct, 4) if math.isfinite(pct) else sys.float_info.max


def _safe_avg_floats(values: list[float], count: int, digits: int = 4) -> float:
    """Compute finite rounded average of floats avoiding intermediate sum overflow."""
    if count <= 0 or not values:
        return 0.0
    scaled = [v / count for v in values if math.isfinite(v) and v >= 0.0]
    if not scaled:
        return 0.0
    try:
        avg = math.fsum(scaled)
    except OverflowError:
        return sys.float_info.max
    if not math.isfinite(avg):
        return sys.float_info.max
    return round(avg, digits)


def _reject_json_constant(token: str) -> Any:
    """Reject non-RFC-8259 JSON constants (NaN/Infinity/-Infinity) when parsing ledgers."""
    raise ValueError(f"Non-RFC-8259 JSON constant encountered: {token!r}")


def _detect_format(post: dict[str, Any]) -> str:
    """Classify post media format as 'pdf', 'video', 'png', or 'text'.

    Never relies on ``document.numPages > 0`` because live Buffer returns
    ``numPages: 0`` even for 12-slide PDF carousels.
    """
    assets = post.get("assets")
    metadata = post.get("metadata")
    meta_type = ""
    if isinstance(metadata, dict):
        meta_type = str(metadata.get("type") or "").strip().lower()

    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            atype = str(asset.get("type") or "").strip().lower()
            mime = str(asset.get("mimeType") or "").strip().lower()
            if atype == "document" or mime == "application/pdf":
                return "pdf"
            if atype == "video" or mime.startswith("video/"):
                return "video"
            if atype == "image" or mime.startswith("image/"):
                return "png"

    if meta_type == "carousel":
        return "pdf"
    return "text"


def _extract_document_title(post: dict[str, Any]) -> str:
    """Extract PDF document title if present in assets."""
    assets = post.get("assets")
    if not isinstance(assets, list):
        return ""
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        doc = asset.get("document")
        if isinstance(doc, dict) and doc.get("title"):
            return str(doc["title"]).strip()
    return ""


def _infer_pillar(
    channel_key: str,
    post: dict[str, Any],
    slot_ast: str,
    fmt: str,
) -> str:
    """Infer canonical VTT content pillar from channel, mode, AST slot, and copy."""
    text = str(post.get("text") or "")
    doc_title = _extract_document_title(post)
    combined = f"{doc_title}\n{text[:400]}".lower()

    share_mode = str(post.get("shareMode") or "")
    shared_now = bool(post.get("sharedNow"))

    if channel_key == "company":
        if shared_now or share_mode == "shareNow":
            return "breaking_intel"
        if any(
            kw in combined
            for kw in (
                " vs ",
                " vs.",
                "comparator",
                "comparison",
                "head-to-head",
                "benchmark",
                "sase",
                "sd-wan",
                "ngfw",
                "siem",
                "cnapp",
                "edr",
                "xdr",
                "pam",
                "nac",
                "waap",
                "dlp",
            )
        ):
            return "netsec_comparator"
        if slot_ast in ("10:30", "18:00", "09:30", "17:30", "23:30"):
            return "netsec_comparator"
        if any(kw in combined for kw in ("cve-", "zero-day", "advisory", "release", "patch", "eol")):
            return "breaking_intel"
        return "netsec_comparator"

    # Personal profile inference
    if any(kw in combined for kw in ("architect-to-cto", "architect to cto", "togaf", "cobit", "finops", "cfo funding", "exit architecture")):
        return "architect_to_cto"
    if any(kw in combined for kw in ("ccde", "hierarchical modular", "multi-constraint", "lossless ai fabric", "blast radius", "transformation & migration")):
        return "ccde_architecture"
    if any(kw in combined for kw in ("cybersecurity leader", "cyber leader", "nist csf", "soc kpis", "detection engineering", "threat hunting", "threat intelligence", "mssp", "incident response", "ransomware")):
        return "cybersecurity_knowledge"
    if any(kw in combined for kw in ("daily tech learning", "explained:", "wi-fi 7", "spiffe", "spire", "mcp security", "ultra ethernet", "post-quantum", "ebpf")):
        return "daily_tech_learning"

    # Fallback by AST slot hour/minute proximity
    try:
        hh, mm = (int(part) for part in slot_ast.split(":", 1))
        total_min = hh * 60 + mm
    except (ValueError, AttributeError):
        total_min = -1

    if total_min >= 0:
        slot_centers = [
            (8 * 60 + 30, "architect_to_cto"),
            (12 * 60 + 30, "cybersecurity_knowledge"),
            (16 * 60 + 30, "daily_tech_learning"),
            (14 * 60 + 30, "daily_tech_learning"),
            (20 * 60 + 30, "ccde_architecture"),
            (19 * 60 + 0, "ccde_architecture"),
        ]
        best_dist, best_pillar = min((abs(total_min - center), pil) for center, pil in slot_centers)
        if best_dist <= 90:
            return best_pillar

    if fmt == "pdf":
        return "cybersecurity_knowledge"
    return "other"


def classify_hook_style(hook_text: str) -> str:
    """Classify the above-the-fold opening 210 characters into a hook archetype."""
    opening = (hook_text or "").strip()[:210]
    if not opening:
        return "statement"
    first_line = opening.splitlines()[0].strip() if opening.splitlines() else opening
    if "?" in opening:
        return "question"
    if _CONTRARIAN_RE.search(opening):
        return "contrarian"
    if _NEWS_RE.search(first_line):
        return "news"
    if _METRIC_RE.search(opening):
        return "metric"
    if _FRAMEWORK_RE.search(opening):
        return "framework"
    return "statement"


def normalize_post_record(post: dict[str, Any], channel_key: str) -> dict[str, Any]:
    """Normalize a raw Buffer sent post into the canonical metrics_ledger entry."""
    post_id = str(post.get("id") or "").strip()
    channel_id = str(post.get("channelId") or CHANNEL_META[channel_key]["channel_id"])

    sent_dt = (
        buffer_client.parse_iso_datetime(post.get("sentAt"))
        or buffer_client.parse_iso_datetime(post.get("dueAt"))
        or buffer_client.parse_iso_datetime(post.get("createdAt"))
    )
    due_dt = buffer_client.parse_iso_datetime(post.get("dueAt")) or sent_dt

    sent_at_utc = buffer_client.format_utc_iso(sent_dt) if sent_dt else None
    sent_at_ast = buffer_client.format_ast_iso(sent_dt) if sent_dt else None
    slot_dt = due_dt or sent_dt
    slot_ast = slot_dt.astimezone(AST_TZ).strftime("%H:%M") if slot_dt else "00:00"

    raw_metrics = post.get("metrics")
    raw_metric_map: dict[str, Any] = {}
    if isinstance(raw_metrics, list):
        for item in raw_metrics:
            if not isinstance(item, dict):
                continue
            mtype = str(item.get("type") or "").strip()
            if not mtype:
                continue
            raw_metric_map[mtype] = item.get("value")

    impressions = _safe_int(raw_metric_map.get("impressions"), 0)
    reach = _safe_int(raw_metric_map.get("reach"), 0)
    reactions = _safe_int(raw_metric_map.get("reactions"), 0)
    comments = _safe_int(raw_metric_map.get("comments"), 0)
    shares = _safe_int(raw_metric_map.get("shares"), 0)

    # Preserve Buffer's engagementRate only when explicitly provided as a valid finite non-negative number.
    # Otherwise compute fallback from (reactions + comments + shares) / impressions * 100 when impressions > 0.
    explicit_er = _parse_valid_non_negative_float(raw_metric_map.get("engagementRate"))
    if explicit_er is not None:
        engagement_rate = round(explicit_er, 4)
    elif impressions > 0:
        engagement_rate = _safe_ratio_pct(reactions + comments + shares, impressions)
    else:
        engagement_rate = 0.0

    fmt = _detect_format(post)
    text = str(post.get("text") or "")
    hook_text = text.strip()[:210]
    headline = next((line.strip() for line in text.splitlines() if line.strip()), "")[:180]
    pillar = _infer_pillar(channel_key, post, slot_ast, fmt)
    hook_style = classify_hook_style(hook_text)

    return {
        "post_id": post_id,
        "channel": channel_key,
        "channel_id": channel_id,
        "status": str(post.get("status") or "sent"),
        "share_mode": str(post.get("shareMode") or ""),
        "shared_now": bool(post.get("sharedNow")),
        "format": fmt,
        "pillar": pillar,
        "slot_ast": slot_ast,
        "headline": headline,
        "document_title": _extract_document_title(post),
        "hook_text": hook_text,
        "hook_style": hook_style,
        "external_link": post.get("externalLink"),
        "sent_at_utc": sent_at_utc,
        "sent_at_ast": sent_at_ast,
        "metrics_updated_at": post.get("metricsUpdatedAt"),
        "metrics": {
            "impressions": impressions,
            "reach": reach,
            "reactions": reactions,
            "comments": comments,
            "shares": shares,
            "engagementRate": engagement_rate,
        },
        # Flat aliases for direct downstream convenience
        "impressions": impressions,
        "reach": reach,
        "reactions": reactions,
        "comments": comments,
        "shares": shares,
        "engagementRate": engagement_rate,
    }


def _normalize_aggregated_response(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize get_aggregated_metrics response safely even when metricsUpdatedAt is None."""
    if not isinstance(raw, dict):
        return {
            "metricsUpdatedAt": None,
            "postCount": 0,
            "impressions": 0,
            "reach": 0,
            "reactions": 0,
            "comments": 0,
            "shares": 0,
            "engagementRate": 0.0,
            "views": 0,
            "totalTimeWatched": 0.0,
            "viewers": 0,
            "by_type": {},
        }

    by_type_raw = raw.get("by_type")
    raw_entries: dict[str, Any] = {}
    if isinstance(by_type_raw, dict):
        for k, v in by_type_raw.items():
            key = str(k).strip()
            if key:
                raw_entries[key] = v
    elif isinstance(raw.get("metrics"), list):
        for item in raw["metrics"]:
            if isinstance(item, dict) and item.get("type"):
                key = str(item["type"]).strip()
                if key:
                    raw_entries[key] = item.get("value")

    by_type: dict[str, float | int] = {}
    for key, raw_val in raw_entries.items():
        if key in ("engagementRate", "totalTimeWatched"):
            parsed_f = _parse_valid_non_negative_float(raw_val)
            by_type[key] = round(parsed_f, 4) if parsed_f is not None else 0.0
        elif isinstance(raw_val, int) and not isinstance(raw_val, bool):
            by_type[key] = max(0, raw_val)
        else:
            fval = max(0.0, _safe_float(raw_val, 0.0))
            by_type[key] = int(fval) if fval.is_integer() else round(fval, 4)

    impressions = _safe_int(by_type.get("impressions"), 0)
    reactions = _safe_int(by_type.get("reactions"), 0)
    comments = _safe_int(by_type.get("comments"), 0)
    shares = _safe_int(by_type.get("shares"), 0)

    explicit_er = _parse_valid_non_negative_float(raw_entries.get("engagementRate"))
    if explicit_er is not None:
        er = round(explicit_er, 4)
    elif impressions > 0:
        er = _safe_ratio_pct(reactions + comments + shares, impressions)
    else:
        er = 0.0

    if "engagementRate" in raw_entries or er > 0.0:
        by_type["engagementRate"] = er

    return {
        "metricsUpdatedAt": raw.get("metricsUpdatedAt"),
        "postCount": _safe_int(by_type.get("postCount"), 0),
        "impressions": impressions,
        "reach": _safe_int(by_type.get("reach"), 0),
        "reactions": reactions,
        "comments": comments,
        "shares": shares,
        "engagementRate": er,
        "views": _safe_int(by_type.get("views"), 0),
        "totalTimeWatched": round(max(0.0, _safe_float(by_type.get("totalTimeWatched"), 0.0)), 4),
        "viewers": _safe_int(by_type.get("viewers"), 0),
        "by_type": by_type,
    }


def _summarize_channel_posts(posts: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute aggregate totals across a channel's normalized sent posts."""
    impressions = sum(_safe_int(p.get("impressions"), 0) for p in posts)
    reach = sum(_safe_int(p.get("reach"), 0) for p in posts)
    reactions = sum(_safe_int(p.get("reactions"), 0) for p in posts)
    comments = sum(_safe_int(p.get("comments"), 0) for p in posts)
    shares = sum(_safe_int(p.get("shares"), 0) for p in posts)
    if posts:
        rates = [max(0.0, _safe_float(p.get("engagementRate"), 0.0)) for p in posts]
        avg_er = _safe_avg_floats(rates, len(posts), digits=4)
    else:
        avg_er = 0.0
    return {
        "impressions": impressions,
        "reach": reach,
        "reactions": reactions,
        "comments": comments,
        "shares": shares,
        "avg_engagement_rate": avg_er,
    }


def _build_mock_dataset(now_utc: datetime, selected_channels: list[str]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Build a deterministic offline sample dataset covering PDF, PNG, and text posts."""
    sample_raw: list[tuple[str, dict[str, Any]]] = [
        (
            "personal",
            {
                "id": "mock_pers_pdf_01",
                "channelId": PERSONAL_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sharedNow": False,
                "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=6)),
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=6) + timedelta(seconds=38)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:ugcPost:7535999303824146432",
                "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc - timedelta(minutes=15)),
                "text": "Most SOC teams track alert volume instead of containment velocity.\n\nCybersecurity Leader Day 4: SOC KPIs That Matter (MTTD, MTTA, MTTC, MTTR).\n#VinaysTakeOnTech",
                "assets": [
                    {
                        "id": "mock_asset_pdf_01",
                        "type": "document",
                        "mimeType": "application/pdf",
                        "document": {
                            "title": "Cybersecurity Leader Day 4: SOC KPIs That Matter (12-Slide Blueprint)",
                            "numPages": 0,
                            "filesize": None,
                        },
                    }
                ],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "carousel", "firstComment": "Which SOC metric does your board inspect first?"},
                "metrics": [
                    {"type": "impressions", "value": 4820},
                    {"type": "reach", "value": 2910},
                    {"type": "reactions", "value": 168},
                    {"type": "comments", "value": 34},
                    {"type": "engagementRate", "value": 5.42},
                ],
            },
        ),
        (
            "personal",
            {
                "id": "mock_pers_pdf_02",
                "channelId": PERSONAL_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sharedNow": False,
                "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=14)),
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=14) + timedelta(seconds=42)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:ugcPost:7535999303824146499",
                "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc - timedelta(minutes=15)),
                "text": "Why do 70% of brownfield DC migrations stall at BGP convergence?\n\nCCDE Day 15: Transformation & Migration Architecture.\n#VinaysTakeOnTech",
                "assets": [
                    {
                        "id": "mock_asset_pdf_02",
                        "type": "document",
                        "mimeType": "application/pdf",
                        "document": {
                            "title": "CCDE Day 15: Transformation & Migration Architecture",
                            "numPages": 0,
                            "filesize": None,
                        },
                    }
                ],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "carousel", "firstComment": "What rollback gate saved your last cutover?"},
                "metrics": [
                    {"type": "impressions", "value": 5240},
                    {"type": "reach", "value": 3180},
                    {"type": "reactions", "value": 192},
                    {"type": "comments", "value": 41},
                    {"type": "engagementRate", "value": 5.88},
                ],
            },
        ),
        (
            "personal",
            {
                "id": "mock_pers_png_01",
                "channelId": PERSONAL_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sharedNow": False,
                "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=24)),
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=24) + timedelta(seconds=29)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:ugcPost:7535999303824146511",
                "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc - timedelta(minutes=15)),
                "text": "3-Gate Funding Bridge: How Principal Architects turn TOGAF 10 designs into CFO-approved budgets.\n#VinaysTakeOnTech",
                "assets": [
                    {
                        "id": "mock_asset_png_01",
                        "type": "image",
                        "mimeType": "image/png",
                        "image": {"altText": "3-Gate Funding Bridge Blueprint", "width": 1200, "height": 1600, "isAnimated": False},
                    }
                ],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "post", "firstComment": "How do you quantify architectural risk in CapEx reviews?"},
                "metrics": [
                    {"type": "impressions", "value": 3120},
                    {"type": "reach", "value": 1890},
                    {"type": "reactions", "value": 98},
                    {"type": "comments", "value": 18},
                    {"type": "engagementRate", "value": 4.15},
                ],
            },
        ),
        (
            "personal",
            {
                "id": "mock_pers_txt_01",
                "channelId": PERSONAL_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sharedNow": False,
                "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=48)),
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=48) + timedelta(seconds=20)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:ugcPost:7535999303824146555",
                "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc - timedelta(minutes=15)),
                "text": "Build-to-run handover determines whether enterprise networks survive Day 2 operations.\n#VinaysTakeOnTech",
                "assets": [],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "post", "firstComment": None},
                "metrics": [
                    {"type": "impressions", "value": 640},
                    {"type": "reach", "value": 390},
                    {"type": "reactions", "value": 12},
                    {"type": "comments", "value": 2},
                    {"type": "engagementRate", "value": 2.19},
                ],
            },
        ),
        (
            "company",
            {
                "id": "mock_comp_png_01",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sharedNow": False,
                "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=8)),
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=8) + timedelta(seconds=44)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:share:7535969141975908353",
                "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc - timedelta(minutes=15)),
                "text": "Enterprise SD-WAN Benchmark: Cisco Catalyst SD-WAN vs. Fortinet Secure SD-WAN vs. Palo Alto Prisma SD-WAN.\n#VinaysTakeOnTech",
                "assets": [
                    {
                        "id": "mock_asset_c_png_01",
                        "type": "image",
                        "mimeType": "image/png",
                        "image": {"altText": "Enterprise SD-WAN 3-Vendor Comparison", "width": 1536, "height": 2057, "isAnimated": False},
                    }
                ],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "post", "firstComment": "Which SD-WAN fabric meets your sub-50ms SLA?"},
                "metrics": [
                    {"type": "impressions", "value": 2450},
                    {"type": "reach", "value": 1410},
                    {"type": "reactions", "value": 74},
                    {"type": "comments", "value": 16},
                    {"type": "shares", "value": 11},
                    {"type": "engagementRate", "value": 8.24},
                ],
            },
        ),
        (
            "company",
            {
                "id": "mock_comp_intel_01",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "shareNow",
                "sharedNow": True,
                "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=20)),
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=20) + timedelta(seconds=15)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:share:7535969141975908410",
                "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc - timedelta(minutes=15)),
                "text": "BREAKING: CVE-2026-44102 CVSS 9.8 critical edge gateway advisory requires immediate mitigation.\n#VinaysTakeOnTech",
                "assets": [
                    {
                        "id": "mock_asset_c_png_02",
                        "type": "image",
                        "mimeType": "image/png",
                        "image": {"altText": "CVE-2026-44102 Advisory Brief", "width": 2160, "height": 2700, "isAnimated": False},
                    }
                ],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "post", "firstComment": "Run telemetry check immediately."},
                "metrics": [
                    {"type": "impressions", "value": 1820},
                    {"type": "reach", "value": 980},
                    {"type": "reactions", "value": 52},
                    {"type": "comments", "value": 9},
                    {"type": "shares", "value": 14},
                    {"type": "engagementRate", "value": 7.69},
                ],
            },
        ),
    ]

    normalized = [
        normalize_post_record(raw, ch_key)
        for ch_key, raw in sample_raw
        if ch_key in selected_channels
    ]
    normalized.sort(key=lambda p: p.get("sent_at_utc") or "", reverse=True)

    channels_out: dict[str, dict[str, Any]] = {}
    for ch_key in selected_channels:
        ch_posts = [p for p in normalized if p["channel"] == ch_key]
        totals = _summarize_channel_posts(ch_posts)
        w7 = _normalize_aggregated_response(
            {
                "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc),
                "by_type": {
                    "postCount": len(ch_posts),
                    "impressions": totals["impressions"],
                    "reach": totals["reach"],
                    "reactions": totals["reactions"],
                    "comments": totals["comments"],
                    "shares": totals["shares"],
                    "engagementRate": totals["avg_engagement_rate"],
                },
            }
        )
        w30 = _normalize_aggregated_response(
            {
                "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc),
                "by_type": {
                    "postCount": len(ch_posts) * 4,
                    "impressions": totals["impressions"] * 4,
                    "reach": totals["reach"] * 4,
                    "reactions": totals["reactions"] * 4,
                    "comments": totals["comments"] * 4,
                    "shares": totals["shares"] * 4,
                    "engagementRate": totals["avg_engagement_rate"],
                },
            }
        )
        channels_out[ch_key] = {
            "channel_id": CHANNEL_META[ch_key]["channel_id"],
            "name": CHANNEL_META[ch_key]["name"],
            "post_count": len(ch_posts),
            "totals": totals,
            "window_7d": w7,
            "window_30d": w30,
        }

    all_totals = _summarize_channel_posts(normalized)
    agg_7d = _normalize_aggregated_response(
        {
            "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc),
            "by_type": {
                "postCount": len(normalized),
                "impressions": all_totals["impressions"],
                "reach": all_totals["reach"],
                "reactions": all_totals["reactions"],
                "comments": all_totals["comments"],
                "shares": all_totals["shares"],
                "engagementRate": all_totals["avg_engagement_rate"],
            },
        }
    )
    agg_30d = _normalize_aggregated_response(
        {
            "metricsUpdatedAt": buffer_client.format_utc_iso(now_utc),
            "by_type": {
                "postCount": len(normalized) * 4,
                "impressions": all_totals["impressions"] * 4,
                "reach": all_totals["reach"] * 4,
                "reactions": all_totals["reactions"] * 4,
                "comments": all_totals["comments"] * 4,
                "shares": all_totals["shares"] * 4,
                "engagementRate": all_totals["avg_engagement_rate"],
            },
        }
    )
    return normalized, channels_out, agg_7d, agg_30d


def _load_existing_ledger(out_path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Load existing posts & snapshots from out_path if valid JSON; warn safely if corrupt."""
    existing_posts: dict[str, dict[str, Any]] = {}
    existing_snapshots: list[dict[str, Any]] = []
    warnings: list[str] = []

    if not out_path.is_file():
        return existing_posts, existing_snapshots, warnings

    try:
        raw = json.loads(out_path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        warnings.append(f"Existing ledger could not be parsed and was rebuilt cleanly: {buffer_client.sanitize_secret_text(str(exc))}")
        return existing_posts, existing_snapshots, warnings

    if not isinstance(raw, dict):
        warnings.append("Existing ledger root was not a JSON object and was rebuilt cleanly.")
        return existing_posts, existing_snapshots, warnings

    raw_posts = raw.get("posts")
    if isinstance(raw_posts, list):
        for item in raw_posts:
            if isinstance(item, dict) and item.get("post_id"):
                existing_posts[str(item["post_id"])] = item

    raw_snaps = raw.get("snapshots")
    if isinstance(raw_snaps, list):
        existing_snapshots = [s for s in raw_snaps if isinstance(s, dict)]

    return existing_posts, existing_snapshots, warnings


def harvest_metrics(
    *,
    out_path: Path,
    live: bool = True,
    now_utc: datetime | None = None,
    limit: int = 100,
    channel: str = "all",
    client: buffer_client.BufferClient | None = None,
) -> dict[str, Any]:
    """Execute Buffer metrics harvesting (live or mock) and write atomic ledger."""
    if limit < 1:
        raise ValueError("--limit must be >= 1")
    if channel not in ("personal", "company", "all"):
        raise ValueError("--channel must be one of: personal, company, all")

    now = buffer_client.ensure_utc_datetime(now_utc)
    selected_channels = ["personal", "company"] if channel == "all" else [channel]
    start_7d = buffer_client.format_utc_iso(now - timedelta(days=7))
    start_30d = buffer_client.format_utc_iso(now - timedelta(days=30))
    end_iso = buffer_client.format_utc_iso(now)

    existing_posts, existing_snapshots, warnings = _load_existing_ledger(out_path)

    if not live:
        harvested_posts, channels_out, agg_7d, agg_30d = _build_mock_dataset(now, selected_channels)
        mode = "mock"
    else:
        mode = "live"
        buf = client or buffer_client.BufferClient()
        harvested_posts = []
        channels_out = {}

        for ch_key in selected_channels:
            ch_id = CHANNEL_META[ch_key]["channel_id"]
            # Live Buffer rejects sort_field="sentAt"; always sort by dueAt and re-sort locally.
            raw_posts = buf.list_posts(
                ch_id,
                ["sent"],
                first=limit,
                sort_field="dueAt",
                direction="desc",
            )
            sent_only = [p for p in raw_posts if isinstance(p, dict) and p.get("status") == "sent"]
            sent_only.sort(
                key=lambda p: (
                    buffer_client.parse_iso_datetime(p.get("sentAt"))
                    or buffer_client.parse_iso_datetime(p.get("dueAt"))
                    or buffer_client.parse_iso_datetime(p.get("createdAt"))
                    or datetime.min.replace(tzinfo=UTC_TZ)
                ),
                reverse=True,
            )
            ch_normalized = [normalize_post_record(p, ch_key) for p in sent_only]
            harvested_posts.extend(ch_normalized)

            raw_7d = buf.get_aggregated_metrics([ch_id], start_7d, end_iso)
            raw_30d = buf.get_aggregated_metrics([ch_id], start_30d, end_iso)
            channels_out[ch_key] = {
                "channel_id": ch_id,
                "name": CHANNEL_META[ch_key]["name"],
                "post_count": len(ch_normalized),
                "totals": _summarize_channel_posts(ch_normalized),
                "window_7d": _normalize_aggregated_response(raw_7d),
                "window_30d": _normalize_aggregated_response(raw_30d),
            }

        selected_ids = [CHANNEL_META[ch_key]["channel_id"] for ch_key in selected_channels]
        agg_7d = _normalize_aggregated_response(buf.get_aggregated_metrics(selected_ids, start_7d, end_iso))
        agg_30d = _normalize_aggregated_response(buf.get_aggregated_metrics(selected_ids, start_30d, end_iso))

    # Merge newly harvested posts into historical map (freshest harvest wins per post_id)
    merged_map = dict(existing_posts)
    for item in harvested_posts:
        pid = item.get("post_id")
        if pid:
            merged_map[str(pid)] = item

    merged_posts = list(merged_map.values())
    merged_posts.sort(
        key=lambda p: (str(p.get("sent_at_utc") or ""), str(p.get("post_id") or "")),
        reverse=True,
    )

    personal_impr = channels_out.get("personal", {}).get("totals", {}).get("impressions", 0)
    company_impr = channels_out.get("company", {}).get("totals", {}).get("impressions", 0)
    snapshot = {
        "captured_utc": buffer_client.format_utc_iso(now),
        "captured_ast": buffer_client.format_ast_iso(now),
        "mode": mode,
        "post_count": len(merged_posts),
        "harvested_count": len(harvested_posts),
        "personal_impressions": personal_impr,
        "company_impressions": company_impr,
        "total_impressions": personal_impr + company_impr,
        "combined_7d": {
            "postCount": agg_7d["postCount"],
            "impressions": agg_7d["impressions"],
            "reach": agg_7d["reach"],
            "reactions": agg_7d["reactions"],
            "comments": agg_7d["comments"],
            "shares": agg_7d["shares"],
            "engagementRate": agg_7d["engagementRate"],
        },
        "combined_30d": {
            "postCount": agg_30d["postCount"],
            "impressions": agg_30d["impressions"],
            "reach": agg_30d["reach"],
            "reactions": agg_30d["reactions"],
            "comments": agg_30d["comments"],
            "shares": agg_30d["shares"],
            "engagementRate": agg_30d["engagementRate"],
        },
    }
    snapshots = (existing_snapshots + [snapshot])[-MAX_SNAPSHOTS:]

    ledger: dict[str, Any] = {
        "generated_utc": buffer_client.format_utc_iso(now),
        "generated_ast": buffer_client.format_ast_iso(now),
        "mode": mode,
        "post_count": len(merged_posts),
        "harvested_count": len(harvested_posts),
        "channels": channels_out,
        "aggregated_7d": agg_7d,
        "aggregated_30d": agg_30d,
        "posts": merged_posts,
        "snapshots": snapshots,
        "warnings": warnings,
    }

    # Verify strict RFC-8259 JSON compliance (no NaN/Infinity) before atomic persistence
    json.dumps(ledger, allow_nan=False)
    buffer_client.atomic_write_json(out_path, ledger)
    return ledger


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harvest_metrics",
        description="Harvest live Buffer post.metrics and 7d/30d aggregatedPostMetrics into state/metrics_ledger.json.",
    )
    parser.add_argument(
        "--out",
        default="state/metrics_ledger.json",
        help="Output JSON path for the metrics ledger (default: state/metrics_ledger.json).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--live",
        action="store_true",
        help="Query live Buffer GraphQL API (default).",
    )
    mode_group.add_argument(
        "--mock",
        action="store_true",
        help="Generate deterministic offline mock metrics without network calls.",
    )
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Optional ISO-8601 UTC timestamp override for deterministic runs.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum sent posts to fetch per channel (default: 100).",
    )
    parser.add_argument(
        "--channel",
        choices=("personal", "company", "all"),
        default="all",
        help="Target channel scope (default: all).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    now_dt: datetime | None = None
    if args.now_utc is not None:
        now_dt = buffer_client.parse_iso_datetime(args.now_utc)
        if now_dt is None:
            print(
                json.dumps({"ok": False, "error": f"Invalid --now-utc timestamp: {args.now_utc}"}),
                file=sys.stderr,
            )
            return 2

    try:
        ledger = harvest_metrics(
            out_path=Path(args.out),
            live=not args.mock,
            now_utc=now_dt,
            limit=args.limit,
            channel=args.channel,
        )
    except (buffer_client.BufferAPIError, ValueError, OSError) as exc:
        print(
            json.dumps({"ok": False, "error": buffer_client.sanitize_secret_text(str(exc))}),
            file=sys.stderr,
        )
        return 1

    summary = {
        "ok": True,
        "out": str(Path(args.out)),
        "generated_utc": ledger["generated_utc"],
        "generated_ast": ledger["generated_ast"],
        "mode": ledger["mode"],
        "post_count": ledger["post_count"],
        "harvested_count": ledger["harvested_count"],
        "snapshot_count": len(ledger["snapshots"]),
        "aggregated_7d": ledger["aggregated_7d"],
        "aggregated_30d": ledger["aggregated_30d"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
