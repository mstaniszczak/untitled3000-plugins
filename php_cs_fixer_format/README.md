# PHP CS Fixer (`php_cs_fixer_format`)

Formats **PHP** files in [Untitled 3000](https://github.com/mstaniszczak/untitled3000) with
the project's own [PHP CS Fixer](https://cs.symfony.com) — its version and its
`.php-cs-fixer.dist.php` — by command or **on save**.

Needs **Untitled 3000 0.8.2** (the PHP syntax; save participants).

## Install

**Plugins: Install from URL…** with

```
https://github.com/mstaniszczak/untitled3000-plugins#php_cs_fixer_format
```

and php-cs-fixer itself in the project (`composer require --dev friendsofphp/php-cs-fixer`,
or in `tools/php-cs-fixer` as the Symfony documentation installs it) or on `PATH`. The
plugin installs nothing and never downloads php-cs-fixer.

## Use

* **Format with PHP CS Fixer** (command palette) formats the active file: the buffer,
  unsaved edits included. One undo step; only the changed lines are replaced, the carets
  stay.
* **On save**: `"php_cs_fixer_format": {"on_save": true}` in `settings.jsonc`, or for one
  project in `.untitled/project.json` (`"settings"`). Off by default. A failure (no
  php-cs-fixer, a syntax error, a timeout) never blocks the save: the file is saved as it is
  and the status bar says why.

php-cs-fixer cannot write a fixed file to its output, so the plugin gives it a temporary
copy of the buffer (same file name, in the system's temporary folder), runs
`php-cs-fixer fix --using-cache=no <copy>` **in the project folder** and reads the copy
back. The rules are those of the project's `.php-cs-fixer.php` / `.php-cs-fixer.dist.php`
(without one: php-cs-fixer's default rule set). The configuration's *finder* does not apply
to the copy — a file the finder excludes is formatted too when you ask for it.

## Trusted folders only

`.php-cs-fixer.php` is PHP code that php-cs-fixer runs. The plugin therefore formats only in
a **trusted folder** (*Project: Trust This Folder*); elsewhere it does nothing and says so.

## Which php-cs-fixer

1. `php_cs_fixer_format.tool_path`, when set;
2. the project's `vendor/bin/php-cs-fixer`, then `tools/php-cs-fixer/vendor/bin/php-cs-fixer`;
3. `php-cs-fixer` on `PATH`.

Files of a project inside WSL are not formatted yet.

## Settings

| Setting | Default | |
|---|---|---|
| `on_save` | `false` | format before each save |
| `timeout_s` | `10` | seconds php-cs-fixer may run |
| `extra_args` | `[]` | extra arguments of `php-cs-fixer fix`, e.g. `["--rules=@Symfony"]`, `["--config", "tools/.php-cs-fixer.php"]` (machine setting) |
| `tool_path` | `""` | the php-cs-fixer to run: a path, a command, or a list such as `["php", "php-cs-fixer.phar"]` (machine setting) |

php-cs-fixer refuses PHP versions it does not know yet; it says so in the status bar. Its
own answer is the environment variable `PHP_CS_FIXER_IGNORE_ENV=1`.
