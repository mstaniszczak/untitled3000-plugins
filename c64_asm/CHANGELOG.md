# Changelog — C64 Studio (`c64_asm`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `c64_asm/vX.Y.Z`.

## [Unreleased]

## [0.5.0] - 2026-12-30

### Changed
- Needs editor **0.11.0** (was 0.5.0): the plugin declares `"api": 2` and moves to the new
  Plugin API spellings, so it no longer loads on older editors; use the previous release there.
  Nothing else changes for users.

## [0.4.0] - 2026-12-03

### Added

- **Commodore BASIC V2** in `.bas` files (petcat's text form; `c64_asm.basic_files` picks
  which `.bas` files: `auto` = a folder with other C64 files, or a `{clr}`-style control
  code in the file). Colours, hovers (keywords with their tokens, control codes, the memory
  map after POKE / PEEK / SYS / WAIT, the assembly label at a SYS address from the build
  folder's VICE labels), completion of keywords and control code names, F12 to a jump
  target, **C64: Find BASIC References** (Shift+F12), **C64: Go to BASIC Line**, and
  diagnostics: missing targets, duplicate / out-of-order / missing line numbers, numbers
  over 63999, lines over 80 characters or 255 bytes, variables that collide in their first
  two letters, keywords inside names, unknown control codes.
- A pure-Python BASIC tokenizer (the BASIC ROM's CRUNCH rules; bytes equal to `petcat -w2`
  except where petcat differs from the C64), the build into `build/<name>.prg` at `$0801`,
  and `petcat` as an option (`c64_asm.basic_tokenizer`, `c64_asm.petcat`: user settings
  only, `"scope": "machine"`). **C64: Open BASIC PRG as Listing** detokenizes a `.prg`.
- **C64: Renumber BASIC**: start and step from a dialog (or the command's arguments), every
  GOTO / GOSUB / THEN / ON … GOTO / RUN / LIST / GO TO target renumbered, one undo.
- Debugging BASIC in VICE: F9 breakpoints on BASIC lines (VICE checkpoints on the ROM's
  line loop with a CURLIN condition), F10 / F11 to the next BASIC line, the line being run
  lit up, a stop on BASIC errors with the error's name, and the BASIC variables (floats,
  integers, strings, arrays) in the C64 Debug pane. The backend gained `basic_breakpoints`,
  `basic_step` and `basic_memory`; the VICE client `set_condition`.
- **Structured BASIC** in `.sbas` files: no line numbers; `name:` labels for GOTO / GOSUB /
  THEN / ON … GOTO / RUN; free indentation, `'` comments, `\` continuation; long names
  mapped to unique two-letter names (shown on hover and in the debugger); `const`; block
  IF / ELSEIF / ELSE / END IF, DO / LOOP WHILE / UNTIL, WHILE / WEND, EXIT DO / WHILE;
  statements packed into numbered lines up to 80 characters (`c64_asm.basic_start`,
  `basic_step`, `basic_pack`, `basic_strip_rem`). **C64: Show Generated BASIC** (Ctrl+K, B)
  shows the listing next to the source with the caret's line synchronised; diagnostics,
  breakpoints, stepping and VICE errors map back to the source lines.
- A BASIC build hands VICE no labels file (it writes none; a `.vs` file in the build folder,
  say from a cloned repository, is not run as VICE monitor commands). Hovers, F12,
  references, Go to BASIC Line and renumbering are off in a BASIC file over 400 K characters
  and never analyse the text on the GUI thread; renumbering runs in a worker and is dropped
  when the file changes meanwhile.
- **Debugger: watchpoints** (**C64: Add Watchpoint**, or the Debug pane's field): stop on
  reads, writes or execution of an address or range (`$D020`, `$0400-$07E7`, a label of the
  VICE labels file, a C global with its size), with a condition and hits to ignore; VICE
  checkpoints with load / store / exec operations. The pane names the access: the
  instruction before PC that made it (through X, Y and zero page pointers), read / write /
  read+write, and its source line. They are set when the program reaches its BASIC line's
  `SYS` address, so the KERNAL's reset does not stop on them (a breakpoint on that address
  still stops there). A list with hits, enable, remove.
- **Debugger: breakpoint conditions and hit counts** (**C64: Breakpoint Condition and Hit
  Count**, or the pane's breakpoint list): a condition VICE checks at each hit (`X ==
  $20`, `@io:$d012 == $30`, `RL > $80 && A != 0` …; only VICE's grammar characters, at most
  80, balanced parentheses; what VICE refuses is shown) and hits to ignore (counted by the
  backend, which resumes at once). The condition shows under the breakpoint's line.
  Breakpoints and watchpoints changed while the program runs are sent without losing a
  stop at one of them that comes in meanwhile.
- **Debugger: memory editor**: click a byte in the pane's memory view while stopped and type
  hex (VICE's memory set); bytes changed since the previous stop are lit; the go-to field
  takes labels and C variables; PETSCII or screen code text.
- **Debugger: the Screen tab** (**C64: Show Screen and VIC State**): the C64's screen drawn
  from memory at each stop in the debugger backend (text and bitmap modes, scroll, 24 / 38
  borders, sprites with priority; character ROM read through VICE's `rom` bank) and sent as
  checked palette indices to a canvas; the VIC-II's registers decoded (mode, bank, screen
  and charset addresses, `$D011` / `$D016` / `$D018` / `$D01A` / `$D019`, colours, raster
  line and cycle) and a sprite table.
- **Debugger: cycle counts** (off by default; setting `c64_asm.cycle_counter`, user
  settings only): `+N cycles` since the previous stop in the pane, from VICE's stopwatch,
  and **C64: Run to Cursor (Count Cycles)** (Ctrl+F10). VICE's binary monitor has no cycle
  counter, so turning it on opens VICE's text monitor (no password, commands that write
  files) on a second free port of 127.0.0.1 for the length of each debug session.

- Debugging BASIC keeps the debugger's other views: a stop on a BASIC line shows the bytes
  changed since the stop before, the cycles since then and what stopped it (a
  watchpoint, a breakpoint's hit count) like a stop in assembly; breakpoints on BASIC lines
  count their hits in the pane's list and take hits to ignore (no condition: refused with
  a message). The backend's `basic_breakpoints` takes `items` `[{line, id, ignore}]` and
  answers `errors`, and is sent while the program runs without a stray stop.

### Fixed

- Starting a second debug session forgets the earlier VICE's checkpoint numbers (BASIC
  line, temporary) and closes its connections: they no longer delete checkpoints of the
  new VICE, and a stale text monitor no longer turns the cycle counter off.
- A short or cut answer from VICE's monitor (registers, register names, banks, memory) is
  an error of the debugger backend's, not a Python `struct.error` / `IndexError`; a memory
  answer with fewer bytes than it says is an error too, not a shorter memory view.
- A stop in a BASIC program reads its variables (`basic_memory`) only while the program is
  still stopped at that stop: pressing F5 / F10 before the answer no longer makes the
  read stop the running program (the backend also refuses the read while it runs), and of
  two quick stops the older one's line and variables are dropped rather than shown last.
- F12 in a BASIC file checks that the line from the analysis (a little older than the
  text) is still in the file; hover, F12 and **Find BASIC References** skip a caret line
  over 4000 characters; **Find BASIC References** in a `.sbas` file before its first
  analysis says it is still being analysed instead of doing nothing.
- A breakpoint on a BASIC line with a condition is left out (it stopped on every pass
  while the pane showed the error), as a refused condition is for other breakpoints.
- The debugger backend drops the events of an earlier VICE connection: closing it when a
  new session connects no longer ends the new session.
- Breakpoints changed during a C step (F10 / F11 in C) wait until the step ends, instead
  of their monitor commands stopping and resuming the program in the middle of it.

## [0.3.0] - 2026-12-02

### Added

- **Charset editor** (**C64: Edit Charset at Caret**, pane **C64 Charset**): 256
  characters of 8 x 8, hires or multicolor; paint, clear, invert, flip, rotate, roll,
  copy / paste a character, undo; start from the ROM's upper / lower case set (read from
  the user's VICE install next to the emulator `c64_asm.vice` names, user settings only;
  never copied into the plugin; without it only a blank set) or a blank one. Reads the
  byte lines at the caret (`!byte` / `!by` / `!8` for ACME, `.byte` / `.byt` for 64tass,
  KickAssembler and ca65; label and comment lines between them) or a C array
  (`unsigned char charset[] = {...};`) and writes the set back into the same place as one
  undo step, looking like the original: the directive it was read with (also when the
  file's assembler is not known), the number format, the values a line, trailing comments
  and the comment lines between data lines. Of two identical blocks, the one read is
  written (the nearest when the text moved).
- **PETSCII screen editor** (**C64: Edit Screen at Caret**, pane **C64 Screen**): 40 x 25
  screen codes with colours, border and background, drawn with the ROM's set or the
  charset editor's; draw, colour, text typing (reverse too), line, rectangle, fill,
  select / copy / paste blocks, undo. A screen block is 1000 screen codes, 1000 colours,
  border and background (one run of byte lines, two with a label between, or two C
  arrays); written back as one undo step (an assembly block of the 1000 screen codes only
  grows by the colours, border and background).
- **C64: Insert New Charset / Screen**: a blank or ROM character set, or a blank screen,
  above the caret's line in the file's syntax or as C arrays, opened in its editor.
  Every message from the pages is checked (kinds, lengths, ranges); reading a block is
  bounded (256 K characters around the caret, 2600 lines and 8192 values a run), the ROM
  is read in a worker (again when `c64_asm.vice` changes, also during a read, and when a
  pane asks after a read found none). The pages check their saved state field by field.

- **C64: Show 6502 Code** (Ctrl+K, 6 in a C64 `.c` file; a preview provider, **6502**): the
  6502 assembly cc65 makes of the buffer (unsaved text too) next to it, compiled in the
  background a moment after typing pauses (one compile per tab, a newer one kills the
  older, a late answer is dropped; at most 30 s, 4 MB of assembly, 20 000 rows; into a
  temporary folder). Every instruction with its cycles (`5+`, `2+` as in the gutter) and
  bytes, every C line with its text and the sum of its instructions, every function with
  its total; calls into cc65's runtime (`jsr pushax`, `jmp incsp2` …) count as the JSR /
  JMP only and their tooltip says what the common routines do. The caret's C line lights
  up its instructions, hovering a row lights up its C line, a click goes there; colour
  bands per C line. The pane's optimisation (none, `-O`, `-Oi`, `-Or`, `-Os`) is kept per
  tab and overrides `c64_asm.cc65_optimize` for the pane only. cc65 and its arguments come
  from `c64_asm.cl65` / `c64_asm.cc65_args` (user settings only); cc65's errors show in the
  pane. Like the check on save, with Untitled 3000 0.6.0 (`ctx.is_trusted`) the pane
  compiles only in a trusted folder (it says how to trust it, and compiles on
  `trust_changed`); on an older editor, which has no trust, it compiles only when asked
  (the command, its **Compile** button, another optimisation), not as you type or save.
  A hidden pane does not compile on save (it does when shown), and opening the pane
  starts one cc65, not two. Rows map to C lines whether cc65 writes the file name of
  `.dbg line` with single (a raw Windows path) or doubled backslashes. Nothing is
  compiled without cc65's library folder.
- **ca65** as an assembler (`c64_asm.assembler` = `ca65`, or picked from the syntax:
  `.segment "CODE"`, `.proc` … `.endproc`, `.import` / `.export`, `.res`, `@local:` and
  unnamed `:` labels …; a cheap local label alone only in a `.s` file, so an `.asm` file
  with an `@name:` line still goes to KickAssembler or 64tass by their syntax). `.s` files get the features when they are 6502 code: ca65's
  syntax, or 6502 instructions in a folder with `.c` files (the GNU assembler's `.s` files
  stay plain). Colours, cycles (zero page symbols from `.importzp` / `.zeropage`, the `z:` /
  `a:` prefixes), hover, completion of ca65's directives, `.lobyte()` / `.hibyte()`.
- A pure ca65 program (no `.c` in the folder) builds from the folder's `.s` files with
  `ca65 -t c64 -g` and `ld65 -C c64-asm.cfg -u __EXEHDR__` (cc65's stock configuration with
  its BASIC header, `10 SYS 2061`) into `build/<main>.prg` with the debug file, labels and
  map; `main.s` (else the edited file) is linked first, so `SYS 2061` enters its `CODE`; a `-C` (or `-t`) in `c64_asm.ld65_args` replaces the configuration. The
  configuration and `c64.lib` come from cc65's library folder by their full paths (not
  built without it). A `.s` file in a folder with `.c` files builds the folder's C program. ca65's errors become diagnostics.
- Debugging ca65: breakpoints in `.s` files from ld65's debug file, in pure ca65 programs
  and in the `.s` files of C programs; stopped in a `.s` file, F10 / F11 / Shift+F11 step
  by instructions, on a C line by C lines.
- **Go to label** (F12, *Go to Definition*) in assembly files: a label or constant's line,
  for ca65 a cheap local label in its scope and the unnamed label `:+` / `:-` mean; hovers
  on them too.
- README: "6502 code for your C" in "Using it with C" (step by step), "Using it with ca65",
  the assemblers' table, the new command and key, the settings' notes, the limitations; a
  screenshot of the 6502 Code pane.

### Fixed

- The plugin no longer runs out of the editor's highlight slots (8, shared by all plugins;
  a key keeps its slot once used): the syntax colours, the 6502 Code pane's line and the
  debugger's breakpoint and PC lines needed 9, so with all of them used — and with any other
  plugin's highlights — painting failed. Breakpoints are now a red dot in the plugin gutter
  column (a click removes it), and the C line of the 6502 Code row under the mouse a bar
  there; only the colours and the PC line use highlight slots (7).
- Assembly files are split into lines at `\r\n`, `\r` and `\n` only, as the editor does:
  a form feed, `\x85` or U+2028 in a file no longer shifts the colours, cycles, hovers and
  F12 targets of the lines below it (CRLF files were fine).
- No more freeze on a `.s` file with a long run of blank lines: the patterns that tell a
  `.s` file's assembler (ca65's, the GNU assembler's, ACME's, KickAssembler's, 64tass's)
  matched `^\s*` across line breaks, so 20 000 blank lines took seconds on the GUI thread at
  every edit. Every regular expression of the plugin was checked for the same kind of
  slowdown (a run rescanned from each position in it, a lazy `.+?` before `\s*$`, an
  unclosed `"` or `[` scanned to the end again from each one) and fixed; a test runs each
  one on 20 000 characters of blanks and repeated tokens.
- Whether a `.s` file is 6502 code is looked at again only after the tab changed (its
  change count and length), not by hashing its first 20 000 characters on every caret
  move, hover and completion.
- A `.c` file created or deleted outside the editor is noticed: the folder is looked at
  again in a worker after 5 s (and listed again only when its modification time changed).
- Building an `.asm` / `.inc` file with `c64_asm.assembler` = `ca65` says that ca65
  assembles `.s` files only (before, nothing was assembled).
- `trust_changed` compiles only the 6502 Code panes on screen; a hidden one compiles when
  it is shown.
- ACME 0.97's "Symbol list file name already chosen." warning (the plugin's own
  `--symbollist` next to a `!sl` in the source) is hidden like the other "already chosen"
  ones; 0.2.1 hid only the wording without "name".

## [0.2.1] - 2026-12-02

### Security

- **ACME's `!sl` / `!symbollist "path"` could write a file anywhere.** Building a source
  that holds `!sl "../../x"` (or an absolute path) in an untrusted folder wrote ACME's symbol
  list there, as the plugin neutralised `!to` but not `!sl`. The plugin now always passes
  `-l <build folder>/<name>.sym` (`--symbollist` in ACME 0.97, `--labeldump` before); the source's directive is ignored (ACME's
  "already chosen" warning is hidden), and a `.sym` that is a symbolic link is not written
  through. 64tass has no directive that writes a file; KickAssembler is gated by trust.
- **KickAssembler and the cc65 check on save no longer run on an editor without trusted
  folders** (before Untitled 3000 0.6.0): they run programs and plugins that the folder's
  files choose, and without `ctx.is_trusted` nothing says the folder is safe. Build with
  ACME or 64tass, or update the editor.
- `c64_asm.monitor_port` is a machine-scoped setting, read from the user settings only: a
  cloned project could set the port the debugger connects to.
- A line made of a very long run of spaces after `=` no longer makes the parser take
  quadratic time (the editor was parsed on the GUI thread when a file opened).
- The README notes that the debugger's free monitor port is chosen before VICE starts.

## [0.2.0] - 2026-12-02

### Added

- **C with cc65**: C64 Studio builds, runs and debugs C programs. **C64: Build PRG**,
  **Build and Run in VICE**, **Debug in VICE** and **Build Disk Image** work in `.c` / `.h`
  files with the same keys: the file's folder (its `.c` and ca65 `.s` files, not
  subfolders) is compiled with cc65, ca65 and ld65 (run from the folder of
  `c64_asm.cl65`; not `cl65`, which writes temporary files next to the sources) into
  `build/<main>.prg` with ld65's debug file, VICE labels and a map; object files in
  `build/obj/`. cc65's library folder comes from `CC65_HOME`, the install's layout or
  `cl65 --print-target-path`, never the project; without it nothing of cc65 runs (the
  message names `CC65_HOME` and `c64_asm.cl65`), and a build passes the install's include
  folders, `cfg/c64.cfg` and `lib/c64.lib` by their full paths, so a `c64.cfg` /
  `c64.lib` in the project's folder (ld65's working folder) is not used instead.
- New settings `c64_asm.cl65`, `c64_asm.cc65_args`, `c64_asm.ld65_args` (programs and
  arguments: user settings only, `"scope": "machine"`), `c64_asm.cc65_optimize` (`-O`,
  `-Oi`, `-Or`, `-Os`, combined, or `none`), `c64_asm.c_files` (which C files are C64 code:
  `auto` — a cc65-only header such as `c64.h` included, or a folder set up for cc65 —,
  `always`, `never`) and `c64_asm.c_check_on_save` (user settings only, `"scope":
  "machine"`: it runs cc65 by itself).
- cc65's, ca65's and ld65's errors and warnings become diagnostics (both the `file(5):` and
  the `file:5:` forms); ld65's unresolved externals and ca65's errors in cc65's generated
  assembly point at the C line; messages without a place go on the file's first line.
- **A cc65 check on save** (into a temporary folder, debounced) shows a C file's errors and
  warnings without building; with Untitled 3000 0.6.0 (`ctx.is_trusted`) only in a trusted
  folder, like KickAssembler.
- **Debugging C**: breakpoints on C lines (and on lines of the folder's `.s` files) from
  ld65's debug file (read in a worker, at most 32 MB), the stop shown on its C line, **F10 /
  F11 / Shift+F11** stepping by C lines (over, into a called C function, out of the
  function; single steps in the backend, then temporary breakpoints on the line starts for
  a long-running line), **C64: Step Instruction** (Ctrl+F11, the pane's **Instr**) for one
  instruction, and the program's **global and static variables** in the C64 Debug pane.
  Locals are not shown yet.
- **Hover and completion from the cc65 headers** of the user's install (read in a worker,
  capped, cached): a function's prototype with the header's comment and the header's
  name, constants with their values (`COLOR_BLUE`), register struct fields with their
  address and the C64 memory map (`VIC.bordercolor` → $D020), numbers (`0xD020`) as in
  assembly; completion of the library's names, of the register names after `VIC.` /
  `SID.` / `CIA1.` / `CIA2.`, and snippets (`c64main`, `waitraster`, `border`, `poke`,
  `joyread`).
- **C64: Set Up C Project** writes `compile_flags.txt` for clangd (cc65's include folder,
  `-nostdinc`, cc65's macros, its keywords defined away) and a `.clangd` hiding the error
  clang gives on `c64.h`'s driver arrays — only on the command, asking before replacing an
  existing file, never through a symbolic link. **C64: New C Program**
  writes a starter `main.c` (never over an existing one).
- README: requirements for C (cc65 versions, the Windows snapshot, Linux packages), a
  step-by-step "Using it with C", what a C build compiles, the new settings and the
  limitations (no locals, C64 target only, cc65's C dialect, optimisation and line
  mapping).

## [0.1.0] - 2026-12-02

The first version. Needs Untitled 3000 0.5.0 (plugin API 1.3).

### Added

- 6502 assembly files (`*.asm`, `*.a`, `*.a65`, `*.s65`, `*.tas`, `*.inc`, `*.6502`,
  `*.65s`) in the syntax of ACME, 64tass and KickAssembler: **colours** for instructions,
  labels, numbers, directives, strings and comments.
- **Cycles** of every instruction in the gutter (`4`, `4+` when crossing a page adds one,
  `2+` for branches; the tooltip has the mode, the range and the size) and the sum for the
  selection in the status bar (`Σ 13-16 cycles · 9 bytes`). Zero page vs absolute follows
  the constants the file defines.
- **Hover**: an instruction's modes with opcodes, sizes and cycles (the line's mode in
  bold) and the flags it changes; a number or constant in hex, decimal and binary with what
  lives there on a C64 (VIC-II, SID, CIA registers, KERNAL routines, vectors, screen and
  colour RAM) and the colour name for 0–15; a label's line.
- **Completion**: instructions, the assembler's directives (after `!` or `.` too), the
  file's labels and constants.
- **C64: Build PRG** (Ctrl+Shift+B in an assembly file; a changed file is saved first) with
  ACME, 64tass or KickAssembler — chosen by `c64_asm.assembler` or the file's syntax — into
  `build/<name>.prg` with VICE labels; errors and warnings as diagnostics.
- **Debugging in VICE** (**C64: Debug in VICE**, F5): breakpoints on lines (F9, marked red,
  set on the addresses of the ACME / 64tass listing), the program autostarted under VICE's
  binary monitor (a backend), the stopped line in yellow, F5 / F6 / F10 / F11 / Shift+F11 /
  Shift+F5 for continue / pause / step over / into / out / stop (only in assembly files and
  while a session runs), and the **C64 Debug** pane: registers and flags, the disassembly
  from PC with source lines, a memory window.
- **Sprite editor** (**C64: Sprite Editor**): hires and multicolor, the C64 palette, clear /
  invert / flip / shift, a preview; reads the selected `!byte` / `.byte` lines and writes
  the sprite back one row per line in binary.
- **C64: Build Disk Image (.d64)** with VICE's `c1541`.
- **C64: Build and Run in VICE** (Ctrl+F5 in an assembly file): `x64sc` autostarts the
  `.prg` with the labels in its monitor, at 100 % speed (`+warp +autostart-warp`: VICE
  otherwise boots and loads in warp mode); the VICE started before is closed first.
- Colours and cycle counts follow typing 0.25 s after the last change (not on every
  keystroke); files over 400 K characters get neither (big generated data includes).
- The program- and argument-valued settings (`acme`, `tass`, `java`, `kickass_jar`, `vice`,
  `c1541`, `extra_args`, `vice_args`) are read from the user settings only: a project's
  `.untitled/project.json` cannot choose what runs; an ignored project value is reported
  once in the status bar.
- The program and argument settings are marked `"scope": "machine"`: Untitled 3000 0.6.0
  holds them back from an untrusted folder's `project.json` too.
- `c64_asm.output_dir` from a project must be a folder inside the source's folder: an
  absolute or drive path, or `..` or a symbolic link leading out of it, is ignored (reported
  once) and the build goes to the user's value or `build`. Only the user settings may name
  a folder elsewhere. A `.prg`, `.vs`, `.lst` or `.d64` that is a symbolic link is not
  written through.
- With Untitled 3000 0.6.0 (`ctx.is_trusted`), KickAssembler, which runs the Java plugins a
  source names, builds only in a trusted folder; the message names *Project: Trust This
  Folder*. Older editors build as before (the README warns).
- The debugger reads and parses the assembler's listing in a worker thread (at most
  32 MB); at most 1 M characters of the assembler's messages are parsed; the sprite pane's
  bytes are checked before they go into the file.
- Programs (the assemblers, Java, VICE, c1541) are looked up in PATH's absolute folders
  only, never in the current or the source's folder (as `shutil.which` does on Windows);
  a name with a folder must be absolute; on Windows only `.exe` / `.com` run, not a
  `.bat` / `.cmd` through `cmd.exe`. `c64_asm.kickass_jar` must be a full path.
- README: a step-by-step "Using it" section (open a file, build, run in VICE, a breakpoint
  and the debugger, the sprite editor, a `.d64`) with the screenshots.
- The debugger's binary monitor runs on a free local port picked at each start
  (`c64_asm.monitor_port` = 0, the default); a set port that is already in use (another
  VICE) is reported instead of attaching to it.
- README: VICE 3.5 or newer for debugging, the tested versions (ACME 0.97, 64tass
  1.60.3243, VICE 3.10, macOS only), where the Windows VICE zip has `x64sc` / `c1541`, and
  a note that building untrusted sources runs code (KickAssembler's Java plugins).

[0.5.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/c64_asm/v0.5.0
[0.4.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/c64_asm/v0.4.0
[0.3.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/c64_asm/v0.3.0
[0.2.1]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/c64_asm/v0.2.1
[0.2.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/c64_asm/v0.2.0
[0.1.0]: https://github.com/mstaniszczak/untitled3000-plugins/releases/tag/c64_asm/v0.1.0
