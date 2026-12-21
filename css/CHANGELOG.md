# Changelog — CSS, SCSS and Less (`css`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `css/vX.Y.Z`.

## [Unreleased]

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
