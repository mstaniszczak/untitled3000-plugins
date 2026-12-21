# C / C++ (`cpp`)

C and C++ support for [Untitled 3000](https://github.com/mstaniszczak/untitled3000), as a
language pack. Until editor 0.9 this was built into the editor; from **0.10.0** it is this
plugin, with the same features, ids and settings (the old setting keys still work).

C and C++ files (`.c`, `.cpp`, `.cc`, `.cxx`, `.h`, `.hpp`, `.ino` …) get:

- **colours** (one language, `cpp`, as before: per-syntax settings in `"syntax": {"cpp":
  …}` keep working; `.c` files are announced to clangd as C);
- **code intelligence** from **clangd** (LLVM's language server): problems as you type,
  completion, hover, go to definition / declaration, references, rename, formatting
  (clang-format), quick fixes, the Outline pane and `@` / `#` symbols — everything described
  in [Code intelligence](https://github.com/mstaniszczak/untitled3000/blob/main/docs/user/language-servers.md);
- **Switch Header / Source** — **Alt+O** (*Code* menu);
- **debugging** with **lldb-dap** (LLVM's debugger) through the usual debugger UI
  ([Debugging](https://github.com/mstaniszczak/untitled3000/blob/main/docs/user/debugging.md)): breakpoints (conditions, hit counts, logpoints), stepping,
  variables, watches, the Debug Console, attaching to a running program; **gdb** (14 or
  newer) can be used instead.

## Requirements

- **Untitled 3000 0.10.0 or newer** (plugin API 1.8.0: language packs).
- The plugin itself uses only the Python standard library and the editor's plugin API.

## Install

**Plugins: Install from URL…** with
`https://github.com/mstaniszczak/untitled3000-plugins path:cpp` (the newest `cpp/vX.Y.Z`
tag), or put the folder into the editor's plugins folder. When you open a C / C++ file
without it, the editor offers it.

## Tools

Nothing is installed for you. Install **LLVM** (the official Windows installer puts
`clangd.exe`, `clang-format.exe` and `lldb-dap.exe` into `C:\Program Files\LLVM\bin`; the
editor looks there even when it is not on `PATH`; macOS: Homebrew `llvm` or Xcode; Linux:
the `clangd` / `lldb` packages).

## Quick start with CMake

1. Let CMake write the compilation database — clangd needs it to know your include folders,
   defines and language standard:

   ```
   cmake -S . -B build -G Ninja -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DCMAKE_BUILD_TYPE=Debug
   cmake --build build
   ```

   (or put `set(CMAKE_EXPORT_COMPILE_COMMANDS ON)` into `CMakeLists.txt`). With the Visual
   Studio generator there is no `compile_commands.json`: use Ninja (or "NMake Makefiles"
   from a *Developer Command Prompt*).
2. Open the project folder and a `.cpp` file. The status bar shows clangd starting; after a
   moment problems are underlined and completion works. clangd indexes the whole project in
   the background (go to definition / references also find files that are not open); the
   index is kept in `.cache/clangd/` in the project — add `.cache/` to `.gitignore`.
3. Click the margin left of a line number (or **F9**) to set a breakpoint, press **F5** and
   pick **C++: Launch program (lldb-dap)**; it asks for the program to debug (the newest
   program under `build/` is suggested). **Debug → Open launch.json** creates a
   `.untitled/launch.json` with C++ configurations to edit instead.

## Where clangd finds `compile_commands.json`

clangd itself looks next to each file, in its parent folders and in their `build/`
subfolder. The editor additionally finds the newest one in `build/<anything>/`,
`out/build/<preset>/` (Visual Studio's CMake presets), `cmake-build-*/` (CLion),
`builddir/` (Meson) and passes it with `--compile-commands-dir`. To pick one yourself, set
`cpp.clangd.compile_commands_dir` (relative to the project), best per project in
`.untitled/project.json`:

```jsonc
{"settings": {"cpp.clangd.compile_commands_dir": "build/debug"}}
```

Files that are not in the database (a new file before CMake runs again, a single test file)
are compiled with `cpp.clangd.fallback_flags`, e.g. `["-std=c++20", "-Iinclude"]`. A
`compile_flags.txt` (one flag per line) in the project works too. Per-folder clangd options
(extra flags, removed flags, diagnostics) go into a `.clangd` file — see
[clangd's configuration](https://clangd.llvm.org/config).

## ESP32 / cross compilers (ESP-IDF, ARM)

`idf.py build` writes `build/compile_commands.json` (clangd finds it). The compiler in it is
`xtensa-esp32-elf-gcc`, which clangd does not run unless you allow it — then it asks that
compiler for its system include folders:

```jsonc
// .untitled/project.json of the ESP-IDF project
{"settings": {"cpp.clangd.query_driver": ["**/xtensa-esp32*-elf-*", "**/riscv32-esp-elf-*"]}}
```

GCC-only flags that clang does not know (`-mlongcalls`, `-fstrict-volatile-bitfields` …)
become errors; remove them in a `.clangd` file in the project root:

```yaml
CompileFlags:
  Remove: [-mlongcalls, -fstrict-volatile-bitfields, -fno-tree-switch-conversion, -mtext-section-literals]
```

(Espressif also ships its own clangd build with `idf.py -B build-clang -D IDF_TOOLCHAIN=clang
reconfigure`; point `cpp.clangd.path` at it if you use that.)

## Settings

All under `cpp` (**Preferences → Settings**, or `settings.jsonc`; per project in
`.untitled/project.json` `"settings"`). The keys of editor 0.9 and older still work as
**aliases** (Settings Problems names the new key): a value you set for the old key is used
until you set the new one.

| Setting | Was | Default | |
|---|---|---|---|
| `cpp.clangd.path` | `lsp.clangd.path` | `""` | clangd executable (e.g. a newer one, or Espressif's) |
| `cpp.clangd.compile_commands_dir` | `lsp.clangd.compile_commands_dir` | `""` | folder with `compile_commands.json` (see above) |
| `cpp.clangd.query_driver` | `lsp.clangd.query_driver` | `[]` | compilers clangd may run (cross compilers) |
| `cpp.clangd.background_index` | `lsp.clangd.background_index` | `true` | index the whole project |
| `cpp.clangd.header_insertion` | `lsp.clangd.header_insertion` | `"never"` | `"iwyu"`: completing a symbol also adds its `#include` |
| `cpp.clangd.clang_tidy` | `lsp.clangd.clang_tidy` | `false` | also show clang-tidy warnings (configured in `.clang-tidy`) |
| `cpp.clangd.fallback_flags` | `lsp.clangd.fallback_flags` | `[]` | flags for files outside the database |
| `cpp.clangd.args` | `lsp.clangd.args` | `[]` | more clangd arguments, e.g. `["--log=verbose"]` |
| `cpp.debug.lldb_dap_path` | `debug.lldb_dap_path` | `""` | lldb-dap executable; empty = `PATH`, then the LLVM install folder |
| `cpp.debug.lldb_python_dir` | `debug.lldb_python_dir` | `""` | Windows: the folder with the `python3XY.dll` lldb needs |
| `cpp.debug.gdb_path` | `debug.gdb_path` | `""` | gdb executable (e.g. a cross gdb) |

`cpp.clangd.path`, `.args`, `.query_driver` and the three `cpp.debug.*` paths name programs:
a project's `.untitled/project.json` sets them only in a [trusted
folder](https://github.com/mstaniszczak/untitled3000/blob/main/docs/user/settings.md#trusted-folders).

The clangd settings change clangd's command line, so clangd restarts when you change one
(any `cpp.*` setting restarts it). The server entry itself is still `lsp.servers.clangd`
(turn it off with `"enabled": false`; a `command` you set there is kept and the settings
above are added to it). clangd also runs in folders you have not trusted, as before: it
only reads the project's files there, and the programs it may run are your own settings.
Formatting uses the project's `.clang-format` file (LLVM style without one): **LSP: Format
Document** asks clangd, **Format: Format File** runs the pack's `clang-format` formatter
(not on save unless you set `"format": {"formatters": {"clang-format": {"on_save": true}}}`).
Unlike clangd, the formatter is not looked up in the LLVM install folders: `clang-format`
must be on `PATH`, or set `format.formatters.clang-format.command` to its full path
(`["C:/Program Files/LLVM/bin/clang-format.exe", "--assume-filename=${file}"]`). Like
every formatter it runs only for files of a trusted folder; clangd's formatting works in
any folder.

**Your own clangd entry under another name** (`"lsp": {"servers": {"clangd18": {"command":
["clangd-18"], …}}}`) gets none of the above (no flags from the settings, no
`compile_commands.json` search, no LLVM folders): put the flags into its `command`, or
change the `clangd` entry instead (`"lsp.servers.clangd.command": ["clangd-18"]`).

## Switch Header / Source (Alt+O)

**C++: Switch Header / Source** (`cpp.switch_header_source`, *Code* menu) opens
`geometry.h` from `geometry.cpp` and back. clangd answers first (it knows which header
declares what the source defines); without clangd the editor looks for a file of the same
name next to it, then in the paired folder (`include/` ↔ `src/`).

## Debugging

Launch configurations in `.untitled/launch.json` with `"type": "lldb-dap"`:

```jsonc
{
  "configurations": [
    {
      "name": "C++: Launch program (lldb-dap)",
      "type": "lldb-dap",
      "request": "launch",
      "program": "${workspaceFolder}/build/hello.exe", // ".exe" may be left out on Windows
      "args": ["--verbose"],
      "cwd": "${workspaceFolder}",
      "env": {"MY_VAR": "1", "REMOVE_ME": null},
      "build": "cmake --build build", // run first; a failed build stops here
      // "stopOnEntry": true,
      // "initCommands": ["settings set target.max-children-count 512"], // lldb commands
    },
    {
      "name": "C++: Attach to process (lldb-dap)",
      "type": "lldb-dap",
      "request": "attach",
      "pid": "${input:pid}", // asked when it starts
    },
  ],
  "inputs": [{"id": "pid", "description": "Process id to attach to"}],
}
```

- **`build`**: a command line (run by the shell, `cmd.exe` on Windows) or a list
  `["ninja", "-C", "build"]`. It runs before every start of that configuration in its `cwd`,
  its output appears in the Debug Console, and the debugger only starts when it succeeds.
  **Shift+F5** while it builds stops the build. In a command line, the value of a variable
  such as `${file}` is quoted for the shell, so a file named `a & b.c` stays one argument
  (`"cc ${file}"` and `"cc \"${file}\""` both work); a value cmd.exe cannot carry (one
  with a double quote) stops the start with a message — use the list form for it.
- **Compile with debug information and without optimisation**: `-g -O0` (CMake
  `-DCMAKE_BUILD_TYPE=Debug`), MSVC `/Zi /Od`. On Windows both PDB (the default of MSVC,
  clang-cl and clang) and DWARF (`clang++ -g -gdwarf -fuse-ld=lld`) work; prefer PDB — the C
  runtime's own frames are named in the Call Stack only with PDB.
- **Debug Console**: expressions are evaluated by lldb (`total + p.x`, `label`); an lldb
  command needs a backtick first: `` `bt ``, `` `frame variable -R v ``,
  `` `parray 3 v._Mypair._Myval2._Myfirst ``.
- **Exception breakpoints** (Breakpoints pane): *C++ Throw* / *C++ Catch*.
- Any other lldb-dap option (`initCommands`, `preRunCommands`, `sourceMap`, `waitFor` …)
  can be added to the configuration; it is passed on unchanged.

### Notes on launch configurations

- Relative `program` and `cwd` paths start at the project folder (`program` at `cwd` when
  that is set); without a project, at the folder of the file you have open. Without either,
  give the full path (or `${fileDirname}/…`).
- Problems in a configuration (`"args"` not a list, a `"pid"` that is not a number …) are
  reported when it starts, not when `launch.json` is read.
- The picker offers the C++ configurations when the project looks like a C / C++ project
  (`CMakeLists.txt`, `meson.build`, a compilation database, `.clangd`, or C / C++ sources in
  the root, `src/` or `main/`) or the active tab is a C / C++ file; it asks for the program
  (the newest program under `build/` is suggested).

### lldb-dap on Windows needs Python 3.10

LLVM's Windows lldb is linked against **`python310.dll`** (LLVM 21): without it lldb-dap does
not start. The editor looks on `PATH`, in the python.org install folders
(`%LOCALAPPDATA%\Programs\Python\Python310`, `C:\Program Files\Python310`) and in uv / pyenv-win
managed Pythons, and adds the folder it finds for the debugger only. If there is none, the
Debug Console says so: install **Python 3.10 (64-bit)** from python.org, or set
`cpp.debug.lldb_python_dir` to a folder that contains `python310.dll`. Nothing else uses it.

### Known limits (lldb with the MSVC standard library)

Programs built for Windows (MSVC, clang-cl, or clang's default MSVC target) use Microsoft's
standard library: `std::string` is shown as text, but **`std::vector` / `std::map` show
`size=0` and no elements** (lldb 21 has no formatter for them), and calling member
functions such as `v.size()` in the console fails. Look at the raw members instead
(`v._Mypair._Myval2._Myfirst[1]`, or `` `parray 3 v._Mypair._Myval2._Myfirst ``).
`pts[1]` on a vector fails with "ambiguous operator" for the same reason.

### gdb

`"type": "gdb"` uses GDB's own debug adapter (`gdb --interpreter=dap`, **GDB 14 or newer**,
built with Python), found via `cpp.debug.gdb_path`, `"debuggerPath"` in the configuration or
`gdb` on `PATH`. The same keys work (`program`, `args`, `cwd`, `env`, `stopOnEntry`,
`pid`); for a remote target (gdbserver, OpenOCD) use `"request": "attach"` with
`"target"`:

```jsonc
{
  "name": "ESP32: attach over OpenOCD (gdb)",
  "type": "gdb",
  "request": "attach",
  "debuggerPath": "xtensa-esp32-elf-gdb", // the ESP-IDF tools' gdb
  "program": "${workspaceFolder}/build/app.elf",
  "target": "localhost:3333", // "target remote" after OpenOCD is running
}
```

The gdb adapter has not been tried with a real gdb yet (there is none on the development
machine); treat it as experimental. On Windows lldb-dap is the tested one.

## Notes for developers

Moved here from the editor's developer guide with the code (0.10.0).

**Python DLL (Windows).** LLVM's Windows `liblldb.dll` imports `python310.dll` (LLVM 21.1.4;
the version changes with LLVM releases) — without it `lldb-dap.exe` exits with
0xC0000135 before speaking DAP (bash: "error while loading shared libraries"). The start hook
reads `liblldb.dll`'s PE import table (`toolchain.pe_imports`, headers + import
directory only), then looks for the DLL: `cpp.debug.lldb_python_dir` (only
there when set) → `PATH` (nothing to do) → `%LOCALAPPDATA%/Programs/Python/Python3XY`,
`%ProgramFiles%/Python3XY` (not `C:/Python3XY`: any user can create a folder at the root of `C:`), uv-managed `%APPDATA%/uv/python/cpython-3.XY.*`,
pyenv-win, Scoop. Found → prepended to the adapter's `PATH`, and `PYTHONHOME` is set when the
folder is a regular install (`Lib/os.py`; an embeddable one with `python3XY._pth` finds its
zip itself). Not found → a `HookError` naming the DLL and the setting. Verified with an
embeddable 3.10; a python.org 3.10 install is the documented route for users.

**Debug info on Windows** (verified with lldb-dap 21.1.4, all stop at line breakpoints,
show locals / struct children / `std::string`, evaluate, step, exit code):

| Build | Debug info | Notes |
|---|---|---|
| `clang++ -g -O0` (MSVC target, link.exe) | CodeView → PDB | CMake + Ninja + clang default (`-g -Xclang -gcodeview`); CRT frames named |
| `clang-cl /Z7 /Od` | PDB | same |
| `cl /Zi /Od /EHsc` (MSVC) | PDB | same; lldb's native PDB reader handles MSVC PDBs |
| `clang++ -g -gdwarf -O0 -fuse-ld=lld` | DWARF in the PE | works, has column info; CRT frames without names (no DWARF for them) |

Limits seen with the MSVC STL (lldb 21 has no formatters for it beyond `std::string`):
`std::vector` shows `size=0` and no children, member calls (`v.size()`) fail ("couldn't look
up symbols"), `pts[1]` is an "ambiguous operator[]"; raw members work
(`v._Mypair._Myval2._Myfirst[1]`, `` `parray 3 … ``). Evaluating some expressions prints
NativePDB "does not have a complete definition" warnings as `important` output. Program
output arrives as `console` output events (no `runInTerminal`). lldb's `repl` evaluation
treats a leading backtick as an lldb command (`` `bt ``). lldb-dap 21 **ignores `noDebug`**
(Run Without Debugging still stopped at breakpoints), so `DebugSession` sends no
breakpoints, function breakpoints or exception filters at all when the launch arguments
have `noDebug` (for every adapter: debugpy needs none either).

## Tests

- `tests/cpp/`: the hooks, the project and toolchain helpers, the command and the manifest,
  with fakes. They run with `uv run pytest`.
- `editor_tests/test_cpp_real_tools.py`: the hooks inside the editor's LSP and debug
  services against the real clangd and lldb-dap, without windows (skipped without the
  tools; on Windows lldb-dap needs its Python DLL, see above, or `U3K_TEST_LLDB_PYTHON_DIR`).
  `editor_tests/test_cpp_in_editor.py`: the pack in the running editor (GUI). Both run from
  an editor checkout with editor 0.10.0:

  ```
  cd <editor checkout>
  uv run python -m pytest -p tests.conftest -c <this repo>/editor_tests/pytest.ini \
      <this repo>/editor_tests/test_cpp_real_tools.py
  ```
