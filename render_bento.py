#!/usr/bin/env python3
"""Studio-grade 1080x1350 mobile-first Bento infographic renderer.

Renders a large-font executive Bento layout via Playwright Chromium and
composites the unaltered RGBA brand logo (assets/vtt_logo_unaltered.png)
onto the solid #071022 bottom-right footer using Pillow.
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

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1350
FOOTER_HEIGHT = 156
FOOTER_BG_HEX = "#071022"
FOOTER_BG_RGB = (7, 16, 34)
DEFAULT_LOGO_PATH = Path(__file__).resolve().parent / "assets" / "vtt_logo_unaltered.png"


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
    if "CRIT" in sev or "EMERGENCY" in sev or "EXPLOIT" in sev or "KEV" in sev:
        return {
            "badge_bg": "#DC2626",
            "badge_text": "#FFFFFF",
            "accent": "#EF4444",
            "soft_bg": "#FEF2F2",
            "soft_border": "#FECACA",
            "metric_text": "#B91C1C",
        }
    if "HIGH" in sev or "URGENT" in sev:
        return {
            "badge_bg": "#D97706",
            "badge_text": "#FFFFFF",
            "accent": "#F59E0B",
            "soft_bg": "#FFFBEB",
            "soft_border": "#FDE68A",
            "metric_text": "#B45309",
        }
    return {
        "badge_bg": "#0284C7",
        "badge_text": "#FFFFFF",
        "accent": "#0EA5E9",
        "soft_bg": "#F0F9FF",
        "soft_border": "#BAE6FD",
        "metric_text": "#0369A1",
    }


def _headline_font_size(headline: str) -> int:
    length = len(headline)
    if length <= 48:
        return 46
    if length <= 70:
        return 41
    if length <= 92:
        return 37
    return 34


def _build_bento_html(payload: dict[str, Any]) -> str:
    severity = trim_word_boundary(str(payload.get("severity", "CRITICAL")), 22, suffix="")
    palette = _severity_palette(severity)

    domain_badge = trim_word_boundary(str(payload.get("domain_badge", "CYBER INTELLIGENCE")), 28, suffix="")
    date_label = trim_word_boundary(str(payload.get("date_label", "LIVE BRIEF")), 26, suffix="")
    headline = trim_word_boundary(str(payload.get("headline", "Enterprise Cyber Intelligence Alert")), 112)
    subtitle = trim_word_boundary(
        str(payload.get("subtitle", "Verified primary advisory requiring immediate executive review.")),
        175,
    )

    # 3 KPI tiles
    default_metrics = [
        {"label": "SEVERITY", "value": severity, "sub": "Verified Primary Intel", "highlight": True},
        {"label": "SOURCE", "value": str(payload.get("source_short", "PRIMARY")), "sub": "Authoritative Feed", "highlight": False},
        {"label": "SCOPE", "value": str(payload.get("cve_or_scope", "ENTERPRISE")), "sub": "Priority Tracking", "highlight": False},
    ]
    raw_metrics = payload.get("metrics") or default_metrics
    metrics = []
    for idx in range(3):
        m = raw_metrics[idx] if idx < len(raw_metrics) else default_metrics[idx]
        metrics.append(
            {
                "label": html.escape(trim_word_boundary(str(m.get("label", "METRIC")), 24, suffix="")),
                "value": html.escape(trim_word_boundary(str(m.get("value", "N/A")), 26, suffix="")),
                "sub": html.escape(trim_word_boundary(str(m.get("sub", "")), 36)),
                "highlight": bool(m.get("highlight", idx == 0)),
            }
        )

    risk_title = html.escape(trim_word_boundary(str(payload.get("risk_title", "KEY FINDINGS & RISK")), 30, suffix=""))
    action_title = html.escape(trim_word_boundary(str(payload.get("action_title", "CISO / CIO ACTIONS")), 30, suffix=""))

    risk_bullets = [
        html.escape(trim_word_boundary(str(b), 180))
        for b in (payload.get("risk_bullets") or [])[:3]
    ]
    while len(risk_bullets) < 3:
        risk_bullets.append("Primary vendor or national CERT advisory confirmed.")

    action_bullets = [
        html.escape(trim_word_boundary(str(b), 180))
        for b in (payload.get("action_bullets") or [])[:3]
    ]
    while len(action_bullets) < 3:
        action_bullets.append("Validate exposure across internet-facing and critical systems.")

    takeaway_label = html.escape(
        trim_word_boundary(str(payload.get("takeaway_label", "EXECUTIVE TAKEAWAY · ENTERPRISE & GCC IMPACT")), 70, suffix="")
    )
    takeaway_text = html.escape(
        trim_word_boundary(
            str(payload.get("takeaway", "Prioritize immediate asset verification, patch deployment, and telemetry hunting.")),
            215,
        )
    )

    footer_kicker = html.escape(
        trim_word_boundary(str(payload.get("footer_kicker", "VINAY'S TAKE ON TECH · 90-MIN CYBER MONITOR")), 52, suffix="")
    )
    footer_meta = html.escape(
        trim_word_boundary(str(payload.get("footer_meta", "Verified Primary Intelligence · Qatar & Global")), 62)
    )

    headline_px = _headline_font_size(headline)

    metric_cards_html = "\n".join(
        f"""
        <div class="metric-card {'metric-highlight' if m['highlight'] else ''}">
          <div class="metric-label">{m['label']}</div>
          <div class="metric-value {'metric-value-alert' if m['highlight'] else ''}">{m['value']}</div>
          <div class="metric-sub">{m['sub']}</div>
        </div>
        """
        for m in metrics
    )

    risk_items_html = "\n".join(
        f"""
        <li class="bullet-item">
          <span class="dot dot-risk"></span>
          <span class="bullet-text">{item}</span>
        </li>
        """
        for item in risk_bullets
    )

    action_items_html = "\n".join(
        f"""
        <li class="bullet-item">
          <span class="step-badge">{i}</span>
          <span class="bullet-text">{item}</span>
        </li>
        """
        for i, item in enumerate(action_bullets, start=1)
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  html, body {{
    width: {CANVAS_WIDTH}px;
    height: {CANVAS_HEIGHT}px;
    overflow: hidden;
    background: #EEF2F7;
    font-family: "Liberation Sans", "DejaVu Sans", "Noto Sans", system-ui, -apple-system, sans-serif;
    color: #0F172A;
    -webkit-font-smoothing: antialiased;
  }}
  .canvas {{
    width: {CANVAS_WIDTH}px;
    height: {CANVAS_HEIGHT}px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background: linear-gradient(180deg, #F1F5F9 0%, #E7EEF6 100%);
  }}
  .content {{
    flex: 1;
    padding: 28px 30px 22px 30px;
    display: flex;
    flex-direction: column;
    gap: 18px;
    height: {CANVAS_HEIGHT - FOOTER_HEIGHT}px;
  }}

  /* Top Hero Header Card */
  .hero {{
    background: linear-gradient(135deg, #071022 0%, #0E1E3C 62%, #132B54 100%);
    border-radius: 24px;
    padding: 28px 32px 26px 32px;
    border-top: 6px solid {palette['accent']};
    box-shadow: 0 12px 30px rgba(7, 16, 34, 0.16);
    display: flex;
    flex-direction: column;
    gap: 14px;
  }}
  .pill-row {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }}
  .pill-group {{
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: nowrap;
  }}
  .pill {{
    display: inline-flex;
    align-items: center;
    padding: 7px 16px;
    border-radius: 999px;
    font-size: 16px;
    font-weight: 800;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    white-space: nowrap;
  }}
  .pill-severity {{
    background: {palette['badge_bg']};
    color: {palette['badge_text']};
  }}
  .pill-domain {{
    background: rgba(56, 189, 248, 0.18);
    color: #7DD3FC;
    border: 1.5px solid rgba(125, 211, 252, 0.35);
  }}
  .pill-date {{
    background: rgba(255, 255, 255, 0.10);
    color: #E2E8F0;
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 0.04em;
  }}
  .headline {{
    color: #FFFFFF;
    font-size: {headline_px}px;
    font-weight: 800;
    line-height: 1.14;
    letter-spacing: -0.015em;
  }}
  .subtitle {{
    color: #CBD5E1;
    font-size: 22px;
    font-weight: 500;
    line-height: 1.32;
  }}

  /* 3 KPI Metric Tiles */
  .metrics-row {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 16px;
  }}
  .metric-card {{
    background: #FFFFFF;
    border: 2px solid #DCE4EE;
    border-radius: 20px;
    padding: 18px 20px;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.05);
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 6px;
    min-height: 128px;
  }}
  .metric-highlight {{
    background: {palette['soft_bg']};
    border-color: {palette['soft_border']};
  }}
  .metric-label {{
    font-size: 15px;
    font-weight: 800;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #64748B;
  }}
  .metric-value {{
    font-size: 28px;
    font-weight: 800;
    color: #0F172A;
    line-height: 1.15;
    word-break: break-word;
  }}
  .metric-value-alert {{
    color: {palette['metric_text']};
  }}
  .metric-sub {{
    font-size: 17px;
    font-weight: 600;
    color: #475569;
    line-height: 1.25;
  }}

  /* Two-Column Bento Cards */
  .bento-grid {{
    flex: 1;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 18px;
    min-height: 0;
  }}
  .panel {{
    background: #FFFFFF;
    border: 2px solid #DCE4EE;
    border-radius: 22px;
    padding: 24px 24px 22px 24px;
    box-shadow: 0 6px 18px rgba(15, 23, 42, 0.05);
    display: flex;
    flex-direction: column;
    gap: 16px;
    overflow: hidden;
  }}
  .panel-header {{
    display: flex;
    align-items: center;
    gap: 12px;
    padding-bottom: 12px;
    border-bottom: 2px solid #F1F5F9;
  }}
  .accent-bar {{
    width: 8px;
    height: 28px;
    border-radius: 6px;
    flex-shrink: 0;
  }}
  .accent-risk {{
    background: {palette['accent']};
  }}
  .accent-action {{
    background: #059669;
  }}
  .panel-title {{
    font-size: 22px;
    font-weight: 800;
    letter-spacing: 0.03em;
    color: #0F172A;
    text-transform: uppercase;
  }}
  .bullet-list {{
    list-style: none;
    display: flex;
    flex-direction: column;
    gap: 16px;
    flex: 1;
    justify-content: space-around;
  }}
  .bullet-item {{
    display: flex;
    align-items: flex-start;
    gap: 13px;
  }}
  .dot {{
    width: 12px;
    height: 12px;
    border-radius: 50%;
    margin-top: 9px;
    flex-shrink: 0;
  }}
  .dot-risk {{
    background: {palette['accent']};
  }}
  .step-badge {{
    width: 30px;
    height: 30px;
    border-radius: 9px;
    background: #059669;
    color: #FFFFFF;
    font-size: 17px;
    font-weight: 800;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    margin-top: 2px;
  }}
  .bullet-text {{
    font-size: 21px;
    font-weight: 600;
    line-height: 1.34;
    color: #1E293B;
  }}

  /* Strategic Executive Takeaway Card */
  .takeaway {{
    background: #FFFFFF;
    border: 2px solid #CBD5E1;
    border-left: 8px solid #F59E0B;
    border-radius: 20px;
    padding: 18px 24px;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.05);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .takeaway-label {{
    font-size: 15px;
    font-weight: 800;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #B45309;
  }}
  .takeaway-text {{
    font-size: 21px;
    font-weight: 700;
    line-height: 1.34;
    color: #0F172A;
  }}

  /* Bottom Brand Footer (#071022 — right side reserved for Pillow unaltered logo composite) */
  .footer {{
    width: {CANVAS_WIDTH}px;
    height: {FOOTER_HEIGHT}px;
    background: {FOOTER_BG_HEX};
    border-top: 4px solid #FACC15;
    padding: 0 36px;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }}
  .footer-left {{
    max-width: 650px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .footer-kicker {{
    color: #FACC15;
    font-size: 18px;
    font-weight: 800;
    letter-spacing: 0.09em;
    text-transform: uppercase;
  }}
  .footer-meta {{
    color: #E2E8F0;
    font-size: 21px;
    font-weight: 600;
    line-height: 1.25;
  }}
  .footer-logo-slot {{
    width: 340px;
    height: 120px;
  }}
</style>
</head>
<body>
  <div class="canvas">
    <div class="content">
      <div class="hero">
        <div class="pill-row">
          <div class="pill-group">
            <span class="pill pill-severity">{html.escape(severity)}</span>
            <span class="pill pill-domain">{html.escape(domain_badge)}</span>
          </div>
          <span class="pill pill-date">{html.escape(date_label)}</span>
        </div>
        <div class="headline">{html.escape(headline)}</div>
        <div class="subtitle">{html.escape(subtitle)}</div>
      </div>

      <div class="metrics-row">
        {metric_cards_html}
      </div>

      <div class="bento-grid">
        <div class="panel">
          <div class="panel-header">
            <span class="accent-bar accent-risk"></span>
            <span class="panel-title">{risk_title}</span>
          </div>
          <ul class="bullet-list">
            {risk_items_html}
          </ul>
        </div>
        <div class="panel">
          <div class="panel-header">
            <span class="accent-bar accent-action"></span>
            <span class="panel-title">{action_title}</span>
          </div>
          <ul class="bullet-list">
            {action_items_html}
          </ul>
        </div>
      </div>

      <div class="takeaway">
        <div class="takeaway-label">{takeaway_label}</div>
        <div class="takeaway-text">{takeaway_text}</div>
      </div>
    </div>

    <div class="footer">
      <div class="footer-left">
        <div class="footer-kicker">{footer_kicker}</div>
        <div class="footer-meta">{footer_meta}</div>
      </div>
      <div class="footer-logo-slot"></div>
    </div>
  </div>
</body>
</html>
"""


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

    # Fit cleanly inside bottom-right footer slot with generous margins
    max_logo_w = 320
    max_logo_h = 112
    scale = min(max_logo_w / logo.width, max_logo_h / logo.height)
    target_w = max(1, int(round(logo.width * scale)))
    target_h = max(1, int(round(logo.height * scale)))
    logo_resized = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)

    footer_top = CANVAS_HEIGHT - FOOTER_HEIGHT + 4  # below 4px gold accent border
    footer_usable_h = FOOTER_HEIGHT - 4
    right_margin = 36

    paste_x = CANVAS_WIDTH - right_margin - target_w
    paste_y = footer_top + (footer_usable_h - target_h) // 2

    # Ensure solid #071022 backing under logo area, then alpha-composite unaltered logo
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
    """Render a 1080x1350 Bento PNG via Playwright Chromium and composite the VTT logo."""
    out_path = Path(output_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path = out_path.with_suffix(".raw.png")

    html_doc = _build_bento_html(payload)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(
            viewport={"width": CANVAS_WIDTH, "height": CANVAS_HEIGHT},
            device_scale_factor=1,
        )
        page.set_content(html_doc, wait_until="load")
        page.screenshot(path=str(raw_path), full_page=False)
        browser.close()

    try:
        composite_unaltered_logo(raw_path, out_path, Path(logo_path))
    finally:
        if raw_path.exists():
            raw_path.unlink()

    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render 1080x1350 VTT Bento infographic PNG with unaltered bottom-right logo"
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
    print(f"Rendered 1080x1350 Bento PNG: {rendered}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
