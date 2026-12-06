#!/usr/bin/env python3
"""Buffer GraphQL publishing and duplicate-check client for Vinay's Take on Tech.

Uses Buffer's live GraphQL API (https://api.buffer.com/graphql) with the
CreatePostInput schema:
  - assets: [{image: {url, metadata: {altText}}}]
  - channelId: "6adddd022f1f5ed648c718d5"
  - mode: addToQueue | shareNow | shareNext | customScheduled
  - schedulingType: automatic | notification
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

BUFFER_GRAPHQL_URL = "https://api.buffer.com/graphql"
DEFAULT_ORGANIZATION_ID = "6a24471ec35a1b9f38b08a7a"
DEFAULT_CHANNEL_ID = "6adddd022f1f5ed648c718d5"
VALID_MODES = ("addToQueue", "shareNow", "shareNext", "customScheduled")
VALID_SCHEDULING_TYPES = ("automatic", "notification")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class BufferAPIError(RuntimeError):
    """Raised when a Buffer GraphQL API request fails."""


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
        BUFFER_GRAPHQL_URL,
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


def verify_public_image_url(
    image_url: str,
    *,
    retries: int = 8,
    delay_seconds: float = 4.0,
    timeout: int = 20,
) -> dict[str, Any]:
    """Verify that a raw.githubusercontent.com PNG URL is publicly reachable (HTTP 200)."""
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
    """Fetch recent Buffer posts on the configured organization and channel for dedupe."""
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


def create_post(
    api_key: str,
    *,
    text: str,
    image_url: str,
    alt_text: str,
    channel_id: str = DEFAULT_CHANNEL_ID,
    mode: str = "addToQueue",
    scheduling_type: str = "automatic",
    needs_approval: bool = False,
    due_at: str | None = None,
    save_to_draft: bool = False,
    verify_image: bool = True,
) -> dict[str, Any]:
    """Create a Buffer LinkedIn post using the live CreatePostInput GraphQL schema."""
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

    cleaned_alt = (alt_text or "Vinay's Take on Tech intelligence brief infographic").strip()
    if len(cleaned_alt) > 1000:
        cleaned_alt = cleaned_alt[:997].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."

    if verify_image:
        verify_public_image_url(image_url)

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
        "assets": [
            {
                "image": {
                    "url": image_url,
                    "metadata": {
                        "altText": cleaned_alt,
                    },
                }
            }
        ],
    }
    if save_to_draft:
        post_input["saveToDraft"] = True
    if due_at:
        post_input["dueAt"] = due_at

    data = _graphql_request(api_key, mutation, {"input": post_input})
    payload = data.get("createPost") or {}
    typename = payload.get("__typename")
    if typename != "PostActionSuccess":
        err_msg = payload.get("message") or json.dumps(payload)
        raise BufferAPIError(f"Buffer createPost failed ({typename}): {err_msg}")

    post = payload.get("post") or {}
    return {
        "ok": True,
        "post_id": post.get("id"),
        "status": post.get("status"),
        "share_mode": post.get("shareMode"),
        "scheduling_type": post.get("schedulingType"),
        "due_at": post.get("dueAt"),
        "sent_at": post.get("sentAt"),
        "created_at": post.get("createdAt"),
        "channel_id": post.get("channelId"),
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Buffer live GraphQL client for Vinay's Take on Tech"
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
        help="List recent posts on the channel (read-only API verification)",
    )
    parser.add_argument("--limit", type=int, default=20, help="Number of recent posts to fetch")
    parser.add_argument("--text", help="LinkedIn caption text")
    parser.add_argument("--text-file", help="Path to UTF-8 file containing LinkedIn caption text")
    parser.add_argument("--image-url", help="Public HTTPS image URL (raw.githubusercontent.com)")
    parser.add_argument("--alt-text", default="", help="Accessibility alt text for the image")
    parser.add_argument(
        "--mode",
        choices=VALID_MODES,
        default="addToQueue",
        help="Buffer ShareMode (addToQueue or shareNow)",
    )
    parser.add_argument(
        "--scheduling-type",
        choices=VALID_SCHEDULING_TYPES,
        default="automatic",
        help="Buffer SchedulingType",
    )
    parser.add_argument("--due-at", default=None, help="ISO-8601 timestamp for customScheduled")
    parser.add_argument("--save-to-draft", action="store_true", help="Save as Buffer draft")
    parser.add_argument(
        "--skip-image-verify",
        action="store_true",
        help="Skip HTTP 200 PNG check before calling Buffer",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    api_key = os.environ.get("BUFFER_API_KEY", "")
    if not api_key:
        print("ERROR: BUFFER_API_KEY environment variable is not set.", file=sys.stderr)
        return 1

    if args.check_recent:
        posts = fetch_recent_posts(
            api_key,
            organization_id=args.org_id,
            channel_id=args.channel_id,
            limit=args.limit,
        )
        summary = [
            {
                "id": p.get("id"),
                "status": p.get("status"),
                "createdAt": p.get("createdAt"),
                "dueAt": p.get("dueAt"),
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

    if not text or not args.image_url:
        print("ERROR: Provide --check-recent OR (--text/--text-file and --image-url).", file=sys.stderr)
        return 2

    result = create_post(
        api_key,
        text=text,
        image_url=args.image_url,
        alt_text=args.alt_text,
        channel_id=args.channel_id,
        mode=args.mode,
        scheduling_type=args.scheduling_type,
        due_at=args.due_at,
        save_to_draft=args.save_to_draft,
        verify_image=not args.skip_image_verify,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
