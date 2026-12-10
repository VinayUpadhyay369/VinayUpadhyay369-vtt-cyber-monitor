#!/usr/bin/env python3
"""Shared Buffer GraphQL + TUS media upload client (Feature F1).

Zero-dependency Python 3.12 stdlib implementation supporting:
- Organization limits & entitlements (`account.organizations`)
- Channel health & schedules (`channel`)
- Auto-paginated post listings with metrics, assets, and LinkedIn metadata (`posts`)
- Single-post retrieval & delivery polling (`post`)
- Aggregated post metrics (`aggregatedPostMetrics`)
- Daily posting limits with ISO DateTime normalization (`dailyPostingLimits`)
- Single-request TUS `creation-with-upload` for PNG, JPEG, and PDF (`uploads.buffer.com`)
- `createPost`, `editPost` (strict field-omission semantics), `deletePost`, and native
  `metadata.linkedin.firstComment`
- Dynamic `BUFFER_GRAPHQL_URL` / `BUFFER_TUS_URL` overrides for local mock servers
- Strict secret sanitization (NEVER logs, prints, or exposes credentials)
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any
import urllib.error
import urllib.request

DEFAULT_GRAPHQL_URL = "https://api.buffer.com/graphql"
DEFAULT_TUS_URL = "https://uploads.buffer.com/uploads"
DEFAULT_ORG_ID = "6a24471ec35a1b9f38b08a7a"
PERSONAL_CHANNEL_ID = "6a244779c687a22dd469cdc4"
COMPANY_CHANNEL_ID = "6adddd022f1f5ed648c718d5"

# Fixed Asia/Qatar UTC+3 timezone (no DST, zero tzdata dependency).
AST_TZ = timezone(timedelta(hours=3), name="AST")
UTC_TZ = timezone.utc

VALID_SHARE_MODES = ("addToQueue", "customScheduled", "shareNext", "shareNow")
VALID_SCHEDULING_TYPES = ("automatic", "notification")
VALID_POST_STATUSES = ("draft", "error", "needs_approval", "scheduled", "sending", "sent")
VALID_SORT_FIELDS = ("dueAt", "createdAt")
VALID_SORT_DIRECTIONS = ("asc", "desc")

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MiB sanity bound
MAX_LINKEDIN_TEXT_CHARS = 3000
USER_AGENT = "VTT-Command-Center/1.0"

_BARE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BEARER_RE = re.compile(r"(Bearer\s+)[^\s\"',;]+", re.IGNORECASE)
_SENSITIVE_ENV_VARS = ("BUFFER_API_KEY", "BUFFER_ACCESS_TOKEN", "BUFFER_WEBHOOK_URL")

_MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/jpg": (b"\xff\xd8\xff",),
    "application/pdf": (b"%PDF-",),
}


class BufferAPIError(RuntimeError):
    """Base exception for all Buffer GraphQL and TUS client failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_type: str | None = None,
        graphql_errors: list[dict[str, Any]] | None = None,
    ) -> None:
        clean_message = sanitize_secret_text(str(message))
        clean_error_type = (
            sanitize_secret_text(str(error_type)) if error_type is not None else None
        )
        super().__init__(clean_message)
        self.status_code = status_code
        self.error_type = clean_error_type
        self.graphql_errors = graphql_errors or []


class BufferAuthError(BufferAPIError):
    """Raised on missing/invalid API key or HTTP 401/403 / UnauthorizedError."""


class BufferRateLimitError(BufferAPIError):
    """Raised on HTTP 429 or LimitReachedError after retries are exhausted."""


class BufferUploadError(BufferAPIError):
    """Raised on TUS file validation or media upload failures."""


GET_ORGANIZATION_LIMITS_QUERY = """
query GetOrganizationLimits {
  account {
    id
    timezone
    organizations {
      id
      name
      channelCount
      entitlements
      limits {
        channels
        scheduledPosts
        ideas
        ideaGroups
        postTemplates
        tags
        savedReplies
        members
        generateContent
        scheduledStoriesPerChannel
        scheduledThreadsPerChannel
      }
    }
  }
}
"""

GET_CHANNEL_QUERY = """
query GetChannel($input: ChannelInput!) {
  channel(input: $input) {
    id
    name
    displayName
    descriptor
    service
    serviceId
    type
    timezone
    externalLink
    organizationId
    isDisconnected
    isLocked
    isQueuePaused
    postingGoal {
      goal
      periodStart
      periodEnd
      scheduledCount
      sentCount
      status
    }
    postingSchedule {
      day
      paused
      times
    }
  }
}
"""

LIST_POSTS_QUERY = """
query ListPosts($input: PostsInput!, $first: Int, $after: String) {
  posts(input: $input, first: $first, after: $after) {
    edges {
      cursor
      node {
        id
        channelId
        channelService
        status
        shareMode
        schedulingType
        isCustomScheduled
        sharedNow
        via
        dueAt
        sentAt
        createdAt
        updatedAt
        externalLink
        text
        metricsUpdatedAt
        error {
          message
          rawError
        }
        metrics {
          name
          type
          value
          unit
          description
        }
        assets {
          id
          mimeType
          source
          status
          thumbnail
          type
          ... on ImageAsset {
            image {
              altText
              width
              height
              isAnimated
            }
          }
          ... on DocumentAsset {
            document {
              title
              numPages
              filesize
            }
          }
        }
        metadata {
          __typename
          ... on LinkedInPostMetadata {
            firstComment
            type
            linkAttachment {
              url
              title
            }
          }
        }
      }
    }
    pageInfo {
      hasNextPage
      endCursor
    }
  }
}
"""

GET_POST_QUERY = """
query GetPost($input: PostInput!) {
  post(input: $input) {
    id
    channelId
    channelService
    status
    shareMode
    schedulingType
    dueAt
    sentAt
    createdAt
    updatedAt
    externalLink
    text
    metricsUpdatedAt
    error {
      message
      rawError
    }
    metrics {
      name
      type
      value
      unit
      description
    }
    assets {
      id
      mimeType
      source
      status
      thumbnail
      type
      ... on ImageAsset {
        image {
          altText
          width
          height
        }
      }
      ... on DocumentAsset {
        document {
          title
          numPages
        }
      }
    }
    metadata {
      __typename
      ... on LinkedInPostMetadata {
        firstComment
        type
      }
    }
  }
}
"""

AGGREGATED_POST_METRICS_QUERY = """
query GetAggregatedPostMetrics($input: AggregatedPostMetricsInput!) {
  aggregatedPostMetrics(input: $input) {
    metricsUpdatedAt
    metrics {
      name
      type
      value
      unit
      description
    }
  }
}
"""

DAILY_POSTING_LIMITS_QUERY = """
query GetDailyPostingLimits($input: DailyPostingLimitsInput!) {
  dailyPostingLimits(input: $input) {
    channelId
    limit
    scheduled
    sent
    isAtLimit
  }
}
"""

CREATE_POST_MUTATION = """
mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess {
      post {
        id
        channelId
        status
        shareMode
        schedulingType
        dueAt
        sentAt
        createdAt
        externalLink
        text
        assets {
          id
          mimeType
          source
          status
          type
        }
        metadata {
          __typename
          ... on LinkedInPostMetadata {
            firstComment
            type
          }
        }
      }
    }
    ... on MutationError {
      message
    }
  }
}
"""

EDIT_POST_MUTATION = """
mutation EditPost($input: EditPostInput!) {
  editPost(input: $input) {
    __typename
    ... on PostActionSuccess {
      post {
        id
        channelId
        status
        shareMode
        schedulingType
        dueAt
        sentAt
        updatedAt
        externalLink
        text
        metadata {
          __typename
          ... on LinkedInPostMetadata {
            firstComment
            type
          }
        }
      }
    }
    ... on MutationError {
      message
    }
  }
}
"""

DELETE_POST_MUTATION = """
mutation DeletePost($input: DeletePostInput!) {
  deletePost(input: $input) {
    __typename
    ... on DeletePostSuccess {
      id
    }
    ... on MutationError {
      message
    }
  }
}
"""


def normalize_datetime_iso(value: str) -> str:
    """Normalize bare YYYY-MM-DD dates to full ISO-8601 UTC midnight.

    Live Buffer's `dailyPostingLimits` returns INTERNAL_SERVER_ERROR on bare
    date strings, so all date inputs must include a time & timezone offset.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("ISO datetime value must be non-empty")
    if _BARE_DATE_RE.match(cleaned):
        return f"{cleaned}T00:00:00Z"
    return cleaned


def parse_iso_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string into an aware UTC datetime, or None if invalid."""
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if _BARE_DATE_RE.match(raw):
        raw = f"{raw}T00:00:00+00:00"
    elif raw.endswith("Z") or raw.endswith("z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC_TZ)
    return dt.astimezone(UTC_TZ)


def ensure_utc_datetime(dt: datetime | None = None) -> datetime:
    """Return an aware UTC datetime, treating naive datetimes as UTC (never host TZ)."""
    if dt is None:
        return datetime.now(UTC_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC_TZ)
    return dt.astimezone(UTC_TZ)


def format_utc_iso(dt: datetime) -> str:
    """Format an aware datetime as ISO-8601 UTC with trailing 'Z'."""
    return ensure_utc_datetime(dt).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_ast_iso(dt: datetime) -> str:
    """Format an aware datetime in Asia/Qatar AST (+03:00)."""
    return ensure_utc_datetime(dt).astimezone(AST_TZ).replace(microsecond=0).isoformat()


def extract_first_comment(post: dict[str, Any]) -> str | None:
    """Extract LinkedIn firstComment from either live GraphQL or nested mock shapes."""
    meta = post.get("metadata")
    if isinstance(meta, dict):
        fc = meta.get("firstComment")
        if isinstance(fc, str) and fc.strip():
            return fc.strip()
        linkedin = meta.get("linkedin")
        if isinstance(linkedin, dict):
            fc2 = linkedin.get("firstComment")
            if isinstance(fc2, str) and fc2.strip():
                return fc2.strip()
    fc3 = post.get("firstComment")
    if isinstance(fc3, str) and fc3.strip():
        return fc3.strip()
    return None


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text via a sibling temporary file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically serialize JSON with stable formatting."""
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    atomic_write_text(path, serialized)


def sanitize_secret_text(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Scrub known credentials and Bearer tokens from any diagnostic string."""
    cleaned = text
    secrets: list[str] = [s for s in extra_secrets if s]
    for env_name in _SENSITIVE_ENV_VARS:
        val = os.environ.get(env_name, "").strip()
        if val:
            secrets.append(val)
    for secret in secrets:
        if secret in cleaned:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def _normalize_assets_input(
    assets: dict[str, Any] | list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Normalize CreatePostInput assets into Buffer's exact [AssetInput!] list."""
    if assets is None:
        return []
    if isinstance(assets, list):
        return [item for item in assets if isinstance(item, dict)]
    if isinstance(assets, dict):
        if any(k in assets for k in ("image", "document", "video")):
            return [assets]
        normalized: list[dict[str, Any]] = []
        for img in assets.get("images") or []:
            if isinstance(img, dict):
                normalized.append(img if "image" in img else {"image": img})
        for doc in assets.get("documents") or []:
            if isinstance(doc, dict):
                normalized.append(doc if "document" in doc else {"document": doc})
        for vid in assets.get("videos") or []:
            if isinstance(vid, dict):
                normalized.append(vid if "video" in vid else {"video": vid})
        if normalized:
            return normalized
        raise ValueError(
            "Unsupported assets dict shape; expected 'image'/'document'/'video' or "
            "'images'/'documents'/'videos'."
        )
    raise TypeError(f"assets must be None, dict, or list[dict], got {type(assets).__name__}")


class BufferClient:
    """Unified Buffer GraphQL & TUS client for the VTT Executive Command Center."""

    def __init__(
        self,
        api_key: str | None = None,
        org_id: str = DEFAULT_ORG_ID,
        *,
        graphql_url: str | None = None,
        tus_url: str | None = None,
        timeout: int = 30,
        upload_timeout: int = 90,
        max_retries: int = 3,
        backoff_base: float = 0.5,
    ) -> None:
        resolved_key = (api_key if api_key is not None else os.environ.get("BUFFER_API_KEY", "")).strip()
        if not resolved_key:
            raise BufferAuthError(
                "Missing Buffer API key: set BUFFER_API_KEY in the environment or pass api_key."
            )
        self._api_key = resolved_key
        self.org_id = org_id.strip() or DEFAULT_ORG_ID
        self._explicit_graphql_url = graphql_url.strip() if graphql_url else None
        self._explicit_tus_url = tus_url.strip() if tus_url else None
        self.timeout = max(1, int(timeout))
        self.upload_timeout = max(1, int(upload_timeout))
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = max(0.0, float(backoff_base))

    def __repr__(self) -> str:
        return (
            f"BufferClient(org_id={self._sanitize(self.org_id)!r}, "
            f"graphql_url={self._sanitize(self.graphql_url)!r}, api_key='***REDACTED***')"
        )

    def __str__(self) -> str:
        return self.__repr__()

    @property
    def graphql_url(self) -> str:
        if self._explicit_graphql_url:
            return self._explicit_graphql_url
        env_url = os.environ.get("BUFFER_GRAPHQL_URL", "").strip()
        return env_url or DEFAULT_GRAPHQL_URL

    @property
    def tus_url(self) -> str:
        if self._explicit_tus_url:
            return self._explicit_tus_url
        env_url = os.environ.get("BUFFER_TUS_URL", "").strip()
        return env_url or DEFAULT_TUS_URL

    def _sanitize(self, text: str) -> str:
        return sanitize_secret_text(text, extra_secrets=(self._api_key,))

    def _compute_backoff(self, attempt: int, retry_after_header: str | None = None) -> float:
        if retry_after_header:
            try:
                parsed = float(retry_after_header.strip())
                if parsed >= 0:
                    return min(15.0, parsed)
            except ValueError:
                pass
        return min(8.0, self.backoff_base * (2**attempt))

    def _http_post_json(
        self,
        url: str,
        payload_bytes: bytes,
        headers: dict[str, str],
        *,
        timeout: int,
        retry_transient: bool,
        retry_statuses: tuple[int, ...],
        upload_mode: bool = False,
    ) -> dict[str, Any]:
        attempt = 0
        while True:
            req = urllib.request.Request(url, data=payload_bytes, headers=headers, method="POST")
            pending_err: BufferAPIError | None = None
            raw = ""
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                status = exc.code
                try:
                    body_text = exc.read().decode("utf-8", errors="replace")
                except Exception:
                    body_text = ""
                snippet = self._sanitize(body_text)[:300].strip()
                retry_after = exc.headers.get("Retry-After") if exc.headers else None

                if status in (401, 403):
                    pending_err = BufferAuthError(
                        self._sanitize(f"Buffer authentication failed (HTTP {status}): {snippet}"),
                        status_code=status,
                        error_type="UnauthorizedError",
                    )
                elif status in retry_statuses and attempt < self.max_retries:
                    delay = self._compute_backoff(attempt, retry_after)
                    if delay > 0:
                        time.sleep(delay)
                    attempt += 1
                    continue
                elif status == 429:
                    pending_err = BufferRateLimitError(
                        self._sanitize(f"Buffer rate limit exceeded (HTTP 429): {snippet}"),
                        status_code=429,
                        error_type="LimitReachedError",
                    )
                else:
                    err_cls = BufferUploadError if upload_mode else BufferAPIError
                    pending_err = err_cls(
                        self._sanitize(f"Buffer HTTP error {status}: {snippet}"),
                        status_code=status,
                    )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if retry_transient and attempt < self.max_retries:
                    delay = self._compute_backoff(attempt)
                    if delay > 0:
                        time.sleep(delay)
                    attempt += 1
                    continue
                err_cls = BufferUploadError if upload_mode else BufferAPIError
                pending_err = err_cls(self._sanitize(f"Buffer network/transport error: {exc}"))

            if pending_err is not None:
                raise pending_err

            if not raw.strip():
                return {}

            data: Any = None
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                err_cls = BufferUploadError if upload_mode else BufferAPIError
                pending_err = err_cls(
                    f"Invalid JSON response from Buffer: {self._sanitize(raw)[:240]}"
                )

            if pending_err is not None:
                raise pending_err

            if not isinstance(data, dict):
                err_cls = BufferUploadError if upload_mode else BufferAPIError
                raise err_cls("Unexpected non-object JSON response from Buffer.")
            return data

    def _raise_for_mutation_error(self, payload: dict[str, Any], op_name: str) -> None:
        typename = self._sanitize(str(payload.get("__typename") or ""))
        message = self._sanitize(str(payload.get("message") or f"{op_name} failed ({typename})"))
        if typename == "UnauthorizedError":
            raise BufferAuthError(message, error_type=typename)
        if typename == "LimitReachedError":
            raise BufferRateLimitError(message, error_type=typename)
        raise BufferAPIError(
            self._sanitize(f"{op_name} error ({typename or 'Unknown'}): {message}"),
            error_type=typename,
        )

    # --- Core GraphQL Transport ---

    def graphql(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        retry_transient: bool = True,
    ) -> dict[str, Any]:
        """Execute a GraphQL query or mutation and return the `data` object."""
        body: dict[str, Any] = {"query": query}
        if variables is not None:
            body["variables"] = variables
        payload_bytes = json.dumps(body).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        retry_statuses = (429, 500, 502, 503, 504) if retry_transient else (429, 503)
        parsed = self._http_post_json(
            self.graphql_url,
            payload_bytes,
            headers,
            timeout=self.timeout,
            retry_transient=retry_transient,
            retry_statuses=retry_statuses,
            upload_mode=False,
        )
        errors = parsed.get("errors")
        if errors:
            sanitized_errors: list[dict[str, Any]] = []
            messages: list[str] = []
            is_auth = False
            is_rate = False
            for err in errors if isinstance(errors, list) else [errors]:
                if isinstance(err, dict):
                    msg = self._sanitize(str(err.get("message") or "Unknown GraphQL error"))
                    ext = err.get("extensions") if isinstance(err.get("extensions"), dict) else {}
                    code = self._sanitize(str(ext.get("code") or ""))
                    if code.upper() in ("UNAUTHENTICATED", "UNAUTHORIZED", "FORBIDDEN") or "unauthorized" in msg.lower():
                        is_auth = True
                    if code.upper() in ("TOO_MANY_REQUESTS", "RATE_LIMITED"):
                        is_rate = True
                    sanitized_errors.append({"message": msg, "code": code})
                    messages.append(msg)
                else:
                    msg = self._sanitize(str(err))
                    sanitized_errors.append({"message": msg})
                    messages.append(msg)
            joined = "; ".join(messages)
            if is_auth:
                raise BufferAuthError(
                    f"Buffer GraphQL auth error: {joined}",
                    error_type="UnauthorizedError",
                    graphql_errors=sanitized_errors,
                )
            if is_rate:
                raise BufferRateLimitError(
                    f"Buffer GraphQL rate limit error: {joined}",
                    error_type="LimitReachedError",
                    graphql_errors=sanitized_errors,
                )
            raise BufferAPIError(
                f"Buffer GraphQL error: {joined}",
                graphql_errors=sanitized_errors,
            )
        data = parsed.get("data")
        if not isinstance(data, dict):
            raise BufferAPIError("Buffer GraphQL response missing 'data' object.")
        return data

    # --- Read Operations (PROJECT.md §1) ---

    def get_organization_limits(self) -> dict[str, Any]:
        """Return normalized organization limits & entitlements for `self.org_id`."""
        data = self.graphql(GET_ORGANIZATION_LIMITS_QUERY)
        account = data.get("account") or {}
        orgs = account.get("organizations") or []
        selected: dict[str, Any] | None = None
        for org in orgs:
            if isinstance(org, dict) and org.get("id") == self.org_id:
                selected = org
                break
        if selected is None and orgs and isinstance(orgs[0], dict):
            selected = orgs[0]
        if selected is None:
            raise BufferAPIError(
                self._sanitize(f"Organization '{self.org_id}' not found in account response.")
            )
        limits = selected.get("limits") if isinstance(selected.get("limits"), dict) else {}
        entitlements = list(selected.get("entitlements") or [])
        return {
            "id": selected.get("id", self.org_id),
            "name": selected.get("name", ""),
            "channelCount": selected.get("channelCount", 0),
            "scheduledPosts": limits.get("scheduledPosts"),
            "channels": limits.get("channels"),
            "ideas": limits.get("ideas"),
            "limits": dict(limits),
            "entitlements": entitlements,
        }

    def get_channel(self, channel_id: str) -> dict[str, Any]:
        """Fetch Buffer channel metadata, health flags, and posting schedule."""
        if not channel_id or not channel_id.strip():
            raise ValueError("channel_id must be non-empty")
        data = self.graphql(GET_CHANNEL_QUERY, {"input": {"id": channel_id.strip()}})
        channel = data.get("channel")
        if not isinstance(channel, dict):
            raise BufferAPIError(self._sanitize(f"Channel '{channel_id}' not found."))
        return channel

    def get_post(self, post_id: str) -> dict[str, Any]:
        """Fetch a single Buffer post by ID."""
        if not post_id or not post_id.strip():
            raise ValueError("post_id must be non-empty")
        data = self.graphql(GET_POST_QUERY, {"input": {"id": post_id.strip()}})
        post = data.get("post")
        if not isinstance(post, dict):
            raise BufferAPIError(self._sanitize(f"Post '{post_id}' not found."))
        return post

    def list_posts(
        self,
        channel_id: str,
        statuses: list[str],
        first: int = 50,
        sort_field: str = "dueAt",
        direction: str = "asc",
    ) -> list[dict[str, Any]]:
        """Auto-paginate Buffer posts for a channel with validated sort & status filters."""
        if not channel_id or not channel_id.strip():
            raise ValueError("channel_id must be non-empty")
        if first <= 0:
            return []
        if sort_field not in VALID_SORT_FIELDS:
            raise ValueError(
                f"Invalid sort_field '{sort_field}'; Buffer only supports {VALID_SORT_FIELDS}."
            )
        if direction not in VALID_SORT_DIRECTIONS:
            raise ValueError(
                f"Invalid direction '{direction}'; expected one of {VALID_SORT_DIRECTIONS}."
            )
        normalized_statuses: list[str] = []
        for st in statuses or []:
            st_norm = str(st).strip()
            if st_norm not in VALID_POST_STATUSES:
                raise ValueError(
                    f"Invalid post status '{st_norm}'; expected one of {VALID_POST_STATUSES}."
                )
            normalized_statuses.append(st_norm)

        filter_obj: dict[str, Any] = {"channelIds": [channel_id.strip()]}
        if normalized_statuses:
            filter_obj["status"] = normalized_statuses

        input_obj: dict[str, Any] = {
            "organizationId": self.org_id,
            "filter": filter_obj,
            "sort": [{"field": sort_field, "direction": direction}],
        }

        collected: list[dict[str, Any]] = []
        after: str | None = None
        seen_cursors: set[str] = set()

        while len(collected) < first:
            page_size = min(100, first - len(collected))
            variables: dict[str, Any] = {"input": input_obj, "first": page_size}
            if after is not None:
                variables["after"] = after
            data = self.graphql(LIST_POSTS_QUERY, variables)
            posts_block = data.get("posts") or {}
            edges = posts_block.get("edges") or []
            if not edges:
                break
            for edge in edges:
                if isinstance(edge, dict) and isinstance(edge.get("node"), dict):
                    collected.append(edge["node"])
                    if len(collected) >= first:
                        break
            page_info = posts_block.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            end_cursor = page_info.get("endCursor")
            if not end_cursor or end_cursor in seen_cursors:
                break
            seen_cursors.add(str(end_cursor))
            after = str(end_cursor)

        return collected

    def get_aggregated_metrics(
        self,
        channel_ids: list[str],
        start_iso: str,
        end_iso: str,
    ) -> dict[str, Any]:
        """Fetch aggregated Buffer metrics for one or more channels over a date window."""
        input_obj: dict[str, Any] = {
            "organizationId": self.org_id,
            "startDateTime": normalize_datetime_iso(start_iso),
            "endDateTime": normalize_datetime_iso(end_iso),
        }
        if channel_ids is not None:
            input_obj["channelIds"] = list(channel_ids)
        data = self.graphql(AGGREGATED_POST_METRICS_QUERY, {"input": input_obj})
        agg = data.get("aggregatedPostMetrics") or {}
        metrics = list(agg.get("metrics") or [])
        by_type = {
            m["type"]: m.get("value")
            for m in metrics
            if isinstance(m, dict) and m.get("type") is not None
        }
        return {
            "metricsUpdatedAt": agg.get("metricsUpdatedAt"),
            "metrics": metrics,
            "by_type": by_type,
        }

    def get_daily_posting_limits(
        self,
        channel_ids: list[str],
        date_iso: str,
    ) -> list[dict[str, Any]]:
        """Fetch daily posting limit counters with safe ISO-8601 DateTime normalization."""
        if not channel_ids:
            raise ValueError("channel_ids must be non-empty")
        input_obj = {
            "channelIds": list(channel_ids),
            "date": normalize_datetime_iso(date_iso),
        }
        data = self.graphql(DAILY_POSTING_LIMITS_QUERY, {"input": input_obj})
        limits = data.get("dailyPostingLimits")
        if not isinstance(limits, list):
            raise BufferAPIError("Unexpected dailyPostingLimits response shape.")
        return limits

    # --- Media & Write Operations (PROJECT.md §1) ---

    def upload_tus_media(
        self,
        file_path: str | Path,
        mime_type: str,
    ) -> dict[str, Any]:
        """Upload a validated PNG/JPEG/PDF file via Buffer's single-request TUS endpoint."""
        path = Path(file_path)
        if not path.is_file():
            raise BufferUploadError(self._sanitize(f"Media file not found: {path}"))
        raw = path.read_bytes()
        if not raw:
            raise BufferUploadError(self._sanitize(f"Media file is empty: {path}"))
        if len(raw) > MAX_UPLOAD_BYTES:
            raise BufferUploadError(
                f"Media file exceeds {MAX_UPLOAD_BYTES} bytes limit ({len(raw)} bytes)."
            )

        mime_norm = mime_type.strip().lower()
        expected_prefixes = _MAGIC_SIGNATURES.get(mime_norm)
        if not expected_prefixes:
            raise BufferUploadError(
                self._sanitize(
                    f"Unsupported mime_type '{mime_type}'; supported: {sorted(_MAGIC_SIGNATURES)}"
                )
            )
        if not any(raw.startswith(sig) for sig in expected_prefixes):
            raise BufferUploadError(
                self._sanitize(
                    f"Magic byte validation failed for {path.name} declared as {mime_norm}."
                )
            )

        b64_filename = base64.b64encode(path.name.encode("utf-8")).decode("ascii")
        b64_org = base64.b64encode(self.org_id.encode("utf-8")).decode("ascii")
        b64_filetype = base64.b64encode(mime_norm.encode("utf-8")).decode("ascii")
        upload_metadata = (
            f"filename {b64_filename},organizationId {b64_org},filetype {b64_filetype}"
        )

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(raw)),
            "Upload-Metadata": upload_metadata,
            "User-Agent": USER_AGENT,
        }
        body = self._http_post_json(
            self.tus_url,
            raw,
            headers,
            timeout=self.upload_timeout,
            retry_transient=False,
            retry_statuses=(429, 503),
            upload_mode=True,
        )
        asset_id = body.get("id")
        if not asset_id:
            raise BufferUploadError("TUS upload response missing asset 'id'.")
        status = str(body.get("status") or "ready")
        if status == "failed":
            raise BufferUploadError(
                self._sanitize(f"TUS upload asset '{asset_id}' reported status='failed'.")
            )
        result = dict(body)
        result["id"] = str(asset_id)
        result["status"] = status
        result.setdefault("source", "")
        return result

    def create_post(
        self,
        channel_id: str,
        text: str,
        mode: str,
        due_at: str | None = None,
        assets: dict[str, Any] | list[dict[str, Any]] | None = None,
        first_comment: str | None = None,
        *,
        scheduling_type: str = "automatic",
        needs_approval: bool = False,
        save_to_draft: bool | None = None,
    ) -> dict[str, Any]:
        """Create a scheduled, queued, draft, or shareNow post on Buffer."""
        if not channel_id or not channel_id.strip():
            raise ValueError("channel_id must be non-empty")
        if mode not in VALID_SHARE_MODES:
            raise ValueError(f"Invalid mode '{mode}'; expected one of {VALID_SHARE_MODES}.")
        if scheduling_type not in VALID_SCHEDULING_TYPES:
            raise ValueError(
                f"Invalid scheduling_type '{scheduling_type}'; expected one of {VALID_SCHEDULING_TYPES}."
            )
        if text is None:
            raise ValueError("text must be a string")
        if len(text) >= MAX_LINKEDIN_TEXT_CHARS:
            raise ValueError(
                f"LinkedIn post text must be < {MAX_LINKEDIN_TEXT_CHARS} chars (got {len(text)})."
            )
        if mode == "customScheduled" and not due_at:
            raise ValueError("due_at is required when mode='customScheduled'.")

        input_obj: dict[str, Any] = {
            "channelId": channel_id.strip(),
            "text": text,
            "mode": mode,
            "schedulingType": scheduling_type,
            "needsApproval": bool(needs_approval),
            "assets": _normalize_assets_input(assets),
        }
        if due_at is not None:
            input_obj["dueAt"] = normalize_datetime_iso(due_at)
        if save_to_draft is not None:
            input_obj["saveToDraft"] = bool(save_to_draft)
        if first_comment is not None and first_comment.strip():
            input_obj["metadata"] = {"linkedin": {"firstComment": first_comment.strip()}}

        data = self.graphql(CREATE_POST_MUTATION, {"input": input_obj}, retry_transient=False)
        payload = data.get("createPost") or {}
        if payload.get("__typename") == "PostActionSuccess" and isinstance(payload.get("post"), dict):
            return payload["post"]
        self._raise_for_mutation_error(payload, "createPost")
        raise BufferAPIError("createPost returned unexpected payload.")

    def edit_post(
        self,
        post_id: str,
        text: str | None = None,
        due_at: str | None = None,
        first_comment: str | None = None,
        *,
        mode: str | None = None,
        scheduling_type: str | None = None,
    ) -> dict[str, Any]:
        """Edit an existing Buffer post while strictly omitting every None field.

        Buffer's EditPostInput clears `text` if null/empty is passed and clears
        `assets` if an empty list is passed, so unspecified fields MUST be omitted.
        """
        if not post_id or not post_id.strip():
            raise ValueError("post_id must be non-empty")
        if all(x is None for x in (text, due_at, first_comment, mode, scheduling_type)):
            raise ValueError(
                "edit_post requires at least one of text, due_at, first_comment, mode, or scheduling_type."
            )

        input_obj: dict[str, Any] = {"id": post_id.strip()}
        if text is not None:
            if len(text) >= MAX_LINKEDIN_TEXT_CHARS:
                raise ValueError(
                    f"LinkedIn post text must be < {MAX_LINKEDIN_TEXT_CHARS} chars (got {len(text)})."
                )
            input_obj["text"] = text
        if due_at is not None:
            input_obj["dueAt"] = normalize_datetime_iso(due_at)
            effective_mode = mode if mode is not None else "customScheduled"
            if effective_mode not in VALID_SHARE_MODES:
                raise ValueError(f"Invalid mode '{effective_mode}'.")
            input_obj["mode"] = effective_mode
        elif mode is not None:
            if mode not in VALID_SHARE_MODES:
                raise ValueError(f"Invalid mode '{mode}'.")
            input_obj["mode"] = mode
        if scheduling_type is not None:
            if scheduling_type not in VALID_SCHEDULING_TYPES:
                raise ValueError(f"Invalid scheduling_type '{scheduling_type}'.")
            input_obj["schedulingType"] = scheduling_type
        if first_comment is not None:
            input_obj["metadata"] = {"linkedin": {"firstComment": first_comment}}

        data = self.graphql(EDIT_POST_MUTATION, {"input": input_obj}, retry_transient=False)
        payload = data.get("editPost") or {}
        if payload.get("__typename") == "PostActionSuccess" and isinstance(payload.get("post"), dict):
            return payload["post"]
        self._raise_for_mutation_error(payload, "editPost")
        raise BufferAPIError("editPost returned unexpected payload.")

    def delete_post(self, post_id: str) -> dict[str, Any]:
        """Delete a Buffer post by ID."""
        if not post_id or not post_id.strip():
            raise ValueError("post_id must be non-empty")
        data = self.graphql(DELETE_POST_MUTATION, {"input": {"id": post_id.strip()}}, retry_transient=False)
        payload = data.get("deletePost") or {}
        if payload.get("__typename") == "DeletePostSuccess":
            return {"deleted": True, "id": str(payload.get("id") or post_id.strip())}
        self._raise_for_mutation_error(payload, "deletePost")
        raise BufferAPIError("deletePost returned unexpected payload.")

    def wait_for_post_delivery(
        self,
        post_id: str,
        *,
        timeout_sec: int = 90,
        poll_sec: int = 5,
    ) -> dict[str, Any]:
        """Poll `get_post` until `status == 'sent'` or `'error'` or timeout expires."""
        deadline = time.monotonic() + max(0, timeout_sec)
        last_post: dict[str, Any] = {}
        while True:
            post = self.get_post(post_id)
            last_post = post
            status = post.get("status")
            if status == "sent":
                return post
            if status == "error":
                err_obj = post.get("error")
                if isinstance(err_obj, dict):
                    raw_err_msg = (
                        err_obj.get("message")
                        or err_obj.get("rawError")
                        or "Unknown delivery error"
                    )
                elif err_obj:
                    raw_err_msg = str(err_obj)
                else:
                    raw_err_msg = "Unknown delivery error"
                err_msg = self._sanitize(str(raw_err_msg))
                raise BufferAPIError(self._sanitize(f"Post '{post_id}' delivery failed: {err_msg}"))
            if time.monotonic() >= deadline:
                raise BufferAPIError(
                    self._sanitize(
                        f"Timed out waiting for post '{post_id}' delivery (last status={status!r})."
                    )
                )
            time.sleep(max(0.1, poll_sec))


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="buffer_client",
        description="Read-only Buffer GraphQL diagnostic CLI (zero secret output).",
    )
    parser.add_argument("--org-id", default=DEFAULT_ORG_ID, help="Buffer organization ID.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("limits", help="Fetch organization limits and entitlements.")

    ch_p = sub.add_parser("channel", help="Inspect a Buffer channel.")
    ch_p.add_argument("--channel-id", required=True, help="Buffer channel ID.")

    posts_p = sub.add_parser("posts", help="List posts on a channel.")
    posts_p.add_argument("--channel-id", required=True, help="Buffer channel ID.")
    posts_p.add_argument(
        "--statuses",
        default="scheduled",
        help="Comma-separated statuses (draft,error,needs_approval,scheduled,sending,sent).",
    )
    posts_p.add_argument("--first", type=int, default=20, help="Max posts to return.")
    posts_p.add_argument("--sort-field", default="dueAt", choices=VALID_SORT_FIELDS)
    posts_p.add_argument("--direction", default="asc", choices=VALID_SORT_DIRECTIONS)

    daily_p = sub.add_parser("daily-limits", help="Fetch daily posting limits.")
    daily_p.add_argument("--channel-ids", required=True, help="Comma-separated channel IDs.")
    daily_p.add_argument("--date", required=True, help="YYYY-MM-DD or full ISO-8601 DateTime.")

    metrics_p = sub.add_parser("metrics", help="Fetch aggregated post metrics.")
    metrics_p.add_argument("--channel-ids", required=True, help="Comma-separated channel IDs.")
    metrics_p.add_argument("--start", required=True, help="Start date/datetime ISO.")
    metrics_p.add_argument("--end", required=True, help="End date/datetime ISO.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    try:
        client = BufferClient(org_id=args.org_id)
        if args.command == "limits":
            result: Any = client.get_organization_limits()
        elif args.command == "channel":
            result = client.get_channel(args.channel_id)
        elif args.command == "posts":
            statuses = [s.strip() for s in args.statuses.split(",") if s.strip()]
            result = client.list_posts(
                args.channel_id,
                statuses,
                first=args.first,
                sort_field=args.sort_field,
                direction=args.direction,
            )
        elif args.command == "daily-limits":
            channel_ids = [c.strip() for c in args.channel_ids.split(",") if c.strip()]
            result = client.get_daily_posting_limits(channel_ids, args.date)
        elif args.command == "metrics":
            channel_ids = [c.strip() for c in args.channel_ids.split(",") if c.strip()]
            result = client.get_aggregated_metrics(channel_ids, args.start, args.end)
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (BufferAPIError, ValueError) as exc:
        print(
            json.dumps({"ok": False, "error": sanitize_secret_text(str(exc))}, indent=2),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
