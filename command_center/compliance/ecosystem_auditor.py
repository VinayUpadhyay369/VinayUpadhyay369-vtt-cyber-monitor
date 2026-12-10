#!/usr/bin/env python3
"""Cross-Ecosystem VTT Compliance & Drift Auditor (Milestone M3, Feature F12).

Audits Antigravity custom skills, the vtt-command-center GitHub repository,
local assets/workflows, and (optionally) live Buffer scheduled/draft posts for:
  1. min_score_floor       — Rubric min_score < 90 in workflows, scripts, or docs
  2. legacy_slots          — Hardcoded legacy 14:30 / 2:30 PM / 19:00 / 7:00 PM AST slots
  3. benchmark_reference   — Verified Light Studio assets/benchmark_reference.png (>=1200x1350)
  4. logo_sha256           — Canonical unaltered vtt_logo_unaltered.png SHA-256 across all locations
  5. publisher_locks       — Mandatory SHA-256 Moderator lock on interactive publishers + mutex on monitor_90m
  6. free_plan_cap         — Obsolete 10-post Free-plan caps in comparator skill/scripts
  7. repo_workflow_sync    — 4 required GitHub Actions workflows + byte parity with vtt-cyber-intel-90m
  8. secret_literals       — Accidental hardcoded Bearer tokens / webhooks / PATs / API keys
  9. live_buffer           — Read-only live Buffer audit (raw Markdown, >=3000 chars, missing hashtag,
                             orphan drafts, Personal Option B slot drift, optional --strict-first-comment)

Gracefully stdlib-compatible: uses Pillow when installed for Light Studio pixel luminance
verification and falls back to pure-stdlib PNG header/dimension validation if Pillow is absent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Dual-execution import block (supports `python3 -m command_center.compliance.ecosystem_auditor`
# AND isolated `python3 -I /home/antigravity/.gemini/skills/vtt-compliance-audit-gatekeeper/scripts/ecosystem_auditor.py`).
if __package__:
    from ..pm import buffer_client
else:
    _SCRIPT_DIR = Path(__file__).resolve().parent
    if str(_SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPT_DIR))
    try:
        import buffer_client  # type: ignore[no-redef]
    except ImportError:
        for _cand in (
            _SCRIPT_DIR.parent / "pm",
            _SCRIPT_DIR.parent.parent / "vtt-program-manager" / "scripts",
            Path("/home/antigravity/vtt-command-center/command_center/pm"),
        ):
            if (_cand / "buffer_client.py").is_file():
                if str(_cand) not in sys.path:
                    sys.path.insert(0, str(_cand))
                break
        import buffer_client  # type: ignore[no-redef]

try:
    from PIL import Image  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - stdlib-only fallback on minimal runners
    Image = None  # type: ignore[assignment]


CANONICAL_LOGO_SHA256 = "dc63f3f51b66a3334e9a4267825b55a23b09646da5312dd839d61e3e8dc2352e"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

EXPECTED_LOGO_SKILLS = (
    "vtt-brand-rules-benchmark",
    "vtt-product-release-intelligence",
    "netsec-linkedin-comparator",
    "vtt-cyber-intel-90m",
    "vtt-personal-ccde-cyber-decks",
    "vtt-personal-daily-tech-learning",
)

BENCHMARK_REQUIRED_SKILLS = (
    "vtt-brand-rules-benchmark",
    "vtt-product-release-intelligence",
)

REQUIRED_WORKFLOWS = (
    "vtt-cyber-monitor.yml",
    "vtt-pm-watchdog.yml",
    "vtt-analytics-sync.yml",
    "vtt-golden-hour-radar.yml",
)

CYBER_SYNC_PAIRS = (
    ("scripts/monitor_90m.py", "monitor_90m.py"),
    ("scripts/render_bento.py", "render_bento.py"),
    ("scripts/buffer_publish.py", "buffer_publish.py"),
    ("scripts/vtt-cyber-monitor.yml", ".github/workflows/vtt-cyber-monitor.yml"),
)

COMPLIANCE_SYNC_PAIRS = (
    ("scripts/ecosystem_auditor.py", "command_center/compliance/ecosystem_auditor.py"),
    ("scripts/universal_locked_publish.py", "command_center/compliance/universal_locked_publish.py"),
    ("scripts/buffer_client.py", "command_center/pm/buffer_client.py"),
    ("scripts/publish_mutex.py", "command_center/pm/publish_mutex.py"),
)

PM_SYNC_PAIRS = (
    ("scripts/buffer_client.py", "command_center/pm/buffer_client.py"),
    ("scripts/runway_watchdog.py", "command_center/pm/runway_watchdog.py"),
    ("scripts/publish_mutex.py", "command_center/pm/publish_mutex.py"),
    ("scripts/staging_promoter.py", "command_center/pm/staging_promoter.py"),
    ("scripts/program_dashboard.py", "command_center/pm/program_dashboard.py"),
)

BRAND_PRI_SYNC_PAIRS = (
    "scripts/buffer_moderated_publish.py",
    "references/user_rules_benchmark.md",
    "assets/benchmark_reference.png",
)

OPTION_B_PERSONAL_SLOTS_MIN = (
    8 * 60 + 30,   # 08:30 AST
    12 * 60 + 30,  # 12:30 AST
    16 * 60 + 30,  # 16:30 AST
    20 * 60 + 30,  # 20:30 AST
)
LEGACY_PERSONAL_SLOTS_MIN = (
    14 * 60 + 30,  # 14:30 AST
    19 * 60 + 0,   # 19:00 AST
)
SLOT_TOLERANCE_MINUTES = 15

SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        "tests",
    }
)

TEXT_SCAN_EXTS = frozenset({".py", ".yml", ".yaml", ".md", ".json", ".sh", ".txt", ".cfg", ".ini", ".toml", ".env"})
CODE_AND_DOC_EXTS = frozenset({".py", ".yml", ".yaml", ".md"})

# Regexes
LEGACY_SLOT_RE = re.compile(r"(?<![0-9])(14:30|0?2:30\s*PM|19:00|0?7:00\s*PM|T14:30|T19:00)\b", re.IGNORECASE)
MIN_SCORE_INLINE_PATTERNS = (
    re.compile(r"""\bMIN_SCORE\s*[:=]\s*['"]?([0-8]?[0-9])['"]?\b"""),
    re.compile(r"""inputs\.min_score\s*\|\|\s*['"]([0-8]?[0-9])['"]"""),
    re.compile(r"""\bDEFAULT_MIN_SCORE\s*=\s*([0-8]?[0-9])\b"""),
    re.compile(r"""--min-score\s+['"]?([0-8]?[0-9])['"]?\b"""),
    re.compile(r"""\bmin_score\s*=\s*([0-8]?[0-9])\b"""),
)
MIN_SCORE_ARGPARSE_RE = re.compile(
    r"""--min-score['"][^)]*?\bdefault\s*=\s*['"]?([0-8]?[0-9])['"]?\b""",
    re.DOTALL,
)
MIN_SCORE_DOC_RE = re.compile(r"(?:>=|≥)\s*([0-8]?[0-9])\s*/\s*100\b")
FREE_PLAN_CAP_PATTERNS = (
    re.compile(r"""DEFAULT_MAX_SCHEDULED\s*=\s*int\([^)]*["']10["']\)"""),
    re.compile(r"""DEFAULT_MAX_SCHEDULED\s*=\s*10\b"""),
    re.compile(r"""--max-queue\s+10\b"""),
    re.compile(r"""10-post\s+cap""", re.IGNORECASE),
    re.compile(r"""free-plan\s+cap""", re.IGNORECASE),
    re.compile(r"""\b10/10\b"""),
)

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("BEARER_TOKEN_LITERAL", re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{20,}")),
    ("ZAPIER_WEBHOOK_LITERAL", re.compile(r"https?://hooks\.zapier\.com/hooks/catch/\d+/[A-Za-z0-9]{6,}")),
    ("MAKE_WEBHOOK_LITERAL", re.compile(r"https?://hook\.(?:eu|us)[12]\.make\.com/[A-Za-z0-9]{15,}")),
    ("GITHUB_PAT_LITERAL", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("API_KEY_SK_LITERAL", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b")),
)
SECRET_PLACEHOLDER_MARKERS = (
    "SYNTH_",
    "DUMMY_",
    "FAKE_",
    "EXAMPLE_",
    "YOUR_",
    "PLACEHOLDER",
    "<token>",
    "<api_key>",
    "<key>",
    "$BUFFER_",
    "${BUFFER_",
    "secrets.",
    "[REDACTED]",
    "XXXX",
)

URL_STRIP_RE = re.compile(r"https?://\S+")

RAW_MARKDOWN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bold_asterisks", re.compile(r"\*\*[^*\n]+\*\*|\*\*")),
    ("double_underscore", re.compile(r"(?<!\w)__[^_\n]+__(?!\w)")),
    ("markdown_heading", re.compile(r"^#{1,6}\s+", re.MULTILINE)),
    ("fenced_code_block", re.compile(r"```")),
    ("inline_backticks", re.compile(r"`[^`\n]+`")),
    ("markdown_link", re.compile(r"\[[^\]\n]+\]\(https?://[^\s)]+\)")),
    ("pipe_table", re.compile(r"^\s*\|.+\|\s*\n\s*\|[\s:\-|]+\|\s*$", re.MULTILINE)),
)

REMEDIATION_PROSE_MARKERS = (
    "->",
    "→",
    "legacy",
    "drift",
    "remediation",
    "replaced",
    "formerly",
    "obsolete",
    "migrated",
    "retired",
    "removed",
    "removing",
    "no longer",
    "anti-pattern",
    "forbidden",
    "prohibited",
    "upgraded from",
    "was 85",
    "detect",
    "flag ",
    "min_score < 90",
    "min_score <90",
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().lower()


def _iter_files(root: Path, *, exts: frozenset[str] | None = None, include_state: bool = False) -> list[Path]:
    """Deterministically walk root skipping VCS, cache, test, and optional state directories."""
    if not root or not root.is_dir():
        return []
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in SKIP_DIR_NAMES
            and (include_state or d not in {"state", "published_assets"})
        )
        for fname in sorted(filenames):
            if fname.startswith("test_") and fname.endswith(".py"):
                continue
            fpath = Path(dirpath) / fname
            if exts is not None and fpath.suffix.lower() not in exts:
                continue
            out.append(fpath)
    return out


def _is_auditor_or_governance_rule_doc(path: Path) -> bool:
    name = path.name
    parts = set(path.parts)
    if name == "ecosystem_auditor.py":
        return True
    if name == "compliance_rules_matrix.md":
        return True
    if "vtt-compliance-audit-gatekeeper" in parts and path.suffix.lower() == ".md":
        return True
    return False


def _is_pm_or_auditor_path(path: Path) -> bool:
    parts = set(path.parts)
    return bool(
        parts.intersection({"vtt-program-manager", "vtt-compliance-audit-gatekeeper"})
        or path.name in {"runway_watchdog.py", "ecosystem_auditor.py", "compliance_rules_matrix.md"}
    )


def _read_png_dimensions_stdlib(path: Path) -> tuple[int, int] | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) < 24 or not raw.startswith(PNG_SIGNATURE):
        return None
    if raw[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", raw[16:24])
    return int(width), int(height)


def audit_light_studio_png(path: Path, *, require_benchmark_dims: bool = False) -> dict[str, Any]:
    """Validate PNG header, dimensions, and (when Pillow is available) Light Studio luminance."""
    dims = _read_png_dimensions_stdlib(path)
    if dims is None:
        return {"ok": False, "error": "INVALID_PNG_SIGNATURE", "width": 0, "height": 0}
    w, h = dims
    issues: list[str] = []
    if require_benchmark_dims and (w < 1200 or h < 1350):
        issues.append(f"LOW_RESOLUTION({w}x{h} < 1200x1350)")

    metrics: dict[str, Any] = {
        "width": w,
        "height": h,
        "pillow_checked": False,
    }
    if Image is not None:
        try:
            with Image.open(path) as img_raw:
                img = img_raw.convert("RGB")
                iw, ih = img.size
                metrics["width"] = iw
                metrics["height"] = ih

                body_crop = img.crop((int(iw * 0.03), int(ih * 0.23), int(iw * 0.97), int(ih * 0.84)))
                body_px = (
                    list(body_crop.get_flattened_data())
                    if hasattr(body_crop, "get_flattened_data")
                    else list(body_crop.getdata())
                )
                body_lums = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in body_px]
                total_body = max(1, len(body_lums))
                body_mean = round(sum(body_lums) / total_body, 1)
                body_bright = round(sum(1 for lum in body_lums if lum >= 200.0) / total_body, 3)
                body_dark = round(sum(1 for lum in body_lums if lum < 80.0) / total_body, 3)

                footer_crop = img.crop((0, int(ih * 0.93), iw, ih))
                footer_px = (
                    list(footer_crop.get_flattened_data())
                    if hasattr(footer_crop, "get_flattened_data")
                    else list(footer_crop.getdata())
                )
                total_footer = max(1, len(footer_px))
                footer_dark = round(
                    sum(1 for r, g, b in footer_px if r < 25 and g < 35 and b < 60) / total_footer,
                    3,
                )

                metrics.update(
                    {
                        "pillow_checked": True,
                        "body_mean_luminance": body_mean,
                        "body_bright_ratio": body_bright,
                        "body_dark_ratio": body_dark,
                        "footer_dark_ratio": footer_dark,
                    }
                )
                if body_mean < 185.0 or body_bright < 0.65 or body_dark > 0.25:
                    issues.append(
                        f"DARK_BODY_BACKGROUND(mean={body_mean}, bright={body_bright}, dark={body_dark})"
                    )
                if require_benchmark_dims and footer_dark < 0.55:
                    issues.append(f"MISSING_DARK_NAVY_FOOTER(footer_dark_ratio={footer_dark} < 0.55)")
        except Exception as exc:
            issues.append(f"PNG_DECODE_ERROR({exc})")

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        **metrics,
    }


def _make_issue(
    issue_seq: int,
    *,
    check: str,
    severity: str,
    target: str,
    message: str,
    remediation: str,
    line: int | None = None,
) -> dict[str, Any]:
    return {
        "id": f"F12-{issue_seq:03d}",
        "check": check,
        "severity": severity,
        "target": target,
        "line": line,
        "message": message,
        "remediation": remediation,
    }


def run_ecosystem_audit(
    *,
    skills_dir: Path | None = None,
    repo_dir: Path | None = None,
    check_live_buffer: bool = False,
    strict_first_comment: bool = False,
    now_utc: datetime | None = None,
    client: buffer_client.BufferClient | None = None,
) -> dict[str, Any]:
    """Execute all VTT compliance checks and return the canonical audit report dict."""
    now_dt = buffer_client.ensure_utc_datetime(now_utc)
    drift_issues: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    checks_meta: dict[str, Any] = {}
    seq = 0

    def add_drift(
        check: str,
        severity: str,
        target: str,
        message: str,
        remediation: str,
        line: int | None = None,
    ) -> None:
        nonlocal seq
        seq += 1
        drift_issues.append(
            _make_issue(
                seq,
                check=check,
                severity=severity,
                target=target,
                line=line,
                message=message,
                remediation=remediation,
            )
        )

    def add_warning(
        check: str,
        target: str,
        message: str,
        remediation: str,
        line: int | None = None,
    ) -> None:
        warnings.append(
            {
                "check": check,
                "severity": "WARNING",
                "target": target,
                "line": line,
                "message": message,
                "remediation": remediation,
            }
        )

    roots: list[Path] = []
    skills_exists = False
    repo_exists = False

    if skills_dir is not None:
        skills_dir = Path(skills_dir)
        if skills_dir.is_dir():
            skills_exists = True
            roots.append(skills_dir)
        else:
            add_drift(
                "skills_dir",
                "CRITICAL",
                str(skills_dir),
                f"Requested --skills-dir does not exist: {skills_dir}",
                "Pass a valid Antigravity skills directory or omit --skills-dir in CI runners.",
            )
    if repo_dir is not None:
        repo_dir = Path(repo_dir)
        if repo_dir.is_dir():
            repo_exists = True
            roots.append(repo_dir)
        else:
            add_drift(
                "repo_dir",
                "CRITICAL",
                str(repo_dir),
                f"Requested --repo-dir does not exist: {repo_dir}",
                "Pass a valid vtt-command-center repository path.",
            )

    code_doc_files: list[Path] = []
    text_files: list[Path] = []
    for root in roots:
        code_doc_files.extend(_iter_files(root, exts=CODE_AND_DOC_EXTS))
        text_files.extend(_iter_files(root, exts=TEXT_SCAN_EXTS))

    # -------------------------------------------------------------------------
    # Check 1: min_score_floor (< 90 rubric thresholds)
    # -------------------------------------------------------------------------
    c1_before = len(drift_issues)
    for fpath in code_doc_files:
        if _is_auditor_or_governance_rule_doc(fpath):
            continue
        if "vtt-program-manager" in fpath.parts and fpath.suffix.lower() == ".md":
            continue
        try:
            full_text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines = full_text.splitlines()
        flagged_lines: set[int] = set()

        in_min_score_yaml_block = 0
        for idx, line in enumerate(lines, start=1):
            low = line.lower()
            if any(k in low for k in ("lum", "luminance", "dark_ratio", "bright_ratio", "rgb", "pixel")):
                in_min_score_yaml_block = max(0, in_min_score_yaml_block - 1)
                continue
            if "ssi" in low or "social selling" in low:
                in_min_score_yaml_block = max(0, in_min_score_yaml_block - 1)
                continue
            if any(m in low for m in ("upgraded from", "from `85/100`", "from 85/100", "was 85", "min_score < 90", "min_score <90")):
                in_min_score_yaml_block = max(0, in_min_score_yaml_block - 1)
                continue

            # Track YAML `min_score:` input block
            if fpath.suffix.lower() in {".yml", ".yaml"} and re.search(r"^\s*min_score\s*:\s*$", line):
                in_min_score_yaml_block = 4
                continue
            if in_min_score_yaml_block > 0:
                in_min_score_yaml_block -= 1
                m_yaml = re.search(r"""default\s*:\s*['"]?([0-8]?[0-9])['"]?\b""", line)
                if m_yaml:
                    flagged_lines.add(idx)
                    add_drift(
                        "min_score_floor",
                        "CRITICAL",
                        str(fpath),
                        f"Workflow min_score default is {m_yaml.group(1)} (< 90 floor).",
                        "Raise workflow min_score default to '90'.",
                        line=idx,
                    )
                    continue

            matched = False
            for pat in MIN_SCORE_INLINE_PATTERNS:
                m = pat.search(line)
                if m:
                    flagged_lines.add(idx)
                    add_drift(
                        "min_score_floor",
                        "CRITICAL",
                        str(fpath),
                        f"Detected rubric min_score value {m.group(1)} (< 90 floor).",
                        "Upgrade min_score / DEFAULT_MIN_SCORE to >= 90.",
                        line=idx,
                    )
                    matched = True
                    break
            if matched:
                continue

            if fpath.suffix.lower() == ".md":
                if any(m in low for m in REMEDIATION_PROSE_MARKERS):
                    continue
                m_doc = MIN_SCORE_DOC_RE.search(line)
                if m_doc:
                    flagged_lines.add(idx)
                    add_drift(
                        "min_score_floor",
                        "CRITICAL",
                        str(fpath),
                        f"Documented rubric threshold {m_doc.group(1)}/100 is below 90/100 floor.",
                        "Update documented quality gate threshold to >= 90/100.",
                        line=idx,
                    )

        # Also catch swapped-kwarg or multiline argparse `add_argument('--min-score', ... default=<0..89>)`
        if fpath.suffix.lower() == ".py":
            for m_arg in MIN_SCORE_ARGPARSE_RE.finditer(full_text):
                line_no = full_text[: m_arg.start()].count("\n") + 1
                if line_no in flagged_lines:
                    continue
                flagged_lines.add(line_no)
                add_drift(
                    "min_score_floor",
                    "CRITICAL",
                    str(fpath),
                    f"Detected argparse --min-score default {m_arg.group(1)} (< 90 floor).",
                    "Upgrade --min-score default to >= 90.",
                    line=line_no,
                )
    checks_meta["min_score_floor"] = {
        "status": "PASS" if len(drift_issues) == c1_before else "FAIL",
        "issues": len(drift_issues) - c1_before,
    }

    # -------------------------------------------------------------------------
    # Check 2: legacy_slots (14:30 / 2:30 PM / 19:00 / 7:00 PM)
    # -------------------------------------------------------------------------
    c2_before = len(drift_issues)
    for fpath in code_doc_files:
        if _is_auditor_or_governance_rule_doc(fpath):
            continue
        try:
            lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        is_pm_doc_or_watchdog = _is_pm_or_auditor_path(fpath)
        for idx, line in enumerate(lines, start=1):
            m = LEGACY_SLOT_RE.search(line)
            if not m:
                continue
            low = line.lower()
            if is_pm_doc_or_watchdog and any(marker in low for marker in REMEDIATION_PROSE_MARKERS):
                continue
            if fpath.name == "README.md" and any(marker in low for marker in REMEDIATION_PROSE_MARKERS):
                continue
            # Also skip historical migration notes explicitly stating legacy->Option B replacement
            if any(tok in low for tok in ("->", "→", "legacy", "remediation", "replaced", "formerly", "obsolete")) and (
                "16:30" in low or "20:30" in low or "option b" in low or "drift" in low
            ):
                continue
            sev = "CRITICAL" if fpath.suffix.lower() in {".py", ".yml", ".yaml"} else "WARNING"
            add_drift(
                "legacy_slots",
                sev,
                str(fpath),
                f"Active legacy Personal slot reference {m.group(1)!r} detected (Option B requires 08:30/12:30/16:30/20:30 AST).",
                "Migrate legacy 14:30 -> 16:30 AST and 19:00 -> 20:30 AST.",
                line=idx,
            )
    checks_meta["legacy_slots"] = {
        "status": "PASS" if len(drift_issues) == c2_before else "FAIL",
        "issues": len(drift_issues) - c2_before,
    }

    # -------------------------------------------------------------------------
    # Check 3: benchmark_reference (Light Studio >= 1200x1350 PNG)
    # -------------------------------------------------------------------------
    c3_before = len(drift_issues)
    benchmark_targets: dict[Path, str] = {}
    if skills_exists and skills_dir is not None:
        for req_skill in BENCHMARK_REQUIRED_SKILLS:
            sdir = skills_dir / req_skill
            if sdir.is_dir():
                benchmark_targets[sdir / "assets" / "benchmark_reference.png"] = req_skill

        # Also catch any visual/publishing skill whose SKILL.md references its own local assets/benchmark_reference.png
        for sdir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
            if sdir.name in {"vtt-compliance-audit-gatekeeper", "vtt-program-manager"}:
                continue
            skill_md = sdir / "SKILL.md"
            if skill_md.is_file():
                try:
                    content = skill_md.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    content = ""
                # Match local `assets/benchmark_reference.png` NOT preceded by another skill dir name + `/`
                if re.search(r"(?<![A-Za-z0-9_\-]/)\bassets/benchmark_reference\.png\b", content):
                    benchmark_targets[sdir / "assets" / "benchmark_reference.png"] = sdir.name

        for found_ref in sorted(skills_dir.rglob("benchmark_reference.png")):
            if not any(part in SKIP_DIR_NAMES for part in found_ref.parts):
                benchmark_targets.setdefault(found_ref, found_ref.parent.parent.name)

    if repo_exists and repo_dir is not None:
        for found_ref in sorted(repo_dir.rglob("benchmark_reference.png")):
            if not any(part in SKIP_DIR_NAMES for part in found_ref.parts):
                benchmark_targets.setdefault(found_ref, "repo")

    benchmark_checked = 0
    for ref_path, owner in sorted(benchmark_targets.items()):
        benchmark_checked += 1
        if not ref_path.is_file():
            add_drift(
                "benchmark_reference",
                "CRITICAL",
                str(ref_path),
                f"Missing required Light Studio visual benchmark asset in {owner}: {ref_path}",
                "Pin the verified 1200x1600 Light Studio benchmark_reference.png into assets/.",
            )
            continue
        png_res = audit_light_studio_png(ref_path, require_benchmark_dims=True)
        if not png_res["ok"]:
            add_drift(
                "benchmark_reference",
                "CRITICAL",
                str(ref_path),
                f"benchmark_reference.png failed validation: {', '.join(png_res.get('issues') or [str(png_res.get('error'))])}",
                "Replace with verified Light Studio Bento PNG (>=1200x1350, mean_lum>=185, bright>=0.65, dark<=0.25, navy footer>=0.55).",
            )
    checks_meta["benchmark_reference"] = {
        "status": "PASS" if len(drift_issues) == c3_before else "FAIL",
        "checked": benchmark_checked,
        "issues": len(drift_issues) - c3_before,
    }

    # -------------------------------------------------------------------------
    # Check 4: logo_sha256 (canonical dc63f3f5... across all skills & repo)
    # -------------------------------------------------------------------------
    c4_before = len(drift_issues)
    logo_paths: set[Path] = set()
    if skills_exists and skills_dir is not None:
        for req_skill in EXPECTED_LOGO_SKILLS:
            sdir = skills_dir / req_skill
            if not sdir.is_dir():
                continue
            skill_md = sdir / "SKILL.md"
            refs_logo = False
            if skill_md.is_file():
                try:
                    refs_logo = "vtt_logo_unaltered.png" in skill_md.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    refs_logo = False
            if req_skill == "vtt-brand-rules-benchmark" or (sdir / "assets").is_dir() or refs_logo:
                logo_paths.add(sdir / "assets" / "vtt_logo_unaltered.png")
        for found_logo in skills_dir.rglob("vtt_logo_unaltered.png"):
            if not any(part in SKIP_DIR_NAMES for part in found_logo.parts):
                logo_paths.add(found_logo)
    if repo_exists and repo_dir is not None:
        if (repo_dir / "assets").is_dir() or (repo_dir / "monitor_90m.py").is_file():
            logo_paths.add(repo_dir / "assets" / "vtt_logo_unaltered.png")
        for found_logo in repo_dir.rglob("vtt_logo_unaltered.png"):
            if not any(part in SKIP_DIR_NAMES for part in found_logo.parts):
                logo_paths.add(found_logo)

    logos_verified = 0
    for lpath in sorted(logo_paths):
        logos_verified += 1
        if not lpath.is_file():
            add_drift(
                "logo_sha256",
                "CRITICAL",
                str(lpath),
                f"Missing canonical VTT logo asset: {lpath}",
                f"Copy canonical vtt_logo_unaltered.png (SHA-256 {CANONICAL_LOGO_SHA256}) to {lpath}.",
            )
            continue
        actual_sha = _sha256_file(lpath)
        if actual_sha != CANONICAL_LOGO_SHA256:
            add_drift(
                "logo_sha256",
                "CRITICAL",
                str(lpath),
                f"vtt_logo_unaltered.png SHA-256 drift: got {actual_sha[:16]}..., expected {CANONICAL_LOGO_SHA256[:16]}...",
                f"Overwrite {lpath} with canonical 1024x358 unaltered logo ({CANONICAL_LOGO_SHA256}).",
            )
    checks_meta["logo_sha256"] = {
        "status": "PASS" if len(drift_issues) == c4_before else "FAIL",
        "checked": logos_verified,
        "issues": len(drift_issues) - c4_before,
    }

    # -------------------------------------------------------------------------
    # Check 5: publisher_locks (100% interactive SHA-256 lock + monitor_90m mutex)
    # -------------------------------------------------------------------------
    c5_before = len(drift_issues)
    total_publishers = 0
    locked_publishers = 0
    unlocked_paths: list[str] = []

    py_files = [p for p in code_doc_files if p.suffix.lower() == ".py"]
    for ppath in py_files:
        if ppath.name in {"buffer_client.py", "ecosystem_auditor.py"}:
            continue
        try:
            src = ppath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        is_publisher_candidate = (
            ("createPost" in src)
            or ("uploads.buffer.com" in src)
            or (".create_post(" in src)
            or (".upload_tus_media(" in src)
        )
        is_auto_monitor = ppath.name in ("monitor_90m.py", "product_release_monitor.py")
        if not is_publisher_candidate and not is_auto_monitor:
            continue

        # Identify unattended 24/7 monitor transport vs interactive publisher CLI
        in_cyber_skill = "vtt-cyber-intel-90m" in ppath.parts
        in_repo_root = bool(repo_exists and repo_dir is not None and ppath.parent.resolve() == repo_dir.resolve())

        if is_auto_monitor:
            total_publishers += 1
            missing_guards: list[str] = []
            if "render_bento" not in src:
                missing_guards.append("render_bento")
            if "publish_mutex" not in src or "check_publish_allowed" not in src:
                missing_guards.append("publish_mutex")
            if MIN_SCORE_ARGPARSE_RE.search(src) or re.search(r"""\bDEFAULT_MIN_SCORE\s*=\s*([0-8]?[0-9])\b""", src):
                missing_guards.append("MIN_SCORE>=90")
            if missing_guards:
                unlocked_paths.append(str(ppath))
                add_drift(
                    "publisher_locks",
                    "CRITICAL",
                    str(ppath),
                    f"Unattended {ppath.name} missing required guards: {', '.join(missing_guards)}.",
                    "Wire command_center.pm.publish_mutex, 2x Retina render_bento, and MIN_SCORE=90.",
                )
            else:
                locked_publishers += 1
            continue

        if ppath.name == "buffer_publish.py" and (in_cyber_skill or in_repo_root):
            # Transport helper for monitor_90m.py (not an interactive standalone skill CLI)
            continue

        # Interactive publisher CLI — MUST enforce Moderator report + SHA-256 verification
        total_publishers += 1
        has_mod_arg_or_fn = any(
            tok in src
            for tok in (
                "--moderator-report",
                "moderator_report_file",
                "verify_moderator_approval",
                "validate_moderator_report",
                "verify_moderator_report",
            )
        )
        has_sha_check = any(
            tok in src
            for tok in (
                "sha256",
                "expected_media_sha256",
                "image_sha256",
                "pdf_sha256",
            )
        )
        if has_mod_arg_or_fn and has_sha_check:
            locked_publishers += 1
        else:
            unlocked_paths.append(str(ppath))
            add_drift(
                "publisher_locks",
                "CRITICAL",
                str(ppath),
                "Interactive Buffer publisher lacks mandatory SHA-256 Moderator report verification lock.",
                "Require --moderator-report with live SHA-256 verification before any TUS upload or createPost.",
            )

    lock_compliance_pct = (
        round(100.0 * locked_publishers / total_publishers, 1) if total_publishers > 0 else 100.0
    )
    checks_meta["publisher_locks"] = {
        "status": "PASS" if len(drift_issues) == c5_before else "FAIL",
        "total_publishers": total_publishers,
        "locked_publishers": locked_publishers,
        "lock_compliance_pct": lock_compliance_pct,
        "unlocked": unlocked_paths,
    }

    # -------------------------------------------------------------------------
    # Check 6: free_plan_cap (obsolete 10-post Free-plan cap)
    # -------------------------------------------------------------------------
    c6_before = len(drift_issues)
    for fpath in code_doc_files:
        if _is_auditor_or_governance_rule_doc(fpath):
            continue
        try:
            lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for idx, line in enumerate(lines, start=1):
            low = line.lower()
            if any(
                m in low
                for m in (
                    "retired",
                    "obsolete",
                    "removed",
                    "removing",
                    "replaced",
                    "legacy",
                    "drift",
                    "formerly",
                    "no longer",
                    "anti-pattern",
                    "prohibited",
                )
            ):
                continue
            for pat in FREE_PLAN_CAP_PATTERNS:
                if pat.search(line):
                    sev = "CRITICAL" if fpath.suffix.lower() == ".py" else "WARNING"
                    add_drift(
                        "free_plan_cap",
                        sev,
                        str(fpath),
                        f"Obsolete 10-post Free-plan Buffer cap reference detected on line {idx}.",
                        "Upgrade queue cap default to Paid tier (--max-queue 50 / org limit 5000).",
                        line=idx,
                    )
                    break
    checks_meta["free_plan_cap"] = {
        "status": "PASS" if len(drift_issues) == c6_before else "FAIL",
        "issues": len(drift_issues) - c6_before,
    }

    # -------------------------------------------------------------------------
    # Check 7: repo_workflow_sync (4 workflows + MIN_SCORE=90 + skill byte parity)
    # -------------------------------------------------------------------------
    c7_before = len(drift_issues)
    workflows_checked = 0
    sync_pairs_checked = 0
    if repo_exists and repo_dir is not None:
        wf_dir = repo_dir / ".github" / "workflows"
        for wf_name in REQUIRED_WORKFLOWS:
            workflows_checked += 1
            wf_path = wf_dir / wf_name
            if not wf_path.is_file():
                add_drift(
                    "repo_workflow_sync",
                    "CRITICAL",
                    str(wf_path),
                    f"Required 24/7 GitHub Actions workflow missing: {wf_name}",
                    f"Deploy .github/workflows/{wf_name} in {repo_dir}.",
                )
        cyber_wf = wf_dir / "vtt-cyber-monitor.yml"
        if cyber_wf.is_file():
            wf_txt = cyber_wf.read_text(encoding="utf-8", errors="replace")
            if (
                re.search(r"""inputs\.min_score\s*\|\|\s*['"]([0-8]?[0-9])['"]""", wf_txt)
                or re.search(
                    r"""min_score\s*:[\s\S]{0,160}?default\s*:\s*['"]?([0-8]?[0-9])['"]?\b""",
                    wf_txt,
                )
                or re.search(r"""\bMIN_SCORE\s*:\s*['"]?([0-8]?[0-9])['"]?\b""", wf_txt)
            ):
                add_drift(
                    "repo_workflow_sync",
                    "CRITICAL",
                    str(cyber_wf),
                    "vtt-cyber-monitor.yml configures min_score < 90.",
                    "Set min_score default and MIN_SCORE env fallback to '90'.",
                )

        if skills_exists and skills_dir is not None:
            cyber_skill = skills_dir / "vtt-cyber-intel-90m"
            has_cyber_impl = (
                (cyber_skill / "scripts").is_dir()
                or any((repo_dir / name).is_file() for name in ("monitor_90m.py", "render_bento.py", "buffer_publish.py"))
            )
            if cyber_skill.is_dir() and has_cyber_impl:
                for skill_rel, repo_rel in CYBER_SYNC_PAIRS:
                    sync_pairs_checked += 1
                    sp = cyber_skill / skill_rel
                    rp = repo_dir / repo_rel
                    if not sp.is_file() or not rp.is_file():
                        add_drift(
                            "repo_workflow_sync",
                            "CRITICAL",
                            str(rp),
                            f"Missing sync pair file: skill={sp.is_file()} repo={rp.is_file()} ({repo_rel}).",
                            f"Ensure both {sp} and {rp} exist and match byte-for-byte.",
                        )
                    elif _sha256_file(sp) != _sha256_file(rp):
                        add_drift(
                            "repo_workflow_sync",
                            "CRITICAL",
                            str(rp),
                            f"Byte drift between vtt-cyber-intel-90m/{skill_rel} and repo {repo_rel}.",
                            f"Sync {sp} and {rp} byte-for-byte.",
                        )

            comp_skill = skills_dir / "vtt-compliance-audit-gatekeeper"
            if comp_skill.is_dir() and (repo_dir / "command_center" / "compliance").is_dir():
                for skill_rel, repo_rel in COMPLIANCE_SYNC_PAIRS:
                    sync_pairs_checked += 1
                    sp = comp_skill / skill_rel
                    rp = repo_dir / repo_rel
                    if not sp.is_file() or not rp.is_file():
                        add_drift(
                            "repo_workflow_sync",
                            "CRITICAL",
                            str(sp),
                            f"Missing compliance skill sync pair file: {skill_rel} <-> {repo_rel}.",
                            f"Ensure both {sp} and {rp} exist and match byte-for-byte.",
                        )
                    elif _sha256_file(sp) != _sha256_file(rp):
                        add_drift(
                            "repo_workflow_sync",
                            "CRITICAL",
                            str(sp),
                            f"Byte drift between vtt-compliance-audit-gatekeeper/{skill_rel} and {repo_rel}.",
                            f"Copy {rp} to {sp} for exact byte parity.",
                        )

            pm_skill = skills_dir / "vtt-program-manager"
            if (pm_skill / "scripts").is_dir() and (repo_dir / "command_center" / "pm").is_dir():
                for skill_rel, repo_rel in PM_SYNC_PAIRS:
                    sp = pm_skill / skill_rel
                    rp = repo_dir / repo_rel
                    if not sp.is_file() and not rp.is_file():
                        continue
                    sync_pairs_checked += 1
                    if not sp.is_file() or not rp.is_file():
                        add_drift(
                            "repo_workflow_sync",
                            "CRITICAL",
                            str(sp),
                            f"Missing PM skill sync pair file: {skill_rel} <-> {repo_rel}.",
                            f"Ensure both {sp} and {rp} exist and match byte-for-byte.",
                        )
                    elif _sha256_file(sp) != _sha256_file(rp):
                        add_drift(
                            "repo_workflow_sync",
                            "CRITICAL",
                            str(sp),
                            f"Byte drift between vtt-program-manager/{skill_rel} and {repo_rel}.",
                            f"Copy {rp} to {sp} for exact byte parity.",
                        )

            brand_skill = skills_dir / "vtt-brand-rules-benchmark"
            pri_skill = skills_dir / "vtt-product-release-intelligence"
            if (brand_skill / "scripts").is_dir() and (pri_skill / "scripts").is_dir():
                for rel_item in BRAND_PRI_SYNC_PAIRS:
                    bp = brand_skill / rel_item
                    pp = pri_skill / rel_item
                    if not bp.is_file() and not pp.is_file():
                        continue
                    sync_pairs_checked += 1
                    if not bp.is_file() or not pp.is_file():
                        add_drift(
                            "repo_workflow_sync",
                            "CRITICAL",
                            str(pp),
                            f"Missing Brand<->PRI sync pair file: {rel_item}.",
                            f"Ensure both {bp} and {pp} exist and match byte-for-byte.",
                        )
                    elif _sha256_file(bp) != _sha256_file(pp):
                        add_drift(
                            "repo_workflow_sync",
                            "CRITICAL",
                            str(pp),
                            f"Byte drift between vtt-brand-rules-benchmark/{rel_item} and vtt-product-release-intelligence/{rel_item}.",
                            f"Sync {bp} and {pp} byte-for-byte.",
                        )

        # Also check local rendered infographic PNGs in published_assets/ and staging_vault/ for dark-body regressions
        if Image is not None:
            for png_root in (repo_dir / "published_assets", repo_dir / "staging_vault"):
                if not png_root.is_dir():
                    continue
                for png_file in sorted(png_root.rglob("*.png")):
                    if "logo" in png_file.name.lower():
                        continue
                    dims = _read_png_dimensions_stdlib(png_file)
                    if dims is None or dims[0] < 400 or dims[1] < 400:
                        continue
                    audit_res = audit_light_studio_png(png_file, require_benchmark_dims=False)
                    if not audit_res["ok"]:
                        add_drift(
                            "benchmark_reference",
                            "CRITICAL",
                            str(png_file),
                            f"Rendered infographic failed Light Studio luminance check: {', '.join(audit_res.get('issues') or [])}",
                            "Re-render using Light Studio Bento palette (#F4F7FC canvas + #FFFFFF cards).",
                        )

    checks_meta["repo_workflow_sync"] = {
        "status": "PASS" if len(drift_issues) == c7_before else "FAIL",
        "skipped": not repo_exists,
        "workflows_checked": workflows_checked,
        "sync_pairs_checked": sync_pairs_checked,
        "issues": len(drift_issues) - c7_before,
    }

    # -------------------------------------------------------------------------
    # Check 8: secret_literals (NEVER print matched secret text!)
    # -------------------------------------------------------------------------
    c8_before = len(drift_issues)
    files_scanned = 0
    leaks_found = 0
    for fpath in text_files:
        if fpath.name == "ecosystem_auditor.py":
            continue
        files_scanned += 1
        try:
            lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for idx, line in enumerate(lines, start=1):
            if any(marker in line for marker in SECRET_PLACEHOLDER_MARKERS):
                continue
            for rule_name, pat in SECRET_PATTERNS:
                if pat.search(line):
                    leaks_found += 1
                    add_drift(
                        "secret_literals",
                        "CRITICAL",
                        str(fpath),
                        f"Potential hardcoded credential detected ({rule_name}; matched value redacted).",
                        "Remove hardcoded credential immediately and source via environment variable/GitHub Secret.",
                        line=idx,
                    )
                    break

    security_checks = {
        "secret_leak_scan": "PASS" if leaks_found == 0 else "FAIL",
        "files_scanned": files_scanned,
        "leaks_found": leaks_found,
    }
    checks_meta["secret_literals"] = {
        "status": "PASS" if len(drift_issues) == c8_before else "FAIL",
        "files_scanned": files_scanned,
        "leaks_found": leaks_found,
    }

    # -------------------------------------------------------------------------
    # Check 9: live_buffer (optional read-only check via BufferClient)
    # -------------------------------------------------------------------------
    live_buffer_meta: dict[str, Any] = {
        "checked": False,
        "personal_scheduled": 0,
        "personal_drafts": 0,
        "company_scheduled": 0,
        "company_drafts": 0,
        "missing_first_comment_ids": [],
        "orphan_draft_ids": [],
        "slot_drift_ids": [],
        "markdown_violation_ids": [],
    }
    if check_live_buffer:
        c9_before = len(drift_issues)
        buf = client or buffer_client.BufferClient()
        live_buffer_meta["checked"] = True
        channel_specs = (
            ("personal", buffer_client.PERSONAL_CHANNEL_ID),
            ("company", buffer_client.COMPANY_CHANNEL_ID),
        )
        for ch_key, ch_id in channel_specs:
            scheduled_posts = buf.list_posts(ch_id, ["scheduled"], first=50, sort_field="dueAt", direction="asc")
            draft_posts = buf.list_posts(ch_id, ["draft"], first=50, sort_field="createdAt", direction="desc")
            live_buffer_meta[f"{ch_key}_scheduled"] = len(scheduled_posts)
            live_buffer_meta[f"{ch_key}_drafts"] = len(draft_posts)

            for draft in draft_posts:
                did = str(draft.get("id") or "unknown")
                live_buffer_meta["orphan_draft_ids"].append(did)
                add_drift(
                    "live_buffer",
                    "CRITICAL",
                    f"buffer:{ch_key}:{did}",
                    f"Orphan draft post detected on {ch_key} channel ({ch_id}).",
                    "Review and either promote via locked publisher or delete orphan draft.",
                )

            for post in scheduled_posts:
                pid = str(post.get("id") or "unknown")
                text = str(post.get("text") or "")
                # Copy length
                if len(text) >= buffer_client.MAX_LINKEDIN_TEXT_CHARS:
                    add_drift(
                        "live_buffer",
                        "CRITICAL",
                        f"buffer:{ch_key}:{pid}",
                        f"Scheduled post text length is {len(text)} chars (>= 3000 LinkedIn hard limit).",
                        "Shorten post text strictly below 3000 characters.",
                    )
                # Raw Markdown (strip URLs before double_underscore check to avoid URL false positives)
                text_no_urls = URL_STRIP_RE.sub("", text)
                md_hits = [
                    name
                    for name, pat in RAW_MARKDOWN_PATTERNS
                    if pat.search(text_no_urls if name == "double_underscore" else text)
                ]
                if md_hits:
                    live_buffer_meta["markdown_violation_ids"].append(pid)
                    add_drift(
                        "live_buffer",
                        "CRITICAL",
                        f"buffer:{ch_key}:{pid}",
                        f"Scheduled post contains raw Markdown syntax ({', '.join(md_hits)}).",
                        "Strip all raw Markdown (** / __ / ## / backticks / [label](url) / pipe tables) to plain text.",
                    )
                # Mandatory brand hashtag
                if "#VinaysTakeOnTech" not in text:
                    add_drift(
                        "live_buffer",
                        "CRITICAL",
                        f"buffer:{ch_key}:{pid}",
                        "Scheduled post is missing mandatory #VinaysTakeOnTech hashtag.",
                        "Append #VinaysTakeOnTech to post copy.",
                    )
                # Personal Option B slot discipline (08:30 / 12:30 / 16:30 / 20:30 AST ±15m)
                if ch_key == "personal":
                    due_dt = buffer_client.parse_iso_datetime(post.get("dueAt"))
                    if due_dt is not None:
                        due_ast = due_dt.astimezone(buffer_client.AST_TZ)
                        mins = due_ast.hour * 60 + due_ast.minute
                        on_option_b = any(
                            abs(mins - slot_m) <= SLOT_TOLERANCE_MINUTES for slot_m in OPTION_B_PERSONAL_SLOTS_MIN
                        )
                        if not on_option_b:
                            live_buffer_meta["slot_drift_ids"].append(pid)
                            is_legacy = any(
                                abs(mins - leg_m) <= SLOT_TOLERANCE_MINUTES for leg_m in LEGACY_PERSONAL_SLOTS_MIN
                            )
                            slot_label = due_ast.strftime("%Y-%m-%d %H:%M AST")
                            kind = "legacy 14:30/19:00 AST" if is_legacy else "non-Option-B"
                            add_drift(
                                "live_buffer",
                                "CRITICAL",
                                f"buffer:personal:{pid}",
                                f"Personal scheduled post at {slot_label} violates Option B 4-slot cadence ({kind}).",
                                "Reschedule to 08:30, 12:30, 16:30, or 20:30 AST (±15m).",
                            )
                # Native LinkedIn firstComment (non-blocking warning unless --strict-first-comment)
                fc = buffer_client.extract_first_comment(post)
                if not fc:
                    live_buffer_meta["missing_first_comment_ids"].append(pid)
                    add_warning(
                        "live_buffer",
                        f"buffer:{ch_key}:{pid}",
                        f"Scheduled post {pid} ({ch_key}) is missing native metadata.linkedin.firstComment.",
                        "Run golden_hour_radar.py --attach-first-comments or pass --first-comment when scheduling.",
                    )
                    if strict_first_comment:
                        add_drift(
                            "live_buffer",
                            "WARNING",
                            f"buffer:{ch_key}:{pid}",
                            f"Scheduled post {pid} ({ch_key}) is missing native metadata.linkedin.firstComment (--strict-first-comment).",
                            "Attach native LinkedIn firstComment via Buffer editPost or --first-comment.",
                        )

        checks_meta["live_buffer"] = {
            "status": "PASS" if len(drift_issues) == c9_before else "FAIL",
            "issues": len(drift_issues) - c9_before,
            "missing_first_comment_count": len(live_buffer_meta["missing_first_comment_ids"]),
        }
    else:
        checks_meta["live_buffer"] = {"status": "SKIPPED", "issues": 0}

    active_checks = [v for v in checks_meta.values() if v.get("status") != "SKIPPED"]
    checks_total = len(active_checks)
    checks_passed = sum(1 for v in active_checks if v.get("status") == "PASS")
    overall_status = "CLEAN" if len(drift_issues) == 0 else "VIOLATIONS_FOUND"

    return {
        "generated_utc": buffer_client.format_utc_iso(now_dt),
        "generated_ast": buffer_client.format_ast_iso(now_dt),
        "skills_dir": str(skills_dir) if skills_dir is not None else None,
        "repo_dir": str(repo_dir) if repo_dir is not None else None,
        "skills_audit": (
            {"skipped": False, "skills_dir": str(skills_dir)}
            if skills_exists
            else {"skipped": True, "reason": "--skills-dir not provided or absent"}
        ),
        "checked_live_buffer": bool(check_live_buffer),
        "strict_first_comment": bool(strict_first_comment),
        "overall_status": overall_status,
        "drift_issues": drift_issues,
        "findings": list(drift_issues),
        "warnings": warnings,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "lock_compliance_pct": lock_compliance_pct,
        "security_checks": security_checks,
        "live_buffer": live_buffer_meta,
        "checks": checks_meta,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Cross-Ecosystem VTT Compliance & Drift Auditor (F12)"
    )
    parser.add_argument(
        "--skills-dir",
        type=Path,
        default=None,
        help="Path to Antigravity skills directory (optional; omitted on CI runners).",
    )
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=None,
        help="Path to vtt-command-center repository root.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("state/audit_report.json"),
        help="Destination path for atomic JSON audit report (default: state/audit_report.json).",
    )
    parser.add_argument(
        "--check-live-buffer",
        action="store_true",
        help="Perform read-only live Buffer audit on Personal & Company channels.",
    )
    parser.add_argument(
        "--strict-first-comment",
        action="store_true",
        help="Escalate missing native LinkedIn firstComment on live scheduled posts to blocking drift_issues.",
    )
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Optional ISO-8601 UTC timestamp override for deterministic runs.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print JSON audit report to stdout without writing --out.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    now_dt: datetime | None = None
    if args.now_utc:
        now_dt = buffer_client.parse_iso_datetime(args.now_utc)
        if now_dt is None:
            print(
                json.dumps({"ok": False, "error": f"Invalid --now-utc timestamp: {args.now_utc}"}),
                file=sys.stderr,
            )
            return 1

    try:
        report = run_ecosystem_audit(
            skills_dir=args.skills_dir,
            repo_dir=args.repo_dir,
            check_live_buffer=args.check_live_buffer,
            strict_first_comment=args.strict_first_comment,
            now_utc=now_dt,
        )
        if not args.dry_run and args.out is not None:
            buffer_client.atomic_write_json(args.out, report)
        print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))
        return 0 if report["overall_status"] == "CLEAN" else 2
    except Exception as exc:
        safe_err = buffer_client.sanitize_secret_text(str(exc))
        print(json.dumps({"ok": False, "error": safe_err}, allow_nan=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
