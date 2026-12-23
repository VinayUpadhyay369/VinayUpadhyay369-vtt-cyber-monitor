#!/usr/bin/env python3
"""Cross-Agent Publish Mutex, Smart Lane Orchestration & Auto-Slot Fallback (F3 + F19).

Enforces Company Page breaking-intel guardrails, dedicated non-starving daily lanes,
auto-slot deferral (`DEFER_TO_SLOT`), and cross-bucket deduplication:
- Legacy Mode (when `lane` is omitted and `allow_defer` is not enabled):
  - Company Page `shareNow` daily cap: max 3 per AST calendar day (`count >= 3` blocked)
  - Company Page `shareNow` cooldown: >= 240.0 minutes between `shareNow` posts
  - Company Page Comparator blackout: >= 90.0 minutes before/after 10:30 & 18:00 AST
    (and any live scheduled Company post; `< 90.0` blocked, exact `90.0` allowed)
  - Hard `BLOCKED` (`exit 2`) on any conflict
- Smart Lane Mode (F19 — when `--lane` or `--allow-defer` is enabled):
  - Dedicated guaranteed Company Page daily AST quotas (zero lane starvation):
    - `cyber_intel`: 2/day
    - `product_release`: 2/day
    - `netsec_comparator`: 2/day (10:30 & 18:00 AST)
    - `intel_combined`: 4/day (`cyber_intel + product_release + unclassified`)
    - `company_total`: 6/day
  - Priority 1 — Cross-bucket deduplication (72h CVE / canonical URL / Jaccard >= 0.55 & >= 2 tokens):
    ALWAYS Hard `BLOCKED` (`exit 2`, never deferred)
  - Priority 2 — Daily lane / combined intel / company total ceiling reached:
    Hard `BLOCKED` (`exit 2`) with clean next-day advisory `recommended_slot_utc` / `recommended_slot_ast`
  - Priority 3 — Timing conflict only (Comparator ±90m blackout, active < 150.0m inter-post spacing
    against recent sent/sending or nearby scheduled Company posts, or < 30.0m scheduled collision):
    Returns `DEFER_TO_SLOT` (`exit 3`, `recommended_mode="customScheduled"`) with deterministic
    `recommended_slot_utc` / `recommended_slot_ast` in `[07:30 AST, 23:00 AST]` (`>= 150.0m` spacing)
  - Priority 4 — Clean window: `ALLOWED` (`exit 0`)
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
import math
import os
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

if __package__:
    from . import buffer_client
else:
    _SCRIPT_DIR = str(Path(__file__).resolve().parent)
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    import buffer_client  # type: ignore[no-redef]

AST_TZ = buffer_client.AST_TZ
UTC_TZ = buffer_client.UTC_TZ
COMPANY_CHANNEL_ID = buffer_client.COMPANY_CHANNEL_ID
PERSONAL_CHANNEL_ID = buffer_client.PERSONAL_CHANNEL_ID

# Legacy constants (imported directly by runway_watchdog.py — DO NOT alter values)
MAX_COMPANY_SHARE_NOW_PER_DAY = 3
MIN_SHARE_NOW_SPACING_MINUTES = 240.0
COMPARATOR_BLACKOUT_MINUTES = 90.0
COMPARATOR_SLOTS_AST = ((5, 30),)
DEDUPE_LOOKBACK_HOURS = 72.0
JACCARD_BLOCK_THRESHOLD = 0.55
JACCARD_MIN_INTERSECTION = 2
SCHEDULED_SLOT_COLLISION_MINUTES = 30.0
STATE_RETENTION_DAYS = 30

# F19 Smart Lane Orchestration & Auto-Slot Fallback constants (Rule 31: strict 4-slot Company Page cap)
LANE_CYBER_INTEL = "cyber_intel"
LANE_PRODUCT_RELEASE = "product_release"
LANE_NETSEC_COMPARATOR = "netsec_comparator"
LANE_AUTO = "auto"
LANE_DEFAULT = "default"
LANE_UNCLASSIFIED = "unclassified"

VALID_LANES = (
    LANE_CYBER_INTEL,
    LANE_PRODUCT_RELEASE,
    LANE_NETSEC_COMPARATOR,
    LANE_AUTO,
)
STORED_LANES = frozenset(
    {
        LANE_CYBER_INTEL,
        LANE_PRODUCT_RELEASE,
        LANE_NETSEC_COMPARATOR,
        LANE_UNCLASSIFIED,
    }
)
COMPANY_LANE_DAILY_CAPS: dict[str, int] = {
    LANE_CYBER_INTEL: 2,         # 10:30 AM AST (1 Top Cyber Attack, last 24h, >=95%) + 04:30 PM AST (1 Top Outage/News, last 24h, >=95%)
    LANE_PRODUCT_RELEASE: 1,     # 10:30 PM AST (1 Top Product Update, >=95%)
    LANE_NETSEC_COMPARATOR: 1,   # 05:30 AM AST (1 Top Product Comparison, >=95%)
}
MAX_COMPANY_INTEL_COMBINED_PER_DAY = 3
MAX_COMPANY_TOTAL_PER_DAY = 4
LANE_SHARE_NOW_SPACING_MINUTES = 240.0
DEFER_SLOT_MIN_SPACING_MINUTES = 240.0
DEFER_SLOT_STEP_MINUTES = 15
DEFER_WINDOW_START_HM = (5, 30)
DEFER_WINDOW_END_HM = (22, 30)
DEFER_MAX_DAYS_AHEAD = 7

EXIT_ALLOWED = 0
EXIT_ERROR = 1
EXIT_BLOCKED = 2
EXIT_DEFER_TO_SLOT = 3

CVE_RE = re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\-]{1,}")

CYBER_INTEL_SUBSTRINGS = (
    "cisa.gov",
    "zero-day",
    "0-day",
    "vulnerability",
    "exploit",
    "ransomware",
    "malware",
    "threat",
    "breach",
    "psirt",
    "ncsa",
    "advisory",
    "patch tuesday",
    "fortiguard",
    "msrc.microsoft.com",
    "sec.cloudapps.cisco.com",
    "security.paloaltonetworks.com",
    "bleepingcomputer",
    "thehackernews",
    "darkreading",
    "krebsonsecurity",
    "backdoor",
    "phishing",
    "botnet",
    "trojan",
    "infostealer",
    "cybersecurity",
    "cyber attack",
)
CYBER_INTEL_WORD_RE = re.compile(
    r"\b(?:kev|rce|apt|cert|ddos|cve|cisa|exploit|zero-day|0-day)\b",
    re.IGNORECASE,
)

PRODUCT_RELEASE_SUBSTRINGS = (
    "general availability",
    "ga release",
    "launches",
    "announces",
    "unveils",
    "introduces",
    "product release",
    "product launch",
    "end-of-life",
    "end of life",
    "end-of-sale",
    "firmware release",
    "wi-fi 7",
    "wifi 7",
    "800g",
    "400g",
    "silicon",
    "cloud region",
    "data center",
    "datacenter",
    "roadmap",
    "release notes",
    "datasheet",
    "hardware",
    "new release",
    "switch series",
    "router series",
    "appliance",
)
PRODUCT_RELEASE_WORD_RE = re.compile(
    r"\b(?:eol|eos|sdk|gpu|ga|wi-fi|wifi)\b",
    re.IGNORECASE,
)

TRACKING_QUERY_KEYS = frozenset(
    {"fbclid", "gclid", "ref", "mc_cid", "mc_eid", "si", "s"}
)

STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "into", "over",
        "under", "have", "has", "had", "are", "was", "were", "will", "can",
        "could", "would", "should", "been", "being", "about", "after", "before",
        "new", "now", "more", "than", "also", "their", "them", "they", "its",
        "our", "your", "you", "how", "why", "what", "when", "where", "who",
        "all", "any", "not", "but", "in", "on", "at", "to", "of", "by", "as",
        "is", "be", "or", "an", "via", "vs",
    }
)


def canonicalize_url(raw_url: str) -> str:
    """Normalize a URL for deterministic cross-agent deduplication."""
    if not raw_url or not isinstance(raw_url, str):
        return ""
    cleaned = raw_url.strip().rstrip(".,;:!?)")
    if not cleaned:
        return ""
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return ""
    if not parts.netloc:
        return ""
    scheme = parts.scheme.lower()
    if scheme == "http":
        scheme = "https"
    netloc = parts.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if netloc.endswith(":80") and parts.scheme.lower() == "http":
        netloc = netloc[:-3]
    elif netloc.endswith(":443"):
        netloc = netloc[:-4]
    path = re.sub(r"/{2,}", "/", parts.path or "").rstrip("/")
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_QUERY_KEYS
    ]
    kept_query.sort(key=lambda item: (item[0].lower(), item[1]))
    query = urlencode(kept_query, doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


_RULE19_IGNORED_URLS = frozenset({
    "https://linkedin.com/in/vinayupadhyay",
    "https://linkedin.com/company/vinaystakeontech",
})


def extract_urls(text: str) -> list[str]:
    """Extract and canonicalize all HTTP(S) URLs from a text body (excluding Rule 19 brand footers)."""
    if not text:
        return []
    seen: set[str] = set()
    urls: list[str] = []
    for match in URL_RE.findall(text):
        canon = canonicalize_url(match)
        if canon and canon not in _RULE19_IGNORED_URLS and canon not in seen:
            seen.add(canon)
            urls.append(canon)
    return urls


def extract_cves(*texts: str) -> set[str]:
    """Extract uppercased CVE identifiers across one or more strings."""
    found: set[str] = set()
    for text in texts:
        if text:
            for match in CVE_RE.findall(text):
                found.add(match.upper())
    return found


def extract_headline(text: str) -> str:
    """Return the first non-empty line of a LinkedIn post body."""
    if not text:
        return ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def tokenize_topic(text: str) -> set[str]:
    """Extract normalized alphanumeric topic tokens excluding common stopwords."""
    if not text:
        return set()
    return {
        tok
        for tok in TOKEN_RE.findall(text.lower())
        if tok not in STOPWORDS
    }


def jaccard_similarity(tokens_a: set[str], tokens_b: set[str]) -> float:
    """Compute Jaccard similarity |A & B| / |A | B|."""
    if not tokens_a or not tokens_b:
        return 0.0
    union = tokens_a | tokens_b
    if not union:
        return 0.0
    return len(tokens_a & tokens_b) / len(union)


def normalize_lane(raw_lane: str | None) -> str | None:
    """Normalize an optional lane selector (`None`/`default` -> Legacy Mode)."""
    if raw_lane is None:
        return None
    if not isinstance(raw_lane, str):
        raise ValueError(f"Invalid lane value: {raw_lane!r}")
    cleaned = raw_lane.strip().lower()
    if not cleaned or cleaned in (LANE_DEFAULT, "none"):
        return None
    if cleaned in VALID_LANES:
        return cleaned
    raise ValueError(
        f"Unsupported lane {raw_lane!r}; expected one of {', '.join(VALID_LANES)}"
    )


def infer_post_lane(
    text: str,
    *,
    url: str = "",
    mode: str = "",
    timestamp_utc: datetime | None = None,
    is_share_now: bool = False,
) -> str:
    """Deterministically infer a Company Page post's publishing lane."""
    body = text or ""
    url_str = url or ""
    headline = extract_headline(body).lower()
    combined = f"{body} {url_str}".lower()

    # 1. NetSec Comparator: non-shareNow at 10:30/18:00 AST (±15m) or comparison headline
    if not is_share_now and mode != "shareNow":
        if timestamp_utc is not None:
            ts_ast = timestamp_utc.astimezone(AST_TZ)
            for hour, minute in COMPARATOR_SLOTS_AST:
                nominal = ts_ast.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if abs((ts_ast - nominal).total_seconds()) <= 15 * 60:
                    return LANE_NETSEC_COMPARATOR
        if " vs " in headline or " vs. " in headline or "comparator" in combined:
            return LANE_NETSEC_COMPARATOR

    # 2. Strict CVE ownership -> cyber_intel
    if extract_cves(body, url_str):
        return LANE_CYBER_INTEL

    # 3. Keyword scoring
    cyber_hits = sum(1 for kw in CYBER_INTEL_SUBSTRINGS if kw in combined)
    cyber_hits += len(set(m.lower() for m in CYBER_INTEL_WORD_RE.findall(combined)))

    product_hits = sum(1 for kw in PRODUCT_RELEASE_SUBSTRINGS if kw in combined)
    product_hits += len(set(m.lower() for m in PRODUCT_RELEASE_WORD_RE.findall(combined)))

    if product_hits > cyber_hits:
        return LANE_PRODUCT_RELEASE
    if cyber_hits > 0:
        return LANE_CYBER_INTEL
    return LANE_UNCLASSIFIED


def is_share_now_post(post: dict[str, Any]) -> bool:
    """Classify whether a Buffer post or mutex record represents a `shareNow` post."""
    share_mode = post.get("shareMode") or post.get("mode")
    if share_mode == "shareNow" or post.get("sharedNow") is True:
        return True
    if share_mode in ("customScheduled", "addToQueue", "shareNext"):
        return False
    ts = (
        buffer_client.parse_iso_datetime(post.get("sentAt"))
        or buffer_client.parse_iso_datetime(post.get("published_at_utc"))
        or buffer_client.parse_iso_datetime(post.get("dueAt"))
    )
    if ts is None:
        return False
    ts_ast = ts.astimezone(AST_TZ)
    for hour, minute in COMPARATOR_SLOTS_AST:
        nominal = ts_ast.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if abs((ts_ast - nominal).total_seconds()) <= 15 * 60:
            return False
    return True


def nearest_comparator_blackout_delta(
    now_ast: datetime,
    scheduled_company_posts: list[dict[str, Any]] | None = None,
) -> tuple[float, str]:
    """Return (min_abs_delta_minutes, slot_label) against Comparator blackout windows."""
    if now_ast.tzinfo is None:
        now_ast = now_ast.replace(tzinfo=AST_TZ)
    else:
        now_ast = now_ast.astimezone(AST_TZ)
    candidates: list[tuple[datetime, str]] = []
    base_date = now_ast.date()
    for day_offset in (-1, 0, 1):
        day = base_date + timedelta(days=day_offset)
        for hour, minute in COMPARATOR_SLOTS_AST:
            slot_dt = datetime(day.year, day.month, day.day, hour, minute, tzinfo=AST_TZ)
            candidates.append((slot_dt, f"{hour:02d}:{minute:02d} AST"))

    for post in scheduled_company_posts or []:
        if not isinstance(post, dict) or post.get("status") != "scheduled":
            continue
        due_utc = buffer_client.parse_iso_datetime(post.get("dueAt"))
        if due_utc is None:
            continue
        due_ast = due_utc.astimezone(AST_TZ)
        candidates.append((due_ast, f"{due_ast.strftime('%H:%M')} AST (scheduled post)"))

    best_delta = float("inf")
    best_label = "10:30 AST"
    for slot_dt, label in candidates:
        delta_min = abs((now_ast - slot_dt).total_seconds()) / 60.0
        if delta_min < best_delta:
            best_delta = delta_min
            best_label = label
    return best_delta, best_label


def load_mutex_state(state_path: Path) -> dict[str, Any]:
    """Load persisted publish mutex state or return a clean empty state."""
    if not state_path.is_file():
        return {"version": 1, "updated_utc": None, "entries": []}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {"version": 1, "updated_utc": None, "entries": []}
    if not isinstance(data, dict):
        return {"version": 1, "updated_utc": None, "entries": []}
    entries = data.get("entries")
    if not isinstance(entries, list):
        entries = []
    raw_version = data.get("version")
    try:
        version = 1 if (raw_version is None or isinstance(raw_version, bool)) else int(raw_version)
    except (ValueError, TypeError):
        version = 1
    return {
        "version": version,
        "updated_utc": data.get("updated_utc"),
        "entries": [e for e in entries if isinstance(e, dict)],
    }


def save_mutex_state(state: dict[str, Any], state_path: Path) -> None:
    """Persist publish mutex state atomically."""
    buffer_client.atomic_write_json(state_path, state)


def _fetch_live_channel_posts(
    channel_id: str,
    client: buffer_client.BufferClient | None = None,
) -> list[dict[str, Any]]:
    """Fetch sent, scheduled, and draft posts using valid Buffer sort fields."""
    if client is None:
        if not (os.environ.get("BUFFER_API_KEY", "").strip() or os.environ.get("BUFFER_GRAPHQL_URL", "").strip()):
            return []
        if not os.environ.get("BUFFER_API_KEY", "").strip():
            return []
        client = buffer_client.BufferClient()

    all_posts: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for status, direction in (("sent", "desc"), ("scheduled", "asc"), ("draft", "desc")):
        posts = client.list_posts(
            channel_id,
            [status],
            first=50,
            sort_field="dueAt",
            direction=direction,
        )
        for post in posts:
            pid = str(post.get("id") or "")
            if pid and pid in seen_ids:
                continue
            if pid:
                seen_ids.add(pid)
            all_posts.append(post)
    return all_posts


def _merge_channel_records(
    channel_id: str,
    buffer_posts: list[dict[str, Any]],
    state_entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge Buffer posts and local mutex ledger entries, deduplicating by post_id."""
    merged_by_id: dict[str, dict[str, Any]] = {}
    anonymous: list[dict[str, Any]] = []

    for post in buffer_posts:
        if not isinstance(post, dict):
            continue
        if post.get("channelId") and post.get("channelId") != channel_id:
            continue
        pid = str(post.get("id") or "").strip()
        text = str(post.get("text") or "")
        headline = extract_headline(text)
        ts_utc = (
            buffer_client.parse_iso_datetime(post.get("sentAt"))
            or buffer_client.parse_iso_datetime(post.get("dueAt"))
            or buffer_client.parse_iso_datetime(post.get("createdAt"))
        )
        due_utc = buffer_client.parse_iso_datetime(post.get("dueAt"))
        status = str(post.get("status") or "sent")
        is_sn = is_share_now_post(post)
        rec_mode = post.get("shareMode") or ("shareNow" if is_sn else "customScheduled")
        inferred_lane = infer_post_lane(
            text,
            mode=str(rec_mode),
            timestamp_utc=due_utc or ts_utc,
            is_share_now=is_sn,
        )
        rec: dict[str, Any] = {
            "post_id": pid,
            "channel_id": channel_id,
            "status": status,
            "mode": rec_mode,
            "is_share_now": is_sn,
            "lane": inferred_lane,
            "lane_explicit": False,
            "timestamp_utc": ts_utc,
            "due_utc": due_utc,
            "topic": headline,
            "text": text,
            "urls": set(extract_urls(text)),
            "cves": extract_cves(text),
            "source": "buffer",
        }
        if pid:
            merged_by_id[pid] = rec
        else:
            anonymous.append(rec)

    for entry in state_entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("channel_id") and entry.get("channel_id") != channel_id:
            continue
        pid = str(entry.get("post_id") or "").strip()
        raw_topic = entry.get("topic")
        topic = raw_topic.strip() if isinstance(raw_topic, str) else ""
        raw_url = entry.get("url")
        url_str = raw_url if isinstance(raw_url, str) else ""
        url_canon = canonicalize_url(url_str)
        entry_urls = {url_canon} if url_canon else set()
        raw_urls = entry.get("urls")
        if isinstance(raw_urls, list):
            for extra_u in raw_urls:
                if isinstance(extra_u, str):
                    cu = canonicalize_url(extra_u)
                    if cu:
                        entry_urls.add(cu)
        entry_cves = extract_cves(topic, url_str)
        raw_cves = entry.get("cves")
        if isinstance(raw_cves, list):
            for cve in raw_cves:
                if isinstance(cve, str) and cve.strip():
                    entry_cves.add(cve.strip().upper())
        ts_utc = (
            buffer_client.parse_iso_datetime(entry.get("published_at_utc"))
            or buffer_client.parse_iso_datetime(entry.get("recorded_utc"))
        )
        mode = str(entry.get("mode") or "shareNow")
        entry_is_share_now = mode == "shareNow"

        raw_entry_lane = entry.get("lane")
        entry_lane = (
            raw_entry_lane.strip().lower()
            if isinstance(raw_entry_lane, str) and raw_entry_lane.strip().lower() in STORED_LANES
            else ""
        )

        if pid and pid in merged_by_id:
            existing = merged_by_id[pid]
            existing["urls"] |= entry_urls
            existing["cves"] |= entry_cves
            if topic and not existing.get("ledger_topic"):
                existing["ledger_topic"] = topic
            if existing["timestamp_utc"] is None and ts_utc is not None:
                existing["timestamp_utc"] = ts_utc
            if existing["due_utc"] is None and mode == "customScheduled" and ts_utc is not None:
                existing["due_utc"] = ts_utc
            if entry_is_share_now:
                existing["is_share_now"] = True
            # Explicit ledger lane always wins over Buffer inference
            if entry_lane and entry_lane != LANE_UNCLASSIFIED:
                existing["lane"] = entry_lane
                existing["lane_explicit"] = True
        else:
            resolved_entry_lane = (
                entry_lane
                if entry_lane
                else infer_post_lane(
                    topic,
                    url=url_str,
                    mode=mode,
                    timestamp_utc=ts_utc,
                    is_share_now=entry_is_share_now,
                )
            )
            rec = {
                "post_id": pid,
                "channel_id": channel_id,
                "status": "scheduled" if mode == "customScheduled" else "sent",
                "mode": mode,
                "is_share_now": entry_is_share_now,
                "lane": resolved_entry_lane,
                "lane_explicit": bool(entry_lane and entry_lane != LANE_UNCLASSIFIED),
                "timestamp_utc": ts_utc,
                "due_utc": ts_utc if mode == "customScheduled" else None,
                "topic": topic,
                "ledger_topic": topic,
                "text": topic,
                "urls": entry_urls,
                "cves": entry_cves,
                "source": "mutex_ledger",
            }
            if pid:
                merged_by_id[pid] = rec
            else:
                anonymous.append(rec)

    return list(merged_by_id.values()) + anonymous


def compute_company_lane_usage(
    records: list[dict[str, Any]],
    target_date_ast: date,
) -> dict[str, Any]:
    """Compute per-lane and total Company Page usage for a given AST calendar day."""
    counts: dict[str, int] = {
        LANE_CYBER_INTEL: 0,
        LANE_PRODUCT_RELEASE: 0,
        LANE_NETSEC_COMPARATOR: 0,
        LANE_UNCLASSIFIED: 0,
    }
    for rec in records:
        if rec.get("channel_id") != COMPANY_CHANNEL_ID:
            continue
        status = rec.get("status")
        if status not in ("sent", "sending", "scheduled"):
            continue
        eff_ts = (
            (rec.get("due_utc") or rec.get("timestamp_utc"))
            if status == "scheduled"
            else (rec.get("timestamp_utc") or rec.get("due_utc"))
        )
        if eff_ts is None:
            continue
        if eff_ts.astimezone(AST_TZ).date() != target_date_ast:
            continue
        rec_lane = rec.get("lane")
        if rec_lane not in counts:
            rec_lane = LANE_UNCLASSIFIED
        counts[rec_lane] += 1

    intel_used = (
        counts[LANE_CYBER_INTEL]
        + counts[LANE_PRODUCT_RELEASE]
        + counts[LANE_UNCLASSIFIED]
    )
    total_used = intel_used + counts[LANE_NETSEC_COMPARATOR]
    return {
        "date_ast": target_date_ast.isoformat(),
        LANE_CYBER_INTEL: {
            "used": counts[LANE_CYBER_INTEL],
            "cap": COMPANY_LANE_DAILY_CAPS[LANE_CYBER_INTEL],
            "remaining": max(0, COMPANY_LANE_DAILY_CAPS[LANE_CYBER_INTEL] - counts[LANE_CYBER_INTEL]),
        },
        LANE_PRODUCT_RELEASE: {
            "used": counts[LANE_PRODUCT_RELEASE],
            "cap": COMPANY_LANE_DAILY_CAPS[LANE_PRODUCT_RELEASE],
            "remaining": max(
                0, COMPANY_LANE_DAILY_CAPS[LANE_PRODUCT_RELEASE] - counts[LANE_PRODUCT_RELEASE]
            ),
        },
        LANE_NETSEC_COMPARATOR: {
            "used": counts[LANE_NETSEC_COMPARATOR],
            "cap": COMPANY_LANE_DAILY_CAPS[LANE_NETSEC_COMPARATOR],
            "remaining": max(
                0,
                COMPANY_LANE_DAILY_CAPS[LANE_NETSEC_COMPARATOR] - counts[LANE_NETSEC_COMPARATOR],
            ),
        },
        LANE_UNCLASSIFIED: {"used": counts[LANE_UNCLASSIFIED]},
        "intel_combined": {
            "used": intel_used,
            "cap": MAX_COMPANY_INTEL_COMBINED_PER_DAY,
            "remaining": max(0, MAX_COMPANY_INTEL_COMBINED_PER_DAY - intel_used),
        },
        "company_total": {
            "used": total_used,
            "cap": MAX_COMPANY_TOTAL_PER_DAY,
            "remaining": max(0, MAX_COMPANY_TOTAL_PER_DAY - total_used),
        },
    }


def _ceil_to_step_minutes(dt_ast: datetime, step_minutes: int = DEFER_SLOT_STEP_MINUTES) -> datetime:
    """Round an AST datetime UP to the next step-minute boundary."""
    if dt_ast.second > 0 or dt_ast.microsecond > 0:
        dt_ast = dt_ast.replace(second=0, microsecond=0) + timedelta(minutes=1)
    else:
        dt_ast = dt_ast.replace(second=0, microsecond=0)
    rem = dt_ast.minute % step_minutes
    if rem != 0:
        dt_ast = dt_ast + timedelta(minutes=(step_minutes - rem))
    return dt_ast


def _validate_spacing_minutes(value: Any, param_name: str) -> float:
    """Validate a spacing threshold in minutes (rejects bool, non-numeric, NaN/Inf, and < 90m)."""
    if isinstance(value, bool):
        raise ValueError(
            f"{param_name} ({value!r}) must be a finite number >= {COMPARATOR_BLACKOUT_MINUTES:.0f}"
        )
    try:
        val = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{param_name} ({value!r}) must be a finite number >= {COMPARATOR_BLACKOUT_MINUTES:.0f}"
        ) from exc
    if not math.isfinite(val) or val < COMPARATOR_BLACKOUT_MINUTES:
        raise ValueError(
            f"{param_name} ({value!r}) must be a finite number >= {COMPARATOR_BLACKOUT_MINUTES:.0f}"
        )
    return val


def find_next_open_company_slot(
    *,
    now_utc: datetime,
    records: list[dict[str, Any]],
    lane: str | None = None,
    min_spacing_minutes: float = DEFER_SLOT_MIN_SPACING_MINUTES,
    start_after_utc: datetime | None = None,
    max_days_ahead: int = DEFER_MAX_DAYS_AHEAD,
    respect_lane_cap: bool = True,
) -> dict[str, Any] | None:
    """Find the earliest clean open Company Page AST slot (`07:30..23:00 AST`)."""
    min_spacing_minutes = _validate_spacing_minutes(min_spacing_minutes, "min_spacing_minutes")
    now = buffer_client.ensure_utc_datetime(now_utc)
    now_ast = now.astimezone(AST_TZ)

    base_start_ast = now_ast + timedelta(minutes=DEFER_SLOT_STEP_MINUTES)
    if start_after_utc is not None:
        sa_ast = buffer_client.ensure_utc_datetime(start_after_utc).astimezone(AST_TZ)
        if sa_ast > base_start_ast:
            base_start_ast = sa_ast
    earliest_ast = _ceil_to_step_minutes(base_start_ast, DEFER_SLOT_STEP_MINUTES)

    # Build occupied Company Page anchors: nominal Comparators + recent sent + all scheduled
    occupied_anchors_ast: list[datetime] = []
    start_day = earliest_ast.date()
    for day_offset in range(-1, max_days_ahead + 2):
        day = start_day + timedelta(days=day_offset)
        for hour, minute in COMPARATOR_SLOTS_AST:
            occupied_anchors_ast.append(
                datetime(day.year, day.month, day.day, hour, minute, tzinfo=AST_TZ)
            )

    for rec in records:
        if rec.get("channel_id") != COMPANY_CHANNEL_ID:
            continue
        status = rec.get("status")
        if status in ("sent", "sending"):
            ts = rec.get("timestamp_utc")
            if ts is not None and (now - timedelta(hours=24)) <= ts <= (now + timedelta(minutes=1)):
                occupied_anchors_ast.append(ts.astimezone(AST_TZ))
        elif status == "scheduled":
            due = rec.get("due_utc") or rec.get("timestamp_utc")
            if due is not None:
                occupied_anchors_ast.append(due.astimezone(AST_TZ))

    effective_lane = lane if lane in STORED_LANES else LANE_UNCLASSIFIED
    for day_offset in range(0, max_days_ahead + 1):
        day = start_day + timedelta(days=day_offset)
        if respect_lane_cap:
            usage = compute_company_lane_usage(records, day)
            if effective_lane in COMPANY_LANE_DAILY_CAPS and usage[effective_lane]["remaining"] <= 0:
                continue
            if (
                effective_lane in (LANE_CYBER_INTEL, LANE_PRODUCT_RELEASE, LANE_UNCLASSIFIED)
                and usage["intel_combined"]["remaining"] <= 0
            ):
                continue
            if usage["company_total"]["remaining"] <= 0:
                continue

        win_start = datetime(
            day.year, day.month, day.day, DEFER_WINDOW_START_HM[0], DEFER_WINDOW_START_HM[1], tzinfo=AST_TZ
        )
        win_end = datetime(
            day.year, day.month, day.day, DEFER_WINDOW_END_HM[0], DEFER_WINDOW_END_HM[1], tzinfo=AST_TZ
        )
        cand = _ceil_to_step_minutes(max(earliest_ast, win_start), DEFER_SLOT_STEP_MINUTES)
        while cand <= win_end:
            min_dist = min(
                (abs((cand - anchor).total_seconds()) / 60.0 for anchor in occupied_anchors_ast),
                default=1440.0,
            )
            blackout_dist, _ = nearest_comparator_blackout_delta(cand)
            if min_dist >= min_spacing_minutes and blackout_dist >= COMPARATOR_BLACKOUT_MINUTES:
                return {
                    "slot_utc": buffer_client.format_utc_iso(cand),
                    "slot_ast": buffer_client.format_ast_iso(cand),
                    "spacing_minutes": round(min_dist, 1),
                    "rolled_to_next_day": day > now_ast.date(),
                }
            cand += timedelta(minutes=DEFER_SLOT_STEP_MINUTES)
    return None


def check_publish_allowed(
    *,
    channel_id: str,
    topic: str,
    url: str = "",
    extra_text: str = "",
    mode: str = "shareNow",
    due_at: str | None = None,
    now_utc: datetime | None = None,
    state_path: Path = Path("state/publish_mutex.json"),
    buffer_posts: list[dict[str, Any]] | None = None,
    client: buffer_client.BufferClient | None = None,
    use_live_buffer: bool = True,
    lane: str | None = None,
    allow_defer: bool | None = None,
    defer_spacing_minutes: float = DEFER_SLOT_MIN_SPACING_MINUTES,
) -> dict[str, Any]:
    """Evaluate all mutex, Smart Lane, anti-cannibalization, auto-defer, and dedupe guards."""
    defer_spacing_minutes = _validate_spacing_minutes(defer_spacing_minutes, "defer_spacing_minutes")

    lane_requested = normalize_lane(lane)
    smart_mode = (lane_requested is not None) or (allow_defer is True)
    effective_allow_defer = (lane_requested is not None) if allow_defer is None else bool(allow_defer)

    now = buffer_client.ensure_utc_datetime(now_utc)
    now_ast = now.astimezone(AST_TZ)

    due_dt: datetime | None = None
    if due_at:
        due_dt = buffer_client.parse_iso_datetime(due_at)

    target_dt = due_dt if (mode == "customScheduled" and due_dt is not None) else now
    target_date_ast = target_dt.astimezone(AST_TZ).date()

    # Resolve effective lane when Smart Mode is active
    resolved_lane: str | None = None
    if smart_mode:
        if lane_requested in (LANE_CYBER_INTEL, LANE_PRODUCT_RELEASE, LANE_NETSEC_COMPARATOR):
            resolved_lane = lane_requested
        else:
            combined_text = f"{topic}\n{extra_text}".strip() if extra_text else topic
            resolved_lane = infer_post_lane(
                combined_text,
                url=url,
                mode=mode,
                timestamp_utc=target_dt,
                is_share_now=(mode == "shareNow"),
            )

    state = load_mutex_state(Path(state_path))
    if buffer_posts is not None:
        posts_data = list(buffer_posts)
    elif use_live_buffer:
        posts_data = _fetch_live_channel_posts(channel_id, client=client)
    else:
        posts_data = []

    records = _merge_channel_records(channel_id, posts_data, state["entries"])

    dup_reasons: list[str] = []
    cap_reasons: list[str] = []
    timing_reasons: list[str] = []
    collision_reasons: list[str] = []

    # Shared shareNow metrics (kept in both Legacy & Smart Lane Mode)
    share_now_records = [
        r for r in records
        if r["is_share_now"] and r["status"] in ("sent", "sending") and r["timestamp_utc"] is not None
    ]
    share_now_today = [
        r for r in share_now_records
        if r["timestamp_utc"].astimezone(AST_TZ).date() == now_ast.date()
        and r["timestamp_utc"] <= now + timedelta(minutes=1)
    ]
    share_now_today_count = len(share_now_today)

    past_share_now = [r for r in share_now_records if r["timestamp_utc"] <= now]
    past_share_now.sort(key=lambda r: r["timestamp_utc"], reverse=True)
    last_share_now_utc = past_share_now[0]["timestamp_utc"] if past_share_now else None

    lane_usage = (
        compute_company_lane_usage(records, target_date_ast)
        if channel_id == COMPANY_CHANNEL_ID
        else None
    )

    # 1. Cross-bucket deduplication (Priority 1 — ALWAYS hard BLOCKED)
    cand_cves = extract_cves(topic, url, extra_text)
    cand_url_set: set[str] = set()
    cand_url = canonicalize_url(url)
    if cand_url:
        cand_url_set.add(cand_url)
    for text_src in (topic, extra_text):
        if text_src:
            cand_url_set.update(extract_urls(text_src))
    cand_tokens = tokenize_topic(topic)
    lookback_cutoff = now - timedelta(hours=DEDUPE_LOOKBACK_HOURS)

    for rec in records:
        rec_status = rec["status"]
        rec_ts = rec["timestamp_utc"]
        if rec_status not in ("scheduled", "draft"):
            if rec_ts is not None and rec_ts < lookback_cutoff:
                continue
        if cand_cves and rec["cves"]:
            overlap_cves = sorted(cand_cves & rec["cves"])
            if overlap_cves:
                dup_reasons.append(
                    f"Duplicate CVE detected ({', '.join(overlap_cves)}) matching "
                    f"post {rec['post_id'] or 'ledger-entry'} ({rec_status})"
                )
                break

    if cand_url_set:
        for rec in records:
            rec_status = rec["status"]
            rec_ts = rec["timestamp_utc"]
            if rec_status not in ("scheduled", "draft"):
                if rec_ts is not None and rec_ts < lookback_cutoff:
                    continue
            overlap_urls = sorted(cand_url_set & rec["urls"])
            if overlap_urls:
                dup_reasons.append(
                    f"Duplicate canonical URL detected ({overlap_urls[0]}) matching "
                    f"post {rec['post_id'] or 'ledger-entry'} ({rec_status})"
                )
                break

    if cand_tokens:
        for rec in records:
            rec_status = rec["status"]
            rec_ts = rec["timestamp_utc"]
            if rec_status not in ("scheduled", "draft"):
                if rec_ts is not None and rec_ts < lookback_cutoff:
                    continue
            candidate_titles = [rec.get("topic") or ""]
            if rec.get("ledger_topic"):
                candidate_titles.append(rec["ledger_topic"])
            matched = False
            for existing_title in candidate_titles:
                existing_tokens = tokenize_topic(existing_title)
                if not existing_tokens:
                    continue
                shared = cand_tokens & existing_tokens
                score = jaccard_similarity(cand_tokens, existing_tokens)
                if score >= JACCARD_BLOCK_THRESHOLD and len(shared) >= JACCARD_MIN_INTERSECTION:
                    dup_reasons.append(
                        f"Duplicate topic similarity (Jaccard={score:.2f}, "
                        f"shared={len(shared)} >= {JACCARD_MIN_INTERSECTION}) matching "
                        f"post {rec['post_id'] or 'ledger-entry'} ({rec_status})"
                    )
                    matched = True
                    break
            if matched:
                break

    # 2. Daily caps (Priority 2 — ALWAYS hard BLOCKED; next-day advisory slot provided)
    if channel_id == COMPANY_CHANNEL_ID:
        if smart_mode and lane_usage is not None:
            if (
                resolved_lane in COMPANY_LANE_DAILY_CAPS
                and lane_usage[resolved_lane]["remaining"] <= 0
            ):
                cap_reasons.append(
                    f"Company lane '{resolved_lane}' daily cap reached "
                    f"({lane_usage[resolved_lane]['used']}/{lane_usage[resolved_lane]['cap']} "
                    f"on {target_date_ast.isoformat()} AST)"
                )
            elif (
                resolved_lane in (LANE_CYBER_INTEL, LANE_PRODUCT_RELEASE, LANE_UNCLASSIFIED)
                and lane_usage["intel_combined"]["remaining"] <= 0
            ):
                cap_reasons.append(
                    f"Company combined intel daily cap reached "
                    f"({lane_usage['intel_combined']['used']}/{lane_usage['intel_combined']['cap']} "
                    f"on {target_date_ast.isoformat()} AST)"
                )
            if lane_usage["company_total"]["remaining"] <= 0:
                cap_reasons.append(
                    f"Company page daily total cap reached "
                    f"({lane_usage['company_total']['used']}/{lane_usage['company_total']['cap']} "
                    f"on {target_date_ast.isoformat()} AST)"
                )
        elif mode == "shareNow":
            if share_now_today_count >= MAX_COMPANY_SHARE_NOW_PER_DAY:
                cap_reasons.append(
                    f"Company shareNow daily cap reached ({share_now_today_count}/"
                    f"{MAX_COMPANY_SHARE_NOW_PER_DAY} on {now_ast.date().isoformat()} AST)"
                )

    # 3. Timing & anti-cannibalization guardrails (Priority 3 — DEFER_TO_SLOT when allow_defer=True)
    if channel_id == COMPANY_CHANNEL_ID and mode == "shareNow":
        if smart_mode:
            spacing_req = LANE_SHARE_NOW_SPACING_MINUTES
            # Check recent sent/sending Company posts (<= now)
            recent_sent_deltas: list[tuple[float, str]] = []
            for rec in records:
                if rec["status"] in ("sent", "sending") and rec["timestamp_utc"] is not None:
                    if rec["timestamp_utc"] <= now:
                        elapsed_m = (now - rec["timestamp_utc"]).total_seconds() / 60.0
                        if elapsed_m < spacing_req:
                            recent_sent_deltas.append(
                                (elapsed_m, rec["post_id"] or "recent-post")
                            )
                elif rec["status"] == "scheduled":
                    due_r = rec.get("due_utc") or rec.get("timestamp_utc")
                    if due_r is not None:
                        delta_m = abs((due_r - now).total_seconds()) / 60.0
                        if delta_m < spacing_req:
                            recent_sent_deltas.append(
                                (delta_m, f"scheduled {due_r.astimezone(AST_TZ).strftime('%H:%M')} AST")
                            )
            if recent_sent_deltas:
                recent_sent_deltas.sort(key=lambda item: item[0])
                closest_m, closest_label = recent_sent_deltas[0]
                timing_reasons.append(
                    f"Company inter-post cooldown active ({closest_m:.1f}m from {closest_label}; "
                    f">= {spacing_req:.0f}m required)"
                )
        else:
            if last_share_now_utc is not None:
                elapsed_min = (now - last_share_now_utc).total_seconds() / 60.0
                if elapsed_min < MIN_SHARE_NOW_SPACING_MINUTES:
                    timing_reasons.append(
                        f"Company shareNow cooldown active ({elapsed_min:.1f}m since last post; "
                        f">= {MIN_SHARE_NOW_SPACING_MINUTES:.0f}m required)"
                    )

        scheduled_company_posts = [
            {
                "status": "scheduled",
                "dueAt": r["due_utc"].isoformat(),
            }
            for r in records
            if r["status"] == "scheduled" and r.get("due_utc") is not None
        ]
        min_blackout_delta, nearest_slot_label = nearest_comparator_blackout_delta(
            now_ast,
            scheduled_company_posts=scheduled_company_posts,
        )
        if min_blackout_delta < COMPARATOR_BLACKOUT_MINUTES:
            timing_reasons.append(
                f"Comparator blackout active ({min_blackout_delta:.1f}m from "
                f"{nearest_slot_label}; >= {COMPARATOR_BLACKOUT_MINUTES:.0f}m required)"
            )

    # 4. Scheduled slot collision guard (mode == "customScheduled" with due_at)
    if mode == "customScheduled" and due_dt is not None:
        for rec in records:
            if rec["status"] != "scheduled":
                continue
            existing_due = rec.get("due_utc") or rec.get("timestamp_utc")
            if existing_due is None:
                continue
            delta_min = abs((existing_due - due_dt).total_seconds()) / 60.0
            if delta_min < SCHEDULED_SLOT_COLLISION_MINUTES:
                collision_reasons.append(
                    f"Scheduled slot collision within {SCHEDULED_SLOT_COLLISION_MINUTES:.0f}m "
                    f"({delta_min:.1f}m from post {rec['post_id'] or 'scheduled'})"
                )
                break

    # Resolve strict precedence: Duplicate -> Daily Cap -> Timing/Collision -> Clean Window
    reasons = dup_reasons + cap_reasons + timing_reasons + collision_reasons

    allowed = False
    deferred = False
    status_label = "ALLOWED"
    action_label = "PUBLISH_NOW" if mode == "shareNow" else "ALLOW_SCHEDULED"
    block_category: str | None = None
    recommended_mode: str | None = None
    recommended_slot_utc: str | None = None
    recommended_slot_ast: str | None = None
    spacing_minutes: float | None = None

    if dup_reasons:
        # Priority 1: Duplicate -> ALWAYS hard BLOCKED (never defer)
        allowed = False
        deferred = False
        status_label = "BLOCKED"
        action_label = "BLOCKED"
        block_category = "DUPLICATE"
        summary = f"BLOCKED: {'; '.join(reasons)}"
    elif cap_reasons:
        # Priority 2: Daily Cap -> Hard BLOCKED + advisory next-day open slot
        allowed = False
        deferred = False
        status_label = "BLOCKED"
        action_label = "BLOCKED"
        block_category = "DAILY_CAP"
        if channel_id == COMPANY_CHANNEL_ID:
            next_day = target_date_ast + timedelta(days=1)
            next_day_start_ast = datetime(
                next_day.year, next_day.month, next_day.day, 0, 0, tzinfo=AST_TZ
            )
            advisory_slot = find_next_open_company_slot(
                now_utc=now,
                records=records,
                lane=resolved_lane,
                min_spacing_minutes=defer_spacing_minutes,
                start_after_utc=next_day_start_ast.astimezone(UTC_TZ),
                respect_lane_cap=True,
            )
            if advisory_slot is not None:
                recommended_mode = "customScheduled"
                recommended_slot_utc = advisory_slot["slot_utc"]
                recommended_slot_ast = advisory_slot["slot_ast"]
                spacing_minutes = advisory_slot["spacing_minutes"]
        summary = f"BLOCKED: {'; '.join(reasons)}"
    elif timing_reasons or collision_reasons:
        # Priority 3: Timing / Slot Collision -> DEFER_TO_SLOT if allow_defer=True else BLOCKED
        block_category = (
            "SLOT_COLLISION" if (collision_reasons and not timing_reasons) else "TIMING_CONFLICT"
        )
        if effective_allow_defer and channel_id == COMPANY_CHANNEL_ID:
            start_after = due_dt if (mode == "customScheduled" and due_dt is not None) else None
            slot = find_next_open_company_slot(
                now_utc=now,
                records=records,
                lane=resolved_lane,
                min_spacing_minutes=defer_spacing_minutes,
                start_after_utc=start_after,
                respect_lane_cap=True,
            )
            if slot is not None:
                allowed = False
                deferred = True
                status_label = "DEFER_TO_SLOT"
                action_label = "DEFER_TO_SLOT"
                recommended_mode = "customScheduled"
                recommended_slot_utc = slot["slot_utc"]
                recommended_slot_ast = slot["slot_ast"]
                spacing_minutes = slot["spacing_minutes"]
                summary = f"DEFER_TO_SLOT ({recommended_slot_ast}): {'; '.join(reasons)}"
            else:
                # Fail closed if no clean slot within 7 days
                allowed = False
                deferred = False
                status_label = "BLOCKED"
                action_label = "BLOCKED"
                reasons.append(
                    f"No open Company slot found within {DEFER_MAX_DAYS_AHEAD} days"
                )
                summary = f"BLOCKED: {'; '.join(reasons)}"
        else:
            allowed = False
            deferred = False
            status_label = "BLOCKED"
            action_label = "BLOCKED"
            summary = f"BLOCKED: {'; '.join(reasons)}"
    else:
        # Priority 4: Clean window
        allowed = True
        deferred = False
        status_label = "ALLOWED"
        action_label = "PUBLISH_NOW" if mode == "shareNow" else "ALLOW_SCHEDULED"
        summary = "ALLOWED"

    return {
        "allowed": allowed,
        "deferred": deferred,
        "status": status_label,
        "action": action_label,
        "block_category": block_category,
        "summary": summary,
        "reasons": reasons,
        "channel_id": channel_id,
        "mode": mode,
        "lane": resolved_lane,
        "lane_requested": lane_requested,
        "allow_defer": effective_allow_defer,
        "recommended_mode": recommended_mode,
        "recommended_slot_utc": recommended_slot_utc,
        "recommended_slot_ast": recommended_slot_ast,
        "spacing_minutes": spacing_minutes,
        "checked_utc": buffer_client.format_utc_iso(now),
        "checked_ast": buffer_client.format_ast_iso(now),
        "share_now_today_count": share_now_today_count,
        "last_share_now_utc": (
            buffer_client.format_utc_iso(last_share_now_utc) if last_share_now_utc else None
        ),
        "checked_records_count": len(records),
        "lane_usage": lane_usage,
    }


def record_publish(
    *,
    channel_id: str,
    topic: str,
    url: str,
    post_id: str,
    mode: str = "shareNow",
    published_at_utc: datetime | None = None,
    state_path: Path = Path("state/publish_mutex.json"),
    extra_text: str = "",
    lane: str | None = None,
) -> dict[str, Any]:
    """Atomically record a published/scheduled post into `state/publish_mutex.json`."""
    now = buffer_client.ensure_utc_datetime(published_at_utc)
    path = Path(state_path)
    state = load_mutex_state(path)

    norm_lane = normalize_lane(lane)
    stored_lane: str | None = None
    if norm_lane == LANE_AUTO:
        combined_text = f"{topic}\n{extra_text}".strip() if extra_text else topic
        stored_lane = infer_post_lane(
            combined_text,
            url=url,
            mode=mode,
            timestamp_utc=now,
            is_share_now=(mode == "shareNow"),
        )
    elif norm_lane is not None:
        stored_lane = norm_lane

    canon_url = canonicalize_url(url)
    all_urls: set[str] = set()
    if canon_url:
        all_urls.add(canon_url)
    for text_src in (topic, extra_text):
        if text_src:
            all_urls.update(extract_urls(text_src))
    cves = sorted(extract_cves(topic, url, extra_text))
    entry: dict[str, Any] = {
        "post_id": post_id.strip(),
        "channel_id": channel_id.strip(),
        "mode": mode,
        "lane": stored_lane,
        "topic": topic.strip(),
        "url": canon_url,
        "urls": sorted(all_urls),
        "cves": cves,
        "published_at_utc": buffer_client.format_utc_iso(now),
        "published_at_ast": buffer_client.format_ast_iso(now),
        "recorded_utc": buffer_client.format_utc_iso(datetime.now(UTC_TZ)),
    }

    retention_cutoff = now - timedelta(days=STATE_RETENTION_DAYS)
    kept: list[dict[str, Any]] = []
    replaced = False
    for existing in state["entries"]:
        ex_ts = (
            buffer_client.parse_iso_datetime(existing.get("published_at_utc"))
            or buffer_client.parse_iso_datetime(existing.get("recorded_utc"))
        )
        if ex_ts is not None and ex_ts < retention_cutoff:
            continue
        if existing.get("post_id") == entry["post_id"] and entry["post_id"]:
            kept.append(entry)
            replaced = True
        else:
            kept.append(existing)
    if not replaced:
        kept.append(entry)

    state["version"] = 1
    state["updated_utc"] = buffer_client.format_utc_iso(datetime.now(UTC_TZ))
    state["entries"] = kept
    save_mutex_state(state, path)
    return {
        "ok": True,
        "recorded": entry,
        "total_entries": len(kept),
        "state_path": str(path),
    }


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="publish_mutex",
        description="Cross-Agent Publish Mutex, Smart Lane Orchestration & Auto-Slot Fallback (F3 + F19).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check_p = sub.add_parser("check", help="Check whether a candidate post is allowed or should defer.")
    check_p.add_argument("--channel", required=True, help="Target Buffer channel ID.")
    check_p.add_argument("--topic", required=True, help="Candidate headline or topic summary.")
    check_p.add_argument("--url", default="", help="Primary source URL for deduplication.")
    check_p.add_argument(
        "--extra-text",
        default="",
        help="Optional full post body text for CVE/URL deduplication and lane inference.",
    )
    check_p.add_argument(
        "--mode",
        default="shareNow",
        choices=("shareNow", "customScheduled", "addToQueue", "shareNext"),
        help="Buffer publish mode (default: shareNow).",
    )
    check_p.add_argument(
        "--lane",
        default=None,
        choices=VALID_LANES,
        help="Smart Company Page lane (enables dedicated daily quotas and DEFER_TO_SLOT fallback).",
    )
    defer_group = check_p.add_mutually_exclusive_group()
    defer_group.add_argument(
        "--allow-defer",
        action="store_true",
        default=False,
        help="Enable DEFER_TO_SLOT auto-slot fallback on timing conflicts (exit 3).",
    )
    defer_group.add_argument(
        "--no-defer",
        action="store_true",
        default=False,
        help="Force hard BLOCKED (exit 2) on timing conflicts even when --lane is set.",
    )
    check_p.add_argument(
        "--defer-spacing-min",
        type=float,
        default=DEFER_SLOT_MIN_SPACING_MINUTES,
        help=f"Minimum spacing in minutes for auto-deferred slots (default: {DEFER_SLOT_MIN_SPACING_MINUTES:.1f}, >= 90).",
    )
    check_p.add_argument("--due-at", default=None, help="Scheduled dueAt ISO timestamp.")
    check_p.add_argument("--now-utc", default=None, help="Override current UTC ISO timestamp.")
    check_p.add_argument(
        "--state",
        "--state-file",
        dest="state",
        default="state/publish_mutex.json",
        help="Path to publish_mutex.json ledger.",
    )
    check_p.add_argument(
        "--no-live-buffer",
        action="store_true",
        help="Evaluate only against local publish_mutex.json without querying Buffer.",
    )

    rec_p = sub.add_parser("record", help="Record a published or scheduled post in the mutex ledger.")
    rec_p.add_argument("--channel", required=True, help="Target Buffer channel ID.")
    rec_p.add_argument("--topic", required=True, help="Published headline or topic summary.")
    rec_p.add_argument("--url", default="", help="Primary source URL.")
    rec_p.add_argument("--post-id", required=True, help="Buffer post ID.")
    rec_p.add_argument(
        "--mode",
        default="shareNow",
        choices=("shareNow", "customScheduled", "addToQueue", "shareNext"),
    )
    rec_p.add_argument(
        "--lane",
        default=None,
        choices=VALID_LANES,
        help="Smart Company Page lane to persist in publish_mutex.json.",
    )
    rec_p.add_argument("--published-at-utc", default=None, help="Publish UTC ISO timestamp.")
    rec_p.add_argument(
        "--due-at",
        default=None,
        help="Scheduled dueAt ISO timestamp (alias for --published-at-utc on customScheduled posts).",
    )
    rec_p.add_argument(
        "--state",
        "--state-file",
        dest="state",
        default="state/publish_mutex.json",
        help="Path to publish_mutex.json ledger.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            now_dt: datetime | None = None
            if args.now_utc:
                now_dt = buffer_client.parse_iso_datetime(args.now_utc)
                if now_dt is None:
                    raise ValueError(f"Invalid --now-utc ISO timestamp: {args.now_utc!r}")
            if args.due_at and buffer_client.parse_iso_datetime(args.due_at) is None:
                raise ValueError(f"Invalid --due-at ISO timestamp: {args.due_at!r}")
            allow_defer_flag: bool | None
            if args.no_defer:
                allow_defer_flag = False
            elif args.allow_defer:
                allow_defer_flag = True
            else:
                allow_defer_flag = None
            result = check_publish_allowed(
                channel_id=args.channel,
                topic=args.topic,
                url=args.url,
                extra_text=args.extra_text,
                mode=args.mode,
                due_at=args.due_at,
                now_utc=now_dt,
                state_path=Path(args.state),
                use_live_buffer=not args.no_live_buffer,
                lane=args.lane,
                allow_defer=allow_defer_flag,
                defer_spacing_minutes=args.defer_spacing_min,
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            if result["status"] == "ALLOWED":
                return EXIT_ALLOWED
            if result["status"] == "DEFER_TO_SLOT":
                return EXIT_DEFER_TO_SLOT
            return EXIT_BLOCKED

        if args.command == "record":
            pub_dt: datetime | None = None
            raw_ts = args.published_at_utc or args.due_at
            if raw_ts:
                pub_dt = buffer_client.parse_iso_datetime(raw_ts)
                if pub_dt is None:
                    flag_name = "--published-at-utc" if args.published_at_utc else "--due-at"
                    raise ValueError(f"Invalid {flag_name} ISO timestamp: {raw_ts!r}")
            result = record_publish(
                channel_id=args.channel,
                topic=args.topic,
                url=args.url,
                post_id=args.post_id,
                mode=args.mode,
                published_at_utc=pub_dt,
                state_path=Path(args.state),
                lane=args.lane,
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return EXIT_ALLOWED

        parser.error(f"Unknown command: {args.command}")
        return EXIT_BLOCKED
    except (buffer_client.BufferAPIError, ValueError) as exc:
        print(
            json.dumps(
                {"ok": False, "error": buffer_client.sanitize_secret_text(str(exc))},
                indent=2,
            ),
            file=sys.stderr,
        )
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
