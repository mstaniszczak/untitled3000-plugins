# Changelog — PHP, Twig and dotenv (`php`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `php/vX.Y.Z`.

## [Unreleased]

### Added

- The first part of the PHP language pack for editor 0.10.0 (plugin API 1.8.0), based on
  untitled3000#10 by bstaniszczak: the languages `php`, `twig` and `dotenv` (file names,
  `<?php` / `php` shebang detection, comments, `$` as a word character) and their colours
  (Scintilla's HTML lexer for PHP inside HTML and for files without a closing tag, and for
  Twig; the properties lexer for `.env`).
- Language servers: `intelephense` (on), `phpactor` (off; trusted folders only, the
  project's `vendor/bin` first) and `twiggy` (on; `framework` is `ignore` in an untrusted
  folder). Install hints; nothing is installed for you.
- Settings `php.intelephense.*` and `php.twiggy.*`.
- Not yet: outline, go to definition without a server, Xdebug.
