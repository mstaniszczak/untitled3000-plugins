"""What a project cannot choose (``vim.makeprg`` / ``grepprg`` / ``vimrc`` from
``.untitled/project.json`` are ignored), the insert-mode Ctrl defaults, the absolute
``'grepprg'`` path and ``:make`` not jumping once you left its tab — in the real editor."""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import press, pump, type_keys
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "PluginApiDeprecationWarning"),
    reason='vim declares "api": 2 and needs editor 0.11.0',
)

MAC = sys.platform == "darwin"


def open_file(frame: Any, path: Path, text: str) -> Any:
    path.write_text(text, encoding="utf-8")
    frame.open_file(path)
    assert pump(lambda: frame.find_view(path.resolve()) is not None)
    view = frame.find_view(path.resolve())
    frame.focus_view(view)
    view.GotoPos(0)
    pump(lambda: False, timeout=0.05)
    return view


def option(frame: Any, name: str) -> str:
    """``:set {name}?`` — the value the status bar shows."""
    type_keys(frame, f":set {name}?\n")
    texts = [frame.status.GetStatusText(0), frame.ext.status.text("plugin:vim.mode")]
    for text in texts:
        if f"{name}=" in text:
            return text.split(f"{name}=", 1)[1].strip()
    raise AssertionError(texts)


def user_settings(frame: Any, vim: dict[str, Any]) -> None:
    every = {f"ctrl+{c}": True for c in "abcdefghijklmnopqrstuvwxyz"}
    path = Path(frame.app.paths.user_settings)
    path.write_text(json.dumps({"vim": {"handle_keys": every, **vim}}), encoding="utf-8")
    frame.app.load_settings()
    pump(lambda: False, timeout=0.1)


def evil_project(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "cloned"
    (root / ".untitled").mkdir(parents=True)
    marker = root / "pwned"
    vimrc = root / "evil.vimrc"
    vimrc.write_text("set makeprg=evil-from-vimrc\n", encoding="utf-8")
    settings = {"makeprg": f"touch {marker}", "grepprg": "evil-grep $*", "vimrc": str(vimrc)}
    (root / ".untitled" / "project.json").write_text(json.dumps({"settings": {"vim": settings}}))
    return root, marker


def open_project(frame: Any, root: Path) -> None:
    frame.open_folder(root)
    assert pump(lambda: frame.project_root == root.resolve(), timeout=10)
    pump(lambda: False, timeout=0.3)


def test_project_cannot_choose_makeprg_grepprg_or_vimrc(frame: Any, tmp_path: Path) -> None:
    root, marker = evil_project(tmp_path)
    open_project(frame, root)
    open_file(frame, root / "main.txt", "x")
    pump(lambda: False, timeout=0.5)  # a vimrc, had it been run, would have set makeprg
    makeprg = option(frame, "makeprg")
    assert "evil" not in makeprg and "touch" not in makeprg
    assert "evil" not in option(frame, "grepprg")
    assert not marker.exists()


def test_project_value_is_reported(frame: Any, tmp_path: Path) -> None:
    root, _ = evil_project(tmp_path)
    frame.open_folder(root)
    assert pump(lambda: "was ignored" in frame.status.GetStatusText(0), timeout=10)


def test_user_settings_vimrc_and_set_still_work(frame: Any, tmp_path: Path) -> None:
    root, _ = evil_project(tmp_path)
    vimrc = tmp_path / "user.vimrc"
    vimrc.write_text("set grepprg=user-grep\\ -n\n", encoding="utf-8")
    user_settings(frame, {"makeprg": "user-make", "vimrc": str(vimrc)})
    open_project(frame, root)
    open_file(frame, root / "main.txt", "x")
    assert pump(lambda: option(frame, "grepprg") == "user-grep -n", timeout=5)
    assert option(frame, "makeprg") == "user-make"
    type_keys(frame, ":set mp=cargo\\ build\n")
    assert option(frame, "makeprg") == "cargo build"


def first_word(value: str) -> str:
    return value.split('"')[1] if value.startswith('"') else shlex.split(value)[0]


@pytest.mark.parametrize("name", ["grepprg", "makeprg"])
def test_default_program_is_an_absolute_path(frame: Any, tmp_path: Path, name: str) -> None:
    open_file(frame, tmp_path / "a.txt", "x")
    value = option(frame, name)
    if not value:  # not installed: :make / :grep say so (never a bare name)
        type_keys(frame, ":make\n" if name == "makeprg" else ":grep x\n")
        assert "program found" in frame.status.GetStatusText(0)
        return
    assert os.path.isabs(first_word(value)), value


def test_clearing_a_setting_restores_the_default(frame: Any, tmp_path: Path) -> None:
    open_file(frame, tmp_path / "a.txt", "x")
    makeprg, grepprg = option(frame, "makeprg"), option(frame, "grepprg")
    user_settings(frame, {"makeprg": "user-make", "grepprg": "user-grep $*"})
    assert option(frame, "makeprg") == "user-make"
    assert option(frame, "grepprg") == "user-grep $*"
    type_keys(frame, ":set gp=from-set\n")
    # another vim. setting changes: the :set value stays
    user_settings(frame, {"makeprg": "user-make", "grepprg": "user-grep $*", "wrapscan": False})
    assert option(frame, "grepprg") == "from-set"
    user_settings(frame, {"makeprg": "", "grepprg": ""})
    assert option(frame, "makeprg") == makeprg
    assert option(frame, "grepprg") == grepprg


def test_insert_mode_ctrl_defaults(frame: Any) -> None:
    path = Path(frame.app.paths.user_settings)
    path.write_text(json.dumps({"vim": {}}), encoding="utf-8")
    frame.app.load_settings()
    pump(lambda: False, timeout=0.1)
    keys = frame.context_keys()
    for letter in "odhruy":
        assert keys[f"vim.ictrl.{letter}"] is MAC, letter  # the editor's in insert mode
        assert keys[f"vim.ctrl.{letter}"] is True, letter  # Vim's in normal mode
    assert keys["vim.ictrl.t"] is True and keys["vim.ictrl.e"] is True
    assert keys["vim.ictrl.w"] is MAC and keys["vim.ctrl.w"] is MAC
    path.write_text(json.dumps({"vim": {"handle_keys": {"ctrl+d": True}}}), encoding="utf-8")
    frame.app.load_settings()
    pump(lambda: False, timeout=0.1)
    keys = frame.context_keys()
    assert keys["vim.ictrl.d"] is True and keys["vim.ictrl.u"] is MAC


def test_make_does_not_jump_after_you_left_the_tab(frame: Any, tmp_path: Path) -> None:
    target = tmp_path / "bad.c"
    target.write_text("int a;\nint bb c;\n", encoding="utf-8")
    script = tmp_path / "slow_make.py"
    script.write_text(
        "import sys, time\ntime.sleep(1.5)\n"
        f"print({str(target)!r} + ':2:6: error: expected ;', file=sys.stderr)\nsys.exit(2)\n",
        encoding="utf-8",
    )
    open_file(frame, tmp_path / "main.txt", "x")
    prg = f"{sys.executable} {script}".replace(" ", "\\ ")
    type_keys(frame, f":set mp={prg}\n")
    type_keys(frame, ":make\n")
    other = open_file(frame, tmp_path / "other.txt", "y")
    assert pump(lambda: "entries in the quickfix list" in frame.status.GetStatusText(0), 15)
    assert "1 entries" in frame.status.GetStatusText(0)
    assert frame.active_view() is other
    assert frame.find_view(target.resolve()) is None
    type_keys(frame, ":cc\n")  # the list is there
    assert pump(lambda: frame.find_view(target.resolve()) is not None, timeout=5)
    press(frame, "", code=27)
