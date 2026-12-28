"""Environment variables: the ``.env`` files of a project and where a variable is used.

Values are for the hover only. One from a ``*.local`` file (this machine's secrets) is never
shown, nor one whose name says it is a secret; the password of a URL is blanked.

Pure except for the :class:`~.index.ProjectIndex` that reads the files."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from . import config_refs
from .index import Location, ProjectIndex

MAX_LINES = 5000
MAX_USES = 200
MAX_VALUE = 120
#: always looked for: the editor's list leaves out what ``.gitignore`` names (``.env.local``)
KNOWN = (
    ".env",
    ".env.local",
    *(f".env.{e}{suffix}" for e in ("dev", "test", "prod") for suffix in ("", ".local")),
)
_ASSIGNMENT = re.compile(r"[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)=(.*)")
_SECRET = re.compile(r"SECRET|PASS|TOKEN|PRIVATE|CREDENTIAL|(?:^|_)KEY(?:_|$)|(?:^|_)SALT", re.I)
_URL_PASSWORD = re.compile(r"(\w[\w+.\-]*://[^:/@\s]*):[^@\s]*@")


@dataclass(frozen=True, slots=True)
class Variable:
    name: str
    value: str  # unquoted
    file: str
    line: int
    col: int

    @property
    def shown(self) -> str:
        """The value for a hover, or why it is not shown."""
        if not self.value:
            return "(empty)"
        if self.file.endswith(".local"):
            return "(set; values of .local files are not shown)"
        if _SECRET.search(self.name):
            return "(set; not shown)"
        value = _URL_PASSWORD.sub(r"\1:***@", self.value.split("\n", 1)[0])
        value = value if len(value) <= MAX_VALUE else value[:MAX_VALUE] + "…"
        return f"`{value.replace('`', "'")}`"


def _uncommented(value: str) -> str:
    """An unquoted value without a ``# comment`` after a space."""
    for i, ch in enumerate(value):
        if ch == "#" and (i == 0 or value[i - 1] in " \t"):
            return value[:i].rstrip()
    return value.rstrip()


def variables(text: str, file: str = "") -> list[Variable]:
    """The assignments of a ``.env`` file, a quoted value over several lines included."""
    out: list[Variable] = []
    quote = ""  # inside a quoted value that began on an earlier line
    for n, line in enumerate(text.split("\n")[:MAX_LINES]):
        if quote:
            if quote in line:
                quote = ""
            continue
        m = _ASSIGNMENT.match(line)
        if m is None:
            continue
        value = m.group(2)
        if value[:1] in ("'", '"'):
            end = value.find(value[0], 1)
            if end < 0:
                quote = value[0]
                value = value[1:]
            else:
                value = value[1:end]
        else:
            value = _uncommented(value)
        out.append(Variable(m.group(1), value, file, n, m.start(1)))
    return out


def files(index: ProjectIndex) -> list[str]:
    """The project's ``.env`` files, in the order Symfony reads them (a later one wins)."""
    if index.root is None:
        return []
    listed = [
        rel
        for rel in index.paths
        if rel.startswith(".env.") and "/" not in rel and not rel.endswith((".php", ".dist"))
    ]
    order = [*KNOWN, *sorted(set(listed) - set(KNOWN))]
    return [p for p in (os.path.join(index.root, name) for name in order) if index.is_file(p)]


def all_variables(index: ProjectIndex) -> list[Variable]:
    return [v for f in files(index) for v in variables(index.read(f) or "", f)]


def definitions(index: ProjectIndex, name: str) -> list[Location]:
    return [
        Location(v.file, v.line, v.col, f"{os.path.basename(v.file)}: {name}")
        for v in all_variables(index)
        if v.name == name
    ]


def uses(index: ProjectIndex, name: str) -> list[Location]:
    """Where configuration, PHP code and compose files read the variable ``name``."""
    out: list[Location] = []
    word = re.compile(rf"\b{re.escape(name)}\b")
    compose = re.compile(rf"\$\{{?{re.escape(name)}\b")
    root = index.root or ""
    for path in index.files((".yaml", ".yml", ".php")):
        text = index.read(path)
        if text is None or name not in text:
            continue
        rel = os.path.relpath(path, root).replace("\\", "/")
        syntax = "php" if path.endswith(".php") else "yaml"
        for n, line in enumerate(text.split("\n")):
            if name not in line:
                continue
            spans = [m.start() for m in word.finditer(line)]
            if syntax == "yaml" and compose.search(line):
                at = spans[0]
            else:
                refs = ((s, config_refs.ref_at(syntax, line, s)) for s in spans)
                at = next((s for s, r in refs if r and (r.kind, r.name) == ("env", name)), -1)
            if at >= 0:
                out.append(Location(path, n, at, f"{rel}:{n + 1}  {line.strip()[:80]}"))
            if len(out) >= MAX_USES:
                return out
    return out
