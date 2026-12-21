# VTT LinkedIn Executive Program Manager — Command Center Dashboard

## 1. Executive Summary

- **Overall Status:** `CRITICAL`
- **Generated (AST / Asia/Qatar):** `2026-12-21T20:52:40+03:00`
- **Generated (UTC):** `2026-12-21T17:52:40Z`
- **Runway SLA Policy:** Hard Floor `>= 48h` (P0) | Rolling Target `>= 72h` (P1)
- **Buffer Org Scheduled Capacity:** `5000` posts (`Org 6a24471ec35a1b9f38b08a7a`)
- **Active Alerts:** `4` | **Dispatch Orders:** `16`

## 2. Channel Runway & Queue Hygiene

| Channel | Scheduled | Drafts | Runway (h) | 48h SLA | 72h SLA | Missing 48h | Missing 72h | Drifts | Missing firstComment | shareNow Today / Cooldown |
|---|---:|---:|---:|---|---|---:|---:|---:|---:|---|
| **Personal** (`6a244779c687a22dd469cdc4`) | 10 | 0 | 11.6h | BREACH | BELOW | 6 | 9 | 0 | 0 | N/A |
| **Company** (`6adddd022f1f5ed648c718d5`) | 1 | 2 | 13.6h | BREACH | BELOW | 3 | 5 | 0 | 0 | 0/3 (OK) |

## 3. Priority Dispatch Orders

| Priority | Channel | Slot (AST) | Pillar | Target Skill | Action | Reason |
|---|---|---|---|---|---|---|
| `P0` | personal | `2026-12-22T12:30:00+03:00` | cybersecurity_knowledge | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | personal | `2026-12-22T16:30:00+03:00` | daily_tech_learning | `vtt-personal-daily-tech-learning` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | company | `2026-12-22T18:00:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 48h SLA floor |
| `P0` | personal | `2026-12-22T20:30:00+03:00` | ccde_architecture | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | company | `2026-12-23T10:30:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 48h SLA floor |
| `P0` | personal | `2026-12-23T12:30:00+03:00` | cybersecurity_knowledge | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | personal | `2026-12-23T16:30:00+03:00` | daily_tech_learning | `vtt-personal-daily-tech-learning` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P0` | company | `2026-12-23T18:00:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 48h SLA floor |
| `P0` | personal | `2026-12-23T20:30:00+03:00` | ccde_architecture | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 48h SLA floor |
| `P1` | company | `2026-12-24T10:30:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 72h target horizon |
| `P1` | personal | `2026-12-24T12:30:00+03:00` | cybersecurity_knowledge | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 72h target horizon |
| `P1` | personal | `2026-12-24T16:30:00+03:00` | daily_tech_learning | `vtt-personal-daily-tech-learning` | produce_and_schedule | Missing personal slot inside 72h target horizon |
| `P1` | company | `2026-12-24T18:00:00+03:00` | netsec_comparator | `netsec-linkedin-comparator` | produce_and_schedule | Missing company slot inside 72h target horizon |
| `P1` | personal | `2026-12-24T20:30:00+03:00` | ccde_architecture | `vtt-personal-ccde-cyber-decks` | produce_and_schedule | Missing personal slot inside 72h target horizon |
| `P2` | company | `2026-12-21T20:52:37+03:00` | queue_hygiene | `vtt-program-manager` | cleanup_orphan_draft | Remove or resolve orphan draft 6b296610bed1ad5fc9f6ef8f: Unscheduled draft sitting in Buffer |
| `P2` | company | `2026-12-21T20:52:37+03:00` | queue_hygiene | `vtt-program-manager` | cleanup_orphan_draft | Remove or resolve orphan draft 6b29660aa56bea5a802ddb15: Unscheduled draft sitting in Buffer |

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
- **Buffer Metrics Ledger:** Updated `2026-12-08T13:18:33Z` | Tracked Posts: `200`
- **Master Editorial Calendar:** Horizon `14d` | Generated `2026-12-08T13:18:36Z`

## 6. Fleet Health, Publish Mutex & Governance Drift Alerts

- **Publish Mutex Ledger:** `entries_total=5`, `entries_last_72h=0`, `company_share_now_today=0/3`
- **Company Smart Lanes Today (AST):** `cyber_intel=0/2`, `product_release=0/2`, `netsec_comparator=0/2`, `deferred_to_slot=0`
- **Ecosystem Compliance Audit:** Status=`VIOLATIONS_FOUND` | Findings=`8`

### Active Alerts

- **[CRITICAL]** (`runway_watchdog`): Personal channel below 48h SLA floor (runway=11.6h, missing_48h=6).
- **[CRITICAL]** (`runway_watchdog`): Company channel below 48h SLA floor (runway=13.6h, missing_48h=3).
- **[WARNING]** (`runway_watchdog`): Company has 2 orphan draft(s) in Buffer.
- **[WARNING]** (`compliance_auditor`): Ecosystem compliance audit reported 8 finding(s).
