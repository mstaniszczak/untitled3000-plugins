"""The ``php`` language pack inside the real editor (plugin API 1.8.0, editor 0.10.0): files
of PHP, Twig and dotenv are detected, coloured with the pack's lexers (PHP inside HTML and
a PHP file with no closing tag, Twig's delimiters and tags, ``.env`` comments), and the pack's
three servers are registered with their trust rules.

Run from an editor checkout with API 1.8.0 (``vim/README.md#tests``); older editors skip it."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import pump
from untitled3000 import api

pytestmark = pytest.mark.skipif(
    not hasattr(api, "AdapterStart"), reason="the php pack needs plugin API 1.8.0 (0.10.0)"
)

REPO = Path(__file__).resolve().parent.parent
PLUGIN_SRC = REPO / "php"
TIMEOUT = 30.0


@pytest.fixture
def php_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    data = home / "data"
    (data / "plugins").mkdir(parents=True)
    shutil.copytree(
        PLUGIN_SRC, data / "plugins" / "php", ignore=shutil.ignore_patterns("__pycache__")
    )
    (data / "plugins.json").write_text(json.dumps({"php": {"enabled": True}}))
    return home


@pytest.fixture
def frame(php_home: Path, u3k: Any) -> Iterator[Any]:
    host = u3k.app.plugins
    host.start(defer=False)
    rec = host.records["php"]
    assert rec.state in ("inactive", "active"), rec.error
    yield u3k
    host.shutdown()
    for mod in [m for m in sys.modules if m.startswith("u3k_plugins")]:
        del sys.modules[mod]


type Style = Callable[..., int]


def _open(u3k: Any, path: Path, text: str) -> tuple[Any, Style]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    u3k.open_file(path)
    assert pump(lambda: u3k.find_view(path.resolve()) is not None, timeout=TIMEOUT)
    view = u3k.find_view(path.resolve())
    u3k.focus_view(view)
    assert pump(lambda: u3k.active_view() is view)
    view.Colourise(0, -1)

    def style(word: str, nth: int = 0) -> int:
        pos = -1
        for _ in range(nth + 1):
            pos = text.index(word, pos + 1)
        return view.GetStyleAt(len(text[:pos].encode("utf-8")))

    return view, style


PHP_ONLY = """\
<?php
// a comment
namespace App\\Controller;

final class HomeController
{
    public function index(string $name): string
    {
        return "Hello $name";
    }
}
"""  # no closing ?> tag, as PSR-12 wants

PHP_IN_HTML = """\
<!DOCTYPE html>
<html>
<body>
  <h1 class="title"><?= $title ?></h1>
  <?php foreach ($items as $item): ?>
    <li><?php echo $item; ?></li>
  <?php endforeach; ?>
  <script>const n = 1;</script>
</body>
</html>
"""


def test_php_without_a_closing_tag(frame: Any, tmp_path: Path) -> None:
    from untitled3000.ui.editor.lexers import resolve

    view, style = _open(frame, tmp_path / "src" / "HomeController.php", PHP_ONLY)
    assert view.buffer.syntax == "php"
    assert view.GetLexer() == resolve("STC_LEX_HTML")
    assert style("<?php") == resolve("STC_H_QUESTION")
    assert style("// a comment") == resolve("STC_HPHP_COMMENTLINE")
    for word in ("namespace", "final", "class", "public", "function", "return"):
        assert style(word) == resolve("STC_HPHP_WORD"), word
    assert style("$name") == resolve("STC_HPHP_VARIABLE")
    assert style('"Hello') == resolve("STC_HPHP_HSTRING")


def test_php_inside_html(frame: Any, tmp_path: Path) -> None:
    from untitled3000.ui.editor.lexers import resolve

    _view, style = _open(frame, tmp_path / "page.php", PHP_IN_HTML)
    assert style("<h1") == resolve("STC_H_TAG")
    assert style("class=") == resolve("STC_H_ATTRIBUTE")
    assert style("<?=") == resolve("STC_H_QUESTION")
    assert style("$title") == resolve("STC_HPHP_VARIABLE")
    assert style("foreach") == resolve("STC_HPHP_WORD")
    assert style("$item;") == resolve("STC_HPHP_VARIABLE")
    assert style("echo") == resolve("STC_HPHP_WORD")
    assert style("endforeach") == resolve("STC_HPHP_WORD")
    assert style("<li>") == resolve("STC_H_TAG")  # HTML again after ?>
    assert style("const") == resolve("STC_HJ_KEYWORD")  # <script> after PHP blocks
    assert style("<!DOCTYPE") in (resolve("STC_H_SGML_DEFAULT"), resolve("STC_H_SGML_COMMAND"))


TWIG = """\
{# a Twig comment #}
{% extends 'base.html.twig' %}
{% block body %}
  <h1 class="title">{{ title|upper }}</h1>
  <script>const n = 1;</script>
{% endblock %}
"""


def test_twig(frame: Any, tmp_path: Path) -> None:
    from untitled3000.ui.editor.lexers import resolve

    view, style = _open(frame, tmp_path / "templates" / "base.html.twig", TWIG)
    assert view.buffer.syntax == "twig"
    assert style("{#") == resolve("STC_H_ASP")
    assert style("a Twig") == resolve("STC_H_COMMENT")
    for word in ("extends", "block", "endblock"):
        assert style(word) == resolve("STC_HPA_WORD"), word
    assert style("'base.html.twig'") in (resolve("STC_HPA_CHARACTER"), resolve("STC_HPA_STRING"))
    assert style("title|") == resolve("STC_HPA_IDENTIFIER")
    assert style("{{") == resolve("STC_H_ASP")
    assert style("<h1") == resolve("STC_H_TAG")
    assert style("const") == resolve("STC_HJ_KEYWORD")


@pytest.mark.parametrize("name", [".env", ".env.local", ".env.prod.local", "app.env"])
def test_dotenv(frame: Any, tmp_path: Path, name: str) -> None:
    from untitled3000.ui.editor.lexers import resolve

    view, style = _open(frame, tmp_path / name, "# comment\nAPP_ENV=dev\n")
    assert view.buffer.syntax == "dotenv"
    assert view.GetLexer() == resolve("STC_LEX_PROPERTIES")
    assert style("# comment") == resolve("STC_PROPS_COMMENT")
    assert style("APP_ENV") == resolve("STC_PROPS_KEY")


def test_the_servers_and_languages_are_the_packs(frame: Any) -> None:
    from untitled3000.core.syntax import REGISTRY

    for sid, owner in (("php", "php"), ("twig", "php"), ("dotenv", "php")):
        assert REGISTRY.known(sid) and REGISTRY.owner(sid) == owner
    settings = frame.app.settings
    servers = settings.get("lsp.servers")
    assert servers["intelephense"]["enabled"] is True
    assert servers["phpactor"]["enabled"] is False
    assert servers["twiggy"]["languages"] == ["twig"]
