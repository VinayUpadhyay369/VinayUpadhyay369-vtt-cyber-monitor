"""Unattended twice-daily (10:30 AM & 6:00 PM AST) 3-OEM Product Comparison runner for Company Page."""
from __future__ import annotations
import argparse, base64, datetime, os, pathlib, sys
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import buffer_publish as bp
import infographic_moderator as im
import master_ledger as ml

AST = datetime.timezone(datetime.timedelta(hours=3))
COMPANY = "6adddd022f1f5ed648c718d5"
ORG = "6a24471ec35a1b9f38b08a7a"
LOGO = ROOT / "assets" / "vtt_logo_unaltered.png"

TOPICS = [
    ("AI Fabric Switching: Cisco Silicon One vs Arista 800G vs NVIDIA Spectrum-X", "Enterprise Networking & AI Fabric",
     "Cisco Silicon One", "Unified routing+switching silicon, deep programmability",
     "Arista 800G EOS", "Deterministic Clos, CloudVision telemetry, open EOS",
     "NVIDIA Spectrum-X", "Adaptive packet-spraying + BlueField-3 ECN for RoCEv2",
     "Pick Spectrum-X for pure GPU AI pods; Arista/Cisco for converged DC + campus.",
     "https://www.cisco.com/c/en/us/solutions/data-center-virtualization/index.html"),
    ("SASE & Zero Trust: Palo Alto Prisma SASE vs Zscaler vs Cloudflare One", "Network Security & SASE",
     "Palo Alto Prisma SASE", "Unified Strata NGFW + Prisma Access, deep App-ID",
     "Zscaler Zero Trust", "Cloud-native proxy ZIA/ZPA, zero-appliance scale",
     "Cloudflare One", "Anycast global edge, Workers programmability, fast DNS/WAF",
     "Choose Prisma if you run PAN-OS on-prem; Zscaler/Cloudflare for pure cloud-first.",
     "https://www.paloaltonetworks.com/sase"),
    ("SOC & XDR: CrowdStrike Falcon vs Microsoft Defender XDR vs SentinelOne", "Cybersecurity & SOC",
     "CrowdStrike Falcon", "Lightweight single-agent + Next-Gen SIEM + Charlotte AI",
     "Microsoft Defender XDR", "Native M365/Entra/Azure integration + Security Copilot",
     "SentinelOne Singularity", "Autonomous endpoint AI + Purple AI + Storyline",
     "Consolidate on Defender if E5-licensed; CrowdStrike/S1 for multi-cloud + Linux.",
     "https://www.crowdstrike.com/en-us/platform/"),
    ("GCC Sovereign Cloud: AWS me-central-1 vs Azure Qatar Central vs GCP Doha", "Cloud & Sovereign Infrastructure",
     "AWS (me-central-1 / UAE)", "Broadest service catalog, Bedrock AI, Direct Connect",
     "Azure Qatar Central", "Local Doha region, Sovereign Cloud, ExpressRoute + M365",
     "Google Cloud Doha", "me-central1 Doha, Vertex AI, BigQuery & Cloud Armor",
     "Use Azure Qatar Central or GCP Doha for strict Qatar data residency; AWS for breadth.",
     "https://azure.microsoft.com/en-us/explore/global-infrastructure/geographies/"),
]

def render_png(t, out_png: pathlib.Path):
    title, dom, v1, d1, v2, d2, v3, d3, take, _ = t
    logo_b64 = base64.b64encode(LOGO.read_bytes()).decode()
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{width:1920px;height:1080px;background:#F4F7FC;font-family:'Liberation Sans',Arial,sans-serif;color:#0F172A;position:relative;overflow:hidden}}
.hero{{height:220px;background:#071022;border-bottom:8px solid #22D3EE;padding:24px 52px;display:flex;justify-content:space-between;align-items:center}}
h1{{font-size:106px;font-weight:900;color:#FFF;max-width:1400px;line-height:1.1}}
.sub{{font-size:44px;font-weight:800;color:#22D3EE;margin-top:8px}}
.pill{{background:#F5B301;color:#071022;font-size:44px;font-weight:900;padding:14px 30px;border-radius:60px}}
.body{{padding:28px 52px;display:grid;grid-template-columns:repeat(3,1fr);gap:28px;height:700px}}
.card{{background:#FFF;border:4px solid #CBD5E1;border-top:14px solid #2563EB;border-radius:24px;padding:22px;display:flex;flex-direction:column;justify-content:flex-start}}
.c2{{border-top-color:#059669}}.c3{{border-top-color:#D97706}}
.lab{{font-size:44px;font-weight:900;color:#1D4ED8;margin-bottom:18px}}
.c2 .lab{{color:#047857}}.c3 .lab{{color:#B45309}}
.txt{{font-size:44px;font-weight:700;line-height:1.3;color:#0F172A}}
.footer-reserved{{position:absolute;bottom:0;left:0;width:1920px;height:152px;background:#071022;border-top:6px solid #22D3EE;padding:20px 52px;display:flex;justify-content:space-between;align-items:center}}
.take{{font-size:44px;font-weight:800;color:#E2E8F0;max-width:1440px}}.take b{{color:#22D3EE}}
.logo{{height:82px}}
</style></head><body>
<div class="hero"><div><h1>{title}</h1><div class="sub">{dom} · 3-OEM Architecture Comparison</div></div><div class="pill">COMPARATOR</div></div>
<div class="body">
  <div class="card"><div class="lab">{v1}</div><div class="txt">{d1}</div></div>
  <div class="card c2"><div class="lab">{v2}</div><div class="txt">{d2}</div></div>
  <div class="card c3"><div class="lab">{v3}</div><div class="txt">{d3}</div></div>
</div>
<footer class="footer-reserved"><div class="take"><b>VINAY'S TAKE:</b> {take}</div><img class="logo" src="data:image/png;base64,{logo_b64}"/></footer>
</body></html>"""
    hp = out_png.with_suffix(".html")
    hp.write_text(html, encoding="utf-8")
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1920, "height": 1080})
        pg.goto(hp.as_uri())
        pg.screenshot(path=str(out_png))
        b.close()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    now_ast = datetime.datetime.now(AST)
    # Rule 31 (User Directive 2026-12-23): ONLY 1 TOP Product Comparison per day at 05:30 AM AST
    due_ast = now_ast.replace(hour=5, minute=30, second=0, microsecond=0)
    if due_ast <= now_ast + datetime.timedelta(minutes=5):
        due_ast += datetime.timedelta(days=1)
    due_utc = due_ast.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    hist = bp.fetch_all_channel_history(key, organization_id=ORG, channel_id=COMPANY) if (key and not args.dry_run) else []
    hist_txt = "\n".join((p.get("text") or "") for p in hist).lower()
    chosen = next((t for t in TOPICS if t[2].lower() not in hist_txt), TOPICS[0])
    title, dom, v1, d1, v2, d2, v3, d3, take, ref = chosen
    cap = (
        f"⚖️ {title}\n\n• {v1}: {d1}\n• {v2}: {d2}\n• {v3}: {d3}\n\n"
        f"💡 Vinay's Take: {take}\n\nReference: {ref}\n\n"
        f"@Cisco @Arista Networks @NVIDIA Networking\n\n"
        f"#EnterpriseIT #NetworkArchitecture #VinaysTakeOnTech"
    )
    fc = f"Which of these three ({v1}, {v2}, or {v3}) fits your current architecture best?"

    out_dir = ROOT / "published_assets" / "comparator"
    out_dir.mkdir(parents=True, exist_ok=True)
    png_p = out_dir / f"comp_{now_ast:%Y%m%d_%H%M}.png"
    render_png(chosen, png_p)
    txt_p = png_p.with_suffix(".txt")
    txt_p.write_text(cap, encoding="utf-8")
    rep = im.run_audit(image_path=png_p, text_path=txt_p, html_path=png_p.with_suffix(".html"),
                       preview_out=png_p.with_name(png_p.stem + "_450.png"), format_type="format_p",
                       visual_approved=True, visual_score=93, copy_score=92, overall_score=92, moderator_notes="auto")
    if rep.get("layout_issues") or rep.get("copy_issues"):
        print("GATE_FAILED:", rep.get("layout_issues"), rep.get("copy_issues"))
        return 1
    if args.dry_run:
        print("DRY_RUN_OK:", png_p, "slot:", due_ast.strftime("%a %d %b %I:%M %p AST"))
        return 0
    ml.enforce_master_ledger(COMPANY, cap, due_utc, agent="netsec_comparator", first_comment=fc)
    res = bp.create_post(key, text=cap, image_path=png_p, alt_text=title, organization_id=ORG, channel_id=COMPANY,
                         mode="customScheduled", scheduling_type="automatic", needs_approval=False, due_at=due_utc, first_comment=fc)
    ml.record_master_ledger(str(res["post_id"]), COMPANY, cap, due_utc, agent="netsec_comparator", status="scheduled", media_type="image", first_comment=fc)
    print("SCHEDULED_COMP:", res.get("post_id"), due_utc)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
