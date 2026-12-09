"""A stand-in for PHPStan in the tests: ``python fake_phpstan.py <mode> analyse … [file]``.

* ``findings`` — a JSON report: one finding per line of the given file that contains
  ``bad`` (with an identifier; a tip for ``bad!``), exit 1 when there are any. Without a
  file: every ``*.php`` under ``src/`` of the current folder, paths relative.
* ``context`` — a finding under a ``(in context of class …)`` key plus a general error
* ``noise`` — a PHP warning before a clean report; exit 0
* ``broken`` — no JSON, a message on stderr; exit 255
* ``args`` — the arguments and the folder as the general ``errors`` of a clean report
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _scan(path: Path) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if "bad" in line:
            item: dict[str, object] = {
                "message": f"Bad thing on line {n}.",
                "line": n,
                "ignorable": True,
                "identifier": "fake.bad",
            }
            if "bad!" in line:
                item["tip"] = "Do the good thing."
            out.append(item)
    return out


def main() -> int:
    mode, args = sys.argv[1], sys.argv[2:]
    files: dict[str, object] = {}
    errors: list[str] = []
    code = 0
    target = args[-1] if args and args[-1].endswith(".php") else None
    if mode == "findings":
        if target is not None:
            todo = [(target, Path(target))]
        else:
            todo = [(p.as_posix(), p) for p in sorted(Path("src").rglob("*.php"))]
        for key, path in todo:
            found = _scan(path)
            if found:
                files[key] = {"errors": len(found), "messages": found}
        code = 1 if files else 0
    elif mode == "context":
        assert target is not None
        files[f"{target} (in context of class App\\User)"] = {
            "errors": 1,
            "messages": [{"message": "In a trait.", "line": 2, "ignorable": True}],
        }
        errors.append("Ignored error pattern #x# was not matched in reported errors.")
        code = 1
    elif mode == "noise":
        print('Warning: Module "xdebug" is already loaded in Unknown on line 0')
    elif mode == "broken":
        sys.stderr.write("Configuration file phpstan.neon is broken: unexpected '}'\n")
        return 255
    elif mode == "args":
        errors.append(json.dumps({"args": args, "cwd": os.getcwd()}))
    count = sum(len(f["messages"]) for f in files.values())  # type: ignore[index,arg-type]
    report = {"totals": {"errors": len(errors), "file_errors": count}, "files": files}
    print(json.dumps({**report, "errors": errors}))
    return code


if __name__ == "__main__":
    sys.exit(main())
