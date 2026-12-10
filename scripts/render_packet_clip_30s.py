#!/usr/bin/env python3
"""FORMAT-V 30-second 16:9 packet-flow clip engine (free: Playwright + imageio-ffmpeg).

3 scenes x 10s (PROBLEM -> PACKET PATH -> OUTCOME). Packet layer renders BEHIND node cards.
Usage: render_packet_clip_30s.py <sdwan_sase|zero_trust|ai_fabric> [--keyframes-only]
"""
import base64, hashlib, json, subprocess, sys, shutil
from pathlib import Path
import imageio_ffmpeg
from playwright.sync_api import sync_playwright

LOGO = Path("/home/antigravity/.gemini/skills/vtt-product-release-intelligence/assets/vtt_logo_unaltered.png")
ART = Path("/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/94e191de-2570-4ea7-9308-c1d50349edd8")
FPS, DUR = 30, 30.0


def N(i, x, y, w, t, s, c="blue", sc=(1, 2, 3), h=84):
    return dict(id=i, x=x, y=y, w=w, h=h, title=t, sub=s, color=c, scenes=list(sc))


CLIPS = {
 "sdwan_sase": dict(
  title="SD-WAN + SASE: Packet Flow of a Teams Call",
  sub="Real branch use case · illustrative flow, figures indicative",
  pills=["1/3 · PROBLEM", "2/3 · PACKET PATH", "3/3 · FAILOVER"],
  footer="Stop backhauling SaaS traffic over MPLS. Steer by application, inspect at the nearest SASE PoP, and let failover happen before users notice.",
  nodes=[
   N("user", 20, 173, 180, "BRANCH USER", "Doha · Teams call", "blue"),
   N("edge", 255, 173, 210, "CISCO SD-WAN", "Edge · app-aware", "blue"),
   N("mpls", 545, 28, 200, "MPLS CORE", "Private · costly", "gray", (1,)),
   N("bb", 545, 173, 200, "BROADBAND", "Internet · DIA", "green", (2, 3)),
   N("lte", 545, 318, 200, "5G / LTE", "Backup path", "gray", (3,)),
   N("dc", 805, 28, 220, "HQ DATA CENTER", "Backhaul · legacy FW", "amber", (1,)),
   N("pa", 805, 173, 240, "PRISMA ACCESS", "Palo Alto · SASE PoP", "cyan", (2, 3)),
   N("saas", 1085, 173, 175, "M365 SaaS", "Teams · SharePoint", "blue"),
  ],
  links=[("user","edge",(1,2,3)),("edge","mpls",(1,)),("edge","bb",(2,3)),("edge","lte",(3,)),
         ("mpls","dc",(1,)),("dc","saas",(1,)),("bb","pa",(2,3)),("lte","pa",(3,)),("pa","saas",(2,3))],
  scenes=[
   dict(head="Every Teams call hairpins through the HQ data center", metric=dict(label="LATENCY", a=78, b=78, u=" ms", d=0, t0=0, t1=1),
        states=[dict(n="edge", t=0, title="BRANCH ROUTER", sub="Static route · all via DC", color="gray")],
        streams=[dict(path=["user","edge","mpls","dc","saas"], n=6, period=3.4, color="#D97706", t0=0, t1=10)]),
   dict(head="App-aware steering: straight to the nearest SASE PoP", metric=dict(label="LATENCY", a=78, b=12, u=" ms", d=0, t0=0.5, t1=3.5),
        states=[], streams=[dict(path=["user","edge","bb","pa","saas"], n=6, period=1.8, color="#059669", t0=0, t1=10)]),
   dict(head="Brownout detected: session reroutes in under a second", metric=dict(label="REROUTE", a=0, b=0.4, u=" s", d=1, t0=3.5, t1=4.5),
        states=[dict(n="lte", t=0, color="gray"), dict(n="bb", t=3.5, title="BROWNOUT", sub="Loss 18% · jitter", color="red"),
                dict(n="lte", t=4.0, title="5G / LTE", sub="Active · Teams kept", color="green")],
        streams=[dict(path=["user","edge","bb","pa","saas"], n=6, period=1.8, color="#059669", t0=0, t1=3.5),
                 dict(path=["user","edge","bb","pa","saas"], n=4, period=1.8, color="#DC2626", t0=3.5, t1=4.2, drop=2),
                 dict(path=["user","edge","lte","pa","saas"], n=6, period=1.8, color="#059669", t0=4.0, t1=10)]),
  ]),
 "zero_trust": dict(
  title="Zero Trust vs Flat VPN: Attack Packet Flow",
  sub="Real attack scenario · illustrative flow, figures indicative",
  pills=["1/3 · FLAT VPN", "2/3 · ZERO TRUST", "3/3 · ATTACK BLOCKED"],
  footer="A VPN trusts the login. Zero Trust verifies every request, per app, so stolen credentials stop at the broker instead of spreading.",
  nodes=[
   N("emp", 20, 40, 200, "EMPLOYEE", "Managed laptop", "blue"),
   N("atk", 20, 330, 200, "ATTACKER", "Stolen credentials", "red"),
   N("pol", 330, 20, 290, "POLICY ENGINE", "User · device · context", "cyan", (2, 3)),
   N("gate", 330, 190, 290, "VPN CONCENTRATOR", "Login once · flat network", "amber"),
   N("app", 950, 40, 240, "HR APP", "Segment A", "blue"),
   N("db", 950, 190, 240, "FINANCE DB", "Segment B", "blue"),
   N("fs", 950, 330, 240, "FILE SERVER", "Segment C", "blue"),
  ],
  links=[("emp","gate",(1,2,3)),("atk","gate",(1,3)),("gate","pol",(2,3)),("gate","app",(1,2,3)),("gate","db",(1,)),("gate","fs",(1,))],
  scenes=[
   dict(head="One stolen login opens the whole flat network", metric=dict(label="BLAST RADIUS", a=1, b=3, u=" apps", d=0, t0=3, t1=7),
        states=[dict(n="db", t=4, sub="BREACHED", color="red"), dict(n="fs", t=6.5, sub="BREACHED", color="red")],
        streams=[dict(path=["emp","gate","app"], n=4, period=2.4, color="#059669", t0=0, t1=10),
                 dict(path=["atk","gate","db"], n=4, period=2.4, color="#DC2626", t0=2, t1=10),
                 dict(path=["atk","gate","fs"], n=4, period=2.4, color="#DC2626", t0=5, t1=10)]),
   dict(head="Every request verified per app: identity, posture, context", metric=dict(label="APPS REACHABLE", a=1, b=1, u=" of 3", d=0, t0=0, t1=1),
        states=[dict(n="gate", t=0, title="ZERO TRUST BROKER", sub="Cloudflare One · Zscaler", color="cyan")],
        streams=[dict(path=["emp","gate","app"], n=5, period=2.0, color="#059669", t0=0, t1=10)]),
   dict(head="Same stolen login, unmanaged device: denied at the broker", metric=dict(label="ATTACKER REACH", a=0, b=0, u=" apps", d=0, t0=0, t1=1),
        states=[dict(n="gate", t=0, title="ZERO TRUST BROKER", sub="Cloudflare One · Zscaler", color="cyan"),
                dict(n="gate", t=2.0, sub="ATTACKER DENIED", color="red"),
                dict(n="atk", t=2.0, sub="Posture check failed", color="red")],
        streams=[dict(path=["emp","gate","app"], n=5, period=2.0, color="#059669", t0=0, t1=10),
                 dict(path=["atk","gate","db"], n=5, period=2.0, color="#DC2626", t0=0.5, t1=10, drop=1)]),
  ]),
 "ai_fabric": dict(
  title="AI Fabric: RoCEv2 Packet Spraying vs ECMP",
  sub="800G spine-leaf GPU cluster · illustrative flow, figures indicative",
  pills=["1/3 · ECMP COLLISION", "2/3 · ADAPTIVE SPRAY", "3/3 · LINK FAILURE"],
  footer="AI training is only as fast as its slowest flow. Spray packets across every spine and let the NIC reorder, so one hot link never stalls the job.",
  nodes=[
   N("g1", 20, 177, 180, "GPU SERVER A", "8x GPU · SuperNIC", "blue"),
   N("l1", 255, 177, 175, "LEAF 1", "Spectrum-X · Arista", "blue"),
   N("s1", 525, 20, 170, "SPINE 1", "800G", "gray", h=80),
   N("s2", 525, 125, 170, "SPINE 2", "800G", "gray", h=80),
   N("s3", 525, 230, 170, "SPINE 3", "800G", "gray", h=80),
   N("s4", 525, 335, 170, "SPINE 4", "800G", "gray", h=80),
   N("l2", 790, 177, 175, "LEAF 2", "Spectrum-X · Arista", "blue"),
   N("g2", 1060, 177, 200, "GPU SERVER B", "8x GPU · SuperNIC", "blue"),
  ],
  links=[("g1","l1",(1,2,3)),("l2","g2",(1,2,3))]
        + [("l1", s, (1,2,3)) for s in ("s1","s2","s3","s4")] + [(s, "l2", (1,2,3)) for s in ("s1","s2","s3","s4")],
  scenes=[
   dict(head="ECMP hashes all big flows onto one spine", metric=dict(label="TAIL LATENCY", a=20, b=180, u=" µs", d=0, t0=1.5, t1=5),
        states=[dict(n="s2", t=1.5, title="SPINE 2", sub="HOT · 98% util", color="red")],
        streams=[dict(path=["g1","l1","s2","l2","g2"], n=9, period=2.2, color="#DC2626", t0=0, t1=10)]),
   dict(head="Per-packet spraying: every spine carries 25% of the load", metric=dict(label="TAIL LATENCY", a=180, b=24, u=" µs", d=0, t0=0.5, t1=3.5),
        states=[dict(n=s, t=0.5, sub="25% · balanced", color="green") for s in ("s1","s2","s3","s4")],
        streams=[dict(path=["g1","l1",s,"l2","g2"], n=3, period=1.6, color="#059669", t0=0, t1=10) for s in ("s1","s2","s3","s4")]),
   dict(head="Spine 2 link dies: traffic respreads, training continues", metric=dict(label="REROUTE", a=0, b=1, u=" ms", d=1, t0=3.5, t1=4.5),
        states=[dict(n=s, t=0, sub="25% · balanced", color="green") for s in ("s1","s2","s3","s4")]
                + [dict(n="s2", t=3.5, sub="LINK DOWN", color="red")]
                + [dict(n=s, t=4.2, sub="33% · respread", color="green") for s in ("s1","s3","s4")],
        streams=[dict(path=["g1","l1",s,"l2","g2"], n=3, period=1.6, color="#059669", t0=0, t1=10) for s in ("s1","s3","s4")]
                + [dict(path=["g1","l1","s2","l2","g2"], n=3, period=1.6, color="#059669", t0=0, t1=3.5),
                   dict(path=["g1","l1","s2","l2","g2"], n=3, period=1.6, color="#DC2626", t0=3.5, t1=4.3, drop=2)]),
  ]),
}


CLIPS["evpn_failover"] = dict(
  title="BGP EVPN-VXLAN: Spine Failure Packet Flow",
  sub="CCDE data center design · illustrative flow, figures indicative",
  pills=["1/3 · HEALTHY FABRIC", "2/3 · SPINE FAILS", "3/3 · RECONVERGED"],
  footer="Fabric resilience is a design decision: BFD for fast detection, BGP EVPN for clean route withdrawal, and capacity to survive losing a spine.",
  nodes=[
   N("h1", 20, 177, 190, "SERVER A", "Tenant VNI 10010", "blue"),
   N("l1", 270, 177, 190, "LEAF 1", "VTEP · BGP EVPN", "blue"),
   N("s1", 560, 70, 200, "SPINE 1", "Route reflector", "green", h=90),
   N("s2", 560, 300, 200, "SPINE 2", "Route reflector", "green", h=90),
   N("l2", 860, 177, 190, "LEAF 2", "VTEP · BGP EVPN", "blue"),
   N("h2", 1090, 177, 170, "SERVER B", "Tenant VNI 10010", "blue"),
  ],
  links=[("h1","l1",(1,2,3)),("l2","h2",(1,2,3)),("l1","s1",(1,2,3)),("l1","s2",(1,2,3)),("s1","l2",(1,2,3)),("s2","l2",(1,2,3))],
  scenes=[
   dict(head="Two spines, two equal-cost paths: traffic is balanced", metric=dict(label="ACTIVE PATHS", a=2, b=2, u="", d=0, t0=0, t1=1), states=[],
        streams=[dict(path=["h1","l1","s1","l2","h2"], n=5, period=2.0, color="#059669", t0=0, t1=10),
                 dict(path=["h1","l1","s2","l2","h2"], n=5, period=2.0, color="#059669", t0=0, t1=10)]),
   dict(head="Spine 1 fails: BFD detects it, packets on that path are lost", metric=dict(label="BFD DETECT", a=0, b=0.15, u=" s", d=2, t0=2.5, t1=3.5),
        states=[dict(n="s1", t=2.5, sub="FAILED · BFD down", color="red")],
        streams=[dict(path=["h1","l1","s2","l2","h2"], n=5, period=2.0, color="#059669", t0=0, t1=10),
                 dict(path=["h1","l1","s1","l2","h2"], n=5, period=2.0, color="#059669", t0=0, t1=2.5),
                 dict(path=["h1","l1","s1","l2","h2"], n=4, period=2.0, color="#DC2626", t0=2.5, t1=5.0, drop=2)]),
   dict(head="BGP withdraws the routes: everything flows via Spine 2", metric=dict(label="RECONVERGED IN", a=0, b=0.8, u=" s", d=1, t0=0.5, t1=2.5),
        states=[dict(n="s1", t=0, sub="WITHDRAWN", color="red"), dict(n="s2", t=2.5, sub="100% load · still safe", color="amber")],
        streams=[dict(path=["h1","l1","s2","l2","h2"], n=9, period=2.0, color="#059669", t0=2.0, t1=10),
                 dict(path=["h1","l1","s2","l2","h2"], n=5, period=2.0, color="#059669", t0=0, t1=2.0)]),
  ])

CLIPS["microseg"] = dict(
  title="Microsegmentation: Ransomware Containment",
  sub="East-west attack scenario · illustrative flow, figures indicative",
  pills=["1/3 · FLAT NETWORK", "2/3 · MICROSEGMENTS", "3/3 · SPREAD BLOCKED"],
  footer="Ransomware wins on east-west trust. Default-deny between workloads turns one compromised server into one incident, not an outage.",
  nodes=[
   N("src", 20, 177, 250, "WEB VM", "Compromised workload", "red"),
   N("gate", 380, 177, 300, "FLAT VLAN", "East-west: allow any", "amber"),
   N("app", 940, 40, 300, "APP TIER", "Allowed: tcp/8443", "blue"),
   N("db", 940, 190, 300, "DATABASE TIER", "Crown jewels", "blue"),
   N("vault", 940, 340, 300, "BACKUP VAULT", "Last line of recovery", "blue"),
  ],
  links=[("src","gate",(1,2,3)),("gate","app",(1,2,3)),("gate","db",(1,2,3)),("gate","vault",(1,2,3))],
  scenes=[
   dict(head="Ransomware moves laterally and nothing says no", metric=dict(label="SYSTEMS HIT", a=1, b=4, u="", d=0, t0=2, t1=7),
        states=[dict(n="app", t=3, sub="ENCRYPTED", color="red"), dict(n="db", t=4.5, sub="ENCRYPTED", color="red"), dict(n="vault", t=6.5, sub="ENCRYPTED", color="red")],
        streams=[dict(path=["src","gate",x], n=4, period=2.2, color="#DC2626", t0=1.5, t1=10) for x in ("app","db","vault")]),
   dict(head="Policy per workload: only the needed flow is allowed", metric=dict(label="ALLOWED FLOWS", a=1, b=1, u=" rule", d=0, t0=0, t1=1),
        states=[dict(n="gate", t=0, title="SEGMENT POLICY", sub="Guardicore · NSX · default deny", color="cyan")],
        streams=[dict(path=["src","gate","app"], n=5, period=2.0, color="#059669", t0=0, t1=10)]),
   dict(head="Same attack: lateral moves to DB and vault are dropped", metric=dict(label="SYSTEMS HIT", a=1, b=1, u="", d=0, t0=0, t1=1),
        states=[dict(n="gate", t=0, title="SEGMENT POLICY", sub="Guardicore · NSX · default deny", color="cyan"),
                dict(n="gate", t=2.0, sub="LATERAL MOVE DENIED", color="red")],
        streams=[dict(path=["src","gate","app"], n=4, period=2.0, color="#059669", t0=0, t1=10),
                 dict(path=["src","gate","db"], n=4, period=2.0, color="#DC2626", t0=0.5, t1=10, drop=1),
                 dict(path=["src","gate","vault"], n=4, period=2.0, color="#DC2626", t0=0.5, t1=10, drop=1)]),
  ])

HTML = r"""<!doctype html><html><head><meta charset="utf-8"><style>
*{margin:0;padding:0;box-sizing:border-box}
body{width:1280px;height:720px;background:#F4F7FC;font-family:'Inter','Segoe UI',Arial,sans-serif;overflow:hidden}
.hero{height:84px;background:#071022;display:flex;align-items:center;justify-content:space-between;padding:0 30px}
.ht{color:#fff;font-size:34px;font-weight:900;letter-spacing:-.5px}
.hs{color:#22D3EE;font-size:17px;font-weight:700;margin-top:3px}
.pill{background:#22D3EE;color:#071022;font-size:21px;font-weight:900;padding:10px 20px;border-radius:30px;white-space:nowrap}
.cap{height:64px;background:#fff;border-left:8px solid #22D3EE;margin:0;display:flex;align-items:center;justify-content:space-between;padding:0 26px;border-bottom:2px solid #E2E8F0}
.ch{font-size:27px;font-weight:900;color:#0F172A;max-width:830px;line-height:1.1}
.cm{display:flex;align-items:baseline;gap:10px}.ml{font-size:16px;font-weight:800;color:#64748B}.mv{font-size:34px;font-weight:900;color:#0F172A}
svg{display:block}
.foot{height:96px;background:#071022;display:flex;align-items:center;justify-content:space-between;padding:0 28px;gap:26px}
.ft{color:#E2E8F0;font-size:21px;font-weight:600;line-height:1.28}.ft b{color:#22D3EE;font-weight:900}
.foot img{height:62px}
</style></head><body>
<div class="hero"><div><div class="ht">__TITLE__</div><div class="hs">__SUB__</div></div><div class="pill" id="pill"></div></div>
<div class="cap"><div class="ch" id="head"></div><div class="cm"><span class="ml" id="ml"></span><span class="mv" id="mv"></span></div></div>
<svg id="svg" width="1280" height="476" viewBox="0 0 1280 476"></svg>
<div class="foot"><div class="ft"><b>VINAY'S TAKE:</b> __FOOT__</div><img src="data:image/png;base64,__LOGO__"></div>
<script>
const C=__CFG__;
const TH={blue:['#EFF6FF','#2563EB','#1D4ED8'],green:['#ECFDF5','#059669','#047857'],red:['#FEF2F2','#DC2626','#B91C1C'],
amber:['#FFFBEB','#D97706','#B45309'],gray:['#F1F5F9','#64748B','#475569'],cyan:['#ECFEFF','#0891B2','#0E7490']};
const ND={};C.nodes.forEach(n=>ND[n.id]=n);
const ctr=n=>[n.x+n.w/2,n.y+n.h/2];
function setT(t){
 t=Math.max(0,Math.min(29.999,t));const si=Math.floor(t/10),lt=t-si*10,sc=C.scenes[si],S=si+1;
 document.getElementById('pill').textContent=C.pills[si];
 document.getElementById('head').textContent=sc.head;
 const m=sc.metric;document.getElementById('ml').textContent=m.label;
 const k=Math.max(0,Math.min(1,(lt-m.t0)/Math.max(.01,m.t1-m.t0)));
 document.getElementById('mv').textContent=(m.a+(m.b-m.a)*k).toFixed(m.d)+m.u;
 // node state
 const cur={};C.nodes.forEach(n=>{if(n.scenes.includes(S))cur[n.id]=Object.assign({},n)});
 sc.states.forEach(s=>{if(s.t<=lt&&cur[s.n]){Object.assign(cur[s.n],s)}});
 const fade=Math.min(1,lt/0.45);
 let links='',pk='',nodes='';
 C.links.forEach(l=>{if(!l[2].includes(S))return;const a=ctr(ND[l[0]]),b=ctr(ND[l[1]]);
  links+=`<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="#CBD5E1" stroke-width="9" stroke-linecap="round"/><line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="#94A3B8" stroke-width="2.5" stroke-dasharray="8 8" stroke-dashoffset="${-lt*40}"/>`});
 sc.streams.forEach((st,sk)=>{
  if(lt<st.t0||lt>st.t1)return;
  const pts=st.path.map(i=>ctr(ND[i]));const seg=[];let tot=0;
  for(let i=1;i<pts.length;i++){const d=Math.hypot(pts[i][0]-pts[i-1][0],pts[i][1]-pts[i-1][1]);seg.push(d);tot+=d}
  const at=f=>{let d=f*tot;for(let i=0;i<seg.length;i++){if(d<=seg[i]||i==seg.length-1){const r=Math.min(1,d/seg[i]);return[pts[i][0]+(pts[i+1][0]-pts[i][0])*r,pts[i][1]+(pts[i+1][1]-pts[i][1])*r]}d-=seg[i]}};
  let df=null;if(st.drop!=null){let d=0;for(let i=0;i<st.drop;i++)d+=seg[i];df=(d-ND[st.path[st.drop]].w/2+8)/tot}
  for(let i=0;i<st.n;i++){
   let p=(((lt-st.t0)/st.period)+i/st.n+sk*0.23)%1;let col=st.color,op=1,r=8;
   if(p<.03)op=p/.03;if(p>.97)op=(1-p)/.03;
   if(df!==null&&p>df){op=Math.max(0,1-(p-df)/.08);p=df;r=8+(1-op)*6}
   const q=at(p);
   pk+=`<circle cx="${q[0]}" cy="${q[1]}" r="${r+5}" fill="${col}" opacity="${op*.22}"/><circle cx="${q[0]}" cy="${q[1]}" r="${r}" fill="${col}" stroke="#fff" stroke-width="2" opacity="${op}"/>`;
  }});
 Object.values(cur).forEach(n=>{const th=TH[n.color];
  nodes+=`<g><rect x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" rx="14" fill="${th[0]}" stroke="${th[1]}" stroke-width="3"/>
  <text x="${n.x+n.w/2}" y="${n.y+n.h/2-4}" text-anchor="middle" font-size="22" font-weight="900" fill="#0F172A">${n.title}</text>
  <text x="${n.x+n.w/2}" y="${n.y+n.h/2+24}" text-anchor="middle" font-size="16" font-weight="800" fill="${th[2]}">${n.sub}</text></g>`});
 document.getElementById('svg').innerHTML=`<g opacity="${fade}">${links}${pk}${nodes}</g>`;
}
setT(0);
</script></body></html>"""


def build(name):
    c = CLIPS[name]
    got = hashlib.sha256(LOGO.read_bytes()).hexdigest()
    assert got.startswith("dc63f3f5"), "logo hash mismatch"
    logo = base64.b64encode(LOGO.read_bytes()).decode()
    h = (HTML.replace("__TITLE__", c["title"]).replace("__SUB__", c["sub"]).replace("__FOOT__", c["footer"])
         .replace("__LOGO__", logo).replace("__CFG__", json.dumps(c)))
    return h


def main():
    name = sys.argv[1]
    kf_only = "--keyframes-only" in sys.argv
    html = ART / f"clip30_{name}.html"
    html.write_text(build(name), encoding="utf-8")
    frames = Path(f"/tmp/clip30_{name}"); shutil.rmtree(frames, ignore_errors=True); frames.mkdir(parents=True)
    kts = [5, 12, 16.5, 25.5] if True else []
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1280, "height": 720})
        pg.goto(f"file://{html}")
        for t in [2.0, 6.0, 12.5, 16.5, 25.0, 29.0]:
            pg.evaluate(f"setT({t})"); pg.screenshot(path=str(ART / f"clip30_{name}_kf_{int(t*10):03d}.png"))
        if not kf_only:
            for i in range(int(DUR * FPS)):
                pg.evaluate(f"setT({i/FPS})"); pg.screenshot(path=str(frames / f"f_{i:04d}.jpg"), type="jpeg", quality=93)
        b.close()
    if not kf_only:
        out = ART / f"clip30_{name}_16x9.mp4"
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-framerate", str(FPS), "-i", str(frames / "f_%04d.jpg"),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-movflags", "+faststart", str(out)],
                       check=True, capture_output=True)
        print("OK", out, out.stat().st_size)


if __name__ == "__main__":
    main()
