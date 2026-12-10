#!/usr/bin/env python3
"""VTT Technology & Cyber Intelligence 90-Minute Monitor.

Scans 8 authoritative technology & cybersecurity intelligence sources:
  1. Qatar NCSA (Playwright headless Chromium)
  2. Cisco PSIRT
  3. Microsoft MSRC
  4. UK NCSC
  5. CISA KEV
  6. BleepingComputer
  7. The Hacker News
  8. SecurityWeek

Enforces:
  - Gap-free cutoff tracking in ledger.json (15-minute overlap window)
  - VTT 100-point executive rubric: Evidence 30, Operational Impact 25,
    Leadership Relevance 20, Recency 15, Practical Value 10 (strict >= 90/100)
  - Live Buffer duplicate check across draft, scheduled, and sent posts
    (Org 6a24471ec35a1b9f38b08a7a / Channel 6adddd022f1f5ed648c718d5)
  - Cross-Agent Publish Mutex (state/publish_mutex.json: max 3 shareNow/day,
    >= 240m cooldown, ±90m Comparator blackout, 72h cross-bucket dedupe)
  - Word-boundary trimming everywhere
  - Domain-tailored executive LinkedIn caption (< 3,000 chars) + accessibility alt text
  - 2160x2700 (2x Retina) light-canvas mobile-first Bento PNG via render_bento.py with unaltered VTT logo
  - Direct Buffer TUS upload (uploads.buffer.com -> native S3 asset ID), immediate
    shareNow publishing, wait_for_post_delivery polling for live externalLink, and
    ledger.json + publish_mutex.json + asset archival to GitHub main
"""

from __future__ import annotations

import argparse
import dataclasses
import email.utils
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import buffer_publish
from render_bento import render_bento_png, trim_word_boundary

REPO_ROOT = Path(__file__).resolve().parent
LEDGER_PATH = REPO_ROOT / "ledger.json"
REPORT_PATH = REPO_ROOT / "last_run_report.json"
ASSETS_OUT_DIR = REPO_ROOT / "published_assets"
LOGO_PATH = REPO_ROOT / "assets" / "vtt_logo_unaltered.png"
if not LOGO_PATH.is_file() and (REPO_ROOT.parent / "assets" / "vtt_logo_unaltered.png").is_file():
    LOGO_PATH = REPO_ROOT.parent / "assets" / "vtt_logo_unaltered.png"
MUTEX_STATE_PATH = REPO_ROOT / "state" / "publish_mutex.json"


def _load_publish_mutex() -> Any | None:
    """Import command_center.pm.publish_mutex if present; fallback cleanly standalone."""
    candidate_roots = [
        REPO_ROOT,
        Path("/home/antigravity/vtt-command-center"),
    ]
    for root in candidate_roots:
        if (root / "command_center" / "pm" / "publish_mutex.py").is_file():
            root_str = str(root)
            if root_str not in sys.path:
                sys.path.insert(0, root_str)
            try:
                from command_center.pm import publish_mutex as pm_mutex  # type: ignore[import-not-found]
                return pm_mutex
            except ImportError:
                pass
    # Standalone fallback to synced skill scripts
    for skill_scripts in (
        Path("/home/antigravity/.gemini/skills/vtt-program-manager/scripts"),
        Path("/home/antigravity/.gemini/skills/vtt-compliance-audit-gatekeeper/scripts"),
    ):
        if (skill_scripts / "publish_mutex.py").is_file():
            s_str = str(skill_scripts)
            if s_str not in sys.path:
                sys.path.insert(0, s_str)
            try:
                import publish_mutex as pm_mutex  # type: ignore[import-not-found]
                return pm_mutex
            except ImportError:
                pass
    return None

DEFAULT_REPO_SLUG = "VinayUpadhyay369/VinayUpadhyay369-vtt-cyber-monitor"
DEFAULT_BRANCH = "main"
DEFAULT_ORG_ID = buffer_publish.DEFAULT_ORGANIZATION_ID
DEFAULT_CHANNEL_ID = buffer_publish.DEFAULT_CHANNEL_ID
AST_TZ = timezone(timedelta(hours=3), name="AST")

HTTP_HEADERS = {
    "User-Agent": "VTT-Cyber-Monitor/1.0 (+https://github.com/VinayUpadhyay369/VinayUpadhyay369-vtt-cyber-monitor)",
    "Accept": "application/rss+xml, application/xml, application/json, text/xml;q=0.9, */*;q=0.8",
}

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

CVE_RE = re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "under",
    "have", "has", "had", "are", "was", "were", "will", "can", "could", "would",
    "should", "been", "being", "about", "after", "before", "amid", "new", "now",
    "more", "than", "also", "their", "them", "they", "its", "our", "your", "you",
    "how", "why", "what", "when", "where", "who", "all", "any", "not", "but",
    "security", "vulnerability", "vulnerabilities", "advisory", "update", "updates",
    "critical", "high", "severity", "flaw", "flaws", "affecting", "affects",
    "allows", "remote", "code", "execution", "attackers", "system", "systems",
    "multiple", "issue", "issues", "patch", "patches", "released", "addresses",
    "discovered", "actively", "exploited", "exploitation", "report", "news",
    "warning", "warns", "cyber", "cybersecurity", "alert", "using", "used",
}

ROUNDUP_PATTERNS = (
    "in other news:",
    "feedback friday",
    "week in review",
    "weekly recap",
    "cyber risk briefing",
    "podcast",
    "webinar",
    "sponsored",
)

VENDOR_CATALOG: list[tuple[str, tuple[str, ...], str]] = [
    ("Qatar NCSA", ("ncsa.gov.qa", "qatar ncsa", "national cyber security agency"), "@National Cyber Security Agency - Qatar"),
    ("Cisco", ("cisco", "ios xe", "ios xr", "asa", "ftd", "ise", "catalyst", "clamav", "webex"), "@Cisco"),
    ("Microsoft", ("microsoft", "azure", "entra", "windows", "exchange", "sharepoint", "msrc", "m365", "active directory", "apim"), "@Microsoft"),
    ("UK NCSC", ("ncsc.gov.uk", "uk ncsc", "national cyber security centre"), "@National Cyber Security Centre"),
    ("CISA", ("cisa.gov", "cisa", "bod 26-04"), "@CISA"),
    ("CODESYS", ("codesys", "plc2shell"), "@CODESYS"),
    ("Palo Alto Networks", ("palo alto", "pan-os", "globalprotect", "prisma", "cortex"), "@Palo Alto Networks"),
    ("Fortinet", ("fortinet", "fortios", "fortigate", "fortiweb", "fortimanager", "fortianalyzer"), "@Fortinet"),
    ("Juniper Networks", ("juniper", "junos", "session smart"), "@Juniper Networks"),
    ("Broadcom / VMware", ("vmware", "vcenter", "esxi", "broadcom", "nsx"), "@Broadcom @VMware"),
    ("Ping Identity", ("ping identity", "pingidm", "pingfederate", "pingaccess"), "@Ping Identity"),
    ("Google", ("google", "chrome", "chromium", "android", "gcp", "mandiant"), "@Google"),
    ("Amazon Web Services (AWS)", ("aws", "amazon web services"), "@Amazon Web Services (AWS)"),
    ("CrowdStrike", ("crowdstrike", "falcon"), "@CrowdStrike"),
    ("Ivanti", ("ivanti", "pulse secure", "connect secure"), "@Ivanti"),
    ("F5", ("f5", "big-ip", "nginx"), "@F5"),
    ("Check Point", ("check point", "checkpoint"), "@Check Point Software"),
    ("Siemens", ("siemens", "simatic", "sinema"), "@Siemens"),
    ("Veeam", ("veeam",), "@Veeam Software"),
    ("WatchGuard", ("watchguard",), "@WatchGuard Technologies"),
    ("Apache", ("apache", "tomcat", "struts", "http server"), "@The Apache Software Foundation"),
    ("Oracle", ("oracle", "weblogic", "fusion middleware"), "@Oracle"),
    ("SAP", ("sap ", "netweaver"), "@SAP"),
    ("Dell", ("dell", "cloudlink", "powerscale"), "@Dell Technologies"),
    ("IBM", ("ibm", "db2", "aix", "qradar"), "@IBM"),
    ("OpenVPN", ("openvpn",), "@OpenVPN"),
    ("Okta", ("okta",), "@Okta"),
    ("Cloudflare", ("cloudflare",), "@Cloudflare"),
    ("NVIDIA", ("nvidia",), "@NVIDIA"),
    ("GeoServer", ("geoserver",), "@GeoServer"),
    ("FBI", ("fbi",), "@FBI"),
]


@dataclasses.dataclass
class IntelItem:
    uid: str
    source: str
    title: str
    url: str
    published_at: datetime
    published_is_date_only: bool
    summary: str
    severity: str
    cves: list[str]
    vendor: str
    actively_exploited: bool
    ransomware_linked: bool
    domain: str
    raw_meta: dict[str, Any] = dataclasses.field(default_factory=dict)
    score: int = 0
    score_breakdown: dict[str, int] = dataclasses.field(default_factory=dict)


def clean_html_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = TAG_RE.sub(" ", text)
    text = text.replace("\xa0", " ")
    text = WS_RE.sub(" ", text).strip()
    text = re.sub(r"\s*The post\b.+?\bappeared first on\b.*$", "", text, flags=re.IGNORECASE).strip()
    return text


def extract_cves(*texts: str) -> list[str]:
    found: set[str] = set()
    for text in texts:
        if not text:
            continue
        for match in CVE_RE.findall(text):
            found.add(match.upper())
    return sorted(found)


def make_uid(source: str, canonical_key: str) -> str:
    digest = hashlib.sha256(f"{source.lower()}|{canonical_key.strip().lower()}".encode("utf-8")).hexdigest()
    return f"{re.sub(r'[^a-z0-9]+', '_', source.lower()).strip('_')}_{digest[:16]}"


def parse_datetime_utc(raw: str | None) -> tuple[datetime | None, bool]:
    """Parse RFC-2822, ISO-8601, or human date string to UTC datetime + date_only flag."""
    if not raw:
        return None, False
    val = raw.strip()

    # Exact YYYY-MM-DD (date-only)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
        dt = datetime.strptime(val, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return dt, True

    # Month D, YYYY (e.g. "December 6, 2026")
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            dt = datetime.strptime(val, fmt).replace(tzinfo=timezone.utc)
            return dt, True
        except ValueError:
            pass

    # ISO-8601 (handles +0000 and Z)
    iso_candidate = val
    if iso_candidate.endswith("Z"):
        iso_candidate = iso_candidate[:-1] + "+00:00"
    iso_candidate = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", iso_candidate)
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc), False
    except ValueError:
        pass

    # RFC-2822 (RSS pubDate)
    try:
        dt = email.utils.parsedate_to_datetime(val)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc), False
    except Exception:  # noqa: BLE001
        pass

    return None, False


def _keyword_matches(text_lower: str, keyword: str) -> bool:
    kw = keyword.strip().lower()
    if not kw:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text_lower) is not None


def infer_vendor(source: str, title: str, summary: str, explicit_vendor: str = "") -> str:
    if explicit_vendor and explicit_vendor.strip():
        return explicit_vendor.strip()
    title_low = (title or "").lower()
    summary_low = (summary or "").lower()

    # Pass 1: Match vendor strictly in the headline/title first (highest precision)
    for name, keywords, _ in VENDOR_CATALOG:
        if name in ("Qatar NCSA", "UK NCSC", "CISA") and source != name:
            continue
        if any(_keyword_matches(title_low, kw) for kw in keywords):
            return name

    # Pass 2: Fall back to summary body with word-boundary matching
    for name, keywords, _ in VENDOR_CATALOG:
        if name in ("Qatar NCSA", "UK NCSC", "CISA") and source != name:
            continue
        if any(_keyword_matches(summary_low, kw) for kw in keywords):
            return name

    if source in ("Qatar NCSA", "Cisco PSIRT", "Microsoft MSRC", "UK NCSC", "CISA KEV"):
        return source.split()[0] if source != "Qatar NCSA" else "Qatar NCSA"
    return "Enterprise Security"


def infer_severity(title: str, summary: str, explicit: str = "", source: str = "") -> str:
    exp = (explicit or "").strip().lower()
    if "crit" in exp:
        return "Critical"
    if "high" in exp:
        return "High"
    if "med" in exp:
        return "Medium"

    hay = f"{title} {summary}".lower()
    if source == "CISA KEV":
        return "Critical"
    if any(k in hay for k in ("zero-day", "0-day", "actively exploited", "plc2shell", "unauthenticated remote code", "critical", "cvss 9.", "cvss 10")):
        return "Critical"
    if any(k in hay for k in ("remote code execution", "rce", "authentication bypass", "command injection", "privilege escalation", "high-severity", "high severity", "autonomous ai", "post-quantum", "distrust")):
        return "High"
    if source == "UK NCSC":
        return "Strategic"
    return "Medium"


def detect_actively_exploited(source: str, title: str, summary: str) -> bool:
    if source == "CISA KEV":
        return True
    hay = f"{title} {summary}".lower()
    return any(
        phrase in hay
        for phrase in (
            "actively exploited",
            "under active exploitation",
            "exploited in the wild",
            "in-the-wild exploitation",
            "zero-day",
            "0-day",
            "known exploited",
        )
    )


def classify_domain(source: str, title: str, summary: str, vendor: str) -> str:
    hay = f"{title} {summary} {vendor}".lower()
    if any(k in hay for k in ("codesys", "plc", "plc2shell", "scada", "ics", "ot ", "industrial control", "siemens", "operational technology")):
        return "ics_ot_critical_infra"
    if any(k in hay for k in ("post-quantum", "pqc", "cryptograph", "p-256", "ca key", "autonomous ai", "ai's", "ai-driven", "artificial intelligence", "quantum")):
        return "ai_crypto_quantum"
    if any(k in hay for k in ("azure", "entra", "apim", "api management", "pingidm", "ping identity", "okta", "iam", "active directory", "m365", "cloud", "aws", "gcp", "saas", "oauth", "sso")):
        return "cloud_identity_iam"
    if any(k in hay for k in ("cisco", "juniper", "fortinet", "fortiweb", "fortios", "palo alto", "pan-os", "f5", "vpn", "openvpn", "firewall", "router", "sd-wan", "dns", "dnssec", "bind 9", "catalyst", "ise", "watchguard")):
        return "network_edge_security"
    if source == "Qatar NCSA":
        return "qatar_gcc_advisory"
    return "endpoint_enterprise_app"


def fetch_url_text(url: str, *, timeout: int = 20, headers: dict[str, str] | None = None) -> str:
    req = urllib.request.Request(url, headers=headers or HTTP_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# 8 Live Intelligence Scanners
# ---------------------------------------------------------------------------

def scan_qatar_ncsa(max_cards: int = 12, enrich_top: int = 3) -> tuple[list[IntelItem], dict[str, Any]]:
    """Scan Qatar National Cyber Security Agency (ncsa.gov.qa) via Playwright Chromium."""
    base_url = "https://ncsa.gov.qa"
    advisories_url = f"{base_url}/en/media/cybersecurity-advisories"
    items: list[IntelItem] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=BROWSER_UA,
            viewport={"width": 1280, "height": 900},
        )
        page = context.new_page()
        page.goto(advisories_url, wait_until="domcontentloaded", timeout=35000)
        page.wait_for_selector(".app-advisory-card a", timeout=20000)
        page.wait_for_timeout(1500)

        cards = page.evaluate(
            """(limit) => {
                return Array.from(document.querySelectorAll('.app-advisory-card')).slice(0, limit).map(card => {
                    const a = card.querySelector('a');
                    const h = card.querySelector('h1,h2,h3,h4,h5,h6');
                    const ps = Array.from(card.querySelectorAll('p')).map(x => (x.innerText || '').trim()).filter(Boolean);
                    const spans = Array.from(card.querySelectorAll('span')).map(x => (x.innerText || '').trim()).filter(Boolean);
                    return {
                        href: a ? a.getAttribute('href') : '',
                        title: h ? (h.innerText || '').trim() : '',
                        summary: ps.join(' '),
                        spans: spans,
                    };
                });
            }""",
            max_cards,
        )

        # Optionally enrich the top N newest advisories with full detail text (CVEs + workaround)
        for idx, card in enumerate(cards):
            href = (card.get("href") or "").strip()
            if not href:
                continue
            full_url = urllib.parse.urljoin(base_url, href)
            title = clean_html_text(card.get("title"))
            summary = clean_html_text(card.get("summary"))
            if not title:
                continue

            spans = card.get("spans") or []
            pub_dt = None
            is_date_only = True
            severity_raw = ""
            audience = ""
            for sp in spans:
                sp_clean = WS_RE.sub(" ", sp).strip()
                if pub_dt is None:
                    dt_try, d_only = parse_datetime_utc(sp_clean)
                    if dt_try is not None:
                        pub_dt, is_date_only = dt_try, d_only
                        continue
                low = sp_clean.lower()
                if low in ("critical", "high", "medium", "low"):
                    severity_raw = sp_clean
                elif "severity rating" in low:
                    for sev_word in ("Critical", "High", "Medium", "Low"):
                        if sev_word.lower() in low:
                            severity_raw = sev_word
                            break
                elif low in ("corporate", "individual", "government"):
                    audience = sp_clean

            if pub_dt is None:
                pub_dt = datetime.now(timezone.utc)
                is_date_only = True

            detail_paragraphs: list[str] = []
            workaround = ""
            if idx < enrich_top:
                try:
                    page.goto(full_url, wait_until="domcontentloaded", timeout=25000)
                    page.wait_for_timeout(2000)
                    raw_lines = page.evaluate(
                        """() => Array.from(document.querySelectorAll('p, li'))
                            .map(el => (el.innerText || '').trim())
                            .filter(t => t.length > 35 && !t.includes('Accept All') && !t.includes('All Rights Reserved') && !t.includes('Wadi Al Sail'))"""
                    )
                    seen_lines: set[str] = set()
                    for line in raw_lines:
                        norm = clean_html_text(line)
                        if norm and norm not in seen_lines:
                            seen_lines.add(norm)
                            detail_paragraphs.append(norm)
                            if "workaround" in norm.lower() or "restrict network access" in norm.lower():
                                workaround = norm
                except Exception:  # noqa: BLE001
                    pass

            combined_text = " ".join([summary] + detail_paragraphs[:4]).strip()
            cves = extract_cves(title, combined_text)
            vendor = infer_vendor("Qatar NCSA", title, combined_text)
            severity = infer_severity(title, combined_text, explicit=severity_raw, source="Qatar NCSA")
            actively_exploited = detect_actively_exploited("Qatar NCSA", title, combined_text)
            domain = classify_domain("Qatar NCSA", title, combined_text, vendor)
            advisory_id = href.rstrip("/").split("/")[-1]

            items.append(
                IntelItem(
                    uid=make_uid("Qatar NCSA", advisory_id or full_url),
                    source="Qatar NCSA",
                    title=title,
                    url=full_url,
                    published_at=pub_dt,
                    published_is_date_only=is_date_only,
                    summary=combined_text or summary,
                    severity=severity,
                    cves=cves,
                    vendor=vendor,
                    actively_exploited=actively_exploited,
                    ransomware_linked="ransomware" in combined_text.lower(),
                    domain=domain,
                    raw_meta={
                        "advisory_id": f"NCSA-{advisory_id}",
                        "audience": audience or "Corporate",
                        "workaround": workaround,
                        "detail_paragraphs": detail_paragraphs[:5],
                    },
                )
            )

        browser.close()

    return items, {"status": "ok", "fetched": len(items), "method": "playwright"}


def scan_cisco_psirt(limit: int = 25) -> tuple[list[IntelItem], dict[str, Any]]:
    """Scan Cisco PSIRT structured JSON API with RSS fallback."""
    api_url = (
        "https://sec.cloudapps.cisco.com/security/center/publicationService.x"
        f"?criteria=exact&cves=&keyword=&last_published_date=&limit={limit}&offset=0"
        "&publicationTypeIDs=1,3&securityImpactRatings=&sort=-day_sir&title="
    )
    items: list[IntelItem] = []
    try:
        payload = json.loads(fetch_url_text(api_url))
        for entry in payload if isinstance(payload, list) else []:
            title = clean_html_text(entry.get("title"))
            url = (entry.get("url") or "").strip()
            if not title or not url:
                continue
            pub_dt, d_only = parse_datetime_utc(entry.get("lastPublished") or entry.get("firstPublished"))
            if pub_dt is None:
                continue
            summary = clean_html_text(entry.get("summary"))
            cves = extract_cves(str(entry.get("cve") or ""), title, summary)
            severity = infer_severity(title, summary, explicit=str(entry.get("severity") or ""), source="Cisco PSIRT")
            adv_id = str(entry.get("identifier") or url)
            items.append(
                IntelItem(
                    uid=make_uid("Cisco PSIRT", adv_id),
                    source="Cisco PSIRT",
                    title=title,
                    url=url,
                    published_at=pub_dt,
                    published_is_date_only=d_only,
                    summary=summary,
                    severity=severity,
                    cves=cves,
                    vendor="Cisco",
                    actively_exploited=detect_actively_exploited("Cisco PSIRT", title, summary),
                    ransomware_linked="ransomware" in summary.lower(),
                    domain=classify_domain("Cisco PSIRT", title, summary, "Cisco"),
                    raw_meta={
                        "advisory_id": adv_id,
                        "workarounds": entry.get("workarounds"),
                        "status": entry.get("status"),
                        "cisco_bug_id": entry.get("ciscoBugId"),
                    },
                )
            )
        return items, {"status": "ok", "fetched": len(items), "method": "json_api"}
    except Exception:  # noqa: BLE001
        rss_url = "https://sec.cloudapps.cisco.com/security/center/psirtrss20/CiscoSecurityAdvisory.xml"
        xml_text = fetch_url_text(rss_url)
        items = _parse_standard_rss("Cisco PSIRT", xml_text, default_vendor="Cisco", limit=limit)
        return items, {"status": "ok", "fetched": len(items), "method": "rss_fallback"}


def scan_microsoft_msrc(limit: int = 80) -> tuple[list[IntelItem], dict[str, Any]]:
    """Scan Microsoft MSRC Security Update Guide RSS, prioritizing current/material CVEs."""
    url = "https://api.msrc.microsoft.com/update-guide/rss"
    xml_text = fetch_url_text(url).lstrip("\ufeff")
    root = ET.fromstring(xml_text)
    current_year = datetime.now(timezone.utc).year
    items: list[IntelItem] = []

    raw_nodes = root.findall(".//item")
    parsed_pairs: list[tuple[datetime, ET.Element]] = []
    for node in raw_nodes:
        dt, _ = parse_datetime_utc(node.findtext("pubDate"))
        if dt is not None:
            parsed_pairs.append((dt, node))

    parsed_pairs.sort(key=lambda pair: pair[0], reverse=True)

    for pub_dt, node in parsed_pairs[:limit]:
        title = clean_html_text(node.findtext("title"))
        link = (node.findtext("link") or "").strip()
        desc = clean_html_text(node.findtext("description"))
        if not title or not link:
            continue
        cves = extract_cves(title, desc)
        # Filter out trivial metadata bumps on legacy pre-(current_year-1) CVEs
        if cves and desc.lower().strip(".") in ("information published", "revision"):
            cve_years = [int(c.split("-")[1]) for c in cves if len(c.split("-")) >= 2 and c.split("-")[1].isdigit()]
            if cve_years and max(cve_years) < current_year - 1:
                continue

        severity = infer_severity(title, desc, source="Microsoft MSRC")
        items.append(
            IntelItem(
                uid=make_uid("Microsoft MSRC", cves[0] if cves else link),
                source="Microsoft MSRC",
                title=title,
                url=link,
                published_at=pub_dt,
                published_is_date_only=False,
                summary=desc if desc.lower().strip(".") != "information published" else title,
                severity=severity,
                cves=cves,
                vendor="Microsoft",
                actively_exploited=detect_actively_exploited("Microsoft MSRC", title, desc),
                ransomware_linked="ransomware" in desc.lower(),
                domain=classify_domain("Microsoft MSRC", title, desc, "Microsoft"),
                raw_meta={"advisory_id": cves[0] if cves else link.rstrip("/").split("/")[-1]},
            )
        )

    return items, {"status": "ok", "fetched": len(items), "method": "rss"}


def scan_uk_ncsc() -> tuple[list[IntelItem], dict[str, Any]]:
    """Scan UK NCSC all-rss-feed and report-rss-feed."""
    feeds = [
        "https://www.ncsc.gov.uk/api/1/services/v1/all-rss-feed.xml",
        "https://www.ncsc.gov.uk/api/1/services/v1/report-rss-feed.xml",
    ]
    seen_urls: set[str] = set()
    items: list[IntelItem] = []
    for feed_url in feeds:
        xml_text = fetch_url_text(feed_url).lstrip("\ufeff")
        for item in _parse_standard_rss("UK NCSC", xml_text, default_vendor="UK NCSC", limit=20):
            if item.url not in seen_urls:
                seen_urls.add(item.url)
                items.append(item)
    return items, {"status": "ok", "fetched": len(items), "method": "rss"}


def scan_cisa_kev(limit: int = 30) -> tuple[list[IntelItem], dict[str, Any]]:
    """Scan CISA Known Exploited Vulnerabilities JSON catalog."""
    url = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
    data = json.loads(fetch_url_text(url))
    vulns = data.get("vulnerabilities") or []
    vulns_sorted = sorted(vulns, key=lambda v: str(v.get("dateAdded") or ""), reverse=True)
    items: list[IntelItem] = []

    for v in vulns_sorted[:limit]:
        cve_id = str(v.get("cveID") or "").strip().upper()
        vendor = str(v.get("vendorProject") or "").strip()
        product = str(v.get("product") or "").strip()
        vuln_name = clean_html_text(v.get("vulnerabilityName") or f"{vendor} {product} {cve_id}")
        short_desc = clean_html_text(v.get("shortDescription"))
        req_action = clean_html_text(v.get("requiredAction"))
        notes = str(v.get("notes") or "")
        due_date = str(v.get("dueDate") or "").strip()
        date_added = str(v.get("dateAdded") or "").strip()

        pub_dt, d_only = parse_datetime_utc(date_added)
        if pub_dt is None:
            continue

        # Prefer official vendor / MSRC / NVD reference from notes if present
        note_urls = re.findall(r"https?://[^\s;]+", notes)
        canonical_url = (
            next((u for u in note_urls if "cisa.gov/news-events/directives" not in u and "nvd.nist.gov" not in u), None)
            or f"https://www.cisa.gov/known-exploited-vulnerabilities-catalog?search_api_fulltext={cve_id}"
        )

        title = f"CISA KEV: {vuln_name} ({cve_id})" if cve_id and cve_id not in vuln_name else f"CISA KEV: {vuln_name}"
        ransomware = str(v.get("knownRansomwareCampaignUse") or "").strip().lower() == "known"
        inferred_vendor = infer_vendor("CISA KEV", title, short_desc, explicit_vendor=vendor)
        domain = classify_domain("CISA KEV", title, f"{product} {short_desc}", inferred_vendor)

        items.append(
            IntelItem(
                uid=make_uid("CISA KEV", cve_id or title),
                source="CISA KEV",
                title=title,
                url=canonical_url,
                published_at=pub_dt,
                published_is_date_only=d_only,
                summary=short_desc,
                severity="Critical",
                cves=[cve_id] if cve_id else extract_cves(title, short_desc),
                vendor=inferred_vendor,
                actively_exploited=True,
                ransomware_linked=ransomware,
                domain=domain,
                raw_meta={
                    "advisory_id": cve_id,
                    "product": product,
                    "due_date": due_date,
                    "required_action": req_action,
                    "forensic_triage": str(v.get("forensicTriage") or ""),
                    "known_ransomware": str(v.get("knownRansomwareCampaignUse") or "Unknown"),
                    "cwes": v.get("cwes") or [],
                    "catalog_released": data.get("dateReleased"),
                },
            )
        )

    return items, {"status": "ok", "fetched": len(items), "method": "json_catalog"}


def _parse_standard_rss(
    source_name: str,
    xml_text: str,
    *,
    default_vendor: str = "",
    limit: int = 25,
) -> list[IntelItem]:
    root = ET.fromstring(xml_text.lstrip("\ufeff"))
    items: list[IntelItem] = []
    for node in root.findall(".//item")[:limit]:
        title = clean_html_text(node.findtext("title"))
        link = (node.findtext("link") or "").strip()
        desc = clean_html_text(node.findtext("description"))
        if not title or not link:
            continue
        pub_dt, d_only = parse_datetime_utc(node.findtext("pubDate"))
        if pub_dt is None:
            continue

        cves = extract_cves(title, desc)
        vendor = infer_vendor(source_name, title, desc, explicit_vendor=default_vendor)
        severity = infer_severity(title, desc, source=source_name)
        actively_exploited = detect_actively_exploited(source_name, title, desc)
        domain = classify_domain(source_name, title, desc, vendor)

        items.append(
            IntelItem(
                uid=make_uid(source_name, link),
                source=source_name,
                title=title,
                url=link,
                published_at=pub_dt,
                published_is_date_only=d_only,
                summary=desc or title,
                severity=severity,
                cves=cves,
                vendor=vendor,
                actively_exploited=actively_exploited,
                ransomware_linked="ransomware" in f"{title} {desc}".lower(),
                domain=domain,
                raw_meta={},
            )
        )
    return items


def scan_bleepingcomputer() -> tuple[list[IntelItem], dict[str, Any]]:
    """Scan BleepingComputer RSS gracefully (never attempts to bypass WAF/challenges)."""
    url = "https://www.bleepingcomputer.com/feed/"
    try:
        xml_text = fetch_url_text(url, timeout=15)
        items = _parse_standard_rss("BleepingComputer", xml_text, limit=20)
        return items, {"status": "ok", "fetched": len(items), "method": "rss"}
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429, 503):
            return [], {"status": "waf_blocked", "fetched": 0, "http_status": exc.code}
        raise


def scan_the_hacker_news() -> tuple[list[IntelItem], dict[str, Any]]:
    url = "https://feeds.feedburner.com/TheHackersNews"
    xml_text = fetch_url_text(url, timeout=18)
    items = _parse_standard_rss("The Hacker News", xml_text, limit=20)
    return items, {"status": "ok", "fetched": len(items), "method": "rss"}


def scan_securityweek() -> tuple[list[IntelItem], dict[str, Any]]:
    url = "https://www.securityweek.com/feed/"
    xml_text = fetch_url_text(url, timeout=18)
    items = _parse_standard_rss("SecurityWeek", xml_text, limit=20)
    return items, {"status": "ok", "fetched": len(items), "method": "rss"}


def scan_all_sources() -> tuple[list[IntelItem], dict[str, dict[str, Any]]]:
    scanners = [
        ("Qatar NCSA", scan_qatar_ncsa),
        ("Cisco PSIRT", scan_cisco_psirt),
        ("Microsoft MSRC", scan_microsoft_msrc),
        ("UK NCSC", scan_uk_ncsc),
        ("CISA KEV", scan_cisa_kev),
        ("BleepingComputer", scan_bleepingcomputer),
        ("The Hacker News", scan_the_hacker_news),
        ("SecurityWeek", scan_securityweek),
    ]
    all_items: list[IntelItem] = []
    telemetry: dict[str, dict[str, Any]] = {}

    for name, fn in scanners:
        try:
            src_items, meta = fn()
            all_items.extend(src_items)
            telemetry[name] = meta
            print(f"[SCAN] {name:18s} -> {meta.get('status')} ({len(src_items)} items)")
        except Exception as exc:  # noqa: BLE001
            telemetry[name] = {"status": "error", "fetched": 0, "error": str(exc)[:220]}
            print(f"[SCAN] {name:18s} -> ERROR: {exc}", file=sys.stderr)

    return all_items, telemetry


# ---------------------------------------------------------------------------
# Ledger & Gap-Free Cutoff Management
# ---------------------------------------------------------------------------

def load_ledger(path: Path = LEDGER_PATH) -> dict[str, Any]:
    if not path.exists():
        return {
            "version": 1,
            "last_successful_scan_utc": None,
            "last_published_at_utc": None,
            "lookback_overlap_minutes": 15,
            "total_runs": 0,
            "published_items": [],
            "seen_uids": {},
            "recent_runs": [],
        }
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    data.setdefault("version", 1)
    data.setdefault("lookback_overlap_minutes", 15)
    data.setdefault("total_runs", 0)
    data.setdefault("published_items", [])
    data.setdefault("seen_uids", {})
    data.setdefault("recent_runs", [])
    return data


def save_ledger(ledger: dict[str, Any], path: Path = LEDGER_PATH) -> None:
    # Prune seen_uids older than 90 days to keep ledger compact
    cutoff_prune = datetime.now(timezone.utc) - timedelta(days=90)
    pruned_seen: dict[str, str] = {}
    for uid, ts in (ledger.get("seen_uids") or {}).items():
        dt, _ = parse_datetime_utc(ts)
        if dt is None or dt >= cutoff_prune:
            pruned_seen[uid] = ts
    ledger["seen_uids"] = pruned_seen
    ledger["recent_runs"] = (ledger.get("recent_runs") or [])[-50:]
    ledger["published_items"] = (ledger.get("published_items") or [])[-500:]

    with open(path, "w", encoding="utf-8") as fh:
        json.dump(ledger, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def compute_gap_free_cutoff(
    ledger: dict[str, Any],
    now_utc: datetime,
    initial_lookback_hours: int = 48,
) -> datetime:
    last_scan_str = ledger.get("last_successful_scan_utc")
    overlap_min = int(ledger.get("lookback_overlap_minutes") or 15)
    if last_scan_str:
        last_dt, _ = parse_datetime_utc(last_scan_str)
        if last_dt is not None:
            return last_dt - timedelta(minutes=overlap_min)
    return now_utc - timedelta(hours=initial_lookback_hours)


def is_within_cutoff(item: IntelItem, cutoff_utc: datetime, seen_uids: dict[str, str]) -> bool:
    if item.published_is_date_only:
        # Date-only feeds (Qatar NCSA, CISA KEV) lack HH:MM; include from cutoff date - 1 day
        min_date: date = (cutoff_utc - timedelta(days=1)).date()
        if item.published_at.date() < min_date:
            return False
        return True
    return item.published_at >= cutoff_utc


# ---------------------------------------------------------------------------
# VTT 100-Point Executive Rubric (Strict >= 90/100)
# Evidence 30 | Operational Impact 25 | Leadership Relevance 20 | Recency 15 | Practical Value 10
# ---------------------------------------------------------------------------

def score_item(
    item: IntelItem,
    now_utc: datetime,
    corroboration_counts: dict[str, int],
) -> tuple[int, dict[str, int]]:
    text = f"{item.title} {item.summary}".lower()

    # Multi-source corroboration signal
    corroborated = any(corroboration_counts.get(cve, 0) > 1 for cve in item.cves)
    if not corroborated and "plc2shell" in text and corroboration_counts.get("PLC2SHELL", 0) > 1:
        corroborated = True

    # 1. Evidence & Primary Source Authority (0-30)
    if item.source in ("Qatar NCSA", "CISA KEV", "Cisco PSIRT", "Microsoft MSRC", "UK NCSC"):
        evidence = 27
        if item.cves or item.raw_meta.get("advisory_id"):
            evidence = 29
        if corroborated or item.source in ("Qatar NCSA", "CISA KEV"):
            evidence = 30
    else:
        evidence = 20
        if item.cves or any(t in text for t in ("fbi", "cisa", "ncsc", "ncsa", "google", "microsoft", "cisco", "nist", "sec filing", "8-k", "confirmed")):
            evidence = 24
        if corroborated:
            evidence = min(30, evidence + 4)

    # 2. Operational Impact & Exploitation Status (0-25)
    if item.actively_exploited:
        operational_impact = 24
    elif item.severity == "Critical":
        operational_impact = 22
    elif item.severity == "High":
        operational_impact = 18
    elif item.severity == "Strategic":
        operational_impact = 17
    elif any(t in text for t in ("took systems offline", "systems offline", "forced offline", "ransomware", "force majeure", "outage")):
        operational_impact = 19
    else:
        operational_impact = 12

    if any(t in text for t in ("remote code execution", "unauthenticated", "zero-day", "0-day", "command injection", "authentication bypass", "secrets-management", "plc2shell", "catastrophic", "distrust")):
        operational_impact = min(25, operational_impact + 3)
    if item.ransomware_linked:
        operational_impact = min(25, operational_impact + 2)

    # 3. Leadership Relevance — CIO/CTO/CISO/Architect & Qatar/GCC (0-20)
    if item.source == "Qatar NCSA":
        leadership_relevance = 20
    elif item.source == "CISA KEV":
        leadership_relevance = 19
    elif item.source in ("Cisco PSIRT", "Microsoft MSRC", "UK NCSC"):
        leadership_relevance = 18
    else:
        leadership_relevance = 14

    enterprise_boost_terms = (
        "cisco", "microsoft", "azure", "entra", "aws", "palo alto", "fortinet",
        "juniper", "vmware", "broadcom", "codesys", "plc", "scada", "ics",
        "critical infrastructure", "pingidm", "ping identity", "active directory",
        "post-quantum", "cryptograph", "autonomous ai", "fbi", "cisa", "ncsc",
        "qatar", "gcc", "middle east", "siemens", "f5", "checkpoint", "crowdstrike",
        "veeam", "geoserver", "watchguard", "openvpn", "bind 9", "apache tomcat",
    )
    if any(t in text for t in enterprise_boost_terms):
        leadership_relevance = min(20, leadership_relevance + 2)

    # Down-rank narrow consumer / non-enterprise WordPress plugin advisories
    if any(t in text for t in ("wordpress", "wp file manager", "wp rocket", "openoffice", "android consumer")):
        leadership_relevance = max(8, leadership_relevance - 8)

    # 4. Recency (0-15)
    age_hours = max(0.0, (now_utc - item.published_at).total_seconds() / 3600.0)
    if item.published_is_date_only:
        day_delta = (now_utc.date() - item.published_at.date()).days
        if day_delta <= 0:
            recency = 15
        elif day_delta == 1:
            recency = 14
        elif day_delta <= 2:
            recency = 12
        elif day_delta <= 4:
            recency = 10
        else:
            recency = 6
    else:
        if age_hours <= 6:
            recency = 15
        elif age_hours <= 24:
            recency = 14
        elif age_hours <= 48:
            recency = 12
        elif age_hours <= 72:
            recency = 10
        else:
            recency = 6

    # 5. Practical Value for Defensive Action (0-10)
    practical_value = 7
    if any(
        t in text
        for t in (
            "patch", "mitigation", "workaround", "upgrade", "rotate", "bod 26-04",
            "segmentation", "firewall", "migration", "forensic", "sla", "guidelines",
            "distrust", "remediation", "urgent action", "critical infrastructure",
            "update", "advisory",
        )
    ):
        practical_value = 9
    if item.source in ("Qatar NCSA", "CISA KEV") or item.raw_meta.get("required_action") or item.raw_meta.get("workaround"):
        practical_value = 10

    # Roundup / digest / unverified allegation / trivial stub penalties
    penalty = 0
    if any(pat in item.title.lower() for pat in ROUNDUP_PATTERNS):
        penalty += 20
    if item.source == "Microsoft MSRC" and item.summary.strip().lower().strip(".") in ("information published", item.title.lower()):
        penalty += 12

    total = max(0, min(100, evidence + operational_impact + leadership_relevance + recency + practical_value - penalty))
    breakdown = {
        "evidence": evidence,
        "operational_impact": operational_impact,
        "leadership_relevance": leadership_relevance,
        "recency": recency,
        "practical_value": practical_value,
        "penalty": -penalty,
    }
    return total, breakdown


# ---------------------------------------------------------------------------
# Duplicate Detection (Local Ledger + Live Buffer Channel History)
# ---------------------------------------------------------------------------

def _tokenize_for_dedupe(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9][a-z0-9\-]{2,}", (text or "").lower())
    return {t for t in tokens if t not in STOPWORDS and not t.isdigit()}


def check_duplicate(
    item: IntelItem,
    ledger: dict[str, Any],
    buffer_posts: list[dict[str, Any]],
) -> tuple[bool, str]:
    """Return (is_duplicate, reason) across ledger.json and live Buffer posts."""
    item_cves = set(item.cves)
    item_adv_id = str(item.raw_meta.get("advisory_id") or "").strip().lower()
    item_tokens = _tokenize_for_dedupe(f"{item.title} {item.vendor}")
    item_ext_tokens = _tokenize_for_dedupe(f"{item.title} {item.vendor} {item.summary[:220]}")

    # 1. Check local ledger published_items
    for pub in ledger.get("published_items") or []:
        if pub.get("uid") == item.uid:
            return True, f"ledger uid match ({item.uid})"
        if pub.get("url") and pub.get("url").strip().lower() == item.url.strip().lower():
            return True, f"ledger URL match ({item.url})"
        pub_cves = set(pub.get("cves") or [])
        overlap_cves = item_cves & pub_cves
        if overlap_cves:
            return True, f"ledger CVE overlap ({', '.join(sorted(overlap_cves))})"
        pub_tokens = _tokenize_for_dedupe(str(pub.get("title") or ""))
        if item_tokens and pub_tokens:
            union = item_tokens | pub_tokens
            inter = item_tokens & pub_tokens
            min_ratio = len(inter) / max(1, min(len(item_tokens), len(pub_tokens)))
            if (
                len(inter) >= 4
                or (len(inter) >= 3 and min_ratio >= 0.70)
                or (len(union) > 0 and (len(inter) / len(union)) >= 0.48)
            ):
                return True, f"ledger topic overlap ({', '.join(sorted(inter)[:5])})"

    # 2. Check live Buffer posts on Org 6a24471ec35a1b9f38b08a7a / Channel 6adddd022f1f5ed648c718d5
    for post in buffer_posts:
        post_text = str(post.get("text") or "")
        post_low = post_text.lower()
        post_id = str(post.get("id") or "unknown")

        if item.url.strip().lower() in post_low:
            return True, f"Buffer post {post_id} already links URL"
        if item_adv_id and len(item_adv_id) >= 6 and item_adv_id in post_low:
            return True, f"Buffer post {post_id} already references {item_adv_id}"

        post_cves = set(extract_cves(post_text))
        overlap_cves = item_cves & post_cves
        if overlap_cves:
            return True, f"Buffer post {post_id} already covers {', '.join(sorted(overlap_cves))}"

        # Compare headline/vendor tokens against first 650 chars (headline + intro + CVE context)
        post_head_tokens = _tokenize_for_dedupe(post_text[:650])
        if item_tokens and post_head_tokens:
            inter = item_tokens & post_head_tokens
            ratio = len(inter) / max(1, min(len(item_tokens), len(post_head_tokens)))
            if (len(inter) >= 4 and ratio >= 0.50) or (len(inter) >= 3 and len(item_tokens) <= 5 and ratio >= 0.70):
                return True, f"Buffer post {post_id} topic similarity ({', '.join(sorted(inter)[:5])})"

        if item_ext_tokens and post_head_tokens:
            inter_ext = item_ext_tokens & post_head_tokens
            ext_ratio = len(inter_ext) / max(1, len(item_ext_tokens))
            if len(inter_ext) >= 5 and ext_ratio >= 0.45:
                return True, f"Buffer post {post_id} summary similarity ({', '.join(sorted(inter_ext)[:5])})"

    return False, ""


# ---------------------------------------------------------------------------
# Domain-Tailored Executive Copywriting + Bento Payload Generation
# ---------------------------------------------------------------------------

DOMAIN_PROFILES: dict[str, dict[str, Any]] = {
    "ics_ot_critical_infra": {
        "emoji": "🏭",
        "badge": "OT / ICS ALERT",
        "risk_title": "OT / ICS EXPOSURE",
        "action_title": "CISO / OT ACTIONS",
        "takeaway_label": "VINAY'S TAKE",
        "hook_prefix": "Industrial control environments cannot afford unauthenticated remote code execution.",
        "actions": [
            "Inventory all exposed industrial runtime controllers and engineering workstations now.",
            "Enforce Purdue-level firewall segmentation restricting protocol ports to trusted hosts.",
            "Apply vendor patches under NCSA/CISA SLAs and verify manual operational fallbacks.",
            "Monitor OT east-west telemetry and restrict vendor access to MFA-enforced jump hosts.",
        ],
        "question": "How rapidly can your OT security teams isolate vulnerable PLC/ICS runtimes without interrupting plant operations?",
        "hashtags": ["#OTSecurity", "#ICSSecurity", "#CriticalInfrastructure", "#IndustrialCybersecurity", "#QatarTech", "#CISO", "#CyberSecurity", "#VinaysTakeOnTech"],
    },
    "qatar_gcc_advisory": {
        "emoji": "🇶🇦",
        "badge": "QATAR NCSA ALERT",
        "risk_title": "ADVISORY FINDINGS",
        "action_title": "IMMEDIATE ACTIONS",
        "takeaway_label": "VINAY'S TAKE",
        "hook_prefix": "Qatar's National Cyber Security Agency has escalated a priority corporate advisory requiring board-level attention.",
        "actions": [
            "Map affected systems against Qatar NCSA Vulnerability Management Guidelines v1.0 SLAs.",
            "Deploy official vendor patches or documented compensating firewall controls today.",
            "Restrict internet-facing administrative planes and enforce phishing-resistant MFA.",
            "Activate SOC threat hunting for exploitation artifacts and verify incident escalation.",
        ],
        "question": "Are your vulnerability remediation SLAs aligned with Qatar NCSA's risk-based prioritization framework?",
        "hashtags": ["#QatarNCSA", "#QatarTech", "#GCCCyberSecurity", "#CyberResilience", "#CISO", "#CyberSecurity", "#InfoSec", "#VinaysTakeOnTech"],
    },
    "network_edge_security": {
        "emoji": "🛡️",
        "badge": "NETWORK & EDGE",
        "risk_title": "PERIMETER EXPOSURE",
        "action_title": "NETSEC ACTION PLAN",
        "takeaway_label": "VINAY'S TAKE",
        "hook_prefix": "Internet-facing network and security infrastructure remains the fastest entry point for enterprise intrusion.",
        "actions": [
            "Audit management interfaces and edge appliances for exposure and affected releases.",
            "Apply vendor security updates today and isolate admin planes to out-of-band networks.",
            "Inspect firewall, VPN, and AAA logs for anomalous sessions or unauthorized config drift.",
            "Enforce strict east-west segmentation so edge compromise cannot reach core VLANs.",
        ],
        "question": "How quickly can your NetSec team verify exposure and patch internet-facing network appliances across regional sites?",
        "hashtags": ["#NetworkSecurity", "#NetSec", "#ZeroTrust", "#EnterpriseSecurity", "#QatarTech", "#CISO", "#CyberSecurity", "#VinaysTakeOnTech"],
    },
    "cloud_identity_iam": {
        "emoji": "☁️",
        "badge": "CLOUD & IDENTITY",
        "risk_title": "CONTROL-PLANE RISK",
        "action_title": "IAM & CLOUD ACTIONS",
        "takeaway_label": "VINAY'S TAKE",
        "hook_prefix": "When cloud control planes or identity platforms are compromised, attackers bypass traditional network perimeters outright.",
        "actions": [
            "Audit affected cloud gateways, API management, and IAM servers for internet exposure.",
            "Apply vendor mitigations today and rotate potentially exposed keys, secrets, and tokens.",
            "Run forensic triage on admin audit logs to confirm zero unauthorized policy access.",
            "Enforce conditional access, short-lived tokens, and strict control-plane rate limits.",
        ],
        "question": "If an API gateway or identity server is compromised today, how fast can your team rotate secrets and prove zero lateral movement?",
        "hashtags": ["#CloudSecurity", "#IAM", "#IdentitySecurity", "#ZeroTrust", "#QatarTech", "#CISO", "#CyberSecurity", "#VinaysTakeOnTech"],
    },
    "ai_crypto_quantum": {
        "emoji": "🔐",
        "badge": "AI & CRYPTO STRATEGY",
        "risk_title": "STRATEGIC SHIFT",
        "action_title": "CIO / CISO ROADMAP",
        "takeaway_label": "VINAY'S TAKE",
        "hook_prefix": "Autonomous AI attacks and cryptographic trust shifts are compressing enterprise modernization timelines.",
        "actions": [
            "Build a live inventory of certificates, crypto dependencies, and AI-exposed workflows.",
            "Embed cryptographic agility and automated PKI rotation into 2026–2027 roadmaps.",
            "Stress-test SOC playbooks against machine-speed recon and autonomous exploitation.",
            "Replace static machine credentials with short-lived scoped tokens and gated AI ops.",
        ],
        "question": "Is cryptographic agility and AI-speed defense already funded in your 2027 security architecture roadmap?",
        "hashtags": ["#AISecurity", "#PostQuantum", "#Cryptography", "#CyberStrategy", "#QatarTech", "#CISO", "#CIO", "#VinaysTakeOnTech"],
    },
    "endpoint_enterprise_app": {
        "emoji": "🚨",
        "badge": "ENTERPRISE ADVISORY",
        "risk_title": "THREAT & IMPACT",
        "action_title": "CISO / CIO ACTIONS",
        "takeaway_label": "VINAY'S TAKE",
        "hook_prefix": "High-impact vulnerabilities in core enterprise platforms leave minimal window between disclosure and weaponization.",
        "actions": [
            "Run targeted CMDB and vulnerability scans to locate every exposed affected instance.",
            "Prioritize emergency patching or virtual WAF/IPS shielding for critical business assets.",
            "Hunt endpoint and server telemetry for indicators of unauthorized execution or access.",
            "Verify backups, isolate suspect hosts, and enforce phishing-resistant MFA for admins.",
        ],
        "question": "What is your current mean-time-to-remediate when a critical advisory hits core enterprise infrastructure?",
        "hashtags": ["#CyberSecurity", "#ThreatIntelligence", "#VulnerabilityManagement", "#InfoSec", "#QatarTech", "#CISO", "#EnterpriseIT", "#VinaysTakeOnTech"],
    },
}


def _extract_key_sentences(text: str, max_sentences: int = 6) -> list[str]:
    cleaned = clean_html_text(text)
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?])\s+", cleaned)
    result: list[str] = []
    seen_norm: set[str] = set()
    for part in parts:
        p = re.sub(r"^[•\-\*\u2022]+\s*", "", part.strip()).strip()
        if len(p) < 28:
            continue
        low = p.lower()
        if any(skip in low for skip in ("for more information", "see the details", "click here", "read more", "procedures in notification")):
            continue
        norm_key = re.sub(r"[^a-z0-9]+", "", low)[:60]
        if norm_key in seen_norm:
            continue
        seen_norm.add(norm_key)
        result.append(p)
        if len(result) >= max_sentences:
            break
    return result


def _collect_mentions(item: IntelItem) -> str:
    mentions: list[str] = []
    hay = f"{item.source} {item.vendor} {item.title}".lower()
    summary_low = (item.summary or "").lower()
    for name, keywords, handle in VENDOR_CATALOG:
        matched = (
            name.lower() == item.vendor.lower()
            or name.lower() == item.source.lower()
            or any(_keyword_matches(hay, kw) for kw in keywords)
            or (name not in ("Qatar NCSA", "UK NCSC", "CISA") and any(_keyword_matches(summary_low, kw) for kw in keywords))
        )
        if matched:
            for part in handle.split(" @"):
                h = part if part.startswith("@") else f"@{part}"
                if h not in mentions:
                    mentions.append(h)
        if len(mentions) >= 4:
            break
    return " ".join(mentions)


def _clean_action_text(raw: str) -> str:
    text = clean_html_text(raw)
    text = re.sub(r"^vendor workaround\s*:?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^[•\-\*\u2022]+\s*", "", text).strip()
    return text


def build_bento_payload(item: IntelItem, now_utc: datetime) -> dict[str, Any]:
    profile = DOMAIN_PROFILES.get(item.domain, DOMAIN_PROFILES["endpoint_enterprise_app"])
    ast_now = now_utc.astimezone(AST_TZ)
    date_label = ast_now.strftime("%d %b %Y · AST").upper()

    primary_cve = item.cves[0] if item.cves else (item.raw_meta.get("advisory_id") or item.vendor.upper())
    cve_sub = (
        f"+{len(item.cves) - 1} related CVEs" if len(item.cves) > 1
        else ("Active Exploitation" if item.actively_exploited else "Verified Advisory")
    )

    sev_sub = (
        f"Due {item.raw_meta['due_date']} (BOD 26-04)" if item.raw_meta.get("due_date")
        else ("Actively Exploited" if item.actively_exploited else "Immediate Patch Review")
    )

    source_short_map = {
        "Qatar NCSA": "QATAR NCSA",
        "Cisco PSIRT": "CISCO PSIRT",
        "Microsoft MSRC": "MSRC",
        "UK NCSC": "UK NCSC",
        "CISA KEV": "CISA KEV",
        "BleepingComputer": "BLEEPINGCOMP",
        "The Hacker News": "HACKER NEWS",
        "SecurityWeek": "SECURITYWEEK",
    }
    source_short = source_short_map.get(item.source, item.source.upper())
    source_sub = (
        f"{item.raw_meta.get('audience', 'Corporate')} Advisory"
        if item.source == "Qatar NCSA"
        else ("Primary Authority" if item.source in ("CISA KEV", "Cisco PSIRT", "Microsoft MSRC", "UK NCSC") else "Verified Intel")
    )

    sentences = _extract_key_sentences(item.summary, max_sentences=7)
    subtitle_src = sentences[0] if sentences else item.summary
    subtitle = trim_word_boundary(subtitle_src, 94)

    # Prefer distinct non-redundant sentences for the Bento risk card (skipping sentence 0 already shown in hero)
    candidate_risk_sents = sentences[1:] if len(sentences) >= 4 else sentences
    risk_bullets: list[str] = []
    for s in candidate_risk_sents:
        if any(s.lower().startswith(p) for p in ("apply vendor-recommended", "stakeholders are responsible", "where immediate remediation", "vendor workaround")):
            continue
        if len(s) <= 106:
            risk_bullets.append(s)
        else:
            risk_bullets.append(trim_word_boundary(s, 104))
        if len(risk_bullets) >= 3:
            break

    if len(risk_bullets) < 3:
        if item.cves and not any(item.cves[0] in b for b in risk_bullets):
            risk_bullets.append(f"Tracked under {', '.join(item.cves[:2])} impacting {item.vendor} environments.")
        if item.actively_exploited and len(risk_bullets) < 3:
            risk_bullets.append("Active exploitation confirmed; unpatched exposed assets face immediate risk.")
        while len(risk_bullets) < 3:
            risk_bullets.append(f"Verified {item.severity.lower()}-priority advisory published by {item.source}.")

    full_actions = list(profile["actions"])
    if item.raw_meta.get("workaround"):
        wa = _clean_action_text(str(item.raw_meta["workaround"]))
        if wa:
            full_actions[1] = wa
    elif item.raw_meta.get("due_date"):
        full_actions[0] = (
            f"Remediate or mitigate by {item.raw_meta['due_date']} under CISA BOD 26-04 and run forensic triage."
        )

    bento_actions = [trim_word_boundary(a, 104) for a in full_actions[:3]]

    if item.source == "Qatar NCSA":
        takeaway = (
            f"Qatar NCSA advises immediate patching under National Guidelines v1.0 and strict "
            f"segmentation for {item.vendor}."
        )
    elif item.source == "CISA KEV":
        takeaway = (
            f"Confirmed active exploitation in {item.vendor} {item.raw_meta.get('product', '')}. "
            f"Patch, rotate keys, and triage now."
        )
    else:
        takeaway = (
            f"CISOs and CIOs across Qatar & global enterprises should verify {item.vendor} "
            f"exposure and deploy controls today."
        )

    severity_badge = "ACTIVELY EXPLOITED" if (item.actively_exploited or item.source == "CISA KEV") else "CYBER ADVISORY"
    sev_upper = item.severity.upper()
    if item.actively_exploited or item.source == "CISA KEV":
        criticality_rating = 9.5
        criticality_label = "CRITICAL"
        patch_sla = "PATCH < 24H"
    elif sev_upper == "CRITICAL":
        criticality_rating = 9.0
        criticality_label = "CRITICAL"
        patch_sla = "PATCH < 24H"
    else:
        criticality_rating = 8.5
        criticality_label = "HIGH"
        patch_sla = "PATCH < 72H"

    _z_text = f"{item.title} {item.summary}".lower()
    is_zero_day = bool(re.search(r"\b(?:zero[-\s]?day|0[-\s]?day|publicly disclosed before|exploited in the wild)\b", _z_text))

    return {
        "is_zero_day": is_zero_day,
        "severity": severity_badge,
        "criticality_label": criticality_label,
        "criticality_rating": criticality_rating,
        "patch_sla": patch_sla,
        "domain_badge": profile["badge"],
        "date_label": date_label,
        "source_name": source_short,
        "primary_cve": str(primary_cve),
        "headline": trim_word_boundary(item.title, 76),
        "subtitle": subtitle,
        "metrics": [
            {"label": "CRITICALITY", "value": f"{criticality_label} · {criticality_rating:g}/10", "sub": trim_word_boundary(sev_sub, 22, suffix=""), "highlight": True},
            {"label": "PRIMARY SOURCE", "value": source_short, "sub": trim_word_boundary(source_sub, 22, suffix=""), "highlight": False},
            {"label": "TRACKING / SCOPE", "value": trim_word_boundary(str(primary_cve), 18, suffix=""), "sub": trim_word_boundary(cve_sub, 22, suffix=""), "highlight": False},
        ],
        "risk_title": "EXPOSED SURFACE",
        "action_title": "VERIFIED FIX & DEFENSE",
        "risk_bullets": risk_bullets[:3],
        "action_bullets": bento_actions,
        "full_actions": full_actions[:4],
        "takeaway_label": "VINAY'S TAKE",
        "takeaway": trim_word_boundary(takeaway, 130),
        "ciso_mitigation": trim_word_boundary(full_actions[0], 110),
        "footer_meta": f"Source: {item.source} · {date_label}",
    }


def _classification_status(item: IntelItem) -> str:
    low = f"{item.title} {item.summary}".lower()
    if item.actively_exploited or item.source == "CISA KEV":
        return "Confirmed Active Exploitation"
    if any(k in low for k in ("investigat", "alleged", "claimed", "unconfirmed", "reportedly")):
        return "Reported Incident / Under Investigation"
    if any(k in low for k in ("took systems offline", "cyberattack", "confirmed breach", "disclosed breach", "data breach")):
        return "Confirmed Cyber Incident"
    return "Confirmed Vendor / CERT Advisory"


def build_linkedin_caption_and_alt(
    item: IntelItem,
    bento_payload: dict[str, Any],
) -> tuple[str, str]:
    """Generate a domain-tailored plain-text executive LinkedIn caption (<3000 chars) + alt text."""
    profile = DOMAIN_PROFILES.get(item.domain, DOMAIN_PROFILES["endpoint_enterprise_app"])
    emoji = profile["emoji"]

    pub_utc = item.published_at.astimezone(timezone.utc)
    pub_ast = item.published_at.astimezone(AST_TZ)
    if item.published_is_date_only:
        ts_label = f"{pub_utc.strftime('%d %b %Y')} (UTC/AST date)"
    else:
        ts_label = f"{pub_ast.strftime('%d %b %Y %H:%M AST')} ({pub_utc.strftime('%H:%M UTC')})"

    status_label = _classification_status(item)
    cve_line = f"Tracked as {', '.join(item.cves[:4])}." if item.cves else ""
    exploit_note = (
        f"Verification Status: {status_label}. Active exploitation is confirmed—treat this as an emergency priority."
        if item.actively_exploited
        else f"Verification Status: {status_label} (Severity: {item.severity}, Source: {item.source}, Published: {ts_label})."
    )

    summary_sentences = _extract_key_sentences(item.summary, max_sentences=2)
    what_changed = trim_word_boundary(
        " ".join(summary_sentences) if summary_sentences else item.summary,
        440,
    )

    if item.raw_meta.get("due_date"):
        gcc_risk = (
            f"CISA mandates remediation under BOD 26-04 by {item.raw_meta['due_date']} "
            f"with forensic triage ({item.raw_meta.get('forensic_triage', 'Yes')}). "
            f"Enterprises across Qatar, the GCC, and global cloud/hybrid estates running {item.vendor} "
            f"should validate internet exposure immediately."
        )
    elif item.source == "Qatar NCSA":
        gcc_risk = (
            f"Issued directly by Qatar's National Cyber Security Agency ({item.raw_meta.get('advisory_id', 'NCSA')}), "
            f"this advisory applies directly to regulated and corporate infrastructure in Qatar and the wider GCC "
            f"under NCSA's Qatar National Vulnerability Management Guidelines v1.0."
        )
    else:
        gcc_risk = (
            f"Enterprises across Qatar, the GCC, and global hybrid networks relying on {item.vendor} face rapid "
            f"operational and compliance risk if exposed assets remain unpatched or unsegmented."
        )

    caption_actions = bento_payload.get("full_actions") or bento_payload["action_bullets"]
    actions_joined = " ".join(
        f"({i}) {trim_word_boundary(a, 220)}" for i, a in enumerate(caption_actions[:4], start=1)
    )

    mentions = _collect_mentions(item)
    hashtags = " ".join(profile["hashtags"])

    _opening = f"🚨 ZERO-DAY ALERT: {item.title}" if bento_payload.get("is_zero_day") else f"{emoji} {item.title}"
    sections = [
        _opening,
        f"{profile['hook_prefix']} {exploit_note} {cve_line}".strip(),
        "(Full severity metrics, threat breakdown, and CISO action plan are in the Bento brief below 👇)",
        "Here is what CIOs, CTOs, CISOs, and network architects need to know right now:",
        f"🎯 What's Verified ({item.source} · {ts_label}): {what_changed}",
        f"⚡ Operational & GCC Impact: {gcc_risk}",
        f"🛡️ Practical Defensive Actions: {actions_joined}",
        f"🧭 Vinay's Take: {bento_payload['takeaway']}",
        f"💬 Question for CISOs & Tech Leaders: {profile['question']}",
        f"Primary Source ({item.source}): {item.url}",
        hashtags,
    ]
    if mentions:
        sections.append(mentions)

    caption = "\n\n".join(s for s in sections if s and s.strip())
    # Strict < 3,000 characters enforced cleanly on word boundary
    if len(caption) >= 2950:
        caption = trim_word_boundary(caption, 2940)

    alt_parts = [
        f"Vinay's Take on Tech Cyber Intelligence Bento Infographic: {bento_payload['headline']}.",
        f"Severity: {bento_payload['severity']}. Domain: {bento_payload['domain_badge']}. Source: {item.source}.",
    ]
    if item.cves:
        alt_parts.append(f"CVEs: {', '.join(item.cves[:4])}.")
    alt_parts.append("Key findings: " + " ".join(bento_payload["risk_bullets"]))
    alt_parts.append("Recommended CISO actions: " + " ".join(bento_payload["action_bullets"]))
    alt_parts.append(f"Vinay's Take: {bento_payload['takeaway']}")
    alt_text = trim_word_boundary(" ".join(alt_parts), 950)

    return caption, alt_text


def build_linkedin_first_comment(
    item: IntelItem,
    bento_payload: dict[str, Any],
) -> str:
    """Build a concise (<400 char, zero raw Markdown) native LinkedIn firstComment."""
    profile = DOMAIN_PROFILES.get(item.domain) or DOMAIN_PROFILES.get("endpoint_enterprise_app") or {}
    question = str(profile.get("question") or "How is your security team prioritizing remediation?").strip()
    cve_prefix = f"{item.cves[0]}: " if item.cves else ""
    source_line = f"Primary advisory ({item.source}): {item.url}" if item.url else f"Source: {item.source}"
    raw_fc = f"{cve_prefix}{question} {source_line}".strip()
    # Strip any accidental Markdown tokens and enforce strict < 400 char ceiling
    cleaned = re.sub(r"\*\*|```", "", raw_fc)
    cleaned = re.sub(r"^#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) >= 390:
        # Preserve primary source URL while trimming question cleanly
        budget = max(80, 385 - len(source_line) - 1)
        head = trim_word_boundary(f"{cve_prefix}{question}", budget)
        cleaned = f"{head} {source_line}".strip()
    if len(cleaned) >= 395:
        cleaned = trim_word_boundary(cleaned, 390)
    return cleaned


# ---------------------------------------------------------------------------
# Git Helpers (Push PNG -> Verify raw.githubusercontent.com HTTP 200)
# ---------------------------------------------------------------------------

def _run_git(args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(REPO_ROOT),
        check=check,
        text=True,
        capture_output=True,
    )


def git_commit_and_push(paths: list[Path], commit_message: str, branch: str = DEFAULT_BRANCH) -> str:
    rel_paths = [str(p.resolve().relative_to(REPO_ROOT.resolve())) for p in paths]
    _run_git(["add", *rel_paths])

    # Check if there is actually anything staged
    diff_res = _run_git(["diff", "--cached", "--quiet"], check=False)
    if diff_res.returncode == 0:
        sha = _run_git(["rev-parse", "HEAD"]).stdout.strip()
        return sha

    _run_git(["commit", "-m", commit_message])

    # Pull-rebase safety before pushing to main
    for attempt in range(1, 4):
        push_res = _run_git(["push", "origin", f"HEAD:{branch}"], check=False)
        if push_res.returncode == 0:
            break
        print(f"[GIT] Push attempt {attempt} failed ({push_res.stderr.strip()}); rebasing...", file=sys.stderr)
        _run_git(["pull", "--rebase", "--autostash", "origin", branch], check=False)
        if attempt == 3:
            raise RuntimeError(f"git push failed after 3 attempts: {push_res.stderr}")

    return _run_git(["rev-parse", "HEAD"]).stdout.strip()


def slugify(text: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "intel").lower()).strip("-")
    if len(slug) > max_len:
        slug = slug[:max_len].rsplit("-", 1)[0].strip("-")
    return slug or "vtt-intel"


def write_step_summary(report: dict[str, Any]) -> None:
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_file:
        return
    lines = [
        "## VTT Technology & Cyber Intelligence — 90-Minute Monitor",
        "",
        f"- **Status:** `{report.get('status')}`",
        f"- **Scan Window (UTC):** `{report.get('cutoff_utc')}` → `{report.get('scan_started_utc')}`",
        f"- **Items Scanned:** `{report.get('total_fetched')}` | **In Window:** `{report.get('in_window_count')}` | **Rubric ≥ {report.get('min_score')}:** `{report.get('qualifying_count')}`",
    ]
    winner = report.get("published") or report.get("selected_candidate")
    if winner:
        lines.extend(
            [
                f"- **Selected Story:** **{winner.get('title')}** (`{winner.get('source')}` · Score **{winner.get('score')}/100**)",
                f"- **Primary URL:** {winner.get('url')}",
            ]
        )
        if winner.get("image_url"):
            lines.append(f"- **Archival Bento PNG:** {winner.get('image_url')}")
        if winner.get("buffer_asset_id"):
            lines.append(f"- **Buffer Native S3 Asset ID:** `{winner.get('buffer_asset_id')}`")
        if winner.get("lane"):
            lines.append(f"- **Smart Lane:** `{winner.get('lane')}` | **Deferred to Slot:** `{winner.get('deferred_to_slot', False)}`")
        if winner.get("recommended_slot_ast"):
            lines.append(f"- **Scheduled Slot (AST):** `{winner.get('recommended_slot_ast')}`")
        if winner.get("buffer_post_id"):
            lines.append(f"- **Buffer Post ID:** `{winner.get('buffer_post_id')}` (`{winner.get('buffer_mode')}` / `{winner.get('delivery_status') or winner.get('buffer_status')}`)")
        if winner.get("external_link"):
            lines.append(f"- **Live LinkedIn URL:** {winner.get('external_link')}")

    lines.extend(["", "### Source Scan Telemetry", "", "| Source | Status | Fetched |", "|---|---|---|"])
    for src, meta in (report.get("source_telemetry") or {}).items():
        lines.append(f"| {src} | `{meta.get('status')}` | {meta.get('fetched', 0)} |")

    with open(summary_file, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Main Orchestration
# ---------------------------------------------------------------------------

def run_monitor(args: argparse.Namespace) -> dict[str, Any]:
    raw_now = getattr(args, "now_utc", None)
    if raw_now:
        now_utc = datetime.fromisoformat(str(raw_now).replace("Z", "+00:00"))
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        else:
            now_utc = now_utc.astimezone(timezone.utc)
    else:
        now_utc = datetime.now(timezone.utc)
    now_ast = now_utc.astimezone(AST_TZ)
    publish_lane = getattr(args, "lane", None) or os.environ.get("PUBLISH_LANE", "cyber_intel")
    ledger = load_ledger(LEDGER_PATH)
    cutoff_utc = compute_gap_free_cutoff(ledger, now_utc, initial_lookback_hours=args.initial_lookback_hours)

    print(f"[INIT] Scan started UTC: {now_utc.isoformat()} (AST: {now_ast.strftime('%Y-%m-%d %H:%M AST')}) | lane={publish_lane}")
    print(f"[INIT] Gap-free cutoff UTC: {cutoff_utc.isoformat()} (overlap={ledger.get('lookback_overlap_minutes', 15)}m)")

    # 1. Scan all 8 sources
    all_items, telemetry = scan_all_sources()
    healthy_sources = sum(1 for m in telemetry.values() if m.get("status") == "ok")
    print(f"[SCAN] Total fetched: {len(all_items)} across {healthy_sources}/8 healthy sources")

    if healthy_sources == 0:
        print("[ERROR] All intelligence feeds failed. Keeping previous successful cutoff.", file=sys.stderr)
        report = {
            "status": "all_feeds_failed",
            "scan_started_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "cutoff_utc": cutoff_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "min_score": args.min_score,
            "total_fetched": 0,
            "in_window_count": 0,
            "qualifying_count": 0,
            "source_telemetry": telemetry,
        }
        with open(REPORT_PATH, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        write_step_summary(report)
        return report

    # Corroboration map across sources (by CVE + key slug)
    corroboration_sources: dict[str, set[str]] = {}
    for it in all_items:
        for cve in it.cves:
            corroboration_sources.setdefault(cve, set()).add(it.source)
        if "plc2shell" in f"{it.title} {it.summary}".lower():
            corroboration_sources.setdefault("PLC2SHELL", set()).add(it.source)
    corroboration_counts = {k: len(v) for k, v in corroboration_sources.items()}

    # 2. Filter to gap-free cutoff window & score with VTT rubric
    seen_uids = ledger.get("seen_uids") or {}
    in_window: list[IntelItem] = []
    for it in all_items:
        if is_within_cutoff(it, cutoff_utc, seen_uids):
            it.score, it.score_breakdown = score_item(it, now_utc, corroboration_counts)
            in_window.append(it)

    in_window.sort(key=lambda x: (x.score, x.published_at), reverse=True)
    qualifying = [it for it in in_window if it.score >= args.min_score]

    print(f"[RUBRIC] In-window: {len(in_window)} | Qualifying (>={args.min_score}/100): {len(qualifying)}")
    for idx, cand in enumerate(in_window[:8], start=1):
        print(
            f"  #{idx} [{cand.score:3d}/100] {cand.source:16s} | {cand.severity:9s} | "
            f"{trim_word_boundary(cand.title, 78)}"
        )

    # 3. Buffer duplicate check across draft, scheduled, and sent posts
    api_key = os.environ.get("BUFFER_API_KEY", "").strip()
    buffer_posts: list[dict[str, Any]] = []
    buffer_check_status = "skipped_no_key"
    if api_key:
        buffer_posts = buffer_publish.fetch_all_channel_history(
            api_key,
            organization_id=args.org_id,
            channel_id=args.channel_id,
            per_status_limit=40,
        )
        buffer_check_status = f"ok ({len(buffer_posts)} draft/scheduled/sent posts checked)"
        print(f"[BUFFER] Duplicate check loaded {len(buffer_posts)} channel posts (draft/scheduled/sent).")
    elif not args.dry_run:
        raise RuntimeError("BUFFER_API_KEY is required when not running in --dry-run mode.")

    # 4. Pick highest-scoring non-duplicate, mutex-allowed (or auto-deferred) candidate >= min_score
    pm_mutex = _load_publish_mutex()
    mutex_blocked: list[dict[str, Any]] = []
    channel_mutex_blocked = False
    if pm_mutex is None:
        print("[MUTEX] command_center.pm.publish_mutex not found; using built-in Buffer dedupe only.")

    winner: IntelItem | None = None
    effective_mode = args.mode
    effective_due_at: str | None = None
    effective_lane = publish_lane
    deferred_to_slot = False
    defer_info: dict[str, Any] | None = None
    skipped_dupes: list[dict[str, str]] = []
    for cand in qualifying:
        is_dup, reason = check_duplicate(cand, ledger, buffer_posts)
        if is_dup:
            skipped_dupes.append({"title": cand.title, "source": cand.source, "reason": reason})
            print(f"[DEDUPE] Skipping [{cand.score}] {cand.title[:65]} -> {reason}")
            continue
        cand_effective_lane = publish_lane
        if pm_mutex is not None:
            mutex_res = pm_mutex.check_publish_allowed(
                channel_id=args.channel_id,
                topic=cand.title,
                url=cand.url,
                extra_text=f"{' '.join(cand.cves)} {cand.summary[:220]}",
                mode=args.mode,
                now_utc=now_utc,
                state_path=MUTEX_STATE_PATH,
                buffer_posts=buffer_posts,
                use_live_buffer=False,
                lane=publish_lane,
                allow_defer=True,
            )
            resolved_from_mutex = mutex_res.get("lane") if isinstance(mutex_res, dict) else None
            cand_effective_lane = (
                resolved_from_mutex
                if resolved_from_mutex in ("cyber_intel", "product_release", "netsec_comparator")
                else publish_lane
            )
            if not mutex_res.get("allowed"):
                rec_slot_utc = mutex_res.get("recommended_slot_utc")
                if (
                    mutex_res.get("status") == "DEFER_TO_SLOT"
                    and args.mode == "shareNow"
                    and isinstance(rec_slot_utc, str)
                    and rec_slot_utc.strip()
                ):
                    winner = cand
                    effective_mode = "customScheduled"
                    effective_due_at = rec_slot_utc.strip()
                    effective_lane = cand_effective_lane
                    deferred_to_slot = True
                    defer_info = {
                        "recommended_slot_utc": effective_due_at,
                        "recommended_slot_ast": mutex_res.get("recommended_slot_ast"),
                        "spacing_minutes": mutex_res.get("spacing_minutes"),
                        "reasons": list(mutex_res.get("reasons") or []),
                        "lane": effective_lane,
                    }
                    print(
                        f"[MUTEX] DEFER_TO_SLOT [{cand.score}] {cand.title[:65]} -> "
                        f"customScheduled at {defer_info['recommended_slot_ast']}"
                    )
                    break

                summary = str(mutex_res.get("summary") or "BLOCKED")
                reasons = list(mutex_res.get("reasons") or [])
                block_category = mutex_res.get("block_category")
                mutex_blocked.append(
                    {
                        "title": cand.title,
                        "source": cand.source,
                        "score": cand.score,
                        "status": mutex_res.get("status"),
                        "block_category": block_category,
                        "recommended_slot_utc": mutex_res.get("recommended_slot_utc"),
                        "recommended_slot_ast": mutex_res.get("recommended_slot_ast"),
                        "reasons": reasons,
                        "summary": summary,
                    }
                )
                print(f"[MUTEX] Blocked [{cand.score}] {cand.title[:65]} -> {summary}")
                if block_category == "DUPLICATE":
                    continue
                if block_category == "DAILY_CAP" or any(
                    any(k in r.lower() for k in ("daily cap", "total cap", "cooldown", "blackout"))
                    for r in reasons
                ):
                    channel_mutex_blocked = True
                    break
                continue
        winner = cand
        effective_mode = args.mode
        effective_due_at = None
        effective_lane = cand_effective_lane
        deferred_to_slot = False
        break

    report: dict[str, Any] = {
        "status": "no_qualifying_story",
        "scan_started_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cutoff_utc": cutoff_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "min_score": args.min_score,
        "lane": effective_lane,
        "total_fetched": len(all_items),
        "in_window_count": len(in_window),
        "qualifying_count": len(qualifying),
        "buffer_dedupe": buffer_check_status,
        "skipped_duplicates": skipped_dupes,
        "mutex_blocked": mutex_blocked,
        "source_telemetry": telemetry,
        "top_candidates": [
            {
                "score": c.score,
                "breakdown": c.score_breakdown,
                "source": c.source,
                "severity": c.severity,
                "title": c.title,
                "url": c.url,
                "cves": c.cves,
            }
            for c in in_window[:8]
        ],
    }

    pushed_paths: list[Path] = []
    if winner is None:
        if channel_mutex_blocked:
            report["status"] = "mutex_blocked"
            print("[RESULT] Publish deferred by Cross-Agent Publish Mutex (cutoff preserved for next cycle).")
        else:
            print(f"[RESULT] No new non-duplicate advisory met VTT rubric >= {args.min_score}/100.")
    else:
        print(f"[WINNER] [{winner.score}/100] ({winner.source} / {winner.domain}) {winner.title}")
        bento_payload = build_bento_payload(winner, now_utc)
        caption, alt_text = build_linkedin_caption_and_alt(winner, bento_payload)
        first_comment = build_linkedin_first_comment(winner, bento_payload)

        date_folder = now_utc.strftime("%Y-%m-%d")
        file_slug = f"{now_utc.strftime('%Y%m%d_%H%M%S')}_{slugify(winner.title)}"
        png_path = ASSETS_OUT_DIR / date_folder / f"{file_slug}.png"

        render_bento_png(bento_payload, png_path, logo_path=LOGO_PATH)
        rel_png = png_path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        image_url = f"https://raw.githubusercontent.com/{args.repo}/{args.branch}/{rel_png}"

        print(f"[BENTO] Rendered 2160x2700 PNG: {rel_png}")
        print(f"[COPY] Caption length: {len(caption)} chars (< 3000) | Alt text length: {len(alt_text)} chars | First comment: {len(first_comment)} chars")

        selected_summary: dict[str, Any] = {
            "uid": winner.uid,
            "source": winner.source,
            "domain": winner.domain,
            "severity": winner.severity,
            "title": winner.title,
            "url": winner.url,
            "cves": winner.cves,
            "score": winner.score,
            "score_breakdown": winner.score_breakdown,
            "lane": effective_lane,
            "effective_mode": effective_mode,
            "due_at": effective_due_at,
            "deferred_to_slot": deferred_to_slot,
            "recommended_slot_ast": (defer_info or {}).get("recommended_slot_ast"),
            "first_comment": first_comment,
            "first_comment_attached": bool(first_comment),
            "image_path": rel_png,
            "image_url": image_url,
            "caption_length": len(caption),
            "caption": caption,
            "alt_text": alt_text,
        }
        if defer_info:
            selected_summary["defer_info"] = defer_info
        report["selected_candidate"] = selected_summary

        if args.dry_run:
            report["status"] = "dry_run_rendered"
            print("[DRY-RUN] Skipping Buffer TUS upload, publish, and git push.")
        else:
            # 5. Record version-guarded ledger claim BEFORE Buffer submission
            claim_entry: dict[str, Any] = {
                "uid": winner.uid,
                "source": winner.source,
                "domain": winner.domain,
                "title": winner.title,
                "url": winner.url,
                "cves": winner.cves,
                "score": winner.score,
                "score_breakdown": winner.score_breakdown,
                "lane": effective_lane,
                "deferred_to_slot": deferred_to_slot,
                "due_at": effective_due_at,
                "recommended_slot_ast": (defer_info or {}).get("recommended_slot_ast"),
                "claimed_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "claimed_ast": now_ast.strftime("%Y-%m-%d %H:%M AST"),
                "image_path": rel_png,
                "image_url": image_url,
                "status": "claimed",
            }
            ledger["published_items"].append(claim_entry)
            save_ledger(ledger, LEDGER_PATH)

            # 6. Upload PNG directly via Buffer TUS -> native S3 asset ID + publish or schedule
            pub_res = buffer_publish.create_post(
                api_key,
                text=caption,
                image_path=png_path,
                alt_text=alt_text,
                organization_id=args.org_id,
                channel_id=args.channel_id,
                mode=effective_mode,
                scheduling_type="automatic",
                needs_approval=False,
                due_at=effective_due_at,
                first_comment=first_comment,
            )
            print(
                f"[BUFFER] Created post_id={pub_res['post_id']} asset_id={pub_res.get('asset_id')} "
                f"status={pub_res['status']} mode={pub_res['share_mode']} due_at={pub_res.get('due_at') or effective_due_at}"
            )

            delivery: dict[str, Any] = {}
            if effective_mode == "shareNow" and pub_res.get("post_id"):
                delivery = buffer_publish.wait_for_post_delivery(
                    api_key,
                    str(pub_res["post_id"]),
                    timeout_sec=90,
                    poll_sec=10,
                )
                print(
                    f"[BUFFER] Delivery verified: status={delivery.get('status')} "
                    f"sentAt={delivery.get('sentAt')} externalLink={delivery.get('externalLink')}"
                )

            delivery_status = delivery.get("status") or pub_res.get("status")
            sent_at = delivery.get("sentAt") or pub_res.get("sent_at")
            external_link = delivery.get("externalLink") or pub_res.get("external_link")

            selected_summary["buffer_post_id"] = pub_res["post_id"]
            selected_summary["buffer_asset_id"] = pub_res.get("asset_id")
            selected_summary["buffer_status"] = pub_res["status"]
            selected_summary["delivery_status"] = delivery_status
            selected_summary["buffer_mode"] = pub_res.get("share_mode") or effective_mode
            selected_summary["due_at"] = pub_res.get("due_at") or effective_due_at
            selected_summary["sent_at"] = sent_at
            selected_summary["external_link"] = external_link
            selected_summary["first_comment_attached"] = bool(pub_res.get("first_comment_attached", bool(first_comment)))
            selected_summary["published_at_utc"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            report["published"] = selected_summary
            report["status"] = "scheduled_deferred" if deferred_to_slot else "published"

            claim_entry.update(
                {
                    "status": delivery_status or ("scheduled" if deferred_to_slot else "submitted"),
                    "buffer_post_id": pub_res["post_id"],
                    "buffer_asset_id": pub_res.get("asset_id"),
                    "buffer_mode": pub_res.get("share_mode") or effective_mode,
                    "due_at": pub_res.get("due_at") or effective_due_at,
                    "delivery_status": delivery_status,
                    "sent_at": sent_at,
                    "external_link": external_link,
                    "first_comment_attached": bool(pub_res.get("first_comment_attached", bool(first_comment))),
                    "published_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
            ledger["last_published_at_utc"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            pushed_paths.append(png_path)
            if pm_mutex is not None and pub_res.get("post_id"):
                record_dt = now_utc
                if effective_mode == "customScheduled" and effective_due_at:
                    parsed_due = datetime.fromisoformat(effective_due_at.replace("Z", "+00:00"))
                    record_dt = (
                        parsed_due.replace(tzinfo=timezone.utc)
                        if parsed_due.tzinfo is None
                        else parsed_due.astimezone(timezone.utc)
                    )
                pm_mutex.record_publish(
                    channel_id=args.channel_id,
                    topic=winner.title,
                    url=winner.url,
                    post_id=str(pub_res["post_id"]),
                    mode=effective_mode,
                    published_at_utc=record_dt,
                    state_path=MUTEX_STATE_PATH,
                    extra_text=caption,
                    lane=effective_lane,
                )
                if MUTEX_STATE_PATH.is_file():
                    pushed_paths.append(MUTEX_STATE_PATH)
                print(
                    f"[MUTEX] Recorded post_id={pub_res['post_id']} mode={effective_mode} "
                    f"lane={effective_lane} in state/publish_mutex.json"
                )

    # 7. Advance gap-free cutoff only when scan was healthy (and not dry-run)
    if not args.dry_run and healthy_sources >= 4:
        now_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        if not channel_mutex_blocked:
            for it in in_window:
                ledger["seen_uids"][it.uid] = now_iso
            ledger["last_successful_scan_utc"] = now_iso
        ledger["total_runs"] = int(ledger.get("total_runs") or 0) + 1
        ledger["recent_runs"].append(
            {
                "run_utc": now_iso,
                "cutoff_utc": cutoff_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "status": report["status"],
                "healthy_sources": healthy_sources,
                "fetched": len(all_items),
                "in_window": len(in_window),
                "qualifying": len(qualifying),
                "published_post_id": (report.get("published") or {}).get("buffer_post_id"),
                "published_asset_id": (report.get("published") or {}).get("buffer_asset_id"),
                "external_link": (report.get("published") or {}).get("external_link"),
                "published_title": (report.get("published") or {}).get("title"),
            }
        )
        save_ledger(ledger, LEDGER_PATH)
        if args.git_push:
            pushed_paths.append(LEDGER_PATH)
            commit_msg = (
                f"chore(publish): archive bento asset and ledger ({report['status']})"
                if winner is not None
                else f"chore(ledger): update 90m scan cutoff ({report['status']})"
            )
            sha = git_commit_and_push(pushed_paths, commit_msg, branch=args.branch)
            print(f"[GIT] Updated ledger/assets pushed to {args.branch} (commit {sha[:10]})")

    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    write_step_summary(report)
    return report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="VTT Technology & Cyber Intelligence 90-Minute Monitor"
    )
    parser.add_argument(
        "--mode",
        choices=("shareNow", "addToQueue"),
        default=os.environ.get("PUBLISH_MODE", "shareNow"),
        help="Buffer ShareMode (default: shareNow)",
    )
    parser.add_argument(
        "--min-score",
        type=int,
        default=int(os.environ.get("MIN_SCORE", "90")),
        help="Minimum VTT rubric score out of 100 (default: 90)",
    )
    parser.add_argument(
        "--initial-lookback-hours",
        type=int,
        default=int(os.environ.get("INITIAL_LOOKBACK_HOURS", "48")),
        help="Initial lookback window in hours if ledger.json has no cutoff yet",
    )
    parser.add_argument(
        "--org-id",
        default=os.environ.get("BUFFER_ORG_ID", DEFAULT_ORG_ID),
        help="Buffer Organization ID",
    )
    parser.add_argument(
        "--channel-id",
        default=os.environ.get("BUFFER_CHANNEL_ID", DEFAULT_CHANNEL_ID),
        help="Buffer Channel ID",
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO_SLUG),
        help="GitHub owner/repo for raw.githubusercontent.com image URLs",
    )
    parser.add_argument(
        "--branch",
        default=os.environ.get("GITHUB_REF_NAME", DEFAULT_BRANCH),
        help="Target Git branch (default: main)",
    )
    parser.add_argument(
        "--lane",
        choices=("cyber_intel", "product_release", "netsec_comparator", "auto"),
        default=os.environ.get("PUBLISH_LANE", "cyber_intel"),
        help="Smart Company Page lane for publish_mutex quotas & DEFER_TO_SLOT fallback (default: cyber_intel)",
    )
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Optional ISO-8601 UTC timestamp override for deterministic scheduling/testing",
    )
    parser.add_argument(
        "--git-push",
        action="store_true",
        help="Commit & push rendered PNG (before Buffer publish) and ledger.json to main",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Scan, score, check Buffer duplicates, and render Bento PNG without pushing or publishing",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_monitor(args)
    print(f"[DONE] Run complete -> status={report['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
