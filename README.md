# VTT Command Center & 24/7 LinkedIn Multi-Agent Automation

Unified 24/7 cloud automation, Executive Program Management, Growth Analytics, Viral Editorial Architecture, Golden Hour Engagement, Compliance Gatekeeping, and 90-minute Cyber Intelligence publishing engine for **Vinay's Take on Tech** (`6adddd022f1f5ed648c718d5`) and **Vinay Upadhyay Personal LinkedIn** (`6a244779c687a22dd469cdc4`) under Buffer Organization `6a24471ec35a1b9f38b08a7a` (`Asia/Qatar`, `UTC+3`).

## Architecture — 5 `command_center/` Packages (Pure Python 3.12 Stdlib + Optional Pillow)

1. **`command_center/pm/` — Executive Program Manager (`vtt-program-manager`):**
   - `buffer_client.py` — Shared GraphQL + TUS + native `metadata.linkedin.firstComment` client (`BUFFER_GRAPHQL_URL` / `BUFFER_TUS_URL` mockable; zero secret logging).
   - `runway_watchdog.py` — Audits Personal Option B (`08:30`, `12:30`, `16:30`, `20:30 AST`) & Company Comparator (`10:30`, `18:00 AST`) queues for `>= 48h` hard floor / `>= 72h` target runway, orphan drafts, slot drift, and missing `firstComment`.
   - `publish_mutex.py` — Cross-agent anti-cannibalization & deduplication mutex (`state/publish_mutex.json`: max `3` Company `shareNow`/day, `>= 240m` cooldown, `±90m` blackout around `10:30`/`18:00 AST`, 72h cross-bucket CVE/URL/Jaccard `>= 0.55` dedupe).
   - `staging_promoter.py` — Promotes SHA-256 sealed `staging_vault/` bundles (Days 3–7) to Buffer respecting Paid-tier `Organization.limits.scheduledPosts`.
   - `program_dashboard.py` — Generates `state/EXECUTIVE_DASHBOARD.md` and `state/executive_dashboard.json`.
2. **`command_center/analytics/` — 15K Follower & Top 1% Growth Optimizer (`vtt-growth-analytics-optimizer`):**
   - `harvest_metrics.py` — Harvests live Buffer `post.metrics` and 7d/30d `aggregatedPostMetrics` into `state/metrics_ledger.json`.
   - `growth_tracker.py` — Tracks 60-day `+15,000` ramped follower curve and 4-pillar LinkedIn SSI (`>= 85/100`) scorecard into `state/growth_kpi.json`.
   - `content_optimizer.py` — Ranks formats, pillars, hooks, and AST slots into `state/optimization_directives.json`.
3. **`command_center/editorial/` — Viral Editorial Architect (`vtt-viral-editorial-architect`):**
   - `hook_scorer.py` — Scores above-the-fold 210-character hooks (`>= 90/100` gate).
   - `editorial_calendar.py` — Generates 7–14 day Master Editorial Calendar (`state/editorial_calendar.json`) uniting Personal Option B Slots 1–4, Company Comparators, 2×/wk Lead Magnets, and weekly LinkedIn Newsletter.
4. **`command_center/golden_hour/` — Golden Hour Engagement Radar (`vtt-linkedin-golden-hour-agent`):**
   - `golden_hour_radar.py` — Detects newly `sent` posts, produces `state/golden_hour_pack.json` (author pin comments, 15–20 Tier-1 outbound targets, Company↔Personal cross-pollination), and supports native Buffer `firstComment` attachment.
5. **`command_center/compliance/` — Compliance Auditor & Universal Gatekeeper (`vtt-compliance-audit-gatekeeper`):**
   - `ecosystem_auditor.py` — Audits skills, repo, workflows, canonical VTT logo (`dc63f3f5...`), Light Studio `benchmark_reference.png`, publisher locks, secret hygiene, and read-only live Buffer queues into `state/audit_report.json`.
   - `universal_locked_publish.py` — Universal 6-gate fail-closed SHA-256 Moderator + Light Studio pixel luminance + Publish Mutex + native `firstComment` Buffer publisher wrapper.

## 90-Minute Technology & Cyber Intelligence Monitor (`vtt-cyber-intel-90m`)
- **`monitor_90m.py`**: Scans 8 authoritative sources (Qatar NCSA, Cisco PSIRT, Microsoft MSRC, UK NCSC, CISA KEV, BleepingComputer, The Hacker News, SecurityWeek), applies the VTT 100-point rubric (**strict `>= 90/100` gate**), enforces live Buffer `draft`/`scheduled`/`sent` deduplication AND `command_center.pm.publish_mutex`, renders **2× Retina `2160×2700` Light Studio Bento PNGs** via `render_bento.py` with canonical `assets/vtt_logo_unaltered.png` (`1024×358`, SHA-256 `dc63f3f5...`), uploads directly via Buffer TUS (`buffer_publish.py`), publishes via `shareNow`, verifies live LinkedIn delivery, and archives `ledger.json`, `state/publish_mutex.json`, and `published_assets/`.
- **`render_bento.py`**: Renders `2160×2700` (`device_scale_factor = 2`) full-width mobile-first Light Studio Bento PNGs with programmatic DOM readability (`MIN_ANY_TEXT_PX = 22`, `MIN_BULLET_TEXT_PX = 27`, `MIN_HEADLINE_PX = 46`) and Light Studio RGB luminance gates.

## 24/7 GitHub Actions Workflows (`.github/workflows/`)
| Workflow | Schedule (UTC) | Purpose |
|---|---|---|
| `vtt-cyber-monitor.yml` | `7 */3 * * *` & `37 1,4,7,10,13,16,19,22 * * *` | 90-minute breaking cyber intel (`MIN_SCORE=90`, 2× Retina `2160×2700`, Publish Mutex) |
| `vtt-pm-watchdog.yml` | `15 */4 * * *` | 4-hourly 48h+/72h+ runway watchdog, staging promoter, compliance audit & Executive Dashboard |
| `vtt-analytics-sync.yml` | `25 2 * * *` | Daily live Buffer metrics harvest, 15K/SSI pacing, attribution directives & 14-day editorial calendar |
| `vtt-golden-hour-radar.yml` | `20 */2 * * *` | 2-hourly newly `sent` post detection & Golden Hour Action Pack generation |

All workflows use `${{ secrets.BUFFER_API_KEY }}` (never logged), dedicated `concurrency` groups (`cancel-in-progress: false`), `permissions: contents: write`, and 3-attempt `git pull --rebase --autostash origin main` state commits.

## Local Unit Tests
```bash
python3 -W default -m unittest discover -s tests -p "test_pm.py" -v
python3 -W default -m unittest discover -s tests -p "test_growth_agents.py" -v
python3 -W default -m unittest discover -s tests -p "test_compliance.py" -v
```
