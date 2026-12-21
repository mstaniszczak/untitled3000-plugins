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
        relations=(scan.Relation("OneToMany", "posts", "Post", False, "App\\Entity\\Post"),),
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


def test_nullable_only_when_the_mapping_says_so() -> None:
    text = """<?php
namespace App\\Entity;

use Doctrine\\ORM\\Mapping as ORM;

#[ORM\\Table(name: 'a|b`c<d')]
#[ORM\\Entity]
class Item
{
    #[ORM\\Column]
    private ?string $php_type_only = null;

    #[ORM\\Column(nullable: true)]
    private string $mapped_nullable = '';

    #[ORM\\ManyToOne]
    private ?Item $parent = null;

    #[ORM\\ManyToOne]
    #[ORM\\JoinColumn(nullable: false)]
    private Item $owner;
}
"""
    (item,) = scan.entities_in(text)
    assert item.table == "a|b`c<d"  # Table before Entity is read
    assert [(f.name, f.nullable) for f in item.fields] == [
        ("php_type_only", False),
        ("mapped_nullable", True),
    ]
    assert [(r.name, r.nullable) for r in item.relations] == [("parent", True), ("owner", False)]
    diagram = diagrams.er_diagram([item])
    assert "string php_type_only\n" in diagram and 'mapped_nullable "nullable"' in diagram
    assert "Item }o--o| Item : parent" in diagram and "Item }o--|| Item : owner" in diagram
    document = diagrams.document([item], "Entities of <b>x|y</b>")
    assert "a|b" not in document and "<b>" not in document and "a&#124;b&#96;c&lt;d" in document


def test_two_entities_of_the_same_short_name_stay_apart() -> None:
    def entity(namespace: str, target: str) -> str:
        return (
            f"<?php\nnamespace {namespace};\n\nuse Doctrine\\ORM\\Mapping as ORM;\n"
            f"use {target};\n\n#[ORM\\Entity]\nclass User\n{{\n"
            "    #[ORM\\ManyToOne(targetEntity: Group::class)]\n    private $group;\n}\n"
        )

    a = scan.entities_in(entity("App\\Shop", "App\\Shop\\Group"), "a.php")
    b = scan.entities_in(entity("App\\Blog", "App\\Blog\\Group"), "b.php")
    group_a = scan.entities_in("<?php\nnamespace App\\Shop;\n#[ORM\\Entity]\nclass Group {}\n")
    assert a[0].relations[0].target_fqcn == "App\\Shop\\Group"
    assert b[0].relations[0].target_fqcn == "App\\Blog\\Group"
    diagram = diagrams.er_diagram([*a, *b, *group_a])
    assert "App_Shop_User" in diagram and "App_Blog_User" in diagram
    assert "App_Shop_User }o--o| Group : group" in diagram
    assert "App_Blog_User }o--o|" not in diagram  # its Group is not among the entities
