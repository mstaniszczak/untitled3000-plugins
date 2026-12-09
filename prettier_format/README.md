# Prettier (`prettier_format`)

Formats **JavaScript, TypeScript, CSS, SCSS, Less, JSON, HTML, Markdown and YAML** files in
[Untitled 3000](https://github.com/mstaniszczak/untitled3000) with the project's own
[prettier](https://prettier.io) — its version, its `.prettierrc`, its `.prettierignore` —
by command or **on save**.

Needs **Untitled 3000 0.8.2** (the TypeScript, SCSS and Less syntaxes; save participants).

## Install

**Plugins: Install from URL…** with

```
https://github.com/mstaniszczak/untitled3000-plugins#prettier_format
```

and prettier itself in the project (`npm install --save-dev prettier`) or on `PATH`
(`npm install -g prettier`). The plugin installs nothing and never downloads prettier.

## Use

* **Format with Prettier** (command palette) formats the active file: the buffer, unsaved
  edits included. One undo step; only the changed lines are replaced, the carets stay.
* **On save**: `"prettier_format": {"on_save": true}` in `settings.jsonc`, or for one
  project in `.untitled/project.json` (`"settings"`). Off by default. A failure (no
  prettier, a syntax error, a timeout) never blocks the save: the file is saved as it is
  and the status bar says why.

Prettier picks the parser from the file's name and finds the configuration from its
location (`.prettierrc*`, `prettier.config.*`, `package.json` `"prettier"`,
`.editorconfig`); a file matched by `.prettierignore` is left as it is. A tab that was never
saved has no name, so it is not formatted.

## Trusted folders only

A prettier configuration can be code (`prettier.config.js`, plugins named in `.prettierrc`)
that prettier runs. The plugin therefore formats only in a **trusted folder** (*Project:
Trust This Folder*); elsewhere it does nothing and says so.

## Which prettier

1. `prettier_format.tool_path`, when set;
2. the project's `node_modules/.bin/prettier`;
3. `prettier` on `PATH`.

In a WSL project prettier runs inside the distribution (on its `PATH`, or `tool_path`).

## Settings

| Setting | Default | |
|---|---|---|
| `on_save` | `false` | format before each save |
| `timeout_s` | `5` | seconds prettier may run |
| `extra_args` | `[]` | extra arguments, e.g. `["--plugin", "@prettier/plugin-php"]` (machine setting) |
| `tool_path` | `""` | the prettier to run: a path, a command, or a list such as `["npx", "prettier"]` (machine setting) |

PHP and Twig are formatted by prettier only with its plugins (`@prettier/plugin-php`, a
Twig plugin) and are not among the files this plugin handles on save; for PHP use a PHP
formatter.
