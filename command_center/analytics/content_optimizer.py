#!/usr/bin/env python3
"""Closed-Loop Format/Pillar/Hook/Slot Attribution Optimizer (Feature F8).

Ingests ``state/metrics_ledger.json`` (produced by ``harvest_metrics.py``),
computes weighted multi-dimensional attribution rankings across Format
(``pdf`` / ``png`` / ``video`` / ``text``), Channel (``personal`` / ``company``),
Pillar, AST Slot, and Hook Pattern, and emits actionable closed-loop
optimization directives atomically to ``state/optimization_directives.json``.

Pure Python 3.12 stdlib only — zero external dependencies, 100% standalone.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

AST_TZ = timezone(timedelta(hours=3), name="AST")
UTC_TZ = timezone.utc

_SENSITIVE_ENV_VARS = ("BUFFER_API_KEY", "BUFFER_ACCESS_TOKEN", "BUFFER_WEBHOOK_URL")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE)

PILLAR_TO_SKILL: dict[str, str] = {
    "architect_to_cto": "vtt-personal-ccde-cyber-decks",
    "cybersecurity_knowledge": "vtt-personal-ccde-cyber-decks",
    "ccde_architecture": "vtt-personal-ccde-cyber-decks",
    "daily_tech_learning": "vtt-personal-daily-tech-learning",
    "netsec_comparator": "netsec-linkedin-comparator",
    "breaking_intel": "vtt-cyber-intel-90m",
    "other": "vtt-viral-editorial-architect",
}


def sanitize_secret_text(text: str) -> str:
    result = str(text)
    for var in _SENSITIVE_ENV_VARS:
        val = os.environ.get(var, "")
        if val and len(val) >= 4:
            result = result.replace(val, "[REDACTED]")
    return _BEARER_RE.sub(r"\1[REDACTED]", result)


def format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC_TZ).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_ast_iso(dt: datetime) -> str:
    return dt.astimezone(AST_TZ).replace(microsecond=0).isoformat()


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        raw = f"{raw}T00:00:00+00:00"
    elif raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC_TZ)
    return dt.astimezone(UTC_TZ)


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return num if math.isfinite(num) else default


def _parse_valid_non_negative_float(value: Any) -> float | None:
    """Return finite float >= 0.0 if value is a valid non-bool number, else None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(num) or num < 0.0:
        return None
    return num


def _extract_raw_metric(post: dict[str, Any], name: str) -> Any:
    """Return raw metric value from nested dict, nested list, or flat key (or None if absent)."""
    nested = post.get("metrics")
    if isinstance(nested, dict) and name in nested:
        return nested.get(name)
    if isinstance(nested, list):
        for item in nested:
            if isinstance(item, dict) and item.get("type") == name:
                return item.get("value")
    if name in post:
        return post.get(name)
    return None


def _extract_explicit_metric(post: dict[str, Any], name: str) -> float | None:
    """Extract an explicitly provided valid finite non-negative metric across dict, list, or flat shapes."""
    return _parse_valid_non_negative_float(_extract_raw_metric(post, name))


def _extract_metric(post: dict[str, Any], name: str) -> float:
    """Safely extract metric from nested dict, nested list, or flat key as non-negative float."""
    parsed = _extract_explicit_metric(post, name)
    return parsed if parsed is not None else 0.0


def _extract_count(post: dict[str, Any], name: str) -> int:
    """Safely extract a count metric as an arbitrary-precision non-negative Python int."""
    raw = _extract_raw_metric(post, name)
    if raw is None or isinstance(raw, bool):
        return 0
    if isinstance(raw, int):
        return max(0, raw)
    val = _parse_valid_non_negative_float(raw)
    if val is None or val <= 0.0:
        return 0
    return int(round(val))


def _safe_avg_ints(values: list[int], count: int, digits: int = 2) -> float:
    """Compute finite rounded average of arbitrary-precision ints without OverflowError."""
    if count <= 0 or not values:
        return 0.0
    total = sum(values)
    try:
        avg = float(Decimal(total) / Decimal(count))
    except (OverflowError, ValueError):
        return sys.float_info.max
    if not math.isfinite(avg):
        return sys.float_info.max
    return round(avg, digits)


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


def _safe_ratio_pct(numerator: int, denominator: int) -> float:
    """Compute (numerator / denominator) * 100.0 safely for arbitrarily large integers."""
    if denominator <= 0 or numerator <= 0:
        return 0.0
    try:
        pct = float((Decimal(numerator) * Decimal(100)) / Decimal(denominator))
    except (OverflowError, ValueError):
        return sys.float_info.max
    return pct if math.isfinite(pct) else sys.float_info.max


def _rank_dimension(posts: list[dict[str, Any]], key_fn: Any) -> list[dict[str, Any]]:
    """Aggregate and rank posts across an attribution dimension with zero div-by-zero or overflow."""
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for post in posts:
        if not isinstance(post, dict):
            continue
        label = str(key_fn(post) or "unknown").strip() or "unknown"
        buckets[label].append(post)

    if not buckets:
        return []

    rows: list[dict[str, Any]] = []
    for label, group in buckets.items():
        count = len(group)
        imprs = [_extract_count(p, "impressions") for p in group]
        reaches = [_extract_count(p, "reach") for p in group]
        reacts = [_extract_count(p, "reactions") for p in group]
        comms = [_extract_count(p, "comments") for p in group]
        shrs = [_extract_count(p, "shares") for p in group]
        ers: list[float] = []
        for p, impr, r, c, s in zip(group, imprs, reacts, comms, shrs):
            explicit_er = _extract_explicit_metric(p, "engagementRate")
            if explicit_er is not None:
                ers.append(explicit_er)
            elif impr > 0:
                ers.append(_safe_ratio_pct(r + c + s, impr))
            else:
                ers.append(0.0)

        rows.append(
            {
                "key": label,
                "post_count": count,
                "total_impressions": sum(imprs),
                "avg_impressions": _safe_avg_ints(imprs, count, 2),
                "avg_reach": _safe_avg_ints(reaches, count, 2),
                "avg_reactions": _safe_avg_ints(reacts, count, 2),
                "avg_comments": _safe_avg_ints(comms, count, 2),
                "avg_shares": _safe_avg_ints(shrs, count, 2),
                "avg_engagement_rate": _safe_avg_floats(ers, count, 4),
            }
        )

    max_impr = max((r["avg_impressions"] for r in rows), default=0.0)
    max_er = max((r["avg_engagement_rate"] for r in rows), default=0.0)
    max_comm = max((r["avg_comments"] for r in rows), default=0.0)
    max_shr = max((r["avg_shares"] for r in rows), default=0.0)

    for r in rows:
        n_impr = (r["avg_impressions"] / max_impr) if max_impr > 0.0 and math.isfinite(max_impr) else 0.0
        n_er = (r["avg_engagement_rate"] / max_er) if max_er > 0.0 and math.isfinite(max_er) else 0.0
        n_comm = (r["avg_comments"] / max_comm) if max_comm > 0.0 and math.isfinite(max_comm) else 0.0
        n_shr = (r["avg_shares"] / max_shr) if max_shr > 0.0 and math.isfinite(max_shr) else 0.0
        score = (0.40 * n_impr + 0.30 * n_er + 0.20 * n_comm + 0.10 * n_shr) * 100.0
        r["performance_score"] = round(score, 2) if math.isfinite(score) else 0.0

    rows.sort(
        key=lambda r: (
            -r["performance_score"],
            -r["avg_impressions"],
            -r["avg_engagement_rate"],
            -r["avg_comments"],
            r["key"],
        )
    )
    for idx, r in enumerate(rows, start=1):
        r["rank"] = idx
    return rows


def _build_baseline_payload(source_ledger: str, now: datetime) -> dict[str, Any]:
    """Emit safe baseline directives when metrics_ledger.json has zero posts."""
    return {
        "generated_utc": format_utc_iso(now),
        "generated_ast": format_ast_iso(now),
        "source_ledger": source_ledger,
        "posts_analyzed": 0,
        "top_formats": ["pdf", "png", "text"],
        "top_pillars": [
            "cybersecurity_knowledge",
            "ccde_architecture",
            "architect_to_cto",
            "daily_tech_learning",
            "netsec_comparator",
        ],
        "top_hooks": ["contrarian", "metric", "question", "framework"],
        "underperforming_slots": [],
        "next_week_experiments": [
            {
                "id": "EXP-01",
                "hypothesis": "12-slide Light Studio 3D PDF carousels with a contrarian 210-char hook outperform static text posts by >=3x dwell time.",
                "target_skill": "vtt-personal-ccde-cyber-decks",
                "metric": "avg_impressions_and_engagement_rate",
            },
            {
                "id": "EXP-02",
                "hypothesis": "Attaching 2x/week comment-trigger Lead-Magnet CTAs on 12:30/20:30 AST PDF slots doubles Golden Hour comments.",
                "target_skill": "vtt-viral-editorial-architect",
                "metric": "avg_comments_per_post",
            },
            {
                "id": "EXP-03",
                "hypothesis": "Native LinkedIn firstComment within 45 minutes increases share velocity on Company Comparators.",
                "target_skill": "vtt-linkedin-golden-hour-agent",
                "metric": "engagementRate",
            },
        ],
        "rankings": {
            "formats": [],
            "channels": [],
            "pillars": [],
            "slots": [],
            "hooks": [],
        },
        "directives": [
            {
                "priority": "P1",
                "target_skill": "vtt-growth-analytics-optimizer",
                "dimension": "baseline",
                "action": "harvest_more_posts",
                "recommendation": "Metrics ledger has 0 sent posts; run harvest_metrics.py --live after posts publish to calibrate live attribution.",
            },
            {
                "priority": "P1",
                "target_skill": "vtt-personal-ccde-cyber-decks",
                "dimension": "format",
                "action": "prioritize_pdf_carousels",
                "recommendation": "Maintain Option B cadence with 2 daily 12-slide PDFs (12:30 & 20:30 AST) and 100% Light Studio Bento visuals.",
            },
        ],
    }


def optimize_content(
    *,
    ledger_path: Path,
    out_path: Path,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Analyze metrics_ledger.json and write optimization_directives.json atomically."""
    if not ledger_path.is_file():
        raise ValueError(f"Metrics ledger not found: {ledger_path}")

    try:
        raw_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupt metrics ledger {ledger_path}: {exc}") from exc

    if not isinstance(raw_ledger, dict):
        raise ValueError(f"Invalid metrics ledger {ledger_path}: root must be a JSON object")

    raw_posts = raw_ledger.get("posts", [])
    if not isinstance(raw_posts, list):
        raise ValueError(f"Invalid metrics ledger {ledger_path}: 'posts' must be a list")

    # Deduplicate posts sharing a non-empty post_id (keep latest occurrence, preserve posts without post_id)
    posts: list[dict[str, Any]] = []
    seen_post_idx: dict[str, int] = {}
    for p in raw_posts:
        if not isinstance(p, dict):
            continue
        raw_pid = p.get("post_id")
        pid = str(raw_pid).strip() if raw_pid is not None and not isinstance(raw_pid, bool) else ""
        if pid:
            if pid in seen_post_idx:
                posts[seen_post_idx[pid]] = p
            else:
                seen_post_idx[pid] = len(posts)
                posts.append(p)
        else:
            posts.append(p)
    now = now_utc.astimezone(UTC_TZ) if now_utc is not None else datetime.now(UTC_TZ)

    if not posts:
        payload = _build_baseline_payload(str(ledger_path), now)
        atomic_write_json(out_path, payload)
        return payload

    format_rankings = _rank_dimension(posts, lambda p: p.get("format") or "text")
    channel_rankings = _rank_dimension(posts, lambda p: p.get("channel") or "unknown")
    pillar_rankings = _rank_dimension(posts, lambda p: p.get("pillar") or "other")
    slot_rankings = _rank_dimension(posts, lambda p: p.get("slot_ast") or "00:00")
    hook_rankings = _rank_dimension(posts, lambda p: p.get("hook_style") or "statement")

    top_formats = [r["key"] for r in format_rankings]
    top_pillars = [r["key"] for r in pillar_rankings]
    top_hooks = [r["key"] for r in hook_rankings]

    # Identify underperforming slots (strictly below mean performance score when >=2 slots exist)
    underperforming_slots: list[dict[str, Any]] = []
    if len(slot_rankings) >= 2:
        mean_slot_score = sum(r["performance_score"] for r in slot_rankings) / len(slot_rankings)
        for r in reversed(slot_rankings):
            if r["performance_score"] < mean_slot_score:
                underperforming_slots.append(
                    {
                        "slot_ast": r["key"],
                        "post_count": r["post_count"],
                        "avg_impressions": r["avg_impressions"],
                        "avg_engagement_rate": r["avg_engagement_rate"],
                        "performance_score": r["performance_score"],
                    }
                )
        if not underperforming_slots:
            # All slots tied; keep empty list (none underperforming)
            pass

    directives: list[dict[str, Any]] = []

    if format_rankings:
        best_fmt = format_rankings[0]
        directives.append(
            {
                "priority": "P1",
                "target_skill": "vtt-viral-editorial-architect",
                "dimension": "format",
                "action": "double_down_top_format",
                "recommendation": (
                    f"Prioritize '{best_fmt['key']}' format (score {best_fmt['performance_score']}/100, "
                    f"avg {best_fmt['avg_impressions']} impressions, {best_fmt['avg_engagement_rate']}% ER) "
                    "for Lead-Magnet anchor posts."
                ),
            }
        )
        if len(format_rankings) >= 2 and format_rankings[-1]["key"] == "text":
            worst_fmt = format_rankings[-1]
            directives.append(
                {
                    "priority": "P1",
                    "target_skill": "vtt-program-manager",
                    "dimension": "format",
                    "action": "eliminate_text_only_posts",
                    "recommendation": (
                        f"Replace text-only posts (score {worst_fmt['performance_score']}/100, "
                        f"avg {worst_fmt['avg_impressions']} impressions) with Light Studio Bento PNGs or 12-slide PDFs."
                    ),
                }
            )

    if pillar_rankings:
        best_pillar = pillar_rankings[0]
        directives.append(
            {
                "priority": "P1",
                "target_skill": PILLAR_TO_SKILL.get(best_pillar["key"], "vtt-viral-editorial-architect"),
                "dimension": "pillar",
                "action": "scale_winning_pillar",
                "recommendation": (
                    f"Top-performing pillar is '{best_pillar['key']}' (score {best_pillar['performance_score']}/100, "
                    f"avg {best_pillar['avg_impressions']} impressions); feature it in the weekly LinkedIn Newsletter lead section."
                ),
            }
        )
        if len(pillar_rankings) >= 2:
            weak_pillar = pillar_rankings[-1]
            directives.append(
                {
                    "priority": "P2",
                    "target_skill": PILLAR_TO_SKILL.get(weak_pillar["key"], "vtt-viral-editorial-architect"),
                    "dimension": "pillar",
                    "action": "upgrade_hook_and_cta",
                    "recommendation": (
                        f"Upgrade above-the-fold 210-char hooks (>=90/100 via hook_scorer.py) on '{weak_pillar['key']}' "
                        f"(currently score {weak_pillar['performance_score']}/100)."
                    ),
                }
            )

    if hook_rankings:
        best_hook = hook_rankings[0]
        directives.append(
            {
                "priority": "P1",
                "target_skill": "vtt-viral-editorial-architect",
                "dimension": "hook_style",
                "action": "standardize_winning_hook_archetype",
                "recommendation": (
                    f"Default opening 210-char hooks to '{best_hook['key']}' style "
                    f"(score {best_hook['performance_score']}/100, avg {best_hook['avg_comments']} comments/post)."
                ),
            }
        )

    if underperforming_slots:
        weak_slot = underperforming_slots[0]
        directives.append(
            {
                "priority": "P2",
                "target_skill": "vtt-linkedin-golden-hour-agent",
                "dimension": "slot_ast",
                "action": "boost_golden_hour_slot",
                "recommendation": (
                    f"Slot {weak_slot['slot_ast']} AST is underperforming (score {weak_slot['performance_score']}/100); "
                    "enforce <=30-minute Author Pin Comment and Company<->Personal cross-pollination on this slot."
                ),
            }
        )

    best_fmt_label = top_formats[0] if top_formats else "pdf"
    best_hook_label = top_hooks[0] if top_hooks else "contrarian"
    best_pillar_label = top_pillars[0] if top_pillars else "cybersecurity_knowledge"
    weak_slot_label = underperforming_slots[0]["slot_ast"] if underperforming_slots else "16:30"

    next_week_experiments = [
        {
            "id": "EXP-01",
            "hypothesis": (
                f"Pairing our top format ('{best_fmt_label}') with '{best_hook_label}' opening hooks "
                "and a comment-trigger Lead-Magnet CTA lifts comment rate by >=25%."
            ),
            "target_skill": "vtt-viral-editorial-architect",
            "metric": "avg_comments",
        },
        {
            "id": "EXP-02",
            "hypothesis": (
                f"Cross-pollinating '{best_pillar_label}' posts between Personal and Company within 45 minutes "
                "lifts 7-day combined impressions by >=20%."
            ),
            "target_skill": "vtt-linkedin-golden-hour-agent",
            "metric": "avg_impressions",
        },
        {
            "id": "EXP-03",
            "hypothesis": (
                f"Applying >=92/100 hook_scorer validation and native firstComment on slot {weak_slot_label} AST "
                "closes the gap to top-quartile slot performance."
            ),
            "target_skill": "vtt-program-manager",
            "metric": "performance_score",
        },
    ]

    payload = {
        "generated_utc": format_utc_iso(now),
        "generated_ast": format_ast_iso(now),
        "source_ledger": str(ledger_path),
        "posts_analyzed": len(posts),
        "top_formats": top_formats,
        "top_pillars": top_pillars,
        "top_hooks": top_hooks,
        "underperforming_slots": underperforming_slots,
        "next_week_experiments": next_week_experiments,
        "rankings": {
            "formats": format_rankings,
            "channels": channel_rankings,
            "pillars": pillar_rankings,
            "slots": slot_rankings,
            "hooks": hook_rankings,
        },
        "directives": directives,
    }

    atomic_write_json(out_path, payload)
    return payload


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="content_optimizer",
        description="Rank formats, channels, pillars, AST slots, and hooks from metrics_ledger.json and emit optimization directives.",
    )
    parser.add_argument(
        "--ledger",
        default="state/metrics_ledger.json",
        help="Input path to state/metrics_ledger.json (default: state/metrics_ledger.json).",
    )
    parser.add_argument(
        "--out",
        default="state/optimization_directives.json",
        help="Output path for optimization directives JSON (default: state/optimization_directives.json).",
    )
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Optional ISO-8601 UTC timestamp override.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    now_dt: datetime | None = None
    if args.now_utc is not None:
        now_dt = parse_iso_datetime(args.now_utc)
        if now_dt is None:
            print(
                json.dumps({"ok": False, "error": f"Invalid --now-utc timestamp: {args.now_utc}"}),
                file=sys.stderr,
            )
            return 2

    try:
        payload = optimize_content(
            ledger_path=Path(args.ledger),
            out_path=Path(args.out),
            now_utc=now_dt,
        )
    except (ValueError, OSError) as exc:
        print(
            json.dumps({"ok": False, "error": sanitize_secret_text(str(exc))}),
            file=sys.stderr,
        )
        return 1

    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
