"""Doctrine entities as a Mermaid ``erDiagram`` (shown by the editor's Markdown preview).

Pure: values in, text out."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .scan import Entity

_WORD = re.compile(r"[^A-Za-z0-9_]")
_EDGES = {
    "ManyToOne": "}o--||",
    "OneToMany": "||--o{",
    "OneToOne": "||--||",
    "ManyToMany": "}o--o{",
}


def _word(text: str) -> str:
    return _WORD.sub("_", text) or "_"


def er_diagram(entities: Sequence[Entity]) -> str:
    """The entities with their columns; one edge per association, drawn from its owning
    side (an inverse side — ``mappedBy`` — is the same association seen from the other
    end; it is drawn only when the owning side is not among ``entities``)."""
    names = {e.name for e in entities}
    lines = ["erDiagram"]
    for entity in entities:
        lines.append(f"    {_word(entity.name)} {{")
        for f in entity.fields:
            key = " PK" if f.primary else ""
            note = ' "nullable"' if f.nullable and not f.primary else ""
            lines.append(f"        {_word(f.type)} {_word(f.name)}{key}{note}")
        lines.append("    }")
    owning = {(e.name, r.target) for e in entities for r in e.relations if r.owning}
    for entity in entities:
        for r in entity.relations:
            if r.target not in names:
                continue
            if not r.owning and (r.target, entity.name) in owning:
                continue
            edge = _EDGES[r.kind]
            lines.append(f"    {_word(entity.name)} {edge} {_word(r.target)} : {_word(r.name)}")
    return "\n".join(lines) + "\n"


def document(entities: Sequence[Entity], title: str = "Doctrine entities") -> str:
    """A Markdown document with the diagram and a table of the entities."""
    if not entities:
        return f"# {title}\n\nNo `#[ORM\\Entity]` classes found in the project.\n"
    out = [f"# {title}", "", "```mermaid", er_diagram(entities).rstrip("\n"), "```", ""]
    out += ["| Entity | Table | Columns | Associations |", "|---|---|---|---|"]
    for e in entities:
        relations = ", ".join(f"{r.name} → {r.target}" for r in e.relations) or "—"
        out.append(f"| `{e.name}` | {e.table or '—'} | {len(e.fields)} | {relations} |")
    return "\n".join(out) + "\n"
