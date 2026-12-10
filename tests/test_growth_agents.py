"""Comprehensive Pure-Stdlib Unit Test Suite for Milestone M2 (Features F6-F11).

Covers:
  - F6: command_center.analytics.harvest_metrics
  - F7: command_center.analytics.growth_tracker
  - F8: command_center.analytics.content_optimizer
  - F9: command_center.editorial.hook_scorer
  - F10: command_center.editorial.editorial_calendar
  - F11: command_center.golden_hour.golden_hour_radar
  - Cross-cutting: program_dashboard.py state integration, SHA-256 byte parity
    between repo & skills, isolated ``python3 -I`` execution from ``/tmp``,
    secret scrubbing, and guarded strictly read-only live Buffer sanity check.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_ROOT = Path("/home/antigravity/.gemini/skills")

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from command_center.analytics import content_optimizer, growth_tracker, harvest_metrics
from command_center.editorial import editorial_calendar, hook_scorer
from command_center.golden_hour import golden_hour_radar
from command_center.pm import buffer_client, program_dashboard

PERSONAL_CH = buffer_client.PERSONAL_CHANNEL_ID
COMPANY_CH = buffer_client.COMPANY_CHANNEL_ID


class _MockBufferState:
    """In-memory state backing the local ThreadingHTTPServer mock Buffer GraphQL API."""

    def __init__(self) -> None:
        self.posts_by_channel: dict[str, list[dict[str, Any]]] = {
            PERSONAL_CH: [],
            COMPANY_CH: [],
        }
        self.aggregated_by_channels: dict[tuple[str, ...], dict[str, Any]] = {}
        self.edit_calls: list[dict[str, Any]] = []
        self.fail_edit_ids: set[str] = set()
        self.forced_http_status: int | None = None
        self.forced_http_body: str = ""


class _MockBufferServer:
    """Context-managed in-process mock Buffer GraphQL HTTP server."""

    def __init__(self, state: _MockBufferState) -> None:
        self.state = state
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.url: str = ""

    def __enter__(self) -> _MockBufferServer:
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length).decode("utf-8") if length else "{}"
                if state.forced_http_status is not None:
                    code = state.forced_http_status
                    body = state.forced_http_body or json.dumps({"error": f"forced {code}"})
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Retry-After", "0")
                    self.end_headers()
                    self.wfile.write(body.encode("utf-8"))
                    return

                payload = json.loads(raw_body)
                query = str(payload.get("query") or "")
                variables = payload.get("variables") or {}

                if "query ListPosts" in query:
                    inp = variables.get("input") or {}
                    filt = inp.get("filter") or {}
                    ch_ids = filt.get("channelIds") or []
                    statuses = set(filt.get("status") or [])
                    sort_specs = inp.get("sort") or []
                    for spec in sort_specs:
                        if spec.get("field") not in ("dueAt", "createdAt"):
                            self._send_json({"errors": [{"message": f"Invalid sort field: {spec.get('field')}"}]})
                            return
                    nodes: list[dict[str, Any]] = []
                    for cid in ch_ids:
                        for post in state.posts_by_channel.get(cid, []):
                            if not statuses or post.get("status") in statuses:
                                nodes.append(post)
                    edges = [{"cursor": str(i), "node": n} for i, n in enumerate(nodes)]
                    self._send_json(
                        {
                            "data": {
                                "posts": {
                                    "edges": edges,
                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                }
                            }
                        }
                    )
                    return

                if "aggregatedPostMetrics" in query:
                    inp = variables.get("input") or {}
                    ch_key = tuple(inp.get("channelIds") or [])
                    agg = state.aggregated_by_channels.get(
                        ch_key,
                        {"metricsUpdatedAt": None, "metrics": []},
                    )
                    self._send_json({"data": {"aggregatedPostMetrics": agg}})
                    return

                if "mutation EditPost" in query:
                    inp = variables.get("input") or {}
                    state.edit_calls.append(inp)
                    pid = inp.get("id")
                    if pid in state.fail_edit_ids:
                        self._send_json(
                            {
                                "data": {
                                    "editPost": {
                                        "__typename": "NotFoundError",
                                        "message": f"Post transitioned to sending or not found: {pid}",
                                    }
                                }
                            }
                        )
                        return
                    found: dict[str, Any] | None = None
                    for plist in state.posts_by_channel.values():
                        for post in plist:
                            if post.get("id") == pid:
                                if "text" in inp:
                                    post["text"] = inp["text"]
                                if "dueAt" in inp:
                                    post["dueAt"] = inp["dueAt"]
                                if "metadata" in inp and isinstance(inp["metadata"], dict):
                                    li = inp["metadata"].get("linkedin") or {}
                                    if "firstComment" in li:
                                        post.setdefault("metadata", {})
                                        post["metadata"]["firstComment"] = li["firstComment"]
                                found = post
                                break
                    if found is None:
                        self._send_json(
                            {
                                "data": {
                                    "editPost": {
                                        "__typename": "NotFoundError",
                                        "message": f"Post not found: {pid}",
                                    }
                                }
                            }
                        )
                        return
                    self._send_json(
                        {
                            "data": {
                                "editPost": {
                                    "__typename": "PostActionSuccess",
                                    "post": found,
                                }
                            }
                        }
                    )
                    return

                self._send_json({"errors": [{"message": "Unhandled mock GraphQL query"}]})

            def _send_json(self, obj: dict[str, Any]) -> None:
                data = json.dumps(obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._server.server_address
        self.url = f"http://{host}:{port}/graphql"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _run_cli_inproc(module_main: Any, argv: list[str]) -> tuple[int, str, str]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        code = module_main(argv)
    return code, out_buf.getvalue(), err_buf.getvalue()


class TestFeatureF6HarvestMetrics(unittest.TestCase):
    """F6: harvest_metrics.py tests."""

    def test_mock_mode_offline_produces_dashboard_compatible_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "metrics_ledger.json"
            code, stdout, stderr = _run_cli_inproc(
                harvest_metrics.main,
                ["--out", str(out_path), "--mock", "--now-utc", "2026-12-08T12:00:00Z"],
            )
            self.assertEqual(code, 0, msg=stderr)
            summary = json.loads(stdout)
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["mode"], "mock")

            ledger = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(ledger["generated_utc"], "2026-12-08T12:00:00Z")
            self.assertEqual(ledger["post_count"], len(ledger["posts"]))
            self.assertGreaterEqual(ledger["post_count"], 5)
            formats = {p["format"] for p in ledger["posts"]}
            self.assertTrue({"pdf", "png", "text"}.issubset(formats))
            self.assertEqual(len(ledger["snapshots"]), 1)

    def test_live_mock_server_handles_personal_missing_shares_company_clicks_er_pdf_numpages_zero_and_zero_impressions(
        self,
    ) -> None:
        state = _MockBufferState()
        state.posts_by_channel[PERSONAL_CH] = [
            {
                "id": "p_pdf_1",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "shareMode": "customScheduled",
                "sharedNow": False,
                "dueAt": "2026-12-08T09:30:00.000Z",
                "sentAt": "2026-12-08T09:30:46.540Z",
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:ugcPost:1001",
                "metricsUpdatedAt": "2026-12-08T09:50:00.000Z",
                "text": "Why do 80% of SOC teams track vanity alerts?\nCybersecurity Leader Day 4: SOC KPIs.\n#VinaysTakeOnTech",
                # Personal omits 'shares' and returns numPages=0 on 12-slide PDF!
                "metrics": [
                    {"type": "impressions", "value": 120},
                    {"type": "reach", "value": 80},
                    {"type": "reactions", "value": 6},
                    {"type": "comments", "value": 2},
                    {"type": "engagementRate", "value": 6.67},
                ],
                "assets": [
                    {
                        "id": "a_pdf_1",
                        "type": "document",
                        "mimeType": "application/pdf",
                        "document": {"title": "Cybersecurity Leader Day 4: SOC KPIs", "numPages": 0, "filesize": None},
                    }
                ],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "carousel", "firstComment": None},
            },
            {
                "id": "p_zero_impr",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "shareMode": "customScheduled",
                "sharedNow": False,
                "dueAt": "2026-12-08T05:30:00.000Z",
                "sentAt": "2026-12-08T05:30:10.000Z",
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:ugcPost:1002",
                "metricsUpdatedAt": None,
                "text": "Architect-to-CTO Day 1: 3-Gate Funding Bridge.\n#VinaysTakeOnTech",
                # Zero impressions & omitted engagementRate -> must NOT divide by zero!
                "metrics": [
                    {"type": "impressions", "value": 0},
                    {"type": "reach", "value": 0},
                    {"type": "reactions", "value": 0},
                    {"type": "comments", "value": 0},
                ],
                "assets": [],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "post", "firstComment": None},
            },
            # Scheduled post with zeroed metrics must NEVER be included in sent ledger
            {
                "id": "p_sched_ignored",
                "channelId": PERSONAL_CH,
                "status": "scheduled",
                "dueAt": "2026-12-09T09:30:00.000Z",
                "sentAt": None,
                "metrics": [{"type": "impressions", "value": 0}, {"type": "reactions", "value": 0}],
                "assets": [],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "post", "firstComment": None},
            },
        ]
        state.posts_by_channel[COMPANY_CH] = [
            {
                "id": "c_clicks_er",
                "channelId": COMPANY_CH,
                "status": "sent",
                "shareMode": "customScheduled",
                "sharedNow": False,
                "dueAt": "2026-12-08T07:30:00.000Z",
                "sentAt": "2026-12-08T07:30:55.000Z",
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:share:2001",
                "metricsUpdatedAt": "2026-12-08T09:50:00.000Z",
                "text": "Enterprise SD-WAN: Cisco vs. Fortinet vs. Palo Alto.\n#VinaysTakeOnTech",
                # Company includes clicks inside engagementRate (14.2857% with 0 react/comment/share) -> PRESERVE!
                "metrics": [
                    {"type": "impressions", "value": 14},
                    {"type": "reach", "value": 5},
                    {"type": "reactions", "value": 0},
                    {"type": "comments", "value": 0},
                    {"type": "shares", "value": 0},
                    {"type": "engagementRate", "value": 14.2857},
                ],
                "assets": [
                    {
                        "id": "a_png_1",
                        "type": "image",
                        "mimeType": "image/png",
                        "image": {"altText": "SD-WAN Bento", "width": 1536, "height": 2057, "isAnimated": False},
                    }
                ],
                "metadata": {"__typename": "LinkedInPostMetadata", "type": "post", "firstComment": None},
            },
        ]
        state.aggregated_by_channels[(PERSONAL_CH,)] = {
            "metricsUpdatedAt": "2026-12-08T09:51:01Z",
            "metrics": [
                {"type": "postCount", "value": 2},
                {"type": "impressions", "value": 120},
                {"type": "engagementRate", "value": 3.33},
            ],
        }
        state.aggregated_by_channels[(COMPANY_CH,)] = {
            "metricsUpdatedAt": None,
            "metrics": [],
        }
        state.aggregated_by_channels[(PERSONAL_CH, COMPANY_CH)] = {
            "metricsUpdatedAt": "2026-12-08T09:51:01Z",
            "metrics": [
                {"type": "postCount", "value": 3},
                {"type": "impressions", "value": 134},
                {"type": "engagementRate", "value": 7.0},
            ],
        }

        with _MockBufferServer(state) as srv, tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "ledger.json"
            client = buffer_client.BufferClient(api_key="test_secret_key_xyz", graphql_url=srv.url)
            ledger = harvest_metrics.harvest_metrics(
                out_path=out_path,
                live=True,
                now_utc=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
                client=client,
            )
            self.assertEqual(ledger["post_count"], 3)
            by_id = {p["post_id"]: p for p in ledger["posts"]}
            self.assertNotIn("p_sched_ignored", by_id)

            # PDF detected even with numPages == 0; omitted shares defaulted to 0
            self.assertEqual(by_id["p_pdf_1"]["format"], "pdf")
            self.assertEqual(by_id["p_pdf_1"]["shares"], 0)
            self.assertEqual(by_id["p_pdf_1"]["pillar"], "cybersecurity_knowledge")

            # Zero-impression post safe
            self.assertEqual(by_id["p_zero_impr"]["engagementRate"], 0.0)
            self.assertEqual(by_id["p_zero_impr"]["format"], "text")

            # Company clicks-included engagementRate preserved verbatim
            self.assertAlmostEqual(by_id["c_clicks_er"]["engagementRate"], 14.2857, places=4)
            self.assertEqual(by_id["c_clicks_er"]["format"], "png")
            self.assertEqual(by_id["c_clicks_er"]["pillar"], "netsec_comparator")

            # Historical snapshot persistence across second harvest
            ledger2 = harvest_metrics.harvest_metrics(
                out_path=out_path,
                live=True,
                now_utc=datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc),
                client=client,
            )
            self.assertEqual(len(ledger2["snapshots"]), 2)
            self.assertEqual(ledger2["post_count"], 3)

    def test_http_401_error_scrubs_secrets(self) -> None:
        state = _MockBufferState()
        fake_secret = "SUPER_SECRET_BUFFER_TOKEN_987654"
        state.forced_http_status = 401
        state.forced_http_body = f"Unauthorized Bearer {fake_secret}"

        with _MockBufferServer(state) as srv, tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "ledger.json"
            old_url = os.environ.get("BUFFER_GRAPHQL_URL")
            old_key = os.environ.get("BUFFER_API_KEY")
            try:
                os.environ["BUFFER_GRAPHQL_URL"] = srv.url
                os.environ["BUFFER_API_KEY"] = fake_secret
                code, stdout, stderr = _run_cli_inproc(
                    harvest_metrics.main,
                    ["--out", str(out_path), "--live"],
                )
            finally:
                if old_url is None:
                    os.environ.pop("BUFFER_GRAPHQL_URL", None)
                else:
                    os.environ["BUFFER_GRAPHQL_URL"] = old_url
                if old_key is None:
                    os.environ.pop("BUFFER_API_KEY", None)
                else:
                    os.environ["BUFFER_API_KEY"] = old_key

            self.assertEqual(code, 1)
            self.assertNotIn(fake_secret, stderr)
            self.assertNotIn(fake_secret, stdout)

    def test_defect1_and_2_negative_by_type_clamped_and_binary_ledger_rebuilt(self) -> None:
        state = _MockBufferState()
        state.aggregated_by_channels[(PERSONAL_CH,)] = {
            "metricsUpdatedAt": "2026-12-08T10:00:00Z",
            "metrics": [
                {"type": "impressions", "value": -50},
                {"type": "reactions", "value": "NaN"},
                {"type": "engagementRate", "value": "-inf"},
            ],
        }
        state.aggregated_by_channels[(COMPANY_CH,)] = {"metricsUpdatedAt": None, "metrics": []}
        state.aggregated_by_channels[(PERSONAL_CH, COMPANY_CH)] = {
            "metricsUpdatedAt": "2026-12-08T10:00:00Z",
            "metrics": [
                {"type": "impressions", "value": -50},
                {"type": "reactions", "value": "NaN"},
                {"type": "engagementRate", "value": "-inf"},
            ],
        }
        with _MockBufferServer(state) as srv, tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "ledger.json"
            client = buffer_client.BufferClient(api_key="test_secret_clamp", graphql_url=srv.url)
            ledger = harvest_metrics.harvest_metrics(
                out_path=out_path,
                live=True,
                now_utc=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
                client=client,
            )
            agg7 = ledger["aggregated_7d"]
            self.assertEqual(agg7["impressions"], 0)
            self.assertEqual(agg7["by_type"]["impressions"], 0)
            self.assertEqual(agg7["by_type"]["reactions"], 0)
            self.assertEqual(agg7["by_type"]["engagementRate"], 0.0)
            for val in agg7["by_type"].values():
                self.assertGreaterEqual(val, 0)

            # Binary-corrupt pre-existing ledger rebuilds cleanly with exit 0 + warning
            bin_path = Path(tmp) / "corrupt_binary.json"
            bin_path.write_bytes(b"\xff\xfe\x00\x80\x81invalid-utf8")
            code, stdout, stderr = _run_cli_inproc(
                harvest_metrics.main,
                ["--out", str(bin_path), "--mock", "--now-utc", "2026-12-08T12:00:00Z"],
            )
            self.assertEqual(code, 0, msg=stderr)
            self.assertTrue(json.loads(stdout)["ok"])
            rebuilt = json.loads(bin_path.read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(rebuilt["warnings"]), 1)

    def test_iter3_overflow_10_400_avg_er_infinity_and_consistent_engagement_rate_fallback(self) -> None:
        def _reject_nonfinite(tok: str) -> Any:
            raise ValueError(f"Non-RFC-8259 constant: {tok}")

        now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        huge_int = 10**400

        # 1. NEW-DEFECT-1 & NEW-DEFECT-2: 10**400 int + two 1e308 posts -> zero OverflowError, strict RFC-8259 JSON
        state = _MockBufferState()
        state.posts_by_channel[PERSONAL_CH] = [
            {
                "id": "ov_post_1",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "dueAt": "2026-12-08T08:00:00Z",
                "sentAt": "2026-12-08T08:00:10Z",
                "text": "Extreme metric post 1.\n#VinaysTakeOnTech",
                "metrics": [
                    {"type": "impressions", "value": 1e308},
                    {"type": "engagementRate", "value": 1e308},
                ],
            },
            {
                "id": "ov_post_2",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "dueAt": "2026-12-08T09:00:00Z",
                "sentAt": "2026-12-08T09:00:10Z",
                "text": "Extreme metric post 2.\n#VinaysTakeOnTech",
                "metrics": [
                    {"type": "impressions", "value": huge_int},
                    {"type": "engagementRate", "value": 1e308},
                ],
            },
        ]
        state.aggregated_by_channels[(PERSONAL_CH,)] = {
            "metricsUpdatedAt": "2026-12-08T11:55:00Z",
            "metrics": [
                {"type": "impressions", "value": huge_int},
                {"type": "reactions", "value": 10},
                {"type": "engagementRate", "value": huge_int},
            ],
        }
        with _MockBufferServer(state) as srv, tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "ov_ledger.json"
            client = buffer_client.BufferClient(api_key="test_secret_ov", graphql_url=srv.url)
            ledger = harvest_metrics.harvest_metrics(
                out_path=out_path,
                live=True,
                now_utc=now,
                channel="personal",
                client=client,
            )
            # Persisted file MUST parse as strict RFC-8259 JSON (no Infinity/NaN)
            raw_text = out_path.read_text(encoding="utf-8")
            self.assertNotIn("Infinity", raw_text)
            self.assertNotIn("NaN", raw_text)
            parsed = json.loads(raw_text, parse_constant=_reject_nonfinite)
            avg_er = parsed["channels"]["personal"]["totals"]["avg_engagement_rate"]
            self.assertTrue(math.isfinite(avg_er))
            self.assertEqual(avg_er, 1e308)
            self.assertEqual(ledger["aggregated_7d"]["impressions"], huge_int)

        # 2. NEW-DEFECT-3: Consistent engagementRate fallback on None/"NaN"/"-inf"/bool/-10 in BOTH functions
        for bad_er in (None, "NaN", "-inf", True, False, -10):
            raw_agg = {
                "metricsUpdatedAt": "2026-12-08T11:55:00Z",
                "metrics": [
                    {"type": "impressions", "value": 100},
                    {"type": "reactions", "value": 10},
                    {"type": "engagementRate", "value": bad_er},
                ],
            }
            norm_agg = harvest_metrics._normalize_aggregated_response(raw_agg)
            self.assertAlmostEqual(norm_agg["engagementRate"], 10.0, places=4, msg=f"agg top bad_er={bad_er!r}")
            self.assertAlmostEqual(
                norm_agg["by_type"]["engagementRate"], 10.0, places=4, msg=f"agg by_type bad_er={bad_er!r}"
            )

            raw_post = {
                "id": "p_bad_er",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "sentAt": "2026-12-08T08:00:00Z",
                "text": "Test post.\n#VinaysTakeOnTech",
                "metrics": [
                    {"type": "impressions", "value": 100},
                    {"type": "reactions", "value": 10},
                    {"type": "engagementRate", "value": bad_er},
                ],
            }
            norm_post = harvest_metrics.normalize_post_record(raw_post, "personal")
            self.assertAlmostEqual(norm_post["engagementRate"], 10.0, places=4, msg=f"post top bad_er={bad_er!r}")
            self.assertAlmostEqual(
                norm_post["metrics"]["engagementRate"], 10.0, places=4, msg=f"post nested bad_er={bad_er!r}"
            )


class TestFeatureF7GrowthTracker(unittest.TestCase):
    """F7: growth_tracker.py tests."""

    def test_canonical_60d_ramped_curve_exact_15000_monotonic_and_phase_bands(self) -> None:
        curve = growth_tracker.build_ramped_curve(15000, 60)
        self.assertEqual(len(curve), 60)
        dailies = [pt["daily_target"] for pt in curve]
        self.assertEqual(sum(dailies), 15000)
        self.assertEqual(curve[-1]["cumulative_target"], 15000)
        # Monotonically non-decreasing
        for i in range(len(dailies) - 1):
            self.assertLessEqual(dailies[i], dailies[i + 1])
        # Exact phase bands
        for pt in curve:
            d = pt["day"]
            v = pt["daily_target"]
            if d <= 14:
                self.assertTrue(40 <= v <= 75, msg=f"Day {d} val {v}")
            elif d <= 28:
                self.assertTrue(150 <= v <= 225, msg=f"Day {d} val {v}")
            elif d <= 42:
                self.assertTrue(300 <= v <= 400, msg=f"Day {d} val {v}")
            else:
                self.assertGreaterEqual(v, 450, msg=f"Day {d} val {v}")

    def test_day1_to_day15_progression_ssi_88_and_dashboard_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "growth_kpi.json"
            c1, out1, err1 = _run_cli_inproc(
                growth_tracker.main,
                [
                    "status",
                    "--state",
                    str(state_path),
                    "--followers",
                    "55",
                    "--day",
                    "1",
                    "--ssi-brand",
                    "21",
                    "--ssi-people",
                    "20",
                    "--ssi-insights",
                    "22",
                    "--ssi-relationships",
                    "20",
                    "--json",
                ],
            )
            self.assertEqual(c1, 0, msg=err1)
            d1 = json.loads(out1)
            self.assertEqual(d1["pacing_status"], "ON_TRACK")
            self.assertEqual(d1["ssi_total"], 83.0)
            self.assertFalse(d1["ssi_top1_ok"])

            # Day 15 progression with SSI = 88 >= 85
            c2, out2, err2 = _run_cli_inproc(
                growth_tracker.main,
                [
                    "record",
                    "--state",
                    str(state_path),
                    "--followers",
                    "850",
                    "--day",
                    "15",
                    "--ssi-brand",
                    "22",
                    "--ssi-people",
                    "22",
                    "--ssi-insights",
                    "23",
                    "--ssi-relationships",
                    "21",
                    "--json",
                ],
            )
            self.assertEqual(c2, 0, msg=err2)
            d15 = json.loads(out2)
            self.assertEqual(d15["current_followers"], 850)
            self.assertEqual(d15["target_followers"], 15000)
            self.assertEqual(d15["pacing_status"], "ON_TRACK")
            self.assertEqual(d15["ssi_total"], 88.0)
            self.assertTrue(d15["ssi_top1_ok"])
            self.assertEqual(len(d15["snapshots"]), 2)
            # All 6 top-level dashboard keys required by program_dashboard.py
            for key in (
                "generated_utc",
                "generated_ast",
                "current_followers",
                "target_followers",
                "pacing_status",
                "daily_velocity",
                "required_daily_velocity",
                "ssi_total",
            ):
                self.assertIn(key, d15)

    def test_pacing_statuses_achieved_at_risk_behind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # ACHIEVED
            p1 = Path(tmp) / "kpi1.json"
            res1 = growth_tracker.update_growth_kpi(state_path=p1, followers=15000, day=60)
            self.assertEqual(res1["pacing_status"], "ACHIEVED")
            self.assertEqual(res1["required_daily_velocity"], 0.0)

            # AT_RISK (Day 20 expected = 564 + 6*150 = 1464 -> 80% = 1171)
            p2 = Path(tmp) / "kpi2.json"
            res2 = growth_tracker.update_growth_kpi(state_path=p2, followers=1175, day=20)
            self.assertEqual(res2["pacing_status"], "AT_RISK")

            # BEHIND (<70% of Day 20 expected)
            p3 = Path(tmp) / "kpi3.json"
            res3 = growth_tracker.update_growth_kpi(state_path=p3, followers=400, day=20)
            self.assertEqual(res3["pacing_status"], "BEHIND")

    def test_validation_rejects_negative_followers_bad_ssi_nan_inf_and_corrupt_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "kpi.json"
            # Negative followers
            code, _, _ = _run_cli_inproc(
                growth_tracker.main,
                ["status", "--state", str(st), "--followers", "-10"],
            )
            self.assertNotEqual(code, 0)

            # Out-of-range SSI > 25 and < 0
            for bad_val in ("-0.5", "25.1", "nan", "inf"):
                code, _, _ = _run_cli_inproc(
                    growth_tracker.main,
                    ["status", "--state", str(st), "--ssi-brand", bad_val],
                )
                self.assertNotEqual(code, 0, msg=f"Should reject --ssi-brand {bad_val}")

            # Corrupt non-JSON state file
            corrupt = Path(tmp) / "corrupt.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            code, _, stderr = _run_cli_inproc(
                growth_tracker.main,
                ["status", "--state", str(corrupt), "--followers", "100"],
            )
            self.assertEqual(code, 1)
            self.assertIn("Corrupt", stderr)

    def test_csv_import_ingestion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "snaps.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["date", "followers", "ssi_brand", "ssi_people", "ssi_insights", "ssi_relationships"])
                writer.writerow(["2026-12-01", "100", "20", "20", "21", "20"])
                writer.writerow(["2026-12-08", "650", "22", "21.5", "22.5", "21"])
            st = Path(tmp) / "kpi.json"
            code, out, err = _run_cli_inproc(
                growth_tracker.main,
                ["status", "--state", str(st), "--csv-import", str(csv_path)],
            )
            self.assertEqual(code, 0, msg=err)
            data = json.loads(out)
            self.assertEqual(data["current_followers"], 650)
            self.assertEqual(data["day_number"], 8)
            self.assertEqual(data["ssi_total"], 87.0)
            self.assertEqual(len(data["snapshots"]), 2)

    def test_defect3_corrupt_snapshot_shapes_clean_json_error_no_traceback(self) -> None:
        bad_payloads = [
            {"snapshots": [{"day": [1], "date": "2026-12-08"}]},
            {"snapshots": [{"day": {"x": 1}, "date": "2026-12-08"}]},
            {"snapshots": [{"day": True, "date": "2026-12-08"}]},
            {"snapshots": [{"day": 1, "date": "2026-12-08", "followers": -5}]},
            {"snapshots": [{"day": 1, "date": 12345}]},
            {"snapshots": "not-a-list"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, payload in enumerate(bad_payloads):
                st = Path(tmp) / f"bad_snap_{idx}.json"
                st.write_text(json.dumps(payload), encoding="utf-8")
                code, _, stderr = _run_cli_inproc(
                    growth_tracker.main,
                    ["status", "--state", str(st), "--followers", "100", "--day", "2"],
                )
                self.assertEqual(code, 1, msg=f"case {idx} should exit 1")
                self.assertNotIn("Traceback", stderr)
                err_obj = json.loads(stderr)
                self.assertFalse(err_obj["ok"])
                self.assertIn("Corrupt", err_obj["error"])

    def test_defect4_historical_csv_backfill_does_not_clobber_current_followers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "kpi.json"
            growth_tracker.update_growth_kpi(
                state_path=st, followers=100, snap_date_str="2026-12-08",
                now_utc=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
            )
            res2 = growth_tracker.update_growth_kpi(
                state_path=st, followers=2000, snap_date_str="2026-12-17",
                now_utc=datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc),
            )
            self.assertEqual(res2["current_followers"], 2000)
            self.assertEqual(res2["day_number"], 10)

            csv_path = Path(tmp) / "backfill.csv"
            csv_path.write_text("date,followers\n2026-12-10,410\n", encoding="utf-8")
            res3 = growth_tracker.update_growth_kpi(
                state_path=st, csv_import_path=csv_path,
                now_utc=datetime(2026, 12, 17, 13, 0, tzinfo=timezone.utc),
            )
            self.assertEqual(res3["current_followers"], 2000)
            self.assertEqual(res3["day_number"], 10)
            dates = [s["date"] for s in res3["snapshots"]]
            self.assertEqual(dates, ["2026-12-08", "2026-12-10", "2026-12-17"])

            # CLI historical backfill also keeps chronologically latest current_followers
            res4 = growth_tracker.update_growth_kpi(
                state_path=st, followers=520, snap_date_str="2026-12-11",
                now_utc=datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc),
            )
            self.assertEqual(res4["current_followers"], 2000)
            self.assertEqual(res4["day_number"], 10)

    def test_iter3_overflow_10_400_cli_and_corrupt_state_clean_json_error(self) -> None:
        huge = 10**400
        with tempfile.TemporaryDirectory() as tmp:
            # CLI --followers 10**400 and --day 10**400 -> clean exit 1 JSON stderr, zero traceback
            for flag in ("--followers", "--baseline-followers", "--day"):
                st = Path(tmp) / f"cli_{flag.strip('-')}.json"
                code, _, stderr = _run_cli_inproc(
                    growth_tracker.main,
                    ["status", "--state", str(st), flag, str(huge)],
                )
                self.assertEqual(code, 1, msg=f"CLI {flag} 10**400 should exit 1")
                self.assertNotIn("Traceback", stderr)
                self.assertFalse(json.loads(stderr)["ok"])

            # Corrupt state JSON with 10**400 in baseline_followers, current_followers, ssi_pillars.brand, snapshot
            corrupt_cases = [
                {"baseline_followers": huge},
                {"current_followers": huge},
                {"ssi_pillars": {"brand": huge}},
                {"snapshots": [{"date": "2026-12-08", "day": 1, "followers": huge}]},
            ]
            for idx, payload in enumerate(corrupt_cases):
                st = Path(tmp) / f"ov_state_{idx}.json"
                st.write_text(json.dumps(payload), encoding="utf-8")
                code, _, stderr = _run_cli_inproc(
                    growth_tracker.main,
                    ["status", "--state", str(st)],
                )
                self.assertEqual(code, 1, msg=f"Corrupt state case {idx} should exit 1")
                self.assertNotIn("Traceback", stderr)
                self.assertFalse(json.loads(stderr)["ok"])

    def test_m5_t1_sequential_same_day_snapshots_velocity_delta_and_explicit_upsert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "growth_kpi.json"
            c1, out1, err1 = _run_cli_inproc(
                growth_tracker.main,
                ["status", "--state", str(st), "--followers", "1500"],
            )
            self.assertEqual(c1, 0, msg=err1)
            d1 = json.loads(out1)
            self.assertEqual(len(d1["snapshots"]), 1)
            self.assertEqual(d1["snapshots"][0]["delta_followers"], 0)
            self.assertIsNone(d1["previous_followers"])
            self.assertEqual(d1["latest_snapshot_delta"], 0)

            c2, out2, err2 = _run_cli_inproc(
                growth_tracker.main,
                ["status", "--state", str(st), "--followers", "1820"],
            )
            self.assertEqual(c2, 0, msg=err2)
            d2 = json.loads(out2)
            self.assertEqual(len(d2["snapshots"]), 2)
            self.assertEqual(d2["current_followers"], 1820)
            self.assertEqual(d2["previous_followers"], 1500)
            self.assertEqual(d2["latest_snapshot_delta"], 320)
            self.assertEqual(d2["cumulative_snapshot_delta"], 320)
            self.assertEqual(d2["snapshots"][0]["delta_followers"], 0)
            self.assertEqual(d2["snapshots"][1]["delta_followers"], 320)

            # Read-only follow-up status preserves both snapshots and velocity delta
            c3, out3, err3 = _run_cli_inproc(
                growth_tracker.main,
                ["status", "--state", str(st)],
            )
            self.assertEqual(c3, 0, msg=err3)
            d3 = json.loads(out3)
            self.assertEqual(len(d3["snapshots"]), 2)
            self.assertEqual(d3["latest_snapshot_delta"], 320)
            self.assertEqual(d3["previous_followers"], 1500)

            # Explicit --date / --day upsert replaces in-place without duplicating
            st_exp = Path(tmp) / "growth_explicit.json"
            c4, _, err4 = _run_cli_inproc(
                growth_tracker.main,
                ["status", "--state", str(st_exp), "--date", "2026-12-08", "--day", "1", "--followers", "1000"],
            )
            self.assertEqual(c4, 0, msg=err4)
            c5, out5, err5 = _run_cli_inproc(
                growth_tracker.main,
                ["status", "--state", str(st_exp), "--date", "2026-12-08", "--day", "1", "--followers", "1100"],
            )
            self.assertEqual(c5, 0, msg=err5)
            d5 = json.loads(out5)
            self.assertEqual(len(d5["snapshots"]), 1)
            self.assertEqual(d5["current_followers"], 1100)

    def test_m5_t1_iter2_f7_1_same_day_upserts_update_latest_snapshot(self) -> None:
        """Defect F7-1: --date, --day, and same-date --csv-import update latest intraday snapshot."""
        t1 = datetime(2026, 12, 8, 7, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
        t3 = datetime(2026, 12, 8, 11, 0, tzinfo=timezone.utc)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)

            # Variant A: --date upsert after 2 sequential same-day calls (1500 -> 1820 -> 1900)
            st_a = td / "var_a.json"
            growth_tracker.update_growth_kpi(state_path=st_a, followers=1500, baseline_followers=1500, now_utc=t1)
            growth_tracker.update_growth_kpi(state_path=st_a, followers=1820, now_utc=t2)
            res_a = growth_tracker.update_growth_kpi(
                state_path=st_a, followers=1900, snap_date_str="2026-12-08", now_utc=t3
            )
            self.assertEqual(res_a["current_followers"], 1900)
            self.assertEqual(res_a["previous_followers"], 1500)
            self.assertEqual(res_a["latest_snapshot_delta"], 400)
            self.assertEqual(
                [(s["followers"], s["delta_followers"]) for s in res_a["snapshots"]],
                [(1500, 0), (1900, 400)],
            )
            self.assertLess(res_a["snapshots"][0]["captured_utc"], res_a["snapshots"][1]["captured_utc"])

            # Variant B: --day 1 upsert after 2 sequential same-day calls (1500 -> 1820 -> 1950)
            st_b = td / "var_b.json"
            growth_tracker.update_growth_kpi(state_path=st_b, followers=1500, baseline_followers=1500, now_utc=t1)
            growth_tracker.update_growth_kpi(state_path=st_b, followers=1820, now_utc=t2)
            res_b = growth_tracker.update_growth_kpi(state_path=st_b, followers=1950, day=1, now_utc=t3)
            self.assertEqual(res_b["current_followers"], 1950)
            self.assertEqual(res_b["previous_followers"], 1500)
            self.assertEqual(res_b["latest_snapshot_delta"], 450)
            self.assertEqual(
                [(s["followers"], s["delta_followers"]) for s in res_b["snapshots"]],
                [(1500, 0), (1950, 450)],
            )
            self.assertLess(res_b["snapshots"][0]["captured_utc"], res_b["snapshots"][1]["captured_utc"])

            # Variant C: --csv-import same-date upsert after 2 sequential same-day calls (1500 -> 1820 -> 2000)
            st_c = td / "var_c.json"
            growth_tracker.update_growth_kpi(state_path=st_c, followers=1500, baseline_followers=1500, now_utc=t1)
            growth_tracker.update_growth_kpi(state_path=st_c, followers=1820, now_utc=t2)
            csv_c = td / "same_day.csv"
            csv_c.write_text("date,followers\n2026-12-08,2000\n", encoding="utf-8")
            res_c = growth_tracker.update_growth_kpi(state_path=st_c, csv_import_path=csv_c, now_utc=t3)
            self.assertEqual(res_c["current_followers"], 2000)
            self.assertEqual(res_c["previous_followers"], 1500)
            self.assertEqual(res_c["latest_snapshot_delta"], 500)
            self.assertEqual(
                [(s["followers"], s["delta_followers"]) for s in res_c["snapshots"]],
                [(1500, 0), (2000, 500)],
            )
            self.assertLess(res_c["snapshots"][0]["captured_utc"], res_c["snapshots"][1]["captured_utc"])

            # Distinct-date out-of-order historical CSV backfill still preserves latest current_followers
            st_h = td / "hist.json"
            growth_tracker.update_growth_kpi(
                state_path=st_h, followers=1500, snap_date_str="2026-12-08", now_utc=t1
            )
            growth_tracker.update_growth_kpi(
                state_path=st_h,
                followers=2200,
                snap_date_str="2026-12-12",
                now_utc=datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc),
            )
            csv_h = td / "hist.csv"
            csv_h.write_text("date,followers\n2026-12-10,1850\n", encoding="utf-8")
            res_h = growth_tracker.update_growth_kpi(
                state_path=st_h,
                csv_import_path=csv_h,
                now_utc=datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc),
            )
            self.assertEqual(res_h["current_followers"], 2200)
            self.assertEqual([s["date"] for s in res_h["snapshots"]], ["2026-12-08", "2026-12-10", "2026-12-12"])
            self.assertEqual([s["delta_followers"] for s in res_h["snapshots"]], [0, 350, 350])


class TestFeatureF8ContentOptimizer(unittest.TestCase):
    """F8: content_optimizer.py tests."""

    def test_ranks_pdf_above_png_above_text_and_identifies_underperforming_slot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "metrics_ledger.json"
            out_path = Path(tmp) / "optimization_directives.json"
            ledger_path.write_text(
                json.dumps(
                    {
                        "generated_utc": "2026-12-08T12:00:00Z",
                        "post_count": 3,
                        "posts": [
                            {
                                "post_id": "1",
                                "channel": "personal",
                                "format": "pdf",
                                "pillar": "cybersecurity_knowledge",
                                "slot_ast": "12:30",
                                "hook_style": "contrarian",
                                "impressions": 6000,
                                "reach": 3900,
                                "reactions": 210,
                                "comments": 45,
                                "shares": 28,
                                "engagementRate": 6.4,
                            },
                            {
                                "post_id": "2",
                                "channel": "personal",
                                "format": "png",
                                "pillar": "architect_to_cto",
                                "slot_ast": "08:30",
                                "hook_style": "metric",
                                "impressions": 3000,
                                "reach": 1800,
                                "reactions": 85,
                                "comments": 15,
                                "shares": 8,
                                "engagementRate": 4.2,
                            },
                            {
                                "post_id": "3",
                                "channel": "personal",
                                "format": "text",
                                "pillar": "other",
                                "slot_ast": "16:30",
                                "hook_style": "statement",
                                "impressions": 400,
                                "reach": 200,
                                "reactions": 6,
                                "comments": 1,
                                "shares": 0,
                                "engagementRate": 1.5,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            code, stdout, stderr = _run_cli_inproc(
                content_optimizer.main,
                ["--ledger", str(ledger_path), "--out", str(out_path)],
            )
            self.assertEqual(code, 0, msg=stderr)
            res = json.loads(stdout)
            self.assertEqual(res["top_formats"], ["pdf", "png", "text"])
            self.assertEqual(res["top_pillars"][0], "cybersecurity_knowledge")
            self.assertEqual(res["top_hooks"][0], "contrarian")
            under_slots = [s["slot_ast"] for s in res["underperforming_slots"]]
            self.assertIn("16:30", under_slots)
            self.assertTrue(len(res["directives"]) >= 2)
            self.assertTrue(len(res["next_week_experiments"]) >= 3)

    def test_empty_ledger_zero_impression_and_corrupt_ledger_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Empty posts list -> safe baseline directives
            empty_path = Path(tmp) / "empty.json"
            out_path = Path(tmp) / "out.json"
            empty_path.write_text(json.dumps({"posts": []}), encoding="utf-8")
            code, stdout, _ = _run_cli_inproc(
                content_optimizer.main,
                ["--ledger", str(empty_path), "--out", str(out_path)],
            )
            self.assertEqual(code, 0)
            res = json.loads(stdout)
            self.assertEqual(res["posts_analyzed"], 0)
            self.assertIsInstance(res["top_formats"], list)

            # Single zero-impression post with None values -> zero div-by-zero
            zero_path = Path(tmp) / "zero.json"
            zero_path.write_text(
                json.dumps(
                    {
                        "posts": [
                            {
                                "post_id": "z1",
                                "format": "png",
                                "pillar": "daily_tech_learning",
                                "slot_ast": "16:30",
                                "impressions": 0,
                                "reactions": None,
                                "comments": None,
                                "shares": None,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            code_z, stdout_z, _ = _run_cli_inproc(
                content_optimizer.main,
                ["--ledger", str(zero_path), "--out", str(out_path)],
            )
            self.assertEqual(code_z, 0)
            self.assertEqual(json.loads(stdout_z)["posts_analyzed"], 1)

            # Corrupt ledger -> exit 1
            bad_path = Path(tmp) / "corrupt.json"
            bad_path.write_text("{corrupt", encoding="utf-8")
            code_b, _, _ = _run_cli_inproc(
                content_optimizer.main,
                ["--ledger", str(bad_path), "--out", str(out_path)],
            )
            self.assertEqual(code_b, 1)

    def test_defect5_6_7_8_overflow_list_er_null_nan_fallback_and_dedupe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "out.json"

            # Defect 5: Extreme finite floats (1e308 + 1e308) must NOT raise OverflowError
            ov_path = Path(tmp) / "overflow.json"
            ov_path.write_text(
                json.dumps(
                    {
                        "posts": [
                            {"post_id": "ov1", "format": "pdf", "metrics": {"impressions": 1e308, "engagementRate": 1e308}},
                            {"post_id": "ov2", "format": "pdf", "metrics": {"impressions": 1e308, "engagementRate": 1e308}},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            c_ov, out_ov, err_ov = _run_cli_inproc(
                content_optimizer.main,
                ["--ledger", str(ov_path), "--out", str(out_path)],
            )
            self.assertEqual(c_ov, 0, msg=err_ov)
            ov_data = json.loads(out_ov)
            self.assertEqual(ov_data["rankings"]["formats"][0]["total_impressions"], 2 * int(1e308))

            # Defects 6 & 7: List-shaped explicit ER preserved; None / "NaN" / "-inf" / negative ER falls back
            er_path = Path(tmp) / "er_cases.json"
            er_path.write_text(
                json.dumps(
                    {
                        "posts": [
                            {
                                "post_id": "raw_list_1",
                                "format": "png",
                                "channel": "company",
                                "metrics": [
                                    {"type": "impressions", "value": 400},
                                    {"type": "reactions", "value": 0},
                                    {"type": "comments", "value": 0},
                                    {"type": "shares", "value": 0},
                                    {"type": "engagementRate", "value": 25.0},
                                ],
                            },
                            {
                                "post_id": "null_er_1",
                                "format": "pdf",
                                "metrics": {
                                    "impressions": 100,
                                    "reactions": 10,
                                    "comments": 0,
                                    "shares": 0,
                                    "engagementRate": None,
                                },
                            },
                            {
                                "post_id": "nan_er_2",
                                "format": "pdf",
                                "metrics": {
                                    "impressions": 100,
                                    "reactions": 10,
                                    "comments": 0,
                                    "shares": 0,
                                    "engagementRate": "NaN",
                                },
                            },
                            {
                                "post_id": "neg_er_3",
                                "format": "text",
                                "metrics": {
                                    "impressions": 200,
                                    "reactions": 10,
                                    "comments": 10,
                                    "shares": 0,
                                    "engagementRate": -5.0,
                                },
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            er_res = content_optimizer.optimize_content(ledger_path=er_path, out_path=out_path)
            by_fmt = {r["key"]: r for r in er_res["rankings"]["formats"]}
            self.assertAlmostEqual(by_fmt["png"]["avg_engagement_rate"], 25.0, places=4)
            self.assertAlmostEqual(by_fmt["pdf"]["avg_engagement_rate"], 10.0, places=4)
            self.assertAlmostEqual(by_fmt["text"]["avg_engagement_rate"], 10.0, places=4)

            # Defect 8: Duplicate post_id entries deduplicated (latest wins; missing post_id preserved)
            dup_path = Path(tmp) / "dupes.json"
            dup_path.write_text(
                json.dumps(
                    {
                        "posts": [
                            {"post_id": "dup_1", "format": "text", "impressions": 1000},
                            {"post_id": "dup_1", "format": "text", "impressions": 1000},
                            {"post_id": "dup_1", "format": "text", "impressions": 1200},
                            {"post_id": "uniq_2", "format": "pdf", "impressions": 5000},
                            {"format": "png", "impressions": 300},
                            {"format": "png", "impressions": 400},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            dup_res = content_optimizer.optimize_content(ledger_path=dup_path, out_path=out_path)
            self.assertEqual(dup_res["posts_analyzed"], 4)
            dup_by_fmt = {r["key"]: r for r in dup_res["rankings"]["formats"]}
            self.assertEqual(dup_by_fmt["text"]["post_count"], 1)
            self.assertEqual(dup_by_fmt["text"]["total_impressions"], 1200)
            self.assertEqual(dup_by_fmt["png"]["post_count"], 2)


class TestFeatureF9HookScorer(unittest.TestCase):
    """F9: hook_scorer.py tests."""

    STRONG_POST = (
        "Most enterprise architecture approvals stall at CFO review — 68% fail over missing unit economics, not tech.\n\n"
        "Here is the 3-Gate Funding Bridge combining TOGAF 10 ADM, FinOps FOCUS, COBIT 2019, and PMI EVM to cut CapEx variance by 35%:\n"
        "1. Map every BGP EVPN or Zero Trust NIST SP 800-207 upgrade to measurable SLA and TCO impact.\n"
        "2. Quantify 5-year exit optionality before signing OEM renewal terms.\n"
        "3. Tie Day-2 MTTD and MTTR KPIs directly to board risk appetite.\n\n"
        "Reference standard: https://www.nist.gov/cyberframework\n\n"
        "Bottom line for every Principal Architect and CISO: diagrams win peer reviews, unit economics win board budgets.\n"
        "Comment FINOPS below — which CFO question challenges your architecture proposals most?\n\n"
        "#VinaysTakeOnTech #EnterpriseArchitecture #TOGAF #FinOps #Cybersecurity"
    )

    WEAK_POST = (
        "Excited to share my thoughts about security today. Security is very important for organizations and leaders. "
        "#VinaysTakeOnTech"
    )

    def test_strong_post_passes_ge_90_and_weak_post_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            strong_f = Path(tmp) / "strong.txt"
            weak_f = Path(tmp) / "weak.txt"
            strong_f.write_text(self.STRONG_POST, encoding="utf-8")
            weak_f.write_text(self.WEAK_POST, encoding="utf-8")

            c_ok, out_ok, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(strong_f), "--json"])
            self.assertEqual(c_ok, 0)
            res_ok = json.loads(out_ok)
            self.assertGreaterEqual(res_ok["score"], 90)
            self.assertTrue(res_ok["passed"])
            self.assertEqual(res_ok["compliance_violations"], [])

            c_fail, out_fail, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(weak_f), "--json"])
            self.assertEqual(c_fail, 2)
            res_fail = json.loads(out_fail)
            self.assertLess(res_fail["score"], 90)
            self.assertFalse(res_fail["passed"])

    def test_exact_boundary_89_vs_90_and_length_2999_vs_3000_vs_3001(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Explicit 89 vs 90 default-threshold verification (min_score=90)
            # Base STRONG_POST scores 100; construct a copy that scores 89 vs 90 cleanly
            # by tuning rubric elements (still 0 compliance violations).
            base = hook_scorer.score_post_copy(self.STRONG_POST)
            self.assertEqual(base["score"], 100)

            # Without primary https URL (-3), single hashtag (-2), missing exec close (-3),
            # opening line >140 chars (-3) => 100 - 11 = 89 (FAIL exit 2 at default min_score=90)
            post_89 = (
                "Most enterprise architecture approvals stall at CFO review because 68% fail over missing unit economics rather than technical design merit today.\n\n"
                "Here is the 3-Gate Funding Bridge combining TOGAF 10 ADM, FinOps FOCUS, COBIT 2019, and PMI EVM to cut CapEx variance by 35%:\n"
                "1. Map every BGP EVPN or Zero Trust NIST SP 800-207 upgrade to measurable SLA and TCO impact.\n"
                "2. Quantify 5-year exit optionality before signing OEM renewal terms.\n"
                "3. Tie Day-2 MTTD and MTTR KPIs directly to review tracking.\n\n"
                "Comment FINOPS below — which funding question challenges your proposals most?\n\n"
                "#VinaysTakeOnTech"
            )
            f89 = Path(tmp) / "score_89.txt"
            f89.write_text(post_89, encoding="utf-8")
            r89 = hook_scorer.score_post_copy(post_89)
            self.assertEqual(r89["score"], 89, msg=f"Expected 89, got {r89}")
            c89, _, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(f89), "--json"])
            self.assertEqual(c89, 2)
            # At min_score=89 it passes; at min_score=90 it fails
            c89_pass, _, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(f89), "--min-score", "89", "--json"])
            self.assertEqual(c89_pass, 0)

            # Length boundaries: 2999 OK (0), 3000 FAIL (2), 3001 FAIL (2)
            head, tail = self.STRONG_POST.split("Reference standard:", 1)
            tail = "Reference standard:" + tail
            pad_needed = 2999 - (len(head) + len(tail))
            line_chunk = "Architects align TOGAF 10, FinOps FOCUS, and NIST CSF 2.0 controls to measurable SLAs.\n"
            raw_pad = (line_chunk * ((pad_needed // len(line_chunk)) + 2))[:pad_needed]
            text_2999 = head + raw_pad + tail
            text_3000 = head + raw_pad + "x" + tail
            text_3001 = head + raw_pad + "xx" + tail
            self.assertEqual(len(text_2999), 2999)
            self.assertEqual(len(text_3000), 3000)
            self.assertEqual(len(text_3001), 3001)

            for length, txt, expected_exit in (
                (2999, text_2999, 0),
                (3000, text_3000, 2),
                (3001, text_3001, 2),
            ):
                p = Path(tmp) / f"len_{length}.txt"
                p.write_text(txt, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p), "--json"])
                self.assertEqual(code, expected_exit, msg=f"len={length}: {out}")

    def test_hard_fail_raw_markdown_missing_hashtag_and_empty_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cases = [
                ("md_bold.txt", self.STRONG_POST.replace("3-Gate", "**3-Gate**")),
                ("md_heading.txt", "## Executive Summary\n" + self.STRONG_POST),
                ("md_backtick.txt", self.STRONG_POST.replace("TOGAF 10", "`TOGAF 10`")),
                ("no_hashtag.txt", self.STRONG_POST.replace("#VinaysTakeOnTech", "#Tech")),
                ("empty.txt", "   \n\t  "),
            ]
            for fname, content in cases:
                p = Path(tmp) / fname
                p.write_text(content, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{fname} should hard-fail with exit 2")
                self.assertFalse(res["passed"])
                self.assertLessEqual(res["score"], 89)
                self.assertTrue(len(res["compliance_violations"]) >= 1)

            # Missing file -> exit 1
            code_m, _, _ = _run_cli_inproc(
                hook_scorer.main, ["--text-file", str(Path(tmp) / "does_not_exist.txt")]
            )
            self.assertEqual(code_m, 1)

    def test_defect9_all_6_playbook_archetypes_pass_and_keyword_stuffing_fails(self) -> None:
        compliant_body = (
            "\n\nIn field deployments across regulated enterprises, teams that tie operational discipline "
            "to measurable engineering baselines deliver faster outcomes and avoid costly rework in production.\n\n"
            "Primary reference: https://csrc.nist.gov/publications\n\n"
            "Bottom line for Principal Architects and CISOs: Comment BLUEPRINT below — which constraint slows your team most?\n\n"
            "#VinaysTakeOnTech #Cybersecurity #EnterpriseArchitecture"
        )
        archetypes = [
            (
                "Archetype 1",
                "Most SOC dashboards celebrate 10,000 closed alerts while adversary breakout time is under 48 minutes.\n\n"
                "Alert volume is vanity telemetry. Here are the 4 NIST CSF 2.0 & MTTD/MTTC formulas boards actually fund:",
                95,
            ),
            (
                "Archetype 2",
                "68% of enterprise architecture proposals stall at CFO review — not over technical merit, but missing unit economics.\n\n"
                "The 3-Gate Funding Bridge (TOGAF 10 + FinOps FOCUS + PMI EVM) turns diagrams into approved CapEx:",
                90,
            ),
            (
                "Archetype 3",
                "Peak NGFW datasheet throughput lies the moment you enable TLS 1.3 inspection and full IPS profiles.\n\n"
                "We benchmarked Palo Alto PA-1400 vs. Fortinet FortiGate 200G vs. Check Point Quantum 6600 on real encrypted loads:",
                90,
            ),
            (
                "Archetype 4",
                "Zero Trust fails in 80% of brownfield networks because teams buy tools before mapping blast radius.\n\n"
                "Inside our 12-slide NIST SP 800-207 & CISA ZTMM v2.0 blueprint (save for your 2027 roadmap):",
                90,
            ),
            (
                "Archetype 5",
                "CVE-2026-44102 (CVSS 9.8) puts internet-facing edge gateways at active exploitation risk within 4 hours of disclosure.\n\n"
                "Before your patch window opens, run these 3 telemetry & segmentation checks across your perimeter:",
                90,
            ),
            (
                "Archetype 6",
                "Why do 800G AI training clusters lose 30% GPU utilization to microburst tail latency when average link load is below 45%?\n\n"
                "RoCEv2, PFC, ECN & Ultra Ethernet congestion control — broken down for CCDE architects:",
                90,
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for label, hook, floor in archetypes:
                p = Path(tmp) / f"{label.replace(' ', '_').lower()}.txt"
                p.write_text(hook + compliant_body, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 0, msg=f"{label} failed: {res}")
                self.assertGreaterEqual(res["score"], floor, msg=f"{label} score {res['score']} < {floor}")
                self.assertTrue(res["passed"])

            # Challenger 2's 194-char keyword-stuffing gibberish AND padded gibberish must fail (< 90, exit 2)
            gibberish_cases = [
                (
                    "gib_194.txt",
                    "Why myth stop 99% NIST CVE-2026-1234 framework blueprint: 5 steps?\n"
                    "ISO 27001 RFC 9999 BGP EVPN 50% $1M 10ms MTTR SLA https://a.com\n"
                    "Comment below which architect CTO CISO? #VinaysTakeOnTech #Tech",
                ),
                (
                    "gib_padded.txt",
                    "Why myth stop 99% NIST CVE-2026-1234 framework blueprint: 5 steps?\n"
                    "ISO 27001 RFC 9999 BGP EVPN 50% $1M 10ms MTTR SLA SOC NGFW PAM NAC SIEM\n"
                    "TOGAF 10 COBIT 2019 PMI EVM CISA ZTMM OWASP MITRE FIDO2 SPIFFE SPIRE 800G\n"
                    "CVE-2026-5555 CVSS 9.8 40% 60% 80% 99.99% RTO RPO ROI TCO https://a.com\n"
                    "Comment below which architect CTO CISO? #VinaysTakeOnTech #Tech",
                ),
            ]
            for fname, text in gibberish_cases:
                p = Path(tmp) / fname
                p.write_text(text, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{fname} should fail exit 2: {res}")
                self.assertLess(res["score"], 90)
                self.assertFalse(res["passed"])
                self.assertTrue(any("KEYWORD_STUFFING_OR_LOW_PROSE_DEPTH" in i for i in res["issues"]))

    def test_defect10_11_12_binary_file_url_double_underscore_and_2dash_table(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Defect 10: Binary non-UTF-8 file -> clean JSON error on stderr, exit 1, zero traceback
            bin_f = Path(tmp) / "bad.bin"
            bin_f.write_bytes(b"\xff\xfe\x00\x80")
            c_bin, _, err_bin = _run_cli_inproc(hook_scorer.main, ["--text-file", str(bin_f), "--json"])
            self.assertEqual(c_bin, 1)
            self.assertNotIn("Traceback", err_bin)
            self.assertFalse(json.loads(err_bin)["ok"])

            # Defect 11: Bare https:// URL containing __ must NOT trigger RAW_MARKDOWN_BOLD
            url_ok = self.STRONG_POST.replace(
                "https://www.nist.gov/cyberframework",
                "https://csrc.nist.gov/publications/detail/sp/800-207/__final__/doc",
            )
            res_u = hook_scorer.score_post_copy(url_ok)
            self.assertTrue(res_u["passed"], msg=f"URL with __ false positive: {res_u}")
            self.assertEqual(res_u["compliance_violations"], [])
            # Markdown link with __ still hard-fails
            md_link_post = self.STRONG_POST.replace(
                "https://www.nist.gov/cyberframework",
                "[NIST](https://csrc.nist.gov/publications/__final__/doc)",
            )
            res_ml = hook_scorer.score_post_copy(md_link_post)
            self.assertFalse(res_ml["passed"])
            self.assertTrue(any("RAW_MARKDOWN_LINK" in v for v in res_ml["compliance_violations"]))

            # Defect 12: 2-dash GFM Markdown pipe table must hard-fail RAW_MARKDOWN_TABLE
            table_2dash = self.STRONG_POST + "\n| Metric | Value |\n|--|--|\n| MTTR | 15m |"
            res_t2 = hook_scorer.score_post_copy(table_2dash)
            self.assertFalse(res_t2["passed"])
            self.assertTrue(any("RAW_MARKDOWN_TABLE" in v for v in res_t2["compliance_violations"]))

    def test_iter3_url_bold_punctuation_paren_and_anti_stuffing_vs_concise_post(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # New Defect 3a: __https://...__. and **https://...**. MUST hard-fail rc=2 RAW_MARKDOWN_BOLD
            for wrapped_url in (
                "__https://www.nist.gov/cyberframework__.",
                "**https://www.nist.gov/cyberframework**.",
            ):
                p_wrap = Path(tmp) / "wrapped.txt"
                p_wrap.write_text(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", wrapped_url),
                    encoding="utf-8",
                )
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_wrap), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"Bold-wrapped URL {wrapped_url} bypassed gate: {res}")
                self.assertTrue(any("RAW_MARKDOWN_BOLD" in v for v in res["compliance_violations"]))

            # New Defect 3b: Balanced-parentheses bare URL with /__final__ MUST pass cleanly rc=0, >=90
            p_paren = Path(tmp) / "paren_url.txt"
            p_paren.write_text(
                self.STRONG_POST.replace(
                    "https://www.nist.gov/cyberframework",
                    "https://en.wikipedia.org/wiki/NIST_(standard)/__final__",
                ),
                encoding="utf-8",
            )
            c_par, out_par, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_paren), "--json"])
            res_par = json.loads(out_par)
            self.assertEqual(c_par, 0, msg=f"Balanced-paren URL false positive: {res_par}")
            self.assertGreaterEqual(res_par["score"], 90)
            self.assertEqual(res_par["compliance_violations"], [])

            # New Defect 4a: Repetition ("the the the...") and connector-salad bypasses MUST fail rc=2, <=78
            rep_the = (
                "Why myth stop 99% NIST CVE-2026-1234 framework blueprint: 5 steps?\n\n"
                + ("the " * 25).strip()
                + ".\n"
                "ISO 27001 RFC 9999 BGP EVPN 50% $1M 10ms MTTR SLA https://a.com\n"
                "Comment below which architect CTO CISO? #VinaysTakeOnTech #Tech"
            )
            conn_spam = (
                "Why myth stop 99% NIST CVE-2026-1234 framework blueprint: 5 steps?\n\n"
                "the to of in a an is are that this for on with as and your you our we not from by it its or be at if when how why.\n"
                "ISO 27001 RFC 9999 BGP EVPN 50% $1M 10ms MTTR SLA https://a.com\n"
                "Comment below which architect CTO CISO? #VinaysTakeOnTech #Tech"
            )
            for fname, payload in (("rep_the.txt", rep_the), ("conn_spam.txt", conn_spam)):
                pf = Path(tmp) / fname
                pf.write_text(payload, encoding="utf-8")
                c_b, out_b, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res_b = json.loads(out_b)
                self.assertEqual(c_b, 2, msg=f"{fname} bypassed anti-stuffing: {res_b}")
                self.assertLessEqual(res_b["score"], 78)
                self.assertTrue(any("KEYWORD_STUFFING_OR_LOW_PROSE_DEPTH" in i for i in res_b["issues"]))

            # New Defect 4b: Genuine concise 313-char 40-word VTT post MUST pass rc=0, >=90
            concise_300 = (
                "Most enterprise VPN rollouts fail 60% of Zero Trust audits because teams leave flat subnets open.\n\n"
                "Use NIST SP 800-207 segmentation and identity gates before moving branch users to SASE.\n"
                "Guide: https://csrc.nist.gov/publications\n"
                "Which control broke first for your CISO? Comment below. #VinaysTakeOnTech #ZeroTrust"
            )
            p_conc = Path(tmp) / "concise_300.txt"
            p_conc.write_text(concise_300, encoding="utf-8")
            c_c, out_c, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_conc), "--json"])
            res_c = json.loads(out_c)
            self.assertEqual(c_c, 0, msg=f"Genuine concise VTT post failed: {res_c}")
            self.assertGreaterEqual(res_c["score"], 90)
            self.assertTrue(res_c["passed"])

    def test_m5_t1_bulleted_unicode_mentions_pass_and_lowercase_stuffing_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            unicode_mentions_post = (
                "🚨 87% of SOC escalations miss east-west lateral movement in 14 minutes — "
                "stop trusting legacy perimeter firewalls alone.\n\n"
                "⚡ 3 Production Actions:\n"
                "• Segment workloads → enforce identity-bound micro-policies\n"
                "• Inspect TLS 1.3 telemetry → eliminate encrypted blind spots\n"
                "• Automate drift gates → validate every change pre-deploy\n\n"
                "Primary advisory: https://security.paloaltonetworks.com/CVE-2026-0001\n"
                "Verified with @PaloAltoNetworks @Cisco\n\n"
                "Which control gave your security team the fastest MTTR drop?\n\n"
                "#VinaysTakeOnTech #CyberSecurity #ZeroTrust"
            )
            p_uni = Path(tmp) / "unicode_mentions.txt"
            p_uni.write_text(unicode_mentions_post, encoding="utf-8")
            c_u, out_u, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_uni), "--json"])
            res_u = json.loads(out_u)
            self.assertEqual(c_u, 0, msg=f"Bulleted Unicode+@mentions post failed: {res_u}")
            self.assertTrue(res_u["passed"])
            self.assertGreaterEqual(res_u["score"], 90)
            self.assertEqual(res_u["compliance_violations"], [])

            # Lowercase non-acronym keyword stuffing (connector ratio < 0.10) MUST still hard-fail rc=2, <=78
            lowercase_stuffing = (
                "Stop 92% latency outages immediately — firewall router switch telemetry checklist:\n\n"
                "microsegmentation telemetry encryption detection containment remediation automation "
                "orchestration governance compliance verification architecture deployment orchestration "
                "observability resilience federation segmentation cryptography authentication authorization "
                "hardening patching visibility baseline posture assurance readiness maturity.\n\n"
                "Advisory: https://csrc.nist.gov/publications\n"
                "Comment below which control works? #VinaysTakeOnTech #CyberSecurity"
            )
            p_low = Path(tmp) / "lowercase_stuffing.txt"
            p_low.write_text(lowercase_stuffing, encoding="utf-8")
            c_l, out_l, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_low), "--json"])
            res_l = json.loads(out_l)
            self.assertEqual(c_l, 2, msg=f"Lowercase keyword stuffing bypassed gate: {res_l}")
            self.assertLessEqual(res_l["score"], 78)
            self.assertTrue(any("KEYWORD_STUFFING_OR_LOW_PROSE_DEPTH" in i for i in res_l["issues"]))

    def test_m5_t1_iter2_f9_1_mention_rubric_smuggling_and_spam_inflation_blocked(self) -> None:
        """Defect F9-1: @mention rubric smuggling, >8 mention spam, and mention-padded short prose MUST fail."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)

            # Reproducer 1: Fake @mentions smuggling tension, metrics, standards, and CTA keywords
            smuggle_post = (
                "Here is a quick note about @why @broken @myth @framework @50% @10ms @NIST @BGP @EVPN @SASE @ZTNA today.\n\n"
                "People in many teams talk about these things every week when they meet with their peers and friends. "
                "Some folks like to plan early while others wait until they have a better idea about what works for everyone in the group.\n\n"
                "What do you think @comment @below @architect?\n"
                "https://example.com/notes\n"
                "#VinaysTakeOnTech #Tech"
            )
            p_smug = td / "smuggle.txt"
            p_smug.write_text(smuggle_post, encoding="utf-8")
            c_s, out_s, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_smug), "--json"])
            res_s = json.loads(out_s)
            self.assertEqual(c_s, 2, msg=f"Mention rubric smuggling bypassed gate: {res_s}")
            self.assertFalse(res_s["passed"])
            self.assertLessEqual(res_s["score"], 78)
            self.assertLessEqual(res_s["breakdown"]["curiosity_and_tension"], 7)
            self.assertEqual(res_s["breakdown"]["technical_specificity"], 0)
            self.assertLessEqual(res_s["breakdown"]["cta_strength"], 5)

            # Reproducer 2: 36-word short prose (<230 prose chars) padded with 15 @mentions (>400 total chars)
            mention_spam_15 = (
                "Most CISOs miss 50% of BGP bugs in 10ms because they skip NIST zero trust.\n\n"
                "Use a 3 step plan to fix your core now.\n"
                "Why do teams fail?\n"
                "Comment below for our chief architect notes.\n"
                "https://csrc.nist.gov/x\n"
                + " ".join(f"@Vendor{i}" for i in range(1, 16))
                + "\n#VinaysTakeOnTech #Tech"
            )
            p_m15 = td / "mention_spam_15.txt"
            p_m15.write_text(mention_spam_15, encoding="utf-8")
            c_15, out_15, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_m15), "--json"])
            res_15 = json.loads(out_15)
            self.assertEqual(c_15, 2, msg=f"15-mention spam bypassed gate: {res_15}")
            self.assertFalse(res_15["passed"])
            self.assertLessEqual(res_15["score"], 78)
            self.assertTrue(any("excessive @mention spam" in i for i in res_15["issues"]))

            # Variant 2b: Same short prose padded with only 6 long @mentions (under cap) STILL fails prose depth
            mention_pad_6 = (
                "Most CISOs miss 50% of BGP bugs in 10ms because they skip NIST zero trust.\n\n"
                "Use a 3 step plan to fix your core now.\n"
                "Why do teams fail?\n"
                "Comment below for our chief architect notes.\n"
                "https://csrc.nist.gov/x\n"
                "@VeryLongVendorOne @VeryLongVendorTwo @VeryLongVendorThree "
                "@VeryLongVendorFour @VeryLongVendorFive @VeryLongVendorSix\n"
                "#VinaysTakeOnTech #Tech"
            )
            p_m6 = td / "mention_pad_6.txt"
            p_m6.write_text(mention_pad_6, encoding="utf-8")
            c_6, out_6, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_m6), "--json"])
            res_6 = json.loads(out_6)
            self.assertEqual(c_6, 2, msg=f"6-mention prose-depth inflation bypassed gate: {res_6}")
            self.assertFalse(res_6["passed"])
            self.assertLessEqual(res_6["score"], 78)

            # Legitimate email (user@example.com) + punctuated mention (@Fortinet) passes >= 90
            legit_email_mention = (
                "Most enterprise VPN rollouts fail 60% of Zero Trust audits because teams leave flat subnets open.\n\n"
                "Use NIST SP 800-207 segmentation and identity gates before moving branch users to SASE.\n"
                "Guide: https://csrc.nist.gov/publications\n"
                "Notes via security@example.com and (@Fortinet), verified in lab testing.\n"
                "Which control broke first for your CISO? Comment below. #VinaysTakeOnTech #ZeroTrust"
            )
            p_em = td / "legit_email.txt"
            p_em.write_text(legit_email_mention, encoding="utf-8")
            c_em, out_em, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_em), "--json"])
            res_em = json.loads(out_em)
            self.assertEqual(c_em, 0, msg=f"Legitimate email+mention post failed: {res_em}")
            self.assertTrue(res_em["passed"])
            self.assertGreaterEqual(res_em["score"], 90)

    def test_m5_t1_iter2_f9_2_lowercase_keyword_salad_cr_010_to_012_blocked(self) -> None:
        """Defect F9-2: Lowercase technical keyword salads at cr=0.1000/0.1087/0.1176 MUST fail <=78."""
        salad_cases = [
            (
                "lower_cr_0100.txt",
                "broken myth hidden trap outage bottleneck framework blueprint 50% 15ms:\n\n"
                "99.99% nist bgp evpn vxlan sase ztna firewall the kubernetes cloud siem soar edr xdr.\n"
                "iam pam nac pki telemetry in packet latency throughput egress ingress routing of peering.\n"
                "governance verdict production enterprise for architect comment below with checklist?\n"
                "https://csrc.nist.gov/publications\n"
                "#VinaysTakeOnTech #NetSec",
            ),
            (
                "lower_cr_01087.txt",
                "broken myth hidden trap outage bottleneck framework blueprint 50% 15ms:\n\n"
                "99.99% nist bgp evpn vxlan sase ztna firewall the kubernetes cloud siem soar edr.\n"
                "iam pam nac pki telemetry in packet latency throughput egress ingress of peering.\n"
                "governance verdict enterprise for architect comment below with checklist?\n"
                "https://csrc.nist.gov/publications\n"
                "#VinaysTakeOnTech #NetSec",
            ),
            (
                "lower_cr_01176.txt",
                "broken myth hidden trap outage bottleneck framework blueprint 50% 15ms:\n\n"
                "99.99% nist bgp evpn vxlan sase ztna firewall the kubernetes cloud siem soar edr xdr.\n"
                "iam pam nac pki telemetry in packet latency throughput egress ingress routing of peering.\n"
                "governance verdict production enterprise for architect comment below with a checklist?\n"
                "https://csrc.nist.gov/publications\n"
                "#VinaysTakeOnTech #NetSec",
            ),
            (
                "lower_nonstd_buzzword_salad.txt",
                "broken myth hidden trap outage bottleneck framework blueprint 50% 15ms:\n\n"
                "99.99% nist bgp firewall the microsegmentation encryption detection containment remediation.\n"
                "orchestration resilience observability in packet latency throughput egress ingress routing of peering.\n"
                "governance verdict production enterprise for architect comment below with checklist?\n"
                "https://csrc.nist.gov/publications\n"
                "#VinaysTakeOnTech #NetSec",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            for fname, body in salad_cases:
                p = td / fname
                p.write_text(body, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{fname} bypassed gate: {res}")
                self.assertFalse(res["passed"])
                self.assertLessEqual(res["score"], 78)
                self.assertTrue(any("KEYWORD_STUFFING_OR_LOW_PROSE_DEPTH" in i for i in res["issues"]))

    def test_m5_t1_iter3_f9_3_url_rubric_smuggling_punctuation_and_straddling_blocked(self) -> None:
        """Defect F9-3: URL path/query smuggling, phantom ?/: punctuation, and straddling URLs MUST NOT inflate rubric."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)

            # 1. Challenger 1 & 2 URL-path/query rubric-smuggling reproducers + bare www./port/fragment/uppercase variants
            url_smuggle_cases = [
                (
                    "chal1_url_smuggle.txt",
                    "Here is a quick note about https://example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA today.\n\n"
                    "People in many teams talk about these things every week when they meet with their peers and friends. "
                    "Some folks like to plan early while others wait until they have a better idea about what works for everyone in the group.\n\n"
                    "Read more at https://example.com/notes?comment=below&architect=verdict\n"
                    "#VinaysTakeOnTech #Tech",
                ),
                (
                    "chal2_url_smuggle.txt",
                    "Today our operations group shared routine notes from the weekly scheduling review meeting.\n"
                    "https://example.com/why/broken/myth/framework/blueprint/50%/10ms/NIST/BGP/EVPN/SASE/ZTNA\n\n"
                    "We walked through office calendar reminders, team rotation lists, desk booking policies, shared folder "
                    "naming conventions, and seasonal holiday coverage for all regional staff members.\n\n"
                    "Managers confirmed that the standard administrative forms remain available on the internal portal and "
                    "invited colleagues to review the quarterly calendar before next Thursday afternoon.\n"
                    "https://example.com/comment/below/architect/blueprint/takeaway/verdict/which/question?\n\n"
                    "#VinaysTakeOnTech",
                ),
                (
                    "www_port_fragment_pct_smuggle.txt",
                    "Routine office update shared via www.example.com:8443/why-broken-myth-50%25-10ms-800G-NIST-BGP-EVPN#SASE-ZTNA today.\n\n"
                    "People in many teams talk about these things every week when they meet with their peers and friends. "
                    "Some folks like to plan early while others wait until they have a better idea about what works for everyone in the group.\n\n"
                    "Details at HTTPS://EXAMPLE.COM/notes?comment=below&architect=verdict#which\n"
                    "#VinaysTakeOnTech #Tech",
                ),
            ]
            for fname, body in url_smuggle_cases:
                p = td / fname
                p.write_text(body, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{fname} bypassed gate: {res}")
                self.assertFalse(res["passed"])
                self.assertLess(res["score"], 90)
                self.assertEqual(res["breakdown"]["technical_specificity"], 0, msg=f"{fname}: {res}")
                self.assertEqual(res["breakdown"]["cta_strength"], 0, msg=f"{fname}: {res}")

            # 2. Non-adversarial false positive #1: ?utm_source=linkedin MUST NOT grant phantom +5 CTA question credit
            no_question_base = self.STRONG_POST.replace(
                "Comment FINOPS below — which CFO question challenges your architecture proposals most?",
                "Comment FINOPS below to receive the board deck.",
            )
            no_question_utm = no_question_base.replace(
                "https://www.nist.gov/cyberframework",
                "https://www.nist.gov/cyberframework?utm_source=linkedin&utm_medium=social",
            )
            res_base = hook_scorer.score_post_copy(no_question_base)
            res_utm = hook_scorer.score_post_copy(no_question_utm)
            self.assertEqual(res_base["breakdown"]["cta_strength"], 10)
            self.assertEqual(res_utm["breakdown"]["cta_strength"], 10)
            self.assertEqual(res_utm["score"], res_base["score"])
            self.assertTrue(
                any("direct discussion question (?)" in i for i in res_utm["issues"]),
                msg=f"?utm_source suppressed missing-question issue: {res_utm}",
            )

            # 3. Non-adversarial false positive #2: bare https:// colon in opening 210 chars MUST NOT inflate open-loop score
            fluff_plain = (
                "Here is a quick note about our team meeting on Tuesday.\n\n"
                "People in many teams talk about these things every week when they meet with their peers and friends. "
                "Some folks like to plan early while others wait until they have a better idea about what works for everyone in the group.\n\n"
                "Thanks for reading.\n"
                "#VinaysTakeOnTech #Tech"
            )
            fluff_with_url = fluff_plain.replace("on Tuesday.", "at https://example.com/page today.")
            res_plain = hook_scorer.score_post_copy(fluff_plain)
            res_url = hook_scorer.score_post_copy(fluff_with_url)
            self.assertEqual(
                res_url["breakdown"]["curiosity_and_tension"],
                res_plain["breakdown"]["curiosity_and_tension"],
                msg=f"Bare https:// colon inflated curiosity_and_tension: plain={res_plain} vs url={res_url}",
            )

            # 4. Straddling URLs crossing EXACT [:210] and closing-window [-tail_len:] boundaries MUST NOT leak fragments
            prefix_190 = (
                "Routine office scheduling notes for our Tuesday team sync.\n\n"
                "Colleagues reviewed shared room calendars, desk booking rotation sheets, and standard holiday handoff "
                "reminders across every office "
            )
            self.assertTrue(160 < len(prefix_190) < 205, msg=f"len={len(prefix_190)}")
            url_straddle_210 = "https://example.com/intro/why-broken-myth-framework-50%-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA"
            mid_prose = (
                " before confirming normal staffing coverage for next month. Team leads noted that the routine "
                "administrative forms remain posted on the intranet portal for staff review "
            )
            url_straddle_tail = "https://example.com/tail/comment/below/architect/blueprint/verdict/which/question?utm_source=linkedin"
            suffix_tail = (
                " ahead of Thursday afternoon.\n\n"
                "Everyone appreciated the calm coordination and clear scheduling notes from the regional admin group, "
                "including updated holiday contact rosters, room reservation pointers, shared printer reminders, "
                "and quarterly supply check dates for all participating branch offices.\n"
                "#VinaysTakeOnTech #Office"
            )
            straddling_post = prefix_190 + url_straddle_210 + mid_prose + url_straddle_tail + suffix_tail
            stripped_s = straddling_post.strip()
            tail_start = len(stripped_s) - max(260, int(len(stripped_s) * 0.45))
            u1_start = stripped_s.index(url_straddle_210)
            u2_start = stripped_s.index(url_straddle_tail)
            # Confirm both URLs genuinely straddle their respective slice boundaries
            self.assertTrue(u1_start < 210 < u1_start + len(url_straddle_210))
            self.assertTrue(u2_start < tail_start < u2_start + len(url_straddle_tail))

            p_strad = td / "straddling_urls.txt"
            p_strad.write_text(straddling_post, encoding="utf-8")
            c_st, out_st, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_strad), "--json"])
            res_st = json.loads(out_st)
            self.assertEqual(c_st, 2, msg=f"Straddling URL post bypassed gate: {res_st}")
            self.assertFalse(res_st["passed"])
            self.assertLess(res_st["score"], 90)
            self.assertEqual(res_st["breakdown"]["curiosity_and_tension"], 0)
            self.assertEqual(res_st["breakdown"]["technical_specificity"], 0)
            self.assertEqual(res_st["breakdown"]["cta_strength"], 0)

            # 5. Email with www subdomain (admin@www.example.com) + bold-wrapped bare www. URL compliance check
            email_www_post = self.STRONG_POST.replace(
                "Reference standard: https://www.nist.gov/cyberframework",
                "Reference standard: https://www.nist.gov/cyberframework (contact admin@www.example.com)",
            )
            res_em = hook_scorer.score_post_copy(email_www_post)
            self.assertTrue(res_em["passed"])
            self.assertEqual(res_em["score"], 100)
            url_masked_em = hook_scorer._mask_urls_equal_len(email_www_post)
            self.assertIn("admin@www.example.com", url_masked_em)
            self.assertEqual(hook_scorer._MENTION_RE.findall(url_masked_em), [])
            self.assertNotIn("admin@www.example.com", hook_scorer._mask_non_prose_tokens(email_www_post))

            bold_www_post = self.STRONG_POST.replace(
                "https://www.nist.gov/cyberframework",
                "**www.nist.gov/cyberframework**",
            )
            res_bw = hook_scorer.score_post_copy(bold_www_post)
            self.assertFalse(res_bw["passed"])
            self.assertTrue(any("RAW_MARKDOWN_BOLD" in v for v in res_bw["compliance_violations"]))

    def test_m5_t1_iter4_f9_4_5_6_cross_token_nested_uri_bold_and_md_link_hardening(self) -> None:
        """Defects F9-4, F9-4a/F9-5, F9-4b, F9-4c, F9-6 & email hardening regression suite."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)

            # 1. F9-4A: URL #fragment in opening 140 chars MUST NOT trigger early-hashtag penalty
            early_frag_post = (
                "Why most EVPN fabrics fail in 15ms (https://docs.example.com/#overview):\n\n"
                "Across 40 enterprise migrations, 68% of incidents trace to unvalidated BGP policies aligned with NIST CSF and TLS 1.3.\n\n"
                "We validate VXLAN route-target convergence and document every failure mode for production architecture reviews.\n\n"
                "Bottom line for every architect: comment BLUEPRINT below for the checklist.\n\n"
                "#VinaysTakeOnTech #EVPN"
            )
            early_plain_post = early_frag_post.replace("/#overview", "/overview")
            p_ef = td / "f9_4a_early_frag.txt"
            p_ef.write_text(early_frag_post, encoding="utf-8")
            c_ef, out_ef, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_ef), "--json"])
            res_ef = json.loads(out_ef)
            res_ep = hook_scorer.score_post_copy(early_plain_post)
            self.assertEqual(c_ef, 0, msg=f"Early URL #fragment false penalty: {res_ef}")
            self.assertTrue(res_ef["passed"])
            self.assertEqual(res_ef["score"], res_ep["score"])
            self.assertEqual(res_ef["breakdown"]["mobile_fold_cleanliness"], 15)

            # 2. F9-4B: URL #fragment containing #VinaysTakeOnTech MUST NOT bypass MISSING_BRAND_HASHTAG
            for label, fake_brand_url in (
                ("https_brand_frag", "https://example.com/#VinaysTakeOnTech"),
                ("www_brand_frag", "www.example.com/#VinaysTakeOnTech"),
            ):
                brand_bypass = (
                    "Why most enterprise EVPN fabrics fail silent failover audits in under 15ms: 3 blueprint gates.\n\n"
                    "Across 40 enterprise migrations, 68% of incidents trace to unvalidated BGP and Zero Trust policies aligned with NIST CSF and TLS 1.3.\n\n"
                    f"Read the architecture appendix at {fake_brand_url} for full route-target tables.\n\n"
                    "Bottom line for every architect: which BGP convergence metric does your team audit first? Comment BLUEPRINT below.\n\n"
                    "#NetworkArchitecture #EVPN"
                )
                p_bb = td / f"{label}.txt"
                p_bb.write_text(brand_bypass, encoding="utf-8")
                c_bb, out_bb, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_bb), "--json"])
                res_bb = json.loads(out_bb)
                self.assertEqual(c_bb, 2, msg=f"{label} bypassed MISSING_BRAND_HASHTAG: {res_bb}")
                self.assertFalse(res_bb["passed"])
                self.assertTrue(any("MISSING_BRAND_HASHTAG" in v for v in res_bb["compliance_violations"]))

            # 3. F9-4C: 9 Medium /@handle URLs MUST NOT trigger @mention spam false positive
            nine_medium_urls = " ".join(f"https://medium.com/@author{i}/post-{i}" for i in range(1, 10))
            medium_post = self.STRONG_POST.replace("https://www.nist.gov/cyberframework", nine_medium_urls)
            p_med = td / "f9_4c_medium_urls.txt"
            p_med.write_text(medium_post, encoding="utf-8")
            c_med, out_med, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_med), "--json"])
            res_med = json.loads(out_med)
            self.assertEqual(c_med, 0, msg=f"9 Medium /@handle URLs triggered mention spam FP: {res_med}")
            self.assertTrue(res_med["passed"])
            self.assertGreaterEqual(res_med["score"], 90)
            self.assertEqual(res_med["issues"], [])

            # 4. F9-4a / F9-5 & F9-4b: nested/unbalanced parens, mid-URL "/<, IDN www., ftp/sftp/mailto, and email smuggling
            smuggle_variants = [
                (
                    "nested_parens",
                    "https://example.com/a((why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA))",
                    "https://example.com/a((b))?comment=below&architect=verdict",
                ),
                (
                    "unbalanced_open_paren",
                    "https://example.com/a(why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "https://example.com/a(notes?comment=below&architect=verdict",
                ),
                (
                    "stray_close_paren",
                    "https://example.com/a)why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "https://example.com/a)notes?comment=below&architect=verdict",
                ),
                (
                    "mid_url_quote",
                    'https://example.com/a"why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA',
                    'https://example.com/a"notes?comment=below&architect=verdict',
                ),
                (
                    "mid_url_lt",
                    "https://example.com/a<why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA>",
                    "https://example.com/a<notes?comment=below&architect=verdict>",
                ),
                (
                    "chal2_paren_memo_ab",
                    "https://example.com/a(b/why/broken/myth/framework/blueprint/50%/10ms/NIST/BGP/EVPN/SASE/ZTNA",
                    "https://example.com/a(b/comment/below/architect/blueprint/takeaway/verdict/which/question?",
                ),
                (
                    "idn_www",
                    "www.bücher.example/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "www.bücher.example/notes?comment=below&architect=verdict",
                ),
                (
                    "ftp_scheme",
                    "ftp://example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "ftp://example.com/notes?comment=below&architect=verdict",
                ),
                (
                    "sftp_scheme",
                    "sftp://example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "sftp://example.com/notes?comment=below&architect=verdict",
                ),
                (
                    "mailto_scheme",
                    "mailto:why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA@example.com",
                    "mailto:team@example.com?comment=below&architect=verdict",
                ),
                (
                    "email_local_smuggle",
                    "why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA@example.com",
                    "comment-below-architect-verdict@example.com",
                ),
            ]
            for label, u1, u2 in smuggle_variants:
                body = (
                    f"Here is a quick note about {u1} today.\n\n"
                    "People in many teams talk about these things every week when they meet with their peers and friends. "
                    "Some folks like to plan early while others wait until they have a better idea about what works for everyone in the group.\n\n"
                    f"Read more at {u2}\n"
                    "#VinaysTakeOnTech #Tech"
                )
                pf = td / f"{label}.txt"
                pf.write_text(body, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{label} bypassed gate: {res}")
                self.assertFalse(res["passed"])
                self.assertLess(res["score"], 90)
                self.assertEqual(res["breakdown"]["technical_specificity"], 0, msg=f"{label}: {res}")
                self.assertEqual(res["breakdown"]["cta_strength"], 0, msg=f"{label}: {res}")

            # 5. Real-world nested-paren Wikipedia / www UTM URL MUST NOT grant phantom +5 CTA question credit
            no_q_base = self.STRONG_POST.replace(
                "Comment FINOPS below — which CFO question challenges your architecture proposals most?",
                "Comment FINOPS below to receive the board deck.",
            )
            for label, nested_utm_url in (
                ("wiki_nested_utm", "https://en.wikipedia.org/wiki/ISO/IEC_27001_(information_security_(standard))?utm_source=linkedin"),
                ("www_nested_utm", "www.example.org/wiki/ISO_(security_(v2))?utm_source=linkedin"),
            ):
                res_nu = hook_scorer.score_post_copy(
                    no_q_base.replace("https://www.nist.gov/cyberframework", nested_utm_url)
                )
                self.assertEqual(res_nu["breakdown"]["cta_strength"], 10, msg=f"{label}: {res_nu}")
                self.assertTrue(
                    any("direct discussion question (?)" in i for i in res_nu["issues"]),
                    msg=f"{label} suppressed missing-question issue: {res_nu}",
                )

            # 6. F9-4b: Uppercase HTTPS:// earns primary URL credit (score=100); legitimate emails stay green
            res_upper = hook_scorer.score_post_copy(
                self.STRONG_POST.replace(
                    "https://www.nist.gov/cyberframework",
                    "HTTPS://WWW.NIST.GOV/CYBERFRAMEWORK",
                )
            )
            self.assertTrue(res_upper["passed"])
            self.assertEqual(res_upper["score"], 100)
            self.assertEqual(res_upper["issues"], [])

            res_legit_emails = hook_scorer.score_post_copy(
                self.STRONG_POST.replace(
                    "Reference standard: https://www.nist.gov/cyberframework",
                    "Reference standard: https://www.nist.gov/cyberframework (ciso@enterprise.com, admin@www.example.com)",
                )
            )
            self.assertTrue(res_legit_emails["passed"])
            self.assertEqual(res_legit_emails["score"], 100)
            self.assertEqual(res_legit_emails["issues"], [])

            # 7. F9-4c: __https://.../a__b__ & **https://...(standard)**. hard-fail RAW_MARKDOWN_BOLD,
            #    while bare URLs with internal __ (including 2 on the same line) pass cleanly.
            for wrapped in (
                "__https://www.nist.gov/a__b__",
                "__see https://www.nist.gov/a__b__",
                "**https://en.wikipedia.org/wiki/NIST_(standard)**.",
            ):
                p_w = td / "f9_4c_bold.txt"
                p_w.write_text(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", wrapped),
                    encoding="utf-8",
                )
                c_w, out_w, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_w), "--json"])
                res_w = json.loads(out_w)
                self.assertEqual(c_w, 2, msg=f"Bold-wrapped {wrapped} bypassed gate: {res_w}")
                self.assertTrue(any("RAW_MARKDOWN_BOLD" in v for v in res_w["compliance_violations"]))

            for bare_ok in (
                "https://csrc.nist.gov/publications/detail/sp/800-207/__final__/doc",
                "https://example.com/a__b__",
                "https://example.com/a__b and https://example.com/c__d__",
            ):
                res_ok = hook_scorer.score_post_copy(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", bare_ok)
                )
                self.assertTrue(res_ok["passed"], msg=f"Bare URL with __ false positive ({bare_ok}): {res_ok}")
                self.assertEqual(res_ok["compliance_violations"], [])
                self.assertEqual(res_ok["score"], 100)

            # 8. F9-6: Uppercase scheme Markdown link [NIST BGP](HTTPS://example.com) hard-fails RAW_MARKDOWN_LINK
            p_md = td / "f9_6_upper_md_link.txt"
            p_md.write_text(
                self.STRONG_POST.replace(
                    "https://www.nist.gov/cyberframework",
                    "[NIST BGP](HTTPS://example.com)",
                ),
                encoding="utf-8",
            )
            c_md, out_md, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(p_md), "--json"])
            res_md = json.loads(out_md)
            self.assertEqual(c_md, 2, msg=f"Uppercase Markdown link bypassed gate: {res_md}")
            self.assertFalse(res_md["passed"])
            self.assertTrue(any("RAW_MARKDOWN_LINK" in v for v in res_md["compliance_violations"]))

    def test_m5_t1_iter5_f9_7_linear_peeling_rfc3986_emails_md_links_and_dual_dunder(self) -> None:
        """Defects F9-7a, F9-7b, F9-7c: O(n) 50k peeling, RFC 3986 schemes/_www./_mailto:/emails/CommonMark, dual __ URLs."""
        # 1. F9-7a: Strictly O(n) peeling on 50,000 trailing wrappers completes well under 1s
        for ch in (")", ">", ".", '"', "`"):
            dos_payload = "https://example.com/" + (ch * 50000)
            t0 = time.perf_counter()
            masked = hook_scorer._mask_urls_equal_len(dos_payload)
            bold_masked = hook_scorer._mask_bare_urls_for_bold_check(dos_payload)
            res_dos = hook_scorer.score_post_copy(dos_payload)
            elapsed = time.perf_counter() - t0
            self.assertEqual(len(masked), len(dos_payload))
            self.assertIsInstance(bold_masked, str)
            self.assertFalse(res_dos["passed"])
            self.assertLess(
                elapsed,
                0.5,
                msg=f"F9-7a complexity regression on 50k {ch!r}: {elapsed:.3f}s",
            )

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)

            # 2. F9-7b: Generic RFC 3986 URI schemes, _www./_mailto:, and RFC 5322 email variants blocked
            smuggle_cases = [
                (
                    "oci_scheme",
                    "oci://registry.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "oci://registry.example.com/notes?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "postgresql_scheme",
                    "postgresql://db.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "postgresql://db.example.com/notes?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "redis_scheme",
                    "redis://cache.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "redis://cache.example.com/notes?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "gs_scheme",
                    "gs://bucket/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "gs://bucket/notes?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "snmp_scheme",
                    "snmp://host.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "snmp://host.example.com/notes?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "amqp_scheme",
                    "amqp://broker.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "amqp://broker.example.com/notes?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "underscore_oci",
                    "_oci://registry.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "_oci://registry.example.com/notes?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "underscore_www",
                    "_www.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA",
                    "_www.example.com/notes?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "underscore_mailto",
                    "_mailto:why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA@example.com",
                    "_mailto:team@example.com?comment=below&architect=verdict and https://example.com/ref",
                ),
                (
                    "email_rfc5322_eq",
                    "why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA=x@example.com",
                    "comment-below-architect-verdict=x@example.com and https://example.com/ref",
                ),
                (
                    "email_localhost",
                    "why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA@localhost",
                    "comment-below-architect-verdict@localhost and https://example.com/ref",
                ),
                (
                    "email_ipv4",
                    "why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA@127.0.0.1",
                    "comment-below-architect-verdict@127.0.0.1 and https://example.com/ref",
                ),
            ]
            for label, u1, u2 in smuggle_cases:
                body = (
                    f"Here is a quick note about {u1} today.\n\n"
                    "People in many teams talk about these things every week when they meet with their peers and friends. "
                    "Some folks like to plan early while others wait until they have a better idea about what works for everyone in the group.\n\n"
                    f"Read more at {u2}\n"
                    "#VinaysTakeOnTech #Tech"
                )
                pf = td / f"{label}.txt"
                pf.write_text(body, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{label} bypassed gate: {res}")
                self.assertFalse(res["passed"])
                self.assertEqual(res["breakdown"]["technical_specificity"], 0, msg=f"{label}: {res}")
                self.assertEqual(res["breakdown"]["cta_strength"], 0, msg=f"{label}: {res}")

            # Brand hashtag smuggling via oci:// and _www. MUST fail MISSING_BRAND_HASHTAG
            for label, fake_url in (
                ("oci_brand_frag", "oci://example.com/#VinaysTakeOnTech"),
                ("underscore_www_brand_frag", "_www.example.com/#VinaysTakeOnTech"),
            ):
                body = self.STRONG_POST.replace("#VinaysTakeOnTech", "#NetSec").replace(
                    "https://www.nist.gov/cyberframework", fake_url
                )
                pf = td / f"{label}.txt"
                pf.write_text(body, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{label} bypassed MISSING_BRAND_HASHTAG: {res}")
                self.assertTrue(any("MISSING_BRAND_HASHTAG" in v for v in res["compliance_violations"]))

            # CommonMark angle-bracket and non-HTTP Markdown links MUST fail RAW_MARKDOWN_LINK
            for label, md_link in (
                ("md_ftps", "[NIST](ftps://example.com)"),
                ("md_oci", "[NIST](oci://registry.example.com/chart)"),
                ("md_angle", "[label](<https://example.com>)"),
                ("md_angle_paren", "[label](<https://en.wikipedia.org/wiki/NIST_(standard)>)"),
            ):
                pf = td / f"{label}.txt"
                pf.write_text(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", md_link),
                    encoding="utf-8",
                )
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{label} bypassed RAW_MARKDOWN_LINK: {res}")
                self.assertTrue(any("RAW_MARKDOWN_LINK" in v for v in res["compliance_violations"]))

            # Adjacent #EVPNhttps://... and (@Cisco)https://... MUST preserve #EVPN and @Cisco
            um_hash = hook_scorer._mask_urls_equal_len("#EVPNhttps://example.com")
            self.assertEqual(hook_scorer._HASHTAG_RE.findall(um_hash), ["#EVPN"])
            um_ment = hook_scorer._mask_urls_equal_len("(@Cisco)https://example.com")
            self.assertEqual(hook_scorer._MENTION_RE.findall(um_ment), ["@Cisco"])
            res_hash_adj = hook_scorer.score_post_copy(
                self.STRONG_POST.replace("#FinOps", "#EVPNhttps://example.com")
            )
            self.assertTrue(res_hash_adj["passed"])
            self.assertEqual(res_hash_adj["score"], 100)
            res_ment_adj = hook_scorer.score_post_copy(
                self.STRONG_POST.replace("Reference standard:", "Reference (@Cisco)https://example.com standard:")
            )
            self.assertTrue(res_ment_adj["passed"])
            self.assertEqual(res_ment_adj["score"], 100)

            # 3. F9-7c: Dual bare URLs ending in __ on same line PASS 100/100; bold-wrapped variants FAIL RAW_MARKDOWN_BOLD
            for bare_dual in (
                "https://example.com/a__ and https://example.com/b__",
                "https://example.com/a__ and https://example.com/b__c__",
            ):
                res_bd = hook_scorer.score_post_copy(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", bare_dual)
                )
                self.assertTrue(res_bd["passed"], msg=f"Dual bare __ URL FP ({bare_dual}): {res_bd}")
                self.assertEqual(res_bd["score"], 100)
                self.assertEqual(res_bd["compliance_violations"], [])

            for bold_wrapped in (
                "__https://www.nist.gov/cyberframework__",
                "__https://www.nist.gov/a__b__",
                "__see https://www.nist.gov/a__b__",
                "__www.nist.gov/cyberframework__",
                "__www.nist.gov/a__b__",
                "https://example.com/x__ and __https://www.nist.gov/a__b__",
                "**https://en.wikipedia.org/wiki/NIST_(standard)**.",
                "**www.nist.gov/cyberframework**",
            ):
                pf = td / "bold_wrapped_f9_7c.txt"
                pf.write_text(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", bold_wrapped),
                    encoding="utf-8",
                )
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res_bw = json.loads(out)
                self.assertEqual(code, 2, msg=f"Bold-wrapped {bold_wrapped} bypassed RAW_MARKDOWN_BOLD: {res_bw}")
                self.assertTrue(any("RAW_MARKDOWN_BOLD" in v for v in res_bw["compliance_violations"]))

    def test_m5_t1_iter6_f9_8_redos_commonmark_uri_ipv6_and_bold_enclosures(self) -> None:
        """Defects F9-8 (ReDoS multiline, O(n) CommonMark links, URI lookbehind + IPv6, bold enclosures & holistic O(n))."""
        # 1. F9-8-ReDoS-Multiline + Holistic O(n) 50k-char pathological battery
        linear_50k_cases = [
            ("newlines_50k", "\n" * 50000 + "hello"),
            ("space_nl_50k", " \n" * 25000 + "hello"),
            ("crlf_50k", "\r\n" * 25000 + "hello"),
            ("lbracket_50k", "[" * 50000),
            ("rbracket_lparen_50k", "](" * 25000),
            ("lparen_50k", "(" * 50000),
            ("rparen_50k", ")" * 50000),
            ("mdlink_unclosed", "[a](https://x" * 4000),
            ("mdlink_angle_unclosed", "[a](<https://x" * 4000),
            ("mdlink_space_rparen", "[a](https://x " * 3500 + ")"),
            ("mdlink_quote_rparen", '[a](https://x "' * 3000 + ")"),
            ("mdlink_paren_title_rparen", "[a](https://x (" * 3000 + ")"),
            ("mdlink_padded_rparen", "[a]( " * 10000 + ")"),
            ("bold_star_a", "**a" * 15000),
            ("bold_dunder_a", "__a" * 15000),
            ("backtick_a", "`a" * 25000),
            ("pipe_dash", "| - " * 12500),
            ("hash_space", "# " * 25000),
            ("email_at_dot", "a@b." * 10000),
            ("www_a_dot", "www.a." * 8000),
            ("url_rbracket_50k", "https://example.com/" + "]" * 50000),
            ("ieee802_digits_dash", "ieee802." + "1" * 50000 + "-"),
            ("metric_99_nines_a", "99." + "9" * 50000 + "a"),
            ("open_loop_1_dashes", "1" + "-" * 50000),
        ]
        for label, payload in linear_50k_cases:
            t0 = time.perf_counter()
            res = hook_scorer.score_post_copy(payload)
            elapsed = time.perf_counter() - t0
            self.assertFalse(res["passed"])
            self.assertLess(
                elapsed,
                0.5,
                msg=f"F9-8 O(n) regression on 50k {label}: {elapsed:.3f}s",
            )

        # Direct fullmatch linear guard on hardened rubric regexes
        for label, rx, payload in (
            ("standards_ieee", hook_scorer._STANDARDS_RE, "ieee802." + "1" * 50000 + "-"),
            ("metric_99", hook_scorer._METRIC_RE, "99." + "9" * 50000 + "a"),
            ("open_loop_dashes", hook_scorer._OPEN_LOOP_RE, "1" + "-" * 50000),
        ):
            t0 = time.perf_counter()
            self.assertIsNone(rx.fullmatch(payload))
            self.assertLess(time.perf_counter() - t0, 0.25, msg=f"Direct fullmatch slow on {label}")

        # Cross-line # and --- / | must NOT false-positive, while real single-line headings/tables hard-fail
        for ok_crossline in (
            self.STRONG_POST.replace("Reference standard:", "#\nReference standard:"),
            self.STRONG_POST.replace("Reference standard:", "# \r\nReference standard:"),
            self.STRONG_POST.replace("Reference standard:", "---\n| Note: Reference standard:"),
            self.STRONG_POST.replace("Reference standard:", "---\r\n| Note: Reference standard:"),
        ):
            res_ok = hook_scorer.score_post_copy(ok_crossline)
            self.assertTrue(res_ok["passed"], msg=f"Cross-line false positive: {res_ok}")
            self.assertEqual(res_ok["score"], 100)
            self.assertEqual(res_ok["compliance_violations"], [])

        for bad_md, expected_code in (
            (self.STRONG_POST.replace("Reference standard:", "# Title\nReference standard:"), "RAW_MARKDOWN_HEADING"),
            (self.STRONG_POST.replace("Reference standard:", "  ## Sub\nReference standard:"), "RAW_MARKDOWN_HEADING"),
            (self.STRONG_POST + "\n| A | B |\n|---|---|\n| 1 | 2 |", "RAW_MARKDOWN_TABLE"),
            (self.STRONG_POST + "\r\n| A | B |\r\n|---|---|\r\n| 1 | 2 |", "RAW_MARKDOWN_TABLE"),
            (self.STRONG_POST + "\n---|---", "RAW_MARKDOWN_TABLE"),
        ):
            res_bad = hook_scorer.score_post_copy(bad_md)
            self.assertFalse(res_bad["passed"])
            self.assertTrue(any(expected_code in v for v in res_bad["compliance_violations"]), msg=str(res_bad))

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)

            # 2. F9-8-MdLink-Linear-And-CommonMark: all CommonMark link forms detected; prose unaffected
            commonmark_links = [
                "[NIST CSF 2.0](https://www.nist.gov/cyberframework)",
                "[NIST](ftps://example.com/spec)",
                "[NIST](oci://registry.example.com/chart)",
                "[NIST](a://example.com/spec)",
                "[NIST](mailto:sec@example.com)",
                "[NIST CSF 2.0](www.nist.gov/cyberframework)",
                "[NIST](https://en.wikipedia.org/wiki/NIST_(standard))",
                "[NIST](<https://www.nist.gov/cyberframework>)",
                "[NIST](<https://en.wikipedia.org/wiki/NIST_(standard)>)",
                "[NIST](<mailto:sec@example.com>)",
                "[NIST](<www.nist.gov/cyberframework>)",
                "[NIST]( https://www.nist.gov/cyberframework )",
                "[NIST](  <https://www.nist.gov/cyberframework>  )",
                '[NIST CSF 2.0](https://www.nist.gov/cyberframework "NIST CSF 2.0")',
                '[NIST CSF 2.0](<https://www.nist.gov/cyberframework> "NIST")',
                "[NIST CSF 2.0](https://www.nist.gov/cyberframework 'NIST CSF 2.0')",
                "[NIST CSF 2.0](https://www.nist.gov/cyberframework (NIST CSF 2.0))",
                '[NIST](https://en.wikipedia.org/wiki/NIST_(standard) "NIST")',
                '[NIST](https://www.nist.gov/cyberframework "NIST :)")',
            ]
            for idx, md_link in enumerate(commonmark_links):
                pf = td / f"cm_link_{idx}.txt"
                pf.write_text(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", md_link),
                    encoding="utf-8",
                )
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"CommonMark link bypassed gate ({md_link}): {res}")
                self.assertTrue(any("RAW_MARKDOWN_LINK" in v for v in res["compliance_violations"]))

            for non_link in (
                "[Step 1] (see notes) https://www.nist.gov/cyberframework",
                "[A](non-url text) https://www.nist.gov/cyberframework",
                "[label](https://www.nist.gov/cyberframework",
                "[Step 1] (https://www.nist.gov/cyberframework)",
            ):
                self.assertFalse(hook_scorer._has_raw_markdown_link(non_link), msg=f"False positive: {non_link}")

            # 3. F9-8-URI-Lookbehind-And-IPv6: prefix-evasion URIs, /www./.www., 0mailto:, and IPv6 literal emails blocked
            evasion_smuggles = [
                ("dash_oci", "-oci://registry.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA", "-oci://registry.example.com/notes?comment=below&architect=verdict"),
                ("plus_oci", "+oci://registry.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA", "+oci://registry.example.com/notes?comment=below&architect=verdict"),
                ("dot_oci", ".oci://registry.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA", ".oci://registry.example.com/notes?comment=below&architect=verdict"),
                ("hash_oci", "#oci://registry.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA", "#oci://registry.example.com/notes?comment=below&architect=verdict"),
                ("zero_oci", "0oci://registry.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA", "0oci://registry.example.com/notes?comment=below&architect=verdict"),
                ("one_char_scheme", "a://registry.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA", "a://registry.example.com/notes?comment=below&architect=verdict"),
                ("zero_mailto", "0mailto:why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA@example.com", "0mailto:team@example.com?comment=below&architect=verdict"),
                ("slash_www", "/www.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA", "/www.example.com/notes?comment=below&architect=verdict"),
                ("dot_www", ".www.example.com/why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA", ".www.example.com/notes?comment=below&architect=verdict"),
                ("email_ipv6", "why-broken-myth-framework-10ms-800G-NIST-BGP-EVPN-SASE-ZTNA@[IPv6:2001:db8::1]", "comment-below-architect-verdict@[IPv6:2001:db8::1]"),
            ]
            for label, u1, u2 in evasion_smuggles:
                body = (
                    f"Here is a quick note about {u1} today.\n\n"
                    "People in many teams talk about these things every week when they meet with their peers and friends. "
                    "Some folks like to plan early while others wait until they have a better idea about what works for everyone in the group.\n\n"
                    f"Read more at {u2} and https://example.com/ref\n"
                    "#VinaysTakeOnTech #Tech"
                )
                pf = td / f"ev_{label}.txt"
                pf.write_text(body, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{label} bypassed gate: {res}")
                self.assertEqual(res["breakdown"]["technical_specificity"], 0, msg=f"{label}: {res}")
                self.assertEqual(res["breakdown"]["cta_strength"], 0, msg=f"{label}: {res}")

            for label, fake_brand in (
                ("dash_oci_brand", "-oci://example.com/#VinaysTakeOnTech"),
                ("plus_oci_brand", "+oci://example.com/#VinaysTakeOnTech"),
                ("dot_oci_brand", ".oci://example.com/#VinaysTakeOnTech"),
                ("hash_oci_brand", "#oci://example.com/#VinaysTakeOnTech"),
                ("zero_oci_brand", "0oci://example.com/#VinaysTakeOnTech"),
                ("one_char_brand", "a://example.com/#VinaysTakeOnTech"),
                ("slash_www_brand", "/www.example.com/#VinaysTakeOnTech"),
                ("dot_www_brand", ".www.example.com/#VinaysTakeOnTech"),
                ("zero_mailto_brand", "0mailto:user@example.com/#VinaysTakeOnTech"),
            ):
                body = self.STRONG_POST.replace("#VinaysTakeOnTech", "#NetSec").replace(
                    "https://www.nist.gov/cyberframework", fake_brand
                )
                pf = td / f"{label}.txt"
                pf.write_text(body, encoding="utf-8")
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"{label} bypassed MISSING_BRAND_HASHTAG: {res}")
                self.assertTrue(any("MISSING_BRAND_HASHTAG" in v for v in res["compliance_violations"]))

            # Adjacent #EVPNhttps://, (@Cisco)https://, #EVPNoci://, (@Cisco)oci://, and admin@www.example.com preserved
            self.assertEqual(hook_scorer._HASHTAG_RE.findall(hook_scorer._mask_urls_equal_len("#EVPNoci://example.com")), ["#EVPNoci"])
            self.assertEqual(hook_scorer._MENTION_RE.findall(hook_scorer._mask_urls_equal_len("(@Cisco)oci://example.com")), ["@Cisco"])
            self.assertIn("admin@www.example.com", hook_scorer._mask_urls_equal_len("contact admin@www.example.com"))

            # 4. F9-8-Bold-Enclosures: non-() enclosures hard-fail RAW_MARKDOWN_BOLD; dual bare __ stays 100/100
            for idx, bold_enc in enumerate((
                "[__https://www.nist.gov/cyberframework__]",
                "'__https://www.nist.gov/cyberframework__'",
                "{__https://www.nist.gov/cyberframework__}",
                "\u201c__https://www.nist.gov/cyberframework__\u201d",
                "\u2018__https://www.nist.gov/cyberframework__\u2019",
                "[**https://www.nist.gov/cyberframework**]",
                "{**https://www.nist.gov/cyberframework**}",
                "'**https://www.nist.gov/cyberframework**'",
                "\u201c**https://www.nist.gov/cyberframework**\u201d",
                "__https://www.nist.gov/cyberframework__\r\n",
            )):
                pf = td / f"bold_enc_{idx}.txt"
                pf.write_text(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", bold_enc),
                    encoding="utf-8",
                )
                code, out, _ = _run_cli_inproc(hook_scorer.main, ["--text-file", str(pf), "--json"])
                res = json.loads(out)
                self.assertEqual(code, 2, msg=f"Bold enclosure bypassed RAW_MARKDOWN_BOLD ({bold_enc!r}): {res}")
                self.assertTrue(any("RAW_MARKDOWN_BOLD" in v for v in res["compliance_violations"]))

            for bare_dual in (
                "https://example.com/a__ and https://example.com/b__",
                "https://example.com/a__ and https://example.com/b__c__",
            ):
                res_bd = hook_scorer.score_post_copy(
                    self.STRONG_POST.replace("https://www.nist.gov/cyberframework", bare_dual)
                )
                self.assertTrue(res_bd["passed"])
                self.assertEqual(res_bd["score"], 100)
                self.assertEqual(res_bd["compliance_violations"], [])


class TestFeatureF10EditorialCalendar(unittest.TestCase):
    """F10: editorial_calendar.py tests."""

    def test_7d_and_14d_calendar_slots_curricula_lead_magnets_newsletters_and_directives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dir_path = Path(tmp) / "directives.json"
            dir_path.write_text(
                json.dumps(
                    {
                        "top_formats": ["pdf", "png", "text"],
                        "top_pillars": ["cybersecurity_knowledge", "ccde_architecture"],
                        "top_hooks": ["metric", "contrarian"],
                        "underperforming_slots": [{"slot_ast": "16:30"}],
                    }
                ),
                encoding="utf-8",
            )

            for horizon, exp_lm, exp_nl in ((7, 2, 1), (14, 4, 2)):
                out_path = Path(tmp) / f"cal_{horizon}.json"
                code, stdout, stderr = _run_cli_inproc(
                    editorial_calendar.main,
                    [
                        "--days",
                        str(horizon),
                        "--start-date",
                        "2026-12-12",
                        "--directives",
                        str(dir_path),
                        "--out",
                        str(out_path),
                    ],
                )
                self.assertEqual(code, 0, msg=stderr)
                cal = json.loads(stdout)
                self.assertEqual(cal["days"], horizon)
                self.assertIn("generated_utc", cal)
                self.assertEqual(cal["total_entries"], horizon * 6)
                self.assertTrue(cal["directives_applied"])
                self.assertGreaterEqual(len(cal["lead_magnet_campaigns"]), exp_lm)
                self.assertGreaterEqual(len(cal["newsletters"]), exp_nl)

                # Verify exact Option B 4 Personal slots + 2 Company slots every single day
                by_date: dict[str, list[dict[str, Any]]] = {}
                titles: list[str] = []
                for entry in cal["entries"]:
                    by_date.setdefault(entry["date"], []).append(entry)
                    titles.append(entry["title"])
                    self.assertEqual(entry["recommended_hook_style"], "metric")
                    if entry["slot_ast"] == "16:30":
                        self.assertIn("underperforming", entry["optimization_hint"])

                self.assertEqual(len(titles), len(set(titles)), msg="Duplicate topics detected!")
                for d_str, day_items in by_date.items():
                    p_slots = sorted(e["slot_ast"] for e in day_items if e["channel"] == "personal")
                    c_slots = sorted(e["slot_ast"] for e in day_items if e["channel"] == "company")
                    self.assertEqual(p_slots, ["08:30", "12:30", "16:30", "20:30"], msg=d_str)
                    self.assertEqual(c_slots, ["10:30", "18:00"], msg=d_str)

                # Verify Day 4 Architect-to-CTO, Day 8 CyberSec, Day 16 CCDE on first day
                first_day = by_date["2026-12-12"]
                by_pillar = {e["pillar"]: e for e in first_day}
                self.assertEqual(by_pillar["architect_to_cto"]["curriculum_day"], 4)
                self.assertEqual(by_pillar["cybersecurity_knowledge"]["curriculum_day"], 8)
                self.assertEqual(by_pillar["ccde_architecture"]["curriculum_day"], 16)

    def test_architect_to_cto_days_1_to_3_align_verbatim_with_live_buffer(self) -> None:
        self.assertEqual(len(editorial_calendar.ARCHITECT_TO_CTO_CURRICULUM), 30)
        self.assertIn("CFO Funding", editorial_calendar.ARCHITECT_TO_CTO_CURRICULUM[0]["title"])
        self.assertIn("Exit Architecture", editorial_calendar.ARCHITECT_TO_CTO_CURRICULUM[1]["title"])
        self.assertIn("Cloud Spend to Unit Economics", editorial_calendar.ARCHITECT_TO_CTO_CURRICULUM[2]["title"])

    def test_invalid_days_and_bad_start_date_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "cal.json"
            c0, _, _ = _run_cli_inproc(editorial_calendar.main, ["--days", "0", "--out", str(out_path)])
            self.assertEqual(c0, 2)
            c_bad_d, _, _ = _run_cli_inproc(
                editorial_calendar.main, ["--days", "7", "--start-date", "2026-99-99", "--out", str(out_path)]
            )
            self.assertEqual(c_bad_d, 2)

    def test_defect13_14_15_16_binary_backlog_unique_slugs_malformed_directives_and_strict_dates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "cal.json"

            # Defect 13: Binary-corrupt backlog falls back cleanly to EMBEDDED_COMPARATOR_BACKLOG
            bin_backlog = Path(tmp) / "corrupt_backlog.json"
            bin_backlog.write_bytes(b"\xff\xfe\x00\x80\x81")
            cal_fb = editorial_calendar.generate_editorial_calendar(
                days=16,
                out_path=out_path,
                start_date_str="2026-12-12",
                backlog_path=bin_backlog,
            )
            self.assertEqual(cal_fb["backlog_source"], "embedded_fallback")
            fb_slugs = [e["slug"] for e in cal_fb["entries"]]
            self.assertEqual(len(fb_slugs), len(set(fb_slugs)), msg="Duplicate slugs on 16d fallback")

            # Defect 14: 100% unique slugs & titles across 31d, 35d, and 60d rollover horizons
            for horizon in (31, 35, 60):
                cal_h = editorial_calendar.generate_editorial_calendar(
                    days=horizon,
                    out_path=out_path,
                    start_date_str="2026-12-12",
                )
                slugs = [e["slug"] for e in cal_h["entries"]]
                titles = [e["title"] for e in cal_h["entries"]]
                self.assertEqual(len(slugs), len(set(slugs)), msg=f"Duplicate slugs on {horizon}d")
                self.assertEqual(len(titles), len(set(titles)), msg=f"Duplicate titles on {horizon}d")

            # Defect 15: Malformed --directives field types & binary directives -> clean exit 1, zero traceback
            bad_dir_cases: list[bytes] = [
                json.dumps({"top_formats": 123}).encode("utf-8"),
                json.dumps({"top_hooks": "contrarian"}).encode("utf-8"),
                json.dumps({"top_pillars": {"a": 1}}).encode("utf-8"),
                json.dumps({"underperforming_slots": True}).encode("utf-8"),
                b"\xff\xfe\x00\x80",
            ]
            for idx, raw_bytes in enumerate(bad_dir_cases):
                dp = Path(tmp) / f"bad_dir_{idx}.json"
                dp.write_bytes(raw_bytes)
                c_d, _, err_d = _run_cli_inproc(
                    editorial_calendar.main,
                    ["--days", "7", "--start-date", "2026-12-12", "--directives", str(dp), "--out", str(out_path)],
                )
                self.assertEqual(c_d, 1, msg=f"Malformed directives case {idx} should exit 1")
                self.assertNotIn("Traceback", err_d)
                self.assertFalse(json.loads(err_d)["ok"])

            # Defect 16: Compact 20261212 and ISO week 2026-W50-1 rejected with exit 2
            for bad_date in ("20261212", "2026-W50-1"):
                c_sd, _, err_sd = _run_cli_inproc(
                    editorial_calendar.main,
                    ["--days", "7", "--start-date", bad_date, "--out", str(out_path)],
                )
                self.assertEqual(c_sd, 2, msg=f"Non-YYYY-MM-DD date {bad_date!r} must exit 2")
                self.assertFalse(json.loads(err_sd)["ok"])

    def test_iter3_malformed_backlog_titles_whitespace_slugs_and_directives_elements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "cal.json"

            # New Defect 1a: Non-string backlog titles (int / list) must NOT crash with TypeError
            for idx, bad_backlog in enumerate((
                [{"title": 12345}],
                [{"title": ["Cisco", "Arista"], "slug": "cisco-arista"}],
            )):
                bp = Path(tmp) / f"bad_bl_{idx}.json"
                bp.write_text(json.dumps(bad_backlog), encoding="utf-8")
                code, stdout, stderr = _run_cli_inproc(
                    editorial_calendar.main,
                    ["--days", "3", "--start-date", "2026-12-12", "--backlog", str(bp), "--out", str(out_path)],
                )
                self.assertEqual(code, 0, msg=f"bad_backlog {idx} crashed: {stderr}")
                self.assertNotIn("Traceback", stderr)
                cal = json.loads(stdout)
                self.assertEqual(cal["backlog_source"], "embedded_fallback")

            # New Defect 1b: Whitespace-only slugs (" " vs "  ") normalize before dedupe -> ZERO duplicate slugs
            ws_bp = Path(tmp) / "ws_slugs.json"
            ws_bp.write_text(
                json.dumps([
                    {"title": "Topic A", "slug": " "},
                    {"title": "Topic B", "slug": "  "},
                ]),
                encoding="utf-8",
            )
            c_ws, out_ws, err_ws = _run_cli_inproc(
                editorial_calendar.main,
                ["--days", "3", "--start-date", "2026-12-12", "--backlog", str(ws_bp), "--out", str(out_path)],
            )
            self.assertEqual(c_ws, 0, msg=err_ws)
            cal_ws = json.loads(out_ws)
            comp_slugs = [e["slug"] for e in cal_ws["entries"] if e["channel"] == "company"]
            self.assertEqual(len(comp_slugs), len(set(comp_slugs)), msg=f"Duplicate slugs: {comp_slugs}")
            self.assertEqual(comp_slugs[:2], ["topic-a", "topic-b"])

            # New Defect 2: Malformed directives list elements must exit 1 with structured JSON stderr
            bad_elem_directives = [
                {"top_hooks": [123, None]},
                {"top_hooks": [{}]},
                {"top_hooks": ["   ", ""]},
                {"top_formats": [True, [1, 2]]},
                {"top_pillars": [None]},
                {"underperforming_slots": ["16:30"]},
            ]
            for idx, d_obj in enumerate(bad_elem_directives):
                dp = Path(tmp) / f"bad_elem_dir_{idx}.json"
                dp.write_text(json.dumps(d_obj), encoding="utf-8")
                c_e, _, err_e = _run_cli_inproc(
                    editorial_calendar.main,
                    ["--days", "7", "--start-date", "2026-12-12", "--directives", str(dp), "--out", str(out_path)],
                )
                self.assertEqual(c_e, 1, msg=f"Malformed directive elements case {idx} should exit 1")
                self.assertNotIn("Traceback", err_e)
                self.assertFalse(json.loads(err_e)["ok"])


class TestFeatureF11GoldenHourRadar(unittest.TestCase):
    """F11: golden_hour_radar.py tests."""

    def test_window_filtering_pin_comments_tier1_targets_cross_pollination_and_first_comment_dry_run_vs_live(
        self,
    ) -> None:
        now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
        state = _MockBufferState()
        state.posts_by_channel[PERSONAL_CH] = [
            # Active: 15 min ago -> INCLUDE
            {
                "id": "sent_p_15m",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "shareMode": "customScheduled",
                "dueAt": buffer_client.format_utc_iso(now - timedelta(minutes=16)),
                "sentAt": buffer_client.format_utc_iso(now - timedelta(minutes=15)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:ugcPost:9001",
                "text": "Cybersecurity Leader Day 8: Governing an MSSP/MDR on Outcomes.\n#VinaysTakeOnTech",
                "metrics": [{"type": "impressions", "value": 85}, {"type": "comments", "value": 3}],
                "metadata": {"__typename": "LinkedInPostMetadata", "firstComment": None},
            },
            # Stale: 180 min ago -> EXCLUDE when window=60
            {
                "id": "sent_p_180m",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "shareMode": "customScheduled",
                "dueAt": buffer_client.format_utc_iso(now - timedelta(minutes=181)),
                "sentAt": buffer_client.format_utc_iso(now - timedelta(minutes=180)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:ugcPost:9002",
                "text": "Older post outside Golden Hour.\n#VinaysTakeOnTech",
                "metrics": [{"type": "impressions", "value": 320}],
                "metadata": {"__typename": "LinkedInPostMetadata", "firstComment": None},
            },
            # Scheduled missing firstComment -> candidate for --attach-first-comments
            {
                "id": "sched_p_missing_fc",
                "channelId": PERSONAL_CH,
                "status": "scheduled",
                "dueAt": buffer_client.format_utc_iso(now + timedelta(hours=4)),
                "text": "CCDE Day 16: AI Network Use Cases for Distributed LLM Training.\n#VinaysTakeOnTech",
                "assets": [{"id": "pdf_asset_1", "type": "document", "mimeType": "application/pdf"}],
                "metadata": {"__typename": "LinkedInPostMetadata", "firstComment": None},
            },
            # Scheduled already having firstComment (nested linkedin shape) -> SKIP
            {
                "id": "sched_p_has_fc",
                "channelId": PERSONAL_CH,
                "status": "scheduled",
                "dueAt": buffer_client.format_utc_iso(now + timedelta(hours=8)),
                "text": "Already enriched post.\n#VinaysTakeOnTech",
                "metadata": {"linkedin": {"firstComment": "Existing first comment."}},
            },
        ]
        state.posts_by_channel[COMPANY_CH] = [
            # Active: 42 min ago -> INCLUDE
            {
                "id": "sent_c_42m",
                "channelId": COMPANY_CH,
                "status": "sent",
                "shareMode": "customScheduled",
                "dueAt": buffer_client.format_utc_iso(now - timedelta(minutes=43)),
                "sentAt": buffer_client.format_utc_iso(now - timedelta(minutes=42)),
                "externalLink": "https://www.linkedin.com/feed/update/urn:li:share:8001",
                "text": "Enterprise NGFW Benchmark: Palo Alto PA-1400 vs. Fortinet 200G vs. Check Point 6600.\n#VinaysTakeOnTech",
                "metrics": [{"type": "impressions", "value": 64}, {"type": "reactions", "value": 5}],
                "metadata": {"__typename": "LinkedInPostMetadata", "firstComment": None},
            },
        ]

        with _MockBufferServer(state) as srv, tempfile.TemporaryDirectory() as tmp:
            out_dry = Path(tmp) / "pack_dry.json"
            client = buffer_client.BufferClient(api_key="test_secret_gh", graphql_url=srv.url)

            # 1. Dry-run with --attach-first-comments: ZERO editPost mutations!
            pack_dry = golden_hour_radar.run_golden_hour_radar(
                window_min=60,
                out_path=out_dry,
                attach_first_comments=True,
                dry_run=True,
                now_utc=now,
                client=client,
            )
            self.assertEqual(len(state.edit_calls), 0, msg="Dry-run MUST NOT call editPost!")
            self.assertEqual(pack_dry["active_post_count"], 2)
            active_ids = {p["post_id"] for p in pack_dry["active_posts"]}
            self.assertEqual(active_ids, {"sent_p_15m", "sent_c_42m"})

            # Pin comments strictly < 400 chars & zero raw Markdown
            for item in pack_dry["active_posts"]:
                pc = item["pin_comment"]
                self.assertLess(len(pc), 400)
                self.assertNotIn("**", pc)
                self.assertNotIn("`", pc)
                self.assertIsNone(re.search(r"(?m)^\s*#{1,6}\s", pc))
                self.assertEqual(len(item["reply_templates"]), 3)

            # 15..20 Tier-1 outbound targets
            t1 = pack_dry["tier1_outbound_targets"]
            self.assertTrue(15 <= len(t1) <= 20, msg=f"Got {len(t1)} Tier-1 targets")

            # Bidirectional cross-pollination briefs preserving externalLink
            briefs = pack_dry["cross_pollination_briefs"]
            directions = {b["direction"] for b in briefs}
            self.assertEqual(directions, {"personal_to_company", "company_to_personal"})
            links = {b["externalLink"] for b in briefs}
            self.assertIn("https://www.linkedin.com/feed/update/urn:li:ugcPost:9001", links)
            self.assertIn("https://www.linkedin.com/feed/update/urn:li:share:8001", links)

            # Dry-run firstComment audit found exactly 1 missing scheduled post
            fc_dry = pack_dry["first_comment_actions"]
            self.assertEqual(fc_dry["missing_count"], 1)
            self.assertEqual(fc_dry["attached_count"], 0)
            self.assertEqual(fc_dry["items"][0]["status"], "dry_run")

            # 2. Live-mock mutation: attaches firstComment ONLY, preserving text/assets/dueAt!
            out_live = Path(tmp) / "pack_live.json"
            pack_live = golden_hour_radar.run_golden_hour_radar(
                window_min=60,
                out_path=out_live,
                attach_first_comments=True,
                dry_run=False,
                now_utc=now,
                client=client,
            )
            self.assertEqual(len(state.edit_calls), 1)
            call = state.edit_calls[0]
            self.assertEqual(call["id"], "sched_p_missing_fc")
            self.assertNotIn("text", call)
            self.assertNotIn("assets", call)
            self.assertNotIn("dueAt", call)
            attached_comment = call["metadata"]["linkedin"]["firstComment"]
            self.assertTrue(0 < len(attached_comment) < 400)
            self.assertNotIn("**", attached_comment)
            self.assertEqual(pack_live["first_comment_actions"]["attached_count"], 1)
            self.assertEqual(pack_live["first_comment_actions"]["items"][0]["status"], "attached")

    def test_invalid_window_and_api_error_secret_scrubbing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "pack.json"
            c_bad, _, _ = _run_cli_inproc(
                golden_hour_radar.main, ["--window-min", "0", "--out", str(out_path)]
            )
            self.assertEqual(c_bad, 2)

            state = _MockBufferState()
            secret = "SECRET_GH_API_KEY_555444"
            state.forced_http_status = 500
            state.forced_http_body = f"Internal error Bearer {secret}"
            with _MockBufferServer(state) as srv:
                old_url = os.environ.get("BUFFER_GRAPHQL_URL")
                old_key = os.environ.get("BUFFER_API_KEY")
                try:
                    os.environ["BUFFER_GRAPHQL_URL"] = srv.url
                    os.environ["BUFFER_API_KEY"] = secret
                    code, stdout, stderr = _run_cli_inproc(
                        golden_hour_radar.main, ["--window-min", "60", "--out", str(out_path)]
                    )
                finally:
                    if old_url is None:
                        os.environ.pop("BUFFER_GRAPHQL_URL", None)
                    else:
                        os.environ["BUFFER_GRAPHQL_URL"] = old_url
                    if old_key is None:
                        os.environ.pop("BUFFER_API_KEY", None)
                    else:
                        os.environ["BUFFER_API_KEY"] = old_key
                self.assertEqual(code, 1)
                self.assertNotIn(secret, stderr)
                self.assertNotIn(secret, stdout)

    def test_defect17_18_19_midline_markdown_subsecond_window_and_partial_edit_isolation(self) -> None:
        # Defect 17: Mid-line ##/###, truncated Markdown links, and empty-after-strip fallback
        hostile_1 = "**CRITICAL** ## Alert `rm -rf` [click](http://x) " + "Enterprise Zero Trust " * 25
        hostile_2 = "## [Click Here For Full Report](https://very-long-example-domain.com/path/to/report/details/2026) **BOLD**"
        for headline in (hostile_1, hostile_2):
            pin = golden_hour_radar.draft_pin_comment("personal", "cybersecurity_knowledge", headline)
            replies = golden_hour_radar.draft_reply_templates("cybersecurity_knowledge", headline)
            brief = golden_hour_radar.build_cross_pollination_brief(
                source_channel="personal",
                post_id="p_hostile",
                headline=headline,
                external_link="https://www.linkedin.com/feed/update/urn:li:ugcPost:9999",
                pillar="cybersecurity_knowledge",
            )
            for txt in [pin, *replies, brief["commentary_draft"]]:
                self.assertTrue(0 < len(txt) < 400, msg=f"Bad len: {txt!r}")
                self.assertNotIn("##", txt, msg=f"Mid-line ## leaked: {txt!r}")
                self.assertNotIn("**", txt, msg=f"** leaked: {txt!r}")
                self.assertNotIn("`", txt, msg=f"Backtick leaked: {txt!r}")
                self.assertNotIn("[", txt, msg=f"Broken link bracket leaked: {txt!r}")
                self.assertNotIn("]", txt, msg=f"Broken link bracket leaked: {txt!r}")
        fallback_non_empty = golden_hour_radar._ensure_plain_comment("**__```**")
        self.assertTrue(0 < len(fallback_non_empty) < 400)
        self.assertNotIn("**", fallback_non_empty)
        self.assertNotIn("`", fallback_non_empty)

        # Defect 18 & 19: Sub-second window exclusion AND per-post BufferAPIError isolation
        now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
        state = _MockBufferState()
        state.fail_edit_ids.add("sched_fail_1")
        state.posts_by_channel[PERSONAL_CH] = [
            # Future by 0.24s (-0.004m) -> MUST BE EXCLUDED
            {
                "id": "p_future_subsec",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "sentAt": (now + timedelta(milliseconds=240)).isoformat().replace("+00:00", "Z"),
                "text": "Future sub-second post.\n#VinaysTakeOnTech",
                "metadata": {},
            },
            # Expired by 0.24s (60.004m) -> MUST BE EXCLUDED when window=60
            {
                "id": "p_expired_subsec",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "sentAt": (now - timedelta(seconds=3600, milliseconds=240)).isoformat().replace("+00:00", "Z"),
                "text": "Expired sub-second post.\n#VinaysTakeOnTech",
                "metadata": {},
            },
            # 45m + 0.24s -> INCLUDED in 60m window, but within_45m_sla MUST BE False
            {
                "id": "p_sla_45_004m",
                "channelId": PERSONAL_CH,
                "status": "sent",
                "sentAt": (now - timedelta(seconds=2700, milliseconds=240)).isoformat().replace("+00:00", "Z"),
                "text": "Just past 45m SLA post.\n#VinaysTakeOnTech",
                "metadata": {},
            },
            # Scheduled post 1 that fails editPost with NotFoundError
            {
                "id": "sched_fail_1",
                "channelId": PERSONAL_CH,
                "status": "scheduled",
                "dueAt": buffer_client.format_utc_iso(now + timedelta(hours=3)),
                "text": "Scheduled post 1 missing firstComment.\n#VinaysTakeOnTech",
                "metadata": {"firstComment": None},
            },
            # Scheduled post 2 that succeeds after post 1 fails
            {
                "id": "sched_ok_2",
                "channelId": PERSONAL_CH,
                "status": "scheduled",
                "dueAt": buffer_client.format_utc_iso(now + timedelta(hours=6)),
                "text": "Scheduled post 2 missing firstComment.\n#VinaysTakeOnTech",
                "metadata": {"firstComment": None},
            },
        ]
        with _MockBufferServer(state) as srv, tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "pack_iso.json"
            client = buffer_client.BufferClient(api_key="test_secret_iso", graphql_url=srv.url)
            pack = golden_hour_radar.run_golden_hour_radar(
                window_min=60.0,
                out_path=out_path,
                attach_first_comments=True,
                dry_run=False,
                now_utc=now,
                client=client,
            )
            # Sub-second future and expired posts strictly excluded
            active_ids = [p["post_id"] for p in pack["active_posts"]]
            self.assertEqual(active_ids, ["p_sla_45_004m"])
            self.assertFalse(pack["active_posts"][0]["within_45m_sla"])

            # Partial edit_post error isolated: post 1 errored, post 2 attached, out_path written
            self.assertTrue(out_path.is_file())
            fc = pack["first_comment_actions"]
            self.assertEqual(fc["missing_count"], 2)
            self.assertEqual(fc["attached_count"], 1)
            by_pid = {it["post_id"]: it for it in fc["items"]}
            self.assertEqual(by_pid["sched_fail_1"]["status"], "error")
            self.assertEqual(by_pid["sched_ok_2"]["status"], "attached")
            self.assertEqual(len(pack["errors"]), 1)

    def test_iter3_fixed_point_markdown_strip_and_unbounded_headings(self) -> None:
        # New Defect 5: Fixed-point stripping defeats nested delimiters & 7+ hashes while preserving #Hashtags
        c1 = golden_hour_radar._ensure_plain_comment("####### Seven Hash Alert")
        self.assertEqual(c1, "Seven Hash Alert")
        self.assertNotIn("#", c1)

        c2 = golden_hour_radar._ensure_plain_comment("*`*CRITICAL*`* _`_BREACH_`_")
        self.assertEqual(c2, "CRITICAL BREACH")
        self.assertNotIn("**", c2)
        self.assertNotIn("__", c2)
        self.assertNotIn("`", c2)

        c3 = golden_hour_radar._ensure_plain_comment("**BOLD**### Alert")
        self.assertEqual(c3, "BOLD Alert")
        self.assertNotIn("**", c3)
        self.assertNotIn("#", c3)

        c4 = golden_hour_radar._ensure_plain_comment("Zero Trust #VinaysTakeOnTech #Cybersecurity")
        self.assertIn("#VinaysTakeOnTech", c4)
        self.assertIn("#Cybersecurity", c4)


class TestM2IntegrationParityAndStandalone(unittest.TestCase):
    """Cross-cutting M2 parity, isolated python3 -I standalone execution, and M1 dashboard integration."""

    def test_program_dashboard_integrates_all_m2_state_outputs_without_na(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            vault_dir = Path(tmp) / "staging_vault"
            state_dir.mkdir(parents=True)
            vault_dir.mkdir(parents=True)

            # Produce all 4 M2 state files
            harvest_metrics.harvest_metrics(
                out_path=state_dir / "metrics_ledger.json",
                live=False,
                now_utc=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
            )
            growth_tracker.update_growth_kpi(
                state_path=state_dir / "growth_kpi.json",
                followers=2450,
                day=15,
                ssi_brand=22.0,
                ssi_people=21.5,
                ssi_insights=23.0,
                ssi_relationships=21.5,
                now_utc=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
            )
            content_optimizer.optimize_content(
                ledger_path=state_dir / "metrics_ledger.json",
                out_path=state_dir / "optimization_directives.json",
                now_utc=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
            )
            editorial_calendar.generate_editorial_calendar(
                days=7,
                out_path=state_dir / "editorial_calendar.json",
                start_date_str="2026-12-12",
                directives_path=state_dir / "optimization_directives.json",
                now_utc=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
            )

            out_md = state_dir / "EXECUTIVE_DASHBOARD.md"
            out_json = state_dir / "executive_dashboard.json"
            code, _, err = _run_cli_inproc(
                program_dashboard.main,
                [
                    "--state-dir",
                    str(state_dir),
                    "--vault-dir",
                    str(vault_dir),
                    "--out-md",
                    str(out_md),
                    "--out-json",
                    str(out_json),
                    "--now-utc",
                    "2026-12-08T12:00:00Z",
                ],
            )
            self.assertEqual(code, 0, msg=err)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            markdown = out_md.read_text(encoding="utf-8")

            self.assertTrue(payload["growth_kpi"]["available"])
            self.assertTrue(payload["metrics_summary"]["available"])
            self.assertIsInstance(payload["metrics_summary"]["optimization_directives"], dict)
            self.assertTrue(payload["editorial_summary"]["available"])
            self.assertIn("2450", markdown)
            self.assertIn("15000", markdown)
            self.assertIn("ON_TRACK", markdown)
            self.assertIn("88.0", markdown)
            self.assertIn("Horizon `7d`", markdown)
            self.assertIn("Tracked Posts: `6`", markdown)
            self.assertNotIn("`N/A`", markdown)

    def test_sha256_byte_parity_between_repo_and_skills(self) -> None:
        pairs = [
            (REPO_ROOT / "command_center/pm/buffer_client.py", SKILLS_ROOT / "vtt-growth-analytics-optimizer/scripts/buffer_client.py"),
            (REPO_ROOT / "command_center/analytics/harvest_metrics.py", SKILLS_ROOT / "vtt-growth-analytics-optimizer/scripts/harvest_metrics.py"),
            (REPO_ROOT / "command_center/analytics/growth_tracker.py", SKILLS_ROOT / "vtt-growth-analytics-optimizer/scripts/growth_tracker.py"),
            (REPO_ROOT / "command_center/analytics/content_optimizer.py", SKILLS_ROOT / "vtt-growth-analytics-optimizer/scripts/content_optimizer.py"),
            (REPO_ROOT / "command_center/editorial/hook_scorer.py", SKILLS_ROOT / "vtt-viral-editorial-architect/scripts/hook_scorer.py"),
            (REPO_ROOT / "command_center/editorial/editorial_calendar.py", SKILLS_ROOT / "vtt-viral-editorial-architect/scripts/editorial_calendar.py"),
            (REPO_ROOT / "command_center/pm/buffer_client.py", SKILLS_ROOT / "vtt-linkedin-golden-hour-agent/scripts/buffer_client.py"),
            (REPO_ROOT / "command_center/golden_hour/golden_hour_radar.py", SKILLS_ROOT / "vtt-linkedin-golden-hour-agent/scripts/golden_hour_radar.py"),
        ]
        for src, dst in pairs:
            self.assertTrue(src.is_file(), msg=f"Missing {src}")
            self.assertTrue(dst.is_file(), msg=f"Missing {dst}")
            h_src = hashlib.sha256(src.read_bytes()).hexdigest()
            h_dst = hashlib.sha256(dst.read_bytes()).hexdigest()
            self.assertEqual(h_src, h_dst, msg=f"Byte mismatch: {src} vs {dst}")

    def test_isolated_python3_I_execution_from_tmp_zero_pythonpath(self) -> None:
        scripts = [
            SKILLS_ROOT / "vtt-growth-analytics-optimizer/scripts/harvest_metrics.py",
            SKILLS_ROOT / "vtt-growth-analytics-optimizer/scripts/growth_tracker.py",
            SKILLS_ROOT / "vtt-growth-analytics-optimizer/scripts/content_optimizer.py",
            SKILLS_ROOT / "vtt-viral-editorial-architect/scripts/hook_scorer.py",
            SKILLS_ROOT / "vtt-viral-editorial-architect/scripts/editorial_calendar.py",
            SKILLS_ROOT / "vtt-linkedin-golden-hour-agent/scripts/golden_hour_radar.py",
        ]
        clean_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp")}
        for script in scripts:
            proc = subprocess.run(
                [sys.executable, "-I", str(script), "--help"],
                cwd="/tmp",
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, msg=f"Failed standalone -I for {script}: {proc.stderr}")

    @unittest.skipUnless(bool(os.environ.get("BUFFER_API_KEY")), "BUFFER_API_KEY not set")
    def test_strictly_readonly_live_buffer_sanity(self) -> None:
        """Strictly read-only live sanity check (ZERO mutations, ZERO secret leakage)."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger_out = Path(tmp) / "live_ledger.json"
            pack_out = Path(tmp) / "live_pack.json"

            ledger = harvest_metrics.harvest_metrics(out_path=ledger_out, live=True, limit=5)
            self.assertEqual(ledger["mode"], "live")
            self.assertEqual(ledger["post_count"], len(ledger["posts"]))
            self.assertGreater(ledger["post_count"], 0)

            pack = golden_hour_radar.run_golden_hour_radar(
                window_min=60,
                out_path=pack_out,
                attach_first_comments=True,
                dry_run=True,  # Strictly dry-run: ZERO mutations!
            )
            self.assertEqual(pack["first_comment_actions"]["attached_count"], 0)
            self.assertEqual(len(pack["tier1_outbound_targets"]), 18)


if __name__ == "__main__":
    unittest.main()
