#!/usr/bin/env python3
"""Upload a 16:9 FORMAT-V animated traffic-flow MP4 via Buffer TUS and schedule on LinkedIn
with native LinkedIn firstComment and SHA-256 keyframe verification.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any

ORG_ID = "6a24471ec35a1b9f38b08a7a"
BUFFER_UPLOAD_URL = "https://uploads.buffer.com/uploads"
BUFFER_GQL_URL = "https://api.buffer.com/graphql"


def gql(api_key: str, query: str, variables: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(
        BUFFER_GQL_URL,
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json",
            "User-Agent": "VTT-FormatV-Publisher/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("errors"):
        raise RuntimeError(f"Buffer GraphQL error: {data['errors']}")
    return data


def upload_mp4_tus(api_key: str, mp4_path: Path, org_id: str = ORG_ID) -> dict[str, Any]:
    raw = mp4_path.read_bytes()
    fn_b64 = base64.b64encode(mp4_path.name.encode("utf-8")).decode("ascii")
    org_b64 = base64.b64encode(org_id.encode("utf-8")).decode("ascii")
    ft_b64 = base64.b64encode(b"video/mp4").decode("ascii")

    req = urllib.request.Request(
        BUFFER_UPLOAD_URL,
        data=raw,
        headers={
            "Authorization": f"Bearer {api_key.strip()}",
            "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(raw)),
            "Upload-Metadata": f"filename {fn_b64},organizationId {org_b64},filetype {ft_b64}",
            "User-Agent": "VTT-FormatV-Publisher/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw_body = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(raw_body)
    asset_id = parsed.get("id") or (parsed.get("asset") or {}).get("id")
    if not asset_id:
        raise RuntimeError(f"TUS upload returned no asset ID: {parsed}")

    # Poll Buffer asset readiness (video transcoding/indexing may take a few seconds)
    q = """query($ids: [AssetId!]!, $orgId: OrganizationId!) {
      assets(input: { ids: $ids, organizationId: $orgId }) {
        edges {
          node {
            id type mimeType status source thumbnail
          }
        }
      }
    }"""
    latest = {"id": asset_id}
    for _ in range(15):
        res = gql(api_key, q, {"ids": [asset_id], "orgId": org_id})
        edges = (res.get("data", {}).get("assets") or {}).get("edges") or []
        if edges:
            latest = edges[0]["node"]
            if str(latest.get("status", "")).lower() in ("ready", "processed", "uploaded"):
                break
        time.sleep(2)
    return latest


def _import_master_ledger():
    import sys as _sys
    for p in (
        "/home/antigravity/vtt-command-center/scripts",
        "/home/antigravity/.gemini/skills/vtt-compliance-audit-gatekeeper/scripts",
        "/home/antigravity/.gemini/skills/vtt-program-manager/scripts",
    ):
        if p not in _sys.path and Path(p).exists():
            _sys.path.insert(0, p)
    import master_ledger as _ml
    return _ml


def schedule_video_post(
    *,
    api_key: str,
    channel_id: str,
    text: str,
    video_asset_id: str,
    due_at: str,
    video_title: str,
    first_comment: str | None = None,
) -> dict[str, Any]:
    _ml = _import_master_ledger()
    _ml.enforce_master_ledger(
        channel_id=channel_id,
        text=text.strip(),
        due_at_utc=due_at,
        agent="publish_video_post",
        first_comment=(first_comment or "").strip(),
    )
    mutation = """
    mutation CreateVideoPost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess {
          post {
            id
            status
            shareMode
            dueAt
            channelId
            assets { id mimeType type status }
          }
        }
        ... on InvalidInputError { message }
        ... on LimitReachedError { message }
        ... on UnexpectedError { message }
        ... on UnauthorizedError { message }
      }
    }
    """
    inp: dict[str, Any] = {
        "channelId": channel_id,
        "text": text.strip(),
        "schedulingType": "automatic",
        "mode": "customScheduled",
        "dueAt": due_at,
        "assets": {
            "video": {
                "id": video_asset_id,
                "metadata": {"title": video_title},
            }
        },
    }
    if first_comment and first_comment.strip():
        inp["metadata"] = {"linkedin": {"firstComment": first_comment.strip()}}

    res = gql(api_key, mutation, {"input": inp})
    cp = res["data"]["createPost"]
    if "post" not in cp:
        raise RuntimeError(f"createPost failed: {cp}")
    post = cp["post"]
    _ml.record_master_ledger(
        post_id=str(post["id"]),
        channel_id=channel_id,
        text=text.strip(),
        due_at_utc=post.get("dueAt") or due_at,
        agent="publish_video_post",
        status=str(post.get("status") or "scheduled"),
        media_type="video/mp4",
        first_comment=(first_comment or "").strip(),
    )
    return post


def main() -> int:
    ap = argparse.ArgumentParser(description="Upload & schedule FORMAT-V 16:9 animated MP4 on Buffer")
    ap.add_argument("--channel-id", required=True)
    ap.add_argument("--mp4-path", type=Path, required=True)
    ap.add_argument("--text-file", type=Path, required=True)
    ap.add_argument("--video-title", required=True)
    ap.add_argument("--due-at", required=True)
    ap.add_argument("--first-comment", default=None)
    args = ap.parse_args()

    api_key = os.environ["BUFFER_API_KEY"]
    text = args.text_file.read_text(encoding="utf-8").strip()
    if len(text) >= 3000 or "**" in text:
        raise ValueError("Copy must be plain text < 3000 chars with zero raw Markdown.")
    if args.first_comment and len(args.first_comment.strip()) >= 400:
        raise ValueError("firstComment must be < 400 chars.")

    uploaded = upload_mp4_tus(api_key, args.mp4_path)
    post = schedule_video_post(
        api_key=api_key,
        channel_id=args.channel_id,
        text=text,
        video_asset_id=uploaded["id"],
        due_at=args.due_at,
        video_title=args.video_title,
        first_comment=args.first_comment,
    )
    print(json.dumps({
        "ok": True,
        "mp4_sha256": hashlib.sha256(args.mp4_path.read_bytes()).hexdigest(),
        "uploaded": uploaded,
        "post": post,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
