#!/usr/bin/env python3
"""Render a 16:9 interactive HTML5 + 30fps LinkedIn-ready MP4 animated real-time
traffic-flow architecture visual (Light Studio Bento + unaltered VTT footer).
"""

from __future__ import annotations

import base64
import hashlib
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

LOGO_PATH = Path("/home/antigravity/.gemini/skills/vtt-product-release-intelligence/assets/vtt_logo_unaltered.png")
LOGO_SHA256 = "dc63f3f51b66a3334e9a4267825b55a23b09646da5312dd839d61e3e8dc2352e"
ART_DIR = Path("/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/94e191de-2570-4ea7-9308-c1d50349edd8")


def build_html(logo_b64: str, interactive_controls: bool = True) -> str:
    controls_css = "" if interactive_controls else ".ctrl-bar { display: none !important; }"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>VTT Real-Time SD-WAN & Zero-Trust Traffic Flow</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: 100%; height: 100%;
    background: #0F172A;
    display: flex; align-items: center; justify-content: center;
    font-family: 'Liberation Sans', 'Segoe UI', system-ui, -apple-system, sans-serif;
    overflow: hidden;
  }}
  .stage {{
    width: 1280px; height: 720px;
    background: #F4F7FC;
    background-image: radial-gradient(#CBD5E1 1.1px, transparent 1.1px);
    background-size: 20px 20px;
    display: flex; flex-direction: column;
    position: relative; overflow: hidden;
    box-shadow: 0 24px 64px rgba(0,0,0,0.35);
    transform-origin: center center;
  }}
  /* HERO HEADER */
  .hero {{
    height: 112px;
    background: #071022;
    padding: 0 34px;
    display: flex; align-items: center; justify-content: space-between;
    border-bottom: 4px solid transparent;
    border-image: linear-gradient(90deg, #F59E0B 0%, #38BDF8 55%, #059669 100%) 1;
    flex-shrink: 0;
  }}
  .hero-left {{ display: flex; flex-direction: column; gap: 5px; max-width: 74%; }}
  .hero-title {{
    color: #FFFFFF; font-size: 35px; font-weight: 900; letter-spacing: 0.4px; line-height: 1.08;
  }}
  .hero-sub {{
    color: #38BDF8; font-size: 18px; font-weight: 700; letter-spacing: 0.2px;
  }}
  .hero-badge {{
    background: #F59E0B; color: #071022;
    font-size: 16px; font-weight: 900; letter-spacing: 0.7px;
    padding: 10px 22px; border-radius: 999px;
    display: flex; align-items: center; gap: 9px;
    box-shadow: 0 4px 16px rgba(245, 158, 11, 0.35);
  }}
  .live-dot {{
    width: 10px; height: 10px; border-radius: 50%; background: #071022;
  }}

  /* BODY */
  .body {{
    flex: 1;
    padding: 18px 26px 16px 26px;
    display: grid;
    grid-template-columns: 62% 38%;
    gap: 18px;
    min-height: 0;
  }}

  /* LEFT TOPOLOGY CARD */
  .topo-card {{
    background: #FFFFFF;
    border: 1.5px solid #CBD5E1;
    border-radius: 16px;
    box-shadow: 0 8px 24px rgba(15, 23, 42, 0.06);
    padding: 14px 16px 12px 16px;
    display: flex; flex-direction: column; justify-content: space-between;
    position: relative;
  }}
  .topo-header {{
    display: flex; align-items: center; justify-content: space-between;
    margin-bottom: 4px;
  }}
  .phase-pill {{
    font-size: 15px; font-weight: 900; letter-spacing: 0.5px;
    padding: 6px 14px; border-radius: 999px;
    color: #FFFFFF; background: #059669;
    transition: background 0.2s;
  }}
  .phase-pill.failover {{ background: #D97706; }}
  .phase-pill.threat {{ background: #DC2626; }}

  .ctrl-bar {{
    display: flex; gap: 6px;
  }}
  .ctrl-btn {{
    border: 1.5px solid #CBD5E1; background: #F8FAFC; color: #0F172A;
    font-size: 12px; font-weight: 800; padding: 5px 10px; border-radius: 8px; cursor: pointer;
  }}
  .ctrl-btn.active {{ background: #071022; color: #FFFFFF; border-color: #071022; }}

  .topo-svg-wrap {{
    flex: 1; display: flex; align-items: center; justify-content: center; min-height: 0;
  }}
  .topo-legend {{
    display: flex; gap: 8px; justify-content: center; flex-wrap: nowrap;
    padding-top: 8px; border-top: 1px solid #E2E8F0;
  }}
  .leg-pill {{
    display: flex; align-items: center; gap: 6px;
    background: #F8FAFC; border: 1.5px solid #CBD5E1; border-radius: 999px;
    padding: 5px 11px; font-size: 12px; font-weight: 800; color: #0F172A; white-space: nowrap;
  }}
  .dot {{ width: 9px; height: 9px; border-radius: 50%; display: inline-block; flex-shrink: 0; }}

  /* RIGHT VALUE STACK */
  .right-col {{
    display: flex; flex-direction: column; gap: 12px; justify-content: space-between;
  }}
  .kpi-row {{
    display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px;
  }}
  .kpi {{
    background: #FFFFFF; border: 1.5px solid #CBD5E1; border-radius: 12px;
    padding: 9px 10px; text-align: center;
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.04);
  }}
  .kpi-val {{ font-size: 21px; font-weight: 900; color: #0F172A; line-height: 1.1; }}
  .kpi-lbl {{ font-size: 11px; font-weight: 800; color: #475569; margin-top: 3px; letter-spacing: 0.3px; }}

  .info-card {{
    background: #FFFFFF;
    border: 1.5px solid #CBD5E1;
    border-radius: 14px;
    padding: 13px 16px 13px 18px;
    position: relative;
    overflow: hidden;
    box-shadow: 0 6px 18px rgba(15, 23, 42, 0.05);
    flex: 1; display: flex; flex-direction: column; justify-content: center;
  }}
  .info-card::before {{
    content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 7px;
  }}
  .card-blue::before {{ background: #2563EB; }}
  .card-green::before {{ background: #059669; }}
  .card-gold {{ background: #FFFBEB; }}
  .card-gold::before {{ background: #D97706; }}

  .card-head {{
    display: flex; align-items: center; justify-content: space-between; margin-bottom: 5px;
  }}
  .card-title {{ font-size: 15px; font-weight: 900; letter-spacing: 0.5px; }}
  .card-blue .card-title {{ color: #2563EB; }}
  .card-green .card-title {{ color: #059669; }}
  .card-gold .card-title {{ color: #B45309; }}

  .adopt-pill {{
    background: #059669; color: #FFFFFF;
    font-size: 12px; font-weight: 900; padding: 4px 11px; border-radius: 999px;
    letter-spacing: 0.4px;
  }}
  .card-text {{
    font-size: 18px; font-weight: 800; color: #0F172A; line-height: 1.26;
  }}

  /* FOOTER */
  .footer {{
    height: 94px;
    background: #071022;
    border-top: 4px solid #38BDF8;
    padding: 0 34px;
    display: flex; align-items: center; justify-content: space-between;
    gap: 24px;
    flex-shrink: 0;
  }}
  .footer-text {{
    color: #FFFFFF; font-size: 21px; font-weight: 800; line-height: 1.28; max-width: 72%;
  }}
  .footer-kw {{ color: #38BDF8; font-weight: 900; }}
  .footer-logo {{ height: 64px; width: auto; display: block; }}
  {controls_css}
</style>
</head>
<body>
<div class="stage" id="stage">
  <div class="hero">
    <div class="hero-left">
      <div class="hero-title">SD-WAN ACTIVE-ACTIVE &amp; ZERO-TRUST FLOW</div>
      <div class="hero-sub">Real-Time Sub-Second ISP Failover &amp; Inline SASE Inspection</div>
    </div>
    <div class="hero-badge"><span class="live-dot" id="liveDot"></span>LIVE TRAFFIC FLOW</div>
  </div>

  <div class="body">
    <div class="topo-card">
      <div class="topo-header">
        <div class="phase-pill" id="phasePill">PHASE 1: ACTIVE-ACTIVE LOAD BALANCING</div>
        <div class="ctrl-bar">
          <button class="ctrl-btn active" id="btnAuto" onclick="setMode('auto')">Auto Loop</button>
          <button class="ctrl-btn" id="btnP1" onclick="setMode('p1')">1. Normal</button>
          <button class="ctrl-btn" id="btnP2" onclick="setMode('p2')">2. Failover</button>
          <button class="ctrl-btn" id="btnP3" onclick="setMode('p3')">3. Threat Block</button>
        </div>
      </div>

      <div class="topo-svg-wrap">
        <svg id="netSvg" viewBox="0 0 740 370" width="100%" height="100%" xmlns="http://www.w3.org/2000/svg">
          <defs>
            <filter id="glowG"><feGaussianBlur stdDeviation="3.5" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
            <filter id="glowR"><feGaussianBlur stdDeviation="4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
            <filter id="cardShadow"><feDropShadow dx="0" dy="4" stdDeviation="5" flood-color="#0F172A" flood-opacity="0.09"/></filter>
          </defs>

          <!-- LINKS -->
          <path id="p_br_sd" d="M 122 185 L 182 185" stroke="#94A3B8" stroke-width="5" fill="none" stroke-linecap="round"/>
          <path id="p_sd_i1" d="M 278 158 C 314 158, 316 86, 353 86" stroke="#10B981" stroke-width="5" fill="none" stroke-linecap="round"/>
          <path id="p_i1_sa" d="M 469 86 C 502 86, 504 158, 530 158" stroke="#10B981" stroke-width="5" fill="none" stroke-linecap="round"/>
          <path id="p_sd_i2" d="M 278 212 C 314 212, 316 284, 353 284" stroke="#2563EB" stroke-width="5" fill="none" stroke-linecap="round"/>
          <path id="p_i2_sa" d="M 469 284 C 502 284, 504 212, 530 212" stroke="#2563EB" stroke-width="5" fill="none" stroke-linecap="round"/>
          <path id="p_sa_cl" d="M 622 185 L 650 185" stroke="#059669" stroke-width="5" fill="none" stroke-linecap="round"/>

          <!-- LINK LABELS -->
          <g id="lbl_i1">
            <rect x="358" y="22" width="106" height="24" rx="12" fill="#ECFDF5" stroke="#10B981" stroke-width="1.5"/>
            <text id="lbl_i1_txt" x="411" y="38" text-anchor="middle" font-size="12" font-weight="900" fill="#065F46">ISP-1 · 12ms</text>
          </g>
          <g id="lbl_i2">
            <rect x="358" y="324" width="106" height="24" rx="12" fill="#EFF6FF" stroke="#2563EB" stroke-width="1.5"/>
            <text id="lbl_i2_txt" x="411" y="340" text-anchor="middle" font-size="12" font-weight="900" fill="#1E40AF">ISP-2 · 18ms</text>
          </g>

          <!-- ANIMATED PACKETS LAYER -->
          <g id="packetLayer"></g>

          <!-- FAULT / BLOCK OVERLAYS (ZERO OVERLAP) -->
          <g id="faultBadge" opacity="0">
            <rect x="341" y="130" width="140" height="26" rx="13" fill="#DC2626"/>
            <text x="411" y="147" text-anchor="middle" font-size="11.5" font-weight="900" fill="#FFFFFF">FIBER CUT · 280ms</text>
          </g>

          <g id="blockShield" opacity="0">
            <circle cx="526" cy="212" r="18" fill="#DC2626" fill-opacity="0.22"/>
            <circle cx="526" cy="212" r="9" fill="#DC2626"/>
            <path d="M 522 208 L 530 216 M 530 208 L 522 216" stroke="#FFFFFF" stroke-width="2.4" stroke-linecap="round"/>
            <rect x="503" y="96" width="144" height="26" rx="13" fill="#DC2626"/>
            <text x="575" y="113" text-anchor="middle" font-size="11.5" font-weight="900" fill="#FFFFFF">L7 THREAT BLOCKED</text>
          </g>

          <!-- NODES -->
          <g filter="url(#cardShadow)">
            <rect x="14" y="136" width="108" height="98" rx="14" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2"/>
            <rect x="44" y="150" width="48" height="36" rx="7" fill="#EFF6FF" stroke="#2563EB" stroke-width="2"/>
            <rect x="52" y="158" width="10" height="10" rx="2" fill="#2563EB"/>
            <rect x="66" y="158" width="10" height="10" rx="2" fill="#38BDF8"/>
            <rect x="52" y="172" width="24" height="6" rx="2" fill="#1E3A8A"/>
            <text x="68" y="205" text-anchor="middle" font-size="13" font-weight="900" fill="#0F172A">HQ / BRANCH</text>
            <text x="68" y="222" text-anchor="middle" font-size="11" font-weight="700" fill="#475569">Users &amp; Apps</text>
          </g>

          <g filter="url(#cardShadow)">
            <rect x="178" y="136" width="102" height="98" rx="14" fill="#FFFFFF" stroke="#2563EB" stroke-width="2.2"/>
            <rect x="204" y="150" width="50" height="34" rx="7" fill="#071022"/>
            <circle cx="216" cy="167" r="4" fill="#10B981"/>
            <circle cx="229" cy="167" r="4" fill="#38BDF8"/>
            <circle cx="242" cy="167" r="4" fill="#F59E0B"/>
            <text x="229" y="205" text-anchor="middle" font-size="13" font-weight="900" fill="#0F172A">SD-WAN CPE</text>
            <text x="229" y="222" text-anchor="middle" font-size="11" font-weight="700" fill="#2563EB">BFD Steering</text>
          </g>

          <g id="nodeIsp1" filter="url(#cardShadow)">
            <rect id="isp1Box" x="353" y="54" width="116" height="64" rx="13" fill="#FFFFFF" stroke="#10B981" stroke-width="2.2"/>
            <text x="411" y="81" text-anchor="middle" font-size="13.5" font-weight="900" fill="#0F172A">ISP-1 FIBER</text>
            <text id="isp1Sub" x="411" y="101" text-anchor="middle" font-size="11.5" font-weight="800" fill="#059669">PRIMARY UP</text>
          </g>

          <g id="nodeIsp2" filter="url(#cardShadow)">
            <rect id="isp2Box" x="353" y="252" width="116" height="64" rx="13" fill="#FFFFFF" stroke="#2563EB" stroke-width="2.2"/>
            <text x="411" y="279" text-anchor="middle" font-size="13.5" font-weight="900" fill="#0F172A">ISP-2 DIA</text>
            <text id="isp2Sub" x="411" y="299" text-anchor="middle" font-size="11.5" font-weight="800" fill="#2563EB">ACTIVE PATH</text>
          </g>

          <g filter="url(#cardShadow)">
            <rect id="saseBox" x="526" y="136" width="96" height="98" rx="14" fill="#FFFFFF" stroke="#059669" stroke-width="2.4"/>
            <path d="M 574 148 L 592 155 L 592 169 C 592 179 583 185 574 189 C 565 185 556 179 556 169 L 556 155 Z" fill="#059669"/>
            <path d="M 567 169 L 572 174 L 582 163" stroke="#FFFFFF" stroke-width="3.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
            <text x="574" y="205" text-anchor="middle" font-size="13" font-weight="900" fill="#0F172A">SASE SSE</text>
            <text x="574" y="222" text-anchor="middle" font-size="11" font-weight="700" fill="#059669">Zero-Trust L7</text>
          </g>

          <g filter="url(#cardShadow)">
            <rect x="646" y="136" width="84" height="98" rx="14" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2"/>
            <rect x="664" y="150" width="48" height="34" rx="7" fill="#ECFDF5" stroke="#059669" stroke-width="2"/>
            <line x1="672" y1="162" x2="704" y2="162" stroke="#059669" stroke-width="3" stroke-linecap="round"/>
            <line x1="672" y1="172" x2="696" y2="172" stroke="#2563EB" stroke-width="3" stroke-linecap="round"/>
            <text x="688" y="205" text-anchor="middle" font-size="13" font-weight="900" fill="#0F172A">CLOUD DC</text>
            <text x="688" y="222" text-anchor="middle" font-size="11" font-weight="700" fill="#475569">SaaS &amp; AI</text>
          </g>
        </svg>
      </div>

      <div class="topo-legend">
        <div class="leg-pill"><span class="dot" style="background:#10B981;"></span>Mission-Critical App</div>
        <div class="leg-pill"><span class="dot" style="background:#2563EB;"></span>SaaS / Cloud Flow</div>
        <div class="leg-pill"><span class="dot" style="background:#F59E0B;"></span>BFD Failover</div>
        <div class="leg-pill"><span class="dot" style="background:#DC2626;"></span>Threat Blocked</div>
      </div>
    </div>

    <!-- RIGHT EXECUTIVE STACK -->
    <div class="right-col">
      <div class="kpi-row">
        <div class="kpi"><div class="kpi-val" id="kpiSla" style="color:#059669;">12 ms</div><div class="kpi-lbl">PATH LATENCY</div></div>
        <div class="kpi"><div class="kpi-val" id="kpiFail" style="color:#2563EB;">&lt; 300ms</div><div class="kpi-lbl">BFD FAILOVER</div></div>
        <div class="kpi"><div class="kpi-val" id="kpiSec" style="color:#059669;">0.0%</div><div class="kpi-lbl" id="kpiSecLbl">PACKET LOSS</div></div>
      </div>

      <div class="info-card card-blue">
        <div class="card-head"><span class="card-title">HOW THE FLOW WORKS</span></div>
        <div class="card-text">Active-active SD-WAN probes both ISPs continuously via BFD, steering voice and AI traffic onto the cleanest path.</div>
      </div>

      <div class="info-card card-green">
        <div class="card-head"><span class="card-title">WHAT VALUE IT ADDS</span></div>
        <div class="card-text">Survives sudden fiber cuts in under 300ms while forcing 100% of rerouted packets through inline SASE L7 inspection.</div>
      </div>

      <div class="info-card card-gold">
        <div class="card-head">
          <span class="card-title">ARCHITECTURE IMPACT</span>
          <span class="adopt-pill">ADOPT NOW</span>
        </div>
        <div class="card-text">Eliminates single-ISP outages and closes the failover bypass gap across branch, hybrid cloud, and GCC sites.</div>
      </div>
    </div>
  </div>

  <div class="footer">
    <div class="footer-text"><span class="footer-kw">VINAY'S TAKE:</span> Pair sub-second SD-WAN BFD failover with inline SASE inspection so WAN resilience never bypasses Zero Trust.</div>
    <img class="footer-logo" src="data:image/png;base64,{logo_b64}" alt="Vinay's Take on Tech" />
  </div>
</div>

<script>
  const SVG_NS = "http://www.w3.org/2000/svg";
  const pktLayer = document.getElementById("packetLayer");
  const p_br_sd = document.getElementById("p_br_sd");
  const p_sd_i1 = document.getElementById("p_sd_i1");
  const p_i1_sa = document.getElementById("p_i1_sa");
  const p_sd_i2 = document.getElementById("p_sd_i2");
  const p_i2_sa = document.getElementById("p_i2_sa");
  const p_sa_cl = document.getElementById("p_sa_cl");

  function fitStage() {{
    const s = document.getElementById("stage");
    const scale = Math.min(window.innerWidth / 1280, window.innerHeight / 720, 1);
    s.style.transform = `scale(${{scale}})`;
  }}
  window.addEventListener("resize", fitStage);
  fitStage();

  function addPacket(pathEl, frac, color, r = 6.5, glow = "url(#glowG)") {{
    const len = pathEl.getTotalLength();
    const pt = pathEl.getPointAtLength(Math.max(0, Math.min(1, frac)) * len);
    const c = document.createElementNS(SVG_NS, "circle");
    c.setAttribute("cx", pt.x.toFixed(1));
    c.setAttribute("cy", pt.y.toFixed(1));
    c.setAttribute("r", r);
    c.setAttribute("fill", color);
    c.setAttribute("stroke", "#FFFFFF");
    c.setAttribute("stroke-width", "1.8");
    if (glow) c.setAttribute("filter", glow);
    pktLayer.appendChild(c);
  }}

  function renderAt(tSec) {{
    const t = ((tSec % 10) + 10) % 10;
    pktLayer.innerHTML = "";

    const phase = (t < 3.4) ? 1 : (t < 6.8 ? 2 : 3);
    const pill = document.getElementById("phasePill");
    const fault = document.getElementById("faultBadge");
    const shield = document.getElementById("blockShield");
    const isp1Box = document.getElementById("isp1Box");
    const isp1Sub = document.getElementById("isp1Sub");
    const isp2Box = document.getElementById("isp2Box");
    const isp2Sub = document.getElementById("isp2Sub");
    const saseBox = document.getElementById("saseBox");
    const kpiSla = document.getElementById("kpiSla");
    const kpiSec = document.getElementById("kpiSec");
    const kpiSecLbl = document.getElementById("kpiSecLbl");

    // Pulse live dot
    document.getElementById("liveDot").style.opacity = (0.45 + 0.55 * Math.abs(Math.sin(t * 4))).toFixed(2);

    if (phase === 1) {{
      pill.textContent = "PHASE 1: ACTIVE-ACTIVE LOAD BALANCING";
      pill.className = "phase-pill";
      fault.setAttribute("opacity", "0");
      shield.setAttribute("opacity", "0");
      p_sd_i1.setAttribute("stroke", "#10B981"); p_sd_i1.setAttribute("stroke-dasharray", "");
      p_i1_sa.setAttribute("stroke", "#10B981"); p_i1_sa.setAttribute("stroke-dasharray", "");
      p_sd_i2.setAttribute("stroke", "#2563EB"); p_i2_sa.setAttribute("stroke", "#2563EB");
      isp1Box.setAttribute("stroke", "#10B981"); isp1Sub.textContent = "PRIMARY UP"; isp1Sub.setAttribute("fill", "#059669");
      isp2Box.setAttribute("stroke", "#2563EB"); isp2Sub.textContent = "ACTIVE PATH"; isp2Sub.setAttribute("fill", "#2563EB");
      saseBox.setAttribute("stroke", "#059669");
      kpiSla.textContent = "12 ms"; kpiSla.style.color = "#059669";
      kpiSec.textContent = "0.0%"; kpiSec.style.color = "#059669"; kpiSecLbl.textContent = "PACKET LOSS";

      for (let i = 0; i < 3; i++) {{
        const f = (t * 0.95 + i / 3) % 1;
        addPacket(p_br_sd, f, i % 2 === 0 ? "#10B981" : "#2563EB", 6.5);
        addPacket(p_sd_i1, f, "#10B981", 6.5);
        addPacket(p_i1_sa, (f + 0.35) % 1, "#10B981", 6.5);
        addPacket(p_sd_i2, (f + 0.15) % 1, "#2563EB", 6.5);
        addPacket(p_i2_sa, (f + 0.5) % 1, "#2563EB", 6.5);
        addPacket(p_sa_cl, (f + 0.2) % 1, i % 2 === 0 ? "#10B981" : "#2563EB", 6.5);
      }}
    }} else if (phase === 2) {{
      pill.textContent = "PHASE 2: ISP-1 FIBER CUT → 280ms AUTO-FAILOVER";
      pill.className = "phase-pill failover";
      fault.setAttribute("opacity", "1");
      shield.setAttribute("opacity", "0");
      p_sd_i1.setAttribute("stroke", "#FCA5A5"); p_sd_i1.setAttribute("stroke-dasharray", "8 6");
      p_i1_sa.setAttribute("stroke", "#FCA5A5"); p_i1_sa.setAttribute("stroke-dasharray", "8 6");
      p_sd_i2.setAttribute("stroke", "#F59E0B"); p_i2_sa.setAttribute("stroke", "#F59E0B");
      isp1Box.setAttribute("stroke", "#DC2626"); isp1Sub.textContent = "LINK DOWN"; isp1Sub.setAttribute("fill", "#DC2626");
      isp2Box.setAttribute("stroke", "#F59E0B"); isp2Sub.textContent = "100% REROUTED"; isp2Sub.setAttribute("fill", "#B45309");
      saseBox.setAttribute("stroke", "#059669");
      kpiSla.textContent = "18 ms"; kpiSla.style.color = "#D97706";
      kpiSec.textContent = "0.0%"; kpiSec.style.color = "#059669"; kpiSecLbl.textContent = "PACKET LOSS";

      for (let i = 0; i < 4; i++) {{
        const f = (t * 1.15 + i / 4) % 1;
        addPacket(p_br_sd, f, "#F59E0B", 6.8);
        addPacket(p_sd_i2, f, i % 2 === 0 ? "#F59E0B" : "#10B981", 7.2);
        addPacket(p_i2_sa, (f + 0.25) % 1, i % 2 === 0 ? "#F59E0B" : "#10B981", 7.2);
        addPacket(p_sa_cl, (f + 0.1) % 1, "#10B981", 6.8);
      }}
    }} else {{
      pill.textContent = "PHASE 3: INLINE SASE BLOCKS L7 THREAT";
      pill.className = "phase-pill threat";
      fault.setAttribute("opacity", "0");
      shield.setAttribute("opacity", "1");
      p_sd_i1.setAttribute("stroke", "#10B981"); p_sd_i1.setAttribute("stroke-dasharray", "");
      p_i1_sa.setAttribute("stroke", "#10B981"); p_i1_sa.setAttribute("stroke-dasharray", "");
      p_sd_i2.setAttribute("stroke", "#DC2626"); p_i2_sa.setAttribute("stroke", "#DC2626");
      isp1Box.setAttribute("stroke", "#10B981"); isp1Sub.textContent = "CLEAN TRAFFIC"; isp1Sub.setAttribute("fill", "#059669");
      isp2Box.setAttribute("stroke", "#DC2626"); isp2Sub.textContent = "C2 / EXPLOIT"; isp2Sub.setAttribute("fill", "#DC2626");
      saseBox.setAttribute("stroke", "#DC2626");
      kpiSla.textContent = "12 ms"; kpiSla.style.color = "#059669";
      kpiSec.textContent = "100% BLK"; kpiSec.style.color = "#DC2626"; kpiSecLbl.textContent = "L7 THREATS";

      for (let i = 0; i < 3; i++) {{
        const f = (t * 1.0 + i / 3) % 1;
        addPacket(p_br_sd, f, i === 0 ? "#DC2626" : "#10B981", 6.5);
        addPacket(p_sd_i1, f, "#10B981", 6.5);
        addPacket(p_i1_sa, (f + 0.35) % 1, "#10B981", 6.5);
        addPacket(p_sa_cl, (f + 0.2) % 1, "#10B981", 6.5);
        // Red threat packets stop dead at SASE shield
        addPacket(p_sd_i2, f, "#DC2626", 7.2, "url(#glowR)");
        addPacket(p_i2_sa, Math.min(0.92, (f + 0.25) % 1), "#DC2626", 7.2, "url(#glowR)");
      }}
    }}
  }}

  let mode = "auto";
  let startMs = performance.now();
  let manual = false;

  window.setAnimTime = (sec) => {{
    manual = true;
    renderAt(sec);
  }};

  window.setMode = (m) => {{
    mode = m;
    manual = false;
    ["btnAuto","btnP1","btnP2","btnP3"].forEach(id => document.getElementById(id).classList.remove("active"));
    const map = {{ auto:"btnAuto", p1:"btnP1", p2:"btnP2", p3:"btnP3" }};
    document.getElementById(map[m]).classList.add("active");
    startMs = performance.now();
  }};

  function tick(now) {{
    if (!manual) {{
      const elapsed = (now - startMs) / 1000;
      if (mode === "auto") renderAt(elapsed);
      else if (mode === "p1") renderAt(elapsed % 3.3);
      else if (mode === "p2") renderAt(3.5 + (elapsed % 3.2));
      else if (mode === "p3") renderAt(6.9 + (elapsed % 3.0));
    }}
    requestAnimationFrame(tick);
  }}
  renderAt(0.5);
  requestAnimationFrame(tick);
</script>
</body>
</html>
"""


def main() -> int:
    assert hashlib.sha256(LOGO_PATH.read_bytes()).hexdigest() == LOGO_SHA256, "Logo SHA mismatch"
    logo_b64 = base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")

    # 1. Save interactive HTML artifact for user
    interactive_html = ART_DIR / "sdwan_traffic_flow_demo.html"
    interactive_html.write_text(build_html(logo_b64, interactive_controls=True), encoding="utf-8")

    # 2. Render 10-second 30fps LinkedIn-ready MP4 (no button chrome!)
    mp4_path = ART_DIR / "sdwan_traffic_flow_16x9.mp4"
    fps = 30
    duration_sec = 10
    total_frames = fps * duration_sec

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        render_html = td_path / "render.html"
        render_html.write_text(build_html(logo_b64, interactive_controls=False), encoding="utf-8")

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
            page.goto(render_html.as_uri(), wait_until="load")
            for idx in range(total_frames):
                t = idx / fps
                page.evaluate(f"window.setAnimTime({t:.4f})")
                frame_file = td_path / f"frame_{idx:04d}.png"
                page.screenshot(path=str(frame_file))
                # Save 3 Rule-13 inspection keyframes (Phase 1, Phase 2, Phase 3)
                if idx == 45:
                    (ART_DIR / "sdwan_flow_keyframe_p1.png").write_bytes(frame_file.read_bytes())
                elif idx == 155:
                    (ART_DIR / "sdwan_flow_keyframe_p2.png").write_bytes(frame_file.read_bytes())
                elif idx == 255:
                    (ART_DIR / "sdwan_flow_keyframe_p3.png").write_bytes(frame_file.read_bytes())
            browser.close()

        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [
            ffmpeg_bin, "-y",
            "-framerate", str(fps),
            "-i", str(td_path / "frame_%04d.png"),
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-crf", "18",
            "-preset", "medium",
            "-movflags", "+faststart",
            str(mp4_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True)

    print(f"HTML: {interactive_html} ({interactive_html.stat().st_size} bytes)")
    print(f"MP4 : {mp4_path} ({mp4_path.stat().st_size} bytes, {total_frames} frames @ {fps}fps)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
