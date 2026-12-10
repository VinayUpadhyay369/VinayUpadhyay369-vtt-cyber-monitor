#!/usr/bin/env python3
"""SHA-256 Sealed Staging Vault Promoter (Feature F4).

Discovers pre-moderated post bundles in `staging_vault/<channel>/<slug>/manifest.json`,
enforces 6 fail-closed verification gates (schema & magic bytes, plain-text copy,
live SHA-256 integrity, dual-format Moderator approval & score floors, dynamic
Buffer organization scheduled-post cap + slot spacing, and Publish Mutex dedupe),
and promotes verified bundles to Buffer via TUS + `createPost`.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

if __package__:
    from . import buffer_client, publish_mutex
else:
    _SCRIPT_DIR = str(Path(__file__).resolve().parent)
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    import buffer_client  # type: ignore[no-redef]
    import publish_mutex  # type: ignore[no-redef]

UTC_TZ = buffer_client.UTC_TZ
AST_TZ = buffer_client.AST_TZ
PERSONAL_CHANNEL_ID = buffer_client.PERSONAL_CHANNEL_ID
COMPANY_CHANNEL_ID = buffer_client.COMPANY_CHANNEL_ID

REQUIRED_MANIFEST_FIELDS = (
    "channel_id",
    "due_at_ast",
    "pillar",
    "text_file",
    "media_file",
    "media_type",
    "moderator_report_file",
    "expected_media_sha256",
    "expected_text_sha256",
)

SUPPORTED_MEDIA_TYPES = ("image/png", "application/pdf")
MIN_VISUAL_SCORE_PNG = 92
MIN_VISUAL_SCORE_PDF = 95
MIN_COPY_SCORE = 90
MIN_MODERATOR_SCORE = 90
MIN_LEGACY_PDF_PAGES = 10
MIN_LEAD_MINUTES = 5
SLOT_COLLISION_MINUTES = 30.0

_MD_HEADING_RE = re.compile(r"(?m)^#{1,6}\s+")
_LEGACY_SCORE_RE = re.compile(r"(?<![A-Za-z0-9_])(-?\d+)\s*/\s*100\b")
_HTTPS_URL_RE = re.compile(r"https://[^\s)\]>\"']+")


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest().lower()


def _is_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    return math.isfinite(float(value))


def _is_valid_score(value: Any) -> bool:
    if not _is_number(value):
        return False
    score = float(value)
    return 0.0 <= score <= 100.0


def _resolve_bundle_file(bundle_dir: Path, raw_rel: str) -> Path | None:
    if not raw_rel or not isinstance(raw_rel, str) or "\x00" in raw_rel:
        return None
    try:
        candidate = Path(raw_rel)
        resolved = candidate.resolve() if candidate.is_absolute() else (bundle_dir / candidate).resolve()
        resolved.relative_to(bundle_dir.resolve())
    except (ValueError, OSError):
        return None
    return resolved


def validate_plain_text_copy(text: str, *, require_url_and_mention: bool = False) -> list[str]:
    """Validate VTT LinkedIn plain-text copy rules."""
    errors: list[str] = []
    if not text or not text.strip():
        errors.append("Post text is empty")
        return errors
    if len(text) >= buffer_client.MAX_LINKEDIN_TEXT_CHARS:
        errors.append(
            f"Post text length {len(text)} >= {buffer_client.MAX_LINKEDIN_TEXT_CHARS} LinkedIn limit"
        )
    if "**" in text:
        errors.append("Raw Markdown bold ('**') detected in LinkedIn copy")
    if "```" in text:
        errors.append("Raw Markdown code fence ('```') detected in LinkedIn copy")
    if _MD_HEADING_RE.search(text):
        errors.append("Raw Markdown heading ('# ...') detected in LinkedIn copy")
    if "#VinaysTakeOnTech" not in text:
        errors.append("Mandatory brand hashtag '#VinaysTakeOnTech' missing from copy")
    if require_url_and_mention:
        if not _HTTPS_URL_RE.search(text):
            errors.append("Legacy PDF copy check requires at least one primary https:// URL")
        if "@" not in text:
            errors.append("Legacy PDF copy check requires at least one @mention")
    return errors


def verify_bundle_offline(manifest_path: Path) -> tuple[bool, str, str, dict[str, Any]]:
    """Run Gates 1-4 (schema, magic bytes, plain-text, SHA-256, Moderator report).

    Returns `(ok, error_code, error_message, verified_context)`.
    """
    bundle_dir = manifest_path.parent
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, "INVALID_MANIFEST", f"Cannot parse manifest.json: {exc}", {}

    if not isinstance(manifest, dict):
        return False, "INVALID_MANIFEST", "manifest.json root must be a JSON object", {}

    # Gate 1: Schema & media magic bytes
    for field in REQUIRED_MANIFEST_FIELDS:
        val = manifest.get(field)
        if not isinstance(val, str) or not val.strip():
            return False, "INVALID_SCHEMA", f"Missing or empty required manifest field '{field}'", {}

    media_type = manifest["media_type"].strip().lower()
    if media_type not in SUPPORTED_MEDIA_TYPES:
        return (
            False,
            "UNSUPPORTED_MEDIA_TYPE",
            f"media_type '{media_type}' not in {SUPPORTED_MEDIA_TYPES}",
            {},
        )

    doc_title = manifest.get("doc_title")
    if media_type == "application/pdf":
        if not isinstance(doc_title, str) or not doc_title.strip():
            return False, "MISSING_DOC_TITLE", "application/pdf bundle requires non-empty doc_title", {}

    due_dt = buffer_client.parse_iso_datetime(manifest["due_at_ast"])
    if due_dt is None:
        return False, "INVALID_DUE_AT", f"Unparseable due_at_ast: {manifest['due_at_ast']!r}", {}

    text_path = _resolve_bundle_file(bundle_dir, manifest["text_file"])
    media_path = _resolve_bundle_file(bundle_dir, manifest["media_file"])
    report_path = _resolve_bundle_file(bundle_dir, manifest["moderator_report_file"])

    if text_path is None or not text_path.is_file():
        return False, "MISSING_TEXT_FILE", f"text_file not found: {manifest['text_file']}", {}
    if media_path is None or not media_path.is_file():
        return False, "MISSING_MEDIA_FILE", f"media_file not found: {manifest['media_file']}", {}
    if report_path is None or not report_path.is_file():
        return (
            False,
            "MISSING_MODERATOR_REPORT",
            f"moderator_report_file not found: {manifest['moderator_report_file']}",
            {},
        )

    try:
        media_bytes = media_path.read_bytes()
    except OSError as exc:
        return False, "MISSING_MEDIA_FILE", f"Cannot read media_file: {exc}", {}
    if not media_bytes:
        return False, "EMPTY_MEDIA_FILE", f"Media file is empty: {media_path.name}", {}
    if media_type == "image/png" and not media_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return False, "INVALID_MAGIC_BYTES", f"{media_path.name} failed PNG magic-byte check", {}
    if media_type == "application/pdf" and not media_bytes.startswith(b"%PDF-"):
        return False, "INVALID_MAGIC_BYTES", f"{media_path.name} failed PDF magic-byte check", {}

    try:
        text_bytes = text_path.read_bytes()
    except OSError as exc:
        return False, "MISSING_TEXT_FILE", f"Cannot read text_file: {exc}", {}
    try:
        text_str = text_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        return False, "INVALID_TEXT_ENCODING", f"text_file is not valid UTF-8: {exc}", {}

    # Gate 2: Plain-text copy rules
    copy_errors = validate_plain_text_copy(text_str)
    if copy_errors:
        return False, "COPY_POLICY_VIOLATION", "; ".join(copy_errors), {}

    # Gate 3: Live SHA-256 tamper-proof verification against manifest
    live_media_sha = _sha256_bytes(media_bytes)
    live_text_sha = _sha256_bytes(text_bytes)
    exp_media_sha = manifest["expected_media_sha256"].strip().lower()
    exp_text_sha = manifest["expected_text_sha256"].strip().lower()

    if live_media_sha != exp_media_sha:
        return (
            False,
            "MEDIA_SHA256_MISMATCH",
            f"Media SHA-256 mismatch: live={live_media_sha[:12]} != expected={exp_media_sha[:12]}",
            {},
        )
    if live_text_sha != exp_text_sha:
        return (
            False,
            "TEXT_SHA256_MISMATCH",
            f"Text SHA-256 mismatch: live={live_text_sha[:12]} != expected={exp_text_sha[:12]}",
            {},
        )

    # Gate 4: Dual-format Moderator report verification (zero bypass)
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, "INVALID_MODERATOR_REPORT", f"Cannot parse moderator report JSON: {exc}", {}
    if not isinstance(report, dict):
        return False, "INVALID_MODERATOR_REPORT", "Moderator report must be a JSON object", {}

    if report.get("status") != "APPROVED":
        return (
            False,
            "MODERATOR_NOT_APPROVED",
            f"Moderator status must be 'APPROVED' (got {report.get('status')!r})",
            {},
        )
    if report.get("automated_pass") is not True:
        return False, "AUTOMATED_GATE_FAILED", "Moderator automated_pass must be true", {}
    if report.get("visual_moderator_approved") is not True:
        return (
            False,
            "VISUAL_MODERATOR_NOT_APPROVED",
            "Moderator visual_moderator_approved must be true",
            {},
        )
    layout_issues = report.get("layout_issues")
    copy_issues = report.get("copy_issues")
    if not (layout_issues is None or (isinstance(layout_issues, list) and len(layout_issues) == 0)):
        detail = (
            f"{len(layout_issues)} layout_issues"
            if isinstance(layout_issues, list)
            else f"invalid layout_issues type ({type(layout_issues).__name__})"
        )
        return False, "LAYOUT_ISSUES_PRESENT", f"Moderator reported {detail}", {}
    if not (copy_issues is None or (isinstance(copy_issues, list) and len(copy_issues) == 0)):
        detail = (
            f"{len(copy_issues)} copy_issues"
            if isinstance(copy_issues, list)
            else f"invalid copy_issues type ({type(copy_issues).__name__})"
        )
        return False, "COPY_ISSUES_PRESENT", f"Moderator reported {detail}", {}

    # Moderator report media SHA-256 binding
    if media_type == "application/pdf":
        rep_media_sha = str(report.get("pdf_sha256") or report.get("media_sha256") or "").strip().lower()
    else:
        rep_media_sha = str(report.get("image_sha256") or report.get("media_sha256") or "").strip().lower()

    if not rep_media_sha:
        return False, "REPORT_MEDIA_SHA_MISSING", "Moderator report missing media SHA-256 hash", {}
    if rep_media_sha != live_media_sha:
        return (
            False,
            "REPORT_MEDIA_SHA_MISMATCH",
            f"Moderator report media SHA-256 mismatch: report={rep_media_sha[:12]} != live={live_media_sha[:12]}",
            {},
        )

    # Moderator report text SHA-256 binding
    rep_text_sha = report.get("text_sha256")
    if rep_text_sha is not None and str(rep_text_sha).strip():
        if str(rep_text_sha).strip().lower() != live_text_sha:
            return (
                False,
                "REPORT_TEXT_SHA_MISMATCH",
                "Moderator report text_sha256 does not match live post.txt",
                {},
            )
    elif media_type == "image/png":
        return False, "REPORT_TEXT_SHA_MISSING", "PNG moderator report must include text_sha256", {}

    # Score floor enforcement (canonical format vs legacy moderator_gate.py PDF format)
    min_visual = MIN_VISUAL_SCORE_PDF if media_type == "application/pdf" else MIN_VISUAL_SCORE_PNG
    has_canonical_keys = ("visual_score" in report) or ("copy_score" in report)

    if has_canonical_keys:
        v_score = report.get("visual_score")
        c_score = report.get("copy_score")
        if not (_is_valid_score(v_score) and _is_valid_score(c_score)):
            return (
                False,
                "INVALID_MODERATOR_SCORES",
                "Both visual_score and copy_score must be finite numbers in [0, 100]",
                {},
            )
        if float(v_score) < min_visual:
            return (
                False,
                "VISUAL_SCORE_TOO_LOW",
                f"visual_score {v_score} < required floor {min_visual} for {media_type}",
                {},
            )
        if float(c_score) < MIN_COPY_SCORE:
            return (
                False,
                "COPY_SCORE_TOO_LOW",
                f"copy_score {c_score} < required floor {MIN_COPY_SCORE}",
                {},
            )
        mod_score = report.get("moderator_score")
        if mod_score is not None:
            if not _is_valid_score(mod_score):
                return (
                    False,
                    "INVALID_MODERATOR_SCORES",
                    f"moderator_score must be a finite number in [0, 100] (got {mod_score!r})",
                    {},
                )
            if float(mod_score) < MIN_MODERATOR_SCORE:
                return (
                    False,
                    "MODERATOR_SCORE_TOO_LOW",
                    f"moderator_score {mod_score} < required floor {MIN_MODERATOR_SCORE}",
                    {},
                )
        verified_scores = {
            "format": "canonical",
            "visual_score": float(v_score),
            "copy_score": float(c_score),
        }
    elif (
        media_type == "application/pdf"
        and "pdf_sha256" in report
        and "pdf_pages" in report
    ):
        # Legacy moderator_gate.py PDF format: strict page count + explicit >=95/100 note score
        raw_pages = report.get("pdf_pages")
        if not _is_number(raw_pages) or int(raw_pages) < MIN_LEGACY_PDF_PAGES:
            return (
                False,
                "LEGACY_PDF_PAGES_TOO_LOW",
                f"Legacy PDF moderator report requires pdf_pages >= {MIN_LEGACY_PDF_PAGES} (got {raw_pages!r})",
                {},
            )
        notes = str(report.get("visual_moderator_notes") or report.get("moderator_notes") or "")
        match = _LEGACY_SCORE_RE.search(notes)
        if not match:
            return (
                False,
                "LEGACY_PDF_SCORE_MISSING",
                "Legacy PDF moderator report must include explicit '<score>/100' in visual_moderator_notes",
                {},
            )
        parsed_score = int(match.group(1))
        if not (0 <= parsed_score <= 100):
            return (
                False,
                "INVALID_MODERATOR_SCORES",
                f"Legacy PDF visual score {parsed_score}/100 out of valid [0, 100] range",
                {},
            )
        if parsed_score < MIN_VISUAL_SCORE_PDF:
            return (
                False,
                "VISUAL_SCORE_TOO_LOW",
                f"Legacy PDF visual score {parsed_score}/100 < required floor {MIN_VISUAL_SCORE_PDF}/100",
                {},
            )
        legacy_copy_errs = validate_plain_text_copy(text_str, require_url_and_mention=True)
        if legacy_copy_errs:
            return False, "COPY_POLICY_VIOLATION", "; ".join(legacy_copy_errs), {}
        verified_scores = {
            "format": "legacy_moderator_gate_pdf",
            "visual_score": parsed_score,
            "pdf_pages": int(raw_pages),
        }
    else:
        return (
            False,
            "MISSING_MODERATOR_SCORES",
            "Moderator report missing required visual_score/copy_score fields",
            {},
        )

    context = {
        "manifest": manifest,
        "manifest_path": manifest_path,
        "bundle_slug": bundle_dir.name,
        "channel_id": manifest["channel_id"].strip(),
        "due_at_ast": manifest["due_at_ast"].strip(),
        "due_utc": due_dt,
        "pillar": manifest["pillar"].strip(),
        "media_type": media_type,
        "media_path": media_path,
        "text_path": text_path,
        "text": text_str,
        "alt_text": str(manifest.get("alt_text") or manifest["pillar"]).strip(),
        "doc_title": doc_title.strip() if isinstance(doc_title, str) else None,
        "first_comment": (
            str(manifest["first_comment"]).strip()
            if isinstance(manifest.get("first_comment"), str) and manifest["first_comment"].strip()
            else None
        ),
        "live_media_sha": live_media_sha,
        "live_text_sha": live_text_sha,
        "scores": verified_scores,
    }
    return True, "", "", context


def _discover_manifests(vault_dir: Path, channel_filter: str) -> list[Path]:
    if not vault_dir.is_dir():
        return []
    subdirs = ("personal", "company") if channel_filter == "all" else (channel_filter,)
    found: list[Path] = []
    for sub in subdirs:
        sub_path = vault_dir / sub
        if not sub_path.is_dir():
            continue
        for manifest_path in sorted(sub_path.glob("*/manifest.json")):
            if manifest_path.is_file():
                found.append(manifest_path)
    return found


def promote_staged_bundles(
    *,
    vault_dir: Path = Path("staging_vault"),
    channel_filter: str = "all",
    mutex_state: Path = Path("state/publish_mutex.json"),
    now_utc: datetime | None = None,
    max_promote: int = 10,
    dry_run: bool = False,
    client: buffer_client.BufferClient | None = None,
) -> dict[str, Any]:
    """Scan, verify, and promote SHA-256 sealed staging bundles to Buffer."""
    now = buffer_client.ensure_utc_datetime(now_utc)
    buf = client or buffer_client.BufferClient()

    org_limits = buf.get_organization_limits()
    raw_limit = org_limits.get("scheduledPosts")
    org_scheduled_limit = int(raw_limit) if raw_limit is not None else 5000

    manifest_paths = _discover_manifests(Path(vault_dir), channel_filter)
    promoted: list[dict[str, Any]] = []
    would_promote: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []

    pending_candidates: list[tuple[datetime, str, Path]] = []

    for mpath in manifest_paths:
        slug = mpath.parent.name
        try:
            raw_manifest = json.loads(mpath.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            blocked.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "code": "INVALID_MANIFEST",
                    "reason": f"Cannot parse manifest.json: {exc}",
                }
            )
            continue
        if not isinstance(raw_manifest, dict):
            blocked.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "code": "INVALID_MANIFEST",
                    "reason": "manifest.json root must be a JSON object",
                }
            )
            continue

        if raw_manifest.get("promoted_post_id"):
            skipped.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "code": "ALREADY_PROMOTED",
                    "promoted_post_id": raw_manifest.get("promoted_post_id"),
                }
            )
            continue

        due_dt = buffer_client.parse_iso_datetime(raw_manifest.get("due_at_ast"))
        if due_dt is None:
            blocked.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "code": "INVALID_DUE_AT",
                    "reason": f"Missing or unparseable due_at_ast: {raw_manifest.get('due_at_ast')!r}",
                }
            )
            continue

        if due_dt <= now + timedelta(minutes=MIN_LEAD_MINUTES):
            skipped.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "code": "EXPIRED_SLOT",
                    "due_at_ast": raw_manifest.get("due_at_ast"),
                }
            )
            continue

        pending_candidates.append((due_dt, str(mpath), mpath))

    pending_candidates.sort(key=lambda item: (item[0], item[1]))

    # Lazily cached per-channel live Buffer state
    channel_history_cache: dict[str, list[dict[str, Any]]] = {}
    channel_scheduled_counts: dict[str, int] = {}

    def _ensure_channel_cache(ch_id: str) -> None:
        if ch_id in channel_history_cache:
            return
        sched = buf.list_posts(ch_id, ["scheduled"], first=100, sort_field="dueAt", direction="asc")
        sent = buf.list_posts(ch_id, ["sent"], first=50, sort_field="dueAt", direction="desc")
        drafts = buf.list_posts(ch_id, ["draft"], first=50, sort_field="createdAt", direction="desc")
        channel_scheduled_counts[ch_id] = len(sched)
        combined: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for post in sched + sent + drafts:
            pid = str(post.get("id") or "")
            if pid and pid in seen_ids:
                continue
            if pid:
                seen_ids.add(pid)
            combined.append(post)
        channel_history_cache[ch_id] = combined

    promoted_this_run = 0

    for _, _, mpath in pending_candidates:
        slug = mpath.parent.name
        ok, err_code, err_msg, ctx = verify_bundle_offline(mpath)
        if not ok:
            blocked.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "code": err_code,
                    "reason": err_msg,
                }
            )
            continue

        ch_id = ctx["channel_id"]
        _ensure_channel_cache(ch_id)

        if promoted_this_run >= max_promote:
            skipped.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "code": "MAX_PROMOTE_REACHED",
                    "reason": f"Reached --max-promote={max_promote} cap for this run",
                }
            )
            continue

        # Gate 5a: Dynamic Organization scheduledPosts cap
        if channel_scheduled_counts[ch_id] >= org_scheduled_limit:
            skipped.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "channel_id": ch_id,
                    "code": "SCHEDULED_LIMIT_REACHED",
                    "reason": (
                        f"Channel {ch_id} has {channel_scheduled_counts[ch_id]} scheduled posts "
                        f"(org limit: {org_scheduled_limit})"
                    ),
                }
            )
            continue

        # Gate 5b: Live slot collision within +/-30m
        due_utc = ctx["due_utc"]
        slot_taken_id: str | None = None
        for existing in channel_history_cache[ch_id]:
            if existing.get("status") != "scheduled":
                continue
            ex_due = buffer_client.parse_iso_datetime(existing.get("dueAt"))
            if ex_due is None:
                continue
            if abs((ex_due - due_utc).total_seconds()) / 60.0 < SLOT_COLLISION_MINUTES:
                slot_taken_id = str(existing.get("id") or "scheduled")
                break
        if slot_taken_id is not None:
            skipped.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "channel_id": ch_id,
                    "due_at_ast": ctx["due_at_ast"],
                    "code": "SLOT_ALREADY_OCCUPIED",
                    "reason": f"Existing scheduled post {slot_taken_id} within 30m of {ctx['due_at_ast']}",
                }
            )
            continue

        # Gate 6: Publish Mutex cross-bucket deduplication
        headline = publish_mutex.extract_headline(ctx["text"])
        extracted_urls = publish_mutex.extract_urls(ctx["text"])
        primary_url = extracted_urls[0] if extracted_urls else ""
        mutex_result = publish_mutex.check_publish_allowed(
            channel_id=ch_id,
            topic=headline,
            url=primary_url,
            extra_text=ctx["text"],
            mode="customScheduled",
            due_at=ctx["due_at_ast"],
            now_utc=now,
            state_path=Path(mutex_state),
            buffer_posts=channel_history_cache[ch_id],
            use_live_buffer=False,
        )
        if not mutex_result["allowed"]:
            blocked.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "channel_id": ch_id,
                    "code": "MUTEX_BLOCKED",
                    "reason": mutex_result["summary"],
                }
            )
            continue

        if dry_run:
            would_promote.append(
                {
                    "bundle": slug,
                    "manifest_path": str(mpath),
                    "channel_id": ch_id,
                    "due_at_ast": ctx["due_at_ast"],
                    "pillar": ctx["pillar"],
                    "media_type": ctx["media_type"],
                    "scores": ctx["scores"],
                    "has_first_comment": bool(ctx["first_comment"]),
                }
            )
            # Track virtual in-memory cap & slot occupancy during --dry-run (zero HTTP/disk writes)
            channel_scheduled_counts[ch_id] += 1
            channel_history_cache[ch_id].append(
                {
                    "id": f"dry_run_virtual_{slug}",
                    "channelId": ch_id,
                    "status": "scheduled",
                    "shareMode": "customScheduled",
                    "dueAt": ctx["due_at_ast"],
                    "text": ctx["text"],
                }
            )
            promoted_this_run += 1
            continue

        # Live promotion: TUS upload -> createPost -> atomic manifest update -> mutex record
        asset = buf.upload_tus_media(ctx["media_path"], ctx["media_type"])
        if ctx["media_type"] == "image/png":
            assets_payload: dict[str, Any] = {
                "image": {
                    "id": asset["id"],
                    "metadata": {"altText": ctx["alt_text"][:995]},
                }
            }
        else:
            assets_payload = {
                "document": {
                    "id": asset["id"],
                    "title": ctx["doc_title"],
                }
            }

        created_post = buf.create_post(
            channel_id=ch_id,
            text=ctx["text"],
            mode="customScheduled",
            due_at=ctx["due_at_ast"],
            assets=assets_payload,
            first_comment=ctx["first_comment"],
        )
        post_id = str(created_post.get("id") or "")

        updated_manifest = dict(ctx["manifest"])
        updated_manifest["promoted_post_id"] = post_id
        updated_manifest["promoted_at_utc"] = buffer_client.format_utc_iso(now)
        buffer_client.atomic_write_json(mpath, updated_manifest)

        publish_mutex.record_publish(
            channel_id=ch_id,
            topic=headline,
            url=primary_url,
            post_id=post_id,
            mode="customScheduled",
            published_at_utc=due_utc,
            state_path=Path(mutex_state),
            extra_text=ctx["text"],
        )

        # Keep in-memory channel cache synchronized for remaining bundles in this run
        channel_scheduled_counts[ch_id] += 1
        channel_history_cache[ch_id].append(
            {
                "id": post_id,
                "channelId": ch_id,
                "status": "scheduled",
                "shareMode": "customScheduled",
                "dueAt": ctx["due_at_ast"],
                "text": ctx["text"],
            }
        )
        promoted_this_run += 1
        promoted.append(
            {
                "bundle": slug,
                "manifest_path": str(mpath),
                "channel_id": ch_id,
                "due_at_ast": ctx["due_at_ast"],
                "pillar": ctx["pillar"],
                "media_type": ctx["media_type"],
                "asset_id": asset["id"],
                "post_id": post_id,
                "has_first_comment": bool(ctx["first_comment"]),
            }
        )

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "org_scheduled_limit": org_scheduled_limit,
        "scanned": len(manifest_paths),
        "promoted": promoted,
        "would_promote": would_promote,
        "skipped": skipped,
        "blocked": blocked,
    }


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="staging_promoter",
        description="Verify SHA-256 sealed staging bundles and promote approved posts to Buffer (F4).",
    )
    parser.add_argument(
        "--vault-dir",
        default="staging_vault",
        help="Root directory of staging_vault/<channel>/<slug>/manifest.json.",
    )
    parser.add_argument(
        "--channel",
        default="all",
        choices=("personal", "company", "all"),
        help="Restrict scan to personal, company, or all (default: all).",
    )
    parser.add_argument(
        "--mutex-state",
        default="state/publish_mutex.json",
        help="Path to publish_mutex.json ledger.",
    )
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Override current UTC ISO-8601 timestamp.",
    )
    parser.add_argument(
        "--max-promote",
        type=int,
        default=10,
        help="Maximum bundles to promote in a single run (default: 10).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate all gates without calling TUS upload, createPost, or mutating files.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with status 2 if any bundle is blocked.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    try:
        now_dt: datetime | None = None
        if args.now_utc:
            now_dt = buffer_client.parse_iso_datetime(args.now_utc)
            if now_dt is None:
                raise ValueError(f"Invalid --now-utc ISO timestamp: {args.now_utc!r}")
        result = promote_staged_bundles(
            vault_dir=Path(args.vault_dir),
            channel_filter=args.channel,
            mutex_state=Path(args.mutex_state),
            now_utc=now_dt,
            max_promote=max(0, int(args.max_promote)),
            dry_run=args.dry_run,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        if args.strict and result["blocked"]:
            return 2
        return 0
    except (buffer_client.BufferAPIError, ValueError) as exc:
        print(
            json.dumps(
                {"ok": False, "error": buffer_client.sanitize_secret_text(str(exc))},
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
