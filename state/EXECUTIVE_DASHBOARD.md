# VTT LinkedIn Executive Program Manager — Command Center Dashboard

## 1. Executive Summary

- **Overall Status:** `CRITICAL`
- **Generated (AST / Asia/Qatar):** `2026-12-26T11:52:29+03:00`
- **Generated (UTC):** `2026-12-26T08:52:29Z`
- **Runway SLA Policy:** Hard Floor `>= 48h` (P0) | Rolling Target `>= 72h` (P1)
- **Buffer Org Scheduled Capacity:** `5000` posts (`Org 6a24471ec35a1b9f38b08a7a`)
- **Active Alerts:** `6` | **Dispatch Orders:** `22`

## 2. Channel Runway & Queue Hygiene

| Channel | Scheduled | Drafts | Runway (h) | 48h SLA | 72h SLA | Missing 48h | Missing 72h | Drifts | Missing firstComment | shareNow Today / Cooldown |
|---|---:|---:|---:|---|---|---:|---:|---:|---:|---|
| **Personal** (`6a244779c687a22dd469cdc4`) | 1 | 0 | 0.0h | BREACH | BELOW | 8 | 12 | 1 | 1 | N/A |
| **Company** (`6adddd022f1f5ed648c718d5`) | 0 | 2 | 0.0h | BREACH | BELOW | 4 | 6 | 0 | 0 | 0/3 (OK) |

## 3. Priority Dispatch Orders

| Priority | Channel | Slot (AST) | Pillar | Target Skill | Action | Reason |
|---|---|---|---|---|---|---|
| `P0` | company | `2026-12-26T10:30:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 48h SLA floor |
| `P0` | personal | `2026-12-26T12:30:00+03:00` | cybersecurity_knowledge | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | personal | `2026-12-26T16:30:00+03:00` | daily_tech_learning | `vtt-personal-daily-tech-learning` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | company | `2026-12-26T18:00:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 48h SLA floor |
| `P0` | personal | `2026-12-26T20:30:00+03:00` | ccde_architecture | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | personal | `2026-12-27T08:30:00+03:00` | architect_to_cto | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | company | `2026-12-27T10:30:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 48h SLA floor |
| `P0` | personal | `2026-12-27T12:30:00+03:00` | cybersecurity_knowledge | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | personal | `2026-12-27T16:30:00+03:00` | daily_tech_learning | `vtt-personal-daily-tech-learning` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | company | `2026-12-27T18:00:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 48h SLA floor |
| `P0` | personal | `2026-12-27T20:30:00+03:00` | ccde_architecture | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | personal | `2026-12-28T08:30:00+03:00` | architect_to_cto | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P1` | company | `2026-12-28T10:30:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 72h target horizon |
| `P1` | personal | `2026-12-28T12:30:00+03:00` | cybersecurity_knowledge | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 72h target horizon |
| `P1` | personal | `2026-12-28T16:30:00+03:00` | daily_tech_learning | `vtt-personal-daily-tech-learning` | produce_and_schedule | Missing personal slot inside 72h target horizon |
| `P1` | company | `2026-12-28T18:00:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 72h target horizon |
| `P1` | personal | `2026-12-28T20:30:00+03:00` | ccde_architecture | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 72h target horizon |
| `P1` | personal | `2026-12-29T08:30:00+03:00` | architect_to_cto | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 72h target horizon |
| `P2` | company | `2026-12-26T08:46:42+03:00` | queue_hygiene | `vtt-program-manager` | cleanup_orphan_draft | Remove or resolve orphan draft 6b296aa441d6af49db6be81c: Asset-less draft sitting in Buffer |
| `P2` | company | `2026-12-26T08:46:42+03:00` | queue_hygiene | `vtt-program-manager` | cleanup_orphan_draft | Remove or resolve orphan draft 6b296214d9439389ce734740: Unscheduled draft sitting in Buffer |
| `P2` | personal | `2026-12-26T08:46:42+03:00` | first_comment_enrichment | `vtt-linkedin-golden-hour-agent` | attach_first_comment | 1 scheduled personal post(s) missing native LinkedIn firstComment |
| `P2` | personal | `2026-12-30T16:30:00+03:00` | daily_tech_learning | `vtt-program-manager` | reschedule_drift | Reschedule post 6b2ebfb02b0a871074ef8f63 from 2026-12-30T16:00:00+03:00 to 2026-12-30T16:30:00+03:00 (off_slot_drift) |

## 4. Staging Vault Readiness (Days 3–7 Sealed Buffer)

| Channel | Ready (Unpromoted) | Promoted | Expired | Malformed | Earliest Ready (AST) | Latest Ready (AST) |
|---|---:|---:|---:|---:|---|---|
| **Personal** | 0 | 0 | 0 | 0 | `—` | `—` |
| **Company** | 0 | 0 | 0 | 0 | `—` | `—` |

## 5. 60-Day 15,000 Follower & Top 1% Tech World KPI Tracker

- **Mission Targets:** `+15,000` net new followers in `60` days (`250/day` avg ramped curve) | LinkedIn SSI `>= 85/100` across all 4 pillars (Top 1% Tech World).
- **Current Followers:** `0` | **Target (60d):** `15000` | **Pacing Status:** `TRACKING`
- **Daily Velocity:** `0.0` followers/day | **Required Velocity:** `254.24` followers/day
- **LinkedIn SSI Composite:** `0.0/100` (Target `>= 85/100`)
- **Buffer Metrics Ledger:** Updated `2026-12-26T08:52:25Z` | Tracked Posts: `379`
- **Master Editorial Calendar:** Horizon `14d` | Generated `2026-12-26T08:52:29Z`

## 6. Fleet Health, Publish Mutex & Governance Drift Alerts

- **Publish Mutex Ledger:** `entries_total=6`, `entries_last_72h=0`, `company_share_now_today=0/3`
- **Company Smart Lanes Today (AST):** `cyber_intel=0/2`, `product_release=0/2`, `netsec_comparator=0/2`, `deferred_to_slot=0`
- **Ecosystem Compliance Audit:** Status=`VIOLATIONS_FOUND` | Findings=`10`

### Active Alerts

- **[CRITICAL]** (`runway_watchdog`): Personal channel below 48h SLA floor (runway=0.0h, missing_48h=8).
- **[WARNING]** (`runway_watchdog`): Personal has 1 slot drift(s) requiring reschedule.
- **[INFO]** (`runway_watchdog`): Personal has 1 scheduled post(s) missing native firstComment.
- **[CRITICAL]** (`runway_watchdog`): Company channel below 48h SLA floor (runway=0.0h, missing_48h=4).
- **[WARNING]** (`runway_watchdog`): Company has 2 orphan draft(s) in Buffer.
- **[WARNING]** (`compliance_auditor`): Ecosystem compliance audit reported 10 finding(s).
