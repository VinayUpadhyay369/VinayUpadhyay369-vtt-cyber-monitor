#!/usr/bin/env python3
"""FORMAT-P 16:9 product-release infographic renderer (Rule 15 / Rule 14 compliant).

1920x1080 canvas authored 1:1 in CSS px (so infographic_moderator DOM audit sees real sizes).
Zone 1  #071022 hero: H1 headline (left) + gold stage pill (RIGHT, vertically beside headline)
Zone 2  light studio body: LEFT 45% product showcase card (official OEM logo badge when
        available else typographic OEM badge, zero-text product visual, 2 pills)
        RIGHT 55% giant-font value stack (WHAT THE UPDATE IS / WHAT VALUE IT ADDS /
        PRODUCT VALUE & IMPACT + decision pill)
Zone 4  #071022 footer: single bold-cyan verdict label + unaltered VTT logo.
"""
from __future__ import annotations

import base64
import hashlib
import html as htmlmod
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

LOGO_SHA_PREFIX = "dc63f3f5"
W, H = 1920, 1080

OEM_LOGO_FILES = {
    "amazon web services": "aws_logo_official.png",
    "aws": "aws_logo_official.png",
    "nutanix": "nutanix_logo_official.png",
    "red hat": "redhat_logo_official.png",
    "rubrik": "rubrik_logo_official.png",
    "zscaler": "zscaler_logo_official.png",
}

DOMAIN_ACCENT = {
    "network": ("#2563EB", "#DBEAFE"),
    "security": ("#DC2626", "#FEE2E2"),
    "cyber": ("#DC2626", "#FEE2E2"),
    "cloud": ("#0284C7", "#E0F2FE"),
    "ai": ("#7C3AED", "#EDE9FE"),
    "devops": ("#059669", "#D1FAE5"),
    "virtual": ("#059669", "#D1FAE5"),
    "storage": ("#059669", "#D1FAE5"),
}


def _esc(s: str) -> str:
    return htmlmod.escape(s or "", quote=True)


def _accent(domain: str) -> tuple[str, str]:
    d = (domain or "").lower()
    for k, v in DOMAIN_ACCENT.items():
        if k in d:
            return v
    return ("#2563EB", "#DBEAFE")


def _logo_b64(path: Path) -> str:
    raw = path.read_bytes()
    if not hashlib.sha256(raw).hexdigest().startswith(LOGO_SHA_PREFIX):
        raise RuntimeError("VTT logo SHA-256 mismatch")
    return base64.b64encode(raw).decode()


def find_oem_logo(vendor: str, logo_dir: Path | None) -> Path | None:
    if not logo_dir:
        return None
    v = (vendor or "").lower()
    for key, fname in OEM_LOGO_FILES.items():
        if key in v and (logo_dir / fname).is_file():
            return logo_dir / fname
    return None


def _visual_svg(accent: str, tint: str, seed: str) -> str:
    n = int(hashlib.sha256(seed.encode()).hexdigest()[:6], 16)
    # deterministic zero-text isometric stack + node graph
    off = (n % 5) * 14
    return f"""<svg viewBox="0 0 760 360" width="100%" height="100%" preserveAspectRatio="xMidYMid meet">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{accent}"/><stop offset="1" stop-color="#071022"/></linearGradient></defs>
<g stroke="{accent}" stroke-width="5" opacity=".35" fill="none">
<path d="M120 {250-off} L380 150 L640 {250-off}"/><path d="M120 {250-off} L380 310 L640 {250-off}"/><path d="M380 40 L380 310"/></g>
<g>
<rect x="230" y="215" width="300" height="70" rx="16" fill="url(#g)" opacity=".95"/>
<rect x="230" y="140" width="300" height="70" rx="16" fill="{accent}" opacity=".85"/>
<rect x="230" y="65" width="300" height="70" rx="16" fill="#FFFFFF" stroke="{accent}" stroke-width="6"/>
<circle cx="290" cy="100" r="14" fill="{accent}"/><rect x="320" y="90" width="150" height="20" rx="10" fill="{tint}"/>
<circle cx="290" cy="175" r="12" fill="#FFFFFF"/><rect x="320" y="166" width="150" height="18" rx="9" fill="#FFFFFF" opacity=".7"/>
<circle cx="290" cy="250" r="12" fill="#FFFFFF" opacity=".8"/><rect x="320" y="241" width="150" height="18" rx="9" fill="#FFFFFF" opacity=".5"/>
</g>
<g fill="{accent}"><circle cx="120" cy="{250-off}" r="22"/><circle cx="640" cy="{250-off}" r="22"/><circle cx="380" cy="40" r="18"/></g>
<g fill="#FFFFFF" stroke="{accent}" stroke-width="5"><circle cx="120" cy="{250-off}" r="9"/><circle cx="640" cy="{250-off}" r="9"/><circle cx="380" cy="40" r="7"/></g>
</svg>"""


def build_formatp_html(p: dict[str, Any], vtt_logo: Path, oem_logo_dir: Path | None = None) -> str:
    accent, tint = _accent(p.get("domain", ""))
    oem_logo = find_oem_logo(p.get("vendor", ""), oem_logo_dir)
    if oem_logo:
        badge = f'<div class="badge"><img src="data:image/png;base64,{base64.b64encode(oem_logo.read_bytes()).decode()}"></div>'
    else:
        badge = f'<div class="badge"><span>{_esc(p["oem_short"])}</span></div>'
    pills = "".join(f'<span class="pill">{_esc(t)}</span>' for t in p["pills"][:2])
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:{W}px;height:{H}px;overflow:hidden}}
body{{background:#F4F7FC;font-family:'Liberation Sans','Inter',Arial,sans-serif;color:#0F172A;position:relative}}
.hero{{position:absolute;left:0;top:0;width:{W}px;height:300px;background:#071022;border-bottom:8px solid #22D3EE;padding:14px 48px 0 48px}}
h1{{font-size:106px;line-height:.96;font-weight:900;color:#FFFFFF;letter-spacing:-2px;width:1380px;max-height:218px;overflow:hidden}}
.sub{{position:absolute;left:48px;bottom:8px;font-size:44px;font-weight:800;color:#22D3EE;white-space:nowrap}}
.stage{{position:absolute;right:48px;top:70px;background:#F5B301;color:#071022;font-size:48px;font-weight:900;padding:26px 40px;border-radius:70px;white-space:nowrap}}
.body{{position:absolute;left:0;top:308px;width:{W}px;height:602px}}
.left{{position:absolute;left:36px;top:14px;width:830px;height:574px;background:{tint};border:5px solid {accent};border-radius:30px;padding:22px}}
.badge{{position:absolute;left:22px;top:22px;background:#FFFFFF;border-radius:20px;border:4px solid #CBD5E1;padding:12px 24px;height:96px;display:flex;align-items:center;z-index:2}}
.badge img{{height:68px;max-width:300px;object-fit:contain}}
.badge span{{font-size:48px;font-weight:900;color:{accent};letter-spacing:-1px;white-space:nowrap}}
.vis{{position:absolute;left:22px;right:22px;top:92px;height:340px}}
.pills{{position:absolute;left:22px;right:22px;bottom:20px;display:flex;gap:16px}}
.pill{{background:#FFFFFF;color:#0F172A;border:4px solid {accent};font-size:44px;font-weight:900;padding:8px 22px;border-radius:50px;white-space:nowrap}}
.right{{position:absolute;left:890px;top:14px;width:994px;height:574px}}
.card{{position:absolute;left:0;width:994px;height:182px;background:#FFFFFF;border:4px solid #CBD5E1;border-left-width:18px;border-radius:24px;padding:12px 26px 10px 24px;overflow:hidden}}
.c1{{top:0;border-left-color:#2563EB}}.c2{{top:196px;border-left-color:#059669}}.c3{{top:392px;border-left-color:#D97706}}
.lab{{font-size:44px;font-weight:900;letter-spacing:.5px;line-height:1.1}}
.c1 .lab{{color:#1D4ED8}}.c2 .lab{{color:#047857}}.c3 .lab{{color:#B45309}}
.txt{{font-size:44px;font-weight:700;line-height:1.14;color:#0F172A;margin-top:4px;max-height:100px;overflow:hidden}}
.dec{{position:absolute;right:20px;top:10px;background:#071022;color:#22D3EE;font-size:44px;font-weight:900;padding:6px 26px;border-radius:40px;white-space:nowrap}}
.footer-reserved{{position:absolute;left:0;top:910px;width:{W}px;height:170px;background:#071022;border-top:6px solid #22D3EE}}
.take{{position:absolute;left:40px;top:12px;width:1480px;font-size:46px;font-weight:800;line-height:1.16;color:#E2E8F0;max-height:140px;overflow:hidden}}
.take b{{color:#22D3EE;font-weight:900}}
.logo{{position:absolute;right:36px;top:30px;height:104px}}
</style></head><body>
<div class="hero"><h1>{_esc(p["headline"])}</h1><div class="sub">{_esc(p["subtitle"])}</div><div class="stage">{_esc(p["stage"])}</div></div>
<div class="body">
 <div class="left">{badge}<div class="vis">{_visual_svg(accent, tint, p["seed"])}</div><div class="pills">{pills}</div></div>
 <div class="right">
  <div class="card c1"><div class="lab">WHAT THE UPDATE IS</div><div class="txt">{_esc(p["what"])}</div></div>
  <div class="card c2"><div class="lab">WHAT VALUE IT ADDS</div><div class="txt">{_esc(p["value"])}</div></div>
  <div class="card c3"><div class="lab">PRODUCT IMPACT</div><div class="txt">{_esc(p["impact"])}</div></div>
 </div>
</div>
<footer class="footer-reserved"><div class="take"><b>VINAY'S TAKE:</b> {_esc(p["take"])}</div><img class="logo" src="data:image/png;base64,{_logo_b64(vtt_logo)}"></footer>
</body></html>"""


def render_formatp_png(p: dict[str, Any], out_png: Path, vtt_logo: Path, oem_logo_dir: Path | None = None) -> Path:
    html_path = out_png.with_suffix(".html")
    html_path.write_text(build_formatp_html(p, vtt_logo, oem_logo_dir), encoding="utf-8")
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
        pg.goto(html_path.as_uri(), wait_until="networkidle")
        pg.screenshot(path=str(out_png), type="png")
        b.close()
    return html_path
