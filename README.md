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
  - Applies the **VTT 100-point executive rubric** (`Evidence 30`, `Operational Impact 25`, `Leadership Relevance 20`, `Recency 15`, `Practical Value 10`; strict `>= 85/100` gate).
  - Performs **live Buffer duplicate checks** across `draft`, `scheduled`, and `sent` posts on Org `6a24471ec35a1b9f38b08a7a` / Channel `6adddd022f1f5ed648c718d5` plus `ledger.json`.
  - Crafts domain-tailored plain-text executive LinkedIn captions (`< 3,000` chars, 4 practical defensive actions) and accessibility alt text with word-boundary trimming.
  - Uploads the `1080x1350` Bento PNG directly to Buffer's TUS endpoint (`https://uploads.buffer.com/uploads`) to obtain a native S3 asset ID (`image.id`), publishes immediately via `shareNow`, polls `wait_for_post_delivery` for live `externalLink`, and archives the asset + `ledger.json` to `main`.
- **`render_bento.py`**:
  - Generates `1080x1350` mobile-first, large-font Bento PNGs via Playwright Chromium.
  - Composites the unaltered `assets/vtt_logo_unaltered.png` onto the `#071022` bottom-right footer using Pillow.
- **`buffer_publish.py`**:
  - Direct TUS media upload (`https://uploads.buffer.com/uploads` -> native `image.id`), GraphQL `CreatePostInput` (`mode: shareNow | addToQueue`, `schedulingType: automatic`), full `draft`/`scheduled`/`sent` history lookup, and `wait_for_post_delivery` polling for `status == "sent"`, `sentAt`, and `externalLink`.
- **`.github/workflows/vtt-cyber-monitor.yml`**:
  - Exact 90-minute 24/7 cron offset from `:00`/`:30` congestion (`7 */3 * * *` and `37 1,4,7,10,13,16,19,22 * * *`), concurrency lock, `contents: write`, Playwright Chromium + font setup, `shareNow` default, and `workflow_dispatch`.
