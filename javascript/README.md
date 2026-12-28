# JavaScript and Node.js debugging (`javascript`)

Debugging Node.js (with Jest and Vitest test files), Prettier as a formatter and, on editor 0.10.1,
go to definition across modules without a language server, for [Untitled 3000](https://github.com/mstaniszczak/untitled3000).

Based on [untitled3000#10](https://github.com/mstaniszczak/untitled3000/pull/10) by
[bstaniszczak](https://github.com/bstaniszczak).

## What you get

- **Debugging with Node.js** (F5): *Node.js: Current File* runs the active script under the
  debugger, *Node.js: Attach to Process* connects to a program started with `node --inspect`.
  Breakpoints (conditions, hit counts `5`, `>= 5`, `== 5`, `% 5`, logpoints `x is {x}`), stepping,
  pause, scopes, variables, evaluate, exception breakpoints (uncaught / caught), *Run Without
  Debugging*.
- **Go to definition without a server** (editor 0.10.1): the module an `import` / `require`
  names, imported names (also through `export * from` and `export { a } from`), `ns.member`,
  names declared in the open file, `this.method`. Asked only when the language server found
  nothing; a name that does not resolve gives **no answer** (no look-alike from another file).
  Not followed: `tsconfig` / `jsconfig` `paths`, links that lead out of the project, files over 1 MB.
- **Jest and Vitest** under the debugger (see [Tests under the debugger](#tests-under-the-debugger)).
- **Prettier** as the formatter of JavaScript and TypeScript files (*Format: Format File*): `prettier
  --stdin-filepath <file>`, so Prettier picks the parser from the file name (`.js .mjs .cjs .jsx .ts
  .tsx`) and reads the project's configuration (`.prettierrc`, `prettier.config.js`, `package.json`,
  `.editorconfig`, `.prettierignore`). The project's `node_modules/.bin/prettier` is used first, else
  `prettier` on `PATH`; it runs only in a **trusted** folder (Prettier configuration and plugins are
  code). It is **not run on save** unless you ask: `"format": {"formatters": {"prettier-javascript":
  {"on_save": true}}}` (a project without a Prettier configuration would be reformatted with Prettier's
  defaults on every save). Its name is `prettier-javascript` (the `css` pack's is `prettier-css`: a
  file has exactly one Prettier entry, whichever pack is installed). Nothing is installed for you.
  Based on [untitled3000-plugins#19](https://github.com/mstaniszczak/untitled3000-plugins/pull/19) by
  [bstaniszczak](https://github.com/bstaniszczak).
- The language server for JavaScript and TypeScript is the editor's own `typescript` (this pack
  declares no second one, and no language: the editor's `javascript` syntax covers `.js .mjs .cjs
  .jsx .ts .tsx`). HTML, CSS and JSON servers are not part of this pack.
- **ESLint**: what the project's own ESLint finds, as problems (see [ESLint](#eslint)).

## Requirements

- **Untitled 3000 0.10.0 or newer** (plugin API 1.8.0); go to definition needs 0.10.1 (1.9.0).
- [Node.js](https://nodejs.org) 18 or newer on `PATH`, or its path in `javascript.debug.node_executable`
  (a space in the path is fine) or in the launch key `runtimeExecutable`. Nothing is installed for you.
- The plugin uses only the Python standard library and the editor's plugin API.

## Install

**Plugins: Install from URL…** with
`https://github.com/mstaniszczak/untitled3000-plugins path:javascript`.

## Debugging

```jsonc
{ "name": "Node.js: Current File", "type": "node", "request": "launch",
  "program": "${file}", "args": [], "cwd": "${workspaceFolder}",
  // "runtimeExecutable", "runtimeArgs" (not --inspect: the debugger adds it), "env" (null removes),
  // "stopOnEntry"
}
{ "name": "Node.js: Attach to Process", "type": "node", "request": "attach", "port": 9229
  // "address": "127.0.0.1" (loopback only), "websocketAddress": "ws://127.0.0.1:9229/<id>"
}
```

- **Launch** starts `node --inspect-brk=127.0.0.1:0 --require <pack>/node_preload.js program`;
  the address and the secret token come from the line Node prints, never from anywhere else.
  The preload file only removes the `--inspect…` flag from `process.execArgv`, so that a child
  made with `child_process.fork` is not left waiting for a debugger. In your program
  `process.execArgv` therefore has no `--inspect…` flag but does hold `--require <pack>/node_preload.js`
  (a test of `execArgv` sees it). Black-boxed in the debugger: Node's own `node:` files and that one file.
- **No terminal input**: the program's stdin is empty (it reads end-of-file at once); output
  goes to the Debug Console.
- **Attach** reads the token from `/json/list` of a **loopback** address (`127.x`, `::1`,
  `localhost`); anything else is refused. The attached program keeps running when you stop.
- **Stop** ends Node and everything it started (Windows: `taskkill /T` by its full path and a job
  object; Linux / macOS: the process group of Node). On Linux / macOS a child that started its own
  session (`detached: true`, a daemon) **survives Stop**; on Windows the job object ends it too.
- **Child processes and worker threads are not debugged**: they run normally (a worker, a
  `spawn`ed Node: no breakpoints in them). Only the main thread of the program is stopped.
- **TypeScript** only as Node runs it itself (type stripping keeps the lines). **Source maps are
  not read**: code compiled by a bundler or `tsc` is debugged as generated JavaScript.
- Breakpoints match files by path (Windows: drive letter and name in either case; spaces,
  accents and `( ) ! '` are fine). Links / junctions that make Node report another path are not resolved.
- Messages, each ending the session at once: Node not found, older than 18, a `program` that does
  not exist, `--inspect` in `runtimeArgs`, an `address` that is not loopback, nothing listening on the
  attach port, the inspector port is busy, Node ends before the debugger connects (its last error
  line is shown, e.g. a syntax error).
- Every request to the inspector has a time limit (10 s, an evaluation 60 s); *Pause* or *Stop*
  ends an evaluation that never returns. A `vm` context that ends does not end the session;
  attached, the session ends when the program does.
- **Node.js 22: *Pause* cannot stop a loop that calls no function** (`while (true) { n++; }`):
  Node 22 does not look for the pause request there (Node 20 and 24 do). A loop that calls a
  function, a timer or an `await` is paused as usual; *Stop* always works.
- Not supported: npm scripts as the program, `setVariable`, restart. Test runners: see below.

## Tests under the debugger

Both are offered with the other configurations (**Debug: Select and Start Configuration…**, the
starter `launch.json`). Checked with Jest 30 and Vitest 5 on Windows: a breakpoint in the test and
one in the code it tests both stop.

- **Jest: Current File** runs the open test file with `--runInBand` (no worker processes, which
  this debugger cannot follow) `--runTestsByPath` (the path is not read as a pattern, so a
  Windows path with backslashes is fine) and `--testTimeout=3600000` (an async test held at a
  breakpoint is not failed by Jest's 5 s timeout; `--testTimeout=0` does not switch it off in Jest 30):

  ```jsonc
  { "name": "Jest: Current File", "type": "node", "request": "launch",
    "program": "${workspaceFolder}/node_modules/jest/bin/jest.js",
    "args": ["--runInBand", "--testTimeout=3600000", "--runTestsByPath", "${file}"], "cwd": "${workspaceFolder}" }
  ```

  Jest must be in the project's `node_modules`; in a monorepo point `program` at its real place.
- **Vitest cannot be launched this way**: it runs tests in a child process (or a worker thread,
  `--pool=threads`) even with `--no-file-parallelism`, and this debugger follows only the process
  it started, so breakpoints would never stop. Start Vitest with its own inspector in a terminal
  and **attach** to it:

  ```
  npx vitest run --inspectBrk --no-file-parallelism --testTimeout=0 --hookTimeout=0 path/to/file.test.ts
  ```

  then start **Vitest: Attach to Test Worker** (an attach to port 9229). It stops once at the first
  line (Vitest's own `--inspectBrk` break), then at your breakpoints in the test and the code.
  `--testTimeout=0 --hookTimeout=0` keep a test or a hook (`beforeEach` …) from timing out while you look around (a hook held at a breakpoint for 12 s still passed in Vitest 5.1 without the second flag; it is there for versions that count the time).

## ESLint

In a **trusted** folder the problems the project's own ESLint finds are shown as squiggles and rows of
the **Problems** pane (F8 / Shift+F8), next to the language server's, with the rule's name as the code:

- **when a JavaScript or TypeScript file is opened and after each save** (`javascript.eslint.on_open`, `javascript.eslint.on_save`).
  ESLint reads the file on disk: unsaved edits are not checked, but they move the problems that are shown;
- **by command**: *ESLint: Check File*, *ESLint: Check Project* (every file the configuration does not
  leave out; in a project with a `composer.json` also without `vendor`, `var`, `public/build`,
  `public/bundles` and `public/assets`), *ESLint: Clear Problems*.

What runs is `node_modules/eslint` of the file's folder or the nearest folder above it, up to the
project folder (in a monorepo each package uses its own), with Node.js from `PATH` and the project's
configuration (`eslint.config.*`, or `.eslintrc.*` with ESLint 8). Nothing is installed for you: `npm install --save-dev eslint`. A project without ESLint
or without a configuration for it stays quiet; the commands say what is missing. A broken
configuration is said once in the status bar, with the whole message in the Plugins log. Errors and warnings are
the ones of the configuration. One run at a time per project; checked with ESLint 8.57, 9.39 and 10.17.

ESLint, its configuration and its plugins are code of the project, so nothing runs in a folder
that is not trusted. Not supported: projects inside WSL, Yarn Plug'n'Play (no `node_modules`; name the
program in `tool_path`), fixing problems (`--fix`), files of other types (`.vue`, `.json`).

## Settings

| Setting | Meaning |
|---|---|
| `javascript.debug.node_executable` | the Node the debugger runs scripts with; empty = `node` on `PATH` |
| `javascript.builtin_definitions` | go to definition without a server (default on) |
| `javascript.eslint.on_open` | (default on) check a file when it is opened |
| `javascript.eslint.on_save` | (default on) check a file after each save |
| `javascript.eslint.timeout_s` | (default 60) seconds one run may take |
| `javascript.eslint.extra_args` | more arguments, a list: `["--config", "tools/eslint.config.mjs"]` (a project sets it only in a trusted folder) |
| `javascript.eslint.tool_path` | another ESLint: a script (run with `node`; relative to the project), a program, or a list `["C:/node/node.exe", "<script>"]` (likewise) |

## Tests

`uv run pytest tests/javascript tests/lintkit` (logic only). The real-ESLint test runs with
`LINT_PREFIXES=<folder>` (`npm install --prefix <folder> eslint`; several folders, one per version, separated
like `PATH`). The real-Node tests (`test_real_node.py`) use
`JS_DEBUG_NODE` (the `node` executable) or else `node` from `PATH`, and are skipped without a
Node.js 18 or newer; the in-editor F5 test is `editor_tests/test_javascript_debug_in_editor.py`.
