# Changelog — C / C++ (`cpp`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `cpp/vX.Y.Z`.

## [Unreleased]

## [0.1.0] - 2026-12-21

### Added

- The first version: the C / C++ support Untitled 3000 had built in until 0.9, as a
  language pack for editor 0.10.0 (plugin API 1.8.0) — the same language id (`cpp`), server
  name (`clangd`) and debugger types (`lldb-dap`, `gdb`), so `lsp.servers.clangd` entries,
  `"syntax": {"cpp": …}` sections and `launch.json` files keep working.
- Colours (Scintilla's C++ lexer, the editor's keywords and styles); `//` and `/* */`
  comments; `.c` files announced to clangd as C.
- clangd with the settings `cpp.clangd.*` (aliases of the editor's `lsp.clangd.*`):
  `--background-index`, `--header-insertion`, `--clang-tidy`, `--query-driver`,
  `--compile-commands-dir` (relative to the project, or found in `build/*`, `out/build/*`,
  `cmake-build-*`, `builddir` …), more arguments, `fallbackFlags`; clangd looked up in
  LLVM's install folders after `PATH`. It runs in untrusted folders as before.
- **C++: Switch Header / Source** (`cpp.switch_header_source`, Alt+O, *Code* menu; alias of
  the editor's `lsp.switch_header_source`).
- Debugging with `lldb-dap` and `gdb` (settings `cpp.debug.*`, aliases of `debug.*`): the
  adapter from `"debuggerPath"`, the settings, `PATH` or LLVM's folders; `.exe` added to
  `program` on Windows; `pid` as a number; `stopOnEntry` from `debug.stop_on_entry`;
  `"env": {"NAME": null}` removes a variable; lldb-dap's Python DLL on Windows; the C++
  launch templates (the program the project builds suggested) and the commented starter
  `launch.json` (with the ESP32 / OpenOCD gdb example).
- Relative `program` / `cwd` without a project start at the active file's folder.
- A `clang-format` formatter for **Format: Format File** (new with editor 0.10; not on save
  by default). It is found on `PATH` (not in LLVM's folders: formatters have no search
  folders) or through `format.formatters.clang-format.command`.

[0.1.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/cpp/v0.1.0
