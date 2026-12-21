"""Go to definition for what the routes do not cover: one entry point per syntax.

* ``twig`` — Twig functions / filters / tests, templates, macros, blocks, ``asset()``,
  message keys, Stimulus (``twig.py``);
* ``php`` — strings: a template name (``render('…')``, also ``@Bundle/…``), a message key
  (``->trans('a.b.c')``, ``t('…')``, a form's ``'label' => 'a.b.c'``); the markup outside
  ``<?php … ?>`` like HTML;
* ``html`` — the Stimulus attributes (``stimulus.py``).

Pure and thread-safe: the text of the tab and a character offset in, a list of
:class:`~.index.Location` out."""

from __future__ import annotations

from . import stimulus, translations, twig
from .index import Location, ProjectIndex

SYNTAXES = ("php", "twig", "html")
LINE_WINDOW = 2000


def definitions(
    index: ProjectIndex, syntax: str, path: str, text: str, offset: int
) -> list[Location]:
    clean = text.replace("\r\n", "\n")
    offset = max(0, min(offset, len(text)))
    if len(clean) != len(text):  # CRLF: the offset counts the \r characters
        offset -= text.count("\r\n", 0, offset)
    if syntax == "twig":
        return twig.definitions(index, path, clean, offset)
    if syntax == "php":
        return _php(index, clean, offset)
    if syntax == "html":
        return stimulus.definitions(index, clean, offset)
    return []


def _in_php(text: str, offset: int) -> bool:
    open_at = max(text.rfind("<?php", 0, offset), text.rfind("<?=", 0, offset))
    return open_at >= 0 and text.rfind("?>", open_at, offset) < 0


def _string_at(line: str, col: int) -> tuple[int, int] | None:
    """The contents of the quoted string of ``line`` that holds column ``col``."""
    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if ch in "'\"":
            j = i + 1
            while j < n and line[j] != ch:
                j += 2 if line[j] == "\\" else 1
            if i < col <= j:
                return i + 1, min(j, n)
            i = j + 1
            continue
        if line[i : i + 2] in ("//", "/*") or (ch == "#" and line[i : i + 2] != "#["):
            return None  # a comment
        i += 1
    return None


def _php(index: ProjectIndex, text: str, offset: int) -> list[Location]:
    if not _in_php(text, offset):
        return stimulus.definitions(index, text, offset)
    bol = text.rfind("\n", 0, offset) + 1
    eol = text.find("\n", offset)
    eol = eol if eol >= 0 else len(text)
    bol = max(bol, offset - LINE_WINDOW)  # a minified file: the part around the caret
    line = text[bol : min(eol, offset + LINE_WINDOW)]
    s = _string_at(line, offset - bol)
    if s is None:
        return []
    a, b = s
    value, before, after = line[a:b], line[: a - 1][-300:], line[b + 1 :][:300]
    if value.endswith(".twig") or twig.template_call_before(before):
        return twig.template_definitions(index, value)
    if translations.is_trans_call(before) or translations.looks_like_key(value):
        return translations.key_definitions(index, value, translations.php_domain(after))
    return []
