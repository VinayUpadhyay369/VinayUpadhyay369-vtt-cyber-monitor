#!/usr/bin/env python3
"""Comprehensive stdlib unittest suite for Milestone M1 (Features F1-F5).

Pure Python 3.12 stdlib ONLY (zero pytest/requests). Uses an in-process
ThreadingHTTPServer mock Buffer GraphQL + TUS server for all mutation, upload,
boundary, and failure tests. `TestLiveBufferReadOnly` performs strictly
read-only live sanity queries without mutating any Buffer posts.
"""

from __future__ import annotations

import base64
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
from typing import Any
import unittest
import zlib

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from command_center.pm import (
    AST_TZ,
    COMPANY_CHANNEL_ID,
    DEFAULT_ORG_ID,
    PERSONAL_CHANNEL_ID,
    BufferAPIError,
    BufferAuthError,
    BufferClient,
    BufferRateLimitError,
    BufferUploadError,
    buffer_client,
    program_dashboard,
    publish_mutex,
    runway_watchdog,
    staging_promoter,
)

SKILL_DIR = Path("/home/antigravity/.gemini/skills/vtt-program-manager")
SYNTHETIC_TOKEN = "MOCK_BUFFER_SECRET_TOKEN_XYZ987"
UTC_TZ = timezone.utc


def make_valid_png_bytes() -> bytes:
    """Create a minimal valid 1x1 RGB PNG byte sequence using stdlib zlib only."""
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def make_valid_pdf_bytes() -> bytes:
    """Create a minimal valid PDF byte sequence."""
    return b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"


def _parse_tus_metadata(header_val: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for pair in (header_val or "").split(","):
        pair = pair.strip()
        if not pair:
            continue
        parts = pair.split(" ", 1)
        key = parts[0].strip()
        if len(parts) == 2:
            parsed[key] = base64.b64decode(parts[1].strip()).decode("utf-8", errors="replace")
        else:
            parsed[key] = ""
    return parsed


class MockBufferState:
    """Thread-safe mutable state backing the in-process MockBufferServer."""

    def __init__(self, expected_token: str = SYNTHETIC_TOKEN) -> None:
        self.lock = threading.Lock()
        self.expected_token = expected_token
        self.reset()

    def reset(self) -> None:
        with self.lock:
            self.org_limits: dict[str, Any] = {
                "channels": 2,
                "scheduledPosts": 5000,
                "ideas": 5000,
                "ideaGroups": 50,
                "postTemplates": 100,
                "tags": 250,
                "savedReplies": 100,
                "members": 5,
                "generateContent": 500,
                "scheduledStoriesPerChannel": 50,
                "scheduledThreadsPerChannel": 50,
            }
            self.entitlements: list[str] = [
                "firstComment",
                "firstCommentLinkedin",
                "analytics",
                "analyticsOnPosts",
                "viewInsights",
            ]
            self.channels: dict[str, dict[str, Any]] = {
                PERSONAL_CHANNEL_ID: {
                    "id": PERSONAL_CHANNEL_ID,
                    "name": "Vinay Upadhyay.",
                    "displayName": "Vinay Upadhyay.",
                    "descriptor": "vinayupadhyay",
                    "service": "linkedin",
                    "serviceId": "personal-1",
                    "type": "profile",
                    "timezone": "Asia/Qatar",
                    "externalLink": "https://www.linkedin.com/in/vinayupadhyay",
                    "organizationId": DEFAULT_ORG_ID,
                    "isDisconnected": False,
                    "isLocked": False,
                    "isQueuePaused": False,
                    "postingGoal": None,
                    "postingSchedule": [],
                },
                COMPANY_CHANNEL_ID: {
                    "id": COMPANY_CHANNEL_ID,
                    "name": "Vinay's Take on Tech",
                    "displayName": "Vinay's Take on Tech",
                    "descriptor": "145295036",
                    "service": "linkedin",
                    "serviceId": "145295036",
                    "type": "page",
                    "timezone": "Asia/Qatar",
                    "externalLink": "https://www.linkedin.com/company/145295036",
                    "organizationId": DEFAULT_ORG_ID,
                    "isDisconnected": False,
                    "isLocked": False,
                    "isQueuePaused": False,
                    "postingGoal": None,
                    "postingSchedule": [],
                },
            }
            self.posts: list[dict[str, Any]] = []
            self.daily_limits: list[dict[str, Any]] = [
                {
                    "channelId": PERSONAL_CHANNEL_ID,
                    "limit": 50,
                    "scheduled": 4,
                    "sent": 1,
                    "isAtLimit": False,
                },
                {
                    "channelId": COMPANY_CHANNEL_ID,
                    "limit": 50,
                    "scheduled": 2,
                    "sent": 2,
                    "isAtLimit": False,
                },
            ]
            self.aggregated_metrics: dict[str, Any] = {
                "metricsUpdatedAt": "2026-12-08T10:00:00Z",
                "metrics": [
                    {
                        "name": "Impressions",
                        "type": "impressions",
                        "value": 12450.0,
                        "unit": "count",
                        "description": "Total impressions",
                    },
                    {
                        "name": "Engagement Rate",
                        "type": "engagementRate",
                        "value": 4.6,
                        "unit": "percentage",
                        "description": "Engagement rate",
                    },
                ],
            }
            self.recorded_requests: list[dict[str, Any]] = []
            self.asset_counter = 0
            self.post_counter = 0
            # Fault injection queues
            self.http_faults: list[tuple[int, str]] = []
            self.next_graphql_errors: list[dict[str, Any]] | None = None
            self.next_tus_response: dict[str, Any] | None = None
            self.next_create_error: tuple[str, str] | None = None
            self.next_edit_error: tuple[str, str] | None = None
            self.next_delete_error: tuple[str, str] | None = None


class MockBufferServer:
    """In-process ephemeral-port HTTP server emulating Buffer GraphQL + TUS."""

    def __init__(self, state: MockBufferState | None = None) -> None:
        self.state = state or MockBufferState()
        server_state = self.state

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, payload: Any) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _send_raw(self, code: int, text: str) -> None:
                raw = text.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b""
                auth_header = self.headers.get("Authorization") or ""
                auth_ok = auth_header == f"Bearer {server_state.expected_token}"

                with server_state.lock:
                    if server_state.http_faults:
                        code, fault_body = server_state.http_faults.pop(0)
                        server_state.recorded_requests.append(
                            {"path": self.path, "method": "POST", "auth_ok": auth_ok, "fault": code}
                        )
                        self._send_raw(code, fault_body)
                        return

                if not auth_ok:
                    with server_state.lock:
                        server_state.recorded_requests.append(
                            {"path": self.path, "method": "POST", "auth_ok": False}
                        )
                    self._send_json(401, {"errors": [{"message": f"Unauthorized {auth_header}"}]})
                    return

                if self.path == "/uploads":
                    self._handle_tus(raw_body)
                elif self.path == "/graphql":
                    self._handle_graphql(raw_body)
                else:
                    self._send_json(404, {"error": f"Unknown path {self.path}"})

            def _handle_tus(self, raw_body: bytes) -> None:
                tus_resumable = self.headers.get("Tus-Resumable")
                content_type = self.headers.get("Content-Type")
                upload_length = self.headers.get("Upload-Length")
                meta = _parse_tus_metadata(self.headers.get("Upload-Metadata") or "")

                with server_state.lock:
                    server_state.recorded_requests.append(
                        {
                            "path": "/uploads",
                            "method": "POST",
                            "auth_ok": True,
                            "tus_resumable": tus_resumable,
                            "content_type": content_type,
                            "upload_length": upload_length,
                            "metadata": meta,
                            "byte_len": len(raw_body),
                        }
                    )

                if tus_resumable != "1.0.0" or content_type != "application/offset+octet-stream":
                    self._send_json(400, {"error": "Invalid TUS headers"})
                    return
                if upload_length != str(len(raw_body)):
                    self._send_json(400, {"error": "Upload-Length mismatch"})
                    return

                ftype = meta.get("filetype", "")
                if ftype == "image/png" and not raw_body.startswith(b"\x89PNG\r\n\x1a\n"):
                    self._send_json(400, {"error": "Invalid PNG bytes"})
                    return
                if ftype == "application/pdf" and not raw_body.startswith(b"%PDF-"):
                    self._send_json(400, {"error": "Invalid PDF bytes"})
                    return

                with server_state.lock:
                    if server_state.next_tus_response is not None:
                        resp = server_state.next_tus_response
                        server_state.next_tus_response = None
                        self._send_json(200, resp)
                        return
                    server_state.asset_counter += 1
                    asset_id = f"mock_asset_{server_state.asset_counter}"
                    status = "processing" if ftype == "application/pdf" else "ready"
                    self._send_json(
                        200,
                        {
                            "id": asset_id,
                            "status": status,
                            "source": f"https://buffer-media-uploads.s3.amazonaws.com/{DEFAULT_ORG_ID}/{asset_id}",
                            "mimeType": ftype or "application/octet-stream",
                        },
                    )

            def _handle_graphql(self, raw_body: bytes) -> None:
                body = json.loads(raw_body.decode("utf-8"))
                query = str(body.get("query") or "")
                variables = body.get("variables") or {}

                with server_state.lock:
                    if server_state.next_graphql_errors is not None:
                        errs = server_state.next_graphql_errors
                        server_state.next_graphql_errors = None
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "error_injected", "variables": variables}
                        )
                        self._send_json(200, {"errors": errs})
                        return

                    if "organizations" in query and "limits" in query:
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "get_organization_limits", "variables": variables}
                        )
                        self._send_json(
                            200,
                            {
                                "data": {
                                    "account": {
                                        "id": "acc_1",
                                        "timezone": "Asia/Qatar",
                                        "organizations": [
                                            {
                                                "id": DEFAULT_ORG_ID,
                                                "name": "VTT Org",
                                                "channelCount": 2,
                                                "entitlements": list(server_state.entitlements),
                                                "limits": dict(server_state.org_limits),
                                            }
                                        ],
                                    }
                                }
                            },
                        )
                        return

                    if "query GetChannel" in query or "channel(input:" in query:
                        ch_id = (variables.get("input") or {}).get("id")
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "get_channel", "variables": variables}
                        )
                        ch = server_state.channels.get(ch_id)
                        if ch is None:
                            self._send_json(200, {"errors": [{"message": f"Channel {ch_id} not found"}]})
                        else:
                            self._send_json(200, {"data": {"channel": dict(ch)}})
                        return

                    if "query ListPosts" in query or "posts(input:" in query:
                        inp = variables.get("input") or {}
                        flt = inp.get("filter") or {}
                        sort_arr = inp.get("sort") or []
                        sort_field = sort_arr[0].get("field", "dueAt") if sort_arr else "dueAt"
                        direction = sort_arr[0].get("direction", "asc") if sort_arr else "asc"
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "list_posts", "variables": variables}
                        )
                        if sort_field not in ("dueAt", "createdAt"):
                            self._send_json(
                                200,
                                {"errors": [{"message": f"Value {sort_field!r} does not exist in PostSortableKey"}]},
                            )
                            return
                        ch_ids = set(flt.get("channelIds") or [])
                        statuses = {s.lower() for s in (flt.get("status") or [])}
                        matched = []
                        for p in server_state.posts:
                            if ch_ids and p.get("channelId") not in ch_ids:
                                continue
                            if statuses and str(p.get("status") or "").lower() not in statuses:
                                continue
                            matched.append(dict(p))
                        matched.sort(
                            key=lambda p: str(p.get(sort_field) or p.get("createdAt") or ""),
                            reverse=(direction == "desc"),
                        )
                        first_n = int(variables.get("first") or 50)
                        after = variables.get("after")
                        start_idx = int(after.split(":")[1]) + 1 if (after and after.startswith("c:")) else 0
                        sliced = matched[start_idx : start_idx + first_n]
                        has_next = (start_idx + first_n) < len(matched)
                        edges = [
                            {"cursor": f"c:{start_idx + i}", "node": node}
                            for i, node in enumerate(sliced)
                        ]
                        end_cursor = edges[-1]["cursor"] if edges else None
                        self._send_json(
                            200,
                            {
                                "data": {
                                    "posts": {
                                        "edges": edges,
                                        "pageInfo": {
                                            "hasNextPage": has_next,
                                            "endCursor": end_cursor,
                                        },
                                    }
                                }
                            },
                        )
                        return

                    if "query GetPost" in query or "post(input:" in query:
                        pid = (variables.get("input") or {}).get("id")
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "get_post", "variables": variables}
                        )
                        found = next((dict(p) for p in server_state.posts if p.get("id") == pid), None)
                        if found is None:
                            self._send_json(200, {"errors": [{"message": f"Post {pid} not found"}]})
                        else:
                            self._send_json(200, {"data": {"post": found}})
                        return

                    if "aggregatedPostMetrics" in query:
                        inp = variables.get("input") or {}
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "get_aggregated_metrics", "variables": variables}
                        )
                        if "T" not in str(inp.get("startDateTime") or "") or "T" not in str(inp.get("endDateTime") or ""):
                            self._send_json(200, {"errors": [{"message": "INTERNAL_SERVER_ERROR: invalid DateTime"}]})
                            return
                        self._send_json(
                            200,
                            {"data": {"aggregatedPostMetrics": dict(server_state.aggregated_metrics)}},
                        )
                        return

                    if "dailyPostingLimits" in query:
                        inp = variables.get("input") or {}
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "get_daily_posting_limits", "variables": variables}
                        )
                        # Mirror live Buffer quirk: bare YYYY-MM-DD fails with INTERNAL_SERVER_ERROR!
                        if "T" not in str(inp.get("date") or ""):
                            self._send_json(200, {"errors": [{"message": "INTERNAL_SERVER_ERROR"}]})
                            return
                        ch_ids = set(inp.get("channelIds") or [])
                        filtered = [d for d in server_state.daily_limits if d["channelId"] in ch_ids]
                        self._send_json(200, {"data": {"dailyPostingLimits": filtered}})
                        return

                    if "createPost(" in query:
                        inp = variables.get("input") or {}
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "create_post", "variables": variables}
                        )
                        if server_state.next_create_error is not None:
                            tname, msg = server_state.next_create_error
                            server_state.next_create_error = None
                            self._send_json(
                                200,
                                {"data": {"createPost": {"__typename": tname, "message": msg}}},
                            )
                            return
                        server_state.post_counter += 1
                        pid = f"mock_post_{server_state.post_counter}"
                        fc = ((inp.get("metadata") or {}).get("linkedin") or {}).get("firstComment")
                        new_post = {
                            "id": pid,
                            "channelId": inp.get("channelId"),
                            "status": "draft" if inp.get("saveToDraft") else ("sent" if inp.get("mode") == "shareNow" else "scheduled"),
                            "shareMode": inp.get("mode"),
                            "schedulingType": inp.get("schedulingType", "automatic"),
                            "dueAt": inp.get("dueAt"),
                            "sentAt": None,
                            "createdAt": "2026-12-08T10:00:00Z",
                            "externalLink": None,
                            "text": inp.get("text", ""),
                            "assets": inp.get("assets") or [],
                            "metadata": (
                                {"__typename": "LinkedInPostMetadata", "firstComment": fc, "type": "post"}
                                if fc
                                else {"__typename": "LinkedInPostMetadata", "firstComment": None, "type": "post"}
                            ),
                        }
                        server_state.posts.append(new_post)
                        self._send_json(
                            200,
                            {"data": {"createPost": {"__typename": "PostActionSuccess", "post": new_post}}},
                        )
                        return

                    if "editPost(" in query:
                        inp = variables.get("input") or {}
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "edit_post", "variables": variables}
                        )
                        if server_state.next_edit_error is not None:
                            tname, msg = server_state.next_edit_error
                            server_state.next_edit_error = None
                            self._send_json(
                                200,
                                {"data": {"editPost": {"__typename": tname, "message": msg}}},
                            )
                            return
                        pid = inp.get("id")
                        target = next((p for p in server_state.posts if p.get("id") == pid), None)
                        if target is None:
                            self._send_json(
                                200,
                                {"data": {"editPost": {"__typename": "NotFoundError", "message": "Not found"}}},
                            )
                            return
                        if "text" in inp:
                            target["text"] = inp["text"]
                        if "dueAt" in inp:
                            target["dueAt"] = inp["dueAt"]
                        if "mode" in inp:
                            target["shareMode"] = inp["mode"]
                        if "metadata" in inp:
                            fc = ((inp.get("metadata") or {}).get("linkedin") or {}).get("firstComment")
                            target["metadata"] = {
                                "__typename": "LinkedInPostMetadata",
                                "firstComment": fc,
                                "type": "post",
                            }
                        self._send_json(
                            200,
                            {"data": {"editPost": {"__typename": "PostActionSuccess", "post": dict(target)}}},
                        )
                        return

                    if "deletePost(" in query:
                        inp = variables.get("input") or {}
                        server_state.recorded_requests.append(
                            {"path": "/graphql", "auth_ok": True, "op": "delete_post", "variables": variables}
                        )
                        if server_state.next_delete_error is not None:
                            tname, msg = server_state.next_delete_error
                            server_state.next_delete_error = None
                            self._send_json(
                                200,
                                {"data": {"deletePost": {"__typename": tname, "message": msg}}},
                            )
                            return
                        pid = inp.get("id")
                        before = len(server_state.posts)
                        server_state.posts = [p for p in server_state.posts if p.get("id") != pid]
                        if len(server_state.posts) == before:
                            self._send_json(
                                200,
                                {"data": {"deletePost": {"__typename": "VoidMutationError", "message": "Not found"}}},
                            )
                            return
                        self._send_json(
                            200,
                            {"data": {"deletePost": {"__typename": "DeletePostSuccess", "id": pid}}},
                        )
                        return

                    self._send_json(200, {"errors": [{"message": f"Unhandled query: {query[:80]}"}]})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self.graphql_url = f"http://127.0.0.1:{self.port}/graphql"
        self.tus_url = f"http://127.0.0.1:{self.port}/uploads"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def make_scheduled_slot_posts(
    channel_key: str,
    now_ast: datetime,
    horizon_hours: float,
    *,
    skip_slots: set[str] | None = None,
    with_first_comment: bool = True,
) -> list[dict[str, Any]]:
    """Generate exact Option B or Company Comparator scheduled posts covering `horizon_hours`."""
    specs = runway_watchdog.PERSONAL_SLOTS if channel_key == "personal" else runway_watchdog.COMPANY_SLOTS
    ch_id = PERSONAL_CHANNEL_ID if channel_key == "personal" else COMPANY_CHANNEL_ID
    start = now_ast + timedelta(minutes=15)
    end = now_ast + timedelta(hours=horizon_hours)
    slots = runway_watchdog._generate_nominal_slots(specs, start, end)
    posts: list[dict[str, Any]] = []
    for idx, slot in enumerate(slots):
        if skip_slots and slot["iso"] in skip_slots:
            continue
        posts.append(
            {
                "id": f"{channel_key}_sched_{idx}",
                "channelId": ch_id,
                "status": "scheduled",
                "shareMode": "customScheduled",
                "dueAt": slot["iso"],
                "createdAt": "2026-12-08T05:00:00Z",
                "text": f"Scheduled {slot['pillar']} post #{idx}\nRead more https://example.com/{channel_key}/{idx} #VinaysTakeOnTech",
                "assets": [{"id": f"asset_{idx}", "type": "image"}],
                "metadata": (
                    {"__typename": "LinkedInPostMetadata", "firstComment": "Source: https://example.com", "type": "post"}
                    if with_first_comment
                    else {"__typename": "LinkedInPostMetadata", "firstComment": None, "type": "post"}
                ),
            }
        )
    return posts


def make_staged_bundle(
    vault_dir: Path,
    channel_name: str,
    slug: str,
    *,
    due_at_ast: str = "2026-12-12T08:30:00+03:00",
    media_type: str = "image/png",
    doc_title: str | None = None,
    visual_score: int | None = 94,
    copy_score: int | None = 92,
    moderator_score: int | None = 93,
    mod_status: str = "APPROVED",
    automated_pass: bool = True,
    visual_approved: bool = True,
    layout_issues: list[str] | None = None,
    copy_issues: list[str] | None = None,
    legacy_pdf_report: bool = False,
    legacy_pdf_pages: int = 12,
    legacy_pdf_notes: str = "APPROVED (Score 96/100) — all 12 slides crisp.",
    text_override: str | None = None,
    tamper_media: bool = False,
    tamper_text: bool = False,
    mismatch_report_media_sha: bool = False,
    first_comment: str | None = "Author pin: Primary reference https://vendor.example/docs",
) -> Path:
    """Build a complete staging_vault bundle for F4 promoter tests."""
    bundle_dir = vault_dir / channel_name / slug
    bundle_dir.mkdir(parents=True, exist_ok=True)
    ch_id = PERSONAL_CHANNEL_ID if channel_name == "personal" else COMPANY_CHANNEL_ID

    media_filename = "deck.pdf" if media_type == "application/pdf" else "visual.png"
    media_bytes = make_valid_pdf_bytes() if media_type == "application/pdf" else make_valid_png_bytes()
    text_str = text_override or (
        f"Zero Trust Enterprise Segmentation Blueprint {slug}\n\n"
        "Architectural validation with @Cisco and @PaloAltoNetworks.\n"
        "Reference: https://example.com/architecture/" + slug + "\n\n"
        "#VinaysTakeOnTech #Cybersecurity"
    )

    media_path = bundle_dir / media_filename
    text_path = bundle_dir / "post.txt"
    media_path.write_bytes(media_bytes)
    text_path.write_text(text_str, encoding="utf-8")

    media_sha = hashlib.sha256(media_bytes).hexdigest()
    text_sha = hashlib.sha256(text_str.encode("utf-8")).hexdigest()
    report_media_sha = ("0" * 64) if mismatch_report_media_sha else media_sha

    if legacy_pdf_report:
        report: dict[str, Any] = {
            "status": mod_status,
            "automated_pass": automated_pass,
            "visual_moderator_approved": visual_approved,
            "visual_moderator_notes": legacy_pdf_notes,
            "pdf_path": str(media_path),
            "pdf_sha256": report_media_sha,
            "pdf_pages": legacy_pdf_pages,
            "slide_count": legacy_pdf_pages,
            "layout_issues": layout_issues or [],
            "copy_issues": copy_issues or [],
        }
    else:
        report = {
            "status": mod_status,
            "automated_pass": automated_pass,
            "visual_moderator_approved": visual_approved,
            "text_sha256": text_sha,
            "layout_issues": layout_issues or [],
            "copy_issues": copy_issues or [],
        }
        if media_type == "application/pdf":
            report["pdf_sha256"] = report_media_sha
        else:
            report["image_sha256"] = report_media_sha
        if visual_score is not None:
            report["visual_score"] = visual_score
        if copy_score is not None:
            report["copy_score"] = copy_score
        if moderator_score is not None:
            report["moderator_score"] = moderator_score

    report_path = bundle_dir / "mod_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    manifest = {
        "channel_id": ch_id,
        "due_at_ast": due_at_ast,
        "pillar": "cybersecurity_knowledge" if media_type == "application/pdf" else "architect_to_cto",
        "text_file": "post.txt",
        "media_file": media_filename,
        "media_type": media_type,
        "alt_text": f"Light Studio Bento blueprint for {slug}",
        "doc_title": doc_title if doc_title is not None else ("Cybersecurity Day 7 Blueprint" if media_type == "application/pdf" else None),
        "first_comment": first_comment,
        "moderator_report_file": "mod_report.json",
        "expected_media_sha256": media_sha,
        "expected_text_sha256": text_sha,
        "hook_score": 93,
        "promoted_post_id": None,
        "promoted_at_utc": None,
    }
    manifest_path = bundle_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if tamper_media:
        media_path.write_bytes(media_bytes + b"\x00")
    if tamper_text:
        text_path.write_text(text_str + "!", encoding="utf-8")

    return manifest_path


class _MockServerTestCase(unittest.TestCase):
    """Base test case providing a clean per-test mock Buffer server & env bindings."""

    server: MockBufferServer
    _saved_env: dict[str, str | None]

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = MockBufferServer()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.close()

    def setUp(self) -> None:
        self.server.state.reset()
        self._saved_env = {
            k: os.environ.get(k)
            for k in ("BUFFER_API_KEY", "BUFFER_GRAPHQL_URL", "BUFFER_TUS_URL")
        }
        os.environ["BUFFER_API_KEY"] = SYNTHETIC_TOKEN
        os.environ["BUFFER_GRAPHQL_URL"] = self.server.graphql_url
        os.environ["BUFFER_TUS_URL"] = self.server.tus_url

    def tearDown(self) -> None:
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestBufferClient(_MockServerTestCase):
    """F1: Shared Buffer GraphQL + TUS client tests."""

    def test_env_overrides_and_org_limits(self) -> None:
        client = BufferClient()
        self.assertEqual(client.graphql_url, self.server.graphql_url)
        self.assertEqual(client.tus_url, self.server.tus_url)
        limits = client.get_organization_limits()
        self.assertEqual(limits["scheduledPosts"], 5000)
        self.assertEqual(limits["channels"], 2)
        self.assertIn("firstCommentLinkedin", limits["entitlements"])
        self.assertTrue(all(r["auth_ok"] for r in self.server.state.recorded_requests))

    def test_get_channel_personal_and_company(self) -> None:
        client = BufferClient()
        personal = client.get_channel(PERSONAL_CHANNEL_ID)
        company = client.get_channel(COMPANY_CHANNEL_ID)
        self.assertEqual(personal["timezone"], "Asia/Qatar")
        self.assertFalse(personal["isDisconnected"])
        self.assertEqual(company["name"], "Vinay's Take on Tech")

    def test_list_posts_pagination_and_sort_validation(self) -> None:
        self.server.state.posts = [
            {
                "id": f"p_{i:03d}",
                "channelId": PERSONAL_CHANNEL_ID,
                "status": "scheduled",
                "dueAt": f"2026-12-09T{i // 60:02d}:{i % 60:02d}:00Z",
                "createdAt": "2026-12-08T00:00:00Z",
                "text": f"Post {i}",
                "metrics": [{"name": "Impressions", "type": "impressions", "value": float(i), "unit": "count"}],
                "assets": [],
                "metadata": {"__typename": "LinkedInPostMetadata", "firstComment": f"FC {i}"},
            }
            for i in range(130)
        ]
        client = BufferClient()
        posts = client.list_posts(PERSONAL_CHANNEL_ID, ["scheduled"], first=125)
        self.assertEqual(len(posts), 125)
        list_ops = [r for r in self.server.state.recorded_requests if r.get("op") == "list_posts"]
        self.assertEqual(len(list_ops), 2)
        self.assertEqual(list_ops[0]["variables"]["first"], 100)
        self.assertEqual(list_ops[1]["variables"]["first"], 25)

        with self.assertRaises(ValueError):
            client.list_posts(PERSONAL_CHANNEL_ID, ["sent"], sort_field="sentAt")

    def test_bare_date_normalization_for_daily_limits_and_metrics(self) -> None:
        client = BufferClient()
        daily = client.get_daily_posting_limits([PERSONAL_CHANNEL_ID, COMPANY_CHANNEL_ID], "2026-12-08")
        self.assertEqual(len(daily), 2)
        daily_req = [r for r in self.server.state.recorded_requests if r.get("op") == "get_daily_posting_limits"][0]
        self.assertEqual(daily_req["variables"]["input"]["date"], "2026-12-08T00:00:00Z")

        agg = client.get_aggregated_metrics([PERSONAL_CHANNEL_ID], "2026-12-01", "2026-12-08")
        self.assertEqual(agg["by_type"]["impressions"], 12450.0)
        agg_req = [r for r in self.server.state.recorded_requests if r.get("op") == "get_aggregated_metrics"][0]
        self.assertEqual(agg_req["variables"]["input"]["startDateTime"], "2026-12-01T00:00:00Z")
        self.assertEqual(agg_req["variables"]["input"]["endDateTime"], "2026-12-08T00:00:00Z")

    def test_tus_upload_png_pdf_and_magic_byte_validation(self) -> None:
        client = BufferClient()
        with tempfile.TemporaryDirectory() as tmp:
            png_path = Path(tmp) / "card.png"
            png_path.write_bytes(make_valid_png_bytes())
            res_png = client.upload_tus_media(png_path, "image/png")
            self.assertEqual(res_png["status"], "ready")
            self.assertTrue(res_png["id"].startswith("mock_asset_"))

            pdf_path = Path(tmp) / "deck.pdf"
            pdf_path.write_bytes(make_valid_pdf_bytes())
            res_pdf = client.upload_tus_media(pdf_path, "application/pdf")
            self.assertEqual(res_pdf["status"], "processing")

            tus_reqs = [r for r in self.server.state.recorded_requests if r.get("path") == "/uploads"]
            self.assertEqual(tus_reqs[0]["metadata"]["filetype"], "image/png")
            self.assertEqual(tus_reqs[1]["metadata"]["filetype"], "application/pdf")
            self.assertEqual(tus_reqs[1]["metadata"]["organizationId"], DEFAULT_ORG_ID)

            bad_png = Path(tmp) / "fake.png"
            bad_png.write_bytes(b"NOT_A_PNG_FILE")
            with self.assertRaises(BufferUploadError):
                client.upload_tus_media(bad_png, "image/png")

            self.server.state.next_tus_response = {"id": "a_fail", "status": "failed"}
            with self.assertRaises(BufferUploadError):
                client.upload_tus_media(png_path, "image/png")

    def test_create_edit_delete_and_edit_field_omission(self) -> None:
        client = BufferClient()
        # Test all 3 asset input shapes on create_post + native firstComment
        p1 = client.create_post(
            PERSONAL_CHANNEL_ID,
            "Hello LinkedIn #VinaysTakeOnTech",
            "customScheduled",
            due_at="2026-12-10T08:30:00+03:00",
            assets={"image": {"id": "a1", "metadata": {"altText": "Blueprint"}}},
            first_comment="Pin comment 1",
        )
        self.assertEqual(p1["metadata"]["firstComment"], "Pin comment 1")

        p2 = client.create_post(
            PERSONAL_CHANNEL_ID,
            "Shorthand assets test #VinaysTakeOnTech",
            "customScheduled",
            due_at="2026-12-10T12:30:00+03:00",
            assets={"documents": [{"id": "a2", "title": "Day 7 Deck"}]},
        )
        self.assertTrue(p2["id"].startswith("mock_post_"))

        # Edit ONLY due_at -> MUST omit text, assets, metadata!
        client.edit_post(p1["id"], due_at="2026-12-10T16:30:00+03:00")
        edit_reqs = [r for r in self.server.state.recorded_requests if r.get("op") == "edit_post"]
        inp1 = edit_reqs[0]["variables"]["input"]
        self.assertEqual(set(inp1.keys()), {"id", "dueAt", "mode"})
        self.assertEqual(inp1["mode"], "customScheduled")
        self.assertNotIn("text", inp1)
        self.assertNotIn("assets", inp1)
        self.assertNotIn("metadata", inp1)

        # Edit ONLY first_comment -> MUST omit text, dueAt, mode, assets!
        client.edit_post(p1["id"], first_comment="Updated pin")
        edit_reqs = [r for r in self.server.state.recorded_requests if r.get("op") == "edit_post"]
        inp2 = edit_reqs[1]["variables"]["input"]
        self.assertEqual(set(inp2.keys()), {"id", "metadata"})
        self.assertEqual(inp2["metadata"], {"linkedin": {"firstComment": "Updated pin"}})

        with self.assertRaises(ValueError):
            client.edit_post(p1["id"])

        deleted = client.delete_post(p1["id"])
        self.assertTrue(deleted["deleted"])
        self.assertEqual(deleted["id"], p1["id"])

    def test_union_error_mapping_and_transient_retry(self) -> None:
        client = BufferClient(max_retries=2, backoff_base=0.01)

        # Retry transient HTTP 503 on read query then succeed
        self.server.state.http_faults = [(503, '{"error": "temporarily unavailable"}')]
        limits = client.get_organization_limits()
        self.assertEqual(limits["scheduledPosts"], 5000)

        # Union errors
        self.server.state.next_create_error = ("UnauthorizedError", "Invalid scope")
        with self.assertRaises(BufferAuthError):
            client.create_post(PERSONAL_CHANNEL_ID, "Test", "shareNow")

        self.server.state.next_create_error = ("LimitReachedError", "Queue full")
        with self.assertRaises(BufferRateLimitError):
            client.create_post(PERSONAL_CHANNEL_ID, "Test", "shareNow")

        self.server.state.next_create_error = ("InvalidInputError", "Bad payload")
        with self.assertRaises(BufferAPIError):
            client.create_post(PERSONAL_CHANNEL_ID, "Test", "shareNow")

    def test_secret_sanitization_and_missing_key(self) -> None:
        client = BufferClient(max_retries=0)
        self.assertNotIn(SYNTHETIC_TOKEN, repr(client))
        self.assertNotIn(SYNTHETIC_TOKEN, str(client))
        self.assertIn("***REDACTED***", repr(client))

        # HTTP 401 echoing Authorization header
        bad_client = BufferClient(api_key="WRONG_SECRET_TOKEN_999", max_retries=0)
        with self.assertRaises(BufferAuthError) as ctx401:
            bad_client.get_organization_limits()
        self.assertNotIn("WRONG_SECRET_TOKEN_999", str(ctx401.exception))

        # HTTP 500 echoing real token
        self.server.state.http_faults = [(500, f"Upstream leaked Bearer {SYNTHETIC_TOKEN}")]
        with self.assertRaises(BufferAPIError) as ctx500:
            client.get_organization_limits()
        self.assertNotIn(SYNTHETIC_TOKEN, str(ctx500.exception))

        # GraphQL error echoing real token
        self.server.state.next_graphql_errors = [{"message": f"Error for token {SYNTHETIC_TOKEN}"}]
        with self.assertRaises(BufferAPIError) as ctxgql:
            client.get_organization_limits()
        self.assertNotIn(SYNTHETIC_TOKEN, str(ctxgql.exception))

        # Missing API key raises BufferAuthError (subclass of BufferAPIError)
        os.environ.pop("BUFFER_API_KEY", None)
        with self.assertRaises(BufferAuthError):
            BufferClient()


class TestRunwayWatchdog(_MockServerTestCase):
    """F2: 48h+/72h+ Buffer Runway Watchdog tests."""

    def test_boundary_47_9h_vs_48_0h_and_71_9h_vs_72_0h(self) -> None:
        # Reference: now = Tue Dec 08 12:36:00 AST -> Dec 10 12:30 AST is exactly +47.9h (47h54m)!
        now_47_9 = datetime(2026, 12, 8, 12, 36, tzinfo=AST_TZ).astimezone(UTC_TZ)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_47_9.astimezone(AST_TZ), 47.95)
            + make_scheduled_slot_posts("company", now_47_9.astimezone(AST_TZ), 80.0)
        )
        rep = runway_watchdog.audit_runway(now_utc=now_47_9)
        p = rep["channels"]["personal"]
        self.assertEqual(p["runway_hours"], 47.9)
        self.assertFalse(p["sla_48h_ok"])
        self.assertEqual(rep["overall_status"], "CRITICAL")
        p0_orders = [o for o in rep["dispatch_orders"] if o["priority"] == "P0" and o["channel"] == "personal"]
        self.assertTrue(len(p0_orders) >= 1)

        # Exactly 48.0h: now = Tue Dec 08 12:30:00 AST -> Dec 10 12:30 AST is +48.0h
        now_48_0 = datetime(2026, 12, 8, 12, 30, tzinfo=AST_TZ).astimezone(UTC_TZ)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_48_0.astimezone(AST_TZ), 48.0)
            + make_scheduled_slot_posts("company", now_48_0.astimezone(AST_TZ), 80.0)
        )
        rep48 = runway_watchdog.audit_runway(now_utc=now_48_0)
        p48 = rep48["channels"]["personal"]
        self.assertEqual(p48["runway_hours"], 48.0)
        self.assertTrue(p48["sla_48h_ok"])
        self.assertFalse(p48["sla_72h_ok"])
        self.assertEqual(rep48["overall_status"], "WARNING")
        p1_orders = [o for o in rep48["dispatch_orders"] if o["priority"] == "P1" and o["channel"] == "personal"]
        self.assertTrue(len(p1_orders) >= 1)

        # Boundary 71.9h -> WARNING
        now_71_9 = datetime(2026, 12, 8, 12, 36, tzinfo=AST_TZ).astimezone(UTC_TZ)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_71_9.astimezone(AST_TZ), 71.95)
            + make_scheduled_slot_posts("company", now_71_9.astimezone(AST_TZ), 80.0)
        )
        rep719 = runway_watchdog.audit_runway(now_utc=now_71_9)
        self.assertEqual(rep719["channels"]["personal"]["runway_hours"], 71.9)
        self.assertTrue(rep719["channels"]["personal"]["sla_48h_ok"])
        self.assertFalse(rep719["channels"]["personal"]["sla_72h_ok"])
        self.assertEqual(rep719["overall_status"], "WARNING")

        # Boundary 72.0h on both channels + outside Comparator blackout (08:30 AST) -> HEALTHY
        now_72_0 = datetime(2026, 12, 8, 8, 30, tzinfo=AST_TZ).astimezone(UTC_TZ)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_72_0.astimezone(AST_TZ), 72.0)
            + make_scheduled_slot_posts("company", now_72_0.astimezone(AST_TZ), 82.0)
        )
        rep72 = runway_watchdog.audit_runway(now_utc=now_72_0)
        self.assertEqual(rep72["channels"]["personal"]["runway_hours"], 72.0)
        self.assertTrue(rep72["channels"]["personal"]["sla_72h_ok"])
        self.assertTrue(rep72["channels"]["company"]["sla_72h_ok"])
        self.assertEqual(rep72["overall_status"], "HEALTHY")
        self.assertEqual(rep72["dispatch_orders"], [])

    def test_interior_slot_gap_inside_48h_triggers_critical(self) -> None:
        now_ast = datetime(2026, 12, 8, 13, 0, tzinfo=AST_TZ)
        missing_slot = "2026-12-09T12:30:00+03:00"
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 84.0, skip_slots={missing_slot})
            + make_scheduled_slot_posts("company", now_ast, 84.0)
        )
        rep = runway_watchdog.audit_runway(now_utc=now_ast.astimezone(UTC_TZ))
        p = rep["channels"]["personal"]
        self.assertIn(missing_slot, p["missing_slots_48h"])
        self.assertFalse(p["sla_48h_ok"])
        self.assertLess(p["runway_hours"], 24.0)
        self.assertEqual(rep["overall_status"], "CRITICAL")
        p0 = [o for o in rep["dispatch_orders"] if o["slot_ast"] == missing_slot]
        self.assertEqual(len(p0), 1)
        self.assertEqual(p0[0]["priority"], "P0")
        self.assertEqual(p0[0]["target_skill"], "vtt-personal-ccde-cyber-decks")
        self.assertEqual(p0[0]["pillar"], "cybersecurity_knowledge")

    def test_legacy_slot_drifts_and_tolerance_window(self) -> None:
        now_ast = datetime(2026, 12, 8, 8, 0, tzinfo=AST_TZ)
        personal_posts = make_scheduled_slot_posts("personal", now_ast, 84.0)
        # Shift Dec 08 16:30 -> legacy 14:30, Dec 08 20:30 -> legacy 19:00,
        # Dec 09 16:30 -> 16:15 (exact 15m tolerance = compliant), Dec 10 16:30 -> 16:46 (16m = drift)
        for post in personal_posts:
            if post["dueAt"] == "2026-12-08T16:30:00+03:00":
                post["dueAt"] = "2026-12-08T14:30:00+03:00"
            elif post["dueAt"] == "2026-12-08T20:30:00+03:00":
                post["dueAt"] = "2026-12-08T19:00:00+03:00"
            elif post["dueAt"] == "2026-12-09T16:30:00+03:00":
                post["dueAt"] = "2026-12-09T16:15:00+03:00"
            elif post["dueAt"] == "2026-12-10T16:30:00+03:00":
                post["dueAt"] = "2026-12-10T16:46:00+03:00"

        self.server.state.posts = personal_posts + make_scheduled_slot_posts("company", now_ast, 84.0)
        rep = runway_watchdog.audit_runway(now_utc=now_ast.astimezone(UTC_TZ))
        drifts = rep["channels"]["personal"]["slot_drifts"]
        self.assertEqual(len(drifts), 3)
        by_match = {d["legacy_match"]: d for d in drifts}
        self.assertEqual(by_match["legacy_1430_to_1630"]["expected_slot_ast"], "2026-12-08T16:30:00+03:00")
        self.assertEqual(by_match["legacy_1430_to_1630"]["delta_minutes"], -120)
        self.assertEqual(by_match["legacy_1900_to_2030"]["expected_slot_ast"], "2026-12-08T20:30:00+03:00")
        self.assertEqual(by_match["legacy_1900_to_2030"]["delta_minutes"], -90)
        self.assertEqual(by_match["off_slot_drift"]["delta_minutes"], 16)
        # Drifted posts cover their target slots -> NO duplicate produce_and_schedule orders!
        self.assertEqual(rep["channels"]["personal"]["missing_slots_48h"], [])
        self.assertEqual(rep["overall_status"], "WARNING")

    def test_orphan_drafts_missing_first_comment_and_dynamic_org_limit(self) -> None:
        now_ast = datetime(2026, 12, 8, 8, 0, tzinfo=AST_TZ)
        self.server.state.org_limits["scheduledPosts"] = 10
        personal_posts = make_scheduled_slot_posts("personal", now_ast, 84.0, with_first_comment=False)
        company_posts = make_scheduled_slot_posts("company", now_ast, 84.0, with_first_comment=True)
        orphan_draft = {
            "id": "draft_orphan_1",
            "channelId": COMPANY_CHANNEL_ID,
            "status": "draft",
            "createdAt": "2026-12-06T09:00:00Z",
            "dueAt": None,
            "text": "Stale duplicate draft",
            "assets": [],
            "metadata": None,
        }
        self.server.state.posts = personal_posts + company_posts + [orphan_draft]
        rep = runway_watchdog.audit_runway(now_utc=now_ast.astimezone(UTC_TZ))
        self.assertEqual(rep["org_scheduled_limit"], 10)
        self.assertEqual(len(rep["channels"]["company"]["orphan_drafts"]), 1)
        self.assertEqual(
            len(rep["channels"]["personal"]["missing_first_comment_ids"]),
            len(personal_posts),
        )
        # Verify Contract #2 top-level keys
        for key in (
            "generated_utc",
            "generated_ast",
            "sla_floor_hours",
            "sla_target_hours",
            "org_scheduled_limit",
            "overall_status",
            "channels",
            "dispatch_orders",
        ):
            self.assertIn(key, rep)

    def test_dispatch_skill_mapping_and_cli_fail_on_critical(self) -> None:
        now_ast = datetime(2026, 12, 8, 7, 0, tzinfo=AST_TZ)
        self.server.state.posts = []  # Empty queues -> CRITICAL
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "runway_status.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = runway_watchdog.main(
                    [
                        "--out",
                        str(out_path),
                        "--now-utc",
                        buffer_client.format_utc_iso(now_ast),
                        "--fail-on-critical",
                    ]
                )
            self.assertEqual(code, 2)
            self.assertNotIn(SYNTHETIC_TOKEN, buf.getvalue())
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["overall_status"], "CRITICAL")
            skill_by_pillar = {o["pillar"]: o["target_skill"] for o in saved["dispatch_orders"]}
            self.assertEqual(skill_by_pillar["architect_to_cto"], "vtt-personal-ccde-cyber-decks")
            self.assertEqual(skill_by_pillar["cybersecurity_knowledge"], "vtt-personal-ccde-cyber-decks")
            self.assertEqual(skill_by_pillar["daily_tech_learning"], "vtt-personal-daily-tech-learning")
            self.assertEqual(skill_by_pillar["ccde_architecture"], "vtt-personal-ccde-cyber-decks")
            self.assertEqual(skill_by_pillar["netsec_comparator"], "netsec-linkedin-comparator")

    def test_disconnected_channel_triggers_critical_even_with_72h_runway(self) -> None:
        now_ast = datetime(2026, 12, 8, 8, 30, tzinfo=AST_TZ)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 84.0)
            + make_scheduled_slot_posts("company", now_ast, 84.0)
        )
        self.server.state.channels[COMPANY_CHANNEL_ID]["isDisconnected"] = True
        rep = runway_watchdog.audit_runway(now_utc=now_ast.astimezone(UTC_TZ))
        self.assertEqual(rep["overall_status"], "CRITICAL")
        self.assertTrue(rep["channels"]["company"]["channel_health"]["isDisconnected"])

    def test_healthy_runway_during_comparator_blackout_stays_healthy(self) -> None:
        for hour, minute in ((10, 15), (10, 30), (17, 10), (18, 0)):
            now_ast = datetime(2026, 12, 8, hour, minute, tzinfo=AST_TZ)
            self.server.state.posts = (
                make_scheduled_slot_posts("personal", now_ast, 96.0)
                + make_scheduled_slot_posts("company", now_ast, 96.0)
            )
            rep = runway_watchdog.audit_runway(now_utc=now_ast.astimezone(UTC_TZ))
            company = rep["channels"]["company"]
            self.assertEqual(company["share_now_today_count"], 0)
            self.assertTrue(company["share_now_cooldown_ok"], msg=f"Failed at {hour:02d}:{minute:02d} AST")
            self.assertTrue(company["comparator_blackout_active"], msg=f"Expected blackout at {hour:02d}:{minute:02d} AST")
            self.assertEqual(rep["overall_status"], "HEALTHY", msg=f"Expected HEALTHY at {hour:02d}:{minute:02d} AST")
            self.assertEqual(rep["dispatch_orders"], [])

    def test_two_share_now_past_4h_during_comparator_blackout_cooldown_ok(self) -> None:
        now_ast = datetime(2026, 12, 8, 17, 10, tzinfo=AST_TZ)
        now_utc = now_ast.astimezone(UTC_TZ)
        sent_share_now = [
            {
                "id": "co_sn_1",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "shareNow",
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=5)),
                "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=5)),
                "text": "Breaking alert 1 #VinaysTakeOnTech",
            },
            {
                "id": "co_sn_2",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "shareNow",
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=9, minutes=30)),
                "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=9, minutes=30)),
                "text": "Breaking alert 2 #VinaysTakeOnTech",
            },
        ]
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 96.0)
            + make_scheduled_slot_posts("company", now_ast, 96.0)
            + sent_share_now
        )
        rep = runway_watchdog.audit_runway(now_utc=now_utc)
        company = rep["channels"]["company"]
        self.assertEqual(company["share_now_today_count"], 2)
        self.assertTrue(company["share_now_cooldown_ok"])
        self.assertTrue(company["comparator_blackout_active"])
        self.assertEqual(rep["overall_status"], "HEALTHY")

    def test_share_now_active_cooldown_or_cap_sets_cooldown_false_and_warning(self) -> None:
        now_ast = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ)  # outside Comparator blackout
        now_utc = now_ast.astimezone(UTC_TZ)

        # Case A: 1 shareNow 120m ago (< 240m cooldown)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 96.0)
            + make_scheduled_slot_posts("company", now_ast, 96.0)
            + [
                {
                    "id": "co_sn_recent",
                    "channelId": COMPANY_CHANNEL_ID,
                    "status": "sent",
                    "shareMode": "shareNow",
                    "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(minutes=120)),
                    "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(minutes=120)),
                    "text": "Recent alert #VinaysTakeOnTech",
                }
            ]
        )
        rep_cool = runway_watchdog.audit_runway(now_utc=now_utc)
        self.assertFalse(rep_cool["channels"]["company"]["share_now_cooldown_ok"])
        self.assertFalse(rep_cool["channels"]["company"]["comparator_blackout_active"])
        self.assertEqual(rep_cool["overall_status"], "WARNING")

        # Case B: 3 shareNow posts today (daily cap 3/3 reached), all > 4h ago
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 96.0)
            + make_scheduled_slot_posts("company", now_ast, 96.0)
            + [
                {
                    "id": f"co_sn_cap_{i}",
                    "channelId": COMPANY_CHANNEL_ID,
                    "status": "sent",
                    "shareMode": "shareNow",
                    "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=5 + i * 2)),
                    "dueAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=5 + i * 2)),
                    "text": f"Alert {i} #VinaysTakeOnTech",
                }
                for i in range(3)
            ]
        )
        rep_cap = runway_watchdog.audit_runway(now_utc=now_utc)
        self.assertEqual(rep_cap["channels"]["company"]["share_now_today_count"], 3)
        self.assertFalse(rep_cap["channels"]["company"]["share_now_cooldown_ok"])
        self.assertFalse(rep_cap["channels"]["company"]["comparator_blackout_active"])
        self.assertEqual(rep_cap["overall_status"], "WARNING")


class TestPublishMutex(_MockServerTestCase):
    """F3: Cross-Agent Publish Mutex & Anti-Cannibalization Guard tests."""

    def test_comparator_blackout_boundaries(self) -> None:
        # Alignment Ruling #5: < 90.0m blocked; exact 90.0m (09:00, 12:00, 16:30, 19:30 AST) allowed
        blocked_times = [(9, 1), (10, 17), (11, 59), (16, 31), (18, 0), (19, 29)]
        allowed_times = [(9, 0), (12, 0), (16, 30), (19, 30), (14, 0)]

        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "mutex.json"
            for hh, mm in blocked_times:
                dt = datetime(2026, 12, 8, hh, mm, tzinfo=AST_TZ).astimezone(UTC_TZ)
                res = publish_mutex.check_publish_allowed(
                    channel_id=COMPANY_CHANNEL_ID,
                    topic="Unique Vendor Release Alpha Beta",
                    url="https://vendor.example/unique",
                    mode="shareNow",
                    now_utc=dt,
                    state_path=st,
                    use_live_buffer=False,
                )
                self.assertFalse(res["allowed"], f"Expected {hh:02d}:{mm:02d} AST to be BLOCKED")
                self.assertIn("Comparator blackout", res["summary"])

            for hh, mm in allowed_times:
                dt = datetime(2026, 12, 8, hh, mm, tzinfo=AST_TZ).astimezone(UTC_TZ)
                res = publish_mutex.check_publish_allowed(
                    channel_id=COMPANY_CHANNEL_ID,
                    topic="Unique Vendor Release Alpha Beta",
                    url="https://vendor.example/unique",
                    mode="shareNow",
                    now_utc=dt,
                    state_path=st,
                    use_live_buffer=False,
                )
                self.assertTrue(res["allowed"], f"Expected {hh:02d}:{mm:02d} AST to be ALLOWED: {res['summary']}")

    def test_share_now_cooldown_239_9m_vs_240_0m(self) -> None:
        # Last shareNow at 08:00 AST; check at 11:59:54 AST (239.9m, outside blackout? use 08:30 -> 12:29:54 / 12:30!)
        # 08:30 AST + 240m = 12:30 AST (120m from 10:30, 330m from 18:00 -> clear of blackout!)
        last_dt = datetime(2026, 12, 8, 8, 30, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "mutex.json"
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Earlier Unrelated Patch Advisory",
                url="https://vendor.example/earlier",
                post_id="sn_1",
                mode="shareNow",
                published_at_utc=last_dt,
                state_path=st,
            )
            at_239_9 = last_dt + timedelta(minutes=239.9)
            res_blocked = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Completely Different Juniper Advisory",
                url="https://juniper.example/advisory-99",
                mode="shareNow",
                now_utc=at_239_9,
                state_path=st,
                use_live_buffer=False,
            )
            self.assertFalse(res_blocked["allowed"])
            self.assertIn("cooldown", res_blocked["summary"])

            at_240_0 = last_dt + timedelta(minutes=240.0)
            res_allowed = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Completely Different Juniper Advisory",
                url="https://juniper.example/advisory-99",
                mode="shareNow",
                now_utc=at_240_0,
                state_path=st,
                use_live_buffer=False,
            )
            self.assertTrue(res_allowed["allowed"], res_allowed["summary"])

    def test_daily_share_now_cap_and_ast_midnight_rollover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "mutex.json"
            # Post yesterday at 23:30 AST (20:30Z) — must NOT count toward Dec 08 AST!
            yesterday = datetime(2026, 12, 7, 23, 30, tzinfo=AST_TZ).astimezone(UTC_TZ)
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Yesterday Cisco Switch Release",
                url="https://cisco.example/y1",
                post_id="sn_y",
                mode="shareNow",
                published_at_utc=yesterday,
                state_path=st,
            )
            # 2 posts today on Dec 08 AST: 04:00 and 08:30 AST -> check at 14:00 AST -> ALLOWED
            for idx, (hh, mm) in enumerate([(4, 0), (8, 30)], start=1):
                publish_mutex.record_publish(
                    channel_id=COMPANY_CHANNEL_ID,
                    topic=f"Today Unique Story Number {idx} Alpha{idx}",
                    url=f"https://vendor{idx}.example/post",
                    post_id=f"sn_t{idx}",
                    mode="shareNow",
                    published_at_utc=datetime(2026, 12, 8, hh, mm, tzinfo=AST_TZ).astimezone(UTC_TZ),
                    state_path=st,
                )
            check_dt = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
            res_two = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Third Fresh Fortinet Advisory",
                url="https://fortinet.example/post3",
                mode="shareNow",
                now_utc=check_dt,
                state_path=st,
                use_live_buffer=False,
            )
            self.assertTrue(res_two["allowed"])
            self.assertEqual(res_two["share_now_today_count"], 2)

            # Add 3rd post today at 14:00 AST -> check at 20:00 AST (>240m later, clear of blackout) -> BLOCKED (3/3)
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Third Fresh Fortinet Advisory",
                url="https://fortinet.example/post3",
                post_id="sn_t3",
                mode="shareNow",
                published_at_utc=check_dt,
                state_path=st,
            )
            check_late = datetime(2026, 12, 8, 20, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
            res_three = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Fourth Completely Separate Arista Story",
                url="https://arista.example/post4",
                mode="shareNow",
                now_utc=check_late,
                state_path=st,
                use_live_buffer=False,
            )
            self.assertFalse(res_three["allowed"])
            self.assertEqual(res_three["share_now_today_count"], 3)
            self.assertIn("daily cap", res_three["summary"])

    def test_jaccard_0_54_vs_0_55_cve_url_and_72h_expiry(self) -> None:
        now_utc = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        # 13 shared / 24 union = 0.5417 < 0.55 -> ALLOWED
        base_19 = " ".join(f"tok{i:02d}" for i in range(1, 20))
        cand_54 = " ".join([f"tok{i:02d}" for i in range(1, 14)] + [f"new{i:02d}" for i in range(1, 6)])
        # 11 shared / 20 union = 0.5500 >= 0.55 -> BLOCKED
        base_15 = " ".join(f"alpha{i:02d}" for i in range(1, 16))
        cand_55 = " ".join([f"alpha{i:02d}" for i in range(1, 12)] + [f"beta{i:02d}" for i in range(1, 6)])

        long_body_54 = base_19 + "\n\n" + ("Detailed enterprise security commentary. " * 60)
        long_body_55 = base_15 + "\n\n" + ("Detailed enterprise security commentary. " * 60)

        posts = [
            {
                "id": "p_54",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=10)),
                "text": long_body_54,
            },
            {
                "id": "p_55",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=10)),
                "text": long_body_55,
            },
            {
                "id": "p_cve_url",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=12)),
                "text": "Critical flaw CVE-2026-44556 disclosed\nSee https://vendor.example/advisory/88/",
            },
            {
                "id": "p_old_80h",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=80)),
                "text": "Old flaw CVE-2026-99999 disclosed\nSee https://old.example/advisory/1",
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "mutex.json"
            r54 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic=cand_54,
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertTrue(r54["allowed"], r54["summary"])

            r55 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic=cand_55,
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertFalse(r55["allowed"])
            self.assertIn("Jaccard=0.55", r55["summary"])

            rcve = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Disjoint headline covering cve-2026-44556 exploit",
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertFalse(rcve["allowed"])
            self.assertIn("CVE-2026-44556", rcve["summary"])

            rurl = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Totally Different Title Here",
                url="http://www.vendor.example/advisory/88/?utm_source=rss&ref=feed",
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertFalse(rurl["allowed"])
            self.assertIn("canonical URL", rurl["summary"])

            rold = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Re-examining CVE-2026-99999 follow-up",
                url="https://old.example/advisory/1",
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertTrue(rold["allowed"], rold["summary"])

    def test_cli_exit_codes_and_post_id_dedup_across_live_and_ledger(self) -> None:
        now_utc = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        # Same post_id present in BOTH live Buffer and mutex ledger must count as 1, not 2!
        t1 = datetime(2026, 12, 8, 4, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        t2 = datetime(2026, 12, 8, 8, 30, tzinfo=AST_TZ).astimezone(UTC_TZ)
        self.server.state.posts = [
            {
                "id": "shared_post_1",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "shareNow",
                "sentAt": buffer_client.format_utc_iso(t1),
                "dueAt": buffer_client.format_utc_iso(t1),
                "text": "First morning alert",
            },
            {
                "id": "shared_post_2",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "shareNow",
                "sentAt": buffer_client.format_utc_iso(t2),
                "dueAt": buffer_client.format_utc_iso(t2),
                "text": "Second morning alert",
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "mutex.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rec_code = publish_mutex.main(
                    [
                        "record",
                        "--channel",
                        COMPANY_CHANNEL_ID,
                        "--topic",
                        "First morning alert",
                        "--url",
                        "https://a.example/1",
                        "--post-id",
                        "shared_post_1",
                        "--published-at-utc",
                        buffer_client.format_utc_iso(t1),
                        "--state",
                        str(st),
                    ]
                )
            self.assertEqual(rec_code, 0)

            # Check ALLOWED (exit 0) because shared_post_1 is not double-counted (total today = 2 < 3)
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                res_code = publish_mutex.main(
                    [
                        "check",
                        "--channel",
                        COMPANY_CHANNEL_ID,
                        "--topic",
                        "Distinct afternoon vendor release",
                        "--url",
                        "https://b.example/2",
                        "--now-utc",
                        buffer_client.format_utc_iso(now_utc),
                        "--state",
                        str(st),
                    ]
                )
            self.assertEqual(res_code, 0)
            self.assertNotIn(SYNTHETIC_TOKEN, buf2.getvalue())

            # Check BLOCKED (exit 2) inside Comparator blackout (10:15 AST)
            blackout_utc = datetime(2026, 12, 8, 10, 15, tzinfo=AST_TZ).astimezone(UTC_TZ)
            buf3 = io.StringIO()
            with contextlib.redirect_stdout(buf3):
                blocked_code = publish_mutex.main(
                    [
                        "check",
                        "--channel",
                        COMPANY_CHANNEL_ID,
                        "--topic",
                        "Distinct afternoon vendor release",
                        "--now-utc",
                        buffer_client.format_utc_iso(blackout_utc),
                        "--state",
                        str(st),
                    ]
                )
            self.assertEqual(blocked_code, 2)
            self.assertIn("BLOCKED:", buf3.getvalue())
            self.assertNotIn(SYNTHETIC_TOKEN, buf3.getvalue())

    def test_single_token_jaccard_not_blocked_and_scheduled_slot_collision(self) -> None:
        now_utc = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        posts = [
            {
                "id": "p_one_tok",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "scheduled",
                "shareMode": "customScheduled",
                "dueAt": "2026-12-12T10:30:00+03:00",
                "text": "Fortinet",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "mutex.json"
            # Single token overlap (Jaccard=1.0 but len(intersection)=1 < 2) -> ALLOWED
            r_one = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Fortinet",
                mode="customScheduled",
                due_at="2026-12-12T18:00:00+03:00",
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertTrue(r_one["allowed"], r_one["summary"])

            # Scheduled slot collision: 29m away -> BLOCKED; 30m away -> ALLOWED
            r_col = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Arista Switch Architecture Guide",
                mode="customScheduled",
                due_at="2026-12-12T10:59:00+03:00",
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertFalse(r_col["allowed"])
            self.assertIn("slot collision", r_col["summary"].lower())

            r_ok = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Arista Switch Architecture Guide",
                mode="customScheduled",
                due_at="2026-12-12T11:00:00+03:00",
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertTrue(r_ok["allowed"], r_ok["summary"])


class TestStagingPromoter(_MockServerTestCase):
    """F4: SHA-256 Sealed Staging Vault Promoter tests."""

    def test_png_and_pdf_happy_path_and_idempotency(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "staging_vault"
            mutex_st = Path(tmp) / "publish_mutex.json"
            m_png = make_staged_bundle(
                vault,
                "personal",
                "2026-12-12_0830_cto_blueprint",
                due_at_ast="2026-12-12T08:30:00+03:00",
                media_type="image/png",
                visual_score=92,
                copy_score=90,
            )
            m_pdf = make_staged_bundle(
                vault,
                "personal",
                "2026-12-12_1230_cyber_day7",
                due_at_ast="2026-12-12T12:30:00+03:00",
                media_type="application/pdf",
                doc_title="30-Day Cybersecurity Day 7 Blueprint",
                visual_score=95,
                copy_score=90,
            )

            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res["promoted"]), 2)
            self.assertEqual(len(res["blocked"]), 0)

            # Verify manifest updated atomically with promoted_post_id
            png_manifest = json.loads(m_png.read_text(encoding="utf-8"))
            pdf_manifest = json.loads(m_pdf.read_text(encoding="utf-8"))
            self.assertTrue(png_manifest["promoted_post_id"].startswith("mock_post_"))
            self.assertTrue(pdf_manifest["promoted_post_id"].startswith("mock_post_"))

            # Verify PDF TUS metadata & document.title sent to createPost
            tus_reqs = [r for r in self.server.state.recorded_requests if r.get("path") == "/uploads"]
            self.assertEqual(tus_reqs[1]["metadata"]["filetype"], "application/pdf")
            create_reqs = [r for r in self.server.state.recorded_requests if r.get("op") == "create_post"]
            self.assertEqual(
                create_reqs[1]["variables"]["input"]["assets"][0]["document"]["title"],
                "30-Day Cybersecurity Day 7 Blueprint",
            )
            self.assertIn("firstComment", create_reqs[0]["variables"]["input"]["metadata"]["linkedin"])

            # Idempotent re-run skips both already-promoted bundles
            res2 = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res2["promoted"]), 0)
            self.assertEqual(len(res2["skipped"]), 2)
            self.assertTrue(all(s["code"] == "ALREADY_PROMOTED" for s in res2["skipped"]))

    def test_legacy_moderator_gate_pdf_interop(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "staging_vault"
            mutex_st = Path(tmp) / "publish_mutex.json"
            make_staged_bundle(
                vault,
                "personal",
                "2026-12-13_1230_legacy_ok",
                due_at_ast="2026-12-13T12:30:00+03:00",
                media_type="application/pdf",
                doc_title="Legacy Deck Day 8",
                legacy_pdf_report=True,
                legacy_pdf_pages=12,
                legacy_pdf_notes="APPROVED (Score 96/100) — all 12 slides verified.",
            )
            make_staged_bundle(
                vault,
                "personal",
                "2026-12-13_2030_legacy_low_score",
                due_at_ast="2026-12-13T20:30:00+03:00",
                media_type="application/pdf",
                doc_title="Legacy Deck Low Score",
                legacy_pdf_report=True,
                legacy_pdf_pages=12,
                legacy_pdf_notes="APPROVED (Score 94/100) — minor overlap.",
            )
            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res["promoted"]), 1)
            self.assertEqual(res["promoted"][0]["bundle"], "2026-12-13_1230_legacy_ok")
            self.assertEqual(len(res["blocked"]), 1)
            self.assertEqual(res["blocked"][0]["code"], "VISUAL_SCORE_TOO_LOW")

    def test_score_floors_and_tamper_rejections_make_zero_uploads(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "staging_vault"
            mutex_st = Path(tmp) / "publish_mutex.json"
            make_staged_bundle(vault, "personal", "b1_png91", due_at_ast="2026-12-12T08:30:00+03:00", visual_score=91, copy_score=95)
            make_staged_bundle(vault, "personal", "b2_pdf94", due_at_ast="2026-12-12T12:30:00+03:00", media_type="application/pdf", visual_score=94, copy_score=95)
            make_staged_bundle(vault, "personal", "b3_copy89", due_at_ast="2026-12-12T16:30:00+03:00", visual_score=95, copy_score=89)
            make_staged_bundle(vault, "personal", "b4_status", due_at_ast="2026-12-12T20:30:00+03:00", mod_status="NEEDS_VISUAL_MODERATOR")
            make_staged_bundle(vault, "personal", "b5_tamper_media", due_at_ast="2026-12-13T08:30:00+03:00", tamper_media=True)
            make_staged_bundle(vault, "personal", "b6_tamper_text", due_at_ast="2026-12-13T12:30:00+03:00", tamper_text=True)
            make_staged_bundle(vault, "personal", "b7_report_sha", due_at_ast="2026-12-13T16:30:00+03:00", mismatch_report_media_sha=True)
            make_staged_bundle(vault, "personal", "b8_markdown", due_at_ast="2026-12-13T20:30:00+03:00", text_override="**Bold Markdown** #VinaysTakeOnTech")

            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res["promoted"]), 0)
            self.assertEqual(len(res["blocked"]), 8)
            codes = {b["bundle"]: b["code"] for b in res["blocked"]}
            self.assertEqual(codes["b1_png91"], "VISUAL_SCORE_TOO_LOW")
            self.assertEqual(codes["b2_pdf94"], "VISUAL_SCORE_TOO_LOW")
            self.assertEqual(codes["b3_copy89"], "COPY_SCORE_TOO_LOW")
            self.assertEqual(codes["b4_status"], "MODERATOR_NOT_APPROVED")
            self.assertEqual(codes["b5_tamper_media"], "MEDIA_SHA256_MISMATCH")
            self.assertEqual(codes["b6_tamper_text"], "TEXT_SHA256_MISMATCH")
            self.assertEqual(codes["b7_report_sha"], "REPORT_MEDIA_SHA_MISMATCH")
            self.assertEqual(codes["b8_markdown"], "COPY_POLICY_VIOLATION")

            tus_reqs = [r for r in self.server.state.recorded_requests if r.get("path") == "/uploads"]
            create_reqs = [r for r in self.server.state.recorded_requests if r.get("op") == "create_post"]
            self.assertEqual(len(tus_reqs), 0)
            self.assertEqual(len(create_reqs), 0)

    def test_dry_run_and_dynamic_org_limit(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "staging_vault"
            mutex_st = Path(tmp) / "publish_mutex.json"
            m_path = make_staged_bundle(
                vault,
                "company",
                "2026-12-14_1030_comparator",
                due_at_ast="2026-12-14T10:30:00+03:00",
                media_type="image/png",
                visual_score=94,
                copy_score=92,
            )
            res_dry = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc, dry_run=True
            )
            self.assertEqual(len(res_dry["would_promote"]), 1)
            self.assertEqual(len(res_dry["promoted"]), 0)
            self.assertIsNone(json.loads(m_path.read_text(encoding="utf-8"))["promoted_post_id"])
            self.assertEqual(
                len([r for r in self.server.state.recorded_requests if r.get("path") == "/uploads"]), 0
            )

            # Enforce dynamic org limit = 10 when 10 scheduled posts already exist
            self.server.state.org_limits["scheduledPosts"] = 10
            self.server.state.posts = [
                {
                    "id": f"existing_{i}",
                    "channelId": COMPANY_CHANNEL_ID,
                    "status": "scheduled",
                    "dueAt": f"2026-12-{15 + i // 2:02d}T{10 if i % 2 == 0 else 18}:30:00+03:00",
                    "text": f"Existing post {i}",
                }
                for i in range(10)
            ]
            res_cap = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc, dry_run=False
            )
            self.assertEqual(len(res_cap["promoted"]), 0)
            self.assertEqual(res_cap["skipped"][0]["code"], "SCHEDULED_LIMIT_REACHED")
            self.assertEqual(
                len([r for r in self.server.state.recorded_requests if r.get("op") == "create_post"]), 0
            )


class TestProgramDashboard(_MockServerTestCase):
    """F5: Executive Program Manager Dashboard generator tests."""

    def test_graceful_degradation_m1_only_and_full_synthesis(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            vault_dir = root / "staging_vault"
            state_dir.mkdir()
            out_md = state_dir / "EXECUTIVE_DASHBOARD.md"
            out_json = state_dir / "executive_dashboard.json"

            # 1) M1-only state (only runway_status.json + 1 staged bundle; NO M2/M3 files)
            runway_payload = {
                "generated_utc": "2026-12-08T10:00:00Z",
                "generated_ast": "2026-12-08T13:00:00+03:00",
                "sla_floor_hours": 48,
                "sla_target_hours": 72,
                "org_scheduled_limit": 5000,
                "overall_status": "HEALTHY",
                "channels": {
                    "personal": {
                        "channel_id": PERSONAL_CHANNEL_ID,
                        "scheduled_count": 12,
                        "draft_count": 0,
                        "runway_hours": 79.4,
                        "sla_48h_ok": True,
                        "sla_72h_ok": True,
                        "missing_slots_48h": [],
                        "missing_slots_72h": [],
                        "slot_drifts": [],
                        "missing_first_comment_ids": [],
                        "orphan_drafts": [],
                    },
                    "company": {
                        "channel_id": COMPANY_CHANNEL_ID,
                        "scheduled_count": 7,
                        "draft_count": 0,
                        "runway_hours": 76.9,
                        "sla_48h_ok": True,
                        "sla_72h_ok": True,
                        "missing_slots_48h": [],
                        "missing_slots_72h": [],
                        "slot_drifts": [],
                        "missing_first_comment_ids": [],
                        "orphan_drafts": [],
                        "share_now_today_count": 1,
                        "share_now_cooldown_ok": True,
                    },
                },
                "dispatch_orders": [],
            }
            (state_dir / "runway_status.json").write_text(json.dumps(runway_payload), encoding="utf-8")
            make_staged_bundle(vault_dir, "personal", "2026-12-13_0830_staged")

            dash = program_dashboard.generate_dashboard(
                state_dir=state_dir,
                vault_dir=vault_dir,
                out_md=out_md,
                out_json=out_json,
                now_utc=now_utc,
            )
            self.assertEqual(dash["overall_status"], "HEALTHY")
            self.assertFalse(dash["growth_kpi"]["available"])
            self.assertEqual(dash["staging_vault"]["personal"]["ready_unpromoted"], 1)
            md_text = out_md.read_text(encoding="utf-8")
            self.assertIn("79.4h", md_text)
            self.assertIn("Awaiting M2/M3 sync", md_text)
            self.assertNotIn(SYNTHETIC_TOKEN, md_text)

            # 2) Enriched state with M2/M3 files present
            (state_dir / "growth_kpi.json").write_text(
                json.dumps(
                    {
                        "current_followers": 3250,
                        "target_followers": 15000,
                        "pacing_status": "ON_TRACK",
                        "daily_velocity": 265,
                        "required_daily_velocity": 250,
                        "ssi_total": 87,
                    }
                ),
                encoding="utf-8",
            )
            (state_dir / "metrics_ledger.json").write_text(
                json.dumps({"generated_utc": "2026-12-08T09:00:00Z", "post_count": 42}),
                encoding="utf-8",
            )
            (state_dir / "editorial_calendar.json").write_text(
                json.dumps({"generated_utc": "2026-12-08T09:00:00Z", "days": 14}),
                encoding="utf-8",
            )
            (state_dir / "audit_report.json").write_text(
                json.dumps({"overall_status": "PASS", "findings": []}),
                encoding="utf-8",
            )

            dash2 = program_dashboard.generate_dashboard(
                state_dir=state_dir,
                vault_dir=vault_dir,
                out_md=out_md,
                out_json=out_json,
                now_utc=now_utc,
            )
            self.assertTrue(dash2["growth_kpi"]["available"])
            self.assertTrue(dash2["metrics_summary"]["available"])
            self.assertTrue(dash2["compliance_summary"]["available"])
            md_text2 = out_md.read_text(encoding="utf-8")
            self.assertIn("3250", md_text2)
            self.assertIn("87/100", md_text2)
            self.assertNotIn(SYNTHETIC_TOKEN, md_text2)


class TestAdversarialHardeningRegressions(_MockServerTestCase):
    """Iteration 2 regression tests covering D1-D5, C2-1..C2-5, and H1-H3."""

    def test_d1_sanitize_before_slice_and_no_json_decode_chaining(self) -> None:
        synth_access = "SYNTH_ACCESS_TOK_8877665544"
        synth_webhook = "https://hooks.zapier.com/hooks/catch/999/SYNTH_HOOK_XYZ"
        saved_extra = {k: os.environ.get(k) for k in ("BUFFER_ACCESS_TOKEN", "BUFFER_WEBHOOK_URL")}
        os.environ["BUFFER_ACCESS_TOKEN"] = synth_access
        os.environ["BUFFER_WEBHOOK_URL"] = synth_webhook
        try:
            client = BufferClient(max_retries=0)
            # 1) HTTP 500 with secret straddling the 300-char boundary
            body_500 = ("X" * 290) + SYNTHETIC_TOKEN + " " + synth_access
            self.server.state.http_faults = [(500, body_500)]
            with self.assertRaises(BufferAPIError) as ctx500:
                client.get_organization_limits()
            msg500 = str(ctx500.exception)
            self.assertNotIn(SYNTHETIC_TOKEN[:10], msg500)
            self.assertNotIn(SYNTHETIC_TOKEN, msg500)
            self.assertNotIn(synth_access[:10], msg500)
            self.assertIn("[REDACTED]", msg500)

            # 2) HTTP 200 invalid JSON with secret straddling the 240-char boundary
            bad_json = "{" + ("a" * 230) + SYNTHETIC_TOKEN + " " + synth_access + " " + synth_webhook
            self.server.state.http_faults = [(200, bad_json)]
            with self.assertRaises(BufferAPIError) as ctx200:
                client.get_organization_limits()
            msg200 = str(ctx200.exception)
            self.assertNotIn(SYNTHETIC_TOKEN[:10], msg200)
            self.assertNotIn(SYNTHETIC_TOKEN, msg200)
            self.assertNotIn(synth_access, msg200)
            self.assertNotIn(synth_webhook, msg200)
            self.assertIn("[REDACTED", msg200)
            # Exception cause MUST be suppressed so JSONDecodeError.doc is never retained
            self.assertIsNone(ctx200.exception.__cause__)
        finally:
            for k, v in saved_extra.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_d2_graphql_error_code_and_client_repr_sanitization(self) -> None:
        synth_webhook = "https://hook.us1.make.com/SYNTH_SECRET_HOOK_12345"
        saved_hook = os.environ.get("BUFFER_WEBHOOK_URL")
        os.environ["BUFFER_WEBHOOK_URL"] = synth_webhook
        try:
            # 1) graphql_errors[].code containing secret
            client = BufferClient(max_retries=0)
            self.server.state.next_graphql_errors = [
                {
                    "message": f"Bad Bearer {SYNTHETIC_TOKEN}",
                    "extensions": {"code": f"ERR_{SYNTHETIC_TOKEN}"},
                }
            ]
            with self.assertRaises(BufferAPIError) as ctx:
                client.get_organization_limits()
            self.assertEqual(len(ctx.exception.graphql_errors), 1)
            err_code = ctx.exception.graphql_errors[0]["code"]
            self.assertNotIn(SYNTHETIC_TOKEN, err_code)
            self.assertIn("[REDACTED]", err_code)

            # 2) BufferClient.__repr__ / __str__ with secrets embedded in graphql_url
            url_with_secrets = (
                f"http://127.0.0.1/graphql?token={SYNTHETIC_TOKEN}&hook={synth_webhook}"
            )
            client2 = BufferClient(api_key=SYNTHETIC_TOKEN, graphql_url=url_with_secrets)
            for rendered in (repr(client2), str(client2)):
                self.assertNotIn(SYNTHETIC_TOKEN, rendered)
                self.assertNotIn(synth_webhook, rendered)
                self.assertIn("[REDACTED]", rendered)
        finally:
            if saved_hook is None:
                os.environ.pop("BUFFER_WEBHOOK_URL", None)
            else:
                os.environ["BUFFER_WEBHOOK_URL"] = saved_hook

    def test_d3_corrupted_publish_mutex_state_degrades_safely(self) -> None:
        now_utc = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        corrupted_payloads = [
            {"version": "not_an_int", "entries": []},
            {"version": [1], "entries": []},
            {
                "version": 1,
                "entries": [
                    {
                        "channel_id": COMPANY_CHANNEL_ID,
                        "post_id": "bad_ts",
                        "topic": "Bad TS Entry",
                        "published_at_utc": "NOT-A-DATE",
                        "urls": 12345,
                        "cves": 999,
                    }
                ],
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, payload in enumerate(corrupted_payloads):
                st = Path(tmp) / f"corrupt_{idx}.json"
                st.write_text(json.dumps(payload), encoding="utf-8")
                chk = publish_mutex.check_publish_allowed(
                    channel_id=COMPANY_CHANNEL_ID,
                    topic="Completely Fresh Juniper Release",
                    url="https://juniper.example/fresh",
                    mode="shareNow",
                    now_utc=now_utc,
                    state_path=st,
                    use_live_buffer=False,
                )
                self.assertTrue(chk["allowed"], f"Case {idx}: {chk['summary']}")
                rec = publish_mutex.record_publish(
                    channel_id=COMPANY_CHANNEL_ID,
                    topic="Completely Fresh Juniper Release",
                    url="https://juniper.example/fresh",
                    post_id=f"ok_{idx}",
                    mode="shareNow",
                    published_at_utc=now_utc,
                    state_path=st,
                )
                self.assertTrue(rec["ok"])

    def test_d4_malformed_ipv6_url_does_not_crash_publish_mutex(self) -> None:
        self.assertEqual(publish_mutex.canonicalize_url("http://[::1"), "")
        now_utc = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        posts = [
            {
                "id": "p_bad_url",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "customScheduled",
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=2)),
                "text": "Broken link http://[::1 in post body",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "mutex.json"
            res = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Distinct Clean Advisory",
                url="https://vendor.example/clean",
                mode="shareNow",
                now_utc=now_utc,
                state_path=st,
                buffer_posts=posts,
                use_live_buffer=False,
            )
            self.assertTrue(res["allowed"], res["summary"])

    def test_d5_comparator_blackout_channel_filter_and_local_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "mutex.json"
            # (a) Personal scheduled post at 13:30 AST MUST NOT trigger Company blackout
            check_1330 = datetime(2026, 12, 8, 13, 30, tzinfo=AST_TZ).astimezone(UTC_TZ)
            mixed_posts = [
                {
                    "id": "pers_sched_1",
                    "channelId": PERSONAL_CHANNEL_ID,
                    "status": "scheduled",
                    "shareMode": "customScheduled",
                    "dueAt": "2026-12-08T13:30:00+03:00",
                    "text": "Personal scheduled deck",
                }
            ]
            res_a = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Company Breaking Patch Alert",
                url="https://vendor.example/patch-a",
                mode="shareNow",
                now_utc=check_1330,
                state_path=st,
                buffer_posts=mixed_posts,
                use_live_buffer=False,
            )
            self.assertTrue(res_a["allowed"], f"Personal post triggered Company blackout: {res_a['summary']}")

            # (b) Local ledger customScheduled Company post at 14:00 AST MUST trigger blackout at 14:15 AST
            sched_1400 = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Scheduled Company Comparator Post",
                url="https://vendor.example/comp-1400",
                post_id="comp_sched_local",
                mode="customScheduled",
                published_at_utc=sched_1400,
                state_path=st,
            )
            check_1415 = datetime(2026, 12, 8, 14, 15, tzinfo=AST_TZ).astimezone(UTC_TZ)
            res_b = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Distinct Breaking Fortinet Update",
                url="https://fortinet.example/breaking-1415",
                mode="shareNow",
                now_utc=check_1415,
                state_path=st,
                use_live_buffer=False,
            )
            self.assertFalse(res_b["allowed"])
            self.assertIn("Comparator blackout", res_b["summary"])

    def test_c2_1_staging_promoter_rejects_absolute_path_escape(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "staging_vault"
            mutex_st = root / "publish_mutex.json"

            # 1) text_file pointing to /etc/hosts must fail at Gate 1 (MISSING_TEXT_FILE), not COPY_POLICY_VIOLATION
            m1 = make_staged_bundle(vault, "personal", "esc_hosts", due_at_ast="2026-12-12T08:30:00+03:00")
            data1 = json.loads(m1.read_text(encoding="utf-8"))
            data1["text_file"] = "/etc/hosts"
            m1.write_text(json.dumps(data1), encoding="utf-8")

            # 2) External valid files with matching SHA-256 hashes outside bundle_dir must be rejected
            ext_dir = root / "outside_bundle"
            ext_dir.mkdir()
            ext_text = "Valid external post #VinaysTakeOnTech https://example.com/ext @Cisco"
            ext_txt_path = ext_dir / "post.txt"
            ext_png_path = ext_dir / "visual.png"
            ext_txt_path.write_text(ext_text, encoding="utf-8")
            ext_png_bytes = make_valid_png_bytes()
            ext_png_path.write_bytes(ext_png_bytes)
            ext_txt_sha = hashlib.sha256(ext_text.encode("utf-8")).hexdigest()
            ext_png_sha = hashlib.sha256(ext_png_bytes).hexdigest()

            m2 = make_staged_bundle(vault, "personal", "esc_ext_files", due_at_ast="2026-12-12T12:30:00+03:00")
            rep2_path = m2.parent / "mod_report.json"
            rep2 = json.loads(rep2_path.read_text(encoding="utf-8"))
            rep2["image_sha256"] = ext_png_sha
            rep2["text_sha256"] = ext_txt_sha
            rep2_path.write_text(json.dumps(rep2), encoding="utf-8")
            data2 = json.loads(m2.read_text(encoding="utf-8"))
            data2["text_file"] = str(ext_txt_path)
            data2["media_file"] = str(ext_png_path)
            data2["expected_text_sha256"] = ext_txt_sha
            data2["expected_media_sha256"] = ext_png_sha
            m2.write_text(json.dumps(data2), encoding="utf-8")

            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res["promoted"]), 0)
            codes = {b["bundle"]: b["code"] for b in res["blocked"]}
            self.assertEqual(codes["esc_hosts"], "MISSING_TEXT_FILE")
            self.assertEqual(codes["esc_ext_files"], "MISSING_TEXT_FILE")
            self.assertEqual(
                len([r for r in self.server.state.recorded_requests if r.get("path") == "/uploads"]), 0
            )

    def test_c2_2_staging_promoter_rejects_nan_infinity_and_out_of_range_scores(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "staging_vault"
            mutex_st = Path(tmp) / "publish_mutex.json"

            # 1) NaN visual & copy scores (raw JSON literal)
            m_nan = make_staged_bundle(vault, "personal", "b_nan", due_at_ast="2026-12-12T08:30:00+03:00")
            rep_nan_path = m_nan.parent / "mod_report.json"
            rep_nan_text = rep_nan_path.read_text(encoding="utf-8").replace('"visual_score": 94', '"visual_score": NaN').replace('"copy_score": 92', '"copy_score": NaN')
            rep_nan_path.write_text(rep_nan_text, encoding="utf-8")

            # 2) Infinity visual score
            m_inf = make_staged_bundle(vault, "personal", "b_inf", due_at_ast="2026-12-12T12:30:00+03:00")
            rep_inf_path = m_inf.parent / "mod_report.json"
            rep_inf_path.write_text(
                rep_inf_path.read_text(encoding="utf-8").replace('"visual_score": 94', '"visual_score": Infinity'),
                encoding="utf-8",
            )

            # 3) Out-of-range canonical score 999
            make_staged_bundle(vault, "personal", "b_999", due_at_ast="2026-12-12T16:30:00+03:00", visual_score=999, copy_score=95)

            # 4) Out-of-range moderator_score 105
            make_staged_bundle(vault, "personal", "b_mod105", due_at_ast="2026-12-12T20:30:00+03:00", visual_score=95, copy_score=95, moderator_score=105)

            # 5) Legacy PDF out-of-range score 101/100 and 999/100
            make_staged_bundle(
                vault,
                "personal",
                "b_leg101",
                due_at_ast="2026-12-13T12:30:00+03:00",
                media_type="application/pdf",
                doc_title="Out of Range Legacy 101",
                legacy_pdf_report=True,
                legacy_pdf_pages=12,
                legacy_pdf_notes="APPROVED (Score 101/100) — invalid upper bound.",
            )
            make_staged_bundle(
                vault,
                "personal",
                "b_leg999",
                due_at_ast="2026-12-13T20:30:00+03:00",
                media_type="application/pdf",
                doc_title="Out of Range Legacy 999",
                legacy_pdf_report=True,
                legacy_pdf_pages=12,
                legacy_pdf_notes="APPROVED (Score 999/100) — invalid upper bound.",
            )

            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res["promoted"]), 0)
            codes = {b["bundle"]: b["code"] for b in res["blocked"]}
            for slug in ("b_nan", "b_inf", "b_999", "b_mod105", "b_leg101", "b_leg999"):
                self.assertEqual(codes[slug], "INVALID_MODERATOR_SCORES", f"{slug} -> {codes.get(slug)}")

    def test_c2_3_parse_iso_datetime_safe_degradation_and_strict_cli_now_utc(self) -> None:
        self.assertIsNone(buffer_client.parse_iso_datetime("NOT-A-DATE"))
        self.assertIsNone(buffer_client.parse_iso_datetime("2026-99-99"))

        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "staging_vault"
            state_dir = root / "state"
            state_dir.mkdir()
            mutex_st = state_dir / "publish_mutex.json"

            # One bad due_at_ast manifest alongside one valid bundle
            bad_m = make_staged_bundle(vault, "personal", "a_bad_due", due_at_ast="2026-12-12T08:30:00+03:00")
            bad_data = json.loads(bad_m.read_text(encoding="utf-8"))
            bad_data["due_at_ast"] = "NOT-A-VALID-DATE"
            bad_m.write_text(json.dumps(bad_data), encoding="utf-8")
            make_staged_bundle(vault, "personal", "b_valid_bundle", due_at_ast="2026-12-12T12:30:00+03:00")

            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res["promoted"]), 1)
            self.assertEqual(res["promoted"][0]["bundle"], "b_valid_bundle")
            self.assertEqual(res["blocked"][0]["code"], "INVALID_DUE_AT")

            # Watchdog with malformed post dueAt does not crash
            self.server.state.posts = [
                {
                    "id": "bad_due_post",
                    "channelId": PERSONAL_CHANNEL_ID,
                    "status": "scheduled",
                    "dueAt": "NOT-A-DATE",
                    "text": "Broken date",
                }
            ]
            rw = runway_watchdog.audit_runway(now_utc=now_utc)
            self.assertIn("overall_status", rw)

            # Dashboard with malformed manifest due_at_ast + malformed publish_mutex published_at_utc
            mutex_st.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "entries": [
                            {
                                "channel_id": COMPANY_CHANNEL_ID,
                                "post_id": "m1",
                                "mode": "shareNow",
                                "published_at_utc": "bad-ts",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            dash = program_dashboard.generate_dashboard(
                state_dir=state_dir,
                vault_dir=vault,
                out_md=state_dir / "EXECUTIVE_DASHBOARD.md",
                out_json=state_dir / "executive_dashboard.json",
                now_utc=now_utc,
            )
            self.assertEqual(dash["staging_vault"]["personal"]["malformed"], 1)

            # All 4 CLI main() entrypoints reject invalid --now-utc with exit 1
            cli_calls = [
                (runway_watchdog.main, ["--dry-run", "--now-utc", "NOT-A-DATE"]),
                (
                    publish_mutex.main,
                    [
                        "check",
                        "--channel",
                        COMPANY_CHANNEL_ID,
                        "--topic",
                        "Test",
                        "--no-live-buffer",
                        "--now-utc",
                        "NOT-A-DATE",
                    ],
                ),
                (staging_promoter.main, ["--vault-dir", str(vault), "--dry-run", "--now-utc", "NOT-A-DATE"]),
                (
                    program_dashboard.main,
                    [
                        "--state-dir",
                        str(state_dir),
                        "--vault-dir",
                        str(vault),
                        "--out-md",
                        str(state_dir / "d.md"),
                        "--out-json",
                        str(state_dir / "d.json"),
                        "--now-utc",
                        "NOT-A-DATE",
                    ],
                ),
            ]
            for fn, argv in cli_calls:
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    rc = fn(argv)
                self.assertEqual(rc, 1, f"{fn.__module__} accepted invalid --now-utc")
                self.assertIn("Invalid --now-utc", err_buf.getvalue())

    def test_c2_4_runway_watchdog_no_pre_comparison_rounding_false_pass(self) -> None:
        # 47h 58m = 47.9667h < 48.0h -> MUST report 47.9, sla_48h_ok=False, CRITICAL + P0
        now_ast = datetime(2026, 12, 8, 12, 32, 0, tzinfo=AST_TZ)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 47.99)
            + make_scheduled_slot_posts("company", now_ast, 84.0)
        )
        rep47 = runway_watchdog.audit_runway(now_utc=now_ast.astimezone(UTC_TZ))
        p47 = rep47["channels"]["personal"]
        self.assertEqual(p47["runway_hours"], 47.9)
        self.assertFalse(p47["sla_48h_ok"])
        self.assertEqual(rep47["overall_status"], "CRITICAL")
        p0_orders = [o for o in rep47["dispatch_orders"] if o["priority"] == "P0" and o["channel"] == "personal"]
        self.assertGreaterEqual(len(p0_orders), 1)

        # 71h 58m = 71.9667h < 72.0h -> MUST report 71.9, sla_48h_ok=True, sla_72h_ok=False, WARNING + P1
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 71.99)
            + make_scheduled_slot_posts("company", now_ast, 84.0)
        )
        rep71 = runway_watchdog.audit_runway(now_utc=now_ast.astimezone(UTC_TZ))
        p71 = rep71["channels"]["personal"]
        self.assertEqual(p71["runway_hours"], 71.9)
        self.assertTrue(p71["sla_48h_ok"])
        self.assertFalse(p71["sla_72h_ok"])
        self.assertEqual(rep71["overall_status"], "WARNING")
        p1_orders = [o for o in rep71["dispatch_orders"] if o["priority"] == "P1" and o["channel"] == "personal"]
        self.assertGreaterEqual(len(p1_orders), 1)

    def test_c2_5_non_list_issues_blocked_and_dashboard_null_runway_non_list_findings(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "staging_vault"
            state_dir = root / "state"
            state_dir.mkdir()
            mutex_st = state_dir / "publish_mutex.json"

            # 1) staging_promoter rejects non-list layout_issues and copy_issues
            m_li = make_staged_bundle(vault, "personal", "b_str_layout", due_at_ast="2026-12-12T08:30:00+03:00")
            r_li_path = m_li.parent / "mod_report.json"
            r_li = json.loads(r_li_path.read_text(encoding="utf-8"))
            r_li["layout_issues"] = "overlap detected"
            r_li_path.write_text(json.dumps(r_li), encoding="utf-8")

            m_ci = make_staged_bundle(vault, "personal", "b_str_copy", due_at_ast="2026-12-12T12:30:00+03:00")
            r_ci_path = m_ci.parent / "mod_report.json"
            r_ci = json.loads(r_ci_path.read_text(encoding="utf-8"))
            r_ci["copy_issues"] = "markdown detected"
            r_ci_path.write_text(json.dumps(r_ci), encoding="utf-8")

            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res["promoted"]), 0)
            codes = {b["bundle"]: b["code"] for b in res["blocked"]}
            self.assertEqual(codes["b_str_layout"], "LAYOUT_ISSUES_PRESENT")
            self.assertEqual(codes["b_str_copy"], "COPY_ISSUES_PRESENT")

            # 2) program_dashboard tolerates findings=42 and runway_hours=null without crashing
            (state_dir / "audit_report.json").write_text(
                json.dumps({"overall_status": "WARNING", "findings": 42}),
                encoding="utf-8",
            )
            (state_dir / "runway_status.json").write_text(
                json.dumps(
                    {
                        "overall_status": "WARNING",
                        "channels": {
                            "personal": {
                                "runway_hours": None,
                                "sla_48h_ok": True,
                                "sla_72h_ok": False,
                            },
                            "company": {
                                "runway_hours": "bad_float",
                                "sla_48h_ok": True,
                                "sla_72h_ok": True,
                            },
                        },
                        "dispatch_orders": [],
                    }
                ),
                encoding="utf-8",
            )
            out_md = state_dir / "EXECUTIVE_DASHBOARD.md"
            dash = program_dashboard.generate_dashboard(
                state_dir=state_dir,
                vault_dir=vault,
                out_md=out_md,
                out_json=state_dir / "executive_dashboard.json",
                now_utc=now_utc,
            )
            self.assertEqual(dash["overall_status"], "WARNING")
            self.assertIn("0.0h", out_md.read_text(encoding="utf-8"))

    def test_h1_body_only_cve_and_secondary_url_dedupe_in_gate6(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        self.server.state.posts = [
            {
                "id": "sent_cve_url",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "sent",
                "shareMode": "shareNow",
                "sentAt": buffer_client.format_utc_iso(now_utc - timedelta(hours=6)),
                "text": "Earlier Alert Headline\nDetails on CVE-2026-44556 and https://advisory.example/sec/99",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "staging_vault"
            mutex_st = Path(tmp) / "publish_mutex.json"

            # Bundle 1: Distinct headline, duplicate CVE on line 3
            make_staged_bundle(
                vault,
                "company",
                "b_body_cve",
                due_at_ast="2026-12-14T10:30:00+03:00",
                text_override=(
                    "Completely Unique Enterprise Firewall Analysis\n\n"
                    "Deep dive into CVE-2026-44556 mitigation steps.\n"
                    "Ref: https://unique-site.example/post-1 #VinaysTakeOnTech"
                ),
            )
            # Bundle 2: Distinct headline & primary URL, duplicate 2nd URL on line 4
            make_staged_bundle(
                vault,
                "company",
                "b_body_url2",
                due_at_ast="2026-12-14T18:00:00+03:00",
                text_override=(
                    "Completely Unique Cloud Routing Architecture\n\n"
                    "Primary doc: https://fresh-doc.example/guide\n"
                    "Secondary ref: http://www.advisory.example/sec/99/?utm_source=x #VinaysTakeOnTech"
                ),
            )
            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc
            )
            self.assertEqual(len(res["promoted"]), 0)
            by_bundle = {b["bundle"]: b for b in res["blocked"]}
            self.assertEqual(by_bundle["b_body_cve"]["code"], "MUTEX_BLOCKED")
            self.assertIn("CVE-2026-44556", by_bundle["b_body_cve"]["reason"])
            self.assertEqual(by_bundle["b_body_url2"]["code"], "MUTEX_BLOCKED")
            self.assertIn("canonical URL", by_bundle["b_body_url2"]["reason"])

    def test_h2_dry_run_virtual_cap_and_slot_collision_tracking(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "staging_vault"
            mutex_st = Path(tmp) / "publish_mutex.json"

            # 1) Dynamic org limit = 1 with 2 valid bundles -> dry_run promotes 1 virtually & skips 2nd
            self.server.state.org_limits["scheduledPosts"] = 1
            m1 = make_staged_bundle(vault, "personal", "b1_cap", due_at_ast="2026-12-12T08:30:00+03:00")
            m2 = make_staged_bundle(vault, "personal", "b2_cap", due_at_ast="2026-12-12T12:30:00+03:00")
            res_cap = staging_promoter.promote_staged_bundles(
                vault_dir=vault, mutex_state=mutex_st, now_utc=now_utc, dry_run=True
            )
            self.assertEqual(len(res_cap["would_promote"]), 1)
            self.assertEqual(len(res_cap["skipped"]), 1)
            self.assertEqual(res_cap["skipped"][0]["code"], "SCHEDULED_LIMIT_REACHED")
            # Zero HTTP mutations & zero disk writes
            self.assertIsNone(json.loads(m1.read_text(encoding="utf-8"))["promoted_post_id"])
            self.assertIsNone(json.loads(m2.read_text(encoding="utf-8"))["promoted_post_id"])
            self.assertEqual(
                len([r for r in self.server.state.recorded_requests if r.get("path") == "/uploads"]), 0
            )
            self.assertFalse(mutex_st.exists())

            # 2) Intra-vault slot collision (<30m apart) caught in --dry-run
            self.server.state.org_limits["scheduledPosts"] = 5000
            vault2 = Path(tmp) / "staging_vault_col"
            make_staged_bundle(vault2, "personal", "c1_slot", due_at_ast="2026-12-12T08:30:00+03:00")
            make_staged_bundle(vault2, "personal", "c2_slot", due_at_ast="2026-12-12T08:45:00+03:00")
            res_col = staging_promoter.promote_staged_bundles(
                vault_dir=vault2, mutex_state=mutex_st, now_utc=now_utc, dry_run=True
            )
            self.assertEqual(len(res_col["would_promote"]), 1)
            self.assertEqual(len(res_col["skipped"]), 1)
            self.assertEqual(res_col["skipped"][0]["code"], "SLOT_ALREADY_OCCUPIED")

    def test_h3_channel_health_and_error_posts_emit_p0_orders_and_critical_alerts(self) -> None:
        now_ast = datetime(2026, 12, 8, 8, 30, tzinfo=AST_TZ)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 84.0)
            + make_scheduled_slot_posts("company", now_ast, 84.0)
            + [
                {
                    "id": "err_post_1",
                    "channelId": PERSONAL_CHANNEL_ID,
                    "status": "error",
                    "dueAt": "2026-12-08T08:30:00+03:00",
                    "text": "Failed delivery post",
                }
            ]
        )
        self.server.state.channels[COMPANY_CHANNEL_ID]["isDisconnected"] = True
        rep = runway_watchdog.audit_runway(now_utc=now_ast.astimezone(UTC_TZ))
        self.assertEqual(rep["overall_status"], "CRITICAL")
        actions = {(o["priority"], o["channel"], o["action"], o["target_skill"]) for o in rep["dispatch_orders"]}
        self.assertIn(("P0", "company", "restore_channel_health", "vtt-program-manager"), actions)
        self.assertIn(("P0", "personal", "investigate_error_posts", "vtt-program-manager"), actions)

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            vault_dir = Path(tmp) / "staging_vault"
            state_dir.mkdir()
            (state_dir / "runway_status.json").write_text(json.dumps(rep), encoding="utf-8")
            dash = program_dashboard.generate_dashboard(
                state_dir=state_dir,
                vault_dir=vault_dir,
                out_md=state_dir / "EXECUTIVE_DASHBOARD.md",
                out_json=state_dir / "executive_dashboard.json",
                now_utc=now_ast.astimezone(UTC_TZ),
            )
            self.assertEqual(dash["overall_status"], "CRITICAL")
            crit_msgs = [a["message"] for a in dash["alerts"] if a["severity"] == "CRITICAL"]
            self.assertTrue(any("isDisconnected" in m for m in crit_msgs), crit_msgs)
            self.assertTrue(any("error status" in m for m in crit_msgs), crit_msgs)


class TestIter3SurgicalRemediation(_MockServerTestCase):
    """Targeted regression tests for Iteration 3 surgical fixes (D1-R, D6, D7, D8a/b/c, NUL-byte)."""

    def test_d1r_no_exception_context_leak_invalid_json_and_http_error(self) -> None:
        synth_api = "SYNTH_ITER3_API_KEY_9F8E7D6C5B4A"
        synth_access = "SYNTH_ITER3_ACCESS_TOK_11223344"
        synth_webhook = "https://hook.us1.make.com/SYNTH_ITER3_WH_5566"
        saved = {
            k: os.environ.get(k)
            for k in ("BUFFER_API_KEY", "BUFFER_ACCESS_TOKEN", "BUFFER_WEBHOOK_URL")
        }
        try:
            os.environ["BUFFER_API_KEY"] = synth_api
            os.environ["BUFFER_ACCESS_TOKEN"] = synth_access
            os.environ["BUFFER_WEBHOOK_URL"] = synth_webhook
            self.server.state.expected_token = synth_api

            # 1) Invalid JSON on GraphQL (200) -> __cause__ is None AND __context__ is None
            bad_json = "{" + ("a" * 230) + synth_api + " " + synth_access + " " + synth_webhook
            self.server.state.http_faults = [(200, bad_json)]
            client = BufferClient(api_key=synth_api, max_retries=0)
            with self.assertRaises(BufferAPIError) as ctx_gql_json:
                client.get_organization_limits()
            exc = ctx_gql_json.exception
            self.assertIsNone(exc.__cause__)
            self.assertIsNone(exc.__context__)
            for secret in (synth_api, synth_access, synth_webhook):
                self.assertNotIn(secret, str(exc))
                self.assertNotIn(secret, repr(exc))

            # 2) Invalid JSON on TUS upload (200) -> __cause__ is None AND __context__ is None
            with tempfile.TemporaryDirectory() as tmp:
                png_path = Path(tmp) / "card.png"
                png_path.write_bytes(make_valid_png_bytes())
                self.server.state.http_faults = [(200, bad_json)]
                with self.assertRaises(BufferUploadError) as ctx_tus_json:
                    client.upload_tus_media(png_path, "image/png")
                exc_tus = ctx_tus_json.exception
                self.assertIsNone(exc_tus.__cause__)
                self.assertIsNone(exc_tus.__context__)
                for secret in (synth_api, synth_access, synth_webhook):
                    self.assertNotIn(secret, str(exc_tus))

            # 3) HTTP 500, 401, 429 with secret in URL query -> __context__ MUST be None
            secret_url = f"http://127.0.0.1:{self.server.port}/graphql?token={synth_api}"
            url_client = BufferClient(api_key=synth_api, graphql_url=secret_url, max_retries=0)
            for code, expected_cls in (
                (500, BufferAPIError),
                (401, BufferAuthError),
                (429, BufferRateLimitError),
            ):
                self.server.state.http_faults = [(code, f"fail {synth_api} {synth_access}")]
                with self.assertRaises(expected_cls) as ctx_http:
                    url_client.get_organization_limits()
                e_http = ctx_http.exception
                self.assertIsNone(e_http.__cause__)
                self.assertIsNone(e_http.__context__)
                self.assertNotIn(synth_api, str(e_http))
                self.assertNotIn(synth_access, str(e_http))

            # 4) Network/URLError -> __context__ MUST be None
            dead_client = BufferClient(
                api_key=synth_api,
                graphql_url=f"http://127.0.0.1:1/graphql?token={synth_api}",
                timeout=1,
                max_retries=0,
            )
            with self.assertRaises(BufferAPIError) as ctx_net:
                dead_client.get_organization_limits()
            self.assertIsNone(ctx_net.exception.__cause__)
            self.assertIsNone(ctx_net.exception.__context__)
            self.assertNotIn(synth_api, str(ctx_net.exception))
        finally:
            self.server.state.expected_token = SYNTHETIC_TOKEN
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_d6_typename_asset_id_and_buffer_api_error_init_sanitization(self) -> None:
        synth_api = "SYNTH_D6_API_KEY_AABBCCDD"
        synth_access = "SYNTH_D6_ACCESS_EEFF0011"
        synth_webhook = "https://hook.eu1.make.com/SYNTH_D6_WH_2233"
        saved = {
            k: os.environ.get(k)
            for k in ("BUFFER_API_KEY", "BUFFER_ACCESS_TOKEN", "BUFFER_WEBHOOK_URL")
        }
        try:
            os.environ["BUFFER_API_KEY"] = synth_api
            os.environ["BUFFER_ACCESS_TOKEN"] = synth_access
            os.environ["BUFFER_WEBHOOK_URL"] = synth_webhook
            self.server.state.expected_token = synth_api

            client = BufferClient(api_key=synth_api, max_retries=0)

            # 1) MutationError __typename containing secret
            self.server.state.next_create_error = (
                f"Err_{synth_api}",
                f"Failed for {synth_access}",
            )
            with self.assertRaises(BufferAPIError) as ctx_mut:
                client.create_post(PERSONAL_CHANNEL_ID, "Hello #VinaysTakeOnTech", "shareNow")
            self.assertNotIn(synth_api, str(ctx_mut.exception))
            self.assertNotIn(synth_access, str(ctx_mut.exception))
            self.assertNotIn(synth_api, ctx_mut.exception.error_type or "")

            # 2) Failed TUS upload asset_id containing secret
            with tempfile.TemporaryDirectory() as tmp:
                png_path = Path(tmp) / "card.png"
                png_path.write_bytes(make_valid_png_bytes())
                self.server.state.next_tus_response = {
                    "id": f"asset_{synth_api}",
                    "status": "failed",
                }
                with self.assertRaises(BufferUploadError) as ctx_tus:
                    client.upload_tus_media(png_path, "image/png")
                self.assertNotIn(synth_api, str(ctx_tus.exception))
                self.assertIn("[REDACTED]", str(ctx_tus.exception))

            # 3) Defense-in-depth in BufferAPIError.__init__
            direct_err = BufferAPIError(
                f"Direct leak {synth_access}",
                error_type=f"Err_{synth_webhook}",
            )
            self.assertNotIn(synth_access, str(direct_err))
            self.assertNotIn(synth_webhook, direct_err.error_type or "")
            self.assertIn("[REDACTED]", str(direct_err))
            self.assertIn("[REDACTED]", direct_err.error_type or "")
        finally:
            self.server.state.expected_token = SYNTHETIC_TOKEN
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_d7_binary_invalid_utf8_corruption_in_mutex_vault_and_dashboard(self) -> None:
        now_utc = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        bad_bytes = b"\xff\xfe\x00\x80not-valid-utf8"

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            vault_dir = root / "staging_vault"
            state_dir.mkdir(parents=True, exist_ok=True)

            # 1) Corrupted binary publish_mutex.json -> check & record succeed cleanly
            mutex_path = state_dir / "publish_mutex.json"
            mutex_path.write_bytes(bad_bytes)
            loaded = publish_mutex.load_mutex_state(mutex_path)
            self.assertEqual(loaded["entries"], [])

            chk = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Fresh Security Release",
                url="https://vendor.example/fresh",
                mode="shareNow",
                now_utc=now_utc,
                state_path=mutex_path,
                use_live_buffer=False,
            )
            self.assertTrue(chk["allowed"], chk["summary"])

            rec = publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Fresh Security Release",
                url="https://vendor.example/fresh",
                post_id="p_after_bin",
                mode="shareNow",
                published_at_utc=now_utc,
                state_path=mutex_path,
            )
            self.assertTrue(rec["ok"])

            # 2) Binary corrupted manifest.json, mod_report.json, and post.txt in staging_vault
            bin_manifest_dir = vault_dir / "personal" / "a_bin_manifest"
            bin_manifest_dir.mkdir(parents=True, exist_ok=True)
            (bin_manifest_dir / "manifest.json").write_bytes(bad_bytes)

            m_mod = make_staged_bundle(
                vault_dir,
                "personal",
                "b_bin_mod_report",
                due_at_ast="2026-12-12T08:30:00+03:00",
            )
            (m_mod.parent / "mod_report.json").write_bytes(bad_bytes)

            m_txt = make_staged_bundle(
                vault_dir,
                "personal",
                "c_bin_post_txt",
                due_at_ast="2026-12-12T12:30:00+03:00",
            )
            (m_txt.parent / "post.txt").write_bytes(bad_bytes)

            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault_dir,
                mutex_state=mutex_path,
                now_utc=now_utc,
                dry_run=True,
            )
            codes = {b["bundle"]: b["code"] for b in res["blocked"]}
            self.assertEqual(codes["a_bin_manifest"], "INVALID_MANIFEST")
            self.assertEqual(codes["b_bin_mod_report"], "INVALID_MODERATOR_REPORT")
            self.assertEqual(codes["c_bin_post_txt"], "INVALID_TEXT_ENCODING")

            # 3) Binary corrupted state files + vault manifest in program_dashboard
            (state_dir / "runway_status.json").write_bytes(bad_bytes)
            (state_dir / "audit_report.json").write_bytes(bad_bytes)
            mutex_path.write_bytes(bad_bytes)
            dash = program_dashboard.generate_dashboard(
                state_dir=state_dir,
                vault_dir=vault_dir,
                out_md=state_dir / "EXECUTIVE_DASHBOARD.md",
                out_json=state_dir / "executive_dashboard.json",
                now_utc=now_utc,
            )
            self.assertEqual(dash["staging_vault"]["personal"]["malformed"], 1)
            loader_warns = [a for a in dash["alerts"] if a["source"] == "state_loader"]
            self.assertGreaterEqual(len(loader_warns), 3)

    def test_d8a_wait_for_post_delivery_non_dict_error(self) -> None:
        self.server.state.posts = [
            {
                "id": "err_str_post",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "error",
                "error": f"string boom {SYNTHETIC_TOKEN}",
            },
            {
                "id": "err_none_post",
                "channelId": COMPANY_CHANNEL_ID,
                "status": "error",
                "error": None,
            },
        ]
        client = BufferClient(max_retries=0)
        with self.assertRaises(BufferAPIError) as ctx_str:
            client.wait_for_post_delivery("err_str_post", timeout_sec=1, poll_sec=0.1)
        self.assertIn("string boom", str(ctx_str.exception))
        self.assertNotIn(SYNTHETIC_TOKEN, str(ctx_str.exception))
        self.assertIn("[REDACTED]", str(ctx_str.exception))

        with self.assertRaises(BufferAPIError) as ctx_none:
            client.wait_for_post_delivery("err_none_post", timeout_sec=1, poll_sec=0.1)
        self.assertIn("Unknown delivery error", str(ctx_none.exception))

    def test_d8b_naive_datetime_not_shifted_under_non_utc_tz(self) -> None:
        import time as _time

        old_tz = os.environ.get("TZ")
        try:
            os.environ["TZ"] = "America/Los_Angeles"
            if hasattr(_time, "tzset"):
                _time.tzset()

            naive_utc = datetime(2026, 12, 8, 12, 0, 0)
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                state_dir = root / "state"
                vault_dir = root / "staging_vault"
                state_dir.mkdir(parents=True, exist_ok=True)
                mutex_path = state_dir / "publish_mutex.json"

                # 1) publish_mutex check & record
                chk = publish_mutex.check_publish_allowed(
                    channel_id=COMPANY_CHANNEL_ID,
                    topic="Unique Naive TZ Check Topic",
                    url="https://vendor.example/naive-tz",
                    mode="shareNow",
                    now_utc=naive_utc,
                    state_path=mutex_path,
                    use_live_buffer=False,
                )
                self.assertEqual(chk["checked_utc"], "2026-12-08T12:00:00Z")
                self.assertEqual(chk["checked_ast"], "2026-12-08T15:00:00+03:00")

                rec = publish_mutex.record_publish(
                    channel_id=COMPANY_CHANNEL_ID,
                    topic="Unique Naive TZ Check Topic",
                    url="https://vendor.example/naive-tz",
                    post_id="p_naive_1",
                    mode="shareNow",
                    published_at_utc=naive_utc,
                    state_path=mutex_path,
                )
                self.assertEqual(rec["recorded"]["published_at_utc"], "2026-12-08T12:00:00Z")

                # 2) runway_watchdog
                rw = runway_watchdog.audit_runway(now_utc=naive_utc)
                self.assertEqual(rw["generated_utc"], "2026-12-08T12:00:00Z")
                self.assertEqual(rw["generated_ast"], "2026-12-08T15:00:00+03:00")

                # 3) staging_promoter: slot at 16:30 AST = 13:30Z (+1.5h from 12:00Z, NOT expired!)
                make_staged_bundle(
                    vault_dir,
                    "personal",
                    "naive_tz_bundle",
                    due_at_ast="2026-12-08T16:30:00+03:00",
                )
                sp = staging_promoter.promote_staged_bundles(
                    vault_dir=vault_dir,
                    mutex_state=mutex_path,
                    now_utc=naive_utc,
                    dry_run=True,
                )
                self.assertEqual(len(sp["would_promote"]), 1, sp)
                self.assertEqual(len(sp["skipped"]), 0, sp)

                # 4) program_dashboard
                dash = program_dashboard.generate_dashboard(
                    state_dir=state_dir,
                    vault_dir=vault_dir,
                    out_md=state_dir / "EXECUTIVE_DASHBOARD.md",
                    out_json=state_dir / "executive_dashboard.json",
                    now_utc=naive_utc,
                )
                self.assertEqual(dash["generated_utc"], "2026-12-08T12:00:00Z")
                self.assertEqual(dash["staging_vault"]["personal"]["ready_unpromoted"], 1)
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            if hasattr(_time, "tzset"):
                _time.tzset()

    def test_d8c_non_dict_items_in_buffer_posts_and_dispatch_orders(self) -> None:
        now_utc = datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            vault_dir = root / "staging_vault"
            state_dir.mkdir(parents=True, exist_ok=True)
            mutex_path = state_dir / "publish_mutex.json"

            # 1) Non-dict entries in buffer_posts do not crash publish_mutex
            chk = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Distinct Resilience Advisory",
                url="https://vendor.example/resilience",
                mode="shareNow",
                now_utc=now_utc,
                state_path=mutex_path,
                buffer_posts=[None, "junk", 42, []],  # type: ignore[list-item]
                use_live_buffer=False,
            )
            self.assertTrue(chk["allowed"], chk["summary"])

            # 2) Non-dict entries in runway_status.json dispatch_orders do not crash program_dashboard
            (state_dir / "runway_status.json").write_text(
                json.dumps(
                    {
                        "overall_status": "WARNING",
                        "channels": {
                            "personal": {"runway_hours": 50.0, "sla_48h_ok": True, "sla_72h_ok": False},
                            "company": {"runway_hours": 80.0, "sla_48h_ok": True, "sla_72h_ok": True},
                        },
                        "dispatch_orders": [
                            None,
                            "junk",
                            42,
                            [],
                            {
                                "priority": "P1",
                                "channel": "personal",
                                "slot_ast": "2026-12-12T08:30:00+03:00",
                                "pillar": "architect_to_cto",
                                "target_skill": "vtt-personal-ccde-cyber-decks",
                                "action": "produce_and_schedule",
                                "reason": "Valid order",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            dash = program_dashboard.generate_dashboard(
                state_dir=state_dir,
                vault_dir=vault_dir,
                out_md=state_dir / "EXECUTIVE_DASHBOARD.md",
                out_json=state_dir / "executive_dashboard.json",
                now_utc=now_utc,
            )
            self.assertEqual(len(dash["dispatch_orders"]), 1)
            self.assertEqual(dash["dispatch_orders"][0]["reason"], "Valid order")

    def test_micro_hardening_nul_byte_in_manifest_paths_blocked_cleanly(self) -> None:
        now_utc = datetime(2026, 12, 8, 10, 0, tzinfo=UTC_TZ)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "staging_vault"
            mutex_st = root / "publish_mutex.json"

            cases = [
                ("nul_text", "text_file", "post.txt\x00.bak", "MISSING_TEXT_FILE"),
                ("nul_media", "media_file", "visual.png\x00.png", "MISSING_MEDIA_FILE"),
                ("nul_mod", "moderator_report_file", "mod_report.json\x00", "MISSING_MODERATOR_REPORT"),
            ]
            for slug, field, bad_val, _ in cases:
                mpath = make_staged_bundle(
                    vault, "personal", slug, due_at_ast="2026-12-12T08:30:00+03:00"
                )
                data = json.loads(mpath.read_text(encoding="utf-8"))
                data[field] = bad_val
                mpath.write_text(json.dumps(data), encoding="utf-8")

            res = staging_promoter.promote_staged_bundles(
                vault_dir=vault,
                mutex_state=mutex_st,
                now_utc=now_utc,
                dry_run=True,
            )
            self.assertEqual(len(res["would_promote"]), 0)
            codes = {b["bundle"]: b["code"] for b in res["blocked"]}
            for slug, _, _, expected_code in cases:
                self.assertEqual(codes.get(slug), expected_code)


class TestSkillPackagingAndStandaloneExecution(_MockServerTestCase):
    """Verify vtt-program-manager skill layout, byte-for-byte parity, and python3 -I execution."""

    SCRIPT_NAMES = (
        "buffer_client.py",
        "runway_watchdog.py",
        "publish_mutex.py",
        "staging_promoter.py",
        "program_dashboard.py",
    )

    def test_skill_structure_frontmatter_permissions_and_sha256_parity(self) -> None:
        skill_md = SKILL_DIR / "SKILL.md"
        runbook = SKILL_DIR / "references" / "sla_and_escalation_runbook.md"
        self.assertTrue(skill_md.is_file(), f"Missing {skill_md}")
        self.assertTrue(runbook.is_file(), f"Missing {runbook}")

        lines = skill_md.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0].strip(), "---")
        self.assertEqual(lines[1].strip(), "name: vtt-program-manager")
        self.assertTrue(lines[2].startswith("description: '"))
        self.assertEqual(lines[3].strip(), "---")

        for name in self.SCRIPT_NAMES:
            pkg_file = REPO_ROOT / "command_center" / "pm" / name
            skill_file = SKILL_DIR / "scripts" / name
            self.assertTrue(pkg_file.is_file())
            self.assertTrue(skill_file.is_file())
            self.assertTrue(os.access(skill_file, os.X_OK), f"{skill_file} is not executable")
            pkg_hash = hashlib.sha256(pkg_file.read_bytes()).hexdigest()
            skill_hash = hashlib.sha256(skill_file.read_bytes()).hexdigest()
            self.assertEqual(pkg_hash, skill_hash, f"Byte parity mismatch for {name}")

    def test_standalone_isolated_execution_from_tmp(self) -> None:
        now_ast = datetime(2026, 12, 8, 8, 30, tzinfo=AST_TZ)
        self.server.state.posts = (
            make_scheduled_slot_posts("personal", now_ast, 84.0)
            + make_scheduled_slot_posts("company", now_ast, 84.0)
        )
        sanitized_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "BUFFER_API_KEY": SYNTHETIC_TOKEN,
            "BUFFER_GRAPHQL_URL": self.server.graphql_url,
            "BUFFER_TUS_URL": self.server.tus_url,
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            state_dir = tmp_dir / "state"
            vault_dir = tmp_dir / "staging_vault"
            make_staged_bundle(vault_dir, "personal", "2026-12-13_0830_iso_test")

            # 1) --help for all 5 scripts under python3 -I from /tmp
            for name in self.SCRIPT_NAMES:
                proc = subprocess.run(
                    [sys.executable, "-I", str(SKILL_DIR / "scripts" / name), "--help"],
                    cwd="/tmp",
                    env=sanitized_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"{name} --help failed: {proc.stderr}")
                self.assertNotIn(SYNTHETIC_TOKEN, proc.stdout + proc.stderr)

            # 2) runway_watchdog.py standalone -> writes state/runway_status.json
            runway_out = state_dir / "runway_status.json"
            p_rw = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(SKILL_DIR / "scripts" / "runway_watchdog.py"),
                    "--out",
                    str(runway_out),
                    "--now-utc",
                    buffer_client.format_utc_iso(now_ast),
                ],
                cwd="/tmp",
                env=sanitized_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_rw.returncode, 0, p_rw.stderr)
            self.assertEqual(json.loads(p_rw.stdout)["overall_status"], "HEALTHY")
            self.assertNotIn(SYNTHETIC_TOKEN, p_rw.stdout + p_rw.stderr)

            # 3) publish_mutex.py check standalone -> ALLOWED
            p_mx = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(SKILL_DIR / "scripts" / "publish_mutex.py"),
                    "check",
                    "--channel",
                    COMPANY_CHANNEL_ID,
                    "--topic",
                    "Standalone Isolated Unique Advisory",
                    "--url",
                    "https://vendor.example/standalone-unique",
                    "--now-utc",
                    buffer_client.format_utc_iso(datetime(2026, 12, 8, 14, 0, tzinfo=AST_TZ)),
                    "--state",
                    str(state_dir / "publish_mutex.json"),
                ],
                cwd="/tmp",
                env=sanitized_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_mx.returncode, 0, p_mx.stdout + p_mx.stderr)
            self.assertTrue(json.loads(p_mx.stdout)["allowed"])
            self.assertNotIn(SYNTHETIC_TOKEN, p_mx.stdout + p_mx.stderr)

            # 4) staging_promoter.py --dry-run standalone
            p_sp = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(SKILL_DIR / "scripts" / "staging_promoter.py"),
                    "--vault-dir",
                    str(vault_dir),
                    "--mutex-state",
                    str(state_dir / "publish_mutex.json"),
                    "--now-utc",
                    buffer_client.format_utc_iso(now_ast),
                    "--dry-run",
                ],
                cwd="/tmp",
                env=sanitized_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_sp.returncode, 0, p_sp.stderr)
            self.assertEqual(len(json.loads(p_sp.stdout)["would_promote"]), 1)
            self.assertNotIn(SYNTHETIC_TOKEN, p_sp.stdout + p_sp.stderr)

            # 5) program_dashboard.py standalone
            p_db = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(SKILL_DIR / "scripts" / "program_dashboard.py"),
                    "--state-dir",
                    str(state_dir),
                    "--vault-dir",
                    str(vault_dir),
                    "--out-md",
                    str(state_dir / "EXECUTIVE_DASHBOARD.md"),
                    "--out-json",
                    str(state_dir / "executive_dashboard.json"),
                    "--now-utc",
                    buffer_client.format_utc_iso(now_ast),
                ],
                cwd="/tmp",
                env=sanitized_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_db.returncode, 0, p_db.stderr)
            self.assertTrue((state_dir / "EXECUTIVE_DASHBOARD.md").is_file())
            self.assertTrue((state_dir / "executive_dashboard.json").is_file())
            self.assertNotIn(SYNTHETIC_TOKEN, p_db.stdout + p_db.stderr)


@unittest.skipUnless(
    bool(os.environ.get("BUFFER_API_KEY")) and not os.environ.get("VTT_SKIP_LIVE_BUFFER"),
    "Live Buffer read-only check requires BUFFER_API_KEY and VTT_SKIP_LIVE_BUFFER unset",
)
class TestLiveBufferReadOnly(unittest.TestCase):
    """Strictly read-only live Buffer API sanity checks (ZERO mutations)."""

    def test_live_read_only_limits_channels_and_posts(self) -> None:
        # Ensure we hit real Buffer, not any stray mock env vars
        client = BufferClient(
            graphql_url=buffer_client.DEFAULT_GRAPHQL_URL,
            tus_url=buffer_client.DEFAULT_TUS_URL,
        )
        limits = client.get_organization_limits()
        self.assertGreaterEqual(int(limits["scheduledPosts"]), 10)
        self.assertIsInstance(limits["entitlements"], list)

        personal = client.get_channel(PERSONAL_CHANNEL_ID)
        company = client.get_channel(COMPANY_CHANNEL_ID)
        self.assertEqual(personal["timezone"], "Asia/Qatar")
        self.assertEqual(company["timezone"], "Asia/Qatar")
        self.assertFalse(personal["isDisconnected"])
        self.assertFalse(company["isDisconnected"])

        p_sched = client.list_posts(PERSONAL_CHANNEL_ID, ["scheduled"], first=20)
        c_sched = client.list_posts(COMPANY_CHANNEL_ID, ["scheduled"], first=20)
        self.assertIsInstance(p_sched, list)
        self.assertIsInstance(c_sched, list)
        for post in p_sched + c_sched:
            self.assertIn("id", post)
            self.assertIn("dueAt", post)


class TestF19SmartLaneOrchestration(unittest.TestCase):
    """Comprehensive F19 unit tests: Smart Lanes, DEFER_TO_SLOT, non-starvation, parity & downstream PM."""

    def test_f19_non_starvation_bidirectional_daily_lane_caps_and_next_day_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "publish_mutex.json"
            day_base = datetime(2026, 12, 8, 7, 30, tzinfo=AST_TZ)

            # Seed 2 cyber_intel posts today (07:30 and 13:00 AST)
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Cisco IOS XE Zero-Day CVE-2026-90001 Active Exploit",
                url="https://sec.cloudapps.cisco.com/advisory/90001",
                post_id="cyb_1",
                mode="shareNow",
                published_at_utc=day_base.astimezone(UTC_TZ),
                state_path=state_path,
                lane="cyber_intel",
            )
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="CISA KEV Adds Fortinet FortiOS CVE-2026-90002 RCE",
                url="https://cisa.gov/kev/90002",
                post_id="cyb_2",
                mode="customScheduled",
                published_at_utc=datetime(2026, 12, 8, 13, 0, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path,
                lane="cyber_intel",
            )

            # 3rd cyber_intel today -> Hard BLOCKED (DAILY_CAP, exit 2) with tomorrow 07:30 AST advisory
            now_check = datetime(2026, 12, 8, 15, 30, tzinfo=AST_TZ).astimezone(UTC_TZ)
            res_cyb3 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Microsoft MSRC Exchange Server CVE-2026-90003 Patch",
                url="https://msrc.microsoft.com/update/90003",
                mode="shareNow",
                now_utc=now_check,
                state_path=state_path,
                buffer_posts=[],
                use_live_buffer=False,
                lane="cyber_intel",
            )
            self.assertFalse(res_cyb3["allowed"])
            self.assertFalse(res_cyb3["deferred"])
            self.assertEqual(res_cyb3["status"], "BLOCKED")
            self.assertEqual(res_cyb3["block_category"], "DAILY_CAP")
            self.assertEqual(res_cyb3["recommended_slot_ast"], "2026-12-09T07:30:00+03:00")
            self.assertEqual(res_cyb3["lane_usage"]["cyber_intel"]["used"], 2)
            self.assertEqual(res_cyb3["lane_usage"]["cyber_intel"]["remaining"], 0)
            self.assertEqual(res_cyb3["lane_usage"]["product_release"]["remaining"], 2)

            # product_release #1 STILL ALLOWED at clean 15:30 AST window (zero starvation!)
            res_pr1 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Arista Networks Announces 800G AI Spine Switch GA Release",
                url="https://arista.com/en/company/news/800g-spine-ga",
                mode="shareNow",
                now_utc=now_check,
                state_path=state_path,
                buffer_posts=[],
                use_live_buffer=False,
                lane="product_release",
            )
            self.assertTrue(res_pr1["allowed"])
            self.assertEqual(res_pr1["status"], "ALLOWED")
            self.assertEqual(res_pr1["lane"], "product_release")

            # Mirror test: 2 product_release posts -> 3rd product_release BLOCKED, cyber_intel still ALLOWED
            state_path2 = Path(td) / "publish_mutex_mirror.json"
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="NVIDIA Spectrum-X Ethernet 800G Fabric General Availability",
                url="https://nvidia.com/news/spectrum-x-800g-ga",
                post_id="pr_1",
                mode="shareNow",
                published_at_utc=day_base.astimezone(UTC_TZ),
                state_path=state_path2,
                lane="product_release",
            )
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="HPE Aruba Wi-Fi 7 Campus Access Point Series Launches",
                url="https://arubanetworks.com/news/wifi7-campus",
                post_id="pr_2",
                mode="customScheduled",
                published_at_utc=datetime(2026, 12, 8, 13, 0, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path2,
                lane="product_release",
            )
            res_pr3 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="AWS Launches Sovereign Middle East Cloud Region Expansion",
                url="https://aws.amazon.com/blogs/gcc-cloud-region",
                mode="shareNow",
                now_utc=now_check,
                state_path=state_path2,
                buffer_posts=[],
                use_live_buffer=False,
                lane="product_release",
            )
            self.assertEqual(res_pr3["status"], "BLOCKED")
            self.assertEqual(res_pr3["block_category"], "DAILY_CAP")

            res_cyb1 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Qatar NCSA Issues Critical Firewall CVE-2026-91001 Advisory",
                url="https://ncsa.gov.qa/advisories/91001",
                mode="shareNow",
                now_utc=now_check,
                state_path=state_path2,
                buffer_posts=[],
                use_live_buffer=False,
                lane="cyber_intel",
            )
            self.assertTrue(res_cyb1["allowed"])
            self.assertEqual(res_cyb1["status"], "ALLOWED")

    def test_f19_comparator_blackout_defer_and_cascading_slots_and_evening_rollover(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "publish_mutex.json"
            comparators = [
                {
                    "id": "cmp_1",
                    "channelId": COMPANY_CHANNEL_ID,
                    "status": "scheduled",
                    "shareMode": "customScheduled",
                    "dueAt": buffer_client.format_utc_iso(datetime(2026, 12, 8, 10, 30, tzinfo=AST_TZ)),
                    "text": "Palo Alto vs Fortinet vs Check Point NGFW Comparison #VinaysTakeOnTech",
                },
                {
                    "id": "cmp_2",
                    "channelId": COMPANY_CHANNEL_ID,
                    "status": "scheduled",
                    "shareMode": "customScheduled",
                    "dueAt": buffer_client.format_utc_iso(datetime(2026, 12, 8, 18, 0, tzinfo=AST_TZ)),
                    "text": "Arista vs Cisco vs Juniper 800G Spine Comparison #VinaysTakeOnTech",
                },
            ]

            # 1) cyber_intel arriving at 10:15 AST (blackout) -> DEFER_TO_SLOT at 13:00 AST (150m)
            res1 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="CISA KEV Adds Ivanti VPN Zero-Day CVE-2026-92001",
                url="https://cisa.gov/kev/92001",
                mode="shareNow",
                now_utc=datetime(2026, 12, 8, 10, 15, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path,
                buffer_posts=comparators,
                use_live_buffer=False,
                lane="cyber_intel",
            )
            self.assertFalse(res1["allowed"])
            self.assertTrue(res1["deferred"])
            self.assertEqual(res1["status"], "DEFER_TO_SLOT")
            self.assertEqual(res1["action"], "DEFER_TO_SLOT")
            self.assertEqual(res1["block_category"], "TIMING_CONFLICT")
            self.assertEqual(res1["recommended_mode"], "customScheduled")
            self.assertEqual(res1["recommended_slot_ast"], "2026-12-08T13:00:00+03:00")
            self.assertEqual(res1["recommended_slot_utc"], "2026-12-08T10:00:00Z")
            self.assertEqual(res1["spacing_minutes"], 150.0)
            self.assertTrue(res1["summary"].startswith("DEFER_TO_SLOT (2026-12-08T13:00:00+03:00):"))

            # Record that deferred cyber_intel slot at 13:00 AST
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="CISA KEV Adds Ivanti VPN Zero-Day CVE-2026-92001",
                url="https://cisa.gov/kev/92001",
                post_id="def_cyb_1",
                mode="customScheduled",
                published_at_utc=buffer_client.parse_iso_datetime(res1["recommended_slot_utc"]),
                state_path=state_path,
                lane="cyber_intel",
            )

            # 2) product_release arriving at 13:10 AST -> cascades to 15:30 AST (150m from 13:00 and 18:00)
            res2 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Juniper Launches Mist AI Wi-Fi 7 Campus Switching Fabric",
                url="https://juniper.net/news/mist-wifi7-ga",
                mode="shareNow",
                now_utc=datetime(2026, 12, 8, 13, 10, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path,
                buffer_posts=comparators,
                use_live_buffer=False,
                lane="product_release",
            )
            self.assertEqual(res2["status"], "DEFER_TO_SLOT")
            self.assertTrue(res2["deferred"])
            self.assertEqual(res2["recommended_slot_ast"], "2026-12-08T15:30:00+03:00")
            self.assertEqual(res2["spacing_minutes"], 150.0)

            # 3) Late evening arrival at 22:45 AST with 21:30 post -> rolls cleanly to tomorrow 07:30 AST
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Broadcom Unveils Tomahawk 6 102Tbps Silicon Datasheet",
                url="https://broadcom.com/news/tomahawk-6",
                post_id="pr_late",
                mode="shareNow",
                published_at_utc=datetime(2026, 12, 8, 21, 30, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path,
                lane="product_release",
            )
            res3 = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="UK NCSC Releases Critical Ransomware Telemetry Advisory",
                url="https://ncsc.gov.uk/guidance/ransomware-telemetry-2026",
                mode="shareNow",
                now_utc=datetime(2026, 12, 8, 22, 45, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path,
                buffer_posts=comparators,
                use_live_buffer=False,
                lane="cyber_intel",
            )
            self.assertEqual(res3["status"], "DEFER_TO_SLOT")
            self.assertEqual(res3["recommended_slot_ast"], "2026-12-09T07:30:00+03:00")
            self.assertGreaterEqual(res3["spacing_minutes"], 150.0)

    def test_f19_duplicate_hard_blocked_precedence_over_blackout_deferral(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "publish_mutex.json"
            publish_mutex.record_publish(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Palo Alto PAN-OS GlobalProtect Zero-Day CVE-2026-93001",
                url="https://security.paloaltonetworks.com/CVE-2026-93001",
                post_id="dup_src",
                mode="shareNow",
                published_at_utc=datetime(2026, 12, 7, 14, 0, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path,
                lane="cyber_intel",
            )
            # Duplicate CVE arriving DURING Comparator blackout (10:15 AST) with --lane cyber_intel
            res_dup = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Urgent Update on CVE-2026-93001 Exploitation Wave",
                url="https://thehackernews.com/2026/12/panos-wave",
                mode="shareNow",
                now_utc=datetime(2026, 12, 8, 10, 15, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path,
                buffer_posts=[],
                use_live_buffer=False,
                lane="cyber_intel",
            )
            self.assertFalse(res_dup["allowed"])
            self.assertFalse(res_dup["deferred"])
            self.assertEqual(res_dup["status"], "BLOCKED")
            self.assertEqual(res_dup["block_category"], "DUPLICATE")
            self.assertIsNone(res_dup["recommended_slot_utc"])
            self.assertIsNone(res_dup["recommended_slot_ast"])

    def test_f19_post_id_dedup_preserves_ledger_lane_and_legacy_entries_without_lane(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "publish_mutex.json"
            # Write a legacy entry without "lane" key AND a laned entry whose post_id also exists in Buffer
            state_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "updated_utc": "2026-12-08T06:00:00Z",
                        "entries": [
                            {
                                "post_id": "legacy_no_lane",
                                "channel_id": COMPANY_CHANNEL_ID,
                                "mode": "shareNow",
                                "topic": "General Industry Brief Without Keywords",
                                "url": "https://example.org/brief-1",
                                "urls": ["https://example.org/brief-1"],
                                "cves": [],
                                "published_at_utc": "2026-12-08T04:30:00Z",
                                "published_at_ast": "2026-12-08T07:30:00+03:00",
                                "recorded_utc": "2026-12-08T04:30:00Z",
                            },
                            {
                                "post_id": "shared_pid_99",
                                "channel_id": COMPANY_CHANNEL_ID,
                                "mode": "customScheduled",
                                "lane": "product_release",
                                "topic": "Vendor Platform Briefing",
                                "url": "https://vendor.example/platform-99",
                                "urls": ["https://vendor.example/platform-99"],
                                "cves": [],
                                "published_at_utc": "2026-12-08T10:00:00Z",
                                "published_at_ast": "2026-12-08T13:00:00+03:00",
                                "recorded_utc": "2026-12-08T06:00:00Z",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            # Same post_id in Buffer with ambiguous text (would infer unclassified without ledger lane)
            buffer_posts = [
                {
                    "id": "shared_pid_99",
                    "channelId": COMPANY_CHANNEL_ID,
                    "status": "scheduled",
                    "shareMode": "customScheduled",
                    "dueAt": "2026-12-08T10:00:00Z",
                    "text": "Vendor Platform Briefing #VinaysTakeOnTech",
                }
            ]
            res = publish_mutex.check_publish_allowed(
                channel_id=COMPANY_CHANNEL_ID,
                topic="Cisco Launches Next-Gen Catalyst 9000 Silicon GA",
                url="https://cisco.com/news/catalyst-9000-ga",
                mode="shareNow",
                now_utc=datetime(2026, 12, 8, 15, 30, tzinfo=AST_TZ).astimezone(UTC_TZ),
                state_path=state_path,
                buffer_posts=buffer_posts,
                use_live_buffer=False,
                lane="product_release",
            )
            self.assertTrue(res["allowed"])
            usage = res["lane_usage"]
            # shared_pid_99 counted ONCE under product_release (ledger lane won over inference!)
            self.assertEqual(usage["product_release"]["used"], 1)
            self.assertEqual(usage["product_release"]["remaining"], 1)
            # legacy_no_lane counted in unclassified + intel_combined (2 total intel), never starving cyber_intel
            self.assertEqual(usage["unclassified"]["used"], 1)
            self.assertEqual(usage["cyber_intel"]["used"], 0)
            self.assertEqual(usage["intel_combined"]["used"], 2)

    def test_f19_runway_watchdog_ignores_deferred_intel_slots_and_preserves_comparator_drifts(self) -> None:
        now_ast = datetime(2026, 12, 8, 9, 0, tzinfo=AST_TZ)
        # Valid Comparator at 10:30 AST + F19 deferred intel post at 13:00 AST (150m away)
        # + drifted Comparator at 18:35 AST (35m off 18:00 AST -> MUST STILL flag drift!)
        scheduled = [
            {
                "id": "cmp_on_time",
                "dueAt": buffer_client.format_utc_iso(datetime(2026, 12, 8, 10, 30, tzinfo=AST_TZ)),
                "text": "Comparator 1",
            },
            {
                "id": "f19_deferred_1300",
                "dueAt": buffer_client.format_utc_iso(datetime(2026, 12, 8, 13, 0, tzinfo=AST_TZ)),
                "text": "Deferred Cyber Intel CVE-2026-94001",
            },
            {
                "id": "cmp_drifted_1835",
                "dueAt": buffer_client.format_utc_iso(datetime(2026, 12, 8, 18, 35, tzinfo=AST_TZ)),
                "text": "Comparator 2 drifted",
            },
        ]
        covered, drifts, _ = runway_watchdog._classify_scheduled_posts(
            "company",
            runway_watchdog.COMPANY_SLOTS,
            scheduled,
            now_ast,
        )
        drift_ids = [d["post_id"] for d in drifts]
        self.assertNotIn("f19_deferred_1300", drift_ids)
        self.assertIn("cmp_drifted_1835", drift_ids)
        self.assertIn("2026-12-08T10:30:00+03:00", covered)

        # Verify deferred intel post alone does NOT falsely cover 10:30 or 18:00 Comparator slots
        covered_only_def, drifts_only_def, _ = runway_watchdog._classify_scheduled_posts(
            "company",
            runway_watchdog.COMPANY_SLOTS,
            [scheduled[1]],
            now_ast,
        )
        self.assertEqual(covered_only_def, set())
        self.assertEqual(drifts_only_def, [])

    def test_f19_program_dashboard_includes_company_lanes_today_breakdown(self) -> None:
        now_utc = datetime(2026, 12, 8, 12, 0, tzinfo=UTC_TZ)
        mutex_data = {
            "version": 1,
            "updated_utc": "2026-12-08T11:30:00Z",
            "entries": [
                {
                    "post_id": "p1",
                    "channel_id": COMPANY_CHANNEL_ID,
                    "mode": "shareNow",
                    "lane": "cyber_intel",
                    "published_at_utc": "2026-12-08T04:30:00Z",
                },
                {
                    "post_id": "p2",
                    "channel_id": COMPANY_CHANNEL_ID,
                    "mode": "customScheduled",
                    "lane": "product_release",
                    "published_at_utc": "2026-12-08T10:00:00Z",
                },
            ],
        }
        summary = program_dashboard.summarize_publish_mutex(mutex_data, now_utc)
        self.assertEqual(summary["company_share_now_today"], 1)
        self.assertEqual(summary["company_lanes_today"]["cyber_intel"], 1)
        self.assertEqual(summary["company_lanes_today"]["product_release"], 1)
        self.assertEqual(summary["company_lanes_today"]["deferred_today"], 1)

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td) / "state"
            vdir = Path(td) / "vault"
            sdir.mkdir()
            vdir.mkdir()
            (sdir / "publish_mutex.json").write_text(json.dumps(mutex_data), encoding="utf-8")
            out_md = sdir / "EXECUTIVE_DASHBOARD.md"
            out_json = sdir / "executive_dashboard.json"
            program_dashboard.generate_dashboard(
                state_dir=sdir,
                vault_dir=vdir,
                out_md=out_md,
                out_json=out_json,
                now_utc=now_utc,
            )
            md_txt = out_md.read_text(encoding="utf-8")
            self.assertIn("Company Smart Lanes Today (AST)", md_txt)
            self.assertIn("cyber_intel=1/2", md_txt)
            self.assertIn("product_release=1/2", md_txt)
            self.assertIn("deferred_to_slot=1", md_txt)

    def test_f19_three_way_parity_and_standalone_isolated_defer_exit_3(self) -> None:
        repo_mutex = REPO_ROOT / "command_center" / "pm" / "publish_mutex.py"
        pm_mutex = SKILL_DIR / "scripts" / "publish_mutex.py"
        comp_mutex = Path("/home/antigravity/.gemini/skills/vtt-compliance-audit-gatekeeper/scripts/publish_mutex.py")

        repo_sha = hashlib.sha256(repo_mutex.read_bytes()).hexdigest()
        for copy_path in (pm_mutex, comp_mutex):
            self.assertTrue(copy_path.is_file(), f"Missing {copy_path}")
            self.assertEqual(
                hashlib.sha256(copy_path.read_bytes()).hexdigest(),
                repo_sha,
                f"Byte drift on {copy_path}",
            )
            self.assertTrue(os.access(copy_path, os.X_OK), f"Not executable: {copy_path}")

        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "publish_mutex.json"
            clean_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": "/tmp"}
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(pm_mutex),
                    "check",
                    "--channel",
                    COMPANY_CHANNEL_ID,
                    "--lane",
                    "cyber_intel",
                    "--topic",
                    "Standalone Blackout Defer CVE-2026-95001",
                    "--url",
                    "https://cisa.gov/kev/95001",
                    "--now-utc",
                    "2026-12-08T07:15:00Z",
                    "--state",
                    str(state_file),
                    "--no-live-buffer",
                ],
                cwd="/tmp",
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 3, f"Expected exit 3 DEFER_TO_SLOT, got {proc.returncode}: {proc.stdout} {proc.stderr}")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "DEFER_TO_SLOT")
            self.assertTrue(payload["deferred"])
            self.assertEqual(payload["recommended_slot_ast"], "2026-12-08T13:00:00+03:00")

    def test_f19_non_finite_and_invalid_spacing_minutes_rejected(self) -> None:
        pm_mutex = SKILL_DIR / "scripts" / "publish_mutex.py"
        clean_utc = datetime(2026, 12, 8, 4, 30, tzinfo=UTC_TZ)  # 07:30 AST (clean window)
        blackout_utc = datetime(2026, 12, 8, 7, 15, tzinfo=UTC_TZ)  # 10:15 AST (blackout window)

        invalid_python_vals: list[Any] = [
            float("nan"),
            float("NaN"),
            float("inf"),
            float("+inf"),
            float("-inf"),
            True,
            False,
            "not-a-number",
            None,
            89.9,
            0,
            -15,
            -10.0,
            50.0,
        ]
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "publish_mutex.json"
            for bad_val in invalid_python_vals:
                with self.subTest(api="find_next_open_company_slot", val=repr(bad_val)):
                    with self.assertRaises(ValueError):
                        publish_mutex.find_next_open_company_slot(
                            now_utc=blackout_utc,
                            records=[],
                            lane="cyber_intel",
                            min_spacing_minutes=bad_val,
                        )
                for window_name, ts in (("clean", clean_utc), ("blackout", blackout_utc)):
                    with self.subTest(api="check_publish_allowed", window=window_name, val=repr(bad_val)):
                        with self.assertRaises(ValueError):
                            publish_mutex.check_publish_allowed(
                                channel_id=COMPANY_CHANNEL_ID,
                                topic="Validation Test CVE-2026-96001",
                                url="https://cisa.gov/kev/96001",
                                mode="shareNow",
                                now_utc=ts,
                                state_path=state_path,
                                buffer_posts=[],
                                use_live_buffer=False,
                                lane="cyber_intel",
                                defer_spacing_minutes=bad_val,
                            )

            clean_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": "/tmp"}
            for raw_val in ("nan", "NaN", "inf", "+inf", "-inf", "89.9", "0", "-15"):
                for ts_iso in ("2026-12-08T07:15:00Z", "2026-12-08T04:30:00Z"):
                    with self.subTest(cli_val=raw_val, now_utc=ts_iso):
                        proc = subprocess.run(
                            [
                                sys.executable,
                                "-I",
                                str(pm_mutex),
                                "check",
                                "--channel",
                                COMPANY_CHANNEL_ID,
                                "--lane",
                                "cyber_intel",
                                "--topic",
                                "CLI Spacing Validation CVE-2026-96002",
                                "--now-utc",
                                ts_iso,
                                "--state",
                                str(state_path),
                                "--no-live-buffer",
                                f"--defer-spacing-min={raw_val}",
                            ],
                            cwd="/tmp",
                            env=clean_env,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertEqual(
                            proc.returncode,
                            1,
                            f"Expected exit 1 for --defer-spacing-min={raw_val} at {ts_iso}, "
                            f"got rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}",
                        )
                        err_payload = json.loads(proc.stderr)
                        self.assertFalse(err_payload["ok"])
                        self.assertIn("defer_spacing_minutes", err_payload["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
