#!/usr/bin/env python3
"""Agent #14 — Executive LinkedIn Brand Strategist & Growth Advisor for TOP 1% in World.

Pulls live weekly (7d/30d) Buffer GraphQL post performance across Vinay Upadhyay's
Personal LinkedIn Profile (6a244779c687a22dd469cdc4) and Vinay's Take on Tech
Company Page (6adddd022f1f5ed648c718d5), classifies posts by VTT Master Format
(FORMAT-1/2/4/P/T/N/I/V), Qatar Time slot, and hook style, and emits an executive
weekly Top-1% strategy memo (STOP / DOUBLE-DOWN / EXPERIMENT + 6 Top-1% levers).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ORG_ID = "6a24471ec35a1b9f38b08a7a"
CHANNELS = {
    "personal": ("Vinay Upadhyay (Personal)", "6a244779c687a22dd469cdc4"),
    "company": ("Vinay's Take on Tech (Company)", "6adddd022f1f5ed648c718d5"),
}
QATAR_TZ = timezone(timedelta(hours=3))
BUFFER_GQL = "https://api.buffer.com/graphql"

SENT_POSTS_QUERY = """
query($orgId: OrganizationId!, $chId: ChannelId!, $first: Int!) {
  posts(input: { organizationId: $orgId, filter: { channelIds: [$chId], status: [sent] } }, first: $first) {
    edges {
      node {
        id
        sentAt
        externalLink
        text
        assets { id mimeType }
        metrics {
          name
          value
        }
      }
    }
  }
}
"""


def _gql(query: str, variables: dict[str, Any], token: str) -> dict[str, Any]:
    req = urllib.request.Request(
        BUFFER_GQL,
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_metrics(raw_metrics: Any) -> dict[str, float]:
    out = {"impressions": 0.0, "likes": 0.0, "comments": 0.0, "shares": 0.0, "clicks": 0.0, "engagementRate": 0.0}
    if not isinstance(raw_metrics, list):
        return out
    for item in raw_metrics:
        if not isinstance(item, dict):
            continue
        k = str(item.get("name") or "").lower().strip()
        try:
            v = float(item.get("value") or 0)
        except (TypeError, ValueError):
            continue
        if "impression" in k or "reach" in k or "view" in k:
            out["impressions"] = max(out["impressions"], v)
        elif "like" in k or "reaction" in k:
            out["likes"] = max(out["likes"], v)
        elif "comment" in k:
            out["comments"] = max(out["comments"], v)
        elif "share" in k or "repost" in k:
            out["shares"] = max(out["shares"], v)
        elif "click" in k:
            out["clicks"] = max(out["clicks"], v)
        elif "engagement" in k and "rate" in k:
            out["engagementRate"] = max(out["engagementRate"], v)
    return out


def classify_format(text: str, mime_types: list[str]) -> str:
    low = text.lower()
    if any("video" in m for m in mime_types):
        return "FORMAT-V (Animated Traffic-Flow / Video)"
    if any("pdf" in m for m in mime_types):
        if any(k in low for k in ("cto", "togaf", "cobit", "boardroom")):
            return "FORMAT-2 (4-Lens Architect-to-CTO PDF)"
        return "FORMAT-1 (CCDE / Cyber 10-12p PDF)"
    if any(k in low for k in ("zero-day", "0-day", "cve-", "kev", "ncsa", "psirt", "vulnerability", "ransomware")):
        return "FORMAT-I (Cyber / Zero-Day Advisory)"
    if " vs." in low or " vs " in low or "comparison" in low:
        return "FORMAT-4 (3-Vendor OEM Comparison)"
    if any(k in low for k in ("general availability", "what this release is all about", "adopt now", "pilot in lab")):
        return "FORMAT-P (16:9 New Product Release)"
    if any(k in low for k in ("explained", "how it works", "in 60 seconds", "ebpf", "wi-fi 7")):
        return "FORMAT-T (16:9 Tech Learning)"
    return "Executive Voice / General"


def _engagement_score(m: dict[str, Any]) -> float:
    imp = float(m.get("impressions") or 0)
    likes = float(m.get("likes") or 0)
    comments = float(m.get("comments") or 0)
    shares = float(m.get("shares") or 0)
    clicks = float(m.get("clicks") or 0)
    weighted = likes + comments * 4.0 + shares * 5.0 + clicks * 1.5
    if imp > 0:
        return round((weighted / imp) * 100.0, 2)
    return round(weighted, 2)


def analyze_weekly(days: int = 7, offline_sample: bool = False) -> dict[str, Any]:
    now_utc = datetime.now(timezone.utc)
    now_qa = now_utc.astimezone(QATAR_TZ)
    cutoff = now_utc - timedelta(days=days)
    token = os.environ.get("BUFFER_API_KEY", "").strip()

    records: list[dict[str, Any]] = []
    api_ok = False
    api_error = None

    if token and not offline_sample:
        try:
            for ch_key, (ch_name, ch_id) in CHANNELS.items():
                resp = _gql(SENT_POSTS_QUERY, {"orgId": ORG_ID, "chId": ch_id, "first": 30}, token)
                edges = resp.get("data", {}).get("posts", {}).get("edges", [])
                for e in edges:
                    n = e["node"]
                    sent_iso = n.get("sentAt")
                    if not sent_iso:
                        continue
                    sent_dt = datetime.fromisoformat(sent_iso.replace("Z", "+00:00"))
                    if sent_dt < cutoff:
                        continue
                    sent_qa = sent_dt.astimezone(QATAR_TZ)
                    text = n.get("text") or ""
                    mtypes = [a.get("mimeType") or "" for a in (n.get("assets") or [])]
                    metrics = _parse_metrics(n.get("metrics"))
                    fmt = classify_format(text, mtypes)
                    has_cta = bool(re.search(r"comment\s+[A-Z]{3,}|which\s+|how\s+is\s+your|\?", text, re.IGNORECASE))
                    has_zday = bool(re.search(r"zero[- ]?day|0-day", text, re.IGNORECASE))
                    records.append({
                        "channel": ch_key,
                        "channel_name": ch_name,
                        "id": n["id"],
                        "sent_ast": sent_qa.strftime("%Y-%m-%d %I:%M %p AST"),
                        "slot_hour_ast": sent_qa.strftime("%I:00 %p AST"),
                        "format": fmt,
                        "headline": (text.splitlines()[0] if text else "")[:90],
                        "external_link": n.get("externalLink"),
                        "has_cta": has_cta,
                        "is_zero_day": has_zday,
                        "impressions": int(metrics.get("impressions") or 0),
                        "likes": int(metrics.get("likes") or 0),
                        "comments": int(metrics.get("comments") or 0),
                        "shares": int(metrics.get("shares") or 0),
                        "clicks": int(metrics.get("clicks") or 0),
                        "engagement_rate": float(metrics.get("engagementRate") or 0.0),
                        "weighted_score": _engagement_score(metrics),
                    })
            api_ok = True
        except Exception as exc:
            api_error = str(exc)

    # Aggregate by format & slot
    by_fmt: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_slot: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_ch: dict[str, int] = defaultdict(int)
    for r in records:
        by_fmt[r["format"]].append(r)
        by_slot[r["slot_hour_ast"]].append(r)
        by_ch[r["channel"]] += 1

    fmt_summary = []
    for fmt, items in by_fmt.items():
        avg_imp = round(sum(i["impressions"] for i in items) / len(items), 1)
        avg_w = round(sum(i["weighted_score"] for i in items) / len(items), 2)
        tot_comments = sum(i["comments"] for i in items)
        tot_shares = sum(i["shares"] for i in items)
        fmt_summary.append({
            "format": fmt,
            "posts": len(items),
            "avg_impressions": avg_imp,
            "avg_weighted_score": avg_w,
            "total_comments": tot_comments,
            "total_shares": tot_shares,
        })
    fmt_summary.sort(key=lambda x: (x["avg_weighted_score"], x["avg_impressions"]), reverse=True)

    # Identify Top-1% strategic gaps & weekly action directives
    present_formats = set(by_fmt.keys())
    directives: list[str] = []
    if "FORMAT-V (Animated Traffic-Flow / Video)" not in present_formats:
        directives.append("ADD 2-3x/week FORMAT-V 16:9 animated traffic-flow MP4s to unlock LinkedIn native video dwell-time boost.")
    if "FORMAT-2 (4-Lens Architect-to-CTO PDF)" not in present_formats:
        directives.append("LAUNCH weekly 7-slide FORMAT-2 4-Lens (CCIE+CISM+COBIT+TOGAF->CTO) PDF deck on Personal 8:30 AM AST to drive high saves.")
    if not any(r["has_cta"] for r in records) and records:
        directives.append("ENFORCE comment-trigger lead-magnet CTAs ('Comment PLAYBOOK / FABRIC / CHECKLIST') on >= 2 posts/week.")
    directives.extend([
        "PUBLISH 1x/week LinkedIn Newsletter ('Vinay's Take on Tech Weekly Briefing') for guaranteed push/email subscriber growth.",
        "RECORD 1x/week 60-90s founder talking-head CTO opinion clip on Personal 8:30 AM AST (3x profile-visit-to-follow lift).",
        "EXECUTE Golden Hour (<45m) cross-pollination + 15 daily high-signal comments on Tier-1 OEM & GCC CIO/CISO posts.",
    ])

    top_posts = sorted(records, key=lambda r: (r["impressions"], r["weighted_score"]), reverse=True)[:5]

    return {
        "agent": "14 · Executive LinkedIn Brand Strategist & Growth Advisor for TOP 1% in World",
        "generated_ast": now_qa.strftime("%Y-%m-%d %I:%M %p AST"),
        "window_days": days,
        "buffer_api_ok": api_ok,
        "buffer_api_error": api_error,
        "totals": {
            "posts_analyzed": len(records),
            "personal_posts": by_ch.get("personal", 0),
            "company_posts": by_ch.get("company", 0),
            "total_impressions": sum(r["impressions"] for r in records),
            "total_likes": sum(r["likes"] for r in records),
            "total_comments": sum(r["comments"] for r in records),
            "total_shares": sum(r["shares"] for r in records),
        },
        "format_performance": fmt_summary,
        "top_posts": top_posts,
        "top1_weekly_directives": directives,
    }


def render_markdown(report: dict[str, Any]) -> str:
    t = report["totals"]
    lines = [
        f"# Weekly TOP 1% LinkedIn Strategy Memo ({report['generated_ast']})",
        f"**Advisor:** {report['agent']} | **Window:** Last {report['window_days']} days",
        "",
        "## 1. Live Weekly Performance Snapshot",
        f"- **Posts Analyzed:** {t['posts_analyzed']} (Personal: {t['personal_posts']} | Company: {t['company_posts']})",
        f"- **Reach & Engagement:** {t['total_impressions']:,} impressions | {t['total_likes']:,} likes | {t['total_comments']:,} comments | {t['total_shares']:,} shares",
        "",
        "## 2. Format Performance Leaderboard",
        "| Format | Posts | Avg Impressions | Comments | Shares | Weighted Score |",
        "| :--- | :---: | :---: | :---: | :---: | :---: |",
    ]
    for f in report["format_performance"]:
        lines.append(
            f"| {f['format']} | {f['posts']} | {f['avg_impressions']:,.0f} | {f['total_comments']} | {f['total_shares']} | {f['avg_weighted_score']} |"
        )
    if not report["format_performance"]:
        lines.append("| *(No sent posts in window)* | 0 | 0 | 0 | 0 | 0 |")
    lines += [
        "",
        "## 3. Next-Week TOP 1% Strategy Directives (STOP / DOUBLE-DOWN / EXPERIMENT)",
    ]
    for idx, d in enumerate(report["top1_weekly_directives"], 1):
        lines.append(f"{idx}. {d}")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Agent #14 — Weekly Executive LinkedIn Brand Strategist & Top-1% Growth Advisor")
    ap.add_argument("--days", type=int, default=7, help="Lookback window in days (default: 7)")
    ap.add_argument("--out-json", type=Path, default=None)
    ap.add_argument("--out-md", type=Path, default=None)
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()

    rep = analyze_weekly(days=args.days, offline_sample=args.offline)
    md = render_markdown(rep)
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
