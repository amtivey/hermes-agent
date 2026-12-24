"""Triage prompts name the board's project, so specs don't tell workers to find out which repo a card is for."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_decompose, kanban_specify


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv("HERMES_KANBAN_BOARD", raising=False)
    kb.init_db()
    return home


def _user_prompt(run) -> str:
    """The user message ``run`` sends for a fresh triage card on the current board."""
    with kbc.connect_closing() as conn:
        task_id = kb.create_task(conn, title="rough idea", triage=True)
    reply = json.dumps({"fanout": False, "title": "Tight title", "body": "spec"})
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])
    with patch("agent.auxiliary_client.call_llm", return_value=response) as call:
        assert run(task_id).ok
    return call.call_args.kwargs["messages"][1]["content"]


RUNS = pytest.mark.parametrize("run", [kanban_specify.specify_task, kanban_decompose.decompose_task])


@RUNS
def test_prompt_names_the_project_of_the_current_board(kanban_home, tmp_path, monkeypatch, run):
    for slug in ("sim", "other"):
        kb.create_board(slug, name=f"Board {slug}", description=f"About {{{slug}}}", default_workdir=str(tmp_path / slug))
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "sim")
    prompt = _user_prompt(run)
    assert "Board: Board sim\n" in prompt
    assert "Board description: About {sim}\n" in prompt
    assert f"Project folder: {tmp_path / 'sim'}\n" in prompt
    assert "other" not in prompt


@RUNS
def test_board_without_a_project_claims_none(kanban_home, run):
    prompt = _user_prompt(run)
    assert "Board: " in prompt
    assert "Board description:" not in prompt and "Project folder:" not in prompt
