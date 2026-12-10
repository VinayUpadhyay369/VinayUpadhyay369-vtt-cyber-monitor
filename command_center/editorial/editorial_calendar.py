#!/usr/bin/env python3
"""7-14 Day Master Editorial Calendar, Lead-Magnet & Newsletter Engine (Feature F10).

Unites all 6 daily core publishing slots across Vinay Upadhyay Personal Profile
(Option B 4-slot cadence: 08:30, 12:30, 16:30, 20:30 AST) and Vinay's Take on
Tech Company Page (Comparator slots: 10:30, 18:00 AST), advancing:
  - 30-Day Architect-to-CTO Curriculum (Days 1-3 aligned verbatim with live Buffer; default Day 4+)
  - 30-Day Cybersecurity Leader Curriculum (exact curricula.md titles; default Day 8+)
  - Rotating 3-Pillar Daily Tech Learning (fresh non-repeating Latest-Tech topics)
  - 30-Day CCDE Master Curriculum (exact curricula.md titles + capstones; default Day 16+)
  - Company NetSec/CyberSec/InfoSec Comparators (topics_backlog.json + embedded fallback)
  - 2x/week Viral Lead-Magnet Comment-Trigger Campaigns
  - 1x/week "Vinay's Take on Tech Weekly" LinkedIn Newsletter
  - Closed-loop ``--directives state/optimization_directives.json`` ingestion

Pure Python 3.12 stdlib only — zero external dependencies, 100% standalone.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

AST_TZ = timezone(timedelta(hours=3), name="AST")
UTC_TZ = timezone.utc

PERSONAL_CHANNEL_ID = "6a244779c687a22dd469cdc4"
COMPANY_CHANNEL_ID = "6adddd022f1f5ed648c718d5"

DEFAULT_BACKLOG_PATH = Path("/home/antigravity/.gemini/skills/netsec-linkedin-comparator/references/topics_backlog.json")

_SENSITIVE_ENV_VARS = ("BUFFER_API_KEY", "BUFFER_ACCESS_TOKEN", "BUFFER_WEBHOOK_URL")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE)

# Recently sent/scheduled Company Comparator categories to deprioritize first
_RECENT_COMPARATOR_KEYWORDS: tuple[str, ...] = (
    "edr-xdr",
    "sase-sse",
    "sdwan",
    "pam-",
    "nac-",
    "siem-",
    "cnapp",
    "iam-",
    "waap",
    "email-security",
    "dlp-",
    "leaf-switches",
    "data-center-leaf",
)

# ---------------------------------------------------------------------------
# 1. 30-Day Architect-to-CTO Curriculum (08:30 AST, Personal, 1p 3D PNG)
#    Days 1-3 aligned verbatim with live Buffer scheduled posts (Dec 9-11).
# ---------------------------------------------------------------------------
ARCHITECT_TO_CTO_CURRICULUM: tuple[dict[str, Any], ...] = (
    {"day": 1, "title": "Bridging Architecture Approval to CFO Funding (3-Gate Funding Bridge, TOGAF 10)", "frameworks": ["TOGAF 10", "FinOps", "PMP"]},
    {"day": 2, "title": "Exit Architecture: Designing Multi-Vendor Optionality Before Signing (4 Lock-In Traps)", "frameworks": ["TOGAF 10", "COBIT 2019", "Vendor Governance"]},
    {"day": 3, "title": "Cloud Spend to Unit Economics (FinOps FOCUS Spec, TOGAF 10 ADM, COBIT 2019, PMI EVM)", "frameworks": ["FinOps FOCUS", "TOGAF 10 ADM", "COBIT 2019", "PMI EVM"]},
    {"day": 4, "title": "Architecture Review Board (ARB) That Accelerates Delivery Instead of Blocking It", "frameworks": ["TOGAF 10", "COBIT 2019 EDM04"]},
    {"day": 5, "title": "Risk-Adjusted 5-Year TCO Modeling for Core Network & Security Refresh Programs", "frameworks": ["PMI EVM", "FinOps", "TOGAF 10"]},
    {"day": 6, "title": "Build vs. Buy vs. Partner Decision Matrix for AI & Cybersecurity Platforms", "frameworks": ["TOGAF 10", "COBIT 2019 APO02"]},
    {"day": 7, "title": "Eliminating Shadow IT Without Killing Engineering Velocity (Federated Guardrails)", "frameworks": ["COBIT 2019", "NIST CSF 2.0 Govern"]},
    {"day": 8, "title": "AI Infrastructure CapEx vs. OpEx Guardrails: Sizing GPU Fabrics & Inference Spend", "frameworks": ["FinOps", "TOGAF 10", "PMI EVM"]},
    {"day": 9, "title": "The Executive Technical Debt Ledger: Translating Legacy Risk into Board Currency", "frameworks": ["COBIT 2019", "TOGAF 10"]},
    {"day": 10, "title": "Sovereign Cloud & Regional Compliance Architecture (Qatar PDPPL, NIA v2.1 & GCC Mandates)", "frameworks": ["TOGAF 10", "Qatar PDPPL", "COBIT 2019"]},
    {"day": 11, "title": "Engineering Vendor SLAs with Enforceable Penalties, Telemetry Proofs & Step-In Rights", "frameworks": ["COBIT 2019 APO10", "PMP Procurement"]},
    {"day": 12, "title": "Board-Level Resilience Metrics: Moving Beyond Uptime to RTO, RPO & Revenue-at-Risk", "frameworks": ["COBIT 2019 DSS04", "ISO 22301"]},
    {"day": 13, "title": "Enterprise Portfolio Prioritization: Scoring 20 Competing Initiatives Under Fixed CapEx", "frameworks": ["PMI Portfolio", "COBIT 2019 APO05"]},
    {"day": 14, "title": "Zero-Downtime Core Cutover Governance: Go/No-Go Gates, Blast Radius & Executive Sign-Off", "frameworks": ["PMP Risk", "TOGAF 10 Migration"]},
    {"day": 15, "title": "M&A Technology & Cyber Due Diligence: The 14-Day Architecture Integration Blueprint", "frameworks": ["TOGAF 10", "COBIT 2019", "NIST CSF 2.0"]},
    {"day": 16, "title": "Platform Engineering ROI: Proving Golden-Path Productivity Gains to the CFO", "frameworks": ["FinOps", "PMI EVM", "DORA"]},
    {"day": 17, "title": "Framing Cybersecurity as Enterprise Risk: Presenting FAIR Loss Exceedance to the Board", "frameworks": ["FAIR", "COBIT 2019 EDM03", "NIST CSF 2.0"]},
    {"day": 18, "title": "Executive Incident Command: The CTO's First 4 Hours During a Tier-1 Outage or Breach", "frameworks": ["NIST SP 800-61 Rev. 3", "COBIT 2019 DSS02"]},
    {"day": 19, "title": "Writing a 3-Year Enterprise Technology Strategy That Fits on Two Board Slides", "frameworks": ["TOGAF 10", "COBIT 2019 APO02"]},
    {"day": 20, "title": "Engineering Org Topology at Scale: Aligning Network, Cloud, SecOps & Platform Teams", "frameworks": ["Team Topologies", "COBIT 2019 APO07"]},
    {"day": 21, "title": "Strategic Sourcing & RFP Technical Scoring Without Vendor-Written Bias", "frameworks": ["PMP Procurement", "TOGAF 10"]},
    {"day": 22, "title": "FinOps for Enterprise AI: Showback, Token Unit Costs & Model Routing Governance", "frameworks": ["FinOps FOCUS", "COBIT 2019"]},
    {"day": 23, "title": "Enterprise Data Governance & Zero-Trust Data Mesh Across Regulated Business Units", "frameworks": ["TOGAF 10 Data", "COBIT 2019 APO14"]},
    {"day": 24, "title": "Budgeting the Multi-Year Post-Quantum Cryptography (PQC) Migration Roadmap", "frameworks": ["NIST FIPS 203/204/205", "PMI EVM"]},
    {"day": 25, "title": "Running High-Signal Quarterly Architecture Health Reviews with VP Engineering & CISO", "frameworks": ["COBIT 2019 MEA01", "TOGAF 10"]},
    {"day": 26, "title": "OT/IT Convergence Governance: Bridging Industrial Safety with Enterprise Zero Trust", "frameworks": ["IEC 62443", "NIST SP 800-82", "TOGAF 10"]},
    {"day": 27, "title": "Managing Third-Party & Cloud Concentration Risk Under Modern Regulatory Scrutiny", "frameworks": ["DORA", "NIST SP 800-161", "COBIT 2019"]},
    {"day": 28, "title": "Boardroom Architecture Storytelling: Converting Diagrams into Capital Allocation Decisions", "frameworks": ["Executive Communication", "TOGAF 10"]},
    {"day": 29, "title": "The First 100 Days as CTO: Diagnostic Audit, Quick Wins & Operating Cadence Blueprint", "frameworks": ["COBIT 2019", "PMP", "TOGAF 10"]},
    {"day": 30, "title": "The Architect-to-CTO Operating System: Unifying Strategy, Governance, Finance & Delivery", "frameworks": ["TOGAF 10", "COBIT 2019", "PMI EVM", "FinOps"]},
)

# ---------------------------------------------------------------------------
# 2. 30-Day Cybersecurity Leader Master Curriculum (12:30 AST, Personal, 12p PDF)
#    Exact titles & standards from vtt-personal-ccde-cyber-decks/references/curricula.md
# ---------------------------------------------------------------------------
CYBERSECURITY_CURRICULUM: tuple[dict[str, Any], ...] = (
    {"day": 1, "domain": "Map", "title": "The Cyber Leader's Operating Map (8 Domains x NIST CSF 2.0)", "standards": ["NIST CSF 2.0"]},
    {"day": 2, "domain": "Map", "title": "NIST CSF 2.0 'Govern'", "standards": ["NIST CSF 2.0"]},
    {"day": 3, "domain": "Dom A", "title": "Anatomy of a Modern SOC", "standards": ["NIST CSF 2.0"]},
    {"day": 4, "domain": "Dom A", "title": "SOC KPIs That Matter (MTTD, MTTA, MTTC, MTTR + Formulas)", "standards": ["SOC Metrics"]},
    {"day": 5, "domain": "Dom A", "title": "Detection Engineering (Use Cases, Correlation & Detection-as-Code)", "standards": ["Detection-as-Code", "MITRE ATT&CK"]},
    {"day": 6, "domain": "Dom A", "title": "Threat Hunting: The Hypothesis-Driven Loop", "standards": ["MITRE ATT&CK", "NIST CSF 2.0 Detect"]},
    {"day": 7, "domain": "Dom A", "title": "Threat Intelligence That Drives Decisions: PIRs, STIX/TAXII & TLP 2.0", "standards": ["NIST SP 800-150", "FIRST TLP 2.0", "OASIS STIX/TAXII 2.1"]},
    {"day": 8, "domain": "Dom A", "title": "Governing an MSSP/MDR: Contracting on Outcomes, Not Alerts", "standards": ["FIRST CSIRT Services Framework v2.1", "NIST SP 800-161 Rev. 1"]},
    {"day": 9, "domain": "IR", "title": "Incident Response After NIST SP 800-61 Rev. 3", "standards": ["NIST SP 800-61 Rev. 3"]},
    {"day": 10, "domain": "IR", "title": "Ransomware: The Six Decisions a Security Leader Owns", "standards": ["CISA #StopRansomware Guide"]},
    {"day": 11, "domain": "IR", "title": "Digital Forensics & Chain of Custody: Evidence That Stands Up", "standards": ["NIST SP 800-86", "ISO/IEC 27037:2012"]},
    {"day": 12, "domain": "Dom B", "title": "Red Team vs Penetration Test vs Vulnerability Scan", "standards": ["NIST SP 800-115"]},
    {"day": 13, "domain": "Dom B", "title": "Building a Risk-Based Annual Penetration Testing Programme", "standards": ["NIST SP 800-115", "OWASP WSTG"]},
    {"day": 14, "domain": "Dom B", "title": "Threat-Led Red Teaming: Lessons from TIBER-EU", "standards": ["TIBER-EU Framework, ECB"]},
    {"day": 15, "domain": "Dom C", "title": "Purple Teaming with MITRE ATT&CK: Closing Detection Gaps", "standards": ["MITRE ATT&CK", "CISA Mapping Best Practices"]},
    {"day": 16, "domain": "Dom C", "title": "Continuous Security Control Validation & Breach and Attack Simulation", "standards": ["MITRE ATT&CK", "NIST CSF 2.0 ID.IM"]},
    {"day": 17, "domain": "Dom D", "title": "Zero Trust Explained Through NIST SP 800-207", "standards": ["NIST SP 800-207", "NIST SP 1800-35"]},
    {"day": 18, "domain": "Dom D", "title": "CISA Zero Trust Maturity Model v2.0: Five Pillars, Four Stages", "standards": ["CISA ZTMM v2.0"]},
    {"day": 19, "domain": "Dom D", "title": "Network Segmentation & Micro-Segmentation: Designing for Blast Radius", "standards": ["NIST SP 800-207", "NIST SP 800-215", "ISO/IEC 27002:2022 8.22"]},
    {"day": 20, "domain": "Dom D", "title": "Identity Is the Perimeter: IAM, PAM & NIST SP 800-63-4", "standards": ["NIST SP 800-63-4"]},
    {"day": 21, "domain": "Dom D", "title": "Encryption & Post-Quantum Readiness: FIPS 203, 204 & 205", "standards": ["NIST FIPS 203/204/205", "NIST SP 800-57 Pt 1 Rev. 5"]},
    {"day": 22, "domain": "Dom D", "title": "Security by Design: SSDF, OWASP Top 10:2025 & ASVS", "standards": ["NIST SP 800-218 SSDF v1.1", "OWASP Top 10:2025"]},
    {"day": 23, "domain": "Dom E", "title": "Prioritising Vulnerabilities: CVSS v4.0 + EPSS + CISA KEV + SSVC", "standards": ["FIRST CVSS v4.0", "FIRST EPSS", "CISA KEV"]},
    {"day": 24, "domain": "Dom E", "title": "Remediation SLAs & Continuous Threat Exposure Management", "standards": ["NIST SP 800-40 Rev. 4", "CISA BOD 22-01 / 23-01"]},
    {"day": 25, "domain": "Dom F", "title": "OWASP Top 10 for LLM Applications 2025: Prompt Injection to Unbounded Consumption", "standards": ["OWASP LLM Top 10 2025"]},
    {"day": 26, "domain": "Dom F", "title": "Agentic AI Risks: OWASP Agentic Top 10 (2026) & MITRE ATLAS", "standards": ["OWASP Agentic Top 10 2026", "MITRE ATLAS"]},
    {"day": 27, "domain": "Dom F", "title": "AI Governance Stack: NIST AI RMF, AI 600-1, ISO/IEC 42001 & Qatar NCSA AI Guidelines", "standards": ["NIST AI RMF 1.0", "AI 600-1", "ISO/IEC 42001:2023"]},
    {"day": 28, "domain": "Dom G", "title": "The Qatar Compliance Stack: ISO/IEC 27001:2022, NIA Standard v2.1 & PDPPL", "standards": ["ISO/IEC 27001:2022", "Qatar NIA v2.1", "PDPPL"]},
    {"day": 29, "domain": "Dom G", "title": "Third-Party & Supply Chain Cyber Risk: From Questionnaires to Evidence", "standards": ["NIST SP 800-161 Rev. 1", "NIST CSF 2.0 GV.SC"]},
    {"day": 30, "domain": "Dom H", "title": "The Head of Security's 2027 Roadmap: Strategy, Budget, Team & KPIs", "standards": ["NIST CSF 2.0", "NICE Framework", "NIST SP 800-55 Vol. 1"]},
)

# ---------------------------------------------------------------------------
# 3. 30-Day CCDE Master Curriculum (20:30 AST, Personal, 12p PDF)
#    Days 10-28 aligned with curricula.md + Days 29-30 Capstone synthesis.
# ---------------------------------------------------------------------------
CCDE_CURRICULUM: tuple[dict[str, Any], ...] = (
    {"day": 1, "module": "Mod 1", "title": "Business-Driven Network Design Fundamentals"},
    {"day": 2, "module": "Mod 1", "title": "Layer 2 vs. Layer 3 Boundary & Failure Domain Control"},
    {"day": 3, "module": "Mod 1", "title": "IGP Scaling & Area Hierarchy Design (OSPF & IS-IS)"},
    {"day": 4, "module": "Mod 1", "title": "BGP Control Plane Architecture & Route Reflection"},
    {"day": 5, "module": "Mod 1", "title": "MPLS L3VPN & Segment Routing Transport Architecture"},
    {"day": 6, "module": "Mod 2", "title": "WAN Edge Convergence: SD-WAN, DIA & Underlay Selection"},
    {"day": 7, "module": "Mod 2", "title": "Data Center Interconnect (DCI) & Active-Active Mobility"},
    {"day": 8, "module": "Mod 2", "title": "Multicast Enterprise & Financial Distribution Design"},
    {"day": 9, "module": "Mod 2", "title": "Automation-First Network Architecture & Source of Truth"},
    {"day": 10, "module": "Mod 2", "title": "Visibility, Observability & Assurance"},
    {"day": 11, "module": "Mod 2", "title": "Fabric & Campus Architecture (SD-Access, VXLAN & BGP EVPN)"},
    {"day": 12, "module": "Mod 2", "title": "Hierarchical Modular Design (Core, Aggregation & Access)"},
    {"day": 13, "module": "Mod 3", "title": "Multi-Constraint Balancing — Resolving technical, operational & budget conflicts"},
    {"day": 14, "module": "Mod 3", "title": "Resiliency & Blast Radius — Fault domains, dual-homing & HA protocols"},
    {"day": 15, "module": "Mod 3", "title": "Transformation & Migration — Greenfield vs. Brownfield cutover & risk mitigation"},
    {"day": 16, "module": "Mod 3", "title": "AI Network Use Cases — Architecting networks for LLMs & distributed training"},
    {"day": 17, "module": "Mod 3", "title": "Lossless AI Fabrics — RoCEv2, PFC, ECN & Ultra Ethernet congestion management"},
    {"day": 18, "module": "Mod 3", "title": "Dual-Stack Infrastructure — IPv4 & IPv6 coexistence across enterprise designs"},
    {"day": 19, "module": "Mod 4", "title": "Application Service Placement — Voice, video, backups & DC storage replication"},
    {"day": 20, "module": "Mod 4", "title": "Hybrid Cloud Connectivity — Direct Connect, Cloud OnRamp & multi-cloud WAN"},
    {"day": 21, "module": "Mod 4", "title": "Regulatory Data Governance — Compliance, locale enforcement & data sovereignty"},
    {"day": 22, "module": "Mod 4", "title": "Zero-Trust & Micro-Segmentation — Perimeterless defense & network segmentation"},
    {"day": 23, "module": "Mod 4", "title": "Network Access Control (NAC) — 802.1X, identity services & policy enforcement"},
    {"day": 24, "module": "Mod 4", "title": "Securing AI Infrastructure — Protecting proprietary IP, training data & LLM pipelines"},
    {"day": 25, "module": "Mod 4", "title": "Scenario-Based Analysis — Evaluating complex exhibits, trade-offs & shifting constraints"},
    {"day": 26, "module": "Mod 4", "title": "Architectural Justification — Defending design choices & CCDE practical exam mindset"},
    {"day": 27, "module": "Mod 2 Opt", "title": "Model-Driven Telemetry — APIs, YANG, NETCONF/RESTCONF & gNMI"},
    {"day": 28, "module": "Mod 2 Opt", "title": "User & Application Experience — SLA Enforcement, QoS Design & Latency Optimization"},
    {"day": 29, "module": "Capstone", "title": "CCDE Practical Mock Scenario Lab — End-to-End Multi-Domain Design Synthesis"},
    {"day": 30, "module": "Capstone", "title": "CCDE v3.1 Exam Readiness — Executive Defense Playbook & Final Checklist"},
)

# ---------------------------------------------------------------------------
# 4. Daily Tech Learning Rotating 3-Pillar Fresh Topics (16:30 AST, Personal, PNG)
#    Strictly avoids recently scheduled: UEC 1.1, MCP/OAuth 2.1, Wi-Fi 7 MLO,
#    SPIFFE/SPIRE, and PQC HNDL.
# ---------------------------------------------------------------------------
DAILY_TECH_LEARNING_TOPICS: tuple[dict[str, str], ...] = (
    # Cycle 1
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "ai-gateway-guardrails-enterprise", "title": "Enterprise AI Gateways Explained: Enforcing Token Quotas, PII Redaction & Prompt Firewalls"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "ztna-2-continuous-trust-verification", "title": "ZTNA 2.0 Explained: Why Continuous Trust Verification Replaces Legacy VPN Tunnels"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "ebpf-cilium-cloud-native-dataplane", "title": "eBPF & Cilium Explained: Kernel-Level Observability & Zero-Sidecar Service Mesh"},
    # Cycle 2
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "packet-spraying-800g-ai-fabrics", "title": "800G AI Cluster Networking Explained: Packet Spraying vs. ECMP Flow Hashing"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "encrypted-tls13-inspection-sse", "title": "TLS 1.3 & QUIC Encrypted Inspection Explained: Balancing Privacy with Threat Visibility"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "kubernetes-gateway-api-ingress-evolution", "title": "Kubernetes Gateway API Explained: Role-Oriented Multi-Cluster Traffic Routing"},
    # Cycle 3
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "agentic-ai-tool-sandboxing-least-privilege", "title": "Agentic AI Tool Sandboxing Explained: Isolating Autonomous Code & API Execution"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "non-human-identity-nhi-governance", "title": "Non-Human Identity (NHI) Governance Explained: Rotating Secrets & Machine Credentials at Scale"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "srv6-segment-routing-ipv6-wan", "title": "SRv6 (Segment Routing over IPv6) Explained: Simplifying Cloud-Scale Transport Fabrics"},
    # Cycle 4
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "rag-pipeline-security-vector-rbac", "title": "Securing Enterprise RAG Pipelines Explained: Document-Level RBAC & Vector Poisoning Defense"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "ot-ics-purdue-zero-trust-conduits", "title": "OT/ICS Zero Trust Explained: Modernizing the Purdue Model with Identity-Aware Conduits"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "gnmi-openconfig-streaming-telemetry", "title": "gNMI & OpenConfig Explained: Replacing Legacy SNMP Polling with Sub-Second Telemetry"},
    # Cycle 5
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "nvlink-vs-ethernet-scale-up-ai", "title": "Scale-Up vs. Scale-Out AI Fabrics Explained: NVLink Domains, CXL & Ethernet Interconnects"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "caep-shared-signals-session-revocation", "title": "CAEP & Shared Signals Framework Explained: Real-Time Cross-SaaS Session Revocation"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "evpn-vxlan-multi-site-fabric", "title": "BGP EVPN-VXLAN Multi-Site Explained: Scaling Active-Active Enterprise Data Centers"},
    # Cycle 6
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "shadow-ai-discovery-dlp-controls", "title": "Shadow AI Discovery & Governance Explained: Controlling Unsanctioned SaaS & LLM Leakage"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "microsegmentation-agentless-vs-host", "title": "Enterprise Microsegmentation Explained: Host-Agent vs. Network-Enforced Policy Trade-Offs"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "private-5g-wifi7-campus-convergence", "title": "Private 5G & Wi-Fi 7 Convergence Explained: Deterministic Wireless for Smart Campuses"},
    # Cycle 7
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "confidential-computing-gpu-tees", "title": "Confidential AI Computing Explained: Hardware TEEs Protecting Model Weights & Prompts"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "passkeys-fido2-phishing-resistant-mfa", "title": "FIDO2 & Enterprise Passkeys Explained: Eliminating AitM Phishing Across Hybrid Workforce"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "multi-cloud-transit-aws-azure-gcp", "title": "Multi-Cloud Transit Architecture Explained: Direct Connect, ExpressRoute & Cloud Routers"},
    # Cycle 8
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "llm-red-teaming-mitre-atlas", "title": "Automated LLM Red Teaming Explained: Operationalizing MITRE ATLAS Before Production"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "dns-security-protective-dns-rpz", "title": "Protective DNS & Encrypted DoH/DoT Explained: Stopping C2 Beacons Before First Packet"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "digital-twin-network-prechange-validation", "title": "Network Digital Twins Explained: Automated Pre-Change Validation with Batfish & Forward"},
    # Cycle 9
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "ai-soc-copilot-triage-architecture", "title": "AI-Assisted SOC Triage Explained: Grounding Investigation Agents in Verified Telemetry"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "sbom-vex-software-supply-chain", "title": "SBOM & VEX Explained: Turning Software Bill of Materials into Actionable Patch Priority"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "bgp-rpki-rov-internet-routing-security", "title": "BGP RPKI & Route Origin Validation Explained: Preventing Enterprise Prefix Hijacks"},
    # Cycle 10
    {"sub_pillar": "AI Networking, AI Infrastructure & Agentic AI Security", "slug": "inference-routing-kv-cache-networking", "title": "Disaggregated AI Inference Networking Explained: KV-Cache Transfer & Prefill/Decode Fabrics"},
    {"sub_pillar": "Zero Trust, SASE/SSE & Modern Network Security", "slug": "browser-isolation-enterprise-browsers", "title": "Enterprise Browsers & RBI Explained: Securing BYOD & Third-Party Contractor Access"},
    {"sub_pillar": "Enterprise Networking, Wireless & Cloud/IAM", "slug": "macsec-ipsec-line-rate-dci-encryption", "title": "Line-Rate MACsec vs. IPsec Explained: Zero-Latency Layer 2/Layer 3 DCI Encryption"},
)

# ---------------------------------------------------------------------------
# 5. Embedded Fallback Comparator Catalog (30 distinct fresh topics)
# ---------------------------------------------------------------------------
EMBEDDED_COMPARATOR_BACKLOG: tuple[dict[str, Any], ...] = (
    {"day": 1, "domain": "Network", "slug": "48-port-enterprise-switches-cisco-juniper-huawei", "title": "48-Port Enterprise PoE Access Switches: Cisco Catalyst 9300 vs. HPE Juniper EX4400 vs. Huawei CloudEngine S5735-S-V2"},
    {"day": 2, "domain": "Network Security", "slug": "ngfw-palo-alto-fortinet-checkpoint", "title": "Enterprise Next-Gen Firewalls (NGFW): Palo Alto Networks PA-1400 vs. Fortinet FortiGate 200G vs. Check Point Quantum 6600"},
    {"day": 3, "domain": "Cybersecurity", "slug": "ndr-darktrace-vectra-extrahop", "title": "Network Detection & Response (NDR): Darktrace NETWORK vs. Vectra AI vs. ExtraHop Reveal(x)"},
    {"day": 4, "domain": "Network", "slug": "wifi7-enterprise-aps-cisco-aruba-juniper", "title": "Enterprise Wi-Fi 7 Access Points: Cisco CW9178I vs. HPE Aruba AP-735 vs. Juniper Mist AP47"},
    {"day": 5, "domain": "Cybersecurity", "slug": "soar-cortex-xsoar-splunk-soar-tines", "title": "Security Orchestration & Automation (SOAR): Palo Alto Cortex XSOAR vs. Splunk SOAR vs. Tines"},
    {"day": 6, "domain": "Network Security", "slug": "microsegmentation-illumio-akamai-guardicore-cisco", "title": "Zero-Trust Microsegmentation: Illumio Core vs. Akamai Guardicore vs. Cisco Secure Workload"},
    {"day": 7, "domain": "Network", "slug": "ai-dc-spine-arista-nvidia-cisco", "title": "800G AI Data Center Spine Switches: Arista 7800R4 vs. NVIDIA Spectrum-X vs. Cisco 8000 Series"},
    {"day": 8, "domain": "Information Security", "slug": "dspm-cyera-varonis-bigid", "title": "Data Security Posture Management (DSPM): Cyera vs. Varonis vs. BigID"},
    {"day": 9, "domain": "Network Security", "slug": "ddos-protection-cloudflare-akamai-radware", "title": "Enterprise DDoS Mitigation: Cloudflare Magic Transit vs. Akamai Prolexic vs. Radware DefensePro"},
    {"day": 10, "domain": "Cybersecurity", "slug": "ctem-exposure-tenable-qualys-rapid7", "title": "Exposure Management & VM (CTEM): Tenable One vs. Qualys Enterprise TruRisk vs. Rapid7 InsightVM"},
    {"day": 11, "domain": "Network", "slug": "campus-core-switches-cisco-arista-aruba", "title": "Enterprise Campus Core Switches: Cisco Catalyst 9600 vs. Arista 750X vs. HPE Aruba CX 8360"},
    {"day": 12, "domain": "Cybersecurity", "slug": "ot-ics-security-claroty-nozomi-dragos", "title": "OT & ICS Security Platforms: Claroty xDome vs. Nozomi Networks Vantage vs. Dragos Platform"},
    {"day": 13, "domain": "Information Security", "slug": "itdr-crowdstrike-silverfort-semperis", "title": "Identity Threat Detection & Response (ITDR): CrowdStrike Falcon Identity vs. Silverfort vs. Semperis"},
    {"day": 14, "domain": "Network Security", "slug": "dns-security-infoblox-cisco-umbrella-cloudflare", "title": "Protective DNS Security: Infoblox Threat Defense vs. Cisco Umbrella vs. Cloudflare Gateway"},
    {"day": 15, "domain": "Cybersecurity", "slug": "asm-easm-cortex-xpanse-cycognito-bitsight", "title": "External Attack Surface Management (EASM): Palo Alto Cortex Xpanse vs. CyCognito vs. BitSight"},
    {"day": 16, "domain": "Network", "slug": "network-observability-thousandeyes-kentik-catchpoint", "title": "Network Observability & DEM: Cisco ThousandEyes vs. Kentik vs. Catchpoint"},
    {"day": 17, "domain": "Information Security", "slug": "secrets-management-hashicorp-cyberark-aws", "title": "Enterprise Secrets Management: HashiCorp Vault Enterprise vs. CyberArk Conjur vs. AWS Secrets Manager"},
    {"day": 18, "domain": "Cybersecurity", "slug": "bas-control-validation-picus-cymulate-safebreach", "title": "Breach & Attack Simulation (BAS): Picus Security vs. Cymulate vs. SafeBreach"},
    {"day": 19, "domain": "Network Security", "slug": "api-security-salt-noname-wallarm", "title": "Enterprise API Security: Salt Security vs. Akamai API Security (Noname) vs. Wallarm"},
    {"day": 20, "domain": "Network", "slug": "adc-load-balancers-f5-citrix-a10", "title": "Application Delivery Controllers (ADC): F5 BIG-IP Next vs. NetScaler ADC vs. A10 Thunder ADC"},
    {"day": 21, "domain": "Cybersecurity", "slug": "threat-intel-platforms-recorded-future-mandiant-crowdstrike", "title": "Threat Intelligence Platforms (TIP): Recorded Future vs. Google Mandiant Advantage vs. CrowdStrike Falcon Intel"},
    {"day": 22, "domain": "Information Security", "slug": "enterprise-browsers-island-talon-chrome-enterprise", "title": "Enterprise Secure Browsers: Island Enterprise Browser vs. Palo Alto Prisma Access Browser vs. Chrome Enterprise Premium"},
    {"day": 23, "domain": "Network", "slug": "ddi-ipam-infoblox-bluecat-efficientip", "title": "Enterprise DDI (DNS/DHCP/IPAM): Infoblox NIOS-X vs. BlueCat Integrity vs. EfficientIP SOLIDserver"},
    {"day": 24, "domain": "Cybersecurity", "slug": "aspm-appsec-snyk-checkmarx-wiz-code", "title": "Application Security Posture (ASPM): Snyk AppRisk vs. Checkmarx One vs. Wiz Code"},
    {"day": 25, "domain": "Network Security", "slug": "firewall-policy-mgmt-tufin-algosec-firemon", "title": "Firewall Policy Orchestration: Tufin Orchestration Suite vs. AlgoSec ASMS vs. FireMon Security Manager"},
    {"day": 26, "domain": "Network", "slug": "dci-optical-transport-ciena-cisco-nokia", "title": "400G/800G Data Center Interconnect (DCI): Ciena Waveserver 5 vs. Cisco NCS 1014 vs. Nokia 1830 GX"},
    {"day": 27, "domain": "Information Security", "slug": "grc-compliance-servicenow-archer-onetrust", "title": "Enterprise Cyber GRC Platforms: ServiceNow IRM vs. Archer IRM vs. OneTrust"},
    {"day": 28, "domain": "Cybersecurity", "slug": "ai-security-posture-lakera-hiddenlayer-calypsoai", "title": "Enterprise AI & LLM Security Platforms: Lakera Guard vs. HiddenLayer vs. F5 CalypsoAI"},
    {"day": 29, "domain": "Network", "slug": "network-automation-ansible-netbox-itential", "title": "Network Automation Platforms: Red Hat Ansible AAP vs. Itential Automation Platform vs. Gluware"},
    {"day": 30, "domain": "Cybersecurity", "slug": "mdr-services-crowdstrike-expel-red-canary", "title": "Managed Detection & Response (MDR): CrowdStrike Falcon Complete vs. Expel MDR vs. Red Canary"},
)

LEAD_MAGNET_LIBRARY: tuple[dict[str, str], ...] = (
    {
        "trigger_keyword": "BLUEPRINT",
        "asset_offer": "12-Slide Executive Blueprint PDF + Board-Ready Checklist",
        "cta_template": "Comment BLUEPRINT below and connect with me to receive the full downloadable checklist and KPI template.",
    },
    {
        "trigger_keyword": "ARCHITECT",
        "asset_offer": "CCDE & Zero-Trust Architecture Decision Matrix Pack",
        "cta_template": "Comment ARCHITECT below to receive the editable design trade-off matrix and reference topology.",
    },
    {
        "trigger_keyword": "CISO",
        "asset_offer": "2027 CISO Governance & NIST CSF 2.0 Scorecard Kit",
        "cta_template": "Comment CISO below and I will share the complete NIST CSF 2.0 & SOC KPI executive scorecard.",
    },
    {
        "trigger_keyword": "FINOPS",
        "asset_offer": "Architect-to-CTO 3-Gate CFO Funding & Unit Economics Sheet",
        "cta_template": "Comment FINOPS below to get the CFO Funding Bridge & Cloud Unit Economics decision template.",
    },
)

NEWSLETTER_THEMES: tuple[dict[str, Any], ...] = (
    {
        "theme": "Architect-to-CTO Boardroom Governance & Modern SOC Resilience",
        "lead_hook": "Why 68% of enterprise architecture proposals stall at CFO review — and the 3-gate framework that unlocks funding.",
        "included_pillars": ["architect_to_cto", "cybersecurity_knowledge", "ccde_architecture", "netsec_comparator"],
    },
    {
        "theme": "AI Infrastructure Fabrics, Agentic Security & Zero-Trust Blueprints",
        "lead_hook": "From 800G lossless RoCEv2 fabrics to OWASP Agentic AI risks: the practitioner digest for Principal Architects & CISOs.",
        "included_pillars": ["ccde_architecture", "daily_tech_learning", "cybersecurity_knowledge", "netsec_comparator"],
    },
    {
        "theme": "Zero-Trust Segmentation, Identity Perimeters & Vendor Optionality",
        "lead_hook": "How enterprise leaders eliminate vendor lock-in while accelerating NIST SP 800-207 Zero Trust maturity.",
        "included_pillars": ["architect_to_cto", "cybersecurity_knowledge", "daily_tech_learning", "netsec_comparator"],
    },
    {
        "theme": "Post-Quantum Readiness, Sovereign Compliance & 2027 Security Roadmaps",
        "lead_hook": "Translating NIST FIPS 203/204/205 and regional compliance mandates into a funded multi-year execution roadmap.",
        "included_pillars": ["cybersecurity_knowledge", "architect_to_cto", "ccde_architecture", "netsec_comparator"],
    },
)


def sanitize_secret_text(text: str) -> str:
    result = str(text)
    for var in _SENSITIVE_ENV_VARS:
        val = os.environ.get(var, "")
        if val and len(val) >= 4:
            result = result.replace(val, "[REDACTED]")
    return _BEARER_RE.sub(r"\1[REDACTED]", result)


def format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC_TZ).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_ast_iso(dt: datetime) -> str:
    return dt.astimezone(AST_TZ).replace(microsecond=0).isoformat()


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        raw = f"{raw}T00:00:00+00:00"
    elif raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC_TZ)
    return dt.astimezone(UTC_TZ)


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


_STRICT_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_strict_date(value: str, label: str = "--start-date") -> date:
    """Strictly parse YYYY-MM-DD dates (rejecting compact 20261212 or ISO week 2026-W50-1)."""
    cleaned = value.strip() if isinstance(value, str) else ""
    if not _STRICT_ISO_DATE_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid {label} (expected YYYY-MM-DD): {value!r}")
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid {label} (expected YYYY-MM-DD): {value!r}") from exc


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return cleaned[:72] or "topic"


def _slug_with_suffix(base_slug: str, suffix: str, *, slugify_base: bool = True) -> str:
    """Append rollover suffix AFTER truncation so cycle/refresh markers can never be sliced off."""
    base = _slugify(base_slug) if slugify_base else str(base_slug).strip()
    if not base:
        base = "topic"
    if not suffix:
        return base
    max_base = max(1, 72 - len(suffix))
    return f"{base[:max_base].rstrip('-')}{suffix}"


def _extract_directive_str_list(directives: dict[str, Any], field: str) -> list[str]:
    """Validate optional directive string-list field: None or list of non-blank strings."""
    val = directives.get(field)
    if val is None:
        return []
    if not isinstance(val, list):
        raise ValueError(
            f"Invalid directives field '{field}': expected list, got {type(val).__name__}"
        )
    cleaned_items: list[str] = []
    for idx, item in enumerate(val):
        if not isinstance(item, str):
            raise ValueError(
                f"Invalid directives field '{field}[{idx}]': expected string, got {type(item).__name__}"
            )
        stripped = item.strip()
        if not stripped:
            raise ValueError(
                f"Invalid directives field '{field}[{idx}]': expected non-empty string"
            )
        cleaned_items.append(stripped)
    return cleaned_items


def _extract_directive_dict_list(directives: dict[str, Any], field: str) -> list[dict[str, Any]]:
    """Validate optional directive object-list field: None or list of JSON objects."""
    val = directives.get(field)
    if val is None:
        return []
    if not isinstance(val, list):
        raise ValueError(
            f"Invalid directives field '{field}': expected list, got {type(val).__name__}"
        )
    cleaned_items: list[dict[str, Any]] = []
    for idx, item in enumerate(val):
        if not isinstance(item, dict):
            raise ValueError(
                f"Invalid directives field '{field}[{idx}]': expected object, got {type(item).__name__}"
            )
        cleaned_items.append(item)
    return cleaned_items


def _normalize_comparator_slug(item: dict[str, Any]) -> str:
    """Return a normalized non-empty slug for a comparator entry before deduplication."""
    raw_slug = item.get("slug")
    if isinstance(raw_slug, str):
        stripped = raw_slug.strip()
        if stripped:
            normalized = re.sub(r"[^a-z0-9]+", "-", stripped.lower()).strip("-")
            if normalized:
                return normalized[:72]
    return _slugify(str(item["title"]))


def _is_recent_comparator(item: dict[str, Any]) -> bool:
    slug = str(item.get("slug") or "").lower()
    title = str(item.get("title") or "").lower()
    combined = f"{slug} {title}"
    return any(kw in combined for kw in _RECENT_COMPARATOR_KEYWORDS)


def _load_comparator_backlog(backlog_path: Path | None) -> tuple[list[dict[str, Any]], str]:
    """Load comparator backlog from disk if available, deprioritizing recently sent/scheduled items."""
    candidate = backlog_path or DEFAULT_BACKLOG_PATH
    loaded_items: list[dict[str, Any]] = []
    source = "embedded_fallback"

    if candidate.is_file():
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(raw, list) and raw:
                loaded_items = [
                    item
                    for item in raw
                    if isinstance(item, dict)
                    and isinstance(item.get("title"), str)
                    and bool(item["title"].strip())
                ]
                if loaded_items:
                    source = str(candidate)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            loaded_items = []

    if not loaded_items:
        loaded_items = [dict(item) for item in EMBEDDED_COMPARATOR_BACKLOG]

    fresh = [item for item in loaded_items if not _is_recent_comparator(item)]
    deferred = [item for item in loaded_items if _is_recent_comparator(item)]
    ordered = fresh + deferred

    # Normalize title & slug BEFORE deduplication while preserving order
    seen: set[str] = set()
    unique_items: list[dict[str, Any]] = []
    for item in ordered:
        clean_item = dict(item)
        clean_item["title"] = clean_item["title"].strip()
        norm_slug = _normalize_comparator_slug(clean_item)
        clean_item["slug"] = norm_slug
        if norm_slug not in seen:
            seen.add(norm_slug)
            unique_items.append(clean_item)

    return unique_items, source


def _load_directives(directives_path: Path | None) -> dict[str, Any] | None:
    if directives_path is None:
        return None
    if not directives_path.is_file():
        raise ValueError(f"Optimization directives file not found: {directives_path}")
    try:
        raw = json.loads(directives_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupt optimization directives JSON {directives_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid optimization directives {directives_path}: root must be a JSON object")
    return raw


def _due_at_ast_iso(target_date: date, slot_hhmm: str) -> str:
    hh, mm = (int(part) for part in slot_hhmm.split(":", 1))
    dt_ast = datetime(target_date.year, target_date.month, target_date.day, hh, mm, 0, tzinfo=AST_TZ)
    return dt_ast.isoformat()


def _due_at_utc_iso(target_date: date, slot_hhmm: str) -> str:
    hh, mm = (int(part) for part in slot_hhmm.split(":", 1))
    dt_ast = datetime(target_date.year, target_date.month, target_date.day, hh, mm, 0, tzinfo=AST_TZ)
    return format_utc_iso(dt_ast)


def generate_editorial_calendar(
    *,
    days: int = 7,
    out_path: Path,
    start_date_str: str | None = None,
    directives_path: Path | None = None,
    cto_start_day: int = 4,
    cyber_start_day: int = 8,
    ccde_start_day: int = 16,
    backlog_path: Path | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Generate a deterministic 1-60 day Master Editorial Calendar and write atomically."""
    if days < 1 or days > 60:
        raise ValueError(f"--days must be between 1 and 60, got {days}")
    if cto_start_day < 1 or cyber_start_day < 1 or ccde_start_day < 1:
        raise ValueError("Curriculum start days (--cto-start-day, --cyber-start-day, --ccde-start-day) must be >= 1")

    now = now_utc.astimezone(UTC_TZ) if now_utc is not None else datetime.now(UTC_TZ)
    if start_date_str is not None:
        start_d = _parse_strict_date(start_date_str, "--start-date")
    else:
        start_d = now.astimezone(AST_TZ).date() + timedelta(days=1)

    end_d = start_d + timedelta(days=days - 1)
    directives = _load_directives(directives_path)
    comparators, backlog_source = _load_comparator_backlog(backlog_path)

    if directives is not None:
        top_hooks = _extract_directive_str_list(directives, "top_hooks")
        top_formats = _extract_directive_str_list(directives, "top_formats")
        top_pillars = _extract_directive_str_list(directives, "top_pillars")
        underperforming_slot_set = {
            item["slot_ast"].strip()
            for item in _extract_directive_dict_list(directives, "underperforming_slots")
            if isinstance(item.get("slot_ast"), str) and item["slot_ast"].strip()
        }
    else:
        top_hooks = []
        top_formats = []
        top_pillars = []
        underperforming_slot_set = set()

    preferred_hook = top_hooks[0] if top_hooks else "contrarian"

    def _build_hint(pillar: str, slot_ast: str, fmt: str) -> str:
        if not directives:
            return f"Use {preferred_hook} above-the-fold 210-char hook (>=90/100 via hook_scorer.py)."
        parts = [f"Prioritize '{preferred_hook}' hook archetype (>=90/100)"]
        if top_formats and fmt == top_formats[0]:
            parts.append(f"top-ranked format '{fmt}' — maximize dwell slides & save CTA")
        if top_pillars and pillar == top_pillars[0]:
            parts.append(f"top-ranked pillar '{pillar}' — cross-pollinate within 45m")
        if slot_ast in underperforming_slot_set:
            parts.append(f"slot {slot_ast} AST flagged underperforming — enforce <=30m Author Pin Comment")
        return "; ".join(parts) + "."

    entries: list[dict[str, Any]] = []
    lead_magnet_campaigns: list[dict[str, Any]] = []
    newsletters: list[dict[str, Any]] = []
    comparator_idx = 0
    lead_magnet_idx = 0

    for offset in range(days):
        cur_date = start_d + timedelta(days=offset)
        cur_date_str = cur_date.isoformat()
        week_idx = offset // 7
        day_in_week = offset % 7

        # Curriculum indices (wrap cleanly modulo 30, tracking cycle # if > 30)
        cto_abs = cto_start_day + offset
        cto_item = ARCHITECT_TO_CTO_CURRICULUM[(cto_abs - 1) % len(ARCHITECT_TO_CTO_CURRICULUM)]
        cto_cycle = ((cto_abs - 1) // len(ARCHITECT_TO_CTO_CURRICULUM)) + 1
        cto_suffix = f" (Cycle {cto_cycle})" if cto_cycle > 1 else ""
        cto_title = f"Architect-to-CTO Day {cto_item['day']}/30: {cto_item['title']}{cto_suffix}"

        cyber_abs = cyber_start_day + offset
        cyber_item = CYBERSECURITY_CURRICULUM[(cyber_abs - 1) % len(CYBERSECURITY_CURRICULUM)]
        cyber_cycle = ((cyber_abs - 1) // len(CYBERSECURITY_CURRICULUM)) + 1
        cyber_suffix = f" (Cycle {cyber_cycle})" if cyber_cycle > 1 else ""
        cyber_title = f"Cybersecurity Leader Day {cyber_item['day']}/30: {cyber_item['title']}{cyber_suffix}"

        ccde_abs = ccde_start_day + offset
        ccde_item = CCDE_CURRICULUM[(ccde_abs - 1) % len(CCDE_CURRICULUM)]
        ccde_cycle = ((ccde_abs - 1) // len(CCDE_CURRICULUM)) + 1
        ccde_suffix = f" (Cycle {ccde_cycle})" if ccde_cycle > 1 else ""
        ccde_title = f"CCDE Day {ccde_item['day']}/30: {ccde_item['title']}{ccde_suffix}"

        tech_item = DAILY_TECH_LEARNING_TOPICS[offset % len(DAILY_TECH_LEARNING_TOPICS)]
        tech_cycle = (offset // len(DAILY_TECH_LEARNING_TOPICS)) + 1
        tech_suffix = f" (Edition {tech_cycle})" if tech_cycle > 1 else ""
        tech_title = f"{tech_item['title']}{tech_suffix}"

        # 2x/week Lead-Magnet placement: offsets 1 & 4 of every 7-day block
        lm_cyber: dict[str, Any] | None = None
        lm_ccde: dict[str, Any] | None = None
        if day_in_week == 1:
            tpl = LEAD_MAGNET_LIBRARY[lead_magnet_idx % len(LEAD_MAGNET_LIBRARY)]
            lead_magnet_idx += 1
            lm_cyber = {
                "campaign_id": f"LM-{cur_date_str}-W{week_idx + 1}A",
                "date": cur_date_str,
                "channel": "personal",
                "channel_id": PERSONAL_CHANNEL_ID,
                "slot_ast": "12:30",
                "pillar": "cybersecurity_knowledge",
                "topic_title": cyber_title,
                "trigger_keyword": tpl["trigger_keyword"],
                "asset_offer": tpl["asset_offer"],
                "cta_template": tpl["cta_template"],
            }
            lead_magnet_campaigns.append(lm_cyber)
        elif day_in_week == 4:
            tpl = LEAD_MAGNET_LIBRARY[lead_magnet_idx % len(LEAD_MAGNET_LIBRARY)]
            lead_magnet_idx += 1
            lm_ccde = {
                "campaign_id": f"LM-{cur_date_str}-W{week_idx + 1}B",
                "date": cur_date_str,
                "channel": "personal",
                "channel_id": PERSONAL_CHANNEL_ID,
                "slot_ast": "20:30",
                "pillar": "ccde_architecture",
                "topic_title": ccde_title,
                "trigger_keyword": tpl["trigger_keyword"],
                "asset_offer": tpl["asset_offer"],
                "cta_template": tpl["cta_template"],
            }
            lead_magnet_campaigns.append(lm_ccde)

        # Pick 2 distinct Company Comparators for 10:30 & 18:00 AST
        comp_morning = comparators[comparator_idx % len(comparators)]
        comp_m_cycle = (comparator_idx // len(comparators)) + 1
        comparator_idx += 1
        comp_evening = comparators[comparator_idx % len(comparators)]
        comp_e_cycle = (comparator_idx // len(comparators)) + 1
        comparator_idx += 1

        comp_m_title = comp_morning["title"] + (f" (Refresh {comp_m_cycle})" if comp_m_cycle > 1 else "")
        comp_e_title = comp_evening["title"] + (f" (Refresh {comp_e_cycle})" if comp_e_cycle > 1 else "")

        cto_slug_suffix = f"-c{cto_cycle}" if cto_cycle > 1 else ""
        cyber_slug_suffix = f"-c{cyber_cycle}" if cyber_cycle > 1 else ""
        ccde_slug_suffix = f"-c{ccde_cycle}" if ccde_cycle > 1 else ""
        comp_m_base_slug = comp_morning["slug"]
        comp_m_slug_suffix = f"-r{comp_m_cycle}" if comp_m_cycle > 1 else ""
        comp_e_base_slug = comp_evening["slug"]
        comp_e_slug_suffix = f"-r{comp_e_cycle}" if comp_e_cycle > 1 else ""

        day_entries: list[dict[str, Any]] = [
            {
                "date": cur_date_str,
                "channel": "personal",
                "channel_id": PERSONAL_CHANNEL_ID,
                "slot_ast": "08:30",
                "due_at_ast": _due_at_ast_iso(cur_date, "08:30"),
                "due_at_utc": _due_at_utc_iso(cur_date, "08:30"),
                "pillar": "architect_to_cto",
                "target_skill": "vtt-personal-ccde-cyber-decks",
                "media_type": "image/png",
                "format": "png",
                "title": cto_title,
                "slug": _slug_with_suffix(f"cto-day-{cto_item['day']}-{cto_item['title']}", cto_slug_suffix),
                "curriculum_day": cto_item["day"],
                "frameworks": list(cto_item["frameworks"]),
                "recommended_hook_style": preferred_hook,
                "optimization_hint": _build_hint("architect_to_cto", "08:30", "png"),
                "lead_magnet": None,
            },
            {
                "date": cur_date_str,
                "channel": "company",
                "channel_id": COMPANY_CHANNEL_ID,
                "slot_ast": "10:30",
                "due_at_ast": _due_at_ast_iso(cur_date, "10:30"),
                "due_at_utc": _due_at_utc_iso(cur_date, "10:30"),
                "pillar": "netsec_comparator",
                "target_skill": "netsec-linkedin-comparator",
                "media_type": "image/png",
                "format": "png",
                "title": comp_m_title,
                "slug": _slug_with_suffix(comp_m_base_slug, comp_m_slug_suffix, slugify_base=False),
                "domain": comp_morning.get("domain", "Network Security"),
                "products": comp_morning.get("products", []),
                "tags_companies": comp_morning.get("tags_companies", []),
                "tags_products": comp_morning.get("tags_products", []),
                "recommended_hook_style": preferred_hook,
                "optimization_hint": _build_hint("netsec_comparator", "10:30", "png"),
                "lead_magnet": None,
            },
            {
                "date": cur_date_str,
                "channel": "personal",
                "channel_id": PERSONAL_CHANNEL_ID,
                "slot_ast": "12:30",
                "due_at_ast": _due_at_ast_iso(cur_date, "12:30"),
                "due_at_utc": _due_at_utc_iso(cur_date, "12:30"),
                "pillar": "cybersecurity_knowledge",
                "target_skill": "vtt-personal-ccde-cyber-decks",
                "media_type": "application/pdf",
                "format": "pdf",
                "title": cyber_title,
                "slug": _slug_with_suffix(f"cyber-day-{cyber_item['day']}-{cyber_item['title']}", cyber_slug_suffix),
                "curriculum_day": cyber_item["day"],
                "domain": cyber_item["domain"],
                "standards": list(cyber_item["standards"]),
                "recommended_hook_style": preferred_hook,
                "optimization_hint": _build_hint("cybersecurity_knowledge", "12:30", "pdf"),
                "lead_magnet": lm_cyber,
            },
            {
                "date": cur_date_str,
                "channel": "personal",
                "channel_id": PERSONAL_CHANNEL_ID,
                "slot_ast": "16:30",
                "due_at_ast": _due_at_ast_iso(cur_date, "16:30"),
                "due_at_utc": _due_at_utc_iso(cur_date, "16:30"),
                "pillar": "daily_tech_learning",
                "target_skill": "vtt-personal-daily-tech-learning",
                "media_type": "image/png",
                "format": "png",
                "title": tech_title,
                "slug": _slug_with_suffix(tech_item["slug"], f"-e{tech_cycle}" if tech_cycle > 1 else "", slugify_base=False),
                "sub_pillar": tech_item["sub_pillar"],
                "recommended_hook_style": preferred_hook,
                "optimization_hint": _build_hint("daily_tech_learning", "16:30", "png"),
                "lead_magnet": None,
            },
            {
                "date": cur_date_str,
                "channel": "company",
                "channel_id": COMPANY_CHANNEL_ID,
                "slot_ast": "18:00",
                "due_at_ast": _due_at_ast_iso(cur_date, "18:00"),
                "due_at_utc": _due_at_utc_iso(cur_date, "18:00"),
                "pillar": "netsec_comparator",
                "target_skill": "netsec-linkedin-comparator",
                "media_type": "image/png",
                "format": "png",
                "title": comp_e_title,
                "slug": _slug_with_suffix(comp_e_base_slug, comp_e_slug_suffix, slugify_base=False),
                "domain": comp_evening.get("domain", "Cybersecurity"),
                "products": comp_evening.get("products", []),
                "tags_companies": comp_evening.get("tags_companies", []),
                "tags_products": comp_evening.get("tags_products", []),
                "recommended_hook_style": preferred_hook,
                "optimization_hint": _build_hint("netsec_comparator", "18:00", "png"),
                "lead_magnet": None,
            },
            {
                "date": cur_date_str,
                "channel": "personal",
                "channel_id": PERSONAL_CHANNEL_ID,
                "slot_ast": "20:30",
                "due_at_ast": _due_at_ast_iso(cur_date, "20:30"),
                "due_at_utc": _due_at_utc_iso(cur_date, "20:30"),
                "pillar": "ccde_architecture",
                "target_skill": "vtt-personal-ccde-cyber-decks",
                "media_type": "application/pdf",
                "format": "pdf",
                "title": ccde_title,
                "slug": _slug_with_suffix(f"ccde-day-{ccde_item['day']}-{ccde_item['title']}", ccde_slug_suffix),
                "curriculum_day": ccde_item["day"],
                "module": ccde_item["module"],
                "recommended_hook_style": preferred_hook,
                "optimization_hint": _build_hint("ccde_architecture", "20:30", "pdf"),
                "lead_magnet": lm_ccde,
            },
        ]
        entries.extend(day_entries)

        # Weekly LinkedIn Newsletter placement: offset 6 of every 7-day block (or final day if days < 7)
        if day_in_week == 6 or (days < 7 and offset == days - 1):
            ed_num = week_idx + 1
            theme_spec = NEWSLETTER_THEMES[week_idx % len(NEWSLETTER_THEMES)]
            newsletters.append(
                {
                    "edition_number": ed_num,
                    "date": cur_date_str,
                    "channel": "personal",
                    "channel_id": PERSONAL_CHANNEL_ID,
                    "title": f"Vinay's Take on Tech Weekly — Edition #{ed_num}: {theme_spec['theme']}",
                    "theme": theme_spec["theme"],
                    "included_pillars": list(theme_spec["included_pillars"]),
                    "lead_hook": theme_spec["lead_hook"],
                    "cta": "Subscribe to Vinay's Take on Tech Weekly for weekly 12-slide CCDE, CISO & CTO blueprints.",
                }
            )

    # Sort chronologically by due_at_ast
    entries.sort(key=lambda e: (e["due_at_ast"], e["channel"]))

    calendar_payload: dict[str, Any] = {
        "generated_utc": format_utc_iso(now),
        "generated_ast": format_ast_iso(now),
        "days": days,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "total_entries": len(entries),
        "personal_entries": sum(1 for e in entries if e["channel"] == "personal"),
        "company_entries": sum(1 for e in entries if e["channel"] == "company"),
        "backlog_source": backlog_source,
        "curricula_checkpoints": {
            "architect_to_cto_start_day": cto_start_day,
            "cybersecurity_start_day": cyber_start_day,
            "ccde_start_day": ccde_start_day,
        },
        "directives_applied": directives is not None,
        "directives_summary": (
            {
                "source": str(directives_path),
                "top_formats": top_formats,
                "top_pillars": top_pillars,
                "top_hooks": top_hooks,
                "underperforming_slots": sorted(underperforming_slot_set),
            }
            if directives is not None
            else None
        ),
        "lead_magnet_campaigns": lead_magnet_campaigns,
        "newsletters": newsletters,
        "entries": entries,
    }

    atomic_write_json(out_path, calendar_payload)
    return calendar_payload


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="editorial_calendar",
        description="Generate 7-14 day Master Editorial Calendar uniting Personal Option B 4-slot cadence, Company Comparators, Lead-Magnets, and Weekly LinkedIn Newsletter.",
    )
    parser.add_argument("--days", type=int, default=7, help="Calendar horizon in days (1..60, default: 7).")
    parser.add_argument(
        "--out",
        default="state/editorial_calendar.json",
        help="Output JSON path (default: state/editorial_calendar.json).",
    )
    parser.add_argument(
        "--start-date",
        default=None,
        help="Start date in YYYY-MM-DD format (default: tomorrow in AST).",
    )
    parser.add_argument(
        "--directives",
        default=None,
        help="Optional path to state/optimization_directives.json for closed-loop hook/slot hints.",
    )
    parser.add_argument("--cto-start-day", type=int, default=4, help="Starting day for 30-Day Architect-to-CTO track (default: 4).")
    parser.add_argument("--cyber-start-day", type=int, default=8, help="Starting day for 30-Day Cybersecurity Leader track (default: 8).")
    parser.add_argument("--ccde-start-day", type=int, default=16, help="Starting day for 30-Day CCDE track (default: 16).")
    parser.add_argument("--backlog", default=None, help="Optional path to netsec-linkedin-comparator topics_backlog.json.")
    parser.add_argument("--now-utc", default=None, help="Optional ISO-8601 UTC timestamp override.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    now_dt: datetime | None = None
    if args.now_utc is not None:
        now_dt = parse_iso_datetime(args.now_utc)
        if now_dt is None:
            print(
                json.dumps({"ok": False, "error": f"Invalid --now-utc timestamp: {args.now_utc}"}),
                file=sys.stderr,
            )
            return 2

    if args.days < 1 or args.days > 60:
        print(
            json.dumps({"ok": False, "error": f"--days must be between 1 and 60, got {args.days}"}),
            file=sys.stderr,
        )
        return 2

    if args.cto_start_day < 1 or args.cyber_start_day < 1 or args.ccde_start_day < 1:
        print(
            json.dumps({"ok": False, "error": "Curriculum start days must be >= 1."}),
            file=sys.stderr,
        )
        return 2

    if args.start_date is not None:
        try:
            _parse_strict_date(args.start_date, "--start-date")
        except ValueError as exc:
            print(
                json.dumps({"ok": False, "error": sanitize_secret_text(str(exc))}),
                file=sys.stderr,
            )
            return 2

    try:
        payload = generate_editorial_calendar(
            days=args.days,
            out_path=Path(args.out),
            start_date_str=args.start_date,
            directives_path=Path(args.directives) if args.directives else None,
            cto_start_day=args.cto_start_day,
            cyber_start_day=args.cyber_start_day,
            ccde_start_day=args.ccde_start_day,
            backlog_path=Path(args.backlog) if args.backlog else None,
            now_utc=now_dt,
        )
    except (ValueError, OSError) as exc:
        print(
            json.dumps({"ok": False, "error": sanitize_secret_text(str(exc))}),
            file=sys.stderr,
        )
        return 1

    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
