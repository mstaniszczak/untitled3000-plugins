"""The manifests of the packs with a linter match its code."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from css.stylelint import LINTER as STYLELINT
from javascript.eslint import LINTER as ESLINT
from shared.lintkit.linter import Settings

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(("pack", "linter"), [("javascript", ESLINT), ("css", STYLELINT)])
def test_commands_and_settings(pack: str, linter: object) -> None:
    key = linter.key  # type: ignore[attr-defined]
    data = json.loads((REPO / pack / "plugin.json").read_text(encoding="utf-8"))["contributes"]
    names = ("check_file", "check_project", "clear")
    assert [c["id"] for c in data["commands"]] == [f"{pack}.{key}_{n}" for n in names]
    defaults = {k: s["default"] for k, s in data["settings"].items() if k.startswith(f"{key}.")}
    assert set(defaults) == {f"{key}.{f}" for f in Settings.__dataclass_fields__}
    assert Settings.from_lookup(key, lambda k, _default: defaults[k]) == Settings()
    readme = (REPO / pack / "README.md").read_text(encoding="utf-8")
    assert all(c["title"] in readme for c in data["commands"])
