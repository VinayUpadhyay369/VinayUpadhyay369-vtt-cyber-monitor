#!/usr/bin/env python3
"""Universal SHA-256 Hard-Locked Buffer Publisher Wrapper (Milestone M3, Feature F13).

Enforces ALL 6 fail-closed gates BEFORE any Buffer TUS upload or GraphQL createPost:
  1. Moderator JSON Verification — Format A (canonical PNG/PDF) AND Format B (legacy 12-slide PDF)
  2. Live Raw-Byte SHA-256 Verification — media bytes + post text bytes match Moderator seal
  3. Media Magic Bytes & Light Studio Body Luminance Check — PNG/PDF signature + ITU-R BT.709 check
  4. Plain-Text LinkedIn Copy & Native firstComment Gate — <3000 chars, zero Markdown, #VinaysTakeOnTech
  5. Cross-Agent Publish Mutex Gate — publish_mutex.check_publish_allowed (max 3/day, >=4h, ±90m, dedupe)
  6. --dry-run (zero TUS/createPost/disk writes) OR live Buffer TUS upload + createPost + record_publish

Exit codes:
  0 — Clean publish or clean --dry-run pass
  2 — Fail-closed compliance / SHA-256 / Moderator / Light Studio / copy / mutex rejection
  1 — Transport / Buffer API / runtime error
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Dual-execution import block (supports `python3 -m command_center.compliance.universal_locked_publish`
# AND isolated `python3 -I /home/antigravity/.gemini/skills/vtt-compliance-audit-gatekeeper/scripts/universal_locked_publish.py`).
if __package__:
    from ..pm import buffer_client, publish_mutex
else:
    _SCRIPT_DIR = Path(__file__).resolve().parent
    if str(_SCRIPT_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPT_DIR))
    try:
        import buffer_client  # type: ignore[no-redef]
        import publish_mutex  # type: ignore[no-redef]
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
        import publish_mutex  # type: ignore[no-redef]

try:
    from PIL import Image  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]


PNG_SIG = b"\x89PNG\r\n\x1a\n"
PDF_SIG = b"%PDF-"

LEGACY_SCORE_RE = re.compile(r"(?<![A-Za-z0-9_])(-?\d+)\s*/\s*100\b")
URL_RE = re.compile(r"https://[^\s)>\]]+")
URL_STRIP_RE = re.compile(r"https?://\S+")
MENTION_RE = re.compile(r"(?:^|[\s(])@[A-Za-z0-9][A-Za-z0-9_.-]{1,}")

RAW_MARKDOWN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bold_asterisks", re.compile(r"\*\*")),
    ("double_underscore", re.compile(r"(?<!\w)__[^_\n]+__(?!\w)")),
    ("markdown_heading", re.compile(r"^#{1,6}\s+", re.MULTILINE)),
    ("fenced_code_block", re.compile(r"```")),
    ("inline_backticks", re.compile(r"`[^`\n]+`")),
    ("markdown_link", re.compile(r"\[[^\]\n]+\]\(https?://[^\s)]+\)")),
    ("pipe_table", re.compile(r"^\s*\|.+\|\s*\n\s*\|[\s:\-|]+\|\s*$", re.MULTILINE)),
)

FIRST_COMMENT_MARKDOWN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bold_asterisks", re.compile(r"\*\*")),
    ("double_underscore", re.compile(r"(?<!\w)__[^_\n]+__(?!\w)")),
    ("markdown_heading", re.compile(r"^#{1,6}\s+", re.MULTILINE)),
    ("backticks", re.compile(r"`")),
    ("markdown_link", re.compile(r"\[[^\]\n]+\]\(https?://[^\s)]+\)")),
)


class GateRejectionError(RuntimeError):
    """Fail-closed compliance gate rejection (maps to exit code 2)."""

    def __init__(self, code: str, errors: list[str], extra: dict[str, Any] | None = None) -> None:
        self.code = code
        self.errors = errors
        self.extra = extra or {}
        super().__init__(f"{code}: {'; '.join(errors)}")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def _parse_finite_score(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GateRejectionError(
            "INVALID_MODERATOR_SCORE",
            [f"{field_name} must be a finite numeric score in [0, 100], got {type(value).__name__}."],
        )
    fval = float(value)
    if not math.isfinite(fval) or fval < 0.0 or fval > 100.0:
        raise GateRejectionError(
            "INVALID_MODERATOR_SCORE",
            [f"{field_name} must be finite and within [0, 100], got {value!r}."],
        )
    return fval


def detect_and_validate_media(media_path: Path) -> tuple[str, bytes, dict[str, Any] | None]:
    """Validate file existence, magic bytes, and Light Studio body luminance for PNG."""
    if not media_path.exists() or not media_path.is_file():
        raise GateRejectionError("MEDIA_MISSING", [f"Media file not found: {media_path}"])
    raw = media_path.read_bytes()
    if not raw:
        raise GateRejectionError("MEDIA_EMPTY", [f"Media file is empty: {media_path}"])

    suffix = media_path.suffix.lower()
    if suffix == ".png":
        if not raw.startswith(PNG_SIG):
            raise GateRejectionError(
                "INVALID_MEDIA_FORMAT",
                [f"File {media_path.name} has .png extension but invalid PNG magic bytes."],
            )
        lum_metrics = _verify_png_light_studio(media_path)
        return "image/png", raw, lum_metrics

    if suffix == ".pdf":
        if not raw.startswith(PDF_SIG):
            raise GateRejectionError(
                "INVALID_MEDIA_FORMAT",
                [f"File {media_path.name} has .pdf extension but invalid PDF magic bytes (%PDF- required)."],
            )
        if len(raw) < 64 or b"%%EOF" not in raw or b"/Page" not in raw:
            raise GateRejectionError(
                "INVALID_MEDIA_FORMAT",
                [
                    f"File {media_path.name} failed minimal PDF structural check "
                    "(requires >= 64 bytes, %%EOF trailer, and /Page marker)."
                ],
            )
        return "application/pdf", raw, None

    raise GateRejectionError(
        "INVALID_MEDIA_FORMAT",
        [f"Unsupported media extension {suffix!r}; expected .png or .pdf."],
    )


def _verify_png_light_studio(media_path: Path) -> dict[str, Any]:
    """Enforce Light Studio body luminance (ITU-R BT.709) directly on live PNG bytes."""
    if Image is None:
        raise GateRejectionError(
            "PNG_AUDIT_UNAVAILABLE",
            ["Pillow (PIL) is required to audit PNG Light Studio luminance before publishing."],
        )
    try:
        with Image.open(media_path) as img_raw:
            img = img_raw.convert("RGB")
            w, h = img.size
            if w < 100 or h < 100:
                raise GateRejectionError(
                    "INVALID_MEDIA_FORMAT",
                    [f"PNG dimensions {w}x{h} are too small for a valid infographic."],
                )
            body_crop = img.crop((int(w * 0.03), int(h * 0.23), int(w * 0.97), int(h * 0.84)))
            body_px = (
                list(body_crop.get_flattened_data())
                if hasattr(body_crop, "get_flattened_data")
                else list(body_crop.getdata())
            )
            lums = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in body_px]
            total = max(1, len(lums))
            mean_lum = round(sum(lums) / total, 1)
            bright_ratio = round(sum(1 for lum in lums if lum >= 200.0) / total, 3)
            dark_ratio = round(sum(1 for lum in lums if lum < 80.0) / total, 3)
    except GateRejectionError:
        raise
    except Exception as exc:
        raise GateRejectionError("INVALID_MEDIA_FORMAT", [f"Failed to decode PNG image: {exc}"]) from exc

    metrics = {
        "width": w,
        "height": h,
        "body_mean_luminance": mean_lum,
        "body_bright_ratio": bright_ratio,
        "body_dark_ratio": dark_ratio,
    }
    if mean_lum < 185.0 or dark_ratio > 0.25 or bright_ratio < 0.65:
        raise GateRejectionError(
            "DARK_BODY_BACKGROUND",
            [
                f"PNG failed Light Studio body luminance gate: mean={mean_lum} (min 185.0), "
                f"bright_ratio={bright_ratio} (min 0.65), dark_ratio={dark_ratio} (max 0.25)."
            ],
            extra={"luminance": metrics},
        )
    return metrics


def validate_copy_and_first_comment(
    text_path: Path,
    *,
    first_comment: str | None = None,
    mode: str = "customScheduled",
    due_at: str | None = None,
) -> tuple[str, bytes, str | None]:
    """Validate LinkedIn plain-text copy, optional native firstComment, and schedule timestamp."""
    if not text_path.exists() or not text_path.is_file():
        raise GateRejectionError("TEXT_FILE_MISSING", [f"Text file not found: {text_path}"])
    raw_bytes = text_path.read_bytes()
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GateRejectionError("INVALID_TEXT_ENCODING", [f"Text file is not valid UTF-8: {exc}"]) from exc

    cleaned = raw_text.strip()
    errors: list[str] = []
    if not cleaned:
        errors.append("LinkedIn post text is empty.")
    if len(cleaned) >= buffer_client.MAX_LINKEDIN_TEXT_CHARS:
        errors.append(
            f"LinkedIn post length is {len(cleaned)} chars (must be strictly < {buffer_client.MAX_LINKEDIN_TEXT_CHARS})."
        )
    cleaned_no_urls = URL_STRIP_RE.sub("", cleaned)
    for label, pat in RAW_MARKDOWN_PATTERNS:
        target = cleaned_no_urls if label == "double_underscore" else cleaned
        if pat.search(target):
            errors.append(f"LinkedIn post contains forbidden raw Markdown ({label}).")
    if "#VinaysTakeOnTech" not in cleaned:
        errors.append("LinkedIn post is missing mandatory #VinaysTakeOnTech hashtag.")

    cleaned_fc: str | None = None
    if first_comment is not None:
        cleaned_fc = first_comment.strip()
        if not cleaned_fc:
            errors.append("--first-comment was provided but is empty/whitespace.")
        elif len(cleaned_fc) >= 400:
            errors.append(f"--first-comment length is {len(cleaned_fc)} chars (must be strictly < 400).")
        else:
            cleaned_fc_no_urls = URL_STRIP_RE.sub("", cleaned_fc)
            for label, pat in FIRST_COMMENT_MARKDOWN_PATTERNS:
                target_fc = cleaned_fc_no_urls if label == "double_underscore" else cleaned_fc
                if pat.search(target_fc):
                    errors.append(f"--first-comment contains forbidden raw Markdown ({label}).")

    if mode == "customScheduled":
        if not due_at or buffer_client.parse_iso_datetime(due_at) is None:
            errors.append("--due-at must be a valid ISO-8601 timestamp when --mode customScheduled.")
    elif due_at is not None and str(due_at).strip() != "":
        errors.append(f"--due-at is only permitted with --mode customScheduled (got --mode {mode}).")

    if errors:
        raise GateRejectionError("COPY_VALIDATION_FAILED", errors)
    return cleaned, raw_bytes, cleaned_fc


def verify_moderator_report(
    report_path: Path,
    *,
    media_type: str,
    live_media_sha: str,
    live_text_sha: str,
    cleaned_text: str,
) -> dict[str, Any]:
    """Verify Format A (canonical PNG/PDF) OR Format B (legacy 12-slide PDF) Moderator report."""
    if not report_path.exists() or not report_path.is_file():
        raise GateRejectionError("MODERATOR_REPORT_MISSING", [f"Moderator report not found: {report_path}"])
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise GateRejectionError("MODERATOR_REPORT_INVALID", [f"Failed to parse Moderator JSON: {exc}"]) from exc

    if not isinstance(report, dict):
        raise GateRejectionError("MODERATOR_REPORT_INVALID", ["Moderator report root must be a JSON object."])

    if report.get("status") != "APPROVED":
        raise GateRejectionError(
            "MODERATOR_NOT_APPROVED",
            [f"Moderator status is {report.get('status')!r}, expected 'APPROVED'."],
        )
    if report.get("automated_pass") is not True:
        raise GateRejectionError(
            "AUTOMATED_GATE_FAILED",
            ["Moderator automated_pass must be strictly True."],
        )
    if report.get("visual_moderator_approved") is not True:
        raise GateRejectionError(
            "VISUAL_MODERATOR_NOT_APPROVED",
            ["Moderator visual_moderator_approved must be strictly True."],
        )

    for issue_key in ("layout_issues", "copy_issues"):
        val = report.get(issue_key)
        if val is not None and (not isinstance(val, list) or len(val) > 0):
            raise GateRejectionError(
                "MODERATOR_ISSUES_PRESENT",
                [f"Moderator report has non-empty/invalid {issue_key}."],
            )

    # Determine Format A (canonical) vs Format B (legacy moderator_gate.py 12-slide PDF)
    has_canonical_scores = ("visual_score" in report) or ("copy_score" in report)
    is_legacy_pdf = (
        media_type == "application/pdf"
        and (not has_canonical_scores)
        and ("pdf_sha256" in report)
        and ("pdf_pages" in report)
    )

    if has_canonical_scores:
        min_visual = 95.0 if media_type == "application/pdf" else 92.0
        if "visual_score" not in report or "copy_score" not in report:
            raise GateRejectionError(
                "MISSING_MODERATOR_SCORES",
                ["Canonical Moderator report must provide both visual_score and copy_score."],
            )
        visual_score = _parse_finite_score(report.get("visual_score"), "visual_score")
        copy_score = _parse_finite_score(report.get("copy_score"), "copy_score")
        if visual_score < min_visual:
            raise GateRejectionError(
                "MODERATOR_SCORE_TOO_LOW",
                [f"visual_score {visual_score} < {min_visual} minimum for {media_type}."],
            )
        if copy_score < 90.0:
            raise GateRejectionError(
                "MODERATOR_SCORE_TOO_LOW",
                [f"copy_score {copy_score} < 90.0 minimum."],
            )
        fmt = "canonical"
    elif is_legacy_pdf:
        pages = report.get("pdf_pages")
        if isinstance(pages, bool) or not isinstance(pages, int) or pages < 10:
            raise GateRejectionError(
                "LEGACY_PDF_PAGES_TOO_LOW",
                [f"Legacy PDF report pdf_pages must be an integer >= 10, got {pages!r}."],
            )
        notes = str(report.get("visual_moderator_notes") or report.get("moderator_notes") or "")
        matches = [int(m.group(1)) for m in LEGACY_SCORE_RE.finditer(notes)]
        if not matches or not all(95 <= sc <= 100 for sc in matches):
            raise GateRejectionError(
                "LEGACY_PDF_SCORE_MISSING",
                [
                    "Legacy PDF report notes must contain explicit Moderator score(s) all within 95..100/100 "
                    f"(found: {matches})."
                ],
            )
        if not URL_RE.search(cleaned_text):
            raise GateRejectionError(
                "COPY_VALIDATION_FAILED",
                ["Legacy PDF post copy must include a primary https:// source URL."],
            )
        if not MENTION_RE.search(cleaned_text):
            raise GateRejectionError(
                "COPY_VALIDATION_FAILED",
                ["Legacy PDF post copy must include at least one verified @mention."],
            )
        fmt = "legacy_pdf"
    else:
        raise GateRejectionError(
            "MISSING_MODERATOR_SCORES",
            ["Moderator report lacks valid canonical scores (visual_score/copy_score) or legacy PDF metadata."],
        )

    # Uniformly enforce moderator_score >= 90 across BOTH Format A and Format B whenever present
    if report.get("moderator_score") is not None:
        mod_score = _parse_finite_score(report.get("moderator_score"), "moderator_score")
        if mod_score < 90.0:
            raise GateRejectionError(
                "MODERATOR_SCORE_TOO_LOW",
                [f"moderator_score {mod_score} < 90.0 minimum."],
            )

    # Live raw-byte SHA-256 checks
    if media_type == "application/pdf":
        expected_media_sha = str(report.get("pdf_sha256") or report.get("media_sha256") or "").strip().lower()
    else:
        expected_media_sha = str(report.get("image_sha256") or report.get("media_sha256") or "").strip().lower()

    if not expected_media_sha or expected_media_sha != live_media_sha:
        raise GateRejectionError(
            "MEDIA_SHA256_MISMATCH",
            [
                f"Media file SHA-256 mismatch (expected {expected_media_sha[:12] or 'MISSING'}..., "
                f"live {live_media_sha[:12]}...). Re-run Moderator after any edit."
            ],
        )

    expected_text_sha = str(report.get("text_sha256") or "").strip().lower()
    if fmt == "canonical":
        if not expected_text_sha or expected_text_sha != live_text_sha:
            raise GateRejectionError(
                "TEXT_SHA256_MISMATCH",
                [
                    f"Post text SHA-256 mismatch (expected {expected_text_sha[:12] or 'MISSING'}..., "
                    f"live {live_text_sha[:12]}...). Re-run Moderator after any copy edit."
                ],
            )
    elif expected_text_sha and expected_text_sha != live_text_sha:
        raise GateRejectionError(
            "TEXT_SHA256_MISMATCH",
            [
                f"Post text SHA-256 mismatch (expected {expected_text_sha[:12]}..., "
                f"live {live_text_sha[:12]}...)."
            ],
        )

    return {"format": fmt, "report": report}


def run_locked_publish(
    *,
    channel_id: str,
    text_file: Path,
    media_path: Path,
    moderator_report: Path,
    mode: str = "customScheduled",
    due_at: str | None = None,
    alt_text: str = "",
    doc_title: str = "",
    first_comment: str | None = None,
    org_id: str = buffer_client.DEFAULT_ORG_ID,
    mutex_state: Path = Path("state/publish_mutex.json"),
    now_utc: datetime | None = None,
    no_live_buffer_mutex: bool = False,
    wait_delivery: bool = False,
    dry_run: bool = False,
    client: buffer_client.BufferClient | None = None,
    lane: str | None = None,
    auto_defer: bool = False,
) -> dict[str, Any]:
    """Execute all 6 fail-closed compliance gates and (unless --dry-run) upload & publish via Buffer."""
    now_dt = buffer_client.ensure_utc_datetime(now_utc)

    # Gate 3: Media magic bytes & Light Studio body luminance check (for PNG)
    media_type, media_bytes, luminance = detect_and_validate_media(media_path)
    live_media_sha = _sha256_bytes(media_bytes)

    # Gate 4: Plain-text LinkedIn copy, native firstComment & schedule validation
    cleaned_text, text_bytes, cleaned_fc = validate_copy_and_first_comment(
        text_file,
        first_comment=first_comment,
        mode=mode,
        due_at=due_at,
    )
    live_text_sha = _sha256_bytes(text_bytes)

    # Gates 1 & 2: Moderator JSON + Live Raw-Byte SHA-256 verification
    mod_verified = verify_moderator_report(
        moderator_report,
        media_type=media_type,
        live_media_sha=live_media_sha,
        live_text_sha=live_text_sha,
        cleaned_text=cleaned_text,
    )

    # Gate 5: Cross-Agent Publish Mutex check BEFORE any TUS upload or createPost
    headline = publish_mutex.extract_headline(cleaned_text)
    urls = publish_mutex.extract_urls(cleaned_text)
    primary_url = urls[0] if urls else ""

    use_live_mutex = (not no_live_buffer_mutex) and (
        client is not None or bool(os.environ.get("BUFFER_API_KEY", "").strip())
    )
    buf_client: buffer_client.BufferClient | None = client
    if use_live_mutex and buf_client is None:
        buf_client = buffer_client.BufferClient(org_id=org_id)

    mutex_res = publish_mutex.check_publish_allowed(
        channel_id=channel_id,
        topic=headline,
        url=primary_url,
        extra_text=cleaned_text,
        mode=mode,
        due_at=due_at,
        now_utc=now_dt,
        state_path=mutex_state,
        client=buf_client,
        use_live_buffer=use_live_mutex,
        lane=lane,
        allow_defer=True if auto_defer else None,
    )
    resolved_from_mutex = mutex_res.get("lane") if isinstance(mutex_res, dict) else None
    effective_lane = (
        resolved_from_mutex
        if resolved_from_mutex in ("cyber_intel", "product_release", "netsec_comparator")
        else lane
    )
    effective_mode = mode
    effective_due_at = due_at
    deferred_to_slot = False
    if not mutex_res.get("allowed"):
        rec_slot_utc = mutex_res.get("recommended_slot_utc")
        if (
            auto_defer
            and mode == "shareNow"
            and mutex_res.get("status") == "DEFER_TO_SLOT"
            and isinstance(rec_slot_utc, str)
            and buffer_client.parse_iso_datetime(rec_slot_utc) is not None
        ):
            effective_mode = "customScheduled"
            effective_due_at = rec_slot_utc.strip()
            deferred_to_slot = True
        else:
            raise GateRejectionError(
                "MUTEX_BLOCKED",
                list(mutex_res.get("reasons") or [str(mutex_res.get("summary") or "Blocked by publish_mutex")]),
                extra={"mutex_status": mutex_res},
            )

    resolved_alt = (alt_text.strip() or headline or "Vinay's Take on Tech infographic")[:995]
    resolved_doc_title = (
        doc_title.strip()
        or re.sub(r"[_\-]+", " ", media_path.stem).strip()
        or "Vinay Upadhyay Architectural Blueprint"
    )

    # Gate 6a: --dry-run (ZERO TUS upload, ZERO createPost, ZERO publish_mutex writes)
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "channel_id": channel_id,
            "mode": effective_mode,
            "requested_mode": mode,
            "due_at": effective_due_at,
            "lane": effective_lane,
            "deferred_to_slot": deferred_to_slot,
            "recommended_slot_utc": mutex_res.get("recommended_slot_utc"),
            "recommended_slot_ast": mutex_res.get("recommended_slot_ast"),
            "media_type": media_type,
            "media_sha256": live_media_sha,
            "text_sha256": live_text_sha,
            "moderator_format": mod_verified["format"],
            "luminance": luminance,
            "mutex_status": mutex_res,
            "first_comment_attached": bool(cleaned_fc),
            "alt_text": resolved_alt if media_type != "application/pdf" else None,
            "doc_title": resolved_doc_title if media_type == "application/pdf" else None,
        }

    # Gate 5b (Rule 21): Unified Cross-Channel Master Publish Ledger check BEFORE any TUS upload or createPost
    import master_ledger as _ml
    if not dry_run:
        try:
            _ml.enforce_master_ledger(
                channel_id=channel_id,
                text=cleaned_text,
                due_at_utc=effective_due_at,
                agent=effective_lane or "universal_locked_publish",
                urls=[primary_url] if primary_url else None,
                first_comment=cleaned_fc or "",
            )
        except _ml.MasterLedgerCollisionError as _exc:
            raise GateRejectionError(
                f"MASTER_LEDGER_{_exc.code}",
                [_exc.reason],
                extra={"master_ledger": _exc.details},
            ) from _exc

    # Gate 6b: Live/Mock Buffer TUS upload + createPost + record_publish
    if buf_client is None:
        buf_client = buffer_client.BufferClient(org_id=org_id)

    asset = buf_client.upload_tus_media(media_path, media_type)
    asset_id = str(asset["id"])
    if media_type == "application/pdf":
        assets_payload: dict[str, Any] = {
            "document": {
                "id": asset_id,
                "title": resolved_doc_title,
            }
        }
    else:
        assets_payload = {
            "image": {
                "id": asset_id,
                "metadata": {"altText": resolved_alt},
            }
        }

    post = buf_client.create_post(
        channel_id=channel_id,
        text=cleaned_text,
        mode=effective_mode,
        due_at=effective_due_at,
        assets=assets_payload,
        first_comment=cleaned_fc,
    )
    post_id = str(post.get("id") or "")

    record_dt = (
        buffer_client.parse_iso_datetime(effective_due_at)
        if (effective_mode == "customScheduled" and effective_due_at)
        else now_dt
    )
    mutex_record = publish_mutex.record_publish(
        channel_id=channel_id,
        topic=headline,
        url=primary_url,
        post_id=post_id,
        mode=effective_mode,
        published_at_utc=record_dt or now_dt,
        state_path=mutex_state,
        extra_text=cleaned_text,
        lane=effective_lane,
    )
    if post_id:
        _ml.record_master_ledger(
            post_id=post_id,
            channel_id=channel_id,
            text=cleaned_text,
            due_at_utc=post.get("dueAt") or post.get("sentAt") or effective_due_at,
            agent=effective_lane or "universal_locked_publish",
            status=str(post.get("status") or ("sent" if effective_mode == "shareNow" else "scheduled")),
            urls=[primary_url] if primary_url else None,
            media_type=media_type,
            first_comment=cleaned_fc or "",
        )

    delivery: dict[str, Any] | None = None
    if wait_delivery and effective_mode == "shareNow" and post_id:
        delivery = buf_client.wait_for_post_delivery(post_id)

    return {
        "ok": True,
        "dry_run": False,
        "channel_id": channel_id,
        "mode": effective_mode,
        "requested_mode": mode,
        "due_at": effective_due_at,
        "lane": effective_lane,
        "deferred_to_slot": deferred_to_slot,
        "recommended_slot_utc": mutex_res.get("recommended_slot_utc"),
        "recommended_slot_ast": mutex_res.get("recommended_slot_ast"),
        "media_type": media_type,
        "media_sha256": live_media_sha,
        "text_sha256": live_text_sha,
        "moderator_format": mod_verified["format"],
        "luminance": luminance,
        "mutex_status": mutex_res,
        "mutex_recorded": mutex_record,
        "first_comment_attached": bool(cleaned_fc),
        "asset": asset,
        "post": post,
        "delivery": delivery,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Universal SHA-256 Hard-Locked Buffer Publisher Wrapper (F13)"
    )
    parser.add_argument("--channel-id", required=True, help="Target Buffer channel ID.")
    parser.add_argument("--text-file", type=Path, required=True, help="UTF-8 plain-text LinkedIn post copy.")
    parser.add_argument("--media-path", type=Path, required=True, help="Local PNG infographic or PDF deck path.")
    parser.add_argument("--moderator-report", type=Path, required=True, help="Sealed APPROVED Moderator JSON report.")
    parser.add_argument(
        "--mode",
        choices=["customScheduled", "shareNow", "addToQueue", "shareNext"],
        default="customScheduled",
        help="Buffer share mode (default: customScheduled).",
    )
    parser.add_argument("--due-at", default=None, help="ISO-8601 schedule timestamp (required for customScheduled).")
    parser.add_argument("--alt-text", default="", help="Accessibility alt text for PNG uploads.")
    parser.add_argument("--doc-title", default="", help="Document title for PDF carousel uploads.")
    parser.add_argument("--first-comment", default=None, help="Optional native LinkedIn firstComment (<400 chars).")
    parser.add_argument("--org-id", default=buffer_client.DEFAULT_ORG_ID, help="Buffer organization ID.")
    parser.add_argument(
        "--mutex-state",
        type=Path,
        default=Path("state/publish_mutex.json"),
        help="Path to publish_mutex.json state file.",
    )
    parser.add_argument("--now-utc", default=None, help="Optional ISO-8601 UTC timestamp override.")
    parser.add_argument(
        "--no-live-buffer-mutex",
        action="store_true",
        help="Skip live Buffer lookup during mutex check (uses local mutex state only).",
    )
    parser.add_argument(
        "--lane",
        choices=list(publish_mutex.VALID_LANES),
        default=None,
        help="Optional F19 Smart Company Page lane (enables dedicated daily quotas & DEFER_TO_SLOT reporting).",
    )
    parser.add_argument(
        "--auto-defer",
        action="store_true",
        help="When publish_mutex returns DEFER_TO_SLOT for shareNow, auto-upgrade to customScheduled at recommended_slot_utc.",
    )
    parser.add_argument(
        "--wait-delivery",
        action="store_true",
        help="Poll Buffer post status after shareNow until delivered.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify all 6 gates without uploading media, creating posts, or writing publish_mutex.json.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    now_dt: datetime | None = None
    if args.now_utc:
        now_dt = buffer_client.parse_iso_datetime(args.now_utc)
        if now_dt is None:
            print(
                json.dumps(
                    {"ok": False, "code": "INVALID_TIMESTAMP", "errors": [f"Invalid --now-utc: {args.now_utc}"]},
                    allow_nan=False,
                ),
                file=sys.stderr,
            )
            return 2

    try:
        res = run_locked_publish(
            channel_id=args.channel_id,
            text_file=args.text_file,
            media_path=args.media_path,
            moderator_report=args.moderator_report,
            mode=args.mode,
            due_at=args.due_at,
            alt_text=args.alt_text,
            doc_title=args.doc_title,
            first_comment=args.first_comment,
            org_id=args.org_id,
            mutex_state=args.mutex_state,
            now_utc=now_dt,
            no_live_buffer_mutex=args.no_live_buffer_mutex,
            wait_delivery=args.wait_delivery,
            dry_run=args.dry_run,
            lane=args.lane,
            auto_defer=args.auto_defer,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except GateRejectionError as exc:
        payload: dict[str, Any] = {
            "ok": False,
            "code": exc.code,
            "errors": [buffer_client.sanitize_secret_text(e) for e in exc.errors],
        }
        if exc.extra:
            payload.update(exc.extra)
        print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False), file=sys.stderr)
        return 2
    except Exception as exc:
        safe_err = buffer_client.sanitize_secret_text(str(exc))
        print(
            json.dumps({"ok": False, "code": "RUNTIME_ERROR", "errors": [safe_err]}, allow_nan=False),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
