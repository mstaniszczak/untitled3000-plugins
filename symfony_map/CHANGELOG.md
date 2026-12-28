# Changelog - Symfony Map (`symfony_map`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `symfony_map/vX.Y.Z`.

## [Unreleased]

### Added

- The **service container**: go to definition, hover and completion for service ids and parameters
  in `config/*.yaml`, PHP strings and `parameter('...')` in Twig (a function applications add
  themselves), and for class names in YAML (also in `vendor/`); the command
  *Symfony: Go to Service…*.
- **Autowiring**: hovering an injected `$variable` (or `$this->variable`) tells which service
  Symfony passes and why; *Symfony: Show Autowiring…* lists it for the whole class. Read from
  the source (YAML, `resource` / `exclude`, `bind`, `#[Autowire]`, `#[Target]`, `#[AsAlias]`,
  `#[AsDecorator]`, the only implementation of an interface); in a trusted folder these two
  commands ask `bin/console debug:container`, which also knows the bundles' services.
- **Environment variables**: go to the `.env` files that set one, hover (secrets, values of
  `*.local` files and passwords in URLs are not shown), completion, and *Symfony: Uses of an
  Environment Variable…*.
- The plugin also wakes on YAML and `.env` files.

## [0.2.0] - 2026-12-23

### Changed

- The README names F12 for go to definition, or Ctrl+click when the editor setting
  `editor.ctrl_click` is `definition` (editor 0.10.2+); by default Ctrl+click adds a caret.
- The Routes pane asks for a first width of 360 (`"width"` in `contributes.tree_views`, plugin API
  1.10.0): on editor 0.10.2+ it opens in its own column about 360 wide; a layout saved earlier wins
  (*View: Reset Pane Layout* applies the width). Older editors ignore the key.

## [0.1.0] - 2026-12-23

### Added

- The plugin, based on untitled3000-plugins#19 by bstaniszczak, for editor 0.10.1 (plugin
  API 1.9.0): go to definition for route names, templates, bundle templates (`@Bundle/...`),
  the project's Twig functions / filters / tests, translation keys and Stimulus controllers;
  hover and completion for route and template names; the *Symfony Routes* pane; *Go to Route*,
  *Uses of This Template*, *Show Entity Diagram*, *Run Console Command*, *Refresh*; settings
  `live`, `php`, `console`, `timeout`, `command_timeout`.

### Changed (against the pull request)

- Command ids are `symfony_map.*` (they were `symfony.*`).
- The project's files are the editor's own list (`ctx.project_files()`); nothing walks the
  disk. Only route names are a normal definition provider; the rest is a *fallback* one, so
  it never sits next to a language server's answer or the `php` pack's.
- `bin/console` runs only in a trusted folder and only for the Routes pane, *Go to Route*
  and the command picker - never on a hover, completion or go to definition. The PHP is found
  without a search in the current folder, the process tree is ended on a time-out and the
  output is bounded. `php` as a string is one program (a path with spaces is fine).
- Blocks, macros, PHP classes and Twig extensions in `vendor/` are left to the language
  servers; a file outside the project folder (a link, a `composer.json` that points away) is
  never read; searches have a budget and stop when the editor cancels them.
- The static reading of the whole project has a budget (30 s, and it stops when the editor
  cancels it); what is kept for lookups is freed by one reused timer after two idle minutes.
- Static routes join a class prefix and a path as Symfony does (`/admin/post` + `/` is
  `/admin/post/`) and read `{id:post}` as `{id}`, so they equal the console's.

[0.2.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/symfony_map/v0.2.0
[0.1.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/symfony_map/v0.1.0
