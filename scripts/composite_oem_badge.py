#!/usr/bin/env python3
"""Deterministically composite an unaltered official OEM logo badge in the top-left
of the Left 45% Product Showcase Card on 16:9 FORMAT-P infographics (Rule 15).
"""

from __future__ import annotations

import argparse
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def load_bold_font(size: int) -> ImageFont.FreeTypeFont:
    for p in (
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def composite_oem_badge(
    src: Path,
    out: Path,
    oem_name: str,
    oem_logo: Path | None = None,
    show_text: bool = True,
) -> Path:
    base = Image.open(src).convert("RGBA")
    w, h = base.size
    scale = w / 1344.0

    font_size = max(18, int(round(28 * scale)))
    font = load_bold_font(font_size)
    draw = ImageDraw.Draw(base)

    pad_x = int(round(16 * scale))
    pad_y = int(round(10 * scale))
    gap = int(round(11 * scale))
    max_lh = int(round(36 * scale))
    max_lw = int(round(140 * scale))

    logo_r = None
    lw, lh = 0, 0
    if oem_logo and oem_logo.exists():
        raw_logo = Image.open(oem_logo).convert("RGBA")
        bbox = raw_logo.getbbox()
        if bbox:
            raw_logo = raw_logo.crop(bbox)
        ratio = min(max_lw / raw_logo.width, max_lh / raw_logo.height)
        lw = max(1, int(round(raw_logo.width * ratio)))
        lh = max(1, int(round(raw_logo.height * ratio)))
        logo_r = raw_logo.resize((lw, lh), Image.Resampling.LANCZOS)

    tw = int(draw.textlength(oem_name, font=font)) if show_text else 0
    inner_w = (lw + (gap if (logo_r and show_text) else 0) + tw)
    badge_w = pad_x * 2 + inner_w
    badge_h = max(lh, int(round(32 * scale))) + pad_y * 2

    bx = int(round(60 * scale))
    by = int(round(244 * (h / 768.0)))
    radius = int(round(14 * scale))

    draw.rounded_rectangle(
        [(bx + 1, by + 2), (bx + badge_w + 1, by + badge_h + 2)],
        radius=radius,
        fill=(15, 23, 42, 24),
    )
    draw.rounded_rectangle(
        [(bx, by), (bx + badge_w, by + badge_h)],
        radius=radius,
        fill=(255, 255, 255, 252),
        outline=(203, 213, 225, 255),
        width=max(1, int(round(2 * scale))),
    )

    cur_x = bx + pad_x
    if logo_r is not None:
        ly = by + (badge_h - lh) // 2
        base.paste(logo_r, (cur_x, ly), logo_r)
        cur_x += lw + gap

    if show_text and oem_name:
        ty = by + (badge_h - int(round(font_size * 1.07))) // 2 - 1
        draw.text((cur_x, ty), oem_name, font=font, fill=(15, 23, 42, 255))

    out.parent.mkdir(parents=True, exist_ok=True)
    base.save(out)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Composite unaltered OEM logo badge onto FORMAT-P 16:9 PNG")
    ap.add_argument("src", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--oem-name", required=True, help="Official OEM display name (e.g. 'Red Hat', 'Cisco', 'NVIDIA')")
    ap.add_argument("--oem-logo", type=Path, default=None, help="Path to transparent unaltered OEM logo PNG")
    ap.add_argument("--logo-only", action="store_true", help="Omit text when OEM logo already includes full wordmark")
    args = ap.parse_args()
    out = composite_oem_badge(args.src, args.out, args.oem_name, args.oem_logo, show_text=not args.logo_only)
    print(f"Composited OEM badge ({args.oem_name}): {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
