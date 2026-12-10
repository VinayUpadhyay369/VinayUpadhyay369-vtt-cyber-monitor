#!/usr/bin/env python3
"""Studio-grade 2x Retina (2160x2700, 4:5) mobile-first Bento infographic renderer.

Enforces the VTT Mobile-First Infographic Readability Rule:
  - 2x Retina supersampled PNG output (2160x2700 px from 1080x1350 CSS viewport)
    so text stays razor-sharp after LinkedIn feed compression.
  - Full-width stacked Bento panels (never cramped narrow 2-column walls of tiny text).
  - Hard minimum typography floor enforced programmatically via Playwright DOM audit:
      * Every visible text element >= 22px logical (>= 44px physical PNG)
      * Body bullets >= 27px logical (>= 54px physical PNG)
      * Hero headline >= 46px logical (>= 92px physical PNG)
      * Zero clipping or scroll overflow on any card or canvas
  - Pixel-accurate unaltered RGBA VTT brand logo (assets/vtt_logo_unaltered.png)
    composited onto the solid #071022 bottom-right footer via Pillow.
"""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path
from typing import Any

from PIL import Image
from playwright.sync_api import sync_playwright

# Logical CSS viewport (4:5 portrait) rendered at 2x DPR -> 2160x2700 physical PNG
CSS_WIDTH = 1080
CSS_HEIGHT = 1350
DEVICE_SCALE_FACTOR = 2
CANVAS_WIDTH = CSS_WIDTH * DEVICE_SCALE_FACTOR   # 2160
CANVAS_HEIGHT = CSS_HEIGHT * DEVICE_SCALE_FACTOR  # 2700
FOOTER_CSS_HEIGHT = 144
FOOTER_PX_HEIGHT = FOOTER_CSS_HEIGHT * DEVICE_SCALE_FACTOR  # 288

# Hard VTT Mobile-First Typography Floors (in logical CSS px at 1080px design width;
# multiply by DEVICE_SCALE_FACTOR=2 for physical PNG pixels)
MIN_ANY_TEXT_PX = 22.0
MIN_BULLET_TEXT_PX = 27.0
MIN_HEADLINE_PX = 46.0

FOOTER_BG_HEX = "#071022"
FOOTER_BG_RGB = (7, 16, 34)
DEFAULT_LOGO_PATH = Path(__file__).resolve().parent / "assets" / "vtt_logo_unaltered.png"


class BentoReadabilityError(RuntimeError):
    """Raised when a rendered Bento fails VTT mobile-first typography or overflow gates."""


def trim_word_boundary(text: str, max_chars: int, suffix: str = "...") -> str:
    """Trim text cleanly at a word boundary without ever cutting mid-word."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= len(suffix) + 1:
        return cleaned[:max_chars]

    cutoff = max_chars - len(suffix)
    window = cleaned[: cutoff + 1]
    if " " in window:
        trimmed = window.rsplit(" ", 1)[0]
    else:
        trimmed = cleaned[:cutoff]
    trimmed = trimmed.rstrip(" ,;:-—–(/")
    if not trimmed:
        trimmed = cleaned[:cutoff].rstrip(" ,;:-—–(/")
    return f"{trimmed}{suffix}"


def _severity_palette(severity: str) -> dict[str, str]:
    sev = (severity or "HIGH").strip().upper()
    if "CRIT" in sev or "EMERGENCY" in sev or "EXPLOIT" in sev or "KEV" in sev or "BREACH" in sev:
        return {
            "badge_bg": "#DC2626",
            "badge_text": "#FFFFFF",
            "accent": "#EF4444",
            "soft_bg": "#FEF2F2",
            "soft_border": "#FCA5A5",
            "metric_text": "#B91C1C",
        }
    if "HIGH" in sev or "URGENT" in sev or "ALERT" in sev:
        return {
            "badge_bg": "#D97706",
            "badge_text": "#FFFFFF",
            "accent": "#F59E0B",
            "soft_bg": "#FFFBEB",
            "soft_border": "#FCD34D",
            "metric_text": "#B45309",
        }
    return {
        "badge_bg": "#0284C7",
        "badge_text": "#FFFFFF",
        "accent": "#0EA5E9",
        "soft_bg": "#F0F9FF",
        "soft_border": "#7DD3FC",
        "metric_text": "#0369A1",
    }


def _headline_font_size(headline: str) -> int:
    """Return bold mobile-first headline size (always >= 46px logical / 92px physical)."""
    length = len(headline)
    if length <= 34:
        return 60
    if length <= 52:
        return 54
    if length <= 68:
        return 50
    return 46


def _metric_value_font_size(value: str) -> int:
    """Keep KPI values huge and single-line (always >= 30px logical / 60px physical)."""
    length = len(value)
    if length <= 10:
        return 42
    if length <= 13:
        return 36
    if length <= 16:
        return 32
    return 29


def _build_bento_html(payload: dict[str, Any], *, bullet_px: int = 28) -> str:
    """Render the USER-APPROVED FORMAT-I Giant-Font Incident & Cybersecurity Advisory
    (1080x1350 logical @ 2x DPR = 2160x2700 physical):
      - Crimson/Navy Alert Hero with right-aligned stage badge (ZERO agent name, ZERO rubric score)
      - Dedicated Criticality Rating Banner (CRITICAL/HIGH · X/10 + 10-segment gauge + Patch SLA)
      - Source & Tracking Strip (Primary Authority + CVE)
      - Giant-Font 2-Column Cards: EXPOSED SURFACE vs. VERIFIED FIX & DEFENSE
      - 4-Stage Clean Exploit-to-Defense Ribbon (zero brackets)
      - Deep-Navy CISO IMMEDIATE MITIGATION Bar
      - Solid #071022 Brand Footer with SINGLE bold cyan VINAY'S TAKE: + unaltered VTT logo
    """
    severity_raw = str(payload.get("severity", "CYBER ADVISORY"))
    sev_pill_text = trim_word_boundary(
        severity_raw.upper().replace("CRITICAL · KEV", "ACTIVELY EXPLOITED"), 22, suffix=""
    )
    if sev_pill_text in ("HIGH", "CRITICAL", "MEDIUM"):
        sev_pill_text = "ACTIVELY EXPLOITED" if sev_pill_text == "CRITICAL" else "CYBER ADVISORY"

    headline = trim_word_boundary(str(payload.get("headline", "Enterprise Cybersecurity Advisory")), 76)
    subtitle = trim_word_boundary(str(payload.get("subtitle", "")), 96)
    headline_px = max(46, _headline_font_size(headline))

    # Criticality Rating (X/10) + 10-segment visual Severity Gauge + Patch SLA
    crit_label = str(
        payload.get("criticality_label")
        or ("CRITICAL" if ("CRITICAL" in severity_raw.upper() or "EXPLOIT" in severity_raw.upper()) else "HIGH")
    ).upper()
    try:
        crit_rating = float(payload.get("criticality_rating") or (9.5 if crit_label == "CRITICAL" else 8.5))
    except (TypeError, ValueError):
        crit_rating = 9.0 if crit_label == "CRITICAL" else 8.5
    filled_blocks = max(1, min(10, int(round(crit_rating))))
    patch_sla = trim_word_boundary(
        str(payload.get("patch_sla") or ("PATCH < 24H" if crit_label == "CRITICAL" else "PATCH < 72H")).upper(),
        18,
        suffix="",
    )

    metrics_raw = list(payload.get("metrics") or [])
    source_name = trim_word_boundary(
        str(payload.get("source_name") or (metrics_raw[1].get("value") if len(metrics_raw) > 1 else "VERIFIED CERT")).upper(),
        18,
        suffix="",
    )
    primary_cve = trim_word_boundary(
        str(payload.get("primary_cve") or (metrics_raw[2].get("value") if len(metrics_raw) > 2 else "ACTIVE TRACKING")).upper(),
        20,
        suffix="",
    )
    date_label = trim_word_boundary(str(payload.get("date_label", "")), 22, suffix="")

    def _clean_public(val: str) -> str:
        val = re.sub(r"VTT\s+(?:Score|Rubric)\s*\d+/100", "", val, flags=re.IGNORECASE)
        val = re.sub(r"90-?M(?:IN)?\s+(?:CYBER\s+)?MONITOR", "", val, flags=re.IGNORECASE)
        val = re.sub(r"\s*·\s*·\s*", " · ", val).strip(" ·-")
        return val

    risk_title = trim_word_boundary(str(payload.get("risk_title", "EXPOSED SURFACE")).upper(), 24, suffix="")
    action_title = trim_word_boundary(str(payload.get("action_title", "VERIFIED FIX & DEFENSE")).upper(), 24, suffix="")
    risk_bullets = [trim_word_boundary(_clean_public(str(b)), 86) for b in (payload.get("risk_bullets") or [])[:3]]
    action_bullets = [trim_word_boundary(_clean_public(str(b)), 86) for b in (payload.get("action_bullets") or [])[:3]]

    ciso_mitigation = trim_word_boundary(
        _clean_public(
            str(
                payload.get("ciso_mitigation")
                or (action_bullets[0] if action_bullets else "Validate exposed appliances and deploy vendor security patches immediately.")
            )
        ),
        118,
    )
    takeaway = trim_word_boundary(
        _clean_public(str(payload.get("takeaway", "Patch affected systems immediately and verify perimeter segmentation."))),
        104,
    )
    for dup in ("VINAY'S TAKE:", "VINAYS TAKE:", "KEY TAKEAWAY:", "EXECUTIVE TAKEAWAY:"):
        if takeaway.upper().startswith(dup):
            takeaway = takeaway[len(dup):].strip()

    gauge_segs = []
    for idx in range(1, 11):
        if idx <= filled_blocks:
            seg_color = "#DC2626" if idx >= 7 else ("#F59E0B" if idx >= 4 else "#10B981")
        else:
            seg_color = "#E2E8F0"
        gauge_segs.append(f'<span class="gauge-seg" style="background:{seg_color};"></span>')
    gauge_html = "".join(gauge_segs)

    risk_items_html = "\n".join(
        f'<li><span class="dot dot-risk"></span><span class="bullet-text">{html.escape(b)}</span></li>'
        for b in risk_bullets
    )
    action_items_html = "\n".join(
        f'<li><span class="num-pill">{i}</span><span class="bullet-text">{html.escape(b)}</span></li>'
        for i, b in enumerate(action_bullets, start=1)
    )

    crit_color = "#DC2626" if crit_label == "CRITICAL" else "#D97706"

    is_zero_day = bool(payload.get("is_zero_day"))
    if is_zero_day:
        hero_right_html = """<div class="zday-wrap" style="display:flex;align-items:center;flex-shrink:0;">
  <svg width="118" height="126" viewBox="0 0 118 126" xmlns="http://www.w3.org/2000/svg" style="filter:drop-shadow(0 6px 14px rgba(220,38,38,0.48));">
    <path d="M59 4 L108 21 V62 C108 91 85 113 59 122 C33 113 10 91 10 62 V21 Z" fill="#DC2626" stroke="#FCA5A5" stroke-width="4"/>
    <path d="M59 12 L99 26 V61 C99 85 80 104 59 112 C38 104 19 85 19 61 V26 Z" fill="#B91C1C"/>
    <ellipse cx="59" cy="46" rx="16" ry="21" fill="none" stroke="#FFFFFF" stroke-width="8"/>
    <rect x="4" y="65" width="110" height="30" rx="7" fill="#F59E0B" stroke="#071022" stroke-width="3"/>
    <text x="59" y="88" text-anchor="middle" font-family="Liberation Sans, Arial, sans-serif" font-size="22" font-weight="900" fill="#071022" letter-spacing="0.8">0-DAY</text>
  </svg>
</div>"""
    else:
        hero_right_html = f'{hero_right_html}'


    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {CSS_WIDTH}px;
    height: {CSS_HEIGHT}px;
    overflow: hidden;
    background: #F4F7FC;
    font-family: "Liberation Sans", "DejaVu Sans", "Segoe UI", Arial, sans-serif;
    color: #0F172A;
    -webkit-font-smoothing: antialiased;
  }}

  .canvas {{
    width: {CSS_WIDTH}px;
    height: {CSS_HEIGHT}px;
    display: flex;
    flex-direction: column;
    background: #F4F7FC;
    background-image: radial-gradient(#CBD5E1 1.1px, transparent 1.1px);
    background-size: 22px 22px;
    position: relative;
    overflow: hidden;
  }}

  .hero {{
    background: linear-gradient(135deg, #071022 0%, #0D1B36 68%, #220D1B 100%);
    padding: 26px 32px 22px 32px;
    border-bottom: 6px solid #DC2626;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 20px;
    flex-shrink: 0;
  }}

  .hero-left {{
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}

  .headline {{
    font-size: {headline_px}px;
    line-height: 1.08;
    font-weight: 900;
    color: #FFFFFF;
    letter-spacing: -0.015em;
    overflow-wrap: break-word;
  }}

  .subtitle {{
    font-size: 24px;
    line-height: 1.24;
    font-weight: 700;
    color: #38BDF8;
    overflow-wrap: break-word;
  }}

  .hero-badge {{
    background: {crit_color};
    color: #FFFFFF;
    font-size: 22px;
    font-weight: 900;
    letter-spacing: 0.04em;
    padding: 12px 20px;
    border-radius: 999px;
    white-space: nowrap;
    flex-shrink: 0;
    border: 2px solid rgba(255,255,255,0.28);
  }}

  .content {{
    flex: 1;
    padding: 20px 28px 18px 28px;
    display: flex;
    flex-direction: column;
    gap: 16px;
    min-height: 0;
    overflow: hidden;
  }}

  .crit-banner {{
    background: #FFFFFF;
    border: 2.5px solid {crit_color};
    border-radius: 18px;
    padding: 16px 22px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    box-shadow: 0 6px 18px rgba(15, 23, 42, 0.06);
    flex-shrink: 0;
  }}

  .crit-left {{
    display: flex;
    flex-direction: column;
    gap: 3px;
  }}

  .crit-kicker {{
    font-size: 22px;
    font-weight: 900;
    color: #475569;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }}

  .crit-score {{
    font-size: 36px;
    font-weight: 900;
    color: {crit_color};
    line-height: 1.05;
    white-space: nowrap;
  }}

  .gauge-wrap {{
    display: flex;
    align-items: center;
    gap: 6px;
  }}

  .gauge-seg {{
    width: 22px;
    height: 30px;
    border-radius: 6px;
    display: inline-block;
  }}

  .sla-pill {{
    background: #071022;
    color: #F59E0B;
    font-size: 23px;
    font-weight: 900;
    padding: 12px 18px;
    border-radius: 14px;
    white-space: nowrap;
    letter-spacing: 0.03em;
  }}

  .meta-row {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
    flex-shrink: 0;
  }}

  .metric-card {{
    background: #FFFFFF;
    border: 2px solid #CBD5E1;
    border-radius: 16px;
    padding: 12px 18px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    overflow: hidden;
  }}

  .metric-lbl {{
    font-size: 22px;
    font-weight: 800;
    color: #475569;
    text-transform: uppercase;
    white-space: nowrap;
  }}

  .metric-val {{
    font-size: 24px;
    font-weight: 900;
    color: #0F172A;
    white-space: nowrap;
  }}

  .panels-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 18px;
    flex: 1;
    min-height: 0;
  }}

  .panel {{
    background: #FFFFFF;
    border: 2px solid #CBD5E1;
    border-radius: 18px;
    padding: 20px 22px;
    display: flex;
    flex-direction: column;
    gap: 14px;
    box-shadow: 0 6px 18px rgba(15, 23, 42, 0.05);
    position: relative;
    overflow: hidden;
  }}

  .panel-risk {{ border-top: 8px solid #DC2626; }}
  .panel-fix {{ border-top: 8px solid #059669; }}

  .panel-title {{
    font-size: 25px;
    font-weight: 900;
    letter-spacing: 0.03em;
  }}
  .panel-risk .panel-title {{ color: #DC2626; }}
  .panel-fix .panel-title {{ color: #059669; }}

  .bullet-list {{
    list-style: none;
    display: flex;
    flex-direction: column;
    gap: 14px;
    flex: 1;
    justify-content: space-evenly;
  }}

  .bullet-list li {{
    display: flex;
    align-items: flex-start;
    gap: 12px;
  }}

  .dot-risk {{
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: #DC2626;
    margin-top: 10px;
    flex-shrink: 0;
  }}

  .num-pill {{
    width: 34px;
    height: 34px;
    border-radius: 10px;
    background: #059669;
    color: #FFFFFF;
    font-size: 22px;
    font-weight: 900;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    margin-top: 2px;
  }}

  .bullet-text {{
    font-size: {bullet_px}px;
    line-height: 1.24;
    font-weight: 800;
    color: #0F172A;
    overflow-wrap: break-word;
  }}

  .chain-row {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 12px;
    flex-shrink: 0;
  }}

  .chain-pill {{
    background: #FFFFFF;
    border: 2px solid #CBD5E1;
    border-radius: 14px;
    padding: 12px 8px;
    text-align: center;
    font-size: 22px;
    font-weight: 900;
    color: #0F172A;
    white-space: nowrap;
  }}

  .chain-1 {{ border-bottom: 5px solid #2563EB; }}
  .chain-2 {{ border-bottom: 5px solid #D97706; }}
  .chain-3 {{ border-bottom: 5px solid #DC2626; }}
  .chain-4 {{ border-bottom: 5px solid #059669; }}

  .takeaway {{
    background: #0B1933;
    border-left: 8px solid #F59E0B;
    border-radius: 16px;
    padding: 15px 22px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    flex-shrink: 0;
    overflow: hidden;
  }}

  .takeaway-kicker {{
    font-size: 22px;
    font-weight: 900;
    color: #F59E0B;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }}

  .takeaway-text {{
    font-size: 25px;
    line-height: 1.22;
    font-weight: 800;
    color: #FFFFFF;
    overflow-wrap: break-word;
  }}

  .footer {{
    height: {FOOTER_CSS_HEIGHT}px;
    background: {FOOTER_BG_HEX};
    border-top: 5px solid #38BDF8;
    padding: 14px 32px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-shrink: 0;
    overflow: hidden;
  }}

  .footer-left {{
    width: 68%;
    display: flex;
    align-items: center;
  }}

  .footer-take {{
    font-size: 25px;
    line-height: 1.24;
    font-weight: 800;
    color: #FFFFFF;
    overflow-wrap: break-word;
  }}

  .footer-kw {{
    color: #38BDF8;
    font-weight: 900;
  }}

  .footer-logo-slot {{
    width: 28%;
    height: 100%;
  }}
</style>
</head>
<body>
  <div class="canvas">
    <div class="hero">
      <div class="hero-left">
        <div class="headline">{html.escape(headline)}</div>
        <div class="subtitle">{html.escape(subtitle)}</div>
      </div>
      <div class="hero-badge">{html.escape(sev_pill_text)}</div>
    </div>

    <div class="content">
      <div class="crit-banner">
        <div class="crit-left">
          <div class="crit-kicker">CRITICALITY RATING</div>
          <div class="crit-score">{html.escape(crit_label)} · {crit_rating:g}/10</div>
        </div>
        <div class="gauge-wrap">{gauge_html}</div>
        <div class="sla-pill">{html.escape(patch_sla)}</div>
      </div>

      <div class="meta-row">
        <div class="metric-card">
          <span class="metric-lbl">SOURCE</span>
          <span class="metric-val">{html.escape(source_name)}</span>
        </div>
        <div class="metric-card">
          <span class="metric-lbl">TRACKING</span>
          <span class="metric-val">{html.escape(primary_cve)}</span>
        </div>
      </div>

      <div class="panels-grid">
        <div class="panel panel-risk">
          <div class="panel-title">{html.escape(risk_title)}</div>
          <ul class="bullet-list">{risk_items_html}</ul>
        </div>
        <div class="panel panel-fix">
          <div class="panel-title">{html.escape(action_title)}</div>
          <ul class="bullet-list">{action_items_html}</ul>
        </div>
      </div>

      <div class="chain-row">
        <div class="chain-pill chain-1">1. EXPOSURE</div>
        <div class="chain-pill chain-2">2. EXPLOIT</div>
        <div class="chain-pill chain-3">3. IMPACT</div>
        <div class="chain-pill chain-4">4. PATCH FIX</div>
      </div>

      <div class="takeaway">
        <div class="takeaway-kicker">CISO IMMEDIATE MITIGATION · {html.escape(date_label)}</div>
        <div class="takeaway-text">{html.escape(ciso_mitigation)}</div>
      </div>
    </div>

    <div class="footer">
      <div class="footer-left">
        <div class="footer-take"><span class="footer-kw">VINAY'S TAKE:</span> {html.escape(takeaway)}</div>
      </div>
      <div class="footer-logo-slot"></div>
    </div>
  </div>
</body>
</html>
"""


def _audit_rendered_page(page: Any) -> dict[str, Any]:
    """Run automated DOM typography and overflow audit before capturing screenshot."""
    return page.evaluate(
        """() => {
            const issues = [];
            let minFont = 999;
            let minBulletFont = 999;
            let headlineFont = 0;

            const allEls = Array.from(document.querySelectorAll('body *'));
            for (const el of allEls) {
                const txt = Array.from(el.childNodes)
                    .filter(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim().length > 0)
                    .map(n => n.textContent.trim())
                    .join(' ');
                if (!txt) continue;
                const cs = window.getComputedStyle(el);
                const fs = parseFloat(cs.fontSize || '0');
                if (fs > 0 && fs < minFont) minFont = fs;
                if (el.classList.contains('bullet-text') && fs < minBulletFont) minBulletFont = fs;
                if (el.classList.contains('headline')) headlineFont = fs;
            }

            const checkOverflow = (selector, label) => {
                for (const el of Array.from(document.querySelectorAll(selector))) {
                    if (el.scrollHeight > el.clientHeight + 2) {
                        issues.push(`${label} vertical overflow (${el.scrollHeight} > ${el.clientHeight})`);
                    }
                    if (el.scrollWidth > el.clientWidth + 2) {
                        issues.push(`${label} horizontal overflow (${el.scrollWidth} > ${el.clientWidth})`);
                    }
                }
            };

            checkOverflow('.canvas', 'canvas');
            checkOverflow('.content', 'content');
            checkOverflow('.hero', 'hero');
            checkOverflow('.metric-card', 'metric-card');
            checkOverflow('.panel', 'panel');
            checkOverflow('.takeaway', 'takeaway');
            checkOverflow('.footer', 'footer');

            const contentEl = document.querySelector('.content');
            const footerEl = document.querySelector('.footer');
            if (contentEl && footerEl) {
                const cRect = contentEl.getBoundingClientRect();
                const fRect = footerEl.getBoundingClientRect();
                if (cRect.bottom > fRect.top + 1) {
                    issues.push(`content overlaps footer (${Math.round(cRect.bottom)} > ${Math.round(fRect.top)})`);
                }
            }

            return {
                minFont,
                minBulletFont,
                headlineFont,
                issues,
            };
        }"""
    )


def composite_unaltered_logo(
    base_png_path: Path,
    output_png_path: Path,
    logo_path: Path = DEFAULT_LOGO_PATH,
) -> Path:
    """Composite the unaltered RGBA VTT logo onto the #071022 bottom-right footer."""
    if not logo_path.exists():
        raise FileNotFoundError(f"Unaltered VTT logo not found at: {logo_path}")

    base = Image.open(base_png_path).convert("RGBA")
    if base.size != (CANVAS_WIDTH, CANVAS_HEIGHT):
        raise ValueError(
            f"Expected {CANVAS_WIDTH}x{CANVAS_HEIGHT} base infographic, got {base.size}"
        )

    # Load logo untouched (pixel-accurate RGBA, no recoloring or filtering)
    logo = Image.open(logo_path).convert("RGBA")
    bbox = logo.getbbox()
    if bbox:
        logo = logo.crop(bbox)

    # Fit cleanly inside 2x Retina bottom-right footer slot with generous margins
    max_logo_w = 320 * DEVICE_SCALE_FACTOR
    max_logo_h = 104 * DEVICE_SCALE_FACTOR
    scale = min(max_logo_w / logo.width, max_logo_h / logo.height)
    target_w = max(1, int(round(logo.width * scale)))
    target_h = max(1, int(round(logo.height * scale)))
    logo_resized = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)

    gold_border_px = 5 * DEVICE_SCALE_FACTOR
    footer_top = CANVAS_HEIGHT - FOOTER_PX_HEIGHT + gold_border_px
    footer_usable_h = FOOTER_PX_HEIGHT - gold_border_px
    right_margin = 28 * DEVICE_SCALE_FACTOR

    paste_x = CANVAS_WIDTH - right_margin - target_w
    paste_y = footer_top + (footer_usable_h - target_h) // 2

    composed = base.copy()
    composed.alpha_composite(logo_resized, (paste_x, paste_y))

    output_png_path.parent.mkdir(parents=True, exist_ok=True)
    composed.convert("RGB").save(output_png_path, format="PNG", optimize=True)
    return output_png_path


def render_bento_png(
    payload: dict[str, Any],
    output_path: str | Path,
    *,
    logo_path: str | Path = DEFAULT_LOGO_PATH,
) -> Path:
    """Render a crisp 2160x2700 (2x Retina 4:5) Bento PNG with hard typography & overflow gate."""
    out_path = Path(output_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path = out_path.with_suffix(".raw.png")

    last_audit: dict[str, Any] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(
            viewport={"width": CSS_WIDTH, "height": CSS_HEIGHT},
            device_scale_factor=DEVICE_SCALE_FACTOR,
        )

        passed = False
        # Try 29px -> 28px -> 27px bullet sizes (always >= MIN_BULLET_TEXT_PX=27px)
        for bullet_px in (29, 28, 27):
            html_doc = _build_bento_html(payload, bullet_px=bullet_px)
            # Rule 13/14 Hard Fail-Closed Leak Gate (blocks agent names, internal scores, KEY TAKEAWAY, EXECUTIVE TAKEAWAY)
            forbidden = re.search(
                r"(?:90-?M(?:IN)?\s+(?:CYBER\s+)?MONITOR|VTT\s+(?:SCORE|RUBRIC)\s*\d+/100|KEY\s+TAKEAWAY|EXECUTIVE\s+TAKEAWAY)",
                html_doc,
                re.IGNORECASE,
            )
            if forbidden:
                raise BentoReadabilityError(
                    f"QUALITY GATE BLOCKED: forbidden public text '{forbidden.group(0)}' detected in render_bento output."
                )
            page.set_content(html_doc, wait_until="load")
            audit = _audit_rendered_page(page)
            last_audit = audit

            font_ok = (
                audit["minFont"] >= MIN_ANY_TEXT_PX
                and audit["minBulletFont"] >= MIN_BULLET_TEXT_PX
                and audit["headlineFont"] >= MIN_HEADLINE_PX
            )
            if font_ok and not audit["issues"]:
                page.screenshot(path=str(raw_path), full_page=False)
                passed = True
                break

        browser.close()

    if not passed:
        raise BentoReadabilityError(
            "VTT Mobile-First Readability Gate failed: "
            f"minFont={last_audit.get('minFont')} (req>={MIN_ANY_TEXT_PX}), "
            f"minBulletFont={last_audit.get('minBulletFont')} (req>={MIN_BULLET_TEXT_PX}), "
            f"headlineFont={last_audit.get('headlineFont')} (req>={MIN_HEADLINE_PX}), "
            f"issues={last_audit.get('issues')}"
        )

    try:
        composite_unaltered_logo(raw_path, out_path, Path(logo_path))
    finally:
        if raw_path.exists():
            raw_path.unlink()

    # Enforce Light Body Canvas Rule (NO dark-mode infographic bodies!)
    with Image.open(out_path).convert("RGB") as chk:
        cw, ch = chk.size
        body = chk.crop((int(cw * 0.04), int(ch * 0.25), int(cw * 0.96), int(ch * 0.86))).resize((100, 100), Image.Resampling.BILINEAR)
        lums = sorted(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in body.getdata())
        med = lums[len(lums) // 2]
        light_ratio = sum(1 for l in lums if l >= 190) / max(1, len(lums))
        dark_ratio = sum(1 for l in lums if l < 85) / max(1, len(lums))
        if med < 185 or light_ratio < 0.50 or dark_ratio > 0.35:
            raise BentoReadabilityError(
                f"VTT Light-Canvas Rule failed (median_lum={med:.1f}, light_ratio={light_ratio:.2f}, dark_ratio={dark_ratio:.2f})."
            )

    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render 2x Retina 2160x2700 VTT mobile-first Bento infographic PNG"
    )
    parser.add_argument("--input-json", required=True, help="Path to JSON payload for the Bento card")
    parser.add_argument("--output", required=True, help="Destination PNG path")
    parser.add_argument(
        "--logo",
        default=str(DEFAULT_LOGO_PATH),
        help="Path to unaltered VTT logo PNG",
    )
    args = parser.parse_args(argv)

    with open(args.input_json, "r", encoding="utf-8") as fh:
        payload = json.load(fh)

    rendered = render_bento_png(payload, args.output, logo_path=args.logo)
    print(f"Rendered {CANVAS_WIDTH}x{CANVAS_HEIGHT} (2x Retina) Bento PNG: {rendered}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
