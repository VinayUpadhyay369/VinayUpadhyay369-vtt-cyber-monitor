#!/usr/bin/env python3
"""
VTT FORMAT-V Studio Motion Engine v2 (100% Free Local Stack)
============================================================
Renders Episode #2: Kubernetes Networking — Legacy iptables vs. eBPF / Cilium
  - 1280x720 16:9 Light Studio Bento (#F4F7FC canvas, #FFFFFF cards, #071022 hero/footer)
  - Smooth physics packet trails, real-time rule-walk stalls, L7 Zero-Trust kernel drop shockwave,
    animated side-by-side latency/CPU bars, and pixel-accurate unaltered VTT logo footer
  - Outputs:
      1. Interactive HTML5 demo (playable in browser)
      2. LinkedIn-ready 30fps H.264 yuv420p +faststart MP4
      3. 3 Phase Keyframes (P1, P2, P3) for mandatory Rule 13 visual moderation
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


def load_verified_logo_b64() -> str:
    raw = LOGO_PATH.read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != LOGO_SHA256:
        raise RuntimeError(f"VTT logo SHA-256 mismatch! expected={LOGO_SHA256} got={got}")
    return base64.b64encode(raw).decode("ascii")


def build_html(logo_b64: str, interactive: bool = True) -> str:
    ctrl_css = "" if interactive else ".ctrl-bar { display: none !important; }"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>VTT FORMAT-V: Kubernetes iptables vs. eBPF / Cilium Packet Race</title>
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
    box-shadow: 0 24px 64px rgba(0,0,0,0.4);
    transform-origin: center center;
  }}

  /* HERO (102px) */
  .hero {{
    height: 102px;
    background: linear-gradient(135deg, #071022 0%, #0C1B38 100%);
    padding: 0 30px;
    display: flex; align-items: center; justify-content: space-between;
    border-bottom: 4px solid transparent;
    border-image: linear-gradient(90deg, #DC2626 0%, #F59E0B 35%, #38BDF8 70%, #059669 100%) 1;
    flex-shrink: 0;
  }}
  .hero-left {{ display: flex; flex-direction: column; gap: 5px; max-width: 71%; }}
  .hero-title {{
    font-size: 28px; font-weight: 800; color: #FFFFFF;
    letter-spacing: -0.3px; line-height: 1.08;
    white-space: nowrap;
  }}
  .hero-sub {{
    font-size: 14.5px; font-weight: 700; color: #38BDF8;
    letter-spacing: 0.55px;
    white-space: nowrap;
  }}
  .hero-right {{
    display: flex; flex-direction: column; align-items: flex-end; gap: 8px;
    min-width: 318px;
  }}
  .phase-pill {{
    padding: 7px 16px; border-radius: 999px;
    font-size: 13px; font-weight: 800; letter-spacing: 0.45px;
    border: 1.5px solid #38BDF8;
    background: rgba(56, 189, 248, 0.16); color: #E0F2FE;
    white-space: nowrap;
  }}
  .phase-pill.p2 {{
    border-color: #F87171; background: rgba(220, 38, 38, 0.24); color: #FEE2E2;
  }}
  .phase-pill.p3 {{
    border-color: #34D399; background: rgba(5, 150, 105, 0.24); color: #D1FAE5;
  }}
  .phase-bars {{
    display: flex; gap: 6px; width: 250px;
  }}
  .pbar-track {{
    flex: 1; height: 6px; background: rgba(148,163,184,0.28);
    border-radius: 99px; overflow: hidden;
  }}
  .pbar-fill {{
    height: 100%; width: 0%; border-radius: 99px;
    background: #38BDF8;
  }}
  #pfill-2 {{ background: #F87171; }}
  #pfill-3 {{ background: #34D399; }}

  /* BODY (516px) */
  .body {{
    flex: 1;
    padding: 12px 24px 10px 24px;
    display: flex; flex-direction: column; gap: 10px;
    min-height: 0;
  }}

  /* TRACK CARDS */
  .track-card {{
    flex: 1;
    background: #FFFFFF;
    border: 1.5px solid #D8E2F0;
    border-radius: 14px;
    box-shadow: 0 6px 18px rgba(15, 23, 42, 0.06);
    display: flex; flex-direction: column;
    overflow: hidden;
    position: relative;
  }}
  .track-card.legacy {{ border-left: 6px solid #DC2626; }}
  .track-card.modern {{ border-left: 6px solid #059669; }}

  .track-hdr {{
    height: 36px;
    padding: 0 16px;
    display: flex; align-items: center; justify-content: space-between;
    border-bottom: 1px solid #EEF2F7;
    background: #FAFBFD;
    flex-shrink: 0;
  }}
  .track-title-wrap {{ display: flex; align-items: center; gap: 10px; }}
  .track-tag {{
    padding: 3px 10px; border-radius: 6px;
    font-size: 12px; font-weight: 800; letter-spacing: 0.4px;
  }}
  .track-tag.red {{ background: #FEE2E2; color: #B91C1C; }}
  .track-tag.green {{ background: #DCFCE7; color: #047857; }}
  .track-desc {{
    font-size: 14px; font-weight: 800; color: #0F172A;
  }}
  .track-status {{
    padding: 4px 12px; border-radius: 999px;
    font-size: 12.5px; font-weight: 800; letter-spacing: 0.3px;
    white-space: nowrap;
  }}
  .st-warn {{ background: #FEF3C7; color: #B45309; border: 1px solid #FCD34D; }}
  .st-crit {{ background: #FEE2E2; color: #B91C1C; border: 1px solid #FCA5A5; }}
  .st-ok   {{ background: #DCFCE7; color: #047857; border: 1px solid #6EE7B7; }}
  .st-cyan {{ background: #E0F2FE; color: #0369A1; border: 1px solid #7DD3FC; }}

  .svg-wrap {{
    flex: 1; width: 100%; position: relative;
    display: flex; align-items: center; justify-content: center;
  }}
  svg.highway {{ width: 100%; height: 100%; display: block; }}

  /* BOTTOM KPI STRIP (102px) */
  .kpi-row {{
    height: 102px;
    display: grid; grid-template-columns: repeat(4, 1fr);
    gap: 12px;
    flex-shrink: 0;
  }}
  .kpi-card {{
    background: #FFFFFF;
    border: 1.5px solid #D8E2F0;
    border-radius: 12px;
    padding: 10px 14px;
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.05);
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .kpi-top {{
    display: flex; align-items: center; justify-content: space-between;
  }}
  .kpi-label {{
    font-size: 11.5px; font-weight: 800; color: #475569;
    letter-spacing: 0.5px; text-transform: uppercase;
  }}
  .kpi-delta {{
    font-size: 12px; font-weight: 800; color: #047857;
    background: #DCFCE7; padding: 2px 8px; border-radius: 99px;
  }}
  .kpi-delta.cyan {{ background: #E0F2FE; color: #0369A1; }}
  .bar-group {{ display: flex; flex-direction: column; gap: 5px; }}
  .bar-row {{
    display: flex; align-items: center; gap: 8px;
    font-size: 12px; font-weight: 800; color: #1E293B;
  }}
  .bar-name {{ width: 58px; color: #64748B; font-size: 11.5px; }}
  .bar-bg {{
    flex: 1; height: 10px; background: #EDF2F7; border-radius: 99px; overflow: hidden;
  }}
  .bar-fg {{ height: 100%; border-radius: 99px; }}
  .bar-val {{ width: 56px; text-align: right; font-size: 12.5px; font-weight: 800; }}

  .kpi-big-split {{
    display: flex; align-items: baseline; justify-content: space-between;
    margin-top: 2px;
  }}
  .kpi-main {{ font-size: 22px; font-weight: 900; color: #0F172A; line-height: 1.05; }}
  .kpi-main.green {{ color: #047857; }}
  .kpi-main.cyan {{ color: #0284C7; }}
  .kpi-sub {{ font-size: 12px; font-weight: 700; color: #64748B; margin-top: 2px; }}

  /* FOOTER (102px) */
  .footer {{
    height: 102px;
    background: #071022;
    padding: 0 28px;
    display: flex; align-items: center; justify-content: space-between;
    border-top: 3px solid #1E3A5F;
    flex-shrink: 0;
    gap: 20px;
  }}
  .take-wrap {{
    flex: 1;
    display: flex; flex-direction: column; gap: 4px;
  }}
  .take-line {{
    font-size: 16.5px; font-weight: 700; color: #F8FAFC; line-height: 1.32;
  }}
  .take-prefix {{
    color: #38BDF8; font-weight: 900; letter-spacing: 0.4px; margin-right: 6px;
  }}
  .logo-img {{
    height: 74px; width: auto; object-fit: contain; display: block; flex-shrink: 0;
  }}

  /* INTERACTIVE CONTROLS (hidden during MP4 capture) */
  .ctrl-bar {{
    position: fixed; bottom: 12px; left: 50%; transform: translateX(-50%);
    background: rgba(7, 16, 34, 0.92); border: 1px solid #334155;
    padding: 6px 14px; border-radius: 999px;
    display: flex; gap: 10px; align-items: center; z-index: 99;
    color: #E2E8F0; font-size: 12.5px; font-weight: 700;
  }}
  .ctrl-bar button {{
    background: #0284C7; color: #fff; border: none; border-radius: 999px;
    padding: 4px 12px; font-weight: 800; cursor: pointer; font-size: 12px;
  }}
  .ctrl-bar button:hover {{ background: #0369A1; }}
  {ctrl_css}
</style>
</head>
<body>
<div class="stage" id="stage">
  <!-- HERO -->
  <div class="hero">
    <div class="hero-left">
      <div class="hero-title">KUBERNETES NETWORKING: IPTABLES VS. eBPF / CILIUM</div>
      <div class="hero-sub">LIVE KERNEL PACKET RACE · 5,000 SERVICES · INLINE L7 ZERO-TRUST ENFORCEMENT</div>
    </div>
    <div class="hero-right">
      <div class="phase-pill" id="phase-pill">PHASE 1/3 · 5,000-SVC SCALE RACE</div>
      <div class="phase-bars">
        <div class="pbar-track"><div class="pbar-fill" id="pfill-1"></div></div>
        <div class="pbar-track"><div class="pbar-fill" id="pfill-2"></div></div>
        <div class="pbar-track"><div class="pbar-fill" id="pfill-3"></div></div>
      </div>
    </div>
  </div>

  <!-- MAIN BODY -->
  <div class="body">
    <!-- TRACK 1: LEGACY IPTABLES -->
    <div class="track-card legacy">
      <div class="track-hdr">
        <div class="track-title-wrap">
          <span class="track-tag red">LEGACY · O(N) CHAIN</span>
          <span class="track-desc">Traditional Linux iptables + kube-proxy (Sequential Rule Walk)</span>
        </div>
        <span class="track-status st-warn" id="legacy-status">QUEUING · 5,000 SEQUENTIAL RULES</span>
      </div>
      <div class="svg-wrap">
        <svg class="highway" viewBox="0 0 1232 146" preserveAspectRatio="xMidYMid meet">
          <defs>
            <linearGradient id="redWire" x1="0" y1="0" x2="1" y2="0">
              <stop offset="0%" stop-color="#94A3B8"/>
              <stop offset="45%" stop-color="#F59E0B"/>
              <stop offset="100%" stop-color="#DC2626"/>
            </linearGradient>
            <filter id="glowRed" x="-40%" y="-40%" width="180%" height="180%">
              <feGaussianBlur stdDeviation="3" result="b"/>
              <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
            </filter>
          </defs>

          <!-- Background wire -->
          <line x1="172" y1="72" x2="1044" y2="72" stroke="#E2E8F0" stroke-width="11" stroke-linecap="round"/>
          <line x1="172" y1="72" x2="1044" y2="72" stroke="url(#redWire)" stroke-width="4" stroke-dasharray="10 8" id="legacy-dash"/>

          <!-- Dynamic Legacy Packets Layer (BEHIND node cards so ZERO text is ever occluded!) -->
          <g id="legacy-packets"></g>

          <!-- Node 1: Source Pod A -->
          <g transform="translate(24, 30)">
            <rect width="152" height="84" rx="12" fill="#EFF6FF" stroke="#2563EB" stroke-width="2.2"/>
            <polygon points="24,25 37,18 50,25 50,40 37,47 24,40" fill="#2563EB"/>
            <text x="37" y="37" text-anchor="middle" fill="#FFFFFF" font-size="11" font-weight="900">K8s</text>
            <text x="60" y="34" fill="#0F172A" font-size="15" font-weight="900">POD A</text>
            <text x="60" y="52" fill="#1D4ED8" font-size="11.5" font-weight="800">FRONTEND</text>
            <text x="60" y="71" fill="#475569" font-size="11" font-weight="700">10.244.1.14</text>
          </g>

          <!-- Node 2: NIC + sk_buff -->
          <g transform="translate(232, 34)">
            <rect width="152" height="76" rx="11" fill="#F8FAFC" stroke="#64748B" stroke-width="2.2"/>
            <text x="76" y="29" text-anchor="middle" fill="#0F172A" font-size="14" font-weight="900">NIC + sk_buff</text>
            <text x="76" y="48" text-anchor="middle" fill="#475569" font-size="11.5" font-weight="700">Full Packet Copy</text>
            <text x="76" y="65" text-anchor="middle" fill="#D97706" font-size="11" font-weight="800">CONTEXT SWITCH</text>
          </g>

          <!-- Node 3: 5,000-Rule iptables Chain (wide bottleneck!) -->
          <g transform="translate(446, 18)">
            <rect width="276" height="108" rx="12" fill="#FEF2F2" stroke="#DC2626" stroke-width="2.4" id="ipt-box"/>
            <text x="138" y="25" text-anchor="middle" fill="#991B1B" font-size="14" font-weight="900">IPTABLES NETFILTER (5,000 RULES)</text>
            <text x="138" y="42" text-anchor="middle" fill="#B91C1C" font-size="11.5" font-weight="700">O(N) Linear Walk · L3/L4 IP Only (No L7)</text>
            <!-- 6 rule slots lighting up sequentially -->
            <g transform="translate(16, 52)">
              <rect id="rule-0" x="0"   y="0" width="36" height="24" rx="5" fill="#FECACA" stroke="#EF4444" stroke-width="1.2"/>
              <rect id="rule-1" x="42"  y="0" width="36" height="24" rx="5" fill="#FECACA" stroke="#EF4444" stroke-width="1.2"/>
              <rect id="rule-2" x="84"  y="0" width="36" height="24" rx="5" fill="#FECACA" stroke="#EF4444" stroke-width="1.2"/>
              <rect id="rule-3" x="126" y="0" width="36" height="24" rx="5" fill="#FECACA" stroke="#EF4444" stroke-width="1.2"/>
              <rect id="rule-4" x="168" y="0" width="36" height="24" rx="5" fill="#FECACA" stroke="#EF4444" stroke-width="1.2"/>
              <rect id="rule-5" x="210" y="0" width="34" height="24" rx="5" fill="#FECACA" stroke="#EF4444" stroke-width="1.2"/>
              <text x="18"  y="16" text-anchor="middle" fill="#7F1D1D" font-size="10" font-weight="800">R1</text>
              <text x="60"  y="16" text-anchor="middle" fill="#7F1D1D" font-size="10" font-weight="800">R800</text>
              <text x="102" y="16" text-anchor="middle" fill="#7F1D1D" font-size="10" font-weight="800">R2K</text>
              <text x="144" y="16" text-anchor="middle" fill="#7F1D1D" font-size="10" font-weight="800">R3K</text>
              <text x="186" y="16" text-anchor="middle" fill="#7F1D1D" font-size="10" font-weight="800">R4K</text>
              <text x="227" y="16" text-anchor="middle" fill="#7F1D1D" font-size="10" font-weight="800">R5K</text>
            </g>
            <text x="138" y="96" text-anchor="middle" fill="#B91C1C" font-size="11.5" font-weight="800" id="ipt-sub">CPU SPIKE: 35% · QUEUE DELAY +14.8 ms</text>
          </g>

          <!-- Node 4: Conntrack / TCP Stack -->
          <g transform="translate(804, 34)">
            <rect width="160" height="76" rx="11" fill="#FFFBEB" stroke="#D97706" stroke-width="2.2"/>
            <text x="80" y="29" text-anchor="middle" fill="#0F172A" font-size="14" font-weight="900">CONNTRACK</text>
            <text x="80" y="48" text-anchor="middle" fill="#92400E" font-size="11.5" font-weight="700">NAT + TCP/IP Stack</text>
            <text x="80" y="65" text-anchor="middle" fill="#B45309" font-size="11" font-weight="800">EXTRA MEMORY HOP</text>
          </g>

          <!-- Phase 2 Legacy Bypass Alert Pill (cleanly positioned ABOVE Conntrack, zero overlap) -->
          <g id="legacy-attack-badge" transform="translate(794, 4)" opacity="0">
            <rect width="180" height="22" rx="11" fill="#DC2626"/>
            <text x="90" y="15" text-anchor="middle" fill="#FFFFFF" font-size="10.5" font-weight="900">⚠ L7 PAYLOAD UNSEEN!</text>
          </g>

          <!-- Node 5: Target Pod B (Legacy) -->
          <g transform="translate(1038, 30)">
            <rect id="leg-podb-box" width="166" height="84" rx="12" fill="#EFF6FF" stroke="#2563EB" stroke-width="2.2"/>
            <text x="83" y="30" text-anchor="middle" fill="#0F172A" font-size="15" font-weight="900">POD B · API</text>
            <text x="83" y="50" text-anchor="middle" fill="#475569" font-size="12" font-weight="800" id="leg-podb-sub">Delivered: 0 pkts</text>
            <rect id="leg-podb-pill" x="19" y="59" width="128" height="19" rx="9" fill="#FEF3C7"/>
            <text id="leg-podb-pill-txt" x="83" y="72.5" text-anchor="middle" fill="#92400E" font-size="10.5" font-weight="900">SLOW · 14.8 ms</text>
          </g>
        </svg>
      </div>
    </div>

    <!-- TRACK 2: eBPF + CILIUM -->
    <div class="track-card modern">
      <div class="track-hdr">
        <div class="track-title-wrap">
          <span class="track-tag green">MODERN · O(1) KERNEL BYPASS</span>
          <span class="track-desc">eBPF + Cilium (XDP Direct Socket Routing + Inline L7 Zero Trust)</span>
        </div>
        <span class="track-status st-ok" id="ebpf-status">WIRE SPEED · O(1) HASH MAP LOOKUP</span>
      </div>
      <div class="svg-wrap">
        <svg class="highway" viewBox="0 0 1232 146" preserveAspectRatio="xMidYMid meet">
          <defs>
            <linearGradient id="cyanWire" x1="0" y1="0" x2="1" y2="0">
              <stop offset="0%" stop-color="#0284C7"/>
              <stop offset="50%" stop-color="#06B6D4"/>
              <stop offset="100%" stop-color="#059669"/>
            </linearGradient>
            <filter id="glowCyan" x="-40%" y="-40%" width="180%" height="180%">
              <feGaussianBlur stdDeviation="3.5" result="b"/>
              <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
            </filter>
          </defs>

          <!-- Bypassed legacy ghost box underneath so contrast is crystal clear -->
          <g transform="translate(476, 117)" opacity="0.78">
            <rect width="278" height="23" rx="6" fill="#F1F5F9" stroke="#CBD5E1" stroke-dasharray="5 4" stroke-width="1.5"/>
            <text x="139" y="15.5" text-anchor="middle" fill="#64748B" font-size="11" font-weight="800">✕ LEGACY IPTABLES &amp; TCP STACK BYPASSED</text>
          </g>

          <!-- Main High-Speed Bypass Highway -->
          <line x1="176" y1="68" x2="1044" y2="68" stroke="#CFFAFE" stroke-width="12" stroke-linecap="round"/>
          <line x1="176" y1="68" x2="1044" y2="68" stroke="url(#cyanWire)" stroke-width="5" stroke-linecap="round"/>

          <!-- Dynamic eBPF Packets Layer (BEHIND node cards so ZERO text is ever occluded!) -->
          <g id="ebpf-packets"></g>

          <!-- Node 1: Source Pod A -->
          <g transform="translate(24, 26)">
            <rect width="152" height="84" rx="12" fill="#EFF6FF" stroke="#2563EB" stroke-width="2.2"/>
            <polygon points="24,25 37,18 50,25 50,40 37,47 24,40" fill="#2563EB"/>
            <text x="37" y="37" text-anchor="middle" fill="#FFFFFF" font-size="11" font-weight="900">K8s</text>
            <text x="60" y="34" fill="#0F172A" font-size="15" font-weight="900">POD A</text>
            <text x="60" y="52" fill="#1D4ED8" font-size="11.5" font-weight="800">FRONTEND</text>
            <text x="60" y="71" fill="#475569" font-size="11" font-weight="700">ID: svc-web</text>
          </g>

          <!-- Node 2: eBPF / XDP Kernel Hook -->
          <g transform="translate(274, 26)">
            <rect width="212" height="84" rx="12" fill="#071022" stroke="#38BDF8" stroke-width="2.4"/>
            <text x="106" y="29" text-anchor="middle" fill="#38BDF8" font-size="14.5" font-weight="900">eBPF XDP HOOK</text>
            <text x="106" y="49" text-anchor="middle" fill="#F8FAFC" font-size="12" font-weight="700">Direct Socket Redirection</text>
            <rect x="29" y="58" width="154" height="19" rx="9" fill="rgba(56,189,248,0.22)"/>
            <text x="106" y="71" text-anchor="middle" fill="#BAE6FD" font-size="10.5" font-weight="900">ZERO sk_buff COPY</text>
          </g>

          <!-- Node 3: Cilium O(1) Hash Map + Inline L7 Zero-Trust Shield -->
          <g transform="translate(612, 24)">
            <rect id="cilium-box" width="280" height="88" rx="12" fill="#ECFDF5" stroke="#059669" stroke-width="2.6"/>
            <text x="140" y="26" text-anchor="middle" fill="#065F46" font-size="14.5" font-weight="900">CILIUM O(1) MAP + L7 SHIELD</text>
            <text x="140" y="46" text-anchor="middle" fill="#0F172A" font-size="12" font-weight="700">1-Hop Hash Lookup · HTTP/gRPC/DNS Policy</text>
            <rect id="cilium-pill" x="36" y="57" width="208" height="21" rx="10" fill="#059669"/>
            <text id="cilium-pill-txt" x="140" y="71.5" text-anchor="middle" fill="#FFFFFF" font-size="11" font-weight="900">IDENTITY VERIFIED · 0.18 ms</text>
          </g>

          <!-- Shield Shockwave Ring (animated on L7 attack drop at Cilium entry edge x=612) -->
          <circle id="drop-ring" cx="612" cy="68" r="18" fill="none" stroke="#DC2626" stroke-width="4" opacity="0"/>
          <g id="drop-badge" transform="translate(664, 1)" opacity="0">
            <rect width="176" height="21" rx="10.5" fill="#DC2626"/>
            <text x="88" y="14.5" text-anchor="middle" fill="#FFFFFF" font-size="10.5" font-weight="900">🛡️ L7 EXPLOIT DROPPED</text>
          </g>

          <!-- Node 4: Target Pod B (Modern) -->
          <g transform="translate(1038, 26)">
            <rect id="ebpf-podb-box" width="166" height="84" rx="12" fill="#ECFDF5" stroke="#059669" stroke-width="2.4"/>
            <text x="83" y="30" text-anchor="middle" fill="#0F172A" font-size="15" font-weight="900">POD B · API</text>
            <text x="83" y="50" text-anchor="middle" fill="#047857" font-size="12" font-weight="800" id="ebpf-podb-sub">Delivered: 0 pkts</text>
            <rect x="19" y="59" width="128" height="19" rx="9" fill="#DCFCE7"/>
            <text x="83" y="72.5" text-anchor="middle" fill="#047857" font-size="10.5" font-weight="900" id="ebpf-podb-pill">SAFE · 0.18 ms</text>
          </g>
        </svg>
      </div>
    </div>

    <!-- BOTTOM KPI COMPARISON STRIP -->
    <div class="kpi-row">
      <!-- KPI 1: Latency -->
      <div class="kpi-card">
        <div class="kpi-top">
          <span class="kpi-label">P99 Service Latency</span>
          <span class="kpi-delta">82× FASTER</span>
        </div>
        <div class="bar-group">
          <div class="bar-row">
            <span class="bar-name">iptables</span>
            <div class="bar-bg"><div class="bar-fg" id="bar-lat-leg" style="width:92%; background:#DC2626;"></div></div>
            <span class="bar-val" style="color:#B91C1C;">14.8 ms</span>
          </div>
          <div class="bar-row">
            <span class="bar-name">eBPF</span>
            <div class="bar-bg"><div class="bar-fg" id="bar-lat-mod" style="width:7%; background:#059669;"></div></div>
            <span class="bar-val" style="color:#047857;">0.18 ms</span>
          </div>
        </div>
      </div>

      <!-- KPI 2: CPU Overhead -->
      <div class="kpi-card">
        <div class="kpi-top">
          <span class="kpi-label">Node CPU Overhead</span>
          <span class="kpi-delta cyan">-94% CPU</span>
        </div>
        <div class="bar-group">
          <div class="bar-row">
            <span class="bar-name">iptables</span>
            <div class="bar-bg"><div class="bar-fg" id="bar-cpu-leg" style="width:88%; background:#EA580C;"></div></div>
            <span class="bar-val" style="color:#C2410C;">35% CPU</span>
          </div>
          <div class="bar-row">
            <span class="bar-name">eBPF</span>
            <div class="bar-bg"><div class="bar-fg" id="bar-cpu-mod" style="width:8%; background:#0284C7;"></div></div>
            <span class="bar-val" style="color:#0369A1;">2% CPU</span>
          </div>
        </div>
      </div>

      <!-- KPI 3: Lookup Complexity -->
      <div class="kpi-card">
        <div class="kpi-top">
          <span class="kpi-label">5,000-Svc Scaling</span>
          <span class="kpi-delta">CONSTANT</span>
        </div>
        <div>
          <div class="kpi-main cyan">O(1) Hash Map</div>
          <div class="kpi-sub">vs. O(N) iptables linear scan</div>
        </div>
      </div>

      <!-- KPI 4: L7 Zero-Trust -->
      <div class="kpi-card">
        <div class="kpi-top">
          <span class="kpi-label">L7 Zero-Trust</span>
          <span class="kpi-delta" id="kpi-sec-badge">INLINE KERNEL</span>
        </div>
        <div>
          <div class="kpi-main green" id="kpi-sec-val">100% Blocked</div>
          <div class="kpi-sub" id="kpi-sec-sub">HTTP/gRPC policy · zero sidecar</div>
        </div>
      </div>
    </div>
  </div>

  <!-- FOOTER (Single VINAY'S TAKE + Unaltered VTT Logo) -->
  <div class="footer">
    <div class="take-wrap">
      <div class="take-line">
        <span class="take-prefix">VINAY'S TAKE:</span>Stop burning 35% of Kubernetes cluster CPU on O(N) iptables rule chains. Standardize on eBPF + Cilium for O(1) line-rate routing and inline kernel-level L7 Zero Trust without sidecar tax.
      </div>
    </div>
    <img class="logo-img" src="data:image/png;base64,{logo_b64}" alt="Vinay's Take on Tech" />
  </div>
</div>

<div class="ctrl-bar">
  <button onclick="setPhase(0)">Phase 1: Scale Race</button>
  <button onclick="setPhase(4.2)">Phase 2: L7 Attack</button>
  <button onclick="setPhase(8.2)">Phase 3: Verdict</button>
  <button onclick="togglePlay()" id="play-btn">Pause</button>
  <span id="clock-lbl">0.0s / 12.0s</span>
</div>

<script>
const TOTAL_SEC = 12.0;
const SVG_NS = "http://www.w3.org/2000/svg";

function easeOutCubic(x) {{ return 1 - Math.pow(1 - Math.max(0, Math.min(1, x)), 3); }}

function el(tag, attrs) {{
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
}}

// Auto-scale stage inside smaller viewports for interactive preview
function fitStage() {{
  const s = document.getElementById("stage");
  const scale = Math.min(window.innerWidth / 1280, window.innerHeight / 720);
  s.style.transform = scale < 1 ? `scale(${{scale}})` : "none";
}}
window.addEventListener("resize", fitStage);
fitStage();

// Deterministic renderer at exact timestamp t in [0, 12.0)
window.renderAt = function(t) {{
  t = ((t % TOTAL_SEC) + TOTAL_SEC) % TOTAL_SEC;
  const clockLbl = document.getElementById("clock-lbl");
  if (clockLbl) clockLbl.textContent = `${{t.toFixed(1)}}s / ${{TOTAL_SEC.toFixed(1)}}s`;

  // Phase detection
  const phase = t < 4.0 ? 1 : (t < 8.0 ? 2 : 3);
  const pLocal = (t - (phase - 1) * 4.0) / 4.0;

  // Phase progress bars
  document.getElementById("pfill-1").style.width = `${{phase > 1 ? 100 : pLocal * 100}}%`;
  document.getElementById("pfill-2").style.width = `${{phase > 2 ? 100 : (phase === 2 ? pLocal * 100 : 0)}}%`;
  document.getElementById("pfill-3").style.width = `${{phase === 3 ? pLocal * 100 : 0}}%`;

  const pill = document.getElementById("phase-pill");
  const legSt = document.getElementById("legacy-status");
  const ebpfSt = document.getElementById("ebpf-status");
  const legBox = document.getElementById("leg-podb-box");
  const legPill = document.getElementById("leg-podb-pill");
  const legPillTxt = document.getElementById("leg-podb-pill-txt");
  const legAtkBadge = document.getElementById("legacy-attack-badge");
  const cilPill = document.getElementById("cilium-pill");
  const cilPillTxt = document.getElementById("cilium-pill-txt");
  const dropRing = document.getElementById("drop-ring");
  const dropBadge = document.getElementById("drop-badge");

  if (phase === 1) {{
    pill.textContent = "PHASE 1/3 · 5,000-SVC SCALE RACE";
    pill.className = "phase-pill";
    legSt.textContent = "QUEUING · 5,000 SEQUENTIAL RULES";
    legSt.className = "track-status st-warn";
    ebpfSt.textContent = "WIRE SPEED · O(1) HASH MAP LOOKUP";
    ebpfSt.className = "track-status st-ok";
    legBox.setAttribute("fill", "#EFF6FF"); legBox.setAttribute("stroke", "#2563EB");
    legPill.setAttribute("fill", "#FEF3C7"); legPillTxt.setAttribute("fill", "#92400E");
    legPillTxt.textContent = "SLOW · 14.8 ms";
    legAtkBadge.setAttribute("opacity", "0");
    cilPill.setAttribute("fill", "#059669");
    cilPillTxt.textContent = "IDENTITY VERIFIED · 0.18 ms";
  }} else if (phase === 2) {{
    pill.textContent = "PHASE 2/3 · L7 ZERO-TRUST ATTACK";
    pill.className = "phase-pill p2";
    legSt.textContent = "⚠ L7 PAYLOAD BYPASSED IPTABLES!";
    legSt.className = "track-status st-crit";
    ebpfSt.textContent = "🛡️ L7 EXPLOIT DROPPED IN KERNEL";
    ebpfSt.className = "track-status st-cyan";
    legBox.setAttribute("fill", "#FEF2F2"); legBox.setAttribute("stroke", "#DC2626");
    legPill.setAttribute("fill", "#DC2626"); legPillTxt.setAttribute("fill", "#FFFFFF");
    legPillTxt.textContent = "⚠ BREACH RISK";
    legAtkBadge.setAttribute("opacity", "1");
    cilPill.setAttribute("fill", "#0284C7");
    cilPillTxt.textContent = "L7 POLICY DROP · 0 ms";
  }} else {{
    pill.textContent = "PHASE 3/3 · 82× LATENCY VERDICT";
    pill.className = "phase-pill p3";
    legSt.textContent = "BOTTLENECKED · 35% CPU · 14.8 ms";
    legSt.className = "track-status st-crit";
    ebpfSt.textContent = "PRODUCTION WINNER · 2% CPU · 0.18 ms";
    ebpfSt.className = "track-status st-ok";
    legBox.setAttribute("fill", "#FFF7ED"); legBox.setAttribute("stroke", "#EA580C");
    legPill.setAttribute("fill", "#FEE2E2"); legPillTxt.setAttribute("fill", "#B91C1C");
    legPillTxt.textContent = "35% CPU TAX";
    legAtkBadge.setAttribute("opacity", "0");
    cilPill.setAttribute("fill", "#059669");
    cilPillTxt.textContent = "82× FASTER · ZERO TRUST";
  }}

  // Animate iptables rule scan highlight
  const activeRule = Math.floor(t * 7.5) % 6;
  for (let i = 0; i < 6; i++) {{
    const r = document.getElementById(`rule-${{i}}`);
    r.setAttribute("fill", i === activeRule ? "#DC2626" : (i < activeRule ? "#FCA5A5" : "#FECACA"));
  }}
  document.getElementById("legacy-dash").setAttribute("stroke-dashoffset", (-t * 48).toFixed(1));

  // Animate live delivered counters
  const legCount = Math.floor(t * 28);
  const ebpfCount = Math.floor(t * 420);
  document.getElementById("leg-podb-sub").textContent = `Delivered: ${{legCount.toLocaleString()}} pkts`;
  document.getElementById("ebpf-podb-sub").textContent = `Delivered: ${{ebpfCount.toLocaleString()}} pkts`;

  // Animate KPI bars gently on Phase 1->3
  const barProgress = easeOutCubic(Math.min(1, t / 2.2));
  document.getElementById("bar-lat-leg").style.width = `${{(92 * barProgress).toFixed(1)}}%`;
  document.getElementById("bar-lat-mod").style.width = `${{(8 * barProgress).toFixed(1)}}%`;
  document.getElementById("bar-cpu-leg").style.width = `${{(88 * barProgress).toFixed(1)}}%`;
  document.getElementById("bar-cpu-mod").style.width = `${{(9 * barProgress).toFixed(1)}}%`;

  // --- LEGACY PACKETS (travel cleanly on exposed wire gaps behind node boxes) ---
  const legLayer = document.getElementById("legacy-packets");
  legLayer.innerHTML = "";

  const legOffsets = [0.0, 0.25, 0.50, 0.75];
  for (let i = 0; i < legOffsets.length; i++) {{
    const u = ((t / 4.2) + legOffsets[i]) % 1.0;
    let x;
    if (u < 0.24) {{
      x = 176 + (u / 0.24) * 270;
    }} else if (u < 0.74) {{
      x = 446 + ((u - 0.24) / 0.50) * 276;
    }} else {{
      x = 722 + ((u - 0.74) / 0.26) * 316;
    }}
    const col = "#EA580C";
    legLayer.appendChild(el("line", {{
      x1: Math.max(176, x - 24).toFixed(1), y1: "72", x2: x.toFixed(1), y2: "72",
      stroke: "#F59E0B", "stroke-width": "7", "stroke-linecap": "round", opacity: "0.45"
    }}));
    legLayer.appendChild(el("circle", {{
      cx: x.toFixed(1), cy: "72", r: "8.5",
      fill: col, stroke: "#FFFFFF", "stroke-width": "2.2"
    }}));
  }}

  // Phase 2 Attack Packet on Legacy Track (bright crimson threat gliding through all gaps to Pod B!)
  if (phase === 2) {{
    const au = ((t - 4.0) / 1.9) % 1.0;
    const ax = 176 + au * 862;
    legLayer.appendChild(el("line", {{
      x1: Math.max(176, ax - 40).toFixed(1), y1: "72", x2: ax.toFixed(1), y2: "72",
      stroke: "#DC2626", "stroke-width": "7", "stroke-linecap": "round", opacity: "0.55"
    }}));
    legLayer.appendChild(el("circle", {{
      cx: ax.toFixed(1), cy: "72", r: "10.5", fill: "#DC2626", stroke: "#FEE2E2", "stroke-width": "2.5",
      filter: "url(#glowRed)"
    }}));
  }}

  // --- eBPF PACKETS (high-speed smooth cyan stream with comet trails behind cards) ---
  const ebpfLayer = document.getElementById("ebpf-packets");
  ebpfLayer.innerHTML = "";
  const ebpfOffsets = [0.0, 0.14, 0.28, 0.42, 0.56, 0.70, 0.84];
  for (let i = 0; i < ebpfOffsets.length; i++) {{
    const u = ((t / 1.15) + ebpfOffsets[i]) % 1.0;
    const x = 176 + u * 862;
    ebpfLayer.appendChild(el("line", {{
      x1: Math.max(176, x - 44).toFixed(1), y1: "68", x2: x.toFixed(1), y2: "68",
      stroke: "#06B6D4", "stroke-width": "7", "stroke-linecap": "round", opacity: "0.52"
    }}));
    ebpfLayer.appendChild(el("circle", {{
      cx: x.toFixed(1), cy: "68", r: "8.5",
      fill: "#0284C7", stroke: "#FFFFFF", "stroke-width": "2.2", filter: "url(#glowCyan)"
    }}));
  }}

  // Phase 2 Attack Packet on eBPF Track (INTERCEPTED & DROPPED AT CILIUM ENTRY x=612!)
  if (phase === 2) {{
    const au = ((t - 4.0) / 1.35) % 1.0;
    if (au < 0.62) {{
      const ax = 176 + (au / 0.62) * 436; // 176 -> 612 (hits Cilium L7 shield edge!)
      ebpfLayer.appendChild(el("line", {{
        x1: Math.max(176, ax - 34).toFixed(1), y1: "68", x2: ax.toFixed(1), y2: "68",
        stroke: "#DC2626", "stroke-width": "7", "stroke-linecap": "round", opacity: "0.6"
      }}));
      ebpfLayer.appendChild(el("circle", {{
        cx: ax.toFixed(1), cy: "68", r: "10", fill: "#DC2626", stroke: "#FFFFFF", "stroke-width": "2.2"
      }}));
      dropRing.setAttribute("opacity", "0");
    }} else {{
      const burst = (au - 0.62) / 0.38;
      dropRing.setAttribute("cx", "612");
      dropRing.setAttribute("cy", "68");
      dropRing.setAttribute("r", (14 + burst * 34).toFixed(1));
      dropRing.setAttribute("opacity", (1 - burst).toFixed(2));
    }}
    dropBadge.setAttribute("opacity", "1");
  }} else {{
    dropRing.setAttribute("opacity", "0");
    dropBadge.setAttribute("opacity", "0");
  }}
}};

// Live requestAnimationFrame loop for interactive mode
let playing = {"true" if interactive else "false"};
let simT = 0;
let lastTs = null;

function tick(ts) {{
  if (lastTs !== null && playing) {{
    simT = (simT + (ts - lastTs) / 1000.0) % TOTAL_SEC;
    window.renderAt(simT);
  }}
  lastTs = ts;
  requestAnimationFrame(tick);
}}

function setPhase(sec) {{
  simT = sec;
  window.renderAt(simT);
}}
function togglePlay() {{
  playing = !playing;
  document.getElementById("play-btn").textContent = playing ? "Pause" : "Play";
}}

window.renderAt(0.0);
if (playing) requestAnimationFrame(tick);
</script>
</body>
</html>
"""


def main() -> int:
    logo_b64 = load_verified_logo_b64()
    ART_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Interactive HTML artifact (for browser/widget preview)
    html_demo = ART_DIR / "ebpf_vs_iptables_animated_demo.html"
    html_demo.write_text(build_html(logo_b64, interactive=True), encoding="utf-8")

    # 2. Clean non-interactive HTML for headless 30fps MP4 capture
    mp4_out = ART_DIR / "ebpf_vs_iptables_16x9.mp4"
    keyframes = [
        (1.6, ART_DIR / "ebpf_race_keyframe_p1.png"),
        (5.4, ART_DIR / "ebpf_race_keyframe_p2.png"),
        (9.6, ART_DIR / "ebpf_race_keyframe_p3.png"),
    ]

    fps = 30
    total_sec = 12.0
    total_frames = int(fps * total_sec)

    with tempfile.TemporaryDirectory() as tmpd:
        tmp = Path(tmpd)
        capture_html = tmp / "capture.html"
        capture_html.write_text(build_html(logo_b64, interactive=False), encoding="utf-8")
        frames_dir = tmp / "frames"
        frames_dir.mkdir()

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
            page.goto(f"file://{capture_html}")
            page.wait_for_timeout(150)

            # Capture 3 high-res Phase Keyframes for Rule 13 moderation
            for ts, kf_path in keyframes:
                page.evaluate(f"window.renderAt({ts})")
                page.screenshot(path=str(kf_path), type="png")

            # Capture all 360 frames cleanly at 30fps
            for fidx in range(total_frames):
                t = fidx / float(fps)
                page.evaluate(f"window.renderAt({t:.4f})")
                page.screenshot(path=str(frames_dir / f"frame_{fidx:04d}.png"), type="png")

            browser.close()

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [
            ffmpeg_exe, "-y",
            "-framerate", str(fps),
            "-i", str(frames_dir / "frame_%04d.png"),
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-preset", "medium",
            "-crf", "20",
            "-movflags", "+faststart",
            str(mp4_out),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    print(f"HTML_DEMO={html_demo}")
    print(f"MP4_OUT={mp4_out} ({mp4_out.stat().st_size // 1024} KB)")
    for _, kf in keyframes:
        print(f"KEYFRAME={kf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
