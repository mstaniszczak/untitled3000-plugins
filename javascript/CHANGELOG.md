# Changelog — JavaScript and Node.js debugging (`javascript`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `javascript/vX.Y.Z`.

## [Unreleased]

### Added

- ESLint's findings as problems: when a JavaScript or TypeScript file of a trusted folder is opened,
  after each save, and by the commands *ESLint: Check File*, *ESLint: Check Project* and *ESLint: Clear
  Problems*, what the project's own `node_modules/eslint` finds is shown as squiggles and rows of the
  Problems pane, at the exact place, with the rule's name. One run at a time per project, a time limit, limits on
  the output; quiet in a project without ESLint or its configuration. Settings `javascript.eslint.on_open`,
  `.on_save`, `.timeout_s`, `.extra_args`, `.tool_path`.

## [0.2.0] - 2026-12-23

### Added

- Prettier as a formatter of JavaScript and TypeScript files (*Format: Format File*), named
  `prettier-javascript`, based on untitled3000-plugins#19 by bstaniszczak: `prettier
  --stdin-filepath <file>`, the project's `node_modules/.bin/prettier` first (trusted folders), else
  `PATH`; not run on save unless `format.formatters.prettier-javascript.on_save` is set.
- Launch configuration *Jest: Current File* (`jest.js --runInBand --testTimeout=3600000 --runTestsByPath ${file}`) and the
  attach configuration *Vitest: Attach to Test Worker* (start `vitest run --inspectBrk
  --no-file-parallelism --testTimeout=0 --hookTimeout=0` in a terminal first), also in the starter `launch.json`. Breakpoints in a
  test and in the code it tests were checked with Jest 30 and Vitest 5.

### Changed

- The description of the go to definition setting names F12 (or Ctrl+click with editor 0.10.2+ and
  `editor.ctrl_click` set to `definition`): by default in the editor Ctrl+click adds a
  caret.

## [0.1.0] - 2026-12-23

### Added

- The first version, based on untitled3000#10 by bstaniszczak, for editor 0.10.0 (plugin API
  1.8.0): the debugger type `node` ("Node.js") with the launch configurations *Node.js: Current
  File* and *Node.js: Attach to Process* and a starter `launch.json`: breakpoints with
  conditions, hit counts (`N`, `>= N`, `== N`, `% N`) and logpoints, stepping, pause, scopes and
  variables, evaluate (a hover never runs code that changes something), exception breakpoints,
  *Run Without Debugging*. The adapter is a Python process of the pack (standard library only,
  started with the editor's `${python}`).
- The inspector is reached over loopback only: the address with its token comes from the Node the
  adapter started, or from the loopback address in an attach configuration. The WebSocket
  handshake and every frame are checked, sizes are limited.
- Stop ends Node and the whole process tree. Child processes (`fork`, `spawn`) and workers are
  not debugged; a forked child does not wait for a debugger.
- A missing or too old Node (18 or newer is needed), a bad `address` or `port`, a busy inspector
  port, a program that ends before the debugger connects: one message, the session ends at once.
- Setting `javascript.debug.node_executable`.
- With editor 0.10.1 (plugin API 1.9.0): go to definition without a language server, only where
  the editor's own server found nothing: an import path, imported names (re-exports and
  `exports.name =` followed), `namespace.member`, names declared in the open file. A name that
  does not resolve gives no answer. Setting `javascript.builtin_definitions`.
- Review fixes: a breakpoint on the first line of the entry script stops; a `vm` context that
  ends no longer closes the debugger; attaching to an `--inspect-brk` process lets it run;
  malformed inspector messages are dropped; every request has a time limit; a grandchild holding
  the pipes does not delay the end; `next` does not stop in `node:` files; `module.exports = {…}`
  and `require('./x').name` in go to definition; many equal names give at most 20 answers.

[0.2.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/javascript/v0.2.0
[0.1.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/javascript/v0.1.0
