"""A real Symfony project on disk (skipped when it is not there): the outline of its
controllers and entities, and go to definition from a controller. The first and the second
lookup are timed (``pytest -s`` prints them)."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from php.defs import Request, Snapshot, find_definitions, forget
from php.outline import outline

ROOT = Path(os.environ.get("PHP_XDEBUG_DEMO", "."))
CONTROLLER = "src/Controller/BlogController.php"

pytestmark = pytest.mark.skipif(
    not os.environ.get("PHP_XDEBUG_DEMO") or not (ROOT / CONTROLLER).is_file(),
    reason="set PHP_XDEBUG_DEMO to a Symfony project",
)


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    forget()
    yield
    forget()


def _snapshot() -> Snapshot:
    skip = {"vendor", "var", "node_modules", ".git"}
    paths = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for name in filenames:
            paths.append(Path(dirpath, name).relative_to(ROOT).as_posix())
    return Snapshot(str(ROOT), tuple(sorted(paths)), 1)


def _lookup(snap: Snapshot, needle: str, at: int = 1) -> tuple[list[tuple[str, int]], float]:
    path = ROOT / CONTROLLER
    text = path.read_bytes().decode("utf-8")
    i = text.index(needle) + at
    t0 = time.perf_counter()
    locs = find_definitions(Request("php", text, i, str(path)), snap)
    elapsed = time.perf_counter() - t0
    return [(Path(x.path).relative_to(ROOT).as_posix(), x.line) for x in locs], elapsed


def test_outline_of_controllers_and_entities() -> None:
    files = sorted((ROOT / "src/Controller").rglob("*.php")) + sorted(
        (ROOT / "src/Entity").rglob("*.php")
    )
    assert files
    for f in files:
        text = f.read_bytes().decode("utf-8")
        t0 = time.perf_counter()
        nodes = outline(text)
        assert time.perf_counter() - t0 < 2.0
        classes = [c for n in nodes for c in ([n] if n.kind != "namespace" else n.children)]
        assert classes, f
        assert any(c.children for c in classes), f
        for c in classes:
            assert text[c.name_start : c.name_end] == c.name


def test_go_to_definition_from_the_blog_controller() -> None:
    snap = _snapshot()
    text = (ROOT / CONTROLLER).read_bytes().decode("utf-8")
    cases = {
        "findLatest": "PostRepository.php",
        "AbstractController": "AbstractController.php",
        "use App\\Entity\\Comment;": "Comment.php",
        "EntityManagerInterface": "EntityManagerInterface.php",
    }
    for needle, target in cases.items():
        assert needle in text, needle
        first, t1 = _lookup(snap, needle, len(needle) - 3)
        second, t2 = _lookup(snap, needle, len(needle) - 3)
        print(f"{needle}: first {t1 * 1000:.0f} ms, second {t2 * 1000:.0f} ms -> {first}")
        assert first and first[0][0].endswith(target)
        assert first == second
        assert t1 < 30.0 and t2 < 30.0  # timings are printed; no limit near them
