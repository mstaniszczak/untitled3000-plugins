"""The source reading of the container against the compiled one (used by the real-console test):
for every constructor of the project, does ``services.wire`` say what Symfony passes?"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from symfony_map import console, scan, services

from .fakes_sf import listing


@dataclass
class Report:
    checked: int = 0
    wrong: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)  # the source says that it does not know


def compare(root: Path, php: str) -> Report:
    psr4 = scan.Psr4.read(root)
    source = services.read_container(root, psr4, listing(root))
    text = console.run(
        [php],
        "bin/console",
        ["debug:container", "--format=json"],
        cwd=root,
        timeout=120,
        max_output=32_000_000,
    )
    live, arguments = services.merge_console(console.container_json(text), source)
    report = Report()
    for sid, given in arguments.items():
        known = source.classes.get(live.services[sid].cls)
        if known is None or len(live.of_class(live.services[sid].cls)) != 1:
            continue
        info = known[0]
        for m in info.methods:
            if m.name != "__construct":
                continue
            for p, raw in zip(m.parameters, given, strict=False):
                if not (isinstance(raw, dict) and raw.get("type") == "service"):
                    continue
                if str(raw.get("id")).startswith("."):
                    continue
                w = services.wire(source, info, m, p)
                report.checked += 1
                line = f"{info.fqcn} ${p.name}: {w.kind} {w.text!r}, Symfony: {raw['id']!r}"
                if w.kind == "none":
                    report.unknown.append(line)
                elif w.kind != "service" or (
                    w.text != raw["id"] and not str(raw["id"]).endswith(".inner")
                ):
                    report.wrong.append(line)
    return report
