# PHPStan (`phpstan_check`)

Shows what the project's own [PHPStan](https://phpstan.org) finds as **diagnostics** in
[Untitled 3000](https://github.com/mstaniszczak/untitled3000): squiggles in the editor, the
message on hover, rows in the Problems pane — like a language server's.

Needs **Untitled 3000 0.8.2** (the PHP syntax; plugin diagnostics).

## Install

**Plugins: Install from URL…** with

```
https://github.com/mstaniszczak/untitled3000-plugins#phpstan_check
```

and PHPStan itself in the project (`composer require --dev phpstan/phpstan`) or on `PATH`.
The plugin installs nothing and never downloads PHPStan.

## Use

* **After each save** of a PHP file of the project, PHPStan analyses that file (setting
  `on_save`, on by default) and its findings replace the file's earlier ones.
* **PHPStan: Analyse File** does the same for the active file, **PHPStan: Analyse Project**
  analyses the paths of the project's configuration and fills the Problems pane.
* **PHPStan: Clear Findings** removes them all.

PHPStan runs as `phpstan analyse --error-format=json --no-progress --no-interaction [file]`
**in the project folder**, so the project's `phpstan.neon` / `phpstan.neon.dist` /
`phpstan.dist.neon` (level, extensions, ignored errors, baseline) applies. It reads the files
on disk: unsaved edits are not analysed. A finding's identifier (`argument.type` …) is its
code, a tip is shown under the message.

## Trusted folders only

PHPStan loads the project's code (its autoloader, bootstrap files, extensions). The plugin
therefore runs it only in a **trusted folder** (*Project: Trust This Folder*).

## Which PHPStan

1. `phpstan_check.tool_path`, when set;
2. the project's `vendor/bin/phpstan`;
3. `phpstan` on `PATH`.

Projects inside WSL are not analysed yet. For PHP in a container set `tool_path` to a
command that runs PHPStan there — the paths in its report must then be the paths the editor
sees (the same mount point), or relative to the project.

## Settings

| Setting | Default | |
|---|---|---|
| `on_save` | `true` | analyse a PHP file after each save |
| `timeout_s` | `60` | seconds one run may take |
| `severity` | `"warning"` | how findings are shown: `"error"`, `"warning"`, `"info"`, `"hint"` |
| `extra_args` | `[]` | extra arguments of `phpstan analyse`, e.g. `["--memory-limit=1G"]` (machine setting) |
| `tool_path` | `""` | the phpstan to run: a path, a command, or a list such as `["php", "phpstan.phar"]` (machine setting) |
