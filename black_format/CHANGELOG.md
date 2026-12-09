# Changelog — Black Formatter (`black_format`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `black_format/vX.Y.Z`.

## [Unreleased]

## [0.3.1] - 2026-12-09

### Changed

- The bundled `formatkit` (the code shared by the formatter plugins) is the new common
  version. black runs exactly as before; what changed underneath:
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
  are skipped: black comes from `PATH` or `uvx`. This is said once in the status bar and
  the log; trusting the folder restores the old lookup. `black_format.on_save` stays settable per
  project.
- `python -m black` ran in the project folder and could import a `black.py` / `click.py`
  from it: every run now sets `PYTHONSAFEPATH=1`.
- On Windows `black`, `uvx`, `wsl.exe` and `taskkill` were looked up in the current
  (project) folder first; programs are now found in absolute `PATH` folders only and
  `taskkill` / `wsl.exe` by their System32 path.

## [0.2.0] - 2026-11-30

Needs Untitled 3000 0.3.0 (plugin API 1.1).

### Added

- Format on save (`black_format.on_save`): a save participant with order 20 (after isort,
  order 10), Python files only. It runs the project's black like the command and returns
  the new text; the editor applies it as one undo step and saves.
- On save, a failure (no black, a syntax error, a timeout) never blocks the save: the file
  is saved without black, with a status bar message and the details in the Plugins log.

### Changed

- `black_format.on_save` is **off by default** (it was on, unused before plugin API 1.1).
  Switch it on globally or per project (`.untitled/project.json`).
- **Python: Format with black** applies the result with the editor's minimal edit
  (`View.set_text`): one undo step, carets, selections, folds and the scroll position
  kept.
- `min_editor_version` is 0.3.0.

## [0.1.0] - 2026-11-29

### Added

- Command **Python: Format with black** (`black_format.format_file`): formats the buffer
  with the project's black through stdin / stdout (`--stdin-filename` finds the project's
  config). The result is applied as one undo step that replaces only the changed lines and
  keeps carets and selections.
- Tool lookup: `tool_path` setting → project interpreter from `.untitled/project.json` →
  `.venv` / `venv` → `PATH` → `uvx black`.
- Files in WSL projects are formatted inside the distribution.
- Background run with a timeout (the process tree is killed). The result is dropped if the
  buffer changed meanwhile. Errors, syntax errors and timeouts change nothing.
- Settings `on_save`, `timeout_s`, `extra_args`, `tool_path`.
- Format on save through save participants (order 20, after isort), active only in an
  editor that provides them (plugin API 1.1). On API 1.0 the command works.

[0.3.1]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/black_format/v0.3.1
[0.3.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/black_format/v0.3.0
[0.2.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/black_format/v0.2.0
[0.1.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/black_format/v0.1.0
