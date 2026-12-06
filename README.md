# VTT Technology & Cyber Intelligence 90-Minute Monitor

Automated 24/7 (exact 90-minute cadence) cybersecurity and enterprise technology intelligence monitor and LinkedIn publisher for **Vinay's Take on Tech**.

## Architecture

- **`monitor_90m.py`**:
  - Scans 8 authoritative sources every 90 minutes:
    1. **Qatar NCSA** (Playwright Chromium scraping `ncsa.gov.qa/en/media/cybersecurity-advisories` + detail enrichment)
    2. **Cisco PSIRT** (JSON advisory service with RSS fallback)
    3. **Microsoft MSRC** (Security Update Guide RSS)
    4. **UK NCSC** (All + Report RSS feeds)
    5. **CISA KEV** (Known Exploited Vulnerabilities JSON catalog)
    6. **BleepingComputer** (RSS, graceful WAF handling)
    7. **The Hacker News** (RSS)
    8. **SecurityWeek** (RSS)
  - Maintains a **gap-free cutoff** (15-minute overlap window) in `ledger.json`.
  - Applies the **VTT 100-point executive rubric** (strict `>= 85/100` gate).
  - Performs **live Buffer duplicate checks** against Org `6a24471ec35a1b9f38b08a7a` / Channel `6adddd022f1f5ed648c718d5` plus `ledger.json`.
  - Crafts domain-tailored plain-text executive LinkedIn captions (`< 3,000` chars) and accessibility alt text with word-boundary trimming.
  - Pushes rendered Bento PNGs to `main` and verifies `raw.githubusercontent.com` HTTP 200 before calling Buffer.
- **`render_bento.py`**:
  - Generates `1080x1350` mobile-first, large-font Bento PNGs via Playwright Chromium.
  - Composites the unaltered `assets/vtt_logo_unaltered.png` onto the `#071022` bottom-right footer using Pillow.
- **`buffer_publish.py`**:
  - Publishes directly to Buffer's live GraphQL API (`https://api.buffer.com/graphql`) using `CreatePostInput` (`assets: [{image: {url, metadata: {altText}}}]`, `channelId: "6adddd022f1f5ed648c718d5"`, `mode: addToQueue | shareNow`, `schedulingType: automatic`).
- **`.github/workflows/vtt-cyber-monitor.yml`**:
  - Exact 90-minute 24/7 cron (`0 */3 * * *` and `30 1,4,7,10,13,16,19,22 * * *`), concurrency lock, `contents: write`, Playwright Chromium setup, and `workflow_dispatch`.
