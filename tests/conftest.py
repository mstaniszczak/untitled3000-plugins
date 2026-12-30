from __future__ import annotations

import sys
from pathlib import Path

import pytest

FAKE_TOOL = Path(__file__).with_name("fake_tool.py")


def fake_tool(mode: str) -> list[str]:
    """A ``tool_path`` setting that runs the fake tool in ``mode``."""
    return [sys.executable, str(FAKE_TOOL), mode]


def real_tool(name: str) -> list[str]:
    """A ``tool_path`` setting that runs the dev dependency ``black`` / ``isort``."""
    return [sys.executable, "-m", name]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    return root


# The plugins that declare "api": 2 (vim, c64_asm, black_format, isort_format): every
# retired Plugin API spelling is an error in their tests. The formatters share the files
# listed in FORMATTER_TESTS (a new top-level test file is not strict until it is listed).
# The other plugins stay on "api": 1 until they are moved.
STRICT_API_2 = ("vim", "c64_asm")
FORMATTER_TESTS = (
    "test_engine.py",
    "test_jsonc.py",
    "test_lookup.py",
    "test_manifests.py",
    "test_plugin.py",
    "test_process.py",
    "test_real_tools.py",
    "test_textedit.py",
    "test_wsl.py",
)


def _is_api_2_test(path: Path) -> bool:
    here = Path(__file__).parent
    if path.parent == here:
        return path.name in FORMATTER_TESTS
    return path.parent.name in STRICT_API_2 and path.parent.parent == here


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if _is_api_2_test(item.path):
            item.add_marker(pytest.mark.api_2_strict)
            item.add_marker(
                pytest.mark.filterwarnings("error::untitled3000.api.PluginApiDeprecationWarning")
            )


@pytest.fixture(autouse=True)
def _retired_spellings_are_errors(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``U3K_PLUGIN_API_DEPRECATIONS=error`` for the api 2 plugins' tests (the editor's own
    switch; the warning filter above covers fakes, which never reach the editor's facades)."""
    if request.node.get_closest_marker("api_2_strict") is not None:
        monkeypatch.setenv("U3K_PLUGIN_API_DEPRECATIONS", "error")
