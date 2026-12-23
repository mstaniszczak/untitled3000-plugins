"""Every scanner of the plugin is linear: one hostile shape after the other, each fed to every
entry point, must grow in proportion to its size (``re`` holds the GIL: a slow pattern freezes
the whole editor). Growth n against 4n with a generous limit; never an assertion near the real
time (a linear scan of this much text takes milliseconds)."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from symfony_map import index, lookup, php, refs, scan, stimulus, translations, twig

SMALL, BIG = 5_000, 20_000  # pieces of the shape; the text is a few times longer
LIMIT_SMALL = 0.4  # seconds: more than this at the small size is already super-linear

SHAPES: dict[str, str] = {
    "backslash-quote": "'\\",
    "unit-tags": "<unit>",
    "trans-units": "<trans-unit ",
    "yaml-spaces": "a" + " " * 3 + "\n",
    "spaces-then-x": "   ",
    "blank-lines": "\n",
    "space-newline": " \n",
    "attr-comment": "#[A]/*",
    "hash-brackets": "#[",
    "static-targets": "static targets = [",
    "greet": "greet(",
    "namespace": "namespace ",
    "use": "use ",
    "quote": "'",
    "dquote": '"',
    "twig-open": "{{ ",
    "tag-open": "{% ",
    "html-open": "<a ",
    "data-controller": 'data-controller="',
    "class-lines": "class A {}\n",
    "comment-open": "/*",
    "php-open": "<?php ",
    "nested-array": "'a' => [",
    "nested-yaml": "a:\n  ",
    "dash": "-",
    "paren": "(",
    "bracket": "[",
    "path-call": "path('",
    "constraint": "{id<",
    "function": "function ",
    "route": "#[Route('/a', name: 'b')]\n",
    "route-class": "#[Route('/a')] class A {} ",
    "entity": "#[ORM\\Entity] class A {}\n",
    "twig-extends": "{% extends '",
    "colon-spaces": ": ",
    "angle-source": "<source>",
    "paths-line": "  paths:\n   ",
}


def _texts(piece: str, n: int) -> list[str]:
    body = piece * n
    return [
        body,
        "<?php\n" + body,
        "paths:\n  " + body,
        body + "x",
    ]


def _entry_points() -> list[Callable[[str], object]]:
    def definitions(syntax: str) -> Callable[[str], object]:
        def run(text: str) -> object:
            files = index.index_for(None)
            for at in (0, len(text) // 2, len(text)):
                lookup.definitions(files, syntax, "x", text, at)
            return None

        return run

    def refs_(text: str) -> object:
        for at in (0, len(text) // 2, len(text)):
            line = text.replace("\n", " ")
            refs.ref_at(line, min(at, len(line)))
            refs.completion_at(line, min(at, len(line)))
        return None

    def php_(text: str) -> object:
        php.namespace_of(text)
        php.uses_of(text)
        php.classes(text)
        list(php.attributes(text))
        php.method_line(text, "x")
        php.strings(text)
        return None

    def scan_(text: str) -> object:
        scan.routes_in(text, "f")
        scan.entities_in(text, "f")
        scan.yaml_routes(text)
        scan.template_names_in(text)
        return None

    def tr(text: str) -> object:
        translations.yaml_keys(text)
        translations.nested_keys(text)
        translations.xliff_keys(text)
        translations.twig_domain(text, text)
        translations.php_domain(text)
        translations.is_trans_call(text)
        translations.is_twig_trans(text)
        return None

    def tw(text: str) -> object:
        twig.twig_paths_in(text, "/p")
        return None

    def st(text: str) -> object:
        stimulus.targets_in(text, "x")
        stimulus.methods_in(text, "greet")
        stimulus.attribute_at(text, len(text) // 2)
        return None

    return [
        definitions("twig"),
        definitions("php"),
        definitions("html"),
        refs_,
        php_,
        scan_,
        tr,
        tw,
        st,
    ]


ENTRIES = _entry_points()


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_every_scanner_is_linear(shape: str) -> None:
    piece = SHAPES[shape]
    for variant in range(4):
        small = _texts(piece, SMALL)[variant]
        big = _texts(piece, BIG)[variant]
        for entry in ENTRIES:
            started = time.perf_counter()
            with contextlib.suppress(index.Cancelled, ValueError, RecursionError):
                entry(small)
            t1 = time.perf_counter() - started
            assert t1 < LIMIT_SMALL, (shape, variant, entry, t1)
            started = time.perf_counter()
            with contextlib.suppress(index.Cancelled, ValueError, RecursionError):
                entry(big)
            t4 = time.perf_counter() - started
            assert t4 < max(t1 * 10, 0.5), (shape, variant, entry, t1, t4)


def test_files_over_the_parser_cap_are_not_parsed(tmp_path: Path) -> None:
    big = tmp_path / "big.yaml"
    big.write_text("a: 1\n" * (index.MAX_FILE_BYTES // 5 + 100), encoding="utf-8")
    files = index.index_for(str(tmp_path), ("big.yaml",))
    assert files.read(big) is None
