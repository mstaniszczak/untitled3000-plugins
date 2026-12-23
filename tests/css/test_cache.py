"""What the pack keeps between lookups and for how long (css/defs_index.py, css/features.py):
bounded, weighed by its real size, freed when the project closes or nobody asks, and the
open tabs taken in limited number and size."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from css import defs_index, defs_styles, features
from css.defs_index import Budget, Index, Snapshot, forget, kept_chars, kept_roots

from .helpers import snapshot


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    forget()
    yield
    forget()


def _project(tmp_path: Path, name: str, files: dict[str, str]) -> Path:
    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="\n")
    return root


def test_a_closed_project_is_forgotten_at_the_next_lookup(tmp_path: Path) -> None:
    root = _project(tmp_path, "p", {"a.scss": "$a: 1;\n"})
    ctx = SimpleNamespace(
        settings=SimpleNamespace(get_own=lambda key, default=None: True),
        project_files=lambda r=None: None,  # no window has any project
    )
    provider = features.Definitions(ctx)
    Index(snapshot(root)).read(root / "a.scss")
    assert kept_roots() and kept_chars() > 0
    provider.roots.add(str(root))
    provider.forget_closed()
    assert kept_roots() == [] and kept_chars() == 0 and not provider.roots


def test_everything_is_dropped_after_the_idle_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(defs_index, "IDLE_S", 0.2)
    root = _project(tmp_path, "p", {"a.scss": "$a: 1;\n"})
    Index(snapshot(root)).read(root / "a.scss")
    assert kept_chars() > 0
    deadline = time.monotonic() + 10  # generous: the timer fires after about 0.2 s
    while kept_chars() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert kept_chars() == 0 and kept_roots() == []


def test_the_cache_is_bounded_by_weight(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(defs_index, "MAX_CACHED_CHARS", 10_000)
    files = {f"f{i}.scss": "x" * 3_000 for i in range(20)}
    root = _project(tmp_path, "p", files)
    index = Index(snapshot(root))
    for name in files:
        assert index.read(root / name) is not None
        assert kept_chars() <= 10_000 + 3_000  # the newest entry may sit above the bound
    assert kept_chars() <= 13_000


def test_only_a_few_projects_are_kept(tmp_path: Path) -> None:
    for i in range(5):
        root = _project(tmp_path, f"p{i}", {"a.scss": "$a: 1;\n"})
        Index(snapshot(root)).read(root / "a.scss")
    assert len(kept_roots()) <= defs_index.MAX_ROOTS


def test_a_kept_rule_list_weighs_what_it_holds(tmp_path: Path) -> None:
    text = "".join(f".c{i} {{ a: b }}\n" for i in range(2_000))
    root = _project(tmp_path, "p", {"a.css": text})
    index = Index(snapshot(root))
    path = str(root / "a.css")
    index.read(path)
    before = kept_chars()
    from css import scan

    rules = index.memo("css-rules", path, lambda t: scan.rules(t, line_comments=False))
    assert rules is not None and len(rules) == 2_000
    held = kept_chars() - before
    assert held >= defs_index.weight_of(rules) > 2_000 * 60  # not the file's length again
    assert defs_index.weight_of([("x" * 100, 1, 2)] * 1000) > 100_000


def test_a_file_changed_on_disk_is_read_again(tmp_path: Path) -> None:
    root = _project(tmp_path, "p", {"a.scss": "$a: 1;\n"})
    index = Index(snapshot(root))
    assert index.read(root / "a.scss") == "$a: 1;\n"
    (root / "a.scss").write_text("$a: 22;\n", encoding="utf-8", newline="\n")
    assert Index(snapshot(root)).read(root / "a.scss") == "$a: 22;\n"


def test_a_cancelled_lookup_reads_nothing_more(tmp_path: Path) -> None:
    root = _project(tmp_path, "p", {f"f{i}.scss": "$a: 1;\n" for i in range(5)})
    budget = Budget()
    index = Index(snapshot(root), budget)
    assert index.read(root / "f0.scss") is not None
    budget.cancel.set()
    with pytest.raises(defs_index.Cancelled):
        index.read(root / "f1.scss")
    assert defs_styles.MAX_CLOSURE_FILES >= 1  # the walk of imports is bounded too


class FakeTab:
    def __init__(self, ident: int, path: str | None, size: int, dirty: bool = True) -> None:
        self.id, self.is_dirty = ident, dirty
        self.path = Path(path) if path else None
        self._size = size

    def length(self) -> int:
        return self._size

    def text(self) -> str:
        return "x" * self._size


def _provider() -> features.Definitions:
    ctx = SimpleNamespace(
        settings=SimpleNamespace(get_own=lambda key, default=None: True),
        project_files=lambda root=None: None,
    )
    return features.Definitions(ctx)


def test_unsaved_tabs_are_taken_up_to_a_total_and_the_open_one_counts_first() -> None:
    open_tab = FakeTab(1, "open.scss", 900_000)
    tabs = [
        open_tab,
        FakeTab(2, "a.scss", 600_000),
        FakeTab(3, "b.scss", 600_000),  # 900k + 600k + 600k > 2M: left out
        FakeTab(4, "c.scss", 300_000),
        FakeTab(5, "saved.scss", 10, dirty=False),
        FakeTab(6, None, 10),
    ]
    open_tab.window = SimpleNamespace(views=lambda: tabs)  # type: ignore[attr-defined]
    snap = _provider().snapshot(open_tab, None)  # type: ignore[arg-type]
    assert sorted(Path(p).name for p in snap.overrides) == ["a.scss", "c.scss"]
    assert sum(len(t) for t in snap.overrides.values()) + 900_000 <= features.MAX_TABS_TOTAL


def test_at_most_a_number_of_tabs_is_taken() -> None:
    open_tab = FakeTab(1, "open.scss", 10)
    tabs = [open_tab] + [FakeTab(i, f"t{i}.scss", 10) for i in range(2, 200)]
    open_tab.window = SimpleNamespace(views=lambda: tabs)  # type: ignore[attr-defined]
    snap = _provider().snapshot(open_tab, None)  # type: ignore[arg-type]
    assert len(snap.overrides) == features.MAX_TABS


def test_a_huge_tab_is_not_copied_for_a_lookup_or_an_outline() -> None:
    class Huge:
        id, path, syntax, is_dirty, window, project_root = 1, None, "scss", False, None, None

        def length(self) -> int:
            return features.MAX_TAB_CHARS + 1

        def text(self) -> str:
            raise AssertionError("text() must not be called for a huge tab")

    assert _provider().provide(Huge(), 0) is None  # type: ignore[arg-type]
    big = SimpleNamespace(text="a{}" * features.MAX_TAB_CHARS, syntax="scss", path=None)
    assert features.outline_of(big) == []


def test_an_empty_snapshot_is_cheap() -> None:
    assert Snapshot().overrides == {}
