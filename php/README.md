# PHP, Twig and dotenv (`php`)

PHP, Twig and `.env` files for [Untitled 3000](https://github.com/mstaniszczak/untitled3000),
as a language pack. This is the first part of the pack: colours and language servers.
Outline, go to definition without a server and Xdebug debugging are **not there yet**.

Based on [untitled3000#10](https://github.com/mstaniszczak/untitled3000/pull/10) by
[bstaniszczak](https://github.com/bstaniszczak).

## What you get

- **PHP** (`.php`, `.phtml`, `.php8`, `.phpt`; a file with a `<?php` first line or a `php`
  shebang): colours for PHP inside HTML (`<?php … ?>`, `<?= … ?>`) and for a file that has no
  closing `?>`; the HTML around it (with `<script>` JavaScript); `// and `/* */` comments;
  `$name` is one word (double-click, Ctrl+D).
- **Twig** (`.twig`, `.html.twig`): HTML with `{{ … }}`, `{% … %}` and `{# … #}` coloured;
  *Toggle Comment* uses `{# … #}`.
- **Dotenv** (`.env`, `.env.local`, `.env.test`, `.env.*`, `*.env`): keys, values and `#`
  comments.
- **Language servers** (problems, completion, hover, go to definition, references …, see
  [Code intelligence](https://github.com/mstaniszczak/untitled3000/blob/main/docs/user/language-servers.md)):

| Server | For | On by default | Install |
|---|---|---|---|
| `intelephense` | PHP | yes | `npm install -g intelephense` |
| `phpactor` | PHP | **no**; **not on native Windows** | `composer global require phpactor/phpactor` |
| `twiggy` | Twig | yes | `npm install -g twiggy-language-server` |

Nothing is installed for you: when a program is missing the status bar and the **Language
Servers** tab say what to run. Another file name can be mapped with `files.associations`,
e.g. `{"*.tpl": "twig"}`.

## Requirements

- **Untitled 3000 0.10.0 or newer** (plugin API 1.8.0).
- [Node.js](https://nodejs.org) for intelephense and twiggy, [PHP](https://www.php.net) for twiggy's Symfony
  knowledge, and PHP with [Composer](https://getcomposer.org) for phpactor (Linux / macOS).
- The plugin itself uses only the Python standard library and the editor's plugin API.

## Install

**Plugins: Install from URL…** with
`https://github.com/mstaniszczak/untitled3000-plugins path:php` (the newest `php/vX.Y.Z`
tag).

## Windows setup

1. Install Node.js (it adds `npm` to `PATH`). In a new terminal:
   `npm install -g intelephense twiggy-language-server`. npm writes
   `%APPDATA%\npm\intelephense.cmd` and `twiggy-language-server.cmd`; that folder is on
   `PATH`, and the editor finds the `.cmd` shims there and starts them through `cmd.exe`
   (file names with `&` or `%` are passed safely).
2. For twiggy's Symfony knowledge (routes, Twig functions) install PHP (the zip from
   windows.php.net) and give twiggy its `php.exe`: `php` on `PATH`, or the full path in
   `php.twiggy.php_executable` (e.g. `C:\tools\php 8.4\php.exe`; a space in the path is
   fine). Without PHP twiggy still completes variables, blocks and templates.
3. **phpactor does not run on native Windows**: it needs PHP's `posix` extension, which PHP
   for Windows does not have (`php -m` lists no `posix`). Use intelephense; the pack refuses
   to start phpactor on Windows and says why in the Language Servers tab.
4. **Check that it is found**: restart the editor (or **LSP: Restart Language Servers**),
   open a `.php` file and look at the status bar: `intelephense` should say it is starting or
   ready, `… not found` means the program is not on the `PATH` the editor was started with —
   restart the editor after changing `PATH`. *Language Servers…* shows the notes below.
5. **WSL and Docker**: a project or PHP **inside WSL or a Docker container** is not supported
   by the servers of a pack in plugin API 1.8.0 (they run on the machine of the editor, with
   its programs). Open the project through its Windows path, or install the servers there.

What was measured (Windows 11, intelephense 1.18.5, twiggy 26.10.1, PHP 8.4, a project in a
folder with spaces and non-ASCII characters, programs also in a path with a space):
intelephense and twiggy start from the npm `.cmd` shims, twiggy runs `php bin/console` of a
Symfony app and completes route names and Twig functions, and in an untrusted folder PHP is
never run. phpactor was not run (see above).

## Trust

A folder you have not [trusted](https://github.com/mstaniszczak/untitled3000/blob/main/docs/user/settings.md#trusted-folders)
cannot make the editor run its code:

- `intelephense` indexes files and runs nothing of the project: it starts in any folder. A
  project copy in `node_modules/.bin` is used only in a trusted folder.
- `phpactor` loads the project's Composer autoloader (PHP code of the project): it starts
  **only in a trusted folder**, and looks in the project's `vendor/bin` first.
- `twiggy` learns a Symfony app's routes, functions and globals by running the project's
  `bin/console`. In an untrusted folder the pack sets `twiggy.framework` to `ignore`
  whatever the settings say and runs nothing of the project (the Language Servers tab shows
  a note); it then works from the templates alone. In a trusted folder it uses `php.twiggy.*`.

The settings that name a program or a file of the project (`php.twiggy.php_executable`,
`php.twiggy.symfony_console_path`, `php.twiggy.vanilla_twig_environment_path`) are machine
settings: a project's `.untitled/project.json` sets them only in a trusted folder.

## intelephense is proprietary

[intelephense](https://intelephense.com) is **proprietary, freemium** software by its
author. It is not part of this pack and is never installed by it. The free version covers
problems, completion, hover, go to definition and references; rename, go to implementation
and some more need a licence key from its author. Put the key in your **user** settings
(not in a file you commit):

```jsonc
"lsp": {"servers": {"intelephense": {"initialization_options": {"licenceKey": "…"}}}}
```

The pack never writes the key to a log or a note. For a free, open-source alternative see
phpactor.

## phpactor instead of intelephense

On Linux and macOS (not on native Windows, see above):

```jsonc
"lsp": {"servers": {"intelephense": {"enabled": false}, "phpactor": {"enabled": true}}}
```

phpactor is free and also renames. It needs PHP with the `posix` extension and runs project
code (its Composer autoloader): trusted folders only, the project's `vendor/bin` first. Its own
settings live in `.phpactor.json` in the project. `php.twiggy.php_executable` is twiggy's PHP
and has nothing to do with phpactor.

## Settings

All are set under the plugin's name (`php.…`) in `settings.jsonc`, or per project in
`.untitled/project.json`. `lsp.servers.<name>.settings` of the editor always wins over them.

| Setting | Default | Meaning |
|---|---|---|
| `php.intelephense.php_version` | `""` | PHP version intelephense checks against (`"8.3.0"`); empty = its own choice |
| `php.intelephense.max_file_size` | `5000000` | PHP files larger than this (bytes) are not indexed; at most `100000000` |
| `php.twiggy.framework` | `"symfony"` | `symfony`, `craft`, `twig` or `ignore` (`ignore` in an untrusted folder or when it cannot work, see above) |
| `php.twiggy.php_executable` | `""` | the PHP twiggy runs the project's `bin/console` with (not phpactor's); empty = `php` on `PATH`. A relative path is relative to the project. Machine setting |
| `php.twiggy.symfony_console_path` | `""` | the console, relative to the project; empty = twiggy's default. Machine setting |
| `php.twiggy.vanilla_twig_environment_path` | `""` | with framework `twig`: the PHP file building the Twig environment. Machine setting |

Paths with drive letters and backslashes are fine (`C:\tools\php\php.exe`).

## Symfony and Twig notes

- Twig highlighting uses Scintilla's HTML lexer in its template mode: `{% … %}` and
  `{{ … }}` code is coloured with the template styles, tags such as `block`, `extends`,
  `for` and the tests (`is defined`) as keywords.
- twiggy needs a **project folder**: a Twig file opened on its own (no folder) is refused with
  the message "twiggy needs a project folder".
- **Symfony routes and Twig functions need editor 0.10.1 or newer.** Editor 0.10.0 does not
  send a server its settings when it starts if the server asks for configuration changes, as
  twiggy does; with 0.10.0 twiggy completes variables, blocks and templates, but knows no
  routes or functions of the app.
- twiggy replaces *all* its defaults with the settings it is sent and crashes on missing or
  unusable ones, so the pack always sends the complete section and switches `framework`
  to `ignore` (one note in the Language Servers tab says why) when PHP cannot be found, the
  project has no console (`bin/console`, or `php.twiggy.symfony_console_path`), the console
  prints no JSON for `debug:router` / `debug:twig` (checked once at start, 3 s at most; a
  console that is slower is let through), a Craft or plain-Twig setup lacks its files, or
  the framework name is unknown. In an untrusted folder the check never runs the console.

## Not there yet

Outline, go to definition without a language server and Xdebug debugging are planned for
later releases.

Known colouring limit: Scintilla reads a PHP 8 attribute `#[Route('/')]` as a `#` comment.

## Tests

`tests/php/` (run with `uv run pytest` in the plugins repository): the manifest, file
detection, the hooks (trusted / untrusted, paths with drive letters and spaces), the program
lookup and the start of `.cmd` shims. `editor_tests/test_php_in_editor.py` colours real
snippets in the real editor; `tests/php/test_real_servers.py` starts the real servers when
they are installed.

## License

[MIT](../LICENSE). Based on untitled3000#10 by bstaniszczak.
