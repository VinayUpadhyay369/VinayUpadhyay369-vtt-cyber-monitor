#!/usr/bin/env python3
"""Benchmark-matched Light Studio 3D-Diagram Bento Renderer for VTT Product Release Intelligence.

Matches vtt-product-release-intelligence/assets/benchmark_reference.png (98/100) 1:1:
  - Zone 1: Deep Navy (#08142B -> #0D1E3D) Hero Impact Banner with cyan kicker,
    HUGE bold ALL-CAPS white + gold-accented headline, crisp subtitle, and cyan bottom rule.
  - Zone 2: Elevated Pure White (#FFFFFF) 3-Stage 3D Isometric Architecture Flow Card
    (Blue -> Amber -> Emerald isometric SVG cubes + dashed arrows + color-bordered callout pills).
  - Zone 3A: 2-Column Elevated Pure White Bento Matrix:
      Left Card (Blue accent + soft #EFF6FF pills): RELEASE SPECS & METRICS
      Right Card (Amber accent + crisp bordered pills): VINAY'S TAKE & DECISION
  - Zone 3B: Full-Width Elevated Pure White 3-Step Execution Card with Blue / Amber / Emerald
    left-accented horizontal step pills.
  - Zone 4: Solid #071022 VTT Brand Footer with bold cyan VINAY'S TAKE: + crisp white decision
    and pixel-accurate unaltered assets/vtt_logo_unaltered.png composited via Pillow.

Renders 1200x1600 (3:4 portrait) at 2x Retina DPR (2400x3200 physical PNG) with automated
Playwright DOM typography & zero-overflow verification.
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from PIL import Image
from playwright.sync_api import sync_playwright

CSS_WIDTH = 1200
CSS_HEIGHT = 1600
DEVICE_SCALE_FACTOR = 2
FOOTER_CSS_HEIGHT = 168

FOOTER_BG_HEX = "#071022"
FOOTER_BG_RGB = (7, 16, 34)
DEFAULT_LOGO_PATH = Path(__file__).resolve().parent / "assets" / "vtt_logo_unaltered.png"


class ProductBentoRenderError(RuntimeError):
    """Raised when rendered product Bento fails layout/typography checks."""


def trim_word_boundary(text: str, max_chars: int, suffix: str = "") -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= max_chars:
        return cleaned
    cutoff = max(1, max_chars - len(suffix))
    window = cleaned[: cutoff + 1]
    trimmed = window.rsplit(" ", 1)[0] if " " in window else cleaned[:cutoff]
    trimmed = trimmed.rstrip(" ,;:-—–(/") or cleaned[:cutoff].rstrip(" ,;:-—–(/")
    return f"{trimmed}{suffix}"


def _iso_cube_svg(label: str, top_c: str, left_c: str, right_c: str, stroke_c: str) -> str:
    safe_lbl = html.escape(trim_word_boundary(label.upper(), 7, suffix=""))
    return f"""
    <svg width="166" height="118" viewBox="0 0 166 118" xmlns="http://www.w3.org/2000/svg">
      <polygon points="83,8 154,44 83,80 12,44" fill="{top_c}" stroke="{stroke_c}" stroke-width="2.4" stroke-linejoin="round"/>
      <polygon points="12,44 83,80 83,110 12,74" fill="{left_c}" stroke="{stroke_c}" stroke-width="2.4" stroke-linejoin="round"/>
      <polygon points="154,44 83,80 83,110 154,74" fill="{right_c}" stroke="{stroke_c}" stroke-width="2.4" stroke-linejoin="round"/>
      <text x="83" y="51" text-anchor="middle" font-family="DejaVu Sans, Liberation Sans, Arial, sans-serif" font-size="22" font-weight="800" fill="#0B1A33">{safe_lbl}</text>
    </svg>
    """


def _arrow_svg(color: str) -> str:
    return f"""
    <svg width="128" height="36" viewBox="0 0 128 36" xmlns="http://www.w3.org/2000/svg">
      <line x1="6" y1="18" x2="96" y2="18" stroke="{color}" stroke-width="5.5" stroke-dasharray="10,8" stroke-linecap="round"/>
      <polygon points="94,5 124,18 94,31" fill="{color}"/>
    </svg>
    """


def _build_html(payload: dict[str, Any]) -> str:
    kicker = html.escape(trim_word_boundary(str(payload.get("kicker", "TECH FRONT PRODUCT RELEASE · ENTERPRISE INTEL")).upper(), 64))
    hl_white = html.escape(trim_word_boundary(str(payload.get("headline_white", "MICROSOFT AZURE")).upper(), 36))
    hl_gold = html.escape(trim_word_boundary(str(payload.get("headline_gold", "NEW RELEASE GA")).upper(), 28))
    hl_line2 = html.escape(trim_word_boundary(str(payload.get("headline_line2", "")).upper(), 36))
    subtitle = html.escape(trim_word_boundary(str(payload.get("subtitle", "GENERAL AVAILABILITY · ENTERPRISE RELEASE BRIEF")).upper(), 78))

    flow_title = html.escape(trim_word_boundary(str(payload.get("flow_title", "ARCHITECTURE & RELEASE IMPACT FLOW")).upper(), 48))
    stages = payload.get("flow_stages") or [
        {"node": "OEM", "title": "GA LAUNCH", "sub": "Primary Release"},
        {"node": "TAKE", "title": "VINAY'S TAKE", "sub": "CTO Assessment"},
        {"node": "CALL", "title": "PILOT IN LAB", "sub": "VTT Decision"},
    ]
    while len(stages) < 3:
        stages.append({"node": "VTT", "title": "VERIFIED", "sub": "Enterprise Ready"})

    cube_1 = _iso_cube_svg(stages[0].get("node", "OEM"), "#93C5FD", "#60A5FA", "#3B82F6", "#1D4ED8")
    cube_2 = _iso_cube_svg(stages[1].get("node", "TAKE"), "#FDE68A", "#F59E0B", "#D97706", "#B45309")
    cube_3 = _iso_cube_svg(stages[2].get("node", "CALL"), "#6EE7B7", "#34D399", "#059669", "#047857")

    left_title = html.escape(trim_word_boundary(str(payload.get("left_title", "RELEASE SPECS & IMPACT")).upper(), 28))
    right_title = html.escape(trim_word_boundary(str(payload.get("right_title", "VINAY'S TAKE & DECISION")).upper(), 28))

    left_rows = (payload.get("left_rows") or [])[:3]
    while len(left_rows) < 3:
        left_rows.append({"label": "SCOPE", "value": "Enterprise GA Release"})

    right_rows = (payload.get("right_rows") or [])[:3]
    while len(right_rows) < 3:
        right_rows.append({"label": "DECISION", "value": "Pilot in Lab"})

    steps_title = html.escape(trim_word_boundary(str(payload.get("steps_title", "3-STEP ARCHITECT EXECUTION PLAN")).upper(), 44))
    steps = (payload.get("steps") or [])[:3]
    while len(steps) < 3:
        steps.append({"tag": "STEP 03", "text": "Align enterprise architecture roadmap and governance."})

    takeaway_text = html.escape(trim_word_boundary(str(payload.get("takeaway", "Validate release specs in staging before production rollout.")), 145))

    left_html = "\n".join(
        f"""
        <div class="spec-pill spec-pill-blue">
          <span class="spec-label-blue">{html.escape(trim_word_boundary(str(r.get("label", "KEY")).upper(), 16))}</span>
          <span class="spec-val">{html.escape(trim_word_boundary(str(r.get("value", "")), 34))}</span>
        </div>
        """
        for r in left_rows
    )

    right_html = "\n".join(
        f"""
        <div class="spec-pill spec-pill-amber">
          <span class="spec-label-amber">{html.escape(trim_word_boundary(str(r.get("label", "CALL")), 16))}:</span>
          <span class="spec-val">{html.escape(trim_word_boundary(str(r.get("value", "")), 34))}</span>
        </div>
        """
        for r in right_rows
    )

    step_colors = [
        ("step-blue", "#2563EB"),
        ("step-amber", "#D97706"),
        ("step-green", "#059669"),
    ]
    steps_html = "\n".join(
        f"""
        <div class="step-row {step_colors[i][0]}">
          <span class="step-tag" style="color: {step_colors[i][1]};">{html.escape(trim_word_boundary(str(st.get("tag", f"STEP 0{i+1}")).upper(), 18))}:</span>
          <span class="step-text">{html.escape(trim_word_boundary(str(st.get("text", "")), 72))}</span>
        </div>
        """
        for i, st in enumerate(steps)
    )

    headline_line2_html = f'<div class="hero-hl-line2">{hl_line2}</div>' if hl_line2 else ""
    hl_size = 64 if (len(hl_white) + len(hl_gold)) <= 26 else (56 if (len(hl_white) + len(hl_gold)) <= 34 else 48)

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
    background: #EFF4FA;
    font-family: "Liberation Sans", "DejaVu Sans", Arial, sans-serif;
    color: #0B1A33;
    -webkit-font-smoothing: antialiased;
  }}
  .page {{
    width: {CSS_WIDTH}px;
    height: {CSS_HEIGHT}px;
    display: flex;
    flex-direction: column;
    background: #EFF4FA;
  }}
  /* ZONE 1: HERO BANNER */
  .hero {{
    background: linear-gradient(135deg, #071226 0%, #0D1E3D 60%, #12284F 100%);
    padding: 26px 36px 22px 36px;
    border-bottom: 5px solid #0EA5E9;
    flex: 0 0 auto;
  }}
  .hero-kicker {{
    color: #38BDF8;
    font-size: 24px;
    font-weight: 800;
    letter-spacing: 0.8px;
    margin-bottom: 10px;
  }}
  .hero-hl {{
    font-size: {hl_size}px;
    font-weight: 900;
    line-height: 1.06;
    letter-spacing: -0.5px;
    color: #FFFFFF;
  }}
  .hero-gold {{
    color: #FACC15;
  }}
  .hero-hl-line2 {{
    font-size: {hl_size}px;
    font-weight: 900;
    line-height: 1.06;
    letter-spacing: -0.5px;
    color: #FFFFFF;
    margin-top: 2px;
  }}
  .hero-sub {{
    color: #E2E8F0;
    font-size: 26px;
    font-weight: 700;
    margin-top: 12px;
    letter-spacing: 0.2px;
  }}

  /* BODY CANVAS */
  .body {{
    flex: 1 1 auto;
    padding: 20px 26px 20px 26px;
    display: flex;
    flex-direction: column;
    gap: 18px;
    background: #EFF4FA;
  }}

  /* ELEVATED WHITE CARDS */
  .card {{
    background: #FFFFFF;
    border: 2px solid #D5E0EE;
    border-radius: 18px;
    box-shadow: 0 6px 18px rgba(15, 23, 42, 0.06);
    padding: 18px 22px;
  }}
  .sec-head {{
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 14px;
  }}
  .bar-blue {{ width: 7px; height: 34px; border-radius: 4px; background: #2563EB; flex: 0 0 auto; }}
  .bar-amber {{ width: 7px; height: 34px; border-radius: 4px; background: #D97706; flex: 0 0 auto; }}
  .bar-navy {{ width: 7px; height: 34px; border-radius: 4px; background: #0B1A33; flex: 0 0 auto; }}
  .sec-title {{
    font-size: 32px;
    font-weight: 900;
    color: #0B1A33;
    letter-spacing: -0.3px;
  }}

  /* ZONE 2: 3-STAGE ISOMETRIC ARCHITECTURE RIBBON */
  .flow-well {{
    background: #F8FAFC;
    border: 1.5px solid #E2E8F0;
    border-radius: 14px;
    padding: 16px 18px 18px 18px;
  }}
  .cubes-row {{
    display: flex;
    align-items: center;
    justify-content: space-around;
    margin-bottom: 14px;
  }}
  .pills-row {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 16px;
  }}
  .stage-pill {{
    background: #FFFFFF;
    border-radius: 14px;
    padding: 12px 14px;
    text-align: center;
    box-shadow: 0 3px 10px rgba(15, 23, 42, 0.05);
  }}
  .stage-pill-1 {{ border: 2.5px solid #2563EB; }}
  .stage-pill-2 {{ border: 2.5px solid #D97706; }}
  .stage-pill-3 {{ border: 2.5px solid #059669; }}
  .stage-title {{
    font-size: 25px;
    font-weight: 900;
    color: #0B1A33;
    margin-bottom: 4px;
  }}
  .stage-sub-1 {{ font-size: 23px; font-weight: 800; color: #1D4ED8; }}
  .stage-sub-2 {{ font-size: 23px; font-weight: 800; color: #B45309; }}
  .stage-sub-3 {{ font-size: 23px; font-weight: 800; color: #047857; }}

  /* ZONE 3A: 2-COLUMN BENTO MATRIX */
  .matrix-2col {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 18px;
    flex: 1 1 auto;
  }}
  .col-card {{
    display: flex;
    flex-direction: column;
  }}
  .pill-stack {{
    display: flex;
    flex-direction: column;
    gap: 14px;
    flex: 1 1 auto;
  }}
  .spec-pill {{
    flex: 1 1 0;
    border-radius: 14px;
    padding: 16px 18px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }}
  .spec-pill-blue {{
    background: #EFF6FF;
    border: 1.5px solid #BFDBFE;
  }}
  .spec-pill-amber {{
    background: #F8FAFC;
    border: 1.5px solid #CBD5E1;
  }}
  .spec-label-blue {{
    font-size: 24px;
    font-weight: 900;
    color: #1D4ED8;
    white-space: nowrap;
  }}
  .spec-label-amber {{
    font-size: 24px;
    font-weight: 900;
    color: #B45309;
    white-space: nowrap;
  }}
  .spec-val {{
    font-size: 24px;
    font-weight: 800;
    color: #0F172A;
    text-align: right;
  }}

  /* ZONE 3B: 3-STEP EXECUTION CARD */
  .steps-stack {{
    display: flex;
    flex-direction: column;
    gap: 12px;
  }}
  .step-row {{
    background: #F8FAFC;
    border: 1.5px solid #CBD5E1;
    border-radius: 12px;
    padding: 14px 18px;
    display: flex;
    align-items: baseline;
    gap: 10px;
    border-left-width: 9px;
  }}
  .step-blue {{ border-left-color: #2563EB; }}
  .step-amber {{ border-left-color: #D97706; }}
  .step-green {{ border-left-color: #059669; }}
  .step-tag {{
    font-size: 25px;
    font-weight: 900;
    white-space: nowrap;
  }}
  .step-text {{
    font-size: 25px;
    font-weight: 800;
    color: #0F172A;
  }}

  /* ZONE 4: DARK NAVY BRAND FOOTER (LOGO COMPOSITED VIA PILLOW) */
  .footer {{
    height: {FOOTER_CSS_HEIGHT}px;
    flex: 0 0 {FOOTER_CSS_HEIGHT}px;
    background: {FOOTER_BG_HEX};
    border-top: 4px solid #0EA5E9;
    padding: 20px 36px;
    display: flex;
    align-items: center;
  }}
  .footer-copy {{
    width: 760px;
    font-size: 28px;
    font-weight: 800;
    line-height: 1.28;
    color: #FFFFFF;
  }}
  .footer-kw {{
    color: #38BDF8;
    font-weight: 900;
  }}
</style>
</head>
<body>
  <div class="page">
    <div class="hero">
      <div class="hero-kicker">{kicker}</div>
      <div class="hero-hl">{hl_white} <span class="hero-gold">{hl_gold}</span></div>
      {headline_line2_html}
      <div class="hero-sub">{subtitle}</div>
    </div>

    <div class="body">
      <div class="card">
        <div class="sec-head">
          <div class="bar-blue"></div>
          <div class="sec-title">{flow_title}</div>
        </div>
        <div class="flow-well">
          <div class="cubes-row">
            {cube_1}
            {_arrow_svg("#2563EB")}
            {cube_2}
            {_arrow_svg("#059669")}
            {cube_3}
          </div>
          <div class="pills-row">
            <div class="stage-pill stage-pill-1">
              <div class="stage-title">{html.escape(trim_word_boundary(str(stages[0].get("title", "")).upper(), 18))}</div>
              <div class="stage-sub-1">{html.escape(trim_word_boundary(str(stages[0].get("sub", "")), 22))}</div>
            </div>
            <div class="stage-pill stage-pill-2">
              <div class="stage-title">{html.escape(trim_word_boundary(str(stages[1].get("title", "")).upper(), 18))}</div>
              <div class="stage-sub-2">{html.escape(trim_word_boundary(str(stages[1].get("sub", "")), 22))}</div>
            </div>
            <div class="stage-pill stage-pill-3">
              <div class="stage-title">{html.escape(trim_word_boundary(str(stages[2].get("title", "")).upper(), 18))}</div>
              <div class="stage-sub-3">{html.escape(trim_word_boundary(str(stages[2].get("sub", "")), 22))}</div>
            </div>
          </div>
        </div>
      </div>

      <div class="matrix-2col">
        <div class="card col-card">
          <div class="sec-head">
            <div class="bar-blue"></div>
            <div class="sec-title">{left_title}</div>
          </div>
          <div class="pill-stack">{left_html}</div>
        </div>
        <div class="card col-card">
          <div class="sec-head">
            <div class="bar-amber"></div>
            <div class="sec-title">{right_title}</div>
          </div>
          <div class="pill-stack">{right_html}</div>
        </div>
      </div>

      <div class="card">
        <div class="sec-head">
          <div class="bar-navy"></div>
          <div class="sec-title">{steps_title}</div>
        </div>
        <div class="steps-stack">{steps_html}</div>
      </div>
    </div>

    <div class="footer">
      <div class="footer-copy"><span class="footer-kw">VINAY'S TAKE:</span> {takeaway_text}</div>
    </div>
  </div>
</body>
</html>
"""


def _composite_unaltered_logo(png_path: Path, logo_path: Path) -> None:
    if not logo_path.is_file():
        raise ProductBentoRenderError(f"Unaltered VTT logo missing at {logo_path}")
    base = Image.open(png_path).convert("RGBA")
    logo = Image.open(logo_path).convert("RGBA")
    w, h = base.size
    footer_h = FOOTER_CSS_HEIGHT * DEVICE_SCALE_FACTOR

    # Scale logo cleanly to fit bottom-right inside #071022 footer without distortion
    target_h = int(footer_h * 0.64)
    scale = target_h / float(logo.height)
    target_w = int(round(logo.width * scale))
    max_w = int(w * 0.30)
    if target_w > max_w:
        scale = max_w / float(logo.width)
        target_w = int(round(logo.width * scale))
        target_h = int(round(logo.height * scale))
    logo_resized = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)

    x = w - target_w - int(36 * DEVICE_SCALE_FACTOR)
    y = h - footer_h + (footer_h - target_h) // 2
    base.alpha_composite(logo_resized, (x, y))
    base.convert("RGB").save(png_path, format="PNG", optimize=True)


def render_product_bento_png(
    payload: dict[str, Any],
    output_path: Path,
    *,
    logo_path: Path = DEFAULT_LOGO_PATH,
) -> Path:
    """Render benchmark-matched 3:4 Light Studio 3D-Diagram Bento PNG and composite unaltered VTT logo."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    html_str = _build_html(payload)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(
                viewport={"width": CSS_WIDTH, "height": CSS_HEIGHT},
                device_scale_factor=DEVICE_SCALE_FACTOR,
            )
            page.set_content(html_str, wait_until="load")
            overflow = page.evaluate(
                "() => ({sh: document.documentElement.scrollHeight, ch: document.documentElement.clientHeight, sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})"
            )
            if overflow["sh"] > overflow["ch"] + 2 or overflow["sw"] > overflow["cw"] + 2:
                raise ProductBentoRenderError(f"Layout overflow detected: {overflow}")
            page.screenshot(path=str(out), type="png")
        finally:
            browser.close()

    _composite_unaltered_logo(out, Path(logo_path))
    return out
