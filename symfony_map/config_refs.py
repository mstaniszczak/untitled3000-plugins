"""What is under the caret in the container's own language: a service id, a class name, a
parameter or an environment variable.

* YAML (``config/``): ``'@app.mailer'``, ``alias: app.mailer``, ``App\\Mailer``,
  ``'%app.currency%'``, ``'%env(resolve:MAILER_DSN)%'``;
* PHP strings: ``#[Autowire(service: 'x')]``, ``->get('x')``, ``getParameter('x')``,
  ``#[Autowire(env: 'X')]``, ``$_ENV['X']``, ``getenv('X')`` and ``%...%`` in any string;
* Twig: ``parameter('x')`` and ``env('X')``, functions many applications add themselves;
* ``.env``: the name of an assignment, ``${X}`` in a value.

Pure: a line and a column in, a :class:`Ref` out."""

from __future__ import annotations

import re
from dataclasses import dataclass

WINDOW = 1000

_ENV = re.compile(r"%env\((?:[\w.\-]*:)*+(\w+)\)%")
_PARAMETER = re.compile(r"%([\w.\-]+)%")
_SERVICE = re.compile(r"(?<![\w@])@[?!]?((?:[A-Za-z_.]|\\)[\w.\\]*)")
_CLASS = re.compile(r"\\?((?:[A-Za-z_]\w*\\{1,2})+[A-Za-z_]\w*)(?:::(\w+))?")
_ID_KEY = re.compile(r"\s*(?:-\s+)?(?:alias|decorates|parent|service|id)\s*:\s*['\"]?@?([\w.\\]+)")
_QUOTED = re.compile(r"""(['"])((?:(?!\1)[^\\]|\\.)*+)(\1|$)""")
_PHP_CALLS = (
    # (kind, sure: nothing else looks like this; what stands before the string)
    ("env", True, re.compile(r"(?:\benv\s*:|\bgetenv\s*\(|\$_ENV\s*\[|\benv\s*\()\s*$")),
    ("env", False, re.compile(r"\$_SERVER\s*\[\s*$")),
    ("service", True, re.compile(r"(?:\bservice\s*:|\bservice\s*\(|\bdecorates\s*:)\s*$")),
    ("service", False, re.compile(r"(?:->\s*(?:get|has|alias)\s*\(|AsDecorator\s*\()\s*$")),
    (
        "parameter",
        True,
        re.compile(r"(?:\bparam\s*:|\b(?:get|has|set)Parameter\s*\(|\bparam\s*\()\s*$"),
    ),
)
_TWIG_CALLS = (
    ("parameter", False, re.compile(r"(?<![\w.|$>])(?:parameter|param|getParameter)\s*\(\s*$")),
    ("env", False, re.compile(r"(?<![\w.|$>])env\s*\(\s*$")),
)
_DOTENV_NAME = re.compile(r"[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)=")
_DOTENV_REF = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")
_NAME = {"env": r"\w*", "parameter": r"[\w.\-]*", "service": r"[\w.\\]*"}


@dataclass(frozen=True, slots=True)
class Ref:
    kind: str  # "service" | "class" | "parameter" | "env" | "env_name" (a .env assignment)
    name: str
    begin: int  # column of its first character
    end: int
    sure: bool = True  # False: may be something else (``->get('x')``); say nothing if unknown
    method: str = ""  # class: the method after "::"


def _in(rx: re.Pattern[str], line: str, col: int) -> re.Match[str] | None:
    return next((m for m in rx.finditer(line) if m.start() <= col <= m.end()), None)


def _percent(line: str, col: int, sure: bool) -> Ref | None:
    m = _in(_ENV, line, col)
    if m is not None:
        return Ref("env", m.group(1), m.start(1), m.end(1))
    m = _in(_PARAMETER, line, col)
    if m is not None:
        return Ref("parameter", m.group(1), m.start(1), m.end(1), sure)
    return None


def _yaml(line: str, col: int) -> Ref | None:
    ref = _percent(line, col, True)
    if ref is not None:
        return ref
    m = _in(_SERVICE, line, col)
    if m is not None and not line.startswith("@@", max(0, m.start() - 1)):
        return Ref("service", m.group(1), m.start(1), m.end(1))
    m = _in(_CLASS, line, col)
    if m is not None:
        name = m.group(1).replace("\\\\", "\\")
        return Ref("class", name, m.start(), m.end(), method=m.group(2) or "")
    m = _ID_KEY.match(line)
    if m is not None and m.start(1) <= col <= m.end(1):
        return Ref("service", m.group(1), m.start(1), m.end(1), sure=False)
    return None


def _string_at(line: str, col: int) -> re.Match[str] | None:
    return next((m for m in _QUOTED.finditer(line) if m.start(2) <= col <= m.end(2)), None)


def _call(before: str, syntax: str = "php") -> tuple[str, bool] | None:
    calls = _TWIG_CALLS if syntax == "twig" else _PHP_CALLS
    return next(((kind, sure) for kind, sure, rx in calls if rx.search(before)), None)


def _php(line: str, col: int) -> Ref | None:
    m = _string_at(line, col)
    if m is None or not m.group(3):
        return None
    text, begin, end = m.group(2), m.start(2), m.end(2)
    ref = _percent(text, col - begin, False)
    if ref is not None:
        return Ref(ref.kind, ref.name, ref.begin + begin, ref.end + begin, ref.sure)
    call = _call(line[: m.start()])
    if call is not None:
        kind, sure = call
        skip = 0
        if kind == "env":
            skip = text.rfind(":") + 1  # env: 'json:NAME'
        name = text[skip:].replace("\\\\", "\\")
        if name and re.fullmatch(_NAME[kind], name):
            return Ref(kind, name, begin + skip, end, sure)
        return None
    if re.fullmatch(r"@[?!]?[\w.\\]+", text) and re.search(r"\bAutowire\s*\(", line[:begin]):
        name = text.lstrip("@?!")
        return Ref("service", name.replace("\\\\", "\\"), end - len(name), end)
    return None


def _twig(line: str, col: int) -> Ref | None:
    m = _string_at(line, col)
    call = _call(line[: m.start()], "twig") if m is not None and m.group(3) else None
    if m is None or call is None or not re.fullmatch(_NAME[call[0]] + "(?<=.)", m.group(2)):
        return None
    return Ref(call[0], m.group(2), m.start(2), m.end(2), call[1])


def _dotenv(line: str, col: int) -> Ref | None:
    if line.lstrip().startswith("#"):
        return None
    m = _DOTENV_NAME.match(line)
    if m is not None and m.start(1) <= col <= m.end(1):
        return Ref("env_name", m.group(1), m.start(1), m.end(1))
    m = _in(_DOTENV_REF, line, col)
    return Ref("env", m.group(1), m.start(1), m.end(1)) if m is not None else None


_READERS = {"yaml": _yaml, "php": _php, "twig": _twig, "dotenv": _dotenv}
SYNTAXES = tuple(_READERS)


def ref_at(syntax: str, line: str, col: int) -> Ref | None:
    """The reference at column ``col`` (only a window of the line around it is read)."""
    reader = _READERS.get(syntax)
    if reader is None:
        return None
    a = max(0, col - WINDOW)
    r = reader(line[a : col + WINDOW], col - a)
    return None if r is None else Ref(r.kind, r.name, r.begin + a, r.end + a, r.sure, r.method)


# -- completion ----------------------------------------------------------------------------------
_OPEN_ENV = re.compile(r"%env\((?:[\w.\-]*:)*+(\w*)$")
_OPEN_PERCENT = re.compile(r"%([\w.\-]*)$")
_OPEN_SERVICE = re.compile(r"""(?:^|[\s'"\[,(])@[?!]?([\w.\\]*)$""")
_OPEN_ID = re.compile(r"^\s*(?:-\s+)?(?:alias|decorates|parent)\s*:\s*['\"]?([\w.\\]*)$")


def completion_at(syntax: str, line: str, col: int) -> Ref | None:
    """What is being typed at ``col``: its kind and the range to replace."""
    a = max(0, col - WINDOW)
    before, rest = line[a:col], line[col : col + WINDOW]
    quoted = None
    if syntax in ("php", "twig"):
        quoted = _string_at(line[a : col + WINDOW], col - a)
        if quoted is None:
            return None
        before = before[quoted.start(2) :]
    elif syntax != "yaml":
        return None

    def ref(kind: str, typed: str) -> Ref:
        more = re.match(_NAME[kind], rest)
        return Ref(kind, typed, col - len(typed), col + (more.end() if more else 0))

    if quoted is not None:
        outside = line[a : col + WINDOW][: quoted.start()]
        call = _call(outside, syntax)
        if call is not None:
            typed = before.rsplit(":", 1)[-1] if call[0] == "env" else before
            return ref(call[0], typed) if re.fullmatch(_NAME[call[0]], typed) else None
        if syntax == "twig" or not re.search(r"\bAutowire\s*\(", outside):
            return None  # a "%" or "@" of any other string (printf, a mail address)
    if m := _OPEN_ENV.search(before):
        return ref("env", m.group(1))
    if (m := _OPEN_PERCENT.search(before)) and before.count("%") % 2:
        return ref("parameter", m.group(1))
    m = _OPEN_SERVICE.search(before) or (_OPEN_ID.search(before) if quoted is None else None)
    return ref("service", m.group(1)) if m else None
