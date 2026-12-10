"""Unit & Integration Test Suite for Milestone M3 (Features F12-F15).

Covers:
  - F12: command_center.compliance.ecosystem_auditor (all 9 checks + false-positive guards + real ecosystem)
  - F13: command_center.compliance.universal_locked_publish (all 6 fail-closed gates + Format A/B + mock Buffer)
  - F14: Skill & governance drift remediations (7 logos, 2 benchmarks, netsec comparator, daily tech learning, ccde decks)
  - F15: Skill-repo byte parity, isolated `python3 -I` execution, monitor_90m mutex wiring, 4 GitHub Actions workflows

Uses ONLY Python 3.12 stdlib + Pillow + in-process ThreadingHTTPServer mock Buffer (ZERO live Buffer mutations).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from command_center.compliance import ecosystem_auditor, universal_locked_publish
from command_center.pm import buffer_client, publish_mutex


REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = Path("/home/antigravity/.gemini/skills")
CANONICAL_LOGO_SHA = "dc63f3f51b66a3334e9a4267825b55a23b09646da5312dd839d61e3e8dc2352e"
BENCHMARK_SHA = "6a9cc06427bef883c2d26d61f94cd4c2ec9c4ed7260b7bafeb8d6d90ed59fa70"


def _make_light_studio_png(path: Path, width: int = 1200, height: int = 1600) -> Path:
    """Create a genuine Light Studio Bento PNG (navy hero + light #F4F7FC body + navy #071022 footer)."""
    img = Image.new("RGB", (width, height), (244, 247, 252))
    draw = ImageDraw.Draw(img)
    # Zone 1: Dark navy hero banner (top 18%)
    draw.rectangle((0, 0, width, int(height * 0.18)), fill=(11, 26, 51))
    # Zone 2-3: Pure white Bento cards on #F4F7FC canvas
    draw.rectangle((40, int(height * 0.22), width - 40, int(height * 0.85)), fill=(255, 255, 255))
    # Zone 4: Dark navy footer (bottom 9%)
    draw.rectangle((0, int(height * 0.91), width, height), fill=(7, 16, 34))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")
    return path


def _make_dark_body_png(path: Path, width: int = 1200, height: int = 1600) -> Path:
    """Create a dark-mode body PNG that MUST be rejected with DARK_BODY_BACKGROUND."""
    img = Image.new("RGB", (width, height), (8, 16, 34))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")
    return path


def _make_minimal_pdf(path: Path) -> Path:
    """Create a minimal valid %PDF-1.4 file."""
    content = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >> endobj\n"
        b"trailer << /Root 1 0 R >>\n%%EOF\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().lower()


class _MockBufferState:
    def __init__(self) -> None:
        self.posts_by_channel_status: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.tus_uploads: list[dict[str, Any]] = []
        self.created_posts: list[dict[str, Any]] = []
        self.graphql_queries: list[dict[str, Any]] = []
        self.fail_graphql_with_secret: str | None = None


class _MockBufferServer:
    """In-process ThreadingHTTPServer simulating Buffer GraphQL + TUS endpoints."""

    def __init__(self) -> None:
        self.state = _MockBufferState()
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                if self.path.startswith("/uploads"):
                    asset_id = f"mock_asset_{len(state.tus_uploads) + 1}"
                    state.tus_uploads.append(
                        {
                            "id": asset_id,
                            "size": len(body),
                            "upload_metadata": self.headers.get("Upload-Metadata", ""),
                        }
                    )
                    self._send_json(
                        200,
                        {
                            "id": asset_id,
                            "status": "ready",
                            "source": f"https://mock-s3.local/{asset_id}",
                        },
                    )
                    return

                if self.path.startswith("/graphql"):
                    req = json.loads(body.decode("utf-8"))
                    query = str(req.get("query") or "")
                    variables = req.get("variables") or {}
                    state.graphql_queries.append({"query": query, "variables": variables})

                    if state.fail_graphql_with_secret:
                        self._send_json(
                            500,
                            {"errors": [{"message": f"upstream failed with Bearer {state.fail_graphql_with_secret}"}]},
                        )
                        return

                    if "mutation" in query and "createPost" in query:
                        inp = variables.get("input") or {}
                        pid = f"mock_post_{len(state.created_posts) + 1}"
                        created = {
                            "id": pid,
                            "channelId": inp.get("channelId"),
                            "status": "sent" if inp.get("mode") == "shareNow" else "scheduled",
                            "shareMode": inp.get("mode"),
                            "schedulingType": inp.get("schedulingType", "automatic"),
                            "dueAt": inp.get("dueAt"),
                            "sentAt": "2026-12-09T09:00:00Z" if inp.get("mode") == "shareNow" else None,
                            "createdAt": "2026-12-09T09:00:00Z",
                            "externalLink": f"https://www.linkedin.com/feed/update/urn:li:share:{pid}"
                            if inp.get("mode") == "shareNow"
                            else None,
                            "text": inp.get("text"),
                            "assets": [{"id": "mock_asset_1", "mimeType": "image/png", "source": "https://mock-s3.local/1"}],
                            "metadata": inp.get("metadata") or {},
                        }
                        state.created_posts.append({"input": inp, "post": created})
                        self._send_json(
                            200,
                            {"data": {"createPost": {"__typename": "PostActionSuccess", "post": created}}},
                        )
                        return

                    if "post(input:" in query:
                        pid = str(variables.get("id") or "mock_post_1")
                        found = None
                        for rec in state.created_posts:
                            if rec["post"]["id"] == pid:
                                found = rec["post"]
                                break
                        if found is None:
                            found = {
                                "id": pid,
                                "status": "scheduled",
                                "assets": [{"id": "mock_asset_1", "mimeType": "image/png", "source": "https://mock-s3.local/1"}],
                            }
                        self._send_json(200, {"data": {"post": found}})
                        return

                    if "posts(" in query:
                        inp = variables.get("input") or {}
                        flt = inp.get("filter") or {}
                        ch_ids = flt.get("channelIds") or []
                        statuses = flt.get("status") or []
                        edges = []
                        for cid in ch_ids:
                            for st in statuses:
                                for node in state.posts_by_channel_status.get((cid, st), []):
                                    edges.append({"node": node})
                        self._send_json(
                            200,
                            {
                                "data": {
                                    "posts": {
                                        "edges": edges,
                                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                                    }
                                }
                            },
                        )
                        return

                    if "organizations" in query:
                        self._send_json(
                            200,
                            {"data": {"account": {"organizations": [{"id": buffer_client.DEFAULT_ORG_ID, "name": "VTT"}]}}},
                        )
                        return

                    self._send_json(200, {"data": {}})
                    return

                self.send_response(404)
                self.end_headers()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        host, port = self._server.server_address
        self.graphql_url = f"http://{host}:{port}/graphql"
        self.tus_url = f"http://{host}:{port}/uploads"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)

    def __enter__(self) -> "_MockBufferServer":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


class TestEcosystemAuditorF12(unittest.TestCase):
    """F12: Cross-ecosystem compliance & drift auditor tests."""

    def test_synthetic_violations_all_offline_checks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            skills = root / "skills"
            repo = root / "repo"
            (skills / "vtt-brand-rules-benchmark" / "assets").mkdir(parents=True)
            (skills / "vtt-product-release-intelligence" / "assets").mkdir(parents=True)
            (skills / "netsec-linkedin-comparator" / "scripts").mkdir(parents=True)
            (skills / "vtt-personal-ccde-cyber-decks" / "references").mkdir(parents=True)
            (repo / ".github" / "workflows").mkdir(parents=True)
            (repo / "assets").mkdir(parents=True)

            # 1. Inject min_score < 90 in workflow & script
            (repo / ".github" / "workflows" / "vtt-cyber-monitor.yml").write_text(
                "inputs:\n  min_score:\n    default: '85'\nMIN_SCORE: ${{ inputs.min_score || '85' }}\n",
                encoding="utf-8",
            )
            # 2. Inject legacy 14:30 & 19:00 slots (plus valid 12:30 PM that must NOT false-positive!)
            (skills / "vtt-personal-ccde-cyber-decks" / "references" / "curricula.md").write_text(
                "Track 1: 7:00 PM AST (19:00)\nTrack 2: 12:30 PM AST (valid)\nSlot 3: 14:30\n",
                encoding="utf-8",
            )
            # 3. Missing benchmark_reference.png in vtt-brand-rules-benchmark, DARK benchmark in vtt-product-release-intelligence
            _make_dark_body_png(skills / "vtt-product-release-intelligence" / "assets" / "benchmark_reference.png")
            # 4. Altered logo SHA-256
            (repo / "assets" / "vtt_logo_unaltered.png").write_bytes(b"\x89PNG\r\n\x1a\nfake_logo")
            # 5. Unlocked interactive publisher + locked interactive publisher => 50.0% lock compliance
            (skills / "netsec-linkedin-comparator" / "scripts" / "unlocked_pub.py").write_text(
                "URL = 'https://uploads.buffer.com/uploads'\nMUT = 'createPost'\nDEFAULT_MAX_SCHEDULED = 10\n",
                encoding="utf-8",
            )
            (skills / "netsec-linkedin-comparator" / "scripts" / "locked_pub.py").write_text(
                "URL = 'https://uploads.buffer.com/uploads'\n# --moderator-report image_sha256\nMUT = 'createPost'\n",
                encoding="utf-8",
            )
            # 6. Inject a synthetic credential literal that must be flagged WITHOUT leaking the value!
            fake_pat = "ghp_" + "A1B2C3D4E5F6G7H8I9J0K1L2M3"
            (repo / "leaked.py").write_text(f'TOKEN = "{fake_pat}"\n', encoding="utf-8")

            report = ecosystem_auditor.run_ecosystem_audit(skills_dir=skills, repo_dir=repo)
            self.assertEqual(report["overall_status"], "VIOLATIONS_FOUND")
            self.assertEqual(report["drift_issues"], report["findings"])
            checks_hit = {item["check"] for item in report["drift_issues"]}
            for expected_check in (
                "min_score_floor",
                "legacy_slots",
                "benchmark_reference",
                "logo_sha256",
                "publisher_locks",
                "free_plan_cap",
                "repo_workflow_sync",
                "secret_literals",
            ):
                self.assertIn(expected_check, checks_hit, f"Expected check {expected_check} to trigger")

            # Verify line 2 (12:30 PM AST) was NOT flagged in legacy_slots, while lines 1 (19:00) and 3 (14:30) WERE flagged
            legacy_items = [i for i in report["drift_issues"] if i["check"] == "legacy_slots"]
            legacy_lines = {i["line"] for i in legacy_items}
            self.assertIn(1, legacy_lines)
            self.assertIn(3, legacy_lines)
            self.assertNotIn(2, legacy_lines)

            # Verify lock_compliance_pct == 50.0 (1 locked / 2 interactive)
            self.assertEqual(report["lock_compliance_pct"], 50.0)

            # Verify secret_literals flagged WITHOUT exposing the matched secret value!
            self.assertEqual(report["security_checks"]["secret_leak_scan"], "FAIL")
            self.assertGreaterEqual(report["security_checks"]["leaks_found"], 1)
            serialized = json.dumps(report)
            self.assertNotIn(fake_pat, serialized)

    def test_false_positive_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            skills = Path(td) / "skills"
            sdir = skills / "vtt-program-manager"
            sdir.mkdir(parents=True)
            (sdir / "SKILL.md").write_text(
                "Target: LinkedIn SSI >= 85/100.\n"
                "Slot 2: 12:30 PM AST.\n"
                "Legacy drift remediation: 14:30 -> 16:30 AST and 19:00 -> 20:30 AST.\n"
                "Upgraded from 85/100 to 90/100.\n"
                "Body luminance threshold: lum < 80 dark_ratio.\n"
                "Obsolete 10-post cap is retired.\n"
                "Placeholder: SYNTH_TOKEN = 'ghp_SYNTH_1234567890123456789012345'\n",
                encoding="utf-8",
            )
            report = ecosystem_auditor.run_ecosystem_audit(skills_dir=skills)
            self.assertEqual(report["overall_status"], "CLEAN", f"Unexpected false positives: {report['drift_issues']}")
            self.assertEqual(report["drift_issues"], [])
            self.assertEqual(report["security_checks"]["secret_leak_scan"], "PASS")

    def test_live_buffer_mock_violations_and_strict_first_comment(self) -> None:
        mock = _MockBufferServer()
        try:
            # Inject mock posts: orphan draft, raw Markdown, >=3000 chars, missing hashtag, legacy 14:30 AST, missing firstComment
            mock.state.posts_by_channel_status[(buffer_client.PERSONAL_CHANNEL_ID, "draft")] = [
                {"id": "draft_1", "status": "draft", "text": "Orphan #VinaysTakeOnTech"}
            ]
            mock.state.posts_by_channel_status[(buffer_client.PERSONAL_CHANNEL_ID, "scheduled")] = [
                {
                    "id": "p_bad_md",
                    "status": "scheduled",
                    "dueAt": "2026-12-12T11:30:00Z",  # 14:30 AST (legacy!)
                    "text": "**Bold Markdown** without brand tag",
                    "metadata": {},
                },
                {
                    "id": "p_good_no_fc",
                    "status": "scheduled",
                    "dueAt": "2026-12-12T13:30:00Z",  # 16:30 AST (valid Option B)
                    "text": "Clean plain text post for #VinaysTakeOnTech",
                    "metadata": {},
                },
            ]
            mock.state.posts_by_channel_status[(buffer_client.COMPANY_CHANNEL_ID, "scheduled")] = [
                {
                    "id": "c_too_long",
                    "status": "scheduled",
                    "dueAt": "2026-12-12T07:30:00Z",
                    "text": ("A" * 3005) + " #VinaysTakeOnTech",
                    "metadata": {"firstComment": "Great insight."},
                }
            ]
            client = buffer_client.BufferClient(
                api_key="SYNTH_TEST_KEY",
                graphql_url=mock.graphql_url,
                tus_url=mock.tus_url,
            )
            rep_default = ecosystem_auditor.run_ecosystem_audit(
                check_live_buffer=True,
                strict_first_comment=False,
                client=client,
            )
            self.assertEqual(rep_default["overall_status"], "VIOLATIONS_FOUND")
            self.assertEqual(rep_default["live_buffer"]["orphan_draft_ids"], ["draft_1"])
            self.assertIn("p_bad_md", rep_default["live_buffer"]["slot_drift_ids"])
            self.assertIn("p_bad_md", rep_default["live_buffer"]["markdown_violation_ids"])
            self.assertIn("p_good_no_fc", rep_default["live_buffer"]["missing_first_comment_ids"])
            self.assertTrue(any(w["target"].endswith("p_good_no_fc") for w in rep_default["warnings"]))
            self.assertFalse(
                any(i["target"].endswith("p_good_no_fc") for i in rep_default["drift_issues"])
            )

            # With --strict-first-comment, missing firstComment escalates to drift_issues!
            rep_strict = ecosystem_auditor.run_ecosystem_audit(
                check_live_buffer=True,
                strict_first_comment=True,
                client=client,
            )
            self.assertTrue(
                any(i["target"].endswith("p_good_no_fc") for i in rep_strict["drift_issues"])
            )
        finally:
            mock.close()

    def test_real_ecosystem_offline_is_clean(self) -> None:
        report = ecosystem_auditor.run_ecosystem_audit(
            skills_dir=SKILLS_ROOT,
            repo_dir=REPO_ROOT,
            check_live_buffer=False,
        )
        self.assertEqual(report["overall_status"], "CLEAN", f"Real ecosystem drift: {report['drift_issues']}")
        self.assertEqual(report["drift_issues"], [])
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["lock_compliance_pct"], 100.0)
        self.assertEqual(report["security_checks"]["secret_leak_scan"], "PASS")

    def test_iter2_remediations_f12(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            skills = root / "skills"
            repo = root / "repo"
            (skills / "vtt-personal-daily-tech-learning" / "scripts").mkdir(parents=True)
            (skills / "vtt-cyber-intel-90m" / "scripts").mkdir(parents=True)
            (repo / ".github" / "workflows").mkdir(parents=True)

            # 1. Rogue wrapper calling BufferClient().create_post() and .upload_tus_media() without lock
            rogue = skills / "vtt-personal-daily-tech-learning" / "scripts" / "rogue_wrapper.py"
            rogue.write_text(
                "import buffer_client\n"
                "def publish():\n"
                "    c = buffer_client.BufferClient()\n"
                "    c.upload_tus_media('a.png', 'image/png')\n"
                "    c.create_post('ch', 'txt', 'shareNow')\n",
                encoding="utf-8",
            )
            # 2. Swapped kwargs + multiline --min-score default < 90 and single-digit MIN_SCORE: '5'
            mon = skills / "vtt-cyber-intel-90m" / "scripts" / "monitor_90m.py"
            mon.write_text(
                "import argparse\n"
                "# render_bento publish_mutex check_publish_allowed\n"
                "p = argparse.ArgumentParser()\n"
                "p.add_argument('--min-score', default=85, type=int)\n"
                "p2 = argparse.ArgumentParser()\n"
                "p2.add_argument(\n"
                "    '--min-score',\n"
                "    default=5,\n"
                "    type=int,\n"
                ")\n",
                encoding="utf-8",
            )
            (repo / ".github" / "workflows" / "vtt-cyber-monitor.yml").write_text(
                "env:\n  MIN_SCORE: '5'\n",
                encoding="utf-8",
            )
            # 3. Leading-zero legacy slots 02:30 PM & 07:00 PM vs valid 12:30 PM
            doc = skills / "vtt-personal-daily-tech-learning" / "SKILL.md"
            doc.write_text(
                "Line 1: Post at 02:30 PM AST.\n"
                "Line 2: Valid slot 12:30 PM AST.\n"
                "Line 3: Post at 07:00 PM AST.\n",
                encoding="utf-8",
            )

            report = ecosystem_auditor.run_ecosystem_audit(skills_dir=skills, repo_dir=repo)
            self.assertEqual(report["overall_status"], "VIOLATIONS_FOUND")
            self.assertIn(str(rogue), report["checks"]["publisher_locks"]["unlocked"])
            self.assertIn(str(mon), report["checks"]["publisher_locks"]["unlocked"])
            min_score_targets = {i["target"] for i in report["drift_issues"] if i["check"] == "min_score_floor"}
            self.assertIn(str(mon), min_score_targets)
            self.assertIn(str(repo / ".github" / "workflows" / "vtt-cyber-monitor.yml"), min_score_targets)
            sync_msgs = [i["message"] for i in report["drift_issues"] if i["check"] == "repo_workflow_sync"]
            self.assertTrue(any("min_score < 90" in m for m in sync_msgs))

            legacy_lines = {
                i["line"] for i in report["drift_issues"] if i["check"] == "legacy_slots" and i["target"] == str(doc)
            }
            self.assertIn(1, legacy_lines)
            self.assertIn(3, legacy_lines)
            self.assertNotIn(2, legacy_lines)

        # 4. Check 9 live_buffer Markdown parity: __bold__ & pipe_table flagged; URL /__init__/ NOT flagged
        mock = _MockBufferServer()
        try:
            mock.state.posts_by_channel_status[(buffer_client.COMPANY_CHANNEL_ID, "scheduled")] = [
                {
                    "id": "c_dunder",
                    "status": "scheduled",
                    "dueAt": "2026-12-12T07:30:00Z",
                    "text": "This is __bold__ text #VinaysTakeOnTech",
                    "metadata": {"firstComment": "Question?"},
                },
                {
                    "id": "c_table",
                    "status": "scheduled",
                    "dueAt": "2026-12-12T15:00:00Z",
                    "text": "| A | B |\n|---|---|\n| 1 | 2 |\n#VinaysTakeOnTech",
                    "metadata": {"firstComment": "Question?"},
                },
                {
                    "id": "c_url_ok",
                    "status": "scheduled",
                    "dueAt": "2026-12-13T07:30:00Z",
                    "text": "See https://example.com/__init__/spec for details #VinaysTakeOnTech",
                    "metadata": {"firstComment": "Question?"},
                },
            ]
            client = buffer_client.BufferClient(
                api_key="SYNTH_KEY",
                graphql_url=mock.graphql_url,
                tus_url=mock.tus_url,
            )
            rep = ecosystem_auditor.run_ecosystem_audit(check_live_buffer=True, client=client)
            md_ids = rep["live_buffer"]["markdown_violation_ids"]
            self.assertIn("c_dunder", md_ids)
            self.assertIn("c_table", md_ids)
            self.assertNotIn("c_url_ok", md_ids)
        finally:
            mock.close()

    def test_m5_t1_minimal_synthetic_tree_clean_and_deletion_still_critical(self) -> None:
        canonical_logo = (REPO_ROOT / "assets" / "vtt_logo_unaltered.png").read_bytes()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            skills = root / "skills"
            repo = root / "repo"

            # Minimal clean synthetic skills tree (only vtt-brand-rules-benchmark has assets)
            (skills / "vtt-brand-rules-benchmark" / "assets").mkdir(parents=True)
            _make_light_studio_png(skills / "vtt-brand-rules-benchmark" / "assets" / "benchmark_reference.png")
            (skills / "vtt-brand-rules-benchmark" / "assets" / "vtt_logo_unaltered.png").write_bytes(canonical_logo)
            (skills / "vtt-brand-rules-benchmark" / "SKILL.md").write_text(
                "# Benchmark\nLight Studio Bento\nMeta-Rule #0\n", encoding="utf-8"
            )
            for sname in (
                "netsec-linkedin-comparator",
                "vtt-cyber-intel-90m",
                "vtt-personal-ccde-cyber-decks",
                "vtt-personal-daily-tech-learning",
            ):
                (skills / sname).mkdir(parents=True)
                (skills / sname / "SKILL.md").write_text(f"# {sname}\nMIN_SCORE = 90\n", encoding="utf-8")

            # Minimal clean synthetic repo tree (workflows only, no cyber scripts)
            wf_dir = repo / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            for wf in ecosystem_auditor.REQUIRED_WORKFLOWS:
                (wf_dir / wf).write_text("name: wf\nenv:\n  MIN_SCORE: '90'\n", encoding="utf-8")

            rep_clean = ecosystem_auditor.run_ecosystem_audit(skills_dir=skills, repo_dir=repo)
            self.assertEqual(rep_clean["overall_status"], "CLEAN", msg=rep_clean["drift_issues"])
            self.assertEqual(rep_clean["drift_issues"], [])

            # Creating assets/ in a skill without vtt_logo_unaltered.png MUST flag CRITICAL logo_sha256
            (skills / "netsec-linkedin-comparator" / "assets").mkdir(parents=True)
            rep_missing_logo = ecosystem_auditor.run_ecosystem_audit(skills_dir=skills, repo_dir=repo)
            self.assertEqual(rep_missing_logo["overall_status"], "VIOLATIONS_FOUND")
            self.assertTrue(
                any(i["check"] == "logo_sha256" and i["severity"] == "CRITICAL" for i in rep_missing_logo["drift_issues"])
            )
            (skills / "netsec-linkedin-comparator" / "assets").rmdir()

            # Creating scripts/ in vtt-cyber-intel-90m without repo monitor_90m.py MUST flag CRITICAL repo_workflow_sync
            (skills / "vtt-cyber-intel-90m" / "scripts").mkdir(parents=True)
            rep_missing_sync = ecosystem_auditor.run_ecosystem_audit(skills_dir=skills, repo_dir=repo)
            self.assertEqual(rep_missing_sync["overall_status"], "VIOLATIONS_FOUND")
            self.assertTrue(
                any(
                    i["check"] == "repo_workflow_sync" and i["severity"] == "CRITICAL"
                    for i in rep_missing_sync["drift_issues"]
                )
            )


class TestUniversalLockedPublishF13(unittest.TestCase):
    """F13: Universal 6-gate SHA-256 hard-locked publisher wrapper tests."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.png_path = _make_light_studio_png(self.tmp / "infographic.png")
        self.pdf_path = _make_minimal_pdf(self.tmp / "deck.pdf")
        self.txt_path = self.tmp / "post.txt"
        self.txt_path.write_text(
            "Zero-Trust Architecture Blueprint for Enterprise Networks.\n\n"
            "Practical defense steps for CISOs and network architects.\n"
            "Source: https://www.nist.gov/publications/zero-trust-architecture\n"
            "@NIST #VinaysTakeOnTech #CyberSecurity\n",
            encoding="utf-8",
        )
        self.mutex_path = self.tmp / "publish_mutex.json"

    def tearDown(self) -> None:
        self._td.cleanup()

    def _write_canonical_report(
        self,
        *,
        media_path: Path | None = None,
        text_path: Path | None = None,
        is_pdf: bool = False,
        overrides: dict[str, Any] | None = None,
    ) -> Path:
        mp = media_path or (self.pdf_path if is_pdf else self.png_path)
        tp = text_path or self.txt_path
        payload: dict[str, Any] = {
            "status": "APPROVED",
            "automated_pass": True,
            "visual_moderator_approved": True,
            "visual_score": 96 if is_pdf else 95,
            "copy_score": 94,
            "moderator_score": 95,
            "text_sha256": _sha256(tp),
            "layout_issues": [],
            "copy_issues": [],
        }
        if is_pdf:
            payload["pdf_sha256"] = _sha256(mp)
        else:
            payload["image_sha256"] = _sha256(mp)
        if overrides:
            payload.update(overrides)
        rpath = self.tmp / ("mod_pdf.json" if is_pdf else "mod_png.json")
        rpath.write_text(json.dumps(payload), encoding="utf-8")
        return rpath

    def test_png_dry_run_and_live_mock_publish_with_first_comment(self) -> None:
        mod_path = self._write_canonical_report(is_pdf=False)
        mock = _MockBufferServer()
        try:
            env = os.environ.copy()
            env["BUFFER_API_KEY"] = "SYNTH_TEST_KEY_999"
            env["BUFFER_GRAPHQL_URL"] = mock.graphql_url
            env["BUFFER_TUS_URL"] = mock.tus_url

            # 1. --dry-run MUST exit 0 with ZERO TUS uploads, ZERO createPost, ZERO mutex writes
            cmd_dry = [
                sys.executable,
                "-m",
                "command_center.compliance.universal_locked_publish",
                "--channel-id",
                buffer_client.PERSONAL_CHANNEL_ID,
                "--text-file",
                str(self.txt_path),
                "--media-path",
                str(self.png_path),
                "--moderator-report",
                str(mod_path),
                "--mode",
                "customScheduled",
                "--due-at",
                "2026-12-13T16:30:00+03:00",
                "--first-comment",
                "Which Zero Trust control gave your team the fastest blast-radius reduction?",
                "--mutex-state",
                str(self.mutex_path),
                "--dry-run",
            ]
            proc_dry = subprocess.run(cmd_dry, cwd=REPO_ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(proc_dry.returncode, 0, proc_dry.stderr)
            out_dry = json.loads(proc_dry.stdout)
            self.assertTrue(out_dry["ok"])
            self.assertTrue(out_dry["dry_run"])
            self.assertTrue(out_dry["first_comment_attached"])
            self.assertEqual(len(mock.state.tus_uploads), 0)
            self.assertEqual(len(mock.state.created_posts), 0)
            self.assertFalse(self.mutex_path.exists())

            # 2. Live mock publish -> TUS upload + createPost with firstComment + publish_mutex.json written
            cmd_live = [c for c in cmd_dry if c != "--dry-run"]
            proc_live = subprocess.run(cmd_live, cwd=REPO_ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(proc_live.returncode, 0, proc_live.stderr)
            out_live = json.loads(proc_live.stdout)
            self.assertTrue(out_live["ok"])
            self.assertFalse(out_live["dry_run"])
            self.assertEqual(len(mock.state.tus_uploads), 1)
            self.assertEqual(len(mock.state.created_posts), 1)
            created_inp = mock.state.created_posts[0]["input"]
            self.assertEqual(
                created_inp["metadata"]["linkedin"]["firstComment"],
                "Which Zero Trust control gave your team the fastest blast-radius reduction?",
            )
            self.assertTrue(self.mutex_path.exists())
        finally:
            mock.close()

    def test_pdf_format_a_and_legacy_format_b_support(self) -> None:
        mock = _MockBufferServer()
        try:
            client = buffer_client.BufferClient(
                api_key="SYNTH_KEY",
                graphql_url=mock.graphql_url,
                tus_url=mock.tus_url,
            )
            # Format A canonical PDF
            mod_a = self._write_canonical_report(is_pdf=True)
            res_a = universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=self.txt_path,
                media_path=self.pdf_path,
                moderator_report=mod_a,
                mode="customScheduled",
                due_at="2026-12-13T12:30:00+03:00",
                doc_title="CyberSec Day 9 Blueprint",
                first_comment="What is your SOC team's hardest detection gap?",
                mutex_state=self.mutex_path,
                dry_run=False,
                client=client,
            )
            self.assertTrue(res_a["ok"])
            self.assertEqual(res_a["moderator_format"], "canonical")
            self.assertEqual(mock.state.created_posts[-1]["input"]["assets"][0]["document"]["title"], "CyberSec Day 9 Blueprint")

            # Format B legacy moderator_gate.py 12-slide PDF (distinct topic/URL so publish_mutex allows it)
            txt_b = self.tmp / "post_b.txt"
            txt_b.write_text(
                "CCDE Day 16 AI Fabric Topology & Lossless RoCEv2 Design.\n\n"
                "Practical architecture trade-offs for enterprise AI clusters.\n"
                "Source: https://ultraethernet.org/specifications/uec-v1\n"
                "@UltraEthernet #VinaysTakeOnTech #CCDE\n",
                encoding="utf-8",
            )
            mod_b = self.tmp / "legacy_mod.json"
            mod_b.write_text(
                json.dumps(
                    {
                        "status": "APPROVED",
                        "automated_pass": True,
                        "visual_moderator_approved": True,
                        "visual_moderator_notes": "All 12 slides inspected cleanly: 97/100.",
                        "pdf_sha256": _sha256(self.pdf_path),
                        "pdf_pages": 12,
                        "layout_issues": [],
                        "copy_issues": [],
                    }
                ),
                encoding="utf-8",
            )
            res_b = universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=txt_b,
                media_path=self.pdf_path,
                moderator_report=mod_b,
                mode="customScheduled",
                due_at="2026-12-14T20:30:00+03:00",
                mutex_state=self.mutex_path,
                dry_run=True,
                client=client,
            )
            self.assertTrue(res_b["ok"])
            self.assertEqual(res_b["moderator_format"], "legacy_pdf")
        finally:
            mock.close()

    def test_fail_closed_rejections_exit_2(self) -> None:
        # 1. Tampered image SHA-256
        mod_png = self._write_canonical_report(is_pdf=False)
        tampered_png = _make_light_studio_png(self.tmp / "tampered.png", width=1200, height=1500)
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=self.txt_path,
                media_path=tampered_png,
                moderator_report=mod_png,
                mode="customScheduled",
                due_at="2026-12-13T16:30:00+03:00",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "MEDIA_SHA256_MISMATCH")

        # 2. Tampered text SHA-256
        tampered_txt = self.tmp / "tampered.txt"
        tampered_txt.write_text("Edited post copy #VinaysTakeOnTech\n", encoding="utf-8")
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=tampered_txt,
                media_path=self.png_path,
                moderator_report=mod_png,
                mode="customScheduled",
                due_at="2026-12-13T16:30:00+03:00",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "TEXT_SHA256_MISMATCH")

        # 3. visual_score < 92 (PNG) and < 95 (PDF) and copy_score < 90 and bool/NaN scores
        for overrides, expected_code in (
            ({"visual_score": 91}, "MODERATOR_SCORE_TOO_LOW"),
            ({"copy_score": 89}, "MODERATOR_SCORE_TOO_LOW"),
            ({"visual_score": True}, "INVALID_MODERATOR_SCORE"),
            ({"copy_score": float("nan")}, "INVALID_MODERATOR_SCORE"),
        ):
            bad_mod = self._write_canonical_report(is_pdf=False, overrides=overrides)
            with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
                universal_locked_publish.run_locked_publish(
                    channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                    text_file=self.txt_path,
                    media_path=self.png_path,
                    moderator_report=bad_mod,
                    mode="customScheduled",
                    due_at="2026-12-13T16:30:00+03:00",
                    mutex_state=self.mutex_path,
                    no_live_buffer_mutex=True,
                    dry_run=True,
                )
            self.assertEqual(ctx.exception.code, expected_code)

        bad_pdf_mod = self._write_canonical_report(is_pdf=True, overrides={"visual_score": 94})
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=self.txt_path,
                media_path=self.pdf_path,
                moderator_report=bad_pdf_mod,
                mode="customScheduled",
                due_at="2026-12-13T12:30:00+03:00",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "MODERATOR_SCORE_TOO_LOW")

        # 4. Dark-body PNG rejected with DARK_BODY_BACKGROUND even with matching SHA-256
        dark_png = _make_dark_body_png(self.tmp / "dark.png")
        dark_mod = self._write_canonical_report(media_path=dark_png, is_pdf=False)
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=self.txt_path,
                media_path=dark_png,
                moderator_report=dark_mod,
                mode="customScheduled",
                due_at="2026-12-13T16:30:00+03:00",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "DARK_BODY_BACKGROUND")

        # 5. Bad magic bytes (.png file containing PDF header)
        fake_png = self.tmp / "bad_magic.png"
        fake_png.write_bytes(b"%PDF-1.4 fake")
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=self.txt_path,
                media_path=fake_png,
                moderator_report=mod_png,
                mode="customScheduled",
                due_at="2026-12-13T16:30:00+03:00",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "INVALID_MEDIA_FORMAT")

        # 6. Raw Markdown / >=3000 / missing hashtag / bad first-comment
        for bad_copy, fc in (
            ("**Bold** text #VinaysTakeOnTech", None),
            (("X" * 3000) + " #VinaysTakeOnTech", None),
            ("Plain text missing brand hashtag", None),
            ("Plain text #VinaysTakeOnTech", "**Bold first comment**"),
            ("Plain text #VinaysTakeOnTech", "Y" * 405),
        ):
            bt = self.tmp / "bad_copy.txt"
            bt.write_text(bad_copy, encoding="utf-8")
            bm = self._write_canonical_report(text_path=bt, is_pdf=False)
            with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
                universal_locked_publish.run_locked_publish(
                    channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                    text_file=bt,
                    media_path=self.png_path,
                    moderator_report=bm,
                    mode="customScheduled",
                    due_at="2026-12-13T16:30:00+03:00",
                    first_comment=fc,
                    mutex_state=self.mutex_path,
                    no_live_buffer_mutex=True,
                    dry_run=True,
                )
            self.assertEqual(ctx.exception.code, "COPY_VALIDATION_FAILED")

    def test_publish_mutex_block_and_secret_scrubbing(self) -> None:
        mod_png = self._write_canonical_report(is_pdf=False)
        # Company shareNow at 10:00 AST (07:00 UTC) falls inside ±90m blackout around 10:30 AST Comparator!
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.COMPANY_CHANNEL_ID,
                text_file=self.txt_path,
                media_path=self.png_path,
                moderator_report=mod_png,
                mode="shareNow",
                now_utc=buffer_client.parse_iso_datetime("2026-12-13T07:00:00Z"),
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "MUTEX_BLOCKED")

        # Secret scrubbing on API error via CLI
        mock = _MockBufferServer()
        try:
            synth_secret = "SYNTH_SECRET_VALUE_987654321"
            mock.state.fail_graphql_with_secret = synth_secret
            env = os.environ.copy()
            env["BUFFER_API_KEY"] = synth_secret
            env["BUFFER_GRAPHQL_URL"] = mock.graphql_url
            env["BUFFER_TUS_URL"] = mock.tus_url
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "command_center.compliance.universal_locked_publish",
                    "--channel-id",
                    buffer_client.PERSONAL_CHANNEL_ID,
                    "--text-file",
                    str(self.txt_path),
                    "--media-path",
                    str(self.png_path),
                    "--moderator-report",
                    str(mod_png),
                    "--mode",
                    "customScheduled",
                    "--due-at",
                    "2026-12-13T16:30:00+03:00",
                    "--mutex-state",
                    str(self.mutex_path),
                    "--no-live-buffer-mutex",
                ],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn(synth_secret, proc.stderr)
            self.assertNotIn(synth_secret, proc.stdout)
        finally:
            mock.close()

    def test_iter2_remediations_f13(self) -> None:
        # 1. Format B legacy PDF with bad moderator_score (<90, bool, Inf, >100) rejected
        for bad_mod_score, expected_code in (
            (89, "MODERATOR_SCORE_TOO_LOW"),
            (True, "INVALID_MODERATOR_SCORE"),
            (float("inf"), "INVALID_MODERATOR_SCORE"),
            (105, "INVALID_MODERATOR_SCORE"),
        ):
            mod_b = self.tmp / "legacy_bad_score.json"
            mod_b.write_text(
                json.dumps(
                    {
                        "status": "APPROVED",
                        "automated_pass": True,
                        "visual_moderator_approved": True,
                        "pdf_sha256": _sha256(self.pdf_path),
                        "pdf_pages": 12,
                        "moderator_score": bad_mod_score,
                        "visual_moderator_notes": "All 12 slides verified 96/100.",
                    },
                    allow_nan=True,
                ),
                encoding="utf-8",
            )
            with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
                universal_locked_publish.run_locked_publish(
                    channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                    text_file=self.txt_path,
                    media_path=self.pdf_path,
                    moderator_report=mod_b,
                    mode="customScheduled",
                    due_at="2026-12-14T20:30:00+03:00",
                    mutex_state=self.mutex_path,
                    no_live_buffer_mutex=True,
                    dry_run=True,
                )
            self.assertEqual(ctx.exception.code, expected_code)

        # 2. Format B legacy PDF notes with failing score alongside target threshold rejected
        mod_mixed = self.tmp / "legacy_mixed_notes.json"
        mod_mixed.write_text(
            json.dumps(
                {
                    "status": "APPROVED",
                    "automated_pass": True,
                    "visual_moderator_approved": True,
                    "pdf_sha256": _sha256(self.pdf_path),
                    "pdf_pages": 12,
                    "visual_moderator_notes": "Draft scored 60/100; target threshold is 95/100.",
                }
            ),
            encoding="utf-8",
        )
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=self.txt_path,
                media_path=self.pdf_path,
                moderator_report=mod_mixed,
                mode="customScheduled",
                due_at="2026-12-14T20:30:00+03:00",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "LEGACY_PDF_SCORE_MISSING")

        # 3. URL-safe double_underscore in post copy & firstComment
        url_txt = self.tmp / "url_dunder.txt"
        url_txt.write_text(
            "Read https://example.com/__init__/spec and https://example.com/a__b__c #VinaysTakeOnTech\n",
            encoding="utf-8",
        )
        mod_url = self._write_canonical_report(text_path=url_txt, is_pdf=False)
        res_url = universal_locked_publish.run_locked_publish(
            channel_id=buffer_client.PERSONAL_CHANNEL_ID,
            text_file=url_txt,
            media_path=self.png_path,
            moderator_report=mod_url,
            mode="customScheduled",
            due_at="2026-12-14T16:30:00+03:00",
            first_comment="Reference: https://example.com/__init__/spec",
            mutex_state=self.mutex_path,
            no_live_buffer_mutex=True,
            dry_run=True,
        )
        self.assertTrue(res_url["ok"])

        # Prose __bold__ in firstComment rejected
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=url_txt,
                media_path=self.png_path,
                moderator_report=mod_url,
                mode="customScheduled",
                due_at="2026-12-14T16:30:00+03:00",
                first_comment="Ask __bold__ question",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "COPY_VALIDATION_FAILED")

        # 4. --due-at rejected when --mode != customScheduled
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=url_txt,
                media_path=self.png_path,
                moderator_report=mod_url,
                mode="shareNow",
                due_at="2026-12-14T16:30:00+03:00",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "COPY_VALIDATION_FAILED")

        # 5. Truncated 5-byte stub PDF rejected
        stub_pdf = self.tmp / "stub.pdf"
        stub_pdf.write_bytes(b"%PDF-")
        mod_stub = self._write_canonical_report(media_path=stub_pdf, is_pdf=True)
        with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
            universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.PERSONAL_CHANNEL_ID,
                text_file=self.txt_path,
                media_path=stub_pdf,
                moderator_report=mod_stub,
                mode="customScheduled",
                due_at="2026-12-14T12:30:00+03:00",
                mutex_state=self.mutex_path,
                no_live_buffer_mutex=True,
                dry_run=True,
            )
        self.assertEqual(ctx.exception.code, "INVALID_MEDIA_FORMAT")


class TestDriftRemediationsF14(unittest.TestCase):
    """F14: Verify every existing skill & governance remediation."""

    def test_canonical_logo_sha256_across_all_7_locations(self) -> None:
        logo_paths = [
            SKILLS_ROOT / "vtt-brand-rules-benchmark" / "assets" / "vtt_logo_unaltered.png",
            SKILLS_ROOT / "vtt-product-release-intelligence" / "assets" / "vtt_logo_unaltered.png",
            SKILLS_ROOT / "netsec-linkedin-comparator" / "assets" / "vtt_logo_unaltered.png",
            SKILLS_ROOT / "vtt-cyber-intel-90m" / "assets" / "vtt_logo_unaltered.png",
            SKILLS_ROOT / "vtt-personal-ccde-cyber-decks" / "assets" / "vtt_logo_unaltered.png",
            SKILLS_ROOT / "vtt-personal-daily-tech-learning" / "assets" / "vtt_logo_unaltered.png",
            REPO_ROOT / "assets" / "vtt_logo_unaltered.png",
        ]
        for lp in logo_paths:
            self.assertTrue(lp.is_file(), f"Missing logo: {lp}")
            self.assertEqual(_sha256(lp), CANONICAL_LOGO_SHA, f"Logo SHA mismatch: {lp}")

    def test_benchmark_reference_pinned_in_both_skills_and_light_studio(self) -> None:
        for sname in ("vtt-brand-rules-benchmark", "vtt-product-release-intelligence"):
            bp = SKILLS_ROOT / sname / "assets" / "benchmark_reference.png"
            self.assertTrue(bp.is_file(), f"Missing benchmark_reference.png in {sname}")
            self.assertEqual(_sha256(bp), BENCHMARK_SHA)
            res = ecosystem_auditor.audit_light_studio_png(bp, require_benchmark_dims=True)
            self.assertTrue(res["ok"], f"{sname} benchmark failed Light Studio audit: {res}")

    def test_netsec_comparator_cap_50_locked_publish_unlocked_plan(self) -> None:
        pub_script = SKILLS_ROOT / "netsec-linkedin-comparator" / "scripts" / "buffer_queue_publisher.py"
        spec = importlib.util.spec_from_file_location("netsec_pub_mod", pub_script)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.DEFAULT_MAX_SCHEDULED, 50)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            png = _make_light_studio_png(tmp / "c.png")
            txt = tmp / "c.txt"
            txt.write_text("Clean comparison post #VinaysTakeOnTech\n", encoding="utf-8")

            # --publish WITHOUT --moderator-report MUST fail closed with exit 2
            proc = subprocess.run(
                [sys.executable, str(pub_script), "--publish", "--text-file", str(txt), "--image-path", str(png)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("--moderator-report", proc.stderr)

            # --plan works read-only against mock Buffer WITHOUT --moderator-report
            mock = _MockBufferServer()
            try:
                backlog = tmp / "backlog.json"
                backlog.write_text(
                    json.dumps([{"slug": "fw-test", "title": "Firewall A vs B vs C", "vendors": ["A", "B", "C"]}]),
                    encoding="utf-8",
                )
                env = os.environ.copy()
                env["BUFFER_API_KEY"] = "SYNTH_KEY"
                env["BUFFER_GRAPHQL_URL"] = mock.graphql_url
                proc_plan = subprocess.run(
                    [sys.executable, str(pub_script), "--plan", "--backlog", str(backlog)],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc_plan.returncode, 0, proc_plan.stderr)
                plan_data = json.loads(proc_plan.stdout)
                self.assertIn("action", plan_data)
            finally:
                mock.close()

    def test_daily_tech_learning_1630_locked_publish_and_publish_pdf_interop(self) -> None:
        ledger_script = SKILLS_ROOT / "vtt-personal-daily-tech-learning" / "scripts" / "ledger.py"
        spec_l = importlib.util.spec_from_file_location("daily_ledger_mod", ledger_script)
        assert spec_l and spec_l.loader
        mod_l = importlib.util.module_from_spec(spec_l)
        spec_l.loader.exec_module(mod_l)
        with tempfile.TemporaryDirectory() as td:
            empty_ledger = mod_l.load_ledger(Path(td) / "nonexistent.json")
            self.assertEqual(empty_ledger["slot_time_ast"], "16:30")

        pub_script = SKILLS_ROOT / "vtt-personal-daily-tech-learning" / "scripts" / "buffer_publish.py"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            png = _make_light_studio_png(tmp / "d.png")
            txt = tmp / "d.txt"
            txt.write_text("Daily learning explainer #VinaysTakeOnTech\n", encoding="utf-8")

            # Publish WITHOUT --moderator-report MUST exit 2
            proc = subprocess.run(
                [
                    sys.executable,
                    str(pub_script),
                    "--text-file",
                    str(txt),
                    "--image-path",
                    str(png),
                    "--due-at",
                    "2026-12-13T16:30:00+03:00",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("--moderator-report", proc.stderr)

            # --check-slots works read-only against mock Buffer WITHOUT --moderator-report
            mock = _MockBufferServer()
            try:
                env = os.environ.copy()
                env["BUFFER_API_KEY"] = "SYNTH_KEY"
                env["BUFFER_GRAPHQL_URL"] = mock.graphql_url
                proc_slots = subprocess.run(
                    [sys.executable, str(pub_script), "--check-slots", "--horizon-hours", "48"],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc_slots.returncode, 0, proc_slots.stderr)
                slots_data = json.loads(proc_slots.stdout)
                self.assertIn("missing_due_at", slots_data)
                self.assertTrue(all("T16:30:00+03:00" in s for s in slots_data["missing_due_at"]))
            finally:
                mock.close()

        # Verify publish_pdf_post.py import of buffer_publish as bp remains intact
        pdf_pub_script = SKILLS_ROOT / "vtt-personal-ccde-cyber-decks" / "scripts" / "publish_pdf_post.py"
        proc_imp = subprocess.run(
            [
                sys.executable,
                "-c",
                f"import importlib.util; s=importlib.util.spec_from_file_location('pp', '{pdf_pub_script}'); "
                "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
                "assert hasattr(m.bp, '_graphql_request') and hasattr(m.bp, 'BUFFER_UPLOAD_URL')",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_imp.returncode, 0, proc_imp.stderr)

    def test_ccde_decks_no_legacy_1900_checkpoint_and_track3(self) -> None:
        skill_md = (SKILLS_ROOT / "vtt-personal-ccde-cyber-decks" / "SKILL.md").read_text(encoding="utf-8")
        curricula = (SKILLS_ROOT / "vtt-personal-ccde-cyber-decks" / "references" / "curricula.md").read_text(
            encoding="utf-8"
        )
        for text in (skill_md, curricula):
            self.assertNotIn("19:00", text)
            self.assertNotIn("7:00 PM", text)
        self.assertIn("Day 15", curricula)
        self.assertIn("Day 16", curricula)
        self.assertIn("Day 7", curricula)
        self.assertIn("Day 8", curricula)
        self.assertIn("architect_to_cto_curriculum.md", curricula)
        self.assertIn("architect_to_cto_curriculum.md", skill_md)

    def test_iter2_remediations_f14_daily_tech_and_comparator_publishers(self) -> None:
        daily_script = SKILLS_ROOT / "vtt-personal-daily-tech-learning" / "scripts" / "buffer_publish.py"
        comp_script = SKILLS_ROOT / "netsec-linkedin-comparator" / "scripts" / "buffer_queue_publisher.py"
        mock = _MockBufferServer()
        try:
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                png = _make_light_studio_png(tmp / "post.png")
                txt = tmp / "post.txt"
                txt.write_text("Clean technical architecture explainer #VinaysTakeOnTech\n", encoding="utf-8")
                env = os.environ.copy()
                env["BUFFER_API_KEY"] = "SYNTH_KEY"
                env["BUFFER_GRAPHQL_URL"] = mock.graphql_url
                env["BUFFER_TUS_URL"] = mock.tus_url

                def write_mod(name: str, payload: dict[str, Any]) -> Path:
                    p = tmp / name
                    p.write_text(json.dumps(payload, allow_nan=True), encoding="utf-8")
                    return p

                base_mod = {
                    "status": "APPROVED",
                    "automated_pass": True,
                    "visual_moderator_approved": True,
                    "visual_score": 95,
                    "copy_score": 94,
                    "moderator_score": 95,
                    "image_sha256": _sha256(png),
                    "text_sha256": _sha256(txt),
                }
                good_mod = write_mod("good.json", base_mod)

                # 1. Daily tech: --asset-id + --image-path MUST fail closed (exit 2, 0 Buffer requests)
                proc_asset = subprocess.run(
                    [
                        sys.executable,
                        str(daily_script),
                        "--text-file",
                        str(txt),
                        "--image-path",
                        str(png),
                        "--asset-id",
                        "UNMODERATED_EVIL_999",
                        "--moderator-report",
                        str(good_mod),
                        "--due-at",
                        "2026-12-14T16:30:00+03:00",
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc_asset.returncode, 2, proc_asset.stderr)
                self.assertEqual(len(mock.state.tus_uploads), 0)
                self.assertEqual(len(mock.state.created_posts), 0)

                # Programmatic daily create_post: asset_id blocked AND tampered text vs approved text_file blocked
                spec_d = importlib.util.spec_from_file_location("daily_pub_iter2", daily_script)
                assert spec_d and spec_d.loader
                mod_d = importlib.util.module_from_spec(spec_d)
                spec_d.loader.exec_module(mod_d)
                with self.assertRaises(RuntimeError):
                    mod_d.create_post(
                        "SYNTH_KEY",
                        text=txt.read_text(encoding="utf-8"),
                        alt_text="alt",
                        image_path=png,
                        asset_id="UNMODERATED_999",
                        due_at="2026-12-14T16:30:00+03:00",
                        moderator_report_path=good_mod,
                        text_file=txt,
                    )
                with self.assertRaises(RuntimeError):
                    mod_d.create_post(
                        "SYNTH_KEY",
                        text="TAMPERED TEXT #VinaysTakeOnTech",
                        alt_text="alt",
                        image_path=png,
                        due_at="2026-12-14T16:30:00+03:00",
                        moderator_report_path=good_mod,
                        text_file=txt,
                    )
                self.assertEqual(len(mock.state.tus_uploads), 0)
                self.assertEqual(len(mock.state.created_posts), 0)

                # 2. Both daily & comparator reject missing/null/Inf/bool/>100/str scores cleanly with exit 2 (0 tracebacks)
                bad_reports = [
                    ("no_mod_score.json", {k: v for k, v in base_mod.items() if k != "moderator_score"}),
                    ("null_mod_score.json", {**base_mod, "moderator_score": None}),
                    ("null_vis_score.json", {**base_mod, "visual_score": None}),
                    ("inf_vis_score.json", {**base_mod, "visual_score": float("inf")}),
                    ("bool_vis_score.json", {**base_mod, "visual_score": True}),
                    ("over_vis_score.json", {**base_mod, "visual_score": 999}),
                    ("str_vis_score.json", {**base_mod, "visual_score": "95"}),
                ]
                for fname, payload in bad_reports:
                    rp = write_mod(fname, payload)
                    p_d = subprocess.run(
                        [
                            sys.executable,
                            str(daily_script),
                            "--text-file",
                            str(txt),
                            "--image-path",
                            str(png),
                            "--moderator-report",
                            str(rp),
                            "--due-at",
                            "2026-12-14T16:30:00+03:00",
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(p_d.returncode, 2, f"daily {fname}: {p_d.stderr}")
                    self.assertNotIn("Traceback", p_d.stderr)

                    p_c = subprocess.run(
                        [
                            sys.executable,
                            str(comp_script),
                            "--publish",
                            "--text-file",
                            str(txt),
                            "--image-path",
                            str(png),
                            "--moderator-report",
                            str(rp),
                            "--due-at",
                            "2026-12-14T10:30:00+03:00",
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(p_c.returncode, 2, f"comp {fname}: {p_c.stderr}")
                    self.assertNotIn("Traceback", p_c.stderr)

                # 3. Missing text-file / directory report -> clean exit 2 (0 tracebacks)
                p_miss_d = subprocess.run(
                    [
                        sys.executable,
                        str(daily_script),
                        "--text-file",
                        str(tmp / "missing.txt"),
                        "--image-path",
                        str(png),
                        "--moderator-report",
                        str(good_mod),
                        "--due-at",
                        "2026-12-14T16:30:00+03:00",
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(p_miss_d.returncode, 2)
                self.assertNotIn("Traceback", p_miss_d.stderr)

                p_dir_c = subprocess.run(
                    [
                        sys.executable,
                        str(comp_script),
                        "--publish",
                        "--text-file",
                        str(txt),
                        "--image-path",
                        str(png),
                        "--moderator-report",
                        str(tmp),
                        "--due-at",
                        "2026-12-14T10:30:00+03:00",
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(p_dir_c.returncode, 2)
                self.assertNotIn("Traceback", p_dir_c.stderr)

                # 4. Comparator --first-comment rejects >=400 chars and __bold__ (0 Buffer requests)
                for bad_fc in ("A" * 400, "Ask __bold__ question"):
                    p_fc = subprocess.run(
                        [
                            sys.executable,
                            str(comp_script),
                            "--publish",
                            "--text-file",
                            str(txt),
                            "--image-path",
                            str(png),
                            "--moderator-report",
                            str(good_mod),
                            "--due-at",
                            "2026-12-14T10:30:00+03:00",
                            "--first-comment",
                            bad_fc,
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(p_fc.returncode, 2, p_fc.stderr)
                self.assertEqual(len(mock.state.tus_uploads), 0)
                self.assertEqual(len(mock.state.created_posts), 0)

                # 5. Valid comparator publish with 399-char plain-text firstComment succeeds
                p_ok = subprocess.run(
                    [
                        sys.executable,
                        str(comp_script),
                        "--publish",
                        "--text-file",
                        str(txt),
                        "--image-path",
                        str(png),
                        "--moderator-report",
                        str(good_mod),
                        "--due-at",
                        "2026-12-14T10:30:00+03:00",
                        "--first-comment",
                        "A" * 399,
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
                self.assertEqual(len(mock.state.tus_uploads), 1)
                self.assertEqual(len(mock.state.created_posts), 1)
        finally:
            mock.close()

    def test_iter2_remediations_f14_brand_moderated_and_pdf_publishers(self) -> None:
        brand_pub = SKILLS_ROOT / "vtt-brand-rules-benchmark" / "scripts" / "buffer_moderated_publish.py"
        pri_pub = SKILLS_ROOT / "vtt-product-release-intelligence" / "scripts" / "buffer_moderated_publish.py"
        pdf_pub = SKILLS_ROOT / "vtt-personal-ccde-cyber-decks" / "scripts" / "publish_pdf_post.py"
        self.assertEqual(_sha256(brand_pub), _sha256(pri_pub))

        mock = _MockBufferServer()
        try:
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                png = _make_light_studio_png(tmp / "p.png")
                pdf = _make_minimal_pdf(tmp / "d.pdf")
                txt = tmp / "p.txt"
                txt.write_text("Enterprise release intel #VinaysTakeOnTech\n", encoding="utf-8")
                env = os.environ.copy()
                env["BUFFER_API_KEY"] = "SYNTH_KEY"
                env["BUFFER_GRAPHQL_URL"] = mock.graphql_url
                env["BUFFER_TUS_URL"] = mock.tus_url

                # Truthy-string bypass on automated_pass / visual_moderator_approved MUST exit 2 with 0 TUS uploads
                for bad_auto, bad_vis in (("false", "no"), ("true", "true"), (1, 1)):
                    m_png = tmp / "bad_bool_png.json"
                    m_png.write_text(
                        json.dumps(
                            {
                                "status": "APPROVED",
                                "automated_pass": bad_auto,
                                "visual_moderator_approved": bad_vis,
                                "visual_score": 95,
                                "copy_score": 94,
                                "moderator_score": 95,
                                "image_sha256": _sha256(png),
                                "text_sha256": _sha256(txt),
                            }
                        ),
                        encoding="utf-8",
                    )
                    p1 = subprocess.run(
                        [
                            sys.executable,
                            str(brand_pub),
                            "--image-path",
                            str(png),
                            "--text-file",
                            str(txt),
                            "--alt-text",
                            "alt",
                            "--moderator-report",
                            str(m_png),
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(p1.returncode, 2, p1.stderr)
                    self.assertNotIn("Traceback", p1.stderr)

                    m_pdf = tmp / "bad_bool_pdf.json"
                    m_pdf.write_text(
                        json.dumps(
                            {
                                "status": "APPROVED",
                                "automated_pass": bad_auto,
                                "visual_moderator_approved": bad_vis,
                                "pdf_sha256": _sha256(pdf),
                            }
                        ),
                        encoding="utf-8",
                    )
                    p2 = subprocess.run(
                        [
                            sys.executable,
                            str(pdf_pub),
                            "--text-file",
                            str(txt),
                            "--pdf-path",
                            str(pdf),
                            "--doc-title",
                            "Deck",
                            "--due-at",
                            "2026-12-14T20:30:00+03:00",
                            "--moderator-report",
                            str(m_pdf),
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(p2.returncode, 2, p2.stderr)
                    self.assertNotIn("Traceback", p2.stderr)

                # Bad --first-comment MUST fail BEFORE upload_tus / upload_pdf_tus (0 orphan TUS uploads!)
                good_png_mod = tmp / "good_png.json"
                good_png_mod.write_text(
                    json.dumps(
                        {
                            "status": "APPROVED",
                            "automated_pass": True,
                            "visual_moderator_approved": True,
                            "visual_score": 95,
                            "copy_score": 94,
                            "moderator_score": 95,
                            "image_sha256": _sha256(png),
                            "text_sha256": _sha256(txt),
                        }
                    ),
                    encoding="utf-8",
                )
                good_pdf_mod = tmp / "good_pdf.json"
                good_pdf_mod.write_text(
                    json.dumps(
                        {
                            "status": "APPROVED",
                            "automated_pass": True,
                            "visual_moderator_approved": True,
                            "pdf_sha256": _sha256(pdf),
                        }
                    ),
                    encoding="utf-8",
                )
                for bad_fc in ("**bold**", "# Heading", "Ask __bold__ now", "Z" * 400):
                    p_b = subprocess.run(
                        [
                            sys.executable,
                            str(brand_pub),
                            "--image-path",
                            str(png),
                            "--text-file",
                            str(txt),
                            "--alt-text",
                            "alt",
                            "--moderator-report",
                            str(good_png_mod),
                            "--first-comment",
                            bad_fc,
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(p_b.returncode, 2, p_b.stderr)
                    p_p = subprocess.run(
                        [
                            sys.executable,
                            str(pdf_pub),
                            "--text-file",
                            str(txt),
                            "--pdf-path",
                            str(pdf),
                            "--doc-title",
                            "Deck",
                            "--due-at",
                            "2026-12-14T20:30:00+03:00",
                            "--moderator-report",
                            str(good_pdf_mod),
                            "--first-comment",
                            bad_fc,
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(p_p.returncode, 2, p_p.stderr)
                self.assertEqual(len(mock.state.tus_uploads), 0)
                self.assertEqual(len(mock.state.created_posts), 0)

                # Bad moderator_score on publish_pdf_post.py rejected with exit 2 and 0 TUS uploads
                bad_pdf_score = tmp / "bad_pdf_score.json"
                bad_pdf_score.write_text(
                    json.dumps(
                        {
                            "status": "APPROVED",
                            "automated_pass": True,
                            "visual_moderator_approved": True,
                            "moderator_score": 89,
                            "pdf_sha256": _sha256(pdf),
                        }
                    ),
                    encoding="utf-8",
                )
                p_bs = subprocess.run(
                    [
                        sys.executable,
                        str(pdf_pub),
                        "--text-file",
                        str(txt),
                        "--pdf-path",
                        str(pdf),
                        "--doc-title",
                        "Deck",
                        "--due-at",
                        "2026-12-14T20:30:00+03:00",
                        "--moderator-report",
                        str(bad_pdf_score),
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(p_bs.returncode, 2, p_bs.stderr)
                self.assertEqual(len(mock.state.tus_uploads), 0)
        finally:
            mock.close()

    def test_m5_t1_f14_skill_doc_contracts(self) -> None:
        gov = (SKILLS_ROOT / "vtt-benchmark-governance" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Meta-Rule #0", gov)
        self.assertIn("Light Studio Bento", gov)

        comp = (SKILLS_ROOT / "netsec-linkedin-comparator" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Organization.limits.scheduledPosts", comp)
        self.assertIn("5000", comp)
        self.assertIn("dynamic", comp.lower())
        self.assertIn("SHA-256", comp)

        ccde = (SKILLS_ROOT / "vtt-personal-ccde-cyber-decks" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Day 6", ccde)
        self.assertIn("Day 14", ccde)
        self.assertIn("20:30", ccde)
        self.assertIn("Track 3", ccde)

        cyber = (SKILLS_ROOT / "vtt-cyber-intel-90m" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("90", cyber)
        self.assertIn("publish_mutex", cyber)
        self.assertIn("anti-cannibalization", cyber.lower())


class TestSyncAndWorkflowsF15(unittest.TestCase):
    """F15: Byte parity, isolated skill execution, monitor_90m mutex wiring, and 4 GH workflows."""

    def test_byte_parity_compliance_and_cyber_skills(self) -> None:
        pairs = [
            (
                SKILLS_ROOT / "vtt-compliance-audit-gatekeeper" / "scripts" / "ecosystem_auditor.py",
                REPO_ROOT / "command_center" / "compliance" / "ecosystem_auditor.py",
            ),
            (
                SKILLS_ROOT / "vtt-compliance-audit-gatekeeper" / "scripts" / "universal_locked_publish.py",
                REPO_ROOT / "command_center" / "compliance" / "universal_locked_publish.py",
            ),
            (
                SKILLS_ROOT / "vtt-compliance-audit-gatekeeper" / "scripts" / "buffer_client.py",
                REPO_ROOT / "command_center" / "pm" / "buffer_client.py",
            ),
            (
                SKILLS_ROOT / "vtt-compliance-audit-gatekeeper" / "scripts" / "publish_mutex.py",
                REPO_ROOT / "command_center" / "pm" / "publish_mutex.py",
            ),
            (
                SKILLS_ROOT / "vtt-cyber-intel-90m" / "scripts" / "monitor_90m.py",
                REPO_ROOT / "monitor_90m.py",
            ),
            (
                SKILLS_ROOT / "vtt-cyber-intel-90m" / "scripts" / "render_bento.py",
                REPO_ROOT / "render_bento.py",
            ),
            (
                SKILLS_ROOT / "vtt-cyber-intel-90m" / "scripts" / "buffer_publish.py",
                REPO_ROOT / "buffer_publish.py",
            ),
            (
                SKILLS_ROOT / "vtt-cyber-intel-90m" / "scripts" / "vtt-cyber-monitor.yml",
                REPO_ROOT / ".github" / "workflows" / "vtt-cyber-monitor.yml",
            ),
        ]
        for sp, rp in pairs:
            self.assertTrue(sp.is_file(), f"Missing skill file: {sp}")
            self.assertTrue(rp.is_file(), f"Missing repo file: {rp}")
            self.assertEqual(_sha256(sp), _sha256(rp), f"Byte mismatch: {sp} != {rp}")

    def test_isolated_python_i_execution_from_tmp(self) -> None:
        clean_env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
        for script_name in ("ecosystem_auditor.py", "universal_locked_publish.py"):
            spath = SKILLS_ROOT / "vtt-compliance-audit-gatekeeper" / "scripts" / script_name
            proc = subprocess.run(
                [sys.executable, "-I", str(spath), "--help"],
                cwd="/tmp",
                env=clean_env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"Isolated -I failed for {script_name}: {proc.stderr}")

    def test_monitor_90m_mutex_wiring_and_four_workflows(self) -> None:
        monitor_src = (REPO_ROOT / "monitor_90m.py").read_text(encoding="utf-8")
        self.assertIn("def _load_publish_mutex", monitor_src)
        self.assertIn("check_publish_allowed", monitor_src)
        self.assertIn("record_publish", monitor_src)
        self.assertIn("channel_mutex_blocked", monitor_src)

        wf_dir = REPO_ROOT / ".github" / "workflows"
        expected_wfs = {
            "vtt-cyber-monitor.yml": ("MIN_SCORE", "'90'", "7 */3 * * *"),
            "vtt-pm-watchdog.yml": ("15 */4 * * *", "command_center.pm.runway_watchdog", "command_center.compliance.ecosystem_auditor"),
            "vtt-analytics-sync.yml": ("25 2 * * *", "command_center.analytics.harvest_metrics", "growth_tracker status"),
            "vtt-golden-hour-radar.yml": ("20 */2 * * *", "command_center.golden_hour.golden_hour_radar", "default: false"),
        }
        for wf_name, required_tokens in expected_wfs.items():
            wf_path = wf_dir / wf_name
            self.assertTrue(wf_path.is_file(), f"Missing workflow: {wf_name}")
            content = wf_path.read_text(encoding="utf-8")
            self.assertIn("secrets.BUFFER_API_KEY", content)
            self.assertIn("concurrency:", content)
            self.assertIn("cancel-in-progress: false", content)
            self.assertIn("contents: write", content)
            for tok in required_tokens:
                self.assertIn(tok, content, f"{wf_name} missing token {tok!r}")

    def test_iter2_remediations_f15_workflows_and_11_parity_pairs(self) -> None:
        wf_dir = REPO_ROOT / ".github" / "workflows"

        # 1. vtt-golden-hour-radar.yml reads active_posts / active_post_count & uses Bash array
        gh_wf = (wf_dir / "vtt-golden-hour-radar.yml").read_text(encoding="utf-8")
        self.assertIn('data.get("active_posts")', gh_wf)
        self.assertIn('data.get("active_post_count"', gh_wf)
        self.assertIn('ARGS=(--window-min "${WINDOW_MIN}"', gh_wf)
        self.assertIn('"${ARGS[@]}"', gh_wf)
        pack_path = REPO_ROOT / "state" / "golden_hour_pack.json"
        if pack_path.is_file():
            pack = json.loads(pack_path.read_text(encoding="utf-8"))
            sent_posts = pack.get("active_posts") or pack.get("newly_sent_posts") or pack.get("active_golden_hour_posts") or []
            active_count = pack.get("active_post_count", len(sent_posts))
            self.assertEqual(active_count, len(pack.get("active_posts", [])))

        # 2. vtt-pm-watchdog.yml fixes scheduled PROMOTE_STAGING & captures compliance_audit exit code before final gate
        pm_wf = (wf_dir / "vtt-pm-watchdog.yml").read_text(encoding="utf-8")
        self.assertIn(
            "PROMOTE_STAGING: ${{ github.event_name == 'schedule' || inputs.promote_staging == true }}",
            pm_wf,
        )
        self.assertNotIn("inputs.promote_staging != false", pm_wf)
        self.assertIn("id: compliance_audit", pm_wf)
        self.assertIn('echo "exit_code=${ec}" >> "${GITHUB_OUTPUT}"', pm_wf)
        self.assertIn("if: steps.compliance_audit.outputs.exit_code != '0'", pm_wf)
        self.assertLess(
            pm_wf.index("Generate Executive Command Center Dashboard"),
            pm_wf.index("Enforce Compliance Audit Exit Gate"),
        )
        self.assertLess(
            pm_wf.index("Commit and push updated PM state"),
            pm_wf.index("Enforce Compliance Audit Exit Gate"),
        )

        # 3. vtt-analytics-sync.yml uses Bash array
        an_wf = (wf_dir / "vtt-analytics-sync.yml").read_text(encoding="utf-8")
        self.assertIn("ARGS=(--state state/growth_kpi.json)", an_wf)
        self.assertIn('"${ARGS[@]}"', an_wf)

        # 4. Brand-rules <-> Product-release-intelligence 3 parity pairs (completes all 11 pairs)
        for rel in (
            "scripts/buffer_moderated_publish.py",
            "references/user_rules_benchmark.md",
            "assets/benchmark_reference.png",
        ):
            a = SKILLS_ROOT / "vtt-brand-rules-benchmark" / rel
            b = SKILLS_ROOT / "vtt-product-release-intelligence" / rel
            self.assertTrue(a.is_file() and b.is_file())
            self.assertEqual(_sha256(a), _sha256(b), f"Parity drift: {rel}")


class TestF19ProducersComplianceAndParity(unittest.TestCase):
    """F19 integration & compliance tests: universal_locked_publish, buffer_publish, monitor_90m, buffer_moderated_publish & auditor."""

    def _create_sealed_company_bundle(
        self,
        root: Path,
        *,
        headline: str = "Arista Unveils 800G AI Spine Fabric GA Release",
        url: str = "https://arista.com/en/news/800g-spine-ga-2026",
    ) -> tuple[Path, Path, Path]:
        png = _make_light_studio_png(root / "infographic.png")
        txt = root / "post.txt"
        txt.write_text(
            f"{headline}\n\n"
            f"Verified primary release notes for CIOs and network architects across Qatar and the GCC.\n"
            f"Primary Source: {url}\n"
            f"@AristaNetworks #VinaysTakeOnTech #AINetworking\n",
            encoding="utf-8",
        )
        rep = root / "mod_report.json"
        rep.write_text(
            json.dumps(
                {
                    "status": "APPROVED",
                    "automated_pass": True,
                    "visual_moderator_approved": True,
                    "visual_score": 96,
                    "copy_score": 95,
                    "moderator_score": 96,
                    "layout_issues": [],
                    "copy_issues": [],
                    "image_sha256": _sha256(png),
                    "text_sha256": _sha256(txt),
                }
            ),
            encoding="utf-8",
        )
        return png, txt, rep

    def test_f19_universal_locked_publish_lane_auto_defer_and_hard_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as td, _MockBufferServer() as srv:
            root = Path(td)
            png, txt, rep = self._create_sealed_company_bundle(root)
            mutex_state = root / "publish_mutex.json"
            client = buffer_client.BufferClient(
                api_key="TEST_F19_KEY",
                graphql_url=srv.graphql_url,
                tus_url=srv.tus_url,
            )
            # 10:00 AST (07:00Z) is inside 10:30 AST Comparator blackout
            blackout_utc = buffer_client.parse_iso_datetime("2026-12-13T07:00:00Z")
            assert blackout_utc is not None

            # 1) With lane="product_release" WITHOUT auto_defer -> raises MUTEX_BLOCKED with DEFER_TO_SLOT metadata
            with self.assertRaises(universal_locked_publish.GateRejectionError) as ctx:
                universal_locked_publish.run_locked_publish(
                    channel_id=buffer_client.COMPANY_CHANNEL_ID,
                    text_file=txt,
                    media_path=png,
                    moderator_report=rep,
                    mode="shareNow",
                    first_comment="How are your DC teams planning 800G fabric upgrades?",
                    mutex_state=mutex_state,
                    now_utc=blackout_utc,
                    no_live_buffer_mutex=True,
                    dry_run=True,
                    client=client,
                    lane="product_release",
                    auto_defer=False,
                )
            self.assertEqual(ctx.exception.code, "MUTEX_BLOCKED")
            ms = ctx.exception.extra["mutex_status"]
            self.assertEqual(ms["status"], "DEFER_TO_SLOT")
            self.assertEqual(ms["recommended_slot_ast"], "2026-12-13T13:00:00+03:00")

            # 2) With lane="product_release" + auto_defer=True + dry_run=True -> upgrades cleanly with ZERO mutations/writes
            dry_res = universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.COMPANY_CHANNEL_ID,
                text_file=txt,
                media_path=png,
                moderator_report=rep,
                mode="shareNow",
                first_comment="How are your DC teams planning 800G fabric upgrades?",
                mutex_state=mutex_state,
                now_utc=blackout_utc,
                no_live_buffer_mutex=True,
                dry_run=True,
                client=client,
                lane="product_release",
                auto_defer=True,
            )
            self.assertTrue(dry_res["ok"])
            self.assertTrue(dry_res["dry_run"])
            self.assertEqual(dry_res["mode"], "customScheduled")
            self.assertEqual(dry_res["requested_mode"], "shareNow")
            self.assertTrue(dry_res["deferred_to_slot"])
            self.assertEqual(dry_res["due_at"], "2026-12-13T10:00:00Z")
            self.assertEqual(len(srv.state.tus_uploads), 0)
            self.assertEqual(len(srv.state.created_posts), 0)
            self.assertFalse(mutex_state.exists())

            # 3) Live mock publish with auto_defer=True -> TUS + createPost customScheduled + firstComment + ledger recorded
            live_res = universal_locked_publish.run_locked_publish(
                channel_id=buffer_client.COMPANY_CHANNEL_ID,
                text_file=txt,
                media_path=png,
                moderator_report=rep,
                mode="shareNow",
                first_comment="How are your DC teams planning 800G fabric upgrades?",
                mutex_state=mutex_state,
                now_utc=blackout_utc,
                no_live_buffer_mutex=True,
                wait_delivery=True,
                dry_run=False,
                client=client,
                lane="product_release",
                auto_defer=True,
            )
            self.assertTrue(live_res["ok"])
            self.assertEqual(live_res["mode"], "customScheduled")
            self.assertTrue(live_res["deferred_to_slot"])
            self.assertEqual(live_res["due_at"], "2026-12-13T10:00:00Z")
            self.assertIsNone(live_res["delivery"])  # skipped wait_delivery poll on customScheduled!
            self.assertEqual(len(srv.state.tus_uploads), 1)
            self.assertEqual(len(srv.state.created_posts), 1)
            created_inp = srv.state.created_posts[0]["input"]
            self.assertEqual(created_inp["mode"], "customScheduled")
            self.assertEqual(created_inp["dueAt"], "2026-12-13T10:00:00Z")
            self.assertEqual(
                created_inp["metadata"]["linkedin"]["firstComment"],
                "How are your DC teams planning 800G fabric upgrades?",
            )
            saved_ledger = json.loads(mutex_state.read_text(encoding="utf-8"))
            self.assertEqual(saved_ledger["entries"][0]["lane"], "product_release")
            self.assertEqual(saved_ledger["entries"][0]["mode"], "customScheduled")
            self.assertEqual(saved_ledger["entries"][0]["published_at_utc"], "2026-12-13T10:00:00Z")

            # 4) Duplicate URL with auto_defer=True -> STILL hard BLOCKED with 0 new mutations!
            with self.assertRaises(universal_locked_publish.GateRejectionError) as dup_ctx:
                universal_locked_publish.run_locked_publish(
                    channel_id=buffer_client.COMPANY_CHANNEL_ID,
                    text_file=txt,
                    media_path=png,
                    moderator_report=rep,
                    mode="shareNow",
                    mutex_state=mutex_state,
                    now_utc=blackout_utc,
                    no_live_buffer_mutex=True,
                    dry_run=False,
                    client=client,
                    lane="product_release",
                    auto_defer=True,
                )
            self.assertEqual(dup_ctx.exception.code, "MUTEX_BLOCKED")
            self.assertEqual(dup_ctx.exception.extra["mutex_status"]["block_category"], "DUPLICATE")
            self.assertEqual(len(srv.state.tus_uploads), 1)
            self.assertEqual(len(srv.state.created_posts), 1)

    def test_f19_buffer_publish_env_urls_and_first_comment_validation(self) -> None:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        import buffer_publish as root_bp

        with tempfile.TemporaryDirectory() as td, _MockBufferServer() as srv:
            png = _make_light_studio_png(Path(td) / "bento.png", width=600, height=750)
            old_gql = os.environ.get("BUFFER_GRAPHQL_URL")
            old_tus = os.environ.get("BUFFER_TUS_URL")
            try:
                os.environ["BUFFER_GRAPHQL_URL"] = srv.graphql_url
                os.environ["BUFFER_TUS_URL"] = srv.tus_url

                # Reject raw Markdown firstComment BEFORE any TUS upload
                with self.assertRaises(ValueError):
                    root_bp.create_post(
                        "TEST_BP_KEY",
                        text="Plain LinkedIn post body #VinaysTakeOnTech",
                        alt_text="Alt text",
                        image_path=png,
                        mode="customScheduled",
                        due_at="2026-12-13T10:00:00Z",
                        first_comment="**Bold Markdown** is forbidden",
                    )
                self.assertEqual(len(srv.state.tus_uploads), 0)

                # Valid plain-text firstComment attaches metadata.linkedin.firstComment
                res = root_bp.create_post(
                    "TEST_BP_KEY",
                    text="Plain LinkedIn post body #VinaysTakeOnTech",
                    alt_text="Alt text",
                    image_path=png,
                    mode="customScheduled",
                    due_at="2026-12-13T10:00:00Z",
                    first_comment="Primary advisory: https://cisa.gov/kev/12345 — how fast is your team patching?",
                )
                self.assertTrue(res["ok"])
                self.assertTrue(res["first_comment_attached"])
                self.assertEqual(len(srv.state.tus_uploads), 1)
                self.assertEqual(len(srv.state.created_posts), 1)
                inp = srv.state.created_posts[0]["input"]
                self.assertEqual(inp["mode"], "customScheduled")
                self.assertEqual(inp["dueAt"], "2026-12-13T10:00:00Z")
                self.assertIn("firstComment", inp["metadata"]["linkedin"])
            finally:
                if old_gql is None:
                    os.environ.pop("BUFFER_GRAPHQL_URL", None)
                else:
                    os.environ["BUFFER_GRAPHQL_URL"] = old_gql
                if old_tus is None:
                    os.environ.pop("BUFFER_TUS_URL", None)
                else:
                    os.environ["BUFFER_TUS_URL"] = old_tus

    def test_f19_monitor_90m_defer_to_slot_schedules_with_first_comment_and_records_mutex(self) -> None:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        import monitor_90m

        with tempfile.TemporaryDirectory() as td, _MockBufferServer() as srv:
            tmp = Path(td)
            # Build a genuine qualifying IntelItem (>= 90/100)
            from datetime import datetime, timezone

            now_utc = datetime(2026, 12, 13, 7, 15, tzinfo=timezone.utc)  # 10:15 AST (Comparator blackout!)
            item = monitor_90m.IntelItem(
                uid="cisa-kev-cve-2026-99101",
                source="CISA KEV",
                title="CISA KEV Adds Cisco IOS XE Zero-Day CVE-2026-99101 Under Active Exploitation",
                url="https://www.cisa.gov/known-exploited-vulnerabilities-catalog?cve=CVE-2026-99101",
                published_at=datetime(2026, 12, 13, 6, 45, tzinfo=timezone.utc),
                published_is_date_only=False,
                summary=(
                    "CISA added CVE-2026-99101 affecting Cisco IOS XE enterprise routers and firewalls "
                    "to the Known Exploited Vulnerabilities catalog due to confirmed ransomware and APT "
                    "active exploitation requiring urgent patching and network segmentation."
                ),
                severity="CRITICAL",
                cves=["CVE-2026-99101"],
                vendor="Cisco",
                actively_exploited=True,
                ransomware_linked=True,
                domain="cybersecurity",
                raw_meta={"due_date": "2026-12-20", "forensic_triage": "Yes"},
            )
            fake_telemetry = {f"src_{i}": {"status": "ok", "fetched": 1} for i in range(5)}

            def _fake_render(payload: dict[str, Any], out_path: Path, logo_path: Path | None = None) -> Path:
                return _make_light_studio_png(out_path, width=600, height=750)

            poll_called = {"count": 0}

            def _fail_if_polled(*args: Any, **kwargs: Any) -> dict[str, Any]:
                poll_called["count"] += 1
                raise AssertionError("wait_for_post_delivery MUST NOT be called when deferred to customScheduled!")

            # Patch monitor_90m paths & scanner/renderer to temp dir + mock Buffer
            orig_attrs = {
                "REPO_ROOT": monitor_90m.REPO_ROOT,
                "LEDGER_PATH": monitor_90m.LEDGER_PATH,
                "REPORT_PATH": monitor_90m.REPORT_PATH,
                "ASSETS_OUT_DIR": monitor_90m.ASSETS_OUT_DIR,
                "MUTEX_STATE_PATH": monitor_90m.MUTEX_STATE_PATH,
                "scan_all_sources": monitor_90m.scan_all_sources,
                "render_bento_png": monitor_90m.render_bento_png,
            }
            orig_wait = monitor_90m.buffer_publish.wait_for_post_delivery
            orig_env = {k: os.environ.get(k) for k in ("BUFFER_API_KEY", "BUFFER_GRAPHQL_URL", "BUFFER_TUS_URL")}
            try:
                monitor_90m.REPO_ROOT = tmp
                monitor_90m.LEDGER_PATH = tmp / "ledger.json"
                monitor_90m.REPORT_PATH = tmp / "last_run_report.json"
                monitor_90m.ASSETS_OUT_DIR = tmp / "published_assets"
                monitor_90m.MUTEX_STATE_PATH = tmp / "state" / "publish_mutex.json"
                monitor_90m.scan_all_sources = lambda: ([item], fake_telemetry)  # type: ignore[assignment]
                monitor_90m.render_bento_png = _fake_render  # type: ignore[assignment]
                monitor_90m.buffer_publish.wait_for_post_delivery = _fail_if_polled  # type: ignore[assignment]

                os.environ["BUFFER_API_KEY"] = "TEST_M90_KEY"
                os.environ["BUFFER_GRAPHQL_URL"] = srv.graphql_url
                os.environ["BUFFER_TUS_URL"] = srv.tus_url

                args = monitor_90m.parse_args(
                    [
                        "--mode",
                        "shareNow",
                        "--lane",
                        "cyber_intel",
                        "--min-score",
                        "90",
                        "--now-utc",
                        "2026-12-13T07:15:00Z",
                    ]
                )
                report = monitor_90m.run_monitor(args)
                self.assertEqual(report["status"], "scheduled_deferred")
                self.assertEqual(poll_called["count"], 0)
                pub = report["published"]
                self.assertTrue(pub["deferred_to_slot"])
                self.assertEqual(pub["lane"], "cyber_intel")
                self.assertEqual(pub["buffer_mode"], "customScheduled")
                self.assertEqual(pub["due_at"], "2026-12-13T10:00:00Z")
                self.assertEqual(pub["recommended_slot_ast"], "2026-12-13T13:00:00+03:00")
                self.assertTrue(pub["first_comment_attached"])
                self.assertLess(len(pub["first_comment"]), 400)
                self.assertNotIn("**", pub["first_comment"])

                self.assertEqual(len(srv.state.tus_uploads), 1)
                self.assertEqual(len(srv.state.created_posts), 1)
                inp = srv.state.created_posts[0]["input"]
                self.assertEqual(inp["mode"], "customScheduled")
                self.assertEqual(inp["dueAt"], "2026-12-13T10:00:00Z")
                self.assertIn("firstComment", inp["metadata"]["linkedin"])

                mutex_data = json.loads((tmp / "state" / "publish_mutex.json").read_text(encoding="utf-8"))
                self.assertEqual(len(mutex_data["entries"]), 1)
                self.assertEqual(mutex_data["entries"][0]["lane"], "cyber_intel")
                self.assertEqual(mutex_data["entries"][0]["mode"], "customScheduled")
                self.assertEqual(mutex_data["entries"][0]["published_at_utc"], "2026-12-13T10:00:00Z")
            finally:
                for k, v in orig_attrs.items():
                    setattr(monitor_90m, k, v)
                monitor_90m.buffer_publish.wait_for_post_delivery = orig_wait
                for k, v in orig_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_f19_buffer_moderated_publish_lane_auto_defer_and_duplicate_block(self) -> None:
        pri_pub = SKILLS_ROOT / "vtt-product-release-intelligence" / "scripts" / "buffer_moderated_publish.py"
        brand_pub = SKILLS_ROOT / "vtt-brand-rules-benchmark" / "scripts" / "buffer_moderated_publish.py"
        self.assertEqual(_sha256(pri_pub), _sha256(brand_pub))

        with tempfile.TemporaryDirectory() as td, _MockBufferServer() as srv:
            root = Path(td)
            png, txt, rep = self._create_sealed_company_bundle(
                root,
                headline="NVIDIA Spectrum-X 800G Ethernet Fabric Reaches GA",
                url="https://nvidia.com/en-us/networking/spectrum-x-800g-ga",
            )
            mutex_state = root / "publish_mutex.json"
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": "/tmp",
                "BUFFER_API_KEY": "TEST_PRI_KEY",
                "BUFFER_GRAPHQL_URL": srv.graphql_url,
                "BUFFER_TUS_URL": srv.tus_url,
            }

            # 1) During 10:15 AST blackout with --lane product_release --auto-defer -> schedules at 13:00 AST + firstComment
            p1 = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(pri_pub),
                    "--image-path",
                    str(png),
                    "--text-file",
                    str(txt),
                    "--alt-text",
                    "NVIDIA Spectrum-X 800G Infographic",
                    "--moderator-report",
                    str(rep),
                    "--channel-id",
                    buffer_client.COMPANY_CHANNEL_ID,
                    "--mode",
                    "shareNow",
                    "--lane",
                    "product_release",
                    "--auto-defer",
                    "--mutex-state",
                    str(mutex_state),
                    "--now-utc",
                    "2026-12-13T07:15:00Z",
                    "--no-live-buffer-mutex",
                    "--first-comment",
                    "Are your AI clusters moving to Spectrum-X Ethernet or staying on InfiniBand?",
                    "--wait-delivery",
                ],
                cwd="/tmp",
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p1.returncode, 0, f"stdout={p1.stdout} stderr={p1.stderr}")
            out1 = json.loads(p1.stdout)
            self.assertTrue(out1["ok"])
            self.assertTrue(out1["deferred_to_slot"])
            self.assertEqual(out1["mode"], "customScheduled")
            self.assertEqual(out1["due_at"], "2026-12-13T10:00:00Z")
            self.assertEqual(len(srv.state.tus_uploads), 1)
            self.assertEqual(len(srv.state.created_posts), 1)
            self.assertEqual(srv.state.created_posts[0]["input"]["mode"], "customScheduled")
            self.assertEqual(
                srv.state.created_posts[0]["input"]["metadata"]["linkedin"]["firstComment"],
                "Are your AI clusters moving to Spectrum-X Ethernet or staying on InfiniBand?",
            )

            # 2) Same URL re-submitted with --lane product_release --auto-defer -> exit 2, ZERO new uploads!
            p2 = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(pri_pub),
                    "--image-path",
                    str(png),
                    "--text-file",
                    str(txt),
                    "--alt-text",
                    "NVIDIA Spectrum-X 800G Infographic",
                    "--moderator-report",
                    str(rep),
                    "--channel-id",
                    buffer_client.COMPANY_CHANNEL_ID,
                    "--mode",
                    "shareNow",
                    "--lane",
                    "product_release",
                    "--auto-defer",
                    "--mutex-state",
                    str(mutex_state),
                    "--now-utc",
                    "2026-12-13T07:15:00Z",
                    "--no-live-buffer-mutex",
                ],
                cwd="/tmp",
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p2.returncode, 2)
            err2 = json.loads(p2.stderr)
            self.assertEqual(err2["code"], "MUTEX_BLOCKED")
            self.assertEqual(err2["mutex_status"]["block_category"], "DUPLICATE")
            self.assertEqual(len(srv.state.tus_uploads), 1)
            self.assertEqual(len(srv.state.created_posts), 1)

    def test_f19_ecosystem_auditor_guarded_pm_and_brand_pri_parity(self) -> None:
        # 1) Real ecosystem offline audit MUST be CLEAN with 16 sync pairs checked
        real_report = ecosystem_auditor.run_ecosystem_audit(
            skills_dir=SKILLS_ROOT,
            repo_dir=REPO_ROOT,
            check_live_buffer=False,
        )
        self.assertEqual(real_report["overall_status"], "CLEAN", json.dumps(real_report["drift_issues"], indent=2))
        self.assertEqual(real_report["checks"]["repo_workflow_sync"]["sync_pairs_checked"], 16)

        # 2) Synthetic tree with drifted vtt-program-manager/scripts/publish_mutex.py MUST be flagged
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sdir = root / "skills"
            rdir = root / "repo"
            (sdir / "vtt-program-manager" / "scripts").mkdir(parents=True)
            (rdir / "command_center" / "pm").mkdir(parents=True)
            (rdir / ".github" / "workflows").mkdir(parents=True)
            for wf in ecosystem_auditor.REQUIRED_WORKFLOWS:
                (rdir / ".github" / "workflows" / wf).write_text("MIN_SCORE: '90'\n", encoding="utf-8")
            (sdir / "vtt-program-manager" / "scripts" / "publish_mutex.py").write_text("# drifted\n", encoding="utf-8")
            (rdir / "command_center" / "pm" / "publish_mutex.py").write_text("# canonical\n", encoding="utf-8")

            drift_report = ecosystem_auditor.run_ecosystem_audit(
                skills_dir=sdir,
                repo_dir=rdir,
                check_live_buffer=False,
            )
            self.assertEqual(drift_report["overall_status"], "VIOLATIONS_FOUND")
            self.assertTrue(
                any("vtt-program-manager/scripts/publish_mutex.py" in d["message"] for d in drift_report["drift_issues"])
            )

    def test_f19_auto_defer_without_lane_preserves_inferred_lane_quota_and_unclassified_safe(self) -> None:
        pri_pub = SKILLS_ROOT / "vtt-product-release-intelligence" / "scripts" / "buffer_moderated_publish.py"
        ulp_skill = SKILLS_ROOT / "vtt-compliance-audit-gatekeeper" / "scripts" / "universal_locked_publish.py"
        ulp_repo = REPO_ROOT / "command_center" / "compliance" / "universal_locked_publish.py"
        self.assertEqual(_sha256(ulp_repo), _sha256(ulp_skill))

        def _make_custom_bundle(root: Path, slug: str, body: str) -> tuple[Path, Path, Path]:
            sub = root / slug
            sub.mkdir(parents=True, exist_ok=True)
            png = _make_light_studio_png(sub / "card.png", width=600, height=750)
            txt = sub / "post.txt"
            txt.write_text(body, encoding="utf-8")
            rep = sub / "mod_report.json"
            rep.write_text(
                json.dumps(
                    {
                        "status": "APPROVED",
                        "automated_pass": True,
                        "visual_moderator_approved": True,
                        "visual_score": 96,
                        "copy_score": 95,
                        "moderator_score": 96,
                        "layout_issues": [],
                        "copy_issues": [],
                        "image_sha256": _sha256(png),
                        "text_sha256": _sha256(txt),
                    }
                ),
                encoding="utf-8",
            )
            return png, txt, rep

        body1 = (
            "Enterprise Campus Architecture Modernization Brief\n\n"
            "Vendor announces General Availability of Wi-Fi 7 hardware and 800G silicon.\n\n"
            "Primary Source: https://vendor.example.com/brief-alpha\n#VinaysTakeOnTech\n"
        )
        body2 = (
            "Regional Cloud Core Expansion Operational Review\n\n"
            "Vendor unveils new cloud region data center hardware roadmap and firmware release.\n\n"
            "Primary Source: https://vendor.example.com/brief-beta\n#VinaysTakeOnTech\n"
        )
        body3 = (
            "Arista 7800R4 Spine Platform GA Launch\n\n"
            "General availability of 800G spine hardware.\n\n"
            "Primary Source: https://arista.example.com/7800r4-ga\n#VinaysTakeOnTech\n"
        )
        body_unclassified = (
            "Quarterly Engineering Leadership Reflections\n\n"
            "Key takeaways on mentoring cross-functional architecture teams across GCC enterprises.\n\n"
            "Primary Source: https://leadership.example.com/notes-q4\n#VinaysTakeOnTech\n"
        )

        # 1) universal_locked_publish.py: 2x --auto-defer (no --lane) + 3rd --lane product_release MUST hit DAILY_CAP (exit 2)
        with tempfile.TemporaryDirectory() as td, _MockBufferServer() as srv:
            root = Path(td)
            p1, t1, r1 = _make_custom_bundle(root, "b1", body1)
            p2, t2, r2 = _make_custom_bundle(root, "b2", body2)
            p3, t3, r3 = _make_custom_bundle(root, "b3", body3)
            pu, tu, ru = _make_custom_bundle(root, "bu", body_unclassified)
            mutex_state = root / "ulp_mutex.json"
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": "/tmp",
                "BUFFER_API_KEY": "TEST_ULP_C2_KEY",
                "BUFFER_GRAPHQL_URL": srv.graphql_url,
                "BUFFER_TUS_URL": srv.tus_url,
            }

            # Dry-run without --lane reports resolved lane="product_release"
            dry = subprocess.run(
                [
                    sys.executable, "-I", str(ulp_skill),
                    "--channel-id", buffer_client.COMPANY_CHANNEL_ID,
                    "--text-file", str(t1), "--media-path", str(p1), "--moderator-report", str(r1),
                    "--mode", "shareNow", "--auto-defer", "--dry-run",
                    "--mutex-state", str(mutex_state), "--now-utc", "2026-12-08T07:00:00Z",
                    "--no-live-buffer-mutex",
                ],
                cwd="/tmp", env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertEqual(json.loads(dry.stdout)["lane"], "product_release")
            self.assertEqual(len(srv.state.tus_uploads), 0)

            for idx, (png, txt, rep, ts) in enumerate(((p1, t1, r1, "2026-12-08T07:00:00Z"), (p2, t2, r2, "2026-12-08T07:10:00Z")), 1):
                proc = subprocess.run(
                    [
                        sys.executable, "-I", str(ulp_skill),
                        "--channel-id", buffer_client.COMPANY_CHANNEL_ID,
                        "--text-file", str(txt), "--media-path", str(png), "--moderator-report", str(rep),
                        "--mode", "shareNow", "--auto-defer",
                        "--mutex-state", str(mutex_state), "--now-utc", ts,
                        "--no-live-buffer-mutex",
                    ],
                    cwd="/tmp", env=env, capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 0, f"ULP run {idx} failed: {proc.stdout} {proc.stderr}")
                out = json.loads(proc.stdout)
                self.assertEqual(out["lane"], "product_release")
                self.assertEqual(out["mutex_recorded"]["recorded"]["lane"], "product_release")

            # 3rd product_release on same AST day MUST hard-block with DAILY_CAP (exit 2, 0 new mutations)
            proc3 = subprocess.run(
                [
                    sys.executable, "-I", str(ulp_skill),
                    "--channel-id", buffer_client.COMPANY_CHANNEL_ID,
                    "--text-file", str(t3), "--media-path", str(p3), "--moderator-report", str(r3),
                    "--mode", "shareNow", "--lane", "product_release", "--auto-defer",
                    "--mutex-state", str(mutex_state), "--now-utc", "2026-12-08T07:20:00Z",
                    "--no-live-buffer-mutex",
                ],
                cwd="/tmp", env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc3.returncode, 2, f"Expected exit 2 DAILY_CAP, got {proc3.returncode}: {proc3.stdout} {proc3.stderr}")
            err3 = json.loads(proc3.stderr)
            self.assertEqual(err3["code"], "MUTEX_BLOCKED")
            self.assertEqual(err3["mutex_status"]["block_category"], "DAILY_CAP")
            self.assertEqual(len(srv.state.tus_uploads), 2)
            self.assertEqual(len(srv.state.created_posts), 2)

            # Unclassified generic post with --auto-defer (no --lane) MUST succeed without ValueError
            unclass_mutex = root / "ulp_unclass_mutex.json"
            proc_u = subprocess.run(
                [
                    sys.executable, "-I", str(ulp_skill),
                    "--channel-id", buffer_client.COMPANY_CHANNEL_ID,
                    "--text-file", str(tu), "--media-path", str(pu), "--moderator-report", str(ru),
                    "--mode", "shareNow", "--auto-defer",
                    "--mutex-state", str(unclass_mutex), "--now-utc", "2026-12-08T07:00:00Z",
                    "--no-live-buffer-mutex",
                ],
                cwd="/tmp", env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc_u.returncode, 0, f"ULP unclassified failed: {proc_u.stdout} {proc_u.stderr}")
            out_u = json.loads(proc_u.stdout)
            self.assertIsNone(out_u["lane"])
            self.assertIsNone(out_u["mutex_recorded"]["recorded"]["lane"])

        # 2) buffer_moderated_publish.py: same 3-post sequence + unclassified post safety
        with tempfile.TemporaryDirectory() as td, _MockBufferServer() as srv:
            root = Path(td)
            p1, t1, r1 = _make_custom_bundle(root, "b1", body1)
            p2, t2, r2 = _make_custom_bundle(root, "b2", body2)
            p3, t3, r3 = _make_custom_bundle(root, "b3", body3)
            pu, tu, ru = _make_custom_bundle(root, "bu", body_unclassified)
            mutex_state = root / "pri_mutex.json"
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": "/tmp",
                "BUFFER_API_KEY": "TEST_PRI_C2_KEY",
                "BUFFER_GRAPHQL_URL": srv.graphql_url,
                "BUFFER_TUS_URL": srv.tus_url,
            }

            for idx, (png, txt, rep, ts) in enumerate(((p1, t1, r1, "2026-12-08T07:00:00Z"), (p2, t2, r2, "2026-12-08T07:10:00Z")), 1):
                proc = subprocess.run(
                    [
                        sys.executable, "-I", str(pri_pub),
                        "--image-path", str(png), "--text-file", str(txt),
                        "--alt-text", f"Product infographic {idx}", "--moderator-report", str(rep),
                        "--channel-id", buffer_client.COMPANY_CHANNEL_ID,
                        "--mode", "shareNow", "--auto-defer",
                        "--mutex-state", str(mutex_state), "--now-utc", ts,
                        "--no-live-buffer-mutex",
                    ],
                    cwd="/tmp", env=env, capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 0, f"PRI run {idx} failed: {proc.stdout} {proc.stderr}")
                out = json.loads(proc.stdout)
                self.assertEqual(out["lane"], "product_release")
                self.assertEqual(out["mutex_recorded"]["recorded"]["lane"], "product_release")

            proc3 = subprocess.run(
                [
                    sys.executable, "-I", str(pri_pub),
                    "--image-path", str(p3), "--text-file", str(t3),
                    "--alt-text", "Arista 7800R4 Infographic", "--moderator-report", str(r3),
                    "--channel-id", buffer_client.COMPANY_CHANNEL_ID,
                    "--mode", "shareNow", "--lane", "product_release", "--auto-defer",
                    "--mutex-state", str(mutex_state), "--now-utc", "2026-12-08T07:20:00Z",
                    "--no-live-buffer-mutex",
                ],
                cwd="/tmp", env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc3.returncode, 2, f"Expected exit 2 DAILY_CAP, got {proc3.returncode}: {proc3.stdout} {proc3.stderr}")
            err3 = json.loads(proc3.stderr)
            self.assertEqual(err3["code"], "MUTEX_BLOCKED")
            self.assertEqual(err3["mutex_status"]["block_category"], "DAILY_CAP")
            self.assertEqual(len(srv.state.tus_uploads), 2)
            self.assertEqual(len(srv.state.created_posts), 2)

            unclass_mutex = root / "pri_unclass_mutex.json"
            proc_u = subprocess.run(
                [
                    sys.executable, "-I", str(pri_pub),
                    "--image-path", str(pu), "--text-file", str(tu),
                    "--alt-text", "Leadership Reflections", "--moderator-report", str(ru),
                    "--channel-id", buffer_client.COMPANY_CHANNEL_ID,
                    "--mode", "shareNow", "--auto-defer",
                    "--mutex-state", str(unclass_mutex), "--now-utc", "2026-12-08T07:00:00Z",
                    "--no-live-buffer-mutex",
                ],
                cwd="/tmp", env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc_u.returncode, 0, f"PRI unclassified failed: {proc_u.stdout} {proc_u.stderr}")
            out_u = json.loads(proc_u.stdout)
            self.assertIsNone(out_u["lane"])
            self.assertIsNone(out_u["mutex_recorded"]["recorded"]["lane"])

        # 3) monitor_90m with --lane auto resolves concrete 'cyber_intel' lane into report and publish_mutex.json
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        import monitor_90m

        with tempfile.TemporaryDirectory() as td, _MockBufferServer() as srv:
            tmp = Path(td)
            from datetime import datetime, timezone

            item = monitor_90m.IntelItem(
                uid="cisa-kev-cve-2026-99202",
                source="CISA KEV",
                title="CISA KEV Adds Fortinet FortiOS Zero-Day CVE-2026-99202 Under Active Exploitation",
                url="https://www.cisa.gov/known-exploited-vulnerabilities-catalog?cve=CVE-2026-99202",
                published_at=datetime(2026, 12, 13, 6, 45, tzinfo=timezone.utc),
                published_is_date_only=False,
                summary="CISA added CVE-2026-99202 affecting Fortinet FortiOS SSL-VPN firewalls to KEV due to ransomware exploitation.",
                severity="CRITICAL",
                cves=["CVE-2026-99202"],
                vendor="Fortinet",
                actively_exploited=True,
                ransomware_linked=True,
                domain="cybersecurity",
                raw_meta={"due_date": "2026-12-20", "forensic_triage": "Yes"},
            )
            fake_telemetry = {f"src_{i}": {"status": "ok", "fetched": 1} for i in range(5)}
            orig_attrs = {
                "REPO_ROOT": monitor_90m.REPO_ROOT,
                "LEDGER_PATH": monitor_90m.LEDGER_PATH,
                "REPORT_PATH": monitor_90m.REPORT_PATH,
                "ASSETS_OUT_DIR": monitor_90m.ASSETS_OUT_DIR,
                "MUTEX_STATE_PATH": monitor_90m.MUTEX_STATE_PATH,
                "scan_all_sources": monitor_90m.scan_all_sources,
                "render_bento_png": monitor_90m.render_bento_png,
            }
            orig_env = {k: os.environ.get(k) for k in ("BUFFER_API_KEY", "BUFFER_GRAPHQL_URL", "BUFFER_TUS_URL")}
            try:
                monitor_90m.REPO_ROOT = tmp
                monitor_90m.LEDGER_PATH = tmp / "ledger.json"
                monitor_90m.REPORT_PATH = tmp / "last_run_report.json"
                monitor_90m.ASSETS_OUT_DIR = tmp / "published_assets"
                monitor_90m.MUTEX_STATE_PATH = tmp / "state" / "publish_mutex.json"
                monitor_90m.scan_all_sources = lambda: ([item], fake_telemetry)  # type: ignore[assignment]
                monitor_90m.render_bento_png = lambda p, out, logo_path=None: _make_light_studio_png(out, width=600, height=750)  # type: ignore[assignment]
                os.environ["BUFFER_API_KEY"] = "TEST_M90_AUTO_KEY"
                os.environ["BUFFER_GRAPHQL_URL"] = srv.graphql_url
                os.environ["BUFFER_TUS_URL"] = srv.tus_url

                args = monitor_90m.parse_args(
                    ["--mode", "shareNow", "--lane", "auto", "--min-score", "90", "--now-utc", "2026-12-13T07:15:00Z"]
                )
                report = monitor_90m.run_monitor(args)
                self.assertEqual(report["status"], "scheduled_deferred")
                self.assertEqual(report["lane"], "cyber_intel")
                self.assertEqual(report["published"]["lane"], "cyber_intel")
                mutex_data = json.loads((tmp / "state" / "publish_mutex.json").read_text(encoding="utf-8"))
                self.assertEqual(mutex_data["entries"][0]["lane"], "cyber_intel")
            finally:
                for k, v in orig_attrs.items():
                    setattr(monitor_90m, k, v)
                for k, v in orig_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
