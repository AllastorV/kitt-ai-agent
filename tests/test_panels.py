import datetime
import os
import subprocess
import time
from pathlib import Path

import pytest

from kitt.ui.hud_more import append_note, find_files, find_note, parse_minutes, parse_query, readable
from kitt.ui.hud_tools import git_commit, git_undo


def test_parse_minutes_units_and_label() -> None:
    assert parse_minutes("20 dk çay") == (20.0, "çay")
    assert parse_minutes("90 sec") == (1.5, "")
    assert parse_minutes("1.5 hour focus") == (90.0, "focus")
    with pytest.raises(ValueError):
        parse_minutes("soon")


def test_file_search_filters_by_words_extension_and_age(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    new = tmp_path / "sub" / "Invoice March.pdf"
    old = tmp_path / "invoice old.pdf"
    other = tmp_path / "invoice.txt"
    for f in (new, old, other):
        f.write_text("x")
    week_ago = time.time() - 20 * 86400
    os.utime(old, (week_ago, week_ago))
    words, exts, days = parse_query("invoice ext:pdf days:7")
    assert (words, exts, days) == (["invoice"], {".pdf"}, 7.0)
    rows = find_files([tmp_path], words, exts, days, time.time())
    assert [r[1] for r in rows] == [new]


def test_agent_json_lines_become_readable_text() -> None:
    assert readable('{"type":"result","result":"All tests pass"}') == "All tests pass"
    assert readable('{"type":"assistant","message":{"content":[{"type":"text","text":"Editing cart.py"}]}}') == "Editing cart.py"
    assert readable("\x1b[32mplain line\x1b[0m") == "plain line"


def test_notes_append_and_find(tmp_path: Path) -> None:
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "Launch Plan.md").write_text("# Plan", encoding="utf-8")
    path = append_note(str(tmp_path), "buy milk", datetime.datetime(2026, 1, 2, 9, 30))
    assert path.read_text(encoding="utf-8").endswith("- 2026-01-02 09:30 · buy milk\n")
    assert find_note(str(tmp_path), "launch") == tmp_path / "work" / "Launch Plan.md"


def test_diff_undo_is_recoverable_and_commit_works(tmp_path: Path) -> None:
    repo = str(tmp_path)
    run = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, check=True)
    run("init", "-q")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    (tmp_path / "a.txt").write_text("one\n")
    run("add", "-A")
    run("commit", "-qm", "init")
    (tmp_path / "a.txt").write_text("two\n")
    ok, _ = git_undo(repo)
    assert ok and (tmp_path / "a.txt").read_text() == "one\n"
    assert "K.I.T.T. undo" in run("stash", "list").stdout
    (tmp_path / "b.txt").write_text("new\n")
    ok, _ = git_commit(repo, "K.I.T.T.: add b")
    assert ok and run("log", "-1", "--format=%s").stdout.strip() == "K.I.T.T.: add b"
    assert git_undo(repo)[0] is False
