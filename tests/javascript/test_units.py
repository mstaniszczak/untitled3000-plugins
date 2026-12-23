"""Pure parts of the adapter: URLs and their patterns, the inspector's address line, values,
hit counts, logpoints."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from javascript.nodedebug import bridge, inspector, paths


@pytest.mark.parametrize(
    "path",
    [
        r"C:\proj\app.js",
        r"c:\Users\Zażółć Gęślą\projekt (1)\a b#c%d'e!.js",
        "/home/user/my project/ścieżka/app (2).js",
        r"\\server\share\dir\x.js",
    ],
)
def test_file_urls_round_trip(path: str) -> None:
    url = paths.file_url(path)
    if not path.startswith("/") and not path.startswith("\\\\"):
        assert paths.url_to_path(url) == path.replace("/", "\\")
    assert paths.url_pattern(path).startswith("^") and paths.url_pattern(path).endswith("$")


@pytest.mark.skipif(shutil.which("node") is None, reason="no node on PATH")
def test_the_pattern_matches_the_url_node_gives(tmp_path) -> None:  # type: ignore[no-untyped-def]
    names = ["app.js", "a b.js", "ż ó (1) 'x'!.js", "x#y%z.js", "~t_.-.js"]
    js = (
        "const {pathToFileURL}=require('url');"
        "for (const [p,r] of JSON.parse(process.argv[1])) { "
        "const u = pathToFileURL(p).href; console.log(new RegExp(r).test(u) ? 'ok' : 'NO ' + u) }"
    )
    folder = tmp_path / "projekt żółty"
    folder.mkdir()
    cases = [[str(folder / n), paths.url_pattern(str(folder / n))] for n in names]
    if sys.platform == "win32":  # the drive letter and the folders in either case
        cases.append(
            [
                str(folder / "app.js"),
                paths.url_pattern(
                    "".join(c.swapcase() if c.isascii() else c for c in str(folder / "app.js"))
                ),
            ]
        )
    out = subprocess.run(
        ["node", "-e", js, json.dumps(cases)], capture_output=True, text=True, encoding="utf-8"
    )
    assert out.stdout.split() == ["ok"] * len(cases), out.stdout + out.stderr


def test_the_inspector_line_is_parsed_strictly() -> None:
    line = "Debugger listening on ws://127.0.0.1:50234/0f7c1a4e-1b2c-4d5e-8f90-123456789abc\n"
    assert inspector.parse_listening(line) == (
        "127.0.0.1",
        50234,
        "/0f7c1a4e-1b2c-4d5e-8f90-123456789abc",
    )
    assert inspector.parse_listening("Debugger listening on ws://[::1]:9229/abcdefgh12") == (
        "::1",
        9229,
        "/abcdefgh12",
    )
    for bad in (
        "Debugger listening on ws://evil.example.com:9229/abcdefgh12",
        "Debugger listening on ws://192.168.1.2:9229/abcdefgh12",
        "Debugger listening on ws://127.0.0.1:99999/abcdefgh12",
        "Debugger listening on ws://127.0.0.1:9229/short",
        "listening on ws://127.0.0.1:9229/abcdefgh12",
    ):
        assert inspector.parse_listening(bad) is None, bad
    assert inspector.valid_port(9229) == 9229
    for bad_port in (0, 65536, "9229", None, True):
        with pytest.raises(ValueError):
            inspector.valid_port(bad_port)


@pytest.mark.parametrize(
    ("condition", "counts", "expected"),
    [
        ("3", [1, 2, 3, 4], [False, False, True, True]),  # from the 3rd on
        (">= 2", [1, 2, 3], [False, True, True]),
        ("== 2", [1, 2, 3], [False, True, False]),
        ("% 2", [1, 2, 3, 4], [False, True, False, True]),
        ("", [1], [True]),
    ],
)
def test_hit_conditions(condition: str, counts: list[int], expected: list[bool]) -> None:
    assert [bridge.hit_matches(condition, n) for n in counts] == expected


def test_a_logpoint_is_a_condition_that_never_stops() -> None:
    expr = bridge.log_expression("x is {x + 1} and {a.b}")
    assert expr.startswith("(console.log(") and expr.endswith(", false)")
    assert "String(" in expr and "try{" in expr  # an expression that throws does not end it
    assert bridge.log_expression('say "hi"') == '(console.log("say \\"hi\\""), false)'


@pytest.mark.skipif(shutil.which("node") is None, reason="no node on PATH")
def test_the_logpoint_expression_runs_in_node() -> None:
    expr = bridge.log_expression("a={a} bad={nope.x} ż")
    code = f"var a = 5; var r = {expr}; console.log('r=' + r)"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8")
    assert out.stdout.splitlines()[0].startswith("a=5 bad=<ReferenceError") and "ż" in out.stdout
    assert out.stdout.splitlines()[1] == "r=false"


def test_values_are_one_line() -> None:
    d = bridge.describe
    assert d({"type": "string", "value": "ż\n"}) == '"ż\\n"'.replace("\\n", "\\n")
    assert d({"type": "number", "value": 1.5}) == "1.5"
    assert d({"type": "number", "unserializableValue": "NaN"}) == "NaN"
    assert d({"type": "object", "subtype": "null"}) == "null"
    assert d({"type": "undefined"}) == "undefined"
    assert (
        d({"type": "function", "description": "function f(a) {\n return a }"}) == "function f(a) {"
    )
    arr = {
        "type": "object",
        "subtype": "array",
        "description": "Array(3)",
        "preview": {
            "subtype": "array",
            "properties": [{"value": "1"}, {"value": "2"}],
            "overflow": True,
        },
    }
    assert d(arr) == "Array(3) [1, 2, …]"
    big = d({"type": "string", "value": "x" * 500_000})
    assert len(big) < 110_000
