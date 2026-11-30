<p align="center">
  <img src="assets/logo.png" alt="Untitled 3000 Plugins" width="480">
</p>

# Untitled 3000 plugins

Plugins for [Untitled 3000](https://github.com/mstaniszczak/untitled3000), a fast,
keyboard-driven code editor. This is a monorepo: every plugin is one folder with its
`plugin.json`, code, `README.md` and `CHANGELOG.md`, and each plugin is versioned on its own
with tags `<plugin>/vX.Y.Z`.

## Plugins

| Plugin | Folder | What it does | Author | Latest |
|---|---|---|---|---|
| **Black Formatter** | [`black_format`](black_format/README.md) | Formats Python files with the project's black: the buffer, one undo step, only changed lines | [mstaniszczak](https://github.com/mstaniszczak) | `black_format/v0.1.0` |
| **isort** | [`isort_format`](isort_format/README.md) | Sorts the imports of Python files with the project's isort, the same way | [mstaniszczak](https://github.com/mstaniszczak) | `isort_format/v0.1.0` |
| **Vim** | [`vim`](vim/README.md) | Vim emulation: modes, motions, operators, text objects, registers, visual block, search, Ex commands, marks, macros, mappings and a vimrc | [pstankiewicz](https://github.com/pstankiewicz) | `vim/v0.1.0` |

The formatters run the **project's** tool as an external process (the project interpreter, its
`.venv`, `PATH`, or `uvx`), so the project's tool version and configuration apply. They
work in WSL projects too, running the tool inside the distribution. The plugin code itself
uses only the Python standard library and the editor's plugin API (`untitled3000.api`).

Format / sort **on save** needs an editor version with save participants (plugin API 1.1,
planned). The current editor, with plugin API 1.0, offers the commands **Python: Format
with black** and **Python: Sort imports (isort)**. Each plugin's README has the details.

## Install

### With the next editor version (subfolder install)

The editor's **Plugins: Install from URL…** (`plugins.install_from_url`) will accept a
repository URL plus the plugin's folder and tag:

```
https://github.com/mstaniszczak/untitled3000-plugins path:black_format tag:black_format/v0.1.0
https://github.com/mstaniszczak/untitled3000-plugins path:isort_format tag:isort_format/v0.1.0
```

`<url>#black_format` is the short form. Without `tag:`, the newest tag with the folder's
prefix (`black_format/`) is installed, and updates compare those tags only.

> **This needs the next editor version.** Untitled 3000 0.2.0 installs a plugin only from
> the root of a repository, with tags `vX.Y.Z`, so it cannot install from this monorepo
> yet.

### Today (Untitled 3000 0.2.0): by hand

1. Download this repository (or the archive of a plugin's tag) and copy the plugin's
   folder, e.g. `black_format/`, into the editor's user plugins folder
   (**Plugins: Open Plugins Folder**, on Windows `%APPDATA%\Untitled3000\plugins\`). The
   folder name must stay `black_format`.
2. Register it in `plugins.json`, which sits one level above that folder:
   `{ "black_format": { "enabled": true } }`.
3. Restart the editor.

A plugin installed this way is not updated automatically.

## Development

```
uv sync                                   # .venv with the dev tools
uv run pytest                             # all tests (CI: the Tests workflow too)
uv run ruff check . ; uv run ruff format .
uv run basedpyright
uv run python tools/sync_formatkit.py     # after editing shared/formatkit/
uv run python tools/vim_keymap.py         # after changing the keys the Vim plugin binds
git config core.hooksPath .githooks       # once per clone: the commit-msg history guard
```

**CI**: the *Tests* workflow (`.github/workflows/tests.yml`) runs pytest, ruff and
basedpyright on Windows and Linux for every push and pull request. Its *Vim in the editor*
job runs `editor_tests/` (the Vim plugin inside the real editor, wxPython) on Windows from
a checkout of the editor at a pinned tag. Pull requests from
first-time contributors run after a maintainer approves them in the Actions tab.

- **Shared code**: the formatter plugins share the package `shared/formatkit/` (tool
  lookup, WSL, subprocess with timeout, minimal edits, the API glue). A plugin is installed
  on its own, so each one ships an identical copy as `<plugin>/formatkit/`. Edit
  `shared/formatkit/` only, then run `tools/sync_formatkit.py`. A test fails while a copy
  is out of date.
- **The editor in the tests**: the dev dependencies include the editor itself, from its git
  tag (`[tool.uv.sources]` in `pyproject.toml`). The tests import `untitled3000.api` and run
  the editor's own install checks on every plugin folder: the manifest validator and the
  import lint, which allows only the standard library and `untitled3000.api`. Those modules
  are pure Python, so the editor's runtime dependencies (wxPython and others) are switched
  off with `override-dependencies`. Nothing GUI-related is installed.
- **Vim plugin tests**: `tests/vim/` tests the engine on a fake buffer. `editor_tests/`
  runs the plugin in the real editor through the editor's own GUI test fixtures. It needs
  an editor checkout with its dev environment, so it is not part of `uv run pytest` here
  (see [`vim/README.md`](vim/README.md#tests)).
- **Tests**: a fake tool (`tests/fake_tool.py`) covers timeouts, errors and the command
  line. The real black and isort (dev dependencies) cover the results and the project
  config. In-memory fakes of the editor API (`tests/fakes.py`) cover the commands and the
  planned save-participant chain. `U3K_TEST_WSL=<distro>` adds a real run inside a WSL
  distribution (Windows; it creates and removes a folder under `/tmp` there).

### Releasing a plugin

Bump `version` in the plugin's `plugin.json`, add the section to its `CHANGELOG.md`,
commit, and tag `<plugin>/vX.Y.Z` (annotated). Tags of other plugins are not affected.

## License

[MIT](LICENSE)
