# Changelog — PHP, Twig and dotenv (`php`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `php/vX.Y.Z`.

## [Unreleased]

## [0.2.0] - 2026-12-23

### Added

- PHP CS Fixer as a formatter of the pack, based on untitled3000-plugins#19 by bstaniszczak:
  *Format: Format File* (and the editor's format on save, off by default for it) formats a PHP
  file with the project's `vendor/bin/php-cs-fixer` (trusted folders; also
  `tools/php-cs-fixer/vendor/bin`), else `php-cs-fixer` on `PATH`, with the project's own
  configuration. One undo step, only the changed lines.
- PHPStan as problems, based on untitled3000-plugins#19 by bstaniszczak: after a save of a PHP file
  in a trusted folder, and by the commands *PHPStan: Analyse File*, *PHPStan: Analyse Project* and
  *PHPStan: Clear Findings*, the findings of the project's `vendor/bin/phpstan` (else `phpstan` on
  `PATH`) are squiggles and rows of the Problems pane. One run at a time per project, a time limit,
  limits on the output. Settings `php.phpstan.on_save`, `.timeout_s`, `.severity`, `.extra_args`,
  `.tool_path`.

### Changed

- The debugger type declares `can_pause: false` (Xdebug cannot interrupt a running script): on editor 0.10.2+ *Pause* is greyed out for PHP sessions; older editors only warn about the unknown key.
- Go to definition texts mention Ctrl+click with the editor setting `editor.ctrl_click` = `definition` (editor 0.10.2+).
- The texts no longer promise "Ctrl+click" for go to definition: it is F12.

## [0.1.0] - 2026-12-23

### Added

- The PHP language pack for editor 0.10.0 (plugin API 1.8.0), based on
  untitled3000#10 by bstaniszczak: the languages `php`, `twig` and `dotenv` (file names,
  `<?php` / `php` shebang detection, comments, `$` as a word character) and their colours
  (Scintilla's HTML lexer for PHP inside HTML and for files without a closing tag, and for
  Twig; the properties lexer for `.env`).
- Language servers: `intelephense` (on), `phpactor` (off; trusted folders only, the
  project's `vendor/bin` first; not on native Windows: it needs PHP's posix extension) and
  `twiggy` (on; always sent its complete settings; `framework` falls back to `ignore`, with a
  note, in an untrusted folder, without PHP or a console, or when the console prints no
  JSON; refused for a single file). Install hints; nothing is installed for you.
- Symfony routes and Twig functions in twiggy need editor 0.10.1 (0.10.0 does not send the
  settings at start).
- Settings `php.intelephense.*` and `php.twiggy.*`.
- Debugging with Xdebug, based on untitled3000#10 by bstaniszczak: the debugger
  type `php` ("PHP (Xdebug)") with the launch configurations *PHP: Current File* and *PHP: Listen
  for Xdebug* (port 9003, `pathMappings`, several requests, containers), a starter `launch.json`
  with a Docker example, breakpoints, conditions, hit counts, logpoints, exception breakpoints,
  stepping, variables, evaluate. The adapter is a Python process of the pack (standard library
  only, started with the editor's `${python}`). Windows first: drive letters, UNC, spaces and
  non-ASCII paths, no console window, PHP and its children end with the session (job object).
- Hardening: packets over 4 MB or with over 100 000 elements, 32 MB of unparsed data at once, non-XML packets, DTDs and connections that do not start with
  `<init>` drop the connection; at most 64 connections; listens on 127.0.0.1 unless `hostname`
  says otherwise; files named by PHP open only inside the project / mapped folders; a busy port
  and a PHP without Xdebug 3 are one-line messages.
- The adapter's probe for Xdebug runs in a quiet environment (no ghost request with `start_with_request=yes`),
  `taskkill` and PHP start by their full paths, requests wait for the breakpoints, a hover never runs code,
  the port is held exclusively on Windows.
- Setting `php.debug.php_executable` (machine). PHP lookup: `runtimeExecutable`, the setting, `PATH`.
- Needs editor 0.10.1 (plugin API 1.9.0); on 0.10.0 the pack runs as before without these:
  - The **outline** of PHP files (Outline pane, Goto Anything `@`, breadcrumb) without a
    server: namespaces, classes, interfaces, traits, enums, methods, properties, constants,
    functions with visibility, types and signatures; PHP 8.4 syntax; shown before the
    language server's symbols. Based on untitled3000#10 by bstaniszczak.
  - **Go to definition** without a server for PHP and Twig, asked only when the language
    server found nothing: classes (also in `vendor/`, found through Composer), members,
    functions, constants, variables, and in markup CSS classes / ids, JavaScript handlers and
    `href` / `src` files. Reads the editor's file list and unsaved tabs, never runs PHP, never
    reads outside the project (a Composer path repository linked in from elsewhere is
    outside: no answer); keeps at most about 8 million characters, frees them after 60 idle
    seconds and when the editor no longer has the folder open; stops at a deadline.
    At most 60 places are listed, however often a name is declared.
    Setting `php.builtin_definitions` (default on).

[0.2.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/php/v0.2.0
[0.1.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/php/v0.1.0
