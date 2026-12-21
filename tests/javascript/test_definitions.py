"""Go to definition without a server: imports, re-exports, declarations, limits."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from javascript import defs
from javascript.defs_index import Budget, Snapshot


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "projekt żółty"
    (root / "src" / "lib").mkdir(parents=True)
    (root / "node_modules" / "pkg" / "dist").mkdir(parents=True)
    (root / "src" / "lib" / "math.js").write_text(
        "// function commented() {}\nexport function add(a, b) {\n  return a + b;\n}\n"
        "export const PI = 3;\nexport default class Calc {}\nfunction hidden() {}\n"
        "export { hidden as shown };\n",
        encoding="utf-8",
    )
    (root / "src" / "lib" / "index.js").write_text(
        "export * from './math.js';\nexport { helper } from './util';\n", encoding="utf-8"
    )
    (root / "src" / "lib" / "util.ts").write_text("export const helper = 1;\n", encoding="utf-8")
    (root / "node_modules" / "pkg" / "package.json").write_text(
        '{"main": "dist/main.js"}', encoding="utf-8"
    )
    (root / "node_modules" / "pkg" / "dist" / "main.js").write_text(
        "exports.run = function () {};\n", encoding="utf-8"
    )
    (root / "src" / "app.js").write_text(
        "import Calc, { add, PI as P, shown } from './lib/math.js';\n"
        "import * as lib from './lib';\nimport { helper } from './lib/index.js';\n"
        "const pkg = require('pkg');\nimport nothing from 'missing-pkg';\n"
        "function local(x) { return x; }\nclass Box {\n  open() { return 1; }\n"
        "  use() { return this.open() + local(add(1, 2)); }\n}\n"
        "lib.add(1); pkg.run(); unknown(1);\n",
        encoding="utf-8",
    )
    return root


def find(project: Path, needle: str, nth: int = 0, inside: int = 0, rel: str = "src/app.js"):
    path = project / rel
    text = path.read_text(encoding="utf-8")
    pos = -1
    for _ in range(nth + 1):
        pos = text.index(needle, pos + 1)
    return defs.find_definitions(
        defs.Request("javascript", text, pos + inside, str(path)), Snapshot(str(project))
    )


def where(project: Path, loc: defs.Location) -> tuple[str, int]:
    return Path(loc.path).relative_to(project).as_posix(), loc.line


def test_an_import_path(project: Path) -> None:
    got = find(project, "./lib/math.js", inside=4)
    assert [where(project, x) for x in got] == [("src/lib/math.js", 0)]
    assert [where(project, x) for x in find(project, "'./lib'", inside=3)] == [
        ("src/lib/index.js", 0)
    ]
    assert find(project, "'missing-pkg'", inside=3) == []


def test_a_bare_package_goes_through_node_modules_and_its_main(project: Path) -> None:
    got = find(project, "'pkg'", inside=2)
    assert [where(project, x) for x in got] == [("node_modules/pkg/dist/main.js", 0)]


def test_imported_names_lead_to_their_declaration(project: Path) -> None:
    assert [where(project, x) for x in find(project, "add", nth=1)] == [("src/lib/math.js", 1)]
    assert [where(project, x) for x in find(project, "PI")] == [("src/lib/math.js", 4)]
    assert [where(project, x) for x in find(project, "shown")] == [("src/lib/math.js", 6)]
    assert [where(project, x) for x in find(project, "Calc")] == [("src/lib/math.js", 5)]


def test_reexports_are_followed(project: Path) -> None:
    got = find(project, "helper")
    assert [where(project, x) for x in got] == [("src/lib/util.ts", 0)]
    assert [where(project, x) for x in find(project, "add", nth=2, rel="src/app.js")]


def test_namespace_and_require_members(project: Path) -> None:
    assert [where(project, x) for x in find(project, "add(1)")] == [("src/lib/math.js", 1)]
    assert [where(project, x) for x in find(project, "run()")] == [
        ("node_modules/pkg/dist/main.js", 0)
    ]


def test_declarations_in_the_open_file_and_this(project: Path) -> None:
    assert [where(project, x) for x in find(project, "local", nth=1)] == [("src/app.js", 5)]
    assert [where(project, x) for x in find(project, "open()", nth=1)] == [("src/app.js", 7)]


def test_a_name_that_does_not_resolve_gives_no_answer(project: Path) -> None:
    assert find(project, "unknown") == []
    (project / "src" / "other.js").write_text("function unknown2() {}\n", encoding="utf-8")
    assert find(project, "unknown") == []  # no similar function of another file


def test_a_name_in_a_comment_is_not_a_declaration(project: Path) -> None:
    math = project / "src" / "lib" / "math.js"
    text = math.read_text(encoding="utf-8")
    got = defs.find_definitions(
        defs.Request("javascript", text, text.rindex("hidden") + 1, str(math)),
        Snapshot(str(project)),
    )
    assert [where(project, x) for x in got] == [("src/lib/math.js", 6)]


def test_nothing_outside_the_project_is_read(project: Path, tmp_path: Path) -> None:
    (tmp_path / "secret.js").write_text("export const s = 1;\n", encoding="utf-8")
    page = project / "src" / "evil.js"
    page.write_text("import { s } from '../../secret.js';\n", encoding="utf-8")
    text = page.read_text(encoding="utf-8")
    for off in (text.index("secret"), text.index("{ s") + 2):
        got = defs.find_definitions(
            defs.Request("javascript", text, off, str(page)), Snapshot(str(project))
        )
        assert got == []


def test_unsaved_tabs_win_over_the_disk(project: Path) -> None:
    math = project / "src" / "lib" / "math.js"
    snap = Snapshot(str(project), {str(math): "\n\n\nexport function add() {}\n"})
    path = project / "src" / "app.js"
    text = path.read_text(encoding="utf-8")
    got = defs.find_definitions(
        defs.Request("javascript", text, text.index("add", text.index("add") + 1), str(path)), snap
    )
    assert [where(project, x) for x in got] == [("src/lib/math.js", 3)]


def test_other_syntaxes_and_unsaved_new_tabs_get_nothing(project: Path) -> None:
    assert defs.find_definitions(defs.Request("python", "x", 0, "a.py")) == []
    assert defs.find_definitions(defs.Request("javascript", "function f(){}", 10, None)) == []


def test_a_cancelled_or_late_lookup_returns_nothing(project: Path) -> None:
    path = project / "src" / "app.js"
    text = path.read_text(encoding="utf-8")
    budget = Budget(time.monotonic() - 1)
    got = defs.find_definitions(
        defs.Request("javascript", text, text.index("add", 60), str(path)),
        Snapshot(str(project)),
        budget,
    )
    assert got == []


def test_module_exports_objects_and_require_members(project: Path) -> None:
    (project / "src" / "cjs.js").write_text(
        "function foo() {}\nconst bar = () => 1;\nmodule.exports = { foo, baz: bar, other: 3 };\n",
        encoding="utf-8",
    )
    app = project / "src" / "use.js"
    text = (
        "const { foo, baz } = require('./cjs');\nrequire('./cjs').other;\n"
        "const x = require('./cjs').foo;\nfoo(); baz();\n"
    )
    app.write_text(text, encoding="utf-8")

    def at(needle: str, nth: int = 0):  # type: ignore[no-untyped-def]
        pos = -1
        for _ in range(nth + 1):
            pos = text.index(needle, pos + 1)
        return [
            where(project, x)
            for x in defs.find_definitions(
                defs.Request("javascript", text, pos + 1, str(app)), Snapshot(str(project))
            )
        ]

    assert at("foo", 2) == [("src/cjs.js", 0)]  # foo() -> function foo (module.exports { foo })
    assert at("baz", 1) == [("src/cjs.js", 2)]  # baz: bar -> its place in the object
    assert at("other") == [("src/cjs.js", 2)]  # require('./cjs').other
    assert at("foo", 1) == [("src/cjs.js", 0)]  # require('./cjs').foo


@pytest.mark.parametrize(
    "line",
    ["function same() {}\n", "export function same() {}\n", "const same = 1;\n", "  same() {\n"],
)
def test_many_equal_names_give_a_bounded_answer(project: Path, line: str) -> None:
    lib = project / "src" / "lib" / "many.js"
    body = line * 20000
    lib.write_text(body, encoding="utf-8")
    use = project / "src" / "use2.js"
    text = "import { same } from './lib/many.js';\nsame();\n"
    use.write_text(text, encoding="utf-8")
    for off, path in ((text.rindex("same"), use), (body.index("same"), lib)):
        got = defs.find_definitions(
            defs.Request("javascript", text if path == use else body, off, str(path)),
            Snapshot(str(project)),
        )
        assert len(got) <= defs.MAX_RESULTS
        assert got == sorted(got, key=lambda loc: (loc.line, loc.col))
        assert len({(loc.line, loc.col) for loc in got}) == len(got)
    # the lines are right (counted once, in order)
    again = defs.find_definitions(
        defs.Request("javascript", text, text.rindex("same"), str(use)), Snapshot(str(project))
    )
    if line.startswith("export"):
        assert [loc.line for loc in again] == list(range(len(again)))


def _timed(project: Path, text: str, needle: str) -> float:
    path = project / "src" / "big.js"
    path.write_text(text, encoding="utf-8")
    best = 1e9
    for _ in range(3):
        t = time.perf_counter()
        defs.find_definitions(
            defs.Request("javascript", text, text.rindex(needle), str(path)), Snapshot(str(project))
        )
        best = min(best, time.perf_counter() - t)
    return best


@pytest.mark.parametrize(
    "unit",
    [
        "import ",
        "export {",
        "function ",
        "const x = require(",
        "from '",
        "export * from ",
        "this.a(",
        "  a (",
        "name ",
        " " * 50,
    ],
)
def test_hostile_input_grows_linearly(project: Path, unit: str) -> None:
    """16 times the input may take about 16 times as long, never about 256 times (a quadratic
    scan). Only the ratio is compared, no absolute time."""
    n = 1000
    small = _timed(project, unit * n + "\nname", "name")
    large = _timed(project, unit * (16 * n) + "\nname", "name")
    assert large < max(small, 0.005) * 100, (small, large)
