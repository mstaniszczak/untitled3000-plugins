# Changelog — PHPStan (`phpstan_check`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `phpstan_check/vX.Y.Z`.

## [Unreleased]

The first version (0.1.0). Needs Untitled 3000 0.8.2.

### Added

- PHPStan's findings as diagnostics: for the saved PHP file after each save (`on_save`),
  for the active file (**PHPStan: Analyse File**) and for the whole project (**PHPStan:
  Analyse Project**); **PHPStan: Clear Findings** removes them.
- Runs the project's own PHPStan (`vendor/bin`, else `PATH`) in the project folder, in
  trusted folders only. `extra_args` and `tool_path` are machine settings.
