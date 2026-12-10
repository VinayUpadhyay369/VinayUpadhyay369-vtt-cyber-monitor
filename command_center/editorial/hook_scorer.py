#!/usr/bin/env python3
"""Viral Above-the-Fold 210-Char Hook Scorer & Copy Gate (Feature F9).

Evaluates LinkedIn post copy against a 100-point rubric covering:
  1. Scroll-Stopping Curiosity Gap / Contrarian Tension (0-25)
  2. Concrete Technical Specificity / Metrics / Standards (0-25)
  3. Mobile Fold Cleanliness within opening 210 chars (0-15)
  4. Plain-Text LinkedIn Compliance (0-20)
  5. Lead-Magnet / High-Engagement CTA Strength (0-15)

Hard-fail compliance checks (always exit 2 and cap score <= 89):
  - Empty / whitespace-only copy
  - Character length >= 3000 (2999 max allowed)
  - Raw Markdown syntax (**, __, # headings, backticks, [text](url), pipe tables)
  - Missing #VinaysTakeOnTech brand hashtag

Exit codes:
  - 0: score >= min_score (default 90) AND zero compliance violations
  - 2: score < min_score OR any compliance violation
  - 1: missing/unreadable input file or invalid CLI arguments

Pure Python 3.12 stdlib only — zero external dependencies, 100% standalone.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

MAX_LINKEDIN_CHARS = 3000  # Strictly < 3000 allowed (2999 max)
ABOVE_THE_FOLD_CHARS = 210
DEFAULT_MIN_SCORE = 90

_SENSITIVE_ENV_VARS = ("BUFFER_API_KEY", "BUFFER_ACCESS_TOKEN", "BUFFER_WEBHOOK_URL")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE)

# Hard-fail raw Markdown patterns
_MD_BOLD_RE = re.compile(r"\*\*|__[^_\n]+__")
_MD_HEADING_RE = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]+\S")
_MD_BACKTICK_RE = re.compile(r"`")
_MD_LINK_DEST_VALID_RE = re.compile(
    r"(?:[A-Za-z][A-Za-z0-9+.-]{0,31}://\S|mailto:\S|www\.[^\s@/.]+\.[^\s@/.]+)",
    re.IGNORECASE,
)
_MD_TABLE_RE = re.compile(r"(?m)(?:^[ \t]*\|(?:[ \t]*:?-{1,}:?[ \t]*\|)+[ \t]*\r?$|^[ \t]*:?-{3,}:?[ \t]*\|)")

_BRAND_HASHTAG_RE = re.compile(r"(?<!\w)#vinaystakeontech\b", re.IGNORECASE)
_HASHTAG_RE = re.compile(r"(?<!\w)#[A-Za-z][A-Za-z0-9_]{1,50}")
_MENTION_RE = re.compile(r"(?<!\w)@[A-Za-z0-9_.-]+")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_ANY_URL_RE = re.compile(
    r"(?:https?://\S+|"
    r"(?<![A-Za-z#])[A-Za-z][A-Za-z0-9+.-]{0,31}://\S+|"
    r"://\S+|"
    r"mailto:\S+|"
    r"(?<![A-Za-z0-9@])www\.[^\s@/.]+(?:\.[^\s@/.]+)+(?:[:/?#]\S*)?)",
    re.IGNORECASE,
)
_BOLD_URL_TRAIL_WRAPPERS = '.,;:!?>"\']}\u201d\u2019'
_EMAIL_LOCAL_CLASS = r"\w.$%&'*+/=?^{|}~!-"
_EMAIL_RE = re.compile(
    rf"(?<![{_EMAIL_LOCAL_CLASS}])[{_EMAIL_LOCAL_CLASS}]+@"
    r"(?:[\w-]+(?:\.[\w-]+)*\.(?:[^\W\d_]{2,}|xn--[A-Za-z0-9-]{2,})|"
    r"\[IPv6:[0-9A-Fa-f:.]+\]|"
    r"\[(?:\d{1,3}\.){3}\d{1,3}\]|"
    r"(?:\d{1,3}\.){3}\d{1,3}\b|"
    r"localhost\b)",
    re.IGNORECASE,
)

# Plain-English connector/function words for natural prose vs. keyword-stuffing detection
_PROSE_CONNECTORS: frozenset[str] = frozenset({
    "the", "to", "of", "in", "a", "an", "is", "are", "was", "were",
    "that", "this", "these", "those", "for", "on", "with", "as", "and",
    "your", "you", "our", "we", "not", "from", "by", "it", "its", "or",
    "be", "at", "if", "when", "how", "why", "what", "into", "than",
    "their", "they", "them", "more", "most", "but", "can", "will",
    "has", "have", "had", "do", "does", "did", "about", "over", "after",
    "before", "under", "between", "across", "every", "still", "only",
    "while", "where", "which", "who", "no", "without", "within", "through",
    "because", "instead", "first", "real", "should", "must", "need",
})

# Rubric lexical signal patterns
_TENSION_TERMS_RE = re.compile(
    r"\b(most|stop|why|myth|broken|wrong|hidden|real\s+reason|vs\.?|killed|"
    r"fail(?:ed|s|ing)?|never|instead\s+of|don'?t|trap|cost(?:s|ing|ly)?|mistake|"
    r"silent|blind\s*spot|audit|risk|zero-?day|breach(?:es|ed)?|outage|bottleneck|"
    r"lock-?in|trade-?off|reality|nobody|unpopular|truth|expose[ds]?|stall(?:ed|s)?|"
    r"bleed(?:ing|s)?|fragile|overlooked|dangerous|critical|lies|vanity|quietly|"
    r"harvested|decrypted|exploitation|triggers?|challenge|gap|sprawl|shadow|"
    r"unmanaged|breaks?|draining|erod(?:e|es|ing)|active(?:ly)?|los(?:e|es|ing)|"
    r"blast\s+radius|breakout)\b",
    re.IGNORECASE,
)
_OPEN_LOOP_RE = re.compile(
    r"(\b[1-9]\d?(?:[ \t]*-[ \t]*|[ \t]+)(?:[a-zA-Z0-9&/+_.][a-zA-Z0-9&/+_.-]*[ \t]+){0,3}(?:gates?|steps?|pillars?|rules?|traps?|lessons?|layers?|"
    r"decisions?|mistakes?|checks?|ways?|slides?|shifts?|metrics?|frameworks?|formulas?|principles?|"
    r"controls?|questions?|signals?|reasons?|actions?|moves?)\b|"
    r"\b(?:framework|blueprint|playbook|breakdown|architecture|checklist|how\s+to|"
    r"here'?s|here\s+is|here\s+are|what\s+actually|what\s+changed|what\s+matters|"
    r"the\s+real|formulas?|benchmarks?|benchmarked|deep\s+dive|inside|broken\s+down|"
    r"before\s+you(?:r)?)\b|[?:—])",
    re.IGNORECASE,
)
_GENERIC_OPENER_RE = re.compile(
    r"(excited\s+to\s+share|happy\s+to\s+announce|thrilled\s+to\s+(?:share|announce)|"
    r"pleased\s+to\s+(?:share|announce)|just\s+posted|check\s+out\s+my|"
    r"good\s+morning\s+everyone|hello\s+network|i\s+am\s+proud\s+to|new\s+blog\s+post)",
    re.IGNORECASE,
)
_METRIC_RE = re.compile(
    r"(?=[0-9$]|[A-Za-z]{3})(\b\d+(?:\.\d+)?%|\$\d+(?:[.,]\d+)?[KMBkmb]?|\b\d+(?:\.\d+)?[ \t-]*"
    r"(?:ms|us|µs|sec|secs|min|mins|minutes?|hr|hrs|hours?|days?|weeks?|months?|years?|"
    r"gbps|tbps|mbps|pps|x|slides?|gates?|layers?|pillars?|ports?|nodes?|zones?)\b|"
    r"\bCVE-\d{4}-\d{4,}\b|\bCVSS[ \t]*v?\d(?:\.\d)?\b|\b(?:10|25|40|50|100|200|400|800)G\b|\b99\.9\d*%?|"
    r"\b(?:mttd|mtta|mttc|mttr|sla|slo|rto|rpo|roi|tco|capex|opex|epss|kev)\b)",
    re.IGNORECASE,
)
_STANDARDS_RE = re.compile(
    r"\b(?=[A-Za-z0-9]{2})(nist(?:\s+(?:csf|sp|ir|ai|fips))?|iso(?:/iec)?\s*\d{4,5}|rfc\s*\d{3,5}|"
    r"ieee\s*802\.\d+(?:[A-Za-z_]\w*)?|togaf(?:\s*10)?|cobit(?:\s*2019)?|pmp|pmi|evm|"
    r"mitre(?:\s+(?:att&ck|atlas))?|owasp|cisa|ztmm|zero\s*trust|ztna|sase|sse|"
    r"bgp|evpn|vxlan|rocev2|pfc|ecn|mlo|wi-?fi\s*7|802\.11be|oauth\s*2\.1|spiffe|spire|"
    r"pqc|fips\s*20[345]|ml-?kem|soc|ccde|finops|focus|sd-?wan|ngfw|siem|cnapp|"
    r"pam|nac|pki|mssp|mdr|pdppl|ncsa|stix|taxii|tlp|sigma|ebpf|uec|mcp|"
    r"kubernetes|tls(?:\s*1\.3)?|ipsec|tiber-?eu|asvs|ssdf|ssvc|ctem|sbom|"
    r"waf|waap|dlp|iam|edr|xdr|soar|ndr|cti|dspm|itdr|ips|ids|vpn|firewall|"
    r"llm|genai|api|mfa|fido2|sso|cve|cloud|vlan|vrf|mpls|dci)\b",
    re.IGNORECASE,
)
_CTA_ACTION_RE = re.compile(
    r"\b(comment|drop|share\s+your|reply|which|how\s+(?:are|do)\s+you|"
    r"what(?:'s|\s+is)\s+your|agree\s+or\s+disagree|save\s+this|bookmark|"
    r"let\s+me\s+know|where\s+do\s+you|would\s+you|tell\s+me|dm\s+me|"
    r"type\s+\"?[a-z0-9_-]+\"?|below)\b",
    re.IGNORECASE,
)
_EXEC_CLOSE_RE = re.compile(
    r"\b(bottom\s+line|takeaway|verdict|rule\s+of\s+thumb|architect|ciso|cto|"
    r"board|cfo|blueprint|summary|key\s+insight|production|enterprise)\b",
    re.IGNORECASE,
)


def sanitize_secret_text(text: str) -> str:
    result = str(text)
    for var in _SENSITIVE_ENV_VARS:
        val = os.environ.get(var, "")
        if val and len(val) >= 4:
            result = result.replace(val, "[REDACTED]")
    return _BEARER_RE.sub(r"\1[REDACTED]", result)


def _trim_url_outer_wrappers(
    text: str,
    start: int,
    raw: str,
    *,
    line_counts: tuple[int, int, int, int, int] | None = None,
) -> tuple[str, str]:
    """Peel outer closing wrapper delimiters ('>', '\"', unbalanced ')') from a URI match.

    Never peels bare trailing ':' or '?' directly on a URL so query strings and
    scheme colons cannot inject phantom rubric points; preserves trailing
    sentence punctuation ONLY when it sits strictly outside an explicitly opened
    outer wrapper such as '(https://docs.example.com/#overview):'.
    """
    end = len(raw)
    open_p = raw.count("(")
    close_p = raw.count(")")

    # If the token ends with sentence punctuation immediately after an outer
    # closing wrapper whose matching opener precedes this match on the same line,
    # preserve that outer sentence punctuation (e.g., '(https://.../#overview):').
    punct_idx = len(raw.rstrip(".,;:!?"))
    if 0 < punct_idx < end:
        if line_counts is None:
            line_start = text.rfind("\n", 0, start) + 1
            line_open_p = text.count("(", line_start, start)
            line_close_p = text.count(")", line_start, start)
            line_lt = text.count("<", line_start, start)
            line_gt = text.count(">", line_start, start)
            line_quote = text.count('"', line_start, start)
        else:
            line_open_p, line_close_p, line_lt, line_gt, line_quote = line_counts

        last_body_ch = raw[punct_idx - 1]
        wrapped_close = (
            (last_body_ch == ")" and close_p > open_p and line_open_p > line_close_p)
            or (last_body_ch == ">" and line_lt > line_gt)
            or (last_body_ch == '"' and line_quote % 2 == 1)
        )
        if wrapped_close:
            end = punct_idx

    if end == len(raw) and end > 0:
        if raw[-1] in '>"':
            end = len(raw.rstrip('>"'))
        elif raw[-1] == ")" and close_p > open_p:
            peel = min(end - len(raw.rstrip(")")), close_p - open_p)
            end -= peel
            close_p -= peel

    while end > 0:
        ch = raw[end - 1]
        if ch in '>"':
            end -= 1
        elif ch == ")" and close_p > open_p:
            end -= 1
            close_p -= 1
        else:
            break
    return raw[:end], raw[end:]


def _mask_urls_equal_len(text: str) -> str:
    """Replace URI tokens with equal-length spaces while preserving outer wrapper delimiters.

    Guarantees len(out) == len(text) so downstream character-offset slices
    ([:140], [:210], [:700], [-tail_len:]) stay strictly aligned and URL
    #fragments / /@handles cannot leak into hashtag, brand-hashtag, or mention checks.
    """
    out: list[str] = []
    last_end = 0
    line_open_p = 0
    line_close_p = 0
    line_lt = 0
    line_gt = 0
    line_quote = 0

    for match in _ANY_URL_RE.finditer(text):
        m_start = match.start()
        between = text[last_end:m_start]
        out.append(between)
        nl = between.rfind("\n")
        if nl != -1:
            line_open_p = between.count("(", nl + 1)
            line_close_p = between.count(")", nl + 1)
            line_lt = between.count("<", nl + 1)
            line_gt = between.count(">", nl + 1)
            line_quote = between.count('"', nl + 1)
        else:
            line_open_p += between.count("(")
            line_close_p += between.count(")")
            line_lt += between.count("<")
            line_gt += between.count(">")
            line_quote += between.count('"')

        raw = match.group(0)
        core, trailing = _trim_url_outer_wrappers(
            text,
            m_start,
            raw,
            line_counts=(line_open_p, line_close_p, line_lt, line_gt, line_quote),
        )
        out.append((" " * len(core)) + trailing)

        line_open_p += raw.count("(")
        line_close_p += raw.count(")")
        line_lt += raw.count("<")
        line_gt += raw.count(">")
        line_quote += raw.count('"')
        last_end = match.end()

    out.append(text[last_end:])
    return "".join(out)


def _mask_bare_urls_for_bold_check(text: str) -> str:
    """Mask bare URI tokens so path segments like /__final__/ never trigger bold false positives,
    while peeling trailing sentence punctuation, outer wrappers, and Markdown bold delimiters (** / __)."""
    out: list[str] = []
    last_end = 0
    line_dunder_count = 0

    for match in _ANY_URL_RE.finditer(text):
        between = text[last_end : match.start()]
        out.append(between)
        nl = between.rfind("\n")
        if nl != -1:
            line_dunder_count = between.count("__", nl + 1)
        else:
            line_dunder_count += between.count("__")

        raw = match.group(0)
        end = len(raw)
        open_p = raw.count("(")
        close_p = raw.count(")")
        peeled_dunder = 0

        if end > 0:
            if raw[-1] in _BOLD_URL_TRAIL_WRAPPERS:
                end = len(raw.rstrip(_BOLD_URL_TRAIL_WRAPPERS))
            elif raw[-1] == ")" and close_p > open_p:
                peel = min(end - len(raw.rstrip(")")), close_p - open_p)
                end -= peel
                close_p -= peel

        while end > 0:
            ch = raw[end - 1]
            if ch in _BOLD_URL_TRAIL_WRAPPERS:
                end -= 1
            elif ch == ")" and close_p > open_p:
                end -= 1
                close_p -= 1
            elif end >= 2 and raw[end - 2] == "*" and ch == "*":
                end -= 2
            elif (
                end >= 2
                and raw[end - 2] == "_"
                and ch == "_"
                and (line_dunder_count + peeled_dunder) % 2 == 1
            ):
                end -= 2
                peeled_dunder += 1
            else:
                break

        suffix = raw[end:]
        out.append(" " + suffix)
        line_dunder_count += suffix.count("__")
        last_end = match.end()

    out.append(text[last_end:])
    return "".join(out)


def _mask_non_prose_tokens(text: str, *, url_masked: str | None = None) -> str:
    """Replace URIs, standalone emails, @mentions, and #hashtags with equal-length spaces.

    Preserves exact character offsets so downstream slices ([:210], [:700],
    [-tail_len:]) stay aligned with stripped text and tokens straddling a slice
    boundary cannot leak fragments into the slice.
    """
    def _spaces(match: re.Match[str]) -> str:
        return " " * len(match.group(0))

    masked = _mask_urls_equal_len(text) if url_masked is None else url_masked
    masked = _EMAIL_RE.sub(_spaces, masked)
    masked = _MENTION_RE.sub(_spaces, masked)
    masked = _HASHTAG_RE.sub(_spaces, masked)
    return masked


def _has_raw_markdown_link(text: str) -> bool:
    """Detect CommonMark raw Markdown links [label](dest [title]) in strictly O(n) time.

    Supports RFC 3986 URI schemes (including 1-char schemes), mailto:, and www.
    destinations; balanced parentheses in URLs; angle-bracket destinations (<...>);
    horizontal whitespace padding inside (...); and optional CommonMark link titles
    ("...", '...', and (...)).
    """
    if "](" not in text or ")" not in text or "[" not in text:
        return False

    for line in text.splitlines():
        if "[" not in line or "](" not in line or ")" not in line:
            continue

        line_len = len(line)
        scan_pos = 0

        # Cached single-pass paren matching for the current whitespace-free run [run_start, run_end)
        run_end = -1
        run_open_to_close: dict[int, int] = {}
        run_stack: list[int] = []
        run_first_unmatched_close = -1

        # Lazily built single-pass paren matching for parenthesized CommonMark link titles (...)
        title_paren_match: dict[int, int] | None = None

        pos = 0
        while True:
            close_idx = line.find("](", pos)
            if close_idx == -1:
                break
            pos = close_idx + 2

            # Validate non-empty [label] with no nested [ or ] over disjoint [scan_pos, close_idx)
            last_open = line.rfind("[", scan_pos, close_idx)
            valid_label = (
                last_open != -1
                and (close_idx - last_open) > 1
                and line.find("]", last_open + 1, close_idx) == -1
            )
            scan_pos = close_idx + 1
            if not valid_label:
                continue

            open_p = close_idx + 1
            i = close_idx + 2
            while i < line_len and line[i] in " \t":
                i += 1
            if i >= line_len:
                continue

            # Parse destination (either <...> or unbracketed balanced-paren token)
            if line[i] == "<":
                next_lt = line.find("<", i + 1)
                bound = next_lt if next_lt != -1 else line_len
                gt = line.find(">", i + 1, bound)
                if gt == -1:
                    continue
                dest = line[i + 1 : gt]
                if not dest or not _MD_LINK_DEST_VALID_RE.match(dest):
                    continue
                after_dest = gt + 1
            else:
                if not _MD_LINK_DEST_VALID_RE.match(line, i):
                    continue
                if i >= run_end:
                    r_end_sp = line.find(" ", i)
                    r_end_tb = line.find("\t", i)
                    if r_end_sp == -1:
                        r_end = r_end_tb if r_end_tb != -1 else line_len
                    elif r_end_tb == -1:
                        r_end = r_end_sp
                    else:
                        r_end = r_end_sp if r_end_sp < r_end_tb else r_end_tb

                    # Fast-path when the destination slice [i, r_end) contains no '(' or ')'
                    if line.find("(", i, r_end) == -1 and line.find(")", i, r_end) == -1:
                        dest = line[i:r_end]
                        if not dest or not _MD_LINK_DEST_VALID_RE.match(dest):
                            continue
                        after_dest = r_end
                    else:
                        r_start = i
                        while r_start > 0 and line[r_start - 1] not in " \t":
                            r_start -= 1
                        run_end = r_end
                        run_open_to_close = {}
                        run_stack = []
                        run_first_unmatched_close = -1
                        for idx in range(r_start, r_end):
                            c = line[idx]
                            if c == "(":
                                run_stack.append(idx)
                            elif c == ")":
                                if run_stack:
                                    run_open_to_close[run_stack.pop()] = idx
                                elif run_first_unmatched_close == -1:
                                    run_first_unmatched_close = idx
                        if i == open_p + 1:
                            if open_p in run_open_to_close:
                                dest_end = run_open_to_close[open_p]
                                dest = line[i:dest_end]
                                if dest and _MD_LINK_DEST_VALID_RE.match(dest):
                                    return True
                                continue
                            if not run_stack or run_stack[-1] != open_p:
                                continue
                            dest_end = run_end
                        else:
                            if run_first_unmatched_close != -1:
                                dest_end = run_first_unmatched_close
                                dest = line[i:dest_end]
                                if dest and _MD_LINK_DEST_VALID_RE.match(dest):
                                    return True
                                continue
                            if run_stack:
                                continue
                            dest_end = run_end
                        dest = line[i:dest_end]
                        if not dest or not _MD_LINK_DEST_VALID_RE.match(dest):
                            continue
                        after_dest = dest_end
                else:
                    if i == open_p + 1:
                        if open_p in run_open_to_close:
                            dest_end = run_open_to_close[open_p]
                            dest = line[i:dest_end]
                            if dest and _MD_LINK_DEST_VALID_RE.match(dest):
                                return True
                            continue
                        if not run_stack or run_stack[-1] != open_p:
                            continue
                        dest_end = run_end
                    else:
                        if run_first_unmatched_close != -1:
                            dest_end = run_first_unmatched_close
                            dest = line[i:dest_end]
                            if dest and _MD_LINK_DEST_VALID_RE.match(dest):
                                return True
                            continue
                        if run_stack:
                            continue
                        dest_end = run_end
                    dest = line[i:dest_end]
                    if not dest or not _MD_LINK_DEST_VALID_RE.match(dest):
                        continue
                    after_dest = dest_end

            # Immediate ')' (for <...>) OR horizontal whitespace + optional CommonMark title + ')'
            if after_dest < line_len and line[after_dest] == ")":
                return True

            k = after_dest
            while k < line_len and line[k] in " \t":
                k += 1
            if k == after_dest or k >= line_len:
                continue
            if line[k] == ")":
                return True

            opener = line[k]
            if opener in ('"', "'"):
                m = k + 1
                while m < line_len:
                    if line[m] == "\\" and m + 1 < line_len:
                        m += 2
                        continue
                    if line[m] == opener:
                        break
                    m += 1
                if m >= line_len or line[m] != opener:
                    continue
                after_title = m + 1
            elif opener == "(":
                if title_paren_match is None:
                    title_paren_match = {}
                    t_stack: list[int] = []
                    idx = 0
                    while idx < line_len:
                        if line[idx] == "\\" and idx + 1 < line_len:
                            idx += 2
                            continue
                        if line[idx] == "(":
                            t_stack.append(idx)
                        elif line[idx] == ")" and t_stack:
                            title_paren_match[t_stack.pop()] = idx
                        idx += 1
                close_title = title_paren_match.get(k, -1)
                if close_title == -1:
                    continue
                after_title = close_title + 1
            else:
                continue

            while after_title < line_len and line[after_title] in " \t":
                after_title += 1
            if after_title < line_len and line[after_title] == ")":
                return True

    return False


def detect_compliance_violations(text: str, *, url_masked: str | None = None) -> list[str]:
    """Return list of hard-fail LinkedIn plain-text compliance violations."""
    violations: list[str] = []
    if not text or not text.strip():
        violations.append("EMPTY_TEXT: Post copy is empty or whitespace-only.")
        return violations

    if len(text) >= MAX_LINKEDIN_CHARS:
        violations.append(
            f"CHAR_LIMIT_EXCEEDED: Post length is {len(text)} chars (must be strictly < {MAX_LINKEDIN_CHARS}, max 2999)."
        )

    if _MD_BOLD_RE.search(_mask_bare_urls_for_bold_check(text)):
        violations.append("RAW_MARKDOWN_BOLD: Detected raw Markdown bold syntax (** or __); use plain text only.")
    if _MD_HEADING_RE.search(text):
        violations.append("RAW_MARKDOWN_HEADING: Detected raw Markdown heading (# / ##); use plain text uppercase/line breaks.")
    if _MD_BACKTICK_RE.search(text):
        violations.append("RAW_MARKDOWN_BACKTICK: Detected backtick code formatting (`); LinkedIn renders backticks literally.")
    if _has_raw_markdown_link(text):
        violations.append("RAW_MARKDOWN_LINK: Detected Markdown link syntax [label](url); paste bare https:// URLs only.")
    if _MD_TABLE_RE.search(text):
        violations.append("RAW_MARKDOWN_TABLE: Detected Markdown pipe table; use clean plain-text bullets instead.")

    url_masked_raw = _mask_urls_equal_len(text) if url_masked is None else url_masked
    if not _BRAND_HASHTAG_RE.search(url_masked_raw):
        violations.append("MISSING_BRAND_HASHTAG: Required #VinaysTakeOnTech brand hashtag not found.")

    return violations


def score_post_copy(text: str, *, min_score: int = DEFAULT_MIN_SCORE) -> dict[str, Any]:
    """Score LinkedIn copy on the 100-point VTT Viral Hook & Compliance rubric."""
    if min_score < 0 or min_score > 100:
        raise ValueError(f"min_score must be within 0..100, got {min_score}")

    char_count = len(text)
    stripped = text.strip()
    above_fold = stripped[:ABOVE_THE_FOLD_CHARS]
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    first_line = lines[0] if lines else ""

    url_masked_raw = _mask_urls_equal_len(text) if stripped else ""
    violations = detect_compliance_violations(text, url_masked=url_masked_raw if stripped else None)
    issues: list[str] = []
    suggestions: list[str] = []

    if not stripped:
        return {
            "score": 0,
            "passed": False,
            "min_score": min_score,
            "char_count": char_count,
            "above_the_fold_chars": 0,
            "above_the_fold_preview": "",
            "breakdown": {
                "curiosity_and_tension": 0,
                "technical_specificity": 0,
                "mobile_fold_cleanliness": 0,
                "plain_text_compliance": 0,
                "cta_strength": 0,
            },
            "compliance_violations": violations,
            "issues": ["Post text is empty."],
            "suggestions": ["Write a contrarian or metric-backed opening hook within the first 210 characters."],
        }

    # Mask URIs with equal-length spaces first so URL #fragments and /@handles
    # cannot leak into hashtag, brand-hashtag, or @mention detection, then mask
    # standalone emails, @mentions, and #hashtags on full stripped text BEFORE
    # slicing so exact character offsets are preserved across [:140]/[:210]/[:700]/[-tail_len:].
    lead_ws = len(text) - len(text.lstrip())
    url_masked = url_masked_raw[lead_ws : lead_ws + len(stripped)]
    rubric_stripped = _mask_non_prose_tokens(stripped, url_masked=url_masked)
    rubric_above_fold = rubric_stripped[:ABOVE_THE_FOLD_CHARS]
    rubric_body_head = rubric_stripped[:700]
    tag_mention_spans = [
        (_match.start(), _match.end())
        for _pattern in (_HASHTAG_RE, _MENTION_RE)
        for _match in _pattern.finditer(url_masked)
    ]
    if tag_mention_spans:
        non_tag_mention_chars = list(stripped)
        for _s, _e in tag_mention_spans:
            non_tag_mention_chars[_s:_e] = [" "] * (_e - _s)
        non_tag_mention_text = "".join(non_tag_mention_chars)
    else:
        non_tag_mention_text = stripped
    content_char_count = len(re.sub(r"\s+", " ", non_tag_mention_text).strip())

    # 1. Curiosity Gap / Contrarian Tension (0..25)
    tension_hits_fold = len({m.group(0).lower() for m in _TENSION_TERMS_RE.finditer(rubric_above_fold)})
    tension_hits_body = len({m.group(0).lower() for m in _TENSION_TERMS_RE.finditer(rubric_body_head)})
    loop_hits_fold = len({m.group(0).lower() for m in _OPEN_LOOP_RE.finditer(rubric_above_fold)})

    tension_pts = min(
        13,
        (9 if tension_hits_fold >= 1 else 0)
        + min(4, max(0, tension_hits_fold - 1) * 4)
        + min(4, tension_hits_body * 2),
    )
    loop_pts = min(
        12,
        (7 if loop_hits_fold >= 1 else 0) + min(5, max(0, loop_hits_fold - 1) * 5),
    )
    generic_penalty = 12 if _GENERIC_OPENER_RE.search(rubric_above_fold[:140]) else 0

    curiosity_score = max(0, min(25, tension_pts + loop_pts - generic_penalty))
    if generic_penalty:
        issues.append("Weak generic LinkedIn opener detected in opening 140 chars.")
        suggestions.append("Replace generic opener ('Excited to share...') with a contrarian architectural claim or quantified failure mode.")
    if curiosity_score < 18:
        issues.append("Opening 210 characters lack strong curiosity gap or contrarian tension.")
        suggestions.append("Lead with a concrete trade-off, myth-busting claim, or numbered architectural promise in Line 1.")

    # 2. Concrete Technical Specificity / Metrics / Standards (0..25)
    metrics_fold = len({m.group(0).lower() for m in _METRIC_RE.finditer(rubric_above_fold)})
    metrics_all = len({m.group(0).lower() for m in _METRIC_RE.finditer(rubric_stripped)})
    standards_fold = len({m.group(0).lower() for m in _STANDARDS_RE.finditer(rubric_above_fold)})
    standards_all = len({m.group(0).lower() for m in _STANDARDS_RE.finditer(rubric_stripped)})

    metric_pts = min(12, metrics_fold * 6 + min(8, metrics_all * 2))
    standard_pts = min(13, standards_fold * 5 + min(9, standards_all * 3))
    specificity_score = max(0, min(25, metric_pts + standard_pts))
    if specificity_score < 18:
        issues.append("Limited concrete metrics, SLAs, or enterprise standards/protocols.")
        suggestions.append("Anchor the hook and body with measurable numbers (%, ms, $, CVE/CVSS) and named standards (NIST, ISO, RFC, TOGAF, BGP/EVPN).")

    # 3. Mobile Fold Cleanliness (0..15)
    fold_score = 0
    first_len = len(first_line)
    if 20 <= first_len <= 140:
        fold_score += 6
    elif 141 <= first_len <= 175:
        fold_score += 3
    elif 10 <= first_len < 20:
        fold_score += 3
    else:
        issues.append(f"Opening line is {first_len} chars (ideal mobile first line is 20-140 chars).")
        suggestions.append("Break the first line at <=140 chars so mobile LinkedIn readers grasp the thesis instantly.")

    if "\n" in above_fold:
        fold_score += 5
    else:
        issues.append("No line break inside the opening 210-character mobile fold.")
        suggestions.append("Add a blank line break after your opening punchline inside the first 210 characters.")

    avg_line_len = sum(len(ln) for ln in lines) / max(1, len(lines))
    has_early_hashtag = bool(_HASHTAG_RE.search(url_masked[:140]))
    if len(lines) >= 3 and avg_line_len <= 160 and not has_early_hashtag:
        fold_score += 4
    elif len(lines) >= 2 and not has_early_hashtag:
        fold_score += 2
    else:
        if has_early_hashtag:
            issues.append("Hashtag placed inside the opening 140-char hook reduces mobile readability.")
            suggestions.append("Move all hashtags to the bottom of the post.")
        elif len(lines) < 3:
            issues.append("Copy lacks scannable multi-line paragraph structure.")
            suggestions.append("Use short 1-2 sentence paragraphs and clean plain-text bullets.")
    fold_score = max(0, min(15, fold_score))

    # 4. Plain-Text LinkedIn Compliance (0..20)
    compliance_score = 0
    has_md_violation = any(v.startswith("RAW_MARKDOWN_") for v in violations)
    if not has_md_violation:
        compliance_score += 6

    if content_char_count >= 260 and char_count < MAX_LINKEDIN_CHARS:
        compliance_score += 4
    elif 150 <= content_char_count < 260 and char_count < MAX_LINKEDIN_CHARS:
        compliance_score += 2
        issues.append(f"Post is concise ({content_char_count} substantive chars); expand to >=260 chars for full practitioner depth.")
        suggestions.append("Expand body to 600-1,800 chars with concrete practitioner guidance.")
    elif 1 <= content_char_count < 150 and char_count < MAX_LINKEDIN_CHARS:
        compliance_score += 1
        issues.append(f"Post is very short ({content_char_count} substantive chars); add architectural depth.")
        suggestions.append("Expand body to 600-1,800 chars with concrete practitioner guidance.")

    if _BRAND_HASHTAG_RE.search(url_masked):
        compliance_score += 4

    urls = _URL_RE.findall(stripped)
    if urls:
        compliance_score += 3
    else:
        issues.append("No primary https:// source URL found in copy.")
        suggestions.append("Include at least one verified primary OEM, RFC, NIST, or CISA https:// reference URL.")

    hashtags = _HASHTAG_RE.findall(url_masked)
    if 2 <= len(hashtags) <= 8:
        compliance_score += 3
    elif len(hashtags) == 1:
        compliance_score += 1
        suggestions.append("Use 3-5 focused technical hashtags including #VinaysTakeOnTech.")
    elif len(hashtags) > 8:
        issues.append(f"Too many hashtags ({len(hashtags)}); keep to 3-6 focused tags.")
        suggestions.append("Trim hashtags to 3-6 domain-specific tags to avoid spam signals.")
    compliance_score = max(0, min(20, compliance_score))

    # 5. Lead-Magnet / High-Engagement CTA Strength (0..15)
    tail_len = max(260, int(len(stripped) * 0.45))
    rubric_closing_window = rubric_stripped[-tail_len:]
    cta_score = 0
    if "?" in rubric_closing_window:
        cta_score += 5
    else:
        issues.append("Closing section lacks a direct discussion question (?).")
        suggestions.append("End with a crisp practitioner question that invites comments within the 45-minute Golden Hour.")

    cta_hits = len({m.group(0).lower() for m in _CTA_ACTION_RE.finditer(rubric_closing_window)})
    if cta_hits >= 2:
        cta_score += 7
    elif cta_hits == 1:
        cta_score += 5
    else:
        issues.append("Missing explicit comment-trigger or peer engagement CTA.")
        suggestions.append("Add a specific prompt such as 'Comment BLUEPRINT for the checklist' or 'Which metric does your board track first?'.")

    if _EXEC_CLOSE_RE.search(rubric_closing_window):
        cta_score += 3
    cta_score = max(0, min(15, cta_score))

    # 6. Anti-Keyword-Stuffing & Substantive Prose Depth Guard
    mentions = _MENTION_RE.findall(url_masked)
    prose_text = rubric_stripped
    prose_char_count = len(re.sub(r"\s+", " ", prose_text).strip())
    prose_tokens = re.findall(r"[A-Za-z0-9$%'-]+(?:\.[A-Za-z0-9]+)*", prose_text)
    prose_word_count = len(prose_tokens)
    lower_tokens = [tok.lower() for tok in prose_tokens]
    connector_count = sum(1 for tok in lower_tokens if tok in _PROSE_CONNECTORS)
    connector_ratio = connector_count / max(1, prose_word_count)
    raw_token_counts = Counter(prose_tokens)
    jargon_num_count = 0
    rubric_signal_count = 0
    for tok, cnt in raw_token_counts.items():
        is_jargon = (
            any(ch.isdigit() for ch in tok)
            or (len(tok) >= 2 and tok.isupper() and tok.isalpha())
            or bool(_STANDARDS_RE.fullmatch(tok))
        )
        if is_jargon:
            jargon_num_count += cnt
            rubric_signal_count += cnt
        elif (
            _TENSION_TERMS_RE.fullmatch(tok)
            or _OPEN_LOOP_RE.fullmatch(tok)
            or _METRIC_RE.fullmatch(tok)
            or _CTA_ACTION_RE.fullmatch(tok)
            or _EXEC_CLOSE_RE.fullmatch(tok)
        ):
            rubric_signal_count += cnt
    jargon_num_ratio = jargon_num_count / max(1, prose_word_count)
    rubric_signal_ratio = rubric_signal_count / max(1, prose_word_count)

    # Repetition, dominance, lexical diversity, and consecutive connector-flood metrics
    max_identical_run = 0
    cur_identical_run = 0
    prev_tok = ""
    max_connector_run = 0
    cur_connector_run = 0
    for tok in lower_tokens:
        if tok == prev_tok:
            cur_identical_run += 1
        else:
            prev_tok = tok
            cur_identical_run = 1
        if cur_identical_run > max_identical_run:
            max_identical_run = cur_identical_run

        if tok in _PROSE_CONNECTORS:
            cur_connector_run += 1
            if cur_connector_run > max_connector_run:
                max_connector_run = cur_connector_run
        else:
            cur_connector_run = 0

    token_counts = Counter(lower_tokens)
    top_word_count = token_counts.most_common(1)[0][1] if token_counts else 0
    max_word_share = top_word_count / max(1, prose_word_count)
    lexical_diversity = len(token_counts) / max(1, prose_word_count)

    stuffing_reasons: list[str] = []
    if prose_word_count < 36 or content_char_count < 260 or prose_char_count < 230:
        stuffing_reasons.append(
            f"insufficient prose depth ({prose_word_count} words, {prose_char_count} prose chars, "
            f"{content_char_count} non-tag/mention chars; need >=36 words, >=230 prose chars & >=260 non-tag/mention chars)"
        )
    if len(mentions) > 8:
        stuffing_reasons.append(f"excessive @mention spam ({len(mentions)} mentions > 8)")
    if connector_ratio < 0.10:
        stuffing_reasons.append(f"low natural prose structure (connector ratio {connector_ratio:.2f} < 0.10)")
    if connector_ratio > 0.50 or max_connector_run >= 5:
        stuffing_reasons.append(
            f"unnatural connector flooding (ratio {connector_ratio:.2f}, max consecutive connectors {max_connector_run})"
        )
    if max_identical_run >= 3:
        stuffing_reasons.append(f"consecutive repeated word run detected (length {max_identical_run} >= 3)")
    if prose_word_count >= 15 and max_word_share > 0.18:
        stuffing_reasons.append(f"excessive single-word repetition (top-word share {max_word_share:.2f} > 0.18)")
    if 0 < prose_word_count < 120 and lexical_diversity < 0.55:
        stuffing_reasons.append(f"low lexical diversity ({lexical_diversity:.2f} < 0.55 for {prose_word_count}-word post)")
    if jargon_num_ratio > 0.48 or (jargon_num_ratio > 0.30 and connector_ratio < 0.14):
        stuffing_reasons.append(f"excessive acronym/standards/metric cramming (density {jargon_num_ratio:.2f})")
    if rubric_signal_ratio > 0.55 or (rubric_signal_ratio > 0.38 and connector_ratio < 0.14):
        stuffing_reasons.append(
            f"excessive rubric-keyword density ({rubric_signal_ratio:.2f} at connector ratio {connector_ratio:.2f})"
        )

    stuffing_detected = bool(stuffing_reasons)
    if stuffing_detected:
        issues.append(
            "KEYWORD_STUFFING_OR_LOW_PROSE_DEPTH: " + "; ".join(stuffing_reasons) + "."
        )
        suggestions.append(
            "Write coherent, substantive practitioner prose (>=36 words, >=230 prose chars, <=8 @mentions) explaining architectural trade-offs instead of keyword-stuffed or mention-padded fragments."
        )

    raw_total = curiosity_score + specificity_score + fold_score + compliance_score + cta_score

    if violations:
        penalized = max(0, raw_total - 15 * len(violations))
        final_score = min(89, penalized)
        if stuffing_detected:
            final_score = min(78, final_score)
        passed = False
    elif stuffing_detected:
        final_score = min(78, max(0, raw_total))
        passed = final_score >= min_score
    else:
        final_score = min(100, max(0, raw_total))
        passed = final_score >= min_score

    return {
        "score": final_score,
        "raw_score": raw_total,
        "passed": passed,
        "min_score": min_score,
        "char_count": char_count,
        "above_the_fold_chars": len(above_fold),
        "above_the_fold_preview": above_fold,
        "breakdown": {
            "curiosity_and_tension": curiosity_score,
            "technical_specificity": specificity_score,
            "mobile_fold_cleanliness": fold_score,
            "plain_text_compliance": compliance_score,
            "cta_strength": cta_score,
        },
        "compliance_violations": violations,
        "issues": issues,
        "suggestions": suggestions,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hook_scorer",
        description="Score LinkedIn post copy (above-the-fold 210 chars + plain-text compliance) against the >=90/100 VTT quality gate.",
    )
    parser.add_argument(
        "--text-file",
        required=True,
        help="Path to UTF-8 text file containing LinkedIn post copy.",
    )
    parser.add_argument(
        "--min-score",
        type=int,
        default=DEFAULT_MIN_SCORE,
        help="Minimum passing score threshold (default: 90).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output to stdout (always JSON by default).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.min_score < 0 or args.min_score > 100:
        print(
            json.dumps({"ok": False, "error": f"--min-score must be within 0..100, got {args.min_score}"}),
            file=sys.stderr,
        )
        return 1

    text_path = Path(args.text_file)
    if not text_path.is_file():
        print(
            json.dumps({"ok": False, "error": f"Text file not found: {sanitize_secret_text(str(text_path))}"}),
            file=sys.stderr,
        )
        return 1

    try:
        content = text_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(
            json.dumps({"ok": False, "error": sanitize_secret_text(str(exc))}),
            file=sys.stderr,
        )
        return 1

    result = score_post_copy(content, min_score=args.min_score)
    result["text_file"] = str(text_path)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
