# Changelog — PHP CS Fixer (`php_cs_fixer_format`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `php_cs_fixer_format/vX.Y.Z`.

## [Unreleased]

The first version (0.1.0). Needs Untitled 3000 0.8.2.

### Added

- **Format with PHP CS Fixer** and format **on save** for PHP files: php-cs-fixer rewrites
  a temporary copy of the buffer (it has no stdin → stdout mode) in the project folder, so
  the project's `.php-cs-fixer.dist.php` applies; one undo step, only the changed lines are
  replaced.
- Runs in trusted folders only (the configuration is PHP code): the project's own
  php-cs-fixer (`vendor/bin`, `tools/php-cs-fixer/vendor/bin`), else the one on `PATH`.
  `extra_args` and `tool_path` are machine settings.
