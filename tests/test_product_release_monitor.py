#!/usr/bin/env python3
"""Offline unit tests for VTT 24/7 All-OEM Tech Front Product Release Monitor."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import product_release_monitor as prm  # noqa: E402


class TestProductReleaseMonitor(unittest.TestCase):
    def setUp(self) -> None:
        self.now_utc = datetime(2026, 12, 13, 7, 15, 0, tzinfo=timezone.utc)  # 10:15 AM Qatar

    def _make_candidate(
        self,
        *,
        title: str = "AWS Announces General Availability of Amazon Bedrock Agentic AI Gateway in Middle East me-central-1 with 400G Networking",
        summary: str = "Amazon Web Services launches GA support for low-latency 400G enterprise AI inference networking and Zero Trust KMS encryption across Qatar and GCC sovereign cloud workloads with 3x throughput gains.",
        url: str = "https://aws.amazon.com/about-aws/whats-new/2026/12/bedrock-agentic-ai-gateway-me-central-1/",
        hours_ago: float = 2.0,
    ) -> prm.ReleaseCandidate:
        return prm.ReleaseCandidate(
            uid="cand_ga_001",
            title=title,
            summary=summary,
            url=url,
            published_utc=self.now_utc - timedelta(hours=hours_ago),
            source_name="AWS What's New",
            vendor="Amazon Web Services (AWS)",
            mention="@Amazon Web Services (AWS)",
            domain="Cloud & Sovereign Infrastructure",
        )

    def test_all_categories_and_oems_configured(self) -> None:
        self.assertGreaterEqual(len(prm.PRODUCT_FEEDS), 25)
        self.assertEqual(len(prm.DOMAIN_SCOPED_OEM_FEEDS), 6)
        self.assertGreaterEqual(len(prm.OEM_CATALOG), 40)

    def test_rubric_scores_ga_and_sets_vinays_take_and_architectural_decision(self) -> None:
        ga = prm.score_candidate(self._make_candidate(), self.now_utc)
        self.assertGreaterEqual(ga.score, 96)
        self.assertEqual(ga.release_stage, "GA LAUNCH")
        self.assertEqual(ga.decision_verdict, "ADOPT NOW")
        self.assertTrue(ga.vinays_take.startswith("Vinay's Take:"))
        self.assertTrue(ga.gcc_relevant)

        eol = prm.score_candidate(
            self._make_candidate(
                title="Cisco Announces End of Support and End-of-Life Milestone for Legacy Catalyst 9000 Switch Line",
                summary="Enterprise networking teams must plan migration off legacy hardware to next-generation Silicon One platforms with 400G support.",
            ),
            self.now_utc,
        )
        self.assertEqual(eol.decision_verdict, "MIGRATE NOW")

        fluff = prm.score_candidate(
            self._make_candidate(title="Join us at our annual cloud webinar and podcast recap"),
            self.now_utc,
        )
        self.assertEqual(fluff.score, 0)

        pure_cve = prm.score_candidate(
            self._make_candidate(title="Critical CVE-2026-44112 remote code execution advisory"),
            self.now_utc,
        )
        self.assertEqual(pure_cve.score, 0)

    def test_linkedin_copy_and_bento_include_writeup_vinays_take_and_decision(self) -> None:
        cand = prm.score_candidate(self._make_candidate(), self.now_utc)
        now_ast = self.now_utc.astimezone(prm.AST_TZ)
        caption, alt_text, first_comment = prm.build_linkedin_copy(cand, now_ast)
        bento = prm.build_bento_payload(cand, now_ast)

        self.assertLess(len(caption), 3000)
        self.assertNotIn("**", caption)
        self.assertNotIn("```", caption)
        self.assertNotIn("/100", caption)
        self.assertNotIn("/100", bento["subtitle"])
        self.assertIn("What This Release Is All About:", caption)
        self.assertIn("What Value It Adds for Enterprise Teams:", caption)
        self.assertIn("Vinay's Take for Tech Leaders:", caption)
        self.assertIn("Architectural Decision: ADOPT NOW", caption)
        self.assertIn("Key Details & Architect Next Steps:", caption)
        self.assertIn("#VinaysTakeOnTech", caption)
        self.assertIn("Qatar Time", caption)
        self.assertIn(cand.url, caption)
        self.assertLess(len(alt_text), 1000)
        self.assertLess(len(first_comment), 400)
        self.assertEqual(bento["right_rows"][0]["label"], "DECISION")
        self.assertEqual(bento["right_rows"][0]["value"], "ADOPT NOW")
        self.assertEqual(len(bento["flow_stages"]), 3)
        self.assertIn("ADOPT NOW", bento["takeaway"])

    def test_smart_lane_defer_to_slot_schedules_product_release_during_comparator_blackout(self) -> None:
        cand = self._make_candidate()
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            ledger_p = td_path / "product_release_ledger.json"
            report_p = td_path / "report.json"
            mutex_p = td_path / "publish_mutex.json"
            assets_p = td_path / "assets"

            def _fake_render(payload: dict, out_path: Path, logo_path: Path | None = None) -> Path:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
                return out_path

            with (
                mock.patch.object(prm, "LEDGER_PATH", ledger_p),
                mock.patch.object(prm, "REPORT_PATH", report_p),
                mock.patch.object(prm, "MUTEX_STATE_PATH", mutex_p),
                mock.patch.object(prm, "ASSETS_OUT_DIR", assets_p),
                mock.patch.object(prm, "PRODUCT_FEEDS", [{"name": "AWS What's New", "vendor": "AWS", "mention": "@AWS", "category": "Cloud & Sovereign Infrastructure", "url": "https://example.com/rss"}]),
                mock.patch.object(prm, "DOMAIN_SCOPED_OEM_FEEDS", []),
                mock.patch.object(prm, "fetch_feed_candidates", return_value=[cand]),
                mock.patch.object(prm.buffer_publish, "fetch_all_channel_history", return_value=[]),
                mock.patch.object(prm, "render_product_bento_png", side_effect=_fake_render),
                mock.patch.object(
                    prm.buffer_publish,
                    "create_post",
                    return_value={
                        "post_id": "mock_prod_1",
                        "asset_id": "mock_asset_1",
                        "status": "scheduled",
                        "share_mode": "customScheduled",
                        "due_at": "2026-12-13T10:00:00Z",
                        "first_comment_attached": True,
                    },
                ) as mock_create,
                mock.patch.dict("os.environ", {"BUFFER_API_KEY": "test_fake_token"}, clear=False),
            ):
                args = prm.parse_args(["--mode", "shareNow", "--lane", "product_release", "--now-utc", "2026-12-13T07:15:00Z"])
                report = prm.run_monitor(args)

            self.assertEqual(report["status"], "scheduled_deferred")
            self.assertTrue(report["published"]["deferred_to_slot"])
            self.assertEqual(report["published"]["decision_verdict"], "ADOPT NOW")
            self.assertEqual(mock_create.call_args.kwargs["mode"], "customScheduled")
            mutex_data = json.loads(mutex_p.read_text(encoding="utf-8"))
            self.assertEqual(mutex_data["entries"][-1]["lane"], "product_release")


if __name__ == "__main__":
    unittest.main()
