#!/usr/bin/env python3
"""
VTT Unified Cross-Channel Master Publish Ledger (Rule 21)
=========================================================
Single source-of-truth deduplication & schedule-spacing ledger shared by ALL
Vinay Upadhyay Personal Profile (6a244779c687a22dd469cdc4) and
Vinay's Take on Tech Company Page (6adddd022f1f5ed648c718d5) publishing agents.

Hard Fail-Closed Guarantees BEFORE ANY Buffer createPost:
  1. Exact Text SHA-256 Duplicate Block (across BOTH channels)
  2. Canonical URL Duplicate Block (within 30d across BOTH channels)
  3. CVE ID Duplicate Block (30d same-channel / 14d cross-channel)
  4. Normalized Headline & Topic Jaccard Similarity Block (>= 0.52 overlap)
  5. Schedule Spacing Guard (Rule 20):
       - Same channel: >= 150 minutes between scheduled posts
       - Cross-channel (Personal <-> Company): >= 90 minutes between scheduled posts
  6. Atomic file locking (fcntl.flock) + live Buffer sync so concurrent agents
     cannot race or corrupt the ledger.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse, urlunparse

AST = timezone(timedelta(hours=3))
BUFFER_GRAPHQL_URL = "https://api.buffer.com"
DEFAULT_ORG_ID = "6a24471ec35a1b9f38b08a7a"

CHANNELS = {
    "6a244779c687a22dd469cdc4": "PERSONAL",
    "6adddd022f1f5ed648c718d5": "COMPANY",
}

DEFAULT_LEDGER_PATH = Path(
    os.environ.get(
        "VTT_MASTER_LEDGER_PATH",
        "/home/antigravity/vtt-command-center/state/vtt_master_ledger.json",
    )
)

CVE_RE = re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)
WORD_RE = re.compile(r"[a-z0-9]{3,}")

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "are",
    "was", "were", "have", "has", "had", "not", "but", "all", "can", "will",
    "into", "over", "under", "about", "what", "why", "how", "when", "where",
    "who", "which", "their", "them", "they", "our", "out", "new", "now", "more",
    "most", "just", "only", "than", "then", "also", "been", "being", "its",
    "one", "two", "three", "four", "five", "below", "here", "today", "every",
    "enterprise", "architecture", "security", "network", "cloud", "tech",
    "vinay", "vinays", "take", "qatar", "gcc", "leaders", "teams", "team",
    "comment", "share", "read", "source", "primary", "official", "available",
    "general", "availability", "release", "update", "post", "posts", "slide",
    "slides", "pdf", "day", "days", "week", "year", "2025", "2026", "2027",
}

SAME_CHANNEL_MIN_GAP_MIN = 150
CROSS_CHANNEL_MIN_GAP_MIN = 90
TOPIC_JACCARD_THRESHOLD = 0.52


class MasterLedgerCollisionError(RuntimeError):
    """Raised fail-closed whenever a duplicate or slot collision is detected."""

    def __init__(self, reason: str, code: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(f"[MASTER_LEDGER_BLOCKED:{code}] {reason}")
        self.code = code
        self.reason = reason
        self.details = details or {}


def canonicalize_url(url: str) -> str:
    raw = (url or "").strip().rstrip(".,;:")
    if not raw:
        return ""
    try:
        p = urlparse(raw)
        scheme = (p.scheme or "https").lower()
        netloc = p.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        path = re.sub(r"/+", "/", p.path).rstrip("/")
        # Drop tracking query params (utm_*, ref, fbclid)
        q_parts = [
            kv for kv in p.query.split("&")
            if kv and not kv.lower().startswith(("utm_", "ref=", "fbclid=", "gclid="))
        ]
        query = "&".join(sorted(q_parts))
        return urlunparse((scheme, netloc, path, "", query, ""))
    except Exception:
        return raw.lower()


GENERIC_HUB_SUBSTRINGS = (
    "linkedin.com",
    "opengroup.org/togaf",
    "learningnetwork.cisco.com/s/ccde",
    "cisa.gov/known-exploited-vulnerabilities-catalog",
    "nist.gov/cyberframework",
    "isaca.org/resources/cobit",
    "isaca.org/credentialing/cism",
)


def is_specific_article_url(canonical_url: str) -> bool:
    if not canonical_url:
        return False
    low = canonical_url.lower()
    if any(sub in low for sub in GENERIC_HUB_SUBSTRINGS):
        return False
    p = urlparse(low)
    # Require at least 2 path segments or a query string so generic homepages/section hubs aren't false positives
    segs = [s for s in p.path.split("/") if s]
    return len(segs) >= 2 or bool(p.query)


def extract_urls(text: str, extra_urls: Optional[Iterable[str]] = None) -> List[str]:
    found = set()
    for u in URL_RE.findall(text or ""):
        c = canonicalize_url(u)
        if is_specific_article_url(c):
            found.add(c)
    for u in extra_urls or []:
        c = canonicalize_url(u)
        if is_specific_article_url(c):
            found.add(c)
    return sorted(found)


def extract_cves(text: str, extra_cves: Optional[Iterable[str]] = None) -> List[str]:
    found = {m.upper() for m in CVE_RE.findall(text or "")}
    for c in extra_cves or []:
        if c:
            found.add(c.strip().upper())
    return sorted(found)


def first_line(text: str) -> str:
    for line in (text or "").splitlines():
        s = line.strip()
        if s:
            return s[:160]
    return ""


def normalize_title(text: str) -> str:
    line = first_line(text).lower()
    line = re.sub(r"https?://\S+", "", line)
    line = re.sub(r"[^a-z0-9\s]", " ", line)
    return re.sub(r"\s+", " ", line).strip()


def text_sha256(text: str) -> str:
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def extract_keywords(text: str) -> List[str]:
    # Focus on first 3 non-empty lines (hook + topic core) for crisp topic identity
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()][:3]
    core = " ".join(lines).lower()
    core = re.sub(r"https?://\S+", " ", core)
    tokens = {
        w for w in WORD_RE.findall(core)
        if w not in STOPWORDS and not w.isdigit()
    }
    return sorted(tokens)


def parse_dt_utc(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def fmt_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_ast(dt: datetime) -> str:
    return dt.astimezone(AST).strftime("%Y-%m-%d %I:%M %p AST")


@contextmanager
def _locked_ledger(ledger_path: Path = DEFAULT_LEDGER_PATH):
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = ledger_path.with_suffix(".lock")
    with open(lock_path, "a+", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            yield ledger_path
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def _load_raw(ledger_path: Path) -> Dict[str, Any]:
    if not ledger_path.exists():
        return {
            "version": 2,
            "rule": "Rule 21 — Unified Cross-Channel Master Publish Ledger",
            "updated_utc": fmt_utc(datetime.now(timezone.utc)),
            "last_buffer_sync_utc": None,
            "entries": {},
        }
    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
        if isinstance(data.get("entries"), list):
            # Upgrade legacy list format cleanly
            data["entries"] = {e["post_id"]: e for e in data["entries"] if e.get("post_id")}
        data.setdefault("entries", {})
        return data
    except Exception:
        return {
            "version": 2,
            "rule": "Rule 21 — Unified Cross-Channel Master Publish Ledger",
            "updated_utc": fmt_utc(datetime.now(timezone.utc)),
            "last_buffer_sync_utc": None,
            "entries": {},
        }


def _save_raw(ledger_path: Path, data: Dict[str, Any]) -> None:
    data["updated_utc"] = fmt_utc(datetime.now(timezone.utc))
    tmp = ledger_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ledger_path)


def _buffer_graphql(query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
    api_key = os.environ.get("BUFFER_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("BUFFER_API_KEY is not set in environment.")
    req = urllib.request.Request(
        BUFFER_GRAPHQL_URL,
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def extract_title_keywords(text: str) -> List[str]:
    line = first_line(text).lower()
    line = re.sub(r"https?://\S+", " ", line)
    return sorted({
        w for w in WORD_RE.findall(line)
        if w not in STOPWORDS and not w.isdigit()
    })


def _make_entry(
    post_id: str,
    channel_id: str,
    text: str,
    due_at_utc: str,
    status: str,
    agent: str,
    urls: Optional[Iterable[str]] = None,
    cves: Optional[Iterable[str]] = None,
    media_type: str = "",
    first_comment: str = "",
) -> Dict[str, Any]:
    dt = parse_dt_utc(due_at_utc) or datetime.now(timezone.utc)
    combined_for_refs = f"{text or ''}\n{first_comment or ''}"
    return {
        "post_id": post_id,
        "channel_id": channel_id,
        "channel": CHANNELS.get(channel_id, channel_id),
        "status": status,
        "due_at_utc": fmt_utc(dt),
        "due_at_ast": fmt_ast(dt),
        "agent": agent,
        "title": first_line(text),
        "normalized_title": normalize_title(text),
        "title_keywords": extract_title_keywords(text),
        "text_sha256": text_sha256(text),
        "keywords": extract_keywords(text),
        "cves": extract_cves(combined_for_refs, cves),
        "urls": extract_urls(combined_for_refs, urls),
        "media_type": media_type,
        "recorded_utc": fmt_utc(datetime.now(timezone.utc)),
    }


def sync_from_buffer(
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    org_id: str = DEFAULT_ORG_ID,
    sent_limit: int = 80,
) -> Dict[str, Any]:
    """Hydrate & reconcile the master ledger against live Buffer scheduled + sent posts across BOTH channels."""
    query = """
    query($orgId: OrganizationId!, $chId: ChannelId!, $statuses: [PostStatus!], $first: Int!) {
      posts(first: $first, input: {
        organizationId: $orgId,
        filter: { channelIds: [$chId], status: $statuses }
      }) {
        edges {
          node {
            id
            status
            dueAt
            sentAt
            text
            assets { type mimeType }
            metadata {
              ... on LinkedInPostMetadata {
                firstComment
              }
            }
          }
        }
      }
    }
    """
    live_scheduled_ids = set()
    fetched_entries: Dict[str, Dict[str, Any]] = {}

    for ch_id in CHANNELS:
        for status_group, limit in ((["scheduled"], 50), (["sent"], sent_limit)):
            resp = _buffer_graphql(
                query,
                {"orgId": org_id, "chId": ch_id, "statuses": status_group, "first": limit},
            )
            edges = (((resp.get("data") or {}).get("posts") or {}).get("edges")) or []
            for edge in edges:
                n = edge["node"]
                pid = n["id"]
                st = n["status"]
                if st == "scheduled":
                    live_scheduled_ids.add(pid)
                ts = n.get("dueAt") or n.get("sentAt") or fmt_utc(datetime.now(timezone.utc))
                assets = n.get("assets") or []
                mtype = assets[0].get("mimeType") or assets[0].get("type") if assets else "text"
                fc = (n.get("metadata") or {}).get("firstComment") or ""
                fetched_entries[pid] = _make_entry(
                    post_id=pid,
                    channel_id=ch_id,
                    text=n.get("text") or "",
                    due_at_utc=ts,
                    status=st,
                    agent="buffer_sync",
                    media_type=mtype,
                    first_comment=fc,
                )

    with _locked_ledger(ledger_path) as lp:
        data = _load_raw(lp)
        entries = data["entries"]

        # Reconcile previously scheduled posts that were deleted or rescheduled in Buffer
        removed_stale = 0
        for pid in list(entries.keys()):
            if entries[pid].get("status") == "scheduled" and pid not in live_scheduled_ids:
                if pid in fetched_entries:
                    entries[pid]["status"] = fetched_entries[pid]["status"]
                else:
                    del entries[pid]
                    removed_stale += 1

        # Merge live entries while preserving original agent attribution, URLs, and CVEs if already logged
        for pid, entry in fetched_entries.items():
            prev = entries.get(pid)
            if prev:
                if prev.get("agent") and prev["agent"] != "buffer_sync":
                    entry["agent"] = prev["agent"]
                if prev.get("urls"):
                    entry["urls"] = sorted(set(entry.get("urls") or []) | set(prev["urls"]))
                if prev.get("cves"):
                    entry["cves"] = sorted(set(entry.get("cves") or []) | set(prev["cves"]))
            entries[pid] = entry

        # Backfill URLs/CVEs/agent from legacy publish_mutex.json if present
        legacy_mutex = ledger_path.parent / "publish_mutex.json"
        if legacy_mutex.exists():
            try:
                lm = json.loads(legacy_mutex.read_text(encoding="utf-8"))
                for le in lm.get("entries") or []:
                    lpid = le.get("post_id")
                    if lpid and lpid in entries:
                        extra_u = extract_urls("", ([le.get("url")] if le.get("url") else []) + (le.get("urls") or []))
                        if extra_u:
                            entries[lpid]["urls"] = sorted(set(entries[lpid].get("urls") or []) | set(extra_u))
                        if le.get("cves"):
                            entries[lpid]["cves"] = sorted(set(entries[lpid].get("cves") or []) | {c.upper() for c in le["cves"]})
                        if le.get("lane") and entries[lpid].get("agent") == "buffer_sync":
                            entries[lpid]["agent"] = le["lane"]
            except Exception:
                pass

        data["last_buffer_sync_utc"] = fmt_utc(datetime.now(timezone.utc))
        _save_raw(lp, data)

    return {
        "total_entries": len(entries),
        "live_scheduled": len(live_scheduled_ids),
        "live_fetched": len(fetched_entries),
        "stale_scheduled_pruned": removed_stale,
        "ledger_path": str(ledger_path),
    }


def _jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


def _overlap_coeff(a: Iterable[str], b: Iterable[str]) -> Tuple[int, float]:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0, 0.0
    inter = len(sa & sb)
    return inter, inter / float(min(len(sa), len(sb)))


def enforce_master_ledger(
    channel_id: str,
    text: str,
    due_at_utc: Optional[str] = None,
    agent: str = "unknown_agent",
    urls: Optional[Iterable[str]] = None,
    cves: Optional[Iterable[str]] = None,
    first_comment: str = "",
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    sync_live: bool = True,
    allow_cross_channel_repost: bool = False,
    ignore_post_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Fail-closed gate run BEFORE ANY Buffer upload or createPost.
    Raises MasterLedgerCollisionError if ANY duplicate or schedule collision is found.
    """
    if sync_live and os.environ.get("BUFFER_API_KEY") and not os.environ.get("VTT_LEDGER_SKIP_SYNC"):
        try:
            sync_from_buffer(ledger_path=ledger_path)
        except Exception as exc:
            # Never silently skip local ledger check; warn on network issue & enforce local ledger
            print(f"[master_ledger] WARNING: live sync skipped ({exc}); enforcing local ledger.", file=sys.stderr)

    combined_refs = f"{text or ''}\n{first_comment or ''}"
    cand_sha = text_sha256(text)
    cand_norm_title = normalize_title(text)
    cand_title_kw = extract_title_keywords(text)
    cand_kw = extract_keywords(text)
    cand_urls = set(extract_urls(combined_refs, urls))
    cand_cves = set(extract_cves(combined_refs, cves))
    cand_dt = parse_dt_utc(due_at_utc) or datetime.now(timezone.utc)
    now_utc = datetime.now(timezone.utc)

    with _locked_ledger(ledger_path) as lp:
        data = _load_raw(lp)
        entries = data["entries"]

        for pid, e in entries.items():
            if ignore_post_id and pid == ignore_post_id:
                continue

            same_ch = e.get("channel_id") == channel_id
            e_dt = parse_dt_utc(e.get("due_at_utc"))
            age_days = abs((now_utc - e_dt).total_seconds()) / 86400.0 if e_dt else 0.0

            # 1. Exact Text SHA-256 Duplicate (always blocked across BOTH channels)
            if cand_sha and e.get("text_sha256") == cand_sha:
                raise MasterLedgerCollisionError(
                    f"Exact text duplicate of {e.get('channel')} post {pid} ({e.get('due_at_ast')})",
                    code="EXACT_TEXT_DUPLICATE",
                    details={"matched_post_id": pid, "channel": e.get("channel"), "due_at_ast": e.get("due_at_ast")},
                )

            # 2. Canonical URL Duplicate (30 days across BOTH channels unless cross-channel repost)
            if cand_urls and age_days <= 30.0:
                overlap_urls = cand_urls & set(e.get("urls") or [])
                if overlap_urls and (same_ch or not allow_cross_channel_repost):
                    raise MasterLedgerCollisionError(
                        f"Duplicate primary URL {sorted(overlap_urls)[0]} already used by {e.get('channel')} post {pid} ({e.get('due_at_ast')})",
                        code="DUPLICATE_URL",
                        details={"matched_post_id": pid, "urls": sorted(overlap_urls), "channel": e.get("channel")},
                    )

            # 3. CVE Duplicate (30d same-channel / 14d cross-channel)
            if cand_cves:
                overlap_cves = cand_cves & set(e.get("cves") or [])
                window = 30.0 if same_ch else 14.0
                if overlap_cves and age_days <= window and (same_ch or not allow_cross_channel_repost):
                    raise MasterLedgerCollisionError(
                        f"Duplicate CVE {sorted(overlap_cves)} already covered by {e.get('channel')} post {pid} ({e.get('due_at_ast')})",
                        code="DUPLICATE_CVE",
                        details={"matched_post_id": pid, "cves": sorted(overlap_cves), "channel": e.get("channel")},
                    )

            # 4. Normalized Title / Semantic Topic Jaccard + Headline Overlap Duplicate
            topic_window = 30.0 if same_ch else 14.0
            if age_days <= topic_window and (same_ch or not allow_cross_channel_repost):
                if cand_norm_title and len(cand_norm_title) >= 24 and cand_norm_title == e.get("normalized_title"):
                    raise MasterLedgerCollisionError(
                        f"Identical headline already used by {e.get('channel')} post {pid} ({e.get('due_at_ast')})",
                        code="DUPLICATE_HEADLINE",
                        details={"matched_post_id": pid, "title": e.get("title")},
                    )
                sim = _jaccard(cand_kw, e.get("keywords") or [])
                e_tkw = e.get("title_keywords") or extract_title_keywords(e.get("title") or "")
                shared_t, ov_t = _overlap_coeff(cand_title_kw, e_tkw)
                if (len(cand_kw) >= 4 and sim >= TOPIC_JACCARD_THRESHOLD) or (shared_t >= 4 and ov_t >= 0.72):
                    raise MasterLedgerCollisionError(
                        f"Topic overlap (jaccard={sim:.2f}, headline_overlap={ov_t:.2f}) with {e.get('channel')} post {pid} '{e.get('title', '')[:60]}' ({e.get('due_at_ast')})",
                        code="SEMANTIC_TOPIC_DUPLICATE",
                        details={"matched_post_id": pid, "jaccard": round(sim, 3), "headline_overlap": round(ov_t, 3), "matched_title": e.get("title")},
                    )

            # 5. Rule 20 Schedule Spacing Check (against all scheduled posts across BOTH channels)
            if e.get("status") == "scheduled" and e_dt is not None and due_at_utc:
                gap_min = abs((cand_dt - e_dt).total_seconds()) / 60.0
                min_required = SAME_CHANNEL_MIN_GAP_MIN if same_ch else CROSS_CHANNEL_MIN_GAP_MIN
                if gap_min < min_required:
                    kind = "SAME_CHANNEL_SLOT_COLLISION" if same_ch else "CROSS_CHANNEL_SLOT_COLLISION"
                    raise MasterLedgerCollisionError(
                        f"Slot {fmt_ast(cand_dt)} is only {gap_min:.0f}m from {e.get('channel')} post {pid} ({e.get('due_at_ast')}); minimum required is {min_required}m (Rule 20).",
                        code=kind,
                        details={
                            "matched_post_id": pid,
                            "gap_minutes": round(gap_min, 1),
                            "min_required_minutes": min_required,
                            "matched_channel": e.get("channel"),
                            "matched_due_at_ast": e.get("due_at_ast"),
                        },
                    )

    return {
        "verdict": "PASS",
        "channel": CHANNELS.get(channel_id, channel_id),
        "checked_entries": len(entries),
        "due_at_ast": fmt_ast(cand_dt),
        "agent": agent,
    }


def record_master_ledger(
    post_id: str,
    channel_id: str,
    text: str,
    due_at_utc: Optional[str],
    agent: str,
    status: str = "scheduled",
    urls: Optional[Iterable[str]] = None,
    cves: Optional[Iterable[str]] = None,
    media_type: str = "",
    first_comment: str = "",
    ledger_path: Path = DEFAULT_LEDGER_PATH,
) -> Dict[str, Any]:
    """Atomically record a newly published/scheduled Buffer post into the unified Master Ledger."""
    entry = _make_entry(
        post_id=post_id,
        channel_id=channel_id,
        text=text,
        due_at_utc=due_at_utc or fmt_utc(datetime.now(timezone.utc)),
        status=status,
        agent=agent,
        urls=urls,
        cves=cves,
        media_type=media_type,
        first_comment=first_comment,
    )
    with _locked_ledger(ledger_path) as lp:
        data = _load_raw(lp)
        data["entries"][post_id] = entry
        _save_raw(lp, data)
    return entry


def audit_ledger(ledger_path: Path = DEFAULT_LEDGER_PATH) -> Dict[str, Any]:
    """Audit all active scheduled posts for duplicates and <90m cross-channel / <150m same-channel collisions."""
    with _locked_ledger(ledger_path) as lp:
        data = _load_raw(lp)
    entries = list(data["entries"].values())
    scheduled = [e for e in entries if e.get("status") == "scheduled"]
    scheduled.sort(key=lambda e: e.get("due_at_utc") or "")

    collisions = []
    duplicates = []

    for i in range(len(scheduled)):
        a = scheduled[i]
        dt_a = parse_dt_utc(a.get("due_at_utc"))
        for j in range(i + 1, len(scheduled)):
            b = scheduled[j]
            dt_b = parse_dt_utc(b.get("due_at_utc"))
            same_ch = a.get("channel_id") == b.get("channel_id")
            if dt_a and dt_b:
                gap = abs((dt_b - dt_a).total_seconds()) / 60.0
                req = SAME_CHANNEL_MIN_GAP_MIN if same_ch else CROSS_CHANNEL_MIN_GAP_MIN
                if gap < req:
                    collisions.append({
                        "a": f"{a['channel']} {a['due_at_ast']} ({a['post_id']})",
                        "b": f"{b['channel']} {b['due_at_ast']} ({b['post_id']})",
                        "gap_min": round(gap, 1),
                        "required_min": req,
                    })
            if a.get("text_sha256") == b.get("text_sha256"):
                duplicates.append({"type": "EXACT_TEXT", "a": a["post_id"], "b": b["post_id"]})
            u_ov = set(a.get("urls") or []) & set(b.get("urls") or [])
            if u_ov:
                duplicates.append({"type": "URL", "urls": sorted(u_ov), "a": a["post_id"], "b": b["post_id"]})
            c_ov = set(a.get("cves") or []) & set(b.get("cves") or [])
            if c_ov:
                duplicates.append({"type": "CVE", "cves": sorted(c_ov), "a": a["post_id"], "b": b["post_id"]})
            sim = _jaccard(a.get("keywords") or [], b.get("keywords") or [])
            if sim >= TOPIC_JACCARD_THRESHOLD:
                duplicates.append({"type": "TOPIC", "jaccard": round(sim, 3), "a": a["post_id"], "b": b["post_id"]})

    return {
        "total_ledger_entries": len(entries),
        "scheduled_personal": sum(1 for e in scheduled if e.get("channel") == "PERSONAL"),
        "scheduled_company": sum(1 for e in scheduled if e.get("channel") == "COMPANY"),
        "sent_tracked": sum(1 for e in entries if e.get("status") == "sent"),
        "active_duplicates": duplicates,
        "active_slot_collisions": collisions,
        "status": "PASS" if (not duplicates and not collisions) else "FAIL",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="VTT Unified Cross-Channel Master Publish Ledger (Rule 21)")
    ap.add_argument("--sync", action="store_true", help="Sync live Buffer scheduled + sent posts across BOTH channels")
    ap.add_argument("--audit", action="store_true", help="Audit ledger for duplicates & Rule 20 slot collisions")
    ap.add_argument("--check", action="store_true", help="Run fail-closed duplicate + spacing check on proposed post")
    ap.add_argument("--channel-id", help="Buffer channel ID for --check")
    ap.add_argument("--text", help="Post text (or @path/to/file.txt) for --check")
    ap.add_argument("--due-at", help="Proposed UTC ISO timestamp (e.g. 2026-12-13T07:30:00Z)")
    ap.add_argument("--agent", default="cli_check", help="Agent name")
    ap.add_argument("--no-sync", action="store_true", help="Skip live Buffer sync during --check")
    args = ap.parse_args()

    out: Dict[str, Any] = {}
    if args.sync:
        out["sync"] = sync_from_buffer()
    if args.audit:
        out["audit"] = audit_ledger()
    if args.check:
        if not args.channel_id or not args.text:
            print("ERROR: --check requires --channel-id and --text", file=sys.stderr)
            return 2
        txt = Path(args.text[1:]).read_text(encoding="utf-8") if args.text.startswith("@") else args.text
        try:
            out["check"] = enforce_master_ledger(
                channel_id=args.channel_id,
                text=txt,
                due_at_utc=args.due_at,
                agent=args.agent,
                sync_live=not args.no_sync,
            )
        except MasterLedgerCollisionError as exc:
            print(json.dumps({"verdict": "BLOCKED", "code": exc.code, "reason": exc.reason, "details": exc.details}, indent=2))
            return 2

    print(json.dumps(out, indent=2))
    if args.audit and out.get("audit", {}).get("status") != "PASS":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
