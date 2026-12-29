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
| **Black Formatter** | [`black_format`](black_format/README.md) | Formats Python files with the project's black, by command or **on save**: the buffer, one undo step, only changed lines; 0.3.0 needs editor 0.3.0, the next release needs 0.11.0 | [mstaniszczak](https://github.com/mstaniszczak) | `black_format/v0.3.0` |
| **isort** | [`isort_format`](isort_format/README.md) | Sorts the imports of Python files with the project's isort, by command or **on save** (before black); 0.3.0 needs editor 0.3.0, the next release needs 0.11.0 | [mstaniszczak](https://github.com/mstaniszczak) | `isort_format/v0.3.0` |
| **Vim** | [`vim`](vim/README.md) | Vim emulation: modes, motions, operators, text objects, registers, visual block, search, Ex commands, marks, macros, the system clipboard, surround / commentary, `:make` / `:grep` quickfix; the next release needs editor 0.11.0 (0.5.1: 0.5.0; on editor 0.3.0 / 0.4.0 use 0.3.0) | [pstankiewicz](https://github.com/pstankiewicz) | `vim/v0.5.1` |
| **SQL Client** | [`sql_client`](sql_client/README.md) | PostgreSQL, MySQL / MariaDB and SQLite from `.sql` files and consoles: a Databases tree, completion of table and column names, results below the editor (paging, CSV), a connection toolbar, read-only connections, a confirmation before risky statements, project connections only in trusted folders; the next release needs editor 0.6.0 (0.2.x: 0.5.0, 0.1.0: 0.4.0) | [mstaniszczak](https://github.com/mstaniszczak) | `sql_client/v0.3.0` |
| **Django Map** | [`django_map`](django_map/README.md) | A map of a Django project: go to definition / hover for URL and template names, a URLs pane, model and migration diagrams (Mermaid), views using a template; reads the project with its own Python and Django (also WSL / Docker), never the database unless asked, static mode as a fallback; needs editor 0.4.0 | [mstaniszczak](https://github.com/mstaniszczak) | `django_map/v0.2.0` |
| **OCP CAD Preview** | [`ocp_cad_preview`](ocp_cad_preview/README.md) | A live 3D preview for CadQuery and build123d scripts: objects, inspector, variables, console, log, selector hints for picked faces / edges, exact measurements, export; runs in the project's environment; 0.2.0 needs editor 0.5.0 (0.1.0: 0.4.0) | [mstaniszczak](https://github.com/mstaniszczak) | `ocp_cad_preview/v0.3.0` |
| **Assembly View** | [`asm_view`](asm_view/README.md) | The assembly a C, C++, Rust or Go file compiles to, next to the source: the caret's line lights up its instructions and back; Intel / AT&T, optimisation level, the project's `compile_commands.json` flags (never its programs); needs editor 0.5.0 | [pstankiewicz](https://github.com/pstankiewicz) | `asm_view/v0.2.0` |
| **C64 Studio** | [`c64_asm`](c64_asm/README.md) | 6502 assembly and C (cc65) for the Commodore 64: colours, cycle counts, ACME / 64tass / KickAssembler / cc65 builds, run and debug in VICE (breakpoints, registers, memory), a sprite editor, `.d64` disk images; the next release needs editor 0.11.0 (0.4.0: 0.5.0) | [pstankiewicz](https://github.com/pstankiewicz) | `c64_asm/v0.4.0` |
| **Code Peek** | [`code_peek`](code_peek/README.md) | A quick look at the definition of a class, struct, enum, union, trait or interface in Python, Go, Rust, C and C++ — a pane that follows the caret, hover and F12 — from a tree-sitter index of the project; needs editor 0.5.0 | [pstankiewicz](https://github.com/pstankiewicz) | `code_peek/v0.1.1` |
| **Settings Editor** | [`settings_editor`](settings_editor/README.md) | A tree over the editor's settings with the description of every element: the user and the project value side by side, inline editing, add / remove keys and items, search and reset, generated from the editor's own settings schema; asks for the permission to change any setting; needs editor 0.8.0 | Marcin Staniszczak | `settings_editor/v0.1.0` |
| **C / C++** | [`cpp`](cpp/README.md) | C and C++ as a language pack: colours, clangd (problems, completion, go to definition, rename, formatting; `compile_commands.json` found in the usual build trees, cross compilers), Switch Header / Source (Alt+O), debugging with lldb-dap or gdb (launch / attach, ESP32 over OpenOCD); what the editor had built in until 0.9, same ids and settings; needs editor 0.10.0 | [mstaniszczak](https://github.com/mstaniszczak) | `cpp/v0.1.0` |
| **PHP, Twig, dotenv** | [`php`](php/README.md) | PHP, Twig and `.env` files as a language pack: colours (PHP inside HTML, files without a closing tag, Twig), the language servers intelephense (proprietary freemium, not shipped), phpactor (off by default, trusted folders only) and twiggy (never runs the project's PHP in an untrusted folder), debugging with Xdebug (a script, or listen for web requests, `bin/console`, PHPUnit, containers); with editor 0.10.1 also the outline and go to definition without a server; based on untitled3000#10; needs editor 0.10.0 | [bstaniszczak](https://github.com/bstaniszczak) | `php/v0.2.0` |
| **CSS, SCSS and Less** | [`css`](css/README.md) | SCSS and Less as languages (colours, comments, word characters) and the CSS language server (`vscode-css-language-server`, on by default: completion, colours, problems, hover, go to definition, formatting; complete settings sent, never installed for you); with editor 0.10.1 also the outline and go to definition of variables, mixins, functions, placeholders, custom properties and `@use` / `@forward` / `@import` targets without a server; based on untitled3000#10; needs editor 0.10.0 | [bstaniszczak](https://github.com/bstaniszczak) | `css/v0.2.0` |
| **JavaScript, Node.js** | [`javascript`](javascript/README.md) | Debugging with Node.js (run the current script or attach to `--inspect`: breakpoints, conditions, hit counts, logpoints, stepping, variables, exception breakpoints) in a Python adapter of the pack with no dependencies, and go to definition across modules without a server; based on untitled3000#10; needs editor 0.10.0 | [bstaniszczak](https://github.com/bstaniszczak) | `javascript/v0.2.0` |
| **Symfony Map** | [`symfony_map`](symfony_map/README.md) | A map of a Symfony project: go to definition for route names, bundle templates, the project's Twig functions, translation keys and Stimulus controllers (a fallback next to the language servers), hover and completion for route and template names, a Routes pane, console commands (trusted folders only), an entity diagram; based on untitled3000-plugins#19; needs editor 0.10.1 | [bstaniszczak](https://github.com/bstaniszczak) | `symfony_map/v0.2.0` |

The formatters run the **project's** tool as an external process (the project interpreter, its
`.venv`, `PATH`, or `uvx`), so the project's tool version and configuration apply. They
work in WSL projects too, running the tool inside the distribution. The plugin code itself
uses only the Python standard library and the editor's plugin API (`untitled3000.api`).

Both offer a command (**Python: Format with black**, **Python: Sort imports (isort)**) and
**format on save**: with Untitled 3000 0.3.0 (plugin API 1.1, save participants) they run
before each save of a Python file, isort first, then black, and the editor applies the
result as one undo step. On save is **off by default**; switch it on per plugin
(`"black_format": { "on_save": true }`, `"isort_format": { "on_save": true }`) in
`settings.jsonc`, or for one project in `.untitled/project.json` (`"settings"`). A failure
(no tool, a syntax error, a timeout) never blocks the save: the file is saved as it is and
the status bar says why. Version 0.2.0 of the formatters needs editor 0.3.0 (0.3.0 runs from
editor 0.3.0 to 0.10.x; their next release needs 0.11.0); on editor 0.2.x use their 0.1.0 (the
commands only). Each plugin's README has the details.

The **SQL client** is the first plugin with its own Python packages (database drivers, in an
environment the editor creates at install time) and a **backend**: every database call
runs in a separate process, so a stuck driver never freezes the editor. Its UI is made of
plugin pages (the results panel below the editor, the connection form) and a toolbar above
SQL tabs — plugin API 1.2, Untitled 3000 0.4.0; version 0.2.0 adds a native Databases tree
and completion of names (plugin API 1.3, Untitled 3000 0.5.0).

## Install

### Untitled 3000 0.3.0 and newer (subfolder install)

The editor's **Plugins: Install from URL…** (`plugins.install_from_url`) accepts a
repository URL plus the plugin's folder and tag:

```
https://github.com/mstaniszczak/untitled3000-plugins path:black_format tag:black_format/v0.3.0
https://github.com/mstaniszczak/untitled3000-plugins path:isort_format tag:isort_format/v0.3.0
https://github.com/mstaniszczak/untitled3000-plugins path:sql_client tag:sql_client/v0.3.0
```

`<url>#black_format` is the short form. Without `tag:`, the newest tag with the folder's
prefix (`black_format/`) is installed, and updates compare those tags only.

> Untitled 3000 0.2.x installs a plugin only from the root of a repository, with tags
> `vX.Y.Z`, so it cannot install from this monorepo: install by hand (below).

### Untitled 3000 0.2.x: by hand

1. Download the archive of a plugin's tag that supports your editor (see its
   `min_editor_version`; for 0.2.x the formatters' 0.1.0 tags) and copy the plugin's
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
uv run python tools/release_plugin.py <plugin> X.Y.Z [--tag]   # release one plugin (below)
git config core.hooksPath .githooks       # once per clone: the commit-msg history guard
```

**CI**: the *Tests* workflow (`.github/workflows/tests.yml`) runs pytest, ruff and
basedpyright on Windows and Linux for every push and pull request, and for a pushed plugin
tag; on a tag its *Plugin tag matches plugin.json* job checks that `<plugin>/vX.Y.Z` is
the version in `<plugin>/plugin.json` and that the CHANGELOG has the release. Its *SQL
client with PostgreSQL, MySQL and MariaDB* job runs `tests/sql_client/` against the three
servers in service containers (Linux). Its *django_map with Django* job runs `tests/django_map/` with
the Django map's live backend in a separate Python 3.12 with Django (Windows and Linux).
Its *Plugins in the editor* job runs `editor_tests/` (the Vim plugin, the SQL client,
the Django map and the CAD preview inside the real editor, wxPython) on Windows from a checkout of
the editor at its pinned tags (v0.3.0 for plugin API 1.1, v0.4.0 for 1.2, v0.5.0 for 1.3). Its *CAD preview in the
editor (Linux, Xvfb)* job runs the CAD preview's editor test with WebKitGTK (wxPython built
from source, cached). Pull requests
from first-time contributors run after a maintainer approves them in the Actions tab.

- **Shared code**: the formatter plugins share the package `shared/formatkit/` (tool
  lookup, WSL, subprocess with timeout, minimal edits, the API glue). A plugin is installed
  on its own, so each one ships an identical copy as `<plugin>/formatkit/`. Edit
  `shared/formatkit/` only, then run `tools/sync_formatkit.py`. A test fails while a copy
  is out of date.
- **The editor in the tests**: the dev dependencies include the editor itself, from git
  (`[tool.uv.sources]` in `pyproject.toml`: the editor's tag `v0.5.0`, plugin API 1.3; it needs
  Python 3.15, so does this environment). The tests
  import `untitled3000.api` and run the editor's own install checks on every plugin
  folder: the manifest validator and the import lint, which allows only the standard
  library and `untitled3000.api`. Those modules are pure Python, so the editor's runtime
  dependencies (wxPython and others) are switched off with `override-dependencies`.
  Nothing GUI-related is installed.
- **Vim plugin tests**: `tests/vim/` tests the engine on a fake buffer. `editor_tests/`
  runs the plugin in the real editor through the editor's own GUI test fixtures. It needs
  an editor checkout with its dev environment, so it is not part of `uv run pytest` here
  (see [`vim/README.md`](vim/README.md#tests)).
- **SQL client tests**: `tests/sql_client/` — the pure parts with plain pytest, the plugin
  against in-memory fakes of API 1.3 (`tests/sql_client/fakes_sql.py`) and the backend
  against real databases: SQLite always, PostgreSQL / MySQL when
  `U3K_TEST_POSTGRES=postgresql://user:password@host:port/db` /
  `U3K_TEST_MYSQL=mysql://user:password@host:port/db` name a server (otherwise those cases
  are skipped; `U3K_TEST_MARIADB` the same for MariaDB). On CI the Linux job starts all
  three as service containers. The database
  drivers and sqlparse are dev dependencies, like the formatters' tools.
- **Django map tests**: `tests/django_map/` — the pure parts, the plugin against fakes of
  API 1.2 (`tests/django_map/fakes_dj.py`), static mode, and the live backend with real
  Django (a dev dependency): the editor's own backend runner as a process against the test
  project `tests/django_map/fixture_project/`. `U3K_TEST_DJANGO_PYTHON=<python>` runs that
  backend with another interpreter that has Django. Mermaid (vendored) is updated with
  `uv run python tools/bump_mermaid.py X.Y.Z`.
- **Tests**: a fake tool (`tests/fake_tool.py`) covers timeouts, errors and the command
  line. The real black and isort (dev dependencies) cover the results and the project
  config. In-memory fakes of the editor API 1.1 (`tests/fakes.py`) cover the commands, the
  save participants and the editor's save run (order, timeout, failures), and an editor
  before API 1.1. `U3K_TEST_WSL=<distro>` adds a real run inside a WSL distribution
  (Windows; it creates and removes a folder under `/tmp` there).

### Releasing a plugin (maintainers)

Each plugin is released on its own with an annotated tag `<plugin>/vX.Y.Z`; tags of other
plugins are not affected. Write the changes under `## [Unreleased]` in the plugin's
`CHANGELOG.md` while you work, then, on a clean `main`:

```
uv run python tools/release_plugin.py black_format 0.2.0          # 1. stamp + tests
git add black_format/plugin.json black_format/CHANGELOG.md README.md
git commit -m "Release black_format 0.2.0"                         # 2. commit (what step 1 printed)
uv run python tools/release_plugin.py black_format 0.2.0 --tag    # 3. check + tests + tag
git push origin main black_format/v0.2.0                           # 4. publish
```

1. Checks the plugin folder and that the version is `X.Y.Z` and newer than the last
   release; sets `version` in `plugin.json`, stamps the CHANGELOG (`## [Unreleased]` →
   `## [X.Y.Z] - <today>` under a fresh `Unreleased`, plus the release link), points this
   README at the new tag and runs the plugin's tests (`tests/<plugin>/` when it has its
   own folder, else the whole suite).
2. Commit exactly the files step 1 lists.
3. Checks that `plugin.json` and the CHANGELOG name the version, runs the tests again and
   creates the tag. Without `--tag` it only prints the `git tag -a` command.
4. Pushing the tag runs the Tests workflow, which also checks the tag against
   `plugin.json`.

Both steps refuse a dirty working tree and a tag that already exists; the tool never
pushes. Then update the list of plugins in the editor repository (`docs/user/plugins.md`,
`README.md`).

## License

[MIT](LICENSE)
