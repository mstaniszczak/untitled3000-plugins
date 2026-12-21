"""Doctrine entities as a Mermaid ER diagram."""

from __future__ import annotations

from pathlib import Path

from symfony_map import diagrams, scan

from .fakes_sf import sf_args


def test_er_diagram_of_the_project(project: Path) -> None:
    text = diagrams.er_diagram(scan.read_entities(project, *sf_args(project, "read_entities")))
    assert text.splitlines() == [
        "erDiagram",
        "    Post {",
        "        integer id PK",
        "        string title",
        '        text body "nullable"',
        "        datetime_immutable publishedAt",
        "    }",
        "    Tag {",
        "        integer id PK",
        "        string name",
        "    }",
        "    User {",
        "        uuid id PK",
        "        string email",
        "    }",
        "    Post }o--|| User : author",  # once: User.posts is its inverse side
        "    Post }o--o{ Tag : tags",
    ]  # User.profile points outside the diagram: no edge


def test_inverse_side_is_drawn_when_the_owning_one_is_missing() -> None:
    user = scan.Entity(
        "User",
        "App\\Entity\\User",
        "",
        0,
        relations=(scan.Relation("OneToMany", "posts", "Post", False),),
    )
    post = scan.Entity("Post", "App\\Entity\\Post", "", 0, fields=(scan.Field("my-id", "big int"),))
    text = diagrams.er_diagram([user, post])
    assert "    User ||--o{ Post : posts" in text
    assert "        big_int my_id" in text  # Mermaid takes words only


def test_document(project: Path) -> None:
    doc = diagrams.document(
        scan.read_entities(project, *sf_args(project, "read_entities")), "Entities of shop"
    )
    assert doc.startswith("# Entities of shop\n\n```mermaid\nerDiagram\n")
    assert "| `Post` | blog_post | 4 | author → User, tags → Tag |" in doc
    assert "No `#[ORM\\Entity]` classes" in diagrams.document([])
