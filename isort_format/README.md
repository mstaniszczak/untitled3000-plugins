# isort (`isort_format`)

Sorts the imports of Python files in
[Untitled 3000](https://github.com/mstaniszczak/untitled3000) with **the project's own
[isort](https://github.com/PyCQA/isort)**, so the project's isort version and its
configuration (`pyproject.toml` `[tool.isort]`, `setup.cfg`, `.isort.cfg`, `tox.ini` …,
including `profile` and `skip`) apply.

- The **buffer** is sorted, unsaved edits included: it goes to isort's stdin
  (`isort --filename <file> -`). isort finds the project's configuration from the file's
  location. isort leaves a `--filename` that is not on disk unsorted, so for a file that
  was never saved the name is left out and the configuration comes from the project
  folder.
- The result is applied as a **minimal edit**: only the changed lines are replaced, all in
  **one undo step**, and carets, selections, folds and the scroll position stay where they
  were.
- **On save** too, when you switch it on (`isort_format.on_save`, see
  [Sort on save](#sort-on-save)).
- It runs **in the background**. If you type while isort runs, the result is dropped and
  your text stays as it is. Run the command again.
- Failures change nothing: an error, a timeout or a missing isort shows a message in the
  status bar, and the details go to the Plugins log (**Plugins: Show Log**).

## Command

| Command | Id | What it does |
|---|---|---|
| **Python: Sort imports (isort)** | `isort_format.sort_imports` | Sort the imports of the active Python file. Enabled for Python files (`syntax == 'python'`). |

Bind it to a key in your keymap, e.g.
`{ "keys": ["ctrl+alt+o"], "command": "isort_format.sort_imports" }`.

## Settings

Set them in `settings.jsonc` (`"isort_format": { "timeout_s": 10 }`). To set them for one
project, use the `"settings"` object of `.untitled/project.json`:
`"settings": { "isort_format": { "on_save": true } }`.

| Setting | Default | Meaning |
|---|---|---|
| `isort_format.on_save` | `false` | Sort imports before each save (before black). Off by default. See [Sort on save](#sort-on-save). |
| `isort_format.timeout_s` | `5` | Seconds isort may run. After that it is stopped and nothing changes. On save the editor's save budget caps it too. |
| `isort_format.extra_args` | `[]` | Extra arguments, e.g. `["--profile", "black"]`, or one string split like a shell would. |
| `isort_format.tool_path` | `""` | The isort to run instead of the lookup: a path (relative to the project), a command, or a list like `["python", "-m", "isort"]`. |

If the project also uses black, give isort the black profile in the project's config
(`[tool.isort] profile = "black"`), so the two tools agree.

## Which isort runs

The first match wins:

1. `isort_format.tool_path`, when set. If it cannot be found, that is an error, with no
   fallback.
2. The project interpreter from `.untitled/project.json` (`"python"`: an executable, a
   command, a venv folder such as `".venv"`, or `{"interpreter": …}`). isort runs from
   next to it.
3. The project's `.venv`, then `venv`.
4. `isort` on `PATH`.
5. `uvx isort` (or `uv tool run isort`) when [uv](https://docs.astral.sh/uv/) is
   installed. The first uvx run downloads isort and may need more than the default
   timeout.

### Trusted folders only

A folder's own files must not choose which program runs when you save, so the project's
interpreter and virtual environment are used **only in a trusted folder** (*Project: Trust
This Folder*, Untitled 3000 0.6.0 or newer):

- **Untrusted folder** (or an editor older than 0.6.0, which has no trust): steps 2 and 3
  are skipped and isort comes from `PATH` or `uvx` only. `isort_format.tool_path` and
  `isort_format.extra_args` count from your **user** settings only (they are
  `"scope": "machine"`: a project's `.untitled/project.json` cannot set them), and a
  relative `tool_path` is not resolved against the project. The plugin says so once in the
  status bar and the Plugins log, and again after the trust changes.
- `isort_format.on_save` may still be set per project: it only says *whether* to format, not
  *what* runs.
- In a WSL project, a file **outside** the project folder runs in its own folder, so that
  folder's trust decides (not the project's); an untrusted one never gets its `.venv`. In an
  untrusted folder a WSL `tool_path` must be an absolute path or a command on `PATH`.
- Every run sets `PYTHONSAFEPATH=1` (Python 3.11 and newer), so a `isort.py` or `click.py`
  in the project cannot shadow the real modules of `python -m isort`.
- On Windows programs are found only in absolute `PATH` folders, never in the current
  (project) folder.

**Requirements:** isort installed in the project (or on `PATH`), or uv for the fallback.
The plugin itself needs nothing beyond the editor.

### Projects in WSL

For a file under `\\wsl.localhost\<distro>\…` (or `\\wsl$\…`), isort runs **inside the
distribution**, with its Python and the project's Linux virtual environment. The lookup
there is `tool_path`, then the project interpreter, then `.venv/bin` / `venv/bin`, then
`PATH`, then `~/.local/bin`, then `uvx`. In a WSL project `tool_path` is a Linux path or
command.

## Sort on save

Needs **Untitled 3000 0.11.0** or newer (the plugin declares `"api": 2`; save participants came
with 0.3.0). It is **off by
default**; switch it on in `settings.jsonc`:

```jsonc
"isort_format": { "on_save": true }
```

or for one project in its `.untitled/project.json`:
`"settings": { "isort_format": { "on_save": true } }` (a project can also switch it off).

- The plugin is a save participant with order 10, before **black** (order 20), so black
  formats the sorted imports and has the last word. The editor's setting
  `plugins.save_order` can change the order.
- On save, isort runs the same way as the command: the project's isort, the buffer through
  stdin, the project's configuration, WSL projects inside the distribution. The editor
  applies the result as one undo step that touches only the changed lines, then writes the
  file. If you type while isort runs, the editor drops the result and saves your text.
- **The save always happens.** A failure (an error, a timeout, no isort) leaves the text
  as it is: the file is saved without isort, the status bar says why, and the details go
  to the Plugins log (**Plugins: Show Log**).
- Time: `timeout_s` (default 5 s) stops isort. The editor's save budget
  (`plugins.save_budget_ms`, 10 s for all participants of one save, less while closing)
  applies too.

Editors before 0.11.0 refuse this version (`min_editor_version`); on editors 0.3.0 to 0.10.x use
isort_format 0.3.0, before 0.3.0 use isort_format 0.1.0 (its command works).

## Notes

- Python files only (the editor's `python` syntax, or `.py`, `.pyi`, `.pyw`).
- A file with a non-UTF-8 coding declaration is not sorted.
- Line endings follow the file's first line.

## Install

See the [repository README](../README.md#install).

## License

MIT, see [LICENSE](../LICENSE).
