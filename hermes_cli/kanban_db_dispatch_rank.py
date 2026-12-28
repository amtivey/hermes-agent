"""Dispatch order: which card goes first, on one board and between boards.

Split out of ``hermes_cli.kanban_db_dispatch``, which re-imports these names at
the bottom of the module. Its helpers are reached late-bound via ``_kbd``, so
monkeypatching ``kanban_db_dispatch.<name>`` keeps working.
"""

from __future__ import annotations

import sqlite3
from typing import Optional


def _lane_rows(
    conn: sqlite3.Connection, status: str, floor: Optional[tuple[int, int]] = None,
) -> list[sqlite3.Row]:
    """Unclaimed rows of one lane in dispatch order, down to ``floor`` (:func:`top_dispatch_rank`)."""
    rows = conn.execute(
        "SELECT id, assignee, priority, created_at FROM tasks "
        f"WHERE status = '{status}' AND claim_lock IS NULL "
        "ORDER BY priority DESC, created_at ASC"
    ).fetchall()
    return rows if floor is None else [row for row in rows if _dispatch_rank(row) <= floor]


def _dispatch_rank(row: sqlite3.Row) -> tuple[int, int]:
    """Sort key of a card on every board alike: highest priority first, then oldest."""
    return (-(row["priority"] or 0), row["created_at"] or 0)


def top_dispatch_rank(
    conn: sqlite3.Connection,
    *,
    board: Optional[str] = None,
    default_assignee: Optional[str] = None,
    max_in_progress_per_profile: Optional[int] = None,
) -> Optional[tuple[int, int]]:
    """Rank of the first card this board could spawn now, or None. Lower ranks go first.

    Applies the gates of :func:`hermes_cli.kanban_db_dispatch._dispatch_lane_task`, so a card that waits out a
    respawn guard or a full profile doesn't hold back the other boards.
    """
    profile_exists = _kbd._profile_exists_fn()
    default_assignee = _kbd._resolve_default_assignee(default_assignee)
    ranks = []
    for lane in ("ready", "review") if _kbd.review_dispatch_enabled() else ("ready",):
        for row in _lane_rows(conn, lane):
            assignee = row["assignee"] or (default_assignee if lane == "ready" else None)
            if not assignee or (profile_exists is not None and not profile_exists(assignee)):
                continue
            if max_in_progress_per_profile and conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE status = 'running' AND assignee = ?", (assignee,),
            ).fetchone()[0] >= max_in_progress_per_profile:
                continue
            if _kbd.check_respawn_guard(conn, row["id"], lane=lane, board=board) is None:
                ranks.append(_dispatch_rank(row))
                break
    return min(ranks, default=None)


from hermes_cli import kanban_db_dispatch as _kbd  # last: breaks the import cycle
