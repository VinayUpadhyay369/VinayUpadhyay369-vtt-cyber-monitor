"""Unattended daily 02:30 AM AST 3:4 Portrait Tech Learning infographic runner for Personal Profile."""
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
PERSONAL = "6a244779c687a22dd469cdc4"
ORG = "6a24471ec35a1b9f38b08a7a"
LOGO = ROOT / "assets" / "vtt_logo_unaltered.png"

TOPICS = [
    ("NVIDIA SPECTRUM-X 800G", "Adaptive Routing & ECN",
     "WHY STATIC ECMP STALLS", "Elephant GPU flows collide on static 5-tuple ECMP, spiking AllReduce tail latency.",
     "SPECTRUM-X + BLUEFIELD-3", "Hardware packet-spraying + early ECN pacing delivers 1.6x AI fabric throughput.",
     "AI clusters win or lose on tail latency—pair adaptive routing with ECN tuning.",
     "@NVIDIA Networking", "https://www.nvidia.com/en-us/networking/spectrumx/"),
    ("CISCO SILICON ONE", "Unified 800G Routing",
     "LEGACY CHIP FRAGMENTATION", "Separate routing and switching ASICs force complex OSes and inconsistent telemetry.",
     "UNIFIED PROGRAMMABLE SILICON", "One architecture from enterprise leaf to 51.2Tbps AI spine with deep buffers.",
     "Standardizing on unified silicon cuts Day-2 ops complexity across DC and WAN.",
     "@Cisco", "https://www.cisco.com/c/en/us/solutions/silicon-one/index.html"),
    ("PALO ALTO PRISMA SASE", "AI Access Security",
     "SHADOW AI BLIND SPOTS", "Employees paste sensitive data into unsanctioned GenAI apps bypassing legacy VPNs.",
     "INLINE AI RUNTIME SECURITY", "Cloud-native SWG + CASB inspects prompts, blocks data leaks, and enforces Zero Trust.",
     "Inspect AI traffic inline at the SASE edge before data leaves your tenant.",
     "@Palo Alto Networks", "https://www.paloaltonetworks.com/sase"),
]

def render_png(t, out_png: pathlib.Path):
    title, sub, l1, t1, l2, t2, take, _, _ = t
    logo_b64 = base64.b64encode(LOGO.read_bytes()).decode()
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{width:1200px;height:1600px;background:#F4F7FC;font-family:'Liberation Sans',Arial,sans-serif;color:#0F172A;position:relative;overflow:hidden}}
.hero{{height:240px;background:#071022;border-bottom:8px solid #22D3EE;padding:24px 40px;display:flex;justify-content:space-between;align-items:center}}
h1{{font-size:68px;font-weight:900;color:#FFF;max-width:820px;line-height:1.05}}
.sub{{font-size:30px;font-weight:800;color:#22D3EE;margin-top:8px}}
.pill{{background:#F5B301;color:#071022;font-size:28px;font-weight:900;padding:12px 24px;border-radius:50px}}
.body{{padding:28px 40px;display:flex;flex-direction:column;gap:24px;height:1180px}}
.card{{flex:1;background:#FFF;border:4px solid #CBD5E1;border-left:16px solid #2563EB;border-radius:24px;padding:34px;display:flex;flex-direction:column;justify-content:center}}
.c2{{border-left-color:#059669}}
.lab{{font-size:34px;font-weight:900;color:#1D4ED8;margin-bottom:14px}}
.c2 .lab{{color:#047857}}
.txt{{font-size:38px;font-weight:700;line-height:1.3;color:#0F172A}}
.footer-reserved{{position:absolute;bottom:0;left:0;width:1200px;height:172px;background:#071022;border-top:6px solid #22D3EE;padding:20px 40px;display:flex;justify-content:space-between;align-items:center}}
.take{{font-size:30px;font-weight:800;color:#E2E8F0;max-width:820px;line-height:1.2}}.take b{{color:#22D3EE}}
.logo{{height:80px}}
</style></head><body>
<div class="hero"><div><h1>{title}</h1><div class="sub">{sub}</div></div><div class="pill">TECH LEARNING</div></div>
<div class="body">
  <div class="card"><div class="lab">{l1}</div><div class="txt">{t1}</div></div>
  <div class="card c2"><div class="lab">{l2}</div><div class="txt">{t2}</div></div>
</div>
<footer class="footer-reserved"><div class="take"><b>VINAY'S TAKE:</b> {take}</div><img class="logo" src="data:image/png;base64,{logo_b64}"/></footer>
</body></html>"""
    hp = out_png.with_suffix(".html")
    hp.write_text(html, encoding="utf-8")
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1200, "height": 1600})
        pg.goto(hp.as_uri())
        pg.screenshot(path=str(out_png))
        b.close()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    now_ast = datetime.datetime.now(AST)
    due_ast = now_ast.replace(hour=2, minute=30, second=0, microsecond=0)
    if due_ast <= now_ast + datetime.timedelta(minutes=5):
        due_ast += datetime.timedelta(days=1)
    due_utc = due_ast.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    hist = bp.fetch_all_channel_history(key, organization_id=ORG, channel_id=PERSONAL) if (key and not args.dry_run) else []
    hist_txt = "\n".join((p.get("text") or "") for p in hist).lower()
    chosen = next((t for t in TOPICS if t[0].lower() not in hist_txt), TOPICS[0])
    title, sub, l1, t1, l2, t2, take, mention, ref = chosen
    cap = f"📘 {title}: {sub}\n\n• {l1}: {t1}\n• {l2}: {t2}\n\n💡 Vinay's Take: {take}\n\nReference: {ref}\n\n{mention}\n\n#TechLearning #EnterpriseIT #VinaysTakeOnTech"
    fc = f"How are you applying {title} in your architecture?"

    out_dir = ROOT / "published_assets" / "tech_learning"
    out_dir.mkdir(parents=True, exist_ok=True)
    png_p = out_dir / f"tl_{now_ast:%Y%m%d_%H%M}.png"
    render_png(chosen, png_p)
    if args.dry_run:
        print("DRY_RUN_OK:", png_p, "slot:", due_ast.strftime("%a %d %b %I:%M %p AST"))
        return 0
    ml.enforce_master_ledger(PERSONAL, cap, due_utc, agent="tech_learning_0230", first_comment=fc)
    res = bp.create_post(key, text=cap, image_path=png_p, alt_text=title, organization_id=ORG, channel_id=PERSONAL,
                         mode="customScheduled", scheduling_type="automatic", needs_approval=False, due_at=due_utc, first_comment=fc)
    ml.record_master_ledger(str(res["post_id"]), PERSONAL, cap, due_utc, agent="tech_learning_0230", status="scheduled", media_type="image", first_comment=fc)
    print("SCHEDULED_TL:", res.get("post_id"), due_utc)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
