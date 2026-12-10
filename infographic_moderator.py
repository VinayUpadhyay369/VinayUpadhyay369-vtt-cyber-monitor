#!/usr/bin/env python3
"""Layer-1 Automated Pre-Publish Quality Moderator for VTT Product Release Intelligence.

Performs strict, objective visual, color-theme (Light Studio Bento body enforcement),
typography, whitespace, logo-footer, and copy checks BEFORE any image or post is allowed
to upload to Buffer, and generates a 450px LinkedIn Feed Simulation Preview PNG so the
Layer-2 Independent Moderator Subagent inspects the EXACT clarity a LinkedIn reader sees.

Outputs a SHA-256-locked JSON Moderator Report required by buffer_moderated_publish.py.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from PIL import Image
from playwright.sync_api import sync_playwright

FOOTER_BG = (7, 16, 34)  # #071022

JS_INFOGRAPHIC_AUDIT = r"""
() => {
  const issues = [];
  const metrics = {
    viewportWidth: window.innerWidth,
    viewportHeight: window.innerHeight,
    minFontPx: 9999,
    minFontPctWidth: 9999,
    headlineFontPx: 0,
    cardCount: 0,
    maxCardEmptyRatio: 0,
    minCardBgLuminance: 999,
    bodyBgLuminance: 999,
    textElementsChecked: 0,
  };

  const W = window.innerWidth;
  const H = window.innerHeight;

  const parseRgbLum = (bgStr) => {
    if (!bgStr) return null;
    const m = bgStr.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
    if (!m) return null;
    const r = Number(m[1]), g = Number(m[2]), b = Number(m[3]);
    const a = m[4] !== undefined ? Number(m[4]) : 1;
    if (a === 0) return null;
    return Math.round((0.2126 * r + 0.7152 * g + 0.0722 * b) * 10) / 10;
  };

  // 0. Light Studio Bento Canvas Background Gate (dark navy body is forbidden)
  for (const selector of ['body', '.canvas', 'main']) {
    const el = document.querySelector(selector);
    if (!el) continue;
    const bgLum = parseRgbLum(window.getComputedStyle(el).backgroundColor);
    if (bgLum !== null) {
      metrics.bodyBgLuminance = Math.min(metrics.bodyBgLuminance, bgLum);
      if (bgLum < 205) {
        issues.push({
          type: 'DARK_BODY_CANVAS_VIOLATION',
          detail: `${selector} background luminance is ${bgLum} (< 205 Light Studio floor). Use #F4F7FC–#F8FAFC light off-white body canvas; reserve #060E1F/#071022 strictly for Zone 1 Hero & Zone 4 Footer.`
        });
      }
    }
  }
  if (metrics.bodyBgLuminance === 999) metrics.bodyBgLuminance = -1;

  // 1. Canvas overflow check
  if (document.documentElement.scrollWidth > W + 2 || document.documentElement.scrollHeight > H + 2) {
    issues.push({
      type: 'CANVAS_OVERFLOW',
      detail: `Document scroll ${document.documentElement.scrollWidth}x${document.documentElement.scrollHeight} exceeds viewport ${W}x${H}`
    });
  }

  // 2. Check every visible text element for minimum readable font size & clipping
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seenEls = new Set();
  let node;
  while ((node = walker.nextNode())) {
    const txt = (node.textContent || '').trim();
    if (!txt) continue;
    const el = node.parentElement;
    if (!el || seenEls.has(el)) continue;
    seenEls.add(el);

    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) continue;

    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;

    const fontPx = parseFloat(style.fontSize) || 0;
    const pctW = (fontPx / W) * 100;
    metrics.textElementsChecked++;

    if (fontPx < metrics.minFontPx) {
      metrics.minFontPx = Math.round(fontPx * 10) / 10;
      metrics.minFontPctWidth = Math.round(pctW * 100) / 100;
    }
    if (el.tagName === 'H1' && fontPx > metrics.headlineFontPx) {
      metrics.headlineFontPx = Math.round(fontPx * 10) / 10;
    }

    // Strict mobile-first legibility floor: >= 2.25% of canvas width (~27px on 1200px)
    if (pctW < 2.25) {
      issues.push({
        type: 'TEXT_TOO_SMALL',
        detail: `"${txt.slice(0, 45)}" is ${fontPx.toFixed(1)}px (${pctW.toFixed(2)}% of width < 2.25% floor)`
      });
    }

    // Check clipping outside viewport
    if (r.left < -1 || r.right > W + 1 || r.top < -1 || r.bottom > H + 1) {
      issues.push({
        type: 'TEXT_CLIPPED_VIEWPORT',
        detail: `"${txt.slice(0, 45)}" extends outside ${W}x${H} viewport`
      });
    }
  }

  // Headline size check (>= 5.5% of canvas width, e.g., >= 66px on 1200px)
  if (metrics.headlineFontPx > 0 && (metrics.headlineFontPx / W) * 100 < 5.5) {
    issues.push({
      type: 'HEADLINE_TOO_SMALL',
      detail: `H1 headline is ${metrics.headlineFontPx}px (${((metrics.headlineFontPx / W) * 100).toFixed(2)}% < 5.5% width floor)`
    });
  }

  // 3. Card overflow, footer intrusion, light card color theme, and wasted dead-whitespace check
  const footer = document.querySelector('.footer-reserved, footer');
  const footerTop = footer ? footer.getBoundingClientRect().top : H;
  const cards = document.querySelectorAll('.card, .panel, .bento-card');
  const lightSurfaceEls = document.querySelectorAll('.card, .panel, .bento-card, .flow-node');
  metrics.cardCount = cards.length;

  lightSurfaceEls.forEach((surface, idx) => {
    if (surface.classList.contains('cli-terminal') || surface.classList.contains('code-card')) return;
    const bgLum = parseRgbLum(window.getComputedStyle(surface).backgroundColor);
    if (bgLum !== null) {
      metrics.minCardBgLuminance = Math.min(metrics.minCardBgLuminance, bgLum);
      if (bgLum < 215) {
        issues.push({
          type: 'DARK_CARD_VIOLATION',
          detail: `Card/Flow block #${idx + 1} background luminance is ${bgLum} (< 215). VTT Light Studio Bento cards must be crisp white (#FFFFFF) or bright tint (>= 215), never dark navy.`
        });
      }
    }
  });
  if (metrics.minCardBgLuminance === 999) metrics.minCardBgLuminance = -1;

  cards.forEach((card, i) => {
    const cr = card.getBoundingClientRect();
    if (card.scrollHeight > card.clientHeight + 3 || card.scrollWidth > card.clientWidth + 3) {
      issues.push({
        type: 'CARD_OVERFLOW',
        detail: `Card #${i + 1} scroll ${card.scrollWidth}x${card.scrollHeight} > client ${card.clientWidth}x${card.clientHeight}`
      });
    }
    if (cr.bottom > footerTop + 1) {
      issues.push({
        type: 'FOOTER_COLLISION',
        detail: `Card #${i + 1} bottom ${Math.round(cr.bottom)} collides with footer top ${Math.round(footerTop)}`
      });
    }

    // Measure dead vertical void inside card
    const children = Array.from(card.children).filter((c) => {
      const s = window.getComputedStyle(c);
      return s.position !== 'absolute' && s.display !== 'none';
    });
    if (children.length > 0 && cr.height > 0) {
      let minTop = 99999, maxBot = 0, usedHeight = 0;
      children.forEach((c) => {
        const r = c.getBoundingClientRect();
        if (r.height > 0) {
          minTop = Math.min(minTop, r.top);
          maxBot = Math.max(maxBot, r.bottom);
          usedHeight += r.height;
        }
      });
      const style = window.getComputedStyle(card);
      const padV = (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0);
      const innerH = Math.max(1, cr.height - padV);
      const emptyRatio = Math.max(0, 1 - (usedHeight / innerH));
      if (emptyRatio > metrics.maxCardEmptyRatio) {
        metrics.maxCardEmptyRatio = Math.round(emptyRatio * 100) / 100;
      }
      if (emptyRatio > 0.36) {
        issues.push({
          type: 'EXCESSIVE_DEAD_WHITESPACE',
          detail: `Card #${i + 1} has ${Math.round(emptyRatio * 100)}% empty vertical void (> 36% max). Fill with value or tighten layout.`
        });
      }
    }
  });

  // 4. SVG text bounds & overlap check
  const boxesOverlap = (a, b, pad = 2) =>
    !(a.right - pad <= b.left || a.left + pad >= b.right || a.bottom - pad <= b.top || a.top + pad >= b.bottom);

  document.querySelectorAll('svg').forEach((svg, sIdx) => {
    const sr = svg.getBoundingClientRect();
    const texts = Array.from(svg.querySelectorAll('text'));
    const tBoxes = [];
    texts.forEach((t) => {
      const label = (t.textContent || '').trim();
      if (!label) return;
      const tb = t.getBoundingClientRect();
      tBoxes.push({ label, rect: tb });
      if (tb.left < sr.left - 2 || tb.right > sr.right + 2 || tb.top < sr.top - 2 || tb.bottom > sr.bottom + 2) {
        issues.push({
          type: 'SVG_TEXT_CLIPPED',
          detail: `SVG #${sIdx + 1} text "${label}" clips outside SVG bounds`
        });
      }
    });
    for (let i = 0; i < tBoxes.length; i++) {
      for (let j = i + 1; j < tBoxes.length; j++) {
        if (boxesOverlap(tBoxes[i].rect, tBoxes[j].rect, 1)) {
          issues.push({
            type: 'SVG_TEXT_OVERLAP',
            detail: `SVG #${sIdx + 1} "${tBoxes[i].label}" overlaps "${tBoxes[j].label}"`
          });
        }
      }
    }
  });

  return { metrics, issues };
}
"""


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pixel_list(img: Image.Image) -> list[tuple[int, int, int]]:
    if hasattr(img, "get_flattened_data"):
        return list(img.get_flattened_data())
    return list(img.getdata())


def audit_png_image(
    image_path: Path,
    preview_out: Path | None = None,
    format_type: str = "auto",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    img = Image.open(image_path).convert("RGB")
    w, h = img.size
    aspect = round(w / h, 3)

    resolved_fmt = format_type.lower().strip()
    if resolved_fmt == "auto":
        stem_l = image_path.stem.lower()
        if "format_p" in stem_l or "product_release" in stem_l or "product_launch" in stem_l:
            resolved_fmt = "format_p"
        elif "format_t" in stem_l or "tech_learning" in stem_l:
            resolved_fmt = "format_t"
        elif "format_i" in stem_l or "incident" in stem_l:
            resolved_fmt = "format_i"

    is_portrait_ok = (0.66 <= aspect <= 0.86) and w >= 800 and h >= 1000
    is_landscape_ok = (1.50 <= aspect <= 1.85) and w >= 1200 and h >= 680
    if not (is_portrait_ok or is_landscape_ok):
        if (w < 800) or (aspect < 1.0 and h < 1000) or (aspect >= 1.0 and (w < 1200 or h < 680)):
            issues.append({
                "type": "LOW_RESOLUTION",
                "detail": f"Image is {w}x{h}; minimum resolution is 800x1000 (portrait 3:4-4:5) or 1200x680 (landscape 16:9)."
            })
        if not ((0.66 <= aspect <= 0.86) or (1.50 <= aspect <= 1.85)):
            issues.append({
                "type": "BAD_ASPECT_RATIO",
                "detail": f"Aspect ratio {aspect} ({w}x{h}) is outside approved LinkedIn Portrait (0.66-0.86) or 16:9 Landscape (1.50-1.85)."
            })

    # Verify VTT Light Studio Bento Body Theme (Zone 2 & Zone 3: y in 23%..84% must be bright light canvas + crisp white cards)
    body_crop = img.crop((int(w * 0.03), int(h * 0.23), int(w * 0.97), int(h * 0.84)))
    body_px = _pixel_list(body_crop)
    body_lums = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in body_px]
    body_mean_lum = round(sum(body_lums) / max(1, len(body_lums)), 1)
    body_bright_ratio = round(sum(1 for lum in body_lums if lum >= 200) / max(1, len(body_lums)), 3)
    body_dark_ratio = round(sum(1 for lum in body_lums if lum < 80) / max(1, len(body_lums)), 3)

    if body_mean_lum < 185.0 or body_bright_ratio < 0.65 or body_dark_ratio > 0.25:
        issues.append({
            "type": "DARK_BODY_CANVAS_VIOLATION",
            "detail": (
                f"Zone 2–3 body fails VTT Light Studio Bento color rule "
                f"(mean_lum={body_mean_lum} < 185, bright={body_bright_ratio:.1%} < 65%, dark={body_dark_ratio:.1%} > 25%). "
                f"Use #F4F7FC light studio canvas + #FFFFFF crisp cards; reserve #060E1F/#071022 ONLY for Zone 1 Hero & Zone 4 Footer."
            ),
        })

    # FORMAT-P Rule 14 check: Stage pill (GENERAL AVAILABILITY / NEW LAUNCH) MUST sit on RIGHT SIDE aligned with headline (NOT top-left, NOT floating at top edge)
    hero_right_mid_gold_px = 0
    hero_top_edge_gold_px = 0
    hero_tl_gold_px = 0
    if resolved_fmt == "format_p" and aspect >= 1.45:
        right_mid_crop = img.crop((int(w * 0.70), int(h * 0.055), int(w * 0.98), int(h * 0.165)))
        top_edge_crop = img.crop((int(w * 0.02), int(h * 0.005), int(w * 0.98), int(h * 0.048)))
        tl_crop = img.crop((int(w * 0.02), int(h * 0.005), int(w * 0.30), int(h * 0.10)))
        hero_right_mid_gold_px = sum(1 for r, g, b in _pixel_list(right_mid_crop) if r > 180 and g > 120 and b < 85)
        hero_top_edge_gold_px = sum(1 for r, g, b in _pixel_list(top_edge_crop) if r > 180 and g > 120 and b < 85)
        hero_tl_gold_px = sum(1 for r, g, b in _pixel_list(tl_crop) if r > 180 and g > 120 and b < 85)
        if hero_right_mid_gold_px < 1200 or hero_tl_gold_px > 400 or hero_top_edge_gold_px > 1200:
            issues.append({
                "type": "STAGE_BADGE_NOT_RIGHT_SIDE",
                "detail": (
                    f"FORMAT-P stage badge (e.g. GENERAL AVAILABILITY) must sit on the RIGHT SIDE vertically aligned with the headline, "
                    f"NOT top-left and NOT floating above the title at the top edge "
                    f"(right_mid_gold={hero_right_mid_gold_px}, top_edge_gold={hero_top_edge_gold_px}, top_left_gold={hero_tl_gold_px})."
                ),
            })

    # Verify #071022 dark navy footer bar across bottom 7% & bright VTT logo pixels in bottom-right
    footer_crop = img.crop((0, int(h * 0.93), w, h))
    footer_px = _pixel_list(footer_crop)
    dark_hits = sum(1 for r, g, b in footer_px if r < 25 and g < 35 and b < 60)
    footer_dark_ratio = round(dark_hits / max(1, len(footer_px)), 3)
    if footer_dark_ratio < 0.55:
        issues.append({
            "type": "MISSING_NAVY_FOOTER",
            "detail": f"Bottom dark-navy (#071022) VTT brand footer bar not detected (navy_ratio={footer_dark_ratio:.2f} < 0.55)."
        })

    # Check bottom-right quadrant (logo zone) has bright white & gold pixels
    logo_crop = img.crop((int(w * 0.70), int(h * 0.89), int(w * 0.98), int(h * 0.99)))
    px = _pixel_list(logo_crop)
    white_px = sum(1 for r, g, b in px if r > 200 and g > 200 and b > 200)
    gold_px = sum(1 for r, g, b in px if r > 180 and g > 140 and b < 80)
    if white_px < 200 or gold_px < 30:
        issues.append({
            "type": "MISSING_VTT_LOGO",
            "detail": f"Unaltered VTT white+gold logo not clearly detected in bottom-right footer (white={white_px}, gold={gold_px})."
        })

    # Footer overlap & bottom-edge clipping guard (catches VINAY'S TAKE spilling onto cards or cut at bottom)
    bottom_strip = img.crop((int(w * 0.02), max(0, h - 5), int(w * 0.68), h))
    bot_px = _pixel_list(bottom_strip)
    bot_bright = sum(1 for r, g, b in bot_px if (r + g + b) / 3 > 140)
    bot_bright_ratio = round(bot_bright / max(1, len(bot_px)), 4)
    if bot_bright_ratio > 0.015:
        issues.append({
            "type": "FOOTER_BOTTOM_TEXT_CLIPPED",
            "detail": f"Footer text touches/clips the bottom 5px edge (bright_ratio={bot_bright_ratio:.3f} > 0.015). Extend footer height or shorten takeaway."
        })

    # Detect navy footer top boundary and verify clean separation below cyan line + cyan VINAY'S TAKE: prefix
    footer_top_y = int(h * 0.86)
    for yy in range(int(h * 0.94), int(h * 0.78), -1):
        row_s = [img.getpixel((int(w * f), yy)) for f in (0.12, 0.35, 0.55, 0.78, 0.92)]
        lums = [(r + g + b) / 3 for r, g, b in row_s]
        if (sum(lums) / len(lums)) > 120 and min(lums) > 60:
            footer_top_y = yy + 1
            break
    footer_cyan_px = 0
    if footer_top_y < int(h * 0.96):
        seam_crop = img.crop((int(w * 0.03), min(h - 1, footer_top_y + 5), int(w * 0.66), min(h, footer_top_y + 9)))
        seam_px = _pixel_list(seam_crop)
        seam_bright = sum(1 for r, g, b in seam_px if (r + g + b) / 3 > 165)
        seam_bright_ratio = round(seam_bright / max(1, len(seam_px)), 4)
        if seam_bright_ratio > 0.025:
            issues.append({
                "type": "FOOTER_TOP_TEXT_OVERLAP",
                "detail": f"Footer text collides with the top seam at y={footer_top_y} (bright_ratio={seam_bright_ratio:.3f} > 0.025)."
            })
        prefix_crop = img.crop((int(w * 0.02), min(h - 1, footer_top_y + 8), int(w * 0.28), h - 4))
        footer_cyan_px = sum(1 for r, g, b in _pixel_list(prefix_crop) if r < 110 and g > 150 and b > 205)
        if footer_cyan_px < 120:
            issues.append({
                "type": "MISSING_FOOTER_VINAYS_TAKE_PREFIX",
                "detail": f"Cyan 'VINAY'S TAKE:' prefix not detected in left footer (cyan_px={footer_cyan_px} < 120)."
            })

    # Optional OCR guard (when tesseract is available): catches DUPLICATE_VINAYS_TAKE or FORBIDDEN_GENERIC_TAKEAWAY_LABEL on PNGs
    ocr_engine = shutil.which("tesseract")
    if ocr_engine:
        import subprocess
        body_tmp = image_path.with_suffix(".ocr_body.png")
        foot_tmp = image_path.with_suffix(".ocr_foot.png")
        try:
            body_crop.save(body_tmp)
            img.crop((0, footer_top_y, int(w * 0.70), h)).save(foot_tmp)
            b_txt = subprocess.run([ocr_engine, str(body_tmp), "stdout"], capture_output=True, text=True, timeout=15).stdout
            f_txt = subprocess.run([ocr_engine, str(foot_tmp), "stdout"], capture_output=True, text=True, timeout=15).stdout
            if re.search(r"KEY\s+TAKEAWAY", b_txt + "\n" + f_txt, re.IGNORECASE):
                issues.append({
                    "type": "FORBIDDEN_GENERIC_TAKEAWAY_LABEL",
                    "detail": "Forbidden 'KEY TAKEAWAY' label detected; Rule 14 requires 'VINAY'S TAKE:' in footer only."
                })
            if re.search(r"VINAY.?S\s+TAKE", b_txt, re.IGNORECASE):
                issues.append({
                    "type": "DUPLICATE_VINAYS_TAKE",
                    "detail": "'VINAY'S TAKE' detected inside body cards; Rule 14 keeps 'VINAY'S TAKE:' strictly in the bottom footer ONLY (no duplication)."
                })
        finally:
            body_tmp.unlink(missing_ok=True)
            foot_tmp.unlink(missing_ok=True)

    # Generate realistic 450px LinkedIn Feed Simulation Preview (simulates LinkedIn resize + JPEG compression)
    feed_preview_path = preview_out or image_path.with_name(image_path.stem + "_feed_preview_450px.png")
    preview_w = 450
    preview_h = int(round(h * (preview_w / w)))
    resized = img.resize((preview_w, preview_h), Image.Resampling.LANCZOS)
    jpeg_buf = io.BytesIO()
    resized.save(jpeg_buf, format="JPEG", quality=82, optimize=True)
    jpeg_buf.seek(0)
    sim_img = Image.open(jpeg_buf).convert("RGB")
    sim_img.save(feed_preview_path, format="PNG")

    metrics = {
        "width": w,
        "height": h,
        "aspect_ratio": aspect,
        "format_type": resolved_fmt,
        "body_mean_luminance": body_mean_lum,
        "body_bright_ratio": body_bright_ratio,
        "body_dark_ratio": body_dark_ratio,
        "hero_right_mid_gold_px": hero_right_mid_gold_px,
        "hero_top_edge_gold_px": hero_top_edge_gold_px,
        "hero_tl_gold_px": hero_tl_gold_px,
        "footer_dark_ratio": footer_dark_ratio,
        "footer_bottom_bright_ratio": bot_bright_ratio,
        "footer_cyan_px": footer_cyan_px,
        "logo_white_px": white_px,
        "logo_gold_px": gold_px,
        "feed_preview_path": str(feed_preview_path),
        "feed_preview_size": f"{preview_w}x{preview_h}",
    }
    return metrics, issues


def audit_copy(text: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    cleaned = text.strip()
    if not cleaned:
        issues.append({"type": "EMPTY_COPY", "detail": "LinkedIn caption is empty"})
    if len(cleaned) >= 3000:
        issues.append({"type": "COPY_TOO_LONG", "detail": f"{len(cleaned)} chars >= 3000 LinkedIn limit"})
    if "**" in cleaned or re.search(r"(?m)^#{1,6}\s", cleaned):
        issues.append({"type": "RAW_MARKDOWN", "detail": "Raw Markdown (** or ##) found in LinkedIn plain text"})
    if re.search(r"\b(?:VTT\s+(?:Rubric|Score)|90-?M(?:IN)?\s+(?:CYBER\s+)?MONITOR|FORMAT-[1-4NIPTV]\b|\(\d{2,3}/100\))", cleaned, re.IGNORECASE):
        issues.append({"type": "INTERNAL_SCORE_OR_CODE_LEAK", "detail": "Internal rubric score or format code leaked into public LinkedIn copy"})
    if "https://" not in cleaned:
        issues.append({"type": "MISSING_PRIMARY_URL", "detail": "No verified https:// primary source URL found"})
    if "#VinaysTakeOnTech" not in cleaned:
        issues.append({"type": "MISSING_BRAND_HASHTAG", "detail": "Missing #VinaysTakeOnTech hashtag"})
    if "@" not in cleaned:
        issues.append({"type": "MISSING_MENTIONS", "detail": "No @ mentions found"})
    return issues


def run_audit(
    *,
    image_path: Path,
    text_path: Path,
    html_path: Path | None = None,
    preview_out: Path | None = None,
    format_type: str = "auto",
    visual_approved: bool = False,
    visual_score: int = 0,
    copy_score: int = 0,
    overall_score: int = 0,
    moderator_notes: str = "",
) -> dict[str, Any]:
    dom_metrics: dict[str, Any] = {}
    layout_issues: list[dict[str, Any]] = []

    if html_path and html_path.exists():
        html_raw = html_path.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"KEY\s+TAKEAWAY", html_raw, re.IGNORECASE):
            layout_issues.append({
                "type": "FORBIDDEN_GENERIC_TAKEAWAY_LABEL",
                "detail": "HTML contains forbidden 'KEY TAKEAWAY'; Rule 14 requires 'VINAY'S TAKE:' in footer only."
            })
        vt_hits = len(re.findall(r"VINAY.?S\s+TAKE", html_raw, re.IGNORECASE))
        if vt_hits > 1:
            layout_issues.append({
                "type": "DUPLICATE_VINAYS_TAKE",
                "detail": f"HTML contains 'VINAY'S TAKE' {vt_hits} times; Rule 14 requires ONCE ONLY in the bottom footer."
            })
        img = Image.open(image_path)
        vw, vh = img.size
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": vw, "height": vh}, device_scale_factor=1)
            page.goto(html_path.as_uri(), wait_until="networkidle")
            dom_audit = page.evaluate(JS_INFOGRAPHIC_AUDIT)
            browser.close()
        dom_metrics = dom_audit["metrics"]
        layout_issues.extend(dom_audit["issues"])

    png_metrics, png_issues = audit_png_image(image_path, preview_out=preview_out, format_type=format_type)
    layout_issues.extend(png_issues)

    copy_text = text_path.read_text(encoding="utf-8")
    copy_issues = audit_copy(copy_text)
    # Rule 18: Verified Zero-Day posts MUST open Line 1 with ZERO-DAY (and carry 0-DAY crimson+gold shield on FORMAT-I)
    _first_line = (copy_text.strip().splitlines()[0] if copy_text.strip() else "")
    _mentions_zday = bool(re.search(r"\b(?:zero[-\s]?day|0[-\s]?day)\b", copy_text, re.IGNORECASE))
    if format_type == "format_i" and _mentions_zday:
        if not re.search(r"(?:zero[-\s]?day|0[-\s]?day)", _first_line, re.IGNORECASE):
            copy_issues.append({
                "type": "ZERO_DAY_MISSING_OPENING_ALERT",
                "detail": "Rule 18 requires verified zero-day cyber posts to open Line 1 with '🚨 ZERO-DAY ALERT:' (above the fold).",
            })
        # Verify Crimson + Gold 0-DAY Shield pixels in top-right hero of FORMAT-I PNG
        with Image.open(image_path).convert("RGB") as _zi:
            _zw, _zh = _zi.size
            _zbox = _zi.crop((int(_zw * 0.80), int(_zh * 0.01), int(_zw * 0.99), int(_zh * 0.16)))
            _zpx = _pixel_list(_zbox)
            _zred = sum(1 for r, g, b in _zpx if r > 155 and g < 70 and b < 70)
            _zgold = sum(1 for r, g, b in _zpx if r > 180 and g > 120 and b < 85)
            if _zred < 500 or _zgold < 300:
                layout_issues.append({
                    "type": "ZERO_DAY_SHIELD_MISSING",
                    "detail": f"Rule 18 requires the crimson+gold '0-DAY' shield emblem on the right side of the hero banner for verified zero-day FORMAT-I advisories (red_px={_zred}, gold_px={_zgold}).",
                })
    # Rule 17: FORMAT-2 Architect-to-CTO 4-Lens Pre-Decision Gate (CCIE + CISM + COBIT + TOGAF + CTO required)
    if format_type == "format_2":
        missing_lenses = [l for l in ("CCIE", "CISM", "COBIT", "TOGAF", "CTO") if not re.search(rf"\b{l}\b", copy_text, re.IGNORECASE)]
        if missing_lenses:
            copy_issues.append({
                "type": "FORMAT2_MISSING_4LENS_COVERAGE",
                "detail": f"Rule 17 requires all 4 pre-CTO lenses + CTO decision in FORMAT-2 decks; missing: {', '.join(missing_lenses)}",
            })

    automated_pass = (len(layout_issues) == 0) and (len(copy_issues) == 0)
    scores_ok = (visual_score >= 92) and (copy_score >= 90) and (overall_score >= 90)

    if automated_pass and visual_approved and scores_ok:
        status = "APPROVED"
    elif automated_pass and not visual_approved:
        status = "NEEDS_VISUAL_MODERATOR"
    else:
        status = "REJECTED"

    return {
        "status": status,
        "automated_pass": automated_pass,
        "visual_moderator_approved": bool(visual_approved and scores_ok),
        "visual_score": visual_score,
        "copy_score": copy_score,
        "moderator_score": overall_score,
        "moderator_notes": moderator_notes,
        "image_path": str(image_path.resolve()),
        "image_sha256": sha256_file(image_path),
        "text_path": str(text_path.resolve()),
        "text_sha256": sha256_file(text_path),
        "text_length": len(copy_text.strip()),
        "png_metrics": png_metrics,
        "dom_metrics": dom_metrics,
        "layout_issues": layout_issues,
        "copy_issues": copy_issues,
        "required_visual_checklist": [
            "single_vinays_take_footer_only_zero_duplication",
            "no_key_takeaway_or_generic_label",
            "stage_badge_right_side_aligned_with_headline_for_format_p",
            "right_side_product_value_add_cards_for_format_p",
            "official_oem_logo_badge_and_large_product_visual_for_format_p",
            "zero_text_overlapping_3d_blocks_or_borders",
            "zero_footer_overlap_or_bottom_clipping",
            "zero_internal_scores_format_codes_or_agent_names",
            "giant_crisp_typography_readable_at_450px",
            "format_2_4lens_ccie_cism_cobit_togaf_plus_cto_decision_6_to_8_slides",
            "zero_day_crimson_gold_shield_and_line1_alert_when_verified",
            "unaltered_vtt_logo_bottom_right_navy_footer",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Pre-publish Moderator Gate for VTT Infographics")
    parser.add_argument("--image-path", required=True, help="Final composited PNG path")
    parser.add_argument("--text-file", required=True, help="Plain-text LinkedIn post file")
    parser.add_argument("--html-path", default=None, help="Optional HTML source for DOM font/whitespace audit")
    parser.add_argument("--preview-out", default=None, help="Optional path for 450px LinkedIn feed preview PNG")
    parser.add_argument(
        "--format-type",
        default="auto",
        choices=["auto", "format_p", "format_t", "format_i", "format_n", "format_4", "format_1", "format_2", "format_3"],
        help="Master visual format for format-specific Rule 13/14 checks (default: auto)",
    )
    parser.add_argument("--visual-approved", action="store_true", help="Set ONLY after independent Moderator subagent approves")
    parser.add_argument("--visual-score", type=int, default=0)
    parser.add_argument("--copy-score", type=int, default=0)
    parser.add_argument("--overall-score", type=int, default=0)
    parser.add_argument("--moderator-notes", default="")
    parser.add_argument("--out-report", required=True, help="Output JSON Moderator report path")
    args = parser.parse_args()

    report = run_audit(
        image_path=Path(args.image_path),
        text_path=Path(args.text_file),
        html_path=Path(args.html_path) if args.html_path else None,
        preview_out=Path(args.preview_out) if args.preview_out else None,
        format_type=args.format_type,
        visual_approved=args.visual_approved,
        visual_score=args.visual_score,
        copy_score=args.copy_score,
        overall_score=args.overall_score,
        moderator_notes=args.moderator_notes,
    )
    Path(args.out_report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["automated_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
