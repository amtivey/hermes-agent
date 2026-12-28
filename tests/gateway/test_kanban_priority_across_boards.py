"""The boards share the host's worker slots, so a tick hands them out by card priority, not in board order."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from gateway import kanban_watchers_dispatcher as kwd
from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd


@pytest.fixture
def tick(tmp_path, monkeypatch):
    """``tick(slots)`` runs one tick with that many free slots and returns the titles it spawned, in order."""
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(kbd, "_memory_pressure_level", lambda sample=None: "ok")
    kb.init_db()
    for slug in ("aaa", "zzz"):
        kb.create_board(slug)
    spawned: list[str] = []
    monkeypatch.setattr(kbd, "_default_spawn", lambda task, workspace, board=None: spawned.append(task.title))

    def run(slots):
        spawned.clear()
        settings = kwd._resolve_dispatcher_settings({"max_in_progress": slots}, kb)
        kwd._KanbanDispatcher(kb, settings).tick_once()
        return list(spawned)
    return run


def _card(board, title, priority, *, age=0, status="ready", rate_limited=False):
    now = int(time.time())
    conn = kbc.connect(board=board)
    try:
        tid = kb.create_task(conn, title=title, assignee="default", priority=priority)
        with kb.write_txn(conn):
            conn.execute("UPDATE tasks SET created_at = ?, status = ? WHERE id = ?", (now - age, status, tid))
            if rate_limited:
                conn.execute("INSERT INTO task_runs (task_id, profile, status, outcome, started_at, ended_at) "
                             "VALUES (?, 'default', 'rate_limited', 'rate_limited', ?, ?)", (tid, now, now))
    finally:
        conn.close()


def test_the_highest_priority_goes_first_whatever_its_board(tick):
    _card("aaa", "a1", 1)
    _card("zzz", "z5", 5)
    assert tick(1) == ["z5"]


def test_one_urgent_card_does_not_pull_the_rest_of_its_board_ahead(tick):
    _card("aaa", "a20", 20)
    _card("aaa", "a0", 0)
    _card("zzz", "z10", 10)
    assert tick(2) == ["a20", "z10"]
    assert tick(3) == ["a0"]  # held back, not dropped


def test_equal_priority_goes_to_the_oldest_card(tick):
    _card("aaa", "new", 0, age=10)
    _card("zzz", "old", 0, age=1000)
    assert tick(1) == ["old"]


def test_a_review_counts_with_its_own_priority(tick):
    _card("aaa", "review1", 1, status="review")
    _card("zzz", "z5", 5)
    assert tick(1) == ["z5"]


def test_a_card_that_cannot_start_does_not_hold_the_slots(tick):
    _card("zzz", "z50", 50, rate_limited=True)
    _card("aaa", "a1", 1)
    _card("aaa", "a0", 0, age=10)
    assert tick(2) == ["a1", "a0"]


@pytest.mark.parametrize("reset_in", ["run", "worker log"])
def test_a_card_held_until_its_quota_resets_gives_up_its_turn(tick, reset_in):
    """The base cooldown is over; only the provider's reset time, wherever it was recorded, still holds z50."""
    _card("zzz", "z50", 50)
    now = int(time.time())
    with kbc.connect_closing(board="zzz") as conn:
        tid = kb.list_tasks(conn)[0].id
        reset = {"quota_resets_at": now + 7200} if reset_in == "run" else {}
        with kb.write_txn(conn):
            conn.execute("INSERT INTO task_runs (task_id, profile, status, outcome, started_at, ended_at, metadata) "
                         "VALUES (?, 'default', 'rate_limited', 'rate_limited', ?, ?, ?)",
                         (tid, now - 3600, now - 3600, json.dumps(reset)))
    if reset_in == "worker log":
        log = kb.worker_log_path(tid, board="zzz")
        log.parent.mkdir(parents=True, exist_ok=True)
        when = time.strftime("%b %d, %I%p", time.gmtime(now + 7200))
        log.write_text(f"You've hit your weekly limit · resets {when} (UTC)\n", encoding="utf-8")
    _card("zzz", "z10", 10)
    _card("aaa", "a20", 20)
    _card("aaa", "a0", 0)
    assert tick(2) == ["a20", "z10"]
