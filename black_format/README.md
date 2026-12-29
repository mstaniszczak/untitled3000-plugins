# Black Formatter (`black_format`)

Formats Python files in [Untitled 3000](https://github.com/mstaniszczak/untitled3000) with
**the project's own [black](https://github.com/psf/black)**, so the project's black
version and its configuration (`pyproject.toml` `[tool.black]`, including
`force-exclude`) apply.

- The **buffer** is formatted, unsaved edits included: it goes to black's stdin
  (`black -q --stdin-filename <file> -`). The file name lets black find the project's
  configuration next to the file.
- The result is applied as a **minimal edit**: only the changed lines are replaced, all in
  **one undo step**, and carets, selections, folds and the scroll position stay where they
  were.
- **On save** too, when you switch it on (`black_format.on_save`, see
  [Format on save](#format-on-save)).
- It runs **in the background**. If you type while black runs, the result is dropped and
  your text stays as it is. Run the command again.
- Failures change nothing: a syntax error (black's exit code 123), a timeout, a missing
  black or any other error shows a message in the status bar, and the details (command
  line, black's output) go to the Plugins log (**Plugins: Show Log**).

## Command

| Command | Id | What it does |
|---|---|---|
| **Python: Format with black** | `black_format.format_file` | Format the active Python file. Enabled for Python files (`syntax == 'python'`). |

Bind it to a key in your keymap, e.g.
`{ "keys": ["ctrl+alt+f"], "command": "black_format.format_file" }`.

## Settings

Set them in `settings.jsonc` (`"black_format": { "timeout_s": 10 }`). To set them for one
project, use the `"settings"` object of `.untitled/project.json`:
`"settings": { "black_format": { "on_save": true } }`.

| Setting | Default | Meaning |
|---|---|---|
| `black_format.on_save` | `false` | Format before each save (after isort). Off by default. See [Format on save](#format-on-save). |
| `black_format.timeout_s` | `5` | Seconds black may run. After that it is stopped and nothing changes. On save the editor's save budget caps it too. |
| `black_format.extra_args` | `[]` | Extra arguments, e.g. `["--preview"]`, or one string split like a shell would. |
| `black_format.tool_path` | `""` | The black to run instead of the lookup: a path (relative to the project), a command, or a list like `["python", "-m", "black"]`. |

## Which black runs

The first match wins:

1. `black_format.tool_path`, when set. If it cannot be found, that is an error, with no
   fallback.
2. The project interpreter from `.untitled/project.json` (`"python"`: an executable, a
   command, a venv folder such as `".venv"`, or `{"interpreter": …}`). black runs from
   next to it (`Scripts\black.exe` / `bin/black`).
3. The project's `.venv`, then `venv`.
4. `black` on `PATH`.
5. `uvx black` (or `uv tool run black`) when [uv](https://docs.astral.sh/uv/) is
   installed. The first uvx run downloads black and may need more than the default
   timeout, so run it once by hand or raise `timeout_s`.

### Trusted folders only

A folder's own files must not choose which program runs when you save, so the project's
interpreter and virtual environment are used **only in a trusted folder** (*Project: Trust
This Folder*, Untitled 3000 0.6.0 or newer):

- **Untrusted folder** (or an editor older than 0.6.0, which has no trust): steps 2 and 3
  are skipped and black comes from `PATH` or `uvx` only. `black_format.tool_path` and
  `black_format.extra_args` count from your **user** settings only (they are
  `"scope": "machine"`: a project's `.untitled/project.json` cannot set them), and a
  relative `tool_path` is not resolved against the project. The plugin says so once in the
  status bar and the Plugins log, and again after the trust changes.
- `black_format.on_save` may still be set per project: it only says *whether* to format, not
  *what* runs.
- In a WSL project, a file **outside** the project folder runs in its own folder, so that
  folder's trust decides (not the project's); an untrusted one never gets its `.venv`. In an
  untrusted folder a WSL `tool_path` must be an absolute path or a command on `PATH`.
- Every run sets `PYTHONSAFEPATH=1` (Python 3.11 and newer), so a `black.py` or `click.py`
  in the project cannot shadow the real modules of `python -m black`.
- On Windows programs are found only in absolute `PATH` folders, never in the current
  (project) folder.

**Requirements:** black installed in the project (or on `PATH`), or uv for the fallback.
The plugin itself needs nothing beyond the editor.

### Projects in WSL

For a file under `\\wsl.localhost\<distro>\…` (or `\\wsl$\…`), black runs **inside the
distribution**, with its Python and the project's Linux virtual environment. The plugin
starts it with `wsl.exe -d <distro>` in the project folder and translates the paths.
Inside the distribution the lookup is `tool_path`, then the project interpreter, then
`.venv/bin` / `venv/bin`, then `PATH`, then `~/.local/bin`, then `uvx`. In a WSL project
`tool_path` is a Linux path or command.

## Format on save

Needs **Untitled 3000 0.11.0** or newer (the plugin declares `"api": 2`; save participants came
with 0.3.0). It is **off by default**; switch it on in `settings.jsonc`:

```jsonc
"black_format": { "on_save": true }
```

or for one project in its `.untitled/project.json`:
`"settings": { "black_format": { "on_save": true } }` (a project can also switch it off).

- The plugin is a save participant with order 20, after **isort** (order 10), so imports
  are sorted first and black has the last word. The editor's setting `plugins.save_order`
  can change the order.
- On save, black runs the same way as the command: the project's black, the buffer through
  stdin, the project's configuration, WSL projects inside the distribution. The editor
  applies the result as one undo step that touches only the changed lines, then writes the
  file. If you type while black runs, the editor drops the result and saves your text.
- **The save always happens.** A failure (a syntax error, a timeout, no black) leaves the
  text as it is: the file is saved without black, the status bar says why, and the details
  go to the Plugins log (**Plugins: Show Log**).
- Time: `timeout_s` (default 5 s) stops black. The editor's save budget
  (`plugins.save_budget_ms`, 10 s for all participants of one save, less while closing)
  applies too.

Editors before 0.11.0 refuse this version (`min_editor_version`); on editors 0.3.0 to 0.10.x use
black_format 0.3.0, before 0.3.0 use black_format 0.1.0 (its command works).

## Notes

- Python files only (the editor's `python` syntax, or `.py`, `.pyi`, `.pyw`). For `.pyi`
  files black uses its stub style.
- A file with a non-UTF-8 coding declaration (`# -*- coding: latin-1 -*-`) is not
  formatted.
- Line endings follow the file's first line (as black does).

## Install

See the [repository README](../README.md#install).

## License

MIT, see [LICENSE](../LICENSE).
