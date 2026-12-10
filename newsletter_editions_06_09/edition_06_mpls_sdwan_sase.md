# Hypothetical: Your MPLS contract renews in 90 days—and the CFO wants SD-WAN + SASE at 40% lower cost. Cut over, run hybrid, or extend MPLS?

**Vinay's Take on Tech · Edition #6 · Infrastructure Decisions**
*Target Publish Date: Sun Dec 13 or Mon Dec 14, 2026 (Qatar Time)*

![Edition #6 Cover Banner](/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/94e191de-2570-4ea7-9308-c1d50349edd8/VTT_Newsletter_Edition06_Cover_16x9.png)

> *Hypothetical scenario with illustrative figures. The company, branch counts, and contract numbers below are made up; the architectural trade-offs, failover physics, and compliance frameworks are real and sourced at the end.*

---

## The Situation

You lead infrastructure and security architecture for a GCC enterprise operating **18 sites across Qatar, the UAE, and Saudi Arabia**, anchored by **2 core data centers** and growing workloads across **Microsoft Azure (Qatar Central)**, **Google Cloud (Doha)**, and **AWS (ME-Central-1)**.

Ninety days from today, your **3-year MPLS WAN contract** hits its auto-renewal deadline (**\$1.45M/year**).

Your CFO walks into Monday's steering committee with a competing vendor slide deck promising **40% lower annual WAN spend (\$870K/year)** by replacing MPLS with **dual-ISP broadband SD-WAN + cloud-delivered SASE** before renewal day.

The CFO's question is simple: *"Why would we pay \$580K extra per year for legacy MPLS when everyone else is on SD-WAN?"*

Cut over too aggressively, and you risk brownouts on voice, ERP, and sovereign data flows during your busiest quarter. Renew MPLS blindly for 36 months, and you lock your cloud strategy into backhaul hairpinning until 2029.

**Three options, what each actually costs, and a position you can argue with.**

---

## The Three Options

### Option 1: Full Flash-Cut to Broadband SD-WAN + Cloud SASE in 90 Days
- **The Pitch:** Terminate MPLS cleanly at Day 90, light up dual local broadband circuits at all 18 sites, and enforce security through a unified SASE SSE cloud edge.
- **Headline Annual Savings:** **~\$580K/year** on paper.
- **What Breaks in Reality:**
  1. **Last-mile procurement physics:** Provisioning diverse physical fiber entries (not two ISPs sharing the same street duct) across 18 GCC sites takes **8–14 weeks**, leaving zero time for failover testing before Day 90.
  2. **The "300ms Failover, Silent Security Bypass" trap:** Under rushed cutovers, engineers routinely relax inline SASE TLS decryption or fall back to local internet breakout when an application breaks—leaving east-west and SaaS traffic uninspected.
  3. **Hidden real cost:** Emergency carrier expedite fees, overtime cutover windows, and a single 4-hour ERP/branch outage easily wipe out **6–12 months of projected OPEX savings**.

### Option 2: Renew MPLS for 36 Months & Defer SD-WAN Until 2029
- **The Pitch:** Protect operational stability, keep deterministic CoS/QoS SLAs intact, and revisit modernization when the team has bandwidth.
- **Headline Annual Cost:** **\$1.45M/year** (**\$4.35M** locked over 3 years).
- **What Breaks in Reality:**
  1. **Hairpin latency penalty:** Every SaaS and Qatar/UAE cloud workload still backhauls through your core data centers before breaking out to the internet.
  2. **Zero security consolidation:** You continue paying for standalone branch firewalls, VPN concentrators, and web proxies on top of MPLS.
  3. **Lost negotiation leverage:** Your strongest commercial leverage with any telecom carrier is **Day 0 before signature**—once you sign a 36-month renewal without exit ramps, you surrender pricing power for three years.

### Option 3: 12-Month Dual-Underlay Bridge (Short MPLS Extension on Tier-1 Sites + Phased SD-WAN/SASE Rollout)
- **The Pitch:** Negotiate a **12-month MPLS bridge** (not 36 months) exclusively for your **6 Tier-1 crown-jewel sites + 2 data centers**, while migrating **12 Tier-2/3 branch sites** to dual-ISP SD-WAN + SASE in Waves 1–2 over the next 90–150 days.
- **Real Year-1 Financial Impact:** **~\$210K–\$260K saved in Year 1**, ramping to **~\$490K–\$540K/year** from Month 13 onward once Tier-1 sites graduate after verified telemetry—with **zero uncontrolled cutover risk**.
- **Why It Works Operationally:**
  - Tier-1 sites run **Active-Active MPLS + Broadband SD-WAN** side-by-side for 6 months so you measure real GCC ISP packet loss, jitter, and SASE PoP latency **in Doha/Dubai/Riyadh** on live production traffic before turning off MPLS.
  - Security policy parity (TLS inspection, ZTNA, DLP, and data-residency logging) is validated on Wave 1 branches before touching core ERP/finance workloads.

---

## The 4-Lens Pre-CTO Gate (What to Bring Into the Room Before Asking for Sign-Off)

Too many technically sound network proposals stall in the CTO and CFO room because architects only present routing diagrams. Before requesting budget or contract signature, validate **all four executive lenses**:

| Front / Lens | Mandatory Pre-Decision Check | Deliverable for CTO / CFO |
| :--- | :--- | :--- |
| **1. Architect / CCIE** | Verify physical fiber diversity, BGP/BFD sub-second failover timers, SASE PoP RTT from Qatar/GCC, and rollback runbooks per site tier. | Site-Tier Underlay Matrix + Live Pilot Telemetry (Loss / Jitter / Failover ms) |
| **2. CISM (Security & Risk)** | Confirm zero-bypass inline SASE inspection during ISP failover, in-region log residency (Qatar NCSA / NCA / ISO 27001), and residual risk sign-off. | Zero-Trust Policy Parity & Fail-Closed Inspection Report |
| **3. COBIT (Governance & SLA)** | Define carrier vs. SASE vendor RACI, Mean-Time-to-Restore (MTTR) SLAs, and quarterly benefit-realization tracking against the CFO's savings target. | Vendor RACI + SLA Credit Schedule + OPEX Burn-Down Dashboard |
| **4. TOGAF (Enterprise Arch.)** | Align the WAN target state with 3-year Cloud/AI direct-connect roadmaps (ExpressRoute / Cloud Interconnect) so you don't pay twice for middle-mile bandwidth. | 36-Month Target Capability Roadmap + Full CAPEX/OPEX TCO Model |

---

## A Position You Can Argue With (Vinay's Take)

**I would reject both Option 1 (90-day flash-cut) and Option 2 (3-year MPLS lock-in), and put Option 3 on the CFO's desk tomorrow morning.**

Here is the exact executive bargain I would propose to the CFO:

1. **Use Day-0 renewal leverage right now:** Tell the incumbent MPLS carrier you will sign a **12-month bridge** covering only your 6 Tier-1 sites + 2 data centers (with 30-day site-decommission rights after Month 6), or walk. Carriers almost always prefer a disciplined 12-month glidepath over losing 100% of the account.
2. **Prove SASE + Broadband physics before cutting crown jewels:** Put 12 Tier-2/3 sites on dual-ISP SD-WAN + SASE first. Measure real in-region PoP latency, voice MOS scores, and **fail-closed security telemetry** for 60 days.
3. **Tie Month-13 MPLS retirement to hard engineering exit gates—not a calendar date:** Retire MPLS at Tier-1 sites only when broadband + SASE sustains **< 0.1% packet loss, < 300ms failover, and 100% inline inspection** for 60 consecutive days.

Saving **\$580K on a spreadsheet** is easy. Saving **\$500K+ every year without a single board-level outage or silent Zero-Trust gap** is what separates an infrastructure leader from a vendor brochure.

---

### Over to You
If you were sitting in this CTO/CISO chair with 90 days left on the MPLS clock, **where would you draw the line—would you take the 12-month Tier-1 MPLS bridge, or push straight to dual-ISP SD-WAN on Day 90?**

*Reply in the comments with the one edge case (voice, ERP, carrier diversity, or local SASE PoP compliance) that has tripped up your own WAN migrations.*

---

### Real-World Standards & References
- **MEF 70.1:** SD-WAN Service Attributes and Services Standard (underlay/overlay SLA and policy-based forwarding definitions)
- **NIST SP 800-207:** Zero Trust Architecture (continuous verification and policy enforcement point architecture)
- **ISACA COBIT 2019:** Governance and Management Objectives (EDM02 Ensured Benefits Delivery, APO10 Managed Vendors, DSS01 Managed Operations)
- **The Open Group TOGAF 10:** Architecture Development Method (ADM) Technology & Migration Planning Phases
- **Qatar National Cyber Security Agency (NCSA):** National Information Assurance (NIA) Policy & Cloud Computing Security Guidelines

---

## Companion LinkedIn Feed Promo Post (Schedule When Newsletter Goes Live)

> **Post Text (Personal Profile — 1,180 chars):**
> Your MPLS contract auto-renews in 90 days—and the CFO wants SD-WAN + SASE at 40% lower cost.
>
> Cut over blindly, and a single rushed ISP failover or silent SASE inspection bypass wipes out a full year of savings.
> Renew MPLS for 36 months, and you lock your cloud architecture into backhaul hairpinning until 2029.
>
> In **Edition #6 of Vinay's Take on Tech**, I break down a real-world GCC boardroom war-game across 18 sites and 2 data centers:
>
> 🔹 **Option 1:** 90-day flash-cut to dual-ISP SD-WAN + SASE *(what breaks in last-mile physics)*
> 🔹 **Option 2:** 36-month MPLS renewal *(the hidden Day-0 leverage cost)*
> 🔹 **Option 3:** 12-month dual-underlay bridge *(phased cutover tied to hard 60-day telemetry exit gates)*
>
> Plus the **4-Lens Pre-CTO Gate (CCIE · CISM · COBIT · TOGAF)** every architect should complete before stepping into the CFO/CTO room.
>
> Read the full edition here and tell me where you'd draw the line 👇
>
> #SDWAN #SASE #ZeroTrust #CCDE #NetworkArchitecture #CTO #QatarTech #VinaysTakeOnTech

> **Author First Comment (<400 chars, zero Markdown):**
> Edition #6 is live here: https://www.linkedin.com/newsletters/vinay-s-take-on-tech-7518596332358475776/ — This pairs directly with our 7-slide 4-Lens Architect-to-CTO Blueprint and animated SD-WAN failover breakdown this weekend. Which site tier gave your team the hardest cutover surprise: Tier-1 HQ, remote branches, or cloud on-ramps?
