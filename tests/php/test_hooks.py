"""The start hooks (php/hooks.py): the pack's settings become intelephense's and twiggy's,
below the user's own; twiggy never runs the project's PHP in an untrusted folder."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from untitled3000 import api

from php.hooks import intelephense_start, twiggy_start

PLUGIN_DIR = Path(__file__).resolve().parents[2] / "php"


def _start(
    server: str,
    *,
    settings: Mapping[str, Any] | None = None,
    pack: Mapping[str, Any] | None = None,
    trusted: bool = True,
    init: Any = None,
    os_name: Any = "windows",
    root: Path = Path("C:/work/my shop"),
) -> api.ServerStart:
    return api.ServerStart(
        server=server,
        plugin="php",
        command=(server, "--stdio"),
        settings=dict(settings or {}),
        initialization_options=init,
        env={},
        root=root,
        single_file=False,
        trusted=trusted,
        pack_settings=dict(pack or {}),
        plugin_dir=PLUGIN_DIR,
        os=os_name,
    )


DEFAULTS = {
    "intelephense.php_version": "",
    "intelephense.max_file_size": 5000000,
    "twiggy.framework": "symfony",
    "twiggy.php_executable": "",
    "twiggy.symfony_console_path": "",
    "twiggy.vanilla_twig_environment_path": "",
}


def test_intelephense_gets_the_pack_settings() -> None:
    pack = {**DEFAULTS, "intelephense.php_version": "8.3.0"}
    out = intelephense_start(_start("intelephense", pack=pack))
    assert out is not None
    assert out.settings == {
        "intelephense": {"environment": {"phpVersion": "8.3.0"}, "files": {"maxSize": 5000000}}
    }
    assert out.command == ("intelephense", "--stdio")  # untouched, user's command included


def test_intelephense_without_a_version_sets_only_the_size() -> None:
    out = intelephense_start(_start("intelephense", pack=DEFAULTS))
    assert out is not None
    assert out.settings == {"intelephense": {"files": {"maxSize": 5000000}}}


def test_the_users_intelephense_settings_win() -> None:
    mine = {"intelephense": {"environment": {"phpVersion": "7.4.0"}, "files": {"maxSize": 10}}}
    pack = {**DEFAULTS, "intelephense.php_version": "8.3.0", "intelephense.max_file_size": 99}
    assert intelephense_start(_start("intelephense", settings=mine, pack=pack)) is None
    other = {"intelephense": {"stubs": ["Core"]}}
    out = intelephense_start(_start("intelephense", settings=other, pack=pack))
    assert out is not None
    assert out.settings["intelephense"]["stubs"] == ["Core"]
    assert out.settings["intelephense"]["environment"] == {"phpVersion": "8.3.0"}


@pytest.mark.parametrize("bad", ["x", 0, -5, True, None])
def test_a_bad_size_is_ignored(bad: Any) -> None:
    pack = {"intelephense.max_file_size": bad}
    assert intelephense_start(_start("intelephense", pack=pack)) is None


def test_a_foreign_settings_shape_is_left_alone() -> None:
    assert (
        intelephense_start(_start("intelephense", settings={"intelephense": 3}, pack=DEFAULTS))
        is None
    )
    out = twiggy_start(_start("twiggy", settings={"twiggy": "x"}, pack=DEFAULTS, trusted=False))
    assert out is not None and out.settings == {"twiggy": {"framework": "ignore"}}  # safety wins
    assert twiggy_start(_start("twiggy", settings={"twiggy": "x"}, pack=DEFAULTS)) is None


def test_the_licence_key_is_passed_on_and_never_written_to_a_note() -> None:
    key = "SECRET-LICENCE-123"
    start = _start("intelephense", pack={**DEFAULTS, "intelephense.php_version": "8.2"},
                   init={"licenceKey": key})  # fmt: skip
    out = intelephense_start(start)
    assert out is not None
    assert out.initialization_options == {"licenceKey": key}
    assert key not in repr(out.notes) and key not in repr(out.settings)


def test_twiggy_gets_the_pack_settings_in_a_trusted_folder() -> None:
    pack = {
        **DEFAULTS,
        "twiggy.framework": "twig",
        "twiggy.php_executable": "C:\\Program Files\\PHP 8.3\\php.exe",
        "twiggy.symfony_console_path": "app\\bin\\console",
        "twiggy.vanilla_twig_environment_path": "D:/web/twig env.php",
    }
    out = twiggy_start(_start("twiggy", pack=pack))
    assert out is not None
    assert out.settings == {
        "twiggy": {
            "framework": "twig",
            "phpExecutable": "C:\\Program Files\\PHP 8.3\\php.exe",
            "symfonyConsolePath": "app\\bin\\console",
            "vanillaTwigEnvironmentPath": "D:/web/twig env.php",
        }
    }
    assert out.notes == ()


def test_twiggy_defaults_in_a_trusted_folder() -> None:
    out = twiggy_start(_start("twiggy", pack=DEFAULTS))
    assert out is not None and out.settings == {"twiggy": {"framework": "symfony"}}


def test_the_users_twiggy_settings_win_in_a_trusted_folder() -> None:
    mine = {"twiggy": {"framework": "craft", "phpExecutable": "php8"}}
    pack = {**DEFAULTS, "twiggy.php_executable": "other-php"}
    assert twiggy_start(_start("twiggy", settings=mine, pack=pack)) is None


@pytest.mark.parametrize("framework", ["symfony", "craft", "twig", None])
def test_untrusted_folder_forces_framework_ignore(framework: str | None) -> None:
    mine: dict[str, Any] = {"twiggy": {"framework": framework}} if framework else {}
    pack = {**DEFAULTS, "twiggy.framework": "symfony", "twiggy.php_executable": "php"}
    out = twiggy_start(_start("twiggy", settings=mine, pack=pack, trusted=False))
    assert out is not None
    assert out.settings["twiggy"]["framework"] == "ignore"
    assert any("not trusted" in n for n in out.notes)


def test_untrusted_with_ignore_already_set_is_quiet() -> None:
    out = twiggy_start(
        _start("twiggy", settings={"twiggy": {"framework": "ignore"}}, trusted=False)
    )
    assert out is None


def test_hooks_do_not_change_the_start_hooks_input() -> None:
    mine = {"twiggy": {"framework": "symfony"}}
    start = _start("twiggy", settings=mine, trusted=False)
    twiggy_start(start)
    assert mine == {"twiggy": {"framework": "symfony"}}
    assert start.settings == mine
