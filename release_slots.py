"""Rule 20 slot finder + displacement policy for 'without fail' product releases (Rule 23).

Company grid (AST, UTC+3): 10:30, 14:30, 18:30, 22:30.
Spacing: >=150 min same channel, >=90 min cross channel (live Buffer scheduled posts).
If the earliest valid slot is > DISPLACE_IF_HOURS away, the earliest non-release Company post
(not a 🚀 / "Official Source" release and not a 🚨 zero-day) is moved to the next free slot and the
release takes its place. Moves use editPost customScheduled; every move is returned for the report.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import buffer_publish

AST = timezone(timedelta(hours=3))
COMPANY = "6adddd022f1f5ed648c718d5"
PERSONAL = "6a244779c687a22dd469cdc4"
GRID = ((10, 30), (14, 30), (18, 30), (22, 30))
SAME_MIN, CROSS_MIN = 150, 90
HORIZON_DAYS = 8
DISPLACE_IF_HOURS = 24
PROTECTED_MARKERS = ("🚀", "Official Source", "🚨", "ZERO-DAY")


def _dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def fetch_scheduled(api_key: str, org_id: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ch in (COMPANY, PERSONAL):
        q = """query($input: PostsInput!, $first: Int){posts(input:$input, first:$first){edges{node{id channelId dueAt text}}}}"""
        v = {"first": 100, "input": {"organizationId": org_id, "filter": {"status": ["scheduled"], "channelIds": [ch]},
                                      "sort": [{"field": "dueAt", "direction": "asc"}]}}
        data = buffer_publish._graphql_request(api_key, q, v)
        for e in ((data.get("posts") or {}).get("edges")) or []:
            n = (e or {}).get("node") or {}
            d = _dt(n.get("dueAt"))
            if d:
                out.append({"id": n["id"], "channel": n["channelId"], "due": d, "text": n.get("text") or ""})
    return out


def _free(slot: datetime, occupied: list[tuple[datetime, str]], channel: str) -> bool:
    for d, ch in occupied:
        gap = abs((slot - d).total_seconds()) / 60
        if gap < (SAME_MIN if ch == channel else CROSS_MIN):
            return False
    return True


def grid_slots(now_utc: datetime, channel: str = COMPANY):
    base = now_utc.astimezone(AST) + timedelta(minutes=30)
    for day in range(HORIZON_DAYS):
        d = (base + timedelta(days=day)).date()
        for h, m in GRID:
            s = datetime(d.year, d.month, d.day, h, m, tzinfo=AST).astimezone(timezone.utc)
            if s >= base.astimezone(timezone.utc):
                yield s


def first_free(now_utc: datetime, occupied: list[tuple[datetime, str]], channel: str = COMPANY, after: datetime | None = None):
    for s in grid_slots(now_utc, channel):
        if after and s <= after:
            continue
        if _free(s, occupied, channel):
            return s
    return None


def plan_release_slot(now_utc: datetime, scheduled: list[dict[str, Any]]) -> dict[str, Any]:
    """Return {'slot': dt, 'moves': [(post, new_dt)]}. Pure function (no API calls)."""
    occ = [(p["due"], p["channel"]) for p in scheduled]
    slot = first_free(now_utc, occ)
    moves: list[tuple[dict[str, Any], datetime]] = []
    if slot is not None and (slot - now_utc) <= timedelta(hours=DISPLACE_IF_HOURS):
        return {"slot": slot, "moves": moves}
    movable = sorted(
        (p for p in scheduled if p["channel"] == COMPANY and p["due"] > now_utc + timedelta(minutes=45)
         and not any(m in p["text"] for m in PROTECTED_MARKERS)),
        key=lambda p: p["due"],
    )
    for victim in movable:
        rest = [(p["due"], p["channel"]) for p in scheduled if p["id"] != victim["id"]]
        if not _free(victim["due"], rest, COMPANY):
            continue
        rel_occ = rest + [(victim["due"], COMPANY)]
        new = first_free(now_utc, rel_occ, after=victim["due"])
        if new is None:
            continue
        if slot is None or victim["due"] < slot:
            return {"slot": victim["due"], "moves": [(victim, new)]}
    return {"slot": slot, "moves": moves}


def apply_moves(api_key: str, moves) -> list[dict[str, str]]:
    done = []
    q = """mutation($input: EditPostInput!){editPost(input:$input){__typename ... on PostActionSuccess{post{id dueAt}} ... on MutationError{message}}}"""
    for post, new in moves:
        v = {"input": {"id": post["id"], "mode": "customScheduled", "dueAt": new.strftime("%Y-%m-%dT%H:%M:%S.000Z")}}
        res = buffer_publish._graphql_request(api_key, q, v)
        done.append({"id": post["id"], "from": post["due"].isoformat(), "to": new.isoformat(),
                     "result": str((res.get("editPost") or {}).get("__typename"))})
    return done
