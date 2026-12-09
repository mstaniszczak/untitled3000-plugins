# Changelog — Prettier (`prettier_format`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `prettier_format/vX.Y.Z`.

## [Unreleased]

The first version (0.1.0). Needs Untitled 3000 0.8.1.

### Added

- **Format with Prettier** and format **on save** for JavaScript, TypeScript, CSS, SCSS,
  Less, JSON, HTML, Markdown and YAML files, through prettier's stdin (`--stdin-filepath`):
  the project's configuration and `.prettierignore` apply, one undo step, only the changed
  lines are replaced.
- Runs in trusted folders only (a prettier configuration can be code): the project's own
  prettier (`node_modules/.bin`), else the one on `PATH`. `extra_args` and `tool_path` are
  machine settings.
- In a WSL project prettier runs inside the distribution (the project's
  `node_modules/.bin`, then its `PATH`); it is never fetched with `uvx`.
