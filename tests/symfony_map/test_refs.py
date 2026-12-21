"""What is under the caret: route names and template names in PHP and Twig lines."""

from __future__ import annotations

import pytest

from symfony_map.refs import Ref, completion_at, ref_at


def at(line: str, needle: str, offset: int = 1) -> int:
    return line.index(needle) + offset


@pytest.mark.parametrize(
    ("line", "needle", "kind", "name"),
    [
        (
            "return $this->render('blog/show.html.twig', []);",
            "blog/",
            "template",
            "blog/show.html.twig",
        ),
        ('{% extends "base.html.twig" %}', "base", "template", "base.html.twig"),
        ("{{ include('blog/_card.html.twig') }}", "_card", "template", "blog/_card.html.twig"),
        ("#[Template('home.html.twig')]", "home", "template", "home.html.twig"),
        ("<a href=\"{{ path('blog_show', {slug: s}) }}\">", "blog_show", "route", "blog_show"),
        ('{{ url("app_home") }}', "app_home", "route", "app_home"),
        ("return $this->redirectToRoute('blog_index');", "blog_index", "route", "blog_index"),
        (
            "$url = $this->generateUrl( 'admin.user:edit', ['id' => 1]);",
            "admin",
            "route",
            "admin.user:edit",
        ),
        ("$router->generate('blog_show')", "blog_show", "route", "blog_show"),
    ],
)
def test_references(line: str, needle: str, kind: str, name: str) -> None:
    ref = ref_at(line, at(line, needle))
    assert ref is not None and (ref.kind, ref.name) == (kind, name)
    assert line[ref.begin : ref.end] == name
    assert ref_at(line, ref.begin) == ref and ref_at(line, ref.end) == ref  # the edges count


@pytest.mark.parametrize(
    ("line", "needle"),
    [
        ("$this->addFlash('success', 'Saved');", "success"),
        ("{{ path('blog_show', {slug: 'my-post'}) }}", "my-post"),  # an argument, not the name
        ("$x = 'blog_index';", "blog_index"),
        ("return $this->render($template);", "template"),
        ("{{ asset('build/app.css') }}", "build"),
    ],
)
def test_not_references(line: str, needle: str) -> None:
    assert ref_at(line, at(line, needle)) is None


def test_completion_inside_a_string_being_typed() -> None:
    line = "{{ path('blo"
    assert completion_at(line, len(line)) == Ref("route", "blo", 9, 12)
    line = "return $this->render('blog/"
    assert completion_at(line, len(line)) == Ref("template", "blog/", 22, 27)
    line = "{% include '' %}"
    assert completion_at(line, 12) == Ref("template", "", 12, 12)
    assert completion_at("$this->redirectToRoute('')", 24) == Ref("route", "", 24, 24)
    assert completion_at("$x = 'blo", 9) is None
    assert completion_at("{{ path('a') }} and 'b", 22) is None
