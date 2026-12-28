# Changelog — CSS, SCSS and Less (`css`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `css/vX.Y.Z`.

## [Unreleased]

### Added

- Stylelint's findings as problems: when a CSS, SCSS or Less file of a trusted folder is opened,
  after each save, and by the commands *Stylelint: Check File*, *Stylelint: Check Project* and *Stylelint: Clear
  Problems*, what the project's own `node_modules/stylelint` finds is shown as squiggles and rows of the
  Problems pane, at the exact place, with the rule's name. One run at a time per project, a time limit, limits on
  the output; quiet in a project without Stylelint or its configuration. Settings `css.stylelint.on_open`,
  `.on_save`, `.timeout_s`, `.extra_args`, `.tool_path`.

## [0.2.0] - 2026-12-23

### Added

- Prettier as a formatter of CSS, SCSS and Less files (*Format: Format File*), named
  `prettier-css`, based on untitled3000-plugins#19 by bstaniszczak: `prettier --stdin-filepath
  <file>`, the project's `node_modules/.bin/prettier` first (trusted folders), else `PATH`; not run
  on save unless `format.formatters.prettier-css.on_save` is set.

### Changed

- The description of the go to definition setting and the README name F12, or Ctrl+click when the
  editor setting `editor.ctrl_click` is `definition` (editor 0.10.2+); by default Ctrl+click adds a
  caret.

## [0.1.0] - 2026-12-23

### Added

- The CSS language pack for editor 0.10.0 (plugin API 1.8.0), based on untitled3000#10 by
  bstaniszczak: the languages `scss` and `less` (extensions, `//` and `/* */` comments, `$` /
  `@` and `-` as word characters) with colours for variables, nesting, `@mixin` / `@include`,
  pseudo-classes and `!important` (Scintilla's CSS lexer in its SCSS and Less modes). CSS itself
  stays the editor's own language.
- The language server `css` (`vscode-css-language-server`, on by default) for CSS, SCSS and Less:
  completion of properties and values, colours, problems, hover, go to definition, references,
  rename, formatting. It is sent its complete settings for the three languages (every lint
  rule, completion and hover options) and its initialization options, with the pack's own
  settings (`css.validate`, `css.provide_formatter`, `css.lint.*`) below the user's
  `lsp.servers.css.settings`. Install hint (`npm install -g vscode-langservers-extracted`);
  nothing is installed for you; works in any folder (it reads no project code).
- With editor 0.10.1 (plugin API 1.9.0): the outline of stylesheets without a server (rules,
  `@media` groups, `@keyframes`, `@mixin`, `@function`, `%placeholder`, Less mixins, variables
  and custom properties; the server's symbols come first) and go to definition without a server
  (`css.builtin_definitions`): `$variable`, `ns.$variable`, `@include`, functions,
  `@extend %placeholder` / `.class`, `var(--x)`, Less `@variable` and `.mixin()`, and the files
  `@use` / `@forward` / `@import` / `url()` name (partials, `index` files, `~package`);
  asked only when the server and everything else found nothing; reads project files only.

### Fixed

- Less `@{var}` interpolation, a `;` inside a Less argument list and an unquoted data URI of any
  length no longer split rules or start comments; the last declaration of a block needs no `;`.
- The outline shows selectors and mixin parameters as written (`input[type="text"]`,
  `.col-#{$i}`, `#{$sel}`).
- Go to definition follows Sass scope (parameters, loop variables, `using ($x)`, local
  variables), accepts `-$gap` / `-@x`, finds several declarations on a line,
  `@extend .a, .b` and `url(my%20file.png)`, never resolves a bare name into a module used with
  a namespace, and is bounded for files with many equal names (results per file, line table,
  budget in every match loop).
- The server's `validProperties` default is a list; a value that is not an object where the
  server expects one in `lsp.servers.css.settings` is ignored with a note.
- The pack activates on CSS files too (CSS is the editor's language).

[0.2.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/css/v0.2.0
[0.1.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/css/v0.1.0
