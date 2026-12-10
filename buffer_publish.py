#!/usr/bin/env python3
"""Buffer GraphQL & TUS Media Upload client for Vinay's Take on Tech.

Follows the VTT Product Release Intelligence method:
  1. Direct TUS upload to https://uploads.buffer.com/uploads -> native Buffer S3 asset ID.
  2. GraphQL createPost attaching image by native asset `id` + `metadata.altText`.
  3. Immediate delivery (`shareNow` by default) + post-publish delivery polling
     (`wait_for_post_delivery`) for verified `status == "sent"`, `sentAt`, and
     live LinkedIn `externalLink`.
  4. Full channel history retrieval across `draft`, `scheduled`, and `sent` statuses.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

BUFFER_GRAPHQL_URL = "https://api.buffer.com/graphql"
BUFFER_UPLOAD_URL = "https://uploads.buffer.com/uploads"
DEFAULT_ORGANIZATION_ID = "6a24471ec35a1b9f38b08a7a"
DEFAULT_CHANNEL_ID = "6adddd022f1f5ed648c718d5"
VALID_MODES = ("shareNow", "addToQueue", "shareNext", "customScheduled")
VALID_SCHEDULING_TYPES = ("automatic", "notification")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_URL_STRIP_RE = re.compile(r"https?://\S+")
_DOUBLE_UNDERSCORE_RE = re.compile(r"(?<!\w)__[^_\n]+__(?!\w)")


def _graphql_url() -> str:
    return os.environ.get("BUFFER_GRAPHQL_URL", BUFFER_GRAPHQL_URL)


def _upload_url() -> str:
    return os.environ.get("BUFFER_TUS_URL", BUFFER_UPLOAD_URL)


def _validate_first_comment(first_comment: str | None) -> str | None:
    """Validate optional LinkedIn native firstComment (<400 chars, zero raw Markdown)."""
    if first_comment is None or not first_comment.strip():
        return None
    fc = first_comment.strip()
    fc_no_urls = _URL_STRIP_RE.sub("", fc)
    if (
        len(fc) >= 400
        or "**" in fc
        or "```" in fc
        or re.search(r"^#{1,6}\s+", fc, re.MULTILINE)
        or _DOUBLE_UNDERSCORE_RE.search(fc_no_urls)
    ):
        raise ValueError(
            "first_comment must be plain text < 400 chars with zero raw Markdown."
        )
    return fc


class BufferAPIError(RuntimeError):
    """Raised when a Buffer GraphQL or TUS upload request fails."""


def _graphql_request(
    api_key: str,
    query: str,
    variables: dict[str, Any] | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """Execute a Buffer GraphQL request without ever logging credentials."""
    if not api_key or not api_key.strip():
        raise BufferAPIError("BUFFER_API_KEY is missing or empty.")

    payload = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    req = urllib.request.Request(
        _graphql_url(),
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "VTT-Cyber-Monitor/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise BufferAPIError(f"Buffer HTTP {exc.code}: {body[:500]}") from exc
    except urllib.error.URLError as exc:
        raise BufferAPIError(f"Buffer network error: {exc.reason}") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BufferAPIError(f"Buffer returned non-JSON response: {raw[:400]}") from exc

    if data.get("errors"):
        messages = "; ".join(
            str(err.get("message", err)) for err in data["errors"]
        )
        raise BufferAPIError(f"Buffer GraphQL errors: {messages}")

    return data.get("data") or {}


def upload_image_tus(
    api_key: str,
    file_path: str | Path,
    *,
    organization_id: str = DEFAULT_ORGANIZATION_ID,
    timeout: int = 45,
) -> dict[str, Any]:
    """Upload a local PNG/JPG directly to Buffer's TUS endpoint (native S3 asset ID)."""
    if not api_key or not api_key.strip():
        raise BufferAPIError("BUFFER_API_KEY is missing or empty.")

    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise BufferAPIError(f"Image file does not exist: {path}")

    raw = path.read_bytes()
    if not raw:
        raise BufferAPIError(f"Image file is empty: {path}")
    if path.suffix.lower() == ".png" and not raw.startswith(PNG_SIGNATURE):
        raise BufferAPIError(f"File is not a valid PNG signature: {path}")

    filename = path.name
    fn_b64 = base64.b64encode(filename.encode("utf-8")).decode("ascii")
    org_b64 = base64.b64encode(organization_id.encode("utf-8")).decode("ascii")

    req = urllib.request.Request(
        _upload_url(),
        data=raw,
        headers={
            "Authorization": f"Bearer {api_key.strip()}",
            "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(raw)),
            "Upload-Metadata": f"filename {fn_b64},organizationId {org_b64}",
            "User-Agent": "VTT-Cyber-Monitor/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise BufferAPIError(f"Buffer TUS upload HTTP {exc.code}: {body[:500]}") from exc
    except urllib.error.URLError as exc:
        raise BufferAPIError(f"Buffer TUS upload network error: {exc.reason}") from exc

    try:
        body = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise BufferAPIError(f"Buffer TUS upload returned non-JSON: {raw_body[:400]}") from exc

    if not body.get("id") or body.get("status") != "ready":
        raise BufferAPIError(f"Buffer TUS upload did not return ready asset: {body}")
    return body


def verify_public_image_url(
    image_url: str,
    *,
    retries: int = 8,
    delay_seconds: float = 4.0,
    timeout: int = 20,
) -> dict[str, Any]:
    """Verify that a public HTTPS PNG URL is reachable (HTTP 200) with PNG signature."""
    last_error = "Unknown error"
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                image_url,
                headers={
                    "User-Agent": "VTT-Cyber-Monitor/1.0",
                    "Cache-Control": "no-cache",
                },
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", resp.getcode())
                content_type = resp.headers.get("Content-Type", "")
                head_bytes = resp.read(64)
                if status == 200 and head_bytes.startswith(PNG_SIGNATURE):
                    return {
                        "ok": True,
                        "status": status,
                        "content_type": content_type,
                        "attempt": attempt,
                        "url": image_url,
                    }
                last_error = (
                    f"HTTP {status}, content-type={content_type!r}, "
                    f"valid_png={head_bytes.startswith(PNG_SIGNATURE)}"
                )
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)

        if attempt < retries:
            time.sleep(delay_seconds)

    raise BufferAPIError(
        f"Image URL failed public HTTP 200 PNG verification after {retries} attempts: "
        f"{image_url} ({last_error})"
    )


def fetch_recent_posts(
    api_key: str,
    *,
    organization_id: str = DEFAULT_ORGANIZATION_ID,
    channel_id: str = DEFAULT_CHANNEL_ID,
    limit: int = 50,
    statuses: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Fetch recent Buffer posts on the configured organization and channel."""
    query = """
    query FetchChannelPosts($input: PostsInput!, $first: Int) {
      posts(input: $input, first: $first) {
        edges {
          node {
            id
            status
            shareMode
            dueAt
            sentAt
            externalLink
            createdAt
            text
          }
        }
      }
    }
    """
    filter_obj: dict[str, Any] = {"channelIds": [channel_id]}
    if statuses:
        filter_obj["status"] = statuses

    variables = {
        "first": max(1, min(limit, 100)),
        "input": {
            "organizationId": organization_id,
            "filter": filter_obj,
            "sort": [{"field": "createdAt", "direction": "desc"}],
        },
    }
    data = _graphql_request(api_key, query, variables)
    edges = ((data.get("posts") or {}).get("edges")) or []
    posts: list[dict[str, Any]] = []
    for edge in edges:
        node = (edge or {}).get("node")
        if isinstance(node, dict):
            posts.append(node)
    return posts


def fetch_all_channel_history(
    api_key: str,
    *,
    organization_id: str = DEFAULT_ORGANIZATION_ID,
    channel_id: str = DEFAULT_CHANNEL_ID,
    per_status_limit: int = 40,
) -> list[dict[str, Any]]:
    """Fetch draft, scheduled, and sent Buffer posts so no status bucket is missed."""
    seen_ids: set[str] = set()
    merged: list[dict[str, Any]] = []
    for status in ("draft", "scheduled", "sent"):
        batch = fetch_recent_posts(
            api_key,
            organization_id=organization_id,
            channel_id=channel_id,
            limit=per_status_limit,
            statuses=[status],
        )
        for post in batch:
            pid = str(post.get("id") or "")
            if pid and pid not in seen_ids:
                seen_ids.add(pid)
                merged.append(post)
    return merged


def create_post(
    api_key: str,
    *,
    text: str,
    alt_text: str,
    image_path: str | Path | None = None,
    asset_id: str | None = None,
    image_url: str | None = None,
    organization_id: str = DEFAULT_ORGANIZATION_ID,
    channel_id: str = DEFAULT_CHANNEL_ID,
    mode: str = "shareNow",
    scheduling_type: str = "automatic",
    needs_approval: bool = False,
    due_at: str | None = None,
    first_comment: str | None = None,
    save_to_draft: bool = False,
    verify_image: bool = True,
) -> dict[str, Any]:
    """Create a Buffer LinkedIn post via TUS native asset ID (preferred) or URL."""
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported Buffer mode {mode!r}; expected one of {VALID_MODES}")
    if scheduling_type not in VALID_SCHEDULING_TYPES:
        raise ValueError(
            f"Unsupported schedulingType {scheduling_type!r}; expected one of {VALID_SCHEDULING_TYPES}"
        )

    cleaned_text = text.strip()
    if not cleaned_text:
        raise ValueError("Post text cannot be empty.")
    if len(cleaned_text) >= 3000:
        raise ValueError(f"Post text must be < 3000 characters (got {len(cleaned_text)}).")

    cleaned_fc = _validate_first_comment(first_comment)

    cleaned_alt = (alt_text or "Vinay's Take on Tech cyber intelligence brief infographic").strip()
    if len(cleaned_alt) > 1000:
        cleaned_alt = cleaned_alt[:997].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."

    uploaded_asset: dict[str, Any] | None = None
    resolved_asset_id = asset_id
    if image_path and not resolved_asset_id:
        uploaded_asset = upload_image_tus(
            api_key,
            image_path,
            organization_id=organization_id,
        )
        resolved_asset_id = str(uploaded_asset["id"])

    if not resolved_asset_id and not image_url:
        raise ValueError("Provide image_path, asset_id, or image_url when creating a post.")

    assets: list[dict[str, Any]] = []
    if resolved_asset_id:
        assets.append(
            {
                "image": {
                    "id": resolved_asset_id,
                    "metadata": {
                        "altText": cleaned_alt,
                    },
                }
            }
        )
    elif image_url:
        if verify_image:
            verify_public_image_url(image_url)
        assets.append(
            {
                "image": {
                    "url": image_url,
                    "metadata": {
                        "altText": cleaned_alt,
                    },
                }
            }
        )

    mutation = """
    mutation CreateVTTPost($input: CreatePostInput!) {
      createPost(input: $input) {
        __typename
        ... on PostActionSuccess {
          post {
            id
            status
            shareMode
            schedulingType
            dueAt
            sentAt
            externalLink
            createdAt
            channelId
            text
          }
        }
        ... on InvalidInputError {
          message
        }
        ... on UnauthorizedError {
          message
        }
        ... on NotFoundError {
          message
        }
        ... on LimitReachedError {
          message
        }
        ... on RestProxyError {
          message
        }
        ... on UnexpectedError {
          message
        }
      }
    }
    """

    post_input: dict[str, Any] = {
        "channelId": channel_id,
        "text": cleaned_text,
        "mode": mode,
        "schedulingType": scheduling_type,
        "needsApproval": bool(needs_approval),
        "assets": assets,
    }
    if save_to_draft:
        post_input["saveToDraft"] = True
    if due_at:
        post_input["dueAt"] = due_at
    if cleaned_fc:
        post_input["metadata"] = {"linkedin": {"firstComment": cleaned_fc}}

    # Rule 21: Unified Cross-Channel Master Publish Ledger check BEFORE createPost
    for _p in (
        "/home/antigravity/vtt-command-center/scripts",
        "/home/antigravity/.gemini/skills/vtt-compliance-audit-gatekeeper/scripts",
        "/home/antigravity/.gemini/skills/vtt-program-manager/scripts",
    ):
        if _p not in sys.path and Path(_p).exists():
            sys.path.insert(0, _p)
    try:
        import master_ledger as _ml
    except ImportError:
        _ml = None
    if _ml is not None:
        _ml.enforce_master_ledger(
            channel_id=channel_id,
            text=cleaned_text,
            due_at_utc=due_at,
            agent="vtt-cyber-intel-90m",
            first_comment=cleaned_fc or "",
        )

    data = _graphql_request(api_key, mutation, {"input": post_input})
    payload = data.get("createPost") or {}
    typename = payload.get("__typename")
    if typename != "PostActionSuccess":
        err_msg = payload.get("message") or json.dumps(payload)
        raise BufferAPIError(f"Buffer createPost failed ({typename}): {err_msg}")

    post = payload.get("post") or {}
    if _ml is not None and post.get("id"):
        _ml.record_master_ledger(
            post_id=str(post["id"]),
            channel_id=channel_id,
            text=cleaned_text,
            due_at_utc=post.get("dueAt") or post.get("sentAt") or due_at,
            agent="vtt-cyber-intel-90m",
            status=str(post.get("status") or ("sent" if mode == "shareNow" else "scheduled")),
            media_type="image/png",
            first_comment=cleaned_fc or "",
        )
    result: dict[str, Any] = {
        "ok": True,
        "post_id": post.get("id"),
        "status": post.get("status"),
        "share_mode": post.get("shareMode"),
        "scheduling_type": post.get("schedulingType"),
        "due_at": post.get("dueAt"),
        "sent_at": post.get("sentAt"),
        "external_link": post.get("externalLink"),
        "created_at": post.get("createdAt"),
        "channel_id": post.get("channelId"),
        "asset_id": resolved_asset_id,
        "first_comment_attached": bool(cleaned_fc),
    }
    if uploaded_asset:
        result["uploaded_asset"] = {
            "id": uploaded_asset.get("id"),
            "source": uploaded_asset.get("source"),
            "status": uploaded_asset.get("status"),
            "image": uploaded_asset.get("image"),
        }
    return result


def wait_for_post_delivery(
    api_key: str,
    post_id: str,
    *,
    timeout_sec: int = 90,
    poll_sec: int = 10,
) -> dict[str, Any]:
    """Poll Buffer post status after shareNow to capture verified LinkedIn externalLink."""
    query = """
    query PollBufferPost($id: PostId!) {
      post(input: { id: $id }) {
        id
        status
        shareMode
        dueAt
        sentAt
        externalLink
        error {
          message
        }
      }
    }
    """
    deadline = time.time() + timeout_sec
    last: dict[str, Any] = {}
    while True:
        data = _graphql_request(api_key, query, {"id": post_id})
        last = data.get("post") or {}
        st = last.get("status")
        if st == "sent":
            return last
        if st == "error" or last.get("error"):
            raise BufferAPIError(f"Buffer delivery failed for {post_id}: {last}")
        if time.time() >= deadline:
            return last
        time.sleep(poll_sec)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Buffer live GraphQL & TUS client for Vinay's Take on Tech"
    )
    parser.add_argument(
        "--org-id",
        default=os.environ.get("BUFFER_ORG_ID", DEFAULT_ORGANIZATION_ID),
        help="Buffer Organization ID",
    )
    parser.add_argument(
        "--channel-id",
        default=os.environ.get("BUFFER_CHANNEL_ID", DEFAULT_CHANNEL_ID),
        help="Buffer Channel ID",
    )
    parser.add_argument(
        "--check-recent",
        action="store_true",
        help="List recent draft/scheduled/sent posts on the channel (read-only verification)",
    )
    parser.add_argument("--limit", type=int, default=20, help="Number of posts per status to fetch")
    parser.add_argument("--text", help="LinkedIn caption text")
    parser.add_argument("--text-file", help="Path to UTF-8 file containing LinkedIn caption text")
    parser.add_argument("--image-path", help="Local PNG/JPG path to upload directly via Buffer TUS")
    parser.add_argument("--asset-id", help="Pre-uploaded Buffer S3 asset ID")
    parser.add_argument("--image-url", help="Fallback public HTTPS image URL")
    parser.add_argument("--alt-text", default="", help="Accessibility alt text for the image")
    parser.add_argument(
        "--mode",
        choices=VALID_MODES,
        default="shareNow",
        help="Buffer ShareMode (default: shareNow)",
    )
    parser.add_argument(
        "--scheduling-type",
        choices=VALID_SCHEDULING_TYPES,
        default="automatic",
        help="Buffer SchedulingType",
    )
    parser.add_argument("--due-at", default=None, help="ISO-8601 timestamp for customScheduled")
    parser.add_argument(
        "--first-comment",
        default=None,
        help="Optional native LinkedIn firstComment (plain text, <400 chars, zero raw Markdown)",
    )
    parser.add_argument("--save-to-draft", action="store_true", help="Save as Buffer draft")
    parser.add_argument(
        "--wait-delivery",
        action="store_true",
        help="Poll Buffer post delivery until status == sent and capture externalLink",
    )
    parser.add_argument(
        "--skip-image-verify",
        action="store_true",
        help="Skip HTTP 200 PNG check when using fallback --image-url",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    api_key = os.environ.get("BUFFER_API_KEY", "")
    if not api_key:
        print("ERROR: BUFFER_API_KEY environment variable is not set.", file=sys.stderr)
        return 1

    if args.check_recent:
        posts = fetch_all_channel_history(
            api_key,
            organization_id=args.org_id,
            channel_id=args.channel_id,
            per_status_limit=args.limit,
        )
        summary = [
            {
                "id": p.get("id"),
                "status": p.get("status"),
                "createdAt": p.get("createdAt"),
                "dueAt": p.get("dueAt"),
                "sentAt": p.get("sentAt"),
                "externalLink": p.get("externalLink"),
                "headline": (p.get("text") or "").splitlines()[0][:110] if p.get("text") else "",
            }
            for p in posts
        ]
        print(json.dumps({"ok": True, "count": len(summary), "posts": summary}, indent=2))
        return 0

    text = args.text
    if args.text_file:
        with open(args.text_file, "r", encoding="utf-8") as fh:
            text = fh.read()

    if not text or (not args.image_path and not args.asset_id and not args.image_url):
        print(
            "ERROR: Provide --check-recent OR (--text/--text-file and --image-path/--asset-id/--image-url).",
            file=sys.stderr,
        )
        return 2

    result = create_post(
        api_key,
        text=text,
        alt_text=args.alt_text,
        image_path=args.image_path,
        asset_id=args.asset_id,
        image_url=args.image_url,
        organization_id=args.org_id,
        channel_id=args.channel_id,
        mode=args.mode,
        scheduling_type=args.scheduling_type,
        due_at=args.due_at,
        first_comment=args.first_comment,
        save_to_draft=args.save_to_draft,
        verify_image=not args.skip_image_verify,
    )
    if args.wait_delivery and args.mode == "shareNow" and result.get("post_id"):
        result["delivery"] = wait_for_post_delivery(api_key, str(result["post_id"]))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
