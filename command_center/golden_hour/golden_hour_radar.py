#!/usr/bin/env python3
"""Executable Golden Hour Radar & Native Buffer firstComment Engine (Feature F11).

Detects newly published Buffer ``sent`` posts within ``--window-min`` (default
60 minutes) across Vinay Upadhyay Personal Profile (``6a244779c687a22dd469cdc4``)
and Vinay's Take on Tech Company Page (``6adddd022f1f5ed648c718d5``), generating:
  - Compliant plain-text (<400 chars, zero raw Markdown) Author Pin Comments
  - Contextual executive reply templates
  - Bidirectional Company <-> Personal cross-pollination briefs preserving ``externalLink``
  - 18 curated Tier-1 CISO/CTO/OEM/Authority outbound technical engagement targets
  - Native Buffer ``metadata.linkedin.firstComment`` attachment for scheduled posts
    missing ``firstComment`` (with ``--attach-first-comments`` and ``--dry-run`` guard)

Pure Python 3.12 stdlib only. Supports both package mode
(``python3 -m command_center.golden_hour.golden_hour_radar``) and isolated
standalone mode (``python3 -I scripts/golden_hour_radar.py``).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime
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

MAX_COMMENT_CHARS = 399  # Strictly < 400 chars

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

_MD_LINK_STRIP_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
_RAW_MD_STRIP_RE = re.compile(r"(\*\*|__|`+)")
_MD_HEADING_ANYWHERE_RE = re.compile(r"(?:^|\s)#+(?=\s|$)|#{2,}")
_MD_TABLE_SEP_RE = re.compile(r"(?m)^\s*\|?(?:\s*:?-{1,}:?\s*\|)+\s*$")
_DEFAULT_FALLBACK_COMMENT = (
    "Practitioner note: strong enterprise architectures pair clear governance with measurable day-2 telemetry "
    "and explicit rollback gates. Which operational constraint shaped your latest production decision?"
)

# 18 curated Tier-1 CISO/CTO/OEM/Authority outbound engagement targets (strictly 15..20)
TIER1_OUTBOUND_TARGETS: tuple[dict[str, Any], ...] = (
    {
        "rank": 1,
        "target_name": "Cisco (Networking & Security)",
        "category": "Tier-1 OEM",
        "search_query": "site:linkedin.com/posts cisco catalyst OR hypershield OR cisco security 2026",
        "technical_angle": "Tie campus/DC telemetry and Hypershield microsegmentation back to blast-radius containment and operational MTTD.",
        "comment_template": "Strong shift toward inline policy enforcement. In brownfield enterprise estates, the hardest constraint is still reconciling legacy VLAN/VRF boundaries with continuous identity telemetry without breaking latency-sensitive east-west flows. How are teams phasing enforcement from monitor-only to active blocking?",
    },
    {
        "rank": 2,
        "target_name": "Microsoft Security",
        "category": "Tier-1 Hyperscaler Security",
        "search_query": "site:linkedin.com/posts microsoft security sentinel OR defender OR entra 2026",
        "technical_angle": "Focus on Entra ID conditional access, Sentinel detection-as-code, and token-theft resilience.",
        "comment_template": "Unified identity and XDR telemetry is where real MTTC reductions happen. We consistently see the biggest gap in non-human service principals and OAuth app consent hygiene rather than endpoint coverage. Pairing Entra continuous access evaluation with automated Sentinel playbooks closes that window fast.",
    },
    {
        "rank": 3,
        "target_name": "CrowdStrike",
        "category": "Tier-1 CyberSec OEM",
        "search_query": "site:linkedin.com/posts crowdstrike falcon OR charlotte ai OR threat intel 2026",
        "technical_angle": "Highlight adversary breakout-time compression and identity-plus-endpoint correlation.",
        "comment_template": "With adversary breakout times measured in minutes, alert triage latency is now a board-level risk metric. Combining endpoint telemetry with identity threat detection cuts false escalations dramatically when SOC playbooks pre-authorize host containment.",
    },
    {
        "rank": 4,
        "target_name": "Palo Alto Networks",
        "category": "Tier-1 NetSec OEM",
        "search_query": "site:linkedin.com/posts palo alto networks prisma OR cortex OR pan-os 2026",
        "technical_angle": "Address platformization trade-offs, SASE/ZTNA inspection latency, and exit optionality.",
        "comment_template": "Platform consolidation reduces swivel-chair SOC friction, provided architects retain clean telemetry export and multi-vendor exit optionality. The real win in Prisma SASE deployments comes when branch SD-WAN policies and cloud ZTNA identity rules share one policy model.",
    },
    {
        "rank": 5,
        "target_name": "Fortinet",
        "category": "Tier-1 NetSec OEM",
        "search_query": "site:linkedin.com/posts fortinet fortigate OR fortios OR secure sd-wan 2026",
        "technical_angle": "Discuss ASIC-accelerated encrypted TLS 1.3 inspection and branch SD-WAN convergence.",
        "comment_template": "Hardware-accelerated TLS 1.3 inspection remains a decisive differentiator at high-throughput branches where software NGFWs bottleneck under full UTM profiles. Pairing deterministic ASIC forwarding with disciplined FortiOS patch governance keeps both performance and risk tightly controlled.",
    },
    {
        "rank": 6,
        "target_name": "AWS Security",
        "category": "Tier-1 Hyperscaler Security",
        "search_query": "site:linkedin.com/posts aws security iam OR guardduty OR zero trust 2026",
        "technical_angle": "Focus on IAM least-privilege guardrails, multi-account SCP boundaries, and FinOps-aligned logging.",
        "comment_template": "Short-lived IAM credentials and Service Control Policies remain the highest-leverage cloud guardrails. Too many teams centralize logs without enforcing preventive boundaries at the organization root. Designing security guardrails into landing-zone pipelines avoids costly post-deployment remediation.",
    },
    {
        "rank": 7,
        "target_name": "Zscaler",
        "category": "Tier-1 Zero Trust / SSE OEM",
        "search_query": "site:linkedin.com/posts zscaler zero trust exchange OR zpa OR sse 2026",
        "technical_angle": "Contrast legacy hub-and-spoke VPN attack surfaces against proxy-based Zero Trust access.",
        "comment_template": "Eliminating internet-facing VPN concentrators removes one of the most actively exploited enterprise entry points. The operational hurdle most teams underestimate is migrating legacy non-HTTP OT and thick-client workflows onto Zero Trust brokers without disrupting business SLAs.",
    },
    {
        "rank": 8,
        "target_name": "Arista Networks",
        "category": "Tier-1 DC & AI Networking OEM",
        "search_query": "site:linkedin.com/posts arista networks 800g OR ai fabric OR eos 2026",
        "technical_angle": "Dive into lossless AI cluster Ethernet fabrics, ECN tuning, and deterministic leaf-spine telemetry.",
        "comment_template": "In distributed GPU training fabrics, tail latency from microbursts matters far more than average link utilization. Deterministic ECN tuning, adaptive load balancing, and real-time streaming telemetry are what separate stable 800G Ethernet AI clusters from congested ones.",
    },
    {
        "rank": 9,
        "target_name": "HPE Juniper Networking",
        "category": "Tier-1 AI-Native Networking OEM",
        "search_query": "site:linkedin.com/posts juniper networks OR hpe networking mist ai OR evpn 2026",
        "technical_angle": "Connect AIOps service-level expectations (SLEs) with Wi-Fi 7 campus assurance and EVPN fabrics.",
        "comment_template": "Measuring user experience through deterministic Service Level Expectations instead of raw SNMP interface counters changes how campus NetOps scales. Pairing automated Wi-Fi 7 telemetry with EVPN-VXLAN fabric validation dramatically reduces mean time to innocence.",
    },
    {
        "rank": 10,
        "target_name": "NVIDIA Networking",
        "category": "Tier-1 AI Infrastructure OEM",
        "search_query": "site:linkedin.com/posts nvidia spectrum-x OR infiniband OR ai factory networking 2026",
        "technical_angle": "Analyze AI factory fabric economics, RoCEv2 congestion control, and enterprise operational readiness.",
        "comment_template": "Enterprise AI factories are forcing network architects to treat collective communication patterns like first-class design constraints. Whether deploying InfiniBand or Spectrum-X Ethernet, day-2 observability and thermal/power planning must be engineered alongside East-West bisection bandwidth.",
    },
    {
        "rank": 11,
        "target_name": "Cloudflare",
        "category": "Tier-1 Edge & WAAP OEM",
        "search_query": "site:linkedin.com/posts cloudflare zero trust OR waap OR post-quantum 2026",
        "technical_angle": "Focus on post-quantum hybrid TLS deployment, WAAP API inspection, and global anycast DDoS defense.",
        "comment_template": "Deploying hybrid post-quantum key exchange at the edge gives enterprises immediate protection against harvest-now-decrypt-later collection without waiting on legacy backend refreshes. The next critical frontier is auditing internal east-west TLS inventory before NIST transition deadlines.",
    },
    {
        "rank": 12,
        "target_name": "Wiz",
        "category": "Tier-1 Cloud Security / CNAPP",
        "search_query": "site:linkedin.com/posts wiz cloud security cnapp OR ai-spm OR attack path 2026",
        "technical_angle": "Emphasize toxic-combination attack paths over noisy flat CVE lists.",
        "comment_template": "Flat vulnerability counts overwhelm engineering teams while real breach paths hide in toxic combinations: public exposure plus over-privileged IAM role plus reachable data store. Graph-based attack-path prioritization is how cloud security finally aligns with remediation capacity.",
    },
    {
        "rank": 13,
        "target_name": "SentinelOne",
        "category": "Tier-1 Autonomous SecOps OEM",
        "search_query": "site:linkedin.com/posts sentinelone singularity OR purple ai OR xdr 2026",
        "technical_angle": "Discuss autonomous endpoint rollback, AI-assisted SOC hunting, and telemetry retention economics.",
        "comment_template": "Autonomous containment at the endpoint buys the SOC precious minutes during ransomware staging. To make AI-assisted investigation trustworthy in regulated environments, every automated conclusion still needs deterministic query lineage and auditable chain-of-custody logs.",
    },
    {
        "rank": 14,
        "target_name": "Check Point Software",
        "category": "Tier-1 Prevention-First NetSec OEM",
        "search_query": "site:linkedin.com/posts check point quantum OR infinity OR threat prevention 2026",
        "technical_angle": "Highlight prevention-first zero-day blocking and hybrid mesh firewall policy governance.",
        "comment_template": "Detection alone does not stop zero-day exploitation when edge appliances are targeted within hours of disclosure. Combining prevention-first inline inspection with strict management-plane isolation and automated policy audits materially shrinks hybrid-mesh exposure.",
    },
    {
        "rank": 15,
        "target_name": "Okta",
        "category": "Tier-1 Identity & Access OEM",
        "search_query": "site:linkedin.com/posts okta identity threat protection OR caep OR phishing-resistant 2026",
        "technical_angle": "Address session-hijacking defense, FIDO2 phishing-resistant MFA, and Shared Signals (CAEP).",
        "comment_template": "Phishing-resistant FIDO2 enrollment stops credential replay, but post-authentication session hijacking requires continuous risk signals. Adopting Shared Signals and CAEP between the IdP and downstream SaaS apps closes the gap after initial login.",
    },
    {
        "rank": 16,
        "target_name": "CyberArk",
        "category": "Tier-1 Identity Security & PAM OEM",
        "search_query": "site:linkedin.com/posts cyberark pam OR machine identity OR zero standing privileges 2026",
        "technical_angle": "Focus on Zero Standing Privileges (ZSP) and machine/non-human identity lifecycle automation.",
        "comment_template": "Moving from static vaulted passwords to Zero Standing Privileges eliminates lateral movement fuel across both human admins and CI/CD pipelines. Machine identities now outnumber workforce accounts by orders of magnitude, making short-lived ephemeral credentials non-negotiable.",
    },
    {
        "rank": 17,
        "target_name": "UK NCSC",
        "category": "Tier-1 National Cyber Authority",
        "search_query": "site:linkedin.com/posts uk ncsc guidance OR zero trust OR pqc OR ransomware 2026",
        "technical_angle": "Connect NCSC architectural guidance to board-level governance, PQC timelines, and CNI resilience.",
        "comment_template": "Clear national architectural guidance translates directly into board funding when security leaders map it to operational resilience outcomes. The biggest execution gap we see across critical enterprises is translating strategic PQC and Zero Trust timelines into quarterly engineering milestones.",
    },
    {
        "rank": 18,
        "target_name": "Qatar NCSA (National Cyber Security Agency)",
        "category": "Tier-1 Regional Cyber Authority",
        "search_query": "site:linkedin.com/posts qatar ncsa OR national cyber security agency qatar 2026",
        "technical_angle": "Align Qatar NIA v2.1, PDPPL, and AI security guidelines with practical enterprise architecture controls.",
        "comment_template": "Strong alignment between Qatar NIA v2.1, PDPPL, and national AI guidelines gives enterprise architects in the region a concrete engineering baseline. Organizations that embed compliance telemetry directly into CI/CD and network fabrics turn audits from annual scrambles into continuous assurance.",
    },
)


def _strip_markdown_plain(text: str, *, keep_link_url: bool = True) -> str:
    """Strip all Markdown syntax iteratively until fixed point (links, bold/underline, backticks, headings, tables, brackets)."""
    cleaned = str(text or "")
    for _ in range(6):
        prev = cleaned
        if keep_link_url:
            cleaned = _MD_LINK_STRIP_RE.sub(r"\1 (\2)", cleaned)
        else:
            cleaned = _MD_LINK_STRIP_RE.sub(r"\1", cleaned)
        cleaned = _MD_TABLE_SEP_RE.sub(" ", cleaned)
        cleaned = cleaned.replace("|", " ")
        cleaned = _RAW_MD_STRIP_RE.sub("", cleaned)
        cleaned = _MD_HEADING_ANYWHERE_RE.sub(" ", cleaned)
        cleaned = cleaned.replace("[", "").replace("]", "")
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if cleaned == prev:
            break
    return cleaned


def _ensure_plain_comment(text: str, *, max_len: int = MAX_COMMENT_CHARS) -> str:
    """Strip any accidental Markdown and guarantee non-empty plain text strictly < 400 chars."""
    cleaned = _strip_markdown_plain(text, keep_link_url=True)
    if not cleaned:
        cleaned = _DEFAULT_FALLBACK_COMMENT
    if len(cleaned) <= max_len:
        return cleaned
    # Truncate cleanly on word boundary preserving room for ellipsis
    cut = cleaned[: max_len - 3]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    trimmed = cut.rstrip(" ,;:-")
    if not trimmed:
        return _DEFAULT_FALLBACK_COMMENT[:max_len]
    return f"{trimmed}..."


def _extract_headline(post: dict[str, Any]) -> str:
    text = str(post.get("text") or "").strip()
    if text:
        first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        if first_line:
            return first_line[:160]
    assets = post.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if isinstance(asset, dict):
                doc = asset.get("document")
                if isinstance(doc, dict) and doc.get("title"):
                    return str(doc["title"]).strip()[:160]
    return "Enterprise Architecture & Cybersecurity Deep Dive"


def _infer_pillar(channel_key: str, post: dict[str, Any]) -> str:
    headline = _extract_headline(post).lower()
    text_prefix = str(post.get("text") or "")[:360].lower()
    combined = f"{headline} {text_prefix}"
    if channel_key == "company":
        if bool(post.get("sharedNow")) or str(post.get("shareMode") or "") == "shareNow":
            return "breaking_intel"
        return "netsec_comparator"
    if any(k in combined for k in ("architect-to-cto", "togaf", "cobit", "finops", "cfo funding", "exit architecture")):
        return "architect_to_cto"
    if any(k in combined for k in ("ccde", "lossless ai", "multi-constraint", "blast radius", "hierarchical modular")):
        return "ccde_architecture"
    if any(k in combined for k in ("cybersecurity leader", "nist csf", "soc kpis", "detection engineering", "threat hunting", "mssp", "ransomware")):
        return "cybersecurity_knowledge"
    if any(k in combined for k in ("daily tech learning", "explained:", "wi-fi 7", "spiffe", "mcp", "post-quantum", "ebpf")):
        return "daily_tech_learning"
    return "personal_leadership"


def _extract_metrics_summary(post: dict[str, Any]) -> dict[str, Any]:
    raw = post.get("metrics")
    m: dict[str, Any] = {"impressions": 0, "reactions": 0, "comments": 0, "shares": 0, "engagementRate": 0.0}
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            k = str(item.get("type") or "")
            v = item.get("value")
            if k in m and v is not None and not isinstance(v, bool):
                try:
                    fv = float(v)
                    if math.isfinite(fv):
                        m[k] = round(fv, 2) if k == "engagementRate" else int(round(fv))
                except (TypeError, ValueError, OverflowError):
                    pass
    return m


def _topic_short_label(headline: str) -> str:
    clean = _strip_markdown_plain(headline, keep_link_url=False)
    if len(clean) > 78:
        cut = clean[:75]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        clean = cut.rstrip(" ,;:-") + "..."
    return clean or "this architecture breakdown"


def draft_pin_comment(channel_key: str, pillar: str, headline: str) -> str:
    """Draft a tailored plain-text (<400 chars, zero Markdown) Author Pin Comment."""
    topic = _topic_short_label(headline)
    templates: dict[str, str] = {
        "architect_to_cto": (
            f"Practitioner check on {topic}: the technical diagram rarely kills funding; unquantified rollback risk "
            "and missing unit economics do. Before your next board review, attach a 1-page TCO and exit-cost table. "
            "Which CFO question challenges your architecture proposals most?"
        ),
        "cybersecurity_knowledge": (
            f"CISO field note on {topic}: frameworks only move the needle when every control maps to an owned KPI and "
            "automated telemetry proof. Audit one high-risk workflow this week and time actual containment velocity. "
            "Which metric gets the most scrutiny in your executive reviews?"
        ),
        "ccde_architecture": (
            f"CCDE design lens on {topic}: never optimize a single protocol without checking blast radius, day-2 "
            "operations, and brownfield cutover constraints. Document your explicit rollback trigger before touching "
            "production routing. Which constraint forces the toughest trade-off in your estate?"
        ),
        "daily_tech_learning": (
            f"Quick deployment tip on {topic}: validate interoperability and telemetry export in a small lab slice "
            "before committing enterprise-wide standards. Watch tail latency and identity edge cases first. "
            "Are you piloting this in production this quarter or tracking it for your 2027 roadmap?"
        ),
        "netsec_comparator": (
            f"Architect selection tip on {topic}: ignore peak datasheet numbers and benchmark encrypted inspection "
            "throughput, day-2 policy automation, and 3-year renewal TCO against your real traffic profile. "
            "Which vendor criteria carries the highest weight in your current RFP?"
        ),
        "breaking_intel": (
            f"Immediate verification check on {topic}: confirm exposed asset inventory, inspect management-plane "
            "telemetry for anomalous access, and validate compensating WAF or segmentation rules before the patch "
            "window opens. Have your SOC teams completed initial exposure triage?"
        ),
    }
    raw_comment = templates.get(
        pillar,
        (
            f"Practitioner note on {topic}: strong enterprise architectures pair clean design principles with "
            "measurable day-2 telemetry and clear rollback gates. What real-world constraint shaped your latest "
            "deployment decision?"
        ),
    )
    return _ensure_plain_comment(raw_comment)


def draft_reply_templates(pillar: str, headline: str) -> list[str]:
    """Generate 3 plain-text executive reply templates for Golden Hour commenters."""
    topic = _topic_short_label(headline)
    return [
        _ensure_plain_comment(
            f"Great point — in production deployments of {topic}, that exact operational trade-off usually surfaces "
            "during Day 2 handover rather than initial PoC. Have you standardized a specific telemetry check to catch it early?"
        ),
        _ensure_plain_comment(
            "Appreciate you sharing that perspective. Balancing architectural purity against budget, legacy dependencies, "
            "and team skillsets is where Principal Architects create real executive leverage."
        ),
        _ensure_plain_comment(
            f"Spot on. We are tracking this closely across {pillar.replace('_', ' ')} programs — happy to compare notes "
            "on how your team structures governance and rollback gates for this."
        ),
    ]


def build_cross_pollination_brief(
    *,
    source_channel: str,
    post_id: str,
    headline: str,
    external_link: str | None,
    pillar: str,
    source_type: str = "active_golden_hour",
) -> dict[str, Any]:
    """Create a bidirectional Company <-> Personal cross-pollination brief preserving externalLink."""
    topic = _topic_short_label(headline)
    link = external_link or ""
    if source_channel == "personal":
        direction = "personal_to_company"
        target_channel = "company"
        target_channel_id = COMPANY_CHANNEL_ID
        angle = "Company Page institutional amplification: comment as Vinay's Take on Tech within 30 minutes and share key enterprise takeaway."
        draft = _ensure_plain_comment(
            f"Executive highlight from Vinay Upadhyay on {topic}: enterprise teams that pair clear governance with "
            "measurable telemetry turn complex architecture into predictable outcomes. Read the full breakdown and join "
            "the practitioner discussion."
        )
    else:
        direction = "company_to_personal"
        target_channel = "personal"
        target_channel_id = PERSONAL_CHANNEL_ID
        angle = "Personal Profile executive quote-repost or top-comment amplification within 30 minutes adding Principal Architect field commentary."
        draft = _ensure_plain_comment(
            f"Sharing our latest Vinay's Take on Tech analysis on {topic}. In real enterprise evaluations, day-2 "
            "operations, TCO predictability, and security telemetry matter far more than marketing benchmarks. "
            "Curious which architecture criteria your team prioritizes."
        )

    return {
        "direction": direction,
        "source": source_type,
        "source_post_id": post_id,
        "source_channel": source_channel,
        "target_channel": target_channel,
        "target_channel_id": target_channel_id,
        "pillar": pillar,
        "headline": headline,
        "externalLink": link,
        "suggested_angle": angle,
        "commentary_draft": draft,
    }


def run_golden_hour_radar(
    *,
    window_min: float = 60.0,
    out_path: Path,
    attach_first_comments: bool = False,
    dry_run: bool = False,
    now_utc: datetime | None = None,
    channel: str = "all",
    client: buffer_client.BufferClient | None = None,
) -> dict[str, Any]:
    """Run live Golden Hour radar, build Action Pack, and optionally attach native firstComments."""
    if not math.isfinite(window_min) or window_min <= 0:
        raise ValueError(f"--window-min must be > 0, got {window_min}")
    if channel not in ("personal", "company", "all"):
        raise ValueError("--channel must be one of: personal, company, all")

    now = buffer_client.ensure_utc_datetime(now_utc)
    selected_channels = ["personal", "company"] if channel == "all" else [channel]
    buf = client or buffer_client.BufferClient()

    active_posts: list[dict[str, Any]] = []
    latest_sent_by_channel: dict[str, dict[str, Any]] = {}
    cross_pollination_briefs: list[dict[str, Any]] = []
    errors: list[str] = []

    for ch_key in selected_channels:
        ch_id = CHANNEL_META[ch_key]["channel_id"]
        # Live Buffer rejects sort_field="sentAt"; always sort by dueAt and re-sort locally.
        raw_sent = buf.list_posts(
            ch_id,
            ["sent"],
            first=50,
            sort_field="dueAt",
            direction="desc",
        )
        sent_only = [p for p in raw_sent if isinstance(p, dict) and p.get("status") == "sent"]
        sent_only.sort(
            key=lambda p: (
                buffer_client.parse_iso_datetime(p.get("sentAt"))
                or buffer_client.parse_iso_datetime(p.get("dueAt"))
                or buffer_client.parse_iso_datetime(p.get("createdAt"))
                or datetime.min.replace(tzinfo=UTC_TZ)
            ),
            reverse=True,
        )

        if sent_only:
            latest_sent_by_channel[ch_key] = sent_only[0]

        for post in sent_only:
            sent_dt = buffer_client.parse_iso_datetime(post.get("sentAt")) or buffer_client.parse_iso_datetime(post.get("dueAt"))
            if sent_dt is None:
                continue
            raw_age_min = (now - sent_dt).total_seconds() / 60.0
            if raw_age_min < 0.0 or raw_age_min > window_min:
                continue
            age_minutes = round(raw_age_min, 2)

            headline = _extract_headline(post)
            pillar = _infer_pillar(ch_key, post)
            pin_comment = draft_pin_comment(ch_key, pillar, headline)
            reply_templates = draft_reply_templates(pillar, headline)
            ext_link = post.get("externalLink")

            active_entry = {
                "post_id": str(post.get("id") or ""),
                "channel": ch_key,
                "channel_id": ch_id,
                "sent_at_utc": buffer_client.format_utc_iso(sent_dt),
                "sent_at_ast": buffer_client.format_ast_iso(sent_dt),
                "age_minutes": age_minutes,
                "within_45m_sla": raw_age_min <= 45.0,
                "externalLink": ext_link,
                "pillar": pillar,
                "headline": headline,
                "existing_first_comment": buffer_client.extract_first_comment(post),
                "metrics": _extract_metrics_summary(post),
                "pin_comment": pin_comment,
                "pin_comment_chars": len(pin_comment),
                "reply_templates": reply_templates,
            }
            active_posts.append(active_entry)
            cross_pollination_briefs.append(
                build_cross_pollination_brief(
                    source_channel=ch_key,
                    post_id=active_entry["post_id"],
                    headline=headline,
                    external_link=ext_link,
                    pillar=pillar,
                    source_type="active_golden_hour",
                )
            )

    active_posts.sort(key=lambda item: item["age_minutes"])

    # If a channel has zero active posts in window, provide a standing cross-pollination
    # brief referencing its most recent sent post so bidirectional SOP stays actionable.
    active_channels_present = {item["channel"] for item in active_posts}
    for ch_key in selected_channels:
        if ch_key not in active_channels_present and ch_key in latest_sent_by_channel:
            latest = latest_sent_by_channel[ch_key]
            cross_pollination_briefs.append(
                build_cross_pollination_brief(
                    source_channel=ch_key,
                    post_id=str(latest.get("id") or ""),
                    headline=_extract_headline(latest),
                    external_link=latest.get("externalLink"),
                    pillar=_infer_pillar(ch_key, latest),
                    source_type="latest_sent_fallback",
                )
            )

    # Optional native Buffer firstComment attachment on scheduled posts
    fc_items: list[dict[str, Any]] = []
    checked_count = 0
    missing_count = 0
    attached_count = 0

    if attach_first_comments:
        for ch_key in selected_channels:
            ch_id = CHANNEL_META[ch_key]["channel_id"]
            scheduled_posts = buf.list_posts(
                ch_id,
                ["scheduled"],
                first=100,
                sort_field="dueAt",
                direction="asc",
            )
            for post in scheduled_posts:
                if not isinstance(post, dict) or post.get("status") != "scheduled":
                    continue
                checked_count += 1
                existing_fc = buffer_client.extract_first_comment(post)
                if existing_fc:
                    continue

                missing_count += 1
                post_id = str(post.get("id") or "").strip()
                headline = _extract_headline(post)
                pillar = _infer_pillar(ch_key, post)
                drafted = draft_pin_comment(ch_key, pillar, headline).strip()

                if not post_id or not drafted:
                    errors.append(f"Skipped firstComment attachment for invalid post_id={post_id!r}")
                    continue

                if dry_run:
                    fc_items.append(
                        {
                            "post_id": post_id,
                            "channel": ch_key,
                            "channel_id": ch_id,
                            "due_at": post.get("dueAt"),
                            "pillar": pillar,
                            "status": "dry_run",
                            "first_comment": drafted,
                            "char_count": len(drafted),
                        }
                    )
                else:
                    # Strictly pass ONLY post_id and first_comment so text, assets, dueAt remain untouched!
                    try:
                        updated = buf.edit_post(post_id, first_comment=drafted)
                    except buffer_client.BufferAPIError as exc:
                        safe_err = buffer_client.sanitize_secret_text(str(exc))
                        errors.append(
                            f"Failed to attach firstComment for post_id={post_id} ({ch_key}): {safe_err}"
                        )
                        fc_items.append(
                            {
                                "post_id": post_id,
                                "channel": ch_key,
                                "channel_id": ch_id,
                                "due_at": post.get("dueAt"),
                                "pillar": pillar,
                                "status": "error",
                                "error": safe_err,
                            }
                        )
                        continue
                    attached_count += 1
                    fc_items.append(
                        {
                            "post_id": post_id,
                            "channel": ch_key,
                            "channel_id": ch_id,
                            "due_at": post.get("dueAt"),
                            "pillar": pillar,
                            "status": "attached",
                            "first_comment": drafted,
                            "char_count": len(drafted),
                            "verified_first_comment": buffer_client.extract_first_comment(updated) if isinstance(updated, dict) else drafted,
                        }
                    )

    pack: dict[str, Any] = {
        "generated_utc": buffer_client.format_utc_iso(now),
        "generated_ast": buffer_client.format_ast_iso(now),
        "window_min": window_min,
        "sla_minutes": 45,
        "active_post_count": len(active_posts),
        "active_posts": active_posts,
        "cross_pollination_briefs": cross_pollination_briefs,
        "tier1_outbound_targets": [dict(t) for t in TIER1_OUTBOUND_TARGETS],
        "first_comment_actions": {
            "enabled": attach_first_comments,
            "dry_run": dry_run,
            "checked_count": checked_count,
            "missing_count": missing_count,
            "attached_count": attached_count,
            "items": fc_items,
        },
        "errors": errors,
    }

    buffer_client.atomic_write_json(out_path, pack)
    return pack


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="golden_hour_radar",
        description="Detect newly published Buffer posts (<60m), build Golden Hour Action Pack, and attach native LinkedIn firstComments.",
    )
    parser.add_argument(
        "--window-min",
        type=float,
        default=60.0,
        help="Golden Hour lookback window in minutes (default: 60).",
    )
    parser.add_argument(
        "--out",
        default="state/golden_hour_pack.json",
        help="Output JSON path for Golden Hour Action Pack (default: state/golden_hour_pack.json).",
    )
    parser.add_argument(
        "--attach-first-comments",
        action="store_true",
        help="Scan scheduled posts missing native metadata.linkedin.firstComment and attach tailored plain-text comments.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute planned firstComment attachments without mutating Buffer (zero editPost calls).",
    )
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Optional ISO-8601 UTC timestamp override for deterministic runs.",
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

    if not math.isfinite(args.window_min) or args.window_min <= 0:
        print(
            json.dumps({"ok": False, "error": f"--window-min must be > 0, got {args.window_min}"}),
            file=sys.stderr,
        )
        return 2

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
        pack = run_golden_hour_radar(
            window_min=args.window_min,
            out_path=Path(args.out),
            attach_first_comments=args.attach_first_comments,
            dry_run=args.dry_run,
            now_utc=now_dt,
            channel=args.channel,
        )
    except (buffer_client.BufferAPIError, ValueError, OSError) as exc:
        print(
            json.dumps({"ok": False, "error": buffer_client.sanitize_secret_text(str(exc))}),
            file=sys.stderr,
        )
        return 1

    print(json.dumps(pack, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
