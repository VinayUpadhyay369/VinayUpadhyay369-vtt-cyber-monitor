#!/usr/bin/env python3
"""60-Day 15,000-Follower & Top 1% LinkedIn SSI Growth Tracker (Feature F7).

Models Vinay Upadhyay's ramped 60-day 15,000 net-new follower trajectory
(250/day average across 4 monotonically non-decreasing phases summing to
exact 15,000), evaluates LinkedIn SSI Top 1% readiness (>= 85/100 across 4
pillars bounded [0, 25]), supports daily snapshot and CSV ingestion, and
persists state atomically to ``state/growth_kpi.json`` with exact top-level
keys required by ``program_dashboard.py``.

Pure Python 3.12 stdlib only — zero external dependencies, 100% standalone.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

AST_TZ = timezone(timedelta(hours=3), name="AST")
UTC_TZ = timezone.utc

DEFAULT_TARGET_FOLLOWERS = 15000
DEFAULT_HORIZON_DAYS = 60
SSI_TARGET_TOTAL = 85.0
SSI_PILLAR_MAX = 25.0
SSI_PILLAR_MIN_BENCHMARK = 21.25

_SENSITIVE_ENV_VARS = ("BUFFER_API_KEY", "BUFFER_ACCESS_TOKEN", "BUFFER_WEBHOOK_URL")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE)

# Canonical 60-day ramped daily follower curve:
# - Phase 1 (Days  1-14, Weeks 1-2): 40..75/day band   (sum =   564)
# - Phase 2 (Days 15-28, Weeks 3-4): 150..225/day band (sum = 2,106)
# - Phase 3 (Days 29-42, Weeks 5-6): 300..400/day band (sum = 4,210)
# - Phase 4 (Days 43-60, Weeks 7-8+): 450..600+/day    (sum = 8,120)
# Monotonically non-decreasing, strictly inside all 4 phase bands, exact sum == 15,000!
CANONICAL_60D_DAILY_TARGETS: tuple[int, ...] = (
    # Phase 1: Days 1-14 (14 days, sum 564)
    40, 40, 40, 40, 40, 40, 40, 40, 40, 40, 41, 41, 41, 41,
    # Phase 2: Days 15-28 (14 days, sum 2106)
    150, 150, 150, 150, 150, 150, 150, 150, 151, 151, 151, 151, 151, 151,
    # Phase 3: Days 29-42 (14 days, sum 4210)
    300, 300, 300, 300, 300, 300, 301, 301, 301, 301, 301, 301, 302, 302,
    # Phase 4: Days 43-60 (18 days, sum 8120)
    450, 450, 450, 450, 450, 450, 451, 451, 451, 451, 451, 451, 452, 452, 452, 452, 453, 453,
)

SSI_PILLAR_ACTIONS: dict[str, str] = {
    "brand": (
        "Strengthen Professional Brand (>=21.25/25): pin top 12-slide CCDE & CyberSec PDFs "
        "to Featured, maintain 100% Light Studio Bento visual quality (>=92/100), and publish weekly Newsletter."
    ),
    "people": (
        "Expand Finding the Right People (>=21.25/25): execute daily 15-20 Tier-1 CISO/CTO/Architect "
        "outbound technical comments and send 10 personalized ICP connection notes after Golden Hour engagement."
    ),
    "insights": (
        "Elevate Engaging with Insights (>=21.25/25): hit 100% 45-minute Golden Hour pin comments, "
        "reply to every technical comment with architectural nuance, and run 2x/week Lead-Magnet CTAs."
    ),
    "relationships": (
        "Deepen Building Relationships (>=21.25/25): convert repeat commenters and Lead-Magnet requesters "
        "into peer DM architecture discussions and co-comment with Top Voice CISOs."
    ),
}


def sanitize_secret_text(text: str) -> str:
    """Redact any environment secret tokens or Bearer headers from text."""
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
    """Atomically write UTF-8 JSON to disk via tempfile + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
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


def _phase_for_day(day: int, horizon_days: int = DEFAULT_HORIZON_DAYS) -> dict[str, Any]:
    """Return phase metadata for a given day number in the horizon."""
    if horizon_days == 60:
        if day <= 14:
            return {"phase": 1, "label": "Phase 1 (Weeks 1-2: Foundation & Anti-Cannibalization)", "band": "40-75/day"}
        if day <= 28:
            return {"phase": 2, "label": "Phase 2 (Weeks 3-4: Lead-Magnet & Newsletter Inflection)", "band": "150-225/day"}
        if day <= 42:
            return {"phase": 3, "label": "Phase 3 (Weeks 5-6: Viral Carousel & Golden Hour Compounding)", "band": "300-400/day"}
        return {"phase": 4, "label": "Phase 4 (Weeks 7-8+: Top 1% Authority Flywheel)", "band": "450-600+/day"}

    frac = day / max(1, horizon_days)
    if frac <= 0.25:
        return {"phase": 1, "label": "Phase 1 (Foundation)", "band": "40-75/day"}
    if frac <= 0.50:
        return {"phase": 2, "label": "Phase 2 (Inflection)", "band": "150-225/day"}
    if frac <= 0.75:
        return {"phase": 3, "label": "Phase 3 (Compounding)", "band": "300-400/day"}
    return {"phase": 4, "label": "Phase 4 (Flywheel)", "band": "450-600+/day"}


def build_ramped_curve(
    target_net_followers: int = DEFAULT_TARGET_FOLLOWERS,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
) -> list[dict[str, Any]]:
    """Build a monotonically non-decreasing daily curve whose exact sum == target_net_followers."""
    if target_net_followers <= 0:
        raise ValueError("target_followers must be > 0")
    if horizon_days < 1:
        raise ValueError("horizon_days must be >= 1")

    if target_net_followers == DEFAULT_TARGET_FOLLOWERS and horizon_days == DEFAULT_HORIZON_DAYS:
        daily_values = list(CANONICAL_60D_DAILY_TARGETS)
    else:
        # Sample canonical shape proportionally for arbitrary horizon/target while preserving
        # monotonicity and exact cumulative sum == target_net_followers.
        weights: list[float] = []
        for idx in range(horizon_days):
            src_pos = (idx / max(1, horizon_days - 1)) * (len(CANONICAL_60D_DAILY_TARGETS) - 1) if horizon_days > 1 else 0.0
            lo = int(math.floor(src_pos))
            hi = min(len(CANONICAL_60D_DAILY_TARGETS) - 1, lo + 1)
            frac = src_pos - lo
            w = CANONICAL_60D_DAILY_TARGETS[lo] * (1.0 - frac) + CANONICAL_60D_DAILY_TARGETS[hi] * frac
            weights.append(w)
        total_w = sum(weights)
        raw_vals = [(w / total_w) * target_net_followers for w in weights]
        daily_values = [int(math.floor(v)) for v in raw_vals]
        remainder = target_net_followers - sum(daily_values)
        # Distribute remainder from the end backward to preserve monotonic non-decreasing order
        for i in range(remainder):
            daily_values[horizon_days - 1 - (i % horizon_days)] += 1
        daily_values.sort()

    curve: list[dict[str, Any]] = []
    cumulative = 0
    for day_idx, daily_target in enumerate(daily_values, start=1):
        cumulative += daily_target
        phase_info = _phase_for_day(day_idx, horizon_days)
        curve.append(
            {
                "day": day_idx,
                "phase": phase_info["phase"],
                "phase_label": phase_info["label"],
                "phase_band": phase_info["band"],
                "daily_target": daily_target,
                "cumulative_target": cumulative,
            }
        )
    return curve


def _validate_non_negative_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer, got bool")
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a valid finite integer: {value!r}") from exc
    if not math.isfinite(num) or num < 0 or not num.is_integer():
        raise ValueError(f"{name} must be a non-negative integer, got {value!r}")
    return int(num)


def _validate_ssi_pillar(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number in [0, 25], got bool")
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number in [0, 25]: {value!r}") from exc
    if not math.isfinite(num) or num < 0.0 or num > SSI_PILLAR_MAX:
        raise ValueError(f"{name} must be finite and within [0.0, 25.0], got {value!r}")
    return round(num, 2)


def _validate_date_str(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        raise ValueError(f"Invalid YYYY-MM-DD date: {value!r}")
    try:
        parsed = date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid YYYY-MM-DD date: {value!r}") from exc
    return parsed.isoformat()


def _validate_strict_int(value: Any, label: str, *, min_value: int = 0) -> int:
    """Validate that value is a real non-bool finite integer (or clean integer string) >= min_value."""
    if isinstance(value, bool):
        raise ValueError(f"{label} must be an integer >= {min_value}, got bool")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
        parsed = int(value.strip())
    else:
        raise ValueError(f"{label} must be an integer >= {min_value}, got {value!r}")
    if parsed < min_value:
        raise ValueError(f"{label} must be >= {min_value}, got {parsed!r}")
    try:
        num = float(parsed)
    except OverflowError as exc:
        raise ValueError(f"{label} exceeds finite numeric range: {value!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"{label} exceeds finite numeric range: {value!r}")
    return parsed


def _validate_loaded_snapshots(raw_snapshots: Any) -> list[dict[str, Any]]:
    """Strictly validate all snapshot entries loaded from state JSON."""
    if raw_snapshots is None:
        return []
    if not isinstance(raw_snapshots, list):
        raise ValueError(f"Corrupt state snapshot list: expected list, got {type(raw_snapshots).__name__}")
    validated: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_snapshots):
        if not isinstance(entry, dict):
            raise ValueError(
                f"Corrupt state snapshot at index {idx}: expected object, got {type(entry).__name__}"
            )
        clean = dict(entry)
        raw_date = clean.get("date")
        if raw_date is not None:
            if not isinstance(raw_date, str):
                raise ValueError(
                    f"Corrupt state snapshot at index {idx}: 'date' must be a string, got {type(raw_date).__name__}"
                )
            if raw_date.strip():
                clean["date"] = _validate_date_str(raw_date)
            else:
                clean["date"] = ""
        else:
            clean["date"] = ""

        if "day" in clean and clean["day"] is not None:
            clean["day"] = _validate_strict_int(
                clean["day"], f"Corrupt state snapshot at index {idx} 'day'", min_value=0
            )
        if "followers" in clean and clean["followers"] is not None:
            clean["followers"] = _validate_strict_int(
                clean["followers"], f"Corrupt state snapshot at index {idx} 'followers'", min_value=0
            )
        validated.append(clean)
    return validated


def _load_existing_state(state_path: Path) -> dict[str, Any]:
    """Load existing state JSON, raising ValueError on corrupt/malformed state."""
    if not state_path.is_file():
        return {}
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupt growth state file {state_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Corrupt growth state file {state_path}: root must be a JSON object")
    return raw


def _parse_csv_snapshots(csv_path: Path) -> list[dict[str, Any]]:
    """Parse and strictly validate follower/SSI snapshots from a CSV file."""
    if not csv_path.is_file():
        raise ValueError(f"CSV import file not found: {csv_path}")

    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"CSV import file has no header row: {csv_path}")
        normalized_headers = {h.strip().lower() for h in reader.fieldnames if h}
        if "date" not in normalized_headers or "followers" not in normalized_headers:
            raise ValueError("CSV import requires at least 'date' and 'followers' columns")

        for row_num, raw_row in enumerate(reader, start=2):
            row = {str(k).strip().lower(): (str(v).strip() if v is not None else "") for k, v in raw_row.items() if k}
            if not any(row.values()):
                continue
            snap_date = _validate_date_str(row.get("date", ""))
            followers = _validate_non_negative_int(row.get("followers", ""), f"CSV row {row_num} followers")
            snap: dict[str, Any] = {"date": snap_date, "followers": followers}

            ssi_map: dict[str, float] = {}
            for key, col in (
                ("brand", "ssi_brand"),
                ("people", "ssi_people"),
                ("insights", "ssi_insights"),
                ("relationships", "ssi_relationships"),
            ):
                if row.get(col):
                    ssi_map[key] = _validate_ssi_pillar(row[col], f"CSV row {row_num} {col}")
            if ssi_map:
                snap["ssi_pillars"] = ssi_map
            rows.append(snap)

    if not rows:
        raise ValueError(f"CSV import file contains zero data rows: {csv_path}")
    rows.sort(key=lambda r: r["date"])
    return rows


def evaluate_ssi(pillars: dict[str, float]) -> dict[str, Any]:
    """Compute SSI total, Top 1% readiness, and actionable pillar gaps."""
    clean: dict[str, float] = {}
    for key in ("brand", "people", "insights", "relationships"):
        clean[key] = _validate_ssi_pillar(pillars.get(key, 0.0), f"ssi_{key}")

    total = round(sum(clean.values()), 2)
    top1_ok = total >= SSI_TARGET_TOTAL

    gaps: list[dict[str, Any]] = []
    for key in ("brand", "people", "insights", "relationships"):
        score = clean[key]
        if score < SSI_PILLAR_MIN_BENCHMARK:
            gaps.append(
                {
                    "pillar": key,
                    "current": score,
                    "benchmark": SSI_PILLAR_MIN_BENCHMARK,
                    "gap": round(SSI_PILLAR_MIN_BENCHMARK - score, 2),
                    "action": SSI_PILLAR_ACTIONS[key],
                }
            )
    return {
        "ssi_pillars": clean,
        "ssi_total": total,
        "ssi_target": SSI_TARGET_TOTAL,
        "ssi_top1_ok": top1_ok,
        "ssi_on_track": top1_ok,
        "ssi_gaps": gaps,
    }


def compute_pacing_status(
    *,
    net_new_followers: int,
    target_net_followers: int,
    expected_net_followers: int,
    has_measurements: bool,
) -> str:
    """Classify pacing status cleanly against the ramped growth curve."""
    if net_new_followers >= target_net_followers:
        return "ACHIEVED"
    if not has_measurements:
        return "TRACKING"
    if expected_net_followers <= 0:
        return "ON_TRACK"
    if net_new_followers >= 0.90 * expected_net_followers:
        return "ON_TRACK"
    if net_new_followers >= 0.70 * expected_net_followers:
        return "AT_RISK"
    return "BEHIND"


def update_growth_kpi(
    *,
    state_path: Path,
    followers: int | None = None,
    baseline_followers: int | None = None,
    target_followers: int | None = None,
    horizon_days: int | None = None,
    day: int | None = None,
    snap_date_str: str | None = None,
    ssi_brand: float | None = None,
    ssi_people: float | None = None,
    ssi_insights: float | None = None,
    ssi_relationships: float | None = None,
    csv_import_path: Path | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Load, update, validate, and atomically persist state/growth_kpi.json."""
    existing = _load_existing_state(state_path)
    now = now_utc.astimezone(UTC_TZ) if now_utc is not None else datetime.now(UTC_TZ)
    today_ast = now.astimezone(AST_TZ).date().isoformat()

    resolved_target = (
        _validate_non_negative_int(target_followers, "--target-followers")
        if target_followers is not None
        else _validate_non_negative_int(existing.get("target_followers", DEFAULT_TARGET_FOLLOWERS), "target_followers")
    )
    if resolved_target <= 0:
        raise ValueError("--target-followers must be > 0")

    resolved_horizon = (
        _validate_non_negative_int(horizon_days, "--horizon-days")
        if horizon_days is not None
        else _validate_non_negative_int(existing.get("horizon_days", DEFAULT_HORIZON_DAYS), "horizon_days")
    )
    if resolved_horizon < 1:
        raise ValueError("--horizon-days must be >= 1")

    if day is not None:
        day = _validate_strict_int(day, "--day", min_value=1)

    # Load and strictly validate existing snapshots and SSI pillars
    snapshots: list[dict[str, Any]] = _validate_loaded_snapshots(existing.get("snapshots"))

    raw_existing_ssi = existing.get("ssi_pillars")
    if raw_existing_ssi is not None and not isinstance(raw_existing_ssi, dict):
        raise ValueError(
            f"Corrupt growth state: 'ssi_pillars' must be an object, got {type(raw_existing_ssi).__name__}"
        )
    existing_ssi = raw_existing_ssi if isinstance(raw_existing_ssi, dict) else {}
    ssi_pillars: dict[str, float] = {
        "brand": _validate_ssi_pillar(existing_ssi.get("brand", 0.0), "ssi_brand"),
        "people": _validate_ssi_pillar(existing_ssi.get("people", 0.0), "ssi_people"),
        "insights": _validate_ssi_pillar(existing_ssi.get("insights", 0.0), "ssi_insights"),
        "relationships": _validate_ssi_pillar(existing_ssi.get("relationships", 0.0), "ssi_relationships"),
    }

    raw_start_date = existing.get("start_date")
    start_date_str = _validate_date_str(raw_start_date) if raw_start_date is not None else today_ast
    resolved_baseline = (
        _validate_non_negative_int(baseline_followers, "--baseline-followers")
        if baseline_followers is not None
        else _validate_non_negative_int(existing.get("baseline_followers", 0), "baseline_followers")
    )
    current_followers = _validate_non_negative_int(existing.get("current_followers", 0), "current_followers")
    day_number = max(1, _validate_non_negative_int(existing.get("day_number", 1), "day_number"))

    def _sort_snapshots_chronologically() -> None:
        snapshots.sort(key=lambda s: (str(s.get("date") or ""), int(s.get("day") or 0)))

    def _latest_snapshot_followers() -> int | None:
        for snap in reversed(snapshots):
            if snap.get("followers") is not None:
                return int(snap["followers"])
        return None

    # Apply CSV import first if provided
    if csv_import_path is not None:
        imported = _parse_csv_snapshots(csv_import_path)
        if not existing.get("start_date"):
            start_date_str = imported[0]["date"]
        start_d = date.fromisoformat(start_date_str)
        existing_latest_date = max((str(s.get("date") or "") for s in snapshots), default="")
        for row in imported:
            r_date = date.fromisoformat(row["date"])
            r_day = max(1, (r_date - start_d).days + 1)
            row_ssi = dict(ssi_pillars)
            if isinstance(row.get("ssi_pillars"), dict):
                row_ssi.update(row["ssi_pillars"])
                if not existing_latest_date or row["date"] >= existing_latest_date:
                    ssi_pillars.update(row["ssi_pillars"])
                    existing_latest_date = row["date"]
            snap_entry = {
                "date": row["date"],
                "day": r_day,
                "followers": row["followers"],
                "ssi_total": round(sum(row_ssi.values()), 2),
                "captured_utc": format_utc_iso(now),
                "source": "csv_import",
            }
            # Replace latest same-date snapshot or append
            replaced = False
            for idx in range(len(snapshots) - 1, -1, -1):
                if snapshots[idx].get("date") == snap_entry["date"]:
                    snapshots[idx] = snap_entry
                    replaced = True
                    break
            if not replaced:
                snapshots.append(snap_entry)
        _sort_snapshots_chronologically()
        latest_f = _latest_snapshot_followers()
        if latest_f is not None:
            current_followers = latest_f
        if snapshots:
            day_number = max(1, int(snapshots[-1].get("day") or day_number))

    # Apply explicit SSI updates
    for key, val in (
        ("brand", ssi_brand),
        ("people", ssi_people),
        ("insights", ssi_insights),
        ("relationships", ssi_relationships),
    ):
        if val is not None:
            ssi_pillars[key] = _validate_ssi_pillar(val, f"--ssi-{key}")

    ssi_eval = evaluate_ssi(ssi_pillars)

    # Apply explicit date/day/followers snapshot
    resolved_date = _validate_date_str(snap_date_str) if snap_date_str else today_ast
    target_day = day_number
    if day is not None:
        target_day = int(day)
        day_number = target_day
    elif snap_date_str is not None:
        try:
            delta_days = (date.fromisoformat(resolved_date) - date.fromisoformat(start_date_str)).days + 1
            target_day = max(1, delta_days)
            day_number = target_day
        except ValueError:
            target_day = max(1, day_number)

    if followers is not None:
        validated_followers = _validate_non_negative_int(followers, "--followers")
        snap_entry = {
            "date": resolved_date,
            "day": target_day,
            "followers": validated_followers,
            "ssi_total": ssi_eval["ssi_total"],
            "captured_utc": format_utc_iso(now),
            "source": "cli",
        }
        # Upsert in-place only when an explicit --day or --date coordinate was supplied;
        # otherwise append chronologically so sequential same-day measurements are preserved.
        explicit_coord = day is not None or snap_date_str is not None
        replaced = False
        if explicit_coord:
            for idx in range(len(snapshots) - 1, -1, -1):
                prev = snapshots[idx]
                same_day_and_date = (
                    day is not None and prev.get("day") == target_day and prev.get("date") == resolved_date
                )
                same_explicit_date = (
                    snap_date_str is not None and day is None and prev.get("date") == resolved_date
                )
                if same_day_and_date or same_explicit_date:
                    snapshots[idx] = snap_entry
                    replaced = True
                    break
        if not replaced:
            snapshots.append(snap_entry)
        _sort_snapshots_chronologically()
        latest_f = _latest_snapshot_followers()
        current_followers = latest_f if latest_f is not None else validated_followers
        if day is None and snapshots:
            day_number = max(1, int(snapshots[-1].get("day") or target_day))

    # Ensure snapshots are chronologically ordered and annotated with snapshot-to-snapshot deltas
    _sort_snapshots_chronologically()
    for idx, snap in enumerate(snapshots):
        if idx == 0:
            snap["delta_followers"] = 0
        else:
            prev_f = snapshots[idx - 1].get("followers")
            cur_f = snap.get("followers")
            if prev_f is not None and cur_f is not None:
                snap["delta_followers"] = int(cur_f) - int(prev_f)
            else:
                snap["delta_followers"] = 0

    if len(snapshots) >= 2 and snapshots[-1].get("followers") is not None and snapshots[-2].get("followers") is not None:
        previous_followers: int | None = int(snapshots[-2]["followers"])
        latest_snapshot_delta = int(snapshots[-1]["followers"]) - int(snapshots[-2]["followers"])
        cumulative_snapshot_delta = int(snapshots[-1]["followers"]) - int(snapshots[0]["followers"])
    else:
        previous_followers = None
        latest_snapshot_delta = 0
        cumulative_snapshot_delta = 0

    # Build canonical ramped curve
    curve = build_ramped_curve(resolved_target, resolved_horizon)
    clamped_day_idx = min(len(curve), max(1, day_number)) - 1
    curve_point = curve[clamped_day_idx]
    expected_net_followers = int(curve_point["cumulative_target"])

    signed_net_delta = current_followers - resolved_baseline
    net_new_followers = max(0, signed_net_delta)
    days_remaining = max(0, resolved_horizon - day_number)
    remaining_followers = max(0, resolved_target - net_new_followers)

    daily_velocity = round(net_new_followers / max(1, day_number), 2)
    if days_remaining > 0:
        required_daily_velocity = round(remaining_followers / days_remaining, 2)
    else:
        required_daily_velocity = float(remaining_followers)

    curve_delta = signed_net_delta - expected_net_followers
    has_measurements = bool(snapshots) or followers is not None or csv_import_path is not None
    pacing_status = compute_pacing_status(
        net_new_followers=net_new_followers,
        target_net_followers=resolved_target,
        expected_net_followers=expected_net_followers,
        has_measurements=has_measurements,
    )

    state_payload: dict[str, Any] = {
        "generated_utc": format_utc_iso(now),
        "generated_ast": format_ast_iso(now),
        "start_date": start_date_str,
        "current_followers": current_followers,
        "previous_followers": previous_followers,
        "latest_snapshot_delta": latest_snapshot_delta,
        "cumulative_snapshot_delta": cumulative_snapshot_delta,
        "baseline_followers": resolved_baseline,
        "net_new_followers": net_new_followers,
        "signed_net_delta": signed_net_delta,
        "target_followers": resolved_target,
        "target_net_followers": resolved_target,
        "target_total_followers": resolved_baseline + resolved_target,
        "horizon_days": resolved_horizon,
        "day_number": day_number,
        "days_remaining": days_remaining,
        "current_phase": curve_point["phase"],
        "current_phase_label": curve_point["phase_label"],
        "expected_daily_target": curve_point["daily_target"],
        "expected_net_followers": expected_net_followers,
        "curve_delta": curve_delta,
        "remaining_followers": remaining_followers,
        "daily_velocity": daily_velocity,
        "required_daily_velocity": required_daily_velocity,
        "pacing_status": pacing_status,
        "ssi_total": ssi_eval["ssi_total"],
        "ssi_target": ssi_eval["ssi_target"],
        "ssi_top1_ok": ssi_eval["ssi_top1_ok"],
        "ssi_on_track": ssi_eval["ssi_on_track"],
        "ssi_pillars": ssi_eval["ssi_pillars"],
        "ssi_gaps": ssi_eval["ssi_gaps"],
        "ramped_curve_sum": sum(item["daily_target"] for item in curve),
        "ramped_curve": curve,
        "snapshots": snapshots,
    }

    atomic_write_json(state_path, state_payload)
    return state_payload


def _add_shared_flags(sub: argparse.ArgumentParser) -> None:
    sub.add_argument(
        "--state",
        default="state/growth_kpi.json",
        help="Path to growth KPI JSON state file (default: state/growth_kpi.json).",
    )
    sub.add_argument("--followers", type=int, default=None, help="Current total (or net) follower count (>= 0).")
    sub.add_argument("--baseline-followers", type=int, default=None, help="Baseline follower count at Day 0 (>= 0).")
    sub.add_argument("--target-followers", type=int, default=None, help="Target net-new followers over horizon (default: 15000).")
    sub.add_argument("--horizon-days", type=int, default=None, help="Campaign horizon in days (default: 60).")
    sub.add_argument("--day", type=int, default=None, help="Campaign day number (>= 1).")
    sub.add_argument("--date", default=None, help="Snapshot date in YYYY-MM-DD format.")
    sub.add_argument("--ssi-brand", type=float, default=None, help="LinkedIn SSI Professional Brand pillar (0..25).")
    sub.add_argument("--ssi-people", type=float, default=None, help="LinkedIn SSI Find Right People pillar (0..25).")
    sub.add_argument("--ssi-insights", type=float, default=None, help="LinkedIn SSI Engage with Insights pillar (0..25).")
    sub.add_argument("--ssi-relationships", type=float, default=None, help="LinkedIn SSI Build Relationships pillar (0..25).")
    sub.add_argument("--csv-import", default=None, help="Optional CSV file path (date,followers[,ssi_*]) to import.")
    sub.add_argument("--now-utc", default=None, help="Optional ISO-8601 UTC timestamp override.")
    sub.add_argument("--json", action="store_true", help="Emit JSON output to stdout (always JSON by default).")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="growth_tracker",
        description="60-Day 15,000-Follower Ramped Curve & Top 1% LinkedIn SSI Tracker.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for cmd, desc in (
        ("status", "Compute and persist current 60-day 15K follower pacing & SSI status."),
        ("record", "Record a new follower/SSI snapshot and recompute pacing status."),
        ("update", "Update follower/SSI metrics and recompute pacing status."),
    ):
        sub = subparsers.add_parser(cmd, help=desc)
        _add_shared_flags(sub)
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
        payload = update_growth_kpi(
            state_path=Path(args.state),
            followers=args.followers,
            baseline_followers=args.baseline_followers,
            target_followers=args.target_followers,
            horizon_days=args.horizon_days,
            day=args.day,
            snap_date_str=args.date,
            ssi_brand=args.ssi_brand,
            ssi_people=args.ssi_people,
            ssi_insights=args.ssi_insights,
            ssi_relationships=args.ssi_relationships,
            csv_import_path=Path(args.csv_import) if args.csv_import else None,
            now_utc=now_dt,
        )
    except (ValueError, OSError) as exc:
        print(
            json.dumps({"ok": False, "error": sanitize_secret_text(str(exc))}),
            file=sys.stderr,
        )
        return 1

    print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
