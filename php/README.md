# PHP, Twig and dotenv (`php`)

PHP, Twig and `.env` files for [Untitled 3000](https://github.com/mstaniszczak/untitled3000),
as a language pack: colours, language servers, debugging with Xdebug, PHP CS Fixer as the formatter, PHPStan's findings as problems and, on editor 0.10.1, the outline and go to definition (F12, or Ctrl+click when the editor setting `editor.ctrl_click` is `definition`, editor 0.10.2+) without a server.

Based on [untitled3000#10](https://github.com/mstaniszczak/untitled3000/pull/10) by
[bstaniszczak](https://github.com/bstaniszczak); PHP CS Fixer and PHPStan are based on
[untitled3000-plugins#19](https://github.com/mstaniszczak/untitled3000-plugins/pull/19) by
bstaniszczak.

## What you get

- **PHP** (`.php`, `.phtml`, `.php8`, `.phpt`; a file with a `<?php` first line or a `php`
  shebang): colours for PHP inside HTML (`<?php … ?>`, `<?= … ?>`) and for a file that has no
  closing `?>`; the HTML around it (with `<script>` JavaScript); `// and `/* */` comments;
  `$name` is one word (double-click, Ctrl+D).
- **Twig** (`.twig`, `.html.twig`): HTML with `{{ … }}`, `{% … %}` and `{# … #}` coloured;
  *Toggle Comment* uses `{# … #}`.
- **Dotenv** (`.env`, `.env.local`, `.env.test`, `.env.*`, `*.env`): keys, values and `#`
  comments.
- **Debugging with Xdebug** (F5; breakpoints, stepping, variables, evaluate, logpoints, exception
  breakpoints): run the current script, or listen for web requests, `bin/console`, PHPUnit and
  containers. See *Debugging* below.
- **PHP CS Fixer** as the formatter (*Format: Format File*, optionally on save) and
  **PHPStan** as problems (after a save, or by command). See *PHP CS Fixer* and *PHPStan* below.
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

- **Untitled 3000 0.10.0 or newer** (plugin API 1.8.0). The outline and go to definition
  without a server need **0.10.1 or newer** (plugin API 1.9.0); on 0.10.0 the pack works as before without them.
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

## Debugging with Xdebug

The pack adds the debugger type `php` ("PHP (Xdebug)"). Its adapter is a small Python program of
the pack (`xdebug_bridge.py`, standard library only) that the editor starts with its own Python;
it listens for Xdebug on `127.0.0.1` and speaks the debug protocol to the editor. You need PHP
with the **Xdebug 3** extension; nothing is installed for you.

**F5** in a project with a `composer.json` (or in a PHP file) offers:

| Name | Does |
|---|---|
| PHP: Current File | runs the active script with `php`, Xdebug switched on for that run only, and stops at your breakpoints |
| PHP: Listen for Xdebug | waits on port 9003 for PHP to connect: a page in the browser, `bin/console`, PHPUnit, PHP in a container; every request is one entry in the Call Stack |

A new `launch.json` gets a starter file with both and a commented Docker example.

### Setup on Windows

1. Install PHP: unzip the zip from windows.php.net (choose *Non Thread Safe*, x64 for the command
   line), e.g. to `C:\tools\php`. Put that folder on `PATH` (restart the editor afterwards) or set
   `php.debug.php_executable` to its `php.exe`.
2. Download the matching Xdebug DLL from xdebug.org/download (the wizard at xdebug.org/wizard reads
   `php -i` and names the file): the PHP version, *NTS* and 64 bit must match. Put it into
   `C:\tools\php\ext` as `php_xdebug.dll`.
3. In `php.ini` (copy `php.ini-development` if there is none):

   ```ini
   zend_extension=xdebug
   xdebug.mode=debug
   xdebug.start_with_request=trigger   ; "yes" = every run connects (needed for PHP: Listen)
   xdebug.client_host=127.0.0.1
   xdebug.client_port=9003
   ```
4. Check: `php -v` must say `with Xdebug v3.x`. *PHP: Current File* needs only the first two ini
   lines (the adapter switches the rest on for its run).

For *PHP: Current File* a PHP without Xdebug is reported as one line when the session starts
(instead of a script that never stops at a breakpoint). *PHP: Listen for Xdebug* starts no PHP,
so it cannot check: see "When nothing connects" below.

### What to debug

- **A script**: *PHP: Current File*. `runtimeArgs` go before the script (`["-dmemory_limit=-1"]`),
  `args` after it, `cwd` and `env` as usual (`null` removes a variable), `stopOnEntry`.
  *Debug: Run Without Debugging* runs the script without Xdebug.
- **A web request**: start the server yourself, e.g. `php -S 127.0.0.1:8000 -t public` with
  `xdebug.start_with_request=yes` (or the `XDEBUG_SESSION` cookie / `?XDEBUG_SESSION=1` with
  `trigger`), run *PHP: Listen for Xdebug*, open the page. Symfony's local server works the same way.
- **`bin/console` and PHPUnit**: `set XDEBUG_MODE=debug` and `set XDEBUG_SESSION=1` (Windows
  `cmd`; PowerShell: `$env:XDEBUG_MODE="debug"; $env:XDEBUG_SESSION="1"`), then
  `php bin/console app:import` or `php vendor/bin/phpunit`, with *PHP: Listen for Xdebug* running.
- **Docker / a VM**: the container sees the project under another path and must reach the editor:

  ```jsonc
  {
    "name": "PHP: Listen for Xdebug (Docker)",
    "type": "php",
    "request": "launch",
    "port": 9003,
    "hostname": "0.0.0.0", // reachable from the container, not only from this machine
    "pathMappings": {"/var/www/html": "${workspaceFolder}"} // path in the container: here
  }
  ```

  and in the container `xdebug.client_host=host.docker.internal` (Linux: `extra_hosts:
  ["host.docker.internal:host-gateway"]`). Use `hostname` other than loopback only when needed:
  the port then accepts connections from the network (the adapter limits what a peer can make it
  do, see below). Windows may ask to allow the editor through its firewall.

### When nothing connects (PHP: Listen for Xdebug)

The Debug Console says which address and port the editor listens on. Check, in this order:

1. `php -v` says `with Xdebug v3.x` for the PHP that serves the request (a web server may use
   another `php.ini` than the command line: `phpinfo()` shows the one it reads).
2. `xdebug.mode` contains `debug`; `xdebug.start_with_request` is `yes`, or `trigger` and the
   request carries `XDEBUG_SESSION` (cookie, query or environment variable).
3. `xdebug.client_host` and `xdebug.client_port` are the address and port the console shows
   (`127.0.0.1` for a local `php -S` or `bin/console`; the container's host name for Docker).
4. Nothing else uses the port (a second editor, PhpStorm), and the firewall lets PHP reach it.
5. The path of the file PHP runs is inside the project or under `pathMappings`: otherwise the
   stack is shown but its files are not opened, and breakpoints in the project's copy never match.
6. `xdebug.log=C:\\temp\\xdebug.log` in `php.ini` writes what Xdebug itself says.

### Good to know and limits

- Exception breakpoints: *Errors* (on), *Exceptions* (also caught ones), *Warnings*, *Notices*,
  *Deprecations*, *Everything*. Conditions are PHP expressions (`$i == 2`), hit counts `5`, `>= 5`,
  `== 5` or `% 5`, logpoints put expressions in braces: `total is {$total}`.
- Xdebug listens to the editor only while the script is stopped: a breakpoint added while it runs
  takes effect at its next stop (or in the next request), and **Pause** is not possible: on editor 0.10.2 and newer Pause is greyed out for PHP sessions (the pack says `can_pause: false`; F6 says why), on older editors the button stays clickable and does nothing.
- The Debug Console evaluates PHP in the innermost frame; Variables and Watch read the frame
  selected in the Call Stack.
- Only the script is stopped, not the others: two requests at once are two threads.
- A script started by the adapter has no standard input (it reads end of file). Its output
  appears in the Debug Console. Ending the session ends PHP and what it started (on Windows even
  if the editor ends the adapter abruptly); a web request in progress goes on without the debugger.
- Files named by PHP are opened as tabs only inside the project, the working folder, the
  script's folder and the mapped folders; others are listed but never opened.
- Hardening: a DBGp packet over 4 MB (measured: 500 locals of 50 000 characters each, at the
  adapter's `max_data` 2048, stay far below it; a raised `xdebugSettings.max_data` can reach the
  limit, then the message says so), a packet with more than 100 000 elements, with a DTD or
  that is not XML, or a connection that does not start with `<init>` in 10 s is dropped with a
  message; at most 64 connections and 32 MB of unparsed data at once; the port is held
  exclusively on Windows; `localhost` is resolved to one address, which is the one PHP is told.
  A hover only reads variables, it never runs PHP code (Watch and the console may).
- Not there yet: hover over `$name` depends on the editor (0.10.0 offers the word without `$`),
  breakpoints in files PHP loaded from a path the editor sees differently need `pathMappings`.

## PHP CS Fixer

*Format: Format File* (in the Command Palette) formats the active PHP file with
[PHP CS Fixer](https://cs.symfony.com), the rules coming from the project's own
`.php-cs-fixer.php` / `.php-cs-fixer.dist.php` (the tool reads them itself, in the project folder).
Install it in the project: `composer require --dev friendsofphp/php-cs-fixer` (the pack also finds
`tools/php-cs-fixer/vendor/bin`, where the Symfony docs install it) or globally: `composer global
require friendsofphp/php-cs-fixer` (it must be on `PATH`).

- The editor formats the tab's text (also unsaved edits) as **one undo step**, replacing only
  the changed lines. The tool cannot print the fixed code (`php-cs-fixer fix -` only reports
  what it would change), so the editor gives it a temporary copy of the file, with the same name,
  and reads the copy back.
- The project's `vendor/bin` copy is used **only in a trusted folder**, and the formatter does
  not run at all for files of an untrusted folder: the configuration is PHP code
  (*Project: Trust This Folder*).
- **Not on save by default.** PHP CS Fixer rewrites more than layout (rules like
  `declare_strict_types`, import ordering or risky rules change the code), and PHP starts slowly.
  To format on save: `"format": {"formatters": {"php-cs-fixer": {"on_save": true}}}` in
  `settings.jsonc` (the editor's `format.on_save` must stay on). A file with a syntax error is
  left unchanged (the tool lints first and skips it, silently); a wrong configuration shows the
  first line of the tool's message in the status bar.
  **Before you turn on format on save:** only a configuration in the editor's project folder is
  used (the folder the tool runs in, not the file's own folder), and the `Finder` of that
  configuration (its `exclude` / `notPath` rules) does **not** apply, because the tool is given
  the file itself: a file your project leaves out of formatting is formatted anyway. `format.formatters.php-cs-fixer.command` replaces the command (for example
  `["php", "tools/php-cs-fixer.phar", "fix", "--quiet", "--no-interaction", "--using-cache=no",
  "${file}"]`).

## PHPStan

[PHPStan](https://phpstan.org)'s findings are shown as **problems** of the file (squiggles, the
Problems pane, F8): after each save of a PHP file in a trusted project, and by command
(*PHPStan: Analyse File*, *PHPStan: Analyse Project*; *PHPStan: Clear Findings* removes them and
stops a running analysis). Install it in the project: `composer require --dev phpstan/phpstan`;
its `phpstan.neon` / `phpstan.neon.dist` decides the level and the paths. The pack runs
`vendor/bin/phpstan analyse --error-format=json --no-progress --no-interaction <file>` in the
project folder (else `phpstan` on `PATH`).

- PHPStan reads the files **on disk**: unsaved edits are not analysed.
- **Trusted folders only**, never anywhere else (not from `PATH` either): trusting is checked
  before every run, and taking the trust away stops what runs and removes the problems. PHPStan loads the project's code (autoloader, bootstrap files,
  extensions). In an untrusted folder the status bar says so once, not on every save. A project
  without PHPStan gets one quiet hint per session.
- Bounded: one run at a time per project (files saved meanwhile are analysed together in the
  next run; *Analyse Project* replaces a running analysis), at most `php.phpstan.timeout_s`
  seconds (default 60; the process and what it started are ended), at most 16 MB of output and 5000
  findings. It never blocks the editor.
- Only files inside the project folder are shown: PHPStan running in a container reports
  paths of the container, which are not supported (the status text counts such findings). A
  file the configuration excludes (`excludePaths`) simply has no problems. Projects inside WSL
  (`\\wsl$`) are not supported.
- A file that is clean loses its problems; the findings of other files stay until their own run.
- On Windows the project's `vendor/bin/phpstan.bat` runs through `cmd.exe`: a file whose name
  has a character that `cmd.exe` reads as a command (`&`, `%`, `^` ...) is not analysed.
  `php.phpstan.tool_path` can name another program (`["php", "tools/phpstan.phar"]`).

## Settings

All are set under the plugin's name (`php.…`) in `settings.jsonc`, or per project in
`.untitled/project.json`. `lsp.servers.<name>.settings` of the editor always wins over them.

| Setting | Default | Meaning |
|---|---|---|
| `php.builtin_definitions` | `true` | go to definition without a language server (needs editor 0.10.1); `false` switches it off |
| `php.intelephense.php_version` | `""` | PHP version intelephense checks against (`"8.3.0"`); empty = its own choice |
| `php.intelephense.max_file_size` | `5000000` | PHP files larger than this (bytes) are not indexed; at most `100000000` |
| `php.debug.php_executable` | `""` | the PHP the debugger runs scripts with; empty = `php` on `PATH`. The launch key `runtimeExecutable` wins. Machine setting |
| `php.phpstan.on_save` | `true` | analyse a PHP file with PHPStan after each save (trusted folders) |
| `php.phpstan.timeout_s` | `60` | seconds one PHPStan run may take (1 to 3600) |
| `php.phpstan.severity` | `"warning"` | how findings are shown: `error`, `warning`, `info` or `hint` |
| `php.phpstan.extra_args` | `[]` | extra arguments for `phpstan analyse` (`["--memory-limit=1G"]`, `["-c", "tools/phpstan.neon"]`); prefer a list (a string is split like a shell, on Windows without backslash escapes). Machine setting |
| `php.phpstan.tool_path` | `""` | the phpstan to run instead of the lookup: a path, a command or a list like `["php", "phpstan.phar"]`. Machine setting |
| `php.twiggy.framework` | `"symfony"` | `symfony`, `craft`, `twig` or `ignore` (`ignore` in an untrusted folder or when it cannot work, see above) |
| `php.twiggy.php_executable` | `""` | the PHP twiggy runs the project's `bin/console` with (not phpactor's); empty = `php` on `PATH`. A relative path is relative to the project. Machine setting |
| `php.twiggy.symfony_console_path` | `""` | the console, relative to the project; empty = twiggy's default. Machine setting |
| `php.twiggy.vanilla_twig_environment_path` | `""` | with framework `twig`: the PHP file building the Twig environment. Machine setting |

Paths with drive letters and backslashes are fine (`C:\tools\php\php.exe`). The formatter's own
settings are the editor's (`format.formatters.php-cs-fixer`, see above).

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

Go to definition without a server only reads files inside the project folder, after links
and junctions are resolved: a Composer *path repository* that `vendor/` links to a folder
elsewhere gives no answer (the language server does). It keeps at most about 8 million
characters of file text, frees them after 60 idle seconds and when the editor no longer has the
folder open, and stops at a deadline. It does not know Symfony's routes, templates or translation keys (the Symfony Map plugin does), and not CSS / JavaScript files as a starting point (those packs come later).


## Tests

`tests/php/` (run with `uv run pytest` in the plugins repository): the manifest, file
detection, the hooks (trusted / untrusted, paths with drive letters and spaces), the program
lookup and the start of `.cmd` shims, the debugger against a fake Xdebug and, when PHP with
Xdebug is installed, against the real one: set `PHP_XDEBUG_PHP` (the `php` executable),
`PHP_XDEBUG_INI_DIR` (a folder with a `php.ini` that loads Xdebug, used as `PHPRC`) and
`PHP_XDEBUG_DEMO` (a Symfony project, for the `bin/console` and web request cases); without them
those tests skip. PHP CS Fixer and PHPStan run against fake tools in `tests/php/` and
`editor_tests/test_php_tools_in_editor.py`, and against the real ones when `PHP_TOOLS_PHP` (the
`php` executable), `PHP_TOOLS_PHPSTAN` (a `phpstan.phar`) and `PHP_TOOLS_CS_FIXER` (a
`php-cs-fixer.phar`) are set (`tests/php/test_real_tools.py`).
`editor_tests/test_php_debug_in_editor.py` uses the first two. `editor_tests/test_php_in_editor.py` colours real
snippets in the real editor; `tests/php/test_real_servers.py` starts the real servers when
they are installed.

## License

[MIT](../LICENSE). Based on untitled3000#10 by bstaniszczak; PHP CS Fixer and PHPStan based on
untitled3000-plugins#19 by bstaniszczak.
