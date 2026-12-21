"""Doctrine entities as a Mermaid ``erDiagram`` (shown by the editor's Markdown preview).

Pure: values in, text out."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .scan import Entity, Relation

_WORD = re.compile(r"[^A-Za-z0-9_]")
_EDGES = {
    "ManyToOne": "}o--||",
    "OneToMany": "||--o{",
    "OneToOne": "||--||",
    "ManyToMany": "}o--o{",
}


def _word(text: str) -> str:
    return _WORD.sub("_", text) or "_"


def _names(entities: Sequence[Entity]) -> dict[str, str]:
    """fqcn -> the name drawn: the short name, or the full name when two entities share one."""
    counts: dict[str, int] = {}
    for e in entities:
        counts[e.name] = counts.get(e.name, 0) + 1
    return {e.fqcn: e.name if counts[e.name] == 1 else e.fqcn for e in entities}


def er_diagram(entities: Sequence[Entity]) -> str:
    """The entities with their columns; one edge per association, drawn from its owning
    side (an inverse side - ``mappedBy`` - is the same association seen from the other
    end; it is drawn only when the owning side is not among ``entities``). A column is
    marked nullable only when its mapping says ``nullable: true``; an association whose join
    column may be NULL is drawn with a zero-or-one end."""
    shown = _names(entities)
    by_fqcn = {e.fqcn: e for e in entities}

    def target_of(r: Relation) -> Entity | None:
        """The entity by its full name; a name that does not resolve gets no edge (a
        similar short name in another namespace is another class)."""
        return by_fqcn.get(r.target_fqcn)

    lines = ["erDiagram"]
    for entity in entities:
        lines.append(f"    {_word(shown[entity.fqcn])} {{")
        for f in entity.fields:
            key = " PK" if f.primary else ""
            note = ' "nullable"' if f.nullable and not f.primary else ""
            lines.append(f"        {_word(f.type)} {_word(f.name)}{key}{note}")
        lines.append("    }")
    owning = {
        (e.fqcn, t.fqcn) for e in entities for r in e.relations if r.owning and (t := target_of(r))
    }
    for entity in entities:
        for r in entity.relations:
            target = target_of(r)
            if target is None:
                continue
            if not r.owning and (target.fqcn, entity.fqcn) in owning:
                continue
            edge = _edge(r)
            left, right = _word(shown[entity.fqcn]), _word(shown[target.fqcn])
            lines.append(f"    {left} {edge} {right} : {_word(r.name)}")
    return "\n".join(lines) + "\n"


def _edge(r: Relation) -> str:
    if r.nullable:
        return {"ManyToOne": "}o--o|", "OneToOne": "||--o|"}.get(r.kind, _EDGES[r.kind])
    return _EDGES[r.kind]


def escape_cell(text: str) -> str:
    """``text`` made safe inside a Markdown table cell or heading: ``|``, a backtick and the
    characters HTML would take for markup become character references."""
    return (
        text.replace("&", "&amp;")
        .replace("|", "&#124;")
        .replace("`", "&#96;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", " ")
        .replace("\r", " ")
    )


def document(entities: Sequence[Entity], title: str = "Doctrine entities") -> str:
    """A Markdown document with the diagram and a table of the entities."""
    title = escape_cell(title)
    if not entities:
        return f"# {title}\n\nNo `#[ORM\\Entity]` classes found in the project.\n"
    out = [f"# {title}", "", "```mermaid", er_diagram(entities).rstrip("\n"), "```", ""]
    out += ["| Entity | Table | Columns | Associations |", "|---|---|---|---|"]
    counts = {n: sum(1 for e in entities if e.name == n) for n in {e.name for e in entities}}
    for e in entities:
        shown = e.name if counts[e.name] == 1 else e.fqcn
        relations = ", ".join(f"{r.name} → {r.target}" for r in e.relations) or "—"
        out.append(
            f"| `{shown}` | {escape_cell(e.table) or '—'} | {len(e.fields)} "
            f"| {escape_cell(relations)} |"
        )
    return "\n".join(out) + "\n"
