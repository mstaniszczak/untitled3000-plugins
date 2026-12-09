# Changelog — isort (`isort_format`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `isort_format/vX.Y.Z`.

## [Unreleased]

## [0.3.1] - 2026-12-09

### Changed

- The bundled `formatkit` (the code shared by the formatter plugins) is the new common
  version. isort runs exactly as before; what changed underneath:
  - a tool that writes more than 64 MB of output is stopped and the file is left as it
    was, instead of the whole output being read into memory;
  - in a WSL project the "not found" message names the places that were really searched.

## [0.3.0] - 2026-12-02

### Security

- A folder you had not trusted could choose the program run on save: `tool_path` and
  `extra_args` from its `.untitled/project.json`, the `"python"` interpreter named there,
  or a `.venv` / `venv` inside it (also in a WSL project) -- opening a cloned repository
  and saving a file could run its code. Now `tool_path` and `extra_args` are
  `"scope": "machine"` (user settings only), and in a folder the editor does not trust (or
  an editor before 0.6.0, which has no trust) the project interpreter and `.venv` / `venv`
  are skipped: isort comes from `PATH` or `uvx`. This is said once in the status bar and
  the log; trusting the folder restores the old lookup. `isort_format.on_save` stays settable per
  project.
- `python -m isort` ran in the project folder and could import a `isort.py` / `click.py`
  from it: every run now sets `PYTHONSAFEPATH=1`.
- On Windows `isort`, `uvx`, `wsl.exe` and `taskkill` were looked up in the current
  (project) folder first; programs are now found in absolute `PATH` folders only and
  `taskkill` / `wsl.exe` by their System32 path.

## [0.2.0] - 2026-11-30

Needs Untitled 3000 0.3.0 (plugin API 1.1).

### Added

- Sort imports on save (`isort_format.on_save`): a save participant with order 10 (before
  black, order 20), Python files only. It runs the project's isort like the command and
  returns the new text; the editor applies it as one undo step and saves.
- On save, a failure (no isort, an error, a timeout) never blocks the save: the file is
  saved without isort, with a status bar message and the details in the Plugins log.

### Changed

- `isort_format.on_save` is **off by default** (it was on, unused before plugin API 1.1).
  Switch it on globally or per project (`.untitled/project.json`).
- **Python: Sort imports (isort)** applies the result with the editor's minimal edit
  (`View.set_text`): one undo step, carets, selections, folds and the scroll position
  kept.
- `min_editor_version` is 0.3.0.

## [0.1.0] - 2026-11-29

### Added

- Command **Python: Sort imports (isort)** (`isort_format.sort_imports`): sorts the
  imports of the buffer with the project's isort through stdin / stdout (`--filename`
  finds the project's config). The result is applied as one undo step that replaces only
  the changed lines and keeps carets and selections.
- Tool lookup: `tool_path` setting → project interpreter from `.untitled/project.json` →
  `.venv` / `venv` → `PATH` → `uvx isort`.
- Files in WSL projects are sorted inside the distribution.
- Background run with a timeout (the process tree is killed). The result is dropped if the
  buffer changed meanwhile. Errors and timeouts change nothing.
- Settings `on_save`, `timeout_s`, `extra_args`, `tool_path`.
- Sort on save through save participants (order 10, before black), active only in an
  editor that provides them (plugin API 1.1). On API 1.0 the command works.

[0.3.1]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/isort_format/v0.3.1
[0.3.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/isort_format/v0.3.0
[0.2.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/isort_format/v0.2.0
[0.1.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/isort_format/v0.1.0
